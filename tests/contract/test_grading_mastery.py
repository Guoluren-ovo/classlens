# -*- coding: utf-8 -*-
"""第二期契约测试：判分分级（P6a）、掌握度与星级解耦（P6b）、艾宾浩斯到期队列与课堂出处溯源。

运行注意：必须先 import test_contract，以隔离 .env 中的真实 DashScope provider。
"""
from __future__ import annotations

import test_contract as _base  # noqa: F401 —— 导入期固定 CLASSLENS_DATA_DIR / AI_PROVIDER=mock

import pytest

from test_contract import assert_error, assert_schema, client  # noqa: F401
from server import grading, mastery, storage

API = "/api/v1"
ASSESS = f"{API}/assessment"


def _mk_wrong(client, *, qtype="single", **extra):
    body = {"type": qtype, "category": "软件测试", "subcategory": "黑盒测试"}
    body.update(extra)
    r = client.post(f"{ASSESS}/wrong-questions", json=body)
    assert r.status_code == 201, r.text
    assert_schema(r.json(), {"$ref": "#/components/schemas/WrongQuestion"})
    return r.json()


def _redo_one(client, wid: str, answer: dict):
    p = client.post(f"{ASSESS}/practice", json={"mode": "wrong", "wrongIds": [wid], "count": 1})
    assert p.status_code == 200, p.text
    assert_schema(p.json(), {"$ref": "#/components/schemas/AssessmentPractice"})
    q = p.json()["questions"][0]
    payload = {"questionId": q["id"]}
    payload.update(answer)
    s = client.post(f"{API}/quizzes/{p.json()['quizId']}/answers", json={"answers": [payload]})
    assert s.status_code == 200, s.text
    assert_schema(s.json(), {"$ref": "#/components/schemas/QuizResult"})
    return p.json(), s.json()


def test_mastery_probability_model_unit():
    assert mastery.compute_mastery_prob(0, 0, 0) == 0.0
    p1 = mastery.compute_mastery_prob(1, 1, 1)
    assert 0.2 < p1 < mastery.MASTERY_THRESHOLD
    assert mastery.state_of(p1, 1) == "learning"
    p2 = mastery.compute_mastery_prob(2, 2, 2)
    assert p1 < p2 < mastery.MASTERY_THRESHOLD
    p3 = mastery.compute_mastery_prob(3, 3, 3)
    assert p3 >= mastery.MASTERY_THRESHOLD
    assert mastery.state_of(p3, 3) == "mastered"
    assert mastery.EBBINGHAUS_DAYS == (1, 2, 4, 7, 15, 30)
    assert mastery.stage_after(False, 4) == (0, 1)


def test_fill_local_equivalence_rules():
    assert grading.grade_fill_local("等价类划分", "等价类划分法|等价类划分") is True
    assert grading.grade_fill_local("语句覆盖， 判定覆盖", "判定覆盖、语句覆盖") is True
    assert grading.grade_fill_local("Selenium", "selenium") is True
    assert grading.grade_fill_local("随机猜测法", "等价类划分") is False


