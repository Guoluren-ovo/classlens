# -*- coding: utf-8 -*-
"""第四期业务逻辑：举一反三双轨（P6c）、题库受控导入、均衡/A-B 平行卷组卷、笔记资产化（P5）。

借鉴 PonyNote 的四个设计理念（代码全部独立编写）：
1. 举一反三：优先从「已校验题库」按知识点/标签匹配抽题（零 AI 消耗、答案确定可靠）；
   题库不够时才调 AI 生成变式，并对每道变式做「独立作答交叉核验」与机械选项质检；
   AI 变式默认只进个人变式池（`variant_questions`），**未经用户确认绝不写入标准题库**。
2. 受控题库导入：导入题目默认 `verified=0`（待确认答案），不会进入已校验盲抽练习与搜题标准答案；
   只有用户显式确认答案后 `verified=1` 才成为可自动判分标准题。
3. 组卷：按知识点分层轮询均衡抽题＋难度配比＋固定随机种子可复现；A/B 平行卷共享
   子卷互斥集合，尽可能保证互不重复。若题库余量不足，明确输出 `warnings` 与重合题数，
   绝不谎称零重合。支持浏览器打印（标准 @media print HTML，无答案卷/含答案解析卷）
   以及发布为班级任务、学生在线作答（错题自动归入错题本且 origin='paper'）。
4. 笔记资产化：错题一键生成复盘笔记、学伴问答一键沉淀为笔记，写入 `user_notes`，
   并复用 `resource_lib.create_from_file` + `publish_resource` 发布进「我的资料 / 公共资源库」。
"""
from __future__ import annotations

import html
import json
import random
import re
from typing import Any, Optional

from . import ai as ai_mod, assessment_lib as alib, grounding as ground
from . import grading as grading_mod, resource_lib, storage


class VaultError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _cols(row, key, default=None):
    try:
        keys = row.keys() if hasattr(row, "keys") else []
        return row[key] if key in keys else default
    except Exception:  # noqa: BLE001
        return default


