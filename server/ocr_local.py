# -*- coding: utf-8 -*-
"""课镜本地离线 OCR（rapidocr_onnxruntime，CPU 离线运行，不上传任何画面到云端）。

设计目标（借鉴 lecture-to-notes 的两级 OCR 思路）：
1. 未授权云视觉（consentCloud=false）时，替代高数假词 MockOCR，识别真实录屏文字；
2. 云 VL 模式下作为「第一级粗筛」：先用本地 OCR 把明显非课程界面（多任务切换、IM 聊天）
   筛出，并把文字高度重复的帧归并到规范代表页，减少昂贵的 VL 调用次数；
3. 云 VL 单帧失败时作为兜底降级；若本地组件也不可用，诚实返回空文本＋ ocr-unavailable
   标记，绝不编造文字。
"""
from __future__ import annotations

import queue
import threading
from pathlib import Path

from . import config

_NAME = "local-rapidocr"
_pool: queue.LifoQueue | None = None
_pool_lock = threading.Lock()
_pool_size = 0
_init_failed = False
_warmed = False


def available() -> bool:
    """rapidocr_onnxruntime 与 onnxruntime 均已安装且初始化未失败。"""
    global _init_failed
    if _init_failed:
        return False
    import importlib.util
    return (importlib.util.find_spec("rapidocr_onnxruntime") is not None
            and importlib.util.find_spec("onnxruntime") is not None)


def _pool_capacity() -> int:
    return max(1, min(3, int(getattr(config, "LOCAL_OCR_WORKERS", 2) or 2)))


def _new_engine():
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR()


def _get_pool() -> queue.LifoQueue:
    global _pool, _pool_size
    with _pool_lock:
        if _pool is None:
            _pool = queue.LifoQueue()
            _pool_size = _pool_capacity()
        return _pool


def _borrow_engine():
    """从共享池借出一个 RapidOCR 引擎（支持多线程并行，池上限由 LOCAL_OCR_WORKERS 控制）。"""
    return _EngineContext()


_pool_created: list = []


class _EngineContext:
    def __init__(self):
        self.eng = None
        self.is_new = False

    def __enter__(self):
        global _init_failed
        p = _get_pool()
        try:
            self.eng = p.get_nowait()
            return self.eng
        except queue.Empty:
            pass
        # 在锁外创建新实例，避免慢初始化阻塞其它线程归还；用 None 占位防并发超建
        need_new = False
        with _pool_lock:
            if len(_pool_created) < _pool_size:
                need_new = True
                # 先占位，防超建
                _pool_created.append(None)
        if need_new:
            try:
                eng = _new_engine()
            except Exception:
                with _pool_lock:
                    if None in _pool_created:
                        _pool_created.remove(None)
                _init_failed = True
                raise
            with _pool_lock:
                for i, item in enumerate(_pool_created):
                    if item is None:
                        _pool_created[i] = eng
                        break
            self.eng = eng
            self.is_new = True
            return eng
        try:
            self.eng = p.get(timeout=120)
            return self.eng
        except queue.Empty:
            raise RuntimeError("本地 OCR 引擎池等待超时")

    def __exit__(self, exc_type, exc, tb):
        if self.eng is not None:
            try:
                _get_pool().put_nowait(self.eng)
            except Exception:  # noqa: BLE001
                pass
        return False


