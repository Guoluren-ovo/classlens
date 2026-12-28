# -*- coding: utf-8 -*-
"""P3 机械审计（零模型调用，纯规则/证据比对，可离线复现）。

借鉴 lecture-to-notes 的独立 `audit_note.py` 思路：不是再让一个 AI 去审另一个 AI，
而是用确定性的机械规则检查「每条结论是否有课堂证据支撑」：
  1. 实体族 / 工具名张冠李戴（LoadRunner 课冒出 JMeter 等）与术语错配；
  2. 引用真实性：sentenceId / pageNo 是否真实存在、quote 是否确实出自该处；
  3. 词面证据支撑度：结论与所绑定原句/页面是否有最小内容重叠，防空泛套话、答非所问；
  4. 缓存同源度：速览/自测/逐页笔记/闪卡的材料指纹是否与当前课时材料一致（不一致记 warn，提示同步）。
同时支持对任意 Markdown 文件 + 原始材料文本做离线审计（供 CLI `tools/audit_note.py` 使用）。
"""
from __future__ import annotations

import re
from typing import Any

from . import ai as ai_mod, grounding as ground, storage

AUDIT_RULES_VERSION = "audit-v1-2026-12-28"
MIN_CLAIM_EVIDENCE = 0.08


def _evidence_chunk_maps(ctx: dict) -> tuple[dict[str, dict], dict[int, dict]]:
    chunks = ai_mod.evidence_chunks(ctx)
    s_map = {c["sentenceId"]: c for c in chunks if c.get("kind") == "sentence" and c.get("sentenceId")}
    p_map = {int(c["pageNo"]): c for c in chunks if c.get("kind") == "page" and c.get("pageNo") is not None}
    return s_map, p_map


def _issue(issues: list, severity: str, artifact: str, rule: str, message: str,
           item_id: str = "", page_no: Any = None, evidence: str = ""):
    issues.append({
        "severity": severity, "artifact": artifact, "rule": rule,
        "itemId": str(item_id or ""), "pageNo": page_no if isinstance(page_no, int) else None,
        "message": message, "evidence": str(evidence or "")[:240],
    })


def audit_brief(brief: dict | None, ctx: dict, mh: str, source_text: str,
                s_map: dict, p_map: dict, issues: list) -> dict:
    present = bool(brief)
    checked = cited = 0
    if not present:
        _issue(issues, "warn", "brief", "brief-missing", "该课时尚未生成 AI 速览")
        return {"present": False, "checkedItems": 0, "citedItems": 0, "grounded": True}
    fams = ground.mentioned_families(source_text)
    out_text = ai_mod.brief_output_text(brief)
    bad_entities = ground.entity_violations(out_text, source_text) + ground.terminology_violations(out_text, fams)
    for v in bad_entities:
        _issue(issues, "error", "brief", "entity-mismatch", f"AI 速览出现材料外工具/实体或术语错配：{v}",
               evidence=str(brief.get("headline") or "")[:120])
    points = brief.get("points") or []
    for i, p in enumerate(points):
        checked += 1
        txt = str((p or {}).get("text") if isinstance(p, dict) else p or "").strip()
        pid = f"point-{i + 1}"
        if not txt:
            _issue(issues, "error", "brief", "empty-claim", "存在空白要点", item_id=pid)
            continue
        sid = p.get("sentenceId") if isinstance(p, dict) else None
        pno = p.get("pageNo") if isinstance(p, dict) else None
        ev_texts: list[str] = []
        ok_ref = True
        if sid:
            if sid not in s_map:
                _issue(issues, "error", "brief", "bad-sentence-ref",
                       f"要点引用了不存在的课堂句子 {sid}", item_id=pid, evidence=txt)
                ok_ref = False
            else:
                ev_texts.append(str(s_map[sid].get("text") or ""))
        if pno is not None:
            try:
                pn = int(pno)
                if pn not in p_map:
                    _issue(issues, "error", "brief", "bad-page-ref",
                           f"要点引用了不存在的课件页码 {pn}", item_id=pid, page_no=pn, evidence=txt)
                    ok_ref = False
                else:
                    ev_texts.append(str(p_map[pn].get("text") or ""))
            except (TypeError, ValueError):
                ok_ref = False
        if not sid and pno is None:
            _issue(issues, "warn", "brief", "uncited-claim", "要点未绑定任何课堂原句或课件页出处", item_id=pid, evidence=txt)
        elif ok_ref:
            cited += 1
            ev_join = "\n".join(ev_texts)
            score = ground.evidence_score(txt, ev_join)
            if score < ai_mod.MIN_EVIDENCE_SCORE and not any(
                    ground.normalize_for_match(txt[:12]) in ground.normalize_for_match(e) for e in ev_texts if e):
                _issue(issues, "warn", "brief", "weak-evidence",
                       f"要点与所引课堂证据的词面重叠度偏低（score={score:.2f}）", item_id=pid, evidence=txt)
    meta = (brief or {}).get("_meta") or {}
    if meta.get("fingerprint") and meta.get("fingerprint") != mh:
        _issue(issues, "warn", "brief", "stale-material-hash", "AI 速览缓存指纹与当前课时材料不一致，建议点击「一键同步四件套」")
    return {"present": True, "checkedItems": checked, "citedItems": cited,
            "grounded": not bad_entities}


