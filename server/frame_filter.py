"""画面质检＋主内容裁切（视频链 OCR 之后、生成结果之前）。

解决「PPT/课时页混入与教学无关截图」：
- 视觉质检（dashscope-vl 在 OCR 同一次调用里顺带返回）：
  teachingRelevant / relevance(0~1) / category / mainBBox(归一化)。
  剔除任务切换器、聊天、浏览器娱乐、纯桌面等无关画面；低于阈值的剔除。
- 规则兜底（无视觉元数据时）：OCR 文本里出现大量无关应用名+共享屏幕提示等 → 判无关。
- 主内容裁切：按 mainBBox 裁掉任务栏/侧栏/共享提示条，覆盖写回 vp_NN.png，
  原帧备份为 vp_NN_orig.png（可溯源）。
- 语义去重：清洗后 OCR 行高度重合（同画面/同窗口）只留相关度+置信度更高的一帧。
- 时间重算：保留帧的 t1Ms 延伸到下一保留帧 t0Ms（末帧到课时结束），消除 0 秒页。

provider=mock 或 OCR 关闭时不过滤（保持离线演示/契约测试确定性）。
"""
from __future__ import annotations

import shutil
from pathlib import Path

from . import config, study_notes

# 视觉模型可返回的无关类别
UNRELATED_CATEGORIES = {
    "desktop_switch", "task_switch", "chat", "im", "browser", "browser_home",
    "entertainment", "video", "file_manager", "unrelated", "desktop", "person",
}
# 规则兜底：桌面/多任务切换截图的常见信号
_SCREEN_SHARE_HINTS = ("共享屏幕中", "共享屏幕", "屏幕共享", "切换窗口", "任务视图", "Alt+Tab", "Alt-Tab")
_APP_NAMES = (
    "WorkBuddy", "飞书", "QQ", "QQ库", "WPS Office", "WPS", "Web Tours",
    "Google Chrome", "Mozilla Firefox", "QQ浏览器", "Fiddler", "cmd.exe",
    "命令提示符", "资源管理器", "豆包工作",
)


def _clamp01(v: float) -> float:
    return max(0.0, min(1.0, float(v)))


def normalize_bbox(raw) -> list[float] | None:
    """把模型给的主内容框规整成 [x0,y0,x1,y1]（0~1）；非法返回 None。"""
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        vals = [float(x) for x in raw]
    except (TypeError, ValueError):
        return None
    if any(v != v for v in vals):  # NaN
        return None
    mx = max(vals)
    if mx > 1.5:
        # 模型偶发输出 0~100 或 0~1000 像素归一化口径 → 归一到 0~1
        scale = 1000.0 if mx > 100.0 else 100.0
        vals = [v / scale for v in vals]
    x0, y0, x1, y1 = (_clamp01(v) for v in vals)
    if x1 - x0 < 0.08 or y1 - y0 < 0.08:
        return None
    return [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]


def _text_app_hits(text: str) -> int:
    low = (text or "").lower()
    return sum(1 for a in _APP_NAMES if a.lower() in low)


def heuristic_unrelated(text: str) -> str:
    """无视觉元数据时的规则兜底：返回原因（空串=不判无关）。"""
    t = text or ""
    hits = _text_app_hits(t)
    share = any(h in t for h in _SCREEN_SHARE_HINTS)
    if share and hits >= 3:
        return "疑似桌面/多任务切换画面（共享屏幕提示＋多个无关应用窗口）"
    if hits >= 6:
        return "疑似桌面/多任务切换画面（出现大量无关应用名）"
    return ""


def assess_keep(ocr: dict, provider: str) -> tuple[bool, str, float]:
    """→ (keep, reason, score)。mock 一律保留；dashscope 看视觉元数据＋规则兜底。"""
    text = str((ocr or {}).get("text") or "")
    conf = float((ocr or {}).get("confidence") or 0.0)
    if provider == "mock":
        return True, "", 1.0
    meta = ocr or {}
    rel = meta.get("relevance")
    try:
        rel_f = float(rel) if rel is not None else None
    except (TypeError, ValueError):
        rel_f = None
    cat = str(meta.get("category") or "").strip().lower()
    reason = str(meta.get("reason") or "").strip()
    score = (rel_f if rel_f is not None else 0.7) + conf * 0.5
    if meta.get("teachingRelevant") is False:
        return False, reason or "AI 判定与教学无关", score
    if rel_f is not None and rel_f < config.FRAME_RELEVANCE_MIN:
        return False, f"教学相关度 {rel_f:.2f} 低于阈值 {config.FRAME_RELEVANCE_MIN:.2f}", score
    if cat in UNRELATED_CATEGORIES:
        return False, reason or f"画面类型为 {cat}（与教学无关）", score
    # 视觉元数据缺失/不明确时用规则兜底
    if rel_f is None and not cat:
        why = heuristic_unrelated(text)
        if why:
            return False, why, score
    else:
        # 即使模型说相关，若 OCR 明显是多任务切换桌面（多个无关应用名+共享提示）也拦下
        why = heuristic_unrelated(text)
        if why and (rel_f is None or conf < 0.75):
            return False, why, score
    return True, "", score


