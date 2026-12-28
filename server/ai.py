# -*- coding: utf-8 -*-
"""学习闭环 AI 适配器（设计文档 §2；统一接口，切换只改 .env 的 AI_PROVIDER）。

统一接口：
    explain(context_text, question=None) -> {"text": str, "keywords": [str]}
    make_quiz(context_texts, count) -> [{"stem", "options"(4), "answerIndex", "analysis"}]

两态：
  - MockAI       确定性演示模板：关键词命中白盒/黑盒/覆盖/性能/自动化/洛必达/极限等
                 canned 解释与题目；未命中用通用「概念拆解/前提条件/常见误区」三段
                 模板引用原句。离线可跑、e2e 稳定（前端诚实标注「演示口径」）。
  - DashscopeAI  qwen-plus 真实生成：POST compatible-mode/v1/chat/completions，
                 复用 ASR_API_KEY（同百炼 key），httpx 同步 timeout 30s，
                 要求 JSON 输出，解析/校验失败重试 1 次，仍失败抛 AIError
                 （路由层转 502 Error，绝不静默假成功）。
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import config
from . import grounding as ground
from . import resource_taxonomy as rtax


class AIError(RuntimeError):
    """AI 生成失败（路由层转 502 Error，明确报错不静默）。"""


class AIConfigError(AIError):
    """配置缺失（如 dashscope 未配 ASR_API_KEY）——明确报错，不静默降级。"""


# ---------- canned 知识库（mock 确定性内容；关键词与资源池 tags 对齐） ----------

_TOPICS = [
    {
        "keys": ("白盒",),
        "keywords": ["白盒测试", "逻辑覆盖", "路径覆盖"],
        "explain": (
            "白盒测试（结构测试）把程序看作透明的盒子：测试者依据内部逻辑结构设计用例，"
            "检查每条路径、判定与条件是否按预期执行。常见覆盖准则由弱到强为语句覆盖、"
            "判定覆盖、条件覆盖、判定/条件覆盖、条件组合覆盖与路径覆盖。"
            "它与黑盒测试互补：白盒盯「实现得对不对」，黑盒盯「功能符不符合需求」。"
        ),
        "questions": [
            {"stem": "白盒测试设计用例的主要依据是什么？",
             "options": ["程序的内部逻辑结构", "需求规格说明书的功能描述",
                         "用户的操作习惯", "界面原型图"],
             "answerIndex": 0,
             "analysis": "白盒测试又称结构测试，依据代码内部逻辑（路径/判定/条件）设计用例；"
                         "依据需求功能设计用例的是黑盒测试。"},
            {"stem": "下列覆盖准则中，覆盖强度通常最高的是？",
             "options": ["语句覆盖", "判定覆盖", "路径覆盖", "条件覆盖"],
             "answerIndex": 2,
             "analysis": "路径覆盖要求走遍程序中所有可能的执行路径，强度通常最高；"
                         "语句覆盖只要求每条语句至少执行一次，是最弱的准则。"},
        ],
    },
    {
        "keys": ("黑盒",),
        "keywords": ["黑盒测试", "等价类", "边界值"],
        "explain": (
            "黑盒测试（功能测试）不关心内部实现，只依据需求规格检查输入与输出是否符合预期。"
            "常用方法有等价类划分（把输入域分成若干代表类，每类取少数代表值）、"
            "边界值分析（错误往往聚集在边界上，取边界及其两侧的值）、判定表与因果图等。"
        ),
        "questions": [
            {"stem": "黑盒测试用例设计主要依据什么？",
             "options": ["需求规格说明", "源代码的分支结构", "编译器的优化策略",
                         "数据库的索引设计"],
             "answerIndex": 0,
             "analysis": "黑盒测试把程序当作不可见的盒子，只依据需求规格验证功能；"
                         "依据源代码结构的是白盒测试。"},
            {"stem": "等价类划分方法的核心思想是？",
             "options": ["把输入域划分为若干代表类，每类选取少数代表值测试",
                         "穷举所有可能的输入", "只测试边界上的值",
                         "随机生成大量输入"],
             "answerIndex": 0,
             "analysis": "等价类划分用少数代表值覆盖一类输入，假设同类输入的发现错误能力等价，"
                         "从而大幅减少用例数；穷举与只测边界都不是它的思想。"},
        ],
    },
    {
        "keys": ("覆盖",),
        "keywords": ["逻辑覆盖", "代码覆盖率"],
        "explain": (
            "逻辑覆盖衡量测试对代码逻辑的执行程度：语句覆盖看每行是否执行过，"
            "判定覆盖看每个分支真假是否都取过，条件覆盖看每个原子条件的真假是否都取过，"
            "路径覆盖看所有执行路径组合是否走遍。覆盖率是必要参考而非充分保证——"
            "100% 语句覆盖仍可能漏掉未断言的错误。"
        ),
        "questions": [
            {"stem": "关于代码覆盖率，下列说法正确的是？",
             "options": ["覆盖率高不代表测试充分，还需断言与用例质量",
                         "语句覆盖 100% 就一定没有缺陷",
                         "覆盖率只能用于黑盒测试", "路径覆盖弱于语句覆盖"],
             "answerIndex": 0,
             "analysis": "覆盖率只说明代码被执行过，不说明结果被正确断言；"
                         "路径覆盖强于语句覆盖，且覆盖率是白盒（结构）度量。"},
        ],
    },
    {
        "keys": ("性能", "负载", "压力"),
        "keywords": ["性能测试", "负载测试", "压力测试"],
        "explain": (
            "性能测试验证系统在给定负载下的响应时间、吞吐量与资源占用。"
            "负载测试逐步加压找到性能拐点与容量上限；压力测试把系统推到极限之外，"
            "观察失效方式与恢复能力；容量测试确定满足指标的最大用户/数据规模。"
            "三者目标不同，不能混为一谈。"
        ),
        "questions": [
            {"stem": "负载测试与压力测试的主要区别是？",
             "options": ["负载测试找性能拐点与容量上限，压力测试考察超限失效与恢复",
                         "两者完全相同", "负载测试只测界面，压力测试只测数据库",
                         "压力测试不需要监控指标"],
             "answerIndex": 0,
             "analysis": "负载测试在预期负载范围内逐步加压定位拐点；压力测试故意超出极限，"
                         "观察系统如何失效以及能否恢复。"},
        ],
    },
    {
        "keys": ("自动化",),
        "keywords": ["自动化测试", "测试分层"],
        "explain": (
            "自动化测试用脚本与工具代替手工执行，适合回归频繁、接口稳定、可重复的场景。"
            "测试金字塔建议：大量单元测试打底，适量接口/集成测试居中，少量 UI 端到端测试封顶——"
            "UI 自动化维护成本高、运行慢，不应成为主力。自动化不是银弹，"
            "探索性测试与体验评估仍需人工。"
        ),
        "questions": [
            {"stem": "按测试金字塔理念，数量上应占主体的自动化测试是？",
             "options": ["单元测试", "UI 端到端测试", "手工探索测试", "验收测试"],
             "answerIndex": 0,
             "analysis": "金字塔底层是运行快、定位准、维护便宜的单元测试；"
                         "UI 端到端测试应少量置于顶层。"},
        ],
    },
    {
        "keys": ("单元测试", "pytest"),
        "keywords": ["单元测试", "断言"],
        "explain": (
            "单元测试以最小可测单元（函数/类）为对象，隔离外部依赖（数据库、网络），"
            "用断言验证行为。好的单元测试遵循 AIR 原则：自动化（Automatic）、"
            "独立性（Independent）、可重复（Repeatable）。pytest 用 fixture 管理依赖、"
            "用参数化覆盖多组输入。"
        ),
        "questions": [
            {"stem": "下列哪项不符合单元测试的独立性要求？",
             "options": ["用例 B 依赖用例 A 先写入的数据库记录",
                         "每个用例自建所需数据", "用例执行顺序可以任意打乱",
                         "用 mock 隔离网络依赖"],
             "answerIndex": 0,
             "analysis": "独立性要求用例之间不共享可变状态、不依赖执行顺序；"
                         "依赖其他用例的副作用会引入顺序耦合。"},
        ],
    },
    {
        "keys": ("洛必达",),
        "keywords": ["洛必达", "极限", "未定式"],
        "explain": (
            "洛必达法则用于求 0/0 或 ∞/∞ 型未定式的极限：在分子分母于去心邻域内可导、"
            "分母导数不为零、且导数之比的极限存在（或为无穷）的前提下，"
            "原极限等于导数之比的极限。使用前必须先验证类型与条件；"
            "一次用法则后仍是未定式可以再用，但每次都要重新检查条件，"
            "且导数之比极限不存在时不能反推原极限不存在。"
        ),
        "questions": [
            {"stem": "使用洛必达法则前必须首先确认什么？",
             "options": ["极限是 0/0 或 ∞/∞ 型未定式", "分子分母都是多项式",
                         "函数在整条实轴上连续", "极限值等于 1"],
             "answerIndex": 0,
             "analysis": "洛必达法则只适用于 0/0 或 ∞/∞ 型未定式，"
                         "其他类型直接套用会得出错误结论；先判型再用法则是第一步。"},
            {"stem": "一次洛必达后仍是未定式，正确的做法是？",
             "options": ["重新检查条件后可再次使用法则", "直接宣布极限不存在",
                         "无条件连续求导直到不是未定式", "放弃并改用数值猜测"],
             "answerIndex": 0,
             "analysis": "可以再次使用，但每次都必须重新验证可导性与未定式类型等前提条件，"
                         "不能机械连用。"},
        ],
    },
    {
        "keys": ("极限", "无穷小"),
        "keywords": ["极限", "无穷小", "邻域"],
        "explain": (
            "极限描述自变量趋于某值（或无穷）时函数的稳定趋势，严格定义用 ε-δ（或 ε-N）语言："
            "对任意 ε>0，存在去心邻域使函数值与极限值之差小于 ε。"
            "重要极限 lim(x→0) sin x / x = 1 是等价无穷小替换的基础；"
            "等价无穷小替换只能用于乘除因子，加减项中直接替换可能出错。"
        ),
        "questions": [
            {"stem": "lim(x→0) sin x / x 的值是？",
             "options": ["1", "0", "不存在", "∞"],
             "answerIndex": 0,
             "analysis": "这是第一个重要极限，值为 1；可由夹逼定理或洛必达法则（0/0 型）得到，"
                         "也是 sin x ~ x（x→0）等价无穷小的来源。"},
            {"stem": "等价无穷小替换在下列哪种运算中可以直接使用？",
             "options": ["乘除因子", "加减项", "任何位置都可以", "指数位置永远可以"],
             "answerIndex": 0,
             "analysis": "等价无穷小替换定理只对乘除因子成立；加减项中替换可能丢失高阶项导致错误，"
                         "需改用泰勒展开等手段。"},
        ],
    },
    {
        "keys": ("导数", "微分", "可导"),
        "keywords": ["导数", "微分", "连续"],
        "explain": (
            "导数是函数在某点的瞬时变化率，定义为差商的极限；几何上是切线斜率。"
            "可导一定连续，连续不一定可导——例如 y=|x| 在 x=0 处连续但左右导数不相等，"
            "形成尖点，导数不存在。判断可导性要先看连续，再看左右导数是否相等。"
        ),
        "questions": [
            {"stem": "「可导」与「连续」的关系是？",
             "options": ["可导一定连续，连续不一定可导", "连续一定可导",
                         "两者互不相关", "可导与连续等价"],
             "answerIndex": 0,
             "analysis": "可导要求差商极限存在，蕴含连续；反例 y=|x| 在 x=0 连续但不可导（尖点）。"},
        ],
    },
]

_GENERIC_DISTRACTORS = [
    "它与本节课内容无关，可以直接忽略",
    "它一定是错误表述，需要全部推翻",
    "它只是口头禅，不承载任何知识信息",
]
_GENERIC_CORRECT = "它是老师讲解的知识点原句，应结合上下文理解其前提与结论"


def _match_topics(text: str) -> list[dict]:
    return [t for t in _TOPICS if any(k in text for k in t["keys"])]


def _extract_keywords(text: str) -> list[str]:
    """通用关键词抽取：标点切段后取 2~6 字的内容段（确定性，无随机）。"""
    parts = re.split(r"[\s，。！？；：、,.!?;:（）()\"'“”‘’]+", text)
    out: list[str] = []
    for part in parts:
        for frag in re.findall(r"[\u4e00-\u9fff]{2,6}", part):
            if frag not in out:
                out.append(frag)
            if len(out) >= 3:
                return out
    return out


def _clip(text: str, n: int) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    return text if len(text) <= n else text[:max(1, n - 1)] + "…"


def _lesson_sentences(lesson: dict) -> list[dict]:
    return [s for s in (lesson.get("sentences") or [])
            if s.get("id") and (s.get("text") or "").strip()]


def _material_parts(result: dict) -> list[str]:
    """从课时结果聚合事实依据：转写 + 画面 OCR 原文 + 页面标题/要点 + 疑点。"""
    parts: list[str] = []
    for s in result.get("sentences") or []:
        txt = str(s.get("text") or "").strip()
        if txt:
            parts.append(txt)
    for p in result.get("pages") or []:
        if p.get("title"):
            parts.append(str(p["title"]))
        for pt in p.get("points") or []:
            txt = pt.get("text") if isinstance(pt, dict) else str(pt)
            if txt:
                parts.append(str(txt))
    for vp in result.get("visualPages") or []:
        txt = " ".join(str(vp.get("ocrText") or "").split())
        if txt:
            parts.append(txt)  # 全文参与事实校验，不再截断前 900 字
    for d in result.get("doubts") or []:
        if d.get("note"):
            parts.append(str(d["note"]))
    return parts


def material_text_from_result(result: dict, title: str = "") -> str:
    """课时 result（无 ctx）→ 事实校验源文本；供 PPT 等直接读 result 的链路复用。"""
    return "\n".join([str(title or "")] + _material_parts(result or {}))


def lesson_material_text(lesson: dict) -> str:
    """AI 上下文 lesson/ctx → 事实校验源文本（含全部句子 + 页面要点 + 完整画面 OCR）。"""
    parts = [str(lesson.get("title") or "")]
    parts.extend(_material_parts(lesson))
    if lesson.get("ocrPages"):
        for op in lesson.get("ocrPages") or []:
            txt = str((op or {}).get("text") or "")
            if txt.strip():
                parts.append(txt)
    else:
        for txt in lesson.get("visualTexts") or []:
            if str(txt).strip():
                parts.append(str(txt))
    return "\n".join(parts)


def brief_output_text(brief: dict) -> str:
    parts = [str((brief or {}).get("headline") or "")]
    for p in (brief or {}).get("points") or []:
        txt = p.get("text") if isinstance(p, dict) else str(p)
        if txt:
            parts.append(str(txt))
    parts.extend(str(k) for k in (brief or {}).get("keywords") or [])
    return "\n".join(parts)


def brief_grounding_violations(brief: dict, source_text: str) -> list[str]:
    """速览是否越界：材料外的实体族/英文专名（LoadRunner 课冒出 JMeter）
    或残留 JMeter 术语。"""
    text = brief_output_text(brief)
    fams = ground.mentioned_families(source_text)
    return ground.entity_violations(text, source_text) + ground.terminology_violations(text, fams)


def brief_is_grounded(brief: dict, source_text: str) -> bool:
    return not brief_grounding_violations(brief, source_text)


# ---------- 事实锚定 v2（2026-12-23）：证据绑定 / 全文覆盖 / 版本化 ----------

BRIEF_VERSION = "brief-v3-2026-12-23"
QUIZ_VERSION = "quiz-v3-2026-12-23"
MIN_EVIDENCE_SCORE = 0.18
CACHED_CITE_MIN_SCORE = 0.12


def _squash(text) -> str:
    return " ".join(str(text or "").split())


def material_fingerprint(lesson: dict, title: str = "") -> str:
    """材料指纹：标题 + 全部转写 + 全部页面要点/OCR + 疑点；材料一变缓存即失效。"""
    src = lesson or {}
    parts = [str(src.get("title") or title or "")]
    for s in sorted(src.get("sentences") or [],
                    key=lambda x: (int(x.get("startMs") or 0), str(x.get("id") or ""))):
        parts.append(f"{s.get('id') or ''}:{_squash(s.get('text'))}")
    for p in sorted(src.get("pages") or [],
                    key=lambda x: int(x.get("pageNo") or 0)):
        pts = []
        for pt in p.get("points") or []:
            pts.append(_squash(pt.get("text") if isinstance(pt, dict) else pt))
        parts.append(f"p{p.get('pageNo')}:{_squash(p.get('title'))}:{'|'.join(pts)}")
    ocr_parts: list[str] = []
    for op in src.get("ocrPages") or []:
        ocr_parts.append(f"p{(op or {}).get('pageNo')}:{_squash((op or {}).get('text'))}")
    if not ocr_parts:
        for vp in src.get("visualPages") or []:
            ocr_parts.append(_squash((vp or {}).get("ocrText")))
    if not ocr_parts:
        for txt in src.get("visualTexts") or []:
            ocr_parts.append(_squash(txt))
    parts.extend(ocr_parts)
    for d in src.get("doubts") or []:
        parts.append(_squash((d or {}).get("text") or (d or {}).get("note")))
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:16]


def evidence_chunks(lesson: dict) -> list[dict]:
    """把课时材料切成可定位的证据块：
    - 句级：{"kind":"sentence","sentenceId": "s_xx", "pageNo": .., "text": ...}
    - 画面级：{"kind":"page","pageNo": N, "text": 标题+页要点+完整 OCR}
    返回按时间轴排序（带 pos 0..N-1）。
    """
    src = lesson or {}
    pages = sorted(src.get("pages") or [], key=lambda p: int(p.get("pageNo") or 0))
    vps = src.get("visualPages") or []
    vtexts = src.get("visualTexts") or []
    ocr_by_no: dict[int, str] = {}
    for op in src.get("ocrPages") or []:
        if isinstance(op, dict) and op.get("pageNo") is not None:
            ocr_by_no[int(op["pageNo"])] = str(op.get("text") or "")
    raw_chunks: list[dict] = []
    seen_pages: set[int] = set()
    for i, p in enumerate(pages):
        try:
            pno = int(p.get("pageNo") if p.get("pageNo") is not None else (i + 1))
        except (TypeError, ValueError):
            pno = i + 1
        seen_pages.add(pno)
        ocr = ocr_by_no.get(pno, "")
        if not ocr and i < len(vps):
            ocr = str((vps[i] or {}).get("ocrText") or "")
        if not ocr and i < len(vtexts):
            ocr = str(vtexts[i] or "")
        points = []
        for pt in p.get("points") or []:
            txt = pt.get("text") if isinstance(pt, dict) else pt
            if _squash(txt):
                points.append(_squash(txt))
        text = _squash(" ".join([str(p.get("title") or "")] + points + [ocr]))
        if text:
            raw_chunks.append({
                "kind": "page", "pageNo": pno, "text": text,
                "startMs": int(p.get("startMs") or 0),
            })
    # 没有 pages 卡片但有 OCR 页（极少数旧结果）：也建画面证据块
    if not pages and ocr_by_no:
        for pno, txt in sorted(ocr_by_no.items()):
            if _squash(txt):
                raw_chunks.append({"kind": "page", "pageNo": pno,
                                   "text": _squash(txt), "startMs": pno * 1000})
    if not ocr_by_no and not vps and vtexts:
        for i, txt in enumerate(vtexts):
            pno = pages[i].get("pageNo") if i < len(pages) and pages[i].get("pageNo") else (i + 1)
            if int(pno) in seen_pages:
                continue  # 已并入对应 page 块
            if _squash(txt):
                raw_chunks.append({"kind": "page", "pageNo": int(pno),
                                   "text": _squash(txt), "startMs": int(pno) * 1000})
    for i, s in enumerate(src.get("sentences") or []):
        sid = s.get("id")
        txt = _squash(s.get("text"))
        if not sid or not txt:
            continue
        pno = s.get("pageNo")
        try:
            pno = int(pno) if pno is not None else None
        except (TypeError, ValueError):
            pno = None
        raw_chunks.append({
            "kind": "sentence", "sentenceId": str(sid), "pageNo": pno,
            "text": txt, "startMs": int(s.get("startMs") or 0), "_seq": i,
        })
    # 排序：有 pageNo 的按页内时间顺序；无 pageNo 的句按时间排在末尾/前部
    def _sort_key(item):
        c = item[1]
        pno = c.get("pageNo")
        has_page = pno is not None
        if has_page:
            return (0, int(pno), int(c.get("startMs") or 0), 0 if c["kind"] == "page" else 1,
                    c.get("_seq", 0))
        return (1, 0, int(c.get("startMs") or 0), 1, c.get("_seq", 0))
    ordered = [c for _, c in sorted(enumerate(raw_chunks), key=_sort_key)]
    for i, c in enumerate(ordered):
        c["pos"] = i
        c.pop("_seq", None)
    return ordered


def timeline_blocks(lesson: dict, n_blocks: int = 4, block_chars: int = 3000) -> list[str]:
    """把全课证据块按时间轴均分为若干段（每段含【画面第 N 页】/【原句 s_x】标签），
    用于自测/长课速览的分块输入，保证开头、中段、结尾都进入模型上下文。"""
    chunks = evidence_chunks(lesson)
    if not chunks:
        return []
    n = max(1, min(int(n_blocks), len(chunks)))
    groups: list[list[dict]] = []
    for i in range(n):
        lo = i * len(chunks) // n
        hi = (i + 1) * len(chunks) // n
        groups.append(chunks[lo:hi])
    blocks: list[str] = []
    for grp in groups:
        labels, lines = [], []
        for c in grp:
            if c["kind"] == "page":
                label = f"【画面第{c['pageNo']}页】"
            else:
                label = f"【原句 {c['sentenceId']}】"
            labels.append(label)
            lines.append(c["text"])
        total = sum(len(x) for x in labels) + sum(len(x) for x in lines) + len(grp)
        if total > block_chars:
            per = max(100, (block_chars - sum(len(x) for x in labels) - len(grp)) // max(1, len(grp)))
            lines = [ln if len(ln) <= per else ln[: per - 1] + "…" for ln in lines]
        joined = "\n".join(lb + ln for lb, ln in zip(labels, lines) if ln.strip())
        if joined.strip():
            blocks.append(joined)
    return blocks


def _chunk_label(c: dict) -> str:
    return f"画面第{c['pageNo']}页" if c["kind"] == "page" else f"原句 {c['sentenceId']}"


def bind_claim_evidence(claim: str, chunks: list[dict], sentence_id: str | None = None,
                        page_no: int | None = None, quote: str = "",
                        min_score: float = MIN_EVIDENCE_SCORE) -> dict | None:
    """把一条声称（速览要点/题目）绑定到真实支撑它的原句或画面块。

    规则：
      1. 模型提供了逐字原文 quote 且能在某块里找到 → 优先在该块中绑定（引用错位自动纠正）；
      2. 否则按词面覆盖度找最佳块，覆盖度 < min_score 视为「无依据」返回 None；
      3. 可同时保留一个原句 + 一个画面引用（各自得分不低于最佳分的 55%）；
      4. 模型原来填的 sentenceId/pageNo 若与内容不匹配会被自动改绑，不会「沿用错误引用」。
    """
    q_raw = str(quote or "").strip()
    qn = ground.normalize_for_match(q_raw)
    quote_lookup = bool(qn and len(qn) >= 6)
    full_src = "\n".join(c["text"] for c in chunks) if chunks else ""
    quote_valid = bool(quote_lookup and ground.quote_supported(q_raw, full_src))
    rows = []
    for c in chunks:
        sc = ground.evidence_score(claim, c["text"])
        qhit = bool(quote_valid and ground.quote_supported(q_raw, c["text"]))
        rows.append({"chunk": c, "score": sc, "quoteHit": qhit})
    accepted = [r for r in rows if r["score"] >= min_score or r["quoteHit"]]
    if not accepted:
        return None
    quote_rows = [r for r in accepted if r["quoteHit"]]
    pool = quote_rows or accepted
    best = max(pool, key=lambda r: (r["quoteHit"], r["score"],
                                    r["chunk"]["kind"] == "sentence"))
    best_score = best["score"]

    def _pick(kind: str):
        cand = [r for r in pool if r["chunk"]["kind"] == kind]
        if not cand and not quote_rows:
            cand = [r for r in accepted if r["chunk"]["kind"] == kind]
        if not cand:
            return None
        if kind == "sentence" and sentence_id:
            models = [r for r in cand if r["chunk"].get("sentenceId") == sentence_id]
            if models and models[0]["score"] >= max(min_score, best_score * 0.55):
                return models[0]
        if kind == "page" and page_no is not None:
            models = [r for r in cand if int(r["chunk"].get("pageNo") or 0) == int(page_no)]
            if models and models[0]["score"] >= max(min_score, best_score * 0.55):
                return models[0]
        top = max(cand, key=lambda r: (r["quoteHit"], r["score"]))
        if top["quoteHit"] or top["score"] >= max(min_score, best_score * 0.55):
            return top
        return None

    sent = _pick("sentence")
    page = _pick("page")
    if sent is None and page is None:
        sent = best if best["chunk"]["kind"] == "sentence" else None
        page = best if best["chunk"]["kind"] == "page" else None
    out = {"sentenceId": sent["chunk"]["sentenceId"] if sent else None,
           "pageNo": int(page["chunk"]["pageNo"]) if page else None}
    if quote_valid:
        out["quote"] = _clip(q_raw, 80)
    return out


def ground_brief_points(brief: dict, lesson: dict,
                        min_score: float = MIN_EVIDENCE_SCORE) -> tuple[dict, list[str]]:
    """逐条校验速览要点：能绑定证据的保留并改绑真实引用；无依据的剔除并返回问题列表。"""
    chunks = evidence_chunks(lesson)
    out = dict(brief or {})
    new_points: list[dict] = []
    issues: list[str] = []
    for p in (brief or {}).get("points") or []:
        if not isinstance(p, dict) or not _squash(p.get("text")):
            continue
        text = _clip(_squash(p.get("text")), 80)
        ev = bind_claim_evidence(
            text, chunks, sentence_id=p.get("sentenceId"), page_no=p.get("pageNo"),
            quote=p.get("quote") or p.get("evidence") or p.get("evidenceQuote") or "",
            min_score=min_score)
        if ev is None:
            issues.append(f"要点「{_clip(text, 28)}」在材料中找不到支撑依据")
            continue
        item = {"text": text, "sentenceId": ev.get("sentenceId")}
        if ev.get("pageNo") is not None:
            item["pageNo"] = ev["pageNo"]
        if ev.get("quote"):
            item["quote"] = ev["quote"]
        new_points.append(item)
    out["points"] = new_points
    return out, issues


def brief_citations_valid(brief: dict, lesson: dict,
                          min_score: float = CACHED_CITE_MIN_SCORE) -> bool:
    """缓存速览的引用体检：每个要点必须至少有一个真实存在的原句/画面引用，
    且被引用的原句/画面与要点文本有最低词面覆盖度。"""
    chunks = evidence_chunks(lesson)
    sent_by_id = {c["sentenceId"]: c for c in chunks if c["kind"] == "sentence"}
    page_by_no = {int(c["pageNo"]): c for c in chunks if c["kind"] == "page"}
    points = (brief or {}).get("points") or []
    if not points:
        return False
    for p in points:
        if not isinstance(p, dict) or not _squash(p.get("text")):
            return False
        text = str(p.get("text"))
        cited = []
        sid = p.get("sentenceId")
        if sid:
            if sid not in sent_by_id:
                return False
            cited.append(sent_by_id[sid])
        pno = p.get("pageNo")
        if pno is not None:
            try:
                pno = int(pno)
            except (TypeError, ValueError):
                return False
            if pno not in page_by_no:
                return False
            cited.append(page_by_no[pno])
        if not cited:
            return False
        quote_txt = str(p.get("quote") or "").strip()
        if not any(
            ground.evidence_score(text, c["text"]) >= min_score
            or (quote_txt and ground.quote_supported(quote_txt, c["text"]))
            for c in cited
        ):
            return False
    return True


def brief_is_current(brief: dict, lesson: dict) -> bool:
    """缓存速览是否仍是当前版本、当前材料、且通过事实/引用校验。"""
    meta = (brief or {}).get("_meta") or {}
    if meta.get("version") != BRIEF_VERSION \
            or meta.get("groundingVersion") != ground.GROUNDING_VERSION:
        return False
    if meta.get("fingerprint") != material_fingerprint(lesson):
        return False
    if not brief_is_grounded(brief, lesson_material_text(lesson)):
        return False
    return brief_citations_valid(brief, lesson)


def stamp_brief(brief: dict, lesson: dict) -> dict:
    out = dict(brief or {})
    out["_meta"] = {
        "version": BRIEF_VERSION,
        "groundingVersion": ground.GROUNDING_VERSION,
        "fingerprint": material_fingerprint(lesson),
    }
    return out


def public_brief(brief: dict) -> dict:
    """去掉 `_meta` 等内部字段，只把契约/前端需要的字段返回。"""
    return {k: v for k, v in (brief or {}).items() if not k.startswith("_")}


def note_grounding_violations(note: dict, page_source: str, lesson_source: str) -> list[str]:
    """逐页笔记事实校验：核心讲解不得把材料里的主实体张冠李戴（实体族冲突/术语错配）。

    deepDive 是「知识扩展」，允许模型调用通用学科知识做横向对比（如把 LoadRunner 与
    pytest 参数化做方法论对照），不参与材料外实体拦截；核心字段里出现材料外的工具/
    数据库/语言/框架族或 JMeter 术语错配才判违规、回退规则模板。
    """
    core = " ".join([str(note.get("knowledgePoint") or ""),
                     str(note.get("explanation") or ""),
                     " ".join(str(x) for x in (note.get("keyPoints") or [])),
                     " ".join(str(x) for x in (note.get("pitfalls") or []))])
    fams = ground.mentioned_families(lesson_source)
    out: list[str] = []
    for bad in ground.violations(core, fams):
        if bad not in out:
            out.append(bad)
    for bad in ground.terminology_violations(core, fams):
        if bad not in out:
            out.append(bad)
    return out


def outline_grounding_violations(outline: dict, lesson_source: str) -> list[str]:
    """PPT 大纲事实校验：章节标题/要点不得出现材料外实体或术语错配。"""
    parts = [str((outline or {}).get("title") or "")]
    for ch in (outline or {}).get("chapters") or []:
        parts.append(str(ch.get("title") or ""))
        parts.extend(str(x) for x in (ch.get("keypoints") or []))
    text = "\n".join(parts)
    fams = ground.mentioned_families(lesson_source)
    return ground.entity_violations(text, lesson_source) + ground.terminology_violations(text, fams)


def _normalize_brief_terms(brief: dict, source_text: str) -> dict:
    """仅对确定为 LoadRunner 的材料：把残留的 JMeter 术语改写为 LoadRunner 口径。"""
    fams = ground.mentioned_families(source_text)
    out = dict(brief)
    out["headline"] = ground.normalize_terminology(str(brief.get("headline") or ""), fams)
    new_points = []
    for p in brief.get("points") or []:
        if isinstance(p, dict):
            np = dict(p)
            np["text"] = ground.normalize_terminology(str(p.get("text") or ""), fams)
            new_points.append(np)
    out["points"] = new_points
    out["keywords"] = [ground.normalize_terminology(str(k), fams)
                       for k in (brief.get("keywords") or [])]
    return out


def _fallback_brief(lesson: dict) -> dict:
    """模型写作两次仍违反事实锚定时，用材料原句确定性兜底（诚实标 rule-fallback）。"""
    sentences = _lesson_sentences(lesson)
    pages = lesson.get("pages") or []
    source_text = lesson_material_text(lesson)
    anchors = ground.tool_anchors(source_text)
    label = anchors[0]["label"] if anchors else ""
    joined = "\n".join(s["text"] for s in sentences)
    if not joined:
        joined = "\n".join(
            str(pt).strip() for p in pages for pt in (p.get("points") or [])
            if str(pt).strip())
    focus_order = ("登录", "虚拟用户", "Vuser", "思考时间", "响应时间",
                   "参数化", "脚本回放", "事务", "监控")
    focus: list[str] = []
    low = joined.lower()
    for term in focus_order:
        if term.lower() in low and term not in focus:
            focus.append(term)
    if label:
        kws = [label] + [x for x in focus if x.lower() != label.lower()]
    else:
        kws = _lesson_keywords(joined, 5)
    kws = (kws or ["课堂讲解"])[:5]
    if label:
        headline = f"{label} 课堂讲解" + (f"：{'、'.join(focus[:2])}" if focus else "")
    elif kws:
        headline = f"本课时重点讲解「{kws[0]}」"
        if len(kws) > 1:
            headline += f"，还涉及「{kws[1]}」"
    else:
        headline = "本课时课堂讲解"
    if sentences:
        picked: list[dict] = []
        seen: set[str] = set()
        for term in focus + ["脚本", "配置", "执行"]:
            for s in sentences:
                if s["id"] in seen:
                    continue
                if term.lower() in s["text"].lower():
                    picked.append(s)
                    seen.add(s["id"])
                if len(picked) >= 4:
                    break
            if len(picked) >= 4:
                break
        for s in sentences:
            if len(picked) >= 4:
                break
            if s["id"] not in seen:
                picked.append(s)
                seen.add(s["id"])
        order = {s["id"]: i for i, s in enumerate(sentences)}
        picked.sort(key=lambda s: order.get(s["id"], 999))
        points = []
        for s in picked[:4]:
            raw_text = _squash(s["text"])
            item = {"text": _clip(raw_text, 64), "sentenceId": s["id"]}
            # 原文完整保留为证据引句（≤120 字），供证据校验/前端悬停核对
            if raw_text:
                item["quote"] = _clip(raw_text, 120)
            if s.get("pageNo") is not None:
                try:
                    item["pageNo"] = int(s["pageNo"])
                except (TypeError, ValueError):
                    pass
            points.append(item)
    else:
        points = []
        for p in pages:
            pno = p.get("pageNo")
            for pt in (p.get("points") or []):
                txt = pt.get("text") if isinstance(pt, dict) else str(pt)
                if not str(txt or "").strip():
                    continue
                raw_text = _squash(txt)
                item = {"text": _clip(raw_text, 64), "sentenceId": None,
                        "quote": _clip(raw_text, 120)}
                if pno is not None:
                    try:
                        item["pageNo"] = int(pno)
                    except (TypeError, ValueError):
                        pass
                points.append(item)
                if len(points) >= 4:
                    break
            if len(points) >= 4:
                break
    out = {"headline": _clip(headline, 60), "points": points,
           "keywords": kws}
    out = _normalize_brief_terms(out, source_text)
    out["_provider"] = "rule-fallback"
    return out


def _lesson_keywords(text: str, limit: int = 5) -> list[str]:
    """主题知识库关键词优先，未命中回退通用抽取（确定性）。"""
    out: list[str] = []
    for t in _match_topics(text):
        for k in t["keywords"]:
            if k not in out:
                out.append(k)
    if not out:
        out = _extract_keywords(text)
    return out[:limit]


def _best_sentences(sentences: list[dict], probe: str, limit: int = 4) -> list[dict]:
    """按「主题/关键词命中 + 首末句加权」确定性挑要点原句，按原序返回。"""
    if not sentences:
        return []
    keys = [t["keys"][0] for t in _match_topics(probe)] + _extract_keywords(probe)
    scored = []
    for i, s in enumerate(sentences):
        text = s.get("text") or ""
        score = float(sum(1 for k in keys if k and k in text))
        if i == 0 or i == len(sentences) - 1:
            score += 0.5
        scored.append((score, i, s))
    top = sorted(scored, key=lambda x: (-x[0], x[1]))[:limit]
    return [s for _, _, s in sorted(top, key=lambda x: x[1])]


class BaseAI:
    name = "base"

    def explain(self, context_text: str, question: str | None = None) -> dict:
        raise NotImplementedError

    def make_quiz(self, context_texts: list[str], count: int,
                  material_hints: list[str] | None = None,
                  evidence_chunks: list[dict] | None = None) -> list[dict]:
        raise NotImplementedError

    # ---- AI 无处不在 v1（2026-12-22）：自动产出 / 问答学伴 / 提示阶梯 / 资源理由 / 首页简报 ----
    def lesson_brief(self, lesson: dict) -> dict:
        """→ {"headline", "points": [{"text", "sentenceId"}], "keywords": [str]}。"""
        raise NotImplementedError

    def chat(self, lesson: dict, question: str, history: list[dict] | None = None) -> dict:
        """→ {"answer", "citations": [sentenceId], "followups": [str]}。"""
        raise NotImplementedError

    def hint(self, question: dict, level: int) -> dict:
        """level 1 审题 / 2 排除 / 3 给答案。→ {"level", "revealAnswer": bool, "text"}。"""
        raise NotImplementedError

    def resource_reason(self, keywords: list[str], resources: list[dict],
                        profile: dict | None = None) -> dict:
        """→ {"reasons": {resourceId: 推荐理由}}。"""
        raise NotImplementedError

    def home_brief(self, payload: dict) -> dict:
        """→ {"headline", "points": [str], "suggestion": {"text","label","action","lessonId"}}。"""
        raise NotImplementedError

    def page_notes(self, lesson: dict) -> list[dict]:
        """逐页学习笔记 → [{"pageNo", "knowledgePoint", "explanation", "keyPoints": [str,str,str]}]。

        lesson 为 study_notes.build_payload 的输出（title/headline/keywords/pages）。"""
        raise NotImplementedError

    # ---- 资源库 v2（2026-12-22）：AI 知识分区归类 ----
    def classify_resource(self, info: dict) -> dict:
        """把资料归入 domain/category/subcategory，并补 tags/difficulty/audience/summary/aiReason。

        输出字段与 resource_taxonomy.normalize_classification 一致；不合法应抛 AIError，
        由 resource_lib 回退规则归类并诚实标注 classifiedBy=rule。"""
        raise NotImplementedError

    # ---- 测评 v1（2026-12-22）：AI 搜题讲解（只基于标准答案/参考答案，不覆盖答案）----
    def explain_question(self, question: dict, reference: str, verified: bool = True) -> dict:
        """→ {"explanation": str, "keyPoints": [str, ...]}。

        约束：已校验题必须严格围绕给定标准答案讲解，不得修改答案；待校验题仅能给参考解析。
        失败抛 AIError，由调用方回退规则模板并如实标注 explanationProvider。"""
        raise NotImplementedError

    # ---- 多用户 v0.7.0-draft：按身份与学习行为个性化推荐公共资源 ----
    def recommend_resources(self, payload: dict) -> list[dict]:
        """从 payload['candidates']（真实公共候选池）中挑选并排序，返回 [{id, reason}]。
        只能返回候选列表中存在的 id；非法 id 由调用方丢弃；失败抛 AIError → 调用方回退规则推荐。"""
        raise NotImplementedError


class MockAI(BaseAI):
    """确定性演示模板：同一输入 → 同一输出；离线可跑，e2e 稳定。"""

    name = "mock"

    def explain(self, context_text: str, question: str | None = None) -> dict:
        context_text = (context_text or "").strip()
        question = (question or "").strip() or None
        probe = context_text + ("\n" + question if question else "")
        topics = _match_topics(probe)
        quote = f"原句：「{context_text}」" if context_text else ""
        if topics:
            paras = [t["explain"] for t in topics]
            keywords: list[str] = []
            for t in topics:
                for k in t["keywords"]:
                    if k not in keywords:
                        keywords.append(k)
            text = "\n\n".join(([quote] if quote else []) + paras)
        else:
            keywords = _extract_keywords(probe) or ["课堂讲解"]
            text = "\n\n".join(filter(None, [
                quote,
                f"【概念拆解】这句话的核心对象是「{keywords[0]}」。"
                "先找出句中的主语（讨论的对象）与谓语（对对象的断言），"
                "把长句拆成「对象—性质—条件」三部分分别理解。",
                "【前提条件】任何结论都有适用范围。回到课件对应页，"
                "确认老师给出该结论前强调的假设（定义域、类型、前提），"
                "离开前提的结论不可直接套用。",
                "【常见误区】一是把特殊情形的结论推广到一般情形；"
                "二是跳过验证条件直接套公式；三是把近似说法当作严格定义。"
                "建议对照资源库中的公开条目逐条核对。",
            ]))
        if question:
            text += f"\n\n【追问】{question}\n（演示口径：以上为模板化解释，追问请结合原句与课件上下文核对。）"
        return {"text": text, "keywords": keywords[:6]}

    def make_quiz(self, context_texts: list[str], count: int,
                  material_hints: list[str] | None = None,
                  evidence_chunks: list[dict] | None = None) -> list[dict]:
        count = max(1, min(5, int(count)))
        texts = [t for t in (context_texts or []) if t and t.strip()]
        joined = "\n".join(texts)
        bank: list[dict] = []
        for t in _match_topics(joined):
            for q in t["questions"]:
                if q not in bank:
                    bank.append(dict(q))
        out = [dict(q) for q in bank[:count]]
        i = len(out)
        while len(out) < count:
            src = texts[(len(out) - len(bank)) % len(texts)] if texts else "课堂讲解"
            snippet = src.strip()[:40]
            correct_idx = i % 4
            options = list(_GENERIC_DISTRACTORS)
            options.insert(correct_idx, _GENERIC_CORRECT)
            out.append({
                "stem": f"关于课堂原句「{snippet}」，下列理解最准确的是？",
                "options": options,
                "answerIndex": correct_idx,
                "analysis": f"原句「{snippet}」是老师讲解的知识点，应结合上下文理解其前提与结论；"
                            "其余选项要么否定原句价值，要么脱离课堂语境。（演示模板题）",
            })
            i += 1
        return out

    # ---------- AI 无处不在 v1：mock 确定性模板 ----------
    def lesson_brief(self, lesson: dict) -> dict:
        sentences = _lesson_sentences(lesson)
        joined = "\n".join(s["text"] for s in sentences)
        pages = lesson.get("pages") or []
        if not sentences:
            # 静音/无语音句（如无声录屏）：依据画面 OCR 页要点生成，sentenceId 留 null（不伪造）
            page_points = [str(x).strip() for p in pages
                           for x in (p.get("points") or []) if str(x).strip()]
            if page_points:
                joined = "\n".join(page_points + [p.get("title") or "" for p in pages])
                kws = _lesson_keywords(joined, 5)
                headline = (f"本课时画面重点讲解「{kws[0]}」" if kws
                            else f"本课时共 {len(pages)} 页画面要点")
                pts = []
                for p in pages:
                    pno = p.get("pageNo")
                    for x in (p.get("points") or []):
                        txt = str(x).strip()
                        if not txt:
                            continue
                        item = {"text": _clip(txt, 64), "sentenceId": None,
                                "quote": _clip(txt, 100)}
                        if pno is not None:
                            try:
                                item["pageNo"] = int(pno)
                            except (TypeError, ValueError):
                                pass
                        pts.append(item)
                        if len(pts) >= 4:
                            break
                    if len(pts) >= 4:
                        break
                return {"headline": headline, "points": pts,
                        "keywords": kws or ["课堂讲解"]}
        kws = _lesson_keywords(joined, 5)
        if kws:
            headline = f"本课时重点讲解「{kws[0]}」"
            if len(kws) > 1:
                headline += f"，还涉及「{kws[1]}」等共 {len(kws)} 个知识点"
        else:
            headline = f"本课时共 {len(sentences)} 句讲解" + (f"、{len(pages)} 页课件" if pages else "")
        pts = []
        for s in _best_sentences(sentences, joined, 4):
            item = {"text": _clip(s["text"], 64), "sentenceId": s["id"]}
            if s["text"].strip():
                item["quote"] = _clip(s["text"], 120)
            if s.get("pageNo") is not None:
                try:
                    item["pageNo"] = int(s["pageNo"])
                except (TypeError, ValueError):
                    pass
            pts.append(item)
        return {"headline": headline, "points": pts,
                "keywords": kws or ["课堂讲解"]}

    def chat(self, lesson: dict, question: str, history: list[dict] | None = None) -> dict:
        question = (question or "").strip()
        sentences = _lesson_sentences(lesson)
        if not sentences:
            # 静音录屏：回答只依据画面 OCR 要点（无转写句 → citations 恒为空）
            page_points = [str(pt).strip()
                           for p in (lesson.get("pages") or [])
                           for pt in (p.get("points") or []) if str(pt).strip()]
            if page_points:
                if any(w in question for w in ("讲什么", "讲了什么", "重点", "总结",
                                               "概括", "回顾", "笔记")):
                    brief = self.lesson_brief(lesson)
                    lines = [f"本节速览：{brief['headline']}"]
                    for i, p in enumerate(brief["points"], 1):
                        lines.append(f"{i}. {p['text']}")
                    lines.append("（演示口径：本课时无语音转写，速览依据画面 OCR 文字生成。）")
                    k0 = brief["keywords"][0] if brief["keywords"] else "这个知识点"
                    return {"answer": "\n\n".join(lines), "citations": [],
                            "followups": [f"「{k0}」能再展开讲讲吗？",
                                          "帮我出几道自测题", "有哪些推荐资源？"]}
                keys = ([k for t in _match_topics(question) for k in t["keys"]]
                        + _extract_keywords(question))
                hits = [x for x in page_points if any(k and k in x for k in keys)]
                if hits:
                    body = "\n".join(f"{i}. {_clip(x, 80)}"
                                     for i, x in enumerate(hits[:3], 1))
                    return {"answer": ("根据本课时的画面 OCR 要点，相关内容如下：\n\n"
                                       + body
                                       + "\n\n（演示口径：本课时无语音转写，回答依据画面文字。）"),
                            "citations": [],
                            "followups": ["这节课讲了哪些重点？", "帮我出几道自测题",
                                          "有哪些推荐资源？"]}
        if any(w in question for w in ("讲什么", "讲了什么", "重点", "总结", "概括", "回顾", "笔记")):
            brief = self.lesson_brief(lesson)
            lines = [f"本节速览：{brief['headline']}"]
            for i, p in enumerate(brief["points"], 1):
                lines.append(f"{i}. {p['text']}")
            lines.append("（演示口径：速览由本课时转写原句抽取，逐句细节见左侧转写。）")
            k0 = brief["keywords"][0] if brief["keywords"] else "这个知识点"
            return {"answer": "\n\n".join(lines),
                    "citations": [p["sentenceId"] for p in brief["points"] if p.get("sentenceId")],
                    "followups": [f"「{k0}」能再展开讲讲吗？", "帮我出几道自测题", "有哪些推荐资源？"]}
        q_topics = _match_topics(question)
        q_keys = _extract_keywords(question)
        probe_keys = [k for t in q_topics for k in t["keys"]] + q_keys
        scored = []
        for i, s in enumerate(sentences):
            text = s["text"]
            score = sum(1 for k in probe_keys if k and k in text)
            if score > 0:
                scored.append((score, i, s))
        scored.sort(key=lambda x: (-x[0], x[1]))
        cited = [s for _, _, s in scored[:2]]
        ctx_topics = q_topics or _match_topics(" ".join(s["text"] for s in cited))
        if not cited and not ctx_topics:
            return {"answer": (f"在本次课时的转写与课件里，没有找到直接讲「{_clip(question, 24)}」的句子。"
                               "可以换个更具体的问法（比如带上知识点名称），或先看顶部的 AI 速览。"),
                    "citations": [],
                    "followups": ["这节课讲了哪些重点？", "帮我解释一下课上的疑点", "给我出几道自测题"]}
        parts: list[str] = []
        for s in cited:
            parts.append(f"课堂原句（{s['id']}）：「{_clip(s['text'], 80)}」")
        if ctx_topics:
            for t in ctx_topics[:2]:
                parts.append(t["explain"])
            kws = [k for t in ctx_topics[:1] for k in t["keywords"]]
            followups = []
            if len(kws) >= 2:
                followups.append(f"「{kws[0]}」和「{kws[1]}」有什么区别？")
            followups += ["这部分最容易踩的坑是什么？", "用一句话帮我总结这部分"]
        else:
            key0 = (q_keys or [cited[0]["text"][:8]])[0]
            parts.append(f"结合课堂原句：这句话讨论的核心是「{key0}」，先抓住句中的对象与结论，"
                         "再回到课件对应页核对老师给出的前提条件与适用例子。")
            followups = ["这句话的前提条件是什么？", "能举个反例或例子吗？", "帮我用一句话总结"]
        parts.append("（演示口径：以上为模板化回答，已尽量引用课堂原句，请对照原句与课件核对。）")
        return {"answer": "\n\n".join(parts), "citations": [s["id"] for s in cited],
                "followups": followups[:3]}

    def hint(self, question: dict, level: int) -> dict:
        level = max(1, min(3, int(level)))
        stem = (question.get("stem") or "").strip()
        options = question.get("options") or []
        idx = question.get("answerIndex")
        valid_idx = isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(options)
        analysis = (question.get("analysis") or "").strip()
        kws = _extract_keywords(stem) or ["题干关键词"]
        if level == 1:
            return {"level": 1, "revealAnswer": False,
                    "text": (f"审题：先圈出题干里的「{kws[0]}」，回忆老师讲这个知识点时强调的前提条件，"
                             "再把四个选项逐个代回题干，看哪个同时满足「对象」与「前提」。")}
        if level == 2:
            wrong = options[(idx + 1) % len(options)] if valid_idx and len(options) > 1 else "与题干无关的说法"
            return {"level": 2, "revealAnswer": False,
                    "text": (f"排除法：先看「{_clip(wrong, 24)}」——它和题干讨论的对象或前提对不上，可以排除；"
                             f"剩下的选项里只有一个能同时满足题干条件，再对照「{kws[0]}」判断一次。")}
        letter = "ABCD"[idx] if valid_idx and idx <= 3 else "?"
        right = options[idx] if valid_idx else ""
        return {"level": 3, "revealAnswer": True,
                "text": f"答案是 {letter}.「{right}」。" + (analysis or "对照课件原句再理解一遍。")}

    def classify_resource(self, info: dict) -> dict:
        return rtax.rule_classify(info or {})

    def explain_question(self, question: dict, reference: str, verified: bool = True) -> dict:
        """确定性演示讲解：基于题库标准答案与解析，不编造题库外的结论。"""
        sub = str(question.get("subcategory") or "软件工程")
        cat = str(question.get("category") or "软件工程")
        stem = _clip(str(question.get("stem") or ""), 70)
        if verified:
            explanation = (f"本题考查「{cat} · {sub}」相关知识点，题库标准答案为：{_clip(reference, 160)}。"
                           f"{_clip(str(question.get('analysis') or ''), 180)}"
                           "（演示口径：以上为基于题库标准答案的模板化讲解，在线真模型会给出更细的知识点拆解。）")
        else:
            explanation = (f"该题来自待校验题库（原文档未附标准答案），知识点属于「{cat} · {sub}」。"
                           f"题干：{stem}。这里不提供标准答案，建议结合教材/课堂笔记核对；"
                           "可点击相关资源或去资源库查阅对应知识点。")
        key_points = [f"知识点：{cat} · {sub}", f"标准答案：{_clip(reference, 60)}" if verified else "原题未附标准答案，请核对教材"]
        if question.get("analysis"):
            key_points.append(_clip(str(question.get("analysis")), 70))
        return {"explanation": explanation, "keyPoints": key_points[:4]}

    def resource_reason(self, keywords: list[str], resources: list[dict],
                        profile: dict | None = None) -> dict:
        kws = [str(k).strip() for k in (keywords or []) if str(k).strip()]
        reasons: dict[str, str] = {}
        for r in resources:
            rid = r.get("id")
            if not rid:
                continue
            hay = " ".join([r.get("title") or "", r.get("note") or "",
                            " ".join(r.get("tags") or [])])
            hit = next((k for k in kws if k in hay), None)
            if hit:
                why = f"命中关键词「{hit}」"
            elif kws:
                why = f"与「{kws[0]}」同属本课时拓展范围"
            else:
                why = "按你的专业与年级匹配"
            note = (r.get("note") or "").strip()
            why += f"：{_clip(note, 48)}" if note else "，可作为课后延伸阅读或动手练习。"
            reasons[rid] = why
        return {"reasons": reasons}

    def home_brief(self, payload: dict) -> dict:
        stats = payload.get("stats") or {}
        recent = payload.get("recentLessons") or []
        weak = payload.get("weakPoints") or []
        lessons = int(stats.get("lessons") or 0)
        if not lessons or not recent:
            return {
                "headline": "还没有课堂记录：上传一段课堂录音，AI 会自动产出速览、自测题与学习计划。",
                "points": [
                    "上传录音 → 自动转写、对齐课件页、标出疑点",
                    "课时生成后自动产出 AI 速览、3 道随堂自测与学习计划",
                    "学习计划的每条资源都附带推荐理由",
                ],
                "suggestion": {"text": "上传第一段课堂录音，体验全自动产出", "label": "去上传",
                               "action": "upload", "lessonId": None},
            }
        latest = recent[0]
        title = _clip(latest.get("title") or latest.get("lessonId") or "最近课时", 24)
        lid = latest.get("lessonId")
        points: list[str] = [f"最近在学《{title}》，已保存 {lessons} 个课时。"]
        if weak:
            names = "、".join(_clip(w.get("stem") or "错题", 18).rstrip("？?。.！!") for w in weak[:2])
            points.append(f"有 {int(stats.get('weakCount') or len(weak))} 个薄弱点待巩固：{names}。")
        else:
            points.append("目前没有判错的薄弱点，保持这个节奏。")
        streak = int(stats.get("checkinStreak") or 0)
        if stats.get("todayCheckedIn"):
            points.append(f"今天已打卡，已连续打卡 {streak} 天。")
        else:
            points.append("今天还没打卡" + (f"（已连续 {streak} 天，别断）" if streak else "") + "。")
        total = int(stats.get("planItemsTotal") or 0)
        done = int(stats.get("planItemsDone") or 0)
        if total:
            points.append(f"学习计划完成 {done}/{total} 项。")
        if weak:
            suggestion = {"text": f"先回《{title}》看错题解析，再用提示阶梯重做一遍。",
                          "label": "去巩固", "action": "lesson", "lessonId": lid}
        elif total and done < total:
            suggestion = {"text": f"继续推进《{title}》的学习计划，完成剩余 {total - done} 项。",
                          "label": "去学习", "action": "plan", "lessonId": lid}
        else:
            suggestion = {"text": f"回到《{title}》做一次随堂自测，或上传新的课堂录音。",
                          "label": "去自测", "action": "lesson", "lessonId": lid}
        return {"headline": f"最近在学《{title}》：{'有薄弱点待巩固' if weak else '节奏不错，继续保持'}。",
                "points": points[:4], "suggestion": suggestion}

    def page_notes(self, lesson: dict) -> list[dict]:
        """逐页学习笔记（演示口径确定性模板）：四段式讲解＋4~5 条要点＋知识扩展＋易错点。"""
        from . import study_notes  # 延迟导入避免循环依赖（study_notes 依赖本模块）
        kws = lesson.get("keywords") or []
        return [study_notes.rule_note({**p, "keywords": kws})
                for p in (lesson.get("pages") or [])]


BRIEF_SINGLE_BUDGET = 26000


def _brief_payload(lesson: dict) -> dict:
    """速览输入：全量转写 + 全部页面要点 + 全部画面 OCR（不做「前 6 段/前 10 页」截断）。"""
    pages = lesson.get("pages") or []
    ocr_pages: list[dict] = []
    for op in lesson.get("ocrPages") or []:
        if isinstance(op, dict) and _squash(op.get("text")):
            ocr_pages.append({"pageNo": op.get("pageNo"), "text": _clip(_squash(op.get("text")), 1600)})
    if not ocr_pages:
        vps = lesson.get("visualPages") or []
        for i, vp in enumerate(vps):
            txt = _squash((vp or {}).get("ocrText"))
            if not txt:
                continue
            pno = None
            if i < len(pages) and pages[i].get("pageNo") is not None:
                pno = pages[i].get("pageNo")
            ocr_pages.append({"pageNo": pno if pno is not None else i + 1,
                              "text": _clip(txt, 1600)})
    payload: dict = {
        "title": lesson.get("title") or "",
        "sentences": [{"id": s["id"], "text": _clip(s["text"], 240),
                       "pageNo": s.get("pageNo")}
                      for s in _lesson_sentences(lesson)],
        "pages": [],
        "doubts": [_clip(d.get("text") or d.get("note") or "", 100)
                   for d in (lesson.get("doubts") or [])[:8]],
    }
    for p in pages:
        pts = []
        for pt in p.get("points") or []:
            txt = pt.get("text") if isinstance(pt, dict) else str(pt)
            if _squash(txt):
                pts.append(_clip(_squash(txt), 120))
        payload["pages"].append({
            "pageNo": p.get("pageNo"),
            "title": _clip(p.get("title") or "", 180),
            "points": pts,
        })
    if ocr_pages:
        payload["ocrPages"] = ocr_pages
    elif lesson.get("visualTexts"):
        # 兼容旧 ctx / 测试夹具里的 visualTexts：全量给，不再只给前 6 段、每段 500 字
        payload["visualTexts"] = [_clip(_squash(v), 1600) for v in lesson.get("visualTexts") or []]
    anchors = ground.tool_anchors(lesson_material_text(lesson))
    payload["materialTools"] = [a["label"] for a in anchors]
    return payload


def _brief_system(lesson: dict, source_text: str, allowed: set[str],
                  anchors: list[dict]) -> str:
    anchor_desc = "；".join(
        f"{a['label']}（材料原文：{'、'.join(a['sourceMentions'])}）"
        if any(m.lower() != a["label"].lower() for m in a["sourceMentions"])
        else a["label"] for a in anchors)
    lock = ""
    if "loadrunner" in allowed and "jmeter" not in allowed:
        lock = ("【事实锁定】本材料的软件是 LoadRunner（画面 OCR 为 HPE Virtual User Generator / "
                "Web Tours），材料中没有 JMeter。headline、points、keywords 一律禁止出现 JMeter，"
                "也不要把 LoadRunner 的虚拟用户（Vuser）/场景配置写成 JMeter 的线程组/线程数；"
                "并发规模统一写「虚拟用户（Vuser）」或「并发用户数」，不要生造「Vuser线程」这类混合词；"
                "转写里的口语或同音词不能覆盖画面 OCR 显示的软件。")
    elif "jmeter" in allowed and "loadrunner" not in allowed:
        lock = ("【事实锁定】本材料的软件是 JMeter（Apache JMeter），材料中没有 LoadRunner。"
                "headline、points、keywords 一律禁止出现 LoadRunner / VuGen / Web Tours。")
    elif anchors:
        lock = ("【事实锁定】材料中明确出现的实体/技术名：" + anchor_desc +
                "。输出禁止写入材料中没有出现的工具、数据库、操作系统、编程语言、框架或协议名，"
                "不要用同类技术替换材料里的技术。")
    else:
        lock = ("【事实锁定】材料中没有出现任何具体工具/数据库/操作系统/编程语言/框架名，"
                "输出不要主动写具体软件或产品名；只使用材料里的学科术语。")
    system = (
        "你是课堂学习助手「课镜」。根据课时的转写句子、画面 OCR 文本与课件页，生成扫一眼就能回顾全课的速览。"
        '只输出 JSON：{"headline": "一句话速览（≤40字）", '
        '"points": [{"text": "要点（≤60字，基于原文，不要编造）", '
        '"sentenceId": "支撑该要点的原句 id（没有就 null）", '
        '"pageNo": 1, '
        '"quote": "从原句或画面 OCR 逐字摘录的支撑原文片段（≤60字，必须原样出现在输入材料里；找不到就 null）"}], '
        '"keywords": ["3~5 个知识点关键词（2~6 字，用教材/课程里的常用术语，便于检索资源，如「导数」「洛必达法则」，不要生造长组合词）"]}。'
        "points 给 3~5 条；每条要点必须至少有一句原文或一页画面 OCR 明确支撑，不能凭常识补写材料里没有的数字/结论；"
        "sentenceId 只能取自输入的 sentences[].id；pageNo 只能取自 pages[].pageNo / ocrPages[].pageNo；"
        "quote 尽量逐字摘录（优先画面 OCR 中能直接支撑要点的文字），系统会按 quote 自动校正引用；"
        "找不到支撑依据的要点请直接删掉，不要硬写。"
        "【事实铁律】所有具体软件/工具/产品/数据库/语言/协议名必须来自材料原文；材料里没有出现过的具名实体，"
        "一律禁止写进 headline/points/keywords，绝不能把材料中的工具替换成同类工具。"
        "画面 OCR（ocrPages/pages[].title/visualTexts）里的软件标题栏是最可靠依据；转写可能有同音字或口误，"
        "二者冲突时以画面 OCR 为准；术语也要遵循画面所示软件的体系，不要套用其他同类工具的说法。"
        + "\n" + lock
        + "\n若 sentences 为空（静音录屏没有转写），就依据 pages[].title/points 与 ocrPages（画面 OCR 文字）概括，"
        "sentenceId 填 null 并绑定 pageNo。")
    return system


def _brief_feedback(bad: list[str], jargon: list[str], ev_issues: list[str],
                    anchors: list[dict]) -> str:
    notes: list[str] = []
    if bad:
        actual = "、".join(a["label"] for a in anchors) or "（材料没有具名实体）"
        notes.append(f"上一次输出出现了材料中不存在的实体名：{'、'.join(bad)}。"
                     f"材料实际实体是：{actual}。禁止再次出现上述不存在的名字。")
    if jargon:
        notes.append(f"上一次输出还残留了 JMeter 术语：{'、'.join(jargon)}。"
                     "本材料是 LoadRunner，请改用「虚拟用户（Vuser）」"
                     "「场景组」等 LoadRunner 术语，禁止出现这些 JMeter 术语。")
    if ev_issues:
        notes.append("以下要点未通过证据校验：" + "；".join(ev_issues[:3]) +
                     "。请删除无依据的要点，或改写为材料原文能直接支撑的表述，"
                     "并为每条要点填写逐字摘录的 quote（找不到就换一条有依据的要点）。")
    return ("\n\n【必须重写】" + " ".join(notes) +
            " 请严格按画面 OCR 与转写重新输出完整 JSON，并同步修正被带偏的术语与引用。")


def _parse_brief_data(data: dict, valid_ids: set[str], valid_pages: set[int],
                      max_points: int = 5, require_headline: bool = True) -> dict:
    headline = data.get("headline")
    points = data.get("points")
    keywords = data.get("keywords")
    if require_headline and (not isinstance(headline, str) or not headline.strip()):
        raise AIError(f"dashscope lesson_brief 输出不符合约定: "
                      f"{json.dumps(data, ensure_ascii=False)[:300]}")
    if not isinstance(points, list) or not points:
        raise AIError(f"dashscope lesson_brief 输出不符合约定: "
                      f"{json.dumps(data, ensure_ascii=False)[:300]}")
    if keywords is None:
        keywords = []
    if not isinstance(keywords, list) or not all(isinstance(k, str) for k in keywords):
        raise AIError(f"dashscope lesson_brief 输出不符合约定: "
                      f"{json.dumps(data, ensure_ascii=False)[:300]}")
    out_points: list[dict] = []
    for p in points[:max_points]:
        if not isinstance(p, dict) or not isinstance(p.get("text"), str) \
                or not p["text"].strip():
            raise AIError(f"dashscope lesson_brief 要点结构非法: "
                          f"{json.dumps(p, ensure_ascii=False)[:200]}")
        sid = p.get("sentenceId")
        pno = p.get("pageNo")
        try:
            pno_int = int(pno) if pno is not None and int(pno) in valid_pages else None
        except (TypeError, ValueError):
            pno_int = None
        quote = p.get("quote") or p.get("evidenceQuote") or p.get("evidence") or ""
        item = {"text": _clip(p["text"], 80),
                "sentenceId": sid if sid in valid_ids else None}
        if pno_int is not None:
            item["pageNo"] = pno_int
        if isinstance(quote, str) and quote.strip():
            item["quote"] = _clip(_squash(quote), 80)
        out_points.append(item)
    kws = [_clip(k.strip(), 16) for k in keywords if isinstance(k, str) and k.strip()][:5]
    return {"headline": _clip((headline or "").strip(), 60), "points": out_points,
            "keywords": kws or ["课堂讲解"]}


def _quiz_claim(q: dict) -> str:
    opts = q.get("options") or []
    idx = q.get("answerIndex")
    correct = ""
    if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(opts):
        correct = str(opts[idx])
    return _squash(str(q.get("stem") or "") + " " + correct)


def _parse_quiz_questions(data: dict, count: int, valid_ids: set[str] | None = None,
                          valid_pages: set[int] | None = None) -> list[dict]:
    questions = data.get("questions")
    if not isinstance(questions, list) or len(questions) != count:
        raise AIError(f"dashscope make_quiz 题数不符（期望 {count}）: "
                      f"{json.dumps(data, ensure_ascii=False)[:300]}")
    out: list[dict] = []
    for q in questions:
        if not isinstance(q, dict):
            raise AIError(f"dashscope make_quiz 题目结构非法: {str(q)[:200]}")
        opts = q.get("options")
        idx = q.get("answerIndex")
        if not isinstance(q.get("stem"), str) or not q["stem"].strip() \
                or not isinstance(opts, list) or len(opts) != 4 \
                or not all(isinstance(o, str) and o.strip() for o in opts) \
                or not isinstance(idx, int) or isinstance(idx, bool) \
                or not 0 <= idx <= 3 \
                or not isinstance(q.get("analysis"), str):
            raise AIError(f"dashscope make_quiz 题目结构非法: "
                          f"{json.dumps(q, ensure_ascii=False)[:300]}")
        item = {"stem": q["stem"].strip(), "options": [o.strip() for o in opts],
                "answerIndex": idx, "analysis": q["analysis"].strip()}
        sid = q.get("sentenceId")
        if isinstance(sid, str) and sid.strip() and (valid_ids is None or sid in valid_ids):
            item["sentenceId"] = sid.strip()
        pno = q.get("pageNo")
        if pno is not None:
            try:
                pno_i = int(pno)
                if valid_pages is None or pno_i in valid_pages:
                    item["pageNo"] = pno_i
            except (TypeError, ValueError):
                pass
        quote = q.get("quote") or q.get("evidenceQuote") or ""
        if isinstance(quote, str) and quote.strip():
            item["quote"] = _clip(_squash(quote), 100)
        out.append(item)
    return out


_BLOCK_LINE_RE = re.compile(r"^【(?:原句\s+(\S+)|画面第(\d+)页)】(.*)$")


def extractive_quiz(context_texts: list[str], count: int = 3) -> list[dict]:
    """确定性兜底自测：直接取材料原句作正确选项，干扰项语义明显错误；100% 有原文依据。
    仅当真模型两次仍无法通过事实/证据/选项质检时使用，由调用方诚实标 provider=rule-fallback。"""
    count = max(1, min(5, int(count)))
    cands: list[dict] = []
    for block in context_texts or []:
        for raw_line in str(block).splitlines():
            line = raw_line.strip()
            if not line:
                continue
            sid, pno, text = None, None, line
            m = _BLOCK_LINE_RE.match(line)
            if m:
                sid = m.group(1)
                pno = int(m.group(2)) if m.group(2) else None
                text = m.group(3).strip()
            else:
                text = re.sub(r"^(?:【[^】]+】|\s*[-*•]\s*)", "", line).strip()
            text = _squash(text)
            if len(text) < 12:
                continue
            snippet = text if len(text) <= 56 else text[:55] + "…"
            if any(ground.evidence_score(snippet, c["text"]) >= 0.9 for c in cands):
                continue
            item = {"snippet": snippet, "sentenceId": sid, "pageNo": pno, "text": text}
            cands.append(item)
    if not cands:
        cands = [{"snippet": "本课时课堂讲解的核心内容", "sentenceId": None,
                  "pageNo": None, "text": "本课时课堂讲解的核心内容"}]
    # 时间轴均匀抽取：开头 / 中段 / 结尾
    picked: list[dict] = []
    n = len(cands)
    for i in range(count):
        idx = min(n - 1, int(round(i * (n - 1) / max(1, count - 1)))) if count > 1 else 0
        if idx in [c.get("_idx") for c in picked]:
            for j in range(n):
                if j not in [c.get("_idx") for c in picked]:
                    idx = j
                    break
        c = dict(cands[idx])
        c["_idx"] = idx
        picked.append(c)
    distractors = [
        "该内容与本课堂讲解无关，可以直接忽略",
        "该说法只适用于其他课程，本课堂没有出现",
        "其结论与课堂原句完全相反，应全部推翻",
    ]
    out: list[dict] = []
    for k, c in enumerate(picked):
        correct_idx = k % 4
        opts = list(distractors)
        opts.insert(correct_idx, "课堂原句强调：" + c["snippet"])
        q = {
            "stem": f"关于课堂原句「{c['snippet']}」，下列理解最准确的是？",
            "options": opts, "answerIndex": correct_idx,
            "analysis": f"材料原句为「{c['snippet']}」，正确选项与原文一致；"
                        "其余选项均与课堂原句矛盾或无依据。（规则兜底题，直接取自课程材料）",
            "quote": c["snippet"],
        }
        if c.get("sentenceId"):
            q["sentenceId"] = c["sentenceId"]
        if c.get("pageNo") is not None:
            q["pageNo"] = c["pageNo"]
        out.append(q)
    return out


def _chat_citation_relevant(sent_text: str, answer: str, question: str) -> bool:
    st = ground.claim_terms(sent_text)
    at = ground.claim_terms(answer) | ground.claim_terms(question)
    if not st or not at:
        return False
    overlap = len(st & at)
    return overlap >= 2 and (overlap / max(1, len(st)) >= 0.12 or overlap / max(1, len(at)) >= 0.06)


def _fallback_chat(lesson: dict, question: str) -> dict:
    """学伴回答两次仍事实越界时的材料兜底：直接摘录最相关的原句/画面要点。"""
    sentences = _lesson_sentences(lesson)
    qterms = ground.claim_terms(question)
    scored = []
    for s in sentences:
        st = ground.claim_terms(s["text"])
        scored.append((len(st & qterms), s.get("startMs") or 0, s))
    scored.sort(key=lambda x: (-x[0], x[1]))
    picked = [s for _, _, s in scored[:2]] if sentences else []
    lines = ["根据课堂材料整理（AI 回答未通过事实校验，以下为材料原文摘录）："]
    if picked:
        for i, s in enumerate(picked, 1):
            lines.append(f"{i}. {_clip(s['text'], 120)}（原句 {s['id']}）")
        cits = [s["id"] for s in picked]
    else:
        page_points = []
        for p in lesson.get("pages") or []:
            for pt in p.get("points") or []:
                if _squash(pt):
                    page_points.append(_clip(_squash(pt), 100))
        for i, txt in enumerate(page_points[:2], 1):
            lines.append(f"{i}. {txt}")
        cits = []
    return {"answer": "\n".join(lines), "citations": cits[:3], "followups": [],
            "_provider": "rule-fallback"}


class DashscopeAI(BaseAI):
    """qwen-plus 真实生成（百炼 compatible-mode）。需要 ASR_API_KEY。"""

    name = "dashscope"
    URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
    MODEL = "qwen-plus"

    def __init__(self):
        self.api_key = config.ASR_API_KEY

    def _require_key(self):
        if not self.api_key:
            raise AIConfigError(
                "AI_PROVIDER=dashscope 未配置 ASR_API_KEY：请在 classlens/.env 填写"
                "百炼 API Key（与云 ASR 共用），或改 AI_PROVIDER=mock。")

    def _chat_json(self, system: str, user: str, timeout: float = 30,
                   max_tokens: int | None = None) -> dict:
        """要求 JSON 输出；解析/校验失败重试 1 次，仍失败抛 AIError（不静默）。"""
        self._require_key()
        import httpx

        body = {
            "model": self.MODEL,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "response_format": {"type": "json_object"},
            "temperature": 0.2,
        }
        if max_tokens:
            body["max_tokens"] = int(max_tokens)
        headers = {"Authorization": f"Bearer {self.api_key}",
                   "Content-Type": "application/json"}
        last_err = "未知错误"
        for _attempt in range(2):  # 首次 + 解析失败重试 1 次
            try:
                with httpx.Client(timeout=timeout) as client:
                    r = client.post(self.URL, json=body, headers=headers)
                if r.status_code != 200:
                    raise AIError(f"dashscope HTTP {r.status_code}: {r.text[:300]}")
                choice = r.json()["choices"][0]
                content = choice["message"]["content"]
                finish = str(choice.get("finish_reason") or "")
                try:
                    return json.loads(content)
                except Exception as e:  # noqa: BLE001 —— 截断/非法 JSON 给出可定位原因
                    if finish == "length":
                        raise AIError(
                            f"dashscope 输出被 max_tokens={body.get('max_tokens')} 截断"
                            f"（finish_reason=length，内容 {len(content)} 字符）") from e
                    raise
            except AIError:
                raise
            except Exception as e:  # noqa: BLE001 —— 网络/解析失败统一重试口径
                last_err = f"{type(e).__name__}: {e}"
        raise AIError(f"dashscope 返回解析失败（已重试 1 次）: {last_err}")

    def explain(self, context_text: str, question: str | None = None) -> dict:
        system = ("你是课堂助教。根据课堂原句生成中文解释，只输出 JSON："
                  '{"text": "解释正文（概念拆解/前提条件/常见误区）", '
                  '"keywords": ["驱动资源检索的关键词", "..."]}。keywords 1~6 个。')
        user = f"课堂原句：{context_text}"
        if question:
            user += f"\n学生追问：{question}"
        data = self._chat_json(system, user)
        text = data.get("text")
        keywords = data.get("keywords")
        if not isinstance(text, str) or not text.strip() \
                or not isinstance(keywords, list) or not keywords \
                or not all(isinstance(k, str) and k.strip() for k in keywords):
            raise AIError(f"dashscope explain 输出不符合约定: {json.dumps(data, ensure_ascii=False)[:300]}")
        return {"text": text.strip(), "keywords": [k.strip() for k in keywords][:6]}

    def _verify_quiz_answers(self, questions: list[dict], chunks: list[dict],
                             source_text: str, allowed: set[str], count: int,
                             context_texts: list[str]) -> list[dict]:
        """答案二次复核：让模型只依据材料独立作答并核对，不一致的题替换为原文兜底题。"""
        # 复核材料同样覆盖全课：优先用已按时间轴分块的 context_texts（开头/中段/结尾都在），
        # 不再只截取证据块拼接的前 9000 字，避免长课后半段题目被误判存疑。
        material = "\n\n".join(str(t) for t in (context_texts or []) if str(t).strip())
        if not material.strip():
            material = "\n".join(c["text"] for c in chunks)
        payload = {
            "material": _clip(material, 14000),
            "questions": [{
                "index": i, "stem": q["stem"], "options": q["options"],
                "proposedAnswerIndex": q["answerIndex"], "analysis": q["analysis"],
            } for i, q in enumerate(questions)],
        }
        system = (
            "你是审题质检员。只依据给定 material 逐题复核单选题：先独立作答，不要盲从 proposedAnswerIndex；"
            "检查①答案是否唯一且由材料明确支持；②四个选项是否互不相同、语义不近似；③解析是否与答案一致。"
            '只输出 JSON：{"results": [{"index": 0, "answerIndex": 独立作答的 0~3 索引, '
            '"ok": true/false, "reason": "≤40字理由"}]}。'
            "ok=true 仅当题目清晰、选项无近似、你的独立答案与 proposedAnswerIndex 相同且解析无矛盾；"
            "否则 ok=false。results 必须覆盖每一题。"
        )
        data = self._chat_json(system, json.dumps(payload, ensure_ascii=False))
        results = data.get("results")
        if not isinstance(results, list):
            raise AIError("dashscope 答案复核输出不符合约定")
        by_idx: dict[int, dict] = {}
        for r in results:
            if isinstance(r, dict) and isinstance(r.get("index"), int) \
                    and not isinstance(r.get("index"), bool) and 0 <= r["index"] < count:
                by_idx[r["index"]] = r
        if len(by_idx) < count:
            raise AIError("dashscope 答案复核结果不完整")
        fallback = extractive_quiz(context_texts, count)
        out: list[dict] = []
        for i, q in enumerate(questions):
            r = by_idx.get(i) or {}
            rev_idx = r.get("answerIndex")
            ok = r.get("ok") is True
            if ok and isinstance(rev_idx, int) and not isinstance(rev_idx, bool) \
                    and rev_idx == q["answerIndex"]:
                nq = dict(q)
                nq["answerChecked"] = True
                out.append(nq)
            else:
                # 复核不一致/存疑：替换为直接取自材料原句的确定性题，绝不带着存疑答案下发
                fq = dict(fallback[i % len(fallback)])
                fq["answerChecked"] = True
                fq["reviewReplaced"] = True
                out.append(fq)
        text = "\n".join(
            [q["stem"] + " " + " ".join(q["options"]) + " " + q["analysis"] for q in out])
        if ground.entity_violations(text, source_text) \
                or ground.terminology_violations(text, allowed):
            raise AIError("答案复核替换后的题目仍未通过事实校验")
        return out

    def make_quiz(self, context_texts: list[str], count: int,
                  material_hints: list[str] | None = None,
                  evidence_chunks: list[dict] | None = None) -> list[dict]:
        count = max(1, min(5, int(count)))
        hints = [str(h).strip() for h in (material_hints or []) if str(h).strip()]
        chunks = list(evidence_chunks or [])
        source_text = "\n".join(list(context_texts or []) + hints)
        allowed = ground.mentioned_families(source_text)
        anchors = ground.tool_anchors(source_text)
        lock = ""
        if "loadrunner" in allowed and "jmeter" not in allowed:
            lock = ("【事实锁定】本材料软件为 LoadRunner（画面 OCR 可能显示 HPE Virtual User Generator），"
                    "题目与解析禁止出现 JMeter，也不要用线程组/线程数等 JMeter 术语；"
                    "统一写「虚拟用户（Vuser）」「场景组」。")
        elif "jmeter" in allowed and "loadrunner" not in allowed:
            lock = ("【事实锁定】本材料软件为 JMeter（Apache JMeter），"
                    "题目与解析禁止出现 LoadRunner / VuGen / Web Tours。")
        elif anchors:
            labels = "、".join(a["label"] for a in anchors)
            lock = ("【事实锁定】材料中明确出现的实体/技术名：" + labels +
                    "；题干、选项、解析不得出现材料中没有的工具/数据库/操作系统/语言/框架名。")
        system = ("你是命题助手。根据按时间轴给出的课堂材料出单选题，只输出 JSON："
                  '{"questions": [{"stem": "题干", "options": ["A", "B", "C", "D"], '
                  '"answerIndex": 0, "analysis": "解析（说明正确项的材料依据）", '
                  '"sentenceId": "支撑题目的原句 id（没有就 null）", "pageNo": 1, '
                  '"quote": "逐字摘录的支撑原文片段（≤60字，必须原样出现在材料里；找不到就 null）"}]}。'
                  f"恰好 {count} 题，每题 4 个选项，answerIndex 为 0~3 的整数。"
                  "题目要覆盖材料开头、中段、结尾的不同知识点（不要都来自同一页/同一句）；"
                  "四个选项必须互不相同、语义不近似，不要用「以上都对/以上都不对」凑数；"
                  "每题只有一个正确答案且必须能由材料明确推出，不能靠常识补写材料外的数字或结论。"
                  "【事实铁律】题干/选项/解析中出现的具体软件、工具、产品、数据库、语言、协议名必须来自课堂材料或画面 OCR 提示，"
                  "禁止用同类工具替换（如把 LoadRunner 写成 JMeter）。"
                  + (("\n" + lock) if lock else ""))
        base_user = "课堂材料（按时间轴分块，覆盖全课开头到结尾）：\n" + "\n\n".join(context_texts or ["课堂讲解"])
        if hints:
            base_user += "\n\n材料事实锚点（用于锁定实体/术语，不要照抄无关噪声）：\n" + "\n".join(hints[:6])
        if chunks:
            base_user += "\n\n提示：引用原句用 sentenceId（如 s_12），引用画面用 pageNo；quote 必须逐字摘录，系统会按 quote 校验并纠正引用。"
        bad: list[str] = []
        jargon: list[str] = []
        ev_issues: list[str] = []
        opt_issues: list[str] = []
        last_out: list[dict] | None = None
        for _attempt in range(2):
            user = base_user
            if bad or jargon or ev_issues or opt_issues:
                notes = []
                if bad:
                    notes.append(f"上一次输出出现了材料中不存在的实体名：{'、'.join(bad[:6])}")
                if jargon:
                    notes.append(f"上一次输出残留了 JMeter 术语：{'、'.join(jargon)}，请改成 LoadRunner 口径")
                if ev_issues:
                    notes.append("证据校验未通过：" + "；".join(ev_issues[:3]))
                if opt_issues:
                    notes.append("选项质检未通过：" + "；".join(opt_issues[:3]))
                user += ("\n\n【必须重写】" + "；".join(notes) +
                         "。请严格按课堂材料与画面 OCR 重新出题，确保每题有原文依据、四个选项互不近似、答案唯一正确。")
            data = self._chat_json(system, user)
            out = _parse_quiz_questions(data, count)
            bad = []
            jargon = []
            ev_issues = []
            opt_issues = []
            for i, q in enumerate(out):
                oq = ground.options_quality_violations(q["options"])
                if oq:
                    opt_issues.append(f"第{i + 1}题：{'；'.join(oq)}")
                if chunks:
                    claim = _quiz_claim(q)
                    ev = bind_claim_evidence(claim, chunks, q.get("sentenceId"),
                                             q.get("pageNo"), q.get("quote") or "")
                    if ev is None:
                        ev = bind_claim_evidence(claim + " " + q.get("analysis", ""), chunks,
                                                 q.get("sentenceId"), q.get("pageNo"),
                                                 q.get("quote") or "")
                    if ev is None:
                        ev_issues.append(f"第{i + 1}题在材料中找不到支撑依据")
                    else:
                        q["sentenceId"] = ev.get("sentenceId")
                        if ev.get("pageNo") is not None:
                            q["pageNo"] = ev["pageNo"]
                        else:
                            q.pop("pageNo", None)
                        if ev.get("quote"):
                            q["quote"] = ev["quote"]
                        else:
                            q.pop("quote", None)
            quiz_text = "\n".join(
                [q["stem"] + " " + " ".join(q["options"]) + " " + q["analysis"] for q in out])
            bad = ground.entity_violations(quiz_text, source_text)
            jargon = ground.terminology_violations(quiz_text, allowed)
            last_out = out
            if not bad and not jargon and not ev_issues and not opt_issues:
                if chunks:
                    return self._verify_quiz_answers(out, chunks, source_text, allowed,
                                                     count, context_texts)
                return out
        if last_out is not None and not bad and not ev_issues and not opt_issues:
            fixed = []
            for q in last_out:
                fixed.append({
                    **q,
                    "stem": ground.normalize_terminology(q["stem"], allowed),
                    "options": [ground.normalize_terminology(o, allowed) for o in q["options"]],
                    "analysis": ground.normalize_terminology(q["analysis"], allowed),
                })
            fixed_text = "\n".join(
                [q["stem"] + " " + " ".join(q["options"]) + " " + q["analysis"] for q in fixed])
            if not ground.entity_violations(fixed_text, source_text) \
                    and not ground.terminology_violations(fixed_text, allowed):
                if chunks:
                    return self._verify_quiz_answers(fixed, chunks, source_text, allowed,
                                                     count, context_texts)
                return fixed
        reason = "、".join((bad or jargon or ev_issues or opt_issues)[:3]) or "事实/证据校验失败"
        raise AIError(f"dashscope make_quiz 未通过事实与证据校验: {reason}")

    # ---------- AI 无处不在 v1：qwen-plus 真实生成 ----------
    def _lesson_brief_long(self, lesson: dict, source_text: str, allowed: set[str],
                           anchors: list[dict], system: str) -> dict:
        """长课分块速览：按时间轴切段提取要点再确定性合并，确保后半段也进模型上下文。"""
        chunks = evidence_chunks(lesson)
        blocks = timeline_blocks(lesson, n_blocks=4, block_chars=7000)
        if not blocks:
            return _fallback_brief(lesson)
        valid_ids = {s["id"] for s in _lesson_sentences(lesson)}
        valid_pages = self._valid_pages(lesson)
        all_points: list[dict] = []
        kw_order: list[str] = []
        kw_count: dict[str, int] = {}
        headline = ""
        for i, block in enumerate(blocks):
            part_payload = {
                "title": lesson.get("title") or "",
                "part": f"全课按时间轴切分为 {len(blocks)} 段，这是第 {i + 1} 段",
                "timelineBlock": block,
                "materialTools": [a["label"] for a in anchors],
            }
            try:
                data = self._chat_json(system, json.dumps(part_payload, ensure_ascii=False))
                parsed = _parse_brief_data(data, valid_ids, valid_pages,
                                           max_points=4, require_headline=False)
            except AIError:
                continue
            for p in parsed["points"]:
                if ground.entity_violations(p["text"], source_text):
                    continue
                ev = bind_claim_evidence(p["text"], chunks, p.get("sentenceId"),
                                         p.get("pageNo"), p.get("quote") or "")
                if ev is None:
                    continue
                item = {"text": p["text"], "sentenceId": ev.get("sentenceId")}
                if ev.get("pageNo") is not None:
                    item["pageNo"] = ev["pageNo"]
                if ev.get("quote"):
                    item["quote"] = ev["quote"]
                if any(ground.normalize_for_match(x["text"]) == ground.normalize_for_match(item["text"])
                       or ground.evidence_score(item["text"], x["text"]) >= 0.82
                       for x in all_points):
                    continue
                all_points.append(item)
            for k in parsed.get("keywords") or []:
                if k and not ground.entity_violations(k, source_text):
                    if k not in kw_count:
                        kw_order.append(k)
                    kw_count[k] = kw_count.get(k, 0) + 1
            hl = parsed.get("headline") or ""
            if hl and not headline and not brief_grounding_violations(
                    {"headline": hl, "points": [], "keywords": []}, source_text):
                headline = hl
        if len(all_points) < 2:
            return _fallback_brief(lesson)
        kws = sorted(kw_order, key=lambda k: (-kw_count.get(k, 0), kw_order.index(k)))[:5]
        if not kws:
            kws = _lesson_keywords(source_text, 5)
        if not headline:
            if len(kws) > 1:
                headline = f"本课时分 {len(blocks)} 段，围绕「{kws[0]}」「{kws[1]}」等知识点展开"
            else:
                headline = f"本课时分 {len(blocks)} 段，重点讲解「{kws[0]}」"
        out = {"headline": _clip(headline, 60), "points": all_points[:6],
               "keywords": kws or ["课堂讲解"]}
        if brief_grounding_violations(out, source_text):
            out = _normalize_brief_terms(out, source_text)
        if brief_grounding_violations(out, source_text) or len(out["points"]) < 2:
            return _fallback_brief(lesson)
        return out

    @staticmethod
    def _valid_pages(lesson: dict) -> set[int]:
        out: set[int] = set()
        for p in lesson.get("pages") or []:
            try:
                if p.get("pageNo") is not None:
                    out.add(int(p["pageNo"]))
            except (TypeError, ValueError):
                pass
        for op in lesson.get("ocrPages") or []:
            try:
                if (op or {}).get("pageNo") is not None:
                    out.add(int(op["pageNo"]))
            except (TypeError, ValueError):
                pass
        if not out and lesson.get("visualTexts"):
            out |= set(range(1, len(lesson.get("visualTexts") or []) + 1))
        return out

    def lesson_brief(self, lesson: dict) -> dict:
        source_text = lesson_material_text(lesson)
        allowed = ground.mentioned_families(source_text)
        anchors = ground.tool_anchors(source_text)
        system = _brief_system(lesson, source_text, allowed, anchors)
        payload = _brief_payload(lesson)
        if len(json.dumps(payload, ensure_ascii=False)) > BRIEF_SINGLE_BUDGET:
            return self._lesson_brief_long(lesson, source_text, allowed, anchors, system)
        valid_ids = {s["id"] for s in _lesson_sentences(lesson)}
        valid_pages = self._valid_pages(lesson)
        bad: list[str] = []
        jargon: list[str] = []
        ev_issues: list[str] = []
        last_out: dict | None = None
        last_orig_n = 0
        for _attempt in range(2):
            user = json.dumps(payload, ensure_ascii=False)
            if bad or jargon or ev_issues:
                user += _brief_feedback(bad, jargon, ev_issues, anchors)
            data = self._chat_json(system, user)
            out = _parse_brief_data(data, valid_ids, valid_pages)
            last_orig_n = len(out["points"])
            out, ev_issues = ground_brief_points(out, lesson)
            # 关键词里的材料外专名单独剔除（不影响其他正确关键词）
            clean_kws = [k for k in out.get("keywords") or []
                         if k and not brief_grounding_violations(
                             {"headline": "", "points": [], "keywords": [k]}, source_text)]
            out["keywords"] = clean_kws[:5] or ["课堂讲解"]
            bad = ground.entity_violations(brief_output_text(out), source_text)
            jargon = ground.terminology_violations(brief_output_text(out), allowed)
            last_out = out
            need_n = min(2, max(1, last_orig_n)) if last_orig_n >= 2 else 1
            if not bad and not jargon and not ev_issues and len(out["points"]) >= need_n:
                return out
        if last_out is not None and not bad:
            fixed = _normalize_brief_terms(last_out, source_text)
            fixed["keywords"] = [k for k in fixed.get("keywords") or []
                                 if not brief_grounding_violations(
                                     {"headline": "", "points": [], "keywords": [k]}, source_text)][:5] \
                or ["课堂讲解"]
            if not brief_grounding_violations(fixed, source_text) \
                    and len(fixed.get("points") or []) >= 2:
                return fixed
        # 两次仍把实体张冠李戴/无依据：不持久化错误内容，改用材料原句确定性兜底并如实标注
        return _fallback_brief(lesson)

    def chat(self, lesson: dict, question: str, history: list[dict] | None = None) -> dict:
        sentences = _lesson_sentences(lesson)
        valid_ids = {s["id"] for s in sentences}
        source_text = lesson_material_text(lesson)
        anchors = ground.tool_anchors(source_text)
        payload_pages = []
        for p in lesson.get("pages") or []:
            pts = []
            for pt in p.get("points") or []:
                txt = pt.get("text") if isinstance(pt, dict) else str(pt)
                if _squash(txt):
                    pts.append(_clip(_squash(txt), 120))
            payload_pages.append({"pageNo": p.get("pageNo"), "title": _clip(p.get("title") or "", 180),
                                  "points": pts})
        payload_ocr = [{"pageNo": op.get("pageNo"), "text": _clip(_squash(op.get("text")), 1200)}
                       for op in (lesson.get("ocrPages") or []) if _squash((op or {}).get("text"))]
        if not payload_ocr and lesson.get("visualTexts"):
            payload_ocr = [{"pageNo": i + 1, "text": _clip(_squash(t), 1200)}
                           for i, t in enumerate(lesson.get("visualTexts") or []) if _squash(t)]
        fact = ""
        if anchors:
            fact = ("【事实锁定】材料中明确出现的实体/技术名：" +
                    "、".join(a["label"] for a in anchors) +
                    "；回答只能使用这些实体，禁止把材料里的工具/数据库/语言/协议替换成同类名称。")
        elif source_text.strip():
            fact = "【事实锁定】材料没有出现具体工具/产品名，回答不要主动写具体产品名。"
        system = (
            "你是课堂问答学伴「课镜」。只依据给出的课时转写与课件 OCR 回答学生问题，不要编造材料之外的事实；"
            "材料里没讲到就直说没讲到，并建议换个问法。用中文、分点、简明作答。"
            '只输出 JSON：{"answer": "回答正文", '
            '"citations": ["真正支撑回答的原句 id，取自 sentences[].id，最多 3 个"], '
            '"followups": ["2~3 个学生可能继续追问的问题"]}。'
            "citations 只能引用真实存在且内容确实支持你回答的原句；没有合适原句就返回空数组，"
            "不要为了凑引用而填不相关的句子。"
            + ("\n" + fact if fact else "") +
            "\n若 sentences 为空（静音录屏没有转写），就只依据 pages[].title/points 与 ocrPages（画面 OCR 文字）回答，"
            "并说明依据来自画面文字；citations 返回空数组。")
        user = json.dumps({
            "title": lesson.get("title") or "",
            "sentences": [{"id": s["id"], "text": _clip(s["text"], 240)} for s in sentences],
            "pages": payload_pages,
            "ocrPages": payload_ocr,
            "history": [{"role": h.get("role"), "content": _clip(h.get("content") or "", 200)}
                        for h in (history or [])[-6:] if isinstance(h, dict)],
            "question": question,
        }, ensure_ascii=False)
        last_answer = ""
        last_cits: list[str] = []
        last_fus: list[str] = []
        bad: list[str] = []
        for attempt in range(2):
            u = user
            if bad:
                u += (f"\n\n【必须重写】上一次回答出现了材料中不存在的实体名：{'、'.join(bad)}。"
                      "请只使用材料里的实体重新回答，禁止再次出现这些名字。")
            data = self._chat_json(system, u)
            answer = data.get("answer")
            if isinstance(answer, list):
                # 真实模型在回答「要点/易错点」类问题时偶发把 answer 输出为字符串数组：拼接为多行要点，后续仍走原实体与引用过滤
                parts = [x.strip() for x in answer if isinstance(x, str) and x.strip()]
                answer = "\n".join(p if p.startswith(("-", "•", "*")) else "• " + p for p in parts)
            if not isinstance(answer, str) or not answer.strip():
                raise AIError(f"dashscope chat 输出不符合约定: {json.dumps(data, ensure_ascii=False)[:300]}")
            answer = answer.strip()
            bad = ground.entity_violations(answer, source_text)
            citations = data.get("citations")
            raw_cits = [c for c in citations if isinstance(c, str) and c in valid_ids] if isinstance(citations, list) else []
            cits: list[str] = []
            sent_by_id = {s["id"]: s["text"] for s in sentences}
            for sid in raw_cits:
                if sid in cits:
                    continue
                if _chat_citation_relevant(sent_by_id.get(sid, ""), answer, question):
                    cits.append(sid)
            if not cits and sentences and not any(k in answer for k in ("没讲到", "没有讲到", "未提到")):
                # 模型漏引时自动补一条与回答词面最相关的原句（只补真实相关的，不硬凑）
                best = max(sentences, key=lambda s: ground.evidence_score(answer, s["text"]))
                if _chat_citation_relevant(best["text"], answer, question) \
                        and ground.evidence_score(answer, best["text"]) >= 0.12:
                    cits.append(best["id"])
            followups = data.get("followups")
            fus = ([f.strip() for f in followups if isinstance(f, str) and f.strip()][:3]
                   if isinstance(followups, list) else [])
            last_answer, last_cits, last_fus = answer, cits[:3], fus
            if not bad:
                return {"answer": answer, "citations": cits[:3], "followups": fus}
        if last_answer and not bad:
            return {"answer": last_answer, "citations": last_cits, "followups": last_fus}
        return _fallback_chat(lesson, question)

    def hint(self, question: dict, level: int) -> dict:
        level = max(1, min(3, int(level)))
        options = question.get("options") or []
        idx = question.get("answerIndex")
        valid_idx = isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(options)
        base: dict = {"stem": question.get("stem") or "", "options": options, "level": level}
        if level == 1:
            guide = ("第 1 级提示（审题方向）：只点出题干关键词与需要回忆的知识点/前提，"
                     "绝对不要说出哪个选项正确，也不要复述正确选项的文字。")
        elif level == 2:
            guide = ("第 2 级提示（排除法）：只排除一个错误选项并说明理由，"
                     "绝对不要说出哪个选项正确，也不要复述正确选项的文字。")
        else:
            base["answer"] = options[idx] if valid_idx else ""
            base["analysis"] = question.get("analysis") or ""
            guide = "第 3 级提示（给答案与解析）：直接给出正确选项字母、内容，并用一两句话解释为什么。"
        system = ("你是课堂自测的提示助手。根据题干与选项给出分级提示，" + guide +
                  ' 只输出 JSON：{"text": "提示内容（中文，1~3 句）"}。')
        data = self._chat_json(system, json.dumps(base, ensure_ascii=False))
        text = data.get("text")
        if not isinstance(text, str) or not text.strip():
            raise AIError(f"dashscope hint 输出不符合约定: {json.dumps(data, ensure_ascii=False)[:300]}")
        if level < 3 and valid_idx and len(options[idx].strip()) >= 3 \
                and options[idx].strip() in text:
            raise AIError("dashscope hint 在低级别提示中泄露了正确选项，已拒绝返回")
        return {"level": level, "revealAnswer": level == 3, "text": text.strip()}

    def classify_resource(self, info: dict) -> dict:
        """qwen-plus 按标准知识分区树归类；非法分区抛 AIError（调用方回退规则并标注）。"""
        tax = []
        for d in rtax.ALL_DOMAINS:
            tax.append({
                "domain": d["key"], "label": d["label"],
                "categories": [{"name": c["name"], "subcategories": c["subcategories"]}
                               for c in d["categories"]],
            })
        system = (
            "你是学习资源分类助手。根据资料标题、来源、简介、标签与正文节选，把资料归入"
            "给定的知识分区树：domain（一级）、category（二级）、subcategory（三级），"
            "必须严格从 taxonomy 给出的枚举值中选择；无法判断时选 other/综合资料/其他资料。"
            "只输出 JSON：{\"domain\": \"...\", \"category\": \"...\", \"subcategory\": \"...\", "
            "\"tags\": [\"2~5个中文知识点标签\"], \"difficulty\": \"入门|进阶|高级\", "
            "\"audience\": \"适合对象（≤12字，如大一/大二/大三）\", "
            "\"summary\": \"一句话摘要（≤70字，不编造原文没有的事实）\", "
            "\"aiReason\": \"归类理由（≤50字，说明命中哪些关键词或内容）\"}。"
        )
        payload = {
            "taxonomy": tax,
            "title": str(info.get("title") or "")[:160],
            "kind": str(info.get("kind") or ""),
            "source": str(info.get("source") or "")[:80],
            "major": str(info.get("major") or ""),
            "grade": str(info.get("grade") or ""),
            "note": str(info.get("note") or "")[:300],
            "tags": info.get("tags") or [],
            "textExcerpt": str(info.get("textExcerpt") or "")[:1800],
        }
        data = self._chat_json(system, json.dumps(payload, ensure_ascii=False), timeout=40)
        norm = rtax.normalize_classification(data)
        if not norm:
            raise AIError(
                f"dashscope 资源归类不在约定分区树内: {json.dumps(data, ensure_ascii=False)[:300]}")
        if not norm.get("summary"):
            norm["summary"] = (str(info.get("note") or "") or
                               f"{info.get('title') or '学习资料'}：{norm['subcategory']}学习资料")[:120]
        if not norm.get("aiReason"):
            norm["aiReason"] = f"按内容主题归入{norm['domainLabel']} › {norm['category']} › {norm['subcategory']}。"
        return norm

    def explain_question(self, question: dict, reference: str, verified: bool = True) -> dict:
        """qwen-plus 搜题讲解：标准答案/参考答案为唯一事实约束，模型只做讲解与知识点扩展。"""
        system = (
            "你是课镜测评的 AI 搜题讲解助教。用户输入已命中题库，下面给出题库题干、选项、"
            "标准答案/参考答案、原解析与校验状态。你只能基于给定内容做通俗讲解、点出易错点和知识点，"
            "严禁修改标准答案，严禁给出与给定标准答案矛盾的结论，也不要编造题库里没有的选项或事实。"
            + ("如果 verified=false：原文档没有提供标准答案，你只能给出参考分析，并在开头明确写"
               "「原题未附标准答案，以下为 AI 参考解析，仅供参考」，不得声称是标准答案。"
               if not verified else "")
            + "只输出 JSON：{\"explanation\": \"2~4 句中文讲解（≤220字）\", "
              "\"keyPoints\": [\"2~4条要点，每条≤40字\"]}。"
        )
        payload = {
            "question": {
                "type": question.get("type"),
                "stem": str(question.get("stem") or "")[:1200],
                "options": question.get("options") or [],
                "category": question.get("category"),
                "subcategory": question.get("subcategory"),
                "analysis": str(question.get("analysis") or "")[:900],
            },
            "reference": str(reference or "")[:900],
            "verified": bool(verified),
        }
        data = self._chat_json(system, json.dumps(payload, ensure_ascii=False), timeout=30)
        explanation = data.get("explanation")
        points = data.get("keyPoints")
        if not isinstance(explanation, str) or not explanation.strip():
            raise AIError(f"dashscope explain_question 输出不符合约定: "
                          f"{json.dumps(data, ensure_ascii=False)[:300]}")
        if not isinstance(points, list):
            points = []
        clean_points = [_clip(str(p), 80) for p in points if isinstance(p, str) and p.strip()][:4]
        return {"explanation": explanation.strip(), "keyPoints": clean_points}

    def resource_reason(self, keywords: list[str], resources: list[dict],
                        profile: dict | None = None) -> dict:
        system = ("你是学习资源推荐助手。根据学习关键词、学生画像与候选资源（标题/类型/来源/简介/标签），"
                  "为每条资源写一句中文推荐理由（≤50字：说明它命中哪个关键词、适合什么场景），"
                  "不要编造资源里没有的内容。只输出 JSON："
                  '{"reasons": [{"id": "资源 id", "reason": "推荐理由"}]}，每个候选资源都要有一条。')
        user = json.dumps({
            "keywords": keywords or [],
            "profile": profile or {},
            "resources": [{"id": r.get("id"), "title": r.get("title"),
                           "kind": r.get("kind"), "source": r.get("source"),
                           "note": r.get("note") or "", "tags": r.get("tags") or []}
                          for r in resources],
        }, ensure_ascii=False)
        data = self._chat_json(system, user)
        items = data.get("reasons")
        if not isinstance(items, list):
            raise AIError(f"dashscope resource_reason 输出不符合约定: "
                          f"{json.dumps(data, ensure_ascii=False)[:300]}")
        valid = {r.get("id") for r in resources if r.get("id")}
        out: dict[str, str] = {}
        for it in items:
            if isinstance(it, dict) and it.get("id") in valid \
                    and isinstance(it.get("reason"), str) and it["reason"].strip():
                out[it["id"]] = _clip(it["reason"], 80)
        # 模型漏掉的资源用确定性模板补齐（不静默丢资源）
        kv = [str(k).strip() for k in (keywords or []) if str(k).strip()]
        for r in resources:
            rid = r.get("id")
            if rid and rid not in out:
                hay = " ".join([r.get("title") or "", " ".join(r.get("tags") or [])])
                hit = next((k for k in kv if k in hay), None)
                out[rid] = (f"命中关键词「{hit}」" if hit else "与本课时相关") + "，可作为课后延伸。"
        return {"reasons": out}

    _HOME_ACTIONS = ("upload", "lesson", "plan", "quiz", "resources")

    def home_brief(self, payload: dict) -> dict:
        system = ("你是课镜的学情简报助手。根据学生的画像、学习统计、最近课时与薄弱点，"
                  "写一条首页 AI 简报：一句 headline（≤36字，有数据依据）、2~4 条 points"
                  "（每条 ≤40字，引用给出的数字/标题）、以及一条下一步建议 suggestion。"
                  '只输出 JSON：{"headline": str, "points": [str], '
                  '"suggestion": {"text": str, "label": "按钮文案（≤6字）", '
                  '"action": "upload|lesson|plan|quiz|resources 之一", "lessonId": "目标课时 id 或 null"}}。'
                  "不要编造输入里没有的课时或数字；若没有课时，建议 upload。")
        data = self._chat_json(system, json.dumps(payload, ensure_ascii=False))
        headline = data.get("headline")
        points = data.get("points")
        sug = data.get("suggestion")
        if not isinstance(headline, str) or not headline.strip() \
                or not isinstance(points, list) \
                or not all(isinstance(p, str) and p.strip() for p in points) \
                or not isinstance(sug, dict) or not isinstance(sug.get("text"), str) \
                or not sug["text"].strip():
            raise AIError(f"dashscope home_brief 输出不符合约定: "
                          f"{json.dumps(data, ensure_ascii=False)[:300]}")
        valid_ids = {r.get("lessonId") for r in (payload.get("recentLessons") or [])
                     if r.get("lessonId")}
        action = sug.get("action") if sug.get("action") in self._HOME_ACTIONS else "lesson"
        lid = sug.get("lessonId") if sug.get("lessonId") in valid_ids else None
        if action in ("lesson", "plan", "quiz") and lid is None and payload.get("recentLessons"):
            lid = payload["recentLessons"][0].get("lessonId")
        if action == "upload":
            lid = None
        return {"headline": _clip(headline, 60),
                "points": [_clip(p, 60) for p in points][:4],
                "suggestion": {"text": _clip(sug["text"], 80),
                               "label": _clip(sug.get("label") or "去看看", 8),
                               "action": action, "lessonId": lid}}

    # ---------- AI 无处不在 v2：逐页深度学习笔记 ----------
    def page_notes(self, lesson: dict) -> list[dict]:
        pages = lesson.get("pages") or []
        if not pages:
            return []
        probe_parts = [str(lesson.get("title") or ""), str(lesson.get("headline") or "")] \
            + [str(k) for k in (lesson.get("keywords") or [])]
        for p in pages:
            probe_parts.extend([str(p.get("title") or "")] + [str(x) for x in (p.get("lines") or [])]
                               + [str(x) for x in (p.get("points") or [])]
                               + [str(x) for x in (p.get("sentences") or [])])
        probe = "\n".join(probe_parts)
        anchors = ground.tool_anchors(probe)
        allowed_fams = ground.mentioned_families(probe)
        if anchors:
            anchor_labels = "、".join(a["label"] for a in anchors)
            fact_lock = (f"\n【事实锁定】本课材料中明确出现的实体/技术名：{anchor_labels}。"
                         "knowledgePoint/explanation/keyPoints/pitfalls 中不得出现材料里没有的工具、数据库、"
                         "操作系统、编程语言、框架名，也不得把这些实体替换成同类产品；"
                         "术语体系必须与画面 OCR 所示软件一致。deepDive 可以做通用学科扩展，但不得引入其他产品名。")
        else:
            fact_lock = ("\n【事实锁定】本课材料没有出现具体工具/数据库/操作系统/编程语言/框架名；"
                         "笔记中不要主动写具体产品名，不要编造课上没有的数字或虚构命令。")
        if "loadrunner" in allowed_fams and "jmeter" not in allowed_fams:
            fact_lock += " 本课软件是 LoadRunner，严禁出现 JMeter / 线程组 / 线程数等 JMeter 术语。"
        system = (
            "你是课堂笔记与课件助教「课镜」，既懂学科理论也懂软件工程实操。"
            "下面给出本节课每一页课件的文字素材（title=页标题；lines=清洗后的画面 OCR 文字行；"
            "points=页要点；sentences=该页转写原句）。请为每一页产出“能直接拿来学”的深度学习笔记，只输出 JSON："
            '{"pages": [{"pageNo": 1, '
            '"knowledgePoint": "≤22字的知识点名称（中文为主，概括这一页在讲什么，保留完整术语，不要照抄软件窗口标题/菜单栏，不要以省略号结尾）", '
            '"explanation": "四段式深度讲解，250~380字（四段合计不超过 420 字、每段不超过 100 字），必须分4行（用真实换行，不要写反斜杠n）且每行以 ① ② ③ ④ 开头：'
            '① 概念：是什么/定义/背景；② 原理：为什么重要、背后的机制；'
            '③ 用法：怎么做（步骤/函数/参数/代码示例，结合画面里的具体符号）；'
            '④ 易错：易错点、考点、常见坑", '
            '"keyPoints": ["4~5条要点，每条20~40字且不超过44字，是完整可复习的句子，不是短语标签"], '
            '"deepDive": "120~220字知识扩展：与前后知识的联系、考试/面试常见问法或真实工作场景延伸", '
            '"pitfalls": ["1~2条最容易犯的错误/混淆点，每条≤40字"]}]}。'
            "要求：pages 数量与输入一一对应、pageNo 相同；每页 4~5 条 keyPoints、1~2 条 pitfalls；"
            "四段讲解每段都要写成完整句子，段内不要用省略号截断；"
            "画面 OCR/转写是事实锚点（函数名、参数、界面步骤以素材为准）；"
            "概念定义、原理解释、通用用法和知识扩展要充分调动你的学科与工程知识库讲透，不要只复述 OCR 文字，"
            "但不要编造课上/画面里没有出现的具体数字或虚构命令；"
            + fact_lock +
            "忽略菜单栏、快捷键、版本号、路径等界面噪声；相同窗口标题的不同页要依据内容区分知识点；"
            "若某页没有任何可用文字，knowledgePoint 写「画面 N」，explanation 说明该页未识别出可用文字并给出回看建议"
            "（仍保持四行四段标记），keyPoints 给复习建议，deepDive 给相关基础知识。")

        def _clean(raw_pages, allowed: set[int]) -> list[dict]:
            out: list[dict] = []
            for item in raw_pages or []:
                if not isinstance(item, dict):
                    continue
                try:
                    pno = int(item.get("pageNo"))
                except (TypeError, ValueError):
                    continue
                if pno not in allowed:
                    continue
                kp = item.get("knowledgePoint")
                expl = item.get("explanation")
                kps = item.get("keyPoints")
                if not isinstance(kp, str) or not kp.strip() \
                        or not isinstance(expl, str) or not expl.strip() \
                        or not isinstance(kps, list) \
                        or not all(isinstance(x, str) and x.strip() for x in kps):
                    continue
                kp = kp.replace("\\n", " ").strip()
                expl = expl.replace("\\n", "\n").strip()
                clean_kps = [_clip(x.replace("\\n", " ").strip(), 46) for x in kps if x.strip()][:5]
                if not clean_kps:
                    continue
                deep = item.get("deepDive")
                deep = deep.replace("\\n", " ").strip() if isinstance(deep, str) else ""
                raw_pit = item.get("pitfalls")
                pits = [_clip(x.replace("\\n", " ").strip(), 60) for x in raw_pit
                        if isinstance(x, str) and x.strip()][:2] if isinstance(raw_pit, list) else []
                out.append({
                    "pageNo": pno,
                    "knowledgePoint": _clip(kp, 80),
                    "explanation": _clip(expl, 1200),
                    "keyPoints": clean_kps,
                    "deepDive": _clip(deep, 260) if deep else "",
                    "pitfalls": pits,
                })
            return out

        def _call(batch: list[dict]) -> list[dict]:
            user = json.dumps({
                "title": lesson.get("title") or "",
                "headline": lesson.get("headline") or "",
                "keywords": lesson.get("keywords") or [],
                "materialTools": [a["label"] for a in anchors],
                "pages": [{
                    "pageNo": p.get("pageNo"),
                    "kind": p.get("kind") or "slide",
                    "title": p.get("title") or "",
                    "lines": list(p.get("lines") or []),
                    "points": list(p.get("points") or []),
                    "sentences": list(p.get("sentences") or []),
                } for p in batch],
            }, ensure_ascii=False)
            data = self._chat_json(system, user, timeout=180, max_tokens=7000)
            raw = data.get("pages")
            allowed = {int(p.get("pageNo")) for p in batch if p.get("pageNo") is not None}
            cleaned = _clean(raw, allowed) if isinstance(raw, list) else []
            if not cleaned:
                raise AIError(f"dashscope page_notes 输出不符合约定: "
                              f"{json.dumps(data, ensure_ascii=False)[:300]}")
            return cleaned

        def _call_batch(batch: list[dict]) -> list[dict]:
            """单批失败若是 max_tokens 截断，自动拆半重试，避免整份笔记回退规则模板。"""
            try:
                return _call(batch)
            except AIError as e:
                if len(batch) > 1 and "截断" in str(e):
                    mid = len(batch) // 2
                    left = _call_batch(batch[:mid])
                    right = _call_batch(batch[mid:])
                    return left + right
                raise

        # 每批 4 页并发（≤3 路）：四段式讲解内容较丰富，4 页约 4~6k tokens，
        # 留足 max_tokens=7000；若个别批次仍被截断则 _call_batch 自动拆成 2 页重试。
        chunks = [pages[i:i + 4] for i in range(0, len(pages), 4)]
        if len(chunks) == 1:
            out = _call_batch(chunks[0])
        else:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=min(3, len(chunks))) as pool:
                results = list(pool.map(_call_batch, chunks))
            out = [it for r in results for it in r]
        if not out:
            raise AIError("dashscope page_notes 没有可用页")
        return out

    def recommend_resources(self, payload: dict) -> list[dict]:
        """个性化资源推荐：只允许从候选资源 id 中选择，输出排序与推荐理由。"""
        import json as _json

        candidates = payload.get("candidates") or []
        limit = int(payload.get("limit") or 8)
        if not candidates:
            raise AIError("无可推荐候选资源")
        system = (
            "你是课镜 ClassLens 的个性化学习资源推荐助手。请根据用户身份（学生：年级/专业/学习目标；"
            "教师：学科/授课年级/教学重点）、学习行为（近期学习关键词、错题知识点、测评正确率、班级任务）"
            "以及候选资源元数据，从候选列表中挑选并排序最匹配的公共资源。"
            "硬约束：1) 只能使用候选中出现的 id，禁止编造任何 id 或资源；2) 返回 JSON："
            '{"items":[{"id":"候选中的 id","reason":"20~70字中文推荐理由，必须同时点明资源知识点与匹配用户身份/薄弱点"}]}；'
            f"3) 最多返回 {limit} 条，按相关度从高到低；4) 教师优先匹配学科与 teachStage（备课/课堂讲授/作业与测评/复习），"
            "学生优先匹配年级、专业与薄弱知识点；5) 不要输出 JSON 以外的文字。"
        )
        slim = [{
            "id": c.get("id"), "title": c.get("title"), "kind": c.get("kind"),
            "summary": c.get("summary") or c.get("note") or "", "tags": c.get("tags") or [],
            "domain": c.get("domain"), "category": c.get("category"),
            "subcategory": c.get("subcategory"), "difficulty": c.get("difficulty"),
            "grade": c.get("grade"), "major": c.get("major"), "subject": c.get("subject"),
            "course": c.get("course"), "teachStage": c.get("teachStage"),
            "audienceRole": c.get("audienceRole"),
        } for c in candidates]
        user = _json.dumps({
            "scene": payload.get("scene") or "home",
            "profile": payload.get("profile") or {},
            "behavior": payload.get("behavior") or {},
            "limit": limit,
            "candidates": slim,
        }, ensure_ascii=False)
        data = self._chat_json(system, user, timeout=25, max_tokens=1800)
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise AIError(f"dashscope recommend_resources 输出不符合约定: {_json.dumps(data, ensure_ascii=False)[:240]}")
        valid_ids = {str(c.get("id")) for c in candidates if c.get("id")}
        out, seen = [], set()
        for it in items:
            if not isinstance(it, dict):
                continue
            rid = str(it.get("id") or "").strip()
            if rid not in valid_ids or rid in seen:
                continue
            reason = str(it.get("reason") or "").strip()[:160]
            if not reason:
                continue
            seen.add(rid)
            out.append({"id": rid, "reason": reason})
            if len(out) >= limit:
                break
        if not out:
            raise AIError("dashscope recommend_resources 未返回任何有效候选 id")
        return out


_PROVIDERS = {"mock": MockAI, "dashscope": DashscopeAI}


def get_ai(provider: str | None = None) -> BaseAI:
    """工厂：默认读 .env 的 AI_PROVIDER（未配置=mock）。未知值明确报错。"""
    name = (provider or config.AI_PROVIDER or "mock").lower()
    if name not in _PROVIDERS:
        raise AIConfigError(f"未知 AI_PROVIDER={name}（可选 mock|dashscope）")
    return _PROVIDERS[name]()


# ---------- 视频链（契约 v0.4.0-draft）：OCR 适配器＋云大纲 ----------

class OCRError(AIError):
    """画面 OCR 失败（路由/任务层转 502 OCR_FAILED 或 job failed，不静默）。"""


class BaseOCR:
    name = "base"

    def ocr(self, frame_path: str, kind: str, page_index: int) -> dict:
        """→ {"text": str, "confidence": float 0~1}。"""
        raise NotImplementedError


class MockOCR(BaseOCR):
    """确定性演示文本（含页序号与关键词，与转写词面重合供对齐锚定）。

    slide conf=0.9；board conf=0.55（<0.6 触发前端标黄，诚实演示低置信）。
    """

    name = "mock"
    _KEYWORDS = ("极限", "洛必达", "导数", "重要极限", "夹逼准则", "等价无穷小")

    def ocr(self, frame_path: str, kind: str, page_index: int) -> dict:
        label = "投影画面" if kind == "slide" else "板书"
        kws = [self._KEYWORDS[(page_index - 1 + j) % len(self._KEYWORDS)]
               for j in range(3)]
        lines = [f"第{page_index}页 {label}"]
        lines += [f"要点：{k}" for k in kws]
        lines.append("例题 lim sinx/x 与 0/0 型判断")
        return {"text": "\n".join(lines),
                "confidence": 0.9 if kind == "slide" else 0.55,
                "teachingRelevant": True, "relevance": 0.92 if kind == "slide" else 0.8,
                "category": "slide" if kind == "slide" else "board",
                "mainBBox": [0.0, 0.0, 1.0, 1.0], "reason": "演示帧"}


class DashscopeVLOCR(BaseOCR):
    """qwen3-vl-plus 真实 OCR（百炼 compatible-mode，base64 图）。

    模型名取 config.OCR_MODEL（默认 qwen3-vl-plus：本机 key 实测 qwen-vl-max 不可用，
    qwen3-vl-plus 返回 200 且能逐行读出录屏/投影中的界面文字）。
    复用 ASR_API_KEY；任何失败重试 1 次（共 2 次），仍失败抛 OCRError。
    """

    name = "dashscope-vl"
    URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
    MODEL = "qwen3-vl-plus"

    def __init__(self):
        self.api_key = config.ASR_API_KEY
        self.model = config.OCR_MODEL or self.MODEL

    def ocr(self, frame_path: str, kind: str, page_index: int) -> dict:
        if not self.api_key:
            raise AIConfigError(
                "OCR_PROVIDER=dashscope-vl 未配置 ASR_API_KEY：请在 classlens/.env "
                "填写百炼 API Key，或改 OCR_PROVIDER=mock。")
        import base64
        import io
        import httpx

        # P1 图片瘦身：先压到最长边 VL_IMAGE_MAX_SIDE（默认 1600）的 JPEG 再转 base64，
        # 避免整屏 PNG 几 MB 导致上传慢、VL 预处理慢与超时；保持文字清晰度。
        img_mime = "image/png"
        raw_bytes = Path(frame_path).read_bytes()
        try:
            from PIL import Image
            with Image.open(io.BytesIO(raw_bytes)) as im:
                im = im.convert("RGB")
                limit = int(getattr(config, "VL_IMAGE_MAX_SIDE", 1600) or 1600)
                if max(im.size) > limit:
                    im.thumbnail((limit, limit), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=86, optimize=True)
                raw_bytes = buf.getvalue()
                img_mime = "image/jpeg"
        except Exception:  # noqa: BLE001 —— Pillow 异常时退回原图字节，不影响识别
            img_mime = "image/png"
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        prompt = (
            "你是课堂录屏画面的质检＋OCR助手。一步完成两件事并只输出 JSON：\n"
            "1) 逐行识别画面中的文字（text 按行 \\n 分隔，不要编造画面中不存在的文字；板书给较低 confidence）；\n"
            "2) 判断这张截图是否适合作为教学课件画面：\n"
            '{"text": "识别全文", "confidence": 0.0~1.0, '
            '"teachingRelevant": true/false, '
            '"relevance": 0.0~1.0 的教学相关度（1=核心教学画面，0=完全无关）, '
            '"category": "slide|code|software_ui|diagram|board|desktop_switch|chat|browser|unrelated", '
            '"mainBBox": [x0, y0, x1, y1]（0~1 归一化，尽量紧贴主要教学内容区域：代码编辑区/课件正文/图表/文档正文/板书；'
            "务必排除浏览器标签栏与地址栏、应用顶部工具栏、左侧导航/会话列表、底部任务栏、共享屏幕提示条、聊天输入框、无关窗口）, "
            '"reason": "≤20字判断理由"}。\n'
            "判定：桌面多任务切换/任务视图、聊天或 IM 窗口、浏览器起始页或视频娱乐、文件管理器、纯桌面/人物 → "
            "teachingRelevant=false；代码/IDE、录屏中的软件操作界面、课件、图表、板书、课程文档 → teachingRelevant=true。"
            "若整张图都是任务切换器/聊天窗口，mainBBox 给 [0,0,1,1]。"
        )
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": [
                {"type": "image_url",
                 "image_url": {"url": f"data:{img_mime};base64,{b64}"}},
                {"type": "text", "text": prompt}]}],
            "temperature": 0.1,
            # qwen3-vl-plus 默认会输出大段 reasoning 且不带 max_tokens 时易被截断（实测 JSON 未闭合
            # → JSONDecodeError）；关思考 + 放宽输出上限后 ~11s/帧、JSON 完整（实测 874 字 50 行）。
            "max_tokens": 2200,
        }
        if str(self.model).startswith("qwen3"):
            body["enable_thinking"] = False
        headers = {"Authorization": f"Bearer {self.api_key}",
                   "Content-Type": "application/json"}
        last_err = "未知错误"
        for _attempt in range(2):  # 首次 + 失败重试 1 次
            try:
                with httpx.Client(timeout=float(getattr(config, "VL_OCR_TIMEOUT", 45) or 45)) as client:
                    r = client.post(self.URL, json=body, headers=headers)
                if r.status_code != 200:
                    raise ValueError(f"HTTP {r.status_code}: {r.text[:200]}")
                content = r.json()["choices"][0]["message"]["content"] or ""
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip())
                try:
                    data = json.loads(cleaned)
                except (ValueError, TypeError):
                    try:
                        data = json.loads(cleaned, strict=False)  # 容忍字符串内裸换行
                    except (ValueError, TypeError):
                        data = None
                if isinstance(data, dict) and "text" in data:
                    text = data.get("text")
                    if isinstance(text, list):
                        # qwen3-vl 偶发把 text 给成「行数组」（实测板书帧 17 行）→ 拼回按行文本
                        text = "\n".join(str(x) for x in text if str(x).strip())
                    elif text is None:
                        text = ""
                    elif not isinstance(text, str):
                        text = str(text)
                    try:
                        conf = float(data.get("confidence", 0.5))
                    except (ValueError, TypeError):
                        conf = 0.5
                else:
                    if _attempt == 0:
                        # 首次 JSON 非法/被截断 → 重试一次（避免丢掉质检元数据与裁切框）
                        raise ValueError("视觉 OCR 返回非合法 JSON，重试")
                    # 重试后仍非严格/截断 JSON：剥掉 {"text": " 外壳后退化为原文当 OCR 文本
                    # （仍是真实识别），置信度 0.5 < 0.6 → 前端自动挂低置信标黄交人工复核
                    raw = re.sub(r'^\{\s*"text"\s*:\s*"?', "", cleaned)
                    raw = re.sub(r'"?\s*\}?\s*$', "", raw)
                    text, conf = raw, 0.5
                if not isinstance(text, str):
                    raise ValueError("text 非字符串")
                if "\n" not in text and "\\n" in text:
                    # 模型偶发把换行双重转义成字面量 \n（整屏文字挤成一行、标题变千字长串）→ 还原真换行
                    text = text.replace("\\n", "\n")
                out = {"text": text.strip(),
                       "confidence": round(min(1.0, max(0.0, conf)), 3)}
                # 画面质检元数据（同一次视觉调用顺带返回；缺失时由 frame_filter 规则兜底）
                if isinstance(data, dict):
                    if "teachingRelevant" in data:
                        out["teachingRelevant"] = bool(data.get("teachingRelevant"))
                    rel = data.get("relevance")
                    try:
                        if rel is not None:
                            out["relevance"] = round(min(1.0, max(0.0, float(rel))), 3)
                    except (TypeError, ValueError):
                        pass
                    cat = data.get("category")
                    if isinstance(cat, str) and cat.strip():
                        out["category"] = cat.strip()
                    bbox = data.get("mainBBox") or data.get("main_bbox") or data.get("bbox")
                    if bbox is not None:
                        out["mainBBox"] = bbox
                    reason = data.get("reason")
                    if isinstance(reason, str) and reason.strip():
                        out["reason"] = reason.strip()[:60]
                return out
            except Exception as e:  # noqa: BLE001 —— 网络/HTTP/解析统一重试口径
                last_err = f"{type(e).__name__}: {e}"
        raise OCRError(f"dashscope-vl OCR 失败（已重试 1 次）: {last_err}")


_OCR_PROVIDERS = {"mock": MockOCR, "dashscope-vl": DashscopeVLOCR}


def get_ocr(provider: str | None = None) -> BaseOCR:
    """工厂：默认读 OCR_PROVIDER（未配置=mock）。支持 mock|dashscope-vl|local-rapidocr。"""
    name = (provider or config.OCR_PROVIDER or "mock").lower()
    if name in ("local-rapidocr", "local"):
        from .ocr_local import LocalOCR
        return LocalOCR()
    if name not in _OCR_PROVIDERS:
        raise AIConfigError(f"未知 OCR_PROVIDER={name}（可选 mock|dashscope-vl|local-rapidocr）")
    return _OCR_PROVIDERS[name]()


def dashscope_chat_json(system: str, user: str, timeout: float = 60,
                        max_tokens: int | None = None, model: str | None = None) -> dict:
    """通用 DashScope JSON 对话调用（供举一反三、主观题语义核验、审计修复建议等复用）。

    未配置 key 或失败时抛 AIError/AIConfigError，调用方自行决定回退策略（绝不伪造模型调用）。
    """
    client = DashscopeAI()
    if model:
        client.MODEL = model
    return client._chat_json(system, user, timeout=timeout, max_tokens=max_tokens)


def dashscope_available() -> bool:
    """当前是否具备可用的 DashScope 云文本模型调用条件（AI_PROVIDER=dashscope 且配了 key）。"""
    return (config.AI_PROVIDER or "").lower() == "dashscope" and bool(config.ASR_API_KEY)


def make_outline(title: str, chapters: list[dict], max_keypoints: int = 3,
                 provider: str | None = None) -> dict:
    """大纲适配器（OUTLINE_PROVIDER 复用 AI_PROVIDER：mock|dashscope qwen-plus）。

    chapters=[{"title", "candidates": [候选原句文本]}]
    → {"title", "chapters": [{"title", "keypoints": [str]}]}。
    mock=抽取式确定性（直接取候选前 N）；dashscope 走 _chat_json（失败重试 1 次），
    仍失败抛 AIError（deck 层转 502 OUTLINE_FAILED）。keypoints 仅文本，
    speaker notes 一律由 deck 层用转写原句＋时间戳确定性组装，不经云。
    """
    name = (provider or config.OUTLINE_PROVIDER or "mock").lower()
    if name == "mock":
        return {"title": title,
                "chapters": [{"title": c["title"],
                              "keypoints": list(c.get("candidates") or [])[:max_keypoints]}
                             for c in chapters]}
    if name != "dashscope":
        raise AIConfigError(f"未知 OUTLINE_PROVIDER={name}（可选 mock|dashscope）")
    system = ("你是课堂 PPT 大纲助手。根据章节标题与候选课堂原句，产出抽取式要点大纲，"
              "只输出 JSON：{\"title\": \"总标题\", \"chapters\": [{\"title\": \"章节标题\", "
              "\"keypoints\": [\"要点（尽量引用原句）\"]}]}。"
              f"chapters 数量与输入一致，每章 keypoints 至多 {max_keypoints} 条，不要编造。")
    user = json.dumps({"title": title, "chapters": chapters}, ensure_ascii=False)
    data = DashscopeAI()._chat_json(system, user)
    out_chapters = data.get("chapters")
    if not isinstance(data.get("title"), str) or not isinstance(out_chapters, list) \
            or len(out_chapters) != len(chapters):
        raise AIError(f"dashscope 大纲结构不符: {json.dumps(data, ensure_ascii=False)[:300]}")
    chapters_out = []
    for c in out_chapters:
        kps = c.get("keypoints")
        if not isinstance(c.get("title"), str) or not isinstance(kps, list) \
                or not all(isinstance(k, str) and k.strip() for k in kps):
            raise AIError(f"dashscope 大纲章节非法: {json.dumps(c, ensure_ascii=False)[:300]}")
        chapters_out.append({"title": c["title"].strip(),
                             "keypoints": [k.strip() for k in kps][:max_keypoints]})
    return {"title": data["title"].strip(), "chapters": chapters_out}