def audit_notes(notes_view: dict | None, ctx: dict, mh: str, s_map: dict, p_map: dict,
                source_text: str, issues: list) -> dict:
    pages = (notes_view or {}).get("pages") if isinstance(notes_view, dict) else None
    if not pages and isinstance(notes_view, dict):
        pages = notes_view.get("items") or []
    present = bool(pages)
    checked = cited = 0
    if not present:
        _issue(issues, "warn", "notes", "notes-missing", "该课时尚未生成逐页笔记")
        return {"present": False, "checkedItems": 0, "citedItems": 0, "grounded": True}
    fams = ground.mentioned_families(source_text)
    for it in pages:
        if not isinstance(it, dict):
            continue
        checked += 1
        pno = it.get("pageNo")
        try:
            pn = int(pno) if pno is not None else None
        except (TypeError, ValueError):
            pn = None
        kp = str(it.get("knowledgePoint") or "")
        exp = str(it.get("explanation") or "")
        kps = " ".join(str(x) for x in (it.get("keyPoints") or []))
        core = " ".join([kp, exp, kps])
        bads = ground.violations(core, fams) + ground.terminology_violations(core, fams)
        for v in bads:
            _issue(issues, "error", "notes", "entity-mismatch",
                   f"第 {pn} 页逐页笔记核心讲解出现材料外工具/术语错配：{v}", page_no=pn, evidence=kp or exp[:80])
        if pn is None or (pn not in p_map and not any(
                s.get("pageNo") == pn for s in ctx.get("sentences") or [])):
            # 页码不在课件列表中且没有同页句子：可能为虚拟合并页，核对页源是否非空
            if pn not in p_map:
                _issue(issues, "warn", "notes", "notes-page-unbound",
                       f"第 {pn} 页笔记未能直接匹配到课件页码索引", page_no=pn)
                continue
        p_ev = str((p_map.get(pn) or {}).get("text") or "")
        s_ev = " ".join(str(s.get("text") or "") for s in ctx.get("sentences") or [] if s.get("pageNo") == pn)
        joined_ev = (p_ev + " " + s_ev).strip()
        if len(joined_ev) < 6:
            _issue(issues, "info", "notes", "thin-page-source",
                   f"第 {pn} 页课堂源文本较少（静音或纯图页），依赖 OCR 兜底", page_no=pn)
            cited += 1
            continue
        cited += 1
        score = ground.evidence_score(core, joined_ev)
        kp_terms = ground.claim_terms(kp)
        ev_terms = ground.claim_terms(joined_ev)
        if score < MIN_CLAIM_EVIDENCE and not (kp_terms & ev_terms):
            _issue(issues, "warn", "notes", "weak-evidence",
                   f"第 {pn} 页笔记与课堂原句/画面要点重叠度偏低（score={score:.2f}），请人工复核",
                   page_no=pn, evidence=kp or exp[:80])
    return {"present": True, "checkedItems": checked, "citedItems": cited, "grounded": True}


