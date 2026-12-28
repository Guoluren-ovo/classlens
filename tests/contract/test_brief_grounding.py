# -*- coding: utf-8 -*-
"""AI 速览事实锚定回归（2026-12-23：LoadRunner 课被写成 JMeter）。

覆盖：
  · 工具词族识别：HPE Virtual User Generator / HP Web Tours 归入 LoadRunner 族；
  · 输出校验：材料无 JMeter 时，速览标题/要点/关键词出现 JMeter 必须判违规；
  · DashScopeAI.lesson_brief 首轮违规 → 自动重写；两轮仍违规 → 确定性兜底且不写错品牌；
  · 提示词包含事实锁定与画面 OCR 锚点（visualTexts/materialTools）；
  · GET /brief 缓存自愈：历史错误速览自动作废重算，不把 JMeter 返回给前端。
"""
from __future__ import annotations

import json

# 先导入 base：它在 import 时固定测试环境（临时数据目录 / mock provider 等）
import test_contract as base  # noqa: F401
from test_contract import client, new_lesson, wait_status  # noqa: F401

from server import ai as ai_mod
from server import grounding
from server import storage

API = "/api/v1"

LR_SOURCE = (
    "标题：LoadRunner 课堂\n"
    "循环新增用户（20位） - HPE Virtual User Generator - Web - HTTP/HTML\n"
    "SDN hp web tours application 登录 ...\n"
    "HP Web Tours Invoice\n"
    "一分钟支持30个用户，2.5取三是什么线程数，思考时间5秒，响应时间0.5秒"
)
LR_BRIEF = {
    "headline": "LoadRunner 登录性能测试：虚拟用户数、思考时间与监控配置",
    "points": [
        {"text": "一分钟支持 30 个用户，按单次登录耗时计算并发虚拟用户数并取整。", "sentenceId": "s_10"},
        {"text": "使用 3 个虚拟用户（Vuser）持续运行 60 秒，思考时间设为 5 秒。", "sentenceId": "s_25"},
    ],
    "keywords": ["LoadRunner", "虚拟用户", "思考时间", "响应时间"],
}
BAD_JMETER_BRIEF = {
    "headline": "基于JMeter的登录性能测试：线程数、思考时间与监控配置",
    "points": [{"text": "使用3个线程运行60秒，循环策略配调度器60秒。", "sentenceId": "s_25"}],
    "keywords": ["JMeter", "线程数", "思考时间", "响应时间", "事务数"],
}
LESSON_LR = {
    "title": "课堂讲解",
    "sentences": [
        {"id": "s_10", "text": "一分钟支持30个用户，2.5我们取三是什么线程数吧？"},
        {"id": "s_25", "text": "一秒起一个，循环点永远底下是调度器60秒。"},
        {"id": "s_32", "text": "思考时间大概4.5，响应时间0.5，加在一起5秒。"},
    ],
    "pages": [{"pageNo": 1, "points": [
        "循环新增用户（20位） - HPE Virtual User Generator - Web - HTTP/HTML"]}],
    "visualTexts": [
        "循环新增用户（20位） - HPE Virtual User Generator - Web - HTTP/HTML "
        "vuser_init Action 运行时设置 参数 录制报告",
        "SDN hp web tours application 登录 消息",
    ],
    "doubts": [],
}


# ---------- 1. 工具词族与 grounding 校验 ----------

def test_tool_family_aliases_and_violations():
    fams = grounding.mentioned_families(LR_SOURCE)
    assert "loadrunner" in fams and "jmeter" not in fams
    anchors = grounding.tool_anchors(LR_SOURCE)
    assert anchors and anchors[0]["label"] == "LoadRunner"
    assert grounding.violations_against_source("基于JMeter的测试", LR_SOURCE) == ["JMeter"]
    assert grounding.violations_against_source("基于LoadRunner的测试", LR_SOURCE) == []
    # 输出用材料原文里的 HPE Virtual User Generator / Web Tours 也属于 LoadRunner 族，允许
    assert grounding.violations_against_source(
        "HPE Virtual User Generator 与 HP Web Tours", LR_SOURCE) == []
    # 反向：纯 JMeter 材料不能冒出 LoadRunner
    jm_src = "Apache JMeter 线程组与聚合报告"
    assert grounding.violations_against_source("LoadRunner 场景", jm_src) == ["LoadRunner"]
    assert grounding.violations_against_source("JMeter 线程组", jm_src) == []


