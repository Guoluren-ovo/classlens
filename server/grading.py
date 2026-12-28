# -*- coding: utf-8 -*-
"""分级判分核心（P6a，参考小马错题本「客观题本地规则判分、主观题才交 AI 核验」理念）。

分级规则：
1. 单选 `single` / 判断 `judge`：本地规则比对 `answerIndex`，零模型调用，100% 确定。
2. 多选 `multi`：本地规则比对选项下标集合（全对才算对，少选/多选均不得分），100% 确定。
3. 填空 `fill`：
   - 先走本地确定性匹配（全半角归一化 NFKC、忽略空格标点、支持 `|`/`或` 等价表述与多答案无序匹配）；
   - 本地未精确匹配且 DashScope 可用时，交 AI 语义等价核验（容忍合理近义表述），结果显式标记
     `gradingMode='ai-semantic'`、`aiJudged=True` 并附判分依据，支持用户改判；
   - 若云端不可用，诚实按本地严格匹配判错并置 `pendingReview=True`，提示用户人工核对改判，绝不伪造通过。
4. 简答 `short` / 综合 `comprehensive`（仅在显式组卷或错题重做抽到开放题时）：
   - 云端可用时 AI 对照参考答案要点核验论证并给出依据，`gradingMode='ai-semantic'` 支持改判；
   - 云端不可用时返回 `gradingMode='self-review'`（`pendingReview=True`），给出参考答案请用户自评改判。
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

from . import ai as ai_mod

LETTERS = "ABCDEFGH"
LOCAL_OBJECTIVE_TYPES = ("single", "judge", "multi")
TEXT_TYPES = ("fill", "short", "comprehensive")
ALL_SUPPORTED_TYPES = ("single", "judge", "multi", "fill", "short", "comprehensive")


def _col(q: dict, key: str, default=None):
    try:
        if key in q:
            v = q[key]
            return default if v is None else v
    except Exception:  # noqa: BLE001
        pass
    return default


def multi_answer_indices(q: dict) -> list[int]:
    """多选题正确下标集合：优先 `answerIndices` / `answer_indices_json`，其次解析 `answerText`（如 A、C / AC）。"""
    raw = q.get("answerIndices")
    if raw is None and isinstance(q.get("answer_indices_json"), str):
        import json
        try:
            raw = json.loads(q["answer_indices_json"])
        except Exception:  # noqa: BLE001
            raw = None
    opts = q.get("options") or []
    limit = max(len(opts), 8)
    if isinstance(raw, list) and raw:
        out = sorted({int(i) for i in raw if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < limit})
        if out:
            return out
    txt = str(q.get("answerText") or "").strip()
    if txt and not re.search(r"[\u4e00-\u9fff]", txt):
        letters = re.findall(r"[A-Ha-h]", txt)
        # 防止 "B" 单独一个字母或正常英文答案被误判：必须是纯选项字母组合（字母间只允许分隔符）
        stripped = re.sub(r"[\s,，、;；./]+", "", txt).upper()
        if letters and "".join(letters).upper() == stripped:
            out = sorted({ord(ch.upper()) - 65 for ch in letters if 0 <= ord(ch.upper()) - 65 < limit})
            if out:
                return out
    idx = q.get("answerIndex")
    if isinstance(idx, int) and not isinstance(idx, bool):
        return [idx]
    return []


def letter_list(indices: list[int]) -> str:
    return "、".join(LETTERS[i] for i in indices if 0 <= i < len(LETTERS))


def answer_label_of(q: dict) -> str:
    qtype = q.get("type") or q.get("qtype") or "single"
    opts = q.get("options") or []
    if qtype == "multi":
        idxs = multi_answer_indices(q)
        return letter_list(idxs) or str(q.get("answerText") or "")
    idx = q.get("answerIndex")
    if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(opts):
        if qtype == "judge":
            return opts[idx] or ("正确" if idx == 0 else "错误")
        return f"{LETTERS[idx]}．{opts[idx]}" if idx < len(LETTERS) else str(opts[idx])
    return str(q.get("answerText") or "")


def user_answer_label(q: dict, *, choice=None, choices=None, text=None) -> str:
    qtype = q.get("type") or q.get("qtype") or "single"
    opts = q.get("options") or []
    if qtype == "multi":
        raw = choices if choices is not None else ([choice] if isinstance(choice, int) else [])
        idxs = sorted({int(i) for i in raw if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(LETTERS)})
        return letter_list(idxs) or str(text or "").strip()
    if qtype in ("single", "judge"):
        idx = choice if isinstance(choice, int) and not isinstance(choice, bool) else (
            choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], int) else None)
        if idx is not None:
            if qtype == "judge":
                return "正确" if idx == 0 else "错误"
            return f"{LETTERS[idx]}．{opts[idx]}" if 0 <= idx < min(len(opts), len(LETTERS)) else str(idx + 1)
        return str(text or "").strip()
    return str(text or "").strip()


def _norm_fill(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", s)


def _token_multiset(s: str) -> list[str]:
    parts = [p for p in re.split(r"[、,，;；\s|/]+", unicodedata.normalize("NFKC", str(s or "")).lower()) if p.strip()]
    norms = [_norm_fill(p) for p in parts]
    return sorted(n for n in norms if n)


def grade_fill_local(user_text: str, answer_text: str) -> bool:
    u = str(user_text or "").strip()
    ref = str(answer_text or "").strip()
    if not u or not ref:
        return False
    nu = _norm_fill(u)
    candidates = {_norm_fill(ref)}
    for alt in re.split(r"[|/]|或者|或", ref):
        na = _norm_fill(alt)
        if na:
            candidates.add(na)
    if nu in candidates:
        return True
    # 多空答案顺序不同但集合一致（如「语句覆盖、判定覆盖」 vs 「判定覆盖，语句覆盖」）
    t_ref = _token_multiset(ref)
    t_u = _token_multiset(u)
    return bool(t_ref) and len(t_ref) > 1 and t_u == t_ref


def ai_semantic_grade(q: dict, user_text: str, ref_answer: str, *, is_open: bool = False) -> tuple[bool, str]:
    """调用 DashScope 做语义等价/要点核验；失败抛异常由调用方回退。"""
    import json
    system = (
        "你是严谨的学科阅卷老师。请对照参考答案，判断学生作答在学科概念与逻辑上是否正确。"
        "要求：1）只依据题干、参考答案与学科事实判断，绝不臆造标准；"
        "2）措辞、语序、近义词或举例表述不同但核心含义与关键要点正确应判 correct=true；"
        "3）关键概念错误、混淆对象、漏掉核心否定词或与参考答案矛盾应判 false；"
        "4）只输出 JSON：{\"correct\": true或false, \"reason\": \"不超过80字的具体判分依据\"}。"
    )
    payload = {
        "题型": q.get("type") or "fill",
        "题干": q.get("stem") or "",
        "参考答案": ref_answer,
        "学生作答": user_text,
        "判分口径": "开放简答按核心要点覆盖与概念准确性判断" if is_open else "填空题判断学科含义是否与参考答案等价",
    }
    data = ai_mod.dashscope_chat_json(system, json.dumps(payload, ensure_ascii=False), timeout=30, max_tokens=400)
    if not isinstance(data, dict) or "correct" not in data:
        raise ai_mod.AIError("语义判分返回缺少 correct 字段")
    ok = data["correct"]
    if isinstance(ok, str):
        ok = ok.strip().lower() in ("true", "yes", "1", "是", "对")
    reason = str(data.get("reason") or "").strip()[:200] or ("AI 判定与参考答案含义一致" if ok else "AI 判定与参考答案存在偏差")
    return bool(ok), reason


def grade_answer(q: dict, *, choice: int | None = None, choices: list[int] | None = None,
                 text: str | None = None, allow_ai: bool = True) -> dict[str, Any]:
    """统一判分入口：返回判分结果与错题本同步所需的用户答案快照。"""
    qtype = q.get("type") or q.get("qtype") or "single"
    opts = q.get("options") or []
    u_label = user_answer_label(q, choice=choice, choices=choices, text=text)
    ans_label = answer_label_of(q)

    base = {
        "answerLabel": ans_label or str(q.get("answerText") or ""),
        "userAnswerLabel": u_label,
        "myChoice": None,
        "myChoices": [],
        "myAnswerText": None,
        "aiJudged": False,
        "pendingReview": False,
    }

    if qtype in ("single", "judge"):
        idx = choice
        if idx is None and isinstance(choices, list) and choices:
            idx = choices[0]
        if not isinstance(idx, int) or isinstance(idx, bool) or idx < 0 or idx >= max(len(opts), 2):
            return {**base, "correct": False, "gradingMode": "deterministic",
                    "judgeNote": "未作答或选项无效", "myChoice": idx if isinstance(idx, int) and not isinstance(idx, bool) else None}
        expected = q.get("answerIndex")
        correct = isinstance(expected, int) and idx == expected
        return {**base, "correct": correct, "gradingMode": "deterministic",
                "judgeNote": "本地规则比对标准选项（确定性判分）",
                "myChoice": idx, "myChoices": [idx]}

    if qtype == "multi":
        raw = choices if isinstance(choices, list) else ([choice] if isinstance(choice, int) and not isinstance(choice, bool) else [])
        user_idxs = sorted({int(i) for i in raw if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < max(len(opts), len(LETTERS))})
        ans_idxs = multi_answer_indices(q)
        correct = bool(user_idxs) and bool(ans_idxs) and user_idxs == ans_idxs
        note = "多选题全对得分（本地规则集合判分）" if correct else (
            f"未作答；正确答案为 {letter_list(ans_idxs)}" if not user_idxs
            else f"多选需全部选对且不多选；你的选择 {letter_list(user_idxs) or '无'}，正确答案 {letter_list(ans_idxs)}")
        return {**base, "correct": correct, "gradingMode": "deterministic", "judgeNote": note,
                "myChoice": user_idxs[0] if len(user_idxs) == 1 else None,
                "myChoices": user_idxs,
                "myAnswerText": letter_list(user_idxs) if user_idxs else None}

    # 文本类：填空 / 简答 / 综合
    u_text = str(text if text is not None else (u_label or "")).strip()
    ref = str(q.get("answerText") or "").strip()
    base["myAnswerText"] = u_text or None
    if qtype == "fill":
        if not u_text:
            return {**base, "correct": False, "gradingMode": "deterministic",
                    "judgeNote": "未作答（填空题本地比对标准答案）", "pendingReview": False}
        if grade_fill_local(u_text, ref):
            return {**base, "correct": True, "gradingMode": "deterministic",
                    "judgeNote": "与标准答案确定性匹配（本地规则判分）"}
        if allow_ai and ai_mod.dashscope_available():
            try:
                ok, reason = ai_semantic_grade(q, u_text, ref, is_open=False)
                return {**base, "correct": ok, "gradingMode": "ai-semantic", "aiJudged": True,
                        "judgeNote": f"AI 语义核验：{reason}（如判分有误可点击改判）"}
            except Exception as exc:  # noqa: BLE001 —— 云端失败诚实降级本地严格口径
                return {**base, "correct": False, "gradingMode": "deterministic-strict",
                        "pendingReview": True,
                        "judgeNote": f"未与标准答案逐字匹配，且云端语义核验暂不可用（{str(exc)[:50]}）；可人工核对后改判。"}
        return {**base, "correct": False, "gradingMode": "deterministic-strict",
                "pendingReview": True,
                "judgeNote": "未与标准答案逐字匹配；当前未启用云端语义核验，若表述等价可人工核对后点击「改判」。"}

    # short / comprehensive：开放题从不暗箱判对
    if not u_text:
        return {**base, "correct": False, "gradingMode": "deterministic",
                "judgeNote": "未作答（开放题请对照参考答案作答）", "pendingReview": False}
    if allow_ai and ai_mod.dashscope_available():
        try:
            ok, reason = ai_semantic_grade(q, u_text, ref, is_open=True)
            return {**base, "correct": ok, "gradingMode": "ai-semantic", "aiJudged": True,
                    "judgeNote": f"AI 语义判分（对照参考答案核验要点）：{reason}（可人工改判）"}
        except Exception as exc:  # noqa: BLE001
            return {**base, "correct": False, "gradingMode": "self-review",
                    "pendingReview": True,
                    "judgeNote": f"云端语义判分暂不可用（{str(exc)[:50]}），请对照参考答案自评后点击「改判」。"}
    return {**base, "correct": False, "gradingMode": "self-review",
            "pendingReview": True,
            "judgeNote": "开放题需对照参考答案自评（当前未启用云端语义核验），确认后请点击「我答对了」或保持「未通过」。"}
