# -*- coding: utf-8 -*-
"""AI 个性化推荐端点（契约 v0.7.0-draft）。

GET /api/v1/recommendations/resources?scene=home&limit=8  按身份档案 + 学习行为推荐公共资源
GET /api/v1/recommendations/explain?resourceId=...         单条公共资源与当前用户的匹配解释
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from . import auth_lib, recommend_lib as lib, storage

router = APIRouter(prefix="/api/v1")


def err(status: int, code: str, message: str, **extra):
    raise HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


@router.get("/recommendations/resources")
def recommendations_resources(request: Request, scene: str = "home",
                              limit: int = Query(default=8, ge=1, le=12)):
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
        try:
            return lib.recommend_resources(conn, uid, scene=scene, limit=limit)
        except lib.RecommendError as e:
            err(e.status, e.code, e.message)


@router.get("/recommendations/explain")
def recommendations_explain(request: Request, resourceId: str = Query(...)):
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
        try:
            return lib.explain(conn, uid, resourceId)
        except lib.RecommendError as e:
            err(e.status, e.code, e.message)