def audit_quiz(questions: list, meta: dict, provider: str, ctx: dict, mh: str,
               s_map: dict, p_map: dict, source_text: str, issues: list) -> dict:
    present = bool(questions)
    checked = cited = 0
    if not present:
        _issue(issues, "warn", "quiz", "quiz-missing", "该课时尚未生成随堂自测题")
        return {"present": False, "checkedItems": 0, "citedItems": 0, "grounded": True}
    fams = ground.mentioned_families(source_text)
    for i, q in enumerate(questions):
        checked += 1
        qid = str(q.get("id") or f"q-{i + 1}")
        stem = str(q.get("stem") or "")
        opts = [str(x) for x in (q.get("options") or [])]
        ans_idx = q.get("answerIndex")
        ans_txt = opts[int(ans_idx)] if isinstance(ans_idx, int) and 0 <= ans_idx < len(opts) else str(q.get("answerText") or "")
        # 题干与正确选项必须落在课堂实体范围内（解析允许补充通用术语解释，但仍查术语错配）
        fam_check = f"{stem}\n{ans_txt}"
        bads = ground.violations(fam_check, fams) + ground.terminology_violations(f"{stem}\n{q.get('analysis') or ''}", fams)
        for v in bads:
            _issue(issues, "error", "quiz", "entity-mismatch",
                   f"自测题出现材料外工具/实体或术语错配：{v}", item_id=qid, evidence=stem)
        q_ans_list = q.get("answerIndices") or ([ans_idx] if isinstance(ans_idx, int) else [])
        opts_v = ground.options_quality_violations(opts) if len(opts) >= 2 else []
        for v in opts_v:
            _issue(issues, "warn", "quiz", "option-quality", f"选项质检提示：{v}", item_id=qid, evidence=stem)
        sid = q.get("sentenceId")
        pno = q.get("pageNo")
        evs: list[str] = []
        ok_ref = True
        if sid:
            if sid not in s_map:
                _issue(issues, "error", "quiz", "bad-sentence-ref", f"题目引用不存在的句子 {sid}", item_id=qid, evidence=stem)
                ok_ref = False
            else:
                evs.append(str(s_map[sid].get("text") or ""))
        if pno is not None:
            try:
                if int(pno) in p_map:
                    evs.append(str(p_map[int(pno)].get("text") or ""))
            except (TypeError, ValueError):
                pass
        if not sid and pno is None:
            _issue(issues, "warn", "quiz", "uncited-question", "题目缺少 sentenceId/pageNo 课堂出处", item_id=qid, evidence=stem)
        elif ok_ref:
            cited += 1
            stem_ev = ground.evidence_score(stem, "\n".join(evs))
            if stem_ev < 0.06 and not ans_txt:
                _issue(issues, "warn", "quiz", "weak-evidence", "题干与绑定证据重叠度偏低", item_id=qid, evidence=stem)
        if ans_idx is not None and (not isinstance(ans_idx, int) or not (0 <= ans_idx < len(opts))):
            _issue(issues, "error", "quiz", "answer-out-of-range", f"正确答案下标 {ans_idx} 超出选项范围", item_id=qid, evidence=stem)
    if meta.get("fingerprint") and meta.get("fingerprint") != mh:
        _issue(issues, "warn", "quiz", "stale-material-hash", "随堂自测缓存指纹与当前材料不一致，建议一键同步")
    return {"present": True, "checkedItems": checked, "citedItems": cited, "grounded": True}


