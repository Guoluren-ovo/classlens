# -*- coding: utf-8 -*-
"""视频→PPT deck 链（契约 v0.4.0-draft P1，proposal §4）。

三模式 outline：
  - visual-recover      每稳定画面一页（visual/board layout），OCR 行入 bullets；
  - transcript-keypoints 章节＋抽取式关键句（有课件页→section，纯转写→keypoints）；
  - fusion（默认）       章节=画面边界，页内关键句＋帧图；无画面自动降级
                         keypoints＋badge degraded-no-visual。
关键句抽取式打分：课程词表 tf-idf 命中＋段首位置＋问句/低置信/纠错加权＋
时间密度/词面去冗，每章 top-3。maxSlides 帽 24（含封面/目录/结尾）。
云大纲 OUTLINE_PROVIDER 复用 AI_PROVIDER（mock|dashscope qwen-plus），
consentCloud=false 强制 mock；失败 502/failed OUTLINE_FAILED，不静默假成功。
python-pptx 16:9；speaker notes=对应转写原句＋[mm:ss] 时间戳（确定性，不经云）。
诚实徽章：mock-outline / mock-ocr / raster-not-editable / degraded-no-visual /
low-confidence。
"""
from __future__ import annotations

import math
import re
import threading
from pathlib import Path
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import ai, config, storage, study_notes
from .alignment import tokenize

router = APIRouter(prefix="/api/v1")

DECK_MODES = ("visual-recover", "transcript-keypoints", "fusion")
MAX_SLIDES_CAP = 24
PPTX_MIME = ("application/vnd.openxmlformats-officedocument."
             "presentationml.presentation")
_FRAME_ID_RE = re.compile(r"^vp_\d{2,4}$")


def err(status: int, code: str, message: str, **extra):
    from fastapi import HTTPException
    raise HTTPException(status_code=status,
                        detail={"code": code, "message": message, **extra})


class DeckOptions(BaseModel):
    maxSlides: int = 24
    includeBoard: bool = True
    consentCloud: bool = False


class DeckCreateRequest(BaseModel):
    mode: str = "fusion"
    options: DeckOptions = Field(default_factory=DeckOptions)


