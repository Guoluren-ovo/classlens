# -*- coding: utf-8 -*-
"""测评中心 v1 端点（契约 v0.6.0-draft，设计见 docs/reports/2026-12-22-assessment-design.md）。

GET    /api/v1/assessment/overview                    测评中心概览（题库/错题/历史统计/筛选 facets）
POST   /api/v1/assessment/practice                    组卷（已校验题库 or 错题本重做；答案不随题下发）
POST   /api/v1/quizzes/{quizId}/answers               复用随堂测验判分；判分后自动维护错题本
GET    /api/v1/assessment/wrong-questions             错题本列表（status/stars/q/category/limit 筛选）
POST   /api/v1/assessment/wrong-questions             手动录入错题 或 从题库选题加入（201）
GET    /api/v1/assessment/wrong-questions/{id}        错题详情（含关联资源）
PATCH  /api/v1/assessment/wrong-questions/{id}        修改星级(0~5) / 掌握状态
DELETE /api/v1/assessment/wrong-questions/{id}        删除错题（204）
GET    /api/v1/assessment/wrong-questions/{id}/resources  错题 ↔ 公共资源库联动推荐
GET    /api/v1/assessment/questions/{id}/resources    题库题 ↔ 公共资源库联动推荐
POST   /api/v1/assessment/search                      AI 搜题（题库标准答案优先；多候选/未命中诚实拒答）
POST   /api/v1/assessment/ocr                         截图搜题 OCR（仅 dashscope-vl 可用，mock 诚实返回不可用）
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field

from . import ai as ai_mod
from . import assessment_lib as lib
from . import auth_lib
from . import config
from . import storage

router = APIRouter(prefix="/api/v1")


def err(status: int, code: str, message: str, **extra):
    raise HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


def _handle(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except lib.AssessmentError as e:
        err(e.status, e.code, e.message, **e.details)


@router.get("/assessment/overview")
def assessment_overview(request: Request):
    with storage.db() as conn:
        return lib.overview(conn, user_id=auth_lib.user_id_for_request(conn, request))


class PracticeRequest(BaseModel):
    mode: str = "bank"
    count: int = 5
    domain: Optional[str] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    difficulty: Optional[str] = None
    qtype: Optional[str] = None
    questionIds: Optional[list[str]] = None
    wrongIds: Optional[list[str]] = None
    seed: Optional[int] = None


@router.post("/assessment/practice")
def assessment_practice(body: PracticeRequest, request: Request):
    with storage.db() as conn:
        return _handle(lib.create_practice, conn, body.model_dump(),
                       user_id=auth_lib.user_id_for_request(conn, request))


class WrongCreateRequest(BaseModel):
    questionId: Optional[str] = None
    stem: Optional[str] = None
    type: Optional[str] = None
    options: Optional[list[str]] = None
    answerIndex: Optional[int] = None
    answerText: Optional[str] = None
    myChoice: Optional[int] = None
    myAnswerText: Optional[str] = None
    analysis: Optional[str] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    difficulty: Optional[str] = None
    tags: Optional[Any] = None
    stars: Optional[int] = None


@router.get("/assessment/wrong-questions")
def list_wrong_questions(
    request: Request,
    status: str = "all",
    stars: Optional[int] = Query(default=None),
    q: Optional[str] = None,
    category: Optional[str] = None,
    subcategory: Optional[str] = None,
    limit: int = Query(default=100, ge=1, le=200),
):
    with storage.db() as conn:
        return _handle(lib.list_wrong, conn, status=status, stars=stars, q=q or "",
                       category=category or "", subcategory=subcategory or "", limit=limit,
                       user_id=auth_lib.user_id_for_request(conn, request))


@router.post("/assessment/wrong-questions", status_code=201)
def create_wrong_question(body: WrongCreateRequest, request: Request):
    with storage.db() as conn:
        return _handle(lib.create_wrong, conn, body.model_dump(),
                       user_id=auth_lib.user_id_for_request(conn, request))


@router.get("/assessment/wrong-questions/{wrongId}/resources")
def wrong_question_resources(wrongId: str, request: Request,
                             limit: int = Query(default=3, ge=1, le=8)):
    with storage.db() as conn:
        return _handle(lib.wrong_resources, conn, wrongId, limit,
                       user_id=auth_lib.user_id_for_request(conn, request))


@router.get("/assessment/wrong-questions/{wrongId}")
def get_wrong_question(wrongId: str, request: Request):
    with storage.db() as conn:
        uid = auth_lib.user_id_for_request(conn, request)
        row = _handle(lib.get_wrong_row, conn, wrongId, uid)
        data = lib._wrong_view(row)
        data["relatedResources"] = _handle(lib.wrong_resources, conn, wrongId, 3, user_id=uid)["items"]
        return data


class WrongPatchRequest(BaseModel):
    stars: Optional[int] = None
    status: Optional[str] = None


@router.patch("/assessment/wrong-questions/{wrongId}")
def patch_wrong_question(wrongId: str, body: WrongPatchRequest, request: Request):
    with storage.db() as conn:
        return _handle(lib.update_wrong, conn, wrongId, body.model_dump(),
                       user_id=auth_lib.user_id_for_request(conn, request))


@router.delete("/assessment/wrong-questions/{wrongId}", status_code=204)
def delete_wrong_question(wrongId: str, request: Request):
    with storage.db() as conn:
        _handle(lib.delete_wrong, conn, wrongId, user_id=auth_lib.user_id_for_request(conn, request))
    return Response(status_code=204)


@router.get("/assessment/questions/{questionId}/resources")
def question_bank_resources(questionId: str, limit: int = Query(default=3, ge=1, le=8)):
    with storage.db() as conn:
        return _handle(lib.question_resources, conn, questionId, limit)


class SearchRequest(BaseModel):
    query: str = ""
    questionId: Optional[str] = None


@router.post("/assessment/search")
def assessment_search(body: SearchRequest):
    with storage.db() as conn:
        return _handle(lib.search_question, conn, body.query, body.questionId)


@router.post("/assessment/ocr")
async def assessment_ocr(file: Optional[UploadFile] = File(default=None)):
    if file is None or not file.filename:
        err(422, "ASSESSMENT_EMPTY_FILE", "请选择要识别的题目截图")
    ext = ("." + file.filename.rsplit(".", 1)[-1].lower()) if "." in file.filename else ""
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        err(422, "ASSESSMENT_BAD_IMAGE", "截图仅支持 png / jpg / jpeg / webp")
    data = await file.read()
    if not data:
        err(422, "ASSESSMENT_EMPTY_FILE", "图片为空")
    if len(data) > 10 * 1024 * 1024:
        err(413, "FILE_TOO_LARGE", "图片不能超过 10MB")
    provider_name = (config.OCR_PROVIDER or "mock").lower()
    if provider_name not in ("dashscope-vl", "dashscope"):
        return {
            "available": False, "provider": provider_name, "text": "", "confidence": 0.0,
            "message": "当前为离线/演示 OCR（OCR_PROVIDER=mock），不会伪造图片文字识别结果；"
                       "请手动输入题干，或在后端 .env 配置 dashscope-vl 与百炼 Key 后重试。",
        }
    config.ensure_dirs()
    tmp = config.RESOURCE_DIR / f"ocr_{storage.new_id('img')}{ext}"
    tmp.write_bytes(data)
    try:
        ocr = ai_mod.get_ocr()
        out = ocr.ocr(str(tmp), "question", 1)
        text = str(out.get("text") or "").strip()
        try:
            confidence = float(out.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0
        if not text:
            return {
                "available": True, "provider": ocr.name, "text": "", "confidence": confidence,
                "message": "未从图片中识别到文字，请换一张更清晰/裁剪更紧凑的题目截图，或手动输入题干。",
            }
        return {
            "available": True, "provider": ocr.name, "text": text, "confidence": confidence,
            "message": "已识别图片文字，请核对后点击「AI 搜题」。",
        }
    except (ai_mod.OCRError, ai_mod.AIConfigError) as e:
        err(502, "OCR_FAILED", str(e))
    except Exception as e:  # noqa: BLE001
        err(502, "OCR_FAILED", f"图片识别失败：{str(e)[:160]}")
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass