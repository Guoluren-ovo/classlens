"""AI 无处不在 · 逐页学习笔记（知识点 / 深度讲解 / 要点 / 知识扩展 / 易错点）

把每一张课件页 / 画面帧变成结构化学习笔记，课时页卡、PPT 生成、导出 Markdown 共用同一份：

    {"pageNo": 1, "knowledgePoint": "≤24字知识点",
     "explanation": "① 概念：…\\n② 原理：…\\n③ 用法：…\\n④ 易错：…（250~380字）",
     "keyPoints": ["要点1（4~5条，完整句子）", ...],
     "deepDive": "知识扩展 120~220 字", "pitfalls": ["易错点1", ...],
     "source": "ocr|sentence|mixed|none"}

- 素材：优先画面 OCR 行（清洗掉菜单栏/版本号/路径/跨页重复的窗口标题），
  无画面时用页面要点 / 转写原句（音频课时同样有知识点与讲解）。
- 生成：AI_PROVIDER=dashscope → qwen-plus 分批 JSON（失败回退规则模板，provider=rule-fallback
  诚实标注，不冒充真模型）；mock → 确定性模板（provider=mock）。
- 缓存：lesson_study_notes 表；notes 版本写入 job_id 缓存键（v2 起旧缓存自动失效重新生成）。
"""
from __future__ import annotations

import re
import threading

from . import ai as ai_mod
from . import config, grounding as ground, storage

RULE_PROVIDER = "rule-fallback"
MAX_LINES_PER_PAGE = 18
# 笔记结构版本 + grounding 版本 + 材料指纹一起写入缓存键：结构/校验升级或材料变化都会自动重生成
NOTES_VERSION = "v5"
EXPL_MAX = 460       # 四段式讲解上限（约 250~380 字 + 4 个段标）
DEEP_MAX = 260       # 知识扩展上限（120~220 字）
KP_MAX = 24          # 知识点标题
KEYPOINT_MAX = 46    # 单条要点上限（写完一个完整可复习的句子，避免过早截断）
PITFALL_MAX = 60
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


# ---------- 文本清洗 ----------

_MENU_KEY_RE = re.compile(r"\([A-Za-z]\)")
_SINGLE_MENU_RE = re.compile(r"^[\u4e00-\u9fffA-Za-z]{2,6}\([A-Za-z]\)$")
_PURE_SYM_RE = re.compile(r"^[\d\s.\-–—_:：/%()+×xX*#|,，、·\[\]]+$")
_VERSION_RE = re.compile(r"^(?:v|V|版本\s*)?\d+(?:\.\d+){1,4}$")
_TIME_RE = re.compile(r"^(?:\d{1,2}:\d{2}(?::\d{2})?|\d{4}/\d{1,2}/\d{1,2}(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?)$")
_PATHISH_RE = re.compile(r"(reports/|\.(?:md|py|js|json|log|txt|png|jpg)\b|^[A-Za-z]:\\|^/(?:[\w.-]+/)+[\w.-]+$)")
_NOISE_WORDS = (
    "内容由 AI 生成", "内容由AI生成", "请核实重要信息", "查看日志", "重启升级",
    "新版本就绪", "更新日志", "今日可领", "在此键入进行搜索", "行 68 列", "默认权限",
)


def _norm_line(raw: str) -> str:
    return " ".join(str(raw or "").replace("\u3000", " ").split())


def clean_ocr_lines(text: str) -> list[str]:
    """OCR 文本 → 候选内容行（去掉界面噪声：菜单栏/版本号/纯符号/路径/过短碎片/重复行）。"""
    out: list[str] = []
    seen: set[str] = set()
    for raw in str(text or "").splitlines():
        line = _norm_line(raw)
        if not line or line in seen:
            continue
        if len(_MENU_KEY_RE.findall(line)) >= 2:
            continue  # 「文件(F) 编辑(E) 查看(V)…」整条菜单栏
        if _SINGLE_MENU_RE.match(line):
            continue
        if _PURE_SYM_RE.match(line) or _VERSION_RE.match(line) or _TIME_RE.match(line):
            continue
        if _PATHISH_RE.search(line):
            continue
        if any(w in line for w in _NOISE_WORDS):
            continue
        if len(line) < 4:
            continue  # 「操作」「项目」「更多」等 <4 字碎片
        seen.add(line)
        out.append(line)
    return out


