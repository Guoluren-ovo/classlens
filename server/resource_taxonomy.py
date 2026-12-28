# -*- coding: utf-8 -*-
"""资源库 v2 知识分区体系 + 确定性规则归类（AI 不可用/离线时的诚实回退）。

分区树：domain（一级）→ category（二级）→ subcategory（三级知识点）。
前端公共资源库按该树做 AI 智能分区与二级筛选；种子资源与用户资料都落到同一套字段上。
MockAI / 上传回退使用 rule_classify，结果带 classifiedBy='rule' 或 'mock'，不冒充真模型。
"""
from __future__ import annotations

import re

TAXONOMY: list[dict] = [
    {
        "key": "cs", "label": "计算机与软件", "icon": "💻",
        "desc": "软件测试、编程基础、前后端、网络与人工智能",
        "categories": [
            {"name": "软件测试", "subcategories": ["测试基础", "白盒测试", "黑盒测试", "单元测试", "自动化测试", "性能测试"]},
            {"name": "编程基础", "subcategories": ["Python", "Java", "JavaScript", "Git与版本控制"]},
            {"name": "前端开发", "subcategories": ["Web基础", "前端框架"]},
            {"name": "后端与数据库", "subcategories": ["Web后端", "数据库"]},
            {"name": "计算机网络", "subcategories": ["网络基础", "HTTP与Web安全"]},
            {"name": "人工智能", "subcategories": ["机器学习", "大模型应用"]},
        ],
    },
    {
        "key": "math", "label": "数学", "icon": "📐",
        "desc": "高等数学、线性代数与概率统计",
        "categories": [
            {"name": "高等数学", "subcategories": ["极限", "导数与微分", "洛必达法则", "积分", "微分中值定理"]},
            {"name": "线性代数", "subcategories": ["矩阵与行列式", "向量空间"]},
            {"name": "概率统计", "subcategories": ["概率基础", "数理统计"]},
        ],
    },
    {
        "key": "english", "label": "英语", "icon": "🌍",
        "desc": "四六级、语法、词汇与听力",
        "categories": [
            {"name": "大学英语", "subcategories": ["四六级", "语法", "词汇", "听力"]},
        ],
    },
    {
        "key": "general", "label": "通识与工具", "icon": "🧭",
        "desc": "文献检索、效率方法、学科竞赛与学术写作",
        "categories": [
            {"name": "学习工具", "subcategories": ["文献检索", "笔记与效率"]},
            {"name": "竞赛与写作", "subcategories": ["学科竞赛", "学术写作"]},
        ],
    },
]

# 兜底分区：只给无法判断的未知资料，不预置种子资源，避免公共区出现空白分类
OTHER_DOMAIN = {
    "key": "other", "label": "综合与待整理", "icon": "📦",
    "desc": "暂未匹配到学科分区的资料，可在「我的资料」中手动调整分类",
    "categories": [
        {"name": "综合资料", "subcategories": ["其他资料"]},
    ],
}

ALL_DOMAINS: list[dict] = TAXONOMY + [OTHER_DOMAIN]

_DOMAIN_MAP = {d["key"]: d for d in ALL_DOMAINS}

