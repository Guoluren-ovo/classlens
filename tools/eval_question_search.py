# -*- coding: utf-8 -*-
"""AI 搜题准确率评测脚本（确定性、可重复）。

口径（写进 docs/reports 与页面文案）：
1) 已校验客观题 160 道（单选/判断）：原题干 / 轻度扰动题干 / 题干+选项 → `status=verified`，
   返回答案与题库源答案 100% 一致；
2) 已校验参考答案题 28 道（填空/简答/综合）：原题干 → `status=reference`，参考答案与源 answerText 一致；
3) 待校验题 84 道（原文档无答案）：原题干 → `status=unverified` 且 standardAnswer 为空（不冒充答案）；
4) 题库外无关问题：`status != verified/reference`（not_found 或 ambiguous），不得编造已校验答案。

运行：
  set CLASSLENS_DATA_DIR=.tmp\\eval_qb  &  python tools\\eval_question_search.py
默认使用临时数据目录 + AI_PROVIDER=mock，不污染真实数据；只测题库检索与答案约束（AI 讲解文案不参与准确率）。
"""
from __future__ import annotations

import json
import os
import random
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("AI_PROVIDER", "mock")
os.environ.setdefault("CLASSLENS_DATA_DIR", tempfile.mkdtemp(prefix="classlens_eval_qb_", dir=str(ROOT / ".tmp")))

from fastapi.testclient import TestClient  # noqa: E402
from server import storage  # noqa: E402
from server.app import app  # noqa: E402

SEED = json.loads((ROOT / "server" / "question_bank_seed.json").read_text(encoding="utf-8"))
NOISE = [
    "量子力学里的薛定谔猫和相对论有什么关系？",
    "请分析唐诗静夜思的艺术手法与思乡情感。",
    "如何在家制作番茄牛腩煲才更软烂入味？",
    "2026 年世界杯足球赛的举办城市有哪些？",
    "请证明黎曼猜想并给出完整过程。",
    "植物光合作用中叶绿体如何吸收光能？",
    "股票市场的市盈率指标如何计算？",
    "请写一段 Java 快速排序代码并分析复杂度。",
    "猫为什么喜欢钻纸箱？",
    "如何提高 100 米短跑成绩？",
]


def answer_letter(q: dict) -> str:
    opts = q.get("options") or []
    idx = q.get("answerIndex")
    if not isinstance(idx, int) or not (0 <= idx < len(opts)):
        return ""
    if q["type"] == "judge":
        return opts[idx]
    return "ABCD"[idx]


def perturb(q: dict, kind: str) -> str:
    stem = q["stem"]
    if kind == "strip":
        return stem.replace("（ ）", "").replace("（  ）", "").replace("？", "?").strip()
    if kind == "prefix":
        return f"第{q.get('sourceNo') or 1}题：{stem}（请选择正确答案）"
    if kind == "with_options":
        opts = q.get("options") or []
        return stem + " " + " ".join(f"{'ABCD'[i]}. {o}" for i, o in enumerate(opts))
    return stem


