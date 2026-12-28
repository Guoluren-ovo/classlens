# -*- coding: utf-8 -*-
"""AI 教学内容通用事实锚定 + 证据绑定 + 全文覆盖 + 缓存版本化 回归。

覆盖（2026-12-23 系统性改造，不再只针对 LoadRunner/JMeter）：
  · 多学科实体族：MySQL/Oracle、Linux/Windows、Python/Java、TCP/UDP、Docker/K8s；
  · 通用专名幻觉：材料外英文专名拦截，通用技术缩写放行；
  · 证据绑定：quote 优先改绑、词面覆盖不足剔除、缓存引用语义体检；
  · 缓存版本化：无 _meta / 旧指纹 / 错引用 → brief_is_current=False；
  · 全文覆盖：timeline_blocks 覆盖开头/中段/结尾，extractive_quiz 均匀抽题；
  · 自测质检：选项重复/近似/「以上都对」拒绝；答案复核不一致替换为原文题；
  · 笔记/PPT/学伴：实体越界拦截、学伴引用相关性过滤与兜底；
  · 自动自测兜底：真模型失败 → provider=rule-fallback 且题题有原文依据。
"""
from __future__ import annotations

import copy
import json

import test_contract as base  # noqa: F401
from test_contract import client, new_lesson, wait_status  # noqa: F401

from server import ai as ai_mod
from server import deck, grounding, learning, storage

API = "/api/v1"

LESSON_DB = {
    "title": "MySQL 索引与事务",
    "sentences": [
        {"id": "s_1", "text": "MySQL 默认存储引擎是 InnoDB，聚簇索引按主键组织数据。",
         "startMs": 0, "pageNo": 1},
        {"id": "s_2", "text": "事务隔离级别包括读已提交和可重复读。",
         "startMs": 1000, "pageNo": 1},
        {"id": "s_3", "text": "B+ 树索引把数据放在叶子节点并用链表相连。",
         "startMs": 2000, "pageNo": 2},
    ],
    "pages": [
        {"pageNo": 1, "title": "MySQL 索引", "points": ["InnoDB 聚簇索引"], "startMs": 0},
        {"pageNo": 2, "title": "B+ 树", "points": ["叶子节点链表"], "startMs": 2000},
    ],
    "ocrPages": [
        {"pageNo": 1, "text": "MySQL InnoDB 聚簇索引 主键"},
        {"pageNo": 2, "text": "B+ 树 叶子节点 链表"},
    ],
    "doubts": [],
}


