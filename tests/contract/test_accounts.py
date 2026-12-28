# -*- coding: utf-8 -*-
"""多用户 v0.7.0-draft 契约测试：账号/隔离 + 个性化推荐 + 班级组织。"""
from __future__ import annotations

import uuid

from test_contract import assert_schema, client, resp_schema  # noqa: F401

API = "/api/v1"


def _schema(path: str, method: str, status: str = "200"):
    return resp_schema(path, method, status)


def _name(prefix: str) -> str:
    return f"{prefix}{uuid.uuid4().hex[:7]}"


def _register(client, *, role="student", grade="大三", major="软件工程", subject=None,
              teach_grade=None, focus=None, goal=None, display_name="测试同学"):
    uname = _name("u")
    payload = {"username": uname, "password": "pass123456", "displayName": display_name, "role": role}
    if role == "student":
        payload.update({"grade": grade, "major": major})
        if goal:
            payload["learningGoal"] = goal
    else:
        payload.update({"subject": subject or "软件测试", "teachGrade": teach_grade or "大三"})
        if focus:
            payload["teachingFocus"] = focus
    r = client.post(f"{API}/auth/register", json=payload)
    assert r.status_code == 201, r.text
    body = r.json()
    assert_schema(body, _schema(f"{API}/auth/register", "post", "201"))
    return body, {"Authorization": "Bearer " + body["token"]}


# ---------------- 账号体系 ----------------

def test_auth_register_login_me_profile_password_logout(client):
    body, h = _register(client, role="student", grade="大三", major="软件工程",
                        goal="软件测试 自动化测试", display_name="小明")
    assert body["user"]["role"] == "student" and body["profile"]["grade"] == "大三"
    assert body["profile"]["onboardingDone"] is True
    assert body["token"] and len(body["token"]) > 20

    # 重复用户名（大小写不敏感）→ 409；非法用户名/弱密码 → 422
    uname = body["user"]["username"]
    r = client.post(f"{API}/auth/register", json={"username": uname.upper(), "password": "pass123456"})
    assert r.status_code == 409 and r.json()["code"] == "USERNAME_TAKEN"
    r = client.post(f"{API}/auth/register", json={"username": "ab", "password": "pass123456"})
    assert r.status_code == 422
    r = client.post(f"{API}/auth/register", json={"username": _name("u"), "password": "123"})
    assert r.status_code == 422 and r.json()["code"] == "AUTH_BAD_PASSWORD"

    # 登录成功/失败
    r = client.post(f"{API}/auth/login", json={"username": uname, "password": "pass123456"})
    assert r.status_code == 200, r.text
    assert_schema(r.json(), _schema(f"{API}/auth/login", "post"))
    r = client.post(f"{API}/auth/login", json={"username": uname, "password": "wrong-pass"})
    assert r.status_code == 401 and r.json()["code"] == "INVALID_CREDENTIALS"

    # me：无 token 401，带 token 200
    assert client.get(f"{API}/auth/me").status_code == 401
    r = client.get(f"{API}/auth/me", headers=h)
    assert r.status_code == 200, r.text
    assert_schema(r.json(), _schema(f"{API}/auth/me", "get"))

    # 更新身份档案（学生 → 教师；字段校验）
    r = client.put(f"{API}/auth/profile", headers=h, json={
        "role": "teacher", "subject": "高等数学", "teachGrade": "大二", "teachingFocus": "极限 洛必达法则"})
    assert r.status_code == 200, r.text
    prof = r.json()["profile"]
    assert prof["role"] == "teacher" and prof["subject"] == "高等数学" and prof["teachGrade"] == "大二"
    assert prof["onboardingDone"] is True
    r = client.put(f"{API}/auth/profile", headers=h, json={"grade": "不存在的年级"})
    assert r.status_code == 422 and r.json()["code"] == "AUTH_BAD_GRADE"
    r = client.put(f"{API}/auth/profile", json={"displayName": "x"})
    assert r.status_code == 401

    # 修改密码：旧密码错 401；成功后旧 token 失效、新 token 可用
    r = client.post(f"{API}/auth/password", headers=h, json={"oldPassword": "bad", "newPassword": "newpass123"})
    assert r.status_code == 401
    r = client.post(f"{API}/auth/password", headers=h, json={"oldPassword": "pass123456", "newPassword": "newpass123"})
    assert r.status_code == 200, r.text
    new_h = {"Authorization": "Bearer " + r.json()["token"]}
    assert client.get(f"{API}/auth/me", headers=h).status_code == 401
    assert client.get(f"{API}/auth/me", headers=new_h).status_code == 200

    # 退出后 token 失效
    r = client.post(f"{API}/auth/logout", headers=new_h)
    assert r.status_code == 204
    assert client.get(f"{API}/auth/me", headers=new_h).status_code == 401

    # 身份选项
    r = client.get(f"{API}/auth/options")
    assert r.status_code == 200
    assert_schema(r.json(), _schema(f"{API}/auth/options", "get"))
    assert "大三" in r.json()["grades"] and "软件测试" in r.json()["subjects"]


