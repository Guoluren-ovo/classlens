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
from . import grading as grading_mod
from . import mastery as mastery_mod
from . import resource_lib
from . import storage

SEED_PATH = Path(__file__).with_name("question_bank_seed.json")

QUESTION_CATEGORIES: dict[str, list[str]] = {
    "软件测试": ["测试基础", "白盒测试", "黑盒测试", "单元测试", "自动化测试", "性能测试"],
    "软件工程": ["软件工程基础", "软件过程模型", "可行性研究与需求", "软件设计", "编码与维护", "项目管理"],
}
TYPE_LABELS = {
    "single": "单选题", "judge": "判断题", "multi": "多选题",
    "fill": "填空题", "short": "简答题", "comprehensive": "综合题",
}
# OBJECTIVE_TYPES 保持「标准单选/判断」口径（overview 客观题计数 160 与默认盲抽池口径不变）；
# 多选/填空通过 LOCAL_OBJECTIVE_TYPES 走本地确定性判分，显式 qtype / 组卷抽屉 / 错题重做可选中。
OBJECTIVE_TYPES = ("single", "judge")
LOCAL_OBJECTIVE_TYPES = grading_mod.LOCAL_OBJECTIVE_TYPES
WRONG_STATUS = ("review", "mastered")
MASTERY_STATES = ("new", "learning", "mastered")
WRONG_ORIGINS = ("quiz", "manual", "search", "paper", "variant")
ORIGIN_LABELS = {
    "quiz": "练习自测", "manual": "手动录入", "search": "AI搜题收录",
    "paper": "试卷作答", "variant": "举一反三",
}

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

def _col(row, key, default=None):
    """兼容 sqlite3.Row / dict 的安全取列（新增迁移列在旧游标上也不报错）。"""
    try:
        keys = row.keys() if hasattr(row, "keys") else row
        if key in keys:
            v = row[key]
            return default if v is None else v
    except Exception:  # noqa: BLE001
        pass
    return default


def ensure_seeded(conn) -> None:
    """首次访问把种子题库同步到 SQLite（272 题，幂等）；只补缺不覆盖已存在题目。

    这样受控导入/审核晋升的新题（origin_kind != 'seed'）不会被误判为种子数量不符而反复触发重写。
    """
    seed = load_seed()
    if not seed:
        return
    existing = {r["question_id"] for r in conn.execute("SELECT question_id FROM question_bank")}
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(question_bank)")}
    has_ext = "answer_indices_json" in cols and "origin_kind" in cols
    now = storage.now_iso()
    for q in seed:
        if q["id"] in existing:
            continue
        base_vals = (
            q["id"], q.get("source") or "", q.get("sourceNo"), q.get("type") or "single",
            q.get("stem") or "", storage.dumps(q.get("options") or []),
            q.get("answerIndex"), q.get("answerText"), q.get("analysis") or "",
            q.get("domain") or "cs", q.get("category") or "软件测试",
            q.get("subcategory") or "测试基础", q.get("difficulty") or "入门",
            storage.dumps(q.get("tags") or []), 1 if q.get("verified") else 0,
            q.get("verifiedBy") or "source-answer", now)
        if has_ext:
            conn.execute(
                "INSERT OR IGNORE INTO question_bank(question_id, source_name, source_no, type, stem,"
                " options_json, answer_index, answer_text, analysis, domain, category, subcategory,"
                " difficulty, tags_json, verified, verified_by, created_at, answer_indices_json, origin_kind)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                base_vals + (storage.dumps(q.get("answerIndices") or []), "seed"))
        else:
            conn.execute(
                "INSERT OR IGNORE INTO question_bank(question_id, source_name, source_no, type, stem,"
                " options_json, answer_index, answer_text, analysis, domain, category, subcategory,"
                " difficulty, tags_json, verified, verified_by, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", base_vals)


def _row_to_q(row) -> dict:
    qtype = row["type"] or "single"
    ans_indices = _loads(_col(row, "answer_indices_json", "[]"), [])
    if not isinstance(ans_indices, list):
        ans_indices = []
    if qtype == "multi" and not ans_indices:
        tmp = {"type": qtype, "options": _loads(row["options_json"], []),
               "answerIndex": row["answer_index"], "answerText": row["answer_text"]}
        ans_indices = grading_mod.multi_answer_indices(tmp)
    return {
        "id": row["question_id"],
        "source": row["source_name"],
        "sourceNo": row["source_no"],
        "type": qtype,
        "stem": row["stem"],
        "options": _loads(row["options_json"], []),
        "answerIndex": row["answer_index"],
        "answerIndices": ans_indices,
        "answerText": row["answer_text"],
        "analysis": row["analysis"] or "",
        "domain": row["domain"],
        "category": row["category"],
        "subcategory": row["subcategory"],
        "difficulty": row["difficulty"],
        "tags": _loads(row["tags_json"], []),
        "verified": bool(row["verified"]),
        "verifiedBy": row["verified_by"],
        "originKind": _col(row, "origin_kind", "seed") or "seed",
    }


def _answer_key(q: dict) -> str | None:
    if q.get("type") == "multi":
        idxs = grading_mod.multi_answer_indices(q)
        return grading_mod.letter_list(idxs) if idxs else None
    idx = q.get("answerIndex")
    opts = q.get("options") or []
    if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(opts):
        if q.get("type") == "judge":
            return "正确" if idx == 0 else "错误"
        return grading_mod.LETTERS[idx] if idx < len(grading_mod.LETTERS) else str(idx + 1)
    return None


def _answer_label(q: dict) -> str:
    if q.get("type") == "multi":
        idxs = grading_mod.multi_answer_indices(q)
        opts = q.get("options") or []
        parts = []
        for i in idxs:
            if 0 <= i < len(opts):
                parts.append(f"{grading_mod.LETTERS[i]}．{opts[i]}" if i < len(grading_mod.LETTERS) else str(opts[i]))
        return "、".join(parts) or (q.get("answerText") or "")
    key = _answer_key(q)
    opts = q.get("options") or []
    idx = q.get("answerIndex")
    if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(opts):
        if q.get("type") == "judge":
            return opts[idx]
        return f"{grading_mod.LETTERS[idx]}．{opts[idx]}" if idx < len(grading_mod.LETTERS) else str(opts[idx])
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
        "answerIndices": list(q.get("answerIndices") or (grading_mod.multi_answer_indices(q) if q.get("type") == "multi" else [])),
        "answerKey": key, "answerLabel": label if q.get("verified") else None,
        "answerText": ans_text if q.get("verified") else None,
        "analysis": q.get("analysis") or "",
        "domain": q.get("domain") or "cs", "category": q.get("category") or "软件测试",
        "subcategory": q.get("subcategory") or "测试基础",
        "difficulty": q.get("difficulty") or "入门",
        "tags": q.get("tags") or [],
        "verified": bool(q.get("verified")), "verifiedBy": q.get("verifiedBy") or "pending",
        "originKind": q.get("originKind") or "seed",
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
                  for t in ("single", "judge", "multi", "fill", "short", "comprehensive") if types.get(t)],
        "difficulties": [{"name": d, "count": diffs[d]} for d in ("入门", "进阶", "高级") if diffs.get(d)],
        "sources": [{"source": s, "count": sources[s]} for s in sources],
    }


