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
    calibrated = (align_out.get("confidenceScale") == "contract")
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
        page_conf = round(float(pg["confidence"]), 3) if calibrated else _calibrate(pg["confidence"])
        pages.append({
            "pageNo": pg["pageNo"], "title": pg.get("title") or "",
            "startMs": pg["startMs"], "endMs": pg["endMs"],
            "confidence": page_conf,
            "revisited": bool(pg.get("revisited", False)),
            "points": points, "quotes": quotes,
        })

    extensions = []
    ext_notes = align_out.get("extensionNotes") or {}
    for ext in align_out["extensions"]:
        kind, note = _extension_kind([by_id[sid]["text"] for sid in ext["sentenceIds"]])
        if ext.get("segmentType") == "non_teaching":
            note = ext_notes.get(ext["id"]) or "非课件时段（无关画面已剔除），语音保留在拓展段、未并入前页"
        elif ext.get("note"):
            note = ext["note"]
        item_ext = {
            "id": ext["id"], "startMs": ext["startMs"], "endMs": ext["endMs"],
            "kind": kind, "sentenceIds": ext["sentenceIds"], "note": note,
        }
        if ext.get("segmentType"):
            item_ext["segmentType"] = ext["segmentType"]
        extensions.append(item_ext)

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
        "lowConfidenceBoundaries": sum(
            1 for b in boundaries
            if (round(float(b["confidence"]), 3) if calibrated else _calibrate(b["confidence"])) < align_threshold),
        "extensionSentenceCount": sum(len(e["sentenceIds"]) for e in extensions),
        "generatedAt": storage.now_iso(),
    }
    if not sentences:
        # 静音/无有效语音：合法空结果（集成期语义修订），计数全 0 并标注原因
        trust["note"] = "no_valid_speech"
    align_meta = align_out.get("stats")
    if align_meta:
        trust["alignMeanConfidence"] = align_meta.get("meanAlignConfidence")
        trust["alignGapSentences"] = align_meta.get("gapSentenceCount", 0)
        trust["alignNonTeachingGaps"] = len(align_out.get("nonTeachingGaps") or [])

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


def _pool_map(fn, items: list, workers: int = 4) -> list:
    if not items:
        return []
    if len(items) == 1 or workers <= 1:
        return [fn(x) for x in items]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as pool:
        return list(pool.map(fn, items))


