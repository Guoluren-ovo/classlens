# -*- coding: utf-8 -*-
"""测评中心 v1 契约测试（2026-12-22；openapi v0.6.0-draft）。

覆盖：
  · 题库种子：272 题 = 188 已校验（160 客观 + 28 参考答案）+ 84 待校验；facets 与统计一致；
  · 组卷：只抽已校验客观题、响应不下发答案；筛选/错题重做/无题 422；
  · 判分与错题本：答错自动收录+次数累加（去重）、答对已有错题标 mastered；星级/状态/筛选/删除；
  · 手动录入错题：单选/判断/简答校验；题库题加入去重；
  · 资源联动：错题/题目 → 公共资源库推荐并带推荐理由；
  · AI 搜题：已校验客观题 verified 答案一致；参考答案题 reference；待校验题 unverified 不冒充答案；
    题库外 not_found 不编造；questionId 候选确认；OCR mock 诚实返回 available=false。
"""
from __future__ import annotations

import json

from test_contract import assert_error, assert_schema, client, resp_schema  # noqa: F401

API = "/api/v1"
ASSESS = f"{API}/assessment"
SEED = json.loads((__import__("pathlib").Path(__file__).resolve().parents[2]
                   / "server" / "question_bank_seed.json").read_text(encoding="utf-8"))
BY_ID = {q["id"]: q for q in SEED}


def _schema(path: str, method: str, status: str = "200"):
    return resp_schema(path, method, status)


def _letter(q: dict) -> str:
    idx = q["answerIndex"]
    if q["type"] == "judge":
        return q["options"][idx]
    return "ABCD"[idx]


def test_overview_bank_seed_counts_and_facets(client):
    r = client.get(f"{ASSESS}/overview")
    assert r.status_code == 200, r.text
    body = r.json()
    assert_schema(body, _schema(f"{ASSESS}/overview", "get"))
    st = body["stats"]
    assert st["bankTotal"] == 272
    assert st["verifiedTotal"] == 188 and st["objectiveTotal"] == 160
    assert st["referenceTotal"] == 28 and st["pendingTotal"] == 84
    assert st["verifiedTotal"] + st["pendingTotal"] == st["bankTotal"]
    facets = body["facets"]
    assert facets["domains"] == [{"key": "cs", "label": "计算机与软件", "count": 272}]
    cats = {x["name"]: x["count"] for x in facets["categories"]}
    assert cats == {"软件测试": 124, "软件工程": 148}
    sub_total = sum(x["count"] for x in facets["subcategories"])
    assert sub_total == 272 and all(x["count"] > 0 for x in facets["subcategories"])
    type_counts = {x["type"]: x["count"] for x in facets["types"]}
    assert type_counts["single"] == 130 and type_counts["judge"] == 80
    assert type_counts["fill"] == 18 and type_counts["short"] == 30 and type_counts["comprehensive"] == 14
    assert body["wrong"]["total"] == sum(x["count"] for x in body["wrong"]["byStars"])
    assert len(body["wrong"]["byStars"]) == 6 and [x["stars"] for x in body["wrong"]["byStars"]] == list(range(6))


def test_practice_hides_answers_and_validates(client):
    r = client.post(f"{ASSESS}/practice",
                    json={"mode": "bank", "count": 3, "category": "软件测试",
                          "subcategory": "黑盒测试", "seed": 7})
    assert r.status_code == 200, r.text
    quiz = r.json()
    assert_schema(quiz, _schema(f"{ASSESS}/practice", "post"))
    assert quiz["lessonId"] == "assessment" and quiz["kind"] == "assessment"
    assert quiz["mode"] == "bank" and quiz["total"] == 3 and len(quiz["questions"]) == 3
    for q in quiz["questions"]:
        assert q["category"] == "软件测试" and q["subcategory"] == "黑盒测试"
        assert q["verified"] is True and q["type"] in ("single", "judge")
        assert "answerIndex" not in q and "analysis" not in q and "answerText" not in q
    # 错题本为空时（或没有指定 wrongIds 时）应诚实 422
    r = client.post(f"{ASSESS}/practice", json={"mode": "wrong", "wrongIds": ["wq_not_exist"], "count": 2})
    assert_error(r, 422)
    assert r.json()["code"] == "NO_WRONG_QUESTIONS"
    # 不存在的筛选/非法数量
    assert_error(client.post(f"{ASSESS}/practice",
                             json={"mode": "bank", "count": 2, "subcategory": "不存在知识点"}), 422)
    assert_error(client.post(f"{ASSESS}/practice", json={"mode": "bank", "count": 0}), 422)
    assert_error(client.post(f"{ASSESS}/practice", json={"mode": "other"}), 422)