def test_stars_decoupled_from_mastery_and_ebbinghaus_due(client):
    w = _mk_wrong(client, stem=f"掌握度解耦测试题-{storage.new_id('t')}",
                  type="single", options=["等价类划分", "随机测试", "编译原理", "操作系统"],
                  answerIndex=0, stars=5)
    wid = w["id"]
    assert w["masteryState"] == "new" and w["stars"] == 5
    # 今日到期队列默认包含刚收录的新错题
    due_p = client.post(f"{ASSESS}/practice", json={"mode": "due", "count": 20}).json()
    assert due_p["mode"] == "due" and due_p["questions"]

    # 答错 -> 已收录；把到期时间推到未来，dueOnly 不应再捞出
    p, s = _redo_one(client, wid, {"choice": 1})
    assert s["score"] == 0
    it = s["perQuestion"][0]
    assert it["wrongId"] == wid and it["gradingMode"] == "deterministic" and it["aiJudged"] is False
    from server import mastery as _m
    future_iso = _m.due_iso(10)
    with storage.db() as conn:
        conn.execute("UPDATE wrong_questions SET next_review_at=? WHERE wrong_id=?", (future_iso, wid))
    due_filtered = client.get(f"{ASSESS}/wrong-questions", params={"dueOnly": True, "limit": 200}).json()
    assert all(x["id"] != wid for x in due_filtered["items"])
    # 手动标回 review 会重置 next_review_at 立即可复习
    back = client.patch(f"{ASSESS}/wrong-questions/{wid}", json={"status": "review"}).json()
    assert back["masteryState"] == "learning" and back["masteryState"] != "mastered"

    # 连续答对推进：第 1、2 次仍 review/learning，第 3 次达到阈值转 mastered，stars 全程 5 不变
    seen_states = []
    for i in range(5):
        _, s_ok = _redo_one(client, wid, {"choice": 0})
        assert s_ok["score"] == 1
        d = client.get(f"{ASSESS}/wrong-questions/{wid}").json()
        assert d["stars"] == 5
        seen_states.append(d["masteryState"])
        if d["masteryState"] == "mastered":
            assert d["masteryProb"] >= d["masteryThreshold"] and i >= 1
            break
    else:
        pytest.fail(f"连续答对未达掌握状态: {seen_states}")
    # 手动改回 review 后再答错一次 -> 掌握度回落
    client.patch(f"{ASSESS}/wrong-questions/{wid}", json={"status": "review"})
    _redo_one(client, wid, {"choice": 2})
    after_wrong = client.get(f"{ASSESS}/wrong-questions/{wid}").json()
    assert after_wrong["status"] == "review" and after_wrong["masteryState"] == "learning"
    assert after_wrong["reviewStage"] == 0 and after_wrong["correctStreak"] == 0

    # 清理，避免影响其他测试
    assert client.delete(f"{ASSESS}/wrong-questions/{wid}").status_code == 204


def test_multi_local_grading_and_wrong_redo(client):
    w = _mk_wrong(client, stem="多选题判分：以下属于黑盒测试方法的有（ ）", type="multi",
                  options=["等价类划分法", "边界值分析法", "语句覆盖", "判定覆盖"],
                  answerIndices=[0, 1], stars=3)
    wid = w["id"]
    assert w["typeLabel"] == "多选题" and w["answerIndices"] == [0, 1]
    assert w["answerKey"] == "A、B"

    # 少选不得分（本地确定性判分）
    _, s1 = _redo_one(client, wid, {"choices": [0]})
    assert s1["score"] == 0 and s1["perQuestion"][0]["gradingMode"] == "deterministic"
    assert s1["perQuestion"][0]["aiJudged"] is False and s1["perQuestion"][0]["wrongId"] == wid

    # 多选（全对）得分
    p3, s2 = _redo_one(client, wid, {"choices": [1, 0]})  # 顺序不同也判对
    assert s2["score"] == 1 and s2["perQuestion"][0]["answerIndices"] == [0, 1]
    assert p3["questions"][0]["answerFormat"] == "multi"

    # 参数校验：multi 缺 choices / 下标越界 / choices 与 choice 重复
    qid = p3["quizId"]
    # 重复提交不同题目外的 questionId -> 422
    bad = client.post(f"{API}/quizzes/{qid}/answers",
                      json={"answers": [{"questionId": "q_01", "choices": [0, 99]}]})
    assert_error(bad, 422)
    client.delete(f"{ASSESS}/wrong-questions/{wid}")