def _run_video_ocr(lesson_id: str, frames: list[dict], ocr_provider_cfg: str,
                   consent: bool, ocr_enabled: bool, duration_ms: int) -> tuple:
    """两级 OCR 与多路降级统一入口。

    返回 (visual_pages, ocr_provider_label, frame_filter_info)。
    - 显式 mock：保持 MockOCR 确定性口径（契约测试/离线演示用）。
    - dashscope-vl 且 consent=True：本地 RapidOCR 粗筛非课程界面并合并文字高度重复帧，
      仅对规范代表页调用云 VL；单帧云 VL 失败自动降级本地 OCR，绝不因单帧失败拖垮整任务。
    - consent=False 或 OCR_PROVIDER=local-rapidocr：本地离线 RapidOCR 真实识别（不伪造高数假词，
      不打 mock-ocr 徽章；组件不可用时诚实给空文本并标 ocr-unavailable）。
    - 测试通过 monkeypatch pipeline.get_ocr 注入自定义 OCR 桩时，直接使用该桩。
    """
    from . import ai as ai_mod, ocr_local

    total_dur = duration_ms or 0
    primary = get_ocr(ocr_provider_cfg)
    primary_name = getattr(primary, "name", ocr_provider_cfg)
    is_mock = ocr_provider_cfg == "mock" or primary_name == "mock"

    def _safe_call(ocr_obj, f, idx1):
        if not ocr_enabled:
            return {"text": "", "confidence": 0.0, "teachingRelevant": True}, ""
        try:
            out = ocr_obj.ocr(f["ocrPath"] or f["framePath"], f["kind"], idx1)
            if not isinstance(out, dict):
                raise ValueError("OCR 返回非字典结果")
            return out, ""
        except Exception as e:  # noqa: BLE001
            return None, f"{type(e).__name__}: {str(e)[:100]}"

    def _build_visual_pages(filt, provider_label):
        visual_pages = []
        for k in filt["kept"]:
            f = k["frame"]
            ocr_out = k.get("ocr") or {}
            text = str(ocr_out.get("text") or "")
            conf = float(ocr_out.get("confidence") or 0.0)
            engine = ocr_out.get("ocrEngine") or (
                "mock" if provider_label == "mock" else
                "local-rapidocr" if provider_label == "local-rapidocr" else provider_label)
            badges = ["raster-not-editable"]
            if engine == "mock":
                badges.append("mock-ocr")
            elif engine in ("local-rapidocr", "local"):
                badges.append("local-ocr")
                if ocr_out.get("ocrUnavailable"):
                    badges.append("ocr-unavailable")
            elif engine == "dashscope-vl":
                badges.append("cloud-ocr")
            if ocr_out.get("ocrFailed"):
                badges.append("ocr-failed")
            if conf < config.LOW_CONFIDENCE and "ocr-unavailable" not in badges:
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
        return visual_pages

    def _info(filt, label, two_stage=None):
        info = {
            "provider": label if ocr_enabled else "off",
            "total": filt["total"], "kept": filt["keptCount"],
            "droppedCount": len(filt["dropped"]), "dropped": filt["dropped"],
            "cropped": filt["cropped"], "fallback": filt["fallback"],
            "gaps": filt.get("gaps", []),
        }
        if two_stage is not None:
            info["twoStage"] = two_stage
        return info

    # 1) 显式 mock 或 monkeypatched Mock 实例
    if is_mock:
        outs = _pool_map(lambda x: _safe_call(primary, x[1], x[0])[0]
                         or {"text": "", "confidence": 0.0, "teachingRelevant": True},
                         list(enumerate(frames, 1)), 4)
        filt = frame_filter.filter_frames(
            [{"frame": f, "ocr": outs[i]} for i, f in enumerate(frames)],
            provider="mock", duration_ms=total_dur, ocr_enabled=ocr_enabled)
        return _build_visual_pages(filt, "mock"), "mock", _info(filt, "mock", {"enabled": False})

    # 2) 本地离线 OCR 显式模式，或云 VL 但未获 consent / 缺 key
    cloud_vl_path = (ocr_provider_cfg == "dashscope-vl" and consent)
    use_local_only = (not cloud_vl_path) and isinstance(primary, ai_mod.DashscopeVLOCR)
    explicit_local = primary_name in ("local-rapidocr", "local")

    if explicit_local or use_local_only:
        loc = get_ocr("local-rapidocr")
        def _one_loc(x):
            i, f = x
            r, err = _safe_call(loc, f, i)
            if r is not None:
                r = dict(r)
                r["ocrEngine"] = "local-rapidocr"
                return r
            return {"text": "", "confidence": 0.0, "teachingRelevant": None, "category": "",
                    "reason": f"本地离线 OCR 本帧失败：{err}", "ocrFailed": True,
                    "ocrEngine": "local-rapidocr"}
        outs = _pool_map(_one_loc, list(enumerate(frames, 1)),
                         max(1, min(3, int(getattr(config, "LOCAL_OCR_WORKERS", 2) or 2))))
        filt_label = getattr(loc, "name", "local-rapidocr")
        filt = frame_filter.filter_frames(
            [{"frame": f, "ocr": outs[i]} for i, f in enumerate(frames)],
            provider=filt_label, duration_ms=total_dur, ocr_enabled=ocr_enabled)
        label = filt_label if filt_label in ("local-rapidocr", "mock") else "local-rapidocr"
        if filt_label == "mock":  # 测试桩显式返回 MockOCR
            return _build_visual_pages(filt, "mock"), "mock", _info(filt, "mock", {"enabled": False})
        return _build_visual_pages(filt, "local-rapidocr"), label, _info(filt, label, {"enabled": False})

    # 3) 云路径（consent=True）：两级粗筛 + 仅规范页跑云 VL + 单帧失败降级本地
    local_avail = ocr_local.available()
    loc = get_ocr("local-rapidocr") if local_avail else None
    do_two_stage = bool(getattr(config, "TWO_STAGE_OCR", True)) and local_avail \
        and isinstance(primary, ai_mod.DashscopeVLOCR)

    quick_results: list = [None] * len(frames)
    local_rej_set: set[int] = set()
    dup_map: dict[int, int] = {}
    canonical_idx: list[int] = list(range(len(frames)))
    local_workers = max(1, min(3, int(getattr(config, "LOCAL_OCR_WORKERS", 2) or 2)))

    if do_two_stage and ocr_enabled:
        def _quick(x):
            i, f = x
            r = loc.ocr(f["ocrPath"] or f["framePath"], f["kind"], i)
            return r
        qr_list = _pool_map(_quick, list(enumerate(frames, 1)), local_workers)
        quick_results = qr_list
        # 计算本地判非课程的帧与文字高度重复的合并关系
        kept_texts: list[tuple[int, str]] = []
        for i in range(len(frames)):
            r = qr_list[i] or {}
            if r.get("teachingRelevant") is False and ocr_local.local_non_course_reason(r.get("text") or ""):
                local_rej_set.add(i)
                continue
            txt = r.get("text") or ""
            merged_to = None
            if len(txt.strip()) >= 10:
                for ci, ctxt in kept_texts:
                    if ocr_local.text_jaccard(txt, ctxt) >= 0.86:
                        merged_to = ci
                        break
            if merged_to is not None:
                dup_map[i] = merged_to
            else:
                kept_texts.append((i, txt))
        canonical_idx = [i for i in range(len(frames))
                         if i not in local_rej_set and i not in dup_map]
        # 安全兜底：若本地粗筛把全部帧都判掉了（异常场景），退回全量交云 VL 复核，不静默丢课
        if not canonical_idx and frames:
            canonical_idx = list(range(len(frames)))
            local_rej_set = set()
            dup_map = {}

    # Stage B：只对规范代表页调云 VL（单帧失败 → 本地降级 → 诚实空文本，绝不抛穿任务）
    fallback_count, failed_count = 0, 0

    def _vl_one(i: int):
        nonlocal fallback_count, failed_count
        r, err = _safe_call(primary, frames[i], i + 1)
        if r is not None:
            out = dict(r)
            out.setdefault("ocrEngine", "dashscope-vl")
            return out
        # 单帧云 VL 失败：降级本地 OCR
        if local_avail and loc is not None:
            try:
                lr = quick_results[i] if quick_results[i] is not None else loc.ocr(
                    frames[i]["ocrPath"] or frames[i]["framePath"], frames[i]["kind"], i + 1)
            except Exception:  # noqa: BLE001
                lr = None
            if lr and not lr.get("ocrUnavailable"):
                fallback_count += 1
                out = dict(lr)
                out["ocrEngine"] = "local-rapidocr"
                out["vlFallback"] = True
                out["reason"] = f"云视觉本帧失败已降级本地OCR（{err[:32]}）"
                return out
        failed_count += 1
        return {"text": "", "confidence": 0.0, "teachingRelevant": None, "category": "",
                "reason": f"视觉 OCR 本帧失败（{err[:60]}），未编造文字", "ocrFailed": True,
                "ocrEngine": "none"}

    vl_results = _pool_map(_vl_one, canonical_idx, 4)
    all_ocr: list = [None] * len(frames)
    for pos, i in enumerate(canonical_idx):
        all_ocr[i] = vl_results[pos]
    for i in range(len(frames)):
        if all_ocr[i] is None:
            all_ocr[i] = quick_results[i] or {"text": "", "confidence": 0.0}

    pre_drop: dict[int, dict] = {}
    for i in dup_map:
        pre_drop[i] = {"reason": "两级OCR粗筛：与规范代表页画面文字高度重复（已合并至代表帧）",
                       "nonTeaching": False}
    for i in local_rej_set:
        why = (quick_results[i] or {}).get("reason") or "两级OCR粗筛：本地判非课程界面"
        pre_drop[i] = {"reason": f"两级OCR粗筛：{why}", "nonTeaching": True}

    filt_prov = getattr(primary, "name", "dashscope-vl")
    if filt_prov in ("mock", "local", "local-rapidocr"):
        filt_prov = "dashscope-vl" if filt_prov != "mock" else filt_prov
    filt = frame_filter.filter_frames(
        [{"frame": f, "ocr": all_ocr[i]} for i, f in enumerate(frames)],
        provider=filt_prov, duration_ms=total_dur, ocr_enabled=ocr_enabled,
        pre_drop=pre_drop)
    two_stage_info = {
        "enabled": do_two_stage,
        "inputFrames": len(frames),
        "canonicalPages": len(canonical_idx),
        "vlCalled": len(canonical_idx) if ocr_enabled else 0,
        "localScreened": len(local_rej_set),
        "mergedDuplicates": len(dup_map),
        "vlFallbackToLocal": fallback_count,
        "vlFailedFrames": failed_count,
    }
    out_label = filt_prov if filt_prov in ("mock", "local-rapidocr") else "dashscope-vl"
    return _build_visual_pages(filt, out_label), out_label, _info(filt, out_label, two_stage_info)