def test_submit_wrong_collects_stars_mastered_and_delete(client):
    before = client.get(f"{ASSESS}/overview").json()["stats"]
    quiz = client.post(f"{ASSESS}/practice",
                       json={"mode": "bank", "count": 3, "category": "软件测试",
                             "subcategory": "黑盒测试", "seed": 11}).json()
    assert len(quiz["questions"]) == 3
    # 用题干反查 seed 正确答案，故意选错
    answers = []
    expected_answers = {}
    for q in quiz["questions"]:
        seed_q = next(x for x in SEED if x["stem"] == q["stem"] and x["verified"])
        expected_answers[q["id"]] = seed_q
        wrong_choice = (seed_q["answerIndex"] + 1) % len(seed_q["options"])
        answers.append({"questionId": q["id"], "choice": wrong_choice})
    sub = client.post(f"{API}/quizzes/{quiz['quizId']}/answers", json={"answers": answers})
    assert sub.status_code == 200, sub.text
    sb = sub.json()
    assert sb["score"] == 0 and sb["total"] == 3
    for p in sb["perQuestion"]:
        assert p["correct"] is False and p["wrongId"]
        seed_q = expected_answers[p["questionId"]]
        assert p["answerIndex"] == seed_q["answerIndex"]
        assert p["bankQuestionId"] == seed_q["id"]
        assert p["analysis"] == seed_q["analysis"]
        assert p["stem"] and len(p["options"]) >= 2
    wrong_ids = [p["wrongId"] for p in sb["perQuestion"]]
    # 错题本自动收集 3 条，去重后不重复
    wl = client.get(f"{ASSESS}/wrong-questions", params={"status": "review", "limit": 200})
    assert wl.status_code == 200, wl.text
    wbody = wl.json()
    assert_schema(wbody, _schema(f"{ASSESS}/wrong-questions", "get"))
    got_ids = {x["id"] for x in wbody["items"]}
    assert set(wrong_ids) <= got_ids
    for item in wbody["items"]:
        if item["id"] in wrong_ids:
            assert item["stars"] == 0 and item["wrongCount"] == 1 and item["origin"] == "quiz"
            assert item["status"] == "review" and item["answerKey"] and item["analysis"]
    after = client.get(f"{ASSESS}/overview").json()["stats"]
    assert after["wrongTotal"] >= before["wrongTotal"] + 3
    assert after["wrongReview"] >= before["wrongReview"] + 3
    assert after["attempts"] >= before["attempts"] + 1 and after["answeredQuestions"] >= before["answeredQuestions"] + 3

    # 星级 / 状态 / 筛选
    wid = wrong_ids[0]
    r = client.patch(f"{ASSESS}/wrong-questions/{wid}", json={"stars": 5})
    assert r.status_code == 200, r.text
    assert_schema(r.json(), _schema(f"{ASSESS}/wrong-questions/{{wrongId}}", "patch"))
    assert r.json()["stars"] == 5
    filtered = client.get(f"{ASSESS}/wrong-questions", params={"stars": 5, "limit": 200}).json()
    assert any(x["id"] == wid for x in filtered["items"])
    assert all(x["stars"] == 5 for x in filtered["items"])
    assert_error(client.patch(f"{ASSESS}/wrong-questions/{wid}", json={"stars": 6}), 422)
    assert_error(client.patch(f"{ASSESS}/wrong-questions/{wid}", json={"status": "bad"}), 422)
    assert_error(client.patch(f"{ASSESS}/wrong-questions/wq_missing", json={"stars": 3}), 404)

    # 详情 + 资源联动：黑盒测试题应能匹配到公共资源并带理由
    d = client.get(f"{ASSESS}/wrong-questions/{wid}")
    assert d.status_code == 200, d.text
    assert_schema(d.json(), _schema(f"{ASSESS}/wrong-questions/{{wrongId}}", "get"))
    assert isinstance(d.json()["relatedResources"], list)
    rl = client.get(f"{ASSESS}/wrong-questions/{wid}/resources", params={"limit": 3})
    assert rl.status_code == 200, rl.text
    rlb = rl.json()
    assert_schema(rlb, _schema(f"{ASSESS}/wrong-questions/{{wrongId}}/resources", "get"))
    assert rlb["wrongId"] == wid and rlb["matchedBy"] == "pool-keyword" and rlb["poolSize"] >= 72
    assert len(rlb["items"]) >= 1 and all(x["reason"] and x["title"] for x in rlb["items"])
    assert_error(client.get(f"{ASSESS}/wrong-questions/wq_missing/resources"), 404)

    # 错题重做：重要度 5 星不变；答对 1 次进入「复习中 learning」而不直接毕业；
    # 连续达标（掌握概率达到阈值）后才转 mastered
    redo = client.post(f"{ASSESS}/practice", json={"mode": "wrong", "wrongIds": [wid], "count": 1})
    assert redo.status_code == 200, redo.text
    assert_schema(redo.json(), _schema(f"{ASSESS}/practice", "post"))
    rq = redo.json()["questions"][0]
    assert rq["wrongId"] == wid and "answerIndex" not in rq
    seed_q = BY_ID[next(p["bankQuestionId"] for p in sb["perQuestion"]
                        if p["wrongId"] == wid)]
    sub2 = client.post(f"{API}/quizzes/{redo.json()['quizId']}/answers",
                       json={"answers": [{"questionId": rq["id"], "choice": seed_q["answerIndex"]}]})
    assert sub2.status_code == 200 and sub2.json()["score"] == 1
    assert_schema(sub2.json(), {"$ref": "#/components/schemas/QuizResult"})
    d2 = client.get(f"{ASSESS}/wrong-questions/{wid}").json()
    assert d2["stars"] == 5, "重要度星级不得被作答自动修改"
    assert d2["status"] == "review" and d2["masteryState"] == "learning"
    assert 0 < d2["masteryProb"] < d2["masteryThreshold"]
    # 继续答对，直到连续答对概率达到阈值
    for _ in range(3):
        d_cur = client.get(f"{ASSESS}/wrong-questions/{wid}").json()
        if d_cur["masteryState"] == "mastered":
            break
        r_redo = client.post(f"{ASSESS}/practice", json={"mode": "wrong", "wrongIds": [wid], "count": 1}).json()
        q_redo = r_redo["questions"][0]
        s_redo = client.post(f"{API}/quizzes/{r_redo['quizId']}/answers",
                             json={"answers": [{"questionId": q_redo["id"], "choice": seed_q["answerIndex"]}]})
        assert s_redo.status_code == 200 and s_redo.json()["score"] == 1
    d_master = client.get(f"{ASSESS}/wrong-questions/{wid}").json()
    assert d_master["status"] == "mastered" and d_master["masteryState"] == "mastered"
    assert d_master["stars"] == 5 and d_master["masteryProb"] >= d_master["masteryThreshold"]
    mastered_list = client.get(f"{ASSESS}/wrong-questions", params={"status": "mastered", "limit": 200}).json()
    assert any(x["id"] == wid for x in mastered_list["items"])

    # 删除（含不存在 404）
    assert client.delete(f"{ASSESS}/wrong-questions/{wid}").status_code == 204
    assert_error(client.get(f"{ASSESS}/wrong-questions/{wid}"), 404)
    assert_error(client.delete(f"{ASSESS}/wrong-questions/{wid}"), 404)