def _wrong_stats(conn, user_id: str = storage.DEMO_USER_ID) -> dict:
    rows = conn.execute("SELECT status, stars, mastery_state, next_review_at FROM wrong_questions WHERE user_id=?",
                        (user_id,)).fetchall()
    by_stars = [{"stars": i, "count": 0} for i in range(6)]
    review = mastered = new_cnt = learning = due = 0
    for r in rows:
        ms = _col(r, "mastery_state", None) or ("mastered" if r["status"] == "mastered" else "new")
        if r["status"] == "mastered" or ms == "mastered":
            mastered += 1
        else:
            review += 1
            if ms == "learning":
                learning += 1
            else:
                new_cnt += 1
            if mastery_mod.is_due(_col(r, "next_review_at")):
                due += 1
        st = r["stars"] if isinstance(r["stars"], int) and 0 <= r["stars"] <= 5 else 0
        by_stars[st]["count"] += 1
    return {"total": len(rows), "review": review, "mastered": mastered, "byStars": by_stars,
            "new": new_cnt, "learning": learning, "dueToday": due,
            "masteryThreshold": mastery_mod.MASTERY_THRESHOLD}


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

def _answer_format(qtype: str) -> str:
    if qtype == "multi":
        return "multi"
    if qtype in ("single", "judge"):
        return "single"
    return "text"


def _grading_policy_label(qtype: str) -> str:
    if qtype in ("single", "judge"):
        return "本地规则判分"
    if qtype == "multi":
        return "本地规则判分（全对得分）"
    if qtype == "fill":
        return "本地比对＋语义核验（可改判）"
    return "AI 语义核验 / 人工自评（可改判）"


def _sanitize_quiz_question(q: dict, number: int) -> dict:
    qtype = q.get("type") or "single"
    return {
        "id": q.get("id") or f"q_{number:02d}",
        "stem": q.get("stem") or "",
        "options": q.get("options") or [],
        "type": qtype,
        "typeLabel": TYPE_LABELS.get(qtype, "题目"),
        "domain": q.get("domain") or "cs",
        "category": q.get("category") or "软件测试",
        "subcategory": q.get("subcategory") or "测试基础",
        "difficulty": q.get("difficulty") or "入门",
        "tags": q.get("tags") or [],
        "source": q.get("sourceName") or q.get("source") or "题库",
        "sourceNo": q.get("sourceNo"),
        "verified": bool(q.get("verified", True)),
        "wrongId": q.get("wrongId"),
        "answerFormat": _answer_format(qtype),
        "gradingPolicy": _grading_policy_label(qtype),
    }


def _multi_from_wrong_row(r) -> list[int]:
    tmp = {"type": "multi", "options": _loads(r["options_json"], []),
           "answerIndices": _loads(_col(r, "answer_indices_json", "[]"), []),
           "answerIndex": r["answer_index"], "answerText": r["answer_text"]}
    return grading_mod.multi_answer_indices(tmp)


def _wrong_row_redoable(r, include_text: bool = True) -> bool:
    qt = r["qtype"] or "single"
    opts = _loads(r["options_json"], [])
    if qt == "judge" and not opts:
        opts = ["正确", "错误"]
    if qt in ("single", "judge"):
        return isinstance(r["answer_index"], int) and not isinstance(r["answer_index"], bool) and len(opts) >= 2
    if qt == "multi":
        return len(opts) >= 2 and bool(_multi_from_wrong_row(r))
    if qt in ("fill", "short", "comprehensive"):
        return include_text and bool((r["answer_text"] or "").strip())
    return False


def _wrong_row_to_practice_q(r, number: int) -> dict:
    qt = r["qtype"] or "single"
    opts = _loads(r["options_json"], [])
    if qt == "judge" and not opts:
        opts = ["正确", "错误"]
    return {
        "id": f"q_{number:02d}",
        "stem": r["stem"], "options": opts,
        "answerIndex": r["answer_index"] if isinstance(r["answer_index"], int) else None,
        "answerIndices": _multi_from_wrong_row(r) if qt == "multi" else [],
        "answerText": r["answer_text"],
        "analysis": r["analysis"] or "",
        "type": qt,
        "domain": r["domain"], "category": r["category"], "subcategory": r["subcategory"],
        "difficulty": r["difficulty"], "tags": _loads(r["tags_json"], []),
        "sourceName": r["source_name"] or "错题本", "sourceNo": r["source_no"],
        "verified": bool(r["verified"]), "bankQuestionId": r["question_id"],
        "wrongId": r["wrong_id"], "origin": "wrong",
        "lessonId": _col(r, "lesson_id"), "sourceSentenceId": _col(r, "source_sentence_id"),
    }


def _bank_q_practiceable(q: dict, qtype: str | None) -> bool:
    if not q.get("verified"):
        return False
    qt = q.get("type") or "single"
    opts = q.get("options") or []
    if qtype:
        if qt != qtype:
            return False
        if qt in ("single", "judge"):
            return isinstance(q.get("answerIndex"), int) and len(opts) >= 2
        if qt == "multi":
            return len(opts) >= 2 and bool(grading_mod.multi_answer_indices(q))
        if qt == "fill":
            return bool(str(q.get("answerText") or "").strip())
        return False
    # 未指定题型时维持「已校验单选/判断」高确定性盲抽池口径
    return qt in OBJECTIVE_TYPES and isinstance(q.get("answerIndex"), int) and len(opts) >= 2