def _norm(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", str(text or "").lower())


def _sim(a: str, b: str) -> float:
    return alib._sim(_norm(a), _norm(b))


def _q_answer_summary(q: dict) -> str:
    qt = q.get("type") or q.get("qtype") or "single"
    opts = q.get("options") or []
    if qt == "multi":
        idxs = q.get("answerIndices") or grading_mod.multi_answer_indices(q)
        return "、".join(f"{grading_mod.LETTERS[i]}．{opts[i]}" for i in idxs if 0 <= i < len(opts))
    idx = q.get("answerIndex")
    if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(opts):
        return f"{grading_mod.LETTERS[idx] if idx < len(grading_mod.LETTERS) else idx + 1}．{opts[idx]}"
    return str(q.get("answerText") or "")


# ============================================================================
# 1. 举一反三双轨
# ============================================================================

def _ai_variant_local_verify(v: dict, source_stem: str) -> tuple[bool, str]:
    qt = str(v.get("type") or "single")
    stem = str(v.get("stem") or "").strip()
    opts = [str(x).strip() for x in (v.get("options") or []) if str(x).strip()]
    if len(stem) < 6:
        return False, "题干过短"
    if _sim(stem, source_stem) > 0.95:
        return False, "与原型题干几乎完全相同，不构成变式"
    if qt in ("single", "judge"):
        if qt == "judge":
            opts = ["正确", "错误"]
            v["options"] = opts
        elif not (2 <= len(opts) <= 6):
            return False, f"{qt} 选项数需为 2~6（实际 {len(opts)}）"
        v["options"] = opts
        idx = v.get("answerIndex")
        if not isinstance(idx, int) or isinstance(idx, bool) or not (0 <= idx < len(opts)):
            return False, "answerIndex 超出选项范围"
        qov = ground.options_quality_violations(opts)
        if qov:
            return False, "选项质检未通过：" + "；".join(qov)
    elif qt == "multi":
        if not (3 <= len(opts) <= 6):
            return False, "多选变式选项数需为 3~6"
        v["options"] = opts
        idxs = grading_mod.multi_answer_indices(v)
        if len(idxs) < 2 or any(i >= len(opts) for i in idxs):
            return False, "多选答案下标不合法"
        v["answerIndices"] = idxs
        v["answerIndex"] = idxs[0]
    else:
        v["type"] = "fill"
        at = str(v.get("answerText") or "").strip()
        if not at:
            return False, "填空变式缺少答案"
        v["answerText"] = at
        v["answerIndex"] = None
    if len(str(v.get("analysis") or "").strip()) < 4:
        return False, "缺少解析说明"
    return True, ""


def _ai_cross_check_answer(v: dict) -> tuple[bool, str]:
    """让模型在不看参考答案的前提下独立作答该变式题，与生成答案比对是否一致。"""
    opts = v.get("options") or []
    opt_lines = "\n".join(f"{grading_mod.LETTERS[i]}. {o}" for i, o in enumerate(opts))
    qt = v.get("type") or "single"
    sys_prompt = (
        "你是独立审题人。请独立解答下面这道题（不要假设别人给你的答案），只输出 JSON："
        "{\"answer\":\"单选填单个字母如A，多选填字母串如AC，判断填A或B，填空填答案原文\"}。"
    )
    u_prompt = f"题型：{qt}\n题干：{v['stem']}\n{opt_lines}".strip()
    try:
        res = ai_mod.dashscope_chat_json(sys_prompt, u_prompt, timeout=45, max_tokens=300)
    except Exception as e:  # noqa: BLE001
        return False, f"独立核验调用失败：{str(e)[:80]}"
    ans_raw = str(res.get("answer") if isinstance(res, dict) else "").strip()
    if qt == "single":
        m = re.search(r"[A-Fa-f]", ans_raw)
        if not m:
            return False, f"核验作答无法解析：{ans_raw[:30]}"
        ok = (ord(m.group(0).upper()) - 65) == int(v.get("answerIndex"))
        return ok, f"独立作答选项={m.group(0).upper()}"
    if qt == "judge":
        m = re.search(r"[AB]", ans_raw.upper())
        if not m:
            ok = (("正确" in ans_raw and "不正确" not in ans_raw and "错误" not in ans_raw) and v.get("answerIndex") == 0) or (
                "错误" in ans_raw and v.get("answerIndex") == 1)
            return bool(ok), f"独立作答：{ans_raw[:30]}"
        ok = (ord(m.group(0)) - 65) == int(v.get("answerIndex"))
        return ok, f"独立作答选项={m.group(0)}"
    if qt == "multi":
        letters = sorted(set(m.group(0).upper() for m in re.finditer(r"[A-Fa-f]", ans_raw)))
        want = sorted(grading_mod.LETTERS[i] for i in (v.get("answerIndices") or []))
        return letters == want, f"独立作答={'、'.join(letters)} vs 生成={'、'.join(want)}"
    ok = grading_mod.grade_fill_local(ans_raw, str(v.get("answerText") or ""))
    return ok, f"独立作答「{ans_raw[:30]}」"


def _variant_view(r) -> dict:
    opts = storage.loads(r["options_json"], [])
    qt = r["qtype"] or "single"
    idxs = storage.loads(r["answer_indices_json"], [])
    idx = r["answer_index"]
    ans_label = _q_answer_summary({
        "type": qt, "options": opts, "answerIndex": idx,
        "answerIndices": idxs, "answerText": r["answer_text"],
    })
    return {
        "variantId": r["variant_id"], "id": r["variant_id"],
        "originWrongId": r["origin_wrong_id"], "originQuestionId": r["origin_question_id"],
        "type": qt, "typeLabel": alib.TYPE_LABELS.get(qt, "题目"),
        "stem": r["stem"], "options": opts,
        "answerIndex": idx, "answerIndices": idxs,
        "answerKey": alib._answer_key({"type": qt, "options": opts, "answerIndex": idx, "answerIndices": idxs}),
        "answerLabel": ans_label, "answerText": r["answer_text"],
        "analysis": r["analysis"] or "",
        "category": r["category"] or "软件测试", "subcategory": r["subcategory"] or "测试基础",
        "difficulty": r["difficulty"] or "进阶",
        "verifyStatus": r["verify_status"],
        "verifyNote": r["verify_note"] or "",
        "sourceKind": "bank" if r["verify_status"] == "bank" else "ai-variant",
        "promotedBankId": r["promoted_bank_id"],
        "createdAt": r["created_at"],
    }


def generate_variants(conn, body: dict, user_id: str) -> dict:
    wrong_id = str(body.get("wrongId") or "").strip()
    q_id = str(body.get("questionId") or "").strip()
    try:
        count = int(body.get("count") or 3)
    except (TypeError, ValueError):
        raise VaultError(422, "BAD_COUNT", "count 需为 1~6 的整数")
    count = max(1, min(6, count))
    mode = str(body.get("mode") or "auto").strip()  # auto / bank / ai
    if mode not in ("auto", "bank", "ai"):
        raise VaultError(422, "BAD_MODE", "mode 仅支持 auto / bank / ai")

    src_q: dict
    if wrong_id:
        row = alib.get_wrong_row(conn, wrong_id, user_id)
        if row is None:
            raise VaultError(404, "WRONG_NOT_FOUND", "错题不存在或不属于当前账号")
        vw = alib._wrong_view(row)
        src_q = {
            "wrongId": vw["id"], "originQuestionId": vw.get("questionId"),
            "type": vw["type"], "stem": vw["stem"], "options": vw["options"],
            "answerIndex": vw["answerIndex"], "answerIndices": vw.get("answerIndices") or [],
            "answerText": vw["answerText"], "analysis": vw["analysis"],
            "category": vw["category"], "subcategory": vw["subcategory"],
            "difficulty": vw.get("difficulty") or "进阶",
            "tags": vw.get("tags") or [],
        }
    elif q_id:
        bq = alib.get_bank_question(conn, q_id)
        if bq is None:
            raise VaultError(404, "QUESTION_NOT_FOUND", "题库题目不存在")
        src_q = dict(bq, wrongId=None, originQuestionId=bq["id"])
    else:
        raise VaultError(422, "MISSING_SOURCE", "请提供 wrongId 或 questionId 作为举一反三原型题")

    warnings: list[str] = []
    # ---------- 第一轨：已校验标准题库匹配（零 AI 消耗） ----------
    bank_picked: list[dict] = []
    if mode in ("auto", "bank"):
        bank_all = [q for q in alib.list_bank(conn)
                    if q.get("verified") and (q.get("type") or "") in ("single", "judge", "multi", "fill")]
        src_tags = {str(t) for t in (src_q.get("tags") or [])}
        scored = []
        for q in bank_all:
            if q["id"] == src_q.get("originQuestionId") or _sim(q["stem"], src_q["stem"]) > 0.9:
                continue
            sc = 0.0
            if src_q.get("subcategory") and q.get("subcategory") == src_q["subcategory"]:
                sc += 3.0
            if src_q.get("category") and q.get("category") == src_q["category"]:
                sc += 1.5
            q_tags = {str(t) for t in (q.get("tags") or [])}
            sc += 2.0 * len(src_tags & q_tags)
            sc += 2.0 * _sim(q["stem"], src_q["stem"])
            # 过滤纯字面无关但同大类的题：要求标签、三级知识点或词面至少有其一相关
            related = (q.get("subcategory") == src_q.get("subcategory") and bool(src_q.get("subcategory"))) or bool(src_tags & q_tags) or _sim(q["stem"], src_q["stem"]) >= 0.12
            if related:
                scored.append((sc, q))
        scored.sort(key=lambda x: (-x[0], x[1]["id"]))
        bank_picked = [q for _, q in scored[:count]]

    bank_items_out = []
    for q in bank_picked:
        bank_items_out.append({
            "sourceKind": "bank", "bankQuestionId": q["id"], "questionId": q["id"],
            "type": q["type"], "typeLabel": alib.TYPE_LABELS.get(q["type"], "题目"),
            "stem": q["stem"], "options": q["options"],
            "answerIndex": q["answerIndex"], "answerIndices": q.get("answerIndices") or [],
            "answerLabel": alib._answer_label(q), "answerText": q.get("answerText"),
            "analysis": q.get("analysis") or "",
            "category": q.get("category"), "subcategory": q.get("subcategory"),
            "difficulty": q.get("difficulty"), "verified": True,
            "verifyStatus": "bank",
            "verifyNote": "来自已校验标准题库 · 标准答案可溯源 · 零 AI 消耗",
        })

    # ---------- 第二轨：AI 变式＋交叉核验（题库不足时补足） ----------
    ai_variants_out: list[dict] = []
    ai_need = max(0, count - len(bank_picked)) if mode in ("auto", "ai") else 0
    if mode == "ai":
        ai_need = count
    can_ai = ai_mod.dashscope_available()
    if ai_need > 0 and mode in ("auto", "ai"):
        if not can_ai:
            if mode == "ai" or len(bank_picked) < count:
                warnings.append("未配置云端大模型（或处于离线/Mock 模式），AI 变式未生成；已仅返回题库匹配结果。")
        else:
            src_ans = _q_answer_summary(src_q)
            opt_block = "\n".join(f"{grading_mod.LETTERS[i]}. {o}" for i, o in enumerate(src_q.get("options") or []))
            sys_p = (
                "你是严谨的命题教师。请围绕同一核心考点出变式题（更换情境、数值、条件反转或问法，考查同一知识本质，"
                "不要照抄原型题，不要引入与原型无关的新知识）。只输出 JSON 对象："
                "{\"variants\":[{\"stem\":\"题干\",\"type\":\"single\",\"options\":[\"A项\",\"B项\",\"C项\",\"D项\"],"
                "\"answerIndex\":0,\"analysis\":\"详细解析，说明为什么选它以及易错点\"}]}。"
                "单选题 type=single 必须给 4 个互不相同的选项和整数 answerIndex；判断题 type=judge 无需 options；"
                "填空题 type=fill 给 answerText。"
            )
            u_p = (f"原型题（{src_q.get('category')}/{src_q.get('subcategory')}）：\n{src_q['stem']}\n"
                   f"{opt_block}\n原型答案：{src_ans}\n原型解析：{src_q.get('analysis') or ''}\n\n"
                   f"请出 {ai_need + 1} 道考点相同的变式题供筛选。")
            try:
                raw = ai_mod.dashscope_chat_json(sys_p, u_p, timeout=60, max_tokens=2600)
            except Exception as e:  # noqa: BLE001
                raw = {}
                warnings.append(f"AI 变式生成异常（已保留题库匹配结果）：{str(e)[:80]}")
            cands = raw.get("variants") if isinstance(raw, dict) else []
            if not isinstance(cands, list):
                cands = []
            seen_stems = [src_q["stem"]]
            now = storage.now_iso()
            for v in cands:
                if len(ai_variants_out) >= ai_need:
                    break
                if not isinstance(v, dict):
                    continue
                qt = str(v.get("type") or "single").strip()
                if qt not in ("single", "judge", "multi", "fill"):
                    qt = "single"
                clean_v = {
                    "type": qt, "stem": str(v.get("stem") or "").strip(),
                    "options": v.get("options") or [],
                    "answerIndex": v.get("answerIndex"),
                    "answerIndices": v.get("answerIndices") or [],
                    "answerText": v.get("answerText"),
                    "analysis": str(v.get("analysis") or "").strip(),
                }
                if any(_sim(clean_v["stem"], s) > 0.88 for s in seen_stems if s):
                    continue
                ok, why = _ai_variant_local_verify(clean_v, src_q["stem"])
                if not ok:
                    continue
                # 交叉核验：独立作答比对
                c_ok, c_note = _ai_cross_check_answer(clean_v)
                v_status = "cross-checked" if c_ok else "unverified"
                v_note = ("AI 生成 + 独立作答交叉核验一致（未经你确认不会进入标准题库）" if c_ok
                          else f"交叉核验未一致，请人工核对答案（{c_note}）")
                vid = storage.new_id("var")
                cat = src_q.get("category") or "软件测试"
                sub = src_q.get("subcategory") or (alib.QUESTION_CATEGORIES.get(cat, ["测试基础"])[0])
                diff = str(body.get("difficulty") or src_q.get("difficulty") or "进阶")
                with storage.db() as wconn:
                    wconn.execute(
                        "INSERT INTO variant_questions(variant_id, origin_wrong_id, origin_question_id, user_id,"
                        " stem, options_json, answer_index, answer_indices_json, answer_text, qtype, analysis,"
                        " category, subcategory, difficulty, verify_status, verify_note, created_at)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (vid, wrong_id or None, src_q.get("originQuestionId"), user_id,
                         clean_v["stem"], storage.dumps(clean_v.get("options") or []),
                         clean_v.get("answerIndex"), storage.dumps(clean_v.get("answerIndices") or []),
                         clean_v.get("answerText"), clean_v["type"], clean_v["analysis"],
                         cat, sub, diff, v_status, v_note, now))
                    row = wconn.execute("SELECT * FROM variant_questions WHERE variant_id=?", (vid,)).fetchone()
                    ai_variants_out.append(_variant_view(row))
                seen_stems.append(clean_v["stem"])
            if not ai_variants_out and ai_need > 0:
                warnings.append("本轮 AI 变式未通过本地结构质检，未写入变式池；可先练习上方题库匹配题。")

    # 将命中的题库题转为可直接练习的 quiz 列表（前端可一键「用题库题练习」）
    return {
        "origin": {
            "wrongId": src_q.get("wrongId"), "questionId": src_q.get("originQuestionId"),
            "stem": src_q["stem"], "type": src_q.get("type"), "category": src_q.get("category"),
            "subcategory": src_q.get("subcategory"), "answerLabel": _q_answer_summary(src_q),
        },
        "bankItems": bank_items_out,
        "aiVariants": ai_variants_out,
        "totalReturned": len(bank_items_out) + len(ai_variants_out),
        "bankCount": len(bank_items_out), "aiCount": len(ai_variants_out),
        "aiAvailable": can_ai, "warnings": warnings,
        "policy": "题库优先（零 AI 消耗、标准答案可溯源）→ AI 变式补足（交叉核验标记、未经确认不进标准题库）",
    }


