# -*- coding: utf-8 -*-
"""账号与身份档案端点（契约 v0.7.0-draft）。

POST /api/v1/auth/register   注册（用户名+密码+可选身份字段）→ 201 {token, user, profile}
POST /api/v1/auth/login      登录 → {token, user, profile}
POST /api/v1/auth/logout     退出当前会话 → 204
GET  /api/v1/auth/me         当前登录用户与身份档案 → {user, profile}
PUT  /api/v1/auth/profile    更新身份档案（学生年级/专业；老师学科/授课年级等）→ {user, profile}
POST /api/v1/auth/password   修改密码并刷新会话 → {token, user, profile}
GET  /api/v1/auth/options    身份选项（年级/学科/角色等）供前端下拉使用
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from . import auth_lib as lib

router = APIRouter(prefix="/api/v1")


def err(status: int, code: str, message: str, **extra):
    raise HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


def _handle(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except lib.AuthError as e:
        err(e.status, e.code, e.message)


class RegisterRequest(BaseModel):
    username: str
    password: str
    displayName: Optional[str] = None
    role: Optional[str] = None
    school: Optional[str] = None
    major: Optional[str] = None
    grade: Optional[str] = None
    subject: Optional[str] = None
    teachGrade: Optional[str] = None
    teachingFocus: Optional[str] = None
    learningGoal: Optional[str] = None
    bio: Optional[str] = None
    avatarColor: Optional[str] = None


class LoginRequest(BaseModel):
    username: str
    password: str


class ProfilePatch(BaseModel):
    displayName: Optional[str] = None
    role: Optional[str] = None
    school: Optional[str] = None
    major: Optional[str] = None
    grade: Optional[str] = None
    subject: Optional[str] = None
    teachGrade: Optional[str] = None
    teachingFocus: Optional[str] = None
    learningGoal: Optional[str] = None
    bio: Optional[str] = None
    avatarColor: Optional[str] = None


class PasswordChange(BaseModel):
    oldPassword: str
    newPassword: str


@router.get("/auth/options")
def auth_options():
    return {
        "roles": [{"key": k, "label": lib.ROLE_LABELS[k]} for k in lib.ROLES],
        "grades": list(lib.GRADES),
        "subjects": list(lib.SUBJECTS),
        "majors": ["软件工程", "数学", "大学英语", "通识"],
        "avatarColors": list(lib.AVATAR_COLORS),
    }


@router.post("/auth/register", status_code=201)
def register(body: RegisterRequest):
    from . import storage
    with storage.db() as conn:
        return _handle(lib.register, conn, body.model_dump())


@router.post("/auth/login")
def login(body: LoginRequest):
    from . import storage
    with storage.db() as conn:
        return _handle(lib.login, conn, body.username, body.password)


@router.post("/auth/logout", status_code=204)
def logout(request: Request):
    from . import storage
    with storage.db() as conn:
        lib.logout(conn, lib.extract_token(request))
    return Response(status_code=204)


@router.get("/auth/me")
def me(request: Request):
    from . import storage
    with storage.db() as conn:
        user = _handle(lib.require_user, conn, request)
        return lib.get_me(conn, user["user_id"])


@router.put("/auth/profile")
def update_profile(body: ProfilePatch, request: Request):
    from . import storage
    with storage.db() as conn:
        user = _handle(lib.require_user, conn, request)
        return _handle(lib.update_profile, conn, user["user_id"], body.model_dump(exclude_unset=True))


@router.post("/auth/password")
def change_password(body: PasswordChange, request: Request):
    from . import storage
    with storage.db() as conn:
        user = _handle(lib.require_user, conn, request)
        return _handle(lib.change_password, conn, user["user_id"], body.oldPassword, body.newPassword)