SUBCATEGORY_KEYWORDS: dict[str, list[str]] = {
    # 软件测试
    "测试基础": ["软件测试", "测试基础", "测试模型", "v模型", "测试流程", "测试用例", "测试分类", "测试原则", "软件质量"],
    "白盒测试": ["白盒", "逻辑覆盖", "路径覆盖", "语句覆盖", "判定覆盖", "条件覆盖", "代码覆盖率", "结构测试"],
    "黑盒测试": ["黑盒", "等价类", "边界值", "判定表", "因果图", "功能测试", "场景法", "错误推测"],
    "单元测试": ["单元测试", "junit", "mockito", "断言", "测试替身", "unittest"],
    "自动化测试": ["自动化测试", "selenium", "pytest", "playwright", "webdriver", "接口测试", "postman", "ci", "持续集成", "测试框架"],
    "性能测试": ["性能测试", "jmeter", "负载测试", "压力测试", "容量测试", "压测", "吞吐量", "响应时间"],
    # 编程基础
    "Python": ["python", "pip", "虚拟环境", "标准库", "python教程"],
    "Java": ["java", "jdk", "jvm", "面向对象", "spring"],
    "JavaScript": ["javascript", "js", "es6", "dom", "异步编程", "node.js", "nodejs"],
    "Git与版本控制": ["git", "版本控制", "分支", "合并", "github", "gitlab", "commit"],
    # 前端
    "Web基础": ["html", "css", "网页", "flex", "grid", "响应式", "前端基础"],
    "前端框架": ["vue", "react", "angular", "组件化", "前端框架", "前端工程化", "vite"],
    # 后端与数据库
    "Web后端": ["后端", "fastapi", "rest", "api", "flask", "django", "spring boot", "服务器"],
    "数据库": ["数据库", "sql", "sqlite", "mysql", "postgresql", "索引", "事务", "关系型"],
    # 网络
    "网络基础": ["计算机网络", "tcp", "ip", "udp", "osi", "路由", "交换", "网络协议", "三次握手"],
    "HTTP与Web安全": ["http", "https", "web安全", "xss", "csrf", "cors", "cookie", "加密", "认证"],
    # AI
    "机器学习": ["机器学习", "监督学习", "分类", "回归", "聚类", "scikit-learn", "神经网络", "深度学习", "模型训练"],
    "大模型应用": ["大模型", "大语言模型", "llm", "提示词", "prompt", "rag", "智能体", "agent", "百炼", "dashscope", "微调"],
    # 高等数学
    "极限": ["极限", "无穷小", "无穷大", "邻域", "ε-δ", "数列极限", "函数极限"],
    "导数与微分": ["导数", "微分", "求导", "切线", "变化率", "偏导数", "链式法则"],
    "洛必达法则": ["洛必达", "0/0", "∞/∞", "未定式"],
    "积分": ["积分", "不定积分", "定积分", "微积分基本定理", "换元积分", "分部积分"],
    "微分中值定理": ["中值定理", "罗尔", "拉格朗日", "柯西中值", "泰勒公式"],
    "矩阵与行列式": ["矩阵", "行列式", "逆矩阵", "秩", "特征值", "线性方程组"],
    "向量空间": ["向量空间", "线性空间", "基", "维数", "线性相关", "线性无关", "特征向量"],
    "概率基础": ["概率", "古典概型", "条件概率", "贝叶斯", "随机变量", "期望", "方差", "分布"],
    "数理统计": ["数理统计", "抽样", "参数估计", "假设检验", "置信区间", "回归分析", "正态分布"],
    # 英语
    "四六级": ["四六级", "四级", "六级", "cet", "大学英语考试"],
    "语法": ["英语语法", "时态", "从句", "虚拟语气", "非谓语", "grammar"],
    "词汇": ["英语词汇", "单词", "词根", "词缀", "词典", "vocabulary"],
    "听力": ["英语听力", "听力", "听写", "口语", "发音", "listening"],
    # 通识
    "文献检索": ["文献检索", "文献", "知网", "百度学术", "论文检索", "zotero", "参考文献"],
    "笔记与效率": ["笔记", "康奈尔", "番茄工作法", "时间管理", "效率", "思维导图", "费曼"],
    "学科竞赛": ["竞赛", "挑战杯", "互联网+", "创新大赛", "数学建模", "蓝桥杯", "程序设计竞赛", "备赛"],
    "学术写作": ["学术写作", "论文写作", "摘要", "引言", "引用规范", "文献综述", "owL", "latex"],
    # 兜底
    "其他资料": [],
}

_CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "软件测试": ["测试", "白盒", "黑盒", "单元测试", "自动化", "性能", "jmeter", "pytest", "selenium"],
    "编程基础": ["python", "java", "javascript", "git", "编程", "代码", "语言"],
    "前端开发": ["前端", "html", "css", "vue", "react", "网页"],
    "后端与数据库": ["后端", "数据库", "sql", "fastapi", "api", "服务器"],
    "计算机网络": ["网络", "tcp", "http", "协议", "安全"],
    "人工智能": ["人工智能", "机器学习", "大模型", "llm", "神经网络", "ai"],
    "高等数学": ["高等数学", "极限", "导数", "微分", "积分", "中值定理", "洛必达", "微积分"],
    "线性代数": ["线性代数", "矩阵", "行列式", "向量空间", "特征值"],
    "概率统计": ["概率", "统计", "随机变量", "分布", "贝叶斯", "假设检验"],
    "大学英语": ["英语", "四六级", "四级", "六级", "语法", "词汇", "听力", "cet", "english"],
    "学习工具": ["文献", "检索", "笔记", "效率", "时间管理", "zotero", "知网"],
    "竞赛与写作": ["竞赛", "挑战杯", "写作", "论文", "建模", "创新大赛"],
    "综合资料": [],
}

_DOMAIN_KEYWORDS: dict[str, list[str]] = {
    "cs": ["软件", "测试", "编程", "python", "java", "javascript", "git", "html", "css", "vue", "react",
           "后端", "数据库", "sql", "网络", "http", "安全", "人工智能", "机器学习", "大模型", "llm", "算法", "计算机"],
    "math": ["数学", "极限", "导数", "微分", "积分", "洛必达", "中值定理", "矩阵", "行列式", "向量空间",
             "概率", "统计", "随机变量", "正态分布", "微积分", "线性代数"],
    "english": ["英语", "四六级", "四级", "六级", "语法", "词汇", "听力", "单词", "口语", "cet", "english"],
    "general": ["文献", "知网", "笔记", "效率", "竞赛", "挑战杯", "写作", "论文", "检索", "时间管理", "zotero"],
}

VALID_DIFFICULTIES = ("入门", "进阶", "高级")


def domain_info(key: str) -> dict:
    return _DOMAIN_MAP.get(key) or OTHER_DOMAIN


def domain_label(key: str) -> str:
    return domain_info(key)["label"]


def find_subcategory(sub: str) -> tuple[dict, dict] | None:
    """返回 (domain, category) 若子分类存在于标准树中。"""
    for d in ALL_DOMAINS:
        for c in d["categories"]:
            if sub in c["subcategories"]:
                return d, c
    return None


def normalize_classification(data: dict) -> dict | None:
    """校验并归一化 AI 输出；不合法返回 None（调用方回退规则归类）。"""
    if not isinstance(data, dict):
        return None
    domain = str(data.get("domain") or "").strip()
    category = str(data.get("category") or "").strip()
    subcategory = str(data.get("subcategory") or "").strip()
    if domain not in _DOMAIN_MAP:
        return None
    d = _DOMAIN_MAP[domain]
    cats = {c["name"]: c for c in d["categories"]}
    if category not in cats:
        return None
    subs = cats[category]["subcategories"]
    if subcategory not in subs:
        return None
    tags = data.get("tags")
    if isinstance(tags, str):
        tags = re.split(r"[,，、\s]+", tags)
    tags = [str(t).strip() for t in (tags or []) if str(t).strip()]
    if not tags:
        tags = [subcategory, category]
    # 去重并截断
    seen = []
    for t in tags:
        if t not in seen:
            seen.append(t[:18])
    tags = seen[:5]
    diff = str(data.get("difficulty") or "").strip()
    if diff not in VALID_DIFFICULTIES:
        diff = "入门"
    audience = str(data.get("audience") or "").strip()[:24] or "本科通用"
    summary = str(data.get("summary") or "").strip()[:120]
    ai_reason = str(data.get("aiReason") or data.get("ai_reason") or "").strip()[:80]
    return {
        "domain": domain, "domainLabel": d["label"],
        "category": category, "subcategory": subcategory,
        "tags": tags, "difficulty": diff, "audience": audience,
        "summary": summary, "aiReason": ai_reason,
    }