def create_practice(conn, req: dict, user_id: str = storage.DEMO_USER_ID) -> dict:
    mode = (req.get("mode") or "bank").strip().lower()
    if mode not in ("bank", "wrong", "due"):
        raise AssessmentError(422, "ASSESSMENT_BAD_MODE", "mode 只能是 bank / wrong / due")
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
    qtype_req = str(req.get("qtype") or req.get("type") or "").strip()
    if qtype_req and qtype_req not in ("single", "judge", "multi", "fill"):
        raise AssessmentError(422, "ASSESSMENT_BAD_TYPE", "练习题型仅支持 single / judge / multi / fill；开放题可在错题重做或试卷中进行")
    include_text = (req.get("includeText") is not False)

    if mode in ("wrong", "due"):
        ensure_seeded(conn)
        rows = conn.execute("SELECT * FROM wrong_questions WHERE user_id=? ORDER BY stars DESC, updated_at DESC",
                            (user_id,)).fetchall()
        want_ids = [str(x) for x in (req.get("wrongIds") or []) if str(x).strip()]
        picked_rows = []
        for r in rows:
            if want_ids and r["wrong_id"] not in want_ids:
                continue
            if mode == "wrong" and not want_ids and r["status"] != "review":
                continue
            if mode == "due":
                if r["status"] == "mastered":
                    continue
                if not mastery_mod.is_due(_col(r, "next_review_at")):
                    continue
            if not _wrong_row_redoable(r, include_text=include_text):
                continue
            picked_rows.append(r)
        if mode == "due":
            # 按最早到期排序（同刻再按星级降序），不随机打散到期顺序
            picked_rows.sort(key=lambda r: (str(_col(r, "next_review_at") or ""), -int(r["stars"] or 0), r["wrong_id"]))
            picked_rows = picked_rows[:count]
            if not picked_rows:
                raise AssessmentError(422, "NO_DUE_QUESTIONS", "今日到期的错题已全部复习完成，暂无到期题目")
        else:
            if want_ids:
                order = {wid: i for i, wid in enumerate(want_ids)}
                picked_rows.sort(key=lambda r: order.get(r["wrong_id"], 999))
            if len(picked_rows) > count:
                picked_rows = picked_rows[:count] if want_ids else rng.sample(picked_rows, count)
            if not picked_rows:
                raise AssessmentError(422, "NO_WRONG_QUESTIONS",
                                      "错题本里还没有可重做的错题，请先在测评中答题、导入题目或手动录入错题")
        for r in picked_rows:
            questions.append(_wrong_row_to_practice_q(r, len(questions) + 1))
    else:
        questions_all = list_bank(conn)
        pool = [q for q in questions_all if _bank_q_practiceable(q, qtype_req or None)]
        want_qids = [str(x) for x in (req.get("questionIds") or []) if str(x).strip()]
        if want_qids:
            by_id = {q["id"]: q for q in pool}
            missing = [x for x in want_qids if x not in by_id]
            if missing:
                raise AssessmentError(422, "ASSESSMENT_BAD_QUESTION",
                                      f"题目不在已校验可判分题库中（或题型与筛选不符）: {missing[0]}")
            selected = [by_id[x] for x in want_qids][:count]
        else:
            domain = (req.get("domain") or "").strip()
            category = (req.get("category") or "").strip()
            subcategory = (req.get("subcategory") or "").strip()
            difficulty = (req.get("difficulty") or "").strip()
            filtered = [q for q in pool
                        if (not domain or q["domain"] == domain)
                        and (not category or q["category"] == category)
                        and (not subcategory or q["subcategory"] == subcategory)
                        and (not difficulty or q["difficulty"] == difficulty)]
            if not filtered:
                raise AssessmentError(422, "NO_QUESTIONS", "当前筛选条件下暂无可用题目，请放宽条件或切换题型重试")
            selected = rng.sample(filtered, min(count, len(filtered)))
        for q in selected:
            qt = q.get("type") or "single"
            questions.append({
                "id": f"q_{len(questions) + 1:02d}",
                "stem": q["stem"], "options": q["options"], "answerIndex": q["answerIndex"],
                "answerIndices": list(q.get("answerIndices") or (grading_mod.multi_answer_indices(q) if qt == "multi" else [])),
                "answerText": q.get("answerText"),
                "analysis": q["analysis"], "type": qt, "domain": q["domain"],
                "category": q["category"], "subcategory": q["subcategory"],
                "difficulty": q["difficulty"], "tags": q["tags"],
                "sourceName": q["source"], "sourceNo": q["sourceNo"],
                "verified": bool(q["verified"]), "bankQuestionId": q["id"],
                "origin": "bank",
            })

    quiz_id = storage.new_id("qz")
    created = storage.now_iso()
    provider_tag = "question-bank" if mode == "bank" else "wrong-book"
    conn.execute(
        "INSERT INTO quizzes(quiz_id, lesson_id, kind, plan_id, provider, questions_json, user_id, created_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (quiz_id, "assessment", "assessment", None, provider_tag,
         storage.dumps(questions), user_id, created))
    return {
        "quizId": quiz_id, "lessonId": "assessment", "kind": "assessment",
        "mode": mode, "provider": provider_tag, "createdAt": created,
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


def _upsert_wrong(conn, q: dict, *, my_choice=None, my_answer_text=None, my_choices=None,
                  answer_indices=None, origin: str = "quiz", source_ref: str = "",
                  stars: int | None = None, status: str | None = None,
                  increment_wrong: bool = True, lesson_id: str | None = None,
                  source_sentence_id: str | None = None, source_start_ms: int | None = None,
                  source_page_no: int | None = None,
                  user_id: str = storage.DEMO_USER_ID) -> str:
    now = storage.now_iso()
    _invalidate_rec(conn, user_id)
    raw_dedupe = q.get("dedupe_key") or _wrong_dedupe_key_from_q(q)
    dedupe = _scope_dedupe(user_id, raw_dedupe)
    row = conn.execute("SELECT * FROM wrong_questions WHERE dedupe_key=? AND user_id=?",
                       (dedupe, user_id)).fetchone()
    qtype = q.get("type") or q.get("qtype") or "single"
    options = list(q.get("options") or [])
    if qtype == "judge" and not options:
        options = ["正确", "错误"]
    answer_index = q.get("answerIndex") if isinstance(q.get("answerIndex"), int) and not isinstance(q.get("answerIndex"), bool) else None
    answer_text = q.get("answerText")
    analysis = q.get("analysis") or ""
    if qtype == "multi":
        ai_list = list(answer_indices) if answer_indices is not None else grading_mod.multi_answer_indices(dict(q, options=options))
    else:
        ai_list = []
    q_lesson = lesson_id or q.get("lessonId") or None
    if q_lesson in ("assessment", ""):
        q_lesson = None
    q_sid = source_sentence_id or q.get("sourceSentenceId") or q.get("sentenceId") or None
    q_start = source_start_ms if source_start_ms is not None else q.get("sourceStartMs")
    q_page = source_page_no if source_page_no is not None else q.get("pageNo")
    if q_page is not None and not isinstance(q_page, int):
        try:
            q_page = int(q_page)
        except (TypeError, ValueError):
            q_page = None
    my_choices_json = storage.dumps(my_choices) if my_choices is not None else None

    if row is not None:
        vals = {
            "my_choice": my_choice if my_choice is not None else row["my_choice"],
            "my_answer_text": my_answer_text if my_answer_text is not None else row["my_answer_text"],
            "answer_index": answer_index if answer_index is not None else row["answer_index"],
            "answer_text": answer_text if answer_text is not None else row["answer_text"],
            "analysis": analysis if analysis else row["analysis"],
            "stars": row["stars"] if stars is None else max(0, min(5, int(stars))),
            "status": row["status"] if status is None else status,
            "wrong_count": int(row["wrong_count"] or 0) + (1 if increment_wrong else 0),
            "origin": row["origin"] if origin == "quiz" else (origin if origin in WRONG_ORIGINS else row["origin"]),
            "source_ref": source_ref or row["source_ref"],
            "qtype": qtype if qtype else row["qtype"],
            "updated_at": now,
        }
        if my_choices_json is not None:
            vals["my_choices_json"] = my_choices_json
        if ai_list:
            vals["answer_indices_json"] = storage.dumps(ai_list)
        for col_name, col_val in (("lesson_id", q_lesson), ("source_sentence_id", q_sid),
                                  ("source_start_ms", q_start), ("source_page_no", q_page)):
            if col_val is not None:
                vals[col_name] = col_val
        sets = ", ".join(f"{k}=?" for k in vals)
        conn.execute(f"UPDATE wrong_questions SET {sets} WHERE wrong_id=? AND user_id=?",
                     list(vals.values()) + [row["wrong_id"], user_id])
        return row["wrong_id"]

    vals = {
        "wrong_id": "wq_" + hashlib.sha1(dedupe.encode("utf-8")).hexdigest()[:14],
        "dedupe_key": dedupe,
        "user_id": user_id,
        "question_id": q.get("bankQuestionId") or q.get("questionId") or q.get("question_id"),
        "qtype": qtype,
        "stem": q.get("stem") or "",
        "options_json": storage.dumps(options),
        "answer_index": answer_index,
        "answer_text": answer_text,
        "my_choice": my_choice,
        "my_answer_text": my_answer_text,
        "analysis": analysis,
        "domain": q.get("domain") or "cs",
        "category": q.get("category") or "软件测试",
        "subcategory": q.get("subcategory") or "测试基础",
        "difficulty": q.get("difficulty") or "入门",
        "tags_json": storage.dumps(q.get("tags") or []),
        "stars": max(0, min(5, int(stars))) if stars is not None else 0,
        "status": status if status in WRONG_STATUS else "review",
        "wrong_count": 1,
        "origin": origin if origin in WRONG_ORIGINS else "quiz",
        "source_name": q.get("sourceName") or q.get("source") or "",
        "source_no": q.get("sourceNo"),
        "verified": 1 if q.get("verified", True) else 0,
        "source_ref": source_ref,
        "created_at": now,
        "updated_at": now,
        "mastery_prob": 0.0,
        "mastery_state": "new",
        "attempts_count": 0,
        "correct_attempts": 0,
        "correct_streak": 0,
        "review_stage": 0,
        "next_review_at": now,
        "last_reviewed_at": None,
        "mastery_overridden": 0,
        "my_choices_json": my_choices_json or "[]",
        "answer_indices_json": storage.dumps(ai_list),
        "lesson_id": q_lesson,
        "source_sentence_id": q_sid,
        "source_start_ms": q_start if isinstance(q_start, int) else None,
        "source_page_no": q_page if isinstance(q_page, int) else None,
        "recent_results_json": "[]",
    }
    cols = list(vals.keys())
    conn.execute(
        f"INSERT INTO wrong_questions({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
        [vals[c] for c in cols])
    return vals["wrong_id"]


def _results_mastery(results: list[dict]) -> dict:
    n = len(results)
    c = sum(int(r["ok"]) for r in results)
    streak = 0
    for r in reversed(results):
        if r["ok"]:
            streak += 1
        else:
            break
    prob = mastery_mod.compute_mastery_prob(n, c, streak)
    state = mastery_mod.state_of(prob, n)
    stage = 0
    interval = mastery_mod.EBBINGHAUS_DAYS[0]
    for r in results:
        stage, interval = mastery_mod.stage_after(bool(r["ok"]), stage)
    interval = mastery_mod.EBBINGHAUS_DAYS[stage]
    return {
        "n": n, "c": c, "streak": streak, "prob": prob, "state": state,
        "status": "mastered" if state == "mastered" else "review",
        "stage": stage, "interval": interval,
    }


def _apply_attempt_to_wrong(conn, wrong_id: str, user_id: str, *, ok: bool, attempt_key: str,
                            source_tag: str = "quiz", my_choice=None, my_answer_text=None,
                            my_choices=None, wrong_count_delta: int = 0) -> dict:
    row = conn.execute("SELECT * FROM wrong_questions WHERE wrong_id=? AND user_id=?",
                       (wrong_id, user_id)).fetchone()
    if row is None:
        raise AssessmentError(404, "WRONG_NOT_FOUND", f"错题 {wrong_id} 不存在")
    results = [r for r in _loads(_col(row, "recent_results_json", "[]"), []) if isinstance(r, dict) and r.get("k") != attempt_key]
    results.append({"k": attempt_key, "ok": 1 if ok else 0})
    results = results[-50:]
    m = _results_mastery(results)
    now_dt = mastery_mod.now_dt()
    now_s = now_dt.isoformat(timespec="seconds")
    next_s = mastery_mod.due_iso(m["interval"], now_dt)
    new_wc = max(0, int(row["wrong_count"] or 0) + int(wrong_count_delta))
    sets = {
        "mastery_prob": m["prob"], "mastery_state": m["state"], "status": m["status"],
        "attempts_count": m["n"], "correct_attempts": m["c"], "correct_streak": m["streak"],
        "review_stage": m["stage"], "last_reviewed_at": now_s, "next_review_at": next_s,
        "recent_results_json": storage.dumps(results), "mastery_overridden": 0,
        "wrong_count": new_wc, "updated_at": now_s,
    }
    if my_choice is not None:
        sets["my_choice"] = my_choice
    if my_answer_text is not None:
        sets["my_answer_text"] = my_answer_text
    if my_choices is not None:
        sets["my_choices_json"] = storage.dumps(my_choices)
    conn.execute(f"UPDATE wrong_questions SET {', '.join(f'{k}=?' for k in sets)} WHERE wrong_id=? AND user_id=?",
                 list(sets.values()) + [wrong_id, user_id])
    conn.execute(
        "INSERT INTO review_events(user_id, target_kind, target_id, result, rating, next_interval_days,"
        " next_review_at, source, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (user_id, "wrong", wrong_id, "correct" if ok else "wrong", 1 if ok else 0,
         m["interval"], next_s, f"{source_tag}:{attempt_key}", now_s))
    _invalidate_rec(conn, user_id)
    return m


