# -*- coding: utf-8 -*-
"""账号、会话与身份档案（契约 v0.7.0-draft）。

- 密码：PBKDF2-HMAC-SHA256 + 每用户随机盐（标准库，无额外依赖），永不存明文。
- 会话：随机 token，仅存 SHA-256 哈希；默认 30 天有效；Authorization: Bearer <token>。
- 兼容：未携带 Authorization 的旧接口继续走「演示账号 u_demo」，已有单用户演示数据不丢；
  已注册用户的数据通过 user_id 隔离，错题/测验历史/我的资料/班级/推荐互不可见。
- 身份档案：role=student 时看 grade + major；role=teacher 时看 subject + teach_grade。
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

from . import storage

DEMO_USER_ID = storage.DEMO_USER_ID
SESSION_DAYS = 30
PBKDF2_ITERATIONS = 120_000

ROLES = ("student", "teacher")
ROLE_LABELS = {"student": "学生", "teacher": "教师"}
GRADES = ("大一", "大二", "大三", "大四", "研究生")
SUBJECTS = ("软件工程", "软件测试", "高等数学", "大学英语", "通识")
AVATAR_COLORS = ("blue", "green", "amber", "rose", "violet", "cyan")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fff]{3,24}$")


class AuthError(RuntimeError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITERATIONS).hex()


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _password_ok(password: str) -> tuple[str, str]:
    pwd = str(password or "")
    if len(pwd) < 6 or len(pwd) > 64:
        raise AuthError(422, "AUTH_BAD_PASSWORD", "密码长度需为 6~64 位")
    return pwd, secrets.token_hex(16)


def _profile_defaults(display_name: str, role: str = "student") -> dict:
    return {
        "displayName": display_name or "同学", "role": role if role in ROLES else "student",
        "school": "", "major": "", "grade": "", "subject": "", "teachGrade": "",
        "teachingFocus": "", "learningGoal": "", "bio": "",
        "avatarColor": "blue", "onboardingDone": False,
        "checkins": 0, "streakDays": 0, "lastCheckinDate": None,
    }


def _validate_role(value) -> str:
    r = str(value or "").strip()
    if r not in ROLES:
        raise AuthError(422, "AUTH_BAD_ROLE", "role 仅支持 student / teacher")
    return r


def _validate_grade(value, field_label: str = "grade", required: bool = False) -> str:
    g = str(value or "").strip()
    if not g:
        if required:
            raise AuthError(422, "AUTH_BAD_GRADE", f"{field_label} 不能为空")
        return ""
    if g not in GRADES:
        raise AuthError(422, "AUTH_BAD_GRADE", f"{field_label} 仅支持 {' / '.join(GRADES)}")
    return g


def _validate_subject(value, required: bool = False) -> str:
    s = str(value or "").strip()
    if not s:
        if required:
            raise AuthError(422, "AUTH_BAD_SUBJECT", "教师学科不能为空")
        return ""
    if s not in SUBJECTS:
        raise AuthError(422, "AUTH_BAD_SUBJECT", f"subject 仅支持 {' / '.join(SUBJECTS)}")
    return s


def _validate_text(value, field: str, max_len: int) -> str:
    s = str(value or "").strip()
    if len(s) > max_len:
        raise AuthError(422, "AUTH_BAD_PROFILE", f"{field} 最多 {max_len} 字")
    return s


def _normalize_profile_payload(body: dict, *, partial: bool = True) -> dict:
    """把前端 camelCase 字段转换为 user_profiles 列值；partial=False 用于注册。"""
    out: dict = {}
    if "displayName" in body or not partial:
        name = str(body.get("displayName") or "").strip()
        if not name and not partial:
            name = ""
        elif not name:
            raise AuthError(422, "AUTH_BAD_PROFILE", "displayName 不能为空")
        elif len(name) > 24:
            raise AuthError(422, "AUTH_BAD_PROFILE", "显示名最多 24 字")
        if name or not partial:
            out["display_name"] = name
    # Pydantic model_dump() 会把未填的可选字段以 None 带入：partial=True 时空 role 视为未提供，不触发误拒。
    raw_role = body.get("role")
    has_explicit_role = raw_role is not None and str(raw_role).strip() != ""
    if has_explicit_role:
        out["role"] = _validate_role(raw_role)
    elif not partial:
        out["role"] = _validate_role("student")
    if "school" in body:
        out["school"] = _validate_text(body.get("school"), "学校", 40)
    if "major" in body:
        out["major"] = _validate_text(body.get("major"), "专业", 24)
    if "grade" in body:
        out["grade"] = _validate_grade(body.get("grade"), "年级")
    if "subject" in body:
        out["subject"] = _validate_subject(body.get("subject"))
    if "teachGrade" in body:
        g = body.get("teachGrade")
        out["teach_grade"] = _validate_grade(g, "授课年级") if str(g or "").strip() else ""
    if "teachingFocus" in body:
        out["teaching_focus"] = _validate_text(body.get("teachingFocus"), "教学重点", 120)
    if "learningGoal" in body:
        out["learning_goal"] = _validate_text(body.get("learningGoal"), "学习目标", 120)
    if "bio" in body:
        out["bio"] = _validate_text(body.get("bio"), "简介", 200)
    if "avatarColor" in body:
        c = str(body.get("avatarColor") or "blue").strip()
        if c not in AVATAR_COLORS:
            raise AuthError(422, "AUTH_BAD_PROFILE", f"avatarColor 仅支持 {' / '.join(AVATAR_COLORS)}")
        out["avatar_color"] = c
    return out


def _onboarding_done(profile: dict) -> bool:
    role = profile.get("role") or "student"
    if role == "teacher":
        return bool(profile.get("subject") and profile.get("teach_grade"))
    return bool(profile.get("grade") and profile.get("major"))


def _profile_view(row) -> dict:
    if row is None:
        return {}
    p = dict(row)
    done = bool(p.get("onboarding_done"))
    return {
        "userId": p["user_id"],
        "displayName": p.get("display_name") or "同学",
        "role": p.get("role") or "student",
        "roleLabel": ROLE_LABELS.get(p.get("role") or "student", "学生"),
        "school": p.get("school") or "",
        "major": p.get("major") or "",
        "grade": p.get("grade") or "",
        "subject": p.get("subject") or "",
        "teachGrade": p.get("teach_grade") or "",
        "teachingFocus": p.get("teaching_focus") or "",
        "learningGoal": p.get("learning_goal") or "",
        "bio": p.get("bio") or "",
        "avatarColor": p.get("avatar_color") or "blue",
        "onboardingDone": done,
        "checkins": int(p.get("checkins_n") or 0),
        "streakDays": int(p.get("streak_days") or 0),
        "lastCheckinDate": p.get("last_checkin_date"),
        "updatedAt": p.get("updated_at") or "",
    }


def _user_view(row) -> dict:
    return {
        "userId": row["user_id"], "username": row["username"],
        "displayName": row["display_name"] if "display_name" in row.keys() else row["username"],
        "role": row["role"] if "role" in row.keys() else "student",
        "createdAt": row["created_at"], "lastLoginAt": row["last_login_at"],
    }


def _ensure_profile_row(conn, user_id: str, display_name: str, role: str = "student") -> None:
    conn.execute(
        "INSERT OR IGNORE INTO user_profiles(user_id, display_name, role, updated_at) VALUES (?,?,?,?)",
        (user_id, display_name, role, storage.now_iso()),
    )


def _insert_session(conn, user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    now = _now_iso()
    expires = (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).isoformat(timespec="seconds")
    # 清理过期会话，避免 sessions 表无限增长
    conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    conn.execute(
        "INSERT INTO sessions(token_hash, user_id, expires_at, created_at) VALUES (?,?,?,?)",
        (_hash_token(token), user_id, expires, now),
    )
    return token


def register(conn, body: dict) -> dict:
    username = str((body or {}).get("username") or "").strip()
    if not USERNAME_RE.match(username):
        raise AuthError(422, "AUTH_BAD_USERNAME", "用户名需为 3~24 位中英文、数字或下划线")
    raw_pwd = str((body or {}).get("password") or "")
    password, salt = _password_ok(raw_pwd)
    exists = conn.execute("SELECT 1 FROM users WHERE lower(username)=lower(?)", (username,)).fetchone()
    if exists:
        raise AuthError(409, "USERNAME_TAKEN", f"用户名 {username} 已被注册，请换一个")
    role = _validate_role((body or {}).get("role") or "student")
    profile_patch = _normalize_profile_payload(body or {}, partial=True)
    profile_patch["role"] = role
    display_name = profile_patch.get("display_name") or username
    uid = storage.new_id("usr")
    now = storage.now_iso()
    pwd_hash = _hash_password(password, salt)
    conn.execute(
        "INSERT INTO users(user_id, username, password_hash, password_salt, status, created_at, last_login_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (uid, username, pwd_hash, salt, "active", now, now),
    )
    conn.execute(
        "INSERT INTO user_profiles(user_id, display_name, role, school, major, grade, subject, teach_grade,"
        " teaching_focus, learning_goal, bio, avatar_color, onboarding_done, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (uid, display_name, role, profile_patch.get("school", ""), profile_patch.get("major", ""),
         profile_patch.get("grade", ""), profile_patch.get("subject", ""), profile_patch.get("teach_grade", ""),
         profile_patch.get("teaching_focus", ""), profile_patch.get("learning_goal", ""),
         profile_patch.get("bio", ""), profile_patch.get("avatar_color", "blue"),
         1 if _onboarding_done({"role": role, **{k: profile_patch.get(k, "") for k in
                                                   ("grade", "major", "subject", "teach_grade")}}) else 0,
         now),
    )
    token = _insert_session(conn, uid)
    return get_me(conn, uid) | {"token": token}


def login(conn, username: str, password: str) -> dict:
    username = str(username or "").strip()
    pwd = str(password or "")
    if not username or not pwd:
        raise AuthError(422, "AUTH_EMPTY", "请输入用户名和密码")
    row = conn.execute("SELECT * FROM users WHERE lower(username)=lower(?)", (username,)).fetchone()
    if row is None or row["status"] != "active":
        raise AuthError(401, "INVALID_CREDENTIALS", "用户名或密码错误")
    candidate = _hash_password(pwd, row["password_salt"])
    if not hmac.compare_digest(candidate, row["password_hash"]):
        raise AuthError(401, "INVALID_CREDENTIALS", "用户名或密码错误")
    _ensure_profile_row(conn, row["user_id"], row["username"])
    conn.execute("UPDATE users SET last_login_at=? WHERE user_id=?", (storage.now_iso(), row["user_id"]))
    token = _insert_session(conn, row["user_id"])
    return get_me(conn, row["user_id"]) | {"token": token}


def logout(conn, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (_hash_token(token),))


def extract_token(request) -> str | None:
    raw = ""
    try:
        raw = request.headers.get("authorization") or ""
    except Exception:  # noqa: BLE001
        raw = ""
    raw = raw.strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    return raw or None


def get_user_by_token(conn, token: str | None):
    if not token:
        return None
    row = conn.execute(
        "SELECT u.*, s.expires_at FROM sessions s JOIN users u ON u.user_id=s.user_id"
        " WHERE s.token_hash=? AND s.expires_at > ? AND u.status='active'",
        (_hash_token(token), _now_iso()),
    ).fetchone()
    return row


def optional_user(conn, request):
    """有合法 token → 用户行；无 token/无效 token → None（公开接口按访客演示口径）。"""
    token = extract_token(request)
    return get_user_by_token(conn, token) if token else None


def require_user(conn, request):
    token = extract_token(request)
    if not token:
        raise AuthError(401, "AUTH_REQUIRED", "请先登录")
    user = get_user_by_token(conn, token)
    if user is None:
        raise AuthError(401, "AUTH_INVALID", "登录已过期，请重新登录")
    return user


def user_id_for_request(conn, request) -> str:
    """业务接口的归属用户：登录用户返回 user_id；未登录/无效 token 回退演示账号 u_demo。"""
    user = optional_user(conn, request)
    return user["user_id"] if user is not None else DEMO_USER_ID


def _profile_row_auth(conn, user_id: str):
    row = conn.execute("SELECT * FROM user_profiles WHERE user_id=?", (user_id,)).fetchone()
    if row is None:
        u = conn.execute("SELECT username FROM users WHERE user_id=?", (user_id,)).fetchone()
        if u is None:
            return None
        _ensure_profile_row(conn, user_id, u["username"])
        row = conn.execute("SELECT * FROM user_profiles WHERE user_id=?", (user_id,)).fetchone()
    return row


def get_me(conn, user_id: str) -> dict:
    urow = conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
    if urow is None:
        raise AuthError(404, "USER_NOT_FOUND", "用户不存在")
    prow = _profile_row_auth(conn, user_id)
    user = {
        "userId": urow["user_id"], "username": urow["username"],
        "displayName": prow["display_name"] if prow else urow["username"],
        "role": prow["role"] if prow else "student",
        "createdAt": urow["created_at"], "lastLoginAt": urow["last_login_at"],
    }
    return {"user": user, "profile": _profile_view(prow)}


def update_profile(conn, user_id: str, body: dict) -> dict:
    _profile_row_auth(conn, user_id)
    patch = _normalize_profile_payload(body or {}, partial=True)
    if not patch:
        return get_me(conn, user_id)
    sets = ", ".join(f"{k}=?" for k in patch)
    conn.execute(f"UPDATE user_profiles SET {sets}, updated_at=? WHERE user_id=?",
                 list(patch.values()) + [storage.now_iso(), user_id])
    row = _profile_row_auth(conn, user_id)
    done = _onboarding_done({
        "role": row["role"], "grade": row["grade"], "major": row["major"],
        "subject": row["subject"], "teach_grade": row["teach_grade"],
    })
    conn.execute("UPDATE user_profiles SET onboarding_done=? WHERE user_id=?", (1 if done else 0, user_id))
    # 身份变化后推荐缓存失效
    try:
        conn.execute("DELETE FROM recommendation_cache WHERE user_id=?", (user_id,))
    except Exception:  # noqa: BLE001
        pass
    return get_me(conn, user_id)


def change_password(conn, user_id: str, old_password: str, new_password: str) -> dict:
    row = conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
    if row is None:
        raise AuthError(404, "USER_NOT_FOUND", "用户不存在")
    if not hmac.compare_digest(_hash_password(str(old_password or ""), row["password_salt"]), row["password_hash"]):
        raise AuthError(401, "INVALID_CREDENTIALS", "原密码不正确")
    pwd, salt = _password_ok(str(new_password or ""))
    conn.execute("UPDATE users SET password_hash=?, password_salt=? WHERE user_id=?",
                 (_hash_password(pwd, salt), salt, user_id))
    conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    token = _insert_session(conn, user_id)
    return get_me(conn, user_id) | {"token": token}


def profile_for_user(conn, user_id: str | None) -> dict:
    """给推荐/首页使用的身份档案；未登录或演示账号返回旧 profile 表映射。"""
    if user_id and user_id != DEMO_USER_ID:
        row = _profile_row_auth(conn, user_id)
        return _profile_view(row) if row else _profile_defaults("同学")
    # 兼容旧 profile 单行表
    conn.execute("INSERT OR IGNORE INTO profile(id) VALUES (1)")
    p = conn.execute("SELECT * FROM profile WHERE id=1").fetchone()
    role = p["role"] if p and p["role"] in ROLES else "student"
    d = _profile_defaults(p["display_name"] if p else "同学", role)
    if p is not None:
        d.update({
            "displayName": p["display_name"], "role": role,
            "major": p["major"] or "", "grade": p["grade"] or "",
            "checkins": p["checkins_n"], "streakDays": p["streak_days"],
            "lastCheckinDate": p["last_checkin_date"],
            "onboardingDone": bool((p["grade"] and p["major"]) if role == "student" else True),
        })
    return d


def apply_auth_error(err_cls, exc: AuthError):
    raise err_cls(exc.status, exc.code, exc.message)