def test_user_data_isolation_wrong_questions_and_quizzes(client):
    _, h1 = _register(client, role="student", grade="大三", major="软件工程")
    _, h2 = _register(client, role="student", grade="大四", major="数学")
    before1 = client.get(f"{API}/assessment/overview", headers=h1).json()["wrong"]["total"]
    before2 = client.get(f"{API}/assessment/overview", headers=h2).json()["wrong"]["total"]

    # 两人录入同一题库题：各自错题本独立、id 不同
    bank_id = "cs-test-001"
    r1 = client.post(f"{API}/assessment/wrong-questions", headers=h1, json={"questionId": bank_id, "stars": 4})
    if r1.status_code == 404:
        # 若题库种子 id 变化：退化为同题干手动录入（仍验证去重键按用户隔离）
        body = {"stem": "等价类划分测试题（隔离测试）", "type": "single",
                "options": ["A1", "B1", "C1", "D1"], "answerIndex": 0,
                "category": "软件测试", "subcategory": "黑盒测试", "stars": 4}
        r1 = client.post(f"{API}/assessment/wrong-questions", headers=h1, json=body)
        r2 = client.post(f"{API}/assessment/wrong-questions", headers=h2, json=dict(body, stars=5))
    else:
        r2 = client.post(f"{API}/assessment/wrong-questions", headers=h2, json={"questionId": bank_id, "stars": 5})
    assert r1.status_code == 201 and r2.status_code == 201, (r1.text, r2.text)
    w1, w2 = r1.json(), r2.json()
    assert w1["id"] != w2["id"] and w1["stars"] == 4 and w2["stars"] == 5

    # 列表/详情/修改/关联资源均隔离
    l1 = client.get(f"{API}/assessment/wrong-questions", headers=h1).json()
    l2 = client.get(f"{API}/assessment/wrong-questions", headers=h2).json()
    ids1 = {x["id"] for x in l1["items"]}
    ids2 = {x["id"] for x in l2["items"]}
    assert w1["id"] in ids1 and w1["id"] not in ids2
    assert w2["id"] in ids2 and w2["id"] not in ids1
    assert client.get(f"{API}/assessment/wrong-questions/{w1['id']}", headers=h2).status_code == 404
    assert client.patch(f"{API}/assessment/wrong-questions/{w1['id']}", headers=h2, json={"stars": 1}).status_code == 404
    assert client.delete(f"{API}/assessment/wrong-questions/{w1['id']}", headers=h2).status_code == 404
    assert client.get(f"{API}/assessment/wrong-questions/{w1['id']}/resources", headers=h1).status_code == 200
    o1 = client.get(f"{API}/assessment/overview", headers=h1).json()
    o2 = client.get(f"{API}/assessment/overview", headers=h2).json()
    assert o1["wrong"]["total"] == before1 + 1
    assert o2["wrong"]["total"] == before2 + 1

    # 练习组卷与判分历史隔离：h1 组卷并提交错卷 → h1 history +1，h2 不变；h2 不能提交 h1 的 quiz
    p = client.post(f"{API}/assessment/practice", headers=h1,
                    json={"mode": "bank", "count": 2, "category": "软件测试", "subcategory": "黑盒测试", "seed": 3})
    assert p.status_code == 200, p.text
    quiz = p.json()
    qid = quiz["quizId"]
    wrong_choices = [{"questionId": q["id"], "choice": ((q.get("answerIndex", 0) + 1) % 4) if q.get("options") else 0}
                     for q in quiz["questions"]]
    r_forbidden = client.post(f"{API}/quizzes/{qid}/answers", headers=h2, json={"answers": wrong_choices})
    assert r_forbidden.status_code == 403 and r_forbidden.json()["code"] == "QUIZ_FORBIDDEN"
    ans = client.post(f"{API}/quizzes/{qid}/answers", headers=h1, json={"answers": wrong_choices})
    assert ans.status_code == 200, ans.text
    sub = ans.json()
    assert sub["total"] == 2 and all("wrongId" in x for x in sub["perQuestion"] if not x["correct"])
    h1_hist = client.get(f"{API}/assessment/overview", headers=h1).json()
    h2_hist = client.get(f"{API}/assessment/overview", headers=h2).json()
    assert any(x["quizId"] == qid for x in h1_hist["history"])
    assert not any(x["quizId"] == qid for x in h2_hist["history"])
    assert h1_hist["stats"]["wrongReview"] == o1["wrong"]["review"] + sum(1 for x in sub["perQuestion"] if not x["correct"])


