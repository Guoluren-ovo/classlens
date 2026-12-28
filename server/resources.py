# -*- coding: utf-8 -*-
"""资源库 v2 端点（契约 v0.4.0-draft 扩展；设计见 docs/reports/2026-12-22-resource-v2-design.md）。

GET    /api/v1/resources              公共/我的资料列表（keywords/major/grade 旧参数兼容 + scope/分区/类型/难度筛选）
GET    /api/v1/resources/facets       AI 知识分区树计数 + 统计
POST   /api/v1/resources/upload       上传文件（multipart）或链接（url 表单字段）→ 私有资料（AI 自动归类）
POST   /api/v1/resources              链接资料创建（JSON）
GET    /api/v1/resources/{id}         资源详情
PATCH  /api/v1/resources/{id}         编辑我的资料（手动改分类 → classifiedBy=manual）
POST   /api/v1/resources/{id}/publish 发布到公共资源库（status=public）
POST   /api/v1/resources/{id}/withdraw 撤回公共发布（status=private）
DELETE /api/v1/resources/{id}         删除我的资料（种子资源 403）
GET    /api/v1/resources/{id}/file    预览/下载本机上传文件
"""
from __future__ import annotations

import mimetypes
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import auth_lib
from . import resource_lib as lib
from . import storage

router = APIRouter(prefix="/api/v1")


def err(status: int, code: str, message: str, **extra):
    raise HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


def _handle(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except lib.ResourceError as e:
        err(e.status, e.code, e.message)


# 注意：静态路径必须在 /{resourceId} 之前注册
@router.get("/resources/facets")
def resource_facets(request: Request, scope: str = "public"):
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
    data = _handle(lib.list_resources, scope=scope, limit=1, user_id=uid)
    return {"scope": scope, "facets": data["facets"], "stats": data["stats"],
            "poolSize": data["poolSize"], "total": data["total"]}


@router.get("/resources")
def list_resources(
    request: Request,
    keywords: Optional[str] = None,
    major: Optional[str] = None,
    grade: Optional[str] = None,
    scope: str = "public",
    domain: Optional[str] = None,
    category: Optional[str] = None,
    subcategory: Optional[str] = None,
    kind: Optional[str] = None,
    difficulty: Optional[str] = None,
    audienceRole: Optional[str] = None,
    subject: Optional[str] = None,
    course: Optional[str] = None,
    teachStage: Optional[str] = None,
    limit: int = Query(default=8, ge=1, le=100),
):
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
    return _handle(
        lib.list_resources, scope=scope, keywords=keywords, major=major, grade=grade,
        domain=domain, category=category, subcategory=subcategory, kind=kind,
        difficulty=difficulty, audienceRole=audienceRole, subject=subject,
        course=course, teachStage=teachStage, limit=limit, user_id=uid)


@router.post("/resources/upload", status_code=201)
async def upload_resource(
    request: Request,
    file: Optional[UploadFile] = File(default=None),
    url: Optional[str] = Form(default=None),
    title: Optional[str] = Form(default=None),
    note: Optional[str] = Form(default=None),
    kind: Optional[str] = Form(default=None),
):
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
    has_file = file is not None and bool(file.filename)
    has_url = bool((url or "").strip())
    if has_file and has_url:
        err(422, "RESOURCE_AMBIGUOUS", "文件与链接请二选一，不要同时提交")
    if has_file:
        data = await file.read()
        return _handle(lib.create_from_file, file.filename, data, file.content_type or "",
                       title, note, user_id=uid)
    if has_url:
        return _handle(lib.create_from_link, url, title, note, kind, user_id=uid)
    err(422, "RESOURCE_EMPTY", "请选择要上传的文件，或填写资料链接")


class ResourceLinkCreate(BaseModel):
    url: str
    title: Optional[str] = None
    note: Optional[str] = None
    kind: Optional[str] = None


@router.post("/resources", status_code=201)
def create_link_resource(body: ResourceLinkCreate, request: Request):
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
    return _handle(lib.create_from_link, body.url, body.title, body.note, body.kind, user_id=uid)


class ResourceUpdate(BaseModel):
    title: Optional[str] = None
    url: Optional[str] = None
    note: Optional[str] = None
    kind: Optional[str] = None
    tags: Optional[list[str]] = None
    domain: Optional[str] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    difficulty: Optional[str] = None
    audience: Optional[str] = None
    summary: Optional[str] = None
    aiReason: Optional[str] = None


@router.get("/resources/{resourceId}")
def get_resource(resourceId: str, request: Request):
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
    item = lib.get_resource_any(resourceId, uid)
    if item is None:
        err(404, "RESOURCE_NOT_FOUND", f"资料 {resourceId} 不存在")
    return item


@router.patch("/resources/{resourceId}")
def update_resource(resourceId: str, body: ResourceUpdate, request: Request):
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
    patch = body.model_dump(exclude_unset=True)
    return _handle(lib.update_resource, resourceId, patch, user_id=uid)


@router.post("/resources/{resourceId}/publish")
def publish_resource(resourceId: str, request: Request):
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
    return _handle(lib.publish_resource, resourceId, user_id=uid)


@router.post("/resources/{resourceId}/withdraw")
def withdraw_resource(resourceId: str, request: Request):
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
    return _handle(lib.withdraw_resource, resourceId, user_id=uid)


@router.delete("/resources/{resourceId}", status_code=204)
def delete_resource(resourceId: str, request: Request):
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
    _handle(lib.delete_resource, resourceId, user_id=uid)
    return Response(status_code=204)


@router.get("/resources/{resourceId}/file")
def resource_file(resourceId: str, request: Request):
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
    found = lib.get_user_file(resourceId, uid)
    if found is None:
        err(404, "RESOURCE_FILE_NOT_FOUND", "该资料没有可预览的本机文件")
    path, filename, mime = found
    media = mime or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return FileResponse(str(path), media_type=media, filename=filename)