# -*- coding: utf-8 -*-
"""lead 在线闭环冒烟：对 8000 新代码跑七环后端全链，证据落 docs/reports/2026-12-21-loop-smoke.json。
跑法：.venv\\Scripts\\python.exe tools\\loop_smoke.py（workdir=classlens）。只读既有 done 课时，不改业务数据语义（新增解释/测验/计划/签到属演示活动）。"""
import json
import sys
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8000/api/v1"
EV = []


def check(name, cond, detail=None):
    EV.append({"check": name, "pass": bool(cond), "detail": detail})
    if not cond:
        print(f"FAIL {name} {detail}")
        sys.exit(1)
    print(f"ok   {name}")


c = httpx.Client(timeout=30)
h = c.get("http://127.0.0.1:8000/healthz").json()
check("healthz aiProvider=mock", h.get("aiProvider") == "mock", h.get("aiProvider"))

lessons = c.get(f"{BASE}/lessons").json()["items"]
done = [l for l in lessons if l["sentenceCount"] > 0]
check("存在 done 课时", len(done) > 0, [l["lessonId"] for l in lessons])
lid = done[0]["lessonId"]
result = c.get(f"{BASE}/lessons/{lid}/result").json()
# 选知识点句（命中资源池 tag 词面），避免作业提醒等离题句导致资源空命中（空命中是诚实行为，非 bug）
pool = c.get(f"{BASE}/resources").json()["items"]
tags = [t for res in pool for t in res.get("tags", [])]
sid = next((s["id"] for s in result["sentences"]
            if any(t in s["text"] for t in tags)), result["sentences"][0]["id"])

r = c.post(f"{BASE}/lessons/{lid}/explanations", json={"sentenceId": sid})
check("explain 201", r.status_code == 201, r.text[:200])
exp = r.json()
check("explain provider/keywords", exp["provider"] == "mock" and len(exp["keywords"]) > 0, exp["keywords"])

r = c.get(f"{BASE}/resources", params={"keywords": ",".join(exp["keywords"])})
check("resources 200 命中", r.status_code == 200 and len(r.json()["items"]) >= 1, r.json().get("matchedBy"))
check("resources matchedBy 诚实", r.json()["matchedBy"] == "pool-keyword")

r = c.post(f"{BASE}/lessons/{lid}/quizzes", json={"sentenceIds": [sid], "count": 2})
check("quiz 201 两题", r.status_code == 201 and len(r.json()["questions"]) == 2, r.text[:200])
quiz = r.json()
answers = [{"questionId": q["id"], "choice": q["answerIndex"]} for q in quiz["questions"]]
r = c.post(f"{BASE}/quizzes/{quiz['quizId']}/answers", json={"answers": answers})
check("answers 全对 2/2", r.status_code == 200 and r.json()["score"] == 2, r.json())

r = c.post(f"{BASE}/lessons/{lid}/plan")
check("plan 201 items>=1", r.status_code == 201 and len(r.json()["items"]) >= 1, r.text[:200])
plan = r.json()
r = c.post(f"{BASE}/plans/{plan['planId']}/test")
check("未全 done test 409+remaining", r.status_code == 409 and r.json().get("remaining", 0) > 0, r.text[:200])
for it in plan["items"]:
    r = c.patch(f"{BASE}/plans/{plan['planId']}/items/{it['id']}", json={"status": "done"})
    check(f"item {it['id']} done", r.status_code == 200 and r.json()["status"] == "done")
r = c.post(f"{BASE}/plans/{plan['planId']}/test")
check("全 done test 201 plan-test", r.status_code == 201 and r.json()["kind"] == "plan-test", r.text[:200])
tq = r.json()
r = c.post(f"{BASE}/quizzes/{tq['quizId']}/answers",
           json={"answers": [{"questionId": q["id"], "choice": q["answerIndex"]} for q in tq["questions"]]})
check("结业测试全对", r.status_code == 200 and r.json()["score"] == r.json()["total"], r.json())

r = c.post(f"{BASE}/profile/checkin")
check("checkin checkedInToday", r.status_code == 200 and r.json()["checkedInToday"] is True, r.json())
prof = r.json()
check("points 真实推导>0", prof["points"] > 0, prof["points"])
r = c.put(f"{BASE}/profile", json={"major": "软件工程", "grade": "大三", "displayName": "演示同学"})
check("profile PUT", r.status_code == 200 and r.json()["major"] == "软件工程", r.json())
r = c.post(f"{BASE}/courses", json={"title": "软件测试基础", "major": "软件工程", "grade": "大三"})
check("course 201", r.status_code == 201, r.text[:200])
r = c.get(f"{BASE}/courses", params={"major": "软件工程"})
check("courses 分区过滤", r.status_code == 200 and len(r.json()["items"]) >= 1)
r = c.get(f"{BASE}/lessons", params={"major": "软件工程"})
check("lessons 分区过滤可答", r.status_code == 200, r.json())

out = Path("docs/reports/2026-12-21-loop-smoke.json")
out.write_text(json.dumps({"base": BASE, "lessonId": lid, "checks": EV}, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"EVIDENCE {out} checks={len(EV)} all_pass=True")