def start_variant_practice(conn, body: dict, user_id: str) -> dict:
    """把题库匹配题（bankQuestionIds）和/或已生成变式（variantIds）组成一次真实测验。"""
    want_bank = [str(x) for x in (body.get("bankQuestionIds") or []) if str(x).strip()]
    want_vars = [str(x) for x in (body.get("variantIds") or []) if str(x).strip()]
    questions: list[dict] = []
    bank_all = {q["id"]: q for q in alib.list_bank(conn)}
    for bid in want_bank[:20]:
        q = bank_all.get(bid)
        if q is None or not q.get("verified"):
            raise VaultError(422, "QUESTION_NOT_VERIFIED", f"题目 {bid} 不在已校验题库中")
        questions.append({
            "id": f"q_{len(questions) + 1:02d}", "stem": q["stem"], "type": q["type"],
            "options": q["options"], "answerIndex": q["answerIndex"],
            "answerIndices": q.get("answerIndices") or [], "answerText": q.get("answerText"),
            "analysis": q.get("analysis") or "", "domain": q.get("domain") or "cs",
            "category": q.get("category"), "subcategory": q.get("subcategory"),
            "difficulty": q.get("difficulty"), "tags": q.get("tags") or [],
            "sourceName": "举一反三·题库优选", "verified": True,
            "bankQuestionId": q["id"], "origin": "variant", "sourceOrigin": "variant",
        })
    for vid in want_vars[:20]:
        r = conn.execute("SELECT * FROM variant_questions WHERE variant_id=? AND user_id=?",
                         (vid, user_id)).fetchone()
        if r is None:
            raise VaultError(404, "VARIANT_NOT_FOUND", f"变式题 {vid} 不存在")
        vv = _variant_view(r)
        questions.append({
            "id": f"q_{len(questions) + 1:02d}", "stem": vv["stem"], "type": vv["type"],
            "options": vv["options"], "answerIndex": vv["answerIndex"],
            "answerIndices": vv["answerIndices"], "answerText": vv["answerText"],
            "analysis": vv["analysis"], "domain": "cs",
            "category": vv["category"], "subcategory": vv["subcategory"],
            "difficulty": vv["difficulty"], "tags": [],
            "sourceName": "举一反三·AI变式", "verified": vv["verifyStatus"] in ("bank", "confirmed"),
            "origin": "variant", "sourceOrigin": "variant",
        })
    if not questions:
        raise VaultError(422, "EMPTY_SELECTION", "请至少选择一道题库题或变式题开始练习")
    quiz_id = storage.new_id("qz")
    now = storage.now_iso()
    conn.execute(
        "INSERT INTO quizzes(quiz_id, lesson_id, kind, provider, questions_json, user_id, created_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (quiz_id, "assessment", "assessment", "variant-practice", storage.dumps(questions), user_id, now))
    return {
        "quizId": quiz_id, "lessonId": "assessment", "kind": "assessment",
        "mode": "bank", "provider": "variant-practice", "createdAt": now,
        "total": len(questions),
        "questions": [alib._sanitize_quiz_question(q, i + 1) for i, q in enumerate(questions)],
    }


def confirm_variant(conn, variant_id: str, user_id: str, *, approved: bool,
                    answer_index: Optional[int] = None, answer_text: Optional[str] = None,
                    analysis: Optional[str] = None) -> dict:
    r = conn.execute("SELECT * FROM variant_questions WHERE variant_id=? AND user_id=?",
                     (variant_id, user_id)).fetchone()
    if r is None:
        raise VaultError(404, "VARIANT_NOT_FOUND", "变式题不存在或不属于当前账号")
    if not approved:
        conn.execute("DELETE FROM variant_questions WHERE variant_id=?", (variant_id,))
        return {"variantId": variant_id, "deleted": True, "promoted": False, "bankQuestionId": None}
    opts = storage.loads(r["options_json"], [])
    idx = answer_index if answer_index is not None else r["answer_index"]
    atxt = answer_text if answer_text is not None else r["answer_text"]
    an = analysis if analysis is not None else r["analysis"]
    if r["qtype"] in ("single", "judge") and (not isinstance(idx, int) or not (0 <= idx < len(opts))):
        raise VaultError(422, "BAD_ANSWER", "确认入题库前请给出合法的正确答案 answerIndex")
    if r["qtype"] in ("fill",) and not str(atxt or "").strip():
        raise VaultError(422, "BAD_ANSWER", "确认入题库前请给出参考答案 answerText")
    # 人工确认后才晋升标准题库：verified=1, origin_kind='variant'
    bid = storage.new_id("qb_u")
    now = storage.now_iso()
    conn.execute(
        "INSERT INTO question_bank(question_id, source_name, source_no, type, stem, options_json,"
        " answer_index, answer_text, analysis, domain, category, subcategory, difficulty, tags_json,"
        " verified, verified_by, created_at, answer_indices_json, origin_kind, ref_source)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (bid, "举一反三变式（人工确认入库）", None, r["qtype"], r["stem"], r["options_json"],
         idx, atxt, str(an or ""), "cs", r["category"], r["subcategory"], r["difficulty"], "[]",
         1, "human-confirmed", now, r["answer_indices_json"], "variant", variant_id))
    conn.execute(
        "UPDATE variant_questions SET verify_status='confirmed', verify_note='已由用户人工核对答案并确认晋升标准题库',"
        " promoted_bank_id=?, answer_index=?, answer_text=?, analysis=? WHERE variant_id=?",
        (bid, idx, atxt, str(an or ""), variant_id))
    return {"variantId": variant_id, "deleted": False, "promoted": True, "bankQuestionId": bid}


# ============================================================================
# 2. 受控题库导入与答案确认
# ============================================================================

def _normalize_import_item(item: dict, defaults: dict, idx_no: int) -> dict:
    stem = str(item.get("stem") or item.get("question") or "").strip()
    if not stem:
        raise VaultError(422, "IMPORT_BAD_ITEM", f"第 {idx_no} 题缺少题干 stem")
    qt = str(item.get("type") or item.get("qtype") or "single").strip()
    if qt not in ("single", "judge", "multi", "fill", "short"):
        raise VaultError(422, "IMPORT_BAD_TYPE", f"第 {idx_no} 题题型 {qt} 不支持（支持 single/judge/multi/fill/short）")
    opts = [str(x).strip() for x in (item.get("options") or []) if str(x).strip()]
    answer_index = item.get("answerIndex")
    answer_text = str(item.get("answerText") or item.get("answer") or "").strip() or None
    answer_indices = item.get("answerIndices") or []
    if isinstance(answer_text, str) and qt in ("single", "multi", "judge") and answer_index is None and not answer_indices:
        # 支持以 "A"/"AC"/"A、C"/"正确"/"错误" 提供答案
        cand = {"type": qt, "options": opts, "answerText": answer_text}
        if qt == "judge":
            if "错误" in answer_text or answer_text.upper() in ("B", "FALSE", "F"):
                answer_index = 1
            elif "正确" in answer_text or answer_text.upper() in ("A", "TRUE", "T"):
                answer_index = 0
            else:
                m = re.search(r"[A-Za-z]", answer_text)
                if m:
                    answer_index = 0 if m.group(0).upper() == "A" else 1
        elif qt == "single":
            m = re.search(r"[A-Fa-f]", answer_text)
            if m:
                ci = ord(m.group(0).upper()) - 65
                if 0 <= ci < max(len(opts), 1):
                    answer_index = ci
        elif qt == "multi":
            answer_indices = grading_mod.multi_answer_indices(cand)
    if qt == "judge":
        opts = ["正确", "错误"]
        if isinstance(answer_index, str) and answer_index.isdigit():
            answer_index = int(answer_index)
        if answer_index not in (0, 1):
            raise VaultError(422, "IMPORT_BAD_ANSWER", f"第 {idx_no} 题判断题需提供 answerIndex（0=正确,1=错误）或明确答案")
        answer_text = "正确" if answer_index == 0 else "错误"
    elif qt == "single":
        if len(opts) < 2 or len(opts) > 8:
            raise VaultError(422, "IMPORT_BAD_OPTIONS", f"第 {idx_no} 题单选题需 2~8 个选项")
        if isinstance(answer_index, str) and answer_index.isdigit():
            answer_index = int(answer_index)
        if not isinstance(answer_index, int) or isinstance(answer_index, bool) or not (0 <= answer_index < len(opts)):
            raise VaultError(422, "IMPORT_BAD_ANSWER", f"第 {idx_no} 题单选题缺少合法 answerIndex")
        answer_text = opts[answer_index]
    elif qt == "multi":
        if len(opts) < 2 or len(opts) > 8:
            raise VaultError(422, "IMPORT_BAD_OPTIONS", f"第 {idx_no} 题多选题需 2~8 个选项")
        answer_indices = sorted(set(int(x) for x in answer_indices)) if answer_indices else []
        if len(answer_indices) < 2 or any(i < 0 or i >= len(opts) for i in answer_indices):
            raise VaultError(422, "IMPORT_BAD_ANSWER", f"第 {idx_no} 题多选题需给出 2 个以上合法 answerIndices")
        answer_index = answer_indices[0]
        answer_text = grading_mod.letter_list(answer_indices)
    else:
        if not answer_text:
            raise VaultError(422, "IMPORT_BAD_ANSWER", f"第 {idx_no} 题{alib.TYPE_LABELS.get(qt, '')}需填写参考答案 answerText")

    cat = str(item.get("category") or defaults.get("category") or "软件测试").strip()[:40] or "软件测试"
    sub = str(item.get("subcategory") or defaults.get("subcategory") or "").strip()[:60]
    if not sub:
        sub = (alib.QUESTION_CATEGORIES.get(cat) or ["综合练习"])[0]
    diff = str(item.get("difficulty") or defaults.get("difficulty") or "入门").strip()
    if diff not in ("入门", "进阶", "高级"):
        diff = "入门"
    tags = item.get("tags") or defaults.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in re.split(r"[,，、\s]+", tags) if t.strip()]
    return {
        "stem": stem, "type": qt, "options": opts, "answerIndex": answer_index,
        "answerIndices": answer_indices if qt == "multi" else [],
        "answerText": answer_text, "analysis": str(item.get("analysis") or item.get("explanation") or "").strip(),
        "category": cat, "subcategory": sub, "difficulty": diff,
        "tags": [str(t)[:30] for t in tags][:10], "sourceNo": item.get("sourceNo") or idx_no,
    }


