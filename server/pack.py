# -*- coding: utf-8 -*-
"""第三期：同源学习包（P4）、知识闪卡、艾宾浩斯统一「今日复习」队列。

设计理念（借鉴 NitroAI 的一次输入联动产出与 PonyNote 的间隔复习，代码全部独立实现）：
- **同一 materialHash**：以当前课时最新完成结果构建统一上下文 ctx，计算
  `materialHash = material_fingerprint(ctx)`；速览 `_meta.fingerprint`、随堂自测
  `meta_json.fingerprint`、闪卡 `material_hash` 均直接使用这个指纹，逐页笔记缓存键中的
  材料指纹段也精确提取比对。前端据此展示「四件套同源 / 待同步」状态条，杜绝跨课、跨版本拼盘。
- **闪卡独立沉淀**：不是聊完即弃的临时对话，而是带课堂原句出处、间隔复习排期的可复用资产。
- **今日复习统一队列**：错题（未掌握且到期）与闪卡（到期）合并，按最早到期时间排序；
  每完成一次复习写入 `review_events`，今日完成进度实时增长。
"""
from __future__ import annotations

import re
from typing import Any, Optional

from pydantic import BaseModel, Field
from fastapi import APIRouter, Request

from . import ai as ai_mod, config, grounding as ground, mastery, storage

try:
    from . import auth_lib
except Exception:  # noqa: BLE001 —— 防御性降级：单用户模式
    auth_lib = None

router = APIRouter(prefix="/api/v1", tags=["learning-pack"])


class PackError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _uid(request: Request) -> str:
    with storage.db() as conn:
        if auth_lib is not None:
            return auth_lib.user_id_for_request(conn, request)
    return storage.DEMO_USER_ID


def _fail(e: PackError):
    from fastapi import HTTPException
    raise HTTPException(status_code=e.status, detail={"code": e.code, "message": e.message})


def _ctx_and_hash(conn, lesson_id: str) -> tuple[Optional[dict], str]:
    from . import learning as learning_mod
    ctx = learning_mod._lesson_ctx(conn, lesson_id)
    mh = ai_mod.material_fingerprint(ctx) if ctx else ""
    return ctx, mh


def _notes_cache_state(conn, lesson_id: str, result: dict, meta_title: str,
                       job_id_done: str) -> dict:
    from . import study_notes
    row = conn.execute("SELECT * FROM lesson_study_notes WHERE lesson_id=?",
                       (lesson_id,)).fetchone()
    notes_fp = ai_mod.material_fingerprint(result, (meta_title or "") or lesson_id)
    expected_key = f"{job_id_done}:{study_notes.NOTES_VERSION}:{ground.GROUNDING_VERSION}:{notes_fp}"
    if row is None:
        return {"present": False, "pageCount": 0, "provider": "", "generatedAt": None,
                "materialHash": notes_fp, "upToDate": False}
    saved_key = row["job_id"] or ""
    items = storage.loads(row["notes_json"], [])
    return {
        "present": True,
        "pageCount": len(items or []),
        "provider": row["provider"] or "",
        "generatedAt": row["generated_at"],
        "materialHash": notes_fp,
        "upToDate": saved_key == expected_key,
    }


def _flashcard_view(r) -> dict:
    ks = r.keys() if hasattr(r, "keys") else []
    lesson_title = r["lesson_title"] if "lesson_title" in ks else ""
    return {
        "cardId": r["card_id"],
        "id": r["card_id"],
        "lessonId": r["lesson_id"],
        "lessonTitle": lesson_title or "",
        "deckKey": r["deck_key"] or "default",
        "materialHash": r["material_hash"] or "",
        "front": r["front"],
        "back": r["back"],
        "keywords": storage.loads(r["keywords_json"], []),
        "sourceSentenceId": r["source_sentence_id"],
        "sourceQuote": r["source_quote"] or "",
        "sourceStartMs": r["source_start_ms"],
        "sourcePageNo": _page_from_sub(r["subcategory"]),
        "category": r["category"] or "",
        "status": r["status"],
        "intervalStage": r["interval_stage"],
        "intervalDays": r["interval_days"],
        "nextReviewAt": r["next_review_at"],
        "lastReviewedAt": r["last_reviewed_at"],
        "isDue": mastery.is_due(r["next_review_at"]),
        "reps": r["reps"],
        "lapses": r["lapses"],
        "createdAt": r["created_at"],
        "updatedAt": r["updated_at"],
    }


