# -*- coding: utf-8 -*-
"""视频双路感知链（契约 v0.4.0-draft P1，proposal §4）：
ffmpeg 解复用音轨 / 场景切点 / 稳定段中段帧 / dhash 去重 / 帧分类 / 板书预处理。

ffmpeg 可执行来自 imageio-ffmpeg（PATH 无 ffmpeg）；缺失或调用失败 →
FFmpegMissingError / VideoError，上层映射 502 FFMPEG_MISSING 或 job failed，
诚实报错不假成功。零 cv2：分类/去重全部 Pillow＋标准库。
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from PIL import Image

from . import config

# 视频上传白名单（契约 uploads kind=video；帽 VIDEO_MAX_MB 默认 500MB）
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
VIDEO_MIME = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime",
              ".mkv": "video/x-matroska", ".webm": "video/webm",
              ".avi": "video/x-msvideo"}


class VideoError(RuntimeError):
    """视频处理失败（调用失败/解析失败/无音轨等），message 带 ffmpeg 证据。"""


class FFmpegMissingError(VideoError):
    """ffmpeg 可执行不可用（imageio-ffmpeg 未安装或二进制缺失）。"""


def ffmpeg_exe() -> str:
    """imageio_ffmpeg.get_ffmpeg_exe()；不可用即抛 FFmpegMissingError。"""
    try:
        import imageio_ffmpeg
    except ImportError as e:
        raise FFmpegMissingError(
            "imageio-ffmpeg 未安装，无法处理视频（pip install imageio-ffmpeg）") from e
    try:
        exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as e:  # noqa: BLE001 —— 下载/解压失败同样诚实报错
        raise FFmpegMissingError(f"ffmpeg 可执行获取失败: {e}") from e
    if not exe or not Path(exe).is_file():
        raise FFmpegMissingError(f"ffmpeg 可执行不存在: {exe!r}")
    return exe


def _run(args: list[str], timeout: float = 300.0) -> subprocess.CompletedProcess:
    exe = ffmpeg_exe()
    try:
        return subprocess.run(
            [exe, *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise VideoError(f"ffmpeg 调用超时（{timeout:.0f}s）: {' '.join(args[:6])}") from e
    except OSError as e:
        raise FFmpegMissingError(f"ffmpeg 无法执行: {e}") from e


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_PTS_RE = re.compile(r"pts_time:\s*(\d+(?:\.\d+)?)")


def probe_duration_ms(path: Path | str) -> int:
    """ffmpeg -i stderr 的 Duration 解析（无输出文件时 returncode=1 属正常）。"""
    proc = _run(["-hide_banner", "-i", str(path)], timeout=60)
    m = _DURATION_RE.search(proc.stderr or "")
    if not m:
        raise VideoError(
            f"无法解析视频时长（可能不是有效视频）: {(proc.stderr or '')[-300:]}")
    h, mi, sec = int(m.group(1)), int(m.group(2)), float(m.group(3))
    return int(round((h * 3600 + mi * 60 + sec) * 1000))


def demux_audio(video_path: Path | str, wav_path: Path | str) -> None:
    """解复用音轨 → 16kHz 单声道 wav（供现有 ASR 链直接转写）。无音轨即失败。"""
    proc = _run(["-y", "-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000",
                 str(wav_path)], timeout=600)
    if proc.returncode != 0 or not Path(wav_path).is_file():
        raise VideoError(
            f"音轨解复用失败（视频可能无音轨）: {(proc.stderr or '')[-300:]}")


def scene_cuts(video_path: Path | str,
               threshold: float | None = None) -> list[float]:
    """场景切点（秒）：select='gt(scene,阈值)',showinfo → 解析 pts_time。"""
    th = config.SCENE_THRESHOLD if threshold is None else threshold
    proc = _run(["-hide_banner", "-i", str(video_path),
                 "-vf", f"select='gt(scene,{th})',showinfo",
                 "-an", "-f", "null", "-"], timeout=600)
    if proc.returncode != 0:
        raise VideoError(f"场景切点检测失败: {(proc.stderr or '')[-300:]}")
    cuts = sorted({float(m.group(1)) for m in _PTS_RE.finditer(proc.stderr or "")})
    return [c for c in cuts if c > 0]


def stable_segments(duration_ms: int, cuts_s: list[float]) -> list[tuple[int, int]]:
    """切点把 [0,duration] 分成稳定段 (t0Ms,t1Ms)，按时间排序。"""
    bounds = sorted({0, duration_ms,
                     *(int(round(c * 1000)) for c in cuts_s
                       if 0 < c * 1000 < duration_ms)})
    return [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1)
            if bounds[i + 1] > bounds[i]]


def extract_frame(video_path: Path | str, t_seconds: float,
                  out_png: Path | str) -> None:
    """取 t 时刻单帧 png（-ss 前置快速 seek）。"""
    proc = _run(["-y", "-ss", f"{t_seconds:.3f}", "-i", str(video_path),
                 "-frames:v", "1", str(out_png)], timeout=120)
    if proc.returncode != 0 or not Path(out_png).is_file():
        raise VideoError(f"关键帧提取失败 t={t_seconds:.3f}s: "
                         f"{(proc.stderr or '')[-300:]}")


def dhash(png_path: Path | str, size: int | None = None) -> int:
    """差值哈希：灰度 resize (size+1,size)，左<右记 1 → size*size 位整数。"""
    n = config.DHASH_SIZE if size is None else size
    with Image.open(png_path) as im:
        small = im.convert("L").resize((n + 1, n), Image.LANCZOS)
    px = small.load()
    bits = 0
    for y in range(n):
        for x in range(n):
            bits = (bits << 1) | (1 if px[x, y] < px[x + 1, y] else 0)
    return bits


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def classify_frame(png_path: Path | str) -> str:
    """启发式三分类 slide/board/talking（亮底占比/边缘密度/肤色占比）。

    - 肤色占比 > 0.20 → talking（人头帧，丢弃不入库）；
    - 亮底占比 ≥ 0.50 → slide（投影/PPT 白底）；
    - 其余 → board（暗底亮字板书；边缘密度作佐证，低边缘暗帧仍按 board 保守入库）。
    """
    with Image.open(png_path) as im:
        small = im.convert("RGB").resize((160, 90))
    raw = small.tobytes()  # 避免 Pillow 14 将移除的 getdata()
    px = list(zip(raw[0::3], raw[1::3], raw[2::3]))
    n = len(px)
    bright = skin = 0
    for r, g, b in px:
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        if lum > 200:
            bright += 1
        if (r > 95 and g > 40 and b > 20 and r > g and r > b
                and (r - g) > 15 and lum > 60):
            skin += 1
    gray = small.convert("L")
    gp = gray.load()
    w, h = gray.size
    edges = 0
    for y in range(h):
        for x in range(w):
            v = gp[x, y]
            if x + 1 < w and abs(v - gp[x + 1, y]) > 30:
                edges += 1
            if y + 1 < h and abs(v - gp[x, y + 1]) > 30:
                edges += 1
    edge_density = edges / (2 * n)
    skin_ratio = skin / n
    bright_ratio = bright / n
    if skin_ratio > 0.20:
        return "talking"
    if bright_ratio >= 0.50:
        return "slide"
    # 暗底：有文字边缘即板书；几乎无边缘的暗帧也保守按 board（OCR 会给出低置信）
    _ = edge_density
    return "board"


def preprocess_board(src_png: Path | str, dst_png: Path | str) -> None:
    """板书 OCR 预处理副本：灰度＋二值化（阈值 128），提升暗底亮字可读性。"""
    with Image.open(src_png) as im:
        bw = im.convert("L").point(lambda v: 255 if v >= 128 else 0)
    bw.save(dst_png, format="PNG")


def extract_keyframes(video_path: Path | str, segments: list[tuple[int, int]],
                      frame_dir: Path, cap: int | None = None) -> list[dict]:
    """每稳定段取中段帧 → 分类（talking 丢弃）→ dhash 汉明≤6 去重 → 帧帽截断。

    返回 [{pageId:vp_NN, t0Ms, t1Ms, kind:slide|board, framePath, ocrPath}]，
    pageId 连续编号；board 帧另出二值化副本 ocrPath 供 OCR。
    """
    cap = config.FRAME_CAP if cap is None else cap
    frame_dir.mkdir(parents=True, exist_ok=True)
    segs = list(segments)
    if len(segs) > cap:  # 帧帽：均匀采样保留时间序
        idxs = sorted({round(i * (len(segs) - 1) / (cap - 1)) for i in range(cap)})
        segs = [segs[i] for i in idxs]

    kept: list[dict] = []
    kept_hashes: list[int] = []
    for i, (t0, t1) in enumerate(segs, 1):
        tmp = frame_dir / f"seg_{i:03d}.png"
        extract_frame(video_path, (t0 + t1) / 2000.0, tmp)
        kind = classify_frame(tmp)
        if kind == "talking":
            tmp.unlink(missing_ok=True)
            continue
        h = dhash(tmp)
        if any(hamming(h, kh) <= config.DHASH_MAX_DIST for kh in kept_hashes):
            tmp.unlink(missing_ok=True)  # 近重复画面去重
            continue
        kept_hashes.append(h)
        kept.append({"t0Ms": t0, "t1Ms": t1, "kind": kind, "tmpPath": tmp})

    frames = []
    for i, f in enumerate(kept, 1):
        page_id = f"vp_{i:02d}"
        png = frame_dir / f"{page_id}.png"
        # replace（os.replace 语义，Windows 可覆盖）：同一课时重跑任务（上次失败/重试）时
        # 目录里残留的旧 vp_NN.png 不应让重命名报 WinError 183 → PIPELINE_FAILED
        Path(f["tmpPath"]).replace(png)
        item = {"pageId": page_id, "t0Ms": f["t0Ms"], "t1Ms": f["t1Ms"],
                "kind": f["kind"], "framePath": str(png), "ocrPath": None}
        if f["kind"] == "board":
            board_png = frame_dir / f"{page_id}_board.png"
            preprocess_board(png, board_png)
            item["ocrPath"] = str(board_png)
        frames.append(item)
    return frames


def process_video_frames(video_path: Path | str, lesson_id: str,
                         duration_ms: int) -> list[dict]:
    """framing 阶段编排：场景切点 → 稳定段 → 关键帧（含板书预处理副本）。"""
    cuts = scene_cuts(video_path)
    segs = stable_segments(duration_ms, cuts)
    frame_dir = config.FRAME_DIR / lesson_id
    return extract_keyframes(video_path, segs, frame_dir)