def test_user_data_isolation_resources_and_legacy_demo(client):
    _, h1 = _register(client)
    _, h2 = _register(client)
    before1 = client.get(f"{API}/resources?scope=mine&limit=100", headers=h1).json()["stats"]["mine"]
    before2 = client.get(f"{API}/resources?scope=mine&limit=100", headers=h2).json()["stats"]["mine"]

    r = client.post(f"{API}/resources", headers=h1,
                    json={"url": "https://example.com/only-h1-note", "title": "h1 的私有资料", "kind": "article"})
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    assert client.get(f"{API}/resources?scope=mine&limit=100", headers=h1).json()["stats"]["mine"] == before1 + 1
    assert client.get(f"{API}/resources?scope=mine&limit=100", headers=h2).json()["stats"]["mine"] == before2
    assert all(x["id"] != rid for x in client.get(f"{API}/resources?scope=mine&limit=100", headers=h2).json()["items"])
    assert client.get(f"{API}/resources/{rid}", headers=h2).status_code == 404
    assert client.get(f"{API}/resources/{rid}", headers=h1).status_code == 200
    assert client.patch(f"{API}/resources/{rid}", headers=h2, json={"title": "篡改"}).status_code == 403
    assert client.post(f"{API}/resources/{rid}/publish", headers=h2).status_code == 403
    assert client.delete(f"{API}/resources/{rid}", headers=h2).status_code == 403
    # 发布后公共可见，撤回后再次不可见
    assert client.post(f"{API}/resources/{rid}/publish", headers=h1).status_code == 200
    assert client.get(f"{API}/resources/{rid}", headers=h2).status_code == 200
    assert client.post(f"{API}/resources/{rid}/withdraw", headers=h1).status_code == 200
    assert client.get(f"{API}/resources/{rid}", headers=h2).status_code == 404
    assert client.delete(f"{API}/resources/{rid}", headers=h1).status_code == 204

    # 未登录旧接口继续演示账号口径（不破坏既有兼容）
    r = client.get(f"{API}/profile")
    assert r.status_code == 200 and "displayName" in r.json()
    r = client.get(f"{API}/resources?limit=5&scope=mine")
    assert r.status_code == 200 and r.json()["scope"] == "mine"


# ---------------- 资源元数据 + 个性化推荐 ----------------

