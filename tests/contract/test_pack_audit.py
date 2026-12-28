# -*- coding: utf-8 -*-
"""第三期契约测试：同源学习包（P4）、知识闪卡、艾宾浩斯今日复习、机械审计（P3 + CLI）。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import test_contract as _base  # noqa: F401 —— 必须先 import 以隔离 provider/DATA_DIR

from test_contract import assert_error, assert_schema, client  # noqa: F401
from server import storage

API = "/api/v1"
ROOT = Path(__file__).resolve().parents[2]


def _seed_lesson() -> str:
    lid = storage.new_id("ls")
    now = storage.now_iso()
    sents = [
        {"id": f"s_{i + 1:02d}", "startMs": i * 20000, "endMs": (i + 1) * 20000, "pageNo": (i // 4) + 1,
         "text": t}
        for i, t in enumerate([
            "今天我们讲解 LoadRunner 性能测试工具的脚本录制流程。",
            "VuGen 是 LoadRunner 中用于录制和编辑虚拟用户脚本的组件。",
            "录制完成后要在脚本中设置事务 Transaction，用来统计响应时间。",
            "参数化可以把写死的用户名替换成参数，避免所有虚拟用户使用同一账号。",
            "当服务器返回动态 session 值时，需要使用关联 Correlation 提取动态数据。",
            "Controller 控制器负责创建场景、分配负载机并管理虚拟用户组。",
            "集合点 Rendezvous 可以让多个虚拟用户在同一时刻并发执行事务。",
            "设置集合点时要注意超时时间，避免部分虚拟用户长时间等待。",
            "运行场景时要监控每秒点击率和平均响应时间的变化趋势。",
            "Analysis 分析器可以把运行结果整理成图表并导出性能测试报告。",
            "吞吐量表示单位时间内服务器处理的请求数量或数据量。",
            "如果响应时间突然飙升而吞吐量下降，通常说明系统出现了性能瓶颈。",
        ])
    ]
    pages = [
        {"pageNo": 1, "title": "LoadRunner 与 VuGen 脚本录制", "t0Ms": 0, "t1Ms": 80000,
         "startMs": 0, "endMs": 80000, "points": ["VuGen 负责录制虚拟用户脚本", "设置事务统计响应时间", "参数化替换固定用户名"]},
        {"pageNo": 2, "title": "关联 Correlation 与 Controller 场景", "t0Ms": 80000, "t1Ms": 160000,
         "startMs": 80000, "endMs": 160000, "points": ["关联提取动态 session", "Controller 管理虚拟用户", "集合点控制并发"]},
        {"pageNo": 3, "title": "结果分析与性能瓶颈判断", "t0Ms": 160000, "t1Ms": 240000,
         "startMs": 160000, "endMs": 240000, "points": ["Analysis 生成报告图表", "吞吐量与响应时间关系", "识别系统性能瓶颈"]},
    ]
    vps = [{"pageNo": p["pageNo"], "ocrText": p["title"] + " " + " ".join(p["points"])} for p in pages]
    res = {"sentences": sents, "pages": pages, "visualPages": vps, "doubts": []}
    with storage.db() as conn:
        conn.execute("INSERT INTO lessons(lesson_id, retention, created_at) VALUES (?,?,?)",
                     (lid, "keep", now))
        conn.execute("INSERT OR REPLACE INTO lessons_meta(lesson_id, title) VALUES (?,?)",
                     (lid, "LoadRunner 性能测试入门"))
        conn.execute(
            "INSERT INTO jobs(job_id, lesson_id, audio_asset_id, status, progress, stage, options_json, created_at, result_json)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (storage.new_id("jb"), lid, "as_seed", "done", 100, "done", "{}", now, storage.dumps(res)))
    return lid


def test_learning_pack_sync_flashcards_review_and_audit(client):
    lid = _seed_lesson()

    # 初始学习包：未同步前不要求全量 upToDate，但接口结构与指纹规范
    r0 = client.get(f"{API}/lessons/{lid}/learning-pack")
    assert r0.status_code == 200, r0.text
    assert_schema(r0.json(), {"$ref": "#/components/schemas/LearningPack"})
    mh0 = r0.json()["materialHash"]
    assert len(mh0) == 16

    # 一键同步：速览 + 自测 + 逐页笔记 + 同源闪卡 全部对齐当前 materialHash
    s1 = client.post(f"{API}/lessons/{lid}/learning-pack/sync",
                     json={"withFlashcards": True, "flashcardTarget": 8})
    assert s1.status_code == 200, s1.text
    pk = s1.json()
    assert_schema(pk, {"$ref": "#/components/schemas/LearningPack"})
    assert pk["materialHash"] == mh0
    assert pk["syncStatus"]["allUpToDate"] is True, pk["syncStatus"]
    assert pk["brief"]["upToDate"] and pk["quiz"]["upToDate"] and pk["notes"]["upToDate"] and pk["flashcards"]["upToDate"]
    assert pk["flashcards"]["count"] >= 4 and pk["cards"]
    # 同源绑定：每张卡都有真实课堂原句，且卡片内容不得混入 JMeter
    all_card_text = ""
    for c in pk["cards"]:
        assert c["sourceQuote"] and "JMeter" not in (c["front"] + c["back"])
        all_card_text += c["front"] + c["back"]
    assert "LoadRunner" in all_card_text or "VuGen" in all_card_text or "事务" in all_card_text

    # 再查一次：幂等不重复膨胀
    s2 = client.post(f"{API}/lessons/{lid}/flashcards/generate", json={"target": 8})
    assert s2.status_code == 200 and s2.json()["added"] == 0

    # 统一今日复习队列：闪卡到期进入队列，自评「认识」后按艾宾浩斯顺延且完成数 +1
    q0 = client.get(f"{API}/review/today")
    assert q0.status_code == 200, q0.text
    assert_schema(q0.json(), {"$ref": "#/components/schemas/TodayReviewQueue"})
    b0 = q0.json()
    assert b0["intervalDays"] == [1, 2, 4, 7, 15, 30]
    assert b0["flashcardDue"] >= pk["flashcards"]["count"]

    card_id = pk["cards"][0]["cardId"]
    rv = client.post(f"{API}/flashcards/{card_id}/review", json={"rating": 3})
    assert rv.status_code == 200, rv.text
    assert_schema(rv.json(), {"$ref": "#/components/schemas/Flashcard"})
    v = rv.json()
    assert v["reps"] == 1 and v["intervalDays"] in (2, 4, 7, 15, 30) and v["isDue"] is False

    q1 = client.get(f"{API}/review/today").json()
    assert q1["completedToday"] == b0["completedToday"] + 1
    assert q1["flashcardDue"] == b0["flashcardDue"] - 1

    # 非法自评 rating 越界 -> 422
    bad = client.post(f"{API}/flashcards/{card_id}/review", json={"rating": 5})
    assert_error(bad, 422)

    # 机械审计：初始通过（无 error）
    a0 = client.get(f"{API}/lessons/{lid}/audit")
    assert a0.status_code == 200, a0.text
    assert_schema(a0.json(), {"$ref": "#/components/schemas/AuditReport"})
    assert a0.json()["passed"] is True and a0.json()["summary"]["errors"] == 0
    assert a0.json()["summary"]["evidenceCoverageRate"] > 0

    # 注入典型张冠李戴（把 LoadRunner 速览标题篡改为 JMeter）→ 审计立即报错拦截
    with storage.db() as conn:
        row = conn.execute("SELECT brief_json FROM lesson_briefs WHERE lesson_id=?", (lid,)).fetchone()
        bj = storage.loads(row["brief_json"], {})
        bj["headline"] = "本节课讲解 JMeter 压测脚本与 Java 请求"
        if bj.get("points"):
            bj["points"][0] = {**bj["points"][0], "text": "JMeter 线程组与 JMeter 监听器配置详解"}
        conn.execute("UPDATE lesson_briefs SET brief_json=? WHERE lesson_id=?",
                     (storage.dumps(bj), lid))
    a1 = client.get(f"{API}/lessons/{lid}/audit").json()
    assert a1["passed"] is False and a1["summary"]["errors"] >= 1
    assert any(it["artifact"] == "brief" and it["rule"] == "entity-mismatch" for it in a1["issues"])

    # Markdown 审计报告导出
    md = client.get(f"{API}/lessons/{lid}/audit/report.md")
    assert md.status_code == 200 and "机械审计报告" in md.text and "JMeter" in md.text

    # 清理测试产生的闪卡与复习事件，避免污染其他测试的今日复习队列
    with storage.db() as conn:
        conn.execute("DELETE FROM flashcards WHERE lesson_id=?", (lid,))
        conn.execute("DELETE FROM review_events WHERE target_kind='flashcard'")


def test_audit_cli_markdown_and_source(tmp_path_factory):
    d = tmp_path_factory.mktemp("audit_cli")
    note_ok = d / "ok.md"
    note_bad = d / "bad.md"
    src = d / "source.txt"
    src.write_text(
        "VuGen 是 LoadRunner 的脚本录制工具，用于录制和编辑虚拟用户脚本。\n"
        "参数化可以把写死的用户名替换成参数，避免所有虚拟用户使用同一账号。\n",
        encoding="utf-8")
    note_ok.write_text(
        "- VuGen 是 LoadRunner 中用于录制虚拟用户脚本的工具。\n"
        "- 参数化可以把固定的用户名替换为参数，避免虚拟用户共用同一账号。\n",
        encoding="utf-8")
    note_bad.write_text(
        "- 本节课讲解 JMeter 的 Java 线程组压测原理，与录制完全无关的内容层出不穷。\n",
        encoding="utf-8")

    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")

    r_ok = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "audit_note.py"), "--file", str(note_ok),
         "--source", str(src), "--json", "--strict"],
        capture_output=True, text=True, env=env, encoding="utf-8", errors="replace")
    assert r_ok.returncode == 0, r_ok.stderr + r_ok.stdout
    rep_ok = json.loads(r_ok.stdout[r_ok.stdout.index("{"):])
    assert rep_ok["passed"] is True and rep_ok["summary"]["errors"] == 0

    r_bad = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "audit_note.py"), "--file", str(note_bad),
         "--source", str(src), "--json", "--strict"],
        capture_output=True, text=True, env=env, encoding="utf-8", errors="replace")
    assert r_bad.returncode == 2, r_bad.stderr + r_bad.stdout
    rep_bad = json.loads(r_bad.stdout[r_bad.stdout.index("{"):])
    assert rep_bad["passed"] is False and rep_bad["summary"]["errors"] >= 1


def test_quiz_and_brief_cache_citation_verbatim_quote_consistent_with_binding():
    """回归（在线真链路实测发现）：模型改写题干导致词面覆盖低于 0.12，
    但题目携带的逐字 quote 确实出现在被引句中时必须判为引用有效（与 bind_claim_evidence 一致），
    同时错引到不含该 quote 的其他句子或伪造句 ID 仍必须判无效，避免反复重出又绝不放水。"""
    from server import ai as ai_mod
    from server import grounding as ground
    from server import learning

    ctx = {
        "title": "黑盒测试方法课",
        "sentences": [
            {"id": "s_1", "text": "等价类划分是把所有可能的输入数据划分成若干子集。", "startMs": 0, "endMs": 4000, "pageNo": 1},
            {"id": "s_2", "text": "边界值分析关注输入区间的端点取值，常用于补充等价类测试。", "startMs": 4000, "endMs": 9000, "pageNo": 1},
        ],
        "pages": [{"pageNo": 1, "title": "黑盒测试方法", "points": ["等价类划分", "边界值分析"]}],
        "visualPages": [], "visualTexts": [], "ocrPages": [], "doubtMarks": [],
    }
    q = {
        "stem": "工程师想要重点检查输入范围的端点处是否容易出错，应当优先选用下列哪种策略？",
        "options": ["在区间端点附近选取代表性数值进行验证", "随机生成与需求无关的大段文本",
                    "只检查程序界面按钮颜色是否一致", "把所有变量名改成英文缩写形式"],
        "answerIndex": 0, "sentenceId": "s_2", "quote": "边界值分析关注输入区间的端点取值",
    }
    chunks = [c for c in ai_mod.evidence_chunks(ctx) if c.get("sentenceId") == "s_2"]
    c2_text = chunks[0]["text"]
    claim = q["stem"] + " " + q["options"][0]
    # 前置确认：纯词面分确实低于阈值，只有逐字 quote 规则能让其通过
    assert ground.evidence_score(claim, c2_text) < ai_mod.CACHED_CITE_MIN_SCORE
    assert ground.quote_supported(q["quote"], c2_text)

    assert learning._quiz_citations_valid([q], ctx) is True
    assert learning._quiz_grounded([q], ctx) is True

    meta = {"version": ai_mod.QUIZ_VERSION, "groundingVersion": ground.GROUNDING_VERSION,
            "fingerprint": ai_mod.material_fingerprint(ctx)}
    row = {"meta_json": json.dumps(meta, ensure_ascii=False), "provider": "dashscope"}
    assert learning._quiz_cache_current(row, [q], ctx) is True

    # 负样本 1：把引句错挂到不含该 quote 的 s_1 上 → 必须拒绝
    q_wrong_sid = dict(q, sentenceId="s_1")
    c1_text = [c for c in ai_mod.evidence_chunks(ctx) if c.get("sentenceId") == "s_1"][0]["text"]
    assert ground.evidence_score(claim, c1_text) < ai_mod.CACHED_CITE_MIN_SCORE
    assert learning._quiz_citations_valid([q_wrong_sid], ctx) is False
    assert learning._quiz_cache_current(row, [q_wrong_sid], ctx) is False

    # 负样本 2：编造不存在的句子 ID 或伪造 quote → 必须拒绝
    assert learning._quiz_citations_valid([dict(q, sentenceId="s_999")], ctx) is False
    assert learning._quiz_citations_valid(
        [dict(q, quote="这是原句里根本不存在的编造句子内容甲乙丙丁")], ctx
    ) is False

    # 速览缓存同一口径
    brief_ok = {"points": [{"text": "边界值分析关注输入端点", "sentenceId": "s_2", "quote": q["quote"]}]}
    brief_bad_sid = {"points": [{"text": "边界值分析关注输入端点", "sentenceId": "s_1", "quote": q["quote"]}]}
    assert ai_mod.brief_citations_valid(brief_ok, ctx) is True
    assert ai_mod.brief_citations_valid(brief_bad_sid, ctx) is False


def test_extract_ai_cards_backfills_verbatim_quote_from_bound_sentence(monkeypatch):
    """回归（在线真链路实测发现）：模型给合法 pageNo 但 sentenceId=null 且 sourceQuote 非逐字时，
    旧逻辑先把 quote 清空再跳过重绑定，导致写入 sourceQuote=''、sourceSentenceId=None 的卡片。
    修复后必须绑定最相关真实原句并把 sourceQuote 回填为该句逐字文本。"""
    from server import grounding as ground
    from server import pack

    ctx = {
        "title": "软件测试课",
        "sentences": [
            {"id": "s_1", "text": "等价类划分把输入域划分为有效等价类和无效等价类。", "startMs": 1000, "endMs": 5000, "pageNo": 1},
            {"id": "s_2", "text": "语句覆盖要求程序中每一条语句至少被执行一次，是最弱的白盒覆盖标准。", "startMs": 6000, "endMs": 12000, "pageNo": 2},
            {"id": "s_3", "text": "分支覆盖又称判定覆盖，要求每个判定的真分支和假分支都被执行。", "startMs": 12000, "endMs": 18000, "pageNo": 2},
        ],
        "pages": [
            {"pageNo": 1, "title": "等价类", "points": ["输入域划分"], "startMs": 0},
            {"pageNo": 2, "title": "覆盖标准", "points": ["语句覆盖", "分支覆盖"], "startMs": 6000},
        ],
        "visualPages": [], "visualTexts": [], "ocrPages": [], "doubtMarks": [],
    }
    fake_llm = {
        "cards": [
            {"front": "语句覆盖的基本要求是什么？", "back": "程序中每一条语句都至少被执行一次。",
             "keywords": ["语句覆盖"], "sentenceId": None, "pageNo": 2, "sourceQuote": "模型随意改写的非原句出处"},
            {"front": "什么是分支覆盖？", "back": "每个判定的真分支和假分支都要被执行，又称判定覆盖。",
             "keywords": ["判定覆盖"], "sentenceId": "s_3", "pageNo": 2, "sourceQuote": ""},
        ]
    }
    monkeypatch.setattr(pack.ai_mod, "dashscope_chat_json", lambda *a, **kw: fake_llm)
    cards = pack._extract_ai_cards(ctx, target=4)
    assert len(cards) == 2
    s_map = {s["id"]: s["text"] for s in ctx["sentences"]}
    for c in cards:
        assert c["source_sentence_id"] in s_map, c
        assert c["source_quote"] and ground.quote_supported(c["source_quote"], s_map[c["source_sentence_id"]])
    assert cards[0]["source_sentence_id"] == "s_2"


def test_shared_auto_quiz_materializes_per_user_and_keeps_private_quiz_forbidden(client):
    """回归（在线真链路实测发现）：课时自动生成的共享自测归属 DEMO_USER_ID，登录用户本人提交曾 403 QUIZ_FORBIDDEN。
    修复后：登录用户对共享自动自测提交时按用户物化个人副本（错题/成绩只记本人，不串号）；
    而用户手动创建的私人 quiz 仍严格拒绝其他账号提交（403 QUIZ_FORBIDDEN）。"""
    import uuid
    from server import learning as learning_mod

    lid = _seed_lesson()
    shared_qid = learning_mod._ensure_auto_quiz(lid)
    assert shared_qid

    def reg():
        u = "u" + uuid.uuid4().hex[:10]
        r = client.post(f"{API}/auth/register", json={
            "username": u, "password": "pass123456", "displayName": "测试同学", "role": "student",
        })
        assert r.status_code == 201, r.text
        return {"Authorization": "Bearer " + r.json()["token"]}

    h1, h2 = reg(), reg()

    # h1 通过 brief 看到的自动自测即共享自测
    brief1 = client.get(f"{API}/lessons/{lid}/brief", headers=h1)
    assert brief1.status_code == 200, brief1.text
    auto_q = brief1.json()["autoQuiz"]
    assert auto_q["quizId"] == shared_qid

    wrong_ans = [{"questionId": q["id"], "choice": (q.get("answerIndex", 0) + 1) % len(q.get("options") or [1, 2, 3, 4])}
                 for q in auto_q["questions"] if (q.get("type") or "single") in ("single", "judge")]
    if not wrong_ans:
        q0 = auto_q["questions"][0]
        wrong_ans = [{"questionId": q0["id"], "choice": 1}]

    s1 = client.post(f"{API}/quizzes/{shared_qid}/answers", headers=h1, json={"answers": wrong_ans})
    assert s1.status_code == 200, s1.text
    b1 = s1.json()
    s2 = client.post(f"{API}/quizzes/{shared_qid}/answers", headers=h2, json={"answers": wrong_ans})
    assert s2.status_code == 200, s2.text
    b2 = s2.json()

    assert b1["quizId"] != shared_qid and b2["quizId"] != shared_qid and b1["quizId"] != b2["quizId"]
    wids1 = {x["wrongId"] for x in b1["perQuestion"] if x.get("wrongId")}
    wids2 = {x["wrongId"] for x in b2["perQuestion"] if x.get("wrongId")}
    assert wids1 and wids2 and wids1.isdisjoint(wids2), (wids1, wids2)

    list1 = {x["id"] for x in client.get(f"{API}/assessment/wrong-questions", headers=h1).json()["items"]}
    list2 = {x["id"] for x in client.get(f"{API}/assessment/wrong-questions", headers=h2).json()["items"]}
    assert wids1 <= list1 and not (wids1 & list2)
    assert wids2 <= list2 and not (wids2 & list1)

    # 共享模板自测本身不落任何用户作答记录，且再次查询仍复用同一共享模板
    with storage.db() as conn:
        cnt = conn.execute("SELECT COUNT(*) c FROM quiz_answers WHERE quiz_id=?", (shared_qid,)).fetchone()["c"]
    assert cnt == 0
    assert learning_mod._ensure_auto_quiz(lid) == shared_qid

    # 用户手动创建的私人 quiz 仍然对其他账号严格 403（meta 为空，不被误判为共享模板）
    sents = client.get(f"{API}/lessons/{lid}/result", headers=h1).json()["sentences"]
    private_q = client.post(f"{API}/lessons/{lid}/quizzes", headers=h1,
                            json={"sentenceIds": [s["id"] for s in sents[:3]], "count": 2})
    assert private_q.status_code == 201, private_q.text
    pq = private_q.json()
    pq_wrong = [{"questionId": q["id"], "choice": (q.get("answerIndex", 0) + 1) % len(q.get("options") or [1, 2, 3, 4])}
                for q in pq["questions"] if q.get("options")]
    forbidden = client.post(f"{API}/quizzes/{pq['quizId']}/answers", headers=h2, json={"answers": pq_wrong})
    assert forbidden.status_code == 403 and forbidden.json()["code"] == "QUIZ_FORBIDDEN"
