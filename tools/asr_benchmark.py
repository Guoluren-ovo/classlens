# -*- coding: utf-8 -*-
"""ASR 双轨横测（12/21 定主备闸门）——协议见 docs/asr-onboarding.md §3。

逐（音频 × provider × 热词开/关）直接调用 server/asr.py 的适配器（不经 HTTP，
排除流水线噪声），产出：CER（tools/cer.py 口径）、RTF＝耗时/音频时长、端到端耗时、
句级时间戳完整性、云成本折算（docs/asr-onboarding.md §1 官方单价）。
结果写 docs/reports/<date>-asr-benchmark.md（人读）＋ .json（机读，入 05 材料）。

用法（工作目录 classlens/）：
    .venv/Scripts/python.exe tools/asr_benchmark.py --audio a.wav --gold a.txt
    .venv/Scripts/python.exe tools/asr_benchmark.py --audio a.wav --audio b.wav \
        --providers funasr,cloud --hotwords 洛必达,去心邻域,偏导数

口径与约定：
- 缺 gold 时只出耗时/完整性，CER 记 null 并标「未判定」，绝不编造准确率。
- 无 --cer-max 时只列数值不判达标：CER 阈值属计划书口径，由 A/B 在横测后定。
- cloud 热词走百炼 vocabulary_id（classlens.env 的 ASR_HOTWORD_VOCAB_ID）；未配置时
  「热词开」等同关闭，报告显式标注，不伪装成热词效果。
- 密钥只经 classlens.env 注入进程 env，不落盘、不打印。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
import wave
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "docs" / "reports"

# 云单价（元/秒，docs/asr-onboarding.md §1 官方价格页，华北2）
PRICE = {"paraformer-v2": 0.00008, "paraformer-realtime-v2": 0.00024}
FREE_SECONDS_PER_MONTH = 36000  # 10 小时/月 免费额度
TIME_BUDGET_RTF = 40 / 600      # 协议：10 分钟音频端到端 ≤40 秒 ⇒ RTF ≤ 0.0667


def inject_env() -> None:
    """把 classlens.env 逐行注入进程 env（与 tools/start_backend.py 同口径）。"""
    envfile = ROOT / "classlens.env"
    if not envfile.is_file():
        print("WARN: classlens.env 不存在，仅用进程 env（cloud 无 key 会明确报错）", flush=True)
        return
    for line in envfile.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", line)
        if m:
            os.environ.setdefault(m.group(1), re.sub(r"\s*#.*$", "", m.group(2)).strip())


def audio_duration_s(path: Path) -> float | None:
    """wav 用标准库读；其他格式用 PyAV（后端 venv 的 av 包）读容器时长。"""
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / float(w.getframerate())
    except (wave.Error, EOFError, OSError):
        pass
    try:
        import av  # 可选依赖：pip install av（仅横测脚本用，后端不依赖）
    except ImportError:
        return None
    try:
        with av.open(str(path)) as c:
            if c.duration is not None:
                return c.duration / 1_000_000
    except Exception:  # noqa: BLE001 —— 容器异常交给 --duration 兜底
        return None
    return None


def ensure_wav16k(path: Path) -> Path:
    """funasr 路线（torchaudio 无 ffmpeg 后端）只吃 wav：非 wav 用 PyAV 解码成
    16k 单声道 PCM 临时 wav。cloud 路线可直接吃压缩格式，无需转换。"""
    if path.suffix.lower() == ".wav":
        return path
    try:
        import av
    except ImportError:
        raise SystemExit(
            f"{path.name} 不是 wav，且未安装 PyAV：请执行 "
            "`.venv\\Scripts\\python.exe -m pip install av` 或自行转成 16k 单声道 wav。")
    import numpy as np
    frames = []
    with av.open(str(path)) as c:
        stream = next(s for s in c.streams if s.type == "audio")
        res = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for frame in c.decode(stream):
            for out in res.resample(frame):
                frames.append(np.frombuffer(bytes(out.planes[0]), dtype=np.int16))
        for out in res.resample(None):
            frames.append(np.frombuffer(bytes(out.planes[0]), dtype=np.int16))
    tmp = Path(tempfile.mkdtemp(prefix="classlens-bench-")) / (path.stem + ".16k.wav")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(np.concatenate(frames).tobytes() if frames else b"")
    return tmp


def norm_text(s: str) -> str:
    return re.sub(r"[\W_]+", "", s, flags=re.UNICODE)


def cer_of(gold: str, hyp: str) -> dict:
    sys.path.insert(0, str(ROOT / "tools"))
    from cer import cer  # 复用同一口径，避免两套实现漂移
    return cer(gold, hyp)


def integrity(sentences: list[dict], duration_s: float | None) -> dict:
    if not sentences:
        return {"sentences": 0, "monotonic": True, "coverage": None, "bad_span": 0}
    bad_span = sum(1 for s in sentences if s["end_ms"] <= s["start_ms"])
    monotonic = all(a["start_ms"] <= b["start_ms"] for a, b in zip(sentences, sentences[1:]))
    last = max(s["end_ms"] for s in sentences) / 1000.0
    coverage = round(last / duration_s, 3) if duration_s else None
    return {"sentences": len(sentences), "monotonic": monotonic,
            "coverage": coverage, "bad_span": bad_span}


def run_one(provider: str, audio: Path, hotwords: list[str], hotword_variant: str,
            base_provider, dur_s: float | None = None, decode_note: str = "") -> dict:
    import server.config as cfg

    inst = base_provider
    hw = hotwords if hotword_variant == "on" else []
    note = decode_note
    if provider == "cloud" and hotword_variant == "on" and not cfg.ASR_HOTWORD_VOCAB_ID:
        note = "cloud 热词需 ASR_HOTWORD_VOCAB_ID；未配置⇒本次等同关闭"
        hw = []
    target = audio
    if provider == "funasr" and audio.suffix.lower() != ".wav":
        try:
            target = ensure_wav16k(audio)
            note = (note + " " if note else "") + "已用 PyAV 转 16k 单声道 wav 喂 funasr"
        except SystemExit as e:
            return {"provider": provider, "hotword_variant": hotword_variant, "status": "error",
                    "error": str(e)[:300], "elapsed_s": 0, "hyp_text": "", "sentences": [],
                    "note": note}
    t0 = time.monotonic()
    try:
        sentences = inst.transcribe(str(target), hotwords=hw,
                                    duration_ms=int(dur_s * 1000) if dur_s else 0)
        status = "ok"
        err = ""
    except Exception as e:  # noqa: BLE001 —— 横测需要记录失败而非中断整批
        sentences, status = [], "error"
        err = f"{type(e).__name__}: {e}"[:300]
    elapsed = round(time.monotonic() - t0, 2)
    hyp = "".join(s.get("text", "") for s in sentences)
    meta = getattr(inst, "last_meta", None) or {}
    if provider == "funasr" and status == "ok":
        cold = meta.get("cold_load_s") or 0
        infer = meta.get("infer_s") or 0
        if meta.get("warm") is False:
            extra = f"一次性冷启动（含加载 {meta.get('load_s')}s）"
        elif cold and elapsed - infer >= 0.5 * cold:
            extra = f"常驻首请求含一次性冷启动 {cold}s；温推理 {infer}s"
        elif meta.get("warm"):
            extra = f"常驻温启动（推理 {infer}s）"
        else:
            extra = ""
        if extra:
            note = (note + "；" if note else "") + extra
    return {"provider": provider, "hotword_variant": hotword_variant, "status": status,
            "error": err, "elapsed_s": elapsed, "hyp_text": hyp,
            "sentences": sentences, "note": note, "meta": meta}


def render_md(rows: list[dict], audios: list[dict], args) -> str:
    lines = [f"# ClassLens ASR 双轨横测 · {date.today().isoformat()}", "",
             "协议：docs/asr-onboarding.md §3（同一段≥10 分钟已授权真实课音频＋人工校对 gold；热词开/关各一次）。",
             "", "## 1　样本", "",
             "| 音频 | 时长(s) | gold 字数 | 来源/授权 |", "|---|---|---|---|"]
    for a in audios:
        lines.append(f"| {a['name']} | {a['duration_s'] if a['duration_s'] else '未知'} | "
                     f"{a['gold_chars'] if a['gold_chars'] is not None else '缺 gold'} | {a['license']} |")
    lines += ["", "## 2　结果", "",
              "| provider | 热词 | 状态 | 端到端(s) | RTF | CER | gold字 | 句数 | 时间戳单调 | 覆盖 | 成本(元/节) | 备注 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        c = r.get("cost") or {}
        note_cell = r["note"] or r["error"] or ""
        if r.get("rtf_warm") is not None:
            note_cell += f"；温RTF={r['rtf_warm']}（计时按温）"
        lines.append(
            f"| {r['provider']} | {r['hotword_variant']} | {r['status']} | {r['elapsed_s']} | "
            f"{r['rtf'] if r['rtf'] is not None else '—'} | "
            f"{r['cer'] if r['cer'] is not None else '—'} | {r['gold_chars'] or '—'} | "
            f"{r['integrity']['sentences']} | {r['integrity']['monotonic']} | "
            f"{r['integrity']['coverage'] if r['integrity']['coverage'] is not None else '—'} | "
            f"{c.get('yuan_per_lesson', '—') if c else '0（本地）'} | {note_cell} |")
    lines += ["", "## 3　判定口径", "",
              f"- 耗时预算：10 分钟音频端到端 ≤40 s ⇒ RTF ≤ {TIME_BUDGET_RTF:.4f}（本表直接可比）。",
              "- funasr 常驻 worker 冷启动约 25–28 s 为一次性开销；产品路径为温启动，"
              "首请求的计时判定按温推理 RTF（见备注「温RTF」）。",
              "- CER：编辑距离/gold 字数，去空白与标点（tools/cer.py）。"
              + (f"阈值 {args.cer_max}（--cer-max 指定）⇒ 达标线 {args.cer_max}。" if args.cer_max
                 else "阈值未指定：本次只报数值，达标线由 A/B 依计划书口径定。"),
              "- 成本：云按官方单价（paraformer-v2 0.00008 元/秒）× 音频秒数折单节；本地 0 元（电费忽略）。"
              f"月免费额度 {FREE_SECONDS_PER_MONTH} 秒，额度内实付 0。",
              "- 主备判定（协议原文）：CER 与耗时双达标者为主；都达标云为主、本地为备；都不达标触发降级。",
              "", "## 4　复现命令", "", "```powershell",
              " ".join([".venv/Scripts/python.exe tools/asr_benchmark.py",
                        *[f"--audio {_rel_path(a['path'])}" for a in audios],
                        f"--providers {args.providers}",
                        *([f"--hotwords {args.hotwords}"] if args.hotwords else [])]),
              "```", ""]
    return "\n".join(lines)


def _rel_path(p: str) -> str:
    try:
        return str(Path(p).relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return p


def main() -> int:
    ap = argparse.ArgumentParser(description="ASR 双轨横测（CER/RTF/成本）")
    ap.add_argument("--audio", action="append", required=True, help="音频路径，可重复")
    ap.add_argument("--gold", action="append", default=None,
                    help="gold 文本路径，按 --audio 顺序一一对应；缺省找 <音频名>.gold.txt")
    ap.add_argument("--providers", default="funasr,cloud", help="逗号分隔：funasr,cloud[,mock]")
    ap.add_argument("--hotwords", default="", help="逗号分隔课程热词（空=只跑关闭）")
    ap.add_argument("--duration", type=float, default=None, help="非 wav 时的音频时长（秒）")
    ap.add_argument("--cer-max", type=float, default=None, help="CER 达标线（不指定则只报数值）")
    ap.add_argument("--license", default="待填：授权说明（来源/授权人/日期）")
    ap.add_argument("--out-md", default="", help="默认 docs/reports/<date>-asr-benchmark.md")
    ap.add_argument("--out-json", default="", help="默认与 md 同名 .json")
    a = ap.parse_args()

    inject_env()  # 必须在 import server.config 之前
    sys.path.insert(0, str(ROOT))
    from server import asr as asr_mod  # noqa: E402

    hotwords = [w.strip() for w in a.hotwords.split(",") if w.strip()]
    variants = ["off", "on"] if hotwords else ["off"]
    providers = [p.strip() for p in a.providers.split(",") if p.strip()]

    audios, rows = [], []
    golds = a.gold or []
    for i, apath in enumerate(a.audio):
        p = Path(apath)
        if not p.is_absolute():
            p = (ROOT / p) if (ROOT / p).exists() else p.resolve()
        dur = audio_duration_s(p) or a.duration
        gpath = Path(golds[i]) if i < len(golds) else p.with_suffix(".gold.txt")
        gold = gpath.read_text(encoding="utf-8") if gpath.is_file() else None
        audios.append({"name": p.name, "path": str(p), "duration_s": round(dur, 2) if dur else None,
                       "gold": str(gpath) if gold is not None else None,
                       "gold_chars": len(norm_text(gold)) if gold is not None else None,
                       "license": a.license})
        for prov in providers:
            try:
                inst = asr_mod.get_asr(prov)
            except Exception as e:  # noqa: BLE001
                rows.append({"provider": prov, "hotword_variant": "-", "status": "error",
                             "error": f"{type(e).__name__}: {e}"[:300], "elapsed_s": 0,
                             "rtf": None, "cer": None, "gold_chars": None, "hyp_text": "",
                             "integrity": integrity([], dur), "cost": None, "note": "",
                             "audio": p.name})
                continue
            for v in variants:
                r = run_one(prov, p, hotwords, v, inst, dur_s=dur)
                r["audio"] = p.name
                r["duration_s"] = round(dur, 2) if dur else None
                r["rtf"] = round(r["elapsed_s"] / dur, 4) if dur else None
                # funasr 常驻路线：首请求付一次性冷启动，计时判定按温推理 RTF（产品稳态路径）
                r["rtf_warm"] = None
                if prov == "funasr" and dur and r.get("meta", {}).get("warm"):
                    m = r["meta"]
                    cold, infer = m.get("cold_load_s") or 0, m.get("infer_s") or 0
                    if cold and r["elapsed_s"] - infer >= 0.5 * cold:
                        r["rtf_warm"] = round(infer / dur, 4)
                gi = integrity(r["sentences"], dur)
                r["integrity"] = gi
                if gold is not None:
                    c = cer_of(gold, r["hyp_text"])
                    r["cer"], r["gold_chars"], r["distance"] = c["cer"], c["goldChars"], c["distance"]
                else:
                    r["cer"], r["gold_chars"], r["distance"] = None, None, None
                if prov == "cloud" and dur:
                    price = PRICE.get(asr_mod.config.ASR_MODEL or "paraformer-v2", PRICE["paraformer-v2"])
                    yuan = round(dur * price, 4)
                    r["cost"] = {"price_yuan_per_s": price, "yuan_per_lesson": yuan,
                                 "within_free_tier": dur <= FREE_SECONDS_PER_MONTH}
                else:
                    r["cost"] = None
                eff_rtf = r["rtf_warm"] if r["rtf_warm"] is not None else r["rtf"]
                r["time_pass"] = (eff_rtf is not None and eff_rtf <= TIME_BUDGET_RTF)
                r["cer_pass"] = (r["cer"] is not None and a.cer_max is not None and r["cer"] <= a.cer_max)
                rows.append(r)
                print(f"[{prov}/{v}] {p.name} status={r['status']} {r['elapsed_s']}s "
                      f"rtf={r['rtf']} cer={r['cer']} sentences={gi['sentences']} "
                      f"meta={r.get('meta')} {r['error'] or r['note']}", flush=True)

    out_md = Path(a.out_md) if a.out_md else REPORTS / f"{date.today().isoformat()}-asr-benchmark.md"
    out_json = Path(a.out_json) if a.out_json else out_md.with_suffix(".json")
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(render_md(rows, audios, a), encoding="utf-8")
    payload = {"generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "protocol": "docs/asr-onboarding.md §3",
               "audios": audios, "hotwords": hotwords, "cer_max": a.cer_max,
               "time_budget_rtf": TIME_BUDGET_RTF, "price": PRICE, "rows": rows}
    out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"REPORT {out_md}\nJSON   {out_json}", flush=True)
    ok = [r for r in rows if r["status"] == "ok"]
    if not ok:
        print("ASR_BENCH_NO_SUCCESS", flush=True)
        return 2
    print("ASR_BENCH_DONE", len(ok), "ok /", len(rows), "runs", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
