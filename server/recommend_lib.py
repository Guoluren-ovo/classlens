# -*- coding: utf-8 -*-
"""AI 个性化资源推荐（契约 v0.7.0-draft）。

口径：
- 候选池永远是真实公共资源池（种子＋已发布投稿），绝不编造资源或 url；
- 在线（AI_PROVIDER=dashscope）：把身份档案 + 学习行为 + 候选池交给 qwen-plus 只做「从候选里选 id/排序/写理由」，
  返回 id 逐个校验属于候选池，非法 id 丢弃；失败/超时/无有效 id → 回退确定性规则并如实标注 provider=rule；
- 离线（AI_PROVIDER=mock）或未登录演示：直接规则推荐，provider=rule，不冒充真模型；
- 学生：年级 + 专业 + 学科 + 错题知识点/学习目标；教师：学科 + 授课年级 + 教学重点 + 教学环节（备课/讲授/测评/复习）。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from . import ai as ai_mod
from . import auth_lib, resource_lib, storage


class RecommendError(RuntimeError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


STUDENT_SUBJECT_BY_MAJOR = {
    "软件工程": "软件工程", "计算机": "软件工程", "软件测试": "软件测试",
    "数学": "高等数学", "大学英语": "大学英语", "通识": "通识",
}
STAGE_BOOST = {"备课": 6, "课堂讲授": 4, "作业与测评": 2, "复习": 2}

PROVIDER_LABEL = {
    "dashscope": "AI 个性化推荐（DashScope 真模型）",
    "rule": "规则推荐（离线/未配置真模型，按身份与薄弱点确定性匹配）",
}


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _tokens(text: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"[,，、;；。.!！?\s/]+", str(text or "")) if p.strip()]
    out = []
    for p in parts:
        if 2 <= len(p) <= 16 and p not in out:
            out.append(p)
    return out[:6]


def _student_subject(profile: dict) -> str:
    m = str(profile.get("major") or "")
    for k, v in STUDENT_SUBJECT_BY_MAJOR.items():
        if k in m:
            return v
    return m or "软件工程"


def _load_behavior(conn, user_id: str) -> dict:
    wrong_rows = conn.execute(
        "SELECT category, subcategory, tags_json, stars FROM wrong_questions "
        "WHERE user_id=? AND status!='mastered' ORDER BY stars DESC, updated_at DESC LIMIT 10",
        (user_id,)).fetchall()
    wrong_topics: list[str] = []
    for r in wrong_rows:
        for t in [r["subcategory"], r["category"]] + (storage.loads(r["tags_json"], []) or []):
            t = str(t or "").strip()
            if t and t not in wrong_topics and t not in ("软件测试", "软件工程", "计算机与软件"):
                wrong_topics.append(t)
    wrong_topics = wrong_topics[:8]
    acc_row = conn.execute(
        "SELECT COALESCE(SUM(qa.score),0) sc, COALESCE(SUM(qa.total),0) tt FROM quiz_answers qa "
        "JOIN quizzes q ON q.quiz_id=qa.quiz_id WHERE COALESCE(q.user_id, ?)=?",
        (storage.DEMO_USER_ID, user_id)).fetchone()
    total_ans, total_ok = int(acc_row["tt"] or 0), int(acc_row["sc"] or 0)
    weak_count = conn.execute(
        "SELECT COUNT(*) c FROM wrong_questions WHERE user_id=? AND status!='mastered'",
        (user_id,)).fetchone()["c"]
    pending_tasks: list[str] = []
    try:
        trows = conn.execute(
            "SELECT ct.title FROM class_tasks ct JOIN class_members cm ON cm.class_id=ct.class_id "
            "LEFT JOIN class_task_submissions s ON s.task_id=ct.id AND s.user_id=? "
            "WHERE cm.user_id=? AND cm.status='active' AND COALESCE(s.status,'todo')='todo' "
            "ORDER BY ct.created_at DESC LIMIT 5", (user_id, user_id)).fetchall()
        pending_tasks = [r["title"] for r in trows]
    except Exception:  # noqa: BLE001 —— 旧库未建班级表时忽略
        pending_tasks = []
    return {
        "wrongTopics": wrong_topics, "wrongCount": len(wrong_rows), "weakCount": int(weak_count or 0),
        "quizAttempts": total_ans, "quizCorrect": total_ok,
        "quizAccuracy": round(total_ok / total_ans * 100, 1) if total_ans else None,
        "pendingClassTasks": pending_tasks,
    }


def _hay(res: dict) -> str:
    return " ".join([
        str(res.get("title") or ""), str(res.get("summary") or ""), str(res.get("note") or ""),
        str(res.get("category") or ""), str(res.get("subcategory") or ""),
        str(res.get("subject") or ""), str(res.get("course") or ""), str(res.get("teachStage") or ""),
        " ".join(str(t) for t in (res.get("tags") or [])),
    ]).lower()


def _score_resource(res: dict, profile: dict, behavior: dict) -> tuple[float, str, list[str]]:
    """确定性评分与推荐理由：返回 (score, reason, matchTags)。"""
    role = profile.get("role") or "student"
    role_label = "教师" if role == "teacher" else "学生"
    res_role = res.get("audienceRole") or "all"
    hay = _hay(res)
    tags: list[str] = []
    score = 0.0
    reasons: list[str] = []

    if role == "teacher":
        subject = profile.get("subject") or "通识"
        teach_grade = profile.get("teachGrade") or ""
        if res_role == "teacher":
            score += 10
            tags.append("教师资源")
        elif res_role == "all":
            score += 4
        else:  # student-only: 教师也可用，但不优先
            score -= 4
        if res.get("subject") == subject:
            score += 16
            tags.append(f"学科：{subject}")
            reasons.append(f"命中你的任教学科「{subject}」")
        elif res.get("course") == subject:
            score += 5
            tags.append(f"课程：{subject}")
        stage = res.get("teachStage") or ""
        if stage in STAGE_BOOST:
            score += STAGE_BOOST[stage]
            tags.append(f"教学环节：{stage}")
            reasons.append(f"可用于「{stage}」环节")
        rg = res.get("teachGrade") or res.get("grade") or ""
        if teach_grade and rg == teach_grade:
            score += 6
        elif teach_grade and rg in ("本科", "") and teach_grade in ("大一", "大二", "大三", "大四"):
            score += 4
        elif teach_grade and teach_grade == "研究生" and rg in ("研究生",):
            score += 6
        focus = _tokens(profile.get("teachingFocus") or "")
        hit_focus = [t for t in focus if t.lower() in hay]
        if hit_focus:
            score += 6
            tags.append(f"教学重点命中：{hit_focus[0]}")
            reasons.append(f"贴合你的教学重点「{hit_focus[0]}」")
        if not reasons:
            reasons.append(f"适合{role_label}教学参考的{res.get('category') or '公共'}资源")
        if teach_grade:
            tags.append(f"授课年级：{teach_grade}")
        reason = "；".join(reasons[:2]) + f"；资源覆盖「{res.get('category') or ''} › {res.get('subcategory') or ''}」。"
        return score, reason[:180], tags

    # ---- 学生 ----
    if res_role == "teacher":
        return -999, "", []
    grade = profile.get("grade") or ""
    major = profile.get("major") or ""
    if profile.get("onboardingDone") is False and not grade and not major:
        # 未完成身份引导的访客：按通用资源推荐，并诚实提示
        pass
    if res_role == "student":
        score += 4
    elif res_role == "all":
        score += 2
    if grade and res.get("grade") == grade:
        score += 12
        tags.append(f"年级：{grade}")
        reasons.append(f"匹配你的年级「{grade}」")
    elif grade and res.get("grade") in ("大四", "研究生") and grade not in ("大四", "研究生"):
        score -= 3
    if major and res.get("major") == major:
        score += 8
        tags.append(f"专业：{major}")
        reasons.append(f"对应你的专业「{major}」")
    subj = _student_subject(profile)
    if subj and res.get("subject") == subj:
        score += 4
        tags.append(f"学科：{subj}")
    topics = behavior.get("wrongTopics") or []
    hits = [t for t in topics if t.lower() in hay]
    if hits:
        score += min(8 * len(hits), 16)
        tags.append(f"薄弱点强化：{hits[0]}")
        reasons.append(f"针对你的错题知识点「{hits[0]}」强化")
    goal = _tokens(profile.get("learningGoal") or "")
    hit_goal = [t for t in goal if t.lower() in hay]
    if hit_goal:
        score += 4
        tags.append(f"学习目标：{hit_goal[0]}")
        reasons.append(f"贴合你的学习目标「{hit_goal[0]}」")
    if not reasons:
        reasons.append(f"公共资源库中的{res.get('category') or '优质'}资料，适合{grade or '本科'}学习")
    reason = "；".join(reasons[:2]) + f"；资源覆盖「{res.get('category') or ''} › {res.get('subcategory') or ''}」，属于{res.get('domainLabel') or '公共资源'}。"
    return score, reason[:180], tags


def _base_item(res: dict) -> dict:
    return {
        "id": res.get("id"), "title": res.get("title"), "kind": res.get("kind"),
        "url": res.get("url") or "", "fileUrl": res.get("fileUrl") or "",
        "source": res.get("source") or "", "note": res.get("note") or "",
        "summary": res.get("summary") or res.get("note") or "",
        "domain": res.get("domain") or "other", "domainLabel": res.get("domainLabel") or "",
        "category": res.get("category") or "", "subcategory": res.get("subcategory") or "",
        "difficulty": res.get("difficulty") or "入门", "tags": res.get("tags") or [],
        "grade": res.get("grade") or "", "major": res.get("major") or "",
        "subject": res.get("subject") or "", "course": res.get("course") or "",
        "teachStage": res.get("teachStage") or "", "audienceRole": res.get("audienceRole") or "all",
        "origin": res.get("origin") or "seed", "status": res.get("status") or "public",
        "contributor": res.get("contributor") or "课镜资源组",
    }


def _candidates(profile: dict, behavior: dict) -> list[tuple[dict, float, str, list[str]]]:
    out = []
    for idx, res in enumerate(resource_lib.all_public_resources()):
        score, reason, tags = _score_resource(res, profile, behavior)
        if score <= -900:
            continue
        out.append((score, -idx, res, reason, tags))
    out.sort(key=lambda t: (t[0], t[1]), reverse=True)
    ranked = []
    for score, neg_idx, res, reason, tags in out:
        ranked.append((res, score, reason, tags))
    return ranked


def _profile_summary(profile: dict) -> dict:
    role = profile.get("role") or "student"
    return {
        "displayName": profile.get("displayName") or "同学",
        "role": role, "roleLabel": auth_lib.ROLE_LABELS.get(role, "学生"),
        "school": profile.get("school") or "",
        "grade": profile.get("grade") or "", "major": profile.get("major") or "",
        "subject": profile.get("subject") or (_student_subject(profile) if role == "student" else ""),
        "teachGrade": profile.get("teachGrade") or "",
        "learningGoal": profile.get("learningGoal") or "",
        "teachingFocus": profile.get("teachingFocus") or "",
        "onboardingDone": bool(profile.get("onboardingDone")),
    }


def _sections(role: str, profile: dict, items: list[dict]) -> list[dict]:
    if role == "teacher":
        subject = profile.get("subject") or "通识"
        prepare = [it for it in items if it.get("teachStage") == "备课" or it.get("audienceRole") == "teacher"
                   and it.get("teachStage") == "备课"]
        if not prepare:
            prepare = [it for it in items if it.get("subject") == subject][:4]
        prep_ids = {it["id"] for it in prepare}
        teaching = [it for it in items if it["id"] not in prep_ids]
        return [
            {"key": "prepare", "title": f"备课资源 · {subject}", "icon": "📚", "items": prepare[:4]},
            {"key": "teaching", "title": f"授课年级资源 · {profile.get('teachGrade') or subject}", "icon": "🎯", "items": teaching[:4]},
        ]
    grade = profile.get("grade") or "本科"
    major = profile.get("major") or "通用"
    for_you = [it for it in items if not any(t.startswith("薄弱点强化") for t in (it.get("matchTags") or []))]
    weak = [it for it in items if any(t.startswith("薄弱点强化") for t in (it.get("matchTags") or []))]
    if not for_you:
        for_you = items[:4]
    return [
        {"key": "for-you", "title": f"为你推荐 · {grade}·{major}", "icon": "✨", "items": for_you[:4]},
        {"key": "weak", "title": "薄弱点强化", "icon": "🩹", "items": weak[:4]},
    ]


def _cache_get(conn, user_id: str, scene: str, limit: int) -> dict | None:
    row = conn.execute("SELECT payload_json, created_at FROM recommendation_cache WHERE user_id=? AND scene=?",
                       (user_id, f"{scene}:{limit}")).fetchone()
    if row is None:
        return None
    try:
        created = datetime.fromisoformat(row["created_at"])
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - created).total_seconds()
        if age > 300:
            return None
        payload = json.loads(row["payload_json"])
        payload["cached"] = True
        return payload
    except Exception:  # noqa: BLE001
        return None


def _cache_put(conn, user_id: str, scene: str, limit: int, payload: dict) -> None:
    try:
        conn.execute(
            "INSERT OR REPLACE INTO recommendation_cache(user_id, scene, payload_json, provider, created_at)"
            " VALUES (?,?,?,?,?)",
            (user_id, f"{scene}:{limit}", json.dumps(payload, ensure_ascii=False),
             payload.get("provider") or "rule", _now()))
    except Exception:  # noqa: BLE001
        pass


def recommend_resources(conn, user_id: str, *, scene: str = "home", limit: int = 8) -> dict:
    limit = max(1, min(12, int(limit or 8)))
    scene = (scene or "home").strip()[:24] or "home"
    profile = auth_lib.profile_for_user(conn, user_id)
    behavior = _load_behavior(conn, user_id)
    ranked = _candidates(profile, behavior)
    candidates = [r[0] for r in ranked[:24]]
    by_id = {r[0]["id"]: r for r in ranked}
    role = profile.get("role") or "student"

    # 1) 在线真模型：只从真实候选中选 id + 排序 + 生成理由；非法 id 丢弃
    try:
        provider_name = (getattr(ai_mod.get_ai(), "name", "mock") or "mock").lower()
    except Exception:  # noqa: BLE001 —— AI 配置异常时回退规则，不影响推荐可用
        provider_name = "mock"
    if provider_name == "dashscope":
        cached = _cache_get(conn, user_id, scene, limit)
        if cached is not None:
            return cached
        try:
            provider = ai_mod.get_ai()
            picked = provider.recommend_resources({
                "scene": scene, "limit": limit,
                "profile": _profile_summary(profile) | {
                    "learningGoal": profile.get("learningGoal") or "",
                    "teachingFocus": profile.get("teachingFocus") or "",
                },
                "behavior": behavior, "candidates": candidates,
            })
            items, used_ids = [], set()
            for p in picked:
                rid = str(p.get("id") or "")
                if rid not in by_id or rid in used_ids:
                    continue
                res, score, _rule_reason, tags = by_id[rid]
                it = _base_item(res)
                it.update({"score": round(min(100.0, 50 + score), 1),
                           "reason": str(p.get("reason") or "").strip()[:160] or _rule_reason,
                           "matchTags": tags, "provider": "dashscope"})
                items.append(it)
                used_ids.add(rid)
                if len(items) >= limit:
                    break
            if items:
                payload = {
                    "userId": user_id, "role": role, "roleLabel": auth_lib.ROLE_LABELS.get(role, "学生"),
                    "scene": scene, "provider": "dashscope", "providerLabel": PROVIDER_LABEL["dashscope"],
                    "generatedAt": _now(), "limit": limit,
                    "totalCandidates": len(ranked),
                    "profileSummary": _profile_summary(profile),
                    "behavior": behavior, "items": items,
                    "sections": _sections(role, profile, items),
                    "cached": False,
                }
                _cache_put(conn, user_id, scene, limit, payload)
                return payload
            fallback_note = "AI 推荐未返回有效候选，已回退规则推荐（不伪造 AI 结果）"
        except Exception as exc:  # noqa: BLE001 —— 真模型失败回退规则并如实标注
            fallback_note = f"AI 推荐暂不可用，已回退规则推荐（不伪造 AI 结果）：{str(exc)[:80]}"
    else:
        fallback_note = ""

    # 2) 确定性规则推荐（离线/演示/失败回退）
    items = []
    for res, score, reason, tags in ranked[:limit]:
        it = _base_item(res)
        it.update({"score": round(min(100.0, 50 + max(0.0, score)), 1), "reason": reason,
                   "matchTags": tags, "provider": "rule"})
        items.append(it)
    payload = {
        "userId": user_id, "role": role, "roleLabel": auth_lib.ROLE_LABELS.get(role, "学生"),
        "scene": scene, "provider": "rule", "providerLabel": PROVIDER_LABEL["rule"],
        "generatedAt": _now(), "limit": limit,
        "totalCandidates": len(ranked),
        "profileSummary": _profile_summary(profile),
        "behavior": behavior, "items": items,
        "sections": _sections(role, profile, items),
        "cached": False,
    }
    if fallback_note:
        payload["note"] = fallback_note
    return payload


def explain(conn, user_id: str, resource_id: str) -> dict:
    profile = auth_lib.profile_for_user(conn, user_id)
    behavior = _load_behavior(conn, user_id)
    pool = resource_lib.all_public_resources()
    res = next((r for r in pool if r.get("id") == resource_id), None)
    if res is None:
        raise RecommendError(404, "RESOURCE_NOT_FOUND", f"公共资源 {resource_id} 不存在")
    score, reason, tags = _score_resource(res, profile, behavior)
    if score <= -900:
        reason = "该资源面向教师备课，学生端仅作为公共资料可浏览；可切换教师身份获取备课推荐。"
    return {
        "resourceId": resource_id, "provider": "rule", "providerLabel": PROVIDER_LABEL["rule"],
        "score": round(min(100.0, max(0.0, 50 + score)), 1),
        "reason": reason, "matchTags": tags,
        "profileSummary": _profile_summary(profile),
        "behavior": {"wrongTopics": behavior["wrongTopics"], "weakCount": behavior["weakCount"],
                     "quizAccuracy": behavior["quizAccuracy"]},
        "generatedAt": _now(),
    }