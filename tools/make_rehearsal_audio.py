# -*- coding: utf-8 -*-
"""把短 TTS 样本拼接成 ≥10 分钟的演练音频（仅用于耗时/链路演练，不作 CER 闸门素材）。

用法：.venv/Scripts/python.exe tools/make_rehearsal_audio.py [--target-s 610]
输出：tools/fixtures/tts_lecture_rehearsal.wav（被 .gitignore 的 tools/fixtures/*.wav 忽略）
"""
from __future__ import annotations

import argparse
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(ROOT / "tools" / "fixtures" / "tts_speech.wav"))
    ap.add_argument("--out", default=str(ROOT / "tools" / "fixtures" / "tts_lecture_rehearsal.wav"))
    ap.add_argument("--target-s", type=float, default=610.0)
    a = ap.parse_args()
    with wave.open(a.src, "rb") as w:
        params = w.getparams()
        frames = w.readframes(w.getnframes())
        unit_s = w.getnframes() / w.getframerate()
    n = max(1, int(a.target_s / unit_s + 0.5))
    with wave.open(a.out, "wb") as o:
        o.setparams(params)
        o.writeframes(frames * n)
    dur = n * unit_s
    print(f"REHEARSAL_WAV {a.out} repeats={n} duration_s={dur:.1f} "
          f"rate={params.framerate} ch={params.nchannels} width={params.sampwidth}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())