def _lesson_sentence_lookup(conn, lesson_id: str | None) -> dict[str, dict]:
    if not lesson_id or lesson_id in ("assessment", "paper"):
        return {}
    try:
        row = conn.execute(
            "SELECT result_json FROM jobs WHERE lesson_id=? AND status='done' AND result_json IS NOT NULL"
            " ORDER BY created_at DESC, rowid DESC LIMIT 1", (lesson_id,)).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT result_json FROM jobs WHERE lesson_id=? AND status='done' AND result_json IS NOT NULL"
                " ORDER BY rowid DESC LIMIT 1", (lesson_id,)).fetchone()
        if row is None or not row["result_json"]:
            return {}
        data = json.loads(row["result_json"])
        out = {}
        for s in (data.get("sentences") or []):
            if isinstance(s, dict) and s.get("id"):
                out[s["id"]] = s
        return out
    except Exception:  # noqa: BLE001
        return {}


def sync_quiz_result(conn, quiz_id: str, questions: list[dict], chosen: dict[str, int],
                     per_question: list[dict], user_id: str = storage.DEMO_USER_ID,
                     graded: dict[str, dict] | None = None,
                     submitted_qids: set[str] | None = None) -> None:
    """测验提交后自动维护错题本与掌握度（重要度 stars 绝不动；答对一次不直接毕业）。

    - 答错：收录进错题本（新收录 `attempts_count=0`、`mastery_state='new'` 立即到期可复习；已有错题累加 wrong_count 并记一次练习）；
    - 答对：若错题本已有该题，记一次掌握度练习（按概率阈值决定 learning/mastered），不进新错题；
    - 把错题掌握结果回填到 `per_question` 对应项（`wrongId`/`masteryProb`/`masteryState`/`masteryStateLabel`）。
    """
    _invalidate_rec(conn, user_id)
    now = storage.now_iso()
    qrow = conn.execute("SELECT lesson_id, kind FROM quizzes WHERE quiz_id=?", (quiz_id,)).fetchone()
    quiz_lesson_id = qrow["lesson_id"] if qrow and qrow["lesson_id"] not in (None, "", "assessment", "paper") else None
    sents_by_id = _lesson_sentence_lookup(conn, quiz_lesson_id) if quiz_lesson_id else {}

    by_qid = {q.get("id"): q for q in questions}
    pq_by_id = {p.get("questionId"): p for p in per_question if p.get("questionId")}
    if submitted_qids is None:
        if graded is not None:
            submitted_qids = set(graded.keys())
        else:
            submitted_qids = set(chosen.keys())

    for q in questions:
        qid = q.get("id")
        if qid not in submitted_qids:
            continue
        g = None
        if graded and qid in graded:
            g = graded[qid]
        else:
            pq = pq_by_id.get(qid) or {}
            ch = chosen.get(qid)
            if pq.get("submitted") is False:
                continue
            g = grading_mod.grade_answer(q, choice=ch, allow_ai=False)
        correct = bool(g.get("correct"))
        qtype = q.get("type") or "single"

        raw_dedupe = _wrong_dedupe_key_from_q(q)
        dedupe = _scope_dedupe(user_id, raw_dedupe)
        target_row = None
        if q.get("wrongId"):
            target_row = conn.execute("SELECT * FROM wrong_questions WHERE wrong_id=? AND user_id=?",
                                      (q["wrongId"], user_id)).fetchone()
            if target_row is not None:
                q = dict(q, dedupe_key=target_row["dedupe_key"])
                dedupe = target_row["dedupe_key"]
        if target_row is None:
            target_row = conn.execute("SELECT * FROM wrong_questions WHERE dedupe_key=? AND user_id=?",
                                      (dedupe, user_id)).fetchone()

        lesson_id = q.get("lessonId") or quiz_lesson_id
        sid = q.get("sourceSentenceId") or q.get("sentenceId")
        if not sid and isinstance(q.get("citations"), list) and q["citations"]:
            c0 = q["citations"][0]
            sid = c0.get("sentenceId") if isinstance(c0, dict) else str(c0)
        start_ms = q.get("sourceStartMs")
        page_no = q.get("pageNo") or q.get("sourcePageNo")
        if sid and sid in sents_by_id:
            sinfo = sents_by_id[sid]
            if start_ms is None and isinstance(sinfo.get("startMs"), int):
                start_ms = sinfo["startMs"]
            if not page_no and isinstance(sinfo.get("pageNo"), int):
                page_no = sinfo["pageNo"]
        if not lesson_id and q.get("origin") == "wrong" and target_row is not None:
            lesson_id = _col(target_row, "lesson_id")
            sid = sid or _col(target_row, "source_sentence_id")

        my_choice = g.get("myChoice")
        my_choices = g.get("myChoices") or []
        my_atxt = g.get("myAnswerText")
        origin_tag = q.get("sourceOrigin") or ("variant" if q.get("origin") == "variant" else ("paper" if q.get("origin") == "paper" else "quiz"))

        if correct:
            if target_row is not None:
                wid = target_row["wrong_id"]
                _apply_attempt_to_wrong(conn, wid, user_id, ok=True, attempt_key=f"{quiz_id}:{qid}",
                                        source_tag="paper" if origin_tag == "paper" else "quiz",
                                        my_choice=my_choice, my_answer_text=my_atxt, my_choices=my_choices)
                was_attempt = 1
            else:
                wid = None
                was_attempt = 0
        else:
            existed = target_row is not None
            wid = _upsert_wrong(
                conn, q, my_choice=my_choice, my_answer_text=my_atxt, my_choices=my_choices,
                answer_indices=q.get("answerIndices"), origin=origin_tag,
                source_ref=f"{quiz_id}:{qid}", increment_wrong=True,
                lesson_id=lesson_id, source_sentence_id=sid, source_start_ms=start_ms,
                source_page_no=page_no, user_id=user_id)
            if existed:
                _apply_attempt_to_wrong(conn, wid, user_id, ok=False, attempt_key=f"{quiz_id}:{qid}",
                                        source_tag="paper" if origin_tag == "paper" else "quiz",
                                        my_choice=my_choice, my_answer_text=my_atxt, my_choices=my_choices)
                was_attempt = 1
            else:
                # 新收录错题：初始化即到期（今日复习可见），尚未做过复习练习（attempts_count=0 → 待复习 new）
                conn.execute("UPDATE wrong_questions SET next_review_at=?, updated_at=? WHERE wrong_id=?",
                             (now, now, wid))
                was_attempt = 0

        pq = pq_by_id.get(qid)
        wrow_after = conn.execute("SELECT * FROM wrong_questions WHERE wrong_id=? AND user_id=?",
                                  (wid, user_id)).fetchone() if wid else None
        ms_state = (_col(wrow_after, "mastery_state", "new") if wrow_after is not None else None)
        ms_prob = float(_col(wrow_after, "mastery_prob", 0.0) or 0.0) if wrow_after is not None else None
        if pq is not None:
            if wid:
                pq["wrongId"] = wid
            if ms_state:
                pq["masteryState"] = ms_state
                pq["masteryStateLabel"] = mastery_mod.STATE_LABELS.get(ms_state, ms_state)
                pq["masteryProb"] = round(ms_prob or 0.0, 3)

        # 持久化单题判分明细（供改判幂等回滚/重算与成绩回顾）
        payload = {"choice": my_choice, "choices": my_choices, "text": my_atxt, "origin": origin_tag}
        conn.execute(
            "INSERT OR REPLACE INTO quiz_item_grades(quiz_id, question_id, correct, grading_mode, ai_judged,"
            " user_answer_text, judge_note, overridden, override_reason, submission_id, updated_at,"
            " wrong_id, was_attempt, payload_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (quiz_id, qid, 1 if correct else 0, str(g.get("gradingMode") or "deterministic"),
             1 if g.get("aiJudged") else 0, str(g.get("userAnswerLabel") or ""),
             str(g.get("judgeNote") or ""), 0, "",
             int(time.time() * 1000), storage.now_iso(),
             wid, was_attempt, storage.dumps(payload)))


