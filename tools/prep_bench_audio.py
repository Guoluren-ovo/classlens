"""把任意媒体（m4a/mp4/mp3…）转成横测投放 wav：16kHz 单声道 PCM。

用 PyAV 解码（.venv 自带 av），不依赖 ffmpeg CLI。可截取片段：
    .venv/Scripts/python.exe tools/prep_bench_audio.py --in tools/fixtures/bench/x.m4a \
        --out tools/fixtures/bench/x-12min.wav --start 0 --dur 720
"""
from __future__ import annotations

import argparse
import wave
from pathlib import Path

import av
import numpy as np


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", dest="dst", required=True)
    ap.add_argument("--start", type=float, default=0.0, help="起点秒")
    ap.add_argument("--dur", type=float, default=None, help="截取秒数（缺省到结尾）")
    ap.add_argument("--rate", type=int, default=16000)
    a = ap.parse_args()

    container = av.open(a.src)
    stream = container.streams.audio[0]
    resampler = av.AudioResampler(format="s16", layout="mono", rate=a.rate)
    end = a.start + a.dur if a.dur else None
    if a.start > 0:
        container.seek(int(a.start / stream.time_base), stream=stream)

    chunks: list[np.ndarray] = []
    total = 0.0
    for frame in container.decode(stream):
        t = float(frame.pts * stream.time_base) if frame.pts is not None else total
        if t < a.start - 0.05:
            continue
        for rf in resampler.resample(frame):
            arr = rf.to_ndarray().reshape(-1)
            if end is not None:
                keep = int((end - max(t, a.start)) * a.rate)
                if keep <= 0:
                    break
                arr = arr[:keep]
            chunks.append(arr)
            total += len(arr) / a.rate
        if end is not None and total >= (end - a.start) - 0.05:
            break
    container.close()

    pcm = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.int16)
    dst = Path(a.dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(dst), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(a.rate)
        w.writeframes(pcm.tobytes())
    print(f"ok {dst} dur={len(pcm)/a.rate:.1f}s rate={a.rate} mono s16")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())