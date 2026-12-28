# -*- coding: utf-8 -*-
"""环境配置：classlens/.env 为唯一环境契约来源（见 .env.example 与 docs/asr-onboarding.md）。

.env 不存在时全部走默认（ASR_PROVIDER=mock）。已存在的系统环境变量优先于 .env。
"""
from __future__ import annotations

import os
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent          # classlens/server
CLASSLENS_ROOT = SERVER_DIR.parent                    # classlens/


def load_dotenv(path: Path | None = None) -> None:
    """极简 .env 解析：KEY=VALUE，支持整行注释与行内 # 注释；不覆盖已有环境变量。"""
    path = path or (CLASSLENS_ROOT / ".env")
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.split("#", 1)[0].strip()  # 行内注释（API key 不含 #）
        if key and key not in os.environ:
            os.environ[key] = val


load_dotenv()


def _get(name: str, default: str = "") -> str:
    # 与 load_dotenv 同口径：剥行内 # 注释（classlens.env 的 FUNASR_MODEL 带注释，
    # 若被朴素注入进环境变量，不剥会把 "paraformer-zh # ..." 整个当模型名 → not registered）
    return os.environ.get(name, default).split("#", 1)[0].strip()


# ASR 三态：mock | cloud | funasr
ASR_PROVIDER = _get("ASR_PROVIDER", "mock").lower()
# 学习闭环 AI 两态：mock（确定性演示模板）| dashscope（qwen-plus，复用 ASR_API_KEY）
AI_PROVIDER = _get("AI_PROVIDER", "mock").lower()
# 视频链 OCR：mock（显式演示文本）| dashscope-vl（qwen3-vl-plus；consent=false 时自动用本地离线 OCR 替代 mock）
# | local-rapidocr（本地离线 OCR，不上传云端）
OCR_PROVIDER = _get("OCR_PROVIDER", "mock").lower()
# dashscope-vl 模型名：本机 key 实测可用 qwen3-vl-plus（qwen-vl-max 返回 404/403 Model not exist/Access denied）
OCR_MODEL = _get("OCR_MODEL", "qwen3-vl-plus")
# 云大纲 provider：默认复用 AI_PROVIDER（mock|dashscope），OUTLINE_PROVIDER 可独立覆盖
OUTLINE_PROVIDER = (_get("OUTLINE_PROVIDER") or AI_PROVIDER).lower()
ASR_API_KEY = _get("ASR_API_KEY")
ASR_MODEL = _get("ASR_MODEL", "paraformer-v2")
ASR_REGION = _get("ASR_REGION", "cn-beijing")
ASR_HOTWORD_VOCAB_ID = _get("ASR_HOTWORD_VOCAB_ID")
FUNASR_DEVICE = _get("FUNASR_DEVICE", "cpu")
FUNASR_MODEL = _get("FUNASR_MODEL", "paraformer-zh")
# funasr 常驻 worker：FUNASR_SERVE=0 可强制回退一次性子进程（排查用）
FUNASR_SERVE = _get("FUNASR_SERVE", "1")
# 后端启动即后台预热常驻 worker（仅 ASR_PROVIDER=funasr 生效）；0 关闭。
# 不预热则首节课付 ~28s 冷启动，叠加推理会顶穿端到端 ≤40s 预算。
FUNASR_PREWARM = _get("FUNASR_PREWARM", "1")
# 单次转写超时（秒）；10 分钟课音频在 CPU 上约 25 s，留足余量
FUNASR_TIMEOUT_S = float(_get("FUNASR_TIMEOUT_S", "1800") or 1800)

SERVER_PORT = int(_get("SERVER_PORT", "8000") or 8000)

# 数据目录（sqlite + 上传文件）；测试可用 CLASSLENS_DATA_DIR 指到临时目录
DATA_DIR = Path(_get("CLASSLENS_DATA_DIR") or (SERVER_DIR / "data"))
UPLOAD_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "classlens.sqlite3"

# FunASR 独立 venv（torch 不进后端 venv）
ASR_VENV_PYTHON = CLASSLENS_ROOT / "asr-venv" / "Scripts" / "python.exe"
FUNASR_WORKER = SERVER_DIR / "funasr_worker.py"
# ModelScope 权重缓存：本机 ~/.cache/modelscope 有 ACL 问题（WinError 5），
# 必须落到工作区。已存在的 MODELSCOPE_CACHE 环境变量优先。
MODELSCOPE_CACHE = Path(_get("MODELSCOPE_CACHE") or (CLASSLENS_ROOT / ".modelscope-cache"))
os.environ.setdefault("MODELSCOPE_CACHE", str(MODELSCOPE_CACHE))