def parse_questions_text(raw_text: str) -> list[dict]:
    """解析常见文本题库格式：
        1. 题干内容
        A. 选项甲   B. 选项乙
        C. 选项丙   D. 选项丁
        答案：B
        解析：因为……
    """
    items: list[dict] = []
    cur: Optional[dict] = None
    last_field = None
    opt_re = re.compile(r"(?:^|\s{2,}|(?<=[\u4e00-\u9fa5A-Za-z0-9）)]))([A-H])\s*[.．、:：]\s*")
    for raw_ln in str(raw_text or "").splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        m_head = re.match(r"^(\d+)\s*[.、．)]\s*(.+)$", ln)
        m_ans = re.match(r"^(参考答案|正确答案|答案)\s*[:：]\s*(.+)$", ln)
        m_exp = re.match(r"^(解析|答案解析|详解)\s*[:：]\s*(.+)$", ln)
        if m_head and not re.match(r"^[A-H][.、．]", ln):
            if cur and cur.get("stem"):
                items.append(cur)
            cur = {"stem": m_head.group(2).strip(), "options": [], "answerText": None, "analysis": ""}
            last_field = "stem"
            continue
        if cur is None:
            continue
        if m_ans:
            cur["answerText"] = m_ans.group(2).strip()
            last_field = "answer"
            continue
        if m_exp:
            cur["analysis"] = m_exp.group(2).strip()
            last_field = "analysis"
            continue
        # 提取 A. xxx B. xxx 或多个选项在一行
        matches = list(opt_re.finditer(ln))
        if matches and (len(matches) >= 2 or matches[0].start() == 0):
            for i, m in enumerate(matches):
                st = m.end()
                en = matches[i + 1].start() if i + 1 < len(matches) else len(ln)
                txt = ln[st:en].strip()
                if txt:
                    cur["options"].append(txt)
            last_field = "options"
            continue
        if last_field == "options" and cur["options"]:
            cur["options"][-1] += " " + ln
        elif last_field == "analysis" and cur["analysis"]:
            cur["analysis"] += "\n" + ln
        elif last_field in ("stem", None) and not cur["options"]:
            cur["stem"] += ln
    if cur and cur.get("stem"):
        items.append(cur)
    # 推断题型
    for it in items:
        at = str(it.get("answerText") or "")
        letters = re.findall(r"[A-Fa-f]", at)
        if len(it["options"]) == 2 and it["options"] == ["正确", "错误"]:
            it["type"] = "judge"
        elif ("对" in at and "错" in at and len(at) <= 4) or at in ("正确", "错误", "√", "×"):
            it["type"] = "judge"
            it["answerIndex"] = 0 if at in ("正确", "对", "√") else 1
        elif len(set(x.upper() for x in letters)) >= 2 and len(at) <= 10 and not re.search(r"[\u4e00-\u9fa5]{2,}", at):
            it["type"] = "multi"
        elif it["options"]:
            it["type"] = "single"
        else:
            it["type"] = "fill"
    return items


def import_questions(conn, body: dict, user_id: str) -> dict:
    raw_items = body.get("items")
    if raw_items is None and body.get("rawText"):
        raw_items = parse_questions_text(str(body.get("rawText") or ""))
    if not isinstance(raw_items, list) or not raw_items:
        raise VaultError(422, "IMPORT_EMPTY", "没有可导入的有效题目（支持 items 数组或 rawText 文本解析）")
    if len(raw_items) > 200:
        raise VaultError(413, "IMPORT_TOO_LARGE", "单次最多导入 200 题，请分批导入")
    confirm_answers = body.get("confirmAnswers") is True
    source_name = str(body.get("sourceName") or "用户导入题库").strip()[:120] or "用户导入题库"
    defaults = {
        "category": body.get("category"), "subcategory": body.get("subcategory"),
        "difficulty": body.get("difficulty"), "tags": body.get("tags") or [],
    }
    now = storage.now_iso()
    inserted: list[dict] = []
    n_verified = 0
    for i, it in enumerate(raw_items, start=1):
        if not isinstance(it, dict):
            raise VaultError(422, "IMPORT_BAD_ITEM", f"第 {i} 项不是对象")
        norm = _normalize_import_item(it, defaults, i)
        # 只有显式确认答案来源（confirmAnswers=True）才直接标 verified=1，否则进入待确认
        verified = 1 if confirm_answers else 0
        qid = storage.new_id("qb_u")
        conn.execute(
            "INSERT INTO question_bank(question_id, source_name, source_no, type, stem, options_json,"
            " answer_index, answer_text, analysis, domain, category, subcategory, difficulty, tags_json,"
            " verified, verified_by, created_at, answer_indices_json, origin_kind, ref_source)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (qid, source_name, norm["sourceNo"], norm["type"], norm["stem"],
             storage.dumps(norm["options"]), norm["answerIndex"], norm["answerText"],
             norm["analysis"], str(body.get("domain") or "cs"), norm["category"], norm["subcategory"],
             norm["difficulty"], storage.dumps(norm["tags"]), verified,
             "source-confirmed" if verified else "pending-user-confirm", now,
             storage.dumps(norm["answerIndices"]), "upload", None))
        row = conn.execute("SELECT * FROM question_bank WHERE question_id=?", (qid,)).fetchone()
        v = alib.question_view(alib._row_to_q(row))
        if verified:
            n_verified += 1
        inserted.append(v)
    return {
        "sourceName": source_name, "imported": len(inserted),
        "verifiedCount": n_verified, "pendingCount": len(inserted) - n_verified,
        "items": inserted,
        "message": (f"已导入 {len(inserted)} 题，其中 {n_verified} 题经答案确认可直接判分，"
                    f"{len(inserted) - n_verified} 题待确认答案（确认后才进入自动判分与搜题标准答案）"),
    }


def confirm_bank_question(conn, question_id: str, body: dict, user_id: str) -> dict:
    row = conn.execute("SELECT * FROM question_bank WHERE question_id=?", (question_id,)).fetchone()
    if row is None:
        raise VaultError(404, "QUESTION_NOT_FOUND", "题库题目不存在")
    q = alib._row_to_q(row)
    opts = body.get("options") if isinstance(body.get("options"), list) else q["options"]
    opts = [str(x).strip() for x in opts if str(x).strip()]
    qt = q["type"]
    idx = body.get("answerIndex") if "answerIndex" in body else q["answerIndex"]
    atxt = body.get("answerText") if "answerText" in body else q["answerText"]
    idxs = body.get("answerIndices") if isinstance(body.get("answerIndices"), list) else q["answerIndices"]
    an = str(body.get("analysis") if body.get("analysis") is not None else q["analysis"] or "")
    if qt == "single" and (not isinstance(idx, int) or isinstance(idx, bool) or not (0 <= idx < len(opts))):
        raise VaultError(422, "BAD_ANSWER", "确认单选题答案时 answerIndex 必须落在选项范围内")
    if qt == "judge" and idx not in (0, 1):
        raise VaultError(422, "BAD_ANSWER", "判断题答案须为 0（正确）或 1（错误）")
    if qt == "multi" and len(idxs or []) < 2:
        raise VaultError(422, "BAD_ANSWER", "多选题确认时至少要有 2 个正确选项 answerIndices")
    if qt in ("fill", "short") and not str(atxt or "").strip():
        raise VaultError(422, "BAD_ANSWER", "填空/简答题确认时必须有参考答案")
    verified = 1 if body.get("verified") is not False else 0
    now = storage.now_iso()
    conn.execute(
        "UPDATE question_bank SET options_json=?, answer_index=?, answer_text=?, analysis=?, verified=?,"
        " verified_by=?, answer_indices_json=? WHERE question_id=?",
        (storage.dumps(opts), idx, atxt, an, verified,
         "manual-confirmed" if verified else "pending-user-confirm", storage.dumps(idxs or []), question_id))
    r2 = conn.execute("SELECT * FROM question_bank WHERE question_id=?", (question_id,)).fetchone()
    return alib.question_view(alib._row_to_q(r2))


# ============================================================================
# 3. 均衡组卷与 A/B 平行卷
# ============================================================================

DEFAULT_TYPE_WEIGHTS = {"single": 5.0, "judge": 4.0, "multi": 6.0, "fill": 5.0, "short": 10.0, "comprehensive": 12.0}


def _pool_item_from_bank(q: dict) -> dict:
    return {
        "key": f"bank:{q['id']}", "bankId": q["id"], "questionId": q["id"],
        "type": q.get("type") or "single", "typeLabel": alib.TYPE_LABELS.get(q.get("type") or "single", "题目"),
        "stem": q["stem"], "options": q.get("options") or [],
        "answerIndex": q.get("answerIndex"), "answerIndices": q.get("answerIndices") or [],
        "answerText": q.get("answerText"), "analysis": q.get("analysis") or "",
        "category": q.get("category") or "软件测试", "subcategory": q.get("subcategory") or "测试基础",
        "difficulty": q.get("difficulty") or "入门", "isWrongReview": False, "wrongId": None,
        "sourceLabel": q.get("source") or "标准题库",
    }


def _pool_item_from_wrong(vw: dict) -> dict:
    return {
        "key": f"wrong:{vw['id']}", "bankId": vw.get("questionId"), "questionId": vw.get("questionId"),
        "type": vw.get("type") or "single", "typeLabel": alib.TYPE_LABELS.get(vw.get("type") or "single", "题目"),
        "stem": vw["stem"], "options": vw.get("options") or [],
        "answerIndex": vw.get("answerIndex"), "answerIndices": vw.get("answerIndices") or [],
        "answerText": vw.get("answerText"), "analysis": vw.get("analysis") or "",
        "category": vw.get("category") or "软件测试", "subcategory": vw.get("subcategory") or "测试基础",
        "difficulty": vw.get("difficulty") or "入门", "isWrongReview": True, "wrongId": vw["id"],
        "sourceLabel": "错题本重点复盘",
    }


