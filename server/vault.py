# -*- coding: utf-8 -*-
"""第四期路由：举一反三双轨、题库受控导入、组卷与 A/B 平行卷、学伴对话与我的笔记本。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from . import auth_lib, storage, vault_lib as lib

router = APIRouter(prefix="/api/v1", tags=["study-vault"])


def _uid(conn, request: Request) -> str:
    return auth_lib.user_id_for_request(conn, request)


def _handle(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except lib.VaultError as e:
        raise HTTPException(status_code=e.status, detail={"code": e.code, "message": e.message})


# ---------- 举一反三 ----------

class VariantGenRequest(BaseModel):
    wrongId: Optional[str] = None
    questionId: Optional[str] = None
    count: int = Field(default=3, ge=1, le=6)
    mode: str = "auto"
    difficulty: Optional[str] = None


class VariantPracticeRequest(BaseModel):
    bankQuestionIds: list[str] = Field(default_factory=list)
    variantIds: list[str] = Field(default_factory=list)


class VariantConfirmRequest(BaseModel):
    approved: bool
    answerIndex: Optional[int] = None
    answerText: Optional[str] = None
    analysis: Optional[str] = None


@router.post("/variants/generate")
def api_generate_variants(body: VariantGenRequest, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.generate_variants, conn, body.model_dump(), uid)


@router.post("/variants/practice")
def api_start_variant_practice(body: VariantPracticeRequest, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.start_variant_practice, conn, body.model_dump(), uid)


@router.post("/variants/{variantId}/confirm")
def api_confirm_variant(variantId: str, body: VariantConfirmRequest, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.confirm_variant, conn, variantId, uid, approved=body.approved,
                       answer_index=body.answerIndex, answer_text=body.answerText,
                       analysis=body.analysis)


@router.get("/variants")
def api_list_variants(request: Request, limit: int = 50):
    with storage.db() as conn:
        uid = _uid(conn, request)
        rows = conn.execute(
            "SELECT * FROM variant_questions WHERE user_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (uid, max(1, min(200, limit)))).fetchall()
        items = [lib._variant_view(r) for r in rows]
        return {"total": len(items), "items": items}


# ---------- 受控题库导入 ----------

class BankImportRequest(BaseModel):
    sourceName: Optional[str] = None
    items: Optional[list[dict]] = None
    rawText: Optional[str] = None
    confirmAnswers: bool = False
    category: Optional[str] = None
    subcategory: Optional[str] = None
    difficulty: Optional[str] = None
    domain: Optional[str] = None
    tags: Optional[list[str]] = None


class BankConfirmRequest(BaseModel):
    verified: bool = True
    answerIndex: Optional[int] = None
    answerIndices: Optional[list[int]] = None
    answerText: Optional[str] = None
    analysis: Optional[str] = None
    options: Optional[list[str]] = None


@router.post("/assessment/bank/import", status_code=201)
def api_import_questions(body: BankImportRequest, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.import_questions, conn, body.model_dump(), uid)


@router.post("/assessment/bank/{questionId}/confirm")
def api_confirm_bank_question(questionId: str, body: BankConfirmRequest, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.confirm_bank_question, conn, questionId, body.model_dump(exclude_unset=True), uid)


# ---------- 均衡组卷 / A-B 平行卷 ----------

class PaperAssembleRequest(BaseModel):
    title: Optional[str] = None
    questionCount: int = Field(default=10, ge=2, le=40)
    totalScore: float = Field(default=100.0, ge=10, le=300)
    parallel: bool = True
    originFilter: str = "bank"
    category: Optional[str] = None
    subcategories: Optional[list[str]] = None
    difficultyMix: Optional[dict] = None
    typeScores: Optional[dict] = None
    seed: Optional[int] = None


class PaperPublishRequest(BaseModel):
    classId: str
    title: Optional[str] = None
    description: Optional[str] = None
    dueAt: Optional[str] = None


@router.post("/papers/assemble")
def api_assemble_papers(body: PaperAssembleRequest, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        payload = body.model_dump()
        if payload.get("title") is None:
            payload.pop("title")
        return _handle(lib.assemble_papers, conn, payload, uid)


@router.get("/papers")
def api_list_papers(request: Request, limit: int = 30):
    with storage.db() as conn:
        uid = _uid(conn, request)
        rows = conn.execute(
            "SELECT * FROM exam_papers WHERE user_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (uid, max(1, min(100, limit)))).fetchall()
        items = [lib._paper_view(conn, r, with_answers=False) for r in rows]
        # 列表里不返回每题题干，减小体积，只返回统计分布
        for it in items:
            it.pop("items", None)
        return {"total": len(items), "items": items}


@router.get("/papers/{paperId}")
def api_get_paper(paperId: str, request: Request, withAnswers: bool = False):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.get_paper, conn, paperId, uid, withAnswers)


@router.get("/papers/{paperId}/print")
def api_print_paper(paperId: str, request: Request, answers: int = 0):
    with storage.db() as conn:
        uid = _uid(conn, request)
        p = _handle(lib.get_paper, conn, paperId, uid, answers == 1)
    has_ans = any("answerText" in it or "answerIndex" in it for it in p.get("items", []))
    html_text = lib.paper_print_html(p, show_answers=answers == 1 and has_ans)
    return HTMLResponse(content=html_text)


@router.post("/papers/{paperId}/start")
def api_start_paper(paperId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.start_paper_quiz, conn, paperId, uid)


@router.post("/papers/{paperId}/publish")
def api_publish_paper(paperId: str, body: PaperPublishRequest, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.publish_paper_to_class, conn, paperId, body.model_dump(), uid)


# ---------- 学伴对话持久化与沉淀 ----------

class ChatSaveNoteRequest(BaseModel):
    title: Optional[str] = None
    turns: int = Field(default=6, ge=2, le=30)
    category: Optional[str] = None


@router.get("/lessons/{lessonId}/chat/history")
def api_chat_history(lessonId: str, request: Request, limit: int = 50):
    with storage.db() as conn:
        uid = _uid(conn, request)
        items = lib.load_chat_history(conn, lessonId, uid, limit=limit)
        return {"lessonId": lessonId, "count": len(items), "items": items}


@router.delete("/lessons/{lessonId}/chat/history", status_code=204)
def api_clear_chat_history(lessonId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        conn.execute("DELETE FROM chat_messages WHERE lesson_id=? AND user_id=?", (lessonId, uid))
    return Response(status_code=204)


@router.post("/lessons/{lessonId}/chat/save-note", status_code=201)
def api_chat_save_note(lessonId: str, body: ChatSaveNoteRequest, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        payload = {k: v for k, v in body.model_dump().items() if v is not None}
        return _handle(lib.build_chat_digest_note, conn, lessonId, uid, payload)


# ---------- 我的笔记本（笔记资产化） ----------

class NoteCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    contentMd: str = Field(min_length=1, max_length=50000)
    noteKind: str = "note"
    lessonId: Optional[str] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    tags: Optional[list[str]] = None


class NoteUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=160)
    contentMd: Optional[str] = Field(default=None, max_length=50000)
    category: Optional[str] = None
    subcategory: Optional[str] = None
    tags: Optional[list[str]] = None


class NotePublishRequest(BaseModel):
    publishPublic: bool = True
    category: Optional[str] = None


class WrongNoteRequest(BaseModel):
    aiTip: bool = False


@router.get("/notes")
def api_list_notes(request: Request, noteKind: str = "", q: str = "", lessonId: str = ""):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.list_notes, conn, uid, noteKind, q, lessonId)


@router.post("/notes", status_code=201)
def api_create_note(body: NoteCreateRequest, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        payload = {k: v for k, v in body.model_dump().items() if v is not None}
        return _handle(lib.create_note, conn, payload, uid)


@router.get("/notes/{noteId}")
def api_get_note(noteId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        r = _handle(lib._get_owned_note, conn, noteId, uid)
        return lib._note_view(r)


@router.patch("/notes/{noteId}")
def api_update_note(noteId: str, body: NoteUpdateRequest, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        payload = body.model_dump(exclude_unset=True)
        return _handle(lib.update_note, conn, noteId, payload, uid)


@router.delete("/notes/{noteId}", status_code=204)
def api_delete_note(noteId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        _handle(lib.delete_note, conn, noteId, uid)
    return Response(status_code=204)


@router.post("/notes/from-wrong/{wrongId}")
def api_note_from_wrong(wrongId: str, request: Request, body: Optional[WrongNoteRequest] = None):
    with storage.db() as conn:
        uid = _uid(conn, request)
        ai_tip = bool(body.aiTip) if body is not None else False
        return _handle(lib.build_wrong_review_note, conn, wrongId, uid, ai_tip=ai_tip)


@router.post("/notes/{noteId}/publish")
def api_publish_note(noteId: str, request: Request, body: Optional[NotePublishRequest] = None):
    with storage.db() as conn:
        uid = _uid(conn, request)
        pub = True if body is None else bool(body.publishPublic)
        cat = body.category if body is not None else None
        return _handle(lib.publish_note, conn, noteId, uid, publish_public=pub, category=cat)


@router.post("/notes/{noteId}/unpublish")
def api_unpublish_note(noteId: str, request: Request):
    with storage.db() as conn:
        uid = _uid(conn, request)
        return _handle(lib.unpublish_note, conn, noteId, uid)