def clean_title(raw_title: str, page_no: int = 1, max_len: int = 18) -> str:
    """页标题 → 可读短标题（取窗口标题首个短段；空则「画面 N」）。"""
    raw = _norm_line(raw_title)
    if not raw:
        return f"画面 {page_no}"
    parts = [p.strip() for p in re.split(r"\s[-–—|]\s", raw) if p.strip()]
    for p in parts:
        if 2 <= len(p) <= max_len:
            return p
    if parts:
        return parts[0][:max_len]
    return raw[:max_len]


def _clip(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def _clip_kp(text: str, n: int = KP_MAX) -> str:
    """知识点标题智能截断：超长时不在括号内/英文单词中间硬切，尽量保留完整术语。"""
    s = str(text or "").strip()
    if len(s) <= n:
        return s
    cut = s[: n - 1]
    for op, cl in (("（", "）"), ("(", ")")):
        if cut.count(op) > cut.count(cl) and op in cut:
            cut = cut[: cut.rfind(op)]
    cut = re.sub(r"[A-Za-z0-9_.]{1,6}$", "", cut)  # 去掉被切掉一半的英文单词/文件名
    cut = cut.rstrip(" ·-—:：，,、/（(《")
    return (cut or s[: n - 1]) + "…"


def _pick_lines(lines: list[str], keywords: list[str] | None = None,
                limit: int = 3) -> list[str]:
    """从清洗后的行里挑信息量最高的若干行（规则模板用；真模型看到的是全部清洗行）。"""
    kws = [k for k in (keywords or []) if k]
    scored: list[tuple[float, int, str]] = []
    for idx, line in enumerate(lines):
        s = 0.0
        n = len(line)
        if 8 <= n <= 60:
            s += 1.0
        elif n > 60:
            s += 0.6
        if _CJK_RE.search(line):
            s += 1.0
        if re.search(r"(web_\w+|lr_\w+|Action\.c|协议|录制|回放|事务|参数|正则|断言|脚本|测试)", line, re.I):
            s += 1.2
        if any(k and k in line for k in kws):
            s += 1.0
        if _CJK_RE.search(line) and not re.search(r"[，。；：,.()（）A-Za-z0-9]", line):
            s -= 0.8  # 纯中文短标签（侧栏/按钮文字）
        if n <= 5:
            s -= 1.0
        scored.append((s, idx, line))
    top = sorted(scored, key=lambda x: (-x[0], x[1]))[:limit]
    return [line for _, _, line in sorted(top, key=lambda x: x[1])]


# ---------- 规则模板（mock / 兜底） ----------

def rule_note(page: dict) -> dict:
    """确定性规则模板（mock / 兜底）：每页都有知识点 + 四段式讲解 + 4~5 条要点 + 扩展 + 易错。"""
    pno = int(page.get("pageNo") or 1)
    lines = [str(x).strip() for x in (page.get("lines") or []) if str(x).strip()]
    points = [str(x).strip() for x in (page.get("points") or []) if str(x).strip()]
    sents = [str(x).strip() for x in (page.get("sentences") or []) if str(x).strip()]
    kp = _clip(clean_title(page.get("title") or f"画面 {pno}", pno, KP_MAX), KP_MAX)
    if lines:
        material = _pick_lines(lines, page.get("keywords") or [], limit=5)
        source = "ocr"
    elif points or sents:
        material = (points or sents)[:4]
        source = "sentence" if sents else "ocr"
    else:
        material = []
        source = "none"
    if material:
        m = [x.rstrip("。；;，,.") for x in material]
        first = m[0]
        second = m[1] if len(m) > 1 else ""
        third = m[2] if len(m) > 2 else ""
        expl = (
            f"① 概念：本页围绕「{kp}」展开，画面给出的关键信息是：{first}。\n"
            f"② 原理：{('进一步看，' + second + '。') if second else '要理解这一页，需要抓住它与前后步骤的衔接关系，明确输入、处理与输出。'}"
            f"这类内容通常决定后续步骤能否正确执行，是本节的基础环节。\n"
            f"③ 用法：{('结合画面线索动手时，重点关注：' + third + '。') if third else ('对照画面中的“' + kp + '”逐项核对操作对象、参数与执行顺序。')}"
            f"建议边看边在自己的环境里复现一遍，并记录每一步的预期结果。\n"
            f"④ 易错：留意函数名/参数大小写、调用顺序与界面中的实际取值；不要让菜单栏、窗口标题等界面噪声干扰判断，"
            f"改动后及时回放或自测验证。"
        )
        kps = [_clip(f"{kp}：{x}" if len(x) < 12 else x, KEYPOINT_MAX) for x in m[:4]]
    else:
        expl = (
            f"① 概念：本页围绕「{kp}」展开，但画面未识别出可用文字，建议结合原视频核对。\n"
            "② 原理：没有文字线索时，优先从前后页的上下文推断这一页在流程中的位置与作用。\n"
            "③ 用法：回到原视频对应时间段重看，并对照课件的整体目录定位知识点。\n"
            "④ 易错：不要凭猜测补全画面内容，以老师讲解和原视频为准。"
        )
        kps = []
    defaults = [
        f"理解「{kp}」的核心定义与作用",
        "按画面步骤核对操作顺序与参数",
        "动手复现一遍并检查运行结果",
        "整理易错点并结合原视频复盘",
    ]
    for d in defaults:
        if len(kps) >= 4:
            break
        kps.append(_clip(d, KEYPOINT_MAX))
    kps = kps[:5]
    deep = _clip(
        f"「{kp}」是本节的核心知识点之一。把本页与相邻页连起来看，可以形成“{kp} → 后续步骤”的完整链路；"
        f"复习时尝试不看笔记复述它的作用、操作步骤与常见错误，再回到课时页做一次自测，效果更好。"
        f"真实项目或考试中也常以“给出一段操作/代码，判断哪里会出错、如何修正”的方式考查这一知识点。",
        DEEP_MAX)
    pitfalls = [
        _clip(f"混淆「{kp}」中的关键参数、名称大小写或调用顺序", PITFALL_MAX),
        "只看不练：没有动手复现或回放验证，容易遗漏隐含前置条件",
    ]
    return {
        "pageNo": pno,
        "knowledgePoint": kp,
        "explanation": _clip(expl, EXPL_MAX),
        "keyPoints": kps,
        "deepDive": deep,
        "pitfalls": pitfalls,
        "source": source,
    }


# ---------- 上下文装配 ----------

def build_payload(result: dict, *, title: str = "", headline: str = "",
                  keywords: list[str] | None = None) -> dict:
    """LessonResult → 逐页笔记素材（清洗 OCR 行 + 跨页重复行剔除 + 要点/原句）。"""
    pages = sorted((result or {}).get("pages") or [],
                   key=lambda p: int(p.get("pageNo") or 0))
    vps = (result or {}).get("visualPages") or []
    sentences = (result or {}).get("sentences") or []

    raw_per_page: list[list[str]] = []
    for i, p in enumerate(pages):
        vp = vps[i] if i < len(vps) else None
        ocr_text = (vp or {}).get("ocrText") or ""
        raw_per_page.append(clean_ocr_lines(ocr_text) if ocr_text else [])

    # 跨页重复行（窗口标题 / 菜单栏 / 标签页）在 ≥2 页出现 → 视为界面噪声剔除
    line_pages: dict[str, int] = {}
    for lines in raw_per_page:
        for ln in set(lines):
            line_pages[ln] = line_pages.get(ln, 0) + 1
    total_pages = max(1, len(pages))

    out_pages: list[dict] = []
    for i, p in enumerate(pages):
        vp = vps[i] if i < len(vps) else None
        pno = int(p.get("pageNo") or (i + 1))
        lines = [ln for ln in raw_per_page[i]
                 if total_pages == 1 or line_pages.get(ln, 0) < 2]
        # 整页都是重复行（如全是窗口标题/菜单栏）→ 保留前几行，避免该页没有素材
        if raw_per_page[i] and not lines:
            lines = raw_per_page[i][:4]
        sents = [s for s in sentences
                 if s.get("pageNo") == pno and str(s.get("text") or "").strip()]
        point_texts = []
        for pt in (p.get("points") or []):
            txt = pt.get("text") if isinstance(pt, dict) else str(pt)
            if str(txt or "").strip():
                point_texts.append(str(txt).strip())
        raw_title = (p.get("title") or "").strip()
        if not raw_title and (vp or {}).get("ocrText"):
            first = str((vp or {}).get("ocrText") or "").splitlines()
            raw_title = first[0] if first else ""
        out_pages.append({
            "pageNo": pno,
            "kind": (vp or {}).get("kind") or "slide",
            "startMs": int(p.get("startMs") or 0),
            "endMs": int(p.get("endMs") or 0),
            "title": clean_title(raw_title, pno),
            "lines": [_clip(ln, 70) for ln in lines[:MAX_LINES_PER_PAGE]],
            "points": [_clip(x, 70) for x in point_texts[:5]],
            "sentences": [_clip(str(s.get("text") or ""), 80) for s in sents[:4]],
        })
    return {
        "title": title or "",
        "headline": headline or "",
        "keywords": [str(k) for k in (keywords or []) if str(k).strip()][:5],
        "pages": out_pages,
    }


# ---------- 缓存与生成 ----------

_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(lesson_id: str) -> threading.Lock:
    with _LOCKS_GUARD:
        lk = _LOCKS.get(lesson_id)
        if lk is None:
            lk = threading.Lock()
            _LOCKS[lesson_id] = lk
        return lk


def _view(lesson_id: str, provider: str, generated_at: str, items: list[dict]) -> dict:
    return {"lessonId": lesson_id, "provider": provider,
            "generatedAt": generated_at, "items": items}


def _fmt_expl(text: str) -> str:
    """四段式讲解规整：模型偶尔把 ①②③④ 写在同一行或输出字面量 \\n → 强制断行。"""
    t = str(text or "").strip()
    t = t.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\r\n", "\n")
    t = re.sub(r"[ \t\u3000]*(?=[②③④])", "\n", t)
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    return "\n".join(lines)


def _clip_expl(text: str, limit: int = EXPL_MAX) -> str:
    """四段式讲解裁剪：超长时按四段均分预算（每段截断加 …），保证 ④ 易错段不被整段截掉。"""
    t = _fmt_expl(text)
    if len(t) <= limit:
        return t
    lines = t.splitlines()
    if len(lines) == 4:
        per = max(60, (limit - 8) // 4)
        out = []
        for ln in lines:
            out.append(ln if len(ln) <= per else ln[: per - 1].rstrip() + "…")
        return "\n".join(out)[:limit]
    return _clip(t, limit)


def _merge(ai_items: list[dict], fallback: list[dict]) -> list[dict]:
    """AI 返回按 pageNo 合并；缺页/非法项用规则模板补齐（每页必有完整深度笔记）。"""
    by_no: dict[int, dict] = {}
    for it in ai_items or []:
        if isinstance(it, dict) and it.get("pageNo") is not None:
            try:
                by_no[int(it["pageNo"])] = it
            except (TypeError, ValueError):
                continue
    out: list[dict] = []
    for fb in fallback:
        it = by_no.get(fb["pageNo"])
        if it is None:
            out.append(fb)
            continue
        expl = _fmt_expl(str(it.get("explanation") or ""))
        if len(expl) < 40:  # 过短/空 → 视为无效，用规则模板
            expl = fb["explanation"]
        kps = [_clip(str(x).strip(), KEYPOINT_MAX) for x in (it.get("keyPoints") or [])
               if isinstance(x, str) and str(x).strip()][:5]
        # 至少 4 条：不足用规则模板/默认补
        fill = list(kps)
        for cand in list(fb.get("keyPoints") or []) + list(kps):
            if len(fill) >= 4:
                break
            if cand not in fill:
                fill.append(cand)
        while len(fill) < 4:
            fill.append(fb["knowledgePoint"])
        deep = str(it.get("deepDive") or "").strip()
        if len(deep) < 30:
            deep = fb.get("deepDive") or ""
        raw_pit = it.get("pitfalls")
        pits = [_clip(str(x).strip(), PITFALL_MAX) for x in (raw_pit or [])
                if isinstance(x, str) and str(x).strip()][:2] if isinstance(raw_pit, list) else []
        if not pits:
            pits = list(fb.get("pitfalls") or [])
        out.append({
            "pageNo": fb["pageNo"],
            "knowledgePoint": _clip_kp(str(it.get("knowledgePoint") or fb["knowledgePoint"]).strip(), KP_MAX),
            "explanation": _clip_expl(expl, EXPL_MAX),
            "keyPoints": fill[:5],
            "deepDive": _clip(deep, DEEP_MAX),
            "pitfalls": pits,
            "source": fb["source"],
        })
    return out


def ensure_notes(lesson_id: str, result: dict | None = None) -> dict:
    """读缓存 → 缺省/结果更新时生成并落库（同一课时加锁，避免预热与点开/PPT 并发重复调模型）。"""
    with _lock_for(lesson_id):
        with storage.db() as conn:
            done = conn.execute(
                "SELECT job_id, result_json FROM jobs WHERE lesson_id=? AND status='done' "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1", (lesson_id,)).fetchone()
            if done is None:
                raise LookupError(f"课时 {lesson_id} 暂无已完成结果")
            job_id = done["job_id"]
            if result is None:
                result = storage.loads(done["result_json"]) or {}
            row = conn.execute(
                "SELECT * FROM lesson_study_notes WHERE lesson_id=?",
                (lesson_id,)).fetchone()
            meta = conn.execute("SELECT title FROM lessons_meta WHERE lesson_id=?",
                                (lesson_id,)).fetchone()
            title_fp = (meta["title"] if meta and meta["title"] else "") or lesson_id
            fingerprint = ai_mod.material_fingerprint(result, title_fp)
            # 版本 + grounding 版本 + 材料指纹入缓存键：任一变化旧缓存自动失效
            cache_key = f"{job_id}:{NOTES_VERSION}:{ground.GROUNDING_VERSION}:{fingerprint}"
            if row is not None and row["job_id"] == cache_key:
                return _view(lesson_id, row["provider"], row["generated_at"],
                             storage.loads(row["notes_json"], []))
            brief_row = conn.execute("SELECT brief_json FROM lesson_briefs WHERE lesson_id=?",
                                     (lesson_id,)).fetchone()
        title = (meta["title"] if meta and meta["title"] else "") or lesson_id
        brief = storage.loads(brief_row["brief_json"], {}) if brief_row is not None else {}
        payload = build_payload(result, title=title,
                                headline=str((brief or {}).get("headline") or ""),
                                keywords=(brief or {}).get("keywords") or [])
        pages = payload["pages"]
        provider_name = (config.AI_PROVIDER or "mock").lower()
        fallback = [rule_note({**p, "keywords": payload["keywords"]}) for p in pages]
        items = fallback
        if pages:
            if provider_name == "dashscope":
                try:
                    ai_items = ai_mod.get_ai().page_notes(payload)
                    # 事实校验：实体族冲突/术语错配/核心字段材料外专名 → 该页作废回退规则模板
                    lesson_source = "\n".join(
                        [title, str(payload.get("headline") or ""),
                         " ".join(payload.get("keywords") or [])]
                        + [ai_mod.material_text_from_result(result, "")])
                    page_src = {
                        int(p["pageNo"]): " ".join(
                            [str(p.get("title") or "")] + list(p.get("lines") or [])
                            + list(p.get("points") or []) + list(p.get("sentences") or []))
                        for p in pages if p.get("pageNo") is not None
                    }
                    kept, dropped = [], []
                    for it in ai_items or []:
                        try:
                            pno = int(it.get("pageNo"))
                        except (TypeError, ValueError):
                            continue
                        bad = ai_mod.note_grounding_violations(
                            it, page_src.get(pno, ""), lesson_source)
                        if bad:
                            dropped.append((pno, bad))
                        else:
                            kept.append(it)
                    if dropped:
                        import logging
                        logging.getLogger("classlens.study_notes").warning(
                            "page_notes 事实校验拦截 %d 页（%s），已回退规则模板",
                            len(dropped),
                            "；".join(f"p{p}:{'、'.join(b[:3])}" for p, b in dropped[:4]))
                    items = _merge(kept, fallback)
                    provider_name = "dashscope" if kept else RULE_PROVIDER
                except ai_mod.AIError as e:
                    import logging
                    logging.getLogger("classlens.study_notes").warning(
                        "dashscope page_notes 失败，回退规则模板: %s", e)
                    items = fallback
                    provider_name = RULE_PROVIDER
            else:
                try:
                    ai_items = ai_mod.get_ai("mock").page_notes(payload)
                    items = _merge(ai_items, fallback)
                except Exception:  # noqa: BLE001 —— mock 模板异常也不让页面空白
                    items = fallback
                provider_name = "mock"
        generated_at = storage.now_iso()
        with storage.db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO lesson_study_notes"
                "(lesson_id, job_id, provider, notes_json, generated_at) VALUES (?,?,?,?,?)",
                (lesson_id, cache_key, provider_name, storage.dumps(items), generated_at))
        return _view(lesson_id, provider_name, generated_at, items)