def _latest_done(conn, lesson_id: str):
    return conn.execute(
        "SELECT * FROM jobs WHERE lesson_id=? AND status='done' "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1", (lesson_id,)).fetchone()


def _deck_view(row: dict) -> dict:
    d = {"deckId": row["deck_id"], "lessonId": row["lesson_id"],
         "mode": row["mode"], "status": row["status"],
         "provider": row["provider"], "createdAt": row["created_at"],
         "finishedAt": row["finished_at"],
         "badges": storage.loads(row["badges_json"], [])}
    if row["status"] == "done":
        if row["outline_json"]:
            d["outline"] = storage.loads(row["outline_json"])
        d["pptxUrl"] = f"/api/v1/decks/{row['deck_id']}/pptx"
        d["slideCount"] = row["slide_count"]
    if row["status"] == "failed" and row["error_json"]:
        d["error"] = storage.loads(row["error_json"])
    return d


def deck_outline_violations(outline: dict, result: dict) -> list[str]:
    """历史已生成 PPT 的封面/页面标题/要点体检：出现材料外实体或术语错配判 stale。
    旧版本生成的 PPT 可能把 LoadRunner 写成 JMeter，读取时必须隐藏，不能继续展示/下载。"""
    if not isinstance(outline, dict):
        return []
    chapters = []
    for sl in outline.get("slides") or []:
        if not isinstance(sl, dict):
            continue
        bullets = sl.get("bullets") or []
        kps = [str(b) for b in bullets] if isinstance(bullets, list) else []
        chapters.append({"title": str(sl.get("title") or ""), "keypoints": kps})
    target = {"title": str(outline.get("title") or ""), "chapters": chapters}
    if not target["title"] and not chapters:
        return []
    return ai.outline_grounding_violations(target, ai.material_text_from_result(result or {}, ""))


def _deck_is_stale(row: dict, result: dict) -> bool:
    if row.get("status") != "done" or not result:
        return False
    outline = storage.loads(row.get("outline_json"), {}) if row.get("outline_json") else {}
    return bool(deck_outline_violations(outline, result))


# ---------- 章节构造 ----------

def _vp_title(vp: dict, index: int) -> str:
    lines = (vp.get("ocrText") or "").splitlines()
    return lines[0] if lines else f"画面 {index}"


def _clean_ocr_for_slide(text: str, limit: int = 12) -> str:
    """给 deck 预览/证据行用的画面文字：清洗掉菜单栏/版本号/路径噪声，限长。"""
    lines = study_notes.clean_ocr_lines(text)[:limit]
    return "\n".join(lines)[:800]


def _visual_chapters(result: dict, include_board: bool,
                     notes_map: dict[int, dict] | None = None):
    """fusion / visual-recover：章节=画面边界；未覆盖句归入时间最近章。

    章节标题优先用逐页学习笔记的知识点（study_notes），无笔记回退（清洗后的）画面首行。"""
    notes_map = notes_map or {}
    all_vps = result.get("visualPages") or []
    pno_by_id = {id(vp): i for i, vp in enumerate(all_vps, 1)}
    vps = [vp for vp in all_vps
           if include_board or vp.get("kind") != "board"]
    sentences = result.get("sentences") or []
    chapters = []
    for i, vp in enumerate(vps, 1):
        pno = pno_by_id.get(id(vp), i)
        note = notes_map.get(pno) or {}
        sents = [s for s in sentences
                 if s["startMs"] < vp["t1Ms"] and s["endMs"] > vp["t0Ms"]]
        title = note.get("knowledgePoint") or study_notes.clean_title(
            _vp_title(vp, i), pno)
        chapters.append({"title": title, "vp": vp, "sentences": sents,
                         "note": note, "pageNo": pno})
    covered = {s["id"] for c in chapters for s in c["sentences"]}
    for s in sentences:
        if s["id"] in covered:
            continue
        if not chapters:
            chapters.append({"title": "课堂要点", "vp": None, "sentences": [],
                             "note": {}, "pageNo": None})
        mid = (s["startMs"] + s["endMs"]) / 2
        best = min(chapters, key=lambda c: abs(
            mid - ((c["vp"]["t0Ms"] + c["vp"]["t1Ms"]) / 2 if c["vp"] else mid)))
        best["sentences"].append(s)
    for c in chapters:
        c["sentences"].sort(key=lambda s: s["startMs"])
    return chapters, bool(vps)


def _transcript_chapters(result: dict, notes_map: dict[int, dict] | None = None):
    """transcript-keypoints：有课件页→按页成章（section）；否则每 6 句一章。"""
    notes_map = notes_map or {}
    sentences = result.get("sentences") or []
    by_id = {s["id"]: s for s in sentences}
    pages = result.get("pages") or []
    chapters = []
    if pages:
        for pg in pages:
            sents = [by_id[q["sentenceId"]] for q in pg.get("quotes", [])
                     if q.get("sentenceId") in by_id]
            pno = pg.get("pageNo")
            note = notes_map.get(int(pno)) if pno is not None else {}
            note = note or {}
            raw_title = pg.get("title") or f"第{pno}页"
            title = note.get("knowledgePoint") or study_notes.clean_title(
                raw_title, int(pno or (len(chapters) + 1)))
            chapters.append({"title": title, "vp": None, "sentences": sents,
                             "from_pages": True, "note": note, "pageNo": pno})
        covered = {s["id"] for c in chapters for s in c["sentences"]}
        rest = [s for s in sentences if s["id"] not in covered]
        if rest:
            chapters.append({"title": "拓展与补充", "vp": None,
                             "sentences": rest, "from_pages": False,
                             "note": {}, "pageNo": None})
        return chapters
    chunks = [sentences[i:i + 6] for i in range(0, len(sentences), 6)] or [[]]
    return [{"title": f"要点 {i} · " + (c[0]["text"][:14] if c else "课堂讲解"),
             "vp": None, "sentences": c, "from_pages": False,
             "note": {}, "pageNo": None}
            for i, c in enumerate(chunks, 1)]


# ---------- 关键句抽取式打分 ----------

def score_keypoints(chapter_sentences: list[dict], all_sentences: list[dict],
                    course_words: list[str], top: int = 3) -> list[dict]:
    """课程词表 tf-idf 命中＋段首位置＋问句/低置信/纠错加权＋去冗，每章 top-3。"""
    if not chapter_sentences:
        return []
    vocab: set[str] = set()
    for w in course_words:
        vocab.update(tokenize(w))
    docs = [set(tokenize(s["text"])) for s in all_sentences] or [set()]
    n = len(docs)
    df: dict[str, int] = {}
    for d in docs:
        for t in d:
            df[t] = df.get(t, 0) + 1

    def weight(t: str) -> float:
        idf = math.log((n + 1) / (df.get(t, 0) + 1)) + 1.0
        return idf * (2.0 if t in vocab else 1.0)

    scored = []
    for pos, s in enumerate(chapter_sentences):
        toks = set(tokenize(s["text"]))
        base = sum(weight(t) for t in toks) / max(1, len(toks))
        bonus = 0.0
        if pos == 0:
            bonus += 0.5
        elif pos == 1:
            bonus += 0.2
        if "？" in s["text"] or "?" in s["text"]:
            bonus += 0.4
        if float(s.get("confidence", 1.0)) < config.LOW_CONFIDENCE:
            bonus += 0.3
        if s.get("corrected"):
            bonus += 0.5
        if len(s["text"]) < 6:
            bonus -= 0.3
        scored.append((base + bonus, pos, s))
    scored.sort(key=lambda x: (-x[0], x[1]))

    picked, picked_toks = [], []
    for _score, _pos, s in scored:
        toks = set(tokenize(s["text"]))
        redundant = False
        for ps, pt in zip(picked, picked_toks):
            jaccard = len(toks & pt) / max(1, len(toks | pt))
            if jaccard > 0.6 or abs(s["startMs"] - ps["startMs"]) < 1500:
                redundant = True  # 词面近重复 / 时间密度过近 → 去冗
                break
        if redundant:
            continue
        picked.append(s)
        picked_toks.append(toks)
        if len(picked) >= top:
            break
    return picked


# ---------- slides 组装 ----------

def _notes_of(sentences: list[dict]) -> list[dict]:
    return [{"sentenceId": s["id"], "text": s["text"], "atMs": s["startMs"]}
            for s in sentences]


def _notes_provider_label(provider: str) -> str:
    return {"dashscope": "AI 提炼（真实模型）",
            "mock": "AI 提炼（演示口径模板）",
            "rule-fallback": "规则模板兜底（AI 不可用）"}.get(provider or "", "")


def assemble_slides(mode: str, result: dict, chapters: list[dict],
                    outline: dict, max_slides: int, include_board: bool,
                    deck_title: str, lesson_id: str,
                    notes_map: dict[int, dict] | None = None,
                    notes_provider: str = "",
                    brief: dict | None = None) -> tuple[list[dict], list[str]]:
    """→ (slides, badges)。封面/目录/结尾固定占 3 页，章节页按预算截断。

    画面页 / 要点页：title=知识点、explanation=讲解、bullets=讲解要点（study_notes 优先）；
    封面=AI 主题标题＋概览；目录=知识点聚合去重（带页码）；speaker notes 原句保留。"""
    notes_map = notes_map or {}
    brief = brief or {}
    budget = max(1, max_slides - 3)
    chapters = chapters[:budget]
    slides: list[dict] = []

    def add(layout: str, title: str, **kw):
        slides.append({"slideId": f"ds_{len(slides) + 1:02d}",
                       "layout": layout, "title": title, **kw})

    mode_label = {"visual-recover": "画面恢复", "transcript-keypoints": "转写要点",
                  "fusion": "融合"}[mode]
    n_visual = sum(1 for c in chapters if c.get("vp") is not None)
    n_sents = len(result.get("sentences") or [])
    dur_ms = int(result.get("durationMs") or 0)
    kp_names = list(dict.fromkeys(c["title"] for c in chapters if c.get("title")))

    # 封面：主题标题（AI 速览 headline 优先）＋结构化标签（不把开发信息堆在封面正文）
    cover_title = str(brief.get("headline") or "").strip() or deck_title
    chips: list[str] = []
    if n_visual:
        chips.append(f"{len(chapters)} 个知识点")
        chips.append(f"{n_visual} 张教学画面")
    else:
        chips.append(f"{len(chapters)} 个知识点")
        chips.append(f"{n_sents} 句转写")
    if dur_ms:
        chips.append(f"时长 {_mmss(dur_ms)}")
    chips.append(f"模式：{mode_label}")
    topic_line = ""
    if kp_names:
        topic_line = "知识脉络：" + " · ".join(kp_names[:6]) + (" 等" if len(kp_names) > 6 else "")
    basis = ""
    if notes_provider:
        basis = ("画面 OCR＋" if n_visual else "课堂转写＋") + _notes_provider_label(notes_provider)
    subtitle = deck_title if deck_title and deck_title != cover_title else ""
    foot_note = " · ".join(x for x in [f"依据：{basis}" if basis else "", f"课时 {lesson_id}"] if x)
    overview = [" · ".join(chips)]
    cover_bullets = list(overview)
    if kp_names:
        cover_bullets.append("知识点：" + " · ".join(kp_names[:5])
                             + (" 等" if len(kp_names) > 5 else ""))
    if basis:
        cover_bullets.append(f"依据：{basis}")
    cover_bullets.append(f"课时 {lesson_id}")
    add("cover", cover_title, bullets=cover_bullets, chips=chips,
        topicLine=topic_line, subtitle=subtitle, footNote=foot_note)

    # 目录：按知识点聚合去重（同名合并页码，最多 12 条＝2 列 × 6 行）
    toc_map: dict[str, list[int]] = {}
    order: list[str] = []
    for c in chapters:
        name = c.get("title") or "课堂要点"
        if name not in toc_map:
            toc_map[name] = []
            order.append(name)
        if c.get("pageNo") is not None:
            toc_map[name].append(int(c["pageNo"]))
    toc_bullets: list[str] = []
    for name in order:
        pnos = toc_map[name]
        if len(pnos) == 1:
            toc_bullets.append(f"{name} · 第 {pnos[0]} 页")
        elif pnos:
            toc_bullets.append(f"{name} · 第 {pnos[0]}–{pnos[-1]} 页")
        else:
            toc_bullets.append(name)
    if len(toc_bullets) > 12:
        toc_bullets = toc_bullets[:11] + [f"…等共 {len(order)} 个知识点"]
    add("toc", "目录", bullets=toc_bullets, tocTotal=len(order))

    end_items: list[dict] = []
    for c in chapters:
        note = c.get("note") or notes_map.get(c.get("pageNo")) or {}
        name = note.get("knowledgePoint") or c.get("title") or ""
        if not name:
            continue
        kps = [str(x).strip() for x in (note.get("keyPoints") or []) if str(x).strip()]
        hint = kps[0] if kps else ""
        if not any(it["title"] == name for it in end_items):
            end_items.append({"title": name, "hint": hint[:44]})
    end_items = end_items[:6]

    for i, c in enumerate(chapters):
        vp = c.get("vp")
        note = c.get("note") or notes_map.get(c.get("pageNo")) or {}
        keypoints = (outline.get("chapters") or [{}])[i].get("keypoints") \
            if i < len(outline.get("chapters") or []) else []
        keypoints = keypoints or []
        notes = _notes_of(c["sentences"])
        kp_title = note.get("knowledgePoint") or c["title"]
        expl = note.get("explanation") or ""
        note_kps = [str(x).strip() for x in (note.get("keyPoints") or [])
                    if str(x).strip()][:5]
        bullets = note_kps or keypoints
        extra = {"knowledgePoint": kp_title}
        if expl:
            extra["explanation"] = expl
        if note.get("deepDive"):
            extra["deepDive"] = note["deepDive"]
        if note.get("pitfalls"):
            extra["pitfalls"] = [str(x).strip() for x in note["pitfalls"]
                                 if str(x).strip()][:2]
        if mode == "visual-recover" and vp is not None:
            if not bullets:
                bullets = study_notes.clean_ocr_lines(vp.get("ocrText") or "")[:4]
            add("visual" if vp["kind"] == "slide" else "board", kp_title,
                bullets=bullets, frameUrl=vp["frameUrl"],
                ocrText=_clean_ocr_for_slide(vp.get("ocrText") or ""),
                ocrConfidence=vp.get("ocrConfidence"),
                timeLabel=f"{_mmss(vp['t0Ms'])}–{_mmss(vp['t1Ms'])}",
                pageNo=c.get("pageNo"), cropped=bool(vp.get("cropped")),
                notes=notes, **extra)
        elif mode == "fusion" and vp is not None:
            add("visual" if vp["kind"] == "slide" else "board", kp_title,
                bullets=bullets, frameUrl=vp["frameUrl"],
                ocrText=_clean_ocr_for_slide(vp.get("ocrText") or ""),
                ocrConfidence=vp.get("ocrConfidence"),
                timeLabel=f"{_mmss(vp['t0Ms'])}–{_mmss(vp['t1Ms'])}",
                pageNo=c.get("pageNo"), cropped=bool(vp.get("cropped")),
                notes=notes, **extra)
        elif mode == "transcript-keypoints" and c.get("from_pages"):
            add("section", kp_title, bullets=bullets, notes=notes, **extra)
        else:
            add("keypoints", kp_title, bullets=bullets, notes=notes, **extra)

    global_points: list[str] = []
    for ch in outline.get("chapters") or []:
        for k in ch.get("keypoints") or []:
            if k not in global_points:
                global_points.append(k)
    end_bullets = [f"回顾：{name}" for name in kp_names[:4]] or global_points[:3] \
        or ["回顾关键结论", "结合时间戳回听原句"]
    add("end", "小结 · 复习清单", bullets=end_bullets, endItems=end_items)

    # 诚实徽章
    badges: list[str] = []
    vps = result.get("visualPages") or []
    if outline.get("_provider") == "mock":
        badges.append("mock-outline")
    if result.get("ocrProvider") == "mock" and vps:
        badges.append("mock-ocr")
    if any(s.get("frameUrl") for s in slides):
        badges.append("raster-not-editable")
    if mode == "fusion" and not vps:
        badges.append("degraded-no-visual")
    low = any(float(vp.get("ocrConfidence") or 1.0) < config.LOW_CONFIDENCE
              for vp in vps)
    low = low or any(float(s.get("confidence", 1.0)) < config.LOW_CONFIDENCE
                     for s in result.get("sentences") or [])
    if low:
        badges.append("low-confidence")
    return slides, list(dict.fromkeys(badges))


# ---------- pptx 构建 ----------

def _mmss(ms: int) -> str:
    return f"{int(ms) // 60000:02d}:{int(ms) // 1000 % 60:02d}"


def _slide_notes_text(sl: dict) -> str:
    """speaker notes：讲解＋要点＋原句（无转写句时给清洗后的画面 OCR 依据行，不再写「无对应转写原句」）。"""
    parts: list[str] = []
    expl = (sl.get("explanation") or "").strip()
    if expl:
        parts.append("【讲解】" + expl)
    kps = [str(x).strip() for x in (sl.get("bullets") or []) if str(x).strip()]
    if sl.get("layout") in ("visual", "board", "section", "keypoints") and kps:
        parts.append("【要点】" + " / ".join(kps[:5]))
    deep = (sl.get("deepDive") or "").strip()
    if deep:
        parts.append("【知识扩展】" + deep)
    pits = [str(x).strip() for x in (sl.get("pitfalls") or []) if str(x).strip()]
    if pits:
        parts.append("【易错提醒】" + " / ".join(pits[:2]))
    notes = sl.get("notes") or []
    if notes:
        parts.append("【课堂原句】")
        parts.extend(f"[{_mmss(n['atMs'])}] {n['text']}" for n in notes)
    elif sl.get("layout") in ("visual", "board"):
        ev = [ln for ln in (sl.get("ocrText") or "").splitlines() if ln.strip()][:4]
        if ev:
            t0 = (sl.get("timeLabel") or "").split("–")[0] or "00:00"
            parts.append("【画面 OCR 依据】")
            parts.extend(f"[{t0}] {ln}" for ln in ev)
    if not parts:
        parts.append("（本页为封面/目录/结束页，无讲解与原句）")
    return "\n".join(parts)


def build_pptx(deck_id: str, deck_title: str, slides: list[dict],
               lesson_id: str) -> Path:
    """16:9 教学演示版式（设计规范借鉴 ppt-master workshop-teaching）：
    一页一知识点；画面裁到教学主区域；左画面卡＋右四段式 AI 深度讲解/讲解要点/知识扩展；
    深墨蓝封面、编号卡片目录、知识清单小结；演讲者备注保留完整讲解与原句/OCR 依据。"""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
    from pptx.oxml.ns import qn
    from pptx.util import Inches, Pt
    from lxml import etree
    from PIL import Image

    FONT = "Microsoft YaHei"
    NAVY = RGBColor(0x0B, 0x1B, 0x3A)
    NAVY_2 = RGBColor(0x14, 0x2B, 0x5C)
    NAVY_3 = RGBColor(0x1B, 0x37, 0x6E)
    NAVY_LINE = RGBColor(0x2E, 0x4E, 0x8A)
    BLUE = RGBColor(0x24, 0x56, 0xE6)
    BLUE_SOFT = RGBColor(0xE8, 0xEE, 0xFF)
    SKY = RGBColor(0x3B, 0x82, 0xF6)
    GREEN = RGBColor(0x0E, 0x9F, 0x6E)
    ORANGE = RGBColor(0xD9, 0x77, 0x06)
    ORANGE_SOFT = RGBColor(0xFE, 0xF3, 0xD7)
    INK = RGBColor(0x0F, 0x17, 0x2A)
    SUB = RGBColor(0x5B, 0x64, 0x72)
    LINE = RGBColor(0xD9, 0xE1, 0xEE)
    BG = RGBColor(0xF4, 0xF7, 0xFC)
    WHITE = RGBColor(0xFF, 0xFF, 0xFF)
    PALE = RGBColor(0xC7, 0xD2, 0xE8)
    DIM = RGBColor(0x8F, 0xA3, 0xC8)

    prs = Presentation()
    prs.slide_width = Inches(13.333)   # 16:9
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    def _font(run, size, bold=False, color=INK, name=FONT):
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.name = name
        run.font.color.rgb = color
        rPr = run._r.get_or_add_rPr()
        ea = rPr.find(qn("a:ea"))
        if ea is None:
            ea = etree.SubElement(rPr, qn("a:ea"))
        ea.set("typeface", name)

    def add_rect(slide, x, y, w, h, fill=None, line=None, radius=None, line_w=0.75):
        shp_type = MSO_SHAPE.ROUNDED_RECTANGLE if radius is not None else MSO_SHAPE.RECTANGLE
        shp = slide.shapes.add_shape(shp_type, Inches(x), Inches(y), Inches(w), Inches(h))
        if radius is not None:
            try:
                shp.adjustments[0] = float(radius)
            except Exception:  # noqa: BLE001
                pass
        if fill is None:
            shp.fill.background()
        else:
            shp.fill.solid()
            shp.fill.fore_color.rgb = fill
        if line is None:
            shp.line.fill.background()
        else:
            shp.line.color.rgb = line
            shp.line.width = Pt(line_w)
        shp.shadow.inherit = False
        return shp

    def add_oval(slide, x, y, d, fill, shape=None):
        shp = slide.shapes.add_shape(shape or MSO_SHAPE.OVAL, Inches(x), Inches(y),
                                     Inches(d), Inches(d))
        shp.fill.solid()
        shp.fill.fore_color.rgb = fill
        shp.line.fill.background()
        shp.shadow.inherit = False
        return shp

    def set_bg(slide, color):
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = color

    def tb(slide, x, y, w, h, anchor=MSO_ANCHOR.TOP):
        box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = box.text_frame
        tf.word_wrap = True
        tf.margin_left = 0
        tf.margin_right = 0
        tf.margin_top = 0
        tf.margin_bottom = 0
        tf.vertical_anchor = anchor
        return tf

    def para(tf, text="", *, size=12, bold=False, color=INK, first=False,
             space_before=0, space_after=3, line_spacing=1.08,
             align=PP_ALIGN.LEFT):
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        p.alignment = align
        p.space_before = Pt(space_before)
        p.space_after = Pt(space_after)
        p.line_spacing = line_spacing
        if text:
            r = p.add_run()
            r.text = text
            _font(r, size, bold, color)
        return p

    def pill(slide, x, y, w, h, text, *, fill, color, size=10, bold=True, line=None):
        shp = add_rect(slide, x, y, w, h, fill=fill, line=line, radius=0.5)
        tf = shp.text_frame
        tf.word_wrap = False
        tf.margin_left = Inches(0.05)
        tf.margin_right = Inches(0.05)
        tf.margin_top = 0
        tf.margin_bottom = 0
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        r = p.add_run()
        r.text = text
        _font(r, size, bold, color)
        return shp

    def footer(slide, idx, total, dark=False):
        c_line = RGBColor(0x24, 0x3A, 0x66) if dark else LINE
        c_txt = DIM if dark else SUB
        add_rect(slide, 0.6, 7.08, 12.133, 0.012, fill=c_line)
        tf1 = tb(slide, 0.6, 7.15, 8.0, 0.24)
        para(tf1, "课镜 ClassLens · AI 课堂笔记", size=8.5, color=c_txt, first=True)
        tf2 = tb(slide, 10.6, 7.15, 2.133, 0.24)
        para(tf2, f"{idx:02d} / {total:02d}", size=8.5, color=c_txt, first=True,
             align=PP_ALIGN.RIGHT)

    def header(slide, title, kicker="", page_pill=""):
        add_rect(slide, 0.62, 0.48, 0.1, 0.78, fill=BLUE, radius=0.35)
        tfk = tb(slide, 0.86, 0.36, 8.5, 0.28)
        para(tfk, kicker or "知识点", size=9.5, bold=True, color=BLUE, first=True)
        tft = tb(slide, 0.86, 0.62, 10.45, 0.66, anchor=MSO_ANCHOR.MIDDLE)
        para(tft, title, size=23, bold=True, color=INK, first=True)
        if page_pill:
            pill(slide, 11.55, 0.52, 1.18, 0.36, page_pill,
                 fill=BLUE_SOFT, color=BLUE, size=10)

    def fit_picture(slide, png_path, x, y, w, h):
        """等比缩放到 (x,y,w,h) 框内居中显示；返回实际 (px, py, pw, ph)。"""
        with Image.open(png_path) as im:
            iw, ih = im.size
        if iw <= 0 or ih <= 0:
            return None
        scale = min(w / iw, h / ih)
        pw, ph = iw * scale, ih * scale
        px = x + (w - pw) / 2
        py = y + (h - ph) / 2
        pic = slide.shapes.add_picture(str(png_path), Inches(px), Inches(py),
                                       Inches(pw), Inches(ph))
        try:
            pic.line.color.rgb = LINE
            pic.line.width = Pt(0.75)
        except Exception:  # noqa: BLE001
            pass
        return px, py, pw, ph

    def clip_text(text, n):
        text = " ".join(str(text or "").split())
        return text if len(text) <= n else text[: n - 1] + "…"

    def split_sections(expl):
        """四段式讲解 → [(段标, 正文, 段色)]；无段标时整行当正文。"""
        colors = {"①": BLUE, "②": SKY, "③": GREEN, "④": ORANGE}
        parts = []
        for raw in str(expl or "").splitlines():
            line = raw.strip()
            if not line:
                continue
            # 兼容模型把 ①②③④ 写在同一行：按段标再切一次
            segs = [s.strip() for s in re.split(r"(?=[①②③④])", line) if s.strip()]
            for seg in segs:
                m = re.match(r"^([①②③④])\s*([^：:]{1,8})[：:]\s*(.*)$", seg)
                if m:
                    mark, label, txt = m.group(1), m.group(2).strip(), m.group(3).strip()
                    parts.append((f"{mark} {label}", txt, colors.get(mark, BLUE)))
                elif parts:
                    prev = parts[-1]
                    parts[-1] = (prev[0], (prev[1] + " " + seg).strip(), prev[2])
                else:
                    parts.append(("", seg, INK))
        return parts

    def put_notes(slide, sl):
        try:
            slide.notes_slide.notes_text_frame.text = _slide_notes_text(sl)
        except Exception:  # noqa: BLE001
            pass

    total = len(slides)
    content_total = sum(1 for s in slides if s.get("layout") in
                        ("visual", "board", "section", "keypoints"))
    content_seen = 0

    for idx, sl in enumerate(slides, 1):
        s = prs.slides.add_slide(blank)
        layout = sl["layout"]
        title = sl.get("title") or ""
        expl = (sl.get("explanation") or "").strip()
        bullets = [str(x) for x in (sl.get("bullets") or []) if str(x).strip()]
        deep = (sl.get("deepDive") or "").strip()
        pitfalls = [str(x).strip() for x in (sl.get("pitfalls") or []) if str(x).strip()]

        if layout == "cover":
            set_bg(s, NAVY)
            add_oval(s, 9.0, -1.9, 6.6, NAVY_2)
            add_oval(s, 10.6, 3.4, 4.9, NAVY_3)
            try:
                add_oval(s, 9.22, 5.35, 1.05, ORANGE, shape=MSO_SHAPE.DONUT)
            except Exception:  # noqa: BLE001
                add_oval(s, 9.22, 5.35, 1.05, ORANGE)
            add_rect(s, 0.8, 6.48, 1.4, 0.05, fill=ORANGE)
            pill(s, 0.8, 0.82, 3.15, 0.4, "课镜 ClassLens · AI 课堂笔记",
                 fill=NAVY_3, color=WHITE, size=10.5, line=NAVY_LINE)
            tsz = 38 if len(title) <= 22 else 33 if len(title) <= 34 else 28
            tft = tb(s, 0.8, 1.62, 8.9, 2.3, anchor=MSO_ANCHOR.BOTTOM)
            para(tft, title, size=tsz, bold=True, color=WHITE, first=True, line_spacing=1.1)
            if sl.get("subtitle"):
                tfs = tb(s, 0.82, 4.06, 8.6, 0.45)
                para(tfs, sl["subtitle"], size=14, color=PALE, first=True)
            chips = sl.get("chips") or []
            cx, cy = 0.8, 4.82
            for ch in chips[:5]:
                w = max(0.95, 0.205 * len(ch) + 0.42)
                if cx + w > 9.45:
                    cx = 0.8
                    cy += 0.52
                pill(s, cx, cy, w, 0.4, ch, fill=NAVY_3, color=WHITE, size=10.5,
                     line=NAVY_LINE)
                cx += w + 0.14
            if sl.get("topicLine"):
                tftl = tb(s, 0.82, 5.74, 9.1, 0.8)
                para(tftl, sl["topicLine"], size=12, color=PALE, first=True, line_spacing=1.25)
            if sl.get("footNote"):
                tff = tb(s, 0.82, 6.84, 9.0, 0.28)
                para(tff, sl["footNote"], size=9, color=DIM, first=True)
            tfr = tb(s, 10.4, 6.84, 2.1, 0.28)
            para(tfr, "CLASS LENS", size=9, bold=True, color=DIM, first=True,
                 align=PP_ALIGN.RIGHT)
            put_notes(s, sl)
            continue

        if layout == "toc":
            set_bg(s, BG)
            add_rect(s, 0.62, 0.5, 0.1, 0.72, fill=BLUE, radius=0.35)
            tfk = tb(s, 0.86, 0.4, 6.0, 0.28)
            para(tfk, "CONTENTS · 课程目录", size=9.5, bold=True, color=BLUE, first=True)
            tft = tb(s, 0.86, 0.66, 5.0, 0.7)
            para(tft, "目录", size=28, bold=True, color=INK, first=True)
            tfr = tb(s, 8.4, 0.9, 4.33, 0.34)
            para(tfr, f"共 {sl.get('tocTotal') or len(bullets)} 个知识点", size=12,
                 color=SUB, first=True, align=PP_ALIGN.RIGHT)
            add_rect(s, 0.6, 1.52, 12.133, 0.012, fill=LINE)
            items = bullets or ["（无知识点）"]
            cell_w, cell_h = 5.86, 0.74
            gap_x, gap_y = 0.41, 0.15
            x0, y0 = 0.6, 1.72
            for i, item in enumerate(items[:12]):
                col, row = i % 2, i // 2
                x = x0 + col * (cell_w + gap_x)
                y = y0 + row * (cell_h + gap_y)
                name, ref = str(item), ""
                mm = re.match(r"^(.*?)\s*·\s*(第\s*[\d–\-]+\s*页)$", str(item))
                if mm:
                    name, ref = mm.group(1).strip(), mm.group(2).strip()
                add_rect(s, x, y, cell_w, cell_h, fill=WHITE, line=LINE, radius=0.12)
                pill(s, x + 0.16, y + 0.16, 0.58, 0.42, f"{i + 1:02d}",
                     fill=BLUE_SOFT, color=BLUE, size=12)
                tf = tb(s, x + 0.9, y + 0.07, cell_w - (1.78 if ref else 1.05),
                        cell_h - 0.14, anchor=MSO_ANCHOR.MIDDLE)
                para(tf, name, size=13.5, bold=True, color=INK, first=True)
                if ref:
                    tr = tb(s, x + cell_w - 1.22, y + 0.07, 1.06, cell_h - 0.14,
                            anchor=MSO_ANCHOR.MIDDLE)
                    para(tr, ref, size=9.5, color=SUB, first=True, align=PP_ALIGN.RIGHT)
            footer(s, idx, total)
            put_notes(s, sl)
            continue

        if layout == "end":
            set_bg(s, NAVY)
            add_oval(s, 10.2, -2.4, 5.8, NAVY_2)
            add_oval(s, -1.8, 5.2, 4.4, NAVY_2)
            add_rect(s, 0.62, 0.56, 0.1, 0.72, fill=ORANGE, radius=0.35)
            tfk = tb(s, 0.88, 0.46, 8.0, 0.28)
            para(tfk, "SUMMARY · 复习清单", size=9.5, bold=True, color=ORANGE, first=True)
            tft = tb(s, 0.88, 0.72, 10.8, 0.7)
            para(tft, title or "小结 · 复习清单", size=28, bold=True, color=WHITE, first=True)
            items = sl.get("endItems") or []
            if items:
                card_w, card_h = 3.92, 1.82
                gx, gy = 0.19, 0.18
                x0, y0 = 0.6, 1.82
                for i, it in enumerate(items[:6]):
                    col, row = i % 3, i // 3
                    x = x0 + col * (card_w + gx)
                    y = y0 + row * (card_h + gy)
                    add_rect(s, x, y, card_w, card_h, fill=NAVY_2,
                             line=RGBColor(0x2A, 0x48, 0x80), radius=0.1)
                    add_rect(s, x, y + 0.18, 0.055, 0.52, fill=SKY)
                    tfn = tb(s, x + 0.22, y + 0.13, 0.8, 0.3)
                    para(tfn, f"{i + 1:02d}", size=11, bold=True, color=SKY, first=True)
                    tfname = tb(s, x + 0.22, y + 0.42, card_w - 0.42, 0.5)
                    para(tfname, clip_text(it.get("title") or "", 20), size=14.5,
                         bold=True, color=WHITE, first=True)
                    if it.get("hint"):
                        tfh = tb(s, x + 0.22, y + 0.96, card_w - 0.42, 0.76)
                        para(tfh, "考点：" + clip_text(it["hint"], 54), size=9.5,
                             color=PALE, first=True, line_spacing=1.15)
                tfe = tb(s, 0.62, 6.42, 12.0, 0.4)
                para(tfe, "复习建议：对照每张知识卡复述「是什么 → 为什么 → 怎么用 → 易错点」，"
                          "再回课时页做一次自测验证。", size=10.5, color=PALE, first=True)
            else:
                tf = tb(s, 0.88, 1.9, 11.4, 4.6)
                for j, b in enumerate(bullets):
                    para(tf, "• " + b, size=16, color=WHITE, first=(j == 0), space_after=10)
            footer(s, idx, total, dark=True)
            put_notes(s, sl)
            continue

        if layout in ("visual", "board"):
            content_seen += 1
            set_bg(s, BG)
            header(s, title, kicker=f"知识点 {content_seen:02d} · AI 深度讲解",
                   page_pill=f"{content_seen:02d} / {content_total:02d}")
            # ---- 左：裁切后的教学画面卡（时间胶囊＋来源） ----
            card_x, card_y, card_w, card_h = 0.6, 1.42, 7.2, 5.5
            add_rect(s, card_x, card_y, card_w, card_h, fill=WHITE, line=LINE, radius=0.06)
            frame_url = sl.get("frameUrl") or ""
            page_id = frame_url.rsplit("/", 1)[-1]
            png = config.FRAME_DIR / lesson_id / f"{page_id}.png"
            pad = 0.16
            img_box = (card_x + pad, card_y + pad, card_w - 2 * pad, card_h - 0.94)
            if _FRAME_ID_RE.match(page_id) and png.is_file():
                fit_picture(s, png, *img_box)
            else:
                tfn = tb(s, *img_box, anchor=MSO_ANCHOR.MIDDLE)
                para(tfn, "（本页画面帧文件缺失，请对照原视频）", size=13, color=SUB,
                     first=True, align=PP_ALIGN.CENTER)
            pill(s, card_x + 0.18, card_y + card_h - 0.58, 1.72, 0.36,
                 "⏱ " + (sl.get("timeLabel") or "--:--"), fill=NAVY, color=WHITE, size=9.5)
            cap_txt = "教学主画面" + (" · 已裁切无关区域" if sl.get("cropped") else "")
            tfc = tb(s, card_x + 2.05, card_y + card_h - 0.54, card_w - 2.25, 0.3,
                     anchor=MSO_ANCHOR.MIDDLE)
            para(tfc, cap_txt, size=9, color=SUB, first=True, align=PP_ALIGN.RIGHT)

            # ---- 右：深度讲解卡（四段式讲解 → 讲解要点 → 知识扩展） ----
            rx, ry, rw, rh = 7.98, 1.42, 4.75, 5.5
            add_rect(s, rx, ry, rw, rh, fill=WHITE, line=LINE, radius=0.06)
            ix, iw = rx + 0.2, rw - 0.4
            tf_lab = tb(s, ix, ry + 0.13, iw, 0.28)
            pp = tf_lab.paragraphs[0]
            r1 = pp.add_run(); r1.text = "◆ AI 深度讲解"; _font(r1, 10, True, BLUE)
            r2 = pp.add_run(); r2.text = "  概念 / 原理 / 用法 / 易错"; _font(r2, 8, False, SUB)
            e_size = 9.6 if len(expl) > 300 else 10.2
            parts = split_sections(expl) if expl else []
            etf = tb(s, ix, ry + 0.45, iw, 2.28)
            if parts:
                for j, (lab, txt, col) in enumerate(parts):
                    pp = etf.paragraphs[0] if j == 0 else etf.add_paragraph()
                    pp.space_after = Pt(2.5)
                    pp.line_spacing = 1.03
                    if lab:
                        rr = pp.add_run(); rr.text = lab + "  "
                        _font(rr, e_size - 0.2, True, col)
                    rr = pp.add_run(); rr.text = txt; _font(rr, e_size, False, INK)
            else:
                para(etf, "（本页暂无 AI 讲解）", size=10, color=SUB, first=True)

            kp_y = ry + 2.8
            add_rect(s, ix, kp_y, iw, 0.012, fill=LINE)
            # 要点自适应：按中英文显示宽度估算行数，优先保留全部 5 条，自动选能完整放进
            # 「要点区」的字号（8.8→8.4→8.0→7.6）；极端内容才降为 4 条，避免压到知识扩展卡。
            kp_all = [clip_text(b, 46) for b in bullets[:5]]

            def _units(txt):
                return sum(1.0 if ord(ch) > 127 else 0.5 for ch in txt)

            def _lines(txt, size):
                cap = max(8.0, (iw * 72 - 10.0) / size)  # 扣掉 "1. " 序号宽度
                return max(1, math.ceil(_units(txt) / cap))

            avail_pt = ((ry + 4.32) - (kp_y + 0.38)) * 72  # 要点区可用高度（pt，至知识扩展卡上沿）
            kp_size, kp_show = 7.6, kp_all[:4]
            picked = False
            for cand_n in (5, 4):
                for cand_size in (8.8, 8.4, 8.0, 7.6):
                    cand = kp_all[:cand_n]
                    if not cand:
                        continue
                    n_lines = sum(_lines(b, cand_size) for b in cand)
                    est_h = n_lines * cand_size * 1.18 * 0.96 + len(cand) * 1.2
                    if est_h <= avail_pt:
                        kp_size, kp_show = cand_size, cand
                        picked = True
                        break
                if picked:
                    break

            tf_lab2 = tb(s, ix, kp_y + 0.08, iw, 0.26)
            p2 = tf_lab2.paragraphs[0]
            rr = p2.add_run(); rr.text = "✓ 讲解要点"; _font(rr, 10, True, GREEN)
            rr = p2.add_run(); rr.text = f"  {len(kp_show)} 条"; _font(rr, 8, False, SUB)
            ktf = tb(s, ix, kp_y + 0.38, iw, 1.2)
            for j, b in enumerate(kp_show):
                pp = ktf.paragraphs[0] if j == 0 else ktf.add_paragraph()
                pp.space_after = Pt(1.5)
                pp.line_spacing = 0.96
                rn = pp.add_run(); rn.text = f"{j + 1}. "; _font(rn, kp_size, True, BLUE)
                rr = pp.add_run(); rr.text = b; _font(rr, kp_size, False, INK)

            dy = ry + 4.32
            deep_txt = clip_text(deep, 210) if deep else ""
            if deep_txt:
                add_rect(s, ix, dy, iw, 1.02, fill=BLUE_SOFT, line=None, radius=0.1)
                tfd = tb(s, ix + 0.12, dy + 0.07, iw - 0.24, 0.9)
                pdd = tfd.paragraphs[0]
                pdd.line_spacing = 1.02
                d_size = 8.2 if len(deep_txt) > 170 else 8.4
                rr = pdd.add_run(); rr.text = "知识扩展  "; _font(rr, 8.8, True, BLUE)
                rr = pdd.add_run(); rr.text = deep_txt; _font(rr, d_size, False, INK)
            elif pitfalls:
                add_rect(s, ix, dy, iw, 1.02, fill=ORANGE_SOFT, line=None, radius=0.1)
                tfd = tb(s, ix + 0.12, dy + 0.07, iw - 0.24, 0.9)
                pdd = tfd.paragraphs[0]
                pdd.line_spacing = 1.02
                rr = pdd.add_run(); rr.text = "易错提醒  "; _font(rr, 8.8, True, ORANGE)
                rr = pdd.add_run()
                rr.text = clip_text("；".join(pitfalls), 120); _font(rr, 8.4, False, INK)

            foot_bits = ["画面帧＋AI 深度讲解 · 非可编辑原 PPT"]
            conf = sl.get("ocrConfidence")
            if conf is not None:
                foot_bits.append(
                    f"OCR {float(conf):.2f}" + ("（低置信）" if float(conf) < 0.6 else ""))
            tff = tb(s, 0.62, 6.94, 7.2, 0.22)
            para(tff, " · ".join(foot_bits), size=8, color=SUB, first=True)
            footer(s, idx, total)
            put_notes(s, sl)
            continue

        # ---- section / keypoints：无画面要点页 ----
        content_seen += 1
        set_bg(s, BG)
        header(s, title, kicker=f"知识点 {content_seen:02d} · AI 深度讲解",
               page_pill=f"{content_seen:02d} / {content_total:02d}")
        lx, ly, lw, lh = 0.6, 1.42, 7.9, 5.5
        add_rect(s, lx, ly, lw, lh, fill=WHITE, line=LINE, radius=0.06)
        etf = tb(s, lx + 0.3, ly + 0.24, lw - 0.6, 4.0)
        parts = split_sections(expl) if expl else []
        if parts:
            for j, (lab, txt, col) in enumerate(parts):
                pp = etf.paragraphs[0] if j == 0 else etf.add_paragraph()
                pp.space_after = Pt(7)
                pp.line_spacing = 1.12
                if lab:
                    rr = pp.add_run(); rr.text = lab + "  "; _font(rr, 12.5, True, col)
                rr = pp.add_run(); rr.text = txt; _font(rr, 12, False, INK)
        else:
            para(etf, "（本页暂无 AI 讲解）", size=12, color=SUB, first=True)
        if deep:
            add_rect(s, lx + 0.3, ly + lh - 1.08, lw - 0.6, 0.88, fill=BLUE_SOFT, radius=0.1)
            tfd = tb(s, lx + 0.44, ly + lh - 1.0, lw - 0.88, 0.74, anchor=MSO_ANCHOR.MIDDLE)
            pdd = tfd.paragraphs[0]
            pdd.line_spacing = 1.05
            rr = pdd.add_run(); rr.text = "知识扩展  "; _font(rr, 10, True, BLUE)
            rr = pdd.add_run(); rr.text = clip_text(deep, 150); _font(rr, 9.5, False, INK)
        rx, ry, rw, rh = 8.68, 1.42, 4.05, 5.5
        add_rect(s, rx, ry, rw, rh, fill=WHITE, line=LINE, radius=0.06)
        tf_lab = tb(s, rx + 0.22, ry + 0.16, rw - 0.44, 0.3)
        pp = tf_lab.paragraphs[0]
        rr = pp.add_run(); rr.text = "✓ 讲解要点"; _font(rr, 10.5, True, GREEN)
        btf = tb(s, rx + 0.22, ry + 0.58, rw - 0.44, 4.7)
        for j, b in enumerate(bullets[:5]):
            pp = btf.paragraphs[0] if j == 0 else btf.add_paragraph()
            pp.space_after = Pt(8)
            pp.line_spacing = 1.08
            rn = pp.add_run(); rn.text = f"{j + 1}. "; _font(rn, 10.5, True, BLUE)
            rr = pp.add_run(); rr.text = b; _font(rr, 10.5, False, INK)
        footer(s, idx, total)
        put_notes(s, sl)

    config.DECK_DIR.mkdir(parents=True, exist_ok=True)
    out = config.DECK_DIR / f"{deck_id}.pptx"
    prs.save(str(out))
    return out

# ---------- 后台构建 ----------

def run_deck(deck_id: str, lesson_id: str, result: dict, mode: str,
             options: dict, provider: str, course_words: list[str],
             deck_title: str):
    """后台线程：building → done/failed。失败错误落 decks.error_json。"""
    try:
        with storage.db() as conn:
            conn.execute("UPDATE decks SET status='building' WHERE deck_id=?",
                         (deck_id,))
        include_board = bool(options.get("includeBoard", True))
        max_slides = min(MAX_SLIDES_CAP, int(options.get("maxSlides", 24)))
        all_sentences = result.get("sentences") or []

        # 逐页学习笔记（知识点/讲解/要点）：与课时页、导出笔记共用同一份缓存；
        # 失败/无笔记时走旧版式兜底（不阻塞 PPT 生成）
        notes_map: dict[int, dict] = {}
        notes_provider = ""
        try:
            notes_view = study_notes.ensure_notes(lesson_id, result)
            notes_provider = notes_view.get("provider") or ""
            notes_map = {int(it["pageNo"]): it for it in (notes_view.get("items") or [])
                         if it.get("pageNo") is not None}
        except Exception:  # noqa: BLE001
            pass
        with storage.db() as conn:
            brief_row = conn.execute(
                "SELECT brief_json FROM lesson_briefs WHERE lesson_id=?",
                (lesson_id,)).fetchone()
        brief = storage.loads(brief_row["brief_json"], {}) if brief_row is not None else {}
        # 封面标题优先取 AI 速览 headline；若旧速览把工具/产品名张冠李戴（如 LoadRunner→JMeter），
        # 直接弃用退回 deck_title，绝不让错误品牌进入 PPT。
        if brief and not ai.brief_is_grounded(
                brief, ai.material_text_from_result(result, deck_title)):
            brief = {}

        if mode == "transcript-keypoints":
            chapters = _transcript_chapters(result, notes_map)
        else:
            chapters, _has_visual = _visual_chapters(result, include_board, notes_map)

        # 每章抽取式 top-3 候选；mock 直接取候选，云从全部原句挑选
        candidates = []
        for c in chapters:
            top = score_keypoints(c["sentences"], all_sentences, course_words)
            if provider == "mock":
                texts = [s["text"] for s in top]
            else:
                texts = [s["text"] for s in c["sentences"][:12]]
            candidates.append({"title": c["title"], "candidates": texts})

        if mode == "visual-recover":
            # 纯画面恢复：确定性组装，不调用大纲模型（provider 恒 mock，诚实）
            outline = {"title": deck_title,
                       "chapters": [{"title": c["title"], "keypoints": []}
                                    for c in chapters]}
        else:
            outline = ai.make_outline(deck_title, candidates, max_keypoints=3,
                                      provider=provider)
            # PPT 大纲事实校验：章节标题/要点出现材料外实体或术语错配 → 弃用模型大纲，
            # 退回由已校验逐页笔记/材料章节标题组成的确定性大纲，错误内容绝不进 PPT
            deck_source = ai.material_text_from_result(result, deck_title)
            bad_outline = ai.outline_grounding_violations(outline, deck_source)
            if bad_outline:
                outline = {"title": deck_title,
                           "chapters": [{"title": c["title"], "keypoints": []}
                                        for c in chapters]}
        outline["_provider"] = provider

        slides, badges = assemble_slides(mode, result, chapters, outline,
                                         max_slides, include_board,
                                         deck_title, lesson_id,
                                         notes_map=notes_map,
                                         notes_provider=notes_provider,
                                         brief=brief)
        outline_public = {"title": outline["title"], "slides": slides}
        pptx_path = build_pptx(deck_id, outline["title"], slides, lesson_id)

        asset_id = storage.new_id("ast")
        with storage.db() as conn:
            conn.execute(
                "INSERT INTO assets(asset_id, lesson_id, kind, filename, size,"
                " mime, duration_ms, page_count, path, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (asset_id, lesson_id, "deck", pptx_path.name,
                 pptx_path.stat().st_size, PPTX_MIME, None, len(slides),
                 str(pptx_path), storage.now_iso()))
            conn.execute(
                "UPDATE decks SET status='done', outline_json=?, pptx_asset_id=?,"
                " slide_count=?, badges_json=?, finished_at=? WHERE deck_id=?",
                (storage.dumps(outline_public), asset_id, len(slides),
                 storage.dumps(badges), storage.now_iso(), deck_id))
    except Exception as e:  # noqa: BLE001 —— 构建级兜底，错误落库可见
        code = "OUTLINE_FAILED" if isinstance(e, ai.AIError) else "DECK_BUILD_FAILED"
        try:
            with storage.db() as conn:
                conn.execute(
                    "UPDATE decks SET status='failed', error_json=?, finished_at=?"
                    " WHERE deck_id=?",
                    (storage.dumps({"code": code, "message": str(e)[:500]}),
                     storage.now_iso(), deck_id))
        except Exception:  # noqa: BLE001
            pass


