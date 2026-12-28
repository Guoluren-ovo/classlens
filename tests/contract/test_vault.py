# -*- coding: utf-8 -*-
"""第四期契约测试：举一反三双轨（P6c）、受控题库导入、均衡/A-B 组卷与班级发布、笔记资产化（P5）。"""
from __future__ import annotations

import test_contract as _base  # noqa: F401 —— 必须首行导入以隔离 provider 与数据目录

import pytest

from test_contract import assert_error, assert_schema, client  # noqa: F401
from server import storage, vault_lib

API = "/api/v1"
ASSESS = f"{API}/assessment"


def _bank_ids():
    with storage.db() as conn:
        return [r["question_id"] for r in conn.execute(
            "SELECT question_id FROM question_bank WHERE verified=1 AND type='single' ORDER BY question_id LIMIT 80").fetchall()]


def test_variant_dual_track_and_confirm_promotion(client, monkeypatch):
    from server import ai as ai_mod
    pool = _bank_ids()
    assert len(pool) >= 5
    src_id = pool[0]

    # 1) 纯题库优先轨：零 AI 消耗、排除原题、全部已校验
    r = client.post(f"{API}/variants/generate",
                    json={"questionId": src_id, "count": 3, "mode": "bank"})
    assert r.status_code == 200, r.text
    assert_schema(r.json(), {"$ref": "#/components/schemas/VariantGenResult"})
    g = r.json()
    assert g["aiCount"] == 0 and g["bankCount"] >= 1
    for it in g["bankItems"]:
        assert it["verified"] is True and it["sourceKind"] == "bank"
        assert it["bankQuestionId"] != src_id

    # 2) mock 无云模型时 mode=ai 诚实告警不编造变式
    r2 = client.post(f"{API}/variants/generate",
                     json={"questionId": src_id, "count": 2, "mode": "ai"})
    assert r2.status_code == 200
    assert r2.json()["aiAvailable"] is False and r2.json()["aiVariants"] == []
    assert r2.json()["warnings"]

    # 3) 模拟 DashScope：1 个合格变式 + 1 个坏下标变式（被本地质检拦截）；独立核验一致
    monkeypatch.setattr(ai_mod, "dashscope_available", lambda: True)
    calls = []

    def fake_chat(system, user, timeout=45, max_tokens=None):
        calls.append(system)
        if "命题教师" in system:
            return {"variants": [
                {"stem": "变式新题：以下哪项最能体现等价类划分的核心思想？",
                 "type": "single",
                 "options": ["将输入域划分为若干有效与无效子集分别取样", "随机生成完全无规律的数据",
                             "只测试程序正常分支", "对所有输入逐一穷举"],
                 "answerIndex": 0,
                 "analysis": "等价类划分法将输入划分为有效等价类与无效等价类，每类取代表值即可覆盖该类特征。"},
                {"stem": "坏题答案下标越界", "type": "single", "options": ["a", "b"],
                 "answerIndex": 9, "analysis": "应被过滤"},
            ]}
        # 交叉核验：独立审题人
        return {"answer": "A"}

    monkeypatch.setattr(ai_mod, "dashscope_chat_json", fake_chat)
    # 用多参数学科中未出现过的题干做原型，避免命中题库而需 0 个 AI 变式
    wid_src = client.post(f"{ASSESS}/wrong-questions", json={
        "stem": "原型自造题：在特殊场景下采用何种策略减少冗余测试？",
        "type": "single", "options": ["等价类代表抽样策略", "盲目穷举策略", "跳过测试策略", "只测界面颜色"],
        "answerIndex": 0, "stars": 1, "category": "软件测试", "subcategory": "白盒测试",
    })
    assert wid_src.status_code == 201, wid_src.text
    wid_src_id = wid_src.json()["id"]

    before_bank = len(_bank_ids())
    r3 = client.post(f"{API}/variants/generate",
                     json={"wrongId": wid_src_id, "count": 2, "mode": "ai"})
    assert r3.status_code == 200, r3.text
    g3 = r3.json()
    assert g3["aiCount"] == 1, g3
    av = g3["aiVariants"][0]
    assert av["verifyStatus"] == "cross-checked" and av["promotedBankId"] is None
    # 未经确认绝不能进标准题库
    assert len(_bank_ids()) == before_bank

    # 4) 人工确认后才晋升标准题库（verified=1, originKind='variant'）
    cf = client.post(f"{API}/variants/{av['variantId']}/confirm", json={"approved": True})
    assert cf.status_code == 200, cf.text
    assert_schema(cf.json(), {"$ref": "#/components/schemas/VariantConfirmResult"})
    cfb = cf.json()
    assert cfb["promoted"] is True and cfb["bankQuestionId"]
    new_bid = cfb["bankQuestionId"]
    with storage.db() as conn:
        promoted_row = conn.execute("SELECT verified, origin_kind FROM question_bank WHERE question_id=?",
                                    (new_bid,)).fetchone()
    assert promoted_row is not None and promoted_row["verified"] == 1 and promoted_row["origin_kind"] == "variant"

    # 5) 开始变式练习（错题 origin 为 variant），并清理
    pr = client.post(f"{API}/variants/practice", json={"bankQuestionIds": [g["bankItems"][0]["bankQuestionId"]],
                                                        "variantIds": [av["variantId"]]})
    assert pr.status_code == 200, pr.text
    assert_schema(pr.json(), {"$ref": "#/components/schemas/AssessmentPractice"})
    qs = pr.json()["questions"]
    assert len(qs) == 2 and all("answerIndex" not in q for q in qs)
    # 用一道真实多选以外的题：对变式填空/单选作答（av 是 single，answerIndex=0）
    ans = []
    for q in qs:
        if q.get("answerFormat") == "multi":
            ans.append({"questionId": q["id"], "choices": [0, 1]})
        else:
            ans.append({"questionId": q["id"], "choice": 0})
    s = client.post(f"{API}/quizzes/{pr.json()['quizId']}/answers", json={"answers": ans})
    assert s.status_code == 200, s.text

    # 6) approved=false 删除未晋升变式
    r4 = client.post(f"{API}/variants/generate", json={"wrongId": wid_src_id, "count": 1, "mode": "bank"})
    # 直接往 DB 塞一个测试变式行再拒绝删除（验证接口拒绝分支）
    with storage.db() as conn:
        vid_tmp = storage.new_id("var")
        conn.execute(
            "INSERT INTO variant_questions(variant_id, user_id, stem, options_json, qtype, answer_index,"
            " analysis, category, subcategory, difficulty, verify_status, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (vid_tmp, storage.DEMO_USER_ID, "临时拒绝测试", "[]", "fill", None, "略", "软件测试", "测试基础", "入门", "unverified", storage.now_iso()))
    d_var = client.post(f"{API}/variants/{vid_tmp}/confirm", json={"approved": False})
    assert d_var.status_code == 200 and d_var.json()["deleted"] is True

    # 清理测试数据
    for wid in [it.get("wrongId") for it in s.json()["perQuestion"] if it.get("wrongId")]:
        client.delete(f"{ASSESS}/wrong-questions/{wid}")
    client.delete(f"{ASSESS}/wrong-questions/{wid_src_id}")
    with storage.db() as conn:
        conn.execute("DELETE FROM question_bank WHERE question_id=?", (new_bid,))
        conn.execute("DELETE FROM variant_questions WHERE variant_id=?", (av["variantId"],))


def test_controlled_bank_import_confirm_and_practice(client):
    # 用两题标准单选文本解析
    raw = (
        "1. 下列哪项属于黑盒测试方法？\n"
        "A. 语句覆盖\nB. 等价类划分\nC. 条件组合覆盖\nD. 路径覆盖\n"
        "答案：B\n"
        "解析：等价类划分不需看内部代码结构，属于黑盒测试。\n"
        "2. 下列哪项是衡量测试用例发现错误能力的活动？\n"
        "A. 代码格式化\nB. 软件安装\nC. 缺陷管理与回归验证\nD. 界面配色\n"
        "答案：C\n"
        "解析：缺陷跟踪与回归验证用于持续度量与收敛软件缺陷。\n"
    )
    imp = client.post(f"{ASSESS}/bank/import",
                      json={"sourceName": "契约测试·受控导入", "rawText": raw, "confirmAnswers": False})
    assert imp.status_code == 201, imp.text
    assert_schema(imp.json(), {"$ref": "#/components/schemas/BankImportResult"})
    body = imp.json()
    assert body["imported"] == 2 and body["verifiedCount"] == 0 and body["pendingCount"] == 2
    q1_id = body["items"][0]["id"]
    q2_id = body["items"][1]["id"]
    assert body["items"][0]["answerLabel"] is None  # 未确认前不暴露为标准答案
    assert body["items"][0]["answerIndex"] == 1     # 已解析出答案但仍需用户确认

    # 未确认不能进入自动判分练习
    p_fail = client.post(f"{ASSESS}/practice", json={"mode": "bank", "questionIds": [q1_id], "qtype": "single"})
    assert_error(p_fail, 422)

    # 人工确认答案 → verified=True → 可被自动判分练习抽中
    c1 = client.post(f"{ASSESS}/bank/{q1_id}/confirm", json={"verified": True, "answerIndex": 1})
    assert c1.status_code == 200, c1.text
    assert_schema(c1.json(), {"$ref": "#/components/schemas/AssessmentQuestion"})
    assert c1.json()["verified"] is True

    p_ok = client.post(f"{ASSESS}/practice", json={"mode": "bank", "questionIds": [q1_id], "qtype": "single"})
    assert p_ok.status_code == 200, p_ok.text
    assert p_ok.json()["total"] == 1 and "answerIndex" not in p_ok.json()["questions"][0]

    # 清理导入测试题
    with storage.db() as conn:
        conn.execute("DELETE FROM question_bank WHERE question_id IN (?,?)", (q1_id, q2_id))


def test_ab_parallel_papers_start_online_print_and_publish(client):
    r = client.post(f"{API}/papers/assemble",
                    json={"title": "黑盒与基础综合卷", "questionCount": 8, "totalScore": 100,
                          "parallel": True, "category": "软件测试", "seed": 2026})
    assert r.status_code == 200, r.text
    assert_schema(r.json(), {"$ref": "#/components/schemas/PaperAssembleResult"})
    out = r.json()
    assert out["parallel"] is True and len(out["papers"]) == 2
    pa, pb = out["papers"][0], out["papers"][1]
    assert pa["groupLabel"] == "A" and pb["groupLabel"] == "B"
    assert pa["questionCount"] == 8 and pb["questionCount"] == 8
    assert abs(sum(it["score"] for it in pa["items"]) - 100.0) < 0.01
    keys_a = {it["key"] for it in pa["items"]}
    keys_b = {it["key"] for it in pb["items"]}
    assert not (keys_a & keys_b), f"A/B 平行卷出现重合题目：{keys_a & keys_b}"
    assert pb["overlapWithPair"] == 0

    # 同 seed 可复现相同抽题顺序
    r_rep = client.post(f"{API}/papers/assemble",
                        json={"title": "复现卷", "questionCount": 8, "totalScore": 100,
                              "parallel": True, "category": "软件测试", "seed": 2026})
    pa_rep = r_rep.json()["papers"][0]
    assert [it["key"] for it in pa_rep["items"]] == [it["key"] for it in pa["items"]]
    rep_ids = [p["paperId"] for p in r_rep.json()["papers"]]

    # 默认隐藏答案；教师 withAnswers=true 可见
    g_no = client.get(f"{API}/papers/{pa['paperId']}").json()
    assert_schema(g_no, {"$ref": "#/components/schemas/ExamPaper"})
    assert "answerIndex" not in g_no["items"][0] and "analysis" not in g_no["items"][0]
    g_yes = client.get(f"{API}/papers/{pa['paperId']}", params={"withAnswers": "true"}).json()
    assert any("analysis" in it for it in g_yes["items"])

    # 打印 HTML
    h0 = client.get(f"{API}/papers/{pa['paperId']}/print", params={"answers": 0})
    assert h0.status_code == 200 and "学生作答版" in h0.text and "参考答案与详细解析" not in h0.text
    h1 = client.get(f"{API}/papers/{pa['paperId']}/print", params={"answers": 1})
    assert h1.status_code == 200 and "参考答案与详细解析" in h1.text

    # 在线作答：故意答错一题 → 错题本 origin='paper'
    st = client.post(f"{API}/papers/{pa['paperId']}/start")
    assert st.status_code == 200, st.text
    assert_schema(st.json(), {"$ref": "#/components/schemas/PaperStartQuizResult"})
    qs = st.json()["questions"]
    assert len(qs) == 8 and st.json().get("provider") == "exam-paper"
    # 用原始 items（含 bankId 顺序与 start 的 q_01.. 对应）构造确定答对/答错
    raw_order = g_yes["items"]
    answers = []
    for i, q in enumerate(qs):
        ref = raw_order[i]
        if ref["type"] in ("single", "judge"):
            ci = ref["answerIndex"]
            if i == 0:
                ci = (ci + 1) % len(ref["options"])
            answers.append({"questionId": q["id"], "choice": ci})
        elif ref["type"] == "multi":
            answers.append({"questionId": q["id"], "choices": ref.get("answerIndices") or [0, 1]})
        else:
            answers.append({"questionId": q["id"], "text": str(ref.get("answerText") or "略")})
    sub = client.post(f"{API}/quizzes/{st.json()['quizId']}/answers", json={"answers": answers})
    assert sub.status_code == 200, sub.text
    sb = sub.json()
    assert sb["total"] == 8 and sb.get("totalPoints") == 100.0 and "earnedPoints" in sb
    wrong_orig = client.get(f"{ASSESS}/wrong-questions", params={"origin": "paper", "limit": 50}).json()
    assert any(x.get("origin") == "paper" for x in wrong_orig["items"])

    # 发布到班级任务（直接在 DB 建立 owner 为 u_demo 的班级，免登录取班级 CRUD 测试已覆盖）
    cid = storage.new_id("cls")
    now_c = storage.now_iso()
    with storage.db() as conn:
        conn.execute(
            "INSERT INTO classes(class_id, name, subject, grade, term, owner_id, invite_code, description, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (cid, "组卷测试班·自动测试", "软件测试", "大三", "2026秋", storage.DEMO_USER_ID,
             "T" + cid[-7:].upper(), "契约测试班级", now_c))
    pub = client.post(f"{API}/papers/{pb['paperId']}/publish", json={"classId": cid})
    assert pub.status_code == 200, pub.text
    assert pub.json()["task"]["paperId"] == pb["paperId"]
    from server import class_lib
    with storage.db() as conn:
        t_list = class_lib.list_tasks(conn, storage.DEMO_USER_ID, cid)
    assert any(t.get("paperId") == pb["paperId"] for t in t_list["items"])

    # 清理：班级、错题、试卷
    with storage.db() as conn:
        conn.execute("DELETE FROM class_tasks WHERE class_id=?", (cid,))
        conn.execute("DELETE FROM classes WHERE class_id=?", (cid,))
    for w in wrong_orig["items"]:
        if w.get("sourceName") and "试卷作答" in w["sourceName"] or w.get("origin") == "paper":
            client.delete(f"{ASSESS}/wrong-questions/{w['id']}")
    with storage.db() as conn:
        for pid in [pa["paperId"], pb["paperId"]] + rep_ids:
            conn.execute("DELETE FROM exam_papers WHERE paper_id=?", (pid,))


