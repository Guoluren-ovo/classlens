# -*- coding: utf-8 -*-
"""课镜 ClassLens API（契约 v1.0.0，唯一来源：docs/contract/openapi.yaml）。

路由/字段/状态码一律以契约为准：
  POST   /api/v1/uploads                     上传音频或课件（multipart）→ 201 Asset
  POST   /api/v1/jobs                        建任务 → 202 Job；running 冲突 → 409 Error+jobId
  GET    /api/v1/jobs/{jobId}                轮询状态，done 带 result
  GET    /api/v1/lessons/{lessonId}/result   刷新恢复（最新 done 的 result）
  POST   /api/v1/lessons/{lessonId}/marks    疑点锚 → {saved}
  PATCH  /api/v1/lessons/{lessonId}/corrections  纠错回写 + learnedWords
  DELETE /api/v1/lessons/{lessonId}/audio    一键删音频（幂等 204）
  GET    /api/v1/courses/{courseId}/stats    每百句纠错数曲线
  GET    /api/v1/media/{lessonId}/audio      Range 播放；ephemeral 任务结束后 410
运维端点（非契约产品功能）：GET /healthz 健康检查（冒烟脚本用）。
学习闭环（契约 v0.3.0-draft，设计文档 2026-12-21）：解释/资源/测验/计划/画像/
课程分区/课时列表端点在 server/learning.py，文件末尾 include_router 挂载。
视频→PPT（契约 v0.4.0-draft）：uploads kind=video；jobs type=video2lesson
（demuxing/framing/ocr 阶段）；GET /media/{lessonId}/frames/{frameId} 关键帧；
deck 端点（POST /lessons/{id}/deck、GET /decks/{id}[/pptx]、GET /lessons/{id}/decks）
在 server/deck.py，文件末尾 include_router 挂载。

启动：cd classlens && .venv/Scripts/python.exe -m uvicorn server.app:app --port 8000
"""
from __future__ import annotations

import re
import sys
import threading
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from . import config, pipeline, storage
from .slides import (AUDIO_EXTS, AUDIO_MIME, SLIDE_EXTS, SLIDE_MIME,
                     SlideParseError, audio_duration_ms, parse_slides)
from .video import (VIDEO_EXTS, VIDEO_MIME, FFmpegMissingError, VideoError,
                    probe_duration_ms)

app = FastAPI(title="课镜 ClassLens API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"])


@app.on_event("startup")
def _startup():
    config.ensure_dirs()
    storage.init_db()
    _prewarm_funasr()


def _prewarm_funasr() -> None:
    """ASR_PROVIDER=funasr 时启动即后台预热常驻 worker（冷启动 ~28s 一次性）。

    不预热则首节课付冷启动＋推理 ≈53s，顶穿 ≤40s 预算。FUNASR_PREWARM=0 关闭。
    预热失败只告警：首次 transcribe 仍会懒加载重试，不影响 mock/cloud。
    """
    if config.ASR_PROVIDER != "funasr":
        return
    if config.FUNASR_PREWARM.strip().lower() in ("0", "false", "no"):
        return
    from . import asr as asr_mod

    def _warm():
        try:
            asr_mod.get_asr("funasr").prewarm()
            print("funasr 常驻 worker 预热完成", file=sys.stderr, flush=True)
        except Exception as e:  # noqa: BLE001 —— 预热失败不阻塞启动
            print(f"WARN: funasr 预热失败（首次转写将懒加载重试）: {e}",
                  file=sys.stderr, flush=True)

    threading.Thread(target=_warm, daemon=True).start()


# ---------- 统一错误结构 Error{code,message,requestId} ----------

def err(status: int, code: str, message: str, **extra):
    raise HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


@app.exception_handler(HTTPException)
async def _http_exc(request: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {
        "code": "HTTP_ERROR", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code,
                        content={**detail, "requestId": storage.new_id("req")})


@app.exception_handler(RequestValidationError)
async def _validation_exc(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={
        "code": "INVALID_REQUEST",
        "message": "; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}"
                             for e in exc.errors()[:5]),
        "requestId": storage.new_id("req")})


@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={
        "code": "INTERNAL_ERROR", "message": str(exc)[:300],
        "requestId": storage.new_id("req")})