def _hits(text: str, words: list[str]) -> int:
    n = 0
    for w in words:
        wl = w.lower()
        if wl and wl in text:
            n += 1
    return n


def _guess_difficulty(text: str) -> str:
    if any(k in text for k in ("证明", "原理", "深入", "高级", "源码", "内核", "架构")):
        return "高级"
    if any(k in text for k in ("进阶", "实战", "性能", "框架", "优化", "调优", "项目")):
        return "进阶"
    return "入门"


def rule_classify(info: dict) -> dict:
    """确定性规则归类：按子分类/分类/分区关键词打分；无命中归入「综合与待整理」。"""
    title = str(info.get("title") or "").strip()
    note = str(info.get("note") or "").strip()
    excerpt = str(info.get("textExcerpt") or "").strip()[:2000]
    tags = info.get("tags") or []
    if isinstance(tags, str):
        tags = [tags]
    source = str(info.get("source") or "").strip()
    hay = " ".join([title, note, excerpt, source, " ".join(str(t) for t in tags)]).lower()

    best_sub, best_score = None, 0
    for sub, kws in SUBCATEGORY_KEYWORDS.items():
        if not kws:
            continue
        # 标题命中权重更高，保证「洛必达法则」等明确主题不被正文稀释
        score = _hits(title.lower(), kws) * 4 + _hits(hay, kws)
        if score > best_score:
            best_score, best_sub = score, sub

    if not best_sub:
        # 无子分类命中时，看一级/二级关键词
        best_cat, cat_score = None, 0
        for cat, kws in _CATEGORY_KEYWORDS.items():
            s = _hits(title.lower(), kws) * 3 + _hits(hay, kws)
            if s > cat_score:
                cat_score, best_cat = s, cat
        if best_cat:
            sub = next(c["subcategories"][0] for d in ALL_DOMAINS for c in d["categories"] if c["name"] == best_cat)
            best_sub = sub

    if best_sub:
        found = find_subcategory(best_sub)
        if found:
            d, c = found
        else:
            d, c = OTHER_DOMAIN, OTHER_DOMAIN["categories"][0]
    else:
        d, c = OTHER_DOMAIN, OTHER_DOMAIN["categories"][0]
        best_sub = "其他资料"

    # 标签：优先保留已有标签（最多 3 个），再补子分类与分类
    out_tags = []
    for t in list(tags) + [best_sub, c["name"], d["label"]]:
        t = str(t).strip()
        if t and t not in out_tags:
            out_tags.append(t[:18])
    out_tags = out_tags[:5]

    difficulty = _guess_difficulty(hay)
    audience = info.get("audience") or (str(info.get("grade") or "").strip() or "本科通用")
    if audience == "不限":
        audience = "本科通用"
    summary = note or excerpt[:60] or f"{title}：{c['name']} · {best_sub} 学习资料"
    summary = re.sub(r"\s+", " ", summary).strip()[:120]
    ai_reason = f"按标题、简介与知识点归入「{d['label']} › {c['name']} › {best_sub}」，适合{audience}学习。"
    return normalize_classification({
        "domain": d["key"], "category": c["name"], "subcategory": best_sub,
        "tags": out_tags, "difficulty": difficulty, "audience": audience,
        "summary": summary, "aiReason": ai_reason,
    }) or {
        "domain": "other", "domainLabel": OTHER_DOMAIN["label"], "category": "综合资料",
        "subcategory": "其他资料", "tags": out_tags or ["其他资料"], "difficulty": "入门",
        "audience": "本科通用", "summary": summary, "aiReason": ai_reason,
    }