def _per_question_from_answers(questions: list[dict], answers_raw: list[dict]) -> list[dict]:
    """兼容旧提交（未存 per_question_json 的历史数据）重建判分明细。"""
    by_qid = {}
    for a in answers_raw or []:
        if isinstance(a, dict) and a.get("questionId"):
            by_qid[a["questionId"]] = a
    per = []
    for q in questions:
        a = by_qid.get(q["id"])
        ans_idx = q.get("answerIndex") if isinstance(q.get("answerIndex"), int) else -1
        if a is None:
            per.append({"questionId": q["id"], "correct": False, "answerIndex": ans_idx,
                        "analysis": q.get("analysis") or "", "gradingMode": "deterministic",
                        "submitted": False})
            continue
        g = grading_mod.grade_answer(q, choice=a.get("choice"), choices=a.get("choices"),
                                     text=a.get("text"), allow_ai=False)
        per.append({
            "questionId": q["id"], "correct": bool(g["correct"]), "answerIndex": ans_idx,
            "analysis": q.get("analysis") or "", "stem": q.get("stem"), "options": q.get("options"),
            "answerText": q.get("answerText"), "answerLabel": g.get("answerLabel"),
            "gradingMode": g.get("gradingMode"), "aiJudged": bool(g.get("aiJudged")),
            "judgeNote": g.get("judgeNote"), "userAnswerLabel": g.get("userAnswerLabel"),
            "submitted": True,
        })
    return per