def audit_cards(cards: list, ctx: dict, mh: str, s_map: dict, p_map: dict,
                source_text: str, issues: list) -> dict:
    present = bool(cards)
    checked = cited = 0
    fams = ground.mentioned_families(source_text)
    sents = {s["id"]: s for s in ctx.get("sentences") or []}
    for c in cards:
        checked += 1
        cid = c.get("card_id") or c.get("id") or ""
        front = str(c.get("front") or "")
        back = str(c.get("back") or "")
        bads = ground.violations(f"{front}\n{back}", fams) + ground.terminology_violations(back, fams)
        for v in bads:
            _issue(issues, "error", "flashcards", "entity-mismatch", f"闪卡出现材料外实体：{v}", item_id=cid, evidence=front)
        sid = c.get("source_sentence_id") or c.get("sourceSentenceId")
        quote = str(c.get("source_quote") or c.get("sourceQuote") or "")
        if sid:
            if sid not in sents and sid not in s_map:
                _issue(issues, "error", "flashcards", "bad-sentence-ref", f"闪卡引用了不存在的句子 {sid}", item_id=cid, evidence=front)
                continue
        if quote:
            ev = str((sents.get(sid) or s_map.get(sid) or {}).get("text") or quote)
            cited += 1
            if ground.evidence_score(back, ev + " " + source_text[:6000]) < 0.05:
                _issue(issues, "warn", "flashcards", "weak-evidence", "闪卡背面答案与出处原文重叠度偏低", item_id=cid, evidence=back)
        else:
            _issue(issues, "warn", "flashcards", "uncited-card", "闪卡未保存课堂原句出处 sourceQuote", item_id=cid, evidence=front)
    if not present:
        return {"present": False, "checkedItems": 0, "citedItems": 0, "grounded": True}
    return {"present": True, "checkedItems": checked, "citedItems": cited, "grounded": True}


def audit_lesson(conn, lesson_id: str, include_missing_as_warn: bool = True) -> dict:
    """对某课时数据库内实际保存的速览/自测/逐页笔记/闪卡做全量机械审计。"""
    row_l = conn.execute("SELECT lesson_id FROM lessons WHERE lesson_id=?", (lesson_id,)).fetchone()
    if row_l is None:
        raise LookupError(f"课时 {lesson_id} 不存在")
    from . import learning as learning_mod, pack as pack_mod
    ctx = learning_mod._lesson_ctx(conn, lesson_id)
    if ctx is None:
        raise LookupError("该课时暂无已完成的课堂材料")
    mh = ai_mod.material_fingerprint(ctx)
    source_text = ai_mod.lesson_material_text(ctx)
    s_map, p_map = _evidence_chunk_maps(ctx)

    issues: list[dict] = []
    brief_row = conn.execute("SELECT brief_json FROM lesson_briefs WHERE lesson_id=?", (lesson_id,)).fetchone()
    brief = storage.loads(brief_row["brief_json"], {}) if brief_row is not None else None
    b_res = audit_brief(brief, ctx, mh, source_text, s_map, p_map, issues) if (brief or include_missing_as_warn) else {
        "present": False, "checkedItems": 0, "citedItems": 0, "grounded": True}

    quiz_row = conn.execute(
        "SELECT questions_json, provider, meta_json FROM quizzes WHERE lesson_id=? AND kind='practice'"
        " ORDER BY created_at, rowid LIMIT 1", (lesson_id,)).fetchone()
    q_items = storage.loads(quiz_row["questions_json"], []) if quiz_row is not None else []
    q_meta = storage.loads(quiz_row["meta_json"], {}) if quiz_row is not None and quiz_row["meta_json"] else {}
    q_res = audit_quiz(q_items, q_meta, quiz_row["provider"] if quiz_row is not None else "",
                       ctx, mh, s_map, p_map, source_text, issues)

    # 逐页笔记：读当前缓存（若从未生成则记未生成，不在审计接口中触发模型生成）
    notes_row = conn.execute("SELECT notes_json FROM lesson_study_notes WHERE lesson_id=?", (lesson_id,)).fetchone()
    notes_raw = storage.loads(notes_row["notes_json"], []) if notes_row is not None else []
    notes_view = {"pages": notes_raw} if notes_raw else None
    n_res = audit_notes(notes_view, ctx, mh, s_map, p_map, source_text, issues)

    cards = [dict(r) for r in conn.execute(
        "SELECT * FROM flashcards WHERE lesson_id=? AND material_hash=?",
        (lesson_id, mh)).fetchall()]
    c_res = audit_cards(cards, ctx, mh, s_map, p_map, source_text, issues)

    errors = sum(1 for x in issues if x["severity"] == "error")
    warns = sum(1 for x in issues if x["severity"] == "warn")
    total_items = b_res["checkedItems"] + q_res["checkedItems"] + n_res["checkedItems"] + c_res["checkedItems"]
    cited_items = b_res["citedItems"] + q_res["citedItems"] + n_res["citedItems"] + c_res["citedItems"]
    coverage = round(cited_items / total_items, 4) if total_items else 0.0
    title_row = conn.execute("SELECT title FROM lessons_meta WHERE lesson_id=?", (lesson_id,)).fetchone()
    return {
        "lessonId": lesson_id,
        "title": (title_row["title"] if title_row and title_row["title"] else "") or ctx.get("title") or lesson_id,
        "materialHash": mh,
        "rulesVersion": AUDIT_RULES_VERSION,
        "checkedAt": storage.now_iso(),
        "passed": errors == 0,
        "mode": "mechanical-deterministic",
        "summary": {
            "totalItems": total_items,
            "citedItems": cited_items,
            "evidenceCoverageRate": coverage,
            "errors": errors,
            "warnings": warns,
            "infos": sum(1 for x in issues if x["severity"] == "info"),
        },
        "artifacts": {"brief": b_res, "quiz": q_res, "notes": n_res, "flashcards": c_res},
        "issues": issues[:200],
    }