def test_fill_strict_fallback_and_idempotent_regrade(client):
    w = _mk_wrong(client, stem="白盒测试中检查每条语句是否被执行的覆盖标准是____。",
                  type="fill", answerText="语句覆盖", stars=4,
                  analysis="语句覆盖（Statement Coverage）关注每条可执行语句是否被测试执行。")
    wid = w["id"]
    # 1) 同义但非逐字表述：在 mock 离线无云模型下诚实标 pendingReview，不伪造判对
    _, s = _redo_one(client, wid, {"text": "语句覆盖准则"})
    assert s["score"] == 0
    item = s["perQuestion"][0]
    assert item["gradingMode"] == "deterministic-strict" and item["pendingReview"] is True
    assert item["aiJudged"] is False

    # 2) 查询最近成绩接口
    p_redo = client.post(f"{ASSESS}/practice", json={"mode": "wrong", "wrongIds": [wid], "count": 1}).json()
    qz_id = p_redo["quizId"]
    un_sub = client.get(f"{API}/quizzes/{qz_id}/result")
    assert_error(un_sub, 404)
    s2 = client.post(f"{API}/quizzes/{qz_id}/answers",
                     json={"answers": [{"questionId": p_redo["questions"][0]["id"], "text": "语句覆盖"}]})
    assert s2.status_code == 200 and s2.json()["score"] == 1
    g = client.get(f"{API}/quizzes/{qz_id}/result")
    assert g.status_code == 200
    assert_schema(g.json(), {"$ref": "#/components/schemas/QuizResult"})
    assert g.json()["score"] == 1

    # 3) 把第 1 次「语句覆盖准则」那次测验通过新提交构造非精确答再改判
    p3 = client.post(f"{ASSESS}/practice", json={"mode": "wrong", "wrongIds": [wid], "count": 1}).json()
    qz3 = p3["quizId"]
    qid3 = p3["questions"][0]["id"]
    s3 = client.post(f"{API}/quizzes/{qz3}/answers",
                     json={"answers": [{"questionId": qid3, "text": "语句覆盖法"}]}).json()
    assert s3["score"] == 0
    # 重复改判为对：结果幂等，attemptsCount 不重复增加
    r1 = client.post(f"{API}/quizzes/{qz3}/regrade",
                     json={"questionId": qid3, "correct": True, "reason": "语义等价，人工确认正确"})
    assert r1.status_code == 200, r1.text
    assert_schema(r1.json(), {"$ref": "#/components/schemas/QuizResult"})
    assert r1.json()["score"] == 1 and r1.json()["perQuestion"][0]["overridden"] is True
    r2 = client.post(f"{API}/quizzes/{qz3}/regrade",
                     json={"questionId": qid3, "correct": True, "reason": "再次确认"})
    assert r2.status_code == 200 and r2.json()["score"] == 1
    d = client.get(f"{ASSESS}/wrong-questions/{wid}").json()
    assert d["masteryState"] != "mastered"  # 5 星? 本题为 4 星；且单次答对不应直接毕业
    client.delete(f"{ASSESS}/wrong-questions/{wid}")