def get_latest_quiz_result(conn, quiz_id: str, user_id: str = storage.DEMO_USER_ID) -> dict:
    qrow = conn.execute("SELECT * FROM quizzes WHERE quiz_id=?", (quiz_id,)).fetchone()
    if qrow is None:
        raise AssessmentError(404, "QUIZ_NOT_FOUND", f"测验 {quiz_id} 不存在")
    quiz_uid = qrow["user_id"] if qrow["user_id"] else storage.DEMO_USER_ID
    if quiz_uid != user_id:
        meta = storage.loads(qrow["meta_json"], {}) if "meta_json" in qrow.keys() else {}
        is_shared_auto = (
            qrow["kind"] == "practice"
            and not ("plan_id" in qrow.keys() and qrow["plan_id"])
            and quiz_uid == storage.DEMO_USER_ID
            and isinstance(meta, dict) and bool(meta.get("version") or meta.get("fingerprint"))
        )
        if not is_shared_auto:
            raise AssessmentError(403, "QUIZ_FORBIDDEN", "无权查看其他账号的测验")
        # 共享自动自测：解析为当前用户已物化的个人副本；尚未作答返回 404 而不是越权 403
        owned_qid = None
        for r in conn.execute(
                "SELECT quiz_id, meta_json FROM quizzes WHERE lesson_id=? AND user_id=? AND kind='practice' "
                "ORDER BY created_at, rowid", (qrow["lesson_id"], user_id)).fetchall():
            m = storage.loads(r["meta_json"], {})
            if isinstance(m, dict) and m.get("sharedFrom") == quiz_id:
                owned_qid = r["quiz_id"]
                break
        if not owned_qid:
            raise AssessmentError(404, "RESULT_NOT_FOUND", "该测验尚未提交作答")
        quiz_id = owned_qid
        qrow = conn.execute("SELECT * FROM quizzes WHERE quiz_id=?", (quiz_id,)).fetchone()
    arow = conn.execute("SELECT * FROM quiz_answers WHERE quiz_id=? ORDER BY id DESC, rowid DESC LIMIT 1",
                        (quiz_id,)).fetchone()
    if arow is None:
        raise AssessmentError(404, "RESULT_NOT_FOUND", "该测验尚未提交作答")
    questions = storage.loads(qrow["questions_json"])
    per = _loads(_col(arow, "per_question_json", "[]"), [])
    if not per:
        per = _per_question_from_answers(questions, _loads(arow["answers_json"], []))
    by_qid = {q["id"]: q for q in questions}
    gmap = {r["question_id"]: r for r in conn.execute("SELECT * FROM quiz_item_grades WHERE quiz_id=?", (quiz_id,)).fetchall()}
    out_per = []
    for item in per:
        it = dict(item)
        qid = it.get("questionId")
        q = by_qid.get(qid, {})
        it["answerIndex"] = q.get("answerIndex") if isinstance(q.get("answerIndex"), int) else -1
        it["analysis"] = it.get("analysis") or q.get("analysis") or ""
        gr = gmap.get(qid)
        if gr is not None:
            it["correct"] = bool(gr["correct"])
            it["gradingMode"] = gr["grading_mode"]
            it["aiJudged"] = bool(gr["ai_judged"])
            if gr["judge_note"]:
                it["judgeNote"] = gr["judge_note"]
            if gr["user_answer_text"]:
                it["userAnswerLabel"] = gr["user_answer_text"]
            if gr["wrong_id"]:
                it["wrongId"] = gr["wrong_id"]
            it["overridden"] = bool(gr["overridden"])
            if gr["override_reason"]:
                it["overrideReason"] = gr["override_reason"]
        out_per.append(it)
    score = sum(1 for it in out_per if it.get("correct"))
    return {"quizId": quiz_id, "score": score, "total": len(questions), "perQuestion": out_per}


def regrade_quiz_item(conn, quiz_id: str, question_id: str, correct: bool, reason: str = "",
                      user_id: str = storage.DEMO_USER_ID) -> dict:
    """人工改判（申诉）：幂等更新该题判分、测验得分与错题掌握记录，不会重复累加次数。"""
    result = get_latest_quiz_result(conn, quiz_id, user_id)  # 同时完成存在性与归属校验（共享自测会解析为个人副本）
    quiz_id = result["quizId"]
    qrow = conn.execute("SELECT * FROM quizzes WHERE quiz_id=?", (quiz_id,)).fetchone()
    questions = storage.loads(qrow["questions_json"])
    q = next((x for x in questions if x.get("id") == question_id), None)
    if q is None:
        raise AssessmentError(404, "QUESTION_NOT_FOUND", f"题目 {question_id} 不属于该测验")

    old_result_item = next((x for x in result["perQuestion"] if x.get("questionId") == question_id), None)
    old_correct = bool(old_result_item["correct"]) if old_result_item else False
    grow = conn.execute("SELECT * FROM quiz_item_grades WHERE quiz_id=? AND question_id=?",
                        (quiz_id, question_id)).fetchone()
    payload = _loads(_col(grow, "payload_json", "{}"), {}) if grow is not None else {}
    if not isinstance(payload, dict):
        payload = {}
    old_wid = (grow["wrong_id"] if grow is not None else None) or (old_result_item or {}).get("wrongId")
    was_attempt = int(_col(grow, "was_attempt", 0) or 0) if grow is not None else 0
    note = str(reason or "").strip() or "用户人工核对后改判"

    attempt_key = f"{quiz_id}:{question_id}"
    my_choice = payload.get("choice") if isinstance(payload.get("choice"), int) else None
    my_choices = payload.get("choices") if isinstance(payload.get("choices"), list) else []
    my_atxt = payload.get("text") if isinstance(payload.get("text"), str) else None

    if old_correct != bool(correct):
        wid = old_wid
        if correct:
            # 原判错 → 改判对：wrong_count 扣减 1（不低于 0），并将本次作答结果更新为对
            if wid:
                wrow = conn.execute("SELECT * FROM wrong_questions WHERE wrong_id=? AND user_id=?",
                                    (wid, user_id)).fetchone()
                if wrow is None:
                    wid = None
            if wid:
                m = _apply_attempt_to_wrong(conn, wid, user_id, ok=True, attempt_key=attempt_key,
                                            source_tag="regrade", my_choice=my_choice,
                                            my_answer_text=my_atxt, my_choices=my_choices,
                                            wrong_count_delta=-1)
                was_attempt = 1
                new_wid = wid
            else:
                m = None
                new_wid = None
        else:
            # 原判对 → 改判错：收录/更新错题并记一次错误作答
            source_origin = payload.get("origin") if payload.get("origin") in WRONG_ORIGINS else (
                "paper" if q.get("origin") == "paper" else "quiz")
            if q.get("origin") == "wrong" and wid:
                wrow0 = conn.execute("SELECT dedupe_key FROM wrong_questions WHERE wrong_id=? AND user_id=?",
                                     (wid, user_id)).fetchone()
                if wrow0 is not None:
                    q = dict(q, dedupe_key=wrow0["dedupe_key"])
            existed = bool(wid) and conn.execute("SELECT 1 FROM wrong_questions WHERE wrong_id=?",
                                                 (wid,)).fetchone() is not None
            wid = _upsert_wrong(
                conn, q, my_choice=my_choice, my_answer_text=my_atxt, my_choices=my_choices,
                answer_indices=q.get("answerIndices"), origin=source_origin,
                source_ref=f"{quiz_id}:{question_id}", increment_wrong=True, user_id=user_id)
            _apply_attempt_to_wrong(conn, wid, user_id, ok=False, attempt_key=attempt_key,
                                    source_tag="regrade", my_choice=my_choice,
                                    my_answer_text=my_atxt, my_choices=my_choices)
            was_attempt = 1
            new_wid = wid
    else:
        # 判定结果未变（幂等重复点击/仅补充理由）：不动计数与错题统计
        new_wid = old_wid

    now = storage.now_iso()
    conn.execute(
        "INSERT OR REPLACE INTO quiz_item_grades(quiz_id, question_id, correct, grading_mode, ai_judged,"
        " user_answer_text, judge_note, overridden, override_reason, submission_id, updated_at,"
        " wrong_id, was_attempt, payload_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (quiz_id, question_id, 1 if correct else 0, "manual-override",
         int(grow["ai_judged"]) if grow is not None and "ai_judged" in grow.keys() else 0,
         (grow["user_answer_text"] if grow is not None else "") or (old_result_item or {}).get("userAnswerLabel", ""),
         note, 1, note, int(time.time() * 1000), now,
         new_wid, was_attempt, storage.dumps(payload)))

    # 同步更新最近一次 quiz_answers 行（保证 overview 历史均分同步准确）
    arow = conn.execute("SELECT id, per_question_json, answers_json FROM quiz_answers"
                        " WHERE quiz_id=? ORDER BY id DESC, rowid DESC LIMIT 1", (quiz_id,)).fetchone()
    if arow is not None:
        per = _loads(_col(arow, "per_question_json", "[]"), [])
        if not per:
            per = _per_question_from_answers(questions, _loads(arow["answers_json"], []))
        for it in per:
            if it.get("questionId") == question_id:
                it["correct"] = bool(correct)
                it["overridden"] = True
                it["gradingMode"] = "manual-override"
                it["judgeNote"] = note
                if new_wid and not correct:
                    it["wrongId"] = new_wid
                if correct:
                    # 若掌握状态已变则一并回填
                    if new_wid:
                        wr = conn.execute("SELECT mastery_state, mastery_prob FROM wrong_questions WHERE wrong_id=?",
                                          (new_wid,)).fetchone()
                        if wr is not None:
                            ms = _col(wr, "mastery_state", "learning") or "learning"
                            it["masteryState"] = ms
                            it["masteryStateLabel"] = mastery_mod.STATE_LABELS.get(ms, ms)
                            it["masteryProb"] = round(float(_col(wr, "mastery_prob", 0) or 0), 3)
        new_score = sum(1 for it in per if it.get("correct"))
        conn.execute("UPDATE quiz_answers SET score=?, per_question_json=? WHERE id=?",
                     (new_score, storage.dumps(per), arow["id"]))
    _invalidate_rec(conn, user_id)
    return get_latest_quiz_result(conn, quiz_id, user_id)