def test_manual_wrong_validation_and_resources(client):
    # 判断题：需答案
    bad = client.post(f"{ASSESS}/wrong-questions",
                      json={"stem": "回归测试只验证新功能吗？", "type": "judge",
                            "category": "软件测试", "subcategory": "测试基础"})
    assert_error(bad, 422)
    bad2 = client.post(f"{ASSESS}/wrong-questions",
                       json={"stem": "", "type": "judge", "answerIndex": 0})
    assert_error(bad2, 422)
    bad3 = client.post(f"{ASSESS}/wrong-questions",
                       json={"stem": "分类非法", "type": "judge", "answerIndex": 0,
                             "category": "软件测试", "subcategory": "不存在的三级"})
    assert_error(bad3, 422)
    r = client.post(f"{ASSESS}/wrong-questions",
                    json={"stem": "回归测试只用于验证修改没有引入新缺陷（ ）", "type": "judge",
                          "answerIndex": 1, "myChoice": 0, "myAnswerText": "正确",
                          "analysis": "回归测试还需确认原有功能未受影响。",
                          "category": "软件测试", "subcategory": "测试基础", "stars": 3,
                          "tags": ["回归测试", "测试基础"]})
    assert r.status_code == 201, r.text
    item = r.json()
    assert_schema(item, _schema(f"{ASSESS}/wrong-questions", "post", "201"))
    assert item["origin"] == "manual" and item["stars"] == 3 and item["verified"] is False
    assert item["answerKey"] == "错误" and item["myAnswerLabel"] == "正确"
    assert item["wrongCount"] == 1
    wid = item["id"]
    # 同题再次录入（题库题 questionId）去重，不新增记录
    seed_single = next(q for q in SEED if q["verified"] and q["type"] == "single"
                       and q["category"] == "软件测试" and q["subcategory"] == "黑盒测试")
    before_total = client.get(f"{ASSESS}/wrong-questions", params={"limit": 1}).json()["total"]
    r1 = client.post(f"{ASSESS}/wrong-questions", json={"questionId": seed_single["id"],
                                                        "myChoice": (seed_single["answerIndex"] + 1) % 4})
    assert r1.status_code == 201, r1.text
    assert_schema(r1.json(), _schema(f"{ASSESS}/wrong-questions", "post", "201"))
    r2 = client.post(f"{ASSESS}/wrong-questions", json={"questionId": seed_single["id"],
                                                        "myChoice": (seed_single["answerIndex"] + 2) % 4})
    assert r2.status_code == 201 and r2.json()["id"] == r1.json()["id"]
    assert r2.json()["wrongCount"] == 2
    assert r2.json()["stars"] == 0
    after_total = client.get(f"{ASSESS}/wrong-questions", params={"limit": 1}).json()["total"]
    assert after_total == before_total + 1
    # 题库题目 → 资源联动端点
    pr = client.get(f"{ASSESS}/questions/{seed_single['id']}/resources", params={"limit": 3})
    assert pr.status_code == 200, pr.text
    assert_schema(pr.json(), _schema(f"{ASSESS}/questions/{{questionId}}/resources", "get"))
    assert pr.json()["questionId"] == seed_single["id"] and pr.json()["items"]
    assert_error(client.get(f"{ASSESS}/questions/qb_missing/resources"), 404)
    # 手动录入简答（无选项，参考答案必填）
    rs = client.post(f"{ASSESS}/wrong-questions",
                     json={"stem": "简述等价类划分的步骤。", "type": "short",
                           "answerText": "划分输入域、识别有效/无效等价类、设计用例覆盖等价类。",
                           "category": "软件测试", "subcategory": "黑盒测试"})
    assert rs.status_code == 201 and rs.json()["answerLabel"]
    # 清理
    for x in (wid, r1.json()["id"], rs.json()["id"]):
        assert client.delete(f"{ASSESS}/wrong-questions/{x}").status_code == 204


