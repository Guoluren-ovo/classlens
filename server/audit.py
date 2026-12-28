# -*- coding: utf-8 -*-
"""机械审计 API：对课时速览 / 自测 / 逐页笔记 / 闪卡做确定性证据核查，并支持导出审计报告。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import PlainTextResponse

from . import audit_lib, storage

router = APIRouter(prefix="/api/v1/lessons", tags=["audit"])


def _run_audit(lesson_id: str) -> dict:
    with storage.db() as conn:
        try:
            return audit_lib.audit_lesson(conn, lesson_id)
        except LookupError as e:
            msg = str(e)
            code = "LESSON_NOT_FOUND" if "不存在" in msg and "课堂材料" not in msg else "RESULT_NOT_FOUND"
            raise HTTPException(status_code=404, detail={"code": code, "message": msg})


@router.get("/{lessonId}/audit")
def get_lesson_audit(lessonId: str):
    return _run_audit(lessonId)


@router.get("/{lessonId}/audit/report.md")
def download_lesson_audit_markdown(lessonId: str):
    rep = _run_audit(lessonId)
    lines = [
        f"# 课堂笔记与学习资产机械审计报告",
        "",
        f"- 课时：`{rep['lessonId']}`（{rep['title']}）",
        f"- 审计规则版本：`{rep['rulesVersion']}`（纯机械规则，不调用大模型）",
        f"- 审计时间：{rep['checkedAt']}",
        f"- 材料指纹（materialHash）：`{rep['materialHash']}`",
        f"- 结论：**{'通过（无实体张冠李戴/伪造引用错误）' if rep['passed'] else '未通过（存在需修正的错误项）'}**",
        f"- 证据覆盖率：{rep['summary']['evidenceCoverageRate']:.1%}（{rep['summary']['citedItems']}/{rep['summary']['totalItems']}）"
        f"；错误 {rep['summary']['errors']} 项，提示 {rep['summary']['warnings']} 项",
        "",
        "## 分项核查",
        "",
        "| 学习产物 | 是否存在 | 检查条数 | 有课堂证据条数 |",
        "| --- | --- | --- | --- |",
    ]
    label = {"brief": "AI 速览", "quiz": "随堂自测", "notes": "逐页笔记", "flashcards": "知识闪卡"}
    for k, zh in label.items():
        a = rep["artifacts"][k]
        lines.append(f"| {zh} | {'是' if a['present'] else '否'} | {a['checkedItems']} | {a['citedItems']} |")
    lines.extend(["", "## 问题与提示明细", ""])
    if not rep["issues"]:
        lines.append("未发现问题。")
    else:
        for it in rep["issues"]:
            lines.append(f"- [{it['severity'].upper()}] {it['artifact']} / {it['rule']}：{it['message']}"
                         + (f"（出处/摘录：{it['evidence']}）" if it.get("evidence") else ""))
    content = "\n".join(lines) + "\n"
    return PlainTextResponse(
        content=content,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="classlens_audit_{lessonId}.md"'},
    )