def _read_bgr(frame_path: str, max_side: int | None = None):
    """用 numpy 解码本地图片，兼容 Windows 中文路径；按最长边等比缩小。"""
    import cv2
    import numpy as np
    data = np.fromfile(str(Path(frame_path)), dtype=np.uint8)
    if data.size == 0:
        raise ValueError(f"图片文件为空：{frame_path}")
    bgr = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError(f"图片解码失败：{frame_path}")
    limit = max_side or int(getattr(config, "LOCAL_OCR_MAX_SIDE", 1600) or 1600)
    h, w = bgr.shape[:2]
    if max(h, w) > limit:
        scale = float(limit) / float(max(h, w))
        bgr = cv2.resize(bgr, (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                         interpolation=cv2.INTER_AREA)
    return bgr


def local_non_course_reason(text: str) -> str:
    """本地高精度非课程界面特征（只命中高置信模式，宁缺毋滥，避免误杀课件）。

    返回空串表示本地粗筛不判非课程（不代表 100% 相关，相关性交由 VL 或后续规则判断）。
    """
    t = text or ""
    if not t.strip():
        return ""
    # 1. Windows 任务视图 / 多桌面切换
    if ("任务视图" in t and "新建桌面" in t) or (
            "新建桌面" in t and ("桌面 1" in t or "桌面1" in t or "桌面 2" in t) and len(t) < 350):
        return "本地粗筛：多任务切换/虚拟桌面界面"
    # 2. IM 聊天输入框特征（输入框占位词 / 群聊+发送栏）
    chat_cues = ("发送消息", "请输入消息", "发消息给", "搜索群成员")
    if any(c in t for c in chat_cues) and ("Enter" in t or "发送" in t or "群" in t or len(t) < 600):
        return "本地粗筛：即时通讯聊天窗口"
    # 3. 弹幕娱乐页
    if "弹幕" in t and ("点赞" in t or "倍速" in t or "投币" in t) and len(t) < 800:
        return "本地粗筛：视频娱乐/弹幕页面"
    return ""


def char_ngrams(text: str, n: int = 3) -> set[str]:
    s = "".join((text or "").split()).lower()
    if len(s) < n:
        return {s} if s else set()
    return {s[i:i + n] for i in range(len(s) - n + 1)}


def text_jaccard(a: str, b: str) -> float:
    sa, sb = char_ngrams(a), char_ngrams(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


class LocalOCR:
    """BaseOCR 兼容的本地离线 OCR provider（name=local-rapidocr）。"""

    name = _NAME

    def __init__(self, prewarm_on_init: bool = False):
        if prewarm_on_init:
            try:
                prewarm()
            except Exception:  # noqa: BLE001
                pass

    def ocr(self, frame_path: str, kind: str, page_index: int) -> dict:
        if not available():
            return {
                "text": "", "confidence": 0.0, "lines": [],
                "teachingRelevant": None, "category": "",
                "reason": "本地离线 OCR 组件不可用（rapidocr_onnxruntime 未安装或未初始化成功）",
                "provider": _NAME, "ocrEngine": _NAME, "ocrUnavailable": True,
            }
        try:
            bgr = _read_bgr(frame_path)
            with _borrow_engine() as eng:
                res, _elapse = eng(bgr)
            lines = []
            total_chars, weighted = 0, 0.0
            for item in (res or []):
                try:
                    _box, txt, score = item[0], str(item[1]).strip(), float(item[2])
                except (TypeError, ValueError, IndexError):
                    continue
                if not txt:
                    continue
                sc = max(0.0, min(1.0, score))
                lines.append({"text": txt, "conf": round(sc, 3)})
                n = len(txt)
                total_chars += n
                weighted += sc * n
            full_text = "\n".join(x["text"] for x in lines)
            conf = (weighted / total_chars) if total_chars else 0.0
            if kind == "board":
                conf *= 0.82  # 手写板书识别难度更高，保守给出低于幻灯片的置信度
            conf = round(min(0.99, max(0.0, conf)), 3) if total_chars else 0.0
            out = {
                "text": full_text,
                "confidence": conf,
                "lines": lines,
                "teachingRelevant": None,
                "category": "",
                "reason": "本地离线 OCR 识别（未上传云端，未做语义相关性判定）",
                "provider": _NAME,
                "ocrEngine": _NAME,
            }
            why = local_non_course_reason(full_text)
            if why:
                out["teachingRelevant"] = False
                out["reason"] = why
            return out
        except Exception as e:  # noqa: BLE001 —— 单帧识别异常不抛出，诚实标记失败
            return {
                "text": "", "confidence": 0.0, "lines": [],
                "teachingRelevant": None, "category": "",
                "reason": f"本地离线 OCR 本帧失败：{type(e).__name__}: {str(e)[:80]}",
                "provider": _NAME, "ocrEngine": _NAME, "ocrFailed": True,
            }


def prewarm() -> bool:
    """用纯白小图跑一次引擎以触发 ONNX 预热，避免第一帧额外冷启动开销。"""
    global _warmed
    if _warmed:
        return True
    if not available():
        return False
    import numpy as np
    try:
        img = np.full((120, 480, 3), 255, dtype=np.uint8)
        with _borrow_engine() as eng:
            eng(img)
        _warmed = True
        return True
    except Exception:
        return False
