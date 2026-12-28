#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""课镜 ClassLens 独立机械审计 CLI（借鉴 lecture-to-notes 的 audit_note.py 思路，独立实现）。

不调用任何大模型，只用确定性机械规则检查笔记/速览/题目是否有课堂证据支撑、
是否混入材料外的工具或实体（如把 LoadRunner 写成 JMeter）、引用编号是否真实存在。

用法：
  # 1) 审计课镜数据库中某节课的四件套（速览/自测/逐页笔记/闪卡），输出 JSON
  python tools/audit_note.py --lesson-id ls_xxx

  # 2) 审计任意导出的 Markdown 笔记，指定源材料文本（转写或 OCR 文本）
  python tools/audit_note.py --file 导出笔记.md --source 课堂转写.txt

  # 3) 以 Markdown 报告形式落盘，并带退出码（有 error 时退出码为 2，便于 CI 质量门禁）
  python tools/audit_note.py --lesson-id ls_xxx --out audit.md --strict
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from server import audit_lib, config, storage  # noqa: E402


def _to_markdown(rep: dict) -> str:
    lines = [
        "# 课镜 ClassLens 机械审计报告",
        "",
        f"- 规则版本：`{rep.get('rulesVersion', '')}`（纯机械规则，零大模型调用）",
        f"- 审计时间：{rep.get('checkedAt', '')}",
        f"- 结论：**{'通过' if rep.get('passed') else '存在错误项'}**",
    ]
    if rep.get("lessonId"):
        lines.append(f"- 课时：`{rep['lessonId']}`（{rep.get('title', '')}）")
        lines.append(f"- 材料指纹：`{rep.get('materialHash', '')}`")
    s = rep.get("summary") or {}
    cov = s.get("evidenceCoverageRate", 0.0)
    lines.append(f"- 证据覆盖率：{cov:.1%}（{s.get('citedItems', 0)}/{s.get('totalItems', 0)}）；"
                 f"错误 {s.get('errors', 0)} 项，警告 {s.get('warnings', 0)} 项")
    lines.extend(["", "## 问题清单", ""])
    issues = rep.get("issues") or []
    if not issues:
        lines.append("未发现问题。")
    for it in issues:
        lines.append(f"- [{it['severity'].upper()}] {it['artifact']} / {it['rule']}：{it['message']}"
                     + (f"（摘录：{it['evidence']}）" if it.get("evidence") else ""))
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="课镜 ClassLens 独立笔记/学习资产机械审计工具")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--lesson-id", help="审计指定课时的 AI 速览/自测/逐页笔记/闪卡（读取本地 SQLite）")
    src.add_argument("--file", help="审计本地 Markdown 笔记文件路径")
    ap.add_argument("--source", help="配合 --file 使用：课堂源材料文本文件路径（.txt/.md）")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    ap.add_argument("--out", help="将 Markdown 报告写入指定文件路径")
    ap.add_argument("--strict", action="store_true", help="只要存在机械审计错误（errors>0）即返回非零退出码 2")
    args = ap.parse_args(argv)

    if args.lesson_id:
        storage.init_db()
        with storage.db() as conn:
            try:
                rep = audit_lib.audit_lesson(conn, args.lesson_id)
            except LookupError as e:
                print(f"审计失败：{e}", file=sys.stderr)
                return 3
    else:
        p = Path(args.file)
        if not p.exists():
            print(f"找不到笔记文件：{p}", file=sys.stderr)
            return 3
        text = p.read_text(encoding="utf-8")
        if args.source:
            sp = Path(args.source)
            if not sp.exists():
                print(f"找不到源材料文件：{sp}", file=sys.stderr)
                return 3
            source_text = sp.read_text(encoding="utf-8")
        else:
            # 未显式给源材料时，尝试同目录同名 .source.txt
            cand = p.with_suffix(".source.txt")
            source_text = cand.read_text(encoding="utf-8") if cand.exists() else ""
            if not source_text:
                print("提示：未提供 --source，将仅检查显式引用标记格式（建议提供课堂源材料文本）。", file=sys.stderr)
        rep = audit_lib.audit_markdown_text(text, source_text, label=p.name)

    if args.out:
        Path(args.out).write_text(_to_markdown(rep), encoding="utf-8")
    if args.json or not args.out:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    if args.strict and not rep.get("passed"):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