# ---------- 独立文件审计（供 CLI `tools/audit_note.py --file ... --source ...`） ----------

_CITE_RE = re.compile(r"\[(s_[A-Za-z0-9_-]+)\]|#(\d+):(\d{2}):(\d{2})")


def audit_markdown_text(markdown_text: str, source_text: str, label: str = "markdown") -> dict:
    """对纯文本/Markdown 笔记做机械审计：逐条要点检查是否能在源材料中找到实体与词面支撑。"""
    issues: list[dict] = []
    source_fams = ground.mentioned_families(source_text)
    text_fams = ground.mentioned_families(markdown_text)
    # 工具实体族冲突（忽略源码/工具说明行）
    for fam in sorted(text_fams - source_fams):
        _issue(issues, "error", label, "entity-mismatch",
               f"笔记出现源材料中不存在的工具/技术实体族：{fam}")
    lines = [ln.strip() for ln in markdown_text.splitlines()]
    claim_lines: list[tuple[int, str]] = []
    for idx, ln in enumerate(lines, start=1):
        # 跳过空行、纯标题、引用分隔、代码围栏
        if not ln or ln.startswith("#") or ln.startswith("```") or set(ln) <= {"-", "*", "|", ":", " "}:
            continue
        content = re.sub(r"^[-*+>\d.\s)]+", "", ln).strip()
        if len(content) < 10:
            continue
        claim_lines.append((idx, content))
    supported = 0
    for lineno, content in claim_lines:
        # 若该行显式声明引用了 [s_xxx]，检查 source 中是否包含该 id（支持 s_01 文本存在或标注）
        for m in _CITE_RE.finditer(content):
            if m.group(1) and m.group(1) not in source_text:
                _issue(issues, "error", label, "bad-sentence-ref",
                       f"第 {lineno} 行引用了源材料中不存在的句子编号 [{m.group(1)}]",
                       item_id=f"L{lineno}", evidence=content[:100])
        clean = _CITE_RE.sub("", content)
        clean = re.sub(r"[`*_>\[\]()#]", " ", clean)
        sc = ground.evidence_score(clean, source_text)
        terms = ground.claim_terms(clean)
        src_terms = ground.claim_terms(source_text)
        overlap = len(terms & src_terms) / max(1, len(terms))
        if sc >= MIN_CLAIM_EVIDENCE or overlap >= 0.35 or ground.normalize_for_match(clean[:14]) in ground.normalize_for_match(source_text):
            supported += 1
        else:
            _issue(issues, "warn", label, "unsupported-claim",
                   f"第 {lineno} 行未能在源材料中找到足够的证据支撑（重叠率 {overlap:.0%}）",
                   item_id=f"L{lineno}", evidence=content[:120])
    total = len(claim_lines)
    errors = sum(1 for x in issues if x["severity"] == "error")
    warns = sum(1 for x in issues if x["severity"] == "warn")
    return {
        "file": label,
        "rulesVersion": AUDIT_RULES_VERSION,
        "checkedAt": storage.now_iso(),
        "mode": "mechanical-deterministic",
        "passed": errors == 0,
        "summary": {
            "totalItems": total, "citedItems": supported,
            "evidenceCoverageRate": round(supported / total, 4) if total else 0.0,
            "errors": errors, "warnings": warns,
            "infos": 0,
        },
        "issues": issues,
    }
