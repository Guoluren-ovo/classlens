# -*- coding: utf-8 -*-
"""funasr_worker 句级时间戳回归测试（在 asr-venv 里跑，不需要真模型/真音频）。

跑法（workdir=classlens）：
    asr-venv\\Scripts\\python.exe tools\\test_funasr_worker.py

背景（12/21 横测抓出）：funasr 无 sentence_info 时走兜底切句，字级 timestamp 只覆盖
发音字符（isalnum），标点/空白没有 ts。旧实现按位置 zip 让标点挤占槽位，尾部整段
start/end=0。本测试用假模型构造「标点挤占」场景，验证对齐修复与 _repair_spans 安全网。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

from funasr_worker import _repair_spans, _transcribe  # noqa: E402


class FakeModel:
    def __init__(self, item):
        self._item = item

    def generate(self, **kw):
        return [self._item]


def _ts_for(text: str, step: int = 200):
    """只为 isalnum 字符造时间戳，模拟 funasr 真实行为。"""
    ts, t = [], 100
    for ch in text:
        if ch.isalnum():
            ts.append([t, t + step])
            t += step + 20
    return ts


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    return cond


def main() -> int:
    ok = True
    # 1) 兜底切句：标点挤占场景（旧实现尾部归零）
    text = "同学们好，今天我们讲洛必达法则。去心邻域内可导是关键！注意分母趋于零。"
    item = {"text": text, "timestamp": _ts_for(text)}
    out = _transcribe(FakeModel(item), str(ROOT / "tools" / "fixtures" / "tts_speech.wav"), [])
    ss = out["sentences"]
    ok &= check("fallback: 有句", len(ss) >= 3)
    ok &= check("fallback: 全部 end>start", all(s["end_ms"] > s["start_ms"] for s in ss))
    ok &= check("fallback: start 单调", all(a["start_ms"] <= b["start_ms"] for a, b in zip(ss, ss[1:])))
    ok &= check("fallback: 末句 end 接近音频尾", ss[-1]["end_ms"] >= _ts_for(text)[-1][1] - 1)
    ok &= check("fallback: 无 0 时间戳", all(s["start_ms"] > 0 for s in ss))

    # 2) sentence_info 路径末句 end=0 → _repair_spans 用音频时长补全
    si = [
        {"text": "第一句。", "start": 100, "end": 2000, "timestamp": [[100, 2000]]},
        {"text": "第二句。", "start": 2100, "end": 0, "timestamp": [[2100, 0]]},
    ]
    out2 = _transcribe(FakeModel({"text": "第一句。第二句。", "timestamp": [], "sentence_info": si}),
                       str(ROOT / "tools" / "fixtures" / "tts_speech.wav"), [])
    ss2 = out2["sentences"]
    ok &= check("repair: 末句 end 被补全", ss2[-1]["end_ms"] > ss2[-1]["start_ms"])
    ok &= check("repair: meta.ts_repaired 披露", out2["meta"].get("ts_repaired", 0) >= 1)

    # 3) _repair_spans 直接调用：乱序 start 被钳到单调
    raw = [{"text": "a", "start_ms": 500, "end_ms": 900},
           {"text": "b", "start_ms": 300, "end_ms": 300}]
    n = _repair_spans(raw, str(ROOT / "tools" / "fixtures" / "tts_speech.wav"))
    ok &= check("repair: start 单调化", raw[1]["start_ms"] >= raw[0]["start_ms"])
    ok &= check("repair: end>start", raw[1]["end_ms"] > raw[1]["start_ms"])
    ok &= check("repair: 计数>0", n >= 1)

    print("ALL_OK" if ok else "HAS_FAILURE")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())