# 任务流水线每阶段停留秒数（让前端轮询能看到 progress 递增；测试可置 0）
STAGE_DELAY = float(_get("CLASSLENS_STAGE_DELAY", "0.2") or 0.2)
# 上传上限（契约 200MB；测试可临时调小）
MAX_UPLOAD_BYTES = int(float(_get("CLASSLENS_MAX_UPLOAD_MB", "200") or 200) * 1024 * 1024)
# 视频上传上限（契约 VIDEO_MAX_MB 默认 500MB；音频/课件仍 200MB）
VIDEO_MAX_UPLOAD_BYTES = int(float(_get("CLASSLENS_VIDEO_MAX_MB", "500") or 500) * 1024 * 1024)

# 视频链产物目录：关键帧（视频即焚后仍保留）与 deck pptx
FRAME_DIR = DATA_DIR / "frames"
DECK_DIR = DATA_DIR / "decks"
# 资源库 v2（2026-12-22）：用户上传资料目录与单文件上限（默认 20MB）
RESOURCE_DIR = DATA_DIR / "resources"
RESOURCE_MAX_UPLOAD_BYTES = int(float(_get("CLASSLENS_RESOURCE_MAX_MB", "20") or 20) * 1024 * 1024)
RESOURCE_ALLOWED_EXTS = (".pdf", ".ppt", ".pptx", ".doc", ".docx", ".md", ".txt", ".png", ".jpg", ".jpeg", ".webp")
# 切帧参数（proposal §4）：场景切点阈值 / 帧帽 / dhash 尺寸与汉明距离帽
SCENE_THRESHOLD = float(_get("CLASSLENS_SCENE_THRESHOLD", "0.25") or 0.25)
FRAME_CAP = int(_get("CLASSLENS_FRAME_CAP", "40") or 40)
# 画面质检：低于该教学相关度的帧不进入课件/PPT（0~1；dashscope-vl 视觉判定）
FRAME_RELEVANCE_MIN = float(_get("CLASSLENS_FRAME_RELEVANCE_MIN", "0.55") or 0.55)
# 画面质检后：原始停留时长低于该阈值的瞬态画面（快速切窗/加载闪屏）并入相邻教学画面
FRAME_MIN_MS = int(_get("CLASSLENS_FRAME_MIN_MS", "1200") or 1200)
# P1 两级 OCR：本地离线 RapidOCR 粗筛 + 规范页精细云 VL（仅在 consentCloud=true 且有 key 时调云）
TWO_STAGE_OCR = _get("TWO_STAGE_OCR", "1").strip().lower() in ("1", "true", "yes", "on")
LOCAL_OCR_WORKERS = int(_get("LOCAL_OCR_WORKERS", "2") or 2)
LOCAL_OCR_MAX_SIDE = int(_get("LOCAL_OCR_MAX_SIDE", "1600") or 1600)
# 云视觉 VL 图片瘦身：最长边压到该像素再发 JPEG（避免整屏原图 base64 过大导致超时/慢响应）
VL_IMAGE_MAX_SIDE = int(_get("VL_IMAGE_MAX_SIDE", "1600") or 1600)
VL_OCR_TIMEOUT = float(_get("VL_OCR_TIMEOUT", "45") or 45)
# P2 非课件间隙保护：非教学画面合并时段达到该毫秒数才切为非课件间隙（避免 1s 闪切切碎笔记）
NON_TEACHING_GAP_MIN_MS = int(_get("NON_TEACHING_GAP_MIN_MS", "3000") or 3000)
DHASH_SIZE = 16
DHASH_MAX_DIST = 6

# 云 ASR 轮询超时/间隔（秒）
ASR_POLL_TIMEOUT_S = float(_get("ASR_POLL_TIMEOUT_S", "600") or 600)
ASR_POLL_INTERVAL_S = float(_get("ASR_POLL_INTERVAL_S", "3") or 3)

LOW_CONFIDENCE = 0.6          # 契约：低于该值前端标黄
DEFAULT_GAP_THRESHOLD = 0.35  # 契约 options.gapThreshold 默认（句向量尺度）


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    FRAME_DIR.mkdir(parents=True, exist_ok=True)
    DECK_DIR.mkdir(parents=True, exist_ok=True)
    RESOURCE_DIR.mkdir(parents=True, exist_ok=True)