def test_brief_grounding_helpers():
    assert ai_mod.brief_grounding_violations(BAD_JMETER_BRIEF, LR_SOURCE) == ["JMeter", "线程数"]
    assert not ai_mod.brief_is_grounded(BAD_JMETER_BRIEF, LR_SOURCE)
    assert ai_mod.brief_is_grounded(LR_BRIEF, LR_SOURCE)
    # LoadRunner 材料里即使品牌写对，残留 JMeter 术语也判违规
    jargon_only = {"headline": "LoadRunner 登录性能测试", "points": [
        {"text": "配置线程组为3个Vuser，线程数取3", "sentenceId": "s_25"}],
        "keywords": ["LoadRunner", "线程组"]}
    assert ai_mod.brief_grounding_violations(jargon_only, LR_SOURCE) == ["线程组", "线程数"]
    # 术语规范化：Vuser线程 / 线程组 / 线程数 改写为 LoadRunner 口径
    fams = grounding.mentioned_families(LR_SOURCE)
    assert grounding.normalize_terminology(
        "配置3个Vuser线程，线程组里线程数取3", fams) == "配置3个Vuser，场景组里虚拟用户数（Vuser）取3"
    # 混合材料（同时讲到 LoadRunner 与 JMeter）不误判术语
    mixed = LR_SOURCE + "\n对比 Apache JMeter 的线程组"
    mixed_fams = grounding.mentioned_families(mixed)
    assert grounding.terminology_violations("JMeter 线程组", mixed_fams) == []
    assert ai_mod.brief_grounding_violations(BAD_JMETER_BRIEF, mixed) == []
    # 只有转写、没有 OCR 时，也不能凭「线程数」推断出 JMeter
    only_transcript = "\n".join(s["text"] for s in LESSON_LR["sentences"])
    assert not ai_mod.brief_is_grounded(BAD_JMETER_BRIEF, only_transcript)
    assert ai_mod.brief_is_grounded(LR_BRIEF, only_transcript + "\nHPE Virtual User Generator")


def test_material_text_from_result_includes_visual_ocr():
    result = {"sentences": LESSON_LR["sentences"],
              "pages": [{"pageNo": 1, "title": "", "points": []}],
              "visualPages": [{"ocrText": "循环新增用户 - HPE Virtual User Generator - Web - HTTP/HTML"}],
              "doubts": []}
    src = ai_mod.material_text_from_result(result, "课堂讲解")
    assert "HPE Virtual User Generator" in src
    assert not ai_mod.brief_is_grounded(BAD_JMETER_BRIEF, src)


# ---------- 2. DashScopeAI.lesson_brief：重写 / 兜底 / 提示词锚点 ----------

def test_lesson_brief_retry_corrects_wrong_tool(monkeypatch):
    calls = []

    def fake_chat(self, system, user, timeout=30, max_tokens=None):
        calls.append((system, user))
        if len(calls) == 1:
            return json.loads(json.dumps(BAD_JMETER_BRIEF, ensure_ascii=False))
        return json.loads(json.dumps(LR_BRIEF, ensure_ascii=False))

    monkeypatch.setattr(ai_mod.DashscopeAI, "_chat_json", fake_chat)
    out = ai_mod.DashscopeAI().lesson_brief(LESSON_LR)
    assert len(calls) == 2
    assert "JMeter" not in ai_mod.brief_output_text(out)
    assert "LoadRunner" in out["headline"]
    assert "_provider" not in out  # 真模型通过校验，保持 dashscope
    system, user = calls[0]
    assert "事实锁定" in system and "LoadRunner" in system and "禁止出现 JMeter" in system
    assert "HPE Virtual User Generator" in user and "visualTexts" in user
    # 第二次重写提示明确点出上次错误并给出材料实际工具
    assert "必须重写" in calls[1][1] and "JMeter" in calls[1][1] and "LoadRunner" in calls[1][1]


