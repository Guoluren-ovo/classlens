# -*- coding: utf-8 -*-
"""从 sample_slides.txt 生成 sample_slides.pptx（3 页中文课件，在线 e2e 用）。

运行（用服务端 venv 的 python-pptx）：
  classlens/.venv/Scripts/python.exe tools/fixtures/make_slides_pptx.py

页文本直接抄 sample_slides.txt 的三段（--- 分隔）：首行为标题，其余为正文。
服务端 server/slides.py 用 python-pptx 逐页抽文本（标题+正文），3 页对齐。
"""
from pathlib import Path

from pptx import Presentation

HERE = Path(__file__).resolve().parent


def main() -> None:
    txt = (HERE / "sample_slides.txt").read_text(encoding="utf-8")
    chunks = [c.strip() for c in txt.split("---") if c.strip()]
    assert len(chunks) == 3, f"期望 3 段课件文本，实际 {len(chunks)}"
    prs = Presentation()
    for chunk in chunks:
        lines = chunk.splitlines()
        title = lines[0].strip()
        body = "\n".join(lines[1:]).strip()
        slide = prs.slides.add_slide(prs.slide_layouts[1])  # Title and Content
        slide.shapes.title.text = title
        slide.placeholders[1].text = body
    out = HERE / "sample_slides.pptx"
    prs.save(out)
    print(f"wrote {out} ({len(chunks)} slides, {out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
