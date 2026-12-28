# -*- coding: utf-8 -*-
"""课镜 ClassLens · 测评 v1 核心逻辑（2026-12-22）。

- 题库：`server/question_bank_seed.json` 首次访问自动同步到 SQLite `question_bank` 表；
  文档 1（含标准答案）verified=True；文档 2（只有题目无答案）verified=False / pending，诚实标注。
- 练习：只从「已校验的客观题」组卷（单选/判断），复用 `quizzes` 表 + `quiz_answers` 判分链路；
  提交答案后自动收集错题（同题去重、错误次数累加），正确则把已有错题标为已掌握。
- 错题本：手动录入 / 测验自动收录 / 搜题加入；0~5 星重要度、待复习/已掌握、资源库联动。
- AI 搜题：题库确定性高精度检索优先；命中已校验题 → 题库标准答案为准 + AI 只做讲解；
  命中待校验题 → 明确提示原题未附标准答案，仅 AI 参考解析；未命中/多候选 → 不猜测、不编造。
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import time
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

from . import ai as ai_mod
from . import resource_lib
from . import storage

SEED_PATH = Path(__file__).with_name("question_bank_seed.json")

QUESTION_CATEGORIES: dict[str, list[str]] = {
    "软件测试": ["测试基础", "白盒测试", "黑盒测试", "单元测试", "自动化测试", "性能测试"],
    "软件工程": ["软件工程基础", "软件过程模型", "可行性研究与需求", "软件设计", "编码与维护", "项目管理"],
}
TYPE_LABELS = {
    "single": "单选题", "judge": "判断题", "fill": "填空题", "short": "简答题", "comprehensive": "综合题",
}
OBJECTIVE_TYPES = ("single", "judge")
WRONG_STATUS = ("review", "mastered")
WRONG_ORIGINS = ("quiz", "manual", "search")

# 搜题阈值（确定性检索 + 防误答）：高置信直接给标准答案；中间区间列出候选请用户确认；低置信明确未收录
DIRECT_THRESHOLD = 0.82
AMBIGUOUS_THRESHOLD = 0.55
AMBIGUITY_GAP = 0.025

RESOURCE_KEYWORDS = [
    "软件测试", "白盒测试", "黑盒测试", "单元测试", "自动化测试", "性能测试", "测试用例",
    "等价类", "边界值", "判定表", "因果图", "逻辑覆盖", "语句覆盖", "判定覆盖", "条件覆盖",
    "路径覆盖", "控制流图", "环路复杂度", "Selenium", "pytest", "JMeter", "Selenium",
    "软件工程", "瀑布模型", "敏捷", "Scrum", "RUP", "螺旋模型", "原型", "增量模型",
    "可行性", "需求分析", "数据流图", "用例图", "类图", "顺序图", "UML", "设计模式",
    "概要设计", "详细设计", "耦合", "内聚", "代码评审", "软件维护", "甘特图", "COCOMO",
]


class AssessmentError(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}


def _loads(raw, default):
    try:
        v = json.loads(raw) if raw else default
        return v if v is not None else default
    except Exception:
        return default


def load_seed() -> list[dict]:
    if not SEED_PATH.exists():
        return []
    try:
        data = json.loads(SEED_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


# ---------------------------------------------------------------------------
# 题库同步 / 查询
# ---------------------------------------------------------------------------

def ensure_seeded(conn) -> None:
    """首次访问把种子题库同步到 SQLite（272 题，幂等）；种子更新时按 id 覆盖。"""
    seed = load_seed()
    if not seed:
        return
    count = conn.execute("SELECT COUNT(*) c FROM question_bank").fetchone()["c"]
    if count == len(seed):
        return
    now = storage.now_iso()
    for q in seed:
        conn.execute(
            "INSERT OR REPLACE INTO question_bank(question_id, source_name, source_no, type, stem,"
            " options_json, answer_index, answer_text, analysis, domain, category, subcategory,"
            " difficulty, tags_json, verified, verified_by, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (q["id"], q.get("source") or "", q.get("sourceNo"), q.get("type") or "single",
             q.get("stem") or "", storage.dumps(q.get("options") or []),
             q.get("answerIndex"), q.get("answerText"), q.get("analysis") or "",
             q.get("domain") or "cs", q.get("category") or "软件测试",
             q.get("subcategory") or "测试基础", q.get("difficulty") or "入门",
             storage.dumps(q.get("tags") or []), 1 if q.get("verified") else 0,
             q.get("verifiedBy") or "source-answer", now))


def _row_to_q(row) -> dict:
    return {
        "id": row["question_id"],
        "source": row["source_name"],
        "sourceNo": row["source_no"],
        "type": row["type"],
        "stem": row["stem"],
        "options": _loads(row["options_json"], []),
        "answerIndex": row["answer_index"],
        "answerText": row["answer_text"],
        "analysis": row["analysis"] or "",
        "domain": row["domain"],
        "category": row["category"],
        "subcategory": row["subcategory"],
        "difficulty": row["difficulty"],
        "tags": _loads(row["tags_json"], []),
        "verified": bool(row["verified"]),
        "verifiedBy": row["verified_by"],
    }


def _answer_key(q: dict) -> str | None:
    idx = q.get("answerIndex")
    opts = q.get("options") or []
    if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(opts):
        if q.get("type") == "judge":
            return "正确" if idx == 0 else "错误"
        return "ABCD"[idx] if idx < 4 else str(idx + 1)
    return None


def _answer_label(q: dict) -> str:
    key = _answer_key(q)
    opts = q.get("options") or []
    idx = q.get("answerIndex")
    if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(opts):
        if q.get("type") == "judge":
            return opts[idx]
        return f"{'ABCD'[idx]}．{opts[idx]}" if idx < 4 else str(opts[idx])
    return q.get("answerText") or ""


def question_view(q: dict) -> dict:
    """API 统一题目视图（含标准答案/参考答案；前端练习视图会另行脱敏）。"""
    key = _answer_key(q)
    ans_text = q.get("answerText")
    label = _answer_label(q)
    return {
        "id": q.get("id"), "source": q.get("source") or "", "sourceNo": q.get("sourceNo"),
        "type": q.get("type") or "single", "typeLabel": TYPE_LABELS.get(q.get("type") or "", "题目"),
        "stem": q.get("stem") or "", "options": q.get("options") or [],
        "answerIndex": q.get("answerIndex") if isinstance(q.get("answerIndex"), int) else None,
        "answerKey": key, "answerLabel": label if q.get("verified") else None,
        "answerText": ans_text if q.get("verified") else None,
        "analysis": q.get("analysis") or "",
        "domain": q.get("domain") or "cs", "category": q.get("category") or "软件测试",
        "subcategory": q.get("subcategory") or "测试基础",
        "difficulty": q.get("difficulty") or "入门",
        "tags": q.get("tags") or [],
        "verified": bool(q.get("verified")), "verifiedBy": q.get("verifiedBy") or "pending",
    }


def list_bank(conn) -> list[dict]:
    ensure_seeded(conn)
    rows = conn.execute("SELECT * FROM question_bank ORDER BY question_id").fetchall()
    return [_row_to_q(r) for r in rows]


def get_bank_question(conn, question_id: str) -> dict | None:
    ensure_seeded(conn)
    row = conn.execute("SELECT * FROM question_bank WHERE question_id=?", (question_id,)).fetchone()
    return _row_to_q(row) if row is not None else None


def bank_facets(questions: list[dict]) -> dict:
    cats = Counter(q["category"] for q in questions)
    subs: dict[str, Counter] = {}
    for q in questions:
        subs.setdefault(q["category"], Counter())[q["subcategory"]] += 1
    types = Counter(q["type"] for q in questions)
    diffs = Counter(q["difficulty"] for q in questions)
    sources = Counter(q["source"] for q in questions)
    return {
        "domains": [{"key": "cs", "label": "计算机与软件", "count": len(questions)}] if questions else [],
        "categories": [{"name": c, "count": cats[c]} for c in QUESTION_CATEGORIES if cats.get(c)],
        "subcategories": [
            {"category": cat, "name": sub, "count": subs.get(cat, {}).get(sub, 0)}
            for cat, subs_list in QUESTION_CATEGORIES.items() for sub in subs_list
            if subs.get(cat, {}).get(sub, 0) > 0
        ],
        "types": [{"type": t, "label": TYPE_LABELS.get(t, t), "count": types[t]}
                  for t in ("single", "judge", "fill", "short", "comprehensive") if types.get(t)],
        "difficulties": [{"name": d, "count": diffs[d]} for d in ("入门", "进阶", "高级") if diffs.get(d)],
        "sources": [{"source": s, "count": sources[s]} for s in sources],
    }


def _wrong_stats(conn, user_id: str = storage.DEMO_USER_ID) -> dict:
    rows = conn.execute("SELECT status, stars FROM wrong_questions WHERE user_id=?", (user_id,)).fetchall()
    by_stars = [{"stars": i, "count": 0} for i in range(6)]
    review = mastered = 0
    for r in rows:
        if r["status"] == "mastered":
            mastered += 1
        else:
            review += 1
        st = r["stars"] if isinstance(r["stars"], int) and 0 <= r["stars"] <= 5 else 0
        by_stars[st]["count"] += 1
    return {"total": len(rows), "review": review, "mastered": mastered, "byStars": by_stars}


def overview(conn, user_id: str = storage.DEMO_USER_ID) -> dict:
    questions = list_bank(conn)
    stats = {
        "bankTotal": len(questions),
        "objectiveTotal": sum(1 for q in questions if q["verified"] and q["type"] in OBJECTIVE_TYPES),
        "referenceTotal": sum(1 for q in questions if q["verified"] and q["type"] not in OBJECTIVE_TYPES),
        "pendingTotal": sum(1 for q in questions if not q["verified"]),
        "verifiedTotal": sum(1 for q in questions if q["verified"]),
    }
    ws = _wrong_stats(conn, user_id)
    stats.update({"wrongTotal": ws["total"], "wrongReview": ws["review"], "wrongMastered": ws["mastered"]})
    rows = conn.execute(
        "SELECT qa.quiz_id, qa.score, qa.total, qa.created_at, q.kind, q.provider FROM quiz_answers qa "
        "JOIN quizzes q ON q.quiz_id=qa.quiz_id WHERE COALESCE(q.user_id, ?)=? "
        "ORDER BY qa.created_at DESC, qa.id DESC LIMIT 12", (storage.DEMO_USER_ID, user_id)
    ).fetchall()
    attempts = sum(r["total"] for r in rows)
    correct = sum(r["score"] for r in rows)
    history = [{
        "quizId": r["quiz_id"], "score": r["score"], "total": r["total"],
        "accuracy": round((r["score"] / r["total"] * 100), 1) if r["total"] else None,
        "kind": r["kind"] or "practice", "provider": r["provider"] or "",
        "createdAt": r["created_at"],
    } for r in rows]
    # 全部历史汇总（不局限于最近 12 条；按账号隔离）
    allrow = conn.execute(
        "SELECT COALESCE(SUM(qa.score),0) sc, COALESCE(SUM(qa.total),0) tt FROM quiz_answers qa "
        "JOIN quizzes q ON q.quiz_id=qa.quiz_id WHERE COALESCE(q.user_id, ?)=?",
        (storage.DEMO_USER_ID, user_id)).fetchone()
    total_ans, total_ok = int(allrow["tt"] or 0), int(allrow["sc"] or 0)
    stats.update({"attempts": len(rows), "answeredQuestions": total_ans, "correctQuestions": total_ok,
                  "accuracy": round(total_ok / total_ans * 100, 1) if total_ans else None})
    provider = ai_mod.get_ai()
    return {
        "stats": stats, "wrong": ws, "facets": bank_facets(questions),
        "history": history, "provider": provider.name,
        "generatedAt": storage.now_iso(),
    }


# ---------------------------------------------------------------------------
# 练习组卷 + 判分后错题同步
# ---------------------------------------------------------------------------

def _sanitize_quiz_question(q: dict, number: int) -> dict:
    return {
        "id": q.get("id") or f"q_{number:02d}",
        "stem": q.get("stem") or "",
        "options": q.get("options") or [],
        "type": q.get("type") or "single",
        "typeLabel": TYPE_LABELS.get(q.get("type") or "single", "题目"),
        "domain": q.get("domain") or "cs",
        "category": q.get("category") or "软件测试",
        "subcategory": q.get("subcategory") or "测试基础",
        "difficulty": q.get("difficulty") or "入门",
        "tags": q.get("tags") or [],
        "source": q.get("sourceName") or q.get("source") or "题库",
        "sourceNo": q.get("sourceNo"),
        "verified": bool(q.get("verified", True)),
        "wrongId": q.get("wrongId"),
    }


def create_practice(conn, req: dict, user_id: str = storage.DEMO_USER_ID) -> dict:
    mode = (req.get("mode") or "bank").strip().lower()
    if mode not in ("bank", "wrong"):
        raise AssessmentError(422, "ASSESSMENT_BAD_MODE", "mode 只能是 bank 或 wrong")
    raw_count = req.get("count")
    try:
        count = 5 if raw_count is None else int(raw_count)
    except (TypeError, ValueError):
        raise AssessmentError(422, "ASSESSMENT_BAD_COUNT", "count 必须是 1~20 的整数")
    if count < 1 or count > 20:
        raise AssessmentError(422, "ASSESSMENT_BAD_COUNT", "count 必须是 1~20 的整数")
    seed = req.get("seed")
    rng = random.Random(int(seed) if isinstance(seed, int) and not isinstance(seed, bool) else time.time_ns())
    questions: list[dict] = []

    if mode == "wrong":
        ensure_seeded(conn)
        rows = conn.execute("SELECT * FROM wrong_questions WHERE user_id=? ORDER BY stars DESC, updated_at DESC",
                            (user_id,)).fetchall()
        want_ids = [str(x) for x in (req.get("wrongIds") or []) if str(x).strip()]
        picked_rows = []
        for r in rows:
            if want_ids and r["wrong_id"] not in want_ids:
                continue
            if not want_ids and r["status"] != "review":
                continue
            if r["answer_index"] is None or not _loads(r["options_json"], []):
                continue
            picked_rows.append(r)
        if want_ids:
            order = {wid: i for i, wid in enumerate(want_ids)}
            picked_rows.sort(key=lambda r: order.get(r["wrong_id"], 999))
        if len(picked_rows) > count:
            if want_ids:
                picked_rows = picked_rows[:count]
            else:
                picked_rows = rng.sample(picked_rows, count)
        for r in picked_rows:
            questions.append({
                "id": f"q_{len(questions) + 1:02d}",
                "stem": r["stem"], "options": _loads(r["options_json"], []),
                "answerIndex": r["answer_index"], "analysis": r["analysis"] or "",
                "type": r["qtype"] or ("judge" if _loads(r["options_json"], []) == ["正确", "错误"] else "single"),
                "domain": r["domain"], "category": r["category"], "subcategory": r["subcategory"],
                "difficulty": r["difficulty"], "tags": _loads(r["tags_json"], []),
                "sourceName": r["source_name"] or "错题本", "sourceNo": r["source_no"],
                "verified": bool(r["verified"]), "bankQuestionId": r["question_id"],
                "wrongId": r["wrong_id"], "origin": "wrong",
            })
        if not questions:
            raise AssessmentError(422, "NO_WRONG_QUESTIONS", "错题本里还没有可重做的客观题，请先在测评中答题或手动录入错题")
    else:
        questions_all = list_bank(conn)
        pool = [q for q in questions_all if q["verified"] and q["type"] in OBJECTIVE_TYPES
                and isinstance(q.get("answerIndex"), int) and q.get("options")]
        want_qids = [str(x) for x in (req.get("questionIds") or []) if str(x).strip()]
        if want_qids:
            by_id = {q["id"]: q for q in pool}
            missing = [x for x in want_qids if x not in by_id]
            if missing:
                raise AssessmentError(422, "ASSESSMENT_BAD_QUESTION", f"题目不在已校验客观题库中: {missing[0]}")
            selected = [by_id[x] for x in want_qids][:count]
        else:
            domain = (req.get("domain") or "").strip()
            category = (req.get("category") or "").strip()
            subcategory = (req.get("subcategory") or "").strip()
            difficulty = (req.get("difficulty") or "").strip()
            qtype = (req.get("qtype") or req.get("type") or "").strip()
            filtered = [q for q in pool
                        if (not domain or q["domain"] == domain)
                        and (not category or q["category"] == category)
                        and (not subcategory or q["subcategory"] == subcategory)
                        and (not difficulty or q["difficulty"] == difficulty)
                        and (not qtype or q["type"] == qtype)]
            if not filtered:
                raise AssessmentError(422, "NO_QUESTIONS", "当前筛选条件下暂无可用题目，请放宽条件重试")
            selected = rng.sample(filtered, min(count, len(filtered)))
        for q in selected:
            questions.append({
                "id": f"q_{len(questions) + 1:02d}",
                "stem": q["stem"], "options": q["options"], "answerIndex": q["answerIndex"],
                "analysis": q["analysis"], "type": q["type"], "domain": q["domain"],
                "category": q["category"], "subcategory": q["subcategory"],
                "difficulty": q["difficulty"], "tags": q["tags"],
                "sourceName": q["source"], "sourceNo": q["sourceNo"],
                "verified": bool(q["verified"]), "bankQuestionId": q["id"],
                "origin": "bank",
            })

    quiz_id = storage.new_id("qz")
    created = storage.now_iso()
    conn.execute(
        "INSERT INTO quizzes(quiz_id, lesson_id, kind, plan_id, provider, questions_json, user_id, created_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (quiz_id, "assessment", "assessment", None, "question-bank",
         storage.dumps(questions), user_id, created))
    return {
        "quizId": quiz_id, "lessonId": "assessment", "kind": "assessment",
        "mode": mode, "provider": "question-bank", "createdAt": created,
        "total": len(questions),
        "questions": [_sanitize_quiz_question(q, i + 1) for i, q in enumerate(questions)],
    }


def _norm_key(text: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", str(text or "").lower())


def _wrong_dedupe_key_from_q(q: dict) -> str:
    bank_id = q.get("bankQuestionId") or q.get("question_id")
    if bank_id:
        return f"bank:{bank_id}"
    h = hashlib.sha1(_norm_key(q.get("stem") or "").encode("utf-8")).hexdigest()[:16]
    return f"stem:{h}"


def _invalidate_rec(conn, user_id: str) -> None:
    try:
        conn.execute("DELETE FROM recommendation_cache WHERE user_id=?", (user_id,))
    except Exception:  # noqa: BLE001
        pass


def _scope_dedupe(user_id: str, raw: str) -> str:
    """演示账号保留历史去重键（旧数据不迁移也不冲突）；注册用户加用户前缀彻底隔离。"""
    if not user_id or user_id == storage.DEMO_USER_ID:
        return raw
    if raw.startswith("u:"):
        return raw
    return f"u:{user_id}:{raw}"


def _upsert_wrong(conn, q: dict, *, my_choice=None, my_answer_text=None,
                  origin: str = "quiz", source_ref: str = "", stars: int | None = None,
                  status: str | None = None, user_id: str = storage.DEMO_USER_ID) -> str:
    now = storage.now_iso()
    _invalidate_rec(conn, user_id)
    raw_dedupe = q.get("dedupe_key") or _wrong_dedupe_key_from_q(q)
    dedupe = _scope_dedupe(user_id, raw_dedupe)
    row = conn.execute("SELECT * FROM wrong_questions WHERE dedupe_key=? AND user_id=?",
                       (dedupe, user_id)).fetchone()
    qtype = q.get("type") or "single"
    options = q.get("options") or []
    answer_index = q.get("answerIndex") if isinstance(q.get("answerIndex"), int) else None
    answer_text = q.get("answerText")
    analysis = q.get("analysis") or ""
    if row is not None:
        new_stars = row["stars"] if stars is None else max(0, min(5, int(stars)))
        new_status = row["status"] if status is None else status
        new_origin = row["origin"] if origin == "quiz" else origin
        # 只保留更有信息量的快照字段（不覆盖已有标准答案）
        conn.execute(
            "UPDATE wrong_questions SET my_choice=?, my_answer_text=?, answer_index=COALESCE(answer_index, ?),"
            " answer_text=COALESCE(answer_text, ?), analysis=CASE WHEN ?!='' THEN ? ELSE analysis END,"
            " stars=?, status=?, wrong_count=wrong_count+?, origin=?, source_ref=?, updated_at=?"
            " WHERE wrong_id=?",
            (my_choice, my_answer_text, answer_index, answer_text, analysis, analysis,
             new_stars, new_status, 1, new_origin,
             source_ref or row["source_ref"], now, row["wrong_id"]))
        return row["wrong_id"]
    wrong_id = "wq_" + hashlib.sha1(dedupe.encode("utf-8")).hexdigest()[:14]
    conn.execute(
        "INSERT INTO wrong_questions(wrong_id, dedupe_key, user_id, question_id, qtype, stem, options_json,"
        " answer_index, answer_text, my_choice, my_answer_text, analysis, domain, category, subcategory,"
        " difficulty, tags_json, stars, status, wrong_count, origin, source_name, source_no, verified,"
        " source_ref, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (wrong_id, dedupe, user_id, q.get("bankQuestionId") or q.get("questionId") or q.get("question_id"), qtype,
         q.get("stem") or "", storage.dumps(options), answer_index, answer_text,
         my_choice, my_answer_text, analysis, q.get("domain") or "cs",
         q.get("category") or "软件测试", q.get("subcategory") or "测试基础",
         q.get("difficulty") or "入门", storage.dumps(q.get("tags") or []),
         max(0, min(5, int(stars))) if stars is not None else 0,
         status if status in WRONG_STATUS else "review", 1, origin if origin in WRONG_ORIGINS else "quiz",
         q.get("sourceName") or q.get("source") or "", q.get("sourceNo"),
         1 if q.get("verified", True) else 0, source_ref, now, now))
    return wrong_id


def sync_quiz_result(conn, quiz_id: str, questions: list[dict], chosen: dict[str, int],
                     per_question: list[dict], user_id: str = storage.DEMO_USER_ID) -> None:
    """测验提交后自动维护错题本：答错→收录/累加错误次数；答对→已有错题标为已掌握。"""
    _invalidate_rec(conn, user_id)
    for q in questions:
        qid = q.get("id")
        if qid not in chosen:
            continue  # 未作答未提交的题不自动塞错题本
        idx = q.get("answerIndex")
        correct = isinstance(idx, int) and chosen.get(qid) == idx
        raw_dedupe = _wrong_dedupe_key_from_q(q)
        if correct:
            conn.execute(
                "UPDATE wrong_questions SET status='mastered', updated_at=? WHERE dedupe_key=? AND user_id=?",
                (storage.now_iso(), _scope_dedupe(user_id, raw_dedupe), user_id))
        else:
            # 若题来自错题本重做，则复用原 wrongId 对应的 dedupe（已归属当前用户）
            if q.get("wrongId"):
                row = conn.execute("SELECT dedupe_key FROM wrong_questions WHERE wrong_id=? AND user_id=?",
                                   (q["wrongId"], user_id)).fetchone()
                if row is not None:
                    q = dict(q, dedupe_key=row["dedupe_key"])
            _upsert_wrong(conn, q, my_choice=chosen[qid], origin="quiz",
                          source_ref=f"{quiz_id}:{qid}", user_id=user_id)
    # 在判分结果中回填错题本 id，便于前端展示/重做
    for item in per_question:
        if not item.get("correct") and item.get("questionId"):
            q = next((x for x in questions if x.get("id") == item["questionId"]), None)
            if q is not None:
                row = conn.execute("SELECT wrong_id FROM wrong_questions WHERE dedupe_key=? AND user_id=?",
                                   (_scope_dedupe(user_id, _wrong_dedupe_key_from_q(q)), user_id)).fetchone()
                if row is not None:
                    item["wrongId"] = row["wrong_id"]


# ---------------------------------------------------------------------------
# 错题本
# ---------------------------------------------------------------------------

def _wrong_view(row) -> dict:
    q = {
        "type": row["qtype"] or "single", "order": row["options_json"],
        "answerIndex": row["answer_index"], "options": _loads(row["options_json"], []),
        "answerText": row["answer_text"],
    }
    key = _answer_key(q)
    label = _answer_label(q)
    my = row["my_choice"]
    my_label = ""
    opts = q["options"]
    if isinstance(my, int) and not isinstance(my, bool) and 0 <= my < len(opts):
        my_label = ("正确" if my == 0 else "错误") if q["type"] == "judge" else f"{'ABCD'[my]}．{opts[my]}"
    return {
        "id": row["wrong_id"], "questionId": row["question_id"],
        "type": q["type"], "typeLabel": TYPE_LABELS.get(q["type"], "题目"),
        "stem": row["stem"], "options": opts,
        "answerIndex": q["answerIndex"] if isinstance(q["answerIndex"], int) else None,
        "answerKey": key, "answerLabel": label or None, "answerText": row["answer_text"],
        "myChoice": my if isinstance(my, int) and not isinstance(my, bool) else None,
        "myAnswerLabel": my_label or row["my_answer_text"] or None,
        "analysis": row["analysis"] or "",
        "domain": row["domain"], "category": row["category"], "subcategory": row["subcategory"],
        "difficulty": row["difficulty"], "tags": _loads(row["tags_json"], []),
        "stars": max(0, min(5, int(row["stars"] or 0))),
        "status": row["status"] if row["status"] in WRONG_STATUS else "review",
        "wrongCount": int(row["wrong_count"] or 1),
        "origin": row["origin"], "sourceName": row["source_name"] or "",
        "sourceNo": row["source_no"], "verified": bool(row["verified"]),
        "sourceRef": row["source_ref"] or "",
        "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def list_wrong(conn, *, status: str = "all", stars: int | None = None, q: str = "",
               category: str = "", subcategory: str = "", limit: int = 100,
               user_id: str = storage.DEMO_USER_ID) -> dict:
    clauses, params = ["user_id=?"], [user_id]
    if status in WRONG_STATUS:
        clauses.append("status=?")
        params.append(status)
    elif status not in ("all", "", None):
        raise AssessmentError(422, "ASSESSMENT_BAD_STATUS", "status 只能是 all / review / mastered")
    if stars is not None:
        if not isinstance(stars, int) or isinstance(stars, bool) or not (0 <= stars <= 5):
            raise AssessmentError(422, "ASSESSMENT_BAD_STARS", "stars 必须是 0~5 的整数")
        clauses.append("stars=?")
        params.append(stars)
    if category.strip():
        clauses.append("category=?")
        params.append(category.strip())
    if subcategory.strip():
        clauses.append("subcategory=?")
        params.append(subcategory.strip())
    if q.strip():
        clauses.append("(stem LIKE ? OR tags_json LIKE ?)")
        like = f"%{q.strip()}%"
        params.extend([like, like])
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    total = conn.execute(f"SELECT COUNT(*) c FROM wrong_questions{where}", params).fetchone()["c"]
    lim = max(1, min(200, int(limit)))
    rows = conn.execute(
        f"SELECT * FROM wrong_questions{where} ORDER BY stars DESC, updated_at DESC, rowid DESC LIMIT ?",
        params + [lim]).fetchall()
    stats = _wrong_stats(conn, user_id)
    return {"items": [_wrong_view(r) for r in rows], "total": total, "stats": stats}


def get_wrong_row(conn, wrong_id: str, user_id: str = storage.DEMO_USER_ID):
    row = conn.execute("SELECT * FROM wrong_questions WHERE wrong_id=? AND user_id=?",
                       (wrong_id, user_id)).fetchone()
    if row is None:
        raise AssessmentError(404, "WRONG_NOT_FOUND", f"错题 {wrong_id} 不存在")
    return row


def create_wrong(conn, body: dict, user_id: str = storage.DEMO_USER_ID) -> dict:
    """手动录入错题：支持 `{questionId}` 从题库选择，或手动填写题干/选项/答案。"""
    if body.get("questionId"):
        q = get_bank_question(conn, str(body["questionId"]).strip())
        if q is None:
            raise AssessmentError(404, "QUESTION_NOT_FOUND", f"题库题目 {body['questionId']} 不存在")
        q = dict(q, sourceName=q["source"], verified=bool(q["verified"]), bankQuestionId=q["id"])
        stars = body.get("stars")
        if stars is not None and (not isinstance(stars, int) or isinstance(stars, bool) or not (0 <= stars <= 5)):
            raise AssessmentError(422, "ASSESSMENT_BAD_STARS", "stars 必须是 0~5 的整数")
        wid = _upsert_wrong(conn, q, my_choice=body.get("myChoice"), my_answer_text=body.get("myAnswerText"),
                            origin="manual", stars=stars, status="review", user_id=user_id)
        row = get_wrong_row(conn, wid, user_id)
        return _wrong_view(row)

    stem = str(body.get("stem") or "").strip()
    if not stem:
        raise AssessmentError(422, "WRONG_EMPTY_STEM", "题干不能为空")
    if len(stem) > 4000:
        raise AssessmentError(422, "WRONG_STEM_TOO_LONG", "题干不能超过 4000 字")
    qtype = str(body.get("type") or "single").strip()
    if qtype not in ("single", "judge", "fill", "short", "comprehensive"):
        raise AssessmentError(422, "ASSESSMENT_BAD_TYPE", "题型不合法")
    raw_opts = body.get("options") or []
    options = [str(x).strip() for x in raw_opts if str(x).strip()] if isinstance(raw_opts, list) else []
    answer_index = body.get("answerIndex")
    answer_text = str(body.get("answerText") or "").strip() or None
    if qtype == "judge":
        options = ["正确", "错误"]
        if answer_index not in (0, 1) and not answer_text:
            raise AssessmentError(422, "WRONG_BAD_ANSWER", "判断题需选择 正确/错误 作为答案")
        if answer_index not in (0, 1) and answer_text in ("正确", "错误"):
            answer_index = 0 if answer_text == "正确" else 1
    elif qtype == "single":
        if len(options) < 2 or len(options) > 6:
            raise AssessmentError(422, "WRONG_BAD_OPTIONS", "单选题需提供 2~6 个选项")
        if not isinstance(answer_index, int) or isinstance(answer_index, bool) or not (0 <= answer_index < len(options)):
            raise AssessmentError(422, "WRONG_BAD_ANSWER", "单选题需选择正确的选项作为答案")
    else:
        if not answer_text:
            raise AssessmentError(422, "WRONG_BAD_ANSWER", "简答/填空题需填写参考答案")
    category = str(body.get("category") or "软件测试").strip()
    if category not in QUESTION_CATEGORIES:
        raise AssessmentError(422, "ASSESSMENT_BAD_CLASSIFICATION", f"二级分类必须是 {list(QUESTION_CATEGORIES)}")
    subcategory = str(body.get("subcategory") or QUESTION_CATEGORIES[category][0]).strip()
    if subcategory not in QUESTION_CATEGORIES[category]:
        raise AssessmentError(422, "ASSESSMENT_BAD_CLASSIFICATION",
                              f"三级知识点必须是 {QUESTION_CATEGORIES[category]}")
    difficulty = str(body.get("difficulty") or "入门").strip()
    if difficulty not in ("入门", "进阶", "高级"):
        raise AssessmentError(422, "ASSESSMENT_BAD_CLASSIFICATION", "难度必须是 入门/进阶/高级")
    stars = body.get("stars")
    if stars is None:
        stars = 0
    if not isinstance(stars, int) or isinstance(stars, bool) or not (0 <= stars <= 5):
        raise AssessmentError(422, "ASSESSMENT_BAD_STARS", "stars 必须是 0~5 的整数")
    tags = body.get("tags") or [category, subcategory]
    if isinstance(tags, str):
        tags = [x.strip() for x in re.split(r"[,，、\s]+", tags) if x.strip()]
    tags = list(dict.fromkeys([str(x).strip() for x in tags if str(x).strip()] + [category, subcategory]))[:6]
    q = {
        "bankQuestionId": None, "stem": stem, "options": options, "answerIndex": answer_index,
        "answerText": answer_text, "analysis": str(body.get("analysis") or "").strip(),
        "type": qtype, "domain": "cs", "category": category, "subcategory": subcategory,
        "difficulty": difficulty, "tags": tags, "sourceName": "手动录入", "sourceNo": None,
        "verified": False, "dedupe_key": "manual:" + storage.new_id("m"),
    }
    wid = _upsert_wrong(conn, q, my_choice=body.get("myChoice") if isinstance(body.get("myChoice"), int) else None,
                        my_answer_text=body.get("myAnswerText"), origin="manual", stars=stars, status="review",
                        user_id=user_id)
    return _wrong_view(get_wrong_row(conn, wid, user_id))


def update_wrong(conn, wrong_id: str, body: dict, user_id: str = storage.DEMO_USER_ID) -> dict:
    get_wrong_row(conn, wrong_id, user_id)
    sets, params = [], []
    if "stars" in body and body["stars"] is not None:
        stars = body["stars"]
        if not isinstance(stars, int) or isinstance(stars, bool) or not (0 <= stars <= 5):
            raise AssessmentError(422, "ASSESSMENT_BAD_STARS", "stars 必须是 0~5 的整数")
        sets.append("stars=?")
        params.append(stars)
    if "status" in body and body["status"] is not None:
        st = str(body["status"]).strip()
        if st not in WRONG_STATUS:
            raise AssessmentError(422, "ASSESSMENT_BAD_STATUS", "status 只能是 review / mastered")
        sets.append("status=?")
        params.append(st)
    if not sets:
        raise AssessmentError(422, "INVALID_REQUEST", "至少提供 stars 或 status")
    sets.append("updated_at=?")
    params.append(storage.now_iso())
    conn.execute(f"UPDATE wrong_questions SET {', '.join(sets)} WHERE wrong_id=? AND user_id=?",
                 params + [wrong_id, user_id])
    _invalidate_rec(conn, user_id)
    return _wrong_view(get_wrong_row(conn, wrong_id, user_id))


def delete_wrong(conn, wrong_id: str, user_id: str = storage.DEMO_USER_ID) -> None:
    get_wrong_row(conn, wrong_id, user_id)
    conn.execute("DELETE FROM wrong_questions WHERE wrong_id=? AND user_id=?", (wrong_id, user_id))
    _invalidate_rec(conn, user_id)


# ---------------------------------------------------------------------------
# 资源库联动
# ---------------------------------------------------------------------------

def _resource_reason(keywords: list[str], res: dict) -> str:
    hay = " ".join([res.get("title") or "", res.get("note") or "", " ".join(res.get("tags") or [])])
    hit = next((k for k in keywords if k and k in hay), None)
    if hit:
        return f"命中知识点/标签「{hit}」，可用于巩固本题相关知识。"
    return "可作为本题知识点的延伸阅读。"


def related_resources_for(keywords: list[str], limit: int = 3) -> tuple[list[dict], list[str]]:
    kws = []
    for k in keywords:
        k = str(k or "").strip()
        if k and k not in kws:
            kws.append(k)
    kws = kws[:10]
    items = resource_lib.match_public_resources(kws, limit=limit)
    if not items:
        # 尝试只用最核心的三级知识点，避免标签过多稀释
        items = resource_lib.match_public_resources(kws[:2], limit=limit)
    out = []
    for it in items:
        out.append({
            "id": it["id"], "title": it["title"], "kind": it["kind"], "url": it.get("url") or "",
            "source": it.get("source") or "", "summary": it.get("summary") or it.get("note") or "",
            "domain": it.get("domain") or "cs", "category": it.get("category") or "",
            "subcategory": it.get("subcategory") or "", "difficulty": it.get("difficulty") or "入门",
            "tags": it.get("tags") or [], "reason": _resource_reason(kws, it),
        })
    return out, kws


def wrong_resources(conn, wrong_id: str, limit: int = 3, user_id: str = storage.DEMO_USER_ID) -> dict:
    row = get_wrong_row(conn, wrong_id, user_id)
    v = _wrong_view(row)
    kws = [v["subcategory"], v["category"]] + list(v["tags"] or [])
    items, used = related_resources_for(kws, limit=max(1, min(8, int(limit))))
    return {"wrongId": wrong_id, "keywords": used, "matchedBy": "pool-keyword",
            "poolSize": resource_lib.public_pool_size(), "items": items}


def question_resources(conn, question_id: str, limit: int = 3) -> dict:
    q = get_bank_question(conn, question_id)
    if q is None:
        raise AssessmentError(404, "QUESTION_NOT_FOUND", f"题库题目 {question_id} 不存在")
    kws = [q["subcategory"], q["category"]] + list(q["tags"] or [])
    items, used = related_resources_for(kws, limit=max(1, min(8, int(limit))))
    return {"questionId": question_id, "keywords": used, "matchedBy": "pool-keyword",
            "poolSize": resource_lib.public_pool_size(), "items": items}


# ---------------------------------------------------------------------------
# AI 搜题：确定性高精度检索 + 标准答案优先 + AI 讲解（带诚实状态）
# ---------------------------------------------------------------------------

def _norm_text(s: str) -> str:
    s = str(s or "").lower().replace("\u3000", " ")
    s = re.sub(r"[（(]\s*[A-Da-d√×✓✗对错]?\s*[）)]", "", s)
    s = re.sub(r"^\s*\d+\s*[、.．]\s*", "", s)
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", s)


def _bigrams(s: str) -> set[str]:
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def _sim(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    seq = SequenceMatcher(None, a, b).ratio()
    A, B = _bigrams(a), _bigrams(b)
    dice = (2 * len(A & B) / (len(A) + len(B))) if (A or B) else 0.0
    return 0.55 * seq + 0.45 * dice


def _match_score(query_norm: str, q: dict) -> float:
    stem = _norm_text(q.get("stem") or "")
    options = [_norm_text(o) for o in (q.get("options") or [])]
    full = _norm_text((q.get("stem") or "") + " " + " ".join(q.get("options") or []))
    if not stem or not query_norm:
        return 0.0
    # 完全相等优先给 1.0（同一题干可能单选/判断都有，必须靠 exact 区分）
    if query_norm == stem or query_norm == full:
        return 1.0
    # 包含关系按长度比例给分：用户只贴题干/带「第N题：」前缀都能高置信命中，
    # 但短题干被更长的另一题包含时不会拿到 1.0，避免抢走完全相等题目的答案。
    cont = 0.0
    if len(query_norm) >= 8:
        if query_norm in stem:
            cont = max(cont, 0.86 + 0.12 * (len(query_norm) / len(stem)))
        if full and query_norm in full:
            cont = max(cont, 0.86 + 0.12 * (len(query_norm) / len(full)))
        if stem in query_norm:
            cont = max(cont, 0.88 + 0.10 * (len(stem) / len(query_norm)))
        if full and full in query_norm:
            cont = max(cont, 0.88 + 0.10 * (len(full) / len(query_norm)))
    s_stem = _sim(query_norm, stem)
    s_full = _sim(query_norm, full) if full else 0.0
    # 选项单独命中（用户只贴了选项片段的情况）权重较低
    s_opts = max((_sim(query_norm, o) for o in options if o), default=0.0)
    return max(cont, s_stem, s_full, s_opt_weight(s_opts))


def s_opt_weight(s: float) -> float:
    return s * 0.92


def _candidate_brief(q: dict, score: float) -> dict:
    return {
        "id": q["id"], "stem": q["stem"][:120] + ("…" if len(q["stem"]) > 120 else ""),
        "type": q["type"], "typeLabel": TYPE_LABELS.get(q["type"], "题目"),
        "category": q["category"], "subcategory": q["subcategory"],
        "source": q.get("source") or "", "sourceNo": q.get("sourceNo"),
        "verified": bool(q.get("verified")), "confidence": round(float(score), 3),
    }


def match_candidates(conn, query: str, limit: int = 5) -> list[tuple[dict, float]]:
    query_norm = _norm_text(query)
    if not query_norm:
        return []
    scored = []
    for q in list_bank(conn):
        sc = _match_score(query_norm, q)
        if sc > 0.35:
            scored.append((q, sc))
    scored.sort(key=lambda x: (-x[1], x[0]["id"]))
    return scored[:max(1, limit)]


def _guess_related_keywords(text: str) -> list[str]:
    low = (text or "").lower()
    hits = [k for k in RESOURCE_KEYWORDS if k.lower() in low]
    # 去重并优先较长词
    out = []
    for k in sorted(set(hits), key=lambda x: (-len(x), x)):
        if not any(k != o and k in o for o in out):
            out.append(k)
    return out[:6]


def _explain_question_cached(conn, q: dict, reference: str, verified: bool) -> tuple[dict, str]:
    """AI 讲解（带缓存）；失败回退 Mock 模板并如实标注 rule-fallback。"""
    provider = ai_mod.get_ai()
    try:
        row = conn.execute("SELECT payload_json, provider FROM question_explanations WHERE question_id=? AND provider=?",
                           (q["id"], provider.name)).fetchone()
        if row is not None:
            payload = _loads(row["payload_json"], {})
            if payload:
                return payload, provider.name
    except Exception:
        pass
    view = question_view(q)
    try:
        payload = provider.explain_question(view, reference, verified=verified)
        if not isinstance(payload, dict) or not str(payload.get("explanation") or "").strip():
            raise ai_mod.AIError("explain_question 返回内容为空")
        payload = {"explanation": str(payload["explanation"]).strip(),
                   "keyPoints": [str(x).strip() for x in (payload.get("keyPoints") or []) if str(x).strip()][:4]}
        conn.execute(
            "INSERT OR REPLACE INTO question_explanations(question_id, provider, payload_json, created_at)"
            " VALUES (?,?,?,?)", (q["id"], provider.name, storage.dumps(payload), storage.now_iso()))
        return payload, provider.name
    except Exception:
        fallback = ai_mod.MockAI().explain_question(view, reference, verified=verified)
        return fallback, "rule-fallback"


def _search_response(query: str, q: dict, score: float, conn) -> dict:
    view = question_view(q)
    verified = bool(q.get("verified"))
    is_objective = q.get("type") in OBJECTIVE_TYPES
    status = "verified" if (verified and is_objective) else ("reference" if verified else "unverified")
    ref_answer = ""
    standard_answer = None
    reference_answer = None
    if status == "verified":
        standard_answer = view["answerLabel"]
        ref_answer = standard_answer
        message = f"已命中已校验题库标准答案（匹配度 {round(score * 100)}%），答案以题库为准。"
    elif status == "reference":
        reference_answer = view["answerText"] or view["answerLabel"]
        ref_answer = reference_answer
        message = f"已命中已校验题库的参考答案/解析（匹配度 {round(score * 100)}%），本题为开放题，请对照要点作答。"
    else:
        message = (f"已命中待校验题库（匹配度 {round(score * 100)}%），但原文档未提供标准答案；"
                   "以下 AI 参考解析仅供参考，不承诺正确率，建议核对教材或咨询老师。")
    payload, explain_provider = _explain_question_cached(conn, q, ref_answer, verified)
    if not verified:
        explanation_label = "AI 参考解析（原题未附标准答案，仅供参考）"
    elif status == "reference":
        explanation_label = "AI 讲解（基于参考答案，不改变原答案）"
    else:
        explanation_label = "AI 讲解（基于题库标准答案，不改变原答案）"
    kws = [q["subcategory"], q["category"]] + list(q.get("tags") or [])
    related, used_kws = related_resources_for(kws, limit=3)
    return {
        "query": query, "status": status, "matched": True,
        "confidence": round(float(score), 3), "message": message,
        "question": view,
        "standardAnswer": standard_answer,
        "referenceAnswer": reference_answer,
        "answerLabel": standard_answer or reference_answer,
        "analysis": q.get("analysis") or "",
        "explanation": payload.get("explanation") or "",
        "explanationLabel": explanation_label,
        "explanationProvider": explain_provider,
        "keyPoints": payload.get("keyPoints") or [],
        "candidates": [],
        "relatedResources": related, "relatedKeywords": used_kws,
        "provider": "question-bank",
    }


def search_question(conn, query: str, question_id: str | None = None) -> dict:
    query = str(query or "").strip()
    if question_id:
        q = get_bank_question(conn, str(question_id).strip())
        if q is None:
            raise AssessmentError(404, "QUESTION_NOT_FOUND", f"题库题目 {question_id} 不存在")
        return _search_response(query or q["stem"], q, 1.0, conn)
    if not query:
        raise AssessmentError(422, "ASSESSMENT_EMPTY_QUERY", "请输入要搜索的题目内容")
    if len(query) > 3000:
        raise AssessmentError(422, "ASSESSMENT_QUERY_TOO_LONG", "题目内容过长（最多 3000 字）")
    scored = match_candidates(conn, query, limit=5)
    if not scored:
        kws = _guess_related_keywords(query)
        related, used = related_resources_for(kws, limit=3) if kws else ([], [])
        return {
            "query": query, "status": "not_found", "matched": False, "confidence": 0.0,
            "message": "题库暂未收录这道题，无法确认标准答案。为避免误导，不猜测答案；可查看相关知识点资源或换用题干原文搜索。",
            "question": None, "standardAnswer": None, "referenceAnswer": None, "answerLabel": None,
            "analysis": "", "explanation": "", "explanationLabel": "",
            "explanationProvider": "", "keyPoints": [], "candidates": [],
            "relatedResources": related, "relatedKeywords": used, "provider": "question-bank",
        }
    top_q, top_score = scored[0]
    second_score = scored[1][1] if len(scored) > 1 else 0.0
    # 低置信（<0.55）：题库外问题，直接 not_found 拒答，不展示容易误导的低分候选
    if top_score < AMBIGUOUS_THRESHOLD:
        kws = _guess_related_keywords(query)
        related, used = related_resources_for(kws, limit=3) if kws else ([], [])
        return {
            "query": query, "status": "not_found", "matched": False, "confidence": round(float(top_score), 3),
            "message": "题库暂未收录这道题，无法确认标准答案。为避免误导，不猜测答案；可查看相关知识点资源或换用题干原文搜索。",
            "question": None, "standardAnswer": None, "referenceAnswer": None, "answerLabel": None,
            "analysis": "", "explanation": "", "explanationLabel": "",
            "explanationProvider": "", "keyPoints": [], "candidates": [],
            "relatedResources": related, "relatedKeywords": used, "provider": "question-bank",
        }
    ambiguous = False
    if top_score >= DIRECT_THRESHOLD:
        if top_score < 0.99 and second_score >= top_score - AMBIGUITY_GAP:
            ambiguous = True
    else:
        ambiguous = True  # 0.55~0.82：展示候选请用户确认，不直接给答案
    if not ambiguous:
        return _search_response(query, top_q, top_score, conn)
    # 多候选：仅保留达到置信阈值的候选（top_score≥0.55，至少 1 条）
    cands = [c for c in scored[:3] if c[1] >= AMBIGUOUS_THRESHOLD]
    cand_brief = [_candidate_brief(q, sc) for q, sc in cands]
    kws = _guess_related_keywords(query)
    related, used = related_resources_for(kws, limit=3) if kws else ([], [])
    msg = (f"找到 {len(cand_brief)} 道相似题（最高匹配度 {round(top_score * 100)}%）。"
           "为避免答错，请确认是哪一道题后再查看标准答案。")
    return {
        "query": query, "status": "ambiguous", "matched": False,
        "confidence": round(float(top_score), 3), "message": msg,
        "question": None, "standardAnswer": None, "referenceAnswer": None, "answerLabel": None,
        "analysis": "", "explanation": "", "explanationLabel": "", "explanationProvider": "",
        "keyPoints": [], "candidates": cand_brief,
        "relatedResources": related, "relatedKeywords": used, "provider": "question-bank",
    }