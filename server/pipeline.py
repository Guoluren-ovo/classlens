# -*- coding: utf-8 -*-
"""任务流水线：align=transcribing → aligning → generating → done/failed；
video2lesson（v0.4.0-draft）=demuxing → transcribing → framing → ocr →
aligning → generating → done/failed。

后台线程执行；每阶段写进度（前端 2s 轮询可见递增）。
ephemeral（默认）：done/failed 后删除服务端音频源文件，仅留文本/时间戳，
audioPolicy.serverDeletedAt 必有值（契约「云端即焚」）。

置信度尺度说明：对齐模块输出词面尺度相似度；组装契约结果时按
CONTRACT_GAP_DEFAULT/LEXICAL_GAP_DEFAULT 线性换算到契约尺度
（锚点：词面 0.22 ↔ 契约 0.35），使 alignThreshold 默认 0.6 语义正常。
句子 confidence 来自 ASR，不做换算。详见 docs/server-notes.md。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from . import alignment, config, storage
from . import frame_filter, video
from .asr import ASRError, get_asr
from .ai import OCRError, get_ocr

JOB_STAGE_TEXT = {
    "queued": "排队中",
    "demuxing": "正在解复用视频音轨",
    "transcribing": "正在转写音频",
    "framing": "正在提取稳定画面关键帧",
    "ocr": "正在识别画面文字",
    "aligning": "正在按课件页切分",
    "generating": "正在生成笔记",
    "done": "已完成",
    "failed": "处理失败",
}

RUNNING_STATUSES = ("queued", "transcribing", "aligning", "generating",
                    "demuxing", "framing", "ocr")

# 拓展段类型启发式（生成阶段）：板书推导 / 课堂事务拓展 / 无法判断
BOARD_CUES = ("黑板", "板书", "推一下", "推导", "辅助函数", "画一下")
DIGRESSION_CUES = ("作业", "截止", "别忘了", "通知", "考试安排", "周五", "下次课")

_CONF_SCALE = alignment.CONTRACT_GAP_DEFAULT / alignment.LEXICAL_GAP_DEFAULT


def _calibrate(conf: float) -> float:
    """词面尺度 → 契约尺度（锚点 0.22↔0.35），截断到 [0,1]。"""
    return round(min(1.0, max(0.0, conf * _CONF_SCALE)), 3)


def _set_stage(conn, job_id: str, status: str, progress: int):
    conn.execute("UPDATE jobs SET status=?, progress=?, stage=? WHERE job_id=?",
                 (status, progress, JOB_STAGE_TEXT[status], job_id))


def _pause():
    if config.STAGE_DELAY > 0:
        time.sleep(config.STAGE_DELAY)


def map_doubts(result: dict, marks: list[dict]) -> list[dict]:
    """把疑点锚映射到最近句子/页：优先落在句内，否则取端点距离最近句。"""
    sentences = result.get("sentences", [])
    doubts = []
    for m in marks:
        at = m["at_ms"]
        best, best_dist = None, None
        for s in sentences:
            if s["startMs"] <= at <= s["endMs"]:
                best, best_dist = s, 0
                break
            dist = min(abs(at - s["startMs"]), abs(at - s["endMs"]))
            if best_dist is None or dist < best_dist:
                best, best_dist = s, dist
        doubts.append({
            "markId": m["mark_id"],
            "atMs": at,
            **({"note": m["note"]} if m.get("note") else {}),
            "sentenceId": best["id"] if best else None,
            "pageNo": best.get("pageNo") if best else None,
            "resolved": bool(m.get("resolved", 0)),
        })
    return doubts


def _extension_kind(texts: list[str]) -> tuple[str, str]:
    joined = "".join(texts)
    if any(c in joined for c in BOARD_CUES):
        return "board", "板书推导，课件无对应页"
    if any(c in joined for c in DIGRESSION_CUES):
        return "digression", "课堂事务/拓展提醒，与课件页无关"
    return "other", "无对应课件页的讲解段"


def _text_points(text: str, title: str = "", limit: int = 3) -> list[dict]:
    """无语音句的画面页兜底：取画面 OCR（或课件页）文本行作要点。

    静音录屏没有转写句（sentences=[]），笔记不能空着：直接摘取 OCR 文本行，
    citations 留空（不伪造句子 id，前端按「画面文字」标示来源）。
    """
    lines = [" ".join(x.split()) for x in (text or "").splitlines()]
    lines = [x for x in lines if x]
    t = " ".join((title or "").split())
    if len(lines) > 1 and t and lines[0] == t:
        lines = lines[1:]  # 首行已是页标题，不重复当要点
    out, seen = [], set()
    for line in lines:
        if line in seen:
            continue
        seen.add(line)
        out.append({"text": line if len(line) <= 80 else line[:79] + "…",
                    "citations": []})
        if len(out) >= limit:
            break
    return out


def assemble_result(job: dict, audio_asset: dict, slides_pages: list[dict] | None,
                    raw_sentences: list[dict], align_out: dict, marks: list[dict],
                    retention: str, deleted_at: str | None) -> dict:
    """对齐输出（spike 同构）→ 契约 LessonResult。"""
    lesson_id = job["lesson_id"]
    sentence_pages = align_out["sentencePages"]
    sentence_states = align_out["sentenceStates"]
    sentences = []
    for i, s in enumerate(raw_sentences, 1):
        sid = f"s_{i}"
        sentences.append({
            "id": sid, "text": s["text"],
            "startMs": int(s["start_ms"]), "endMs": int(s["end_ms"]),
            "confidence": round(float(s.get("conf", 0.9)), 3),
            "corrected": False,
            "pageNo": sentence_pages.get(sid),
            "alignState": sentence_states.get(sid, "forward"),
        })
    by_id = {s["id"]: s for s in sentences}

    # 课件页文本用于要点挑选（按词面相似度排序，抽取式要点，全部带 citations）
    pages_meta = sorted(slides_pages or [], key=lambda p: p["pageNo"])
    S = None
    if pages_meta and sentences:
        S = alignment.similarity_matrix([p.get("text", "") for p in pages_meta],
                                        [s["text"] for s in sentences])
    page_no_to_idx = {p["pageNo"]: i for i, p in enumerate(pages_meta)}

    pages = []
    for pg in align_out["pages"]:
        pidx = page_no_to_idx.get(pg["pageNo"])
        sids = pg["sentenceIds"]
        quotes = [{
            "sentenceId": sid, "text": by_id[sid]["text"],
            "startMs": by_id[sid]["startMs"], "endMs": by_id[sid]["endMs"],
            "confidence": by_id[sid]["confidence"],
        } for sid in sids]
        # 要点：相似度最高的至多 3 句（抽取式，可回溯）
        if S is not None and pidx is not None:
            ranked = sorted(sids, key=lambda sid: -float(S[pidx, int(sid.split("_")[1]) - 1]))
        else:
            ranked = list(sids)
        points = [{"text": by_id[sid]["text"], "citations": [sid]}
                  for sid in ranked[:3]]
        if not points and pidx is not None:
            # 静音/无语音句页（如无声录屏）：用画面 OCR 文本行兜底笔记要点
            points = _text_points(pages_meta[pidx].get("text") or "",
                                  pg.get("title") or "")
        pages.append({
            "pageNo": pg["pageNo"], "title": pg.get("title") or "",
            "startMs": pg["startMs"], "endMs": pg["endMs"],
            "confidence": _calibrate(pg["confidence"]),
            "revisited": bool(pg.get("revisited", False)),
            "points": points, "quotes": quotes,
        })

    extensions = []
    for ext in align_out["extensions"]:
        kind, note = _extension_kind([by_id[sid]["text"] for sid in ext["sentenceIds"]])
        extensions.append({
            "id": ext["id"], "startMs": ext["startMs"], "endMs": ext["endMs"],
            "kind": kind, "sentenceIds": ext["sentenceIds"], "note": note,
        })

    # 可信度报告：六项计数与实际 sentences/pages 严格一致
    align_threshold = float(storage.loads(job["options_json"], {}).get(
        "alignThreshold", config.LOW_CONFIDENCE))
    boundaries = align_out["boundaries"]
    trust = {
        "sentenceCount": len(sentences),
        "highConfidenceSentences": sum(1 for s in sentences
                                       if s["confidence"] >= config.LOW_CONFIDENCE),
        "lowConfidenceSentences": sum(1 for s in sentences
                                      if s["confidence"] < config.LOW_CONFIDENCE),
        "boundaryCount": len(boundaries),
        "lowConfidenceBoundaries": sum(1 for b in boundaries
                                       if _calibrate(b["confidence"]) < align_threshold),
        "extensionSentenceCount": sum(len(e["sentenceIds"]) for e in extensions),
        "generatedAt": storage.now_iso(),
    }
    if not sentences:
        # 静音/无有效语音：合法空结果（集成期语义修订），计数全 0 并标注原因
        trust["note"] = "no_valid_speech"

    return {
        "lessonId": lesson_id,
        "courseId": job.get("course_id"),
        "durationMs": int(audio_asset.get("duration_ms") or 0),
        **({"slidesPageCount": len(pages_meta)} if slides_pages is not None else {}),
        "pages": pages,
        "sentences": sentences,
        "doubts": map_doubts({"sentences": sentences}, marks),
        "extensions": extensions,
        "trustReport": trust,
        "audioPolicy": {"retention": retention, "serverDeletedAt": deleted_at},
    }


def _timestamp_align(visual_pages: list[dict], pages_meta: list[dict],
                     raw: list[dict]) -> dict:
    """视频链按时间戳对齐：句子 startMs 落入哪个稳定段就归哪页。

    OCR 演示文本与转写可能零词面重叠，不能走词面 DP（align_lesson）；
    时间戳对齐是视频链的确定语义（契约：sentences 与 visualPages 时间戳对齐）。
    每个 visualPage 必出一页（无句页用段边界）；未覆盖句归 extensions。
    输出与 alignment.build_result 同构，供 assemble_result 复用。
    """
    sentence_pages, sentence_states = {}, {}
    page_sents = {i: [] for i in range(1, len(visual_pages) + 1)}
    boundaries, gap_runs, cur = [], [], []
    last = None
    for i, s in enumerate(raw, 1):
        sid = f"s_{i}"
        start = int(s["start_ms"])
        pno = next((k for k, vp in enumerate(visual_pages, 1)
                    if vp["t0Ms"] <= start < vp["t1Ms"]), None)
        if pno is None:
            sentence_pages[sid] = None
            sentence_states[sid] = "gap"
            cur.append(sid)
            continue
        if cur:
            gap_runs.append(cur)
            cur = []
        page_sents[pno].append((sid, s))
        sentence_pages[sid] = pno
        if last is not None and pno != last:
            back = pno < last
            sentence_states[sid] = "backtrack" if back else "forward"
            boundaries.append({"pageNo": pno, "startMs": start,
                               "confidence": 0.9,
                               "kind": "backtrack" if back else "advance"})
        else:
            sentence_states[sid] = "forward"
        last = pno
    if cur:
        gap_runs.append(cur)
    by_sid = {f"s_{i}": s for i, s in enumerate(raw, 1)}
    pages_out = []
    for k, vp in enumerate(visual_pages, 1):
        ss = page_sents[k]
        if ss:
            start = min(int(s["start_ms"]) for _, s in ss)
            end = max(int(s["end_ms"]) for _, s in ss)
        else:
            start, end = vp["t0Ms"], vp["t1Ms"]
        pages_out.append({
            "pageNo": k, "title": pages_meta[k - 1]["title"],
            "startMs": start, "endMs": end, "confidence": 0.9,
            "revisited": any(b["pageNo"] == k and b["kind"] == "backtrack"
                             for b in boundaries),
            "sentenceIds": [sid for sid, _ in ss],
        })
    extensions = []
    for k, run in enumerate(gap_runs, 1):
        extensions.append({
            "id": f"ext_{k}",
            "startMs": int(by_sid[run[0]]["start_ms"]),
            "endMs": int(by_sid[run[-1]]["end_ms"]),
            "kind": "other",  # 生成阶段启发式再标 board/digression
            "sentenceIds": run,
        })
    return {"sentencePages": sentence_pages, "sentenceStates": sentence_states,
            "boundaries": boundaries, "pages": pages_out,
            "extensions": extensions}


def _delete_audio(conn, lesson_id: str) -> str | None:
    """删除该课时服务端音频文件（幂等），返回删除时刻。"""
    rows = conn.execute(
        "SELECT asset_id, path FROM assets WHERE lesson_id=? AND kind='audio' "
        "AND deleted_at IS NULL ORDER BY created_at DESC", (lesson_id,)).fetchall()
    deleted_at = None
    for r in rows:
        p = Path(r["path"])
        if p.is_file():
            p.unlink()
        deleted_at = storage.now_iso()
        conn.execute("UPDATE assets SET deleted_at=? WHERE asset_id=?",
                     (deleted_at, r["asset_id"]))
    if deleted_at:
        conn.execute("UPDATE lessons SET audio_deleted_at=? WHERE lesson_id=?",
                     (deleted_at, lesson_id))
    return deleted_at


def _delete_video(conn, lesson_id: str) -> str | None:
    """删除该课时服务端原视频文件（幂等），返回删除时刻。

    关键帧（frames 目录）与转写文本保留——videoRetention=ephemeral 只焚原视频。
    """
    rows = conn.execute(
        "SELECT asset_id, path FROM assets WHERE lesson_id=? AND kind='video' "
        "AND deleted_at IS NULL ORDER BY created_at DESC", (lesson_id,)).fetchall()
    deleted_at = None
    for r in rows:
        p = Path(r["path"])
        if p.is_file():
            p.unlink()
        deleted_at = storage.now_iso()
        conn.execute("UPDATE assets SET deleted_at=? WHERE asset_id=?",
                     (deleted_at, r["asset_id"]))
    return deleted_at


def run_job(job_id: str):
    """后台线程入口。任何异常 → failed + 明确 error；ephemeral 同样即焚。"""
    try:
        with storage.db() as conn:
            job = storage.row_to_dict(conn.execute(
                "SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone())
            if job is None:
                return
            lesson_id = job["lesson_id"]
            options = storage.loads(job["options_json"], {})
            audio = storage.row_to_dict(conn.execute(
                "SELECT * FROM assets WHERE asset_id=?",
                (job["audio_asset_id"],)).fetchone())
            slides_asset = None
            if job["slides_asset_id"]:
                slides_asset = storage.row_to_dict(conn.execute(
                    "SELECT * FROM assets WHERE asset_id=?",
                    (job["slides_asset_id"],)).fetchone())
            lesson = storage.row_to_dict(conn.execute(
                "SELECT * FROM lessons WHERE lesson_id=?", (lesson_id,)).fetchone())
            retention = (lesson or {}).get("retention", "ephemeral")
            marks = [storage.row_to_dict(r) for r in conn.execute(
                "SELECT * FROM marks WHERE lesson_id=? ORDER BY created_at",
                (lesson_id,)).fetchall()]
            course_words = [r["word"] for r in conn.execute(
                "SELECT word FROM wordlist WHERE course_id=?",
                (job["course_id"],)).fetchall()] if job["course_id"] else []

        if audio is None or not Path(audio["path"]).is_file():
            raise ASRError("音频源文件不存在（可能已被删除），请重新上传后建任务")

        # 1) 转写
        with storage.db() as conn:
            _set_stage(conn, job_id, "transcribing", 10)
        _pause()
        hotwords = list(dict.fromkeys((options.get("hotwords") or []) + course_words))
        asr = get_asr()
        raw = asr.transcribe(audio["path"], hotwords=hotwords,
                             duration_ms=audio.get("duration_ms"),
                             language=options.get("language", "zh"))
        raw.sort(key=lambda s: s["start_ms"])

        # 2) 对齐
        with storage.db() as conn:
            _set_stage(conn, job_id, "aligning", 45)
        _pause()
        slides_pages = None
        if slides_asset is not None:
            pages_path = Path(slides_asset["path"]).with_suffix(".pages.json")
            if pages_path.is_file():
                slides_pages = storage.loads(pages_path.read_text(encoding="utf-8"), [])
            else:
                from .slides import parse_slides
                slides_pages = parse_slides(Path(slides_asset["path"]))
        params = alignment.params_from_job_options(options)
        params.hotwords = tuple(hotwords)  # 课程词表沉淀的热词一并生效
        align_out = alignment.align_lesson(lesson_id, slides_pages or [],
                                           [{"id": f"s_{i}", "text": s["text"],
                                             "startMs": s["start_ms"],
                                             "endMs": s["end_ms"]}
                                            for i, s in enumerate(raw, 1)],
                                           params)

        # 3) 生成笔记 + 组装契约结果
        with storage.db() as conn:
            _set_stage(conn, job_id, "generating", 75)
        _pause()
        # 重新读取疑点锚：处理期间提交的 marks 也要进入 doubts
        with storage.db() as conn:
            marks = [storage.row_to_dict(r) for r in conn.execute(
                "SELECT * FROM marks WHERE lesson_id=? ORDER BY created_at",
                (lesson_id,)).fetchall()]
        deleted_at = lesson.get("audio_deleted_at") if lesson else None
        if retention == "ephemeral":
            with storage.db() as conn:
                deleted_at = _delete_audio(conn, lesson_id) or deleted_at
        result = assemble_result(job, audio, slides_pages, raw, align_out,
                                 marks, retention, deleted_at)

        # 4) 完成
        with storage.db() as conn:
            conn.execute(
                "UPDATE jobs SET status='done', progress=100, stage=?, "
                "result_json=?, finished_at=? WHERE job_id=?",
                (JOB_STAGE_TEXT["done"], storage.dumps(result),
                 storage.now_iso(), job_id))
        # 5) AI 自动产出（速览 → 3 题随堂自测 → 学习计划）；best-effort，失败不影响 done
        try:
            from . import learning as _learning
            _learning.auto_produce(lesson_id)
        except Exception:  # noqa: BLE001
            pass
    except Exception as e:  # noqa: BLE001 —— 任务级兜底，错误必须落库可见
        code = "ASR_FAILED" if isinstance(e, ASRError) else "PIPELINE_FAILED"
        try:
            with storage.db() as conn:
                conn.execute(
                    "UPDATE jobs SET status='failed', stage=?, error_json=?, "
                    "finished_at=? WHERE job_id=?",
                    (JOB_STAGE_TEXT["failed"],
                     storage.dumps({"code": code, "message": str(e)[:500]}),
                     storage.now_iso(), job_id))
                job = storage.row_to_dict(conn.execute(
                    "SELECT lesson_id, options_json FROM jobs WHERE job_id=?",
                    (job_id,)).fetchone())
                if job:
                    lesson = storage.row_to_dict(conn.execute(
                        "SELECT retention FROM lessons WHERE lesson_id=?",
                        (job["lesson_id"],)).fetchone())
                    if (lesson or {}).get("retention", "ephemeral") == "ephemeral":
                        _delete_audio(conn, job["lesson_id"])
        except Exception:  # noqa: BLE001
            pass


def start_job_thread(job_id: str):
    t = threading.Thread(target=run_job, args=(job_id,), daemon=True)
    t.start()
    return t


def run_video_job(job_id: str):
    """video2lesson 后台线程入口（契约 v0.4.0-draft）。

    demuxing（ffmpeg 解出 16kHz 单声道 wav，注册为 audio 资产）→ transcribing
    （复用现有 ASR 链）→ framing（场景切点/中段帧/dhash 去重/分类）→ ocr
    （consentCloud=false 时云自动降级 mock＋badge mock-ocr，同意留痕
    jobs.consent_cloud）→ aligning（pages 由 visualPages 派生使现有 UI 可用）
    → generating → done。任何异常 → failed＋明确 error；ephemeral 同样即焚：
    audioRetention 管解出 wav，videoRetention 管原视频（关键帧/转写保留）。
    """
    try:
        with storage.db() as conn:
            job = storage.row_to_dict(conn.execute(
                "SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone())
            if job is None:
                return
            lesson_id = job["lesson_id"]
            options = storage.loads(job["options_json"], {})
            video_asset = storage.row_to_dict(conn.execute(
                "SELECT * FROM assets WHERE asset_id=?",
                (job["video_asset_id"],)).fetchone())
            lesson = storage.row_to_dict(conn.execute(
                "SELECT * FROM lessons WHERE lesson_id=?", (lesson_id,)).fetchone())
            marks = [storage.row_to_dict(r) for r in conn.execute(
                "SELECT * FROM marks WHERE lesson_id=? ORDER BY created_at",
                (lesson_id,)).fetchall()]
            course_words = [r["word"] for r in conn.execute(
                "SELECT word FROM wordlist WHERE course_id=?",
                (job["course_id"],)).fetchall()] if job["course_id"] else []

        if video_asset is None or not Path(video_asset["path"]).is_file():
            raise video.VideoError("原视频文件不存在（可能已被删除），请重新上传后建任务")
        video_retention = options.get("videoRetention", "ephemeral")
        audio_retention = (lesson or {}).get("retention", "ephemeral")
        consent = bool(options.get("consentCloud", False))
        ocr_enabled = bool(options.get("ocr", True))
        duration_ms = int(video_asset.get("duration_ms") or 0)

        # 1) 解复用音轨 → wav（注册 audio 资产，回填 jobs.audio_asset_id）
        with storage.db() as conn:
            _set_stage(conn, job_id, "demuxing", 5)
        _pause()
        from .slides import audio_duration_ms
        wav_path = config.UPLOAD_DIR / f"{job_id}_audio.wav"
        video.demux_audio(video_asset["path"], wav_path)
        wav_ms = audio_duration_ms(wav_path)
        if not duration_ms:
            duration_ms = video.probe_duration_ms(video_asset["path"])
        wav_asset_id = storage.new_id("ast")
        with storage.db() as conn:
            conn.execute(
                "INSERT INTO assets(asset_id, lesson_id, kind, filename, size,"
                " mime, duration_ms, page_count, path, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (wav_asset_id, lesson_id, "audio", wav_path.name,
                 wav_path.stat().st_size, "audio/wav", wav_ms, None,
                 str(wav_path), storage.now_iso()))
            conn.execute("UPDATE jobs SET audio_asset_id=? WHERE job_id=?",
                         (wav_asset_id, job_id))
        job["audio_asset_id"] = wav_asset_id
        wav_asset = {"asset_id": wav_asset_id, "duration_ms": wav_ms}

        # 2) 转写（复用现有 ASR 链于解出 wav）
        with storage.db() as conn:
            _set_stage(conn, job_id, "transcribing", 15)
        _pause()
        hotwords = list(dict.fromkeys((options.get("hotwords") or []) + course_words))
        raw = get_asr().transcribe(str(wav_path), hotwords=hotwords,
                                   duration_ms=wav_ms,
                                   language=options.get("language", "zh"))
        raw.sort(key=lambda s: s["start_ms"])

        # 3) 关键帧（talking 丢弃；board 出二值化副本）
        with storage.db() as conn:
            _set_stage(conn, job_id, "framing", 35)
        _pause()
        frames = video.process_video_frames(video_asset["path"], lesson_id,
                                            duration_ms or wav_ms)

        # 4) OCR（consentCloud=false → 云自动降级 mock，诚实挂 badge）
        with storage.db() as conn:
            _set_stage(conn, job_id, "ocr", 50)
        _pause()
        ocr_provider = config.OCR_PROVIDER
        if ocr_provider == "dashscope-vl" and not consent:
            ocr_provider = "mock"
        ocr = get_ocr(ocr_provider)
        visual_pages = []

        def _ocr_one(item):
            i, f = item
            if not ocr_enabled:
                return {"text": "", "confidence": 0.0, "teachingRelevant": True}
            out = ocr.ocr(f["ocrPath"] or f["framePath"], f["kind"], i)
            return out

        # 帧间 OCR 相互独立且顺序只由帧序决定：并发 4 路（真模型单帧 ~20s，15+ 帧串行会超 5 分钟；
        # mock 为纯函数同样安全）。pool.map 保持输入顺序 → 与串行版结果逐项一致。
        if ocr_enabled and len(frames) > 1:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=4) as pool:
                ocr_done = list(pool.map(_ocr_one, list(enumerate(frames, 1))))
        else:
            ocr_done = [_ocr_one((i, f)) for i, f in enumerate(frames, 1)]

        # 画面质检＋主内容裁切：剔除无关截图（任务切换器/聊天/娱乐等）、同画面去重、
        # 按 mainBBox 裁切、重算时间区间（详见 frame_filter.py）
        filt = frame_filter.filter_frames(
            [{"frame": f, "ocr": ocr_done[i]} for i, f in enumerate(frames)],
            provider=ocr_provider, duration_ms=duration_ms or wav_ms,
            ocr_enabled=ocr_enabled)
        frame_filter_info = {
            "provider": ocr_provider if ocr_enabled else "off",
            "total": filt["total"], "kept": filt["keptCount"],
            "droppedCount": len(filt["dropped"]), "dropped": filt["dropped"],
            "cropped": filt["cropped"], "fallback": filt["fallback"],
        }
        for k in filt["kept"]:
            f = k["frame"]
            ocr_out = k.get("ocr") or {}
            text = str(ocr_out.get("text") or "")
            conf = float(ocr_out.get("confidence") or 0.0)
            badges = ["raster-not-editable"]
            if ocr_provider == "mock":
                badges.append("mock-ocr")
            if conf < config.LOW_CONFIDENCE:
                badges.append("low-confidence")
            vp = {
                "pageId": f["pageId"], "t0Ms": f["t0Ms"], "t1Ms": f["t1Ms"],
                "kind": f["kind"],
                "frameUrl": f"/api/v1/media/{lesson_id}/frames/{f['pageId']}",
                "ocrText": text, "ocrConfidence": round(conf, 3),
                "badges": badges,
            }
            if k.get("relevance") is not None:
                vp["relevance"] = k["relevance"]
            if k.get("category"):
                vp["category"] = k["category"]
            if k.get("cropped"):
                vp["cropped"] = True
            visual_pages.append(vp)

        # 5) 对齐：pages 由 visualPages 派生（pageNo=i+1、title=OCR 首行），
        #    句子按时间戳归入稳定段（不走词面 DP）
        with storage.db() as conn:
            _set_stage(conn, job_id, "aligning", 65)
        _pause()
        pages_meta = []
        for i, vp in enumerate(visual_pages, 1):
            lines = vp["ocrText"].splitlines()
            pages_meta.append({"pageNo": i,
                               "title": lines[0] if lines else f"画面 {i}",
                               "text": vp["ocrText"]})
        align_out = _timestamp_align(visual_pages, pages_meta, raw)

        # 6) 生成＋组装（复用 assemble_result，补 video 诚实字段）
        with storage.db() as conn:
            _set_stage(conn, job_id, "generating", 80)
        _pause()
        with storage.db() as conn:
            marks = [storage.row_to_dict(r) for r in conn.execute(
                "SELECT * FROM marks WHERE lesson_id=? ORDER BY created_at",
                (lesson_id,)).fetchall()]
        deleted_at = lesson.get("audio_deleted_at") if lesson else None
        if audio_retention == "ephemeral":
            with storage.db() as conn:
                deleted_at = _delete_audio(conn, lesson_id) or deleted_at
        video_deleted_at = None
        if video_retention == "ephemeral":
            with storage.db() as conn:
                video_deleted_at = _delete_video(conn, lesson_id)
        result = assemble_result(job, wav_asset, pages_meta or None, raw,
                                 align_out, marks, audio_retention, deleted_at)
        result["sourceKind"] = "video"
        result["visualPages"] = visual_pages
        result["ocrProvider"] = ocr_provider
        result["frameFilter"] = frame_filter_info
        result["videoPolicy"] = {"retention": video_retention,
                                 "serverDeletedAt": video_deleted_at}

        with storage.db() as conn:
            conn.execute(
                "UPDATE jobs SET status='done', progress=100, stage=?, "
                "result_json=?, finished_at=? WHERE job_id=?",
                (JOB_STAGE_TEXT["done"], storage.dumps(result),
                 storage.now_iso(), job_id))
        # AI 自动产出（速览 → 随堂自测 → 学习计划）：best-effort，失败不影响 done
        try:
            from . import learning as _learning
            _learning.auto_produce(lesson_id)
        except Exception:  # noqa: BLE001
            pass
    except Exception as e:  # noqa: BLE001 —— 任务级兜底，错误必须落库可见
        if isinstance(e, video.FFmpegMissingError):
            code = "FFMPEG_MISSING"
        elif isinstance(e, OCRError):
            code = "OCR_FAILED"
        elif isinstance(e, video.VideoError):
            code = "VIDEO_FAILED"
        elif isinstance(e, ASRError):
            code = "ASR_FAILED"
        else:
            code = "PIPELINE_FAILED"
        try:
            with storage.db() as conn:
                conn.execute(
                    "UPDATE jobs SET status='failed', stage=?, error_json=?, "
                    "finished_at=? WHERE job_id=?",
                    (JOB_STAGE_TEXT["failed"],
                     storage.dumps({"code": code, "message": str(e)[:500]}),
                     storage.now_iso(), job_id))
                job = storage.row_to_dict(conn.execute(
                    "SELECT lesson_id, options_json FROM jobs WHERE job_id=?",
                    (job_id,)).fetchone())
                if job:
                    opts = storage.loads(job["options_json"], {})
                    lesson = storage.row_to_dict(conn.execute(
                        "SELECT retention FROM lessons WHERE lesson_id=?",
                        (job["lesson_id"],)).fetchone())
                    if (lesson or {}).get("retention", "ephemeral") == "ephemeral":
                        _delete_audio(conn, job["lesson_id"])
                    if opts.get("videoRetention", "ephemeral") == "ephemeral":
                        _delete_video(conn, job["lesson_id"])
        except Exception:  # noqa: BLE001
            pass


def start_video_job_thread(job_id: str):
    t = threading.Thread(target=run_video_job, args=(job_id,), daemon=True)
    t.start()
    return t