def _timestamp_align(visual_pages: list[dict], pages_meta: list[dict],
                     raw: list[dict], non_teaching_gaps: list[dict] | None = None) -> dict:
    """视频链双源对齐（时间锚＋TF-IDF 画面文字/语音词面证据）＋非课件间隙保护。

    规则：
    1. 落入非教学剔除间隙（non_teaching_gaps）或不在任何保留页区间内的句子：
       一律判 gap、pageNo=None，绝不回挂前页（杜绝聊天/切屏时段语音污染前一页）。
    2. 落在某保留页区间内的句子：时间锚给出基础置信度（离页中位越近越稳），
       再叠加该句与画面 OCR 文本的 TF-IDF 词面支持度形成真实置信度（非固定 0.9）。
    3. 若相邻（±2 页内）另一页的画面文字与该句词面高度匹配且明显优于当前时间所在页，
       且该句处于页边界附近或含回翻线索，则允许局部吸附到该页（教师翻页早于/晚于口述）。
    4. 输出 confidenceScale='contract'：本函数直接产出契约 0~1 置信度，assemble_result
       不再做词面尺度二次换算。
    """
    gaps = sorted(non_teaching_gaps or [], key=lambda g: int(g["t0Ms"]))
    n_p = len(visual_pages)
    S = None
    if n_p and raw:
        S = alignment.similarity_matrix(
            [(vp.get("ocrText") or "") for vp in visual_pages],
            [s.get("text") or "" for s in raw])

    sentence_pages, sentence_states = {}, {}
    page_sents = {k: [] for k in range(1, n_p + 1)}
    boundaries, gap_runs, cur = [], [], []
    ext_is_nonteaching = {}
    last = None
    prev_conf = 0.8
    snap_count = 0
    conf_list = []

    def _gap_at(ms: int) -> bool:
        return any(int(g["t0Ms"]) <= ms < int(g["t1Ms"]) for g in gaps)

    for i, s in enumerate(raw, 1):
        sid = f"s_{i}"
        start = int(s["start_ms"])
        end = int(s.get("end_ms") or start)
        mid = (start + max(start, end)) // 2
        in_nt_gap = _gap_at(start)
        time_pno = next((k for k, vp in enumerate(visual_pages, 1)
                         if vp["t0Ms"] <= start < vp["t1Ms"]), None)
        if in_nt_gap or time_pno is None:
            sentence_pages[sid] = None
            sentence_states[sid] = "gap"
            cur.append(sid)
            ext_is_nonteaching[sid] = bool(in_nt_gap)
            last = None
            continue

        pno = time_pno
        vp = visual_pages[pno - 1]
        half_w = max(1.0, (vp["t1Ms"] - vp["t0Ms"]) / 2.0)
        center = (vp["t0Ms"] + vp["t1Ms"]) / 2.0
        prox = 1.0 - min(1.0, abs(mid - center) / half_w)
        time_score = 0.64 + 0.31 * prox  # 0.64~0.95
        sim_k = float(S[pno - 1, i - 1]) if S is not None else 0.0
        lex_support = min(1.0, sim_k / 0.20)
        has_ocr_text = len((vp.get("ocrText") or "").strip()) >= 4
        snapped = False

        # 双源吸附：相邻页画面文字与口述明显更吻合，且处于页边界附近或带「回到上一页」等线索
        if S is not None and has_ocr_text:
            col = [float(S[j, i - 1]) if len((visual_pages[j].get("ocrText") or "").strip()) >= 4 else -1.0
                   for j in range(n_p)]
            best_j = max(range(n_p), key=lambda j: col[j]) if n_p else -1
            if best_j >= 0 and best_j != pno - 1 and abs(best_j - (pno - 1)) <= 2:
                bvp = visual_pages[best_j]
                near_time = (bvp["t0Ms"] - 20000) <= mid <= (bvp["t1Ms"] + 20000)
                boundary_zone = (start >= vp["t1Ms"] - 8000) or (start <= vp["t0Ms"] + 8000)
                cue_hit = any(c in (s.get("text") or "") for c in alignment.BACKTRACK_CUES)
                if near_time and (boundary_zone or cue_hit) \
                        and col[best_j] >= 0.28 and col[best_j] >= sim_k + 0.14:
                    # 目标页自身不能落在该句非课件间隙里
                    if (bvp["t0Ms"] <= start < bvp["t1Ms"]) or (near_time and not _gap_at(bvp["t0Ms"])):
                        pno = best_j + 1
                        vp = visual_pages[pno - 1]
                        sim_k = col[best_j]
                        lex_support = min(1.0, sim_k / 0.25)
                        snapped = True
                        snap_count += 1

        if has_ocr_text:
            conf = 0.68 * time_score + 0.32 * lex_support
        else:
            conf = time_score * 0.96
        if snapped:
            conf = max(conf, 0.66)
        conf = round(min(0.97, max(0.35, conf)), 3)
        conf_list.append(conf)

        if cur:
            gap_runs.append(cur)
            cur = []
        page_sents[pno].append((sid, s, conf))
        sentence_pages[sid] = pno
        if last is not None and pno != last:
            back = pno < last
            sentence_states[sid] = "backtrack" if back else "forward"
            bconf = round(min(0.98, (conf + prev_conf) / 2.0), 3)
            if snapped:
                bconf = round(max(0.6, bconf - 0.08), 3)
            boundaries.append({"pageNo": pno, "startMs": start,
                               "confidence": bconf,
                               "kind": "backtrack" if back else "advance"})
        else:
            sentence_states[sid] = "forward"
        last = pno
        prev_conf = conf
    if cur:
        gap_runs.append(cur)

    by_sid = {f"s_{i}": s for i, s in enumerate(raw, 1)}
    pages_out = []
    for k, vp in enumerate(visual_pages, 1):
        ss = page_sents.get(k, [])
        if ss:
            start = min(int(s["start_ms"]) for _, s, _ in ss)
            end = max(int(s.get("end_ms") or s["start_ms"]) for _, s, _ in ss)
            # 页区间末端若跨入非课件间隙，收束到间隙起点，确保页面区间绝不覆盖非教学时段
            for g in gaps:
                if start < int(g["t0Ms"]) < end:
                    end = int(g["t0Ms"])
            conf = round(sum(c for _, _, c in ss) / len(ss), 3)
        else:
            start, end = vp["t0Ms"], vp["t1Ms"]
            for g in gaps:
                if start < int(g["t0Ms"]) < end:
                    end = int(g["t0Ms"])
            if end <= start:
                end = start + 100
            # 无语音句页：用该页真实画面 OCR 置信度（校准到 0.45~0.88 区间），不硬编码 0.9
            conf = round(min(0.88, max(0.45, float(vp.get("ocrConfidence") or 0.5) * 0.9)), 3)
        pages_out.append({
            "pageNo": k, "title": pages_meta[k - 1]["title"] if k - 1 < len(pages_meta) else "",
            "startMs": start, "endMs": max(start + 1, end), "confidence": conf,
            "revisited": any(b["pageNo"] == k and b["kind"] == "backtrack"
                             for b in boundaries),
            "sentenceIds": [sid for sid, _, _ in ss],
        })
    extensions = []
    for k, run in enumerate(gap_runs, 1):
        nt = sum(1 for sid in run if ext_is_nonteaching.get(sid)) > len(run) / 2
        item = {
            "id": f"ext_{k}",
            "startMs": int(by_sid[run[0]]["start_ms"]),
            "endMs": int(by_sid[run[-1]]["end_ms"]),
            "kind": "other",
            "sentenceIds": run,
        }
        if nt:
            item["segmentType"] = "non_teaching"
        extensions.append(item)
    assigned_confs = [c for ss in page_sents.values() for _, _, c in ss]
    stats = {
        "method": "tfidf-time-dual-v1",
        "sentenceCount": len(raw),
        "assignedCount": len(assigned_confs),
        "gapSentenceCount": len(raw) - len(assigned_confs),
        "lexicalSnapCount": snap_count,
        "meanAlignConfidence": round(sum(assigned_confs) / len(assigned_confs), 3) if assigned_confs else 0.0,
        "lowAlignConfidenceCount": sum(1 for c in assigned_confs if c < config.LOW_CONFIDENCE),
    }
    return {"sentencePages": sentence_pages, "sentenceStates": sentence_states,
            "boundaries": boundaries, "pages": pages_out,
            "extensions": extensions, "confidenceScale": "contract",
            "stats": stats, "nonTeachingGaps": gaps}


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

        # 4) 两级 OCR（云 consent 时本地粗筛＋规范页 VL＋本地降级；consent=false 时本地离线 OCR，不再用高数 mock）
        with storage.db() as conn:
            _set_stage(conn, job_id, "ocr", 50)
        _pause()
        ocr_provider_cfg = config.OCR_PROVIDER
        visual_pages, ocr_provider, frame_filter_info = _run_video_ocr(
            lesson_id, frames, ocr_provider_cfg, consent, ocr_enabled,
            duration_ms or wav_ms)
        non_teaching_gaps = frame_filter_info.get("gaps", [])

        # 5) 对齐：pages 由 visualPages 派生（pageNo=i+1、title=OCR 首行），
        #    TF-IDF 画面文字＋时间双源对齐；非课件间隙不并入前页
        with storage.db() as conn:
            _set_stage(conn, job_id, "aligning", 65)
        _pause()
        pages_meta = []
        for i, vp in enumerate(visual_pages, 1):
            lines = [ln for ln in vp["ocrText"].splitlines() if ln.strip()]
            pages_meta.append({"pageNo": i,
                               "title": (lines[0][:40] if lines else f"课堂画面 {i}"),
                               "text": vp["ocrText"]})
        align_out = _timestamp_align(visual_pages, pages_meta, raw,
                                     non_teaching_gaps=non_teaching_gaps)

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
        result["nonTeachingGaps"] = non_teaching_gaps
        result["alignmentMeta"] = align_out.get("stats") or {}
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