def _line_set(text: str) -> set[str]:
    lines = study_notes.clean_ocr_lines(text)
    return {ln[:40] for ln in lines if len(ln) >= 4}


def semantic_duplicate(a: set[str], b: set[str]) -> bool:
    """两帧清洗后的 OCR 行集合是否高度重合（同一窗口/同一画面）。"""
    if not a or not b:
        return False
    inter = len(a & b)
    union = len(a | b)
    if union and inter / union >= 0.8:
        return True
    small = min(len(a), len(b))
    return small >= 3 and inter / small >= 0.9


def _expand_min(box: list[float], min_w: float = 0.35, min_h: float = 0.35) -> list[float]:
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w, h = x1 - x0, y1 - y0
    if w < min_w:
        w = min_w
        x0, x1 = cx - w / 2, cx + w / 2
    if h < min_h:
        h = min_h
        y0, y1 = cy - h / 2, cy + h / 2
    # 平移回画面内
    if x0 < 0:
        x1 -= x0
        x0 = 0
    if x1 > 1:
        x0 -= (x1 - 1)
        x1 = 1
    if y0 < 0:
        y1 -= y0
        y0 = 0
    if y1 > 1:
        y0 -= (y1 - 1)
        y1 = 1
    return [max(0.0, x0), max(0.0, y0), min(1.0, x1), min(1.0, y1)]


def crop_frame(png_path: Path, bbox: list[float] | None, pad: float = 0.025) -> bool:
    """按主内容框裁切并覆盖原文件（原图备份 *_orig.png）。返回是否发生裁切。"""
    if not bbox:
        return False
    try:
        from PIL import Image
        if not png_path.is_file():
            return False
        with Image.open(png_path) as im:
            im = im.convert("RGB")
            W, H = im.size
            x0, y0, x1, y1 = bbox
            x0 = max(0.0, x0 - pad)
            y0 = max(0.0, y0 - pad)
            x1 = min(1.0, x1 + pad)
            y1 = min(1.0, y1 + pad)
            if (x1 - x0) >= 0.92 and (y1 - y0) >= 0.92:
                return False  # 基本整屏，无需裁切
            box = _expand_min([x0, y0, x1, y1])
            left, top = int(round(box[0] * W)), int(round(box[1] * H))
            right, bottom = int(round(box[2] * W)), int(round(box[3] * H))
            if right - left < 64 or bottom - top < 64:
                return False
            if (right - left) * (bottom - top) >= 0.92 * W * H:
                return False
            orig = png_path.with_name(png_path.stem + "_orig.png")
            if not orig.exists():
                shutil.copy2(png_path, orig)
            cropped = im.crop((left, top, right, bottom))
            cropped.save(png_path, "PNG")
            return True
    except Exception:  # noqa: BLE001 —— 裁切失败不影响主流程（保留原图）
        return False


def _merge_intervals(intervals: list[dict], tol_ms: int = 500) -> list[dict]:
    """按起点排序并合并相互重叠或紧邻的时段。"""
    ordered = sorted(
        [dict(x) for x in intervals if int(x["t1Ms"]) > int(x["t0Ms"])],
        key=lambda x: (int(x["t0Ms"]), int(x["t1Ms"])))
    out: list[dict] = []
    for iv in ordered:
        if out and int(iv["t0Ms"]) <= int(out[-1]["t1Ms"]) + tol_ms:
            if int(iv["t1Ms"]) > int(out[-1]["t1Ms"]):
                out[-1]["t1Ms"] = int(iv["t1Ms"])
            if iv.get("reason") and iv["reason"] not in out[-1].get("reason", ""):
                out[-1]["reason"] = (out[-1].get("reason") or iv["reason"])
        else:
            out.append({"t0Ms": int(iv["t0Ms"]), "t1Ms": int(iv["t1Ms"]),
                        "reason": str(iv.get("reason") or "非教学画面已剔除")})
    return out


