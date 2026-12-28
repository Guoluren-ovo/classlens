#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""课镜 ClassLens 在线真链路验收脚本（P1–P6 核心功能对运行中的 FastAPI 实例做真实 HTTP 请求）。

与离线契约测试不同，本脚本：
- 直接请求真实运行的后端服务（--base 指定地址）；
- 若后端配置真实 DashScope（ASR_PROVIDER=cloud / AI_PROVIDER=dashscope / OCR_PROVIDER=dashscope-vl），
  则真实调用云端 ASR、云视觉 VL、通义大模型完成转写、OCR、学习包、语义判分与变式交叉核验；
- 所有断言基于真实返回字段，任何检查失败都会使进程退出码为 1，绝不把降级结果伪报为成功。

用法：
  # 基础在线验收（含视频链两级 OCR / 本地离线 OCR、分级判分、掌握度、组卷、题库导入、举一反三 AI 轨）
  python tools/verify_online_features.py --base http://127.0.0.1:8000

  # 追加一段本地音频的完整链路（转写 → 同源学习包 → 闪卡复习 → 机械审计 → 错题课堂溯源 → 学伴沉淀笔记）
  python tools/verify_online_features.py --base http://127.0.0.1:8002 \
      --audio path/to/lesson.wav --slides tools/fixtures/sample_slides.pptx \
      --title "洛必达法则课堂" --json-out verify-result.json
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
API = "/api/v1"
ASSESS = f"{API}/assessment"
FIXTURES = ROOT / "tools" / "fixtures"


class Verifier:
    def __init__(self, base: str, timeout_s: float = 600.0):
        self.base = base.rstrip("/")
        self.client = httpx.Client(
            base_url=self.base,
            timeout=httpx.Timeout(timeout_s, connect=10.0),
        )
        self.token = ""
        self.checks: list[dict] = []
        self.metrics: dict = {}

    def close(self):
        self.client.close()

    def headers(self, auth: bool) -> dict:
        return {"Authorization": f"Bearer {self.token}"} if auth and self.token else {}

    def call(self, method: str, path: str, *, auth: bool = False,
             expect: int | tuple[int, ...] | None = None, **kw) -> httpx.Response:
        headers = dict(kw.pop("headers", {}) or {})
        headers.update(self.headers(auth))
        r = self.client.request(method, path, headers=headers, **kw)
        if expect is not None:
            exp = (expect,) if isinstance(expect, int) else expect
            if r.status_code not in exp:
                raise AssertionError(
                    f"{method} {path} 期望状态 {exp}，实得 {r.status_code}：{r.text[:400]}"
                )
        return r

    def check(self, group: str, name: str, fn):
        t0 = time.perf_counter()
        try:
            info = fn() or {}
            dt = round(time.perf_counter() - t0, 2)
            item = {"group": group, "name": name, "ok": True, "elapsedS": dt, "detail": info}
            self.checks.append(item)
            print(f"[PASS] ({group}) {name}  [{dt}s]  {json.dumps(info, ensure_ascii=False)[:360]}")
            return info
        except Exception as e:  # noqa: BLE001
            dt = round(time.perf_counter() - t0, 2)
            item = {"group": group, "name": name, "ok": False, "elapsedS": dt, "error": str(e)[:800]}
            self.checks.append(item)
            print(f"[FAIL] ({group}) {name}  [{dt}s]  {str(e)[:800]}")
            return None

    def register_user(self) -> dict:
        uname = "verify_" + uuid.uuid4().hex[:8]
        r = self.call("POST", f"{API}/auth/register", expect=201, json={
            "username": uname,
            "password": "ClassLensVerify#2026",
            "displayName": "在线验收账号",
            "role": "student",
            "major": "软件工程",
            "grade": "大三",
        })
        body = r.json()
        assert body.get("token"), f"注册未返回 token：{list(body.keys())}"
        self.token = body["token"]
        # 再注册第二个账号用于越权隔离测试
        uname2 = "verify_" + uuid.uuid4().hex[:8]
        r2 = self.call("POST", f"{API}/auth/register", expect=201, json={
            "username": uname2, "password": "ClassLensVerify#2026", "displayName": "隔离对照账号",
        })
        return {"username": uname, "otherToken": r2.json()["token"]}

    def upload(self, lid: str, kind: str, file_path: Path) -> dict:
        with file_path.open("rb") as f:
            r = self.call("POST", f"{API}/uploads", expect=201,
                          data={"lessonId": lid, "kind": kind},
                          files={"file": (file_path.name, f)})
        return r.json()

    def run_job(self, body: dict, timeout_s: float = 900.0) -> tuple[dict, float]:
        t0 = time.perf_counter()
        r = self.call("POST", f"{API}/jobs", expect=202, json=body)
        job_id = r.json()["jobId"]
        deadline = t0 + timeout_s
        last = {}
        while time.perf_counter() < deadline:
            time.sleep(2.0)
            last = self.call("GET", f"{API}/jobs/{job_id}", expect=200).json()
            st = last.get("status")
            if st == "done":
                return last, round(time.perf_counter() - t0, 2)
            if st == "failed":
                raise AssertionError(f"任务 {job_id} 失败：{json.dumps(last.get('error'), ensure_ascii=False)}")
        raise TimeoutError(f"任务 {job_id} 超过 {timeout_s}s 未完成，最后状态：{last.get('status')} {last.get('progress')}")


