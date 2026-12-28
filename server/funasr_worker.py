# -*- coding: utf-8 -*-
"""FunASR 子进程 worker（运行在 classlens/asr-venv，torch 不进后端 venv）。

两种用法（均由 server/asr.py 的 FunASR 适配器调用）：
    一次性：asr-venv/Scripts/python.exe server/funasr_worker.py <audio_path> <hotwords_json>
    常驻：  asr-venv/Scripts/python.exe server/funasr_worker.py --serve
             stdin 每行一个请求 {"audio": "...", "hotwords": ["洛必达"]}，stdout 每行一个应答
             {"sentences":[...], "meta":{...}}；模型只加载一次（冷启动约 25 s，
             10 分钟课音频若每次都付冷启动会超出 ≤40 s 预算，故常驻）。

输出：stdout 最后一行 JSON {"sentences":[{text,start_ms,end_ms,conf}], "meta":{...}}；
模型加载/推理日志全部重定向到 stderr，保证 stdout 可解析。
首次运行自动从 ModelScope 下载权重（约 1.2~2GB）。缓存目录必须避开
~/.cache/modelscope（本机 ACL 拒绝访问，WinError 5，且会连带误报
"model 'paraformer-zh' is not registered"）：默认 classlens/.modelscope-cache，
可被 MODELSCOPE_CACHE 环境变量或 classlens/.env 覆盖。
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path


def _setup_modelscope_cache() -> None:
    """在 import funasr 之前固定 MODELSCOPE_CACHE（worker 独立进程，不依赖 server.config）。"""
    if os.environ.get("MODELSCOPE_CACHE"):
        return
    root = Path(__file__).resolve().parent.parent  # classlens/
    env_file = root / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("MODELSCOPE_CACHE="):
                val = line.split("=", 1)[1].split("#", 1)[0].strip()
                if val:
                    os.environ["MODELSCOPE_CACHE"] = val
                    return
    os.environ["MODELSCOPE_CACHE"] = str(root / ".modelscope-cache")


def _transcribe(model, audio_path: str, hotwords: list[str]) -> dict:
    """跑一次转写，返回 {"sentences": [...], "meta": {...}}。"""
    import time as _time

    hotword_str = " ".join(h for h in hotwords if h)
    # batch_size_s：ASR 分批秒数，默认 300（FUNASR_BATCH_S 可调）。注：长音频尾部时间戳
    # 丢失的根因是兜底切句的 ts 对齐 bug（已修，见下），与分批无关——单批 3600 实测同样丢。
    batch_s = float(os.environ.get("FUNASR_BATCH_S", "300") or 300)
    gen_kw = {"input": audio_path, "batch_size_s": batch_s}
    if hotword_str:
        gen_kw["hotword"] = hotword_str  # SeACo-Paraformer 热词分支
    _t_infer = _time.monotonic()
    with contextlib.redirect_stdout(sys.stderr):
        res = model.generate(**gen_kw)
    infer_s = round(_time.monotonic() - _t_infer, 2)

    item = res[0] if res else {}
    sentences = []
    # 首选：VAD+标点模型给出的句级信息（start/end 单位毫秒）
    for s in item.get("sentence_info") or []:
        text = (s.get("text") or "").strip()
        if not text:
            continue
        sentences.append({
            "text": text,
            "start_ms": int(s.get("start", 0)),
            "end_ms": int(s.get("end", 0)),
            "conf": float(s.get("conf", 0.9)),
        })
    if not sentences:
        # 兜底：整段文本 + 字级 timestamp 按标点切句。
        # 关键：funasr 的 timestamp 只覆盖「发音字符」（isalnum），标点/空白没有时间戳
        # （实测 2367 字文本只有 2014 个 ts）。必须按字符类对齐消费 ts，不能按位置 zip——
        # 否则标点挤占槽位，越往后错位越大，尾部整段 start/end=0（12/21 横测抓出）。
        text = item.get("text") or ""
        ts = item.get("timestamp") or []
        ti = 0
        buf, start, end = [], None, None

        def _flush():
            nonlocal buf, start, end
            seg = "".join(buf).strip()
            if seg and start is not None:
                sentences.append({"text": seg, "start_ms": int(start),
                                  "end_ms": int(max(end if end is not None else start, start)),
                                  "conf": 0.9})
            buf, start, end = [], None, None

        for ch in text:
            if ch.isalnum():
                pair = ts[ti] if ti < len(ts) else None
                ti += 1
                if pair:
                    if start is None:
                        start = pair[0]
                    end = pair[1]
            buf.append(ch)
            if ch in "。！？!?；;" or len(buf) >= 60:
                _flush()
        _flush()
    repaired = _repair_spans(sentences, audio_path)
    return {"sentences": sentences, "meta": {"infer_s": infer_s, "ts_repaired": repaired}}


def _audio_duration_ms(audio_path: str) -> int:
    try:
        import wave
        with contextlib.closing(wave.open(audio_path, "rb")) as w:
            return int(w.getnframes() * 1000 / w.getframerate())
    except Exception:
        pass
    try:
        import torchaudio
        info = torchaudio.info(audio_path)
        return int(info.num_frames * 1000 / info.sample_rate)
    except Exception:
        return 0


def _repair_spans(sentences: list[dict], audio_path: str) -> int:
    """兜底修复：funasr 偶发末句 end=0 / 个别句时间戳缺失。用邻句与音频时长补全，
    保证 end>start、start 单调不减。返回修复句数（meta.ts_repaired 披露，不静默）。"""
    if not sentences:
        return 0
    dur = _audio_duration_ms(audio_path)
    touched = 0
    for i, s in enumerate(sentences):
        st, en = s["start_ms"], s["end_ms"]
        if st < 0:
            st = 0
        if i > 0 and st < sentences[i - 1]["start_ms"]:
            st = sentences[i - 1]["start_ms"]
        if en <= st:
            nxt = next((sentences[k]["start_ms"] for k in range(i + 1, len(sentences))
                        if sentences[k]["start_ms"] > st), None)
            if nxt is not None:
                en = nxt
            elif dur > st:
                en = dur
            else:
                en = st + 1
        if (st, en) != (s["start_ms"], s["end_ms"]):
            touched += 1
        s["start_ms"], s["end_ms"] = st, en
    return touched


def _load_model():
    import time as _time

    # funasr/modelscope 的进度输出走 stdout，这里全部压到 stderr
    _t_load = _time.monotonic()
    with contextlib.redirect_stdout(sys.stderr):
        from funasr import AutoModel

        model = AutoModel(
            model=os.environ.get("FUNASR_MODEL", "paraformer-zh"),
            vad_model="fsmn-vad",
            punc_model="ct-punc",
            device=os.environ.get("FUNASR_DEVICE", "cpu"),
            disable_update=True,
        )
    return model, round(_time.monotonic() - _t_load, 2)


def _serve() -> int:
    """常驻模式：一行请求一行应答，模型只加载一次。"""
    _setup_modelscope_cache()
    Path(os.environ["MODELSCOPE_CACHE"]).mkdir(parents=True, exist_ok=True)
    model, load_s = _load_model()
    print(json.dumps({"ready": True, "meta": {"load_s": load_s}}), flush=True)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            out = _transcribe(model, req["audio"], req.get("hotwords") or [])
            out["meta"]["load_s"] = 0
            out["ok"] = True
        except Exception as e:  # noqa: BLE001 —— 单条失败不应终止常驻进程
            out = {"sentences": [], "meta": {}, "ok": False,
                   "error": f"{type(e).__name__}: {e}"[:400]}
        print(json.dumps(out, ensure_ascii=False), flush=True)
    return 0


def main():
    # stdout 走管道时 Windows 默认用 cp936 编码，中文 JSON 会让父进程 UTF-8 解码崩溃，
    # 必须显式转 UTF-8（父进程 asr.py 同时设 PYTHONIOENCODING=utf-8 双保险）。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if len(sys.argv) < 2:
        print("用法: funasr_worker.py <audio_path> [hotwords_json]", file=sys.stderr)
        sys.exit(2)
    if sys.argv[1] == "--serve":
        return _serve()
    audio_path = sys.argv[1]
    hotwords = json.loads(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2] else []

    _setup_modelscope_cache()
    Path(os.environ["MODELSCOPE_CACHE"]).mkdir(parents=True, exist_ok=True)

    model, load_s = _load_model()
    out = _transcribe(model, audio_path, hotwords)
    out["meta"]["load_s"] = load_s
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