def _page_from_sub(sub: str | None) -> Optional[int]:
    m = re.search(r"第\s*(\d+)\s*页", str(sub or ""))
    return int(m.group(1)) if m else None


def _done_result(conn, lesson_id: str):
    row = conn.execute(
        "SELECT job_id, result_json FROM jobs WHERE lesson_id=? AND status='done' "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1", (lesson_id,)).fetchone()
    meta = conn.execute("SELECT title FROM lessons_meta WHERE lesson_id=?",
                        (lesson_id,)).fetchone()
    title = (meta["title"] if meta and meta["title"] else "") or lesson_id
    result = storage.loads(row["result_json"], {}) if row is not None else {}
    job_id = row["job_id"] if row is not None else ""
    return title, result, job_id


def learning_pack_view(conn, lesson_id: str, user_id: str) -> dict:
    row_l = conn.execute("SELECT lesson_id FROM lessons WHERE lesson_id=?",
                         (lesson_id,)).fetchone()
    if row_l is None:
        raise PackError(404, "LESSON_NOT_FOUND", f"课时 {lesson_id} 不存在")
    ctx, mh = _ctx_and_hash(conn, lesson_id)
    title, result, job_done = _done_result(conn, lesson_id)
    if ctx is None or not job_done:
        raise PackError(404, "RESULT_NOT_FOUND", "该课时暂无已完成的处理结果，请先完成视频/音频转写")

    # 1) AI 速览
    brief_row = conn.execute("SELECT brief_json, generated_at FROM lesson_briefs WHERE lesson_id=?",
                             (lesson_id,)).fetchone()
    brief_obj = storage.loads(brief_row["brief_json"], {}) if brief_row is not None else {}
    brief_meta = (brief_obj or {}).get("_meta") or {}
    brief_state = {
        "present": brief_row is not None and bool(brief_obj),
        "headline": str((brief_obj or {}).get("headline") or ""),
        "keywords": (brief_obj or {}).get("keywords") or [],
        "pointCount": len((brief_obj or {}).get("points") or []),
        "materialHash": brief_meta.get("fingerprint") or "",
        "generatedAt": brief_row["generated_at"] if brief_row is not None else None,
        "upToDate": bool(brief_row is not None and ai_mod.brief_is_current(brief_obj, ctx)),
    }

    # 2) 随堂自测（与 _ensure_auto_quiz 同一选取口径）
    quiz_row = conn.execute(
        "SELECT quiz_id, provider, questions_json, meta_json, created_at FROM quizzes "
        "WHERE lesson_id=? AND kind='practice' ORDER BY created_at, rowid LIMIT 1",
        (lesson_id,)).fetchone()
    quiz_state: dict[str, Any] = {
        "present": quiz_row is not None, "quizId": None, "total": 0, "provider": "",
        "materialHash": "", "upToDate": False,
    }
    if quiz_row is not None:
        from . import learning as learning_mod
        q_items = storage.loads(quiz_row["questions_json"], [])
        q_meta = storage.loads(quiz_row["meta_json"], {}) if quiz_row["meta_json"] else {}
        quiz_state.update({
            "quizId": quiz_row["quiz_id"], "total": len(q_items or []),
            "provider": quiz_row["provider"] or "",
            "materialHash": q_meta.get("fingerprint") or "",
            "upToDate": learning_mod._quiz_cache_current(quiz_row, q_items, ctx),
        })

    # 3) 逐页笔记
    notes_state = _notes_cache_state(conn, lesson_id, result, title, job_done)
    # 用当前统一 ctx 的 materialHash 作为主指纹；notes 内部 title 回退口径不同，
    # 额外给出 canonicalHash（与 ctx 一致的指纹）供前端做统一徽标展示
    notes_state["canonicalHash"] = mh

    # 4) 知识闪卡（当前 materialHash 下的卡片）
    cards = conn.execute(
        "SELECT * FROM flashcards WHERE user_id=? AND lesson_id=? AND material_hash=? "
        "ORDER BY created_at, rowid", (user_id, lesson_id, mh)).fetchall()
    cards_state = {
        "present": len(cards) > 0, "count": len(cards),
        "materialHash": mh, "upToDate": len(cards) > 0,
    }

    stale = []
    if not brief_state["upToDate"]:
        stale.append("brief")
    if not quiz_state["upToDate"]:
        stale.append("quiz")
    if not notes_state["upToDate"]:
        stale.append("notes")
    if not cards_state["upToDate"]:
        stale.append("flashcards")

    out_cards = []
    for c in cards[:30]:
        v = _flashcard_view(c)
        out_cards.append(v)
    return {
        "lessonId": lesson_id,
        "title": title,
        "materialHash": mh,
        "generatedAt": storage.now_iso(),
        "brief": brief_state,
        "quiz": quiz_state,
        "notes": notes_state,
        "flashcards": cards_state,
        "cards": out_cards,
        "syncStatus": {
            "materialHash": mh,
            "allUpToDate": not stale,
            "staleItems": stale,
            "upToDateCount": 4 - len(stale),
            "totalKinds": 4,
        },
    }


def _extract_rule_cards(ctx: dict, target: int, existing_fronts: set[str]) -> list[dict]:
    """离线/兜底闪卡：从真实转写句或页面要点生成完形填空与要点回顾卡，绝不编造原句。"""
    brief_kw: list[str] = []
    sents = ctx.get("sentences") or []
    pages = ctx.get("pages") or []
    source_text = ai_mod.lesson_material_text(ctx)
    # 候选关键词：英文技术词（≥3 字符）+ 中文常见专业术语词表命中
    en_re = re.compile(r"\b[A-Za-z][A-Za-z0-9_.-]{2,24}\b")
    cn_terms = (
        "等价类划分", "边界值分析", "判定覆盖", "语句覆盖", "条件覆盖", "路径覆盖", "决策表",
        "因果图", "正交试验", "场景法", "错误推测", "黑盒测试", "白盒测试", "灰盒测试", "单元测试",
        "集成测试", "系统测试", "验收测试", "回归测试", "冒烟测试", "性能测试", "压力测试",
        "负载测试", "关联", "参数化", "检查点", "事务", "吞吐量", "响应时间", "并发用户",
        "集合点", "虚拟用户", "场景", "控制器", "负载机", "脚本录制", "关联规则", "VuGen",
        "LoadRunner", "Controller", "Analysis", "JMeter", "Selenium", "Pytest", "Postman",
        "面向对象", "封装", "继承", "多态", "用例图", "类图", "时序图", "状态图", "活动图",
        "组件图", "部署图", "耦合", "内聚", "软件生命周期", "瀑布模型", "原型模型", "螺旋模型",
        "敏捷开发", "需求分析", "数据流图", "实体关系", "范式", "索引", "事务隔离",
    )
    cards: list[dict] = []
    # 按时间轴均匀采样候选句，覆盖前中后段
    pool: list[tuple[str, Optional[str], int, Optional[int], str]] = []
    for s in sents:
        t = str(s.get("text") or "").strip()
        if 14 <= len(t) <= 220:
            pool.append((t, s.get("id"), int(s.get("startMs") or 0), s.get("pageNo"), "sentence"))
    if not pool:
        for p in pages:
            for pt in p.get("points") or []:
                t = str(pt or "").strip()
                if 8 <= len(t) <= 200:
                    pool.append((t, None, int(p.get("startMs") or 0), p.get("pageNo"), "page"))
    if not pool:
        for op in ctx.get("ocrPages") or []:
            t = str(op.get("text") or "").strip().replace("\n", " ")
            if len(t) >= 14:
                pool.append((t[:180], None, 0, op.get("pageNo"), "ocr"))

    n_pool = len(pool)
    step = max(1, n_pool // max(1, target * 2))
    sampled = pool[::step][: target * 3]
    for text, sid, start_ms, pno, kind in sampled:
        if len(cards) >= target:
            break
        # 1) 英文术语完形
        candidates = [m.group(0) for m in en_re.finditer(text)
                      if m.group(0).lower() not in ("the", "and", "for", "this", "that", "with")]
        # 2) 中文术语完形
        cn_hits = [w for w in cn_terms if w in text]
        key = (cn_hits[0] if cn_hits else (candidates[0] if candidates else None))
        if key:
            # 只替换第一次出现，避免歧义
            front = text.replace(key, "______", 1)
            if front.strip("______ ，。：:；;、") and front not in existing_fronts:
                back = f"答案：{key}\n\n课堂原文：{text}"
                if sid is None and text not in source_text:
                    continue
                cards.append({
                    "front": f"【完形填空】{front}",
                    "back": back,
                    "keywords": [key],
                    "source_sentence_id": sid,
                    "source_quote": text,
                    "source_start_ms": start_ms,
                    "page_no": pno,
                })
                existing_fronts.add(front)
                continue
        # 3) 要点回顾卡（短句不做空洞完形）
        label = f"第 {pno} 页要点" if pno is not None else "课堂要点"
        quote_short = text[:22] + ("…" if len(text) > 22 else "")
        front = f"【{label}】请复述：「{quote_short}」对应的完整讲解内容？"
        if front not in existing_fronts:
            cards.append({
                "front": front,
                "back": f"课堂原文：{text}" + (f"\n\n所属页：第 {pno} 页" if pno is not None else ""),
                "keywords": [label],
                "source_sentence_id": sid,
                "source_quote": text,
                "source_start_ms": start_ms,
                "page_no": pno,
            })
            existing_fronts.add(front)
    return cards


def _extract_ai_cards(ctx: dict, target: int) -> list[dict]:
    chunks = ai_mod.evidence_chunks(ctx)
    blocks = ai_mod.timeline_blocks(ctx, n_blocks=4, block_chars=3000)
    material = "\n\n".join(blocks)[:11000]
    if not material.strip():
        return []
    system = (
        "你是严谨的课堂知识闪卡制作助手。只能根据给定课堂材料出闪卡，绝不允许使用课堂中未出现的"
        "工具、软件、框架或专有名词（例如材料讲 LoadRunner 就绝不提 JMeter）。"
        "每张卡片必须给出真实存在的 sentenceId 或 pageNo、以及材料中的原句 sourceQuote。"
        "只输出 JSON 对象：{\"cards\":[{\"front\":\"问题或完形填空\",\"back\":\"精炼准确的答案与解析\","
        "\"keywords\":[\"关键词\"],\"sentenceId\":\"真实句id或null\",\"pageNo\":页码数字或null,\"sourceQuote\":\"材料原句\"}]}"
    )
    user = f"请根据以下课堂材料制作 {target} 张高质量复习闪卡（概念辨析、原理、操作步骤、易混点均可）：\n{material}"
    try:
        raw = ai_mod.dashscope_chat_json(system, user, timeout=60, max_tokens=2800)
    except Exception:  # noqa: BLE001
        return []
    items = raw.get("cards") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    sent_by_id = {s["id"]: s for s in ctx.get("sentences") or []}
    page_by_no = {int(p["pageNo"]): p for p in ctx.get("pages") or [] if p.get("pageNo") is not None}
    source_text = ai_mod.lesson_material_text(ctx)
    fams = ground.mentioned_families(source_text)
    out: list[dict] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        front = str(it.get("front") or "").strip()
        back = str(it.get("back") or "").strip()
        if not (6 <= len(front) <= 200) or not (2 <= len(back) <= 800):
            continue
        # 机械事实校验：答案与问题不得出现材料外的实体族/工具名/术语错配
        combined = front + "\n" + back
        if ground.violations(combined, fams) or ground.terminology_violations(combined, fams):
            continue
        sid = it.get("sentenceId")
        if sid is not None and sid not in sent_by_id:
            sid = None
        pno = it.get("pageNo")
        try:
            pno = int(pno) if pno is not None else None
        except (TypeError, ValueError):
            pno = None
        if pno is not None and pno not in page_by_no:
            pno = None
        raw_quote = str(it.get("sourceQuote") or "").strip()
        sent_text = sent_by_id[sid]["text"] if sid in sent_by_id else ""
        quote = raw_quote if (raw_quote and ground.quote_supported(raw_quote, sent_text or source_text)) else ""
        # 卡片必须有可追溯课堂原句：当 sid 缺失或 quote 非逐字原句时，用答案+问题+quote 在全课真实句中检索最相关句
        if sid not in sent_by_id or not quote:
            probe = (raw_quote[:40] + " " + back + " " + front).strip()
            best_sid, best_sc = None, 0.0
            for s in ctx.get("sentences") or []:
                st = s.get("text") or ""
                if not st:
                    continue
                sc = ground.evidence_score(probe, st)
                if raw_quote and ground.quote_supported(raw_quote, st):
                    sc += 0.5  # 整句逐字命中加权优先
                if sc > best_sc:
                    best_sc, best_sid = sc, s["id"]
            if best_sid is not None and best_sc >= 0.04:
                sid = best_sid
                sent_text = sent_by_id[sid]["text"]
        if sid in sent_by_id:
            st = sent_by_id[sid]["text"]
            # 有绑定原句时，sourceQuote 必须逐字出自该被引句，绝不写入空串或模型编造的句子
            if not (quote and ground.quote_supported(quote, st)):
                quote = st[:90].strip()
            if pno is None and sent_by_id[sid].get("pageNo") is not None:
                try:
                    pno = int(sent_by_id[sid]["pageNo"])
                except (TypeError, ValueError):
                    pass
        elif pno in page_by_no:
            pg = page_by_no[pno]
            pg_text = " ".join([str(pg.get("title") or "")]
                               + [str(x) for x in (pg.get("points") or [])]).strip()
            if not quote:
                quote = pg_text[:90].strip()
        if not sid and pno is None:
            continue
        # 答案必须与所引证据有词面重叠，防止 AI 答非所问
        ref = sent_text or (page_by_no.get(pno) or {}).get("title", "")
        ref_pts = " ".join(str(x) for x in ((page_by_no.get(pno) or {}).get("points") or []))
        score = ground.evidence_score(back, (sent_text + " " + ref_pts)[:1200])
        if score < 0.08 and ground.evidence_score(back, source_text[:8000]) < 0.12:
            continue
        start_ms = int(sent_by_id[sid]["startMs"]) if sid in sent_by_id else int((page_by_no.get(pno) or {}).get("startMs") or 0)
        out.append({
            "front": front if ("？" in front or "?" in front or "____" in front or "___" in front) else f"【问答】{front}",
            "back": back,
            "keywords": [str(k)[:24] for k in (it.get("keywords") or [])[:4] if k],
            "source_sentence_id": sid,
            "source_quote": quote or sent_text,
            "source_start_ms": start_ms,
            "page_no": pno,
        })
    return out[:target]


def ensure_flashcards(lesson_id: str, user_id: str, target: int = 8) -> dict:
    target = max(4, min(30, int(target or 8)))
    with storage.db() as conn:
        if conn.execute("SELECT 1 FROM lessons WHERE lesson_id=?", (lesson_id,)).fetchone() is None:
            raise PackError(404, "LESSON_NOT_FOUND", f"课时 {lesson_id} 不存在")
        ctx, mh = _ctx_and_hash(conn, lesson_id)
        if ctx is None or not ai_mod.lesson_material_text(ctx).strip():
            raise PackError(404, "RESULT_NOT_FOUND", "该课时暂无可用课堂材料")
        exist = conn.execute(
            "SELECT front FROM flashcards WHERE user_id=? AND lesson_id=? AND material_hash=?",
            (user_id, lesson_id, mh)).fetchall()
        exist_fronts = {r["front"] for r in exist}
        cur_n = len(exist_fronts)
        if cur_n >= target:
            rows = conn.execute(
                "SELECT f.*, (SELECT title FROM lessons_meta m WHERE m.lesson_id=f.lesson_id) AS lesson_title "
                "FROM flashcards f WHERE f.user_id=? AND f.lesson_id=? AND f.material_hash=? "
                "ORDER BY f.created_at, f.rowid", (user_id, lesson_id, mh)).fetchall()
            return {"lessonId": lesson_id, "materialHash": mh, "added": 0,
                    "count": len(rows), "cards": [_flashcard_view(r) for r in rows]}

    # 事务外调用模型，避免 SQLite 长写锁
    need = target - cur_n
    ai_cards = []
    if ai_mod.dashscope_available():
        ai_cards = _extract_ai_cards(ctx, target)
    used_fronts = set(exist_fronts)
    final_new: list[dict] = []
    for c in ai_cards:
        if c["front"] not in used_fronts and need > 0:
            final_new.append(c)
            used_fronts.add(c["front"])
            need -= 1
    if need > 0:
        rule_cards = _extract_rule_cards(ctx, target + need, used_fronts)
        for c in rule_cards:
            if c["front"] not in used_fronts and need > 0:
                final_new.append(c)
                used_fronts.add(c["front"])
                need -= 1

    now = storage.now_iso()
    added = 0
    with storage.db() as conn:
        for c in final_new:
            dup = conn.execute(
                "SELECT 1 FROM flashcards WHERE user_id=? AND lesson_id=? AND material_hash=? AND front=?",
                (user_id, lesson_id, mh, c["front"])).fetchone()
            if dup is not None:
                continue
            sub = f"第{c['page_no']}页" if c.get("page_no") is not None else "课堂精选"
            conn.execute(
                "INSERT INTO flashcards(card_id, user_id, lesson_id, deck_key, material_hash, front, back,"
                " keywords_json, source_sentence_id, source_quote, source_start_ms, category, subcategory,"
                " status, interval_stage, interval_days, next_review_at, reps, lapses, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (storage.new_id("fc"), user_id, lesson_id, "lesson", mh, c["front"], c["back"],
                 storage.dumps(c["keywords"]), c["source_sentence_id"], c["source_quote"],
                 c["source_start_ms"], "课堂闪卡", sub, "new", 0, 0, now, 0, 0, now, now))
            added += 1
        rows = conn.execute(
            "SELECT f.*, (SELECT title FROM lessons_meta m WHERE m.lesson_id=f.lesson_id) AS lesson_title "
            "FROM flashcards f WHERE f.user_id=? AND f.lesson_id=? AND f.material_hash=? "
            "ORDER BY f.created_at, f.rowid", (user_id, lesson_id, mh)).fetchall()
    return {"lessonId": lesson_id, "materialHash": mh, "added": added,
            "count": len(rows), "cards": [_flashcard_view(r) for r in rows]}


# ---------- 对外路由：学习包 / 闪卡 / 今日复习 ----------

@router.get("/lessons/{lessonId}/learning-pack")
def get_learning_pack(lessonId: str, request: Request):
    uid = _uid(request)
    with storage.db() as conn:
        try:
            return learning_pack_view(conn, lessonId, uid)
        except PackError as e:
            _fail(e)


class LearningPackSyncRequest(BaseModel):
    withFlashcards: bool = True
    flashcardTarget: int = Field(default=8, ge=4, le=30)


@router.post("/lessons/{lessonId}/learning-pack/sync")
def sync_learning_pack(lessonId: str, body: LearningPackSyncRequest, request: Request):
    uid = _uid(request)
    with storage.db() as conn:
        if conn.execute("SELECT 1 FROM lessons WHERE lesson_id=?", (lessonId,)).fetchone() is None:
            _fail(PackError(404, "LESSON_NOT_FOUND", f"课时 {lessonId} 不存在"))
        has_done = conn.execute(
            "SELECT 1 FROM jobs WHERE lesson_id=? AND status='done' LIMIT 1", (lessonId,)).fetchone()
        if not has_done:
            _fail(PackError(404, "RESULT_NOT_FOUND", "该课时暂无已完成的处理结果"))

    from . import learning as learning_mod, study_notes
    # 依次确保速览＋随堂自测、逐页笔记、同源闪卡对齐当前材料指纹
    learning_mod.auto_produce(lessonId)
    try:
        study_notes.ensure_notes(lessonId)
    except LookupError:
        pass
    if body.withFlashcards:
        try:
            ensure_flashcards(lessonId, uid, target=body.flashcardTarget)
        except PackError:
            pass
    with storage.db() as conn:
        return learning_pack_view(conn, lessonId, uid)


class FlashcardGenerateRequest(BaseModel):
    target: int = Field(default=8, ge=4, le=30)


@router.get("/lessons/{lessonId}/flashcards")
def list_lesson_flashcards(lessonId: str, request: Request, allVersions: bool = False):
    uid = _uid(request)
    with storage.db() as conn:
        ctx, mh = _ctx_and_hash(conn, lessonId)
        where = "f.user_id=? AND f.lesson_id=?" + ("" if allVersions else " AND f.material_hash=?")
        args = [uid, lessonId] + ([] if allVersions else [mh])
        rows = conn.execute(
            "SELECT f.*, (SELECT title FROM lessons_meta m WHERE m.lesson_id=f.lesson_id) AS lesson_title "
            f"FROM flashcards f WHERE {where} ORDER BY f.created_at, f.rowid", args).fetchall()
        return {"lessonId": lessonId, "materialHash": mh, "count": len(rows),
                "cards": [_flashcard_view(r) for r in rows]}


@router.post("/lessons/{lessonId}/flashcards/generate")
def generate_flashcards(lessonId: str, body: FlashcardGenerateRequest, request: Request):
    try:
        return ensure_flashcards(lessonId, _uid(request), target=body.target)
    except PackError as e:
        _fail(e)


@router.get("/flashcards/due")
def list_due_flashcards(request: Request, limit: int = 50):
    uid = _uid(request)
    with storage.db() as conn:
        all_rows = conn.execute(
            "SELECT f.*, (SELECT title FROM lessons_meta m WHERE m.lesson_id=f.lesson_id) AS lesson_title "
            "FROM flashcards f WHERE f.user_id=? ORDER BY f.next_review_at, f.created_at", (uid,)).fetchall()
        due = [_flashcard_view(r) for r in all_rows if mastery.is_due(r["next_review_at"])]
        return {"count": len(due[:limit]), "items": due[:limit]}


class FlashcardReviewRequest(BaseModel):
    rating: int = Field(ge=1, le=3)  # 1=不认识，2=模糊，3=认识


@router.post("/flashcards/{cardId}/review")
def review_flashcard(cardId: str, body: FlashcardReviewRequest, request: Request):
    uid = _uid(request)
    with storage.db() as conn:
        r = conn.execute(
            "SELECT f.*, (SELECT title FROM lessons_meta m WHERE m.lesson_id=f.lesson_id) AS lesson_title "
            "FROM flashcards f WHERE f.card_id=?", (cardId,)).fetchone()
        if r is None:
            _fail(PackError(404, "CARD_NOT_FOUND", f"闪卡 {cardId} 不存在"))
        if r["user_id"] != uid:
            _fail(PackError(403, "FORBIDDEN", "无权操作他人的闪卡"))
        stage, days = mastery.flashcard_schedule(body.rating, r["interval_stage"])
        now_dt = mastery.now_dt()
        next_iso = mastery.due_iso(days, now_dt)
        reps = int(r["reps"] or 0) + 1
        lapses = int(r["lapses"] or 0) + (1 if body.rating <= 1 else 0)
        status = "mastered" if (body.rating == 3 and stage >= 4) else (
            "new" if reps == 0 else "learning")
        now_s = now_dt.isoformat(timespec="seconds")
        conn.execute(
            "UPDATE flashcards SET interval_stage=?, interval_days=?, next_review_at=?, last_reviewed_at=?,"
            " status=?, reps=?, lapses=?, updated_at=? WHERE card_id=?",
            (stage, days, next_iso, now_s, status, reps, lapses, now_s, cardId))
        conn.execute(
            "INSERT INTO review_events(user_id, target_kind, target_id, result, rating, next_interval_days,"
            " next_review_at, source, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (uid, "flashcard", cardId, "again" if body.rating == 1 else ("hard" if body.rating == 2 else "good"),
             body.rating, days, next_iso, "flashcard:self-rating", now_s))
        row2 = conn.execute(
            "SELECT f.*, (SELECT title FROM lessons_meta m WHERE m.lesson_id=f.lesson_id) AS lesson_title "
            "FROM flashcards f WHERE f.card_id=?", (cardId,)).fetchone()
        return _flashcard_view(row2)


