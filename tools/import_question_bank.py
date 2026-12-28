# -*- coding: utf-8 -*-
"""课镜 ClassLens · 题库导入脚本（开发期工具）

用途：把用户提供的两份 docx 复习资料解析为结构化 `server/question_bank_seed.json`。
- 文档 1《软件工程核心知识点2026 (1).docx》含标准答案：100 单选 + 60 判断 + 20 简答 + 8 综合分析。
- 文档 2《软件质量保证与测试复习题汇总.docx》只有题目没有答案：30 选择 + 20 判断 + 18 填空 + 10 简答 + 6 解答；
  原样导入并标记 verified=False / verifiedBy='pending'，用于「待校验题库」与 AI 搜题的诚实拒答/参考解析评估，
  不冒充标准答案，也不进入自动判分练习。

运行：
  python tools/import_question_bank.py \
    --doc1 "D:/QQ/软件工程核心知识点2026 (1).docx" \
    --doc2 "D:/QQ/软件质量保证与测试复习题汇总.docx" \
    --out server/question_bank_seed.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

try:
    import docx  # python-docx
except Exception as e:  # pragma: no cover
    print("需要 python-docx: " + str(e), file=sys.stderr)
    raise

SRC1 = "软件工程核心知识点2026 (1).docx"
SRC2 = "软件质量保证与测试复习题汇总.docx"

# ---------------------------------------------------------------------------
# 题目标注：一级分区固定 cs；二级分类「软件测试 / 软件工程」，三级知识点细到可检索
# ---------------------------------------------------------------------------
TESTING_SUBS = ["测试基础", "白盒测试", "黑盒测试", "单元测试", "自动化测试", "性能测试"]
SWENG_SUBS = ["软件工程基础", "软件过程模型", "可行性研究与需求", "软件设计", "编码与维护", "项目管理"]
QT_CATEGORIES = {
    "软件测试": TESTING_SUBS,
    "软件工程": SWENG_SUBS,
}


def _hits(text: str, kws: list[str]) -> int:
    low = text.lower()
    return sum(1 for k in kws if k.lower() in low)


def classify_question(text: str, qtype: str = "single") -> tuple[str, str, str, list[str], str]:
    """返回 (domain, category, subcategory, tags, difficulty)。确定性规则，可解释可复现。"""
    t = text or ""
    low = t.lower()
    # ---------- 软件测试优先（白盒 / 黑盒 / 单元 / 自动化 / 性能 / 基础）----------
    sub_scores: dict[str, int] = {
        "白盒测试": _hits(t, ["白盒", "逻辑覆盖", "语句覆盖", "判定覆盖", "条件覆盖", "条件组合覆盖",
                            "路径覆盖", "环路复杂度", "控制流图", "基本路径测试", "McCabe", "mccabe",
                            "独立路径", "代码覆盖", "判定节点", "分支覆盖"]),
        "黑盒测试": _hits(t, ["黑盒", "等价类", "边界值", "判定表", "决策表", "因果图", "正交",
                            "场景法", "错误推测", "功能测试"]) +
                    (3 if "判定表" in t and ("测试" in t or "黑盒" in t or "规则" in t) else 0),
        "单元测试": _hits(t, ["单元测试", "驱动模块", "桩模块", "桩模块", "桩函数", "mockito", "junit"]),
        "自动化测试": _hits(t, ["自动化测试", "selenium", "webdriver", "pytest", "测试框架", "测试脚本",
                             "测试工具", "持续集成", "自动化"]),
        "性能测试": _hits(t, ["性能测试", "负载测试", "压力测试", "并发", "响应时间", "吞吐量",
                            "错误率", "资源利用率", "压测", "容量测试"]),
        "测试基础": _hits(t, ["软件测试", "测试目的", "测试原则", "测试阶段", "测试流程", "软件缺陷",
                            "缺陷", "回归测试", "验收测试", "系统测试", "集成测试", "v模型", "w模型",
                            "测试用例", "测试模型", "静态测试", "动态测试", "软件质量", "质量保证",
                            "测试环境", "测试计划", "测试报告", "确认测试", "冒烟测试"]),
    }
    # 判定表若未出现测试语境，归到软件设计（见下）
    if "判定表" in t and sub_scores["黑盒测试"] <= 3 and "测试" not in t and "黑盒" not in t:
        sub_scores["黑盒测试"] = 0
    # 明确出现具体测试子类名称时加权，避免被泛化的「软件测试」抢到测试基础
    for _sub in ("白盒测试", "黑盒测试", "单元测试", "自动化测试", "性能测试"):
        if _sub in t:
            sub_scores[_sub] += 3

    sw_scores: dict[str, int] = {
        "软件过程模型": _hits(t, ["瀑布模型", "瀑布", "敏捷", "scrum", "rup", "螺旋模型", "螺旋",
                               "原型模型", "原型法", "增量模型", "喷泉模型", "过程模型", "极限编程",
                               "迭代", "软件过程模型", "xp"]),
        "可行性研究与需求": _hits(t, ["可行性", "需求分析", "需求规格", "srs", "数据流图", "dfd",
                                  "e-r", "er图", "实体", "用例图", "用例", "需求变更", "需求调研",
                                  "原型设计", "ui设计", "界面设计", "结构化分析"]),
        "软件设计": _hits(t, ["概要设计", "详细设计", "架构", "模块", "耦合", "内聚", "程序流程图",
                            "流程图", "伪代码", "层次图", "设计模式", "类图", "顺序图", "状态图",
                            "活动图", "uml", "接口设计", "判定表", "算法", "数据结构", "继承",
                            "泛化", "高内聚", "低耦合"]),
        "编码与维护": _hits(t, ["编码", "代码评审", "代码审查", "代码", "注释", "大模型编码", "维护",
                             "改正性维护", "适应性维护", "完善性维护", "预防性维护", "可维护性",
                             "重构", "编程规范"]),
        "项目管理": _hits(t, ["项目管理", "甘特图", "关键路径", "工作量", "cocomo", "功能点", "进度",
                            "风险", "团队", "人员管理", "成本估算", "规模估算", "里程碑",
                            "项目经理", "工作量估算", "人员分工", "项目计划", "质量成本"]),
        "软件工程基础": _hits(t, ["软件工程", "软件生命周期", "生命周期", "软件危机", "软件定义",
                               "软件特点", "软件三要素", "方法学", "工程化", "软件维护"]),
    }

    best_test = max(sub_scores.items(), key=lambda kv: (kv[1], -TESTING_SUBS.index(kv[0])))
    best_sw = max(sw_scores.items(), key=lambda kv: (kv[1], -SWENG_SUBS.index(kv[0])))
    # 若明确带「测试」关键词或测试分更高 → 软件测试；否则软件工程
    if best_test[1] > 0 and (best_test[1] >= best_sw[1] or "测试" in t):
        category, subcategory = "软件测试", best_test[0]
    elif best_sw[1] > 0:
        category, subcategory = "软件工程", best_sw[0]
    else:
        category, subcategory = "软件工程", "软件工程基础"

    # 特殊：简答/综合题若正文出现明确主题，仍按上表；若「什么是软件测试」等已在测试基础命中
    tags: list[str] = []
    tag_rules = [
        ("软件工程", "软件工程"), ("软件生命周期", "软件生命周期"), ("瀑布模型", "瀑布模型"),
        ("瀑布", "瀑布模型"), ("敏捷", "敏捷开发"), ("scrum", "Scrum"), ("rup", "RUP"),
        ("螺旋模型", "螺旋模型"), ("原型", "原型模型"), ("增量模型", "增量模型"),
        ("可行性", "可行性研究"), ("需求分析", "需求分析"), ("需求规格", "需求规格说明书"),
        ("数据流图", "数据流图"), ("dfd", "数据流图"), ("e-r", "E-R图"), ("er图", "E-R图"),
        ("用例图", "用例图"), ("用例", "用例图"), ("类图", "类图"), ("顺序图", "顺序图"),
        ("活动图", "活动图"), ("状态图", "状态图"), ("uml", "UML"), ("概要设计", "概要设计"),
        ("详细设计", "详细设计"), ("耦合", "模块耦合"), ("内聚", "模块内聚"),
        ("设计模式", "设计模式"), ("代码评审", "代码评审"), ("维护", "软件维护"),
        ("软件危机", "软件危机"), ("甘特图", "甘特图"), ("关键路径", "关键路径"),
        ("cocomo", "COCOMO"), ("功能点", "功能点估算"), ("项目风险", "风险管理"),
        ("团队", "团队管理"), ("工作量", "工作量估算"), ("软件测试", "软件测试"),
        ("测试用例", "测试用例"), ("黑盒", "黑盒测试"), ("白盒", "白盒测试"),
        ("等价类", "等价类划分"), ("边界值", "边界值分析"), ("判定表", "判定表"),
        ("决策表", "判定表"), ("因果图", "因果图"), ("正交", "正交实验法"),
        ("场景法", "场景法"), ("逻辑覆盖", "逻辑覆盖"), ("语句覆盖", "语句覆盖"),
        ("判定覆盖", "判定覆盖"), ("条件覆盖", "条件覆盖"), ("条件组合", "条件组合覆盖"),
        ("路径覆盖", "路径覆盖"), ("环路复杂度", "环路复杂度"), ("控制流图", "控制流图"),
        ("独立路径", "基本路径测试"), ("单元测试", "单元测试"), ("集成测试", "集成测试"),
        ("系统测试", "系统测试"), ("验收测试", "验收测试"), ("回归测试", "回归测试"),
        ("自动化测试", "自动化测试"), ("selenium", "Selenium"), ("性能测试", "性能测试"),
        ("负载测试", "负载测试"), ("压力测试", "压力测试"), ("并发", "并发性能"),
        ("响应时间", "响应时间"), ("缺陷", "软件缺陷"), ("软件质量", "软件质量"),
        ("v模型", "V模型"), ("w模型", "W模型"), ("静态测试", "静态测试"),
    ]
    for kw, tag in tag_rules:
        if kw in low and tag not in tags:
            tags.append(tag)
    for t0 in (category, subcategory):
        if t0 not in tags:
            tags.append(t0)
    tags = tags[:6]

    # 难度：简答/综合默认进阶/高级；选择题长篇/计算/场景提升
    if qtype in ("comprehensive",):
        difficulty = "高级"
    elif qtype in ("short",):
        difficulty = "进阶"
    elif any(k in t for k in ["场景", "计算", "公式", "控制流图", "环路复杂度", "独立路径", "工作量估算", "COCOMO", "功能点"]):
        difficulty = "进阶"
    elif len(t) > 120:
        difficulty = "进阶"
    else:
        difficulty = "入门"
    return "cs", category, subcategory, tags, difficulty


# ---------------------------------------------------------------------------
# docx 解析
# ---------------------------------------------------------------------------

def _lines(path: str) -> list[str]:
    d = docx.Document(path)
    return [p.text.strip() for p in d.paragraphs if p.text.strip()]


def _split_options(text: str) -> list[str]:
    """按 A. / B. / C. / D. 拆分 4 个选项（支持一行多个选项、Tab/空格分隔、选项直接粘连）。"""
    markers = list(re.finditer(r"(?<![A-Za-z0-9])([A-D])[.、．]\s*", text))
    if not markers:
        return []
    opts = {}
    for i, m in enumerate(markers):
        letter = m.group(1)
        start = m.end()
        end = markers[i + 1].start() if i + 1 < len(markers) else len(text)
        val = text[start:end].strip().strip("；;").strip()
        if letter not in opts:
            opts[letter] = re.sub(r"\s+", " ", val).strip()
    return [opts.get(k, "") for k in ("A", "B", "C", "D")]


def _strip_answer_marker(stem: str) -> tuple[str, str | None]:
    """从题干提取并替换（A）等单选答案标记（答案可能不在句末，如「由（B）完成」）。"""
    m = None
    for mm in re.finditer(r"[（(]\s*([A-Da-d])\s*[）)]", stem):
        m = mm
    if m:
        ans = m.group(1).upper()
        cleaned = (stem[:m.start()] + "（ ）" + stem[m.end():]).strip()
        cleaned = re.sub(r"\s+", " ", cleaned)
        return cleaned, ans
    return stem, None


def _qid(source_tag: str, qtype: str, no: int) -> str:
    return f"qb_{source_tag}_{qtype}_{no:03d}"


def parse_doc1(path: str) -> list[dict]:
    ps = _lines(path)
    heads = {}
    for i, t in enumerate(ps):
        m = re.match(r"^([一二三四])、\s*(选择题|判断题|简答题|综合分析题)", t)
        if m:
            heads[m.group(2)] = i
    out: list[dict] = []
    # ---------- 选择题（100） ----------
    a, b = heads["选择题"] + 1, heads["判断题"]
    blocks: list[list[str]] = []
    cur = None
    for line in ps[a:b]:
        if re.match(r"^\d+[.、．]\s*", line):
            if cur:
                blocks.append(cur)
            cur = [line]
        elif cur is not None:
            cur.append(line)
    if cur:
        blocks.append(cur)

    choice_anomalies = []
    for idx, blk in enumerate(blocks, 1):
        raw = "\n".join(blk)
        m = re.match(r"^\d+[.、．]\s*(.*)$", raw, re.S)
        body = m.group(1).strip() if m else raw
        # 题干与选项分界：第一个 A. 选项标记
        opt_start = re.search(r"(?:(?<=^)|(?<=[\s\n]))A[.、．]\s*", body)
        if not opt_start:
            choice_anomalies.append((idx, "no-option-A", body[:80]))
            continue
        stem_part = body[:opt_start.start()].strip()
        opt_part = body[opt_start.start():]
        stem, ans = _strip_answer_marker(stem_part)
        if not ans or ans not in ("A", "B", "C", "D"):
            choice_anomalies.append((idx, "bad-answer", stem_part[-60:]))
            continue
        opts = _split_options(opt_part)
        if any(not o for o in opts):
            choice_anomalies.append((idx, "bad-options", opts))
            continue
        ai = "ABCD".index(ans)
        _, cat, sub, tags, diff = classify_question(stem + " " + " ".join(opts), "single")
        analysis = f"标准答案：{ans}．{opts[ai]}。本题考查「{cat} · {sub}」，出自《{SRC1}》选择题第 {idx} 题。"
        out.append({
            "id": _qid("sweng", "single", idx), "source": SRC1, "sourceNo": idx,
            "type": "single", "stem": stem, "options": opts, "answerIndex": ai,
            "answerText": f"{ans}．{opts[ai]}", "analysis": analysis,
            "domain": "cs", "category": cat, "subcategory": sub, "difficulty": diff,
            "tags": tags, "verified": True, "verifiedBy": "source-answer",
        })
    print(f"[doc1] 选择题 blocks={len(blocks)} parsed={sum(1 for q in out if q['type']=='single')} anomalies={choice_anomalies[:5]}")

    # ---------- 判断题（60） ----------
    a, b = heads["判断题"] + 1, heads["简答题"]
    judge_blocks: list[list[str]] = []
    cur = None
    for line in ps[a:b]:
        if re.match(r"^\d+[、.．]\s*", line):
            if cur:
                judge_blocks.append(cur)
            cur = [line]
        elif cur is not None:
            cur.append(line)
    if cur:
        judge_blocks.append(cur)
    judge_anomalies = []
    for idx, blk in enumerate(judge_blocks, 1):
        raw = " ".join(blk)
        m = re.match(r"^\d+[、.．]\s*(.*)$", raw)
        body = m.group(1).strip() if m else raw
        # 答案可能在末尾
        am = re.search(r"[（(]\s*([√×✓✗])\s*[）)]\s*[。.]?\s*$", body)
        if not am:
            am2 = re.search(r"(?:（|\()\s*([√×✓✗])\s*$", body)
            am = am2
        if not am:
            judge_anomalies.append((idx, body[-40:]))
            continue
        mark = am.group(1)
        stem = (body[:am.start()] + body[am.end():]).strip().rstrip("。.").strip()
        stem = stem + "（ ）"
        ai = 0 if mark in ("√", "✓") else 1
        _, cat, sub, tags, diff = classify_question(stem, "judge")
        label = "正确" if ai == 0 else "错误"
        out.append({
            "id": _qid("sweng", "judge", idx), "source": SRC1, "sourceNo": idx,
            "type": "judge", "stem": stem, "options": ["正确", "错误"], "answerIndex": ai,
            "answerText": label, "analysis": f"标准答案：{label}（{mark}）。本题考查「{cat} · {sub}」，出自《{SRC1}》判断题第 {idx} 题。",
            "domain": "cs", "category": cat, "subcategory": sub, "difficulty": diff,
            "tags": tags, "verified": True, "verifiedBy": "source-answer",
        })
    print(f"[doc1] 判断题 blocks={len(judge_blocks)} parsed={sum(1 for q in out if q['type']=='judge')} anomalies={judge_anomalies[:5]}")

    # ---------- 简答题（20） ----------
    a, b = heads["简答题"] + 1, heads["综合分析题"]
    sec = ps[a:b]
    items: list[dict] = []
    cur_item = None
    in_ans = False
    for line in sec:
        if re.match(r"^\d+[.、．]\s*", line):
            if cur_item:
                items.append(cur_item)
            cur_item = {"no": len(items) + 1, "q": [re.sub(r"^\d+[.、．]\s*", "", line)], "a": []}
            in_ans = False
        elif cur_item is not None:
            if line == "参考答案：" or line.startswith("参考答案"):
                in_ans = True
                rest = line.replace("参考答案：", "").strip()
                if rest:
                    cur_item["a"].append(rest)
            elif in_ans:
                cur_item["a"].append(line)
            else:
                cur_item["q"].append(line)
    if cur_item:
        items.append(cur_item)
    for it in items:
        stem = "\n".join(it["q"]).strip()
        ans = "\n".join(it["a"]).strip()
        if not ans:
            print("[doc1] 简答题缺答案:", it["no"], stem[:40])
            continue
        no = it["no"]
        _, cat, sub, tags, diff = classify_question(stem + "\n" + ans, "short")
        out.append({
            "id": _qid("sweng", "short", no), "source": SRC1, "sourceNo": no,
            "type": "short", "stem": stem, "options": [], "answerIndex": None,
            "answerText": ans, "analysis": f"参考答案（原文档）：{ans}",
            "domain": "cs", "category": cat, "subcategory": sub, "difficulty": diff,
            "tags": tags, "verified": True, "verifiedBy": "source-answer",
        })
    print(f"[doc1] 简答题 items={len(items)} parsed={sum(1 for q in out if q['type']=='short')}")

    # ---------- 综合分析题（8） ----------
    a = heads["综合分析题"] + 1
    sec = ps[a:]
    items = []
    cur_item = None
    in_ans = False
    for line in sec:
        m = re.match(r"^第(\d+)题\s*(.*)$", line)
        if m:
            if cur_item:
                items.append(cur_item)
            cur_item = {"no": int(m.group(1)), "title": m.group(2).strip(), "q": [line], "a": []}
            in_ans = False
        elif cur_item is not None:
            if line == "参考答案：" or line.startswith("参考答案"):
                in_ans = True
                rest = line.replace("参考答案：", "").strip()
                if rest:
                    cur_item["a"].append(rest)
            elif in_ans:
                cur_item["a"].append(line)
            else:
                cur_item["q"].append(line)
    if cur_item:
        items.append(cur_item)
    for it in items:
        stem = "\n".join(it["q"]).strip()
        ans = "\n".join(it["a"]).strip()
        if not ans:
            print("[doc1] 综合题缺答案:", it["no"])
            continue
        no = it["no"]
        _, cat, sub, tags, diff = classify_question(stem + "\n" + ans, "comprehensive")
        out.append({
            "id": _qid("sweng", "comp", no), "source": SRC1, "sourceNo": no,
            "type": "comprehensive", "stem": stem, "options": [], "answerIndex": None,
            "answerText": ans, "analysis": f"参考答案（原文档）：{ans}",
            "domain": "cs", "category": cat, "subcategory": sub, "difficulty": diff,
            "tags": tags, "verified": True, "verifiedBy": "source-answer",
        })
    print(f"[doc1] 综合题 items={len(items)} parsed={sum(1 for q in out if q['type']=='comprehensive')}")
    return out


def parse_doc2(path: str) -> list[dict]:
    ps = _lines(path)
    heads = {}
    for i, t in enumerate(ps):
        if t.strip() in ("选择题", "判断题", "填空题", "简答题", "解答题"):
            heads[t.strip()] = i
    out: list[dict] = []
    # 选择题（30）：部分 docx 段落里上一题选项 D 与下一题题号粘在同一行，先拆开
    a, b = heads["选择题"] + 1, heads["判断题"]
    split_lines: list[str] = []
    for line in ps[a:b]:
        parts = re.split(r"\s+(?=\d{1,2}[、.．]\s*[^\d])", line, maxsplit=1)
        split_lines.extend([p.strip() for p in parts if p.strip()])
    blocks, cur = [], None
    for line in split_lines:
        if re.match(r"^\d+[、.．]\s*", line):
            if cur:
                blocks.append(cur)
            cur = [line]
        elif cur is not None:
            cur.append(line)
    if cur:
        blocks.append(cur)
    anomalies = []
    for idx, blk in enumerate(blocks, 1):
        raw = "\n".join(blk)
        body = re.sub(r"^\d+[、.．]\s*", "", raw, count=1).strip()
        opt_start = re.search(r"(?:(?<=^)|(?<=[\s\n]))A[.、．]\s*", body)
        if not opt_start:
            anomalies.append((idx, "no-A", body[:80]))
            continue
        stem = body[:opt_start.start()].strip()
        opts = _split_options(body[opt_start.start():])
        if any(not o for o in opts):
            anomalies.append((idx, "opts", opts))
            continue
        _, cat, sub, tags, diff = classify_question(stem + " " + " ".join(opts), "single")
        out.append({
            "id": _qid("qa", "single", idx), "source": SRC2, "sourceNo": idx,
            "type": "single", "stem": stem, "options": opts, "answerIndex": None,
            "answerText": None, "analysis": "",
            "domain": "cs", "category": cat, "subcategory": sub, "difficulty": diff,
            "tags": tags, "verified": False, "verifiedBy": "pending",
        })
    print(f"[doc2] 选择题 blocks={len(blocks)} parsed={sum(1 for q in out if q['type']=='single')} anomalies={anomalies[:5]}")

    # 判断题（20）
    a, b = heads["判断题"] + 1, heads["填空题"]
    blocks, cur = [], None
    for line in ps[a:b]:
        if re.match(r"^\d+[、.．]\s*", line):
            if cur:
                blocks.append(cur)
            cur = [line]
        elif cur is not None:
            cur.append(line)
    if cur:
        blocks.append(cur)
    for idx, blk in enumerate(blocks, 1):
        raw = " ".join(blk)
        body = re.sub(r"^\d+[、.．]\s*", "", raw, count=1).strip()
        body = re.sub(r"\s*[（(]\s*[）)]\s*$", "", body).strip()
        if not body.endswith("（ ）"):
            body += "（ ）"
        _, cat, sub, tags, diff = classify_question(body, "judge")
        out.append({
            "id": _qid("qa", "judge", idx), "source": SRC2, "sourceNo": idx,
            "type": "judge", "stem": body, "options": ["正确", "错误"], "answerIndex": None,
            "answerText": None, "analysis": "",
            "domain": "cs", "category": cat, "subcategory": sub, "difficulty": diff,
            "tags": tags, "verified": False, "verifiedBy": "pending",
        })
    print(f"[doc2] 判断题 blocks={len(blocks)}")

    # 填空题（18）
    a, b = heads["填空题"] + 1, heads["简答题"]
    for idx, line in enumerate([x for x in ps[a:b] if re.match(r"^\d+[.、．]", x)], 1):
        stem = re.sub(r"^\d+[.、．]\s*", "", line).strip()
        _, cat, sub, tags, diff = classify_question(stem, "fill")
        out.append({
            "id": _qid("qa", "fill", idx), "source": SRC2, "sourceNo": idx,
            "type": "fill", "stem": stem, "options": [], "answerIndex": None,
            "answerText": None, "analysis": "",
            "domain": "cs", "category": cat, "subcategory": sub, "difficulty": diff,
            "tags": tags, "verified": False, "verifiedBy": "pending",
        })
    print(f"[doc2] 填空题 parsed={sum(1 for q in out if q['type']=='fill')}")

    # 简答题（10）
    a, b = heads["简答题"] + 1, heads["解答题"]
    for idx, line in enumerate([x for x in ps[a:b] if re.match(r"^\d+[、.．]", x)], 1):
        stem = re.sub(r"^\d+[、.．]\s*", "", line).strip()
        _, cat, sub, tags, diff = classify_question(stem, "short")
        out.append({
            "id": _qid("qa", "short", idx), "source": SRC2, "sourceNo": idx,
            "type": "short", "stem": stem, "options": [], "answerIndex": None,
            "answerText": None, "analysis": "",
            "domain": "cs", "category": cat, "subcategory": sub, "difficulty": diff,
            "tags": tags, "verified": False, "verifiedBy": "pending",
        })
    print(f"[doc2] 简答题 parsed={sum(1 for q in out if q['type']=='short')}")

    # 解答题（6）：按 "1 在线课程学习时长" 形式切分
    a = heads["解答题"] + 1
    blocks, cur = [], None
    for line in ps[a:]:
        if re.match(r"^[一二三四五六]\s+\S", line) and not re.match(r"^\d", line):
            continue  # 分节标题：一 等价类...
        m = re.match(r"^(\d+)\s+([^\d].*)$", line)
        if m and not re.match(r"^\d+\.", line):
            if cur:
                blocks.append(cur)
            cur = [line]
        elif cur is not None:
            cur.append(line)
    if cur:
        blocks.append(cur)
    for idx, blk in enumerate(blocks, 1):
        stem = "\n".join(blk).strip()
        _, cat, sub, tags, diff = classify_question(stem, "comprehensive")
        out.append({
            "id": _qid("qa", "comp", idx), "source": SRC2, "sourceNo": idx,
            "type": "comprehensive", "stem": stem, "options": [], "answerIndex": None,
            "answerText": None, "analysis": "",
            "domain": "cs", "category": cat, "subcategory": sub, "difficulty": diff,
            "tags": tags, "verified": False, "verifiedBy": "pending",
        })
    print(f"[doc2] 解答题 parsed={sum(1 for q in out if q['type']=='comprehensive')}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--doc1", required=True)
    ap.add_argument("--doc2", required=True)
    ap.add_argument("--out", default="server/question_bank_seed.json")
    args = ap.parse_args()
    q1 = parse_doc1(args.doc1)
    q2 = parse_doc2(args.doc2)
    allq = q1 + q2
    # 去重 & 编号
    seen = set()
    out = []
    for q in allq:
        key = re.sub(r"\s+", "", q["stem"])[:120]
        if key in seen:
            print("重复题跳过:", q["id"], q["stem"][:40])
            continue
        seen.add(key)
        out.append(q)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"WROTE {args.out}: total={len(out)} doc1={len(q1)} doc2={len(q2)}")
    from collections import Counter
    print("by source/type:", dict(Counter((q["source"], q["type"]) for q in out)))
    print("by category:", dict(Counter(q["category"] for q in out)))
    print("by subcategory:", dict(Counter(q["subcategory"] for q in out)))
    print("verified:", dict(Counter(q["verified"] for q in out)))


if __name__ == "__main__":
    main()