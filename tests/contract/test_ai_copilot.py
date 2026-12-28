# -*- coding: utf-8 -*-
"""AI 无处不在 v1 契约测试（2026-12-22；openapi：brief / chat / hint / recommend / home-brief）。

覆盖：
  · 任务 done 后自动产出 AI 速览＋3 题随堂自测（GET brief 幂等、不重复生成）；
  · 问答学伴：回答带课堂原句出处（citations/citationDetails 与结果句子一一对应）、
    材料没讲到时不编造（citations 为空）、空问题 422、未完成课时 404；
  · 提示阶梯：level 1~2 绝不泄露正确选项（revealAnswer=false 且选项原文不出现），
    level 3 才给答案＋解析；非法 level / questionId → 422；
  · 资源推荐理由：与 GET /resources 同序（池内匹配口径不变），每项带非空 reason；
  · 首页 AI 简报：基于真实学情、schema 合法；无课时时建议 upload。

全部离线（AI_PROVIDER 默认 mock），不依赖外网 key。复用 test_contract 的环境与校验器。
"""
from __future__ import annotations

import pytest

# 先导入 base：它在 import 时设置 CLASSLENS_DATA_DIR / ASR_PROVIDER 等环境变量
import test_contract as base
from test_contract import (assert_error, assert_schema, client, create_job,  # noqa: F401
                           new_lesson, resp_schema, wait_status)

from server import ai as ai_mod  # noqa: E402

API = "/api/v1"


def _done_lesson(client, title=None, seconds=8.0):
    lid, aid, sid = new_lesson(client, seconds=seconds, with_slides=True)
    body = {"lessonId": lid, "audioAssetId": aid, "slidesAssetId": sid}
    if title:
        body["title"] = title
    r = client.post(f"{API}/jobs", json=body)
    assert r.status_code == 202, r.text
    wait_status(client, r.json()["jobId"])
    return lid


@pytest.fixture(scope="module")
def lesson(client):
    """共享的已完成课时（mock 样例含洛必达/极限等句）。"""
    return _done_lesson(client, title="AI 契约测试课时")


@pytest.fixture(scope="module")
def brief(client, lesson):
    r = client.get(f"{API}/lessons/{lesson}/brief")
    assert r.status_code == 200, r.text
    return r.json()


# ---------- 1. AI 速览（自动产出） ----------

def test_brief_schema_and_auto_quiz(client, lesson, brief):
    assert_schema(brief, resp_schema(f"{API}/lessons/{{lessonId}}/brief", "get", "200"))
    assert brief["lessonId"] == lesson
    assert brief["provider"] == "mock"
    assert brief["headline"].strip()
    assert 1 <= len(brief["points"]) <= 5
    sentences = client.get(f"{API}/lessons/{lesson}/result").json()["sentences"]
    ids = {s["id"] for s in sentences}
    for p in brief["points"]:
        assert p["text"].strip()
        assert p["sentenceId"] is None or p["sentenceId"] in ids
    assert brief["keywords"] and all(k.strip() for k in brief["keywords"])
    # 自动产出的 3 题随堂自测：与 brief.autoQuizId 一致
    assert brief["autoQuizId"]
    quiz = brief["autoQuiz"]
    assert quiz["quizId"] == brief["autoQuizId"]
    assert quiz["kind"] == "practice" and quiz["provider"] == "mock"
    assert len(quiz["questions"]) == 3
    for q in quiz["questions"]:
        assert len(q["options"]) == 4 and 0 <= q["answerIndex"] <= 3 and q["analysis"].strip()
    # 计划不自动落库：done 后仍为 null，由前端/用户主动生成
    assert brief["planId"] is None
    assert brief["nextAction"]["action"] == "quiz"
    assert brief["nextAction"]["label"].strip() and brief["nextAction"]["text"].strip()


def test_brief_is_persisted_and_idempotent(client, lesson, brief):
    again = client.get(f"{API}/lessons/{lesson}/brief").json()
    assert again["generatedAt"] == brief["generatedAt"]  # 同一条落库记录，不重复调模型
    assert again["headline"] == brief["headline"]
    assert again["autoQuizId"] == brief["autoQuizId"]
    # mock 确定性：同一课时两次速览要点完全一致
    assert again["points"] == brief["points"] and again["keywords"] == brief["keywords"]


def test_brief_error_paths(client):
    assert_error(client.get(f"{API}/lessons/ls_nope/brief"), 404)
    # 课时已建（上传即建）但任务未完成 → 404 RESULT_NOT_FOUND
    lid, _aid, _sid = new_lesson(client, seconds=3.0, with_slides=False)
    assert_error(client.get(f"{API}/lessons/{lid}/brief"), 404)