def test_lesson_brief_retries_jmeter_jargon(monkeypatch):
    calls = []
    jargon_brief = {"headline": "LoadRunner 登录脚本配置",
                    "points": [{"text": "配置线程组为3个Vuser、线程数取3。", "sentenceId": "s_25"}],
                    "keywords": ["LoadRunner", "线程组", "思考时间"]}

    def fake_chat(self, system, user, timeout=30, max_tokens=None):
        calls.append(user)
        if len(calls) == 1:
            return json.loads(json.dumps(jargon_brief, ensure_ascii=False))
        return json.loads(json.dumps(LR_BRIEF, ensure_ascii=False))

    monkeypatch.setattr(ai_mod.DashscopeAI, "_chat_json", fake_chat)
    out = ai_mod.DashscopeAI().lesson_brief(LESSON_LR)
    assert len(calls) == 2
    assert "线程组" in calls[1] and "必须重写" in calls[1]
    assert "_provider" not in out
    assert "线程组" not in ai_mod.brief_output_text(out)


def test_lesson_brief_falls_back_when_model_keeps_wrong_tool(monkeypatch):
    calls = []

    def fake_chat(self, system, user, timeout=30, max_tokens=None):
        calls.append(user)
        return json.loads(json.dumps(BAD_JMETER_BRIEF, ensure_ascii=False))

    monkeypatch.setattr(ai_mod.DashscopeAI, "_chat_json", fake_chat)
    out = ai_mod.DashscopeAI().lesson_brief(LESSON_LR)
    assert len(calls) == 2
    assert out.pop("_provider") == "rule-fallback"
    text = ai_mod.brief_output_text(out)
    assert "JMeter" not in text and "线程" not in text
    assert "LoadRunner" in out["headline"]
    assert out["keywords"] and out["keywords"][0] == "LoadRunner"
    assert all(p["sentenceId"] in {"s_10", "s_25", "s_32"} for p in out["points"])


# ---------- 2.5 命题（make_quiz）：同样锁定工具与术语 ----------

def test_make_quiz_retries_wrong_tool_with_ocr_hints(monkeypatch):
    calls = []
    bad_q = {"questions": [{"stem": "JMeter 线程数怎么取？", "options": ["A. 1", "B. 3", "C. 2", "D. 4"],
                            "answerIndex": 1, "analysis": "使用 JMeter 线程组。"}] * 3}
    good_q = {"questions": [
        {"stem": f"第 {i} 题：LoadRunner 中配置虚拟用户（Vuser）正确的是？",
         "options": ["A. 3 个 Vuser", "B. 1 个脚本", "C. 12 个 Vuser", "D. 30 个请求"],
         "answerIndex": 0, "analysis": "按并发量取整为 3 个虚拟用户（Vuser）。"} for i in range(1, 4)]}

    def fake_chat(self, system, user, timeout=30, max_tokens=None):
        calls.append((system, user))
        return json.loads(json.dumps(bad_q if len(calls) == 1 else good_q, ensure_ascii=False))

    monkeypatch.setattr(ai_mod.DashscopeAI, "_chat_json", fake_chat)
    out = ai_mod.DashscopeAI().make_quiz(
        ["30 个用户登录，取 3 个线程数，思考时间 5 秒"], 3,
        material_hints=["循环新增用户 - HPE Virtual User Generator - Web - HTTP/HTML"])
    assert len(calls) == 2
    assert "HPE Virtual User Generator" in calls[0][1]
    assert "禁止出现 JMeter" in calls[0][0]
    assert "必须重写" in calls[1][1]
    text = "\n".join(q["stem"] + " ".join(q["options"]) + q["analysis"] for q in out)
    assert "JMeter" not in text and "线程" not in text
    assert "Vuser" in text


