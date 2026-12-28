# -*- coding: utf-8 -*-
"""AI 产出事实锚定：防止把材料里的实体/知识点张冠李戴。

2026-12-23 第一版只覆盖 10 个软件测试工具词族（LoadRunner→JMeter 专项止血）。
现升级为「通用事实锚定 + 证据绑定」底座：
  1. 具名实体族：工具、数据库、操作系统、编程语言、框架、网络协议、数据结构等
     易混概念，输出里出现材料中没有的族 → 判违规；
  2. 通用专名幻觉：输出里首字母大写/全大写/驼峰的英文专名，必须在材料里有
     同词依据（通用缩写与材料中已允许的族别名除外）；
  3. 引用证据：句级/画面级切块、原文引句校验、词面覆盖度评分，用于把要点
     绑定到真实支撑它的原句或画面页，而不是只校验 sentenceId 存在；
  4. 选项近似检测：自测四个选项不能重复或只差一个无关词。
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

GROUNDING_VERSION = "grounding-v2-2026-12-23"

# 仅收录教学里最容易互相张冠李戴的具名实体；按「族」判断，
# 材料里出现任一别名，就允许输出该族名称（如 HPE Virtual User Generator → LoadRunner）。
TOOL_FAMILIES: list[dict] = [
    # ---- 软件/测试工具（保留 2026-12-23 专项止血词族） ----
    {
        "key": "loadrunner",
        "label": "LoadRunner",
        "aliases": [
            "loadrunner", "hpe loadrunner", "hp loadrunner",
            "hpe virtual user generator", "hp virtual user generator",
            "virtual user generator", "vugen",
            "hpe web tours", "hp web tours", "web tours",
        ],
    },
    {"key": "jmeter", "label": "JMeter", "aliases": ["jmeter", "apache jmeter"]},
    {"key": "selenium", "label": "Selenium", "aliases": ["selenium"]},
    {"key": "playwright", "label": "Playwright", "aliases": ["playwright"]},
    {"key": "cypress", "label": "Cypress", "aliases": ["cypress"]},
    {"key": "postman", "label": "Postman", "aliases": ["postman"]},
    {"key": "pytest", "label": "pytest", "aliases": ["pytest"]},
    {"key": "locust", "label": "Locust", "aliases": ["locust"]},
    {"key": "gatling", "label": "Gatling", "aliases": ["gatling"]},
    {"key": "appium", "label": "Appium", "aliases": ["appium"]},
    {"key": "docker", "label": "Docker", "aliases": ["docker"]},
    {"key": "kubernetes", "label": "Kubernetes", "aliases": ["kubernetes", "k8s"]},
    {"key": "git", "label": "Git", "aliases": ["git"]},
    {"key": "maven", "label": "Maven", "aliases": ["maven"]},
    {"key": "gradle", "label": "Gradle", "aliases": ["gradle"]},
    # ---- 数据库 ----
    {"key": "mysql", "label": "MySQL", "aliases": ["mysql"]},
    {"key": "oracle", "label": "Oracle", "aliases": ["oracle"]},
    {"key": "sqlserver", "label": "SQL Server", "aliases": ["sql server", "mssql", "sqlserver"]},
    {"key": "postgresql", "label": "PostgreSQL", "aliases": ["postgresql", "postgres"]},
    {"key": "sqlite", "label": "SQLite", "aliases": ["sqlite"]},
    {"key": "mongodb", "label": "MongoDB", "aliases": ["mongodb", "mongo db"]},
    {"key": "redis", "label": "Redis", "aliases": ["redis"]},
    # ---- 操作系统 ----
    {"key": "linux", "label": "Linux", "aliases": ["linux", "unix"]},
    {"key": "ubuntu", "label": "Ubuntu", "aliases": ["ubuntu"]},
    {"key": "centos", "label": "CentOS", "aliases": ["centos"]},
    {"key": "windows", "label": "Windows", "aliases": ["windows", "win10", "win11"]},
    {"key": "macos", "label": "macOS", "aliases": ["macos", "mac os", "os x"]},
    # ---- 编程语言 ----
    {"key": "java", "label": "Java", "aliases": ["java"]},
    {"key": "javascript", "label": "JavaScript", "aliases": ["javascript", "ecmascript"]},
    {"key": "python", "label": "Python", "aliases": ["python"]},
    {"key": "cpp", "label": "C++", "aliases": ["c++"]},
    {"key": "csharp", "label": "C#", "aliases": ["c#"]},
    {"key": "golang", "label": "Go", "aliases": ["golang", "go语言"]},
    {"key": "php", "label": "PHP", "aliases": ["php"]},
    # ---- 开发框架（只收强专名，避免 Spring/React 等普通英文词误伤） ----
    {"key": "springboot", "label": "Spring Boot", "aliases": ["spring boot", "springboot"]},
    {"key": "springmvc", "label": "Spring MVC", "aliases": ["spring mvc", "springmvc"]},
    {"key": "django", "label": "Django", "aliases": ["django"]},
    {"key": "flask", "label": "Flask", "aliases": ["flask"]},
    {"key": "vue", "label": "Vue", "aliases": ["vue.js", "vuejs", "vue"]},
    {"key": "react", "label": "React", "aliases": ["react.js", "reactjs", "react"]},
    {"key": "angular", "label": "Angular", "aliases": ["angular", "angularjs"]},
    # ---- 网络协议 / 数据结构 ----
    {"key": "tcp", "label": "TCP", "aliases": ["tcp"]},
    {"key": "udp", "label": "UDP", "aliases": ["udp"]},
    {"key": "arraylist", "label": "ArrayList", "aliases": ["arraylist"]},
    {"key": "linkedlist", "label": "LinkedList", "aliases": ["linkedlist"]},
    {"key": "hashmap", "label": "HashMap", "aliases": ["hashmap"]},
]


def _compile(alias: str) -> re.Pattern:
    # 英文别名按词边界匹配，避免 "ab" 命中 "table" 这类子串误报；
    # 中文紧邻英文时（如「基于JMeter的」「VUGen中」）边界仍然成立。
    body = r"\s*".join(re.escape(part) for part in alias.lower().split())
    return re.compile(r"(?<![a-z0-9])" + body + r"(?![a-z0-9])", re.I)


for _fam in TOOL_FAMILIES:
    _fam["_patterns"] = [(a, _compile(a)) for a in _fam["aliases"]]


def mentioned_families(text: str) -> set[str]:
    """返回文本中出现的具名实体族 key 集合。"""
    text = text or ""
    out: set[str] = set()
    for fam in TOOL_FAMILIES:
        if any(p.search(text) for _, p in fam["_patterns"]):
            out.add(fam["key"])
    return out


def tool_anchors(text: str) -> list[dict]:
    """抽取材料中实锤出现的具名实体，用于提示词锚定与后端校验。"""
    text = text or ""
    out: list[dict] = []
    for fam in TOOL_FAMILIES:
        mentions: list[str] = []
        for alias, pat in fam["_patterns"]:
            m = pat.search(text)
            if not m:
                continue
            shown = re.sub(r"\s+", " ", m.group(0)).strip()
            if shown.lower() == fam["label"].lower():
                shown = fam["label"]
            if shown not in mentions:
                mentions.append(shown)
        if mentions:
            out.append({"key": fam["key"], "label": fam["label"],
                        "sourceMentions": mentions[:4]})
    return out


def tool_labels(text: str) -> list[str]:
    return [a["label"] for a in tool_anchors(text)]


def violations(text: str, allowed_families: set[str]) -> list[str]:
    """输出里出现了不在 allowed_families 内的具名实体 → 返回其规范名列表。"""
    fams = mentioned_families(text)
    labels = {f["key"]: f["label"] for f in TOOL_FAMILIES}
    return [labels[k] for k in sorted(fams - set(allowed_families))]


def violations_against_source(text: str, source_text: str) -> list[str]:
    return violations(text, mentioned_families(source_text))


def grounded(text: str, source_text: str) -> bool:
    return not violations_against_source(text, source_text)


# 通用技术缩写/材料中常见普通英文词：不当作「具名产品幻觉」拦截。
_GENERIC_TECH_WORDS = {
    "vuser", "vu", "tps", "qps", "rps", "web", "www", "html", "http", "https",
    "url", "uri", "api", "json", "xml", "csv", "sql", "cpu", "gpu", "ram",
    "rom", "io", "ui", "ux", "ai", "ml", "id", "ip", "ok", "get", "post",
    "put", "delete", "ide", "sdk", "cli", "gui", "os", "db", "rest", "crud",
    "mvc", "cors", "jvm", "jdk", "jre", "utf", "ascii", "pdf", "ppt", "excel",
    "word", "txt", "png", "jpg", "jpeg", "gif", "mp3", "mp4", "usb", "lan",
    "wan", "dns", "ftp", "ssh", "ssl", "tls", "cdn", "vpn", "jsonp", "ajax",
    "dom", "bom", "css", "js", "ts", "node", "npm", "pip", "conda", "venv",
    "ocr", "asr", "tts", "vad", "sdk", "ide", "file", "path", "row", "list",
}

_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[.+#/-][A-Za-z0-9]+)*")


def _english_tokens(text: str) -> set[str]:
    """文本里的英文 token（全词 + 按 / . 拆开的子词 + 起始字母前缀），统一小写。"""
    out: set[str] = set()
    for raw in _TOKEN_RE.findall(text or ""):
        tok = raw.strip(".-/").lower()
        if not tok:
            continue
        out.add(tok)
        for part in re.split(r"[./-]+", tok):
            if len(part) >= 2:
                out.add(part)
        m = re.match(r"[a-z]+", tok)
        if m and len(m.group(0)) >= 2:
            out.add(m.group(0))
    return out


def _allowed_alias_tokens(allowed_families: set[str]) -> set[str]:
    out: set[str] = set()
    for fam in TOOL_FAMILIES:
        if fam["key"] in allowed_families:
            for alias in fam["aliases"]:
                out |= _english_tokens(alias)
    return out


def unknown_proper_entities(text: str, source_text: str) -> list[str]:
    """通用专名幻觉检测：输出中首字母大写/全大写/驼峰/含数字的英文专名，若材料中
    没有同词依据（且不是已允许的实体族别名或通用技术缩写），判为材料外实体。

    保守策略：只拦「看起来像专名」的 token（如 JMeter、Docker、MySQL、Redis、Python），
    不拦全小写普通英文词，避免把中文讲解里的普通英文词误判成幻觉。
    """
    text = text or ""
    allowed_fams = mentioned_families(source_text)
    src_tokens = _english_tokens(source_text)
    alias_tokens = _allowed_alias_tokens(allowed_fams)
    out: list[str] = []
    seen: set[str] = set()
    for m in _TOKEN_RE.finditer(text or ""):
        raw = m.group(0)
        tok = raw.strip(".-/")
        # 被截断的英文词（如 "HT…" / "Load…"）不是材料外专名，跳过避免误伤
        tail = (text or "")[m.end():m.end() + 3]
        if tail.startswith("…") or tail.startswith("..."):
            continue
        # 占位符（如 XXXXms / XXX）不是实体名
        if re.fullmatch(r"[xX]+(?:ms|s)?", tok):
            continue
        # 课时/文件短 ID 的十六进制尾串（如 ls_6a5b2578e5 的 a5b2578e5）不是实体名
        if re.fullmatch(r"[0-9a-f]{6,}", tok):
            continue
        if len(tok) < 2 or not re.search(r"[A-Za-z]", tok):
            continue
        low = tok.lower()
        if low in seen:
            continue
        # 材料里出现过，或属于已允许实体族的别名，或通用技术缩写 → 放行
        pieces = [low] + [p for p in re.split(r"[./-]+", low) if len(p) >= 2]
        m = re.match(r"[a-z]+", low)
        if m and len(m.group(0)) >= 2:
            pieces.append(m.group(0))
        if any(p in src_tokens or p in _GENERIC_TECH_WORDS or p in alias_tokens for p in pieces):
            continue
        # 是否像专名（含大写/驼峰/数字）
        looks_named = (
            any(ch.isupper() for ch in tok[1:])
            or tok.isupper()
            or bool(re.search(r"[A-Za-z]\d|\d[A-Za-z]", tok))
            or (tok[0].isupper() and len(tok) >= 2)
        )
        if not looks_named:
            continue
        seen.add(low)
        out.append(tok)
    return out


def entity_violations(text: str, source_text: str) -> list[str]:
    """通用事实校验：材料外实体族 + 材料外英文专名（去重、保持出现顺序）。"""
    out: list[str] = []
    seen: set[str] = set()
    for label in violations_against_source(text, source_text):
        key = label.lower()
        if key not in seen:
            seen.add(key)
            out.append(label)
    for tok in unknown_proper_entities(text, source_text):
        if tok.lower() not in seen and tok.lower() not in _GENERIC_TECH_WORDS:
            seen.add(tok.lower())
            out.append(tok)
    return out


# JMeter 专属、在 LoadRunner 课堂里属于张冠李戴的术语（转写口语/同音词常把它们带出来）。
JMETER_JARGON = ("线程组", "线程数", "取样器", "聚合报告", "察看结果树", "CSV 数据文件设置")
_LR_REPLACEMENTS = (
    ("Vuser线程", "Vuser"),
    ("并发线程数", "并发虚拟用户数（Vuser）"),
    ("并发线程", "并发用户（Vuser）"),
    ("线程组", "场景组"),
    ("线程数", "虚拟用户数（Vuser）"),
    ("取样器", "请求/事务"),
    ("聚合报告", "分析报告"),
    ("察看结果树", "回放日志"),
)


def terminology_violations(text: str, allowed_families: set[str]) -> list[str]:
    """材料是 LoadRunner 且完全没有 JMeter 时，输出不应带 JMeter 专属术语。"""
    if "loadrunner" in allowed_families and "jmeter" not in allowed_families:
        return [t for t in JMETER_JARGON if t in (text or "")]
    return []


def normalize_terminology(text: str, allowed_families: set[str]) -> str:
    """仅当材料确定为 LoadRunner 时，把模型残留的 JMeter 术语改写为 LoadRunner 口径。"""
    out = text or ""
    if "loadrunner" in allowed_families and "jmeter" not in allowed_families:
        for old, new in _LR_REPLACEMENTS:
            out = out.replace(old, new)
        out = out.replace("并发虚拟用户数（Vuser）数", "并发虚拟用户数")
    return out


# ---------- 证据绑定（Claim → Evidence） ----------

def normalize_for_match(text: str) -> str:
    """证据匹配归一化：只保留中英文/数字，去空白与标点，统一小写。"""
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", str(text or "").lower())


_CN_STOP_BIGRAMS = {
    "我们", "这个", "那个", "就是", "然后", "一个", "什么", "可以", "的话",
    "是对", "不是", "那么", "这里", "那边", "起来", "底下", "一些", "以及",
    "或者", "如果", "因为", "所以", "但是", "还是", "这样", "那样", "时候",
    "东西", "问题", "一下", "有点", "其实", "可能", "对吧", "是不", "再去",
    "多少", "进行", "需要", "通过", "使用", "下面", "上面", "里面", "大家",
}

_ASCII_TERM_RE = re.compile(r"[a-z][a-z0-9.+#/-]+")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_CN_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")


def claim_terms(text: str) -> set[str]:
    """把中文/英文混合文本切成可比较的轻量词项（中文二元组 + 英文词 + 数字）。"""
    low = str(text or "").lower()
    terms: set[str] = set(_ASCII_TERM_RE.findall(low))
    terms |= {"#" + n for n in _NUM_RE.findall(low)}
    for run in _CN_RUN_RE.findall(low):
        for i in range(len(run) - 1):
            bg = run[i:i + 2]
            if bg not in _CN_STOP_BIGRAMS:
                terms.add(bg)
    return terms


def evidence_score(claim: str, evidence: str) -> float:
    """要点/题目对某段证据的词面覆盖度：命中词项数 / 声称词项数（0~1）。"""
    ct = claim_terms(claim)
    if not ct:
        return 0.0
    et = claim_terms(evidence)
    if not et:
        return 0.0
    return len(ct & et) / len(ct)


def quote_supported(quote: str, source_text: str) -> bool:
    """模型给出的引句是否真实出现在材料里（支持省略号分段摘录）。"""
    q = str(quote or "").strip()
    qn = normalize_for_match(q)
    if len(qn) < 4:
        return False
    sn = normalize_for_match(source_text)
    if qn in sn:
        return True
    segs = [normalize_for_match(x) for x in re.split(r"…+|\.{3,}|\[\.\.\.\]", q)]
    segs = [x for x in segs if len(x) >= 3]
    return len(segs) >= 2 and all(seg in sn for seg in segs)


def normalize_option(opt: str) -> str:
    """去掉选项前缀 A./B、 等和标点空白，用于重复/近似判断。"""
    s = re.sub(r"^\s*[A-Da-d]\s*[.、:：)）]\s*", "", str(opt or ""))
    return normalize_for_match(s)


def options_near_duplicate(a: str, b: str, threshold: float = 0.93) -> bool:
    """两个选项是否重复或高度近似（B/D 只差 Web- 之类）。"""
    na, nb = normalize_option(a), normalize_option(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    return SequenceMatcher(None, na, nb).ratio() >= threshold


def options_quality_violations(options: list[str]) -> list[str]:
    """校验 4 个选项：不能空、不能重复/高度近似、不能靠「以上都对/都不对」凑数。"""
    opts = [str(o or "").strip() for o in (options or [])]
    out: list[str] = []
    if len(opts) != 4 or any(not o for o in opts):
        out.append("选项数量不足或为空")
        return out
    for i in range(len(opts)):
        if re.fullmatch(r"(以上|上述)(都|均)?(对|正确|错|不对|不正确)[。.]?", opts[i]):
            out.append("选项使用「以上都对/都不对」类无信息表述")
            break
    for i in range(len(opts)):
        for j in range(i + 1, len(opts)):
            if options_near_duplicate(opts[i], opts[j]):
                out.append(f"选项 {chr(65 + i)} 与 {chr(65 + j)} 重复或高度近似")
                break
        if out and out[-1].startswith("选项 "):
            break
    return out