@app.get("/healthz")
def healthz():
    """运维健康检查（非契约产品接口）：冒烟脚本与集成检查用。"""
    return {"status": "ok", "asrProvider": config.ASR_PROVIDER,
            "aiProvider": config.AI_PROVIDER,
            "storage": "sqlite", "contract": "1.0.0"}


# ---------- uploads ----------

@app.post("/api/v1/uploads", status_code=201)
async def upload(lessonId: Optional[str] = Form(None),
                 kind: Optional[str] = Form(None),
                 file: Optional[UploadFile] = File(None)):
    if not lessonId or not kind or file is None:
        err(400, "INVALID_UPLOAD", "缺少必填字段 lessonId / kind / file")
    if kind not in ("audio", "slides", "video"):
        err(400, "INVALID_UPLOAD", "kind 仅支持 audio / slides / video")
    filename = Path(file.filename or "upload.bin").name
    ext = Path(filename).suffix.lower()
    if kind == "audio" and ext not in AUDIO_EXTS:
        err(400, "INVALID_UPLOAD", "仅支持 mp3 / wav / m4a 音频")
    if kind == "slides" and ext not in SLIDE_EXTS:
        err(400, "INVALID_UPLOAD", "课件仅支持 pdf / pptx / json / txt / jpg / png")
    if kind == "video" and ext not in VIDEO_EXTS:
        err(400, "INVALID_UPLOAD", "视频仅支持 mp4 / mov / mkv / webm / avi / m4v")

    config.ensure_dirs()
    asset_id = storage.new_id("ast")
    dest = config.UPLOAD_DIR / f"{asset_id}_{filename}"
    size = 0
    limit = (config.VIDEO_MAX_UPLOAD_BYTES if kind == "video"
             else config.MAX_UPLOAD_BYTES)
    try:
        with open(dest, "wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    out.close()
                    dest.unlink(missing_ok=True)
                    err(413, "FILE_TOO_LARGE",
                        f"文件超过 {limit // (1024 * 1024)}MB 上限")
                out.write(chunk)
    except HTTPException:
        raise
    except OSError as e:
        dest.unlink(missing_ok=True)
        err(400, "INVALID_UPLOAD", f"文件写入失败: {e}")
    if size == 0:
        dest.unlink(missing_ok=True)
        err(400, "INVALID_UPLOAD", "空文件")

    mime = (AUDIO_MIME if kind == "audio"
            else VIDEO_MIME if kind == "video" else SLIDE_MIME)[ext]
    duration_ms = page_count = None
    if kind == "audio":
        duration_ms = audio_duration_ms(dest)
    elif kind == "video":
        try:
            duration_ms = probe_duration_ms(dest)
        except FFmpegMissingError as e:
            dest.unlink(missing_ok=True)
            err(502, "FFMPEG_MISSING", str(e))
        except VideoError as e:
            dest.unlink(missing_ok=True)
            err(400, "INVALID_UPLOAD", f"视频无效: {e}")
    else:
        try:
            pages = parse_slides(dest)
        except SlideParseError as e:
            dest.unlink(missing_ok=True)
            err(400, "INVALID_SLIDES", str(e))
        page_count = len(pages)
        dest.with_suffix(".pages.json").write_text(
            storage.dumps(pages), encoding="utf-8")

    with storage.db() as conn:
        conn.execute("INSERT OR IGNORE INTO lessons(lesson_id, created_at) VALUES (?,?)",
                     (lessonId, storage.now_iso()))
        conn.execute(
            "INSERT INTO assets(asset_id, lesson_id, kind, filename, size, mime,"
            " duration_ms, page_count, path, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (asset_id, lessonId, kind, filename, size, mime, duration_ms,
             page_count, str(dest), storage.now_iso()))

    asset = {"assetId": asset_id, "lessonId": lessonId, "kind": kind,
             "filename": filename, "size": size, "mime": mime}
    if kind == "audio":
        asset["durationMs"] = duration_ms
        asset["audioUrl"] = f"/api/v1/media/{lessonId}/audio"
    elif kind == "video":
        asset["durationMs"] = duration_ms
    else:
        asset["pageCount"] = page_count
    return asset