def _norm(s: str) -> str:
    return "".join(ch for ch in str(s or "") if ch.isalnum())


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="课镜 ClassLens 在线真链路验收（P1–P6）")
    ap.add_argument("--base", default="http://127.0.0.1:8000", help="运行中的后端地址")
    ap.add_argument("--audio", default="", help="可选：本地课堂音频路径（传入则跑完整转写→学习包→审计链路）")
    ap.add_argument("--slides", default=str(FIXTURES / "sample_slides.pptx"), help="配套课件路径（pdf/pptx）")
    ap.add_argument("--title", default="课镜在线验收课堂", help="音频课时时标题")
    ap.add_argument("--skip-video", action="store_true", help="跳过视频 OCR 两个任务（节省时间）")
    ap.add_argument("--json-out", default="", help="可选：将验收结果 JSON 写入该文件")
    args = ap.parse_args(argv)

    v = Verifier(args.base)
    accounts = {}
    real_lid = ""
    real_quiz_wrong_ids: list[str] = []
    promoted_bank_id = ""
    imported_q1 = ""
    imported_q2 = ""

    # ---------- 0. 探活与账号 ----------
    def t_health():
        h = v.call("GET", "/healthz", expect=200).json()
        assert h.get("status") == "ok", f"healthz 异常：{h}"
        v.metrics["health"] = h
        return h
    v.check("基础", "健康检查 /healthz 与契约版本", t_health)

    def t_reg():
        nonlocal accounts
        accounts = v.register_user()
        return {"username": accounts["username"], "tokenIssued": True}
    v.check("基础", "注册独立验收账号并签发会话 token", t_reg)

    # ---------- P1 / P2 视频链：两级 OCR 与本地隐私模式 ----------
    if not args.skip_video:
        vpath = FIXTURES / "sample_video.mp4"
        if not vpath.is_file():
            raise SystemExit("缺少 tools/fixtures/sample_video.mp4，请先运行 tools/fixtures/make_sample_video.py")

        def t_v_two_stage():
            lid = f"ls_verify_ts_{uuid.uuid4().hex[:6]}"
            va = v.upload(lid, "video", vpath)
            job, sec = v.run_job({
                "lessonId": lid, "courseId": "crs_online_verify", "type": "video2lesson",
                "videoAssetId": va["assetId"],
                "title": "在线验收·两级OCR云协同",
                "options": {"consentCloud": True, "audioRetention": "keep",
                            "videoRetention": "keep", "ocr": True},
            }, timeout_s=600.0)
            res = job.get("result") or {}
            ff = res.get("frameFilter") or {}
            ts = ff.get("twoStage") or {}
            assert ts.get("enabled") is True, f"twoStage 未启用：{ts}"
            assert ts.get("inputFrames", 0) >= 2, f"抽帧数量异常：{ts}"
            assert ts.get("canonicalPages", 0) <= ts["inputFrames"], ts
            assert ts.get("vlCalled", 0) <= ts["inputFrames"], ts
            assert res.get("visualPages"), "视觉页 visualPages 为空"
            assert isinstance(res.get("nonTeachingGaps"), list), "缺少 nonTeachingGaps 字段"
            am = res.get("alignmentMeta") or {}
            v.metrics["videoTwoStage"] = {
                "elapsedS": sec, "ocrProvider": res.get("ocrProvider"),
                "twoStage": ts, "frameFilterKept": ff.get("kept"),
                "frameFilterDropped": ff.get("droppedCount"),
                "visualPages": len(res.get("visualPages") or []),
                "sentences": len(res.get("sentences") or []),
                "alignmentMetaKeys": sorted(am.keys()),
            }
            return v.metrics["videoTwoStage"]
        v.check("P1/P2", "两级 OCR（本地 RapidOCR 粗筛 + 云 VL 规范页精识）视频链路", t_v_two_stage)

        def t_v_local():
            lid = f"ls_verify_loc_{uuid.uuid4().hex[:6]}"
            va = v.upload(lid, "video", vpath)
            job, sec = v.run_job({
                "lessonId": lid, "courseId": "crs_online_verify", "type": "video2lesson",
                "videoAssetId": va["assetId"],
                "title": "在线验收·未授权本地OCR",
                "options": {"consentCloud": False, "audioRetention": "keep",
                            "videoRetention": "keep", "ocr": True},
            }, timeout_s=600.0)
            res = job.get("result") or {}
            ff = res.get("frameFilter") or {}
            ts = ff.get("twoStage") or {}
            assert ts.get("enabled") is False, f"未授权云端时不应开启云两级精识：{ts}"
            assert "local" in str(res.get("ocrProvider") or ff.get("provider")), (
                f"未授权 consentCloud=false 却走了非本地 OCR：{res.get('ocrProvider')} / {ff.get('provider')}"
            )
            v.metrics["videoLocal"] = {
                "elapsedS": sec, "ocrProvider": res.get("ocrProvider"),
                "twoStageEnabled": ts.get("enabled"),
                "visualPages": len(res.get("visualPages") or []),
                "sentences": len(res.get("sentences") or []),
            }
            return v.metrics["videoLocal"]
        v.check("P1/P2", "consentCloud=false 自动使用本地 RapidOCR、不上传云端", t_v_local)

    # ---------- P6a 分级判分（客观题本地确定性 / 填空严格与语义核验） ----------
    def t_grade_single_multi():
        w1 = v.call("POST", f"{ASSESS}/wrong-questions", auth=True, expect=201, json={
            "stem": "在线判分单选：下列哪项属于黑盒测试方法？", "type": "single",
            "options": ["等价类划分法", "语句覆盖", "分支覆盖", "条件覆盖"],
            "answerIndex": 0, "stars": 5, "category": "软件测试", "subcategory": "黑盒测试",
        }).json()
        wid1 = w1["id"]
        p = v.call("POST", f"{ASSESS}/practice", auth=True, expect=200,
                   json={"mode": "wrong", "wrongIds": [wid1], "count": 1}).json()
        qid = p["questions"][0]["id"]
        s_wrong = v.call("POST", f"{API}/quizzes/{p['quizId']}/answers", auth=True, expect=200,
                         json={"answers": [{"questionId": qid, "choice": 1}]}).json()
        it1 = s_wrong["perQuestion"][0]
        assert it1["correct"] is False and it1["gradingMode"] == "deterministic" and it1["aiJudged"] is False, it1
        d_after = v.call("GET", f"{ASSESS}/wrong-questions/{wid1}", auth=True, expect=200).json()
        assert d_after["stars"] == 5, f"作答后星级被修改：{d_after['stars']}"

        w2 = v.call("POST", f"{ASSESS}/wrong-questions", auth=True, expect=201, json={
            "stem": "在线判分多选：以下属于黑盒测试方法的有（ ）", "type": "multi",
            "options": ["等价类划分法", "边界值分析法", "语句覆盖", "判定覆盖"],
            "answerIndices": [0, 1], "stars": 3, "category": "软件测试", "subcategory": "黑盒测试",
        }).json()
        p2 = v.call("POST", f"{ASSESS}/practice", auth=True, expect=200,
                    json={"mode": "wrong", "wrongIds": [w2["id"]], "count": 1}).json()
        q2 = p2["questions"][0]["id"]
        s_less = v.call("POST", f"{API}/quizzes/{p2['quizId']}/answers", auth=True, expect=200,
                        json={"answers": [{"questionId": q2, "choices": [0]}]}).json()
        assert s_less["score"] == 0 and s_less["perQuestion"][0]["aiJudged"] is False
        p3 = v.call("POST", f"{ASSESS}/practice", auth=True, expect=200,
                    json={"mode": "wrong", "wrongIds": [w2["id"]], "count": 1}).json()
        s_full = v.call("POST", f"{API}/quizzes/{p3['quizId']}/answers", auth=True, expect=200,
                        json={"answers": [{"questionId": p3["questions"][0]["id"], "choices": [1, 0]}]}).json()
        assert s_full["score"] == 1 and s_full["perQuestion"][0]["gradingMode"] == "deterministic"
        return {
            "singleWrongMode": it1["gradingMode"], "singleAiJudged": it1["aiJudged"],
            "starsUnchangedAfterAnswer": d_after["stars"],
            "multiPartialScore": s_less["score"], "multiExactScore": s_full["score"],
        }
    v.check("P6a", "单选/多选本地规则确定性判分（不调 AI）且不影响星级", t_grade_single_multi)

    fill_state = {}

    def t_grade_fill_strict_and_semantic():
        wf = v.call("POST", f"{ASSESS}/wrong-questions", auth=True, expect=201, json={
            "stem": "白盒测试中检查每条语句是否被执行的覆盖标准是____。", "type": "fill",
            "answerText": "语句覆盖", "stars": 4, "category": "软件测试", "subcategory": "白盒测试",
        }).json()
        wid = wf["id"]
        # 1) 精确等价（含首尾空白）走本地严格匹配
        pe = v.call("POST", f"{ASSESS}/practice", auth=True, expect=200,
                    json={"mode": "wrong", "wrongIds": [wid], "count": 1}).json()
        qe = pe["questions"][0]["id"]
        se = v.call("POST", f"{API}/quizzes/{pe['quizId']}/answers", auth=True, expect=200,
                    json={"answers": [{"questionId": qe, "text": "  语句覆盖  "}]}).json()
        assert se["score"] == 1 and se["perQuestion"][0]["aiJudged"] is False, se["perQuestion"][0]

        # 2) 非逐字同义表述：允许两种诚实路径——云端 ai-semantic 判分，或判失败时 deterministic-strict + pendingReview
        pn = v.call("POST", f"{ASSESS}/practice", auth=True, expect=200,
                    json={"mode": "wrong", "wrongIds": [wid], "count": 1}).json()
        qn = pn["questions"][0]["id"]
        sn = v.call("POST", f"{API}/quizzes/{pn['quizId']}/answers", auth=True, expect=200,
                    json={"answers": [{"questionId": qn, "text": "语句覆盖准则"}]}).json()
        itn = sn["perQuestion"][0]
        gm = itn["gradingMode"]
        assert (gm == "ai-semantic" and itn["aiJudged"] is True) or (
            gm == "deterministic-strict" and itn["aiJudged"] is False and itn.get("pendingReview") is True
        ), f"非法判分标记：{itn}"

        # 3) 人工改判幂等性
        r1 = v.call("POST", f"{API}/quizzes/{pn['quizId']}/regrade", auth=True, expect=200,
                    json={"questionId": qn, "correct": True, "reason": "在线验收人工确认语义等价"}).json()
        r2 = v.call("POST", f"{API}/quizzes/{pn['quizId']}/regrade", auth=True, expect=200,
                    json={"questionId": qn, "correct": True, "reason": "再次确认"}).json()
        assert r1["score"] == 1 and r2["score"] == 1 and r2["perQuestion"][0].get("overridden") is True
        fill_state["wid"] = wid
        return {
            "exactLocalMode": se["perQuestion"][0]["gradingMode"],
            "nonExactMode": gm, "nonExactScoreBeforeRegrade": sn["score"],
            "nonExactAiJudged": itn["aiJudged"], "pendingReview": bool(itn.get("pendingReview")),
            "regradeScore": r2["score"], "regradeIdempotent": r1["score"] == r2["score"],
        }
    v.check("P6a", "填空本地严格匹配 + 非精确表述 AI 语义核验/待确认兜底 + 改判幂等", t_grade_fill_strict_and_semantic)

    # ---------- P6b 掌握度概率与星级解耦 + 艾宾浩斯间隔 ----------
    def t_mastery_prob():
        w = v.call("POST", f"{ASSESS}/wrong-questions", auth=True, expect=201, json={
            "stem": "掌握度解耦在线题：以下哪项是动态测试？", "type": "single",
            "options": ["运行程序并检查输出", "代码走查", "需求评审", "文档格式检查"],
            "answerIndex": 0, "stars": 5, "category": "软件测试", "subcategory": "测试基础",
        }).json()
        wid = w["id"]
        assert w["masteryState"] == "new", w["masteryState"]
        seq = []
        mastered_at = None
        for i in range(5):
            p = v.call("POST", f"{ASSESS}/practice", auth=True, expect=200,
                       json={"mode": "wrong", "wrongIds": [wid], "count": 1}).json()
            s = v.call("POST", f"{API}/quizzes/{p['quizId']}/answers", auth=True, expect=200,
                       json={"answers": [{"questionId": p["questions"][0]["id"], "choice": 0}]}).json()
            assert s["score"] == 1
            d = v.call("GET", f"{ASSESS}/wrong-questions/{wid}", auth=True, expect=200).json()
            assert d["stars"] == 5, "掌握度提升不得改动星级"
            seq.append({"attempt": i + 1, "prob": d.get("masteryProb"),
                        "state": d.get("masteryState"), "stage": d.get("reviewStage")})
            if d.get("masteryState") == "mastered" and mastered_at is None:
                mastered_at = i + 1
                break
        assert seq[0]["state"] == "learning", f"首次答对就直接毕业：{seq[0]}"
        assert mastered_at is not None and mastered_at >= 3, f"连续答对未按阈值进入已掌握：{seq}"
        # 前面几题已作答复习并顺延下次到期日；新建一道刚到期的错题保证今日到期队列非空
        w_fresh = v.call("POST", f"{ASSESS}/wrong-questions", auth=True, expect=201, json={
            "stem": "今日到期队列在线题：哪项属于静态测试？", "type": "single",
            "options": ["代码审查", "单元测试执行", "集成测试运行", "压力测试执行"],
            "answerIndex": 0, "stars": 2, "category": "软件测试", "subcategory": "测试基础",
        }).json()
        due = v.call("POST", f"{ASSESS}/practice", auth=True, expect=200,
                     json={"mode": "due", "count": 20}).json()
        assert due["mode"] == "due" and due.get("total", len(due.get("questions") or [])) >= 1
        assert w_fresh["id"]
        v.metrics["masterySequence"] = seq
        return {"sequence": seq, "firstCorrectNotMastered": True, "dueQueueOk": True}
    v.check("P6b", "掌握度由作答历史驱动、首对不毕业、连续达标转已掌握且星级恒定", t_mastery_prob)

    # ---------- P6c 受控题库导入（未确认绝不参与自动判分） ----------
    def t_controlled_import():
        nonlocal imported_q1, imported_q2
        raw = (
            "1. 下列哪项属于黑盒测试方法？\n"
            "A. 语句覆盖\nB. 等价类划分\nC. 条件组合覆盖\nD. 路径覆盖\n"
            "答案：B\n解析：等价类划分不看内部代码结构。\n"
            "2. 白盒测试中衡量判定分支是否被覆盖的标准是？\n"
            "A. 语句覆盖\nB. 分支覆盖\nC. 界面覆盖\nD. 字体覆盖\n"
            "答案：B\n解析：分支覆盖又称判定覆盖。\n"
            "3. 软件缺陷跟踪与回归验证主要目的是什么？\n"
            "A. 代码美化\nB. 确认缺陷修复且不引入新问题\nC. 增加文档页数\nD. 替代需求分析\n"
            "答案：B\n解析：回归验证用于确认修复有效且无副作用。\n"
        )
        imp = v.call("POST", f"{ASSESS}/bank/import", auth=True, expect=201,
                     json={"sourceName": "在线验收受控导入", "rawText": raw, "confirmAnswers": False}).json()
        assert imp["imported"] == 3 and imp["verifiedCount"] == 0 and imp["pendingCount"] == 3, imp
        imported_q1 = imp["items"][0]["id"]
        imported_q2 = imp["items"][1]["id"]
        assert imp["items"][0].get("answerLabel") is None
        # 未确认题不能进入自动判分练习
        un = v.call("POST", f"{ASSESS}/practice", auth=True,
                    json={"mode": "bank", "questionIds": [imported_q1], "qtype": "single"})
        assert un.status_code == 422, f"未确认导入题竟可自动判分练习：{un.status_code}"
        # 确认第 1 题；第 3 题用 confirmAnswers=True 直接确认导入
        c1 = v.call("POST", f"{ASSESS}/bank/{imported_q1}/confirm", auth=True, expect=200,
                    json={"verified": True, "answerIndex": 1}).json()
        assert c1["verified"] is True
        p_ok = v.call("POST", f"{ASSESS}/practice", auth=True, expect=200,
                      json={"mode": "bank", "questionIds": [imported_q1], "qtype": "single"}).json()
        assert p_ok["total"] == 1 and "answerIndex" not in p_ok["questions"][0]
        imp3 = v.call("POST", f"{ASSESS}/bank/import", auth=True, expect=201,
                      json={"sourceName": "在线验收直接确认导入", "confirmAnswers": True, "rawText":
                            "1. 下列哪项属于性能测试指标？\nA. 行号\nB. 吞吐量\nC. 字体\nD. 注释行数\n答案：B\n解析：吞吐量衡量单位时间处理量。\n"}).json()
        assert imp3["verifiedCount"] == 1 and imp3["pendingCount"] == 0, imp3
        return {"unconfirmedPracticeHttp": un.status_code, "confirmedPracticeTotal": p_ok["total"],
                "directConfirmedImported": imp3["verifiedCount"], "firstBankQ": imported_q1}
    v.check("P6c", "受控题库导入：未确认题拒绝自动判分（422），人工确认后进入已校验库", t_controlled_import)

    # ---------- P6c 举一反三双轨（题库轨零 AI + 真实大模型生成与交叉核验轨） ----------
    def t_variants_dual():
        nonlocal promoted_bank_id
        # 源题用已校验种子单选题，保证 bank 轨有足够相似题
        src_id = imported_q2
        v.call("POST", f"{ASSESS}/bank/{imported_q2}/confirm", auth=True, expect=200,
               json={"verified": True, "answerIndex": 1})
        gb = v.call("POST", f"{API}/variants/generate", auth=True, expect=200,
                    json={"questionId": src_id, "count": 3, "mode": "bank"}).json()
        assert gb["aiCount"] == 0, gb
        for it in gb.get("bankItems") or []:
            assert it["verified"] is True and it["bankQuestionId"] != src_id

        # 真实 DashScope AI 变式（独立审题模型交叉核验）
        ga = v.call("POST", f"{API}/variants/generate", auth=True, expect=200,
                    json={"questionId": src_id, "count": 2, "mode": "ai"}).json()
        assert ga.get("aiAvailable") is True, f"后端未启用真实 AI（aiAvailable={ga.get('aiAvailable')}）：{ga.get('warnings')}"
        avs = ga.get("aiVariants") or []
        assert ga.get("aiCount") == len(avs), f"aiCount 与列表长度不一致：{ga.get('aiCount')} vs {len(avs)}"
        for av in avs:
            assert av.get("verifyStatus") == "cross-checked", f"变式未经交叉核验：{av}"
            assert av.get("promotedBankId") is None, "未确认变式竟已写入题库"
            assert isinstance(av.get("options"), list) and 0 <= int(av.get("answerIndex", -1)) < len(av["options"])
        promoted = None
        deleted_second = None
        if avs:
            cf = v.call("POST", f"{API}/variants/{avs[0]['variantId']}/confirm", auth=True, expect=200,
                        json={"approved": True}).json()
            assert cf.get("promoted") is True and cf.get("bankQuestionId"), cf
            promoted_bank_id = cf["bankQuestionId"]
            p_ok = v.call("POST", f"{ASSESS}/practice", auth=True, expect=200,
                          json={"mode": "bank", "questionIds": [promoted_bank_id], "qtype": "single"}).json()
            assert p_ok["total"] == 1, p_ok
            promoted = True
        if len(avs) >= 2:
            d = v.call("POST", f"{API}/variants/{avs[1]['variantId']}/confirm", auth=True, expect=200,
                       json={"approved": False}).json()
            assert d.get("deleted") is True, d
            deleted_second = True
        v.metrics["variantsAi"] = {
            "bankTrackCount": gb.get("bankCount"), "bankTrackAiCount": gb.get("aiCount"),
            "aiAvailable": ga.get("aiAvailable"), "aiAcceptedAfterCrossCheck": ga.get("aiCount"),
            "warnings": ga.get("warnings"), "firstPromotedBankId": promoted_bank_id,
            "firstVariantStem": (avs[0]["stem"][:60] if avs else None),
        }
        return v.metrics["variantsAi"]
    v.check("P6c", "举一反三双轨：题库优先零 AI + 真模型生成/交叉核验/人工确认后晋升题库", t_variants_dual)

    # ---------- P6c 智能组卷与 A/B 平行卷 + 在线作答回流错题本 ----------
    def t_ab_papers():
        r = v.call("POST", f"{API}/papers/assemble", auth=True, expect=200, json={
            "title": "在线验收综合卷", "questionCount": 8, "totalScore": 100,
            "parallel": True, "category": "软件测试", "seed": 2026,
        }).json()
        assert r.get("parallel") is True and len(r.get("papers") or []) == 2
        pa, pb = r["papers"][0], r["papers"][1]
        assert pa["groupLabel"] == "A" and pb["groupLabel"] == "B"
        keys_a = {it["key"] for it in pa["items"]}
        keys_b = {it["key"] for it in pb["items"]}
        assert not (keys_a & keys_b), f"A/B 平行卷出现重题：{keys_a & keys_b}"
        assert pb.get("overlapWithPair") == 0
        assert abs(sum(it["score"] for it in pa["items"]) - 100.0) < 0.01

        g_no = v.call("GET", f"{API}/papers/{pa['paperId']}", auth=True, expect=200).json()
        assert "answerIndex" not in g_no["items"][0] and "analysis" not in g_no["items"][0]
        g_yes = v.call("GET", f"{API}/papers/{pa['paperId']}", params={"withAnswers": "true"}, auth=True, expect=200).json()
        h0 = v.call("GET", f"{API}/papers/{pa['paperId']}/print", params={"answers": 0}, auth=True, expect=200).text
        h1 = v.call("GET", f"{API}/papers/{pa['paperId']}/print", params={"answers": 1}, auth=True, expect=200).text
        assert "学生作答版" in h0 and "参考答案与详细解析" not in h0
        assert "参考答案与详细解析" in h1

        st = v.call("POST", f"{API}/papers/{pa['paperId']}/start", auth=True, expect=200).json()
        qs = st["questions"]
        assert len(qs) == 8 and all("answerIndex" not in q for q in qs)
        raw_order = g_yes["items"]
        answers = []
        for i, q in enumerate(qs):
            ref = raw_order[i]
            if ref["type"] in ("single", "judge"):
                ci = ref["answerIndex"]
                if i == 0:
                    ci = (ci + 1) % max(1, len(ref.get("options") or [0, 1]))
                answers.append({"questionId": q["id"], "choice": ci})
            elif ref["type"] == "multi":
                answers.append({"questionId": q["id"], "choices": ref.get("answerIndices") or [0, 1]})
            else:
                answers.append({"questionId": q["id"], "text": str(ref.get("answerText") or "略")})
        sub = v.call("POST", f"{API}/quizzes/{st['quizId']}/answers", auth=True, expect=200,
                     json={"answers": answers}).json()
        assert sub["total"] == 8 and sub.get("totalPoints") == 100.0 and "earnedPoints" in sub
        wrongs = v.call("GET", f"{ASSESS}/wrong-questions", params={"origin": "paper", "limit": 50},
                        auth=True, expect=200).json()
        paper_wrongs = [x for x in wrongs["items"] if x.get("origin") == "paper"]
        assert len(paper_wrongs) >= 1, "答错试卷题目未回流错题本（origin=paper）"
        return {"paperAId": pa["paperId"], "paperBId": pb["paperId"], "overlapCount": len(keys_a & keys_b),
                "paperAStartAnswerHidden": True, "earnedPoints": sub.get("earnedPoints"),
                "totalPoints": sub.get("totalPoints"), "paperWrongItems": len(paper_wrongs)}
    v.check("P6c", "A/B 平行卷零重合 + 默认隐藏答案 + 打印版分离 + 作答按分值判分回流错题", t_ab_papers)

    # ---------- 可选：真实音频完整链路（转写 → 同源学习包 → 闪卡 → 机械审计 → 溯源 → 学伴沉淀） ----------
    if args.audio:
        apath = Path(args.audio)
        assert apath.is_file(), f"找不到音频文件：{apath.name}"

        def _run_audio():
            nonlocal real_lid
            lid = f"ls_verify_les_{uuid.uuid4().hex[:6]}"
            real_lid = lid
            au = v.upload(lid, "audio", apath)
            sp = Path(args.slides)
            slides_id = v.upload(lid, "slides", sp)["assetId"] if sp.is_file() else None
            body = {
                "lessonId": lid, "courseId": "crs_math_verify", "type": "align",
                "audioAssetId": au["assetId"], "slidesAssetId": slides_id,
                "title": args.title,
                "options": {"consentCloud": True, "audioRetention": "keep", "hotwords": ["洛必达", "导数", "极限", "无穷小"]},
            }
            job, sec = v.run_job(body, timeout_s=1200.0)
            res = job.get("result") or {}
            sents = res.get("sentences") or []
            pages = res.get("pages") or []
            assert len(sents) >= 5, f"真实转写句段过少：{len(sents)}"
            states = {}
            for s in sents:
                st = s.get("alignState") or "forward"
                states[st] = states.get(st, 0) + 1
            v.metrics["audioLesson"] = {
                "lessonId": lid, "durationMs": au.get("durationMs"), "jobElapsedS": sec,
                "sentenceCount": len(sents), "pageCount": len(pages),
                "alignStates": states,
                "firstSentence": (sents[0].get("text") or "")[:60],
            }
            return v.metrics["audioLesson"]
        v.check("链路", "真实音频 DashScope 云端 ASR 转写与课件时间轴对齐", _run_audio)

        def t_pack_flash_audit():
            assert real_lid, "缺少已转写课时"
            pk = v.call("POST", f"{API}/lessons/{real_lid}/learning-pack/sync", expect=200,
                        json={"withFlashcards": True, "flashcardTarget": 8}, timeout=900).json()
            assert pk.get("syncStatus", {}).get("allUpToDate") is True, pk.get("syncStatus")
            assert pk.get("brief", {}).get("upToDate") and pk.get("quiz", {}).get("upToDate")
            assert pk.get("notes", {}).get("upToDate") and pk.get("flashcards", {}).get("upToDate")
            cards = pk.get("cards") or []
            assert len(cards) >= 4, f"闪卡数量不足：{len(cards)}"
            result = v.call("GET", f"{API}/lessons/{real_lid}/result", expect=200).json()
            sents = result.get("sentences") or []
            sent_map = {s["id"]: str(s.get("text") or "") for s in sents}
            grounded_cards = 0
            import re as _re
            for c in cards:
                sid = c.get("sourceSentenceId")
                raw_q = str(c.get("sourceQuote") or "").strip()
                assert sid in sent_map, f"闪卡未绑定本课真实句 ID：sid={sid}"
                st_norm = _norm(sent_map[sid])
                segs = [_norm(x) for x in _re.split(r"…+|\.{3,}|\[\.\.\.\]", raw_q)]
                segs = [x for x in segs if len(x) >= 3]
                # 每一张卡的 sourceQuote 必须逐字出自它自己的 sourceSentenceId 原句（支持省略号分段摘录）
                if segs and all(seg in st_norm for seg in segs):
                    grounded_cards += 1
            assert grounded_cards == len(cards), f"存在 sourceQuote 非绑定原句的闪卡：{grounded_cards}/{len(cards)}"

            # 幂等再生成
            g2 = v.call("POST", f"{API}/lessons/{real_lid}/flashcards/generate", expect=200,
                        json={"target": 8}).json()
            assert g2.get("added") == 0, f"同指纹重复生成闪卡发生膨胀：{g2}"

            # 艾宾浩斯闪卡复习
            q0 = v.call("GET", f"{API}/review/today", expect=200).json()
            cid = cards[0]["cardId"]
            rv = v.call("POST", f"{API}/flashcards/{cid}/review", expect=200,
                        json={"rating": 3}).json()
            assert rv["reps"] == 1 and rv["isDue"] is False and rv["intervalDays"] >= 1, rv
            q1 = v.call("GET", f"{API}/review/today", expect=200).json()
            assert q1["completedToday"] == q0["completedToday"] + 1
            assert q1["flashcardDue"] == q0["flashcardDue"] - 1

            # 机械审计（真实大模型产物）
            au = v.call("GET", f"{API}/lessons/{real_lid}/audit", expect=200).json()
            arts = au.get("artifacts") or {}
            assert all(k in arts for k in ("brief", "quiz", "notes", "flashcards")), list(arts.keys())
            summ = au.get("summary") or {}
            md = v.call("GET", f"{API}/lessons/{real_lid}/audit/report.md", expect=200).text
            assert "机械审计报告" in md

            # 独立 CLI 脚本确定性退出码测试（正样本 0，张冠李戴负样本 2）
            with tempfile.TemporaryDirectory() as td:
                d = Path(td)
                src = d / "src.txt"
                src.write_text(
                    "VuGen 是 LoadRunner 的脚本录制工具，用于录制和编辑虚拟用户脚本。\n"
                    "参数化可以把写死的用户名替换成参数，避免所有虚拟用户使用同一账号。\n",
                    encoding="utf-8")
                okf = d / "ok.md"
                okf.write_text(
                    "- VuGen 是 LoadRunner 中用于录制虚拟用户脚本的工具。\n"
                    "- 参数化可以把固定的用户名替换为参数，避免虚拟用户共用同一账号。\n",
                    encoding="utf-8")
                badf = d / "bad.md"
                badf.write_text(
                    "- 本节课讲解 JMeter 的 Java 线程组压测原理，与录制完全无关的内容层出不穷。\n",
                    encoding="utf-8")
                env = dict(os.environ, PYTHONUTF8="1")
                env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
                p_ok = subprocess.run([sys.executable, str(ROOT / "tools" / "audit_note.py"),
                                       "--file", str(okf), "--source", str(src), "--strict", "--json"],
                                      capture_output=True, text=True, encoding="utf-8", env=env)
                p_bad = subprocess.run([sys.executable, str(ROOT / "tools" / "audit_note.py"),
                                        "--file", str(badf), "--source", str(src), "--strict", "--json"],
                                       capture_output=True, text=True, encoding="utf-8", env=env)
                assert p_ok.returncode == 0, f"正样本 CLI 审计误报：{p_ok.stdout[:400]} {p_ok.stderr[:300]}"
                rep_ok = json.loads(p_ok.stdout[p_ok.stdout.index("{"):])
                assert rep_ok["passed"] is True and rep_ok["summary"]["errors"] == 0, rep_ok
                assert p_bad.returncode == 2, f"负样本（JMeter 污染）未被 CLI 拦截：rc={p_bad.returncode}"
                rep_bad = json.loads(p_bad.stdout[p_bad.stdout.index("{"):])
                assert rep_bad["passed"] is False and rep_bad["summary"]["errors"] >= 1, rep_bad

            v.metrics["packFlashAudit"] = {
                "materialHash": pk.get("materialHash"),
                "allUpToDate": pk.get("syncStatus", {}).get("allUpToDate"),
                "cardCount": len(cards), "cardsWithRealQuote": grounded_cards,
                "flashcardRepeatAdded": g2.get("added"),
                "cardIntervalAfterRating3": rv["intervalDays"],
                "todayCompletedDelta": q1["completedToday"] - q0["completedToday"],
                "auditPassed": au.get("passed"), "auditSummary": summ,
                "cliOkExitCode": p_ok.returncode, "cliTamperedExitCode": p_bad.returncode,
                "cliTamperedErrorCount": rep_bad["summary"]["errors"],
            }
            return v.metrics["packFlashAudit"]
        v.check("P3/P4", "同源学习包四件套同步、闪卡原句绑定、艾宾浩斯复习与机械审计/CLI", t_pack_flash_audit)

        def t_wrong_trace_and_notes():
            nonlocal real_quiz_wrong_ids
            assert real_lid, "缺少已转写课时"
            # 1) 学伴真实问答两轮 → 持久化历史 → 沉淀为笔记 → 存我的资料（私有资源，不重复堆副本）
            c1 = v.call("POST", f"{API}/lessons/{real_lid}/chat", auth=True, expect=200,
                        json={"question": "请结合本节课内容，用一句话说明这节课第一个核心概念的适用条件。"}).json()
            assert c1.get("answer") and c1.get("historyPersisted") is True, list(c1.keys())
            c2 = v.call("POST", f"{API}/lessons/{real_lid}/chat", auth=True, expect=200,
                        json={"question": "它最常见的使用误区是什么？"}).json()
            assert c2.get("answer")
            h = v.call("GET", f"{API}/lessons/{real_lid}/chat/history", auth=True, expect=200).json()
            assert h["count"] == 4, f"对话历史未正确持久化：{h['count']}"
            nc = v.call("POST", f"{API}/lessons/{real_lid}/chat/save-note", auth=True, expect=201,
                        json={"title": "在线验收·学伴问答沉淀"}).json()
            nid = nc["noteId"]
            assert "Q1：" in nc["contentMd"]
            p1 = v.call("POST", f"{API}/notes/{nid}/publish", auth=True, expect=200,
                        json={"publishPublic": False}).json()
            p2 = v.call("POST", f"{API}/notes/{nid}/publish", auth=True, expect=200,
                        json={"publishPublic": False}).json()
            assert p1["resource"]["status"] == "private" and p1["resourceId"] == p2["resourceId"]
            # 越权隔离：另一个账号读这篇笔记应被拒绝（403/404）
            r_cross = v.client.get(f"{v.base}{API}/notes/{nid}",
                                   headers={"Authorization": f"Bearer {accounts['otherToken']}"})
            assert r_cross.status_code in (403, 404), f"跨用户读取他人笔记未被拦截：{r_cross.status_code}"

            # 2) 课时 AI 速览返回的随堂自测（autoQuiz 已绑定 sentenceId）故意答错 → 错题携带课堂原句与时间戳 → 一键复盘笔记（幂等）
            br = v.call("GET", f"{API}/lessons/{real_lid}/brief", auth=True, expect=200, timeout=180).json()
            qz = br.get("autoQuiz") or {}
            qlist = qz.get("questions") or []
            assert qz.get("quizId") and qlist, f"brief 未返回可用随堂自测：{list(br.keys())}"
            ans = []
            for q in qlist:
                opts = q.get("options") or []
                if opts and q.get("type", "single") == "single":
                    ai = q.get("answerIndex", 0)
                    wrong_c = (ai + 1) % len(opts)
                    ans.append({"questionId": q["id"], "choice": wrong_c})
            if not ans:
                return {"chatNoteId": nid, "resourceId": p1["resourceId"], "quizSkippedReason": "本课自测无单选题"}
            s = v.call("POST", f"{API}/quizzes/{qz['quizId']}/answers", auth=True, expect=200,
                       json={"answers": ans}, timeout=300).json()
            real_quiz_wrong_ids = [it["wrongId"] for it in s["perQuestion"] if it.get("wrongId")]
            assert real_quiz_wrong_ids, f"故意答错未生成错题：{s}"
            wid = real_quiz_wrong_ids[0]
            tr = v.call("GET", f"{ASSESS}/wrong-questions/{wid}/source", auth=True, expect=200).json()
            assert tr.get("hasSource") is True and tr.get("text") and "seekMs=" in (tr.get("lessonUrl") or ""), tr
            nw1 = v.call("POST", f"{API}/notes/from-wrong/{wid}", auth=True, expect=200,
                         json={"aiTip": False}).json()
            nw2 = v.call("POST", f"{API}/notes/from-wrong/{wid}", auth=True, expect=200,
                         json={"aiTip": False}).json()
            assert nw1["noteId"] == nw2["noteId"] and nw2.get("updatedExisting") is True
            assert "课堂" in nw1["contentMd"] or "出处" in nw1["contentMd"]
            v.metrics["traceAndNotes"] = {
                "chatAnswerPreview": c1["answer"][:80],
                "chatNoteId": nid, "privateResourceId": p1["resourceId"],
                "privateRePublishSameResource": p1["resourceId"] == p2["resourceId"],
                "crossUserReadStatus": r_cross.status_code,
                "wrongFromLessonCount": len(real_quiz_wrong_ids),
                "traceStartMs": tr.get("startMs"), "tracePageNo": tr.get("pageNo"),
                "traceQuotePreview": (tr.get("text") or "")[:60],
                "traceLessonUrlHasSeekMs": "seekMs=" in (tr.get("lessonUrl") or ""),
                "wrongNoteId": nw1["noteId"], "wrongNoteIdempotent": True,
                "quizProvider": qz.get("provider"),
            }
            return v.metrics["traceAndNotes"]
        v.check("P5/P6b", "学伴持久化与沉淀笔记、错题课堂原句溯源、越权隔离与复盘幂等", t_wrong_trace_and_notes)

    # ---------- 汇总输出 ----------
    passed = sum(1 for c in v.checks if c["ok"])
    failed = len(v.checks) - passed
    summary = {
        "base": v.base,
        "checkedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "passed": passed,
        "failed": failed,
        "total": len(v.checks),
        "metrics": v.metrics,
        "checks": v.checks,
    }
    out_path = Path(args.json_out) if args.json_out else (ROOT / ".tmp" / f"online-verify-{int(time.time())}.json")
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n汇总：{passed}/{len(v.checks)} 通过，{failed} 失败。结果已写入 {out_path.name}")
    except OSError as e:
        print(f"\n汇总：{passed}/{len(v.checks)} 通过，{failed} 失败（写 JSON 失败：{e}）")
    v.close()
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