def start_deck_thread(**kwargs):
    t = threading.Thread(target=run_deck, kwargs=kwargs, daemon=True)
    t.start()
    return t


# ---------- 路由 ----------

@router.post("/lessons/{lessonId}/deck", status_code=202)
def create_deck(lessonId: str, body: DeckCreateRequest):
    if body.mode not in DECK_MODES:
        err(422, "INVALID_REQUEST",
            f"mode 仅支持 {' / '.join(DECK_MODES)}")
    max_slides = body.options.maxSlides
    if max_slides < 4:
        err(422, "INVALID_REQUEST", "options.maxSlides 至少 4（含封面/目录/结尾）")
    max_slides = min(MAX_SLIDES_CAP, max_slides)
    with storage.db() as conn:
        if conn.execute("SELECT 1 FROM lessons WHERE lesson_id=?",
                        (lessonId,)).fetchone() is None:
            err(404, "LESSON_NOT_FOUND", f"课时 {lessonId} 不存在")
        done = _latest_done(conn, lessonId)
        if done is None:
            err(409, "NO_RESULT", f"课时 {lessonId} 暂无已完成结果，无法生成 PPT")
        result = storage.loads(done["result_json"])
        vps = result.get("visualPages") or []
        if body.mode == "visual-recover":
            usable = [vp for vp in vps
                      if body.options.includeBoard or vp.get("kind") != "board"]
            if not usable:
                err(422, "NO_VISUAL_SLIDES",
                    "该课时结果无可用稳定画面（visualPages 为空），无法画面恢复")
        consent = bool(body.options.consentCloud)
        if body.mode == "visual-recover" or not consent:
            provider = "mock"   # 同意门：consentCloud=false 云自动降级 mock
        else:
            provider = (config.OUTLINE_PROVIDER or "mock").lower()
            if provider not in ("mock", "dashscope"):
                err(502, "OUTLINE_FAILED",
                    f"未知 OUTLINE_PROVIDER={provider}（可选 mock|dashscope）")
        title_row = conn.execute("SELECT title FROM lessons_meta WHERE lesson_id=?",
                                 (lessonId,)).fetchone()
        deck_title = (title_row["title"] if title_row and title_row["title"]
                      else f"课堂回放 · {lessonId}")
        course_words = [r["word"] for r in conn.execute(
            "SELECT word FROM wordlist WHERE course_id=?",
            (done["course_id"],)).fetchall()] if done["course_id"] else []
        deck_id = storage.new_id("dek")
        conn.execute(
            "INSERT INTO decks(deck_id, lesson_id, mode, status, provider,"
            " badges_json, created_at) VALUES (?,?,?,?,?,?,?)",
            (deck_id, lessonId, body.mode, "queued", provider, "[]",
             storage.now_iso()))
        row = storage.row_to_dict(conn.execute(
            "SELECT * FROM decks WHERE deck_id=?", (deck_id,)).fetchone())
    start_deck_thread(deck_id=deck_id, lesson_id=lessonId, result=result,
                      mode=body.mode,
                      options={**body.options.model_dump(), "maxSlides": max_slides},
                      provider=provider, course_words=course_words,
                      deck_title=deck_title)
    return _deck_view(row)


