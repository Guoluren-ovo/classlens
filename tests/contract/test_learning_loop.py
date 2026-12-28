# -*- coding: utf-8 -*-
"""学习闭环契约测试（契约 v0.3.0-draft；设计文档 2026-12-21-learning-loop）。

复用 test_contract 的环境准备（临时 DATA_DIR / mock ASR）、schema 校验器与
课时/任务 helpers；全部离线（AI_PROVIDER 默认 mock），不依赖外网 key。
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

# 先导入 base：它在 import 时设置 CLASSLENS_DATA_DIR / ASR_PROVIDER 等环境变量
import test_contract as base
from test_contract import (assert_error, assert_schema, client, create_job,  # noqa: F401
                           new_lesson, resp_schema, wait_status)

from server import storage  # noqa: E402

API = "/api/v1"


def _done_lesson(client, seconds=8.0, course_id=None, title=None):
    lid, aid, sid = new_lesson(client, seconds=seconds, with_slides=True)
    body = {"lessonId": lid, "audioAssetId": aid, "slidesAssetId": sid}
    if course_id:
        body["courseId"] = course_id
    if title:
        body["title"] = title
    r = client.post(f"{API}/jobs", json=body)
    assert r.status_code == 202, r.text
    wait_status(client, r.json()["jobId"])
    return lid


@pytest.fixture(scope="module")
def lesson(client):
    """共享的已完成课时（mock 样例含洛必达/极限等句）。"""
    return _done_lesson(client)


@pytest.fixture(scope="module")
def plan_lesson(client):
    """带疑点锚 + 解释 + 错题的课时，供计划/结业测试用。"""
    lid = _done_lesson(client)
    r = client.post(f"{API}/lessons/{lid}/marks",
                    json={"marks": [{"atMs": 1000, "note": "这里没听懂"}]})
    assert r.status_code == 200, r.text
    r = client.post(f"{API}/lessons/{lid}/explanations", json={"sentenceId": "s_5"})
    assert r.status_code == 201, r.text
    r = client.post(f"{API}/lessons/{lid}/quizzes",
                    json={"sentenceIds": ["s_5"], "count": 1})
    assert r.status_code == 201, r.text
    quiz = r.json()
    q = quiz["questions"][0]
    r = client.post(f"{API}/quizzes/{quiz['quizId']}/answers",
                    json={"answers": [{"questionId": q["id"],
                                       "choice": (q["answerIndex"] + 1) % 4}]})
    assert r.status_code == 200 and r.json()["score"] == 0, r.text
    return lid


# ---------- 解释 ----------

def test_explain_mock_deterministic_and_keywords(client, lesson):
    r1 = client.post(f"{API}/lessons/{lesson}/explanations", json={"sentenceId": "s_5"})
    assert r1.status_code == 201, r1.text
    exp = r1.json()
    assert_schema(exp, resp_schema(f"{API}/lessons/{{lessonId}}/explanations", "post", "201"))
    assert exp["provider"] == "mock"
    assert exp["keywords"], "keywords 不能为空"
    assert "洛必达" in exp["text"]  # canned 命中
    r2 = client.post(f"{API}/lessons/{lesson}/explanations", json={"sentenceId": "s_5"})
    assert r2.status_code == 201
    assert r2.json()["text"] == exp["text"], "mock 必须确定性：同输入同输出"
    assert r2.json()["keywords"] == exp["keywords"]
    assert r2.json()["id"] != exp["id"]
    # 仅追问（无句子上下文）也可解释，keywords 非空
    r3 = client.post(f"{API}/lessons/{lesson}/explanations",
                     json={"question": "什么是等价无穷小替换？"})
    assert r3.status_code == 201, r3.text
    assert r3.json()["keywords"]
    # doubtMarkId 路径：先打锚再解释
    client.post(f"{API}/lessons/{lesson}/marks", json={"marks": [{"atMs": 2000}]})
    r4 = client.post(f"{API}/lessons/{lesson}/explanations", json={"doubtMarkId": "mk_01"})
    assert r4.status_code == 201, r4.text
    assert r4.json()["doubtMarkId"] == "mk_01"


def test_explain_error_paths(client, lesson):
    assert_error(client.post(f"{API}/lessons/{lesson}/explanations", json={}), 422)
    assert_error(client.post(f"{API}/lessons/ls_nope/explanations",
                             json={"question": "x"}), 404)
    assert_error(client.post(f"{API}/lessons/{lesson}/explanations",
                             json={"sentenceId": "s_999"}), 422)
    assert_error(client.post(f"{API}/lessons/{lesson}/explanations",
                             json={"doubtMarkId": "mk_99"}), 404)
    bare, _, _ = new_lesson(client, seconds=3.0, with_slides=False)  # 无 done 结果
    assert_error(client.post(f"{API}/lessons/{bare}/explanations",
                             json={"sentenceId": "s_1"}), 404)


# ---------- 资源 ----------

def test_resources_pool_keyword_and_filters(client):
    r = client.get(f"{API}/resources", params={"keywords": "白盒"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert_schema(body, resp_schema(f"{API}/resources", "get", "200"))
    assert body["matchedBy"] == "pool-keyword"
    assert body["poolSize"] == 142, "资源库种子池 142 条（72 基础 + 30 学生 + 40 教师）"
    assert body["items"], "白盒关键词应命中资源池"
    for it in body["items"]:
        hay = it["title"] + " " + " ".join(it["tags"])
        assert "白盒" in hay
    r = client.get(f"{API}/resources",
                   params={"keywords": "洛必达,极限", "major": "数学", "grade": "大一"})
    assert r.status_code == 200
    items = r.json()["items"]
    assert items
    assert all(it["major"] == "数学" and it["grade"] == "大一" for it in items)
    r = client.get(f"{API}/resources",
                   params={"major": "软件工程", "grade": "大三", "limit": 3})
    assert r.status_code == 200 and len(r.json()["items"]) <= 3
    r = client.get(f"{API}/resources", params={"keywords": "不存在的关键词xyz"})
    assert r.status_code == 200 and r.json()["items"] == []


# ---------- 测验 ----------

def test_quiz_create_and_server_grading(client, lesson):
    r = client.post(f"{API}/lessons/{lesson}/quizzes",
                    json={"sentenceIds": ["s_5", "s_8"], "count": 2})
    assert r.status_code == 201, r.text
    quiz = r.json()
    assert_schema(quiz, resp_schema(f"{API}/lessons/{{lessonId}}/quizzes", "post", "201"))
    assert quiz["kind"] == "practice" and quiz["provider"] == "mock"
    assert len(quiz["questions"]) == 2
    for q in quiz["questions"]:
        assert len(q["options"]) == 4 and 0 <= q["answerIndex"] <= 3
    # 全对 → score=total（记一次「测验通过」）
    answers = [{"questionId": q["id"], "choice": q["answerIndex"]} for q in quiz["questions"]]
    r = client.post(f"{API}/quizzes/{quiz['quizId']}/answers", json={"answers": answers})
    assert r.status_code == 200, r.text
    res = r.json()
    assert_schema(res, resp_schema(f"{API}/quizzes/{{quizId}}/answers", "post", "200"))
    assert res["score"] == res["total"] == 2
    assert all(p["correct"] for p in res["perQuestion"])
    # 全错 → score=0，逐题给出服务端答案与解析
    wrong = [{"questionId": q["id"], "choice": (q["answerIndex"] + 1) % 4}
             for q in quiz["questions"]]
    r = client.post(f"{API}/quizzes/{quiz['quizId']}/answers", json={"answers": wrong})
    assert r.status_code == 200
    res = r.json()
    assert res["score"] == 0
    for p, q in zip(res["perQuestion"], quiz["questions"]):
        assert p["correct"] is False
        assert p["answerIndex"] == q["answerIndex"] and p["analysis"]
    # 部分作答：未答题计错
    r = client.post(f"{API}/quizzes/{quiz['quizId']}/answers",
                    json={"answers": [answers[0]]})
    assert r.status_code == 200
    res = r.json()
    assert res["score"] == 1 and res["total"] == 2
    assert res["perQuestion"][1]["correct"] is False


def test_quiz_error_paths(client, lesson):
    url = f"{API}/lessons/{lesson}/quizzes"
    assert_error(client.post(url, json={"sentenceIds": ["s_5"], "count": 0}), 422)
    assert_error(client.post(url, json={"sentenceIds": ["s_5"], "count": 6}), 422)
    assert_error(client.post(url, json={}), 422)
    assert_error(client.post(url, json={"sentenceIds": ["s_999"]}), 422)
    assert_error(client.post(url, json={"explanationId": "exp_nope"}), 404)
    assert_error(client.post(f"{API}/lessons/ls_nope/quizzes",
                             json={"sentenceIds": ["s_1"]}), 404)
    r = client.post(url, json={"sentenceIds": ["s_5"], "count": 1})
    qid = r.json()["quizId"]
    ans = f"{API}/quizzes/{qid}/answers"
    assert_error(client.post(f"{API}/quizzes/qz_nope/answers",
                             json={"answers": [{"questionId": "q_01", "choice": 0}]}), 404)
    assert_error(client.post(ans, json={"answers": []}), 422)
    assert_error(client.post(ans, json={"answers": [{"questionId": "q_01", "choice": 4}]}), 422)
    assert_error(client.post(ans, json={"answers": [{"questionId": "q_99", "choice": 0}]}), 422)


# ---------- 学习计划 ----------

def test_plan_generate_and_regenerate_keeps_done(client, plan_lesson):
    r = client.post(f"{API}/lessons/{plan_lesson}/plan")
    assert r.status_code == 201, r.text
    plan = r.json()
    assert_schema(plan, resp_schema(f"{API}/lessons/{{lessonId}}/plan", "post", "201"))
    kinds = {it["kind"] for it in plan["items"]}
    assert {"doubt", "weak", "resource"} <= kinds, "疑点/错题/资源三类齐备"
    doubt = next(it for it in plan["items"] if it["kind"] == "doubt")
    assert doubt["refId"] == "mk_01"
    weak = next(it for it in plan["items"] if it["kind"] == "weak")
    assert weak["refId"].endswith(":q_01")
    assert all(it["status"] == "pending" for it in plan["items"])
    # GET 与 POST 返回同一计划
    g = client.get(f"{API}/lessons/{plan_lesson}/plan")
    assert g.status_code == 200 and g.json()["planId"] == plan["planId"]
    # 完成 doubt 项后重生成：planId 不变、done 保留
    r = client.patch(f"{API}/plans/{plan['planId']}/items/{doubt['id']}",
                     json={"status": "done"})
    assert r.status_code == 200 and r.json()["status"] == "done"
    r = client.post(f"{API}/lessons/{plan_lesson}/plan")
    assert r.status_code == 201
    plan2 = r.json()
    assert plan2["planId"] == plan["planId"]
    done2 = [it for it in plan2["items"] if it["status"] == "done"]
    assert any(it["kind"] == "doubt" and it["refId"] == "mk_01" for it in done2)
    # 疑点被纠错解决后重生成：已 done 项仍保留（完成记录不丢）
    r = client.patch(f"{API}/lessons/{plan_lesson}/corrections",
                     json={"doubtResolves": ["mk_01"]})
    assert r.status_code == 200, r.text
    plan3 = client.post(f"{API}/lessons/{plan_lesson}/plan").json()
    assert any(it["kind"] == "doubt" and it["refId"] == "mk_01" and it["status"] == "done"
               for it in plan3["items"])


def test_plan_weak_keys_are_quiz_scoped(client, plan_lesson):
    """两个测验题号同为 q_01：前错后对 → weak 只含前者（跨测验不串号）。"""
    url = f"{API}/lessons/{plan_lesson}/quizzes"
    q1 = client.post(url, json={"sentenceIds": ["s_5"], "count": 1}).json()
    a1 = q1["questions"][0]["answerIndex"]
    client.post(f"{API}/quizzes/{q1['quizId']}/answers",
                json={"answers": [{"questionId": "q_01", "choice": (a1 + 1) % 4}]})
    q2 = client.post(url, json={"sentenceIds": ["s_5"], "count": 1}).json()
    a2 = q2["questions"][0]["answerIndex"]
    client.post(f"{API}/quizzes/{q2['quizId']}/answers",
                json={"answers": [{"questionId": "q_01", "choice": a2}]})
    plan = client.post(f"{API}/lessons/{plan_lesson}/plan").json()
    weak_refs = {it["refId"] for it in plan["items"] if it["kind"] == "weak"}
    assert f"{q1['quizId']}:q_01" in weak_refs
    assert f"{q2['quizId']}:q_01" not in weak_refs


def test_plan_test_gate_409_then_201(client, plan_lesson):
    plan = client.post(f"{API}/lessons/{plan_lesson}/plan").json()
    r = client.post(f"{API}/plans/{plan['planId']}/test")
    assert r.status_code == 409, r.text
    assert_error(r, 409)
    assert r.json()["remaining"] > 0  # 附加字段：前端 toast 用
    for it in plan["items"]:
        if it["status"] != "done":
            r = client.patch(f"{API}/plans/{plan['planId']}/items/{it['id']}",
                             json={"status": "done"})
            assert r.status_code == 200, r.text
    r = client.post(f"{API}/plans/{plan['planId']}/test")
    assert r.status_code == 201, r.text
    quiz = r.json()
    assert_schema(quiz, resp_schema(f"{API}/plans/{{planId}}/test", "post", "201"))
    assert quiz["kind"] == "plan-test" and len(quiz["questions"]) == 3
    got = client.get(f"{API}/lessons/{plan_lesson}/plan").json()
    assert got["testQuizId"] == quiz["quizId"]
    # 重复请求结业测试：返回同一份 quiz，不重复出题
    again = client.post(f"{API}/plans/{plan['planId']}/test")
    assert again.status_code == 201 and again.json()["quizId"] == quiz["quizId"]


def test_plan_error_paths(client, lesson, plan_lesson):
    assert_error(client.get(f"{API}/lessons/{lesson}/plan"), 404)  # 该课时未生成计划
    assert_error(client.post(f"{API}/lessons/ls_nope/plan"), 404)
    assert_error(client.patch(f"{API}/plans/pl_nope/items/pi_01",
                              json={"status": "done"}), 404)
    plan = client.get(f"{API}/lessons/{plan_lesson}/plan").json()
    assert_error(client.patch(f"{API}/plans/{plan['planId']}/items/pi_99",
                              json={"status": "done"}), 404)
    assert_error(client.patch(f"{API}/plans/{plan['planId']}/items/{plan['items'][0]['id']}",
                              json={"status": "finished"}), 422)
    assert_error(client.post(f"{API}/plans/pl_nope/test"), 404)


# ---------- 画像 / 签到 ----------

def test_checkin_streak_repeat_and_gap(client):
    before = client.get(f"{API}/profile").json()
    r = client.post(f"{API}/profile/checkin")
    assert r.status_code == 200, r.text
    p = r.json()
    assert_schema(p, resp_schema(f"{API}/profile/checkin", "post", "200"))
    assert p["checkedInToday"] is True and p["streakDays"] >= 1
    if not before["checkedInToday"]:
        assert p["points"] == before["points"] + 5
        assert p["activity"]["checkins"] == before["activity"]["checkins"] + 1
    # 当日重复签到：幂等，不重复加分
    again = client.post(f"{API}/profile/checkin").json()
    assert again["points"] == p["points"]
    assert again["streakDays"] == p["streakDays"]
    assert again["activity"]["checkins"] == p["activity"]["checkins"]
    # 昨天签过 → streak +1（直接改库模拟跨天）
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    with storage.db() as conn:
        conn.execute("UPDATE profile SET last_checkin_date=?, streak_days=3 WHERE id=1",
                     (yesterday,))
    p2 = client.post(f"{API}/profile/checkin").json()
    assert p2["streakDays"] == 4 and p2["checkedInToday"] is True
    # 断签（上次是 3 天前）→ streak 重置为 1
    gap = (date.today() - timedelta(days=3)).isoformat()
    with storage.db() as conn:
        conn.execute("UPDATE profile SET last_checkin_date=?, streak_days=4 WHERE id=1",
                     (gap,))
    p3 = client.post(f"{API}/profile/checkin").json()
    assert p3["streakDays"] == 1


def test_profile_put_get_and_points_derivation(client, lesson):
    r = client.put(f"{API}/profile", json={"displayName": "测试同学", "role": "teacher",
                                           "major": "数学", "grade": "大一"})
    assert r.status_code == 200, r.text
    assert_schema(r.json(), resp_schema(f"{API}/profile", "put", "200"))
    got = client.get(f"{API}/profile").json()
    assert got["displayName"] == "测试同学" and got["role"] == "teacher"
    assert got["major"] == "数学" and got["grade"] == "大一"
    assert_error(client.put(f"{API}/profile", json={"role": "admin"}), 422)
    assert_error(client.put(f"{API}/profile", json={"displayName": "   "}), 422)
    # 制造一次真实纠错，验证积分全部由活动推导（解释+10/通过+20/纠错+5/签到+5）
    r = client.patch(f"{API}/lessons/{lesson}/corrections",
                     json={"textFixes": [{"sentenceId": "s_1", "text": "自定义纠错文本甲"}]})
    assert r.status_code == 200 and r.json()["applied"] >= 1, r.text
    p = client.get(f"{API}/profile").json()
    a = p["activity"]
    assert a["explanations"] >= 1 and a["quizzesPassed"] >= 1
    assert a["corrections"] >= 1 and a["checkins"] >= 1
    assert p["points"] == 10 * a["explanations"] + 20 * a["quizzesPassed"] \
        + 5 * a["corrections"] + 5 * a["checkins"]
    assert p["level"] == 1 + p["points"] // 100
    # 还原演示默认画像，避免影响其它用例
    client.put(f"{API}/profile", json={"displayName": "同学", "role": "student",
                                       "major": "软件工程", "grade": "大三"})


# ---------- 课程分区 / 课时列表 ----------

def test_courses_create_filter_and_lesson_count(client):
    cid = base.new_id("crs")
    r = client.post(f"{API}/courses", json={"courseId": cid, "title": "软件测试2026",
                                            "major": "软件工程", "grade": "大三"})
    assert r.status_code == 201, r.text
    course = r.json()
    assert_schema(course, resp_schema(f"{API}/courses", "post", "201"))
    assert course["lessonCount"] == 0
    assert_error(client.post(f"{API}/courses", json={"courseId": cid, "title": "重复",
                                                     "major": "软件工程", "grade": "大三"}), 422)
    assert_error(client.post(f"{API}/courses", json={"major": "软件工程", "grade": "大三"}), 422)
    assert_error(client.post(f"{API}/courses", json={"title": "x", "major": " ",
                                                     "grade": "大三"}), 422)
    r = client.post(f"{API}/courses", json={"title": "高等数学", "major": "数学",
                                            "grade": "大一"})
    assert r.status_code == 201
    math_id = r.json()["courseId"]
    r = client.get(f"{API}/courses", params={"major": "软件工程"})
    assert r.status_code == 200
    assert_schema(r.json(), resp_schema(f"{API}/courses", "get", "200"))
    assert all(c["major"] == "软件工程" for c in r.json()["items"])
    r = client.get(f"{API}/courses", params={"grade": "大一"})
    assert any(c["courseId"] == math_id for c in r.json()["items"])
    assert all(c["grade"] == "大一" for c in r.json()["items"])
    # 课时挂到课程后 lessonCount 增加
    _done_lesson(client, seconds=3.0, course_id=cid)
    r = client.get(f"{API}/courses", params={"major": "软件工程"})
    mine = next(c for c in r.json()["items"] if c["courseId"] == cid)
    assert mine["lessonCount"] == 1


def test_lessons_list_title_filters_and_progress(client):
    cid = base.new_id("crs")
    r = client.post(f"{API}/courses", json={"courseId": cid, "title": "高数上",
                                            "major": "数学", "grade": "大一"})
    assert r.status_code == 201, r.text
    lid = _done_lesson(client, seconds=6.0, course_id=cid, title="洛必达专题")
    r = client.get(f"{API}/lessons")
    assert r.status_code == 200
    assert_schema(r.json(), resp_schema(f"{API}/lessons", "get", "200"))
    mine = next(it for it in r.json()["items"] if it["lessonId"] == lid)
    assert mine["title"] == "洛必达专题" and mine["courseId"] == cid
    assert mine["durationMs"] > 0 and mine["sentenceCount"] > 0
    assert mine["planProgress"] is None and mine["doubtUnresolved"] == 0
    # courseId / major+grade 过滤
    r = client.get(f"{API}/lessons", params={"courseId": cid})
    assert [it["lessonId"] for it in r.json()["items"]] == [lid]
    r = client.get(f"{API}/lessons", params={"major": "数学", "grade": "大一"})
    assert any(it["lessonId"] == lid for it in r.json()["items"])
    r = client.get(f"{API}/lessons", params={"major": "软件工程"})
    assert all(it["lessonId"] != lid for it in r.json()["items"])
    # 打锚 + 生成计划后：doubtUnresolved 与 planProgress 反映真实状态
    client.post(f"{API}/lessons/{lid}/marks", json={"marks": [{"atMs": 500}]})
    client.post(f"{API}/lessons/{lid}/plan")
    mine = next(it for it in client.get(f"{API}/lessons").json()["items"]
                if it["lessonId"] == lid)
    assert mine["doubtUnresolved"] == 1
    assert mine["planProgress"] is not None and 0.0 <= mine["planProgress"] <= 1.0
    # 不带 title 建课（旧行为兼容）：title 为 null
    lid2 = _done_lesson(client, seconds=3.0)
    other = next(it for it in client.get(f"{API}/lessons").json()["items"]
                 if it["lessonId"] == lid2)
    assert other["title"] is None


def test_healthz_exposes_ai_provider(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["aiProvider"] == "mock"
