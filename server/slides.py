# -*- coding: utf-8 -*-
"""课件解析与音频时长估算。

课件 → [{pageNo,title,text}]（与 spike sample/slides_pages.json 同构）：
  - .json  直接就是页数组（联调/冒烟首选）
  - .txt   按换页符 \\f 或独占一行的 --- 分页，首行为标题
  - .pdf   pypdf 逐页抽文本（可选依赖，缺失时明确报错）
  - .pptx  python-pptx 逐页抽文本（可选依赖，缺失时明确报错）
  - 图片   每张图一页；无 OCR（契约外功能不做），text 为空 → 对齐全 gap，
           仅转写分段。文档注明该限制。
音频时长：wav 用标准库 wave 精确读取；mp3/m4a 按 128kbps 估算（文档注明）。
"""
from __future__ import annotations

import json
import re
import wave
from pathlib import Path

AUDIO_EXTS = {".mp3", ".wav", ".m4a"}
SLIDE_EXTS = {".pdf", ".pptx", ".json", ".txt", ".jpg", ".jpeg", ".png"}
AUDIO_MIME = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4"}
SLIDE_MIME = {
    ".pdf": "application/pdf",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".json": "application/json", ".txt": "text/plain",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
}


class SlideParseError(ValueError):
    pass


def audio_duration_ms(path: Path) -> int:
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as w:
                return int(w.getnframes() * 1000 / w.getframerate())
        except (wave.Error, EOFError):
            pass  # 非标准 wav 落到估算
    # mp3/m4a 无解码器：按 128kbps 估算（size 字节 × 8 / 128000 bit/s）
    return int(path.stat().st_size * 8 / 128)


def _first_line_title(text: str, fallback: str) -> str:
    for line in text.splitlines():
        line = line.strip()
        if line:
            return line[:60]
    return fallback


def parse_slides(path: Path) -> list[dict]:
    ext = path.suffix.lower()
    if ext == ".json":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise SlideParseError(f"课件 JSON 解析失败: {e}")
        if not isinstance(data, list) or not data:
            raise SlideParseError("课件 JSON 应为非空数组 [{pageNo,title,text}]")
        pages = []
        for i, p in enumerate(data, 1):
            if not isinstance(p, dict):
                raise SlideParseError("课件 JSON 元素应为对象 {pageNo,title,text}")
            pages.append({"pageNo": int(p.get("pageNo", i)),
                          "title": str(p.get("title", "")),
                          "text": str(p.get("text", ""))})
        return pages
    if ext == ".txt":
        text = path.read_text(encoding="utf-8")
        chunks = re.split(r"\f|^---\s*$", text, flags=re.M)
        pages = []
        for i, chunk in enumerate(c for c in chunks if c.strip()):
            pages.append({"pageNo": i + 1,
                          "title": _first_line_title(chunk, f"第{i + 1}页"),
                          "text": chunk.strip()})
        if not pages:
            raise SlideParseError("TXT 课件为空")
        return pages
    if ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError:
            raise SlideParseError("PDF 解析需要 pypdf（当前环境未安装）；请改用 JSON/TXT 课件")
        reader = PdfReader(str(path))
        pages = []
        for i, page in enumerate(reader.pages, 1):
            text = (page.extract_text() or "").strip()
            pages.append({"pageNo": i, "title": _first_line_title(text, f"第{i}页"),
                          "text": text})
        if not pages:
            raise SlideParseError("PDF 无页面")
        return pages
    if ext == ".pptx":
        try:
            from pptx import Presentation
        except ImportError:
            raise SlideParseError("PPTX 解析需要 python-pptx（当前环境未安装）；请改用 JSON/TXT 课件")
        prs = Presentation(str(path))
        pages = []
        for i, slide in enumerate(prs.slides, 1):
            texts = []
            title = ""
            for shape in slide.shapes:
                if shape.has_text_frame:
                    t = shape.text_frame.text.strip()
                    if t:
                        texts.append(t)
                        if not title and shape == slide.shapes.title:
                            title = t.splitlines()[0][:60]
            body = "\n".join(texts)
            pages.append({"pageNo": i, "title": title or f"第{i}页", "text": body})
        if not pages:
            raise SlideParseError("PPTX 无幻灯片")
        return pages
    if ext in (".jpg", ".jpeg", ".png"):
        # 图片课件：每张一页，无 OCR（契约外功能不做）；text 为空 → 对齐归 gap
        return [{"pageNo": 1, "title": path.stem, "text": ""}]
    raise SlideParseError(f"不支持的课件格式: {ext}")