# ---------- 3. GET /brief 缓存自愈（历史错误速览不再返回） ----------

def _done_lesson(client):
    lid, aid, sid = new_lesson(client, seconds=8.0, with_slides=True)
    r = client.post(f"{API}/jobs", json={"lessonId": lid, "audioAssetId": aid,
                                         "slidesAssetId": sid, "title": "速览纠偏测试课时"})
    assert r.status_code == 202, r.text
    wait_status(client, r.json()["jobId"])
    return lid


def test_brief_cache_self_heals_wrong_tool(client):
    lid = _done_lesson(client)
    first = client.get(f"{API}/lessons/{lid}/brief")
    assert first.status_code == 200, first.text
    assert first.json()["provider"] == "mock"
    # 模拟历史遗留坏缓存：把一条 JMeter 速览直接写进 DB（provider 标成 dashscope）
    with storage.db() as conn:
        conn.execute(
            "UPDATE lesson_briefs SET provider='dashscope', brief_json=? WHERE lesson_id=?",
            (storage.dumps(BAD_JMETER_BRIEF), lid))
    healed = client.get(f"{API}/lessons/{lid}/brief")
    assert healed.status_code == 200, healed.text
    body = healed.json()
    assert body["provider"] == "mock"  # 重算由当前 mock provider 产出，不冒称真模型
    assert "JMeter" not in (body["headline"] + " ".join([
        p["text"] for p in body["points"]] + body["keywords"]))
    with storage.db() as conn:
        row = conn.execute("SELECT brief_json FROM lesson_briefs WHERE lesson_id=?",
                           (lid,)).fetchone()
    assert "JMeter" not in row["brief_json"]
    # 自愈后正常缓存命中（再次请求不重算，generatedAt 稳定）
    again = client.get(f"{API}/lessons/{lid}/brief").json()
    assert again["generatedAt"] == body["generatedAt"]


def test_auto_quiz_cache_self_heals_wrong_tool_without_answers(client):
    lid = _done_lesson(client)
    first = client.get(f"{API}/lessons/{lid}/brief").json()
    old_qid = first["autoQuizId"]
    assert old_qid
    bad_qs = [{"id": "q_01", "stem": "在 JMeter 中如何配置线程组？",
               "options": ["A. 3 个线程", "B. 1 个", "C. 2 个", "D. 4 个"],
               "answerIndex": 0, "analysis": "使用 JMeter 线程组配置。"}] * 3
    with storage.db() as conn:
        conn.execute("UPDATE quizzes SET questions_json=? WHERE quiz_id=?",
                     (storage.dumps(bad_qs), old_qid))
    healed = client.get(f"{API}/lessons/{lid}/brief").json()
    assert healed["autoQuizId"] and healed["autoQuizId"] != old_qid  # 无作答 → 旧题作废重出
    quiz_text = storage.dumps(healed.get("autoQuiz") or {})
    assert "JMeter" not in quiz_text
    with storage.db() as conn:
        old = conn.execute("SELECT 1 FROM quizzes WHERE quiz_id=?", (old_qid,)).fetchone()
    assert old is None
    # 新自测已有作答记录时，即便内容有争议也保留，不破坏用户历史
    with storage.db() as conn:
        conn.execute("DELETE FROM quiz_answers WHERE quiz_id=?", (healed["autoQuizId"],))
        conn.execute(
            "INSERT INTO quiz_answers(quiz_id, answers_json, score, total, created_at)"
            " VALUES (?,?,?,?,?)",
            (healed["autoQuizId"], "[]", 0, 3, storage.now_iso()))
        conn.execute("UPDATE quizzes SET questions_json=? WHERE quiz_id=?",
                     (storage.dumps(bad_qs), healed["autoQuizId"]))
    kept = client.get(f"{API}/lessons/{lid}/brief").json()
    assert kept["autoQuizId"] == healed["autoQuizId"]