def _long_lesson(n=40):
    topics = [
        "数据库索引", "事务隔离", "网络协议", "操作系统", "编译原理",
        "数据结构", "算法分析", "软件测试", "需求工程", "面向对象",
        "并发编程", "内存管理", "文件系统", "进程调度", "页面置换",
        "关系代数", "范式分解", "缓存一致性", "负载均衡", "消息队列",
        "持续集成", "版本控制", "容器编排", "微服务架构", "接口测试",
        "性能测试", "单元测试", "回归测试", "静态分析", "代码审查",
        "设计模式", "重构技巧", "领域建模", "状态机", "图论算法",
        "动态规划", "贪心策略", "分治算法", "哈希表", "红黑树",
    ]
    sents = []
    for i in range(1, n + 1):
        a = topics[(i - 1) % len(topics)]
        b = topics[(i * 7 + 3) % len(topics)]
        sents.append({
            "id": f"s_{i}",
            "text": f"{a}与{b}是第{i}个知识点，请掌握其定义与应用场景",
            "startMs": (i - 1) * 1000,
            "pageNo": min(8, (i - 1) // 5 + 1),
        })
    return {"title": "长课覆盖测试", "sentences": sents, "pages": [], "doubts": []}


# ---------- 1. 通用实体族 + 专名幻觉 ----------

def test_generic_entity_families_multidiscipline():
    mysql_src = "MySQL 默认存储引擎 InnoDB 使用 B+ 树索引，事务隔离级别包括可重复读。"
    assert grounding.entity_violations("MySQL 的 InnoDB 聚簇索引", mysql_src) == []
    assert "Oracle" in grounding.entity_violations("Oracle 的 redo log 保证持久性", mysql_src)
    assert "Redis" in grounding.entity_violations("可以改用 Redis 缓存索引", mysql_src)
    # 课时短 ID 的十六进制尾串（ls_6a5b2578e5）不能被误判为材料外英文专名
    assert grounding.unknown_proper_entities("课时 ls_6a5b2578e5", "极限") == []
    outline = {"title": "极限视频课", "slides": [
        {"title": "封面", "bullets": ["课时 ls_6a5b2578e5"]}]}
    result = {"title": "极限视频课", "sentences": [], "visualPages": []}
    assert deck.deck_outline_violations(outline, result) == []

    linux_src = "Linux 进程调度器 CFS 按虚拟运行时间选择下一个进程。"
    assert "Windows" in grounding.entity_violations("Windows 任务管理器查看进程", linux_src)
    assert grounding.entity_violations("Linux 的 CFS 调度器", linux_src) == []

    py_src = "Python 列表推导式可以快速构造列表。"
    assert "Java" in grounding.entity_violations("Java 的 Stream 也能构造列表", py_src)
    assert grounding.entity_violations("Python 列表推导式", py_src) == []

    net_src = "TCP 通过三次握手建立连接，UDP 不保证可靠交付。"
    assert grounding.entity_violations("TCP 三次握手与 UDP 首部", net_src) == []
    assert "HTTP" not in grounding.entity_violations("TCP 三次握手", "TCP 通过三次握手建立连接")

    docker_src = "Docker 容器基于镜像启动，docker run 创建容器。"
    assert "Kubernetes" in grounding.entity_violations("Kubernetes 编排 Docker 容器", docker_src)
    # 材料外英文专名（大写/驼峰/含数字）被通用专名检测拦截；通用缩写放行
    assert "Compose" in grounding.unknown_proper_entities("Docker Compose 编排", docker_src)
    assert grounding.unknown_proper_entities("Docker API 与 HTTP 请求", docker_src) == []
    # 截断产生的残词、时间占位符、通用缩写（OCR）不误判成材料外专名
    assert grounding.unknown_proper_entities("属于 HT… 的截断，t=XXXXms，画面 OCR＋AI 提炼", docker_src) == []


# ---------- 2. 证据绑定 / 引句 / 选项质检 ----------

def test_ground_brief_points_rebinds_and_drops_hallucinations():
    brief = {
        "headline": "MySQL 索引与事务隔离级别",
        "points": [
            # 错误引用 s_2，但 quote 指向 s_1 → 必须改绑 s_1
            {"text": "InnoDB 聚簇索引按主键组织数据", "sentenceId": "s_2",
             "quote": "MySQL 默认存储引擎是 InnoDB，聚簇索引按主键组织数据"},
            # 材料里没有 Oracle → 无依据剔除
            {"text": "Oracle 的 redo log 保证事务持久性", "sentenceId": "s_1"},
            # 错误引用 s_3，按词面覆盖自动改绑 s_2
            {"text": "事务隔离级别包括读已提交和可重复读", "sentenceId": "s_3"},
        ],
        "keywords": ["MySQL", "InnoDB"],
    }
    grounded, issues = ai_mod.ground_brief_points(brief, LESSON_DB)
    assert len(grounded["points"]) == 2
    p1, p2 = grounded["points"]
    assert p1["sentenceId"] == "s_1" and "聚簇索引" in p1["quote"]
    assert p2["sentenceId"] == "s_2"
    assert len(issues) == 1 and "找不到支撑依据" in issues[0]
    assert ai_mod.brief_citations_valid(grounded, LESSON_DB)

    # 引用指向存在但与内容无关的句子 → 缓存引用体检不通过
    wrong_cite = {"headline": "MySQL 索引", "keywords": ["MySQL"], "points": [
        {"text": "InnoDB 聚簇索引按主键组织数据", "sentenceId": "s_2"}]}
    assert not ai_mod.brief_citations_valid(wrong_cite, LESSON_DB)


def test_quote_supported_and_options_quality():
    src = "MySQL 默认存储引擎是 InnoDB，聚簇索引按主键组织数据。事务隔离级别包括读已提交和可重复读。"
    assert grounding.quote_supported("聚簇索引按主键组织数据", src)
    assert grounding.quote_supported("聚簇索引按主键组织数据……读已提交和可重复读", src)
    assert not grounding.quote_supported("Oracle 的 redo log 保证持久性", src)
    assert not grounding.quote_supported("聚簇", src)  # 太短不当作有效引句

    assert grounding.options_quality_violations(["A. 聚簇索引", "B. 哈希索引", "C. 全文索引", "D. 空间索引"]) == []
    assert grounding.options_quality_violations(["InnoDB", "InnoDB", "哈希索引", "全文索引"])
    assert grounding.options_quality_violations(["聚簇索引", "聚簇索引 ", "全文索引", "空间索引"])
    assert grounding.options_quality_violations(["聚簇索引", "哈希索引", "以上都对", "全文索引"])
    assert grounding.options_quality_violations(["聚簇索引", "", "哈希索引", "全文索引"])
    # 只差一个无关词/连字符的近似选项也要拒绝
    near = ["A. Web-Tours 登录测试", "B. Web-Tours 登录测试。", "C. 数据库索引", "D. 事务隔离"]
    assert grounding.options_quality_violations(near)


# ---------- 3. 缓存版本化与材料指纹自愈 ----------

def test_brief_cache_version_fingerprint():
    brief = {
        "headline": "MySQL 索引与事务隔离级别",
        "points": [
            {"text": "InnoDB 聚簇索引按主键组织数据", "sentenceId": "s_1"},
            {"text": "事务隔离级别包括读已提交和可重复读", "sentenceId": "s_2"},
        ],
        "keywords": ["MySQL", "InnoDB"],
    }
    stamped = ai_mod.stamp_brief(brief, LESSON_DB)
    assert ai_mod.brief_is_current(stamped, LESSON_DB)
    assert "_meta" not in ai_mod.public_brief(stamped)

    # 历史旧缓存（无 _meta）必须失效重算
    assert not ai_mod.brief_is_current(copy.deepcopy(brief), LESSON_DB)
    # 版本号升级 → 旧缓存失效
    old_ver = copy.deepcopy(stamped)
    old_ver["_meta"]["version"] = "brief-v2"
    assert not ai_mod.brief_is_current(old_ver, LESSON_DB)
    # grounding 版本升级 → 旧缓存失效
    old_g = copy.deepcopy(stamped)
    old_g["_meta"]["groundingVersion"] = "grounding-v1"
    assert not ai_mod.brief_is_current(old_g, LESSON_DB)
    # 材料变化（指纹变化）→ 旧缓存失效
    changed = copy.deepcopy(LESSON_DB)
    changed["sentences"][1]["text"] = "事务隔离级别新增串行化。"
    assert ai_mod.material_fingerprint(changed) != ai_mod.material_fingerprint(LESSON_DB)
    assert not ai_mod.brief_is_current(stamped, changed)
    # 引用不存在的原句 → 失效
    bad_sid = copy.deepcopy(stamped)
    bad_sid["points"][0]["sentenceId"] = "s_99"
    assert not ai_mod.brief_is_current(bad_sid, LESSON_DB)


# ---------- 4. 长课全文覆盖 + 原文兜底题 ----------

def test_timeline_blocks_cover_long_lesson_and_extractive_quiz():
    lesson = _long_lesson(40)
    blocks = ai_mod.timeline_blocks(lesson, n_blocks=4, block_chars=2000)
    assert len(blocks) == 4
    joined = "\n".join(blocks)
    assert "【原句 s_1】" in joined and "【原句 s_40】" in joined
    assert "【原句 s_20】" in joined or "【原句 s_21】" in joined

    # 全量素材不被截成前 12 句
    ctx = {"sentences": lesson["sentences"], "pages": []}
    assert len(learning._ctx_material_texts(ctx)) == 40
    texts, chunks = learning._ctx_quiz_material(ctx)
    assert len(texts) == 4 and len(chunks) == 40

    qs = ai_mod.extractive_quiz(blocks, 3)
    assert len(qs) == 3
    ids = [q.get("sentenceId") for q in qs]
    assert "s_1" in ids and "s_40" in ids  # 开头 + 结尾都有覆盖
    for q in qs:
        assert grounding.options_quality_violations(q["options"]) == []
        assert q["quote"] and grounding.quote_supported(q["quote"], " ".join(
            s["text"] for s in lesson["sentences"]))
        assert 0 <= q["answerIndex"] < 4


# ---------- 5. 自测：答案复核替换 / 选项质检重写 / 兜底 ----------

def test_verify_quiz_answers_replaces_suspect_question(monkeypatch):
    chunks = ai_mod.evidence_chunks(LESSON_DB)
    source_text = ai_mod.lesson_material_text(LESSON_DB)
    allowed = grounding.mentioned_families(source_text)
    blocks = ai_mod.timeline_blocks(LESSON_DB)

    qs = [
        {"stem": "MySQL 默认存储引擎是什么？", "options": ["聚簇索引", "哈希索引", "全文索引", "空间索引"],
         "answerIndex": 0, "analysis": "材料指出默认引擎是 InnoDB。", "sentenceId": "s_1"},
        {"stem": "事务隔离级别包括哪些？", "options": ["读已提交和可重复读", "只读和读写", "串行和并行", "主键和外键"],
         "answerIndex": 0, "analysis": "材料列出读已提交和可重复读。", "sentenceId": "s_2"},
        {"stem": "B+ 树索引的数据放在哪里？", "options": ["叶子节点", "根节点", "回滚段", "日志文件"],
         "answerIndex": 0, "analysis": "材料说明数据放在叶子节点。", "sentenceId": "s_3"},
    ]

    def fake_chat(self, system, user, timeout=30, max_tokens=None):
        payload = json.loads(user)
        assert payload["questions"] and "material" in payload
        return {"results": [
            {"index": 0, "answerIndex": 0, "ok": True, "reason": "与材料一致"},
            {"index": 1, "answerIndex": 2, "ok": False, "reason": "独立作答与建议答案不一致"},
            {"index": 2, "answerIndex": 0, "ok": True, "reason": "一致"},
        ]}

    monkeypatch.setattr(ai_mod.DashscopeAI, "_chat_json", fake_chat)
    out = ai_mod.DashscopeAI()._verify_quiz_answers(
        qs, chunks, source_text, allowed, 3, blocks)
    assert len(out) == 3
    assert out[0].get("answerChecked") is True and not out[0].get("reviewReplaced")
    assert out[1].get("reviewReplaced") is True and out[1].get("answerChecked") is True
    assert out[1].get("quote") and grounding.quote_supported(
        out[1]["quote"], " ".join(s["text"] for s in LESSON_DB["sentences"]))
    assert out[2].get("answerChecked") is True and not out[2].get("reviewReplaced")


def test_make_quiz_rejects_duplicate_options_twice(monkeypatch):
    calls = []

    def fake_chat(self, system, user, timeout=30, max_tokens=None):
        calls.append(user)
        # 三个选项几乎一样 / 用「以上都对」凑数，且两次都这么出
        return {"questions": [{
            "stem": "MySQL 默认存储引擎是什么？",
            "options": ["聚簇索引", "聚簇索引。", "以上都对", "全文索引"],
            "answerIndex": 0, "analysis": "材料指出是 InnoDB。", "sentenceId": "s_1",
        } for _ in range(3)]}

    monkeypatch.setattr(ai_mod.DashscopeAI, "_chat_json", fake_chat)
    try:
        ai_mod.DashscopeAI().make_quiz(
            ai_mod.timeline_blocks(LESSON_DB), 3,
            material_hints=["MySQL InnoDB 聚簇索引"],
            evidence_chunks=ai_mod.evidence_chunks(LESSON_DB))
        raise AssertionError("近似/无效选项应被拒绝")
    except ai_mod.AIError as e:
        assert "选项质检未通过" in str(e) or "校验" in str(e)
    assert len(calls) == 2 and "必须重写" in calls[1]


def test_auto_quiz_rule_fallback_when_model_fails(client, monkeypatch):
    lid, aid, sid = new_lesson(client, seconds=8.0, with_slides=True)
    r = client.post(f"{API}/jobs", json={"lessonId": lid, "audioAssetId": aid,
                                         "slidesAssetId": sid, "title": "自测兜底测试课时"})
    assert r.status_code == 202, r.text
    wait_status(client, r.json()["jobId"])
    # 先取一次 brief，等自动产出（brief/quiz/notes）全部落库，避免与后台线程竞争
    assert client.get(f"{API}/lessons/{lid}/brief").status_code == 200
    with storage.db() as conn:
        conn.execute("DELETE FROM quiz_answers WHERE quiz_id IN "
                     "(SELECT quiz_id FROM quizzes WHERE lesson_id=?)", (lid,))
        conn.execute("DELETE FROM quizzes WHERE lesson_id=? AND kind='practice'", (lid,))

    class FailingAI:
        name = "dashscope"

        def make_quiz(self, *a, **k):
            raise ai_mod.AIError("模型两次均未通过事实/证据校验")

    monkeypatch.setattr(ai_mod, "get_ai", lambda *a, **k: FailingAI())
    qid = learning._ensure_auto_quiz(lid)
    assert qid
    with storage.db() as conn:
        row = conn.execute("SELECT provider, questions_json, meta_json FROM quizzes WHERE quiz_id=?",
                           (qid,)).fetchone()
    assert row["provider"] == "rule-fallback"
    meta = storage.loads(row["meta_json"], {})
    assert meta.get("version") == ai_mod.QUIZ_VERSION
    assert meta.get("groundingVersion") == grounding.GROUNDING_VERSION
    qs = storage.loads(row["questions_json"], [])
    assert len(qs) == 3
    for q in qs:
        assert grounding.options_quality_violations(q["options"]) == []
        assert q.get("quote")


# ---------- 6. 学伴 / 逐页笔记 / PPT 大纲接入事实校验 ----------

def test_chat_filters_irrelevant_citation_and_falls_back(monkeypatch):
    ai = ai_mod.DashscopeAI()
    lesson = copy.deepcopy(LESSON_DB)
    lesson["sentences"][2]["text"] = "课程最后提醒大家按时完成实验报告并提交。"

    def relevant_chat(self, system, user, timeout=30, max_tokens=None):
        return {"answer": "MySQL 默认存储引擎是 InnoDB，聚簇索引按主键组织数据。",
                "citations": ["s_3"], "followups": ["索引失效有哪些情况？"]}

    monkeypatch.setattr(ai_mod.DashscopeAI, "_chat_json", relevant_chat)
    out = ai.chat(lesson, "MySQL 默认存储引擎是什么？")
    assert "_provider" not in out
    assert "s_3" not in out["citations"]  # 不相关引用被过滤
    assert "s_1" in out["citations"]      # 自动补绑真实相关原句

    def wrong_entity_chat(self, system, user, timeout=30, max_tokens=None):
        return {"answer": "在 JMeter 中配置线程组和线程数即可。", "citations": ["s_1"],
                "followups": []}

    monkeypatch.setattr(ai_mod.DashscopeAI, "_chat_json", wrong_entity_chat)
    fb = ai.chat(lesson, "MySQL 默认存储引擎是什么？")
    assert fb.pop("_provider") == "rule-fallback"
    assert "JMeter" not in fb["answer"] and "InnoDB" in fb["answer"]
    assert "s_1" in fb["citations"] and "s_1" in fb["answer"]


def test_chat_accepts_list_answer_from_llm_and_normalizes(monkeypatch):
    """回归（在线真链路实测发现）：qwen-plus 回答要点/易错点类问题偶发把 answer 输出为字符串数组，
    旧逻辑 isinstance(answer, str) 直接判失败返回 502 AI_FAILED，丢弃本来正常且带真实引用的回答。
    修复后自动拼接为多行要点，实体/引用安全过滤保持生效，非字符串引用元素不触发 TypeError。"""
    ai = ai_mod.DashscopeAI()
    lesson = copy.deepcopy(LESSON_DB)

    def list_answer_chat(self, system, user, timeout=30, max_tokens=None):
        return {
            "answer": ["InnoDB 按主键组织数据。", "MySQL 的聚簇索引叶子节点存整行数据。"],
            "citations": ["s_1", {"bad": "unhashable-dict"}, 123],
            "followups": ["为什么按主键组织？", None, ""],
        }

    monkeypatch.setattr(ai_mod.DashscopeAI, "_chat_json", list_answer_chat)
    out = ai.chat(lesson, "InnoDB 聚簇索引有什么特点？")
    assert "_provider" not in out
    assert out["answer"].count("• ") == 2
    assert "InnoDB" in out["answer"] and "聚簇索引" in out["answer"]
    assert all(isinstance(c, str) for c in out["citations"]) and "s_1" in out["citations"]
    assert out["followups"] == ["为什么按主键组织？"]


def test_note_and_outline_grounding_violations():
    lesson_src = ai_mod.lesson_material_text(LESSON_DB)
    page_src = "MySQL InnoDB 聚簇索引 主键"
    good = {"knowledgePoint": "MySQL 聚簇索引",
            "explanation": "InnoDB 默认使用聚簇索引，按主键组织数据。",
            "keyPoints": ["聚簇索引按主键组织"], "pitfalls": ["叶子节点存放数据"], "deepDive": ""}
    assert ai_mod.note_grounding_violations(good, page_src, lesson_src) == []

    bad = dict(good)
    bad["explanation"] = "Oracle 使用聚簇索引，按主键组织数据。"
    assert "Oracle" in ai_mod.note_grounding_violations(bad, page_src, lesson_src)

    bad_entity = dict(good)
    bad_entity["explanation"] = "在 LoadRunner 中用 JMeter 线程组配置并发。"
    assert "JMeter" in ai_mod.note_grounding_violations(bad_entity, page_src, lesson_src)

    # deepDive 是知识扩展：允许横向对比其他技术（如 pytest），不当作材料实体错配
    deep_compare = dict(good)
    deep_compare["deepDive"] = "可把本页参数化思路与 pytest 参数化做方法论对照。"
    assert ai_mod.note_grounding_violations(deep_compare, page_src, lesson_src) == []

    # 「Think Time / Welcome / ANSI」等通用英文教学词不当成专名幻觉拦截
    think_note = dict(good)
    think_note["explanation"] = "在运行时设置里启用思考时间（Think Time）并确认 Welcome 页面加载。"
    assert ai_mod.note_grounding_violations(think_note, page_src, lesson_src) == []

    good_outline = {"title": "MySQL 索引", "chapters": [
        {"title": "聚簇索引", "keypoints": ["InnoDB 按主键组织数据"]}]}
    assert ai_mod.outline_grounding_violations(good_outline, lesson_src) == []
    bad_outline = {"title": "MySQL 索引", "chapters": [
        {"title": "Oracle 索引", "keypoints": ["redo log 保证持久性"]}]}
    assert "Oracle" in ai_mod.outline_grounding_violations(bad_outline, lesson_src)


def test_stale_deck_with_wrong_entity_is_flagged():
    # 旧版已生成 PPT 的封面/页面文本出现材料外实体（如 LoadRunner 课封面写成 JMeter）→ 判 stale
    bad_deck = {"title": "基于 JMeter 的登录性能测试：线程数配置", "slides": [
        {"layout": "cover", "title": "基于 JMeter 的登录性能测试", "bullets": ["线程组与线程数"]},
        {"layout": "content", "title": "思考时间", "bullets": ["在 JMeter 中用 Constant Timer 模拟"]},
    ]}
    assert ai_mod.outline_grounding_violations and deck.deck_outline_violations(bad_deck, LESSON_DB)
    good_deck = {"title": "MySQL 索引与事务", "slides": [
        {"layout": "cover", "title": "MySQL 索引与事务", "bullets": ["InnoDB 聚簇索引"]},
        {"layout": "content", "title": "事务隔离级别", "bullets": ["读已提交与可重复读"]},
    ]}
    assert deck.deck_outline_violations(good_deck, LESSON_DB) == []