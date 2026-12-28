# -*- coding: utf-8 -*-
"""班级组织端点（契约 v0.7.0-draft；实现见 server/class_lib.py）。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from . import auth_lib, class_lib as lib, storage

router = APIRouter(prefix="/api/v1")


def err(status: int, code: str, message: str, **extra):
    raise HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


def _handle(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except lib.ClassError as e:
        err(e.status, e.code, e.message)
    except auth_lib.AuthError as e:
        err(e.status, e.code, e.message)


def _uid(conn, request: Request) -> str:
    user = _handle(auth_lib.require_user, conn, request)
    return user["user_id"]


class ClassCreate(BaseModel):
    name: str
    subject: Optional[str] = None
    grade: Optional[str] = None
    term: Optional[str] = None
    description: Optional[str] = None


class ClassPatch(BaseModel):
    name: Optional[str] = None
    subject: Optional[str] = None
    grade: Optional[str] = None
    term: Optional[str] = None
    description: Optional[str] = None


class ClassJoin(BaseModel):
    inviteCode: str


class ClassResourceCreate(BaseModel):
    title: Optional[str] = None
    url: Optional[str] = None
    kind: Optional[str] = None
    note: Optional[str] = None
    resourceId: Optional[str] = None


class AnnouncementCreate(BaseModel):
    content: str


class TaskCreate(BaseModel):
    title: str
    description: Optional[str] = None
    resourceId: Optional[str] = None
    dueAt: Optional[str] = None
    paperId: Optional[str] = None


class TaskComplete(BaseModel):
    done: Optional[bool] = True


@router.post("/classes", status_code=201)
def create_class(body: ClassCreate, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.create_class, conn, uid, body.model_dump())


@router.get("/classes")
def list_classes(request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.list_classes, conn, uid)


@router.post("/classes/join")
def join_class(body: ClassJoin, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.join_class, conn, uid, body.inviteCode)


@router.get("/classes/{classId}")
def get_class(classId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.get_class, conn, uid, classId)


@router.patch("/classes/{classId}")
def update_class(classId: str, body: ClassPatch, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.update_class, conn, uid, classId, body.model_dump(exclude_unset=True))


@router.delete("/classes/{classId}", status_code=204)
def delete_class(classId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        _handle(lib.delete_class, conn, uid, classId)
    return Response(status_code=204)


@router.post("/classes/{classId}/leave", status_code=204)
def leave_class(classId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        _handle(lib.leave_class, conn, uid, classId)
    return Response(status_code=204)


@router.get("/classes/{classId}/members")
def list_members(classId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.list_members, conn, uid, classId)


@router.delete("/classes/{classId}/members/{userId}", status_code=204)
def remove_member(classId: str, userId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        _handle(lib.remove_member, conn, uid, classId, userId)
    return Response(status_code=204)


@router.get("/classes/{classId}/resources")
def list_class_resources(classId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.list_class_resources, conn, uid, classId)


@router.post("/classes/{classId}/resources", status_code=201)
def add_class_resource(classId: str, body: ClassResourceCreate, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.add_class_resource, conn, uid, classId, body.model_dump())


@router.delete("/classes/{classId}/resources/{resId}", status_code=204)
def delete_class_resource(classId: str, resId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        _handle(lib.delete_class_resource, conn, uid, classId, resId)
    return Response(status_code=204)


@router.get("/classes/{classId}/announcements")
def list_announcements(classId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.list_announcements, conn, uid, classId)


@router.post("/classes/{classId}/announcements", status_code=201)
def add_announcement(classId: str, body: AnnouncementCreate, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.add_announcement, conn, uid, classId, body.content)


@router.delete("/classes/{classId}/announcements/{annId}", status_code=204)
def delete_announcement(classId: str, annId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        _handle(lib.delete_announcement, conn, uid, classId, annId)
    return Response(status_code=204)


@router.get("/classes/{classId}/tasks")
def list_tasks(classId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.list_tasks, conn, uid, classId)


@router.post("/classes/{classId}/tasks", status_code=201)
def add_task(classId: str, body: TaskCreate, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.add_task, conn, uid, classId, body.model_dump())


@router.post("/classes/{classId}/tasks/{taskId}/complete")
def complete_task(classId: str, taskId: str, request: Request, body: Optional[TaskComplete] = None):
    with storage.db() as conn:
        uid = _uid(conn, request)
        done = True if body is None or body.done is None else bool(body.done)
        return _handle(lib.complete_task, conn, uid, classId, taskId, done)


@router.get("/classes/{classId}/tasks/{taskId}/submissions")
def task_submissions(classId: str, taskId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.task_submissions, conn, uid, classId, taskId)


@router.delete("/classes/{classId}/tasks/{taskId}", status_code=204)
def delete_task(classId: str, taskId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        _handle(lib.delete_task, conn, uid, classId, taskId)
    return Response(status_code=204)


@router.get("/classes/{classId}/overview")
def class_overview(classId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.overview, conn, uid, classId)