def test_search_verified_reference_pending_and_not_found(client):
    # 1) 已校验客观题 → verified，标准答案与 seed 一致，AI 只做讲解
    q = next(x for x in SEED if x["verified"] and x["type"] == "single")
    r = client.post(f"{ASSESS}/search", json={"query": q["stem"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert_schema(body, _schema(f"{ASSESS}/search", "post"))
    assert_schema(body["question"], {"$ref": "#/components/schemas/AssessmentQuestion"})
    assert body["status"] == "verified" and body["matched"] is True
    assert body["question"]["id"] == q["id"] and body["question"]["answerIndex"] == q["answerIndex"]
    assert body["standardAnswer"].startswith(_letter(q) + "．")
    assert body["referenceAnswer"] is None and body["analysis"] == q["analysis"]
    assert body["message"] and body["explanation"] and body["explanationProvider"] == "mock"
    assert isinstance(body["keyPoints"], list) and body["relatedKeywords"]

    # 2) 已校验参考答案题（简答/综合）→ reference，不冒充客观题标准答案
    qref = next(x for x in SEED if x["verified"] and x["type"] == "short")
    r = client.post(f"{ASSESS}/search", json={"query": qref["stem"]})
    body = r.json()
    assert_schema(body, _schema(f"{ASSESS}/search", "post"))
    assert body["status"] == "reference" and body["matched"] is True
    assert body["standardAnswer"] is None and body["referenceAnswer"] == qref["answerText"]
    assert body["question"]["id"] == qref["id"]
    assert "参考" in body["explanationLabel"]

    # 3) 待校验题（原文档无答案）→ unverified，无标准答案、无参考答案，只给 AI 参考解析
    qp = next(x for x in SEED if (not x["verified"]) and x["type"] == "single")
    r = client.post(f"{ASSESS}/search", json={"query": qp["stem"]})
    body = r.json()
    assert_schema(body, _schema(f"{ASSESS}/search", "post"))
    assert body["status"] == "unverified" and body["matched"] is True
    assert body["standardAnswer"] is None and body["referenceAnswer"] is None
    assert body["question"]["id"] == qp["id"] and body["question"]["verified"] is False
    assert "待校验" in body["message"] and "参考" in body["explanationLabel"]
    assert body["explanation"]

    # 4) 题库外无关问题 → not_found，不输出题目/答案，不编造
    r = client.post(f"{ASSESS}/search", json={"query": "请分析唐诗静夜思的艺术手法与思乡情感。"})
    body = r.json()
    assert_schema(body, _schema(f"{ASSESS}/search", "post"))
    assert body["status"] == "not_found" and body["matched"] is False
    assert body["question"] is None and body["standardAnswer"] is None
    assert body["referenceAnswer"] is None and body["candidates"] == [] and body["explanation"] == ""

    # 4b) 含学科词但整体无关的题库外问题（低置信 <0.55）→ 也走 not_found，不展示容易误导的低分候选
    r = client.post(f"{ASSESS}/search", json={"query": "请论述量子纠缠对软件测试的影响。"})
    body = r.json()
    assert_schema(body, _schema(f"{ASSESS}/search", "post"))
    assert body["status"] == "not_found" and body["matched"] is False
    assert body["candidates"] == [] and body["standardAnswer"] is None and body["explanation"] == ""

    # 5) 多候选确认流程：questionId 直接定位 → 返回该题
    r = client.post(f"{ASSESS}/search", json={"questionId": q["id"]})
    body = r.json()
    assert body["status"] == "verified" and body["question"]["id"] == q["id"]
    assert body["confidence"] == 1.0
    assert_error(client.post(f"{ASSESS}/search", json={"questionId": "qb_missing"}), 404)
    assert_error(client.post(f"{ASSESS}/search", json={"query": "   "}), 422)
    assert_error(client.post(f"{ASSESS}/search", json={"query": "长" * 3001}), 422)


def test_search_dedup_same_stem_single_vs_judge(client):
    """同主题单选与判断同时存在：完全相等的题干必须优先命中对应题型，不能被另一题抢答。"""
    q_single = BY_ID["qb_sweng_single_008"]
    q_judge = BY_ID["qb_sweng_judge_004"]
    r = client.post(f"{ASSESS}/search", json={"query": q_single["stem"]})
    b = r.json()
    assert b["status"] == "verified" and b["question"]["id"] == q_single["id"]
    assert b["standardAnswer"].startswith("B．"), b["standardAnswer"]
    r2 = client.post(f"{ASSESS}/search", json={"query": q_judge["stem"]})
    b2 = r2.json()
    assert b2["status"] == "verified" and b2["question"]["id"] == q_judge["id"]
    assert b2["standardAnswer"] == _letter(q_judge)


def test_ocr_endpoint_mock_is_honest(client, monkeypatch):
    from server import config
    monkeypatch.setattr(config, "OCR_PROVIDER", "mock")
    png = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489")
    r = client.post(f"{ASSESS}/ocr", files={"file": ("question.png", png, "image/png")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert_schema(body, _schema(f"{ASSESS}/ocr", "post"))
    assert body["available"] is False and body["provider"] == "mock"
    assert body["text"] == "" and "不会伪造" in body["message"]
    assert_error(client.post(f"{ASSESS}/ocr", files={"file": ("q.txt", b"abc", "text/plain")}), 422)
    assert_error(client.post(f"{ASSESS}/ocr", files={"file": ("q.png", b"", "image/png")}), 422)
    assert_error(client.post(f"{ASSESS}/ocr"), 422)