def test_resource_seed_metadata_expanded(client):
    r = client.get(f"{API}/resources?scope=public&limit=100")
    assert r.status_code == 200
    all_items = r.json()
    assert all_items["poolSize"] >= 142 and all_items["stats"]["public"] >= 142
    # 142 条需分页获取（limit 最大 100）
    items = list(all_items["items"])
    r2 = client.get(f"{API}/resources?scope=public&limit=100&audienceRole=teacher")
    teachers = r2.json()["items"]
    assert r2.json()["total"] >= 40
    assert all(x["audienceRole"] == "teacher" for x in teachers)
    stages = {x["teachStage"] for x in teachers}
    assert {"备课", "课堂讲授", "作业与测评", "复习"} <= stages
    for subj in ("软件测试", "软件工程", "高等数学", "大学英语", "通识"):
        rr = client.get(f"{API}/resources?scope=public&limit=20&audienceRole=teacher&subject={subj}")
        assert rr.json()["total"] >= 8, (subj, rr.json()["total"])
    for grade in ("大一", "大二", "大三", "大四", "研究生"):
        rg = client.get(f"{API}/resources?scope=public&limit=100&grade={grade}")
        assert rg.json()["total"] >= 13, (grade, rg.json()["total"])
    # 新字段存在于资源条目
    one = client.get(f"{API}/resources/res_wiki_swtest").json()
    assert one["audienceRole"] in ("all", "student", "teacher")
    assert one["subject"] and one["course"] is not None and "teachStage" in one


def test_recommendations_student_and_teacher_rule(client):
    _, hs = _register(client, role="student", grade="大三", major="软件工程",
                      goal="软件测试 自动化测试", display_name="大三同学")
    r = client.get(f"{API}/recommendations/resources?limit=8", headers=hs)
    assert r.status_code == 200, r.text
    body = r.json()
    assert_schema(body, _schema(f"{API}/recommendations/resources", "get"))
    assert body["provider"] == "rule" and body["role"] == "student" and body["profileSummary"]["grade"] == "大三"
    assert 1 <= len(body["items"]) <= 8
    assert all(it["audienceRole"] != "teacher" for it in body["items"])
    assert any("年级：大三" in it["matchTags"] or "专业：软件工程" in it["matchTags"] for it in body["items"])
    assert any(s["title"].startswith("为你推荐 · 大三·软件工程") for s in body["sections"])
    assert any(s["key"] == "weak" and s["title"] == "薄弱点强化" for s in body["sections"])
    for it in body["items"]:
        assert it["provider"] == "rule" and it["reason"] and it["id"]

    # 学习行为（错题薄弱点）影响推荐并带理由
    w = client.post(f"{API}/assessment/wrong-questions", headers=hs, json={
        "stem": "白盒测试中判定覆盖要求每个判定至少取值？", "type": "single",
        "options": ["真、假各一次", "只取真", "只取假", "不关心"], "answerIndex": 0,
        "category": "软件测试", "subcategory": "白盒测试", "stars": 5})
    assert w.status_code == 201
    r = client.get(f"{API}/recommendations/resources?limit=12", headers=hs).json()
    weak_items = [it for it in r["items"] if any(t.startswith("薄弱点强化") for t in it["matchTags"])]
    assert weak_items, r["items"][0]["matchTags"]
    assert any("白盒测试" in t for it in weak_items for t in it["matchTags"])
    assert r["behavior"]["wrongTopics"] and "白盒测试" in r["behavior"]["wrongTopics"]
    weak_sec = next(s for s in r["sections"] if s["key"] == "weak")
    assert weak_sec["items"]

    # explain 端点
    rid = body["items"][0]["id"]
    ex = client.get(f"{API}/recommendations/explain?resourceId={rid}", headers=hs)
    assert ex.status_code == 200, ex.text
    assert_schema(ex.json(), _schema(f"{API}/recommendations/explain", "get"))
    assert ex.json()["resourceId"] == rid and ex.json()["reason"]
    assert client.get(f"{API}/recommendations/explain?resourceId=not-exist-id", headers=hs).status_code == 404

    # 研究生·数学学生：推荐应体现 大四/研究生 与 高等数学
    _, hm = _register(client, role="student", grade="研究生", major="数学")
    rm = client.get(f"{API}/recommendations/resources?limit=12", headers=hm).json()
    assert rm["role"] == "student" and rm["profileSummary"]["grade"] == "研究生"
    assert any(it["subject"] == "高等数学" and ("研究生" in it["matchTags"] or "专业：数学" in " ".join(it["matchTags"]))
               for it in rm["items"]), [it["matchTags"] for it in rm["items"][:4]]

    # 教师：按学科 + 教学环节 + 教学重点推荐，优先教师备课资源
    _, ht = _register(client, role="teacher", subject="软件测试", teach_grade="大三", focus="黑盒测试 自动化测试")
    rt = client.get(f"{API}/recommendations/resources?limit=8", headers=ht).json()
    assert rt["role"] == "teacher" and rt["provider"] == "rule"
    assert any(it["subject"] == "软件测试" for it in rt["items"])
    assert any(it["teachStage"] == "备课" for it in rt["items"])
    assert any("教师资源" in it["matchTags"] for it in rt["items"])
    assert any("备课资源 · 软件测试" in s["title"] for s in rt["sections"])
    assert any("学科：软件测试" in it["matchTags"] for it in rt["items"])
    assert all(it["audienceRole"] != "student" for it in rt["items"][:4])

    # 另一学科教师：按学科换推荐
    _, ht2 = _register(client, role="teacher", subject="高等数学", teach_grade="大一")
    rt2 = client.get(f"{API}/recommendations/resources?limit=8", headers=ht2).json()
    assert any(it["subject"] == "高等数学" for it in rt2["items"])