def _stratified_select(pool: list[dict], want_n: int, rng: random.Random,
                       used_keys: set[str], difficulty_mix: Optional[dict] = None) -> tuple[list[dict], bool]:
    """按三级知识点分层轮询 + 难度配比抽取；used_keys 跨卷共享以实现 A/B 卷题目互斥。
    返回 (选中项, 是否被迫借用了 used_keys 中的题)。"""
    avail = [p for p in pool if p["key"] not in used_keys]
    borrowed = False
    if len(avail) < want_n:
        extra = [p for p in pool if p["key"] not in {x["key"] for x in avail}]
        rng.shuffle(extra)
        avail = avail + extra
        borrowed = True

    by_sub: dict[str, list[dict]] = {}
    for p in avail:
        by_sub.setdefault(p.get("subcategory") or "综合", []).append(p)
    for k in by_sub:
        rng.shuffle(by_sub[k])
    # 知识点按候选充足度排序稳定轮转，保证每个知识点先各出 1 题
    subs = sorted(by_sub.keys(), key=lambda k: (-len(by_sub[k]), k))
    mix = difficulty_mix or {}
    want_order = ["入门", "进阶", "高级"]

    picked: list[dict] = []
    picked_keys: set[str] = set()
    while len(picked) < want_n and len(picked_keys) < len(avail):
        progressed = False
        for sub in subs:
            if len(picked) >= want_n:
                break
            cand_list = [p for p in by_sub[sub] if p["key"] not in picked_keys]
            if not cand_list:
                continue
            # 在当前知识点内按难度配比目标挑最欠缺的难度档
            counts = {d: sum(1 for x in picked if x["difficulty"] == d) for d in want_order}
            if mix:
                best_d = max(want_order, key=lambda d: (float(mix.get(d, 0)) * (len(picked) + 1) - counts[d], -want_order.index(d)))
            else:
                best_d = None
            chosen = None
            if best_d:
                chosen = next((p for p in cand_list if p["difficulty"] == best_d), None)
            if chosen is None:
                chosen = cand_list[0]
            picked.append(chosen)
            picked_keys.add(chosen["key"])
            progressed = True
        if not progressed:
            break
    return picked, borrowed


def _score_items(items: list[dict], total_score: float, type_scores: Optional[dict] = None) -> None:
    tw = dict(DEFAULT_TYPE_WEIGHTS)
    if isinstance(type_scores, dict):
        for k, v in type_scores.items():
            try:
                if float(v) > 0:
                    tw[k] = float(v)
            except (TypeError, ValueError):
                pass
    weights = [tw.get(it["type"], 5.0) for it in items]
    w_sum = sum(weights) or 1.0
    acc = 0.0
    for i, it in enumerate(items):
        if i == len(items) - 1:
            sc = round(max(1.0, float(total_score) - acc), 1)
        else:
            sc = round(float(total_score) * weights[i] / w_sum, 1)
            acc += sc
        it["score"] = sc
        it["number"] = i + 1


def _paper_view(conn, row, *, with_answers: bool = True) -> dict:
    items = storage.loads(row["items_json"], [])
    raw_items = items
    if not with_answers:
        items = [{k: v for k, v in it.items()
                  if k not in ("answerIndex", "answerIndices", "answerText", "analysis")} for it in items]
    overlap = 0
    if row["pair_group_id"]:
        others = conn.execute(
            "SELECT items_json FROM exam_papers WHERE pair_group_id=? AND paper_id!=? AND user_id=?",
            (row["pair_group_id"], row["paper_id"], row["user_id"])).fetchall()
        other_keys = set()
        for o in others:
            for it in storage.loads(o["items_json"], []):
                other_keys.add(it.get("key"))
        overlap = len({it.get("key") for it in raw_items if it.get("key") in other_keys})
    return {
        "paperId": row["paper_id"], "id": row["paper_id"],
        "title": row["title"], "groupLabel": row["group_label"],
        "pairGroupId": row["pair_group_id"], "totalScore": row["total_score"],
        "questionCount": row["question_count"],
        "subcategoryDistribution": _dist_of(raw_items, "subcategory"),
        "difficultyDistribution": _dist_of(raw_items, "difficulty"),
        "overlapWithPair": overlap,
        "items": items,
        "classId": row["class_id"], "classTaskId": row["class_task_id"],
        "config": {k: v for k, v in storage.loads(row["config_json"], {}).items() if k != "warnings"},
        "warnings": (storage.loads(row["config_json"], {}) or {}).get("warnings") or [],
        "createdAt": row["created_at"],
    }


def _dist_of(items: list[dict], field: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for it in items:
        k = str(it.get(field) or "其他")
        out[k] = out.get(k, 0) + 1
    return out


def assemble_papers(conn, body: dict, user_id: str) -> dict:
    try:
        want_n = int(body.get("questionCount") or 10)
        total_score = float(body.get("totalScore") or 100.0)
    except (TypeError, ValueError):
        raise VaultError(422, "BAD_PAPER_PARAM", "questionCount 需为整数，totalScore 需为数字")
    if want_n < 2 or want_n > 40:
        raise VaultError(422, "BAD_PAPER_PARAM", "questionCount 需在 2~40 之间")
    if total_score < 10 or total_score > 300:
        raise VaultError(422, "BAD_PAPER_PARAM", "totalScore 需在 10~300 分之间")
    parallel = body.get("parallel", True) is not False
    origin_filter = str(body.get("originFilter") or "bank")
    if origin_filter not in ("bank", "wrong", "mixed"):
        raise VaultError(422, "BAD_PAPER_PARAM", "originFilter 仅支持 bank / wrong / mixed")
    seed = body.get("seed") if isinstance(body.get("seed"), int) else 20261228
    rng = random.Random(seed)
    category = str(body.get("category") or "").strip()
    subs_filter = set(str(x).strip() for x in (body.get("subcategories") or []) if str(x).strip())

    bank_all = [q for q in alib.list_bank(conn)
                if q.get("verified") and (q.get("type") in ("single", "judge", "multi", "fill"))]
    if category:
        bank_all = [q for q in bank_all if q.get("category") == category]
    if subs_filter:
        bank_all = [q for q in bank_all if q.get("subcategory") in subs_filter]
    pool: list[dict] = []
    if origin_filter in ("bank", "mixed"):
        pool.extend(_pool_item_from_bank(q) for q in bank_all)
    if origin_filter in ("wrong", "mixed"):
        w_rows = conn.execute("SELECT * FROM wrong_questions WHERE user_id=? AND COALESCE(status,'review')='review'",
                              (user_id,)).fetchall()
        seen_stems = {_norm(p["stem"]) for p in pool}
        for r in w_rows:
            vw = alib._wrong_view(r)
            if vw.get("type") not in ("single", "judge", "multi", "fill"):
                continue
            if category and vw.get("category") != category:
                continue
            if subs_filter and vw.get("subcategory") not in subs_filter:
                continue
            if _norm(vw["stem"]) in seen_stems:
                # 若已有同题 bank 项，跳过重复原型
                continue
            pool.append(_pool_item_from_wrong(vw))
            seen_stems.add(_norm(vw["stem"]))

    if len(pool) < want_n:
        raise VaultError(422, "PAPER_POOL_TOO_SMALL",
                         f"当前筛选条件下可用题目只有 {len(pool)} 道，少于组卷要求的 {want_n} 道，请减少题量或放宽范围")

    pair_group_id = storage.new_id("pg") if parallel else None
    base_title = str(body.get("title") or "").strip()[:100]
    if not base_title:
        base_title = (f"{category or '综合能力'}专项测试卷" if category else "课镜智能组卷")
    used_keys: set[str] = set()
    mix = body.get("difficultyMix") if isinstance(body.get("difficultyMix"), dict) else None
    t_scores = body.get("typeScores") if isinstance(body.get("typeScores"), dict) else None
    groups = ["A", "B"] if parallel else ["A"]
    out_papers = []
    now = storage.now_iso()
    for gl in groups:
        # A 卷用完的题放入 used_keys，B 卷优先从剩余题目抽取以保证零重复
        if gl == "B" and not parallel:
            break
        if parallel and gl == "B":
            # 检查独立剩余量，提前给出诚实提示
            remain = len([p for p in pool if p["key"] not in used_keys])
            warnings: list[str] = []
            if remain < want_n:
                warnings.append(
                    f"题库在当前筛选范围内共 {len(pool)} 道可用题，A 卷已占 {want_n} 道，"
                    f"剩余独立题 {remain} 道不足以组成完全不重合的 B 卷；B 卷中有 {want_n - remain} 道与 A 卷重合（已在界面明示）。")
        items, borrowed = _stratified_select(pool, want_n, rng, used_keys if gl == "B" else set(), mix)
        if gl == "B" and parallel:
            warnings = []
            keys_b = {x["key"] for x in items}
            overlap_n = len(keys_b & used_keys)
            if overlap_n > 0:
                warnings.append(f"B 卷因题库余量不足，有 {overlap_n} 道题与 A 卷重合（其余题目均不重合）。")
        else:
            warnings = []
        used_keys.update(x["key"] for x in items)
        items_copy = [dict(it) for it in items]
        _score_items(items_copy, total_score, t_scores)
        title = f"{base_title}（{gl}卷）" if parallel else base_title
        pid = storage.new_id("pap")
        cfg = {
            "questionCount": want_n, "totalScore": total_score, "parallel": parallel,
            "originFilter": origin_filter, "category": category, "subcategories": sorted(subs_filter),
            "difficultyMix": mix, "typeScores": t_scores, "seed": seed, "warnings": warnings,
        }
        conn.execute(
            "INSERT INTO exam_papers(paper_id, user_id, title, group_label, pair_group_id, config_json,"
            " items_json, total_score, question_count, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (pid, user_id, title, gl, pair_group_id, storage.dumps(cfg), storage.dumps(items_copy),
             round(sum(x["score"] for x in items_copy), 1), len(items_copy), now))
        row = conn.execute("SELECT * FROM exam_papers WHERE paper_id=?", (pid,)).fetchone()
        out_papers.append(_paper_view(conn, row, with_answers=True))

    return {
        "pairGroupId": pair_group_id, "parallel": parallel,
        "papers": out_papers,
        "answerKeyDisclosure": "A/B 平行卷按相同知识点分布分层均衡抽题；A 卷、B 卷分开组卷互不泄题，教师端可切换查看参考答案与解析。",
    }