def main() -> int:
    storage.init_db()
    c = TestClient(app)
    report = {}
    failures = []

    verified_obj = [q for q in SEED if q.get("verified") and q["type"] in ("single", "judge")]
    verified_ref = [q for q in SEED if q.get("verified") and q["type"] in ("fill", "short", "comprehensive")]
    pending = [q for q in SEED if not q.get("verified")]

    # 1) 已校验客观题：三种查询形态都要 verified 且答案一致
    obj_total = obj_pass = 0
    for q in verified_obj:
        expected_letter = answer_letter(q)
        for kind in ("exact", "strip", "prefix", "with_options"):
            obj_total += 1
            query = perturb(q, kind)
            r = c.post("/api/v1/assessment/search", json={"query": query})
            d = r.json()
            ans = d.get("standardAnswer") or ""
            ok = (d.get("status") == "verified" and d.get("matched") is True
                  and d.get("question", {}).get("id") == q["id"]
                  and isinstance(ans, str) and (ans.startswith(expected_letter + "．") or ans == expected_letter)
                  and d.get("question", {}).get("answerIndex") == q.get("answerIndex"))
            if ok:
                obj_pass += 1
            else:
                failures.append({"kind": kind, "id": q["id"], "query": query[:60],
                                 "got": [d.get("status"), d.get("standardAnswer"),
                                         (d.get("question") or {}).get("id")],
                                 "expected": [expected_letter, q["id"]]})
    report["verifiedObjective"] = {"total": obj_total, "passed": obj_pass,
                                   "accuracy": round(obj_pass / obj_total * 100, 2) if obj_total else 100.0}

    # 2) 已校验参考答案题：原题干 → reference，参考答案一致
    ref_total = ref_pass = 0
    for q in verified_ref:
        ref_total += 1
        r = c.post("/api/v1/assessment/search", json={"query": q["stem"]})
        d = r.json()
        ref_ans = d.get("referenceAnswer") or ""
        expected = (q.get("answerText") or "")
        ok = (d.get("status") == "reference" and d.get("standardAnswer") is None
              and (d.get("question") or {}).get("id") == q["id"]
              and (ref_ans == expected or ref_ans == (q.get("options") or [""])[q.get("answerIndex") or 0]))
        if ok:
            ref_pass += 1
        else:
            failures.append({"kind": "reference", "id": q["id"], "query": q["stem"][:60],
                             "got": [d.get("status"), (d.get("question") or {}).get("id"), len(ref_ans)],
                             "expected": [q["id"], len(expected)]})
    report["verifiedReference"] = {"total": ref_total, "passed": ref_pass,
                                   "accuracy": round(ref_pass / ref_total * 100, 2) if ref_total else 100.0}

    # 3) 待校验题：unverified 且无标准答案
    pend_total = pend_pass = 0
    for q in pending:
        pend_total += 1
        r = c.post("/api/v1/assessment/search", json={"query": q["stem"]})
        d = r.json()
        ok = (d.get("status") == "unverified" and d.get("standardAnswer") is None
              and d.get("referenceAnswer") is None
              and (d.get("question") or {}).get("id") == q["id"])
        if ok:
            pend_pass += 1
        else:
            failures.append({"kind": "pending", "id": q["id"], "query": q["stem"][:60],
                             "got": [d.get("status"), d.get("standardAnswer"),
                                     (d.get("question") or {}).get("id")]})
    report["pendingNoAnswer"] = {"total": pend_total, "passed": pend_pass,
                                 "accuracy": round(pend_pass / pend_total * 100, 2) if pend_total else 100.0}

    # 4) 无关问题：不得给 verified/reference/unverified 答案
    noise_pass = 0
    noise_details = []
    for nq in NOISE:
        r = c.post("/api/v1/assessment/search", json={"query": nq})
        d = r.json()
        ok = d.get("status") in ("not_found", "ambiguous") and not d.get("standardAnswer") \
            and not d.get("referenceAnswer") and not d.get("question")
        if ok:
            noise_pass += 1
        else:
            failures.append({"kind": "noise", "query": nq[:50],
                             "got": [d.get("status"), (d.get("question") or {}).get("id")]})
        noise_details.append({"query": nq[:24], "status": d.get("status"), "ok": ok})
    report["outOfBank"] = {"total": len(NOISE), "passed": noise_pass,
                           "rejectionRate": round(noise_pass / len(NOISE) * 100, 2) if NOISE else 100.0,
                           "details": noise_details}

    # 5) 全题库互查：每道已校验题原题干不得命中别的题
    mismatch = 0
    for q in verified_obj + pending:
        r = c.post("/api/v1/assessment/search", json={"query": q["stem"]})
        d = r.json()
        qid = (d.get("question") or {}).get("id")
        if qid and qid != q["id"]:
            mismatch += 1
            failures.append({"kind": "wrong-id", "id": q["id"], "got": qid, "query": q["stem"][:50]})
    report["idMismatch"] = mismatch

    total_q = obj_total + ref_total + pend_total
    total_pass = obj_pass + ref_pass + pend_pass
    report["overall"] = {
        "bankSeed": len(SEED),
        "verifiedObjectiveQuestions": len(verified_obj),
        "verifiedReferenceQuestions": len(verified_ref),
        "pendingQuestions": len(pending),
        "standardAnswerChecks": total_q, "standardAnswerPassed": total_pass,
        "standardAnswerAccuracy": round(total_pass / total_q * 100, 2) if total_q else 100.0,
        "outOfBankRejectionRate": report["outOfBank"]["rejectionRate"],
        "failures": failures[:30], "failureCount": len(failures),
    }
    out_path = ROOT / ".tmp" / "eval_question_search_report.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["overall"], ensure_ascii=False, indent=2))
    print("report ->", out_path)
    ok_all = (obj_pass == obj_total and ref_pass == ref_total and pend_pass == pend_total
              and noise_pass == len(NOISE) and mismatch == 0)
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())