def test_recommendations_ai_path_validates_ids_and_falls_back(client, monkeypatch):
    from server import recommend_lib

    _, h = _register(client, role="student", grade="大三", major="软件工程")
    calls = {"n": 0}

    class FakeProv:
        name = "dashscope"

        def recommend_resources(self, payload):
            calls["n"] += 1
            ids = [c["id"] for c in payload["candidates"]]
            assert ids and payload["profile"]["grade"] == "大三"
            # 混入 1 个候选 id、1 个编造 id、1 个重复 id
            return [{"id": ids[0], "reason": "AI 理由：匹配大三软件工程与测试基础知识点"},
                    {"id": "fake_not_in_pool", "reason": "编造"},
                    {"id": ids[0], "reason": "重复"}]

    monkeypatch.setattr(recommend_lib.ai_mod, "get_ai", lambda *a, **k: FakeProv())
    r = client.get(f"{API}/recommendations/resources?limit=5&scene=home", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["provider"] == "dashscope" and body["providerLabel"].startswith("AI 个性化推荐")
    assert len(body["items"]) == 1 and body["items"][0]["id"] != "fake_not_in_pool"
    assert "AI 理由" in body["items"][0]["reason"] and body["items"][0]["provider"] == "dashscope"
    assert calls["n"] == 1

    # 第二次命中缓存（不再调用模型）
    r2 = client.get(f"{API}/recommendations/resources?limit=5&scene=home", headers=h)
    assert r2.status_code == 200 and r2.json().get("cached") is True and calls["n"] == 1

    # 模型返回全非法 id → 回退规则并诚实标注，不缓存为 AI 结果
    class BadProv:
        name = "dashscope"

        def recommend_resources(self, payload):
            return [{"id": "bogus", "reason": "x"}]

    _, h2 = _register(client, role="student", grade="大四", major="数学")
    monkeypatch.setattr(recommend_lib.ai_mod, "get_ai", lambda *a, **k: BadProv())
    r = client.get(f"{API}/recommendations/resources?limit=4", headers=h2)
    assert r.status_code == 200
    fb = r.json()
    assert fb["provider"] == "rule" and "回退规则推荐" in fb.get("note", "")
    assert len(fb["items"]) >= 1 and all(it["provider"] == "rule" for it in fb["items"])


# ---------------- 班级组织 ----------------

def test_class_organization_permissions_and_flow(client):
    teacher, ht = _register(client, role="teacher", subject="软件测试", teach_grade="大三", display_name="王老师")
    teacher2, ht2 = _register(client, role="teacher", subject="软件工程", teach_grade="大三", display_name="李老师")
    s1, hs1 = _register(client, role="student", grade="大三", major="软件工程", display_name="小明")
    s2, hs2 = _register(client, role="student", grade="大四", major="数学", display_name="小红")
    outsider, ho = _register(client, role="student", grade="大二", major="大学英语", display_name="路人")

    # 未登录 401；学生不能创建班级
    assert client.get(f"{API}/classes").status_code == 401
    r = client.post(f"{API}/classes", headers=hs1, json={"name": "学生班"})
    assert r.status_code == 403 and r.json()["code"] == "CLASS_TEACHER_ONLY"

    # 教师建班
    r = client.post(f"{API}/classes", headers=ht, json={
        "name": "软件测试 2024 级", "term": "2026 秋", "description": "周三晚答疑"})
    assert r.status_code == 201, r.text
    cls = r.json()
    assert_schema(cls, _schema(f"{API}/classes", "post", "201"))
    cid, code = cls["classId"], cls["inviteCode"]
    assert cls["myRole"] == "owner" and cls["canManage"] is True and cls["memberCount"] == 1

    # 邀请码加入：大小写不敏感；无效 404；重复 409
    assert client.post(f"{API}/classes/join", headers=hs1, json={"inviteCode": "ZZZZZZ"}).status_code == 404
    r = client.post(f"{API}/classes/join", headers=hs1, json={"inviteCode": code.lower()})
    assert r.status_code == 200, r.text
    joined = r.json()
    assert joined["myRole"] == "student" and joined["canManage"] is False and joined["memberCount"] == 2
    r = client.post(f"{API}/classes/join", headers=hs1, json={"inviteCode": code})
    assert r.status_code == 409 and r.json()["code"] == "CLASS_ALREADY_JOINED"
    assert client.post(f"{API}/classes/join", headers=hs2, json={"inviteCode": code}).status_code == 200
    assert client.post(f"{API}/classes/join", headers=ht2, json={"inviteCode": code}).status_code == 200

    # 非成员（outsider）访问 403
    assert client.get(f"{API}/classes/{cid}", headers=ho).status_code == 403
    assert client.get(f"{API}/classes/{cid}/members", headers=ho).status_code == 403
    assert client.get(f"{API}/classes/{cid}/announcements", headers=ho).status_code == 403
    assert client.get(f"{API}/classes/{cid}/overview", headers=ho).status_code == 403

    # 列表：各人只看到自己的班级
    lst = client.get(f"{API}/classes", headers=hs1).json()
    assert_schema(lst, _schema(f"{API}/classes", "get"))
    assert len(lst["items"]) == 1 and lst["items"][0]["classId"] == cid
    assert client.get(f"{API}/classes", headers=ho).json()["total"] == 0

    # 成员列表（owner/teacher/student 角色）
    r = client.get(f"{API}/classes/{cid}/members", headers=hs1)
    assert r.status_code == 200
    assert_schema(r.json(), _schema(f"{API}/classes/{{classId}}/members", "get"))
    roles = {m["userId"]: m["memberRole"] for m in r.json()["items"]}
    assert roles[teacher["user"]["userId"]] == "owner"
    assert roles[s1["user"]["userId"]] == "student"
    assert roles[teacher2["user"]["userId"]] == "teacher"

    # 公告：学生 403；owner 与教师成员可发；列表按最新在前；删除权限
    r = client.post(f"{API}/classes/{cid}/announcements", headers=hs1, json={"content": "学生不能发"})
    assert r.status_code == 403 and r.json()["code"] == "CLASS_FORBIDDEN"
    r = client.post(f"{API}/classes/{cid}/announcements", headers=ht, json={"content": "周五前完成黑盒测试作业"})
    assert r.status_code == 201, r.text
    ann1 = r.json()
    assert_schema(ann1, _schema(f"{API}/classes/{{classId}}/announcements", "post", "201"))
    r = client.post(f"{API}/classes/{cid}/announcements", headers=ht2, json={"content": "补充：多看等价类例题"})
    assert r.status_code == 201
    ann2 = r.json()
    r = client.get(f"{API}/classes/{cid}/announcements", headers=hs1)
    assert r.status_code == 200 and [a["id"] for a in r.json()["items"][:2]] == [ann2["id"], ann1["id"]]
    assert client.delete(f"{API}/classes/{cid}/announcements/{ann1['id']}", headers=hs1).status_code == 403
    assert client.delete(f"{API}/classes/{cid}/announcements/{ann1['id']}", headers=ht).status_code == 204

    # 班级资源：关联公共资源 + 链接；学生 403；列表可见
    r = client.post(f"{API}/classes/{cid}/resources", headers=hs1, json={"title": "x", "url": "https://example.com"})
    assert r.status_code == 403
    r = client.post(f"{API}/classes/{cid}/resources", headers=ht, json={"resourceId": "res_wiki_swtest", "note": "本周预习"})
    assert r.status_code == 201, r.text
    cr = r.json()
    assert cr["resourceId"] == "res_wiki_swtest" and cr["title"] and cr["url"]
    r = client.post(f"{API}/classes/{cid}/resources", headers=ht, json={"title": "额外阅读", "url": "https://example.com/read", "kind": "article"})
    assert r.status_code == 201
    assert client.post(f"{API}/classes/{cid}/resources", headers=ht, json={"title": "bad", "url": "javascript:alert(1)"}).status_code == 422
    r = client.get(f"{API}/classes/{cid}/resources", headers=hs1)
    assert r.status_code == 200 and r.json()["total"] == 2
    assert client.delete(f"{API}/classes/{cid}/resources/{cr['id']}", headers=hs2).status_code == 403

    # 任务：学生不能布置；教师布置；学生完成；教师看提交；学生看 403
    r = client.post(f"{API}/classes/{cid}/tasks", headers=hs1, json={"title": "学生不能布置"})
    assert r.status_code == 403
    r = client.post(f"{API}/classes/{cid}/tasks", headers=ht, json={
        "title": "完成等价类用例设计", "description": "至少 3 组", "resourceId": "res_wiki_swtest", "dueAt": "2026-12-30"})
    assert r.status_code == 201, r.text
    task = r.json()
    assert_schema(task, _schema(f"{API}/classes/{{classId}}/tasks", "post", "201"))
    tid = task["id"]
    assert task["myStatus"] == "todo" and task["completion"]["total"] == 4
    r = client.get(f"{API}/classes/{cid}/tasks/{tid}/submissions", headers=hs1)
    assert r.status_code == 403
    r = client.post(f"{API}/classes/{cid}/tasks/{tid}/complete", headers=hs1, json={})
    assert r.status_code == 200, r.text
    done_task = r.json()
    assert done_task["myStatus"] == "done" and done_task["completedAt"]
    # 学生重复标记完成幂等；取消完成
    assert client.post(f"{API}/classes/{cid}/tasks/{tid}/complete", headers=hs1, json={}).json()["myStatus"] == "done"
    assert client.post(f"{API}/classes/{cid}/tasks/{tid}/complete", headers=hs1, json={"done": False}).json()["myStatus"] == "todo"
    assert client.post(f"{API}/classes/{cid}/tasks/{tid}/complete", headers=hs1, json={"done": True}).status_code == 200
    # 非成员不能完成任务
    assert client.post(f"{API}/classes/{cid}/tasks/{tid}/complete", headers=ho, json={}).status_code == 403

    r = client.get(f"{API}/classes/{cid}/tasks/{tid}/submissions", headers=ht)
    assert r.status_code == 200, r.text
    subs = r.json()
    assert_schema(subs, _schema(f"{API}/classes/{{classId}}/tasks/{{taskId}}/submissions", "get"))
    assert subs["done"] == 1 and subs["total"] == 4 and 25.0 == subs["rate"]
    by_user = {x["userId"]: x["status"] for x in subs["items"]}
    assert by_user[s1["user"]["userId"]] == "done" and by_user[s2["user"]["userId"]] == "todo"

    # 概览：学生看不到完成率明细；教师可管理并看到进度
    ovs = client.get(f"{API}/classes/{cid}/overview", headers=hs1).json()
    assert ovs["myRole"] == "student" and ovs["canManage"] is False
    assert ovs["taskStats"]["memberCompletion"] == [] and ovs["taskStats"]["myDone"] == 1
    assert len(ovs["pendingTasks"]) == 0
    assert len(ovs["recentAnnouncements"]) == 1 and len(ovs["recentResources"]) == 2
    ovt = client.get(f"{API}/classes/{cid}/overview", headers=ht).json()
    assert_schema(ovt, _schema(f"{API}/classes/{{classId}}/overview", "get"))
    assert ovt["canManage"] is True and len(ovt["taskStats"]["memberCompletion"]) == 4
    assert ovt["taskStats"]["assignmentsDone"] == 1 and ovt["taskStats"]["completionRate"] == 25.0

    # 修改班级：学生 403；管理者可改
    assert client.patch(f"{API}/classes/{cid}", headers=hs1, json={"name": "改名"}).status_code == 403
    r = client.patch(f"{API}/classes/{cid}", headers=ht, json={"description": "更新后的简介"})
    assert r.status_code == 200 and r.json()["description"] == "更新后的简介"

    # 移除成员：学生 403；不能移除 owner；owner 可移除成员；被移除后 403
    t_uid, s2_uid = teacher["user"]["userId"], s2["user"]["userId"]
    assert client.delete(f"{API}/classes/{cid}/members/{s2_uid}", headers=hs1).status_code == 403
    assert client.delete(f"{API}/classes/{cid}/members/{t_uid}", headers=ht).status_code == 422
    assert client.delete(f"{API}/classes/{cid}/members/{s2_uid}", headers=ht).status_code == 204
    assert client.get(f"{API}/classes/{cid}", headers=hs2).status_code == 403
    assert client.delete(f"{API}/classes/{cid}/members/{s2_uid}", headers=ht).status_code == 404

    # 退出班级：owner 不能退出；成员可退出
    assert client.post(f"{API}/classes/{cid}/leave", headers=ht).status_code == 422
    assert client.post(f"{API}/classes/{cid}/leave", headers=hs1).status_code == 204
    assert client.get(f"{API}/classes/{cid}", headers=hs1).status_code == 403

    # 删除班级：非 owner 403（李老师可管理但不能删）；owner 删除后 404
    assert client.delete(f"{API}/classes/{cid}", headers=ht2).status_code == 403
    assert client.delete(f"{API}/classes/{cid}", headers=ht).status_code == 204
    assert client.get(f"{API}/classes/{cid}", headers=ht).status_code == 404
    assert client.get(f"{API}/classes", headers=ht).json()["total"] == 0


def test_auth_register_optional_role_defaults_student_and_rejects_invalid(client):
    """回归（在线真链路实测发现）：model_dump() 把未填的 role 以 None 传入 partial 规范化，
    不得误报 AUTH_BAD_ROLE；省略 role 或显式传 null 均默认 student；非法 role 仍 422 拒绝。"""
    for payload in (
        {"username": _name("norole"), "password": "pass123456", "displayName": "省略身份用户"},
        {"username": _name("nullrole"), "password": "pass123456", "displayName": "空角色用户", "role": None},
        {"username": _name("blankrole"), "password": "pass123456", "displayName": "空串角色用户", "role": ""},
    ):
        r = client.post(f"{API}/auth/register", json=payload)
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["user"]["role"] == "student" and body["profile"]["role"] == "student"
        assert body["token"]
        assert_schema(body, _schema(f"{API}/auth/register", "post", "201"))

    for bad_role in ("admin", "   "):
        r_bad = client.post(f"{API}/auth/register", json={
            "username": _name("badrole"), "password": "pass123456", "displayName": "非法角色", "role": bad_role,
        })
        assert r_bad.status_code == 422 and r_bad.json()["code"] == "AUTH_BAD_ROLE"