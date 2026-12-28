"""横测草稿校对辅助：从 asr_benchmark JSON 生成 gold 草稿＋逐句对照表。

用法（横测跑完后）：
    .venv/Scripts/python.exe tools/bench_draft_review.py \
        --json docs/reports/2026-12-21-asr-benchmark-songhao.json \
        --stem songhao-lhopital-12min

产出（与音频同目录，bench 目录不入 git）：
- <stem>.gold.draft.txt：cloud/on 逐句纯文本（路线3草稿，人工校对后改名 <stem>.gold.txt）
- <stem>.review.md：逐句 [时间] cloud vs funasr 对照（difflib 标差异）＋热词出现次数 off/on
"""
from __future__ import annotations

import argparse
import difflib
import json
from pathlib import Path

HOTWORDS = ["洛必达", "去心邻域", "等价无穷小", "泰勒展开", "夹逼准则", "无穷小", "邻域", "导数", "微积分", "极限"]


def ts(ms: float) -> str:
    s = int(ms // 1000)
    return f"{s//60:02d}:{s%60:02d}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", required=True)
    ap.add_argument("--stem", required=True)
    ap.add_argument("--bench-dir", default="tools/fixtures/bench")
    a = ap.parse_args()

    data = json.loads(Path(a.json).read_text(encoding="utf-8"))
    rows = [r for r in data["rows"] if r.get("audio") == f"{a.stem}.wav"]
    runs = {(r["provider"], r["hotword_variant"] == "on"): r for r in rows}

    cloud = runs.get(("cloud", True)) or runs.get(("cloud", False))
    fun = runs.get(("funasr", True)) or runs.get(("funasr", False))
    if not cloud:
        print("no cloud run found"); return 1

    out = Path(a.bench_dir)
    cs = cloud.get("sentences", [])
    fs = fun.get("sentences", []) if fun else []
    draft = "\n".join(s.get("text", "") for s in cs)
    (out / f"{a.stem}.gold.draft.txt").write_text(draft + "\n", encoding="utf-8")

    lines = [f"# {a.stem} 校对辅助（cloud/on 为草稿基准，funasr/on 对照）",
             "", "校对法：按时间戳听音频，改 cloud 草稿；两轨一致处可信度高，差异处重点听。",
             "校完后把 gold.draft.txt 改名为 <stem>.gold.txt 重跑横测出 CER。", "",
             "| # | 时间 | cloud/on | funasr/on | 差异 |", "|---|---|---|---|---|"]
    ndiff = 0
    for i, s in enumerate(cs):
        ct = s.get("text", "")
        ft = fs[i].get("text", "") if i < len(fs) else ""
        same = ct == ft
        if not same:
            ndiff += 1
        mark = "" if same else "⚠️"
        lines.append(f"| {i+1} | {ts(s.get('start_ms', 0))} | {ct} | {ft} | {mark} |")
    lines += ["", f"共 {len(cs)} 句，两轨文本不一致 {ndiff} 句（重点校对）。", "",
              "## 热词出现次数（无 gold 时的替代观察；正式收益以校对后 CER 为准）", "",
              "| 热词 | funasr off | funasr on | cloud off | cloud on |", "|---|---|---|---|---|"]
    for w in HOTWORDS:
        row = [w]
        for key in [("funasr", False), ("funasr", True), ("cloud", False), ("cloud", True)]:
            r = runs.get(key)
            row.append(str(r["hyp_text"].count(w)) if r else "—")
        lines.append("| " + " | ".join(row) + " |")
    (out / f"{a.stem}.review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"ok draft={len(cs)}句 diff={ndiff} -> {out/a.stem}.gold.draft.txt / .review.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