# ---------- 2. 问答学伴 ----------

def test_chat_answer_with_citations(client, lesson, brief):
    r = client.post(f"{API}/lessons/{lesson}/chat",
                    json={"question": "洛必达法则使用前要确认什么？"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert_schema(body, resp_schema(f"{API}/lessons/{{lessonId}}/chat", "post", "200"))
    assert body["provider"] == "mock" and body["lessonId"] == lesson
    assert body["answer"].strip()
    ids = {s["id"] for s in
           client.get(f"{API}/lessons/{lesson}/result").json()["sentences"]}
    assert body["citations"], "命中课堂内容的问题必须带原句出处"
    assert all(c in ids for c in body["citations"])
    assert [d["sentenceId"] for d in body["citationDetails"]] == body["citations"]
    for d in body["citationDetails"]:
        assert d["text"].strip() and isinstance(d["startMs"], int)
    assert 1 <= len(body["followups"]) <= 3


def test_chat_with_history_and_honest_miss(client, lesson):
    r = client.post(f"{API}/lessons/{lesson}/chat", json={
        "question": "那它的适用条件里导数的极限要求是什么？",
        "history": [
            {"role": "user", "content": "这节课讲了什么？"},
            {"role": "assistant", "content": "本课时重点讲解洛必达法则……"},
        ],
    })
    assert r.status_code == 200, r.text
    assert_schema(r.json(), resp_schema(f"{API}/lessons/{{lessonId}}/chat", "post", "200"))
    # 课堂里没讲到的内容：不编造出处（citations 为空），也给出可操作建议
    miss = client.post(f"{API}/lessons/{lesson}/chat",
                       json={"question": "薛定谔方程的量子隧穿怎么推导？"})
    assert miss.status_code == 200, miss.text
    mb = miss.json()
    assert mb["citations"] == [] and mb["citationDetails"] == []
    assert "没有找到" in mb["answer"] or "没" in mb["answer"]


def test_chat_error_paths(client, lesson):
    assert_error(client.post(f"{API}/lessons/{lesson}/chat", json={"question": "   "}), 422)
    assert_error(client.post(f"{API}/lessons/{lesson}/chat", json={"question": "问" * 501}), 422)
    assert_error(client.post(f"{API}/lessons/ls_nope/chat", json={"question": "你好"}), 404)


# ---------- 3. 提示阶梯 ----------

def test_hint_ladder_never_leaks_before_level3(client, brief):
    quiz = brief["autoQuiz"]
    q = quiz["questions"][0]
    correct = q["options"][q["answerIndex"]].strip()
    url = f"{API}/quizzes/{quiz['quizId']}/hint"
    schema = resp_schema(f"{API}/quizzes/{{quizId}}/hint", "post", "200")

    h1 = client.post(url, json={"questionId": q["id"], "level": 1})
    assert h1.status_code == 200, h1.text
    b1 = h1.json()
    assert_schema(b1, schema)
    assert b1["level"] == 1 and b1["revealAnswer"] is False and b1["provider"] == "mock"
    assert b1["text"].strip() and correct not in b1["text"]

    h2 = client.post(url, json={"questionId": q["id"], "level": 2})
    assert h2.status_code == 200, h2.text
    b2 = h2.json()
    assert_schema(b2, schema)
    assert b2["level"] == 2 and b2["revealAnswer"] is False
    assert b2["text"].strip() and correct not in b2["text"]
    assert b2["text"] != b1["text"]

    h3 = client.post(url, json={"questionId": q["id"], "level": 3})
    assert h3.status_code == 200, h3.text
    b3 = h3.json()
    assert_schema(b3, schema)
    assert b3["level"] == 3 and b3["revealAnswer"] is True
    assert correct in b3["text"] and q["analysis"][:12] in b3["text"]


def test_hint_error_paths(client, brief):
    quiz = brief["autoQuiz"]
    url = f"{API}/quizzes/{quiz['quizId']}/hint"
    qid = quiz["questions"][0]["id"]
    assert_error(client.post(url, json={"questionId": qid, "level": 4}), 422)
    assert_error(client.post(url, json={"questionId": qid, "level": 0}), 422)
    assert_error(client.post(url, json={"questionId": "q_99", "level": 1}), 422)
    assert_error(client.post(f"{API}/quizzes/qz_nope/hint",
                             json={"questionId": qid, "level": 1}), 404)


# ---------- 4. 资源推荐理由 ----------

def test_recommend_resources_same_order_as_pool(client):
    kws = ["白盒测试", "逻辑覆盖"]
    r = client.post(f"{API}/resources/recommend", json={"keywords": kws, "limit": 6})
    assert r.status_code == 200, r.text
    body = r.json()
    assert_schema(body, resp_schema(f"{API}/resources/recommend", "post", "200"))
    assert body["matchedBy"] == "pool-keyword" and body["poolSize"] == 142
    assert body["provider"] == "mock" and body["keywords"] == kws
    pooled = client.get(f"{API}/resources", params={"keywords": ",".join(kws), "limit": 6}).json()
    assert [it["id"] for it in body["items"]] == [it["id"] for it in pooled["items"]]
    assert body["items"], "白盒测试必须命中资源池"
    for it in body["items"]:
        assert it["reason"].strip(), f"资源 {it['id']} 缺少推荐理由"
        assert "白盒测试" in it["reason"] or "逻辑覆盖" in it["reason"]


def test_recommend_resources_no_hit_and_errors(client):
    r = client.post(f"{API}/resources/recommend", json={"keywords": ["量子隧穿"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert_schema(body, resp_schema(f"{API}/resources/recommend", "post", "200"))
    assert body["items"] == [] and body["provider"] == "mock"
    assert_error(client.post(f"{API}/resources/recommend", json={"keywords": []}), 422)
    assert_error(client.post(f"{API}/resources/recommend", json={"keywords": ["  "]}), 422)


# ---------- 5. 首页 AI 简报 ----------

def test_home_brief_schema_and_real_stats(client, lesson):
    r = client.get(f"{API}/home/brief")
    assert r.status_code == 200, r.text
    body = r.json()
    assert_schema(body, resp_schema(f"{API}/home/brief", "get", "200"))
    assert body["provider"] == "mock"
    assert body["headline"].strip()
    assert 1 <= len(body["points"]) <= 4 and all(p.strip() for p in body["points"])
    sug = body["suggestion"]
    assert sug["text"].strip() and sug["label"].strip()
    assert sug["action"] in ("upload", "lesson", "plan", "quiz", "resources")
    if sug["action"] != "upload":
        assert sug["lessonId"], "非 upload 建议必须指向具体课时"
    # 真实学情：至少已有本模块创建的课时
    joined = body["headline"] + " ".join(body["points"])
    assert "课时" in joined or "《" in joined


def test_home_brief_empty_state_suggests_upload():
    """无课时口径（单元级）：mock 确定性模板给出的下一步必须是 upload。"""
    res = ai_mod.MockAI().home_brief({"stats": {"lessons": 0}, "recentLessons": [],
                                      "weakPoints": []})
    assert res["suggestion"]["action"] == "upload"
    assert res["suggestion"]["lessonId"] is None
    assert len(res["points"]) >= 2


# ---------- 6. 静音录屏兜底（0 句转写，仅画面 OCR 页要点） ----------

def _silent_ocr_lesson():
    """直接落一条 done 结果：sentences=[]，pages[].points 来自画面 OCR（citations 空）。"""
    from server import storage
    lid = base.new_id("ls")
    now = storage.now_iso()
    result = {
        "lessonId": lid, "durationMs": 60000,
        "pages": [{"pageNo": 1, "title": "WebHttpHtml5 录制", "startMs": 0,
                   "endMs": 60000, "confidence": 0.9, "revisited": False,
                   "points": [
                       {"text": "web_reg_save_param 关联参数", "citations": []},
                       {"text": "数据驱动测试 dataset.csv", "citations": []},
                   ], "quotes": []}],
        "sentences": [], "doubts": [], "extensions": [],
        "trustReport": {"sentenceCount": 0, "highConfidenceSentences": 0,
                        "lowConfidenceSentences": 0, "boundaryCount": 0,
                        "lowConfidenceBoundaries": 0, "extensionSentenceCount": 0,
                        "note": "no_valid_speech", "generatedAt": now},
        "audioPolicy": {"retention": "ephemeral", "serverDeletedAt": now},
    }
    with storage.db() as conn:
        conn.execute("INSERT INTO lessons(lesson_id, retention, created_at) "
                     "VALUES (?,?,?)", (lid, "ephemeral", now))
        conn.execute("INSERT INTO lessons_meta(lesson_id, title) VALUES (?,?)",
                     (lid, "软件测试录屏"))
        conn.execute(
            "INSERT INTO jobs(job_id, lesson_id, audio_asset_id, status, progress, "
            "stage, options_json, result_json, created_at, finished_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (storage.new_id("job"), lid, "ast_stub", "done", 100, "完成",
             "{}", storage.dumps(result), now, now))
    return lid


def test_silent_ocr_lesson_brief_chat_and_quiz(client):
    """静音录屏（无语音句）：速览/自测/学伴依据画面 OCR 要点照常可用，不伪造句 id。"""
    lid = _silent_ocr_lesson()
    r = client.get(f"{API}/lessons/{lid}/brief")
    assert r.status_code == 200, r.text
    b = r.json()
    assert_schema(b, resp_schema(f"{API}/lessons/{{lessonId}}/brief", "get", "200"))
    assert b["provider"] == "mock"
    assert b["headline"].strip() and b["points"]
    assert all(p["sentenceId"] is None for p in b["points"]), "无转写句不得伪造出处"
    joined = " ".join(p["text"] for p in b["points"])
    assert "web_reg_save_param" in joined or "数据驱动测试" in joined
    assert b["keywords"]
    assert b["autoQuizId"] and len(b["autoQuiz"]["questions"]) == 3
    c = client.post(f"{API}/lessons/{lid}/chat",
                    json={"question": "这节课讲了哪些重点？"})
    assert c.status_code == 200, c.text
    assert c.json()["answer"].strip() and c.json()["citations"] == []

# ---------- 7. 逐页学习笔记（study-notes：知识点 / 四段式深度讲解 / 4–5 要点 / 知识扩展 / 易错） ----------

def _noisy_ocr_lesson():
    """直接落一条 done 结果：2 页画面 OCR 含大量界面噪声（菜单栏/版本号/路径/跨页重复窗口标题）。"""
    from server import storage
    lid = base.new_id("ls")
    now = storage.now_iso()
    p1 = ("WebHttpHtml5 - HPE Virtual User Generator - Web - HTTP/HTML\n"
          "文件(F)  编辑(E)  查看(V)  搜索(S)  设计(D)  录制(R)  回放(P)  工具(T)\n"
          "5.5.6\n"
          "/reports/2026-12-22-demo.md\n"
          "web_reg_save_param 关联 userSession 动态会话\n"
          "数据驱动测试 dataset.csv\n"
          "WebHttpHtml5 回放摘要")
    p2 = ("WebHttpHtml5 - HPE Virtual User Generator - Web - HTTP/HTML\n"
          "文件(F)  编辑(E)  查看(V)  搜索(S)  设计(D)  录制(R)  回放(P)  工具(T)\n"
          "web_url 打开 welcome.pl 页面\n"
          "lr_think_time 模拟用户思考时间\n"
          "WebHttpHtml5 回放摘要")
    result = {
        "lessonId": lid, "durationMs": 30000, "sourceKind": "video",
        "pages": [
            {"pageNo": 1, "title": "WebHttpHtml5 - HPE Virtual User Generator - Web - HTTP/HTML",
             "startMs": 0, "endMs": 15000, "confidence": 0.9, "revisited": False,
             "points": [{"text": "web_reg_save_param 关联 userSession 动态会话", "citations": []},
                        {"text": "数据驱动测试 dataset.csv", "citations": []}], "quotes": []},
            {"pageNo": 2, "title": "WebHttpHtml5 - HPE Virtual User Generator - Web - HTTP/HTML",
             "startMs": 15000, "endMs": 30000, "confidence": 0.9, "revisited": False,
             "points": [{"text": "web_url 打开 welcome.pl 页面", "citations": []},
                        {"text": "lr_think_time 模拟用户思考时间", "citations": []}], "quotes": []},
        ],
        "visualPages": [
            {"pageId": "vp_01", "t0Ms": 0, "t1Ms": 15000, "kind": "slide",
             "frameUrl": f"/api/v1/media/{lid}/frames/vp_01", "ocrText": p1,
             "ocrConfidence": 0.95, "badges": ["raster-not-editable", "mock-ocr"]},
            {"pageId": "vp_02", "t0Ms": 15000, "t1Ms": 30000, "kind": "slide",
             "frameUrl": f"/api/v1/media/{lid}/frames/vp_02", "ocrText": p2,
             "ocrConfidence": 0.95, "badges": ["raster-not-editable", "mock-ocr"]},
        ],
        "sentences": [], "doubts": [], "extensions": [],
        "trustReport": {"sentenceCount": 0, "highConfidenceSentences": 0,
                        "lowConfidenceSentences": 0, "boundaryCount": 0,
                        "lowConfidenceBoundaries": 0, "extensionSentenceCount": 0,
                        "note": "no_valid_speech", "generatedAt": now},
        "audioPolicy": {"retention": "ephemeral", "serverDeletedAt": now},
    }
    with storage.db() as conn:
        conn.execute("INSERT INTO lessons(lesson_id, retention, created_at) VALUES (?,?,?)",
                     (lid, "ephemeral", now))
        conn.execute("INSERT INTO lessons_meta(lesson_id, title) VALUES (?,?)",
                     (lid, "软件测试高级技术 · 录屏"))
        conn.execute(
            "INSERT INTO jobs(job_id, lesson_id, audio_asset_id, status, progress, "
            "stage, options_json, result_json, created_at, finished_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (storage.new_id("job"), lid, "ast_stub", "done", 100, "完成",
             "{}", storage.dumps(result), now, now))
    return lid


def test_study_notes_schema_and_idempotent(client, lesson):
    r = client.get(f"{API}/lessons/{lesson}/study-notes")
    assert r.status_code == 200, r.text
    n = r.json()
    assert_schema(n, resp_schema(f"{API}/lessons/{{lessonId}}/study-notes", "get", "200"))
    assert n["lessonId"] == lesson and n["provider"] == "mock"
    res = client.get(f"{API}/lessons/{lesson}/result").json()
    assert len(n["items"]) == len(res["pages"]) and n["items"]
    by_no = {it["pageNo"]: it for it in n["items"]}
    for p in res["pages"]:
        it = by_no[p["pageNo"]]
        assert it["knowledgePoint"].strip() and len(it["knowledgePoint"]) <= 24
        assert 60 <= len(it["explanation"]) <= 460, it["explanation"]
        for mark in ("①", "②", "③", "④"):
            assert mark in it["explanation"], f"讲解应为四段式（缺 {mark}）：{it['explanation']}"
        assert "未识别出可用文字" not in it["explanation"], "有素材的页不应说没识别出文字"
        assert 4 <= len(it["keyPoints"]) <= 5 and all(k.strip() for k in it["keyPoints"])
        assert it["deepDive"].strip() and len(it["deepDive"]) >= 30
        assert 1 <= len(it["pitfalls"]) <= 2 and all(p.strip() for p in it["pitfalls"])
        assert it["source"] in ("ocr", "sentence", "mixed", "none")
    again = client.get(f"{API}/lessons/{lesson}/study-notes").json()
    assert again["generatedAt"] == n["generatedAt"] and again["items"] == n["items"], \
        "同一结果任务缓存命中，不重复调模型"


def test_study_notes_clean_ocr_noise_and_cover_every_page(client):
    """画面 OCR 清洗：菜单栏/版本号/路径/跨页重复窗口标题不进要点；每页仍有知识点＋讲解。"""
    lid = _noisy_ocr_lesson()
    r = client.get(f"{API}/lessons/{lid}/study-notes")
    assert r.status_code == 200, r.text
    n = r.json()
    assert_schema(n, resp_schema(f"{API}/lessons/{{lessonId}}/study-notes", "get", "200"))
    assert [it["pageNo"] for it in n["items"]] == [1, 2]
    joined = " ".join(it["knowledgePoint"] + " " + it["explanation"] + " " + " ".join(it["keyPoints"])
                      for it in n["items"])
    for noise in ("文件(F)", "5.5.6", "/reports/2026", "HPE Virtual User Generator"):
        assert noise not in joined, f"界面噪声未清洗：{noise}"
    assert "web_reg_save_param" in joined or "数据驱动测试" in joined
    assert "web_url" in joined or "lr_think_time" in joined
    for it in n["items"]:
        assert it["knowledgePoint"] and not it["knowledgePoint"].startswith("WebHttpHtml5 -")
        assert 4 <= len(it["keyPoints"]) <= 5
        assert "①" in it["explanation"] and "④" in it["explanation"]
        assert it.get("deepDive")
        assert "未识别出可用文字" not in it["explanation"]


def test_study_notes_error_paths(client):
    assert_error(client.get(f"{API}/lessons/ls_nope/study-notes"), 404)
    lid, _aid, _sid = new_lesson(client, seconds=3.0, with_slides=False)
    r = client.get(f"{API}/lessons/{lid}/study-notes")
    assert_error(r, 404)
    assert r.json()["code"] == "RESULT_NOT_FOUND"