def get_paper(conn, paper_id: str, user_id: str, with_answers: bool) -> dict:
    r = conn.execute("SELECT * FROM exam_papers WHERE paper_id=?", (paper_id,)).fetchone()
    if r is None:
        raise VaultError(404, "PAPER_NOT_FOUND", "试卷不存在")
    if r["user_id"] != user_id:
        # 若试卷已发布到当前用户所在的班级，则班级成员也可读取（学生不带答案）
        ok_class = False
        if r["class_id"]:
            m = conn.execute("SELECT 1 FROM class_members WHERE class_id=? AND user_id=? AND status='active'",
                             (r["class_id"], user_id)).fetchone()
            ok_class = m is not None
        if not ok_class:
            raise VaultError(403, "PAPER_FORBIDDEN", "无权查看该试卷")
        with_answers = False  # 非创建者绝不泄露标准答案
    return _paper_view(conn, r, with_answers=with_answers)


def paper_print_html(paper: dict, *, show_answers: bool) -> str:
    """生成排版美观、可直接浏览器 Ctrl+P 打印 / 另存为 PDF 的试卷 HTML（零外部依赖）。"""
    title = html.escape(paper["title"])
    items = paper["items"]
    q_blocks = []
    ans_lines = []
    total = sum(float(it.get("score") or 0) for it in items)
    for it in items:
        num = it["number"]
        score = it["score"]
        tl = html.escape(it.get("typeLabel") or "题目")
        stem = html.escape(it["stem"])
        opts_html = ""
        opts = it.get("options") or []
        if it["type"] in ("single", "multi") and opts:
            cols = 2 if max(len(str(o)) for o in opts) <= 22 else 1
            opt_rows = []
            for i, o in enumerate(opts):
                letter = grading_mod.LETTERS[i] if i < len(grading_mod.LETTERS) else str(i + 1)
                opt_rows.append(f'<div class="opt">{letter}．{html.escape(str(o))}</div>')
            opts_html = f'<div class="opts cols-{cols}">' + "".join(opt_rows) + "</div>"
        elif it["type"] == "judge":
            opts_html = '<div class="opts cols-2"><div class="opt">（　）正确</div><div class="opt">（　）错误</div></div>'
        elif it["type"] in ("fill", "short"):
            opts_html = '<div class="blank-space"></div>'
        badge = '<span class="wrong-tag">【错题复盘】</span>' if it.get("isWrongReview") else ""
        q_blocks.append(
            f'<div class="q"><div class="q-head"><span class="q-no">{num}.</span>'
            f'<span class="q-type">[{tl} · {score:g}分]</span>{badge}<span class="q-stem">{stem}</span></div>{opts_html}</div>')
        if show_answers:
            ans_txt = html.escape(_q_answer_summary(it))
            ana_txt = html.escape(str(it.get("analysis") or "见课堂笔记与标准解析"))
            ans_lines.append(f'<div class="ans-item"><b>{num}. {ans_txt}</b><p>{ana_txt}</p></div>')

    ans_section = ""
    if show_answers:
        ans_section = ('<div class="answer-key"><h2>参考答案与详细解析</h2>'
                       + "".join(ans_lines) + "</div>")
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}{'（含答案解析）' if show_answers else ''}</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif; color: #172033; margin: 0; background: #f4f6fb; line-height: 1.65; }}
  .sheet {{ max-width: 880px; margin: 24px auto; background: #fff; padding: 44px 52px; border-radius: 10px; box-shadow: 0 8px 28px rgba(20,30,60,.08); }}
  .bar {{ display:flex; gap:12px; justify-content:flex-end; margin: 16px auto 0; max-width:880px; padding:0 12px; }}
  .btn {{ border:1px solid #4f46e5; background:#4f46e5; color:#fff; padding:8px 18px; border-radius:8px; cursor:pointer; font-size:14px; }}
  .btn.ghost {{ background:#fff; color:#4f46e5; }}
  h1 {{ text-align:center; font-size:24px; margin:0 0 10px; letter-spacing:1px; }}
  .meta {{ text-align:center; color:#475569; font-size:13px; margin-bottom:18px; }}
  .info-line {{ display:flex; justify-content:space-between; border-top:2px solid #172033; border-bottom:1px solid #cbd5e1; padding:10px 4px; margin-bottom:22px; font-size:14px; }}
  .q {{ margin-bottom:20px; page-break-inside:avoid; }}
  .q-head {{ display:flex; flex-wrap:wrap; align-items:baseline; gap:6px; }}
  .q-no {{ font-weight:700; }}
  .q-type {{ color:#475569; font-size:13px; }}
  .q-stem {{ font-weight:600; flex:1; min-width:200px; }}
  .wrong-tag {{ font-size:12px; color:#b45309; background:#fef3c7; border-radius:4px; padding:1px 6px; }}
  .opts {{ margin:8px 0 0 28px; display:grid; gap:6px 18px; }}
  .cols-2 {{ grid-template-columns: 1fr 1fr; }}
  .cols-1 {{ grid-template-columns: 1fr; }}
  .blank-space {{ height:44px; border-bottom:1px dashed #cbd5e1; margin:8px 0 0 28px; width:75%; }}
  .answer-key {{ margin-top:36px; border-top:2px dashed #94a3b8; padding-top:20px; }}
  .ans-item {{ margin-bottom:12px; font-size:14px; }}
  .ans-item p {{ margin:4px 0 0; color:#334155; }}
  @media print {{
    body {{ background:#fff; }}
    .bar {{ display:none !important; }}
    .sheet {{ box-shadow:none; margin:0; max-width:none; padding:0; border-radius:0; }}
    @page {{ size: A4; margin: 18mm 16mm; }}
  }}
</style></head>
<body>
  <div class="bar">
    <button class="btn" onclick="window.print()">打印 / 另存为 PDF</button>
    <button class="btn ghost" onclick="window.close()">关闭窗口</button>
  </div>
  <div class="sheet">
    <h1>{title}</h1>
    <div class="meta">课镜 ClassLens 智能组卷 · 共 {len(items)} 题 · 满分 {total:g} 分 · {'教师参考版（含答案与解析）' if show_answers else '学生作答版'}</div>
    <div class="info-line"><span>姓名：______________</span><span>班级：______________</span><span>学号：______________</span><span>得分：________</span></div>
    {''.join(q_blocks)}
    {ans_section}
  </div>
</body></html>"""


def start_paper_quiz(conn, paper_id: str, user_id: str) -> dict:
    p = get_paper(conn, paper_id, user_id, with_answers=False)
    r = conn.execute("SELECT items_json FROM exam_papers WHERE paper_id=?", (paper_id,)).fetchone()
    raw_items = storage.loads(r["items_json"], [])
    questions: list[dict] = []
    for i, it in enumerate(raw_items):
        qt = it["type"]
        q = {
            "id": f"q_{i + 1:02d}", "stem": it["stem"], "type": qt,
            "options": it.get("options") or [], "answerIndex": it.get("answerIndex"),
            "answerIndices": it.get("answerIndices") or [], "answerText": it.get("answerText"),
            "analysis": it.get("analysis") or "", "domain": "cs",
            "category": it.get("category"), "subcategory": it.get("subcategory"),
            "difficulty": it.get("difficulty"), "tags": [],
            "sourceName": f"试卷作答·{p['title']}", "verified": True,
            "bankQuestionId": it.get("bankId"), "wrongId": it.get("wrongId"),
            "origin": "paper", "sourceOrigin": "paper", "points": it.get("score") or 0,
        }
        questions.append(q)
    if not questions:
        raise VaultError(422, "PAPER_EMPTY", "试卷没有可作答题目")
    quiz_id = storage.new_id("qz")
    now = storage.now_iso()
    conn.execute(
        "INSERT INTO quizzes(quiz_id, lesson_id, kind, provider, questions_json, user_id, created_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (quiz_id, "paper", "assessment", "exam-paper", storage.dumps(questions), user_id, now))
    return {
        "quizId": quiz_id, "lessonId": "paper", "kind": "assessment",
        "mode": "bank", "provider": "exam-paper", "createdAt": now,
        "total": len(questions), "paperId": paper_id,
        "paperTitle": p["title"], "totalPoints": p["totalScore"],
        "questions": [dict(alib._sanitize_quiz_question(q, i + 1), points=q["points"], pointsLabel=f"{q['points']:g}分")
                      for i, q in enumerate(questions)],
    }


def publish_paper_to_class(conn, paper_id: str, body: dict, user_id: str) -> dict:
    from . import class_lib
    r = conn.execute("SELECT * FROM exam_papers WHERE paper_id=? AND user_id=?", (paper_id, user_id)).fetchone()
    if r is None:
        raise VaultError(404, "PAPER_NOT_FOUND", "试卷不存在或不属于当前账号")
    class_id = str(body.get("classId") or "").strip()
    if not class_id:
        raise VaultError(422, "MISSING_CLASS", "请选择要发布的班级 classId")
    try:
        c_row = class_lib._class_row(conn, class_id)
        class_lib._require_manager(conn, c_row, user_id)
        p_view = _paper_view(conn, r, with_answers=False)
        title = str(body.get("title") or "").strip() or f"试卷作答：{p_view['title']}"
        desc = (str(body.get("description") or "").strip()
                or f"试卷共 {p_view['questionCount']} 题，满分 {p_view['totalScore']:g} 分。请点击试卷查看打印版或在线作答。")
        task = class_lib.add_task(conn, user_id, class_id, {
            "title": title, "description": desc, "dueAt": body.get("dueAt"),
        })
    except class_lib.ClassError as e:
        raise VaultError(e.status, e.code, e.message)
    task_id = task["id"]
    t_cols = {x["name"] for x in conn.execute("PRAGMA table_info(class_tasks)")}
    if "paper_id" in t_cols:
        conn.execute("UPDATE class_tasks SET paper_id=? WHERE id=?", (paper_id, task_id))
    conn.execute("UPDATE exam_papers SET class_id=?, class_task_id=? WHERE paper_id=?",
                 (class_id, task_id, paper_id))
    task["paperId"] = paper_id
    return {"paperId": paper_id, "classId": class_id, "task": task}


def _table_exists(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


# ============================================================================
# 4. 学伴对话持久化与笔记资产化（P5）
# ============================================================================

def save_chat_turn(conn, lesson_id: str, user_id: str, question: str, answer: str,
                   citations: list, provider: str) -> str:
    now = storage.now_iso()
    conn.execute(
        "INSERT INTO chat_messages(msg_id, user_id, lesson_id, role, content, citations_json, steps_json, provider, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (storage.new_id("msg"), user_id, lesson_id, "user", question, "[]", "[]", "", now))
    aid = storage.new_id("msg")
    conn.execute(
        "INSERT INTO chat_messages(msg_id, user_id, lesson_id, role, content, citations_json, steps_json, provider, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (aid, user_id, lesson_id, "assistant", answer, storage.dumps(citations or []), "[]", provider or "", storage.now_iso()))
    return aid


def load_chat_history(conn, lesson_id: str, user_id: str, limit: int = 50) -> list[dict]:
    limit = max(1, min(200, int(limit)))
    rows = conn.execute(
        "SELECT * FROM chat_messages WHERE lesson_id=? AND user_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
        (lesson_id, user_id, limit)).fetchall()
    rows = list(reversed(rows))
    sent_texts = {}
    done = conn.execute("SELECT result_json FROM jobs WHERE lesson_id=? AND status='done' ORDER BY created_at DESC, rowid DESC LIMIT 1",
                        (lesson_id,)).fetchone()
    if done is not None:
        for s in (storage.loads(done["result_json"], {}).get("sentences") or []):
            if s.get("id"):
                sent_texts[s["id"]] = {"text": s.get("text") or "", "startMs": s.get("startMs")}
    out = []
    for r in rows:
        cits = storage.loads(r["citations_json"], [])
        details = [{"sentenceId": cid, "text": sent_texts[cid]["text"], "startMs": sent_texts[cid]["startMs"]}
                   for cid in cits if isinstance(cid, str) and cid in sent_texts]
        out.append({
            "msgId": r["msg_id"], "id": r["msg_id"], "role": r["role"], "content": r["content"],
            "citations": [c for c in cits if isinstance(c, str)],
            "citationDetails": details, "provider": r["provider"] or "",
            "createdAt": r["created_at"],
        })
    return out


def _note_view(r, with_content: bool = True) -> dict:
    content = r["content_md"] or ""
    v = {
        "noteId": r["note_id"], "id": r["note_id"],
        "title": r["title"], "noteKind": r["note_kind"],
        "noteKindLabel": {"note": "课堂/自由笔记", "wrong-review": "错题复盘笔记", "chat-digest": "学伴问答沉淀"}.get(r["note_kind"], "笔记"),
        "lessonId": r["lesson_id"], "wrongId": r["wrong_id"],
        "category": r["category"] or "计算机", "subcategory": r["subcategory"] or "",
        "tags": storage.loads(r["tags_json"], []),
        "resourceId": r["resource_id"], "status": r["status"],
        "excerpt": re.sub(r"[#*`\n]+", " ", content).strip()[:140],
        "charCount": len(content),
        "createdAt": r["created_at"], "updatedAt": r["updated_at"],
    }
    if with_content:
        v["contentMd"] = content
    return v


def _get_owned_note(conn, note_id: str, user_id: str):
    r = conn.execute("SELECT * FROM user_notes WHERE note_id=?", (note_id,)).fetchone()
    if r is None:
        raise VaultError(404, "NOTE_NOT_FOUND", "笔记不存在")
    if r["user_id"] != user_id:
        raise VaultError(403, "NOTE_FORBIDDEN", "无权访问其他用户的笔记")
    return r


def list_notes(conn, user_id: str, note_kind: str = "", q: str = "", lesson_id: str = "") -> dict:
    rows = conn.execute(
        "SELECT * FROM user_notes WHERE user_id=? ORDER BY updated_at DESC, created_at DESC",
        (user_id,)).fetchall()
    items = []
    for r in rows:
        if note_kind and r["note_kind"] != note_kind:
            continue
        if lesson_id and (r["lesson_id"] or "") != lesson_id:
            continue
        if q:
            hay = f"{r['title']}\n{r['content_md']}\n{r['tags_json']}".lower()
            if q.lower() not in hay:
                continue
        items.append(_note_view(r, with_content=True))
    counts = {
        "total": len(items),
        "byKind": {
            "note": sum(1 for x in items if x["noteKind"] == "note"),
            "wrong-review": sum(1 for x in items if x["noteKind"] == "wrong-review"),
            "chat-digest": sum(1 for x in items if x["noteKind"] == "chat-digest"),
        },
        "published": sum(1 for x in items if x["status"] == "public" or x["resourceId"]),
    }
    return {"total": len(items), "counts": counts, "items": items}


def create_note(conn, body: dict, user_id: str) -> dict:
    title = str(body.get("title") or "").strip()[:160]
    content = str(body.get("contentMd") or "").strip()
    if not title or not content:
        raise VaultError(422, "NOTE_INCOMPLETE", "笔记标题和内容不能为空")
    kind = str(body.get("noteKind") or "note").strip()
    if kind not in ("note", "wrong-review", "chat-digest"):
        kind = "note"
    tags = body.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in re.split(r"[,，、\s]+", tags) if t.strip()]
    nid = storage.new_id("nt")
    now = storage.now_iso()
    conn.execute(
        "INSERT INTO user_notes(note_id, user_id, title, content_md, note_kind, lesson_id, wrong_id,"
        " category, subcategory, tags_json, resource_id, status, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (nid, user_id, title, content[:50000], kind, body.get("lessonId") or None, body.get("wrongId") or None,
         str(body.get("category") or "计算机")[:40], str(body.get("subcategory") or "")[:60],
         storage.dumps([str(t)[:30] for t in tags][:10]), None, "private", now, now))
    r = conn.execute("SELECT * FROM user_notes WHERE note_id=?", (nid,)).fetchone()
    return _note_view(r)


def update_note(conn, note_id: str, body: dict, user_id: str) -> dict:
    r = _get_owned_note(conn, note_id, user_id)
    title = str(body["title"]).strip()[:160] if body.get("title") is not None else r["title"]
    content = str(body["contentMd"])[:50000] if body.get("contentMd") is not None else r["content_md"]
    if not title or not content.strip():
        raise VaultError(422, "NOTE_INCOMPLETE", "笔记标题与内容不能为空")
    tags_json = r["tags_json"]
    if body.get("tags") is not None:
        tg = body["tags"] if isinstance(body["tags"], list) else [body["tags"]]
        tags_json = storage.dumps([str(t)[:30] for t in tg][:10])
    conn.execute(
        "UPDATE user_notes SET title=?, content_md=?, category=?, subcategory=?, tags_json=?, updated_at=? WHERE note_id=?",
        (title, content, str(body.get("category") or r["category"]), str(body.get("subcategory") if body.get("subcategory") is not None else r["subcategory"]),
         tags_json, storage.now_iso(), note_id))
    r2 = conn.execute("SELECT * FROM user_notes WHERE note_id=?", (note_id,)).fetchone()
    return _note_view(r2)


def delete_note(conn, note_id: str, user_id: str) -> None:
    _get_owned_note(conn, note_id, user_id)
    conn.execute("DELETE FROM user_notes WHERE note_id=?", (note_id,))


def build_wrong_review_note(conn, wrong_id: str, user_id: str, *, ai_tip: bool = False) -> dict:
    row = alib.get_wrong_row(conn, wrong_id, user_id)
    if row is None:
        raise VaultError(404, "WRONG_NOT_FOUND", "错题不存在或不属于当前账号")
    vw = alib._wrong_view(row)
    q_type_label = vw["typeLabel"]
    opts_md = "\n".join(f"- {'ABCDEFGH'[i]}．{o}" for i, o in enumerate(vw["options"])) if vw["options"] else ""
    ans_correct = vw["answerLabel"] or vw["answerText"] or ""
    ans_my = vw.get("myAnswerText") or (f"{grading_mod.LETTERS[vw['myChoice']]}" if isinstance(vw.get("myChoice"), int) and vw["myChoice"] < 8 else "（首次收录未记录作答或手动录入）")
    # 课堂出处文本
    src_block = ""
    sid = vw.get("sourceSentenceId")
    if sid and vw.get("lessonId"):
        lookup = alib._lesson_sentence_lookup(conn, vw["lessonId"])
        sinfo = lookup.get(sid) or {}
        txt = str(sinfo.get("text") or "")
        ms = vw.get("sourceStartMs") if vw.get("sourceStartMs") is not None else sinfo.get("startMs")
        if txt:
            sec = int(ms // 1000) if isinstance(ms, int) else 0
            mm, ss = divmod(sec, 60)
            src_block = (f"## 五、课堂原句出处\n\n> 「{txt}」\n>\n> —— 时间点 **{mm:02d}:{ss:02d}**"
                         + (f"，第 **{vw['sourcePageNo']}** 页课件" if vw.get("sourcePageNo") else "")
                         + f"\n> 原课跳转：`/lesson.html?id={vw['lessonId']}&seekMs={int(ms or 0)}`\n\n")

    tip_md = ""
    provider_tip = "rule"
    if ai_tip and ai_mod.dashscope_available():
        try:
            raw = ai_mod.dashscope_chat_json(
                "你是帮助学生防止再错的辅导老师。根据错题题干、正确答案与解析，用不超过 80 字写一句通俗好记的「防错锦囊/口诀」，"
                "严禁引入题干和解析中未出现的其他工具或术语。只输出 JSON：{\"tip\":\"...\"}",
                f"题干：{vw['stem']}\n正确答案：{ans_correct}\n解析：{vw['analysis']}", timeout=30, max_tokens=200)
            t = str(raw.get("tip") or "").strip() if isinstance(raw, dict) else ""
            if t and not ground.violations(t, ground.mentioned_families(vw["stem"] + "\n" + vw["analysis"])):
                tip_md = t
                provider_tip = "dashscope"
        except Exception:  # noqa: BLE001
            tip_md = ""

    stars = vw["stars"]
    stars_str = ("★" * stars + "☆" * (5 - stars)) if stars else "未标星（0 星）"
    body_md = f"""## 一、题目与题型

**题型**：{q_type_label}　|　**所属分类**：{vw['category']} / {vw['subcategory']}　|　**难度**：{vw.get('difficulty') or '入门'}

**题干**：{vw['stem']}

{opts_md or ''}

---

## 二、我的作答 vs 标准答案

- **我的作答**：{ans_my}
- **正确答案**：{ans_correct}
- **累计错误次数**：{vw['wrongCount']} 次
- **重要度（星级）**：{stars_str}
- **掌握状态**：{vw['masteryStateLabel']}（掌握概率 {vw['masteryProb']:.0%}，参考阈值 {vw['masteryThreshold']:.0%}，与重要度独立建模）
- **下次复习时间**：{vw.get('nextReviewAt') or '今日可复习'}（艾宾浩斯间隔：1、2、4、7、15、30 天）

---

## 三、标准解析与知识点拆解

{vw['analysis'] or '（暂无标准解析，可点击 AI 讲解补充）'}

{f'**防错锦囊**（{provider_tip}）：{tip_md}' if tip_md else ''}

{src_block}## 四、错因复盘自检（写下你自己的答案）

1. **知识盲区**：这道题考查的核心概念是什么？我当时把它和哪个概念混淆了？
   > 
2. **审题信号**：题干里哪个关键词（如“不正确的是”“至少”“必须”）是解题突破口？
   > 
3. **举一反三**：如果条件反过来（或数值改变），结论会怎么变？尝试口述一个变式。
   > 
"""
    title = f"错题复盘｜{re.sub(r'\s+', ' ', vw['stem']).strip()[:34]}"
    tags = list(dict.fromkeys([vw["category"], vw["subcategory"], "错题复盘"] + (vw.get("tags") or [])[:3]))
    now = storage.now_iso()
    # 同一错题已有复盘笔记时更新，避免反复点击堆积重复笔记
    exist = conn.execute(
        "SELECT * FROM user_notes WHERE user_id=? AND wrong_id=? AND note_kind='wrong-review' ORDER BY updated_at DESC LIMIT 1",
        (user_id, wrong_id)).fetchone()
    updated_existing = exist is not None
    if exist is not None:
        conn.execute(
            "UPDATE user_notes SET title=?, content_md=?, category=?, subcategory=?, tags_json=?, lesson_id=?, updated_at=? WHERE note_id=?",
            (title, body_md, vw["category"], vw["subcategory"], storage.dumps(tags[:8]),
             vw.get("lessonId"), now, exist["note_id"]))
        nid = exist["note_id"]
    else:
        nid = storage.new_id("nt")
        conn.execute(
            "INSERT INTO user_notes(note_id, user_id, title, content_md, note_kind, lesson_id, wrong_id,"
            " category, subcategory, tags_json, resource_id, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (nid, user_id, title, body_md, "wrong-review", vw.get("lessonId"), wrong_id,
             vw["category"], vw["subcategory"], storage.dumps(tags[:8]), None, "private", now, now))
    r2 = conn.execute("SELECT * FROM user_notes WHERE note_id=?", (nid,)).fetchone()
    out = _note_view(r2)
    out["updatedExisting"] = updated_existing
    return out


def build_chat_digest_note(conn, lesson_id: str, user_id: str, body: dict) -> dict:
    turns = int(body.get("turns") or 6)
    turns = max(2, min(30, turns))
    hist = load_chat_history(conn, lesson_id, user_id, limit=turns)
    if not hist:
        raise VaultError(404, "CHAT_EMPTY", "这节课还没有可沉淀的学伴对话，先向学伴提问吧")
    t_row = conn.execute("SELECT title FROM lessons_meta WHERE lesson_id=?", (lesson_id,)).fetchone()
    lesson_title = (t_row["title"] if t_row and t_row["title"] else "") or f"课堂 {lesson_id}"
    pairs: list[tuple[dict, Optional[dict]]] = []
    cur_u = None
    for m in hist:
        if m["role"] == "user":
            if cur_u is not None:
                pairs.append((cur_u, None))
            cur_u = m
        elif m["role"] == "assistant" and cur_u is not None:
            pairs.append((cur_u, m))
            cur_u = None
    if cur_u is not None:
        pairs.append((cur_u, None))

    parts = [f"> 来源课堂：**{lesson_title}**　|　沉淀问答组数：{len(pairs)}　|　由课镜 ClassLens 问答学伴自动整理\n"]
    tags = {"学伴沉淀", lesson_title[:16]}
    for i, (u, a) in enumerate(pairs, start=1):
        parts.append(f"## Q{i}：{u['content'].strip()}\n")
        if a is not None:
            parts.append(f"**学伴解答**：\n\n{a['content'].strip()}\n")
            if a.get("citationDetails"):
                parts.append("\n**课堂依据（点击时间点可定位）：**\n")
                for d in a["citationDetails"][:4]:
                    sec = int((d.get("startMs") or 0) // 1000)
                    mm, ss = divmod(sec, 60)
                    parts.append(f"- [{mm:02d}:{ss:02d}] {d['text']}（`sentenceId={d['sentenceId']}`）")
            parts.append("")
    md = "\n".join(parts)
    title = str(body.get("title") or "").strip()[:120] or f"学伴问答沉淀｜{lesson_title[:24]}"
    return create_note(conn, {
        "title": title, "contentMd": md, "noteKind": "chat-digest",
        "lessonId": lesson_id, "category": body.get("category") or "计算机",
        "tags": sorted(tags),
    }, user_id)


def publish_note(conn, note_id: str, user_id: str, *, publish_public: bool = True,
                 category: Optional[str] = None) -> dict:
    r = _get_owned_note(conn, note_id, user_id)
    title = r["title"]
    safe_name = re.sub(r'[\\/:*?"<>|\r\n]+', "_", title).strip() or "课堂笔记"
    if not safe_name.endswith(".md"):
        safe_name += ".md"
    # 写入文件头元信息，保证预览/下载独立可读（无本地路径、无个人信息）
    kind_label = _note_view(r)["noteKindLabel"]
    md_doc = (
        f"# {title}\n\n"
        f"> 笔记类型：{kind_label}　|　来源：课镜 ClassLens 个人笔记本\n\n"
        f"{r['content_md'].strip()}\n"
    )
    try:
        rid = None
        old_row = None
        if r["resource_id"]:
            old_row = conn.execute(
                "SELECT * FROM resources WHERE resource_id=? AND user_id=? AND origin='user'",
                (r["resource_id"], user_id)).fetchone()
        if old_row is not None:
            rid = r["resource_id"]
            from pathlib import Path as _Path
            fp = old_row["file_path"]
            if fp:
                _Path(fp).write_bytes(md_doc.encode("utf-8"))
            now_s = storage.now_iso()
            conn.execute(
                "UPDATE resources SET title=?, note=?, file_size=?, updated_at=? WHERE resource_id=?",
                (title, f"{kind_label} · 由课镜笔记本沉淀", len(md_doc.encode("utf-8")), now_s, rid))
            # 重新 AI/规则分类并同步公开/私有状态
            cls, by = resource_lib.classify_info({
                "title": title, "kind": "doc", "source": "本机上传",
                "note": kind_label, "textExcerpt": r["content_md"][:2000],
            })
            if cls:
                resource_lib._apply_classification({}, cls, by)  # 校验分类结构无副作用
            if publish_public:
                res = resource_lib.publish_resource(rid, user_id=user_id)
            else:
                if old_row["status"] == "public":
                    resource_lib.withdraw_resource(rid, user_id=user_id)
                rr = resource_lib._get_user_row(rid, user_id)
                res = resource_lib.row_to_resource(rr)
        else:
            res = resource_lib.create_from_file(
                safe_name, md_doc.encode("utf-8"), mime="text/markdown",
                title=title, note=f"{kind_label} · 由课镜笔记本沉淀发布",
                user_id=user_id)
            rid = res["id"]
            if publish_public:
                res = resource_lib.publish_resource(rid, user_id=user_id)
    except resource_lib.ResourceError as e:
        raise VaultError(e.status, e.code, e.message)
    new_status = "public" if publish_public else "private"
    conn.execute("UPDATE user_notes SET resource_id=?, status=?, updated_at=? WHERE note_id=?",
                 (rid, new_status, storage.now_iso(), note_id))
    r2 = conn.execute("SELECT * FROM user_notes WHERE note_id=?", (note_id,)).fetchone()
    out = _note_view(r2)
    out["resource"] = res
    out["publishMessage"] = ("已发布到公共资源库，同时在「我的资料」可见" if publish_public
                             else "已保存到「我的资料」（仅自己可见，未公开）")
    return out


def unpublish_note(conn, note_id: str, user_id: str) -> dict:
    r = _get_owned_note(conn, note_id, user_id)
    if r["resource_id"]:
        try:
            resource_lib.withdraw_resource(r["resource_id"], user_id=user_id)
        except Exception:  # noqa: BLE001
            pass
    conn.execute("UPDATE user_notes SET status='private', updated_at=? WHERE note_id=?",
                 (storage.now_iso(), note_id))
    r2 = conn.execute("SELECT * FROM user_notes WHERE note_id=?", (note_id,)).fetchone()
    return _note_view(r2)
