# -*- coding: utf-8 -*-
"""ASR 双轨横测骨架（12/21 正式横测用；真实音频与 gold 文本届时提供）。

同一段音频分别跑 cloud / funasr（可加 mock 作基线），输出：
  - CER（字错误率，对 gold 文本做字符级编辑距离；无 gold 时只出转写与耗时）
  - 耗时（秒）与实时率 RTF
  - 成本估算（cloud 按音频时长×单价系数估算，单价待商务确认；本地路线=0）
结果 JSON 留痕 docs/reports/。任一路线未就绪只记录错误，不中断其他路线。

用法（工作目录 classlens/）：
    .venv/Scripts/python.exe scripts/asr_bench.py --audio path.wav [--gold gold.txt]
        [--providers cloud,funasr,mock] [--hotwords 洛必达,去心邻域] [--out out.json]

注意：cloud 需要用户在 classlens/.env 填 ASR_API_KEY（本脚本不读取/打印明文 key）；
funasr 需要 asr-venv 就绪且 MODELSCOPE_CACHE 指向工作区缓存（worker 内部已处理）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

CLASSLENS_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLASSLENS_ROOT))

from server import config  # noqa: E402
from server.asr import ASRError, get_asr  # noqa: E402
from server.slides import audio_duration_ms  # noqa: E402

# cloud 成本估算系数（元/秒音频）：占位值，正式横测前按百炼当期定价校准。
CLOUD_COST_PER_SEC_ESTIMATE = 0.00008


def normalize(text: str) -> str:
    """CER 口径：去空白与标点，仅保留内容字符（中英数）。"""
    return re.sub(r"[\s，。！？；：、,.!?;:（）()\"'“”‘’·…—-]+", "", text)


def edit_distance(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(pred_text: str, gold_text: str) -> float | None:
    gold = normalize(gold_text)
    if not gold:
        return None
    return round(edit_distance(normalize(pred_text), gold) / len(gold), 4)


def bench_one(provider: str, audio: Path, hotwords: list[str],
              gold_text: str | None) -> dict:
    duration_ms = audio_duration_ms(audio)
    row = {"provider": provider, "audio": str(audio), "durationMs": duration_ms}
    try:
        asr = get_asr(provider)
        t0 = time.perf_counter()
        sentences = asr.transcribe(str(audio), hotwords=hotwords,
                                   duration_ms=duration_ms, language="zh")
        elapsed = time.perf_counter() - t0
        text = "".join(s["text"] for s in sentences)
        row.update({
            "ok": True, "elapsedSec": round(elapsed, 3),
            "rtf": round(elapsed / (duration_ms / 1000), 4) if duration_ms else None,
            "sentenceCount": len(sentences),
            "costEstimateCny": (round(duration_ms / 1000 * CLOUD_COST_PER_SEC_ESTIMATE, 4)
                                if provider == "cloud" else 0.0),
            "sentences": sentences,
        })
        if gold_text is not None:
            row["cer"] = cer(text, gold_text)
    except ASRError as e:
        row.update({"ok": False, "error": f"{type(e).__name__}: {e}"})
    except Exception as e:  # noqa: BLE001 —— 横测骨架：单路线失败不影响其他
        row.update({"ok": False, "error": f"{type(e).__name__}: {e}"})
    return row


def main() -> int:
    parser = argparse.ArgumentParser(description="ASR 双轨横测（CER/耗时/成本）")
    parser.add_argument("--audio", required=True, help="待测音频文件（wav/mp3/m4a）")
    parser.add_argument("--gold", help="gold 转写文本文件（UTF-8）；缺省则不算 CER")
    parser.add_argument("--providers", default="cloud,funasr",
                        help="逗号分隔：cloud,funasr,mock")
    parser.add_argument("--hotwords", default="", help="逗号分隔热词")
    parser.add_argument("--out", help="结果 JSON 路径（默认 docs/reports/asr-bench-时间戳.json）")
    args = parser.parse_args()

    audio = Path(args.audio).resolve()
    if not audio.is_file():
        print(f"音频不存在: {audio}", file=sys.stderr)
        return 2
    gold_text = Path(args.gold).read_text(encoding="utf-8") if args.gold else None
    hotwords = [h.strip() for h in args.hotwords.split(",") if h.strip()]
    providers = [p.strip() for p in args.providers.split(",") if p.strip()]

    results = [bench_one(p, audio, hotwords, gold_text) for p in providers]
    report = {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "audio": str(audio), "goldProvided": gold_text is not None,
        "hotwords": hotwords,
        "cloudCostNote": "成本为占位估算（系数待按百炼当期定价校准）",
        "results": results,
    }
    out = Path(args.out) if args.out else (
        CLASSLENS_ROOT / "docs" / "reports" /
        f"asr-bench-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    for r in results:
        if r.get("ok"):
            print(f"{r['provider']}: {r['sentenceCount']}句 "
                  f"耗时{r['elapsedSec']}s RTF={r['rtf']} "
                  f"CER={r.get('cer', 'N/A')} 成本≈{r['costEstimateCny']}元")
        else:
            print(f"{r['provider']}: 失败 {r['error']}")
    print(f"报告: {out}")
    return 0 if any(r.get("ok") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())