def test_chat_persistence_user_notes_publish_resource_and_isolation(client):
    # 种子课时（复用 pack_audit 的构造，但独立定义以避免跨测试文件隐式依赖）
    lid = storage.new_id("ls")
    now = storage.now_iso()
    sents = [
        {"id": "s_01", "startMs": 0, "endMs": 8000, "pageNo": 1,
         "text": "VuGen 是 LoadRunner 中负责录制和编辑虚拟用户脚本的工具。"},
        {"id": "s_02", "startMs": 8000, "endMs": 16000, "pageNo": 1,
         "text": "录制脚本后需要使用参数化和关联来处理用户名与动态会话标识。"},
        {"id": "s_03", "startMs": 16000, "endMs": 24000, "pageNo": 2,
         "text": "事务 Transaction 用于度量一组业务操作的服务器响应时间。"},
    ]
    pages = [{"pageNo": 1, "title": "VuGen 录制与参数化", "t0Ms": 0, "t1Ms": 16000,
              "startMs": 0, "endMs": 16000, "points": ["VuGen 录制虚拟用户脚本", "参数化与关联"]}]
    res = {"sentences": sents, "pages": pages, "visualPages": [{"pageNo": 1, "ocrText": "VuGen 参数化 关联"}], "doubts": []}
    with storage.db() as conn:
        conn.execute("INSERT INTO lessons(lesson_id, retention, created_at) VALUES (?,?,?)", (lid, "keep", now))
        conn.execute("INSERT OR REPLACE INTO lessons_meta(lesson_id, title) VALUES (?,?)", (lid, "VuGen 参数化课堂"))
        conn.execute(
            "INSERT INTO jobs(job_id, lesson_id, audio_asset_id, status, progress, stage, options_json, created_at, result_json)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (storage.new_id("jb"), lid, "as_seed", "done", 100, "done", "{}", now, storage.dumps(res)))

    # 1) 学伴对话两轮（不传 history，服务端自动用持久化上下文）→ 落库 4 条
    c1 = client.post(f"{API}/lessons/{lid}/chat", json={"question": "VuGen 是用来做什么的？"})
    assert c1.status_code == 200, c1.text
    assert c1.json().get("historyPersisted") is True
    c2 = client.post(f"{API}/lessons/{lid}/chat", json={"question": "那参数化又有什么作用？"})
    assert c2.status_code == 200, c2.text

    h = client.get(f"{API}/lessons/{lid}/chat/history")
    assert h.status_code == 200
    assert_schema(h.json(), {"$ref": "#/components/schemas/ChatHistoryList"})
    hb = h.json()
    assert hb["count"] == 4 and [x["role"] for x in hb["items"]] == ["user", "assistant", "user", "assistant"]

    # 2) 学伴问答一键沉淀成笔记
    n_chat = client.post(f"{API}/lessons/{lid}/chat/save-note", json={"title": "VuGen 问答精选沉淀"})
    assert n_chat.status_code == 201, n_chat.text
    assert_schema(n_chat.json(), {"$ref": "#/components/schemas/UserNote"})
    nc_id = n_chat.json()["noteId"]
    assert "Q1：" in n_chat.json()["contentMd"] and "VuGen" in n_chat.json()["contentMd"]

    # 3) 错题一键复盘笔记（幂等更新不重复堆笔记）＋自由新建笔记
    w = client.post(f"{ASSESS}/wrong-questions", json={
        "stem": "VuGen 中用于统计一组操作响应时间的功能点叫什么？", "type": "single",
        "options": ["事务 Transaction", "集合点", "检查点", "负载均衡"],
        "answerIndex": 0, "myChoice": 1, "stars": 4, "category": "软件测试",
        "subcategory": "性能测试", "analysis": "事务用于度量业务操作的端到端响应时间。",
        "lessonId": lid, "sourceSentenceId": "s_03", "sourceStartMs": 16000,
    }).json()
    wid = w["id"]
    n_wrong1 = client.post(f"{API}/notes/from-wrong/{wid}", json={"aiTip": False})
    assert n_wrong1.status_code == 200, n_wrong1.text
    assert_schema(n_wrong1.json(), {"$ref": "#/components/schemas/UserNote"})
    assert "我的作答" in n_wrong1.json()["contentMd"] and "课堂原句出处" in n_wrong1.json()["contentMd"]
    assert "事务 Transaction" in n_wrong1.json()["contentMd"] or "事务" in n_wrong1.json()["contentMd"]
    n_wrong2 = client.post(f"{API}/notes/from-wrong/{wid}", json={"aiTip": False}).json()
    assert n_wrong2["noteId"] == n_wrong1.json()["noteId"] and n_wrong2.get("updatedExisting") is True

    # 4) 编辑、发布到公共资源库、撤回、重新只发我的资料
    pat = client.patch(f"{API}/notes/{nc_id}", json={"tags": ["VuGen", "脚本录制"]})
    assert pat.status_code == 200 and "脚本录制" in pat.json()["tags"]

    pub1 = client.post(f"{API}/notes/{nc_id}/publish", json={"publishPublic": True})
    assert pub1.status_code == 200, pub1.text
    assert_schema(pub1.json(), {"$ref": "#/components/schemas/UserNotePublishResult"})
    b1 = pub1.json()
    rid = b1["resourceId"]
    assert rid and b1["resource"]["status"] == "public"
    from server import resource_lib
    assert any(r.get("id") == rid for r in resource_lib.all_public_resources())

    unpub = client.post(f"{API}/notes/{nc_id}/unpublish")
    assert unpub.status_code == 200 and unpub.json()["status"] == "private"
    assert not any(r.get("id") == rid for r in resource_lib.all_public_resources())

    priv_pub = client.post(f"{API}/notes/{nc_id}/publish", json={"publishPublic": False}).json()
    assert priv_pub["resource"]["status"] == "private"
    assert priv_pub["resourceId"] == rid, "重复发布应复用同一资源而非堆积新副本"
    with storage.db() as conn:
        n_dup = conn.execute("SELECT COUNT(*) c FROM resources WHERE user_id=? AND title=?",
                             (storage.DEMO_USER_ID, "VuGen 问答精选沉淀")).fetchone()["c"]
    assert n_dup == 1

    # 5) 越权隔离：其他 user_id 不能读改笔记；错题复盘接口忽略外部传入答案
    with storage.db() as conn:
        with pytest.raises(vault_lib.VaultError) as exc:
            vault_lib._get_owned_note(conn, nc_id, "u_somebody_else")
        assert exc.value.status == 403

    # 6) 清空对话历史
    d_h = client.delete(f"{API}/lessons/{lid}/chat/history")
    assert d_h.status_code == 204
    assert client.get(f"{API}/lessons/{lid}/chat/history").json()["count"] == 0

    # 清理全部测试痕迹
    for nid in {nc_id, n_wrong1.json()["noteId"], priv_pub["noteId"]}:
        client.delete(f"{API}/notes/{nid}")
    with storage.db() as conn:
        fp_row = conn.execute("SELECT file_path FROM resources WHERE resource_id=?", (rid,)).fetchone()
        conn.execute("DELETE FROM resources WHERE resource_id=?", (rid,))
    if fp_row is not None and fp_row["file_path"]:
        from pathlib import Path as _P
        try:
            _P(fp_row["file_path"]).unlink(missing_ok=True)
        except OSError:
            pass
    client.delete(f"{ASSESS}/wrong-questions/{wid}")