def _subtract_intervals(base: list[dict], cuts: list[tuple[int, int]]) -> list[dict]:
    """从 base 时段里挖去 cuts 覆盖的部分（保证间隙不与保留页原始区间重叠）。"""
    cur = [dict(b) for b in base]
    for c0, c1 in cuts:
        if c1 <= c0:
            continue
        nxt = []
        for b in cur:
            b0, b1 = int(b["t0Ms"]), int(b["t1Ms"])
            if c1 <= b0 or c0 >= b1:
                nxt.append(b)
                continue
            if b0 < c0:
                left = dict(b)
                left["t1Ms"] = int(c0)
                nxt.append(left)
            if c1 < b1:
                right = dict(b)
                right["t0Ms"] = int(c1)
                nxt.append(right)
        cur = nxt
    return cur


def compute_non_teaching_gaps(non_teaching_drops: list[dict], kept: list[dict],
                              min_gap_ms: int) -> list[dict]:
    """由非教学剔除帧合并出非课件间隙；挖掉保留页原始画面区间，且过滤过短闪切。"""
    merged = _merge_intervals(non_teaching_drops)
    cuts = [(int(k["frame"].get("t0Ms") or 0),
             int(k["frame"].get("t1Ms") or k["frame"].get("t0Ms") or 0))
            for k in kept]
    carved = _subtract_intervals(merged, cuts)
    out = []
    for g in sorted(carved, key=lambda x: int(x["t0Ms"])):
        if int(g["t1Ms"]) - int(g["t0Ms"]) >= max(0, int(min_gap_ms)):
            out.append({"t0Ms": int(g["t0Ms"]), "t1Ms": int(g["t1Ms"]),
                        "reason": "非教学画面已剔除，该时段语音不并入前页课件"})
    return out