# ---------------------------------------------------------------------------
# 错题本
# ---------------------------------------------------------------------------

def _wrong_view(row) -> dict:
    q = {
        "type": row["qtype"] or "single",
        "answerIndices": _loads(_col(row, "answer_indices_json", "[]"), []),
        "answerIndex": row["answer_index"], "options": _loads(row["options_json"], []),
        "answerText": row["answer_text"],
    }
    if q["type"] == "multi":
        q["answerIndices"] = grading_mod.multi_answer_indices(q)
    key = _answer_key(q)
    label = _answer_label(q)
    my = row["my_choice"]
    my_choices = _loads(_col(row, "my_choices_json", "[]"), [])
    if not isinstance(my_choices, list):
        my_choices = []
    if not my_choices and isinstance(my, int) and not isinstance(my, bool):
        my_choices = [my]
    my_label = ""
    opts = q["options"]
    if q["type"] == "multi" and my_choices:
        my_label = grading_mod.letter_list([int(i) for i in my_choices if isinstance(i, int) and 0 <= i < len(opts)])
    elif isinstance(my, int) and not isinstance(my, bool) and 0 <= my < len(opts):
        my_label = ("正确" if my == 0 else "错误") if q["type"] == "judge" else (
            f"{grading_mod.LETTERS[my]}．{opts[my]}" if my < len(grading_mod.LETTERS) else str(opts[my]))
    ms = _col(row, "mastery_state", None) or ("mastered" if row["status"] == "mastered" else "new")
    if ms not in MASTERY_STATES:
        ms = "learning"
    mp = _col(row, "mastery_prob", 0.0)
    try:
        mp = round(float(mp or 0.0), 3)
    except (TypeError, ValueError):
        mp = 0.0
    origin = row["origin"] if row["origin"] in WRONG_ORIGINS else "quiz"
    return {
        "id": row["wrong_id"], "questionId": row["question_id"],
        "type": q["type"], "typeLabel": TYPE_LABELS.get(q["type"], "题目"),
        "stem": row["stem"], "options": opts,
        "answerIndex": q["answerIndex"] if isinstance(q["answerIndex"], int) else None,
        "answerIndices": q["answerIndices"] if q["type"] == "multi" else [],
        "answerKey": key, "answerLabel": label or None, "answerText": row["answer_text"],
        "myChoice": my if isinstance(my, int) and not isinstance(my, bool) else None,
        "myChoices": my_choices,
        "myAnswerLabel": my_label or row["my_answer_text"] or None,
        "analysis": row["analysis"] or "",
        "domain": row["domain"], "category": row["category"], "subcategory": row["subcategory"],
        "difficulty": row["difficulty"], "tags": _loads(row["tags_json"], []),
        "stars": max(0, min(5, int(row["stars"] or 0))),
        "status": "mastered" if ms == "mastered" else "review",
        "masteryState": ms,
        "masteryStateLabel": mastery_mod.STATE_LABELS.get(ms, ms),
        "masteryProb": mp,
        "masteryThreshold": mastery_mod.MASTERY_THRESHOLD,
        "attemptsCount": int(_col(row, "attempts_count", 0) or 0),
        "correctAttempts": int(_col(row, "correct_attempts", 0) or 0),
        "correctStreak": int(_col(row, "correct_streak", 0) or 0),
        "reviewStage": int(_col(row, "review_stage", 0) or 0),
        "nextReviewAt": _col(row, "next_review_at"),
        "lastReviewedAt": _col(row, "last_reviewed_at"),
        "isDue": (ms != "mastered" and mastery_mod.is_due(_col(row, "next_review_at"))),
        "wrongCount": int(row["wrong_count"] or 1),
        "origin": origin, "originLabel": ORIGIN_LABELS.get(origin, origin),
        "sourceName": row["source_name"] or "",
        "sourceNo": row["source_no"], "verified": bool(row["verified"]),
        "sourceRef": row["source_ref"] or "",
        "lessonId": _col(row, "lesson_id"),
        "sourceSentenceId": _col(row, "source_sentence_id"),
        "sourceStartMs": _col(row, "source_start_ms"),
        "sourcePageNo": _col(row, "source_page_no"),
        "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def list_wrong(conn, *, status: str = "all", stars: int | None = None, q: str = "",
               category: str = "", subcategory: str = "", limit: int = 100,
               mastery_state: str = "", due_only: bool = False, origin: str = "",
               user_id: str = storage.DEMO_USER_ID) -> dict:
    clauses, params = ["user_id=?"], [user_id]
    if status in WRONG_STATUS:
        clauses.append("status=?")
        params.append(status)
    elif status not in ("all", "", None):
        raise AssessmentError(422, "ASSESSMENT_BAD_STATUS", "status 只能是 all / review / mastered")
    if mastery_state:
        ms = str(mastery_state).strip()
        if ms not in MASTERY_STATES:
            raise AssessmentError(422, "ASSESSMENT_BAD_MASTERY_STATE", "masteryState 只能是 new / learning / mastered")
        clauses.append("mastery_state=?")
        params.append(ms)
    if due_only:
        clauses.append("(next_review_at IS NULL OR next_review_at <= ?) AND status!='mastered'")
        params.append(mastery_mod.now_dt().isoformat(timespec="seconds"))
    if origin:
        o = str(origin).strip()
        if o not in WRONG_ORIGINS:
            raise AssessmentError(422, "ASSESSMENT_BAD_ORIGIN", f"origin 只能是 {list(WRONG_ORIGINS)}")
        clauses.append("origin=?")
        params.append(o)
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
    order_sql = "ORDER BY stars DESC, updated_at DESC, rowid DESC"
    if due_only:
        order_sql = "ORDER BY COALESCE(next_review_at, '') ASC, stars DESC, updated_at DESC"
    rows = conn.execute(
        f"SELECT * FROM wrong_questions{where} {order_sql} LIMIT ?",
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
    """手动录入错题 / 从题库选题加入 / 搜题结果加入错题本（origin 支持 manual/search）。"""
    origin = str(body.get("origin") or "manual").strip()
    if origin not in WRONG_ORIGINS:
        raise AssessmentError(422, "ASSESSMENT_BAD_ORIGIN", f"origin 只能是 {list(WRONG_ORIGINS)}")
    src_lid = str(body.get("lessonId") or "").strip() or None
    src_sid = str(body.get("sourceSentenceId") or "").strip() or None
    src_start = body.get("sourceStartMs") if isinstance(body.get("sourceStartMs"), int) else None
    src_page = body.get("sourcePageNo") if isinstance(body.get("sourcePageNo"), int) else None

    if body.get("questionId"):
        q = get_bank_question(conn, str(body["questionId"]).strip())
        if q is None:
            raise AssessmentError(404, "QUESTION_NOT_FOUND", f"题库题目 {body['questionId']} 不存在")
        q = dict(q, sourceName=q["source"], verified=bool(q["verified"]), bankQuestionId=q["id"])
        stars = body.get("stars")
        if stars is not None and (not isinstance(stars, int) or isinstance(stars, bool) or not (0 <= stars <= 5)):
            raise AssessmentError(422, "ASSESSMENT_BAD_STARS", "stars 必须是 0~5 的整数")
        wid = _upsert_wrong(conn, q, my_choice=body.get("myChoice") if isinstance(body.get("myChoice"), int) else None,
                            my_answer_text=body.get("myAnswerText"),
                            origin=origin, stars=stars, status="review", user_id=user_id,
                            lesson_id=src_lid, source_sentence_id=src_sid,
                            source_start_ms=src_start, source_page_no=src_page)
        row = get_wrong_row(conn, wid, user_id)
        return _wrong_view(row)

    stem = str(body.get("stem") or "").strip()
    if not stem:
        raise AssessmentError(422, "WRONG_EMPTY_STEM", "题干不能为空")
    if len(stem) > 4000:
        raise AssessmentError(422, "WRONG_STEM_TOO_LONG", "题干不能超过 4000 字")
    qtype = str(body.get("type") or "single").strip()
    if qtype not in ("single", "judge", "multi", "fill", "short", "comprehensive"):
        raise AssessmentError(422, "ASSESSMENT_BAD_TYPE", "题型不合法（支持 single/judge/multi/fill/short/comprehensive）")
    raw_opts = body.get("options") or []
    options = [str(x).strip() for x in raw_opts if str(x).strip()] if isinstance(raw_opts, list) else []
    answer_index = body.get("answerIndex")
    answer_text = str(body.get("answerText") or "").strip() or None
    answer_indices: list[int] = []
    if qtype == "judge":
        options = ["正确", "错误"]
        if answer_index not in (0, 1) and not answer_text:
            raise AssessmentError(422, "WRONG_BAD_ANSWER", "判断题需选择 正确/错误 作为答案")
        if answer_index not in (0, 1) and answer_text in ("正确", "错误"):
            answer_index = 0 if answer_text == "正确" else 1
    elif qtype == "single":
        if len(options) < 2 or len(options) > 8:
            raise AssessmentError(422, "WRONG_BAD_OPTIONS", "单选题需提供 2~8 个选项")
        if not isinstance(answer_index, int) or isinstance(answer_index, bool) or not (0 <= answer_index < len(options)):
            raise AssessmentError(422, "WRONG_BAD_ANSWER", "单选题需选择正确的选项作为答案")
    elif qtype == "multi":
        if len(options) < 2 or len(options) > 8:
            raise AssessmentError(422, "WRONG_BAD_OPTIONS", "多选题需提供 2~8 个选项")
        raw_ai = body.get("answerIndices")
        cand_q = {"type": "multi", "options": options, "answerIndices": raw_ai,
                  "answerIndex": answer_index, "answerText": answer_text}
        answer_indices = grading_mod.multi_answer_indices(cand_q)
        if len(answer_indices) < 2:
            raise AssessmentError(422, "WRONG_BAD_ANSWER", "多选题需至少指定 2 个正确选项（answerIndices 或 answerText 如 A、C）")
        if any(i >= len(options) for i in answer_indices):
            raise AssessmentError(422, "WRONG_BAD_ANSWER", "多选题正确选项下标超出选项范围")
        answer_index = answer_indices[0]
        answer_text = answer_text or grading_mod.letter_list(answer_indices)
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
        "answerIndices": answer_indices,
        "answerText": answer_text, "analysis": str(body.get("analysis") or "").strip(),
        "type": qtype, "domain": "cs", "category": category, "subcategory": subcategory,
        "difficulty": difficulty, "tags": tags, "sourceName": body.get("sourceName") or ("AI搜题收录" if origin == "search" else "手动录入"),
        "sourceNo": None, "verified": False,
        "dedupe_key": ("manual:" if origin == "manual" else "search:") + storage.new_id("m"),
    }
    my_ch = body.get("myChoice") if isinstance(body.get("myChoice"), int) and not isinstance(body.get("myChoice"), bool) else None
    wid = _upsert_wrong(conn, q, my_choice=my_ch,
                        my_answer_text=body.get("myAnswerText"), origin=origin, stars=stars, status="review",
                        lesson_id=src_lid, source_sentence_id=src_sid, source_start_ms=src_start,
                        source_page_no=src_page, user_id=user_id)
    return _wrong_view(get_wrong_row(conn, wid, user_id))