# ---------- jobs ----------

class JobOptions(BaseModel):
    language: str = "zh"
    hotwords: list[str] = Field(default_factory=list)
    alignThreshold: float = 0.6
    audioRetention: str = "ephemeral"
    allowBacktrack: bool = True
    gapThreshold: float = 0.35
    # v0.4.0-draft 视频链
    ocr: bool = True
    videoRetention: str = "ephemeral"
    consentCloud: bool = False


class JobCreateRequest(BaseModel):
    lessonId: str
    courseId: Optional[str] = None
    audioAssetId: Optional[str] = None   # type=align 必填（条件校验）
    slidesAssetId: Optional[str] = None
    title: Optional[str] = None  # v0.3.0-draft：课时标题，落 lessons_meta 供卡片
    type: str = "align"          # v0.4.0-draft：align | video2lesson
    videoAssetId: Optional[str] = None  # type=video2lesson 必填
    options: JobOptions = Field(default_factory=JobOptions)


def _job_view(row: dict) -> dict:
    job = {"jobId": row["job_id"], "lessonId": row["lesson_id"],
           "status": row["status"], "progress": row["progress"],
           "stage": row["stage"], "createdAt": row["created_at"],
           "finishedAt": row["finished_at"],
           "type": row.get("type") or "align"}
    if row["status"] == "failed" and row["error_json"]:
        job["error"] = storage.loads(row["error_json"])
    if row["status"] == "done" and row["result_json"]:
        job["result"] = storage.loads(row["result_json"])
    return job