def test_ai_semantic_grading_flagged_and_overridable(client, monkeypatch):
    from server import ai as ai_mod
    monkeypatch.setattr(ai_mod, "dashscope_available", lambda: True)
    calls = []

    def fake_chat(system, user, timeout=30, max_tokens=None):
        calls.append(user)
        return {"correct": True, "reason": "学生表述与标准答案核心概念等价"}

    monkeypatch.setattr(ai_mod, "dashscope_chat_json", fake_chat)
    # 直接构造一道 fill 测验验证 AI 语义判对标记
    with storage.db() as conn:
        quiz_id = storage.new_id("qz")
        q = [{"id": "q_01", "type": "fill", "stem": "测试覆盖率中的判定覆盖又称什么？",
              "options": [], "answerText": "分支覆盖", "analysis": "判定覆盖也称分支覆盖。",
              "category": "软件测试", "subcategory": "白盒测试", "tags": ["白盒测试"],
              "verified": True}]
        conn.execute(
            "INSERT INTO quizzes(quiz_id, lesson_id, kind, provider, questions_json, user_id, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (quiz_id, "assessment", "assessment", "test", storage.dumps(q), storage.DEMO_USER_ID, storage.now_iso()))
    r = client.post(f"{API}/quizzes/{quiz_id}/answers",
                    json={"answers": [{"questionId": "q_01", "text": "分支测试覆盖方式"}]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert_schema(body, {"$ref": "#/components/schemas/QuizResult"})
    assert body["score"] == 1 and calls, "同义表述应调用一次语义核验"
    assert body["perQuestion"][0]["gradingMode"] == "ai-semantic"
    assert body["perQuestion"][0]["aiJudged"] is True
    # 用户不认可 AI 判分 → 人工改判为错
    rb = client.post(f"{API}/quizzes/{quiz_id}/regrade",
                     json={"questionId": "q_01", "correct": False, "reason": "术语并不完全等价"})
    assert rb.status_code == 200 and rb.json()["score"] == 0
    assert rb.json()["perQuestion"][0]["correct"] is False


def test_wrong_lesson_source_trace(client):
    from server import learning
    with storage.db() as conn:
        lid = storage.new_id("ls")
        now = storage.now_iso()
        conn.execute("INSERT INTO lessons(lesson_id, retention, created_at) VALUES (?,?,?)",
                     (lid, "keep", now))
        conn.execute("INSERT OR REPLACE INTO lessons_meta(lesson_id, title) VALUES (?,?)",
                     (lid, "软件测试·白盒覆盖课堂"))
        result_json = {
            "sentences": [{"id": "s_42", "text": "判定覆盖要求每个判定的真假分支都至少执行一次。", "startMs": 65000, "endMs": 70000, "pageNo": 3}],
            "pages": [{"pageNo": 3, "title": "判定覆盖", "t0Ms": 60000, "t1Ms": 75000}],
        }
        conn.execute(
            "INSERT INTO jobs(job_id, lesson_id, audio_asset_id, status, progress, stage, options_json, created_at, result_json)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (storage.new_id("jb"), lid, "as_dummy", "done", 100, "done", "{}", now, storage.dumps(result_json)))
        quiz_id = storage.new_id("qz")
        qs = [{"id": "q_01", "type": "single", "stem": "判定覆盖关注什么？", "options": ["语句执行", "真假分支均执行", "路径数", "圈复杂度"],
               "answerIndex": 1, "analysis": "判定覆盖要求真假分支都执行。", "sentenceId": "s_42", "pageNo": 3}]
        conn.execute(
            "INSERT INTO quizzes(quiz_id, lesson_id, kind, provider, questions_json, user_id, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (quiz_id, lid, "practice", "test", storage.dumps(qs), storage.DEMO_USER_ID, now))
    s = client.post(f"{API}/quizzes/{quiz_id}/answers", json={"answers": [{"questionId": "q_01", "choice": 0}]})
    assert s.status_code == 200, s.text
    wid = s.json()["perQuestion"][0]["wrongId"]
    assert wid
    w = client.get(f"{ASSESS}/wrong-questions/{wid}").json()
    assert w["lessonId"] == lid and w["sourceSentenceId"] == "s_42" and w["sourceStartMs"] == 65000 and w["sourcePageNo"] == 3
    tr = client.get(f"{ASSESS}/wrong-questions/{wid}/source")
    assert tr.status_code == 200
    assert_schema(tr.json(), {"$ref": "#/components/schemas/WrongSourceTrace"})
    tb = tr.json()
    assert tb["hasSource"] is True and "真假分支" in tb["text"] and tb["startMs"] == 65000
    assert f"seekMs=65000" in (tb["lessonUrl"] or "")
    client.delete(f"{ASSESS}/wrong-questions/{wid}")


def test_search_origin_and_multi_create_validation(client):
    q_seed = next(q for q in grading_mod_seed() if q.get("verified") and q.get("type") == "single")
    r = client.post(f"{ASSESS}/wrong-questions", json={"questionId": q_seed["id"], "origin": "search", "stars": 2})
    assert r.status_code == 201 and r.json()["origin"] == "search"
    client.delete(f"{ASSESS}/wrong-questions/{r.json()['id']}")
    # 多选未给够 2 个正确项 -> 422
    bad = client.post(f"{ASSESS}/wrong-questions",
                      json={"stem": "测试多选校验", "type": "multi", "options": ["a", "b", "c"], "answerIndices": [0]})
    assert_error(bad, 422)
    # origin 非法 -> 422
    bad2 = client.post(f"{ASSESS}/wrong-questions",
                       json={"questionId": q_seed["id"], "origin": "hack"})
    assert_error(bad2, 422)


def grading_mod_seed():
    import json
    from pathlib import Path
    p = Path(__file__).resolve().parents[2] / "server" / "question_bank_seed.json"
    return json.loads(p.read_text(encoding="utf-8"))