def update_wrong(conn, wrong_id: str, body: dict, user_id: str = storage.DEMO_USER_ID) -> dict:
    row = get_wrong_row(conn, wrong_id, user_id)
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
        cur_prob = float(_col(row, "mastery_prob", 0.0) or 0.0)
        cur_n = int(_col(row, "attempts_count", 0) or 0)
        if st == "mastered":
            # 用户手动确认掌握：保留阈值以上的掌握概率并做手动标记
            new_prob = max(cur_prob, mastery_mod.MASTERY_THRESHOLD)
            sets.extend(["status=?", "mastery_state=?", "mastery_prob=?", "mastery_overridden=1"])
            params.extend(["mastered", "mastered", new_prob])
        else:
            # 手动标回待复习：降级为复习中/待复习，不直接清零历史作答痕迹
            new_state = "learning" if cur_n > 0 else "new"
            new_prob = min(cur_prob, round(mastery_mod.MASTERY_THRESHOLD - 0.05, 3))
            sets.extend(["status=?", "mastery_state=?", "mastery_prob=?", "mastery_overridden=0", "next_review_at=?"])
            params.extend(["review", new_state, new_prob, mastery_mod.now_dt().isoformat(timespec="seconds")])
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
        cache_key = f"{provider.name}:p6-v2"
        row = conn.execute("SELECT payload_json, provider FROM question_explanations WHERE question_id=? AND provider=?",
                           (q["id"], cache_key)).fetchone()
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
            " VALUES (?,?,?,?)", (q["id"], cache_key, storage.dumps(payload), storage.now_iso()))
        return payload, provider.name
    except Exception:
        fallback = ai_mod.MockAI().explain_question(view, reference, verified=verified)
        return fallback, "rule-fallback"


def _search_response(query: str, q: dict, score: float, conn) -> dict:
    view = question_view(q)
    verified = bool(q.get("verified"))
    is_objective = q.get("type") in ("single", "judge", "multi")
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