# -*- coding: utf-8 -*-
"""学习闭环端点（契约 v0.3.0-draft；设计依据 docs/reports/2026-12-21-learning-loop-design.md）。

七环后端：解释（AI）→ 资源（本地池关键词匹配，诚实口径 matchedBy=pool-keyword）
→ 测验（服务端判分）→ 计划（确定性生成，重生成保留 done）→ 结业测试（全 done 才放行）
→ 画像/签到（服务端日期算 streak，积分由真实活动推导）→ 课程分区/课时列表。

错误口径沿用 app.py：404 不存在 / 422 参数非法 / 409 状态冲突，
Error{code,message,requestId}（requestId 由 app 的全局 HTTPException 处理器补）。
AI 失败（含 dashscope 未配 key / 解析重试后仍失败）→ 502 AI_FAILED，不静默假成功。
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from . import ai as ai_mod
from . import auth_lib, grounding as ground, resource_lib, storage

router = APIRouter(prefix="/api/v1")


def err(status: int, code: str, message: str, **extra):
    """与 app.err 同构；app 的全局处理器统一补 requestId。"""
    raise HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


# ---------- 资源池（资源库 v2：resource_lib 统一提供种子＋公共投稿；/resources 完整端点见 resources.py） ----------

def _match_resources(keywords: list[str], major: str | None = None,
                     grade: str | None = None, limit: int = 8) -> list[dict]:
    """池内关键词匹配：kw 命中 title/tags（不区分大小写）；命中数降序，池序稳定。"""
    return resource_lib.match_public_resources(keywords, major, grade, limit)


def _latest_done(conn, lesson_id: str):
    return conn.execute(
        "SELECT * FROM jobs WHERE lesson_id=? AND status='done' "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1", (lesson_id,)).fetchone()


def _require_lesson(conn, lesson_id: str):
    if conn.execute("SELECT 1 FROM lessons WHERE lesson_id=?",
                    (lesson_id,)).fetchone() is None:
        err(404, "LESSON_NOT_FOUND", f"课时 {lesson_id} 不存在")


def _ai_or_502(fn, *args):
    try:
        return fn(*args)
    except ai_mod.AIError as e:
        err(502, "AI_FAILED", str(e))


# ---------- AI 无处不在 v1（2026-12-22）：课时上下文 / 自动产出 / 学情简报 ----------

def _lesson_ctx(conn, lesson_id: str) -> dict | None:
    """聚合「最新已完成结果 + 标题 + 疑点」为统一的课时上下文（供 AI 能力复用）。

    2026-12-23 起不再截断：保留全部句子/页面/全部画面 OCR（ocrPages），
    供 AI 速览/自测做全文覆盖与引用证据绑定。
    """
    done = _latest_done(conn, lesson_id)
    if done is None:
        return None
    result = storage.loads(done["result_json"])
    meta = conn.execute("SELECT title FROM lessons_meta WHERE lesson_id=?",
                        (lesson_id,)).fetchone()
    title = (meta["title"] if meta else None) or "课堂讲解"
    sentences = [{"id": s["id"], "text": s.get("text") or "",
                  "startMs": int(s.get("startMs") or 0),
                  "endMs": int(s.get("endMs") or 0),
                  "pageNo": s.get("pageNo")}
                 for s in result.get("sentences", []) if s.get("id")]
    raw_pages = result.get("pages", [])
    pages = [{"pageNo": p.get("pageNo"), "title": p.get("title") or "",
              "startMs": int(p.get("startMs") or 0),
              "endMs": int(p.get("endMs") or 0),
              "points": [pt.get("text") if isinstance(pt, dict) else str(pt)
                         for pt in (p.get("points") or []) if pt]}
             for p in raw_pages]
    doubts = [{"text": d.get("note") or ""} for d in result.get("doubts", [])
              if d.get("note")]
    # 画面 OCR 原文（保留软件标题栏/界面文字）：不再只取前 10 页/每段 700 字
    visual_texts: list[str] = []
    ocr_pages: list[dict] = []
    for i, vp in enumerate(result.get("visualPages") or []):
        raw_txt = str(vp.get("ocrText") or "")
        txt = " ".join(raw_txt.split())
        if not txt:
            continue
        pno = None
        if i < len(raw_pages) and raw_pages[i].get("pageNo") is not None:
            pno = raw_pages[i].get("pageNo")
        else:
            pno = i + 1
        try:
            pno = int(pno)
        except (TypeError, ValueError):
            pno = i + 1
        ocr_pages.append({"pageNo": pno, "text": raw_txt})
        visual_texts.append(txt)
    return {"lessonId": lesson_id, "title": title, "sentences": sentences,
            "pages": pages, "visualTexts": visual_texts, "ocrPages": ocr_pages,
            "doubts": doubts}


def _ctx_material_texts(ctx: dict, limit: int | None = None) -> list[str]:
    """AI 素材文本（全量，不默认截 12 句）：优先转写句；静音录屏回退页面要点。"""
    texts = [s["text"] for s in ctx.get("sentences") or []
             if (s.get("text") or "").strip()]
    if not texts:
        for p in ctx.get("pages") or []:
            texts.extend(str(pt).strip() for pt in (p.get("points") or [])
                         if str(pt).strip())
    return texts if limit is None else texts[:limit]


def _ctx_quiz_material(ctx: dict, n_blocks: int = 4) -> tuple[list[str], list[dict]]:
    """自测素材：按全课时间轴均分块（开头/中段/结尾都进模型）＋完整证据块。"""
    chunks = ai_mod.evidence_chunks(ctx)
    texts = ai_mod.timeline_blocks(ctx, n_blocks=n_blocks, block_chars=3200)
    if not texts:
        # 极简/旧结构兜底
        texts = ["\n".join(_ctx_material_texts(ctx))] if _ctx_material_texts(ctx) else []
    return texts, chunks


def _ctx_has_material(ctx: dict) -> bool:
    return bool(_ctx_material_texts(ctx)) or bool(ctx.get("ocrPages"))


def _weak_points(conn, limit: int = 5) -> tuple[list[dict], int]:
    """跨测验统计「最近一次仍答错」的题（复合键 quizId:questionId），返回 (前 N 条, 总数)。"""
    last: dict[str, dict] = {}
    rows = conn.execute(
        "SELECT qa.quiz_id, qa.answers_json, qa.per_question_json, q.questions_json, q.lesson_id "
        "FROM quiz_answers qa JOIN quizzes q ON q.quiz_id=qa.quiz_id "
        "ORDER BY qa.created_at, qa.id").fetchall()
    for r in rows:
        qs = {q["id"]: q for q in storage.loads(r["questions_json"])}
        cols = set(r.keys())
        per_list = storage.loads(r["per_question_json"], []) if "per_question_json" in cols and r["per_question_json"] else []
        per_map = {p["questionId"]: p for p in per_list if isinstance(p, dict) and p.get("questionId")}
        for a in storage.loads(r["answers_json"]):
            q = qs.get(a["questionId"])
            if q is None:
                continue
            key = f"{r['quiz_id']}:{a['questionId']}"
            ok_val = bool(per_map[a["questionId"]].get("correct")) if a["questionId"] in per_map else (
                a.get("choice") is not None and a.get("choice") == q.get("answerIndex"))
            last[key] = {"key": key, "lessonId": r["lesson_id"], "quizId": r["quiz_id"],
                         "questionId": a["questionId"], "stem": q["stem"],
                         "correct": ok_val}
    weak = [v for v in last.values() if not v["correct"]]
    return weak[:limit], len(weak)


def _quiz_grounded(questions: list[dict], ctx: dict | None) -> bool:
    """随堂自测是否事实越界：材料外实体/术语错配 + 选项重复近似。"""
    if not ctx or not questions:
        return True
    source_text = ai_mod.lesson_material_text(ctx)
    fams = ground.mentioned_families(source_text)
    for q in questions:
        if not isinstance(q, dict):
            return False
        text = "\n".join([str(q.get("stem") or ""),
                          " ".join(str(x) for x in (q.get("options") or [])),
                          str(q.get("analysis") or "")])
        if ground.entity_violations(text, source_text):
            return False
        if ground.terminology_violations(text, fams):
            return False
        if ground.options_quality_violations(q.get("options") or []):
            return False
    return True


def _quiz_citations_valid(questions: list[dict], ctx: dict | None) -> bool:
    """随堂自测每题必须有真实证据引用（句或画面），且与题干/正确选项有关联。"""
    if not ctx or not questions:
        return True
    chunks = ai_mod.evidence_chunks(ctx)
    by_sid = {c["sentenceId"]: c for c in chunks if c["kind"] == "sentence"}
    by_pno = {int(c["pageNo"]): c for c in chunks if c["kind"] == "page"}
    for q in questions:
        if not isinstance(q, dict):
            return False
        opts = q.get("options") or []
        idx = q.get("answerIndex")
        claim = str(q.get("stem") or "") + " "
        if isinstance(idx, int) and 0 <= idx < len(opts):
            claim += str(opts[idx])
        cited = []
        sid = q.get("sentenceId")
        if sid:
            if sid not in by_sid:
                return False
            cited.append(by_sid[sid])
        pno = q.get("pageNo")
        if pno is not None:
            try:
                pno = int(pno)
            except (TypeError, ValueError):
                return False
            if pno not in by_pno:
                return False
            cited.append(by_pno[pno])
        if not cited:
            return False
        # 与生成期 bind_claim_evidence 口径一致：题干/选项词面覆盖达标，
        # 或题目携带的逐字原句 quote 真实出现在该被引块文本中（防止合法改写被误判 stale 反复重出）。
        if not any(
            ground.evidence_score(claim, c["text"]) >= ai_mod.CACHED_CITE_MIN_SCORE
            or (str(q.get("quote") or "").strip()
                and ground.quote_supported(str(q.get("quote") or "").strip(), c["text"]))
            for c in cited
        ):
            return False
    return True


def _ctx_material_hints(ctx: dict) -> list[str]:
    """给命题模型的材料锚点提示：从全量材料抽取实锤实体 + 关键画面 OCR 页。"""
    source = ai_mod.lesson_material_text(ctx)
    hints: list[str] = []
    for a in ground.tool_anchors(source):
        mentions = "、".join(a.get("sourceMentions") or [])
        line = f"材料实锤实体：{a['label']}" + (f"（原文：{mentions}）" if mentions else "")
        if line not in hints:
            hints.append(line)
    for v in (ctx.get("ocrPages") or [])[:3]:
        txt = " ".join(str((v or {}).get("text") or "").split())
        if txt and not any(txt[:80] in h for h in hints):
            hints.append(txt[:320])
    if len(hints) < 4:
        for p in (ctx.get("pages") or [])[:4]:
            title = str(p.get("title") or "").strip()
            if title and not any(title[:40] in h for h in hints):
                hints.append(title[:180])
    return hints[:6]


def _quiz_cache_current(row, questions: list[dict], ctx: dict | None) -> bool:
    """随堂自测缓存是否仍有效：版本/材料指纹/事实校验/选项质检/证据引用。"""
    if not ctx or not questions:
        return False
    keys = row.keys() if hasattr(row, "keys") else []
    meta = storage.loads(row["meta_json"], {}) if "meta_json" in keys else {}
    if meta.get("version") != ai_mod.QUIZ_VERSION \
            or meta.get("groundingVersion") != ground.GROUNDING_VERSION \
            or meta.get("fingerprint") != ai_mod.material_fingerprint(ctx):
        return False
    if not _quiz_grounded(questions, ctx):
        return False
    provider = (row["provider"] if "provider" in keys else "") or ""
    if provider == "dashscope" and not _quiz_citations_valid(questions, ctx):
        return False
    return True


def _is_shared_auto_quiz(row) -> bool:
    """课内系统生成的共享随堂自测（区别于用户手动创建的私人 quiz 或按用户物化的副本）。

    特征：kind='practice'、非计划结业测验、归属公共演示用户（DEMO_USER_ID）且 meta 由 _ensure_auto_quiz 写入版本/指纹。
    """
    keys = row.keys() if hasattr(row, "keys") else []
    if row["kind"] != "practice":
        return False
    if "plan_id" in keys and row["plan_id"]:
        return False
    uid = row["user_id"] if "user_id" in keys and row["user_id"] else storage.DEMO_USER_ID
    if uid != storage.DEMO_USER_ID:
        return False
    meta = storage.loads(row["meta_json"], {}) if "meta_json" in keys else {}
    return bool(isinstance(meta, dict) and (meta.get("version") or meta.get("fingerprint")))


def _find_shared_auto_quiz(conn, lesson_id: str):
    rows = conn.execute(
        "SELECT * FROM quizzes WHERE lesson_id=? AND kind='practice' "
        "ORDER BY created_at, rowid", (lesson_id,)).fetchall()
    for r in rows:
        if _is_shared_auto_quiz(r):
            return r
    return None


def _materialize_user_quiz(conn, shared_row, user_id: str) -> str:
    """为登录用户物化（或复用）一份共享自动自测的个人副本，作答、成绩与错题只归属该用户。"""
    src_qid = shared_row["quiz_id"]
    for r in conn.execute(
            "SELECT quiz_id, meta_json FROM quizzes WHERE lesson_id=? AND user_id=? AND kind='practice' "
            "ORDER BY created_at, rowid", (shared_row["lesson_id"], user_id)).fetchall():
        m = storage.loads(r["meta_json"], {})
        if isinstance(m, dict) and m.get("sharedFrom") == src_qid:
            return r["quiz_id"]
    meta = storage.loads(shared_row["meta_json"], {}) or {}
    meta = dict(meta, sharedFrom=src_qid)
    saved = _save_quiz(conn, shared_row["lesson_id"], storage.loads(shared_row["questions_json"], []),
                       shared_row["provider"], kind="practice", plan_id=None,
                       user_id=user_id, meta=meta)
    return saved["quiz_id"]


def _ensure_auto_quiz(lesson_id: str) -> str | None:
    """自动随堂自测：已有 practice 测验且版本/材料/事实/证据仍有效则复用；否则重出。

    - 每份自动测验写入 meta_json：quiz 版本 + grounding 版本 + 材料指纹；
    - 出题使用全课时间轴分块（开头/中段/结尾）+ 句级/画面级证据块，每题绑定真实引用；
    - 真模型两次仍无法通过事实/证据/选项/答案复核 → 规则兜底题（provider=rule-fallback）；
    - 已有作答历史的测验保留不删（不破坏用户记录），即使版本升级也不覆盖旧作答。
    LLM 调用放在数据库事务之外（SQLite 单写者，短事务）。"""
    with storage.db() as conn:
        row = _find_shared_auto_quiz(conn, lesson_id)
        ctx = _lesson_ctx(conn, lesson_id)
        if row is not None:
            questions = storage.loads(row["questions_json"], [])
            if _quiz_cache_current(row, questions, ctx):
                return row["quiz_id"]
            answered = conn.execute("SELECT COUNT(*) c FROM quiz_answers WHERE quiz_id=?",
                                    (row["quiz_id"],)).fetchone()["c"]
            if answered > 0:
                return row["quiz_id"]
            conn.execute("DELETE FROM quizzes WHERE quiz_id=? AND kind='practice'",
                         (row["quiz_id"],))
    if ctx is None:
        return None
    texts, chunks = _ctx_quiz_material(ctx)
    if not texts:
        return None
    hints = _ctx_material_hints(ctx)
    meta = {
        "version": ai_mod.QUIZ_VERSION,
        "groundingVersion": ground.GROUNDING_VERSION,
        "fingerprint": ai_mod.material_fingerprint(ctx),
    }
    provider = ai_mod.get_ai()
    provider_used = provider.name
    try:
        qs = provider.make_quiz(texts, 3, material_hints=hints, evidence_chunks=chunks)
    except ai_mod.AIError as e:
        import logging
        logging.getLogger("classlens.auto").warning(
            "auto quiz failed facts/evidence, using extractive fallback lesson=%s: %s",
            lesson_id, e)
        qs = ai_mod.extractive_quiz(texts, 3)
        provider_used = "rule-fallback"
    # 非真模型（mock 演示/规则兜底）若题目缺少引用，尽量补上真实证据便于前端/缓存校验
    for q in qs:
        if not isinstance(q, dict):
            continue
        if not q.get("sentenceId") and q.get("pageNo") is None:
            ev = ai_mod.bind_claim_evidence(ai_mod._quiz_claim(q), chunks,
                                            quote=q.get("quote") or "")
            if ev:
                q["sentenceId"] = ev.get("sentenceId")
                if ev.get("pageNo") is not None:
                    q["pageNo"] = ev["pageNo"]
    with storage.db() as conn:
        row = _find_shared_auto_quiz(conn, lesson_id)
        if row is not None:  # 并发生成去重：复用先落库的共享自动自测
            return row["quiz_id"]
        saved = _save_quiz(conn, lesson_id, qs, provider_used, kind="practice", meta=meta)
        return saved["quiz_id"]


def auto_produce(lesson_id: str) -> dict:
    """任务 done 后自动产出（AI 自动化）：AI 速览 → 3 题随堂自测。

    幂等：已有 brief 不重复调模型；已有 practice 测验则复用。
    任何一步失败只记日志不抛出——绝不影响 job 的 done 状态。
    每个 LLM 调用都发生在数据库事务之外（见 _ensure_auto_quiz 注释）。
    学习计划不在此处落库（契约：done 后 GET /plan 仍为 404，直到用户/前端主动生成）；
    课时页拿到 brief.planId=null 时由前端静默调用 POST /plan 完成「零点击」自动产出。
    """
    import logging
    log = logging.getLogger("classlens.auto")
    out = {"brief": False, "quiz": False, "studyNotes": False}
    try:
        with storage.db() as conn:
            if conn.execute("SELECT 1 FROM lessons WHERE lesson_id=?",
                            (lesson_id,)).fetchone() is None:
                return out
            row = conn.execute("SELECT brief_json FROM lesson_briefs WHERE lesson_id=?",
                               (lesson_id,)).fetchone()
            ctx = _lesson_ctx(conn, lesson_id)
        # 静音录屏没有转写句：只要页面有要点（画面 OCR 兜底）也照常自动产出速览与自测
        if ctx and _ctx_has_material(ctx):
            need_brief = True
            if row is not None:
                cached = storage.loads(row["brief_json"], {})
                # 版本/材料指纹/实体/引用语义任一项不通过 → 缓存失效自动重算
                need_brief = not ai_mod.brief_is_current(cached, ctx)
            if need_brief:
                provider = ai_mod.get_ai()
                try:
                    brief = provider.lesson_brief(ctx)
                    brief_provider = brief.pop("_provider", provider.name)
                    brief = ai_mod.stamp_brief(brief, ctx)
                    with storage.db() as conn:
                        conn.execute(
                            "INSERT INTO lesson_briefs(lesson_id, provider,"
                            " brief_json, generated_at) VALUES (?,?,?,?) "
                            "ON CONFLICT(lesson_id) DO UPDATE SET provider=excluded.provider,"
                            " brief_json=excluded.brief_json, generated_at=excluded.generated_at",
                            (lesson_id, brief_provider, storage.dumps(brief),
                             storage.now_iso()))
                    out["brief"] = True
                except ai_mod.AIError as e:
                    log.warning("auto brief failed lesson=%s: %s", lesson_id, e)
        qid = _ensure_auto_quiz(lesson_id)
        if qid:
            with storage.db() as conn:
                conn.execute("UPDATE lesson_briefs SET auto_quiz_id=? WHERE lesson_id=?",
                             (qid, lesson_id))
            out["quiz"] = True
        # 逐页学习笔记（知识点/讲解/要点）：PPT、课时页、导出笔记共用同一份；best-effort
        try:
            from . import study_notes
            study_notes.ensure_notes(lesson_id)
            out["studyNotes"] = True
        except Exception as e:  # noqa: BLE001
            log.warning("auto study-notes failed lesson=%s: %s", lesson_id, e)
    except Exception:  # noqa: BLE001 —— 自动产出失败不能影响 job done
        log.exception("auto_produce failed lesson=%s", lesson_id)
    return out


def _brief_next_action(conn, quiz_row, plan_row) -> dict:
    """按真实状态给「下一步」建议：自测未做→去自测；自测有错→重做；计划未完→看计划；否则去提问。"""
    if quiz_row is not None:
        answered = conn.execute("SELECT COUNT(*) c FROM quiz_answers WHERE quiz_id=?",
                                (quiz_row["quiz_id"],)).fetchone()["c"]
        if answered == 0:
            return {"text": "先花 2 分钟做 3 道随堂自测，检验刚才的 AI 速览。",
                    "label": "开始自测", "action": "quiz"}
        last = conn.execute(
            "SELECT score, total FROM quiz_answers WHERE quiz_id=? "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (quiz_row["quiz_id"],)).fetchone()
        if last is not None and last["score"] < last["total"]:
            return {"text": f"随堂自测答对 {last['score']}/{last['total']}："
                            "用提示阶梯重做错题，再继续学习计划。",
                    "label": "重做自测", "action": "quiz"}
    if plan_row is None:
        return {"text": "把本课时的疑点、错题和资源整理成一张可打勾的学习清单。",
                "label": "生成学习计划", "action": "plan"}
    pending = conn.execute(
        "SELECT COUNT(*) c FROM plan_items WHERE plan_id=? AND status!='done'",
        (plan_row["plan_id"],)).fetchone()["c"]
    if pending > 0:
        return {"text": f"学习计划还有 {pending} 项待完成，按计划逐项打勾。",
                "label": "查看计划", "action": "plan"}
    return {"text": "还有没弄懂的点？在右侧「AI 学伴」直接追问，回答会带课堂原句出处。",
            "label": "去提问", "action": "chat"}


# ---------- 解释 ----------

class ExplanationRequest(BaseModel):
    sentenceId: Optional[str] = None
    doubtMarkId: Optional[str] = None
    question: Optional[str] = None


@router.post("/lessons/{lessonId}/explanations", status_code=201)
def create_explanation(lessonId: str, body: ExplanationRequest):
    sentence_id = (body.sentenceId or "").strip() or None
    mark_id = (body.doubtMarkId or "").strip() or None
    question = (body.question or "").strip() or None
    if not (sentence_id or mark_id or question):
        err(422, "INVALID_REQUEST", "sentenceId / doubtMarkId / question 至少提供一个")
    with storage.db() as conn:
        _require_lesson(conn, lessonId)
        done = _latest_done(conn, lessonId)
        result = storage.loads(done["result_json"]) if done is not None else None
        if sentence_id:
            if result is None:
                err(404, "RESULT_NOT_FOUND", f"课时 {lessonId} 暂无已完成结果")
            sent = next((s for s in result["sentences"] if s["id"] == sentence_id), None)
            if sent is None:
                err(422, "INVALID_REQUEST", f"sentenceId {sentence_id} 不在课时结果中")
            context = sent["text"]
        elif mark_id:
            mark = conn.execute("SELECT * FROM marks WHERE lesson_id=? AND mark_id=?",
                                (lessonId, mark_id)).fetchone()
            if mark is None:
                err(404, "MARK_NOT_FOUND", f"疑点锚 {mark_id} 不存在")
            context = mark["note"] or f"课堂疑点标记（{mark['at_ms']}ms 处）"
            if result is not None:
                doubt = next((d for d in result.get("doubts", [])
                              if d["markId"] == mark_id), None)
                if doubt is not None:
                    sent = next((s for s in result["sentences"]
                                 if s["id"] == doubt.get("sentenceId")), None)
                    if sent is not None:
                        context = sent["text"]
        else:
            context = question
        provider = ai_mod.get_ai()
        res = _ai_or_502(provider.explain, context, question)
        exp_id = storage.new_id("exp")
        created = storage.now_iso()
        conn.execute(
            "INSERT INTO explanations(id, lesson_id, sentence_id, doubt_mark_id,"
            " question, context_text, text, keywords_json, provider, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (exp_id, lessonId, sentence_id, mark_id, question, context,
             res["text"], storage.dumps(res["keywords"]), provider.name, created))
    return {"id": exp_id, "lessonId": lessonId, "sentenceId": sentence_id,
            "doubtMarkId": mark_id, "text": res["text"], "keywords": res["keywords"],
            "provider": provider.name, "createdAt": created}


# ---------- 测验 ----------

class QuizRequest(BaseModel):
    sentenceIds: Optional[list[str]] = None
    explanationId: Optional[str] = None
    count: int = Field(default=2, ge=1, le=5)


def _quiz_view(row) -> dict:
    # answerIndex 随出题响应下发（契约允许实现决定；判分始终以服务端存储为准）
    return {"quizId": row["quiz_id"], "lessonId": row["lesson_id"],
            "kind": row["kind"], "provider": row["provider"],
            "createdAt": row["created_at"],
            "questions": storage.loads(row["questions_json"])}


def _save_quiz(conn, lesson_id: str, questions: list[dict], provider: str,
               kind: str = "practice", plan_id: str | None = None,
               user_id: str = storage.DEMO_USER_ID, meta: dict | None = None) -> dict:
    quiz_id = storage.new_id("qz")
    numbered = [dict(q, id=f"q_{i:02d}") for i, q in enumerate(questions, 1)]
    created = storage.now_iso()
    conn.execute(
        "INSERT INTO quizzes(quiz_id, lesson_id, kind, plan_id, provider,"
        " questions_json, meta_json, user_id, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (quiz_id, lesson_id, kind, plan_id, provider, storage.dumps(numbered),
         storage.dumps(meta or {}), user_id, created))
    return {"quiz_id": quiz_id, "lesson_id": lesson_id, "kind": kind,
            "provider": provider, "created_at": created,
            "questions_json": storage.dumps(numbered)}


@router.post("/lessons/{lessonId}/quizzes", status_code=201)
def create_quiz(lessonId: str, body: QuizRequest, request: Request):
    with storage.db() as conn:
        _require_lesson(conn, lessonId)
        texts: list[str] = []
        if body.sentenceIds:
            done = _latest_done(conn, lessonId)
            if done is None:
                err(404, "RESULT_NOT_FOUND", f"课时 {lessonId} 暂无已完成结果")
            result = storage.loads(done["result_json"])
            by_id = {s["id"]: s for s in result["sentences"]}
            for sid in body.sentenceIds:
                if sid not in by_id:
                    err(422, "INVALID_REQUEST", f"sentenceId {sid} 不在课时结果中")
                texts.append(by_id[sid]["text"])
        if body.explanationId:
            exp = conn.execute("SELECT * FROM explanations WHERE id=? AND lesson_id=?",
                               (body.explanationId, lessonId)).fetchone()
            if exp is None:
                err(404, "EXPLANATION_NOT_FOUND", f"解释 {body.explanationId} 不存在")
            texts.append(exp["context_text"])
        if not texts:
            err(422, "INVALID_REQUEST", "sentenceIds / explanationId 至少提供一个")
        provider = ai_mod.get_ai()
        questions = _ai_or_502(provider.make_quiz, texts, body.count)
        user_id = auth_lib.user_id_for_request(conn, request)
        row = _save_quiz(conn, lessonId, questions, provider.name, user_id=user_id)
    return _quiz_view(row)


class AnswerItem(BaseModel):
    questionId: str
    # 单选/判断用 choice（0 起始选项下标，按题目实际选项数校验）；多选用 choices；填空/简答用 text
    choice: Optional[int] = Field(default=None, ge=0, le=9)
    choices: Optional[list[int]] = Field(default=None, max_length=12)
    text: Optional[str] = Field(default=None, max_length=8000)


class QuizAnswersRequest(BaseModel):
    answers: list[AnswerItem]


def _answer_sort_key_ok(q: dict) -> int:
    return len(q.get("options") or []) or (2 if (q.get("type") or "single") == "judge" else 4)


@router.post("/quizzes/{quizId}/answers")
def submit_answers(quizId: str, body: QuizAnswersRequest, request: Request):
    if not body.answers:
        err(422, "INVALID_REQUEST", "answers 不能为空")
    with storage.db() as conn:
        row = conn.execute("SELECT * FROM quizzes WHERE quiz_id=?", (quizId,)).fetchone()
        if row is None:
            err(404, "QUIZ_NOT_FOUND", f"测验 {quizId} 不存在")
        current_uid = auth_lib.user_id_for_request(conn, request)
        quiz_uid = row["user_id"] if "user_id" in row.keys() and row["user_id"] else storage.DEMO_USER_ID
        if quiz_uid != current_uid:
            if _is_shared_auto_quiz(row):
                # 课内共享自动自测：为当前登录用户物化个人副本后再判分，错题/掌握度仅归属当前用户
                quizId = _materialize_user_quiz(conn, row, current_uid)
                row = conn.execute("SELECT * FROM quizzes WHERE quiz_id=?", (quizId,)).fetchone()
                quiz_uid = current_uid
            else:
                err(403, "QUIZ_FORBIDDEN", "无权提交其他账号的测验")
        questions = storage.loads(row["questions_json"])
        by_id = {q["id"]: q for q in questions}
        chosen: dict[str, int] = {}
        sub_map: dict[str, AnswerItem] = {}
        for a in body.answers:
            if a.questionId not in by_id:
                err(422, "INVALID_REQUEST", f"questionId {a.questionId} 不属于该测验")
            if a.questionId in sub_map:
                err(422, "INVALID_REQUEST", f"questionId {a.questionId} 重复作答")
            sub_map[a.questionId] = a
            q = by_id[a.questionId]
            qtype = q.get("type") or "single"
            opts_len = _answer_sort_key_ok(q)
            if qtype in ("single", "judge"):
                idx = a.choice if a.choice is not None else (
                    a.choices[0] if isinstance(a.choices, list) and len(a.choices) == 1 else None)
                if not isinstance(idx, int) or isinstance(idx, bool):
                    err(422, "INVALID_REQUEST", f"题目 {a.questionId} 需提交 choice 选项下标")
                if idx < 0 or idx >= opts_len or (qtype == "judge" and idx not in (0, 1)):
                    err(422, "INVALID_REQUEST", f"choice {idx} 超出题目选项范围（共 {opts_len} 个选项）")
                chosen[a.questionId] = idx
            elif qtype == "multi":
                raw = a.choices if a.choices is not None else (
                    [a.choice] if a.choice is not None else None)
                if not raw or not isinstance(raw, list):
                    err(422, "INVALID_REQUEST", f"多选题 {a.questionId} 需通过 choices 提交所选选项")
                for ci in raw:
                    if not isinstance(ci, int) or isinstance(ci, bool) or ci < 0 or ci >= max(opts_len, 1):
                        err(422, "INVALID_REQUEST", f"多选题 {a.questionId} 选项下标 {ci} 超出范围")
            else:
                if a.text is None:
                    err(422, "INVALID_REQUEST", f"题目 {a.questionId} 为填空/主观题，需通过 text 提交作答内容")

        from . import assessment_lib, grading as grading_mod
        per, score = [], 0
        has_points = any(q.get("points") is not None for q in questions)
        total_pts = 0.0
        earned_pts = 0.0
        graded_map: dict[str, dict] = {}
        for q in questions:  # 未提交的题在总分中计错，但不自动塞入错题本
            ans_idx = q.get("answerIndex") if isinstance(q.get("answerIndex"), int) and not isinstance(q.get("answerIndex"), bool) else -1
            a = sub_map.get(q["id"])
            if a is not None:
                g = grading_mod.grade_answer(q, choice=a.choice, choices=a.choices, text=a.text, allow_ai=True)
                graded_map[q["id"]] = g
            else:
                g = grading_mod.grade_answer(q, allow_ai=False)
                g["judgeNote"] = "未作答"
                g["userAnswerLabel"] = ""
            correct = bool(g["correct"])
            score += int(correct)
            q_pts = float(q.get("points") or 0) if q.get("points") is not None else 0.0
            total_pts += q_pts
            if correct:
                earned_pts += q_pts
            per.append({"questionId": q["id"], "correct": correct,
                        "answerIndex": ans_idx, "analysis": str(q.get("analysis") or ""),
                        # 测评 v1 快照字段（旧字段保持兼容）
                        "stem": q.get("stem"), "options": q.get("options"),
                        "answerText": q.get("answerText"),
                        "answerLabel": g.get("answerLabel") or "",
                        "bankQuestionId": q.get("bankQuestionId"),
                        "qtype": q.get("type") or "single",
                        "source": q.get("sourceName") or q.get("source"),
                        "sourceNo": q.get("sourceNo"),
                        "verified": bool(q.get("verified", False)),
                        "domain": q.get("domain"), "category": q.get("category"),
                        "subcategory": q.get("subcategory"), "tags": q.get("tags") or [],
                        # 判分分级与溯源字段
                        "gradingMode": g.get("gradingMode") or "deterministic",
                        "aiJudged": bool(g.get("aiJudged")),
                        "pendingReview": bool(g.get("pendingReview")),
                        "judgeNote": str(g.get("judgeNote") or ""),
                        "userAnswerLabel": str(g.get("userAnswerLabel") or ""),
                        "answerIndices": list(q.get("answerIndices") or ([] if q.get("type") != "multi" else grading_mod.multi_answer_indices(q))),
                        "submitted": a is not None,
                        "wrongId": None})
            if has_points:
                per[-1]["points"] = q_pts
                per[-1]["earnedPoints"] = round(q_pts if correct else 0.0, 1)
        submitted_qids = {a.questionId for a in body.answers}
        # 测评错题本与掌握度同步（答错自动收录、答对按掌握概率推进；重要度 stars 不变）
        try:
            assessment_lib.sync_quiz_result(conn, quizId, questions, chosen, per, user_id=quiz_uid,
                                            graded=graded_map, submitted_qids=submitted_qids)
        except Exception as exc:  # noqa: BLE001 —— 错题同步失败不影响判分主流程
            import logging
            logging.getLogger(__name__).warning("sync wrong questions failed: %s", exc)
        raw_answers = []
        for a in body.answers:
            d = {"questionId": a.questionId, "choice": a.choice}
            if a.choices is not None:
                d["choices"] = a.choices
            if a.text is not None:
                d["text"] = a.text
            raw_answers.append(d)
        cols_info = {r["name"] for r in conn.execute("PRAGMA table_info(quiz_answers)")}
        if "per_question_json" in cols_info:
            conn.execute(
                "INSERT INTO quiz_answers(quiz_id, score, total, answers_json, per_question_json, created_at)"
                " VALUES (?,?,?,?,?,?)",
                (quizId, score, len(questions), storage.dumps(raw_answers),
                 storage.dumps(per), storage.now_iso()))
        else:
            conn.execute(
                "INSERT INTO quiz_answers(quiz_id, score, total, answers_json, created_at)"
                " VALUES (?,?,?,?,?)",
                (quizId, score, len(questions), storage.dumps(raw_answers), storage.now_iso()))
    out_res = {"quizId": quizId, "score": score, "total": len(questions), "perQuestion": per}
    if has_points:
        out_res["earnedPoints"] = round(earned_pts, 1)
        out_res["totalPoints"] = round(total_pts, 1)
    return out_res


@router.get("/quizzes/{quizId}/result")
def get_quiz_result(quizId: str, request: Request):
    from . import assessment_lib
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
        try:
            return assessment_lib.get_latest_quiz_result(conn, quizId, user_id=uid)
        except assessment_lib.AssessmentError as e:
            err(e.status, e.code, e.message, **e.details)


class RegradeRequest(BaseModel):
    questionId: str
    correct: bool
    reason: Optional[str] = Field(default=None, max_length=500)


@router.post("/quizzes/{quizId}/regrade")
def regrade_quiz(quizId: str, body: RegradeRequest, request: Request):
    """人工改判（申诉）：用于 AI 语义判分或开放题自评后纠正判分结果并回写掌握度。"""
    from . import assessment_lib
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
        try:
            return assessment_lib.regrade_quiz_item(conn, quizId, body.questionId, bool(body.correct),
                                                   body.reason or "", user_id=uid)
        except assessment_lib.AssessmentError as e:
            err(e.status, e.code, e.message, **e.details)


# ---------- 学习计划 ----------

def _plan_candidates(conn, lesson_id: str) -> list[tuple[str, str, str]]:
    """确定性生成：未解决 marks→doubt、测验错题（最近一次仍错）→weak、解释关键词→resource。"""
    out: list[tuple[str, str, str]] = []
    for m in conn.execute("SELECT * FROM marks WHERE lesson_id=? AND resolved=0 "
                          "ORDER BY created_at, rowid", (lesson_id,)).fetchall():
        title = m["note"] or f"未解决疑点 · {m['at_ms'] // 1000}s 处标记"
        out.append(("doubt", m["mark_id"], title))
    last_correct: dict[str, bool] = {}
    stems: dict[str, str] = {}
    rows = conn.execute(
        "SELECT qa.quiz_id, qa.answers_json, qa.per_question_json, qa.created_at, q.questions_json FROM quiz_answers qa "
        "JOIN quizzes q ON q.quiz_id=qa.quiz_id WHERE q.lesson_id=? "
        "ORDER BY qa.created_at, qa.id", (lesson_id,)).fetchall()
    for r in rows:
        qs = {q["id"]: q for q in storage.loads(r["questions_json"])}
        per_list = storage.loads(r["per_question_json"], []) if "per_question_json" in r.keys() and r["per_question_json"] else []
        per_map = {p["questionId"]: p for p in per_list if isinstance(p, dict) and p.get("questionId")}
        for a in storage.loads(r["answers_json"]):
            q = qs.get(a["questionId"])
            if q is None:
                continue
            # 题号 q_01 等仅在单个测验内唯一：跨测验须带 quizId 前缀，避免错题状态串号
            key = f"{r['quiz_id']}:{a['questionId']}"
            last_correct[key] = (bool(per_map[a["questionId"]].get("correct")) if a["questionId"] in per_map
                                 else (a.get("choice") is not None and a.get("choice") == q.get("answerIndex")))
            stems[key] = q["stem"]
    for key, ok in last_correct.items():
        if not ok:
            out.append(("weak", key, stems[key][:60]))
    keywords: list[str] = []
    # AI 速览已是当前版本时优先采用其主题关键词，避免旧讲解里错误主题（如 JMeter）再污染计划资源
    br = conn.execute("SELECT brief_json FROM lesson_briefs WHERE lesson_id=?",
                      (lesson_id,)).fetchone()
    brief = storage.loads(br["brief_json"]) if br is not None else None
    ctx = _lesson_ctx(conn, lesson_id)
    if brief and ctx is not None and ai_mod.brief_is_current(brief, ctx):
        raw = brief.get("keywords") or []
        keywords = [k.strip() for k in raw
                    if isinstance(k, str) and k.strip()
                    and not any(ch.isspace() for ch in k.strip())
                    and k.strip().lower() not in ground._GENERIC_TECH_WORDS]
    else:
        for e in conn.execute("SELECT keywords_json FROM explanations WHERE lesson_id=? "
                              "ORDER BY created_at, rowid", (lesson_id,)).fetchall():
            for k in storage.loads(e["keywords_json"]):
                if isinstance(k, str) and k.strip() and k not in keywords:
                    keywords.append(k)
    if keywords:
        for res in _match_resources(keywords, limit=3):
            out.append(("resource", res["id"], res["title"]))
    return out


def _plan_resource_set(conn, plan_id: str) -> set[tuple[str, str]]:
    return {(r["kind"], r["ref_id"]) for r in conn.execute(
        "SELECT kind, ref_id FROM plan_items WHERE plan_id=? AND kind='resource' AND status!='done'",
        (plan_id,)).fetchall()}


def _plan_needs_refresh(conn, lesson_id: str, plan_id: str) -> bool:
    fresh = {(k, ref) for k, ref, _ in _plan_candidates(conn, lesson_id) if k == "resource"}
    return _plan_resource_set(conn, plan_id) != fresh


def _plan_view(conn, plan_row) -> dict:
    items = [{"id": r["id"], "kind": r["kind"], "refId": r["ref_id"],
              "title": r["title"], "status": r["status"], "order": r["ord"]}
             for r in conn.execute("SELECT * FROM plan_items WHERE plan_id=? "
                                   "ORDER BY ord", (plan_row["plan_id"],)).fetchall()]
    return {"planId": plan_row["plan_id"], "lessonId": plan_row["lesson_id"],
            "generatedAt": plan_row["generated_at"], "items": items,
            "testQuizId": plan_row["test_quiz_id"]}


@router.get("/lessons/{lessonId}/plan")
def get_plan(lessonId: str):
    with storage.db() as conn:
        _require_lesson(conn, lessonId)
        row = conn.execute("SELECT * FROM plans WHERE lesson_id=?", (lessonId,)).fetchone()
        if row is None:
            err(404, "PLAN_NOT_FOUND", f"课时 {lessonId} 尚未生成学习计划")
        # 旧计划中来自错误主题的资源项自动失效重建（保留已完成项）
        if _plan_needs_refresh(conn, lessonId, row["plan_id"]):
            return _generate_plan_in_conn(conn, lessonId)
        return _plan_view(conn, row)


def _generate_plan_in_conn(conn, lessonId: str) -> dict:
    """确定性生成/重生成学习计划（重生成保留 planId 与 done 项）。"""
    old = conn.execute("SELECT * FROM plans WHERE lesson_id=?", (lessonId,)).fetchone()
    done_keys: dict[tuple[str, str], dict] = {}
    if old is not None:
        for r in conn.execute("SELECT * FROM plan_items WHERE plan_id=? AND status='done'",
                              (old["plan_id"],)).fetchall():
            done_keys[(r["kind"], r["ref_id"])] = storage.row_to_dict(r)
    candidates = _plan_candidates(conn, lessonId)
    merged: list[tuple[str, str, str, str]] = []  # (kind, refId, title, status)
    seen = set()
    for kind, ref, title in candidates:
        if (kind, ref) in seen:
            continue
        seen.add((kind, ref))
        status = "done" if (kind, ref) in done_keys else "pending"
        merged.append((kind, ref, title, status))
    # 重生成保留已 done 项：即使来源已解决/不再命中，也保留其完成记录
    for (kind, ref), r in done_keys.items():
        if (kind, ref) not in seen:
            merged.append((kind, ref, r["title"], "done"))
    plan_id = old["plan_id"] if old is not None else storage.new_id("pl")
    generated = storage.now_iso()
    if old is None:
        conn.execute("INSERT INTO plans(plan_id, lesson_id, generated_at) VALUES (?,?,?)",
                     (plan_id, lessonId, generated))
    else:
        conn.execute("UPDATE plans SET generated_at=? WHERE plan_id=?",
                     (generated, plan_id))
        conn.execute("DELETE FROM plan_items WHERE plan_id=?", (plan_id,))
    for i, (kind, ref, title, status) in enumerate(merged, 1):
        conn.execute(
            "INSERT INTO plan_items(id, plan_id, kind, ref_id, title, status, ord)"
            " VALUES (?,?,?,?,?,?,?)",
            (f"pi_{i:02d}", plan_id, kind, ref, title, status, i))
    row = conn.execute("SELECT * FROM plans WHERE plan_id=?", (plan_id,)).fetchone()
    return _plan_view(conn, row)


@router.post("/lessons/{lessonId}/plan", status_code=201)
def generate_plan(lessonId: str):
    with storage.db() as conn:
        _require_lesson(conn, lessonId)
        return _generate_plan_in_conn(conn, lessonId)


class PlanItemPatch(BaseModel):
    status: str


@router.patch("/plans/{planId}/items/{itemId}")
def patch_plan_item(planId: str, itemId: str, body: PlanItemPatch):
    if body.status not in ("pending", "done"):
        err(422, "INVALID_REQUEST", "status 仅支持 pending / done")
    with storage.db() as conn:
        if conn.execute("SELECT 1 FROM plans WHERE plan_id=?", (planId,)).fetchone() is None:
            err(404, "PLAN_NOT_FOUND", f"计划 {planId} 不存在")
        row = conn.execute("SELECT * FROM plan_items WHERE plan_id=? AND id=?",
                           (planId, itemId)).fetchone()
        if row is None:
            err(404, "ITEM_NOT_FOUND", f"计划项 {itemId} 不存在")
        conn.execute("UPDATE plan_items SET status=? WHERE plan_id=? AND id=?",
                     (body.status, planId, itemId))
    return {"id": itemId, "kind": row["kind"], "refId": row["ref_id"],
            "title": row["title"], "status": body.status, "order": row["ord"]}


@router.post("/plans/{planId}/test", status_code=201)
def plan_test(planId: str):
    with storage.db() as conn:
        plan = conn.execute("SELECT * FROM plans WHERE plan_id=?", (planId,)).fetchone()
        if plan is None:
            err(404, "PLAN_NOT_FOUND", f"计划 {planId} 不存在")
        if plan["test_quiz_id"]:
            existing = conn.execute("SELECT * FROM quizzes WHERE quiz_id=?",
                                    (plan["test_quiz_id"],)).fetchone()
            if existing is not None:
                return _quiz_view(existing)
        pending = conn.execute("SELECT COUNT(*) c FROM plan_items WHERE plan_id=? "
                               "AND status!='done'", (planId,)).fetchone()["c"]
        if pending:
            # remaining 为附加字段：设计 §3 前端 toast「还有 N 项未完成」需要
            err(409, "PLAN_NOT_READY", f"还有 {pending} 项未完成，全部完成后才能结业测试",
                remaining=pending)
        lesson_id = plan["lesson_id"]
        texts = [r["context_text"] for r in conn.execute(
            "SELECT context_text FROM explanations WHERE lesson_id=? "
            "ORDER BY created_at, rowid", (lesson_id,)).fetchall()]
        if not texts:
            done = _latest_done(conn, lesson_id)
            if done is not None:
                result = storage.loads(done["result_json"])
                texts = [s["text"] for s in result["sentences"][:6]]
                if not texts:  # 静音录屏：用画面 OCR 要点出结业测试
                    texts = [str(pt.get("text") if isinstance(pt, dict) else pt)
                             for p in result.get("pages", [])
                             for pt in (p.get("points") or [])][:6]
        if not texts:
            texts = [r["title"] for r in conn.execute(
                "SELECT title FROM plan_items WHERE plan_id=? ORDER BY ord",
                (planId,)).fetchall()] or ["课堂学习内容"]
        provider = ai_mod.get_ai()
        questions = _ai_or_502(provider.make_quiz, texts, 3)
        row = _save_quiz(conn, lesson_id, questions, provider.name,
                         kind="plan-test", plan_id=planId)
        conn.execute("UPDATE plans SET test_quiz_id=? WHERE plan_id=?",
                     (row["quiz_id"], planId))
    return _quiz_view(row)


# ---------- 画像 / 签到 ----------

def _profile_row(conn):
    conn.execute("INSERT OR IGNORE INTO profile(id) VALUES (1)")
    return conn.execute("SELECT * FROM profile WHERE id=1").fetchone()


def _profile_view(conn, user_id: str | None = None) -> dict:
    # 登录用户：走 user_profiles（账号隔离）；访客/演示账号：走旧 profile 单行表（兼容旧契约）
    if user_id and user_id != storage.DEMO_USER_ID:
        row = conn.execute("SELECT * FROM user_profiles WHERE user_id=?", (user_id,)).fetchone()
        if row is not None:
            n_pass = conn.execute(
                "SELECT COUNT(*) c FROM quiz_answers qa JOIN quizzes q ON q.quiz_id=qa.quiz_id "
                "WHERE COALESCE(q.user_id, ?)=? AND qa.total>0 AND qa.score=qa.total",
                (storage.DEMO_USER_ID, user_id)).fetchone()["c"]
            n_exp = conn.execute(
                "SELECT COUNT(*) c FROM quiz_answers qa JOIN quizzes q ON q.quiz_id=qa.quiz_id "
                "WHERE COALESCE(q.user_id, ?)=?", (storage.DEMO_USER_ID, user_id)).fetchone()["c"]
            activity = {"explanations": n_exp, "quizzesPassed": n_pass,
                        "corrections": 0, "checkins": row["checkins_n"]}
            points = 10 * n_exp + 20 * n_pass + 5 * row["checkins_n"]
            return {"displayName": row["display_name"], "role": row["role"], "major": row["major"],
                    "grade": row["grade"], "school": row["school"], "subject": row["subject"],
                    "teachGrade": row["teach_grade"], "onboardingDone": bool(row["onboarding_done"]),
                    "points": points, "level": 1 + points // 100,
                    "streakDays": row["streak_days"],
                    "checkedInToday": row["last_checkin_date"] == date.today().isoformat(),
                    "activity": activity}
    p = _profile_row(conn)
    n_exp = conn.execute("SELECT COUNT(*) c FROM explanations").fetchone()["c"]
    n_pass = conn.execute("SELECT COUNT(*) c FROM quiz_answers WHERE total>0 "
                          "AND score=total").fetchone()["c"]
    n_cor = conn.execute("SELECT COUNT(*) c FROM corrections WHERE applied>0").fetchone()["c"]
    activity = {"explanations": n_exp, "quizzesPassed": n_pass,
                "corrections": n_cor, "checkins": p["checkins_n"]}
    # 积分全部由真实活动推导：解释+10 / 测验通过(全对)+20 / 纠错事件+5 / 签到+5
    points = 10 * n_exp + 20 * n_pass + 5 * n_cor + 5 * p["checkins_n"]
    return {"displayName": p["display_name"], "role": p["role"], "major": p["major"],
            "grade": p["grade"], "points": points, "level": 1 + points // 100,
            "streakDays": p["streak_days"],
            "checkedInToday": p["last_checkin_date"] == date.today().isoformat(),
            "activity": activity}


@router.get("/profile")
def get_profile(request: Request):
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
        return _profile_view(conn, uid)


class ProfileUpdate(BaseModel):
    displayName: Optional[str] = None
    role: Optional[str] = None
    major: Optional[str] = None
    grade: Optional[str] = None


@router.put("/profile")
def put_profile(body: ProfileUpdate, request: Request):
    if body.role is not None and body.role not in ("student", "teacher"):
        err(422, "INVALID_REQUEST", "role 仅支持 student / teacher")
    for field in ("displayName", "major", "grade"):
        v = getattr(body, field)
        if v is not None and not v.strip():
            err(422, "INVALID_REQUEST", f"{field} 不能为空字符串")
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
        if uid != storage.DEMO_USER_ID:
            patch = {k: v for k, v in body.model_dump().items() if v is not None}
            try:
                auth_lib.update_profile(conn, uid, patch)
            except auth_lib.AuthError as e:
                err(e.status, e.code, e.message)
            return _profile_view(conn, uid)
        _profile_row(conn)
        for field, col in (("displayName", "display_name"), ("role", "role"),
                           ("major", "major"), ("grade", "grade")):
            v = getattr(body, field)
            if v is not None:
                conn.execute(f"UPDATE profile SET {col}=? WHERE id=1", (v.strip(),))
        return _profile_view(conn)


@router.post("/profile/checkin")
def checkin(request: Request):
    today = date.today()
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
        if uid != storage.DEMO_USER_ID:
            row = conn.execute("SELECT * FROM user_profiles WHERE user_id=?", (uid,)).fetchone()
            if row is None:
                err(404, "USER_NOT_FOUND", "用户档案不存在")
            if row["last_checkin_date"] != today.isoformat():
                yesterday = (today - timedelta(days=1)).isoformat()
                streak = row["streak_days"] + 1 if row["last_checkin_date"] == yesterday else 1
                conn.execute(
                    "UPDATE user_profiles SET checkins_n=checkins_n+1, streak_days=?,"
                    " last_checkin_date=?, updated_at=? WHERE user_id=?",
                    (streak, today.isoformat(), storage.now_iso(), uid))
            return _profile_view(conn, uid)
        p = _profile_row(conn)
        if p["last_checkin_date"] != today.isoformat():  # 当日重复签到幂等，不重复加分
            yesterday = (today - timedelta(days=1)).isoformat()
            streak = p["streak_days"] + 1 if p["last_checkin_date"] == yesterday else 1
            conn.execute(
                "UPDATE profile SET checkins_n=checkins_n+1, streak_days=?,"
                " last_checkin_date=? WHERE id=1", (streak, today.isoformat()))
        return _profile_view(conn)


# ---------- 课程分区 ----------

class CourseCreate(BaseModel):
    courseId: Optional[str] = None
    title: str
    major: str
    grade: str


def _course_view(conn, row) -> dict:
    n = conn.execute("SELECT COUNT(*) c FROM lessons WHERE course_id=?",
                     (row["course_id"],)).fetchone()["c"]
    return {"courseId": row["course_id"], "title": row["title"], "major": row["major"],
            "grade": row["grade"], "lessonCount": n}


@router.get("/courses")
def list_courses(major: Optional[str] = None, grade: Optional[str] = None):
    sql = "SELECT * FROM courses"
    conds, args = [], []
    if major:
        conds.append("major=?")
        args.append(major)
    if grade:
        conds.append("grade=?")
        args.append(grade)
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    sql += " ORDER BY created_at, rowid"
    with storage.db() as conn:
        rows = conn.execute(sql, args).fetchall()
        return {"items": [_course_view(conn, r) for r in rows]}


@router.post("/courses", status_code=201)
def create_course(body: CourseCreate):
    for field in ("title", "major", "grade"):
        if not getattr(body, field).strip():
            err(422, "INVALID_REQUEST", f"{field} 不能为空")
    course_id = (body.courseId or "").strip() or storage.new_id("crs")
    with storage.db() as conn:
        if conn.execute("SELECT 1 FROM courses WHERE course_id=?",
                        (course_id,)).fetchone() is not None:
            err(422, "INVALID_REQUEST", f"courseId {course_id} 已存在")
        conn.execute("INSERT INTO courses(course_id, title, major, grade, created_at)"
                     " VALUES (?,?,?,?,?)",
                     (course_id, body.title.strip(), body.major.strip(),
                      body.grade.strip(), storage.now_iso()))
        row = conn.execute("SELECT * FROM courses WHERE course_id=?", (course_id,)).fetchone()
        return _course_view(conn, row)


# ---------- 课时列表 ----------

@router.get("/lessons")
def list_lessons(courseId: Optional[str] = None, major: Optional[str] = None,
                 grade: Optional[str] = None):
    with storage.db() as conn:
        rows = conn.execute("SELECT * FROM lessons ORDER BY created_at DESC, rowid DESC"
                            ).fetchall()
        items = []
        for ls in rows:
            lid = ls["lesson_id"]
            if courseId and ls["course_id"] != courseId:
                continue
            if major or grade:
                course = conn.execute("SELECT * FROM courses WHERE course_id=?",
                                      (ls["course_id"],)).fetchone() if ls["course_id"] else None
                if course is None:
                    continue
                if major and course["major"] != major:
                    continue
                if grade and course["grade"] != grade:
                    continue
            done = _latest_done(conn, lid)
            duration_ms, sentence_count = 0, 0
            if done is not None:
                result = storage.loads(done["result_json"])
                duration_ms = result.get("durationMs", 0)
                sentence_count = len(result.get("sentences", []))
            meta = conn.execute("SELECT title FROM lessons_meta WHERE lesson_id=?",
                                (lid,)).fetchone()
            n_unresolved = conn.execute("SELECT COUNT(*) c FROM marks WHERE lesson_id=? "
                                        "AND resolved=0", (lid,)).fetchone()["c"]
            plan = conn.execute("SELECT plan_id FROM plans WHERE lesson_id=?",
                                (lid,)).fetchone()
            progress = None
            if plan is not None:
                total = conn.execute("SELECT COUNT(*) c FROM plan_items WHERE plan_id=?",
                                     (plan["plan_id"],)).fetchone()["c"]
                n_done = conn.execute("SELECT COUNT(*) c FROM plan_items WHERE plan_id=? "
                                      "AND status='done'", (plan["plan_id"],)).fetchone()["c"]
                progress = round(n_done / total, 4) if total else 0.0
            items.append({"lessonId": lid, "courseId": ls["course_id"],
                          "title": meta["title"] if meta else None,
                          "createdAt": ls["created_at"], "durationMs": duration_ms,
                          "sentenceCount": sentence_count,
                          "doubtUnresolved": n_unresolved, "planProgress": progress})
        return {"items": items}


# ---------- AI 无处不在 v1：AI 速览 / 问答学伴 / 提示阶梯 / 资源推荐理由 / 首页 AI 简报 ----------

@router.get("/lessons/{lessonId}/brief")
def get_lesson_brief(lessonId: str):
    """AI 速览（自动产出；未产出时按需补生成并落库）＋ 随堂自测 ＋ 计划 ＋ 下一步建议。

    LLM 调用（速览 / 出题）都放在数据库事务之外：SQLite 单写者，慢模型不能拖住其它请求。"""
    with storage.db() as conn:
        _require_lesson(conn, lessonId)
        ctx = _lesson_ctx(conn, lessonId)
        if ctx is None:
            err(404, "RESULT_NOT_FOUND", f"课时 {lessonId} 暂无已完成结果")
        row = conn.execute("SELECT * FROM lesson_briefs WHERE lesson_id=?",
                           (lessonId,)).fetchone()
    if row is not None:
        cached = storage.loads(row["brief_json"], {})
        # 缓存自愈：版本/材料指纹变化、实体越界或引用语义不符 → 自动作废重算
        if not ai_mod.brief_is_current(cached, ctx):
            row = None
    if row is None:
        provider = ai_mod.get_ai()
        brief = _ai_or_502(provider.lesson_brief, ctx)
        brief_provider = brief.pop("_provider", provider.name)
        brief = ai_mod.stamp_brief(brief, ctx)
        with storage.db() as conn:
            conn.execute(
                "INSERT INTO lesson_briefs(lesson_id, provider, brief_json, generated_at)"
                " VALUES (?,?,?,?) ON CONFLICT(lesson_id) DO UPDATE SET"
                " provider=excluded.provider, brief_json=excluded.brief_json,"
                " generated_at=excluded.generated_at",
                (lessonId, brief_provider, storage.dumps(brief), storage.now_iso()))
    qid = _ensure_auto_quiz(lessonId)
    with storage.db() as conn:
        if qid:
            conn.execute("UPDATE lesson_briefs SET auto_quiz_id=? WHERE lesson_id=?",
                         (qid, lessonId))
        row = conn.execute("SELECT * FROM lesson_briefs WHERE lesson_id=?",
                           (lessonId,)).fetchone()
        brief = storage.loads(row["brief_json"])
        quiz_row = None
        auto_qid = row["auto_quiz_id"] or qid
        if auto_qid:
            quiz_row = conn.execute("SELECT * FROM quizzes WHERE quiz_id=?",
                                    (auto_qid,)).fetchone()
        plan_row = conn.execute("SELECT * FROM plans WHERE lesson_id=?",
                                (lessonId,)).fetchone()
        next_action = _brief_next_action(conn, quiz_row, plan_row)
        quiz_view = _quiz_view(quiz_row) if quiz_row is not None else None
        meta = {"provider": row["provider"], "generatedAt": row["generated_at"],
                "autoQuizId": quiz_row["quiz_id"] if quiz_row is not None else None,
                "planId": plan_row["plan_id"] if plan_row is not None else None}
    resp = {
        "lessonId": lessonId, "provider": meta["provider"],
        "generatedAt": meta["generatedAt"],
        "headline": brief.get("headline") or "",
        "points": brief.get("points") or [],
        "keywords": brief.get("keywords") or [],
        "autoQuizId": meta["autoQuizId"],
        "planId": meta["planId"],
        "nextAction": next_action,
    }
    if quiz_view is not None:
        # 可选字段：出题失败时缺省（不返回 null，契约中 autoQuiz 缺省即「暂无随堂自测」）
        resp["autoQuiz"] = quiz_view
    return resp


@router.get("/lessons/{lessonId}/study-notes")
def get_study_notes(lessonId: str):
    """逐页学习笔记：每页知识点 / 讲解 / 3 条要点（画面 OCR 清洗＋AI 提炼；mock 为演示口径模板）。

    缓存于 lesson_study_notes（按最新 done job 失效）：课时页卡、PPT 生成、导出笔记共用。
    LLM 调用在数据库事务之外；真模型失败自动回退规则模板并如实标注 provider=rule-fallback。"""
    from . import study_notes
    with storage.db() as conn:
        _require_lesson(conn, lessonId)
        done = _latest_done(conn, lessonId)
        if done is None:
            err(404, "RESULT_NOT_FOUND", f"课时 {lessonId} 暂无已完成结果")
        result = storage.loads(done["result_json"])
    try:
        return study_notes.ensure_notes(lessonId, result)
    except LookupError:
        err(404, "RESULT_NOT_FOUND", f"课时 {lessonId} 暂无已完成结果")


class ChatTurn(BaseModel):
    role: str
    content: str


class LessonChatRequest(BaseModel):
    question: str
    history: Optional[list[ChatTurn]] = None


@router.post("/lessons/{lessonId}/chat")
def lesson_chat(lessonId: str, body: LessonChatRequest, request: Request):
    """问答学伴：多轮追问，回答带课堂原句出处（citations/citationDetails）与追问建议。

    第四期起对话持久化到 `chat_messages`：前端未显式传 history 时自动从数据库读取最近多轮，
    刷新页面或换设备不丢上下文；前端也可一键把问答沉淀进「我的笔记本」。
    """
    from . import vault_lib
    question = (body.question or "").strip()
    if not question:
        err(422, "INVALID_REQUEST", "question 不能为空")
    if len(question) > 500:
        err(422, "INVALID_REQUEST", "question 过长（≤500 字）")
    history = [{"role": h.role, "content": (h.content or "").strip()}
               for h in (body.history or [])
               if h.role in ("user", "assistant") and (h.content or "").strip()][-6:]
    uid = storage.DEMO_USER_ID
    with storage.db() as conn:
        _require_lesson(conn, lessonId)
        uid = auth_lib.user_id_for_request(conn, request)
        if not history:
            saved_hist = vault_lib.load_chat_history(conn, lessonId, uid, limit=8)
            history = [{"role": h["role"], "content": h["content"]}
                       for h in saved_hist if h["role"] in ("user", "assistant")][-6:]
        ctx = _lesson_ctx(conn, lessonId)
        if ctx is None:
            err(404, "RESULT_NOT_FOUND", f"课时 {lessonId} 暂无已完成结果")
    provider = ai_mod.get_ai()
    res = _ai_or_502(provider.chat, ctx, question, history)
    sent_by_id = {s["id"]: s for s in ctx["sentences"]}
    details = [{"sentenceId": sid, "text": sent_by_id[sid]["text"],
                "startMs": sent_by_id[sid]["startMs"]}
               for sid in (res.get("citations") or []) if sid in sent_by_id]
    prov_name = res.get("_provider", provider.name)
    with storage.db() as conn:
        vault_lib.save_chat_turn(conn, lessonId, uid, question, res["answer"],
                                 [d["sentenceId"] for d in details], prov_name)
    return {"lessonId": lessonId, "answer": res["answer"],
            "citations": [d["sentenceId"] for d in details],
            "citationDetails": details,
            "followups": res.get("followups") or [],
            "provider": prov_name, "historyPersisted": True}


class QuizHintRequest(BaseModel):
    questionId: str
    level: int = Field(ge=1, le=3)


@router.post("/quizzes/{quizId}/hint")
def quiz_hint(quizId: str, body: QuizHintRequest):
    """提示阶梯：level 1 审题方向 / 2 排除一个错误项 / 3 给答案＋解析（低级别绝不泄答案）。"""
    with storage.db() as conn:
        row = conn.execute("SELECT * FROM quizzes WHERE quiz_id=?", (quizId,)).fetchone()
        if row is None:
            err(404, "QUIZ_NOT_FOUND", f"测验 {quizId} 不存在")
        questions = storage.loads(row["questions_json"])
        q = next((x for x in questions if x.get("id") == body.questionId), None)
        if q is None:
            err(422, "INVALID_REQUEST", f"questionId {body.questionId} 不属于该测验")
    provider = ai_mod.get_ai()
    res = _ai_or_502(provider.hint, q, body.level)
    return {"quizId": quizId, "questionId": body.questionId, "level": body.level,
            "revealAnswer": body.level == 3, "text": res["text"],
            "provider": provider.name}


class ResourceRecommendRequest(BaseModel):
    keywords: list[str] = Field(default_factory=list)
    major: Optional[str] = None
    grade: Optional[str] = None
    limit: int = Field(default=8, ge=1, le=20)


@router.post("/resources/recommend")
def recommend_resources(body: ResourceRecommendRequest):
    """资源推荐：池内关键词匹配（口径不变）＋ 每条资源一句 AI 推荐理由。"""
    kws = [k.strip() for k in body.keywords if k and k.strip()]
    if not kws:
        err(422, "INVALID_REQUEST", "keywords 至少提供一个关键词")
    items = _match_resources(kws, body.major, body.grade, body.limit)
    provider = ai_mod.get_ai()
    profile = {"major": body.major, "grade": body.grade} if (body.major or body.grade) else None
    if items:
        res = _ai_or_502(provider.resource_reason, kws, items, profile)
        reasons = res.get("reasons") or {}
        items = [dict(it, reason=reasons.get(it["id"]) or "与本课时相关，可作为课后延伸。")
                 for it in items]
    return {"items": items, "keywords": kws, "matchedBy": "pool-keyword",
            "poolSize": resource_lib.public_pool_size(), "provider": provider.name}


def _home_payload(conn, user_id: str | None = None) -> dict:
    uid = user_id or storage.DEMO_USER_ID
    prof = _profile_view(conn, uid)
    rows = conn.execute(
        "SELECT l.lesson_id, l.created_at, m.title FROM lessons l "
        "LEFT JOIN lessons_meta m ON m.lesson_id=l.lesson_id "
        "ORDER BY l.created_at DESC, l.rowid DESC LIMIT 12").fetchall()
    recent = []
    for r in rows:
        if _latest_done(conn, r["lesson_id"]) is None:
            continue
        recent.append({"lessonId": r["lesson_id"], "title": r["title"] or "未命名课时",
                       "createdAt": r["created_at"]})
        if len(recent) >= 5:
            break
    n_lessons = conn.execute("SELECT COUNT(*) c FROM lessons").fetchone()["c"]
    if uid != storage.DEMO_USER_ID:
        n_quizzes = conn.execute(
            "SELECT COUNT(*) c FROM quiz_answers qa JOIN quizzes q ON q.quiz_id=qa.quiz_id "
            "WHERE COALESCE(q.user_id, ?)=?", (storage.DEMO_USER_ID, uid)).fetchone()["c"]
    else:
        n_quizzes = conn.execute("SELECT COUNT(*) c FROM quiz_answers").fetchone()["c"]
    weak, weak_count = _weak_points(conn)
    plan_row = conn.execute(
        "SELECT COUNT(*) total, COALESCE(SUM(CASE WHEN pi.status='done' THEN 1 ELSE 0 END), 0) done "
        "FROM plan_items pi JOIN plans p ON p.plan_id=pi.plan_id").fetchone()
    stats = {"lessons": n_lessons, "quizzes": n_quizzes, "weakCount": weak_count,
             "checkinStreak": prof["streakDays"], "todayCheckedIn": prof["checkedInToday"],
             "planItemsTotal": int(plan_row["total"] or 0),
             "planItemsDone": int(plan_row["done"] or 0)}
    return {"profile": {"major": prof["major"], "grade": prof["grade"],
                        "role": prof.get("role") or "student", "displayName": prof.get("displayName") or "同学",
                        "subject": prof.get("subject") or "", "teachGrade": prof.get("teachGrade") or ""},
            "stats": stats, "recentLessons": recent,
            "weakPoints": [{"lessonId": w["lessonId"], "quizId": w["quizId"],
                            "questionId": w["questionId"], "stem": w["stem"]}
                           for w in weak]}


@router.get("/home/brief")
def get_home_brief(request: Request):
    """首页 AI 简报：基于真实学情（课时/自测/薄弱点/打卡/计划）生成 headline＋points＋下一步建议。

    _home_payload 里的 _profile_view 含 INSERT OR IGNORE（写事务）→ 必须在短事务内取完快照就关库，
    LLM 调用放在事务之外（否则真模型 4~6s 期间其它写请求全部被 SQLite 写锁卡住，前端 5s 超时误判离线）。"""
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
        payload = _home_payload(conn, uid)
    provider = ai_mod.get_ai()
    res = _ai_or_502(provider.home_brief, payload)
    return {"generatedAt": storage.now_iso(), "provider": provider.name,
            "headline": res["headline"], "points": res["points"],
            "suggestion": res["suggestion"]}