@router.delete("/flashcards/{cardId}", status_code=204)
def delete_flashcard(cardId: str, request: Request):
    uid = _uid(request)
    with storage.db() as conn:
        r = conn.execute("SELECT user_id FROM flashcards WHERE card_id=?", (cardId,)).fetchone()
        if r is None:
            _fail(PackError(404, "CARD_NOT_FOUND", f"闪卡 {cardId} 不存在"))
        if r["user_id"] != uid:
            _fail(PackError(403, "FORBIDDEN", "无权删除他人的闪卡"))
        conn.execute("DELETE FROM flashcards WHERE card_id=?", (cardId,))
    from fastapi import Response
    return Response(status_code=204)


@router.get("/review/today")
def today_review_queue(request: Request, limit: int = 50):
    """统一「今日复习」：到期的错题 + 到期的闪卡，按最早到期时间混排。"""
    limit = max(1, min(200, int(limit)))
    uid = _uid(request)
    from . import assessment_lib
    with storage.db() as conn:
        # 错题：未掌握且 next_review_at 已到期
        w_rows = conn.execute(
            "SELECT * FROM wrong_questions WHERE user_id=? AND COALESCE(status,'review')!='mastered'"
            " ORDER BY COALESCE(next_review_at, created_at), -stars, updated_at DESC", (uid,)).fetchall()
        wrong_due = []
        for r in w_rows:
            ms = r["mastery_state"] if "mastery_state" in r.keys() else ("mastered" if r["status"] == "mastered" else "review")
            if ms == "mastered":
                continue
            if not mastery.is_due(r["next_review_at"]):
                continue
            vw = assessment_lib._wrong_view(r)
            wrong_due.append({
                "kind": "wrong", "id": r["wrong_id"], "wrongId": r["wrong_id"],
                "title": vw["stem"][:80], "stem": vw["stem"], "qtype": vw["type"],
                "typeLabel": vw["typeLabel"], "options": vw.get("options") or [],
                "stars": vw["stars"], "masteryState": vw["masteryState"],
                "masteryProb": vw["masteryProb"], "wrongCount": vw["wrongCount"],
                "nextReviewAt": vw["nextReviewAt"] or r["created_at"],
                "lessonId": vw.get("lessonId"), "sourceSentenceId": vw.get("sourceSentenceId"),
                "sourceStartMs": vw.get("sourceStartMs"), "originLabel": vw.get("originLabel"),
            })
        # 闪卡：到期的闪卡
        f_rows = conn.execute(
            "SELECT f.*, (SELECT title FROM lessons_meta m WHERE m.lesson_id=f.lesson_id) AS lesson_title "
            "FROM flashcards f WHERE f.user_id=? ORDER BY f.next_review_at, f.created_at", (uid,)).fetchall()
        card_due = []
        for r in f_rows:
            if not mastery.is_due(r["next_review_at"]):
                continue
            v = _flashcard_view(r)
            card_due.append({
                "kind": "flashcard", "id": v["cardId"], "cardId": v["cardId"],
                "title": v["front"][:80], "front": v["front"], "back": v["back"],
                "sourceQuote": v["sourceQuote"], "sourceStartMs": v["sourceStartMs"],
                "sourcePageNo": v["sourcePageNo"], "lessonId": v["lessonId"],
                "lessonTitle": v["lessonTitle"], "intervalDays": v["intervalDays"],
                "nextReviewAt": v["nextReviewAt"] or v["createdAt"],
            })

        merged = wrong_due + card_due
        merged.sort(key=lambda x: (x.get("nextReviewAt") or "", 0 if x["kind"] == "wrong" else 1))

        day_start = mastery.now_dt().replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
        done_today = conn.execute(
            "SELECT COUNT(*) c FROM review_events WHERE user_id=? AND created_at>=?",
            (uid, day_start)).fetchone()["c"]
        done_wrong_today = conn.execute(
            "SELECT COUNT(*) c FROM review_events WHERE user_id=? AND target_kind='wrong' AND created_at>=?",
            (uid, day_start)).fetchone()["c"]
        done_card_today = conn.execute(
            "SELECT COUNT(*) c FROM review_events WHERE user_id=? AND target_kind='flashcard' AND created_at>=?",
            (uid, day_start)).fetchone()["c"]
        return {
            "date": mastery.now_dt().date().isoformat(),
            "wrongDue": len(wrong_due), "flashcardDue": len(card_due), "total": len(merged),
            "completedToday": int(done_today or 0),
            "wrongReviewedToday": int(done_wrong_today or 0),
            "flashcardsReviewedToday": int(done_card_today or 0),
            "intervalDays": list(mastery.EBBINGHAUS_DAYS),
            "items": merged[:limit],
        }