@app.post("/api/v1/jobs", status_code=202)
def create_job(body: JobCreateRequest):
    if body.type not in ("align", "video2lesson"):
        err(422, "INVALID_REQUEST", "type 仅支持 align / video2lesson")
    if body.options.audioRetention not in ("ephemeral", "keep"):
        err(422, "INVALID_REQUEST", "options.audioRetention 仅支持 ephemeral / keep")
    if body.options.videoRetention not in ("ephemeral", "keep"):
        err(422, "INVALID_REQUEST", "options.videoRetention 仅支持 ephemeral / keep")
    if body.type == "align" and not body.audioAssetId:
        err(422, "INVALID_JOB_REQUEST", "type=align 必须提供 audioAssetId")
    if body.type == "video2lesson" and not body.videoAssetId:
        err(422, "INVALID_JOB_REQUEST", "type=video2lesson 必须提供 videoAssetId")
    with storage.db() as conn:
        lesson = conn.execute("SELECT * FROM lessons WHERE lesson_id=?",
                              (body.lessonId,)).fetchone()
        if lesson is None:
            err(422, "INVALID_JOB_REQUEST", f"课时 {body.lessonId} 不存在，请先上传素材")
        running = conn.execute(
            "SELECT job_id FROM jobs WHERE lesson_id=? AND status IN "
            "('queued','transcribing','aligning','generating',"
            "'demuxing','framing','ocr') "
            "ORDER BY created_at DESC LIMIT 1", (body.lessonId,)).fetchone()
        if running:
            # v0.2.1：409 携带已有 running 任务的 jobId，前端改轮询它
            err(409, "JOB_ALREADY_RUNNING", "该课时已有进行中的任务，请轮询已有 jobId",
                jobId=running["job_id"])
        video_asset_id = None
        if body.type == "align":
            audio = conn.execute("SELECT * FROM assets WHERE asset_id=?",
                                 (body.audioAssetId,)).fetchone()
            if audio is None or audio["kind"] != "audio" or audio["lesson_id"] != body.lessonId:
                err(422, "INVALID_JOB_REQUEST", "audioAssetId 不存在、不是音频或不属于该课时")
            if audio["deleted_at"]:
                err(422, "AUDIO_DELETED", "音频已按即焚策略删除，请重新上传")
            if body.slidesAssetId:
                slides = conn.execute("SELECT * FROM assets WHERE asset_id=?",
                                      (body.slidesAssetId,)).fetchone()
                if slides is None or slides["kind"] != "slides" or slides["lesson_id"] != body.lessonId:
                    err(422, "INVALID_JOB_REQUEST", "slidesAssetId 不存在、不是课件或不属于该课时")
            audio_asset_id = body.audioAssetId
        else:
            if body.audioAssetId or body.slidesAssetId:
                err(422, "INVALID_JOB_REQUEST",
                    "video2lesson 不接受 audioAssetId / slidesAssetId（音轨由视频解复用）")
            va = conn.execute("SELECT * FROM assets WHERE asset_id=?",
                              (body.videoAssetId,)).fetchone()
            if va is None or va["kind"] != "video" or va["lesson_id"] != body.lessonId:
                err(422, "INVALID_JOB_REQUEST", "videoAssetId 不存在、不是视频或不属于该课时")
            if va["deleted_at"]:
                err(422, "VIDEO_DELETED", "视频已按即焚策略删除，请重新上传")
            audio_asset_id = ""  # demuxing 解出 wav 后回填
            video_asset_id = body.videoAssetId
        job_id = storage.new_id("job")
        conn.execute("UPDATE lessons SET course_id=?, retention=? WHERE lesson_id=?",
                     (body.courseId, body.options.audioRetention, body.lessonId))
        if body.title and body.title.strip():
            conn.execute("INSERT OR REPLACE INTO lessons_meta(lesson_id, title)"
                         " VALUES (?,?)", (body.lessonId, body.title.strip()))
        conn.execute(
            "INSERT INTO jobs(job_id, lesson_id, course_id, audio_asset_id,"
            " slides_asset_id, status, progress, stage, options_json, created_at,"
            " type, video_asset_id, consent_cloud)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (job_id, body.lessonId, body.courseId, audio_asset_id,
             body.slidesAssetId, "queued", 0, pipeline.JOB_STAGE_TEXT["queued"],
             storage.dumps(body.options.model_dump()), storage.now_iso(),
             body.type, video_asset_id, 1 if body.options.consentCloud else 0))
        row = storage.row_to_dict(conn.execute(
            "SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone())
    if body.type == "video2lesson":
        pipeline.start_video_job_thread(job_id)
    else:
        pipeline.start_job_thread(job_id)
    return _job_view(row)


@app.get("/api/v1/jobs/{jobId}")
def get_job(jobId: str):
    with storage.db() as conn:
        row = storage.row_to_dict(conn.execute(
            "SELECT * FROM jobs WHERE job_id=?", (jobId,)).fetchone())
    if row is None:
        err(404, "JOB_NOT_FOUND", f"任务 {jobId} 不存在")
    return _job_view(row)


# ---------- lessons ----------

def _latest_done(conn, lesson_id: str):
    return conn.execute(
        "SELECT * FROM jobs WHERE lesson_id=? AND status='done' "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1", (lesson_id,)).fetchone()


@app.get("/api/v1/lessons/{lessonId}/result")
def lesson_result(lessonId: str):
    with storage.db() as conn:
        row = _latest_done(conn, lessonId)
    if row is None:
        err(404, "RESULT_NOT_FOUND", f"课时 {lessonId} 暂无已完成结果")
    return storage.loads(row["result_json"])


@app.post("/api/v1/lessons/{lessonId}/marks")
async def post_marks(lessonId: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        err(400, "INVALID_REQUEST", "请求体必须是 JSON")
    marks = (body or {}).get("marks")
    if not isinstance(marks, list) or not marks:
        err(400, "INVALID_REQUEST", "marks 必须是非空数组 [{atMs, note?}]")
    for m in marks:
        if not isinstance(m, dict) or not isinstance(m.get("atMs"), int) or m["atMs"] < 0:
            err(400, "INVALID_REQUEST", "每个 mark 需要非负整数 atMs")
        if "note" in m and not isinstance(m["note"], str):
            err(400, "INVALID_REQUEST", "note 必须是字符串")
    with storage.db() as conn:
        if conn.execute("SELECT 1 FROM lessons WHERE lesson_id=?",
                        (lessonId,)).fetchone() is None:
            err(404, "LESSON_NOT_FOUND", f"课时 {lessonId} 不存在")
        n = conn.execute("SELECT COUNT(*) c FROM marks WHERE lesson_id=?",
                         (lessonId,)).fetchone()["c"]
        for i, m in enumerate(marks, n + 1):
            conn.execute(
                "INSERT INTO marks(mark_id, lesson_id, at_ms, note, created_at)"
                " VALUES (?,?,?,?,?)",
                (f"mk_{i:02d}", lessonId, m["atMs"], m.get("note"),
                 storage.now_iso()))
        # 任务已完成 → 立即映射 doubts 写回结果；未完成 → 任务完成时映射
        done = _latest_done(conn, lessonId)
        if done is not None:
            result = storage.loads(done["result_json"])
            all_marks = [storage.row_to_dict(r) for r in conn.execute(
                "SELECT * FROM marks WHERE lesson_id=? ORDER BY created_at",
                (lessonId,)).fetchall()]
            result["doubts"] = pipeline.map_doubts(result, all_marks)
            conn.execute("UPDATE jobs SET result_json=? WHERE job_id=?",
                         (storage.dumps(result), done["job_id"]))
    return {"saved": len(marks)}


def _learned_words(old: str, new: str) -> list[str]:
    """纠错沉淀词启发式：新文本按虚词/标点切段，取旧文本没有的 ≥2 字内容段。"""
    from .alignment import STOP_CHARS
    def fragments(text):
        parts = re.split(r"[\s，。！？；：、,.!?;:（）()\"'“”‘’]+", text)
        out = []
        for part in parts:
            buf = ""
            for ch in part:
                if ch in STOP_CHARS:
                    if len(buf) >= 2:
                        out.append(buf)
                    buf = ""
                else:
                    buf += ch
            if len(buf) >= 2:
                out.append(buf)
        return out
    words = [w for w in fragments(new) if w not in old]
    words += [w for w in re.findall(r"[a-zA-Z]{2,}", new) if w not in old]
    seen, out = set(), []
    for w in words:
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out[:10]


@app.patch("/api/v1/lessons/{lessonId}/corrections")
async def patch_corrections(lessonId: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        err(400, "INVALID_REQUEST", "请求体必须是 JSON")
    body = body or {}
    text_fixes = body.get("textFixes") or []
    anchor_fixes = body.get("anchorFixes") or []
    doubt_resolves = body.get("doubtResolves") or []
    for f in text_fixes:
        if not isinstance(f, dict) or not isinstance(f.get("sentenceId"), str) \
                or not isinstance(f.get("text"), str):
            err(400, "INVALID_REQUEST", "textFixes 元素需要 sentenceId + text")
    for f in anchor_fixes:
        if not isinstance(f, dict) or not isinstance(f.get("pageNo"), int) \
                or not isinstance(f.get("startMs"), int):
            err(400, "INVALID_REQUEST", "anchorFixes 元素需要 pageNo + startMs")
    if not isinstance(doubt_resolves, list) or \
            any(not isinstance(x, str) for x in doubt_resolves):
        err(400, "INVALID_REQUEST", "doubtResolves 必须是 markId 字符串数组")

    with storage.db() as conn:
        done = _latest_done(conn, lessonId)
        if done is None:
            err(404, "RESULT_NOT_FOUND", f"课时 {lessonId} 暂无已完成结果，无法纠错")
        result = storage.loads(done["result_json"])
        course_id = done["course_id"]
        applied = 0
        learned: list[str] = []
        by_id = {s["id"]: s for s in result["sentences"]}
        for f in text_fixes:
            s = by_id.get(f["sentenceId"])
            if s is None or f["text"] == s["text"]:
                continue
            learned += _learned_words(s["text"], f["text"])
            s["text"] = f["text"]
            s["corrected"] = True
            applied += 1
        by_page = {p["pageNo"]: p for p in result["pages"]}
        for f in anchor_fixes:
            p = by_page.get(f["pageNo"])
            if p is None or f["startMs"] < 0:
                continue
            p["startMs"] = f["startMs"]
            if p["endMs"] < p["startMs"]:
                p["endMs"] = p["startMs"]
            applied += 1
        for mk in doubt_resolves:
            for d in result.get("doubts", []):
                if d["markId"] == mk and not d.get("resolved"):
                    d["resolved"] = True
                    conn.execute(
                        "UPDATE marks SET resolved=1 WHERE mark_id=? AND lesson_id=?",
                        (mk, lessonId))
                    applied += 1
        learned = list(dict.fromkeys(learned))
        wordlist_updated = bool(course_id and learned)
        if wordlist_updated:
            for w in learned:
                conn.execute(
                    "INSERT OR IGNORE INTO wordlist(course_id, word, source_lesson,"
                    " learned_at) VALUES (?,?,?,?)",
                    (course_id, w, lessonId, storage.now_iso()))
        conn.execute("UPDATE jobs SET result_json=? WHERE job_id=?",
                     (storage.dumps(result), done["job_id"]))
        conn.execute(
            "INSERT INTO corrections(id, lesson_id, course_id, applied, payload_json,"
            " created_at) VALUES (?,?,?,?,?,?)",
            (storage.new_id("cor"), lessonId, course_id, applied,
             storage.dumps(body), storage.now_iso()))
    if learned and course_id:
        message = f"已学会 {len(learned)} 个词，同一课程下次课自动生效"
    elif learned:
        message = f"已学会 {len(learned)} 个词（未关联课程，仅本课时词表）"
    else:
        message = f"已应用 {applied} 处纠错"
    return {"applied": applied, "wordlistUpdated": wordlist_updated,
            "learnedWords": learned, "message": message}


@app.delete("/api/v1/lessons/{lessonId}/audio", status_code=204)
def delete_audio(lessonId: str):
    with storage.db() as conn:
        if conn.execute("SELECT 1 FROM lessons WHERE lesson_id=?",
                        (lessonId,)).fetchone() is None:
            err(404, "LESSON_NOT_FOUND", f"课时 {lessonId} 不存在")
        deleted_at = pipeline._delete_audio(conn, lessonId)
        if deleted_at:
            done = _latest_done(conn, lessonId)
            if done is not None:
                result = storage.loads(done["result_json"])
                result["audioPolicy"]["serverDeletedAt"] = deleted_at
                conn.execute("UPDATE jobs SET result_json=? WHERE job_id=?",
                             (storage.dumps(result), done["job_id"]))
    return Response(status_code=204)


# ---------- courses ----------

@app.get("/api/v1/courses/{courseId}/stats")
def course_stats(courseId: str):
    with storage.db() as conn:
        lessons = conn.execute(
            "SELECT lesson_id FROM lessons WHERE course_id=? ORDER BY created_at",
            (courseId,)).fetchall()
        if not lessons:
            err(404, "COURSE_NOT_FOUND", f"课程 {courseId} 不存在或无课时")
        sessions = []
        for ls in lessons:
            lid = ls["lesson_id"]
            done = _latest_done(conn, lid)
            if done is None:
                continue
            result = storage.loads(done["result_json"])
            n_sent = len(result["sentences"])
            n_cor = conn.execute(
                "SELECT COALESCE(SUM(applied),0) c FROM corrections WHERE lesson_id=?",
                (lid,)).fetchone()["c"]
            sessions.append({
                "lessonId": lid, "createdAt": done["created_at"],
                "sentenceCount": n_sent, "correctionCount": n_cor,
                "correctionsPer100": round(n_cor * 100 / n_sent, 2) if n_sent else 0.0,
            })
    sessions.sort(key=lambda s: s["createdAt"])
    return {"courseId": courseId, "sessions": sessions}


# ---------- media（Range 播放） ----------

@app.get("/api/v1/media/{lessonId}/audio")
def media_audio(lessonId: str, request: Request):
    with storage.db() as conn:
        asset = conn.execute(
            "SELECT * FROM assets WHERE lesson_id=? AND kind='audio' "
            "ORDER BY created_at DESC LIMIT 1", (lessonId,)).fetchone()
    if asset is None:
        err(404, "LESSON_NOT_FOUND", f"课时 {lessonId} 无音频素材")
    path = Path(asset["path"])
    if asset["deleted_at"] or not path.is_file():
        err(410, "AUDIO_GONE", "音频已按 ephemeral 策略删除，请用本地副本播放")
    total = path.stat().st_size
    range_header = request.headers.get("range")
    if range_header:
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
        if not m or (not m.group(1) and not m.group(2)):
            err(416, "RANGE_NOT_SATISFIABLE", "Range 格式应为 bytes=start-end")
        if m.group(1):
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else total - 1
        else:  # bytes=-N 后缀长度
            start = max(0, total - int(m.group(2)))
            end = total - 1
        end = min(end, total - 1)
        if start > end or start >= total:
            err(416, "RANGE_NOT_SATISFIABLE", "Range 超出文件范围")
        with open(path, "rb") as f:
            f.seek(start)
            data = f.read(end - start + 1)
        return Response(content=data, status_code=206, media_type=asset["mime"],
                        headers={"Content-Range": f"bytes {start}-{end}/{total}",
                                 "Accept-Ranges": "bytes",
                                 "Content-Length": str(len(data))})
    return Response(content=path.read_bytes(), status_code=200,
                    media_type=asset["mime"],
                    headers={"Accept-Ranges": "bytes",
                             "Content-Length": str(total)})


# ---------- media：视频关键帧（v0.4.0-draft；视频即焚后帧仍保留） ----------

@app.get("/api/v1/media/{lessonId}/frames/{frameId}")
def media_frame(lessonId: str, frameId: str):
    """关键帧 png。frameId=visualPages[].pageId（vp_NN）；只读 frames 目录。"""
    if not re.fullmatch(r"vp_\d{2,4}", frameId) \
            or ".." in lessonId or "/" in lessonId or "\\" in lessonId:
        err(404, "FRAME_NOT_FOUND", f"帧 {frameId} 不存在")
    with storage.db() as conn:
        done = _latest_done(conn, lessonId)
    if done is None:
        err(404, "FRAME_NOT_FOUND", f"课时 {lessonId} 暂无已完成结果")
    result = storage.loads(done["result_json"])
    vp = next((v for v in result.get("visualPages") or []
               if v.get("pageId") == frameId), None)
    if vp is None:
        err(404, "FRAME_NOT_FOUND", f"帧 {frameId} 不属于课时 {lessonId}")
    path = config.FRAME_DIR / lessonId / f"{frameId}.png"
    if not path.is_file():
        err(404, "FRAME_NOT_FOUND", f"帧文件 {frameId} 不存在（可能已被清理）")
    data = path.read_bytes()
    return Response(content=data, status_code=200, media_type="image/png",
                    headers={"Content-Length": str(len(data)),
                             "Cache-Control": "public, max-age=86400"})


# ---------- 学习闭环路由（契约 v0.3.0-draft；见 server/learning.py） ----------
# 末尾挂载：learning 只依赖 config/storage/ai，不与本模块循环导入。
from . import learning  # noqa: E402

app.include_router(learning.router)

# ---------- 视频→PPT deck 路由（契约 v0.4.0-draft；见 server/deck.py） ----------
from . import deck  # noqa: E402

app.include_router(deck.router)

# ---------- 资源库 v2 路由（契约 v0.4.0-draft；见 server/resources.py） ----------
from . import resources as resources_mod  # noqa: E402

app.include_router(resources_mod.router)

# ---------- 测评中心 v1 路由（契约 v0.6.0-draft；见 server/assessment.py） ----------
from . import assessment as assessment_mod  # noqa: E402

app.include_router(assessment_mod.router)

# ---------- 账号体系路由（契约 v0.7.0-draft；见 server/account.py） ----------
from . import account as account_mod  # noqa: E402

app.include_router(account_mod.router)

# ---------- AI 个性化推荐路由（契约 v0.7.0-draft；见 server/recommend.py） ----------
from . import recommend as recommend_mod  # noqa: E402

app.include_router(recommend_mod.router)

# ---------- 班级组织路由（契约 v0.7.0-draft；见 server/classes.py） ----------
from . import classes as classes_mod  # noqa: E402

app.include_router(classes_mod.router)

# ---------- 同源学习包 / 闪卡 / 今日复习 与 机械审计 路由 ----------
from . import pack as pack_mod  # noqa: E402
from . import audit as audit_mod  # noqa: E402

app.include_router(pack_mod.router)
app.include_router(audit_mod.router)

# ---------- 第四期：举一反三 / 题库导入 / 组卷 / 笔记本 路由 ----------
from . import vault as vault_mod  # noqa: E402

app.include_router(vault_mod.router)