@router.get("/decks/{deckId}")
def get_deck(deckId: str):
    with storage.db() as conn:
        row = storage.row_to_dict(conn.execute(
            "SELECT * FROM decks WHERE deck_id=?", (deckId,)).fetchone())
        job = _latest_done(conn, row["lesson_id"]) if row else None
    if row is None:
        err(404, "DECK_NOT_FOUND", f"deck {deckId} 不存在")
    result = storage.loads(job["result_json"], {}) if job is not None else {}
    if _deck_is_stale(row, result):
        err(409, "DECK_STALE", "该 PPT 由旧版生成且与当前课时事实不符，请重新生成")
    return _deck_view(row)


@router.get("/decks/{deckId}/pptx")
def get_deck_pptx(deckId: str):
    with storage.db() as conn:
        row = storage.row_to_dict(conn.execute(
            "SELECT * FROM decks WHERE deck_id=?", (deckId,)).fetchone())
        if row is None:
            err(404, "DECK_NOT_FOUND", f"deck {deckId} 不存在")
        job = _latest_done(conn, row["lesson_id"])
        result = storage.loads(job["result_json"], {}) if job is not None else {}
        if _deck_is_stale(row, result):
            err(409, "DECK_STALE", "该 PPT 由旧版生成且与当前课时事实不符，请重新生成")
        if row["status"] != "done":
            err(409, "DECK_NOT_READY",
                f"deck {deckId} 尚未完成（status={row['status']}），请稍后重试")
        asset = conn.execute("SELECT * FROM assets WHERE asset_id=?",
                             (row["pptx_asset_id"],)).fetchone()
    path = Path(asset["path"]) if asset else None
    if path is None or not path.is_file():
        err(404, "DECK_NOT_FOUND", "pptx 文件不存在（可能已被清理）")
    data = path.read_bytes()
    return Response(content=data, status_code=200, media_type=PPTX_MIME,
                    headers={
                        "Content-Disposition":
                            f'attachment; filename="{deckId}.pptx"',
                        "Content-Length": str(len(data))})


@router.get("/lessons/{lessonId}/decks")
def list_decks(lessonId: str):
    with storage.db() as conn:
        if conn.execute("SELECT 1 FROM lessons WHERE lesson_id=?",
                        (lessonId,)).fetchone() is None:
            err(404, "LESSON_NOT_FOUND", f"课时 {lessonId} 不存在")
        rows = [storage.row_to_dict(r) for r in conn.execute(
            "SELECT * FROM decks WHERE lesson_id=? "
            "ORDER BY created_at DESC, rowid DESC", (lessonId,)).fetchall()]
        job = _latest_done(conn, lessonId)
        result = storage.loads(job["result_json"], {}) if job is not None else {}
    # 旧版生成的事实错配 PPT（如 LoadRunner 课封面写成 JMeter）不再返回给前端
    rows = [r for r in rows if not _deck_is_stale(r, result)]
    return {"items": [_deck_view(r) for r in rows]}