def filter_frames(entries: list[dict], *, provider: str, duration_ms: int = 0,
                  ocr_enabled: bool = True, pre_drop: dict | None = None,
                  min_gap_ms: int | None = None) -> dict:
    """entries=[{"frame": frame dict(image), "ocr": ocr dict}]。

    pre_drop: 可选 {entry下标: {"reason": str, "nonTeaching": bool}}，用于两级 OCR
    在进入 VL/语义去重前预先剔除本地判非课程或非规范代表帧的画面。其中 nonTeaching=True
    的时段计入非课件间隙（gaps），重复合并帧不形成间隙。

    → {"kept": [...], "dropped": [...], "gaps": [{"t0Ms","t1Ms","reason"}], ...}
    会就地删除被剔除帧的文件、裁切保留帧的文件、重算保留帧时间区间。
    """
    total = len(entries)
    gaps: list[dict] = []
    if not entries or provider == "mock" or not ocr_enabled:
        kept = []
        for e in entries:
            fr = e["frame"]
            ocr = e.get("ocr") or {}
            kept.append({
                "frame": fr, "ocr": ocr,
                "teachingRelevant": True,
                "relevance": ocr.get("relevance", 1.0 if provider == "mock" else None),
                "category": ocr.get("category") or "",
                "cropped": False, "cropBBox": None,
            })
        _retime(kept, duration_ms, gaps)
        return {"kept": kept, "dropped": [], "gaps": gaps, "total": total,
                "keptCount": len(kept), "cropped": 0, "fallback": False}

    pre_drop = pre_drop or {}
    decisions: list[dict] = []
    dropped: list[dict] = []
    non_teaching_raw: list[dict] = []
    for idx, e in enumerate(entries):
        fr = e["frame"]
        ocr = e.get("ocr") or {}
        if idx in pre_drop:
            pd = pre_drop[idx] or {}
            reason = str(pd.get("reason") or "两级OCR粗筛剔除")
            score = float(ocr.get("confidence") or 0.0) * 0.5
            keep = False
            if pd.get("nonTeaching"):
                non_teaching_raw.append({"t0Ms": fr["t0Ms"], "t1Ms": fr["t1Ms"],
                                         "reason": reason})
        else:
            keep, reason, score = assess_keep(ocr, provider)
            if not keep:
                non_teaching_raw.append({"t0Ms": fr["t0Ms"], "t1Ms": fr["t1Ms"],
                                         "reason": reason or "与教学无关"})
        item = {
            "frame": fr, "ocr": ocr, "keep": keep, "reason": reason, "score": score,
            "lines": _line_set(str(ocr.get("text") or "")),
            "teachingRelevant": bool(ocr.get("teachingRelevant", keep)),
            "relevance": ocr.get("relevance"),
            "category": ocr.get("category") or "",
            "cropped": False, "cropBBox": normalize_bbox(ocr.get("mainBBox")),
        }
        if not keep:
            dropped.append({"pageId": fr["pageId"], "t0Ms": fr["t0Ms"], "t1Ms": fr["t1Ms"],
                            "reason": reason or "与教学无关"})
        decisions.append(item)

    # 语义去重：同画面保留 score 更高的一帧
    candidates = [d for d in decisions if d["keep"]]
    candidates.sort(key=lambda d: -d["score"])
    kept: list[dict] = []
    for d in candidates:
        dup = next((k for k in kept if semantic_duplicate(k["lines"], d["lines"])), None)
        if dup is not None:
            dropped.append({"pageId": d["frame"]["pageId"], "t0Ms": d["frame"]["t0Ms"],
                            "t1Ms": d["frame"]["t1Ms"],
                            "reason": f"与 {dup['frame']['pageId']} 画面/内容重复，保留更清晰的一帧"})
            continue
        kept.append(d)

    fallback = False
    if not kept and decisions:
        # 兜底：全部被剔除时保留得分最高的一帧，避免零页导致后续流程崩（诚实标注低相关）
        # 注意：两级粗筛判为「非教学且非重复」的 pre_drop 帧不参与兜底恢复，防止聊天页被救回当课件。
        pool_rest = [d for i, d in enumerate(decisions)
                     if i not in pre_drop or not (pre_drop[i] or {}).get("nonTeaching")]
        best = max(pool_rest or decisions, key=lambda d: d["score"])
        best["keep"] = True
        best["fallback"] = True
        kept = [best]
        dropped = [d for d in dropped if d["pageId"] != best["frame"]["pageId"]]
        non_teaching_raw = [n for n in non_teaching_raw
                            if not (int(n["t0Ms"]) <= int(best["frame"]["t0Ms"]) <= int(n["t1Ms"]))]
        fallback = True

    # 保持时间顺序
    kept.sort(key=lambda d: (d["frame"].get("t0Ms") or 0))
    # 瞬态画面合并：原始停留 < FRAME_MIN_MS 的快速切窗/加载闪屏并入相邻教学画面，
    # 避免 PPT 出现 0 秒页或一闪而过的过渡帧（至少保留一帧）。
    min_ms = int(getattr(config, "FRAME_MIN_MS", 1200) or 0)
    if min_ms > 0 and len(kept) > 1:
        solid = [d for d in kept
                 if int(d["frame"].get("t1Ms") or 0) - int(d["frame"].get("t0Ms") or 0) >= min_ms]
        if solid:
            solid_ids = {id(d) for d in solid}
            for d in kept:
                if id(d) not in solid_ids:
                    fr = d["frame"]
                    dropped.append({
                        "pageId": fr["pageId"], "t0Ms": fr["t0Ms"], "t1Ms": fr["t1Ms"],
                        "reason": f"瞬态画面（原始停留不足 {min_ms / 1000:.1f} 秒），已合并到相邻教学画面",
                    })
            kept = solid
    cropped_n = 0
    for d in kept:
        fr = d["frame"]
        if d.get("cropBBox") and crop_frame(Path(fr["framePath"]), d["cropBBox"]):
            d["cropped"] = True
            cropped_n += 1
    gap_min = int(getattr(config, "NON_TEACHING_GAP_MIN_MS", 3000)
                  if min_gap_ms is None else min_gap_ms)
    gaps = compute_non_teaching_gaps(non_teaching_raw, kept, gap_min)
    _retime(kept, duration_ms, gaps)

    # 清理被剔除帧文件
    dropped_ids = {d["pageId"] for d in dropped}
    for e in entries:
        fr = e["frame"]
        if fr["pageId"] in dropped_ids:
            for p in (fr.get("framePath"), fr.get("ocrPath")):
                try:
                    if p:
                        Path(p).unlink(missing_ok=True)
                        orig = Path(p).with_name(Path(p).stem + "_orig.png")
                        orig.unlink(missing_ok=True)
                except OSError:
                    pass

    return {"kept": kept, "dropped": dropped, "gaps": gaps, "total": total,
            "keptCount": len(kept), "cropped": cropped_n, "fallback": fallback}


def _retime(kept: list[dict], duration_ms: int, gaps: list[dict] | None = None) -> None:
    """保留帧 t1Ms 延伸至下一保留帧 t0Ms，但在非课件间隙起点处收束，绝不跨过间隙填缝。"""
    n = len(kept)
    sorted_gaps = sorted(gaps or [], key=lambda g: int(g["t0Ms"]))
    for i, d in enumerate(kept):
        fr = d["frame"]
        t0 = int(fr.get("t0Ms") or 0)
        if i + 1 < n:
            nxt = int(kept[i + 1]["frame"].get("t0Ms") or t0)
            t1 = nxt if nxt > t0 else int(fr.get("t1Ms") or t0)
        else:
            t1 = max(int(fr.get("t1Ms") or 0), int(duration_ms or 0))
        for g in sorted_gaps:
            g0 = int(g["t0Ms"])
            if t0 < g0 < t1:
                t1 = g0
        if t1 <= t0:
            t1 = t0 + 1000
        fr["t1Ms"] = t1