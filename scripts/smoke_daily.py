# -*- coding: utf-8 -*-
"""每日全链路冒烟：健康检查 → 上传 → 建任务 → 轮询结果 → 疑点锚 → 纠错 → DELETE 即焚。

用法（工作目录 classlens/）：
    .venv/Scripts/python.exe scripts/smoke_daily.py [--base-url http://127.0.0.1:8000] [--port 8010]

默认自拉临时 **mock** 实例（port 8010、隔离 data dir），保证每日 CI 口径确定，
不受常驻后端 provider（cloud/funasr）影响；冒烟结束关闭自拉进程。
显式 --base-url 时复用/拉起该地址服务，但要求 asrProvider=mock（本脚本断言为
mock 口径：15 句 3 页/s_7/applied=3）；cloud/funasr 常驻请使用
tools/probe_cloud.py 或 e2e 在线模式。留痕：docs/smoke/YYYYMMDD.log
（运行当天日期，追加模式，含每步 PASS/FAIL 与耗时）。退出码 0=全通过。
"""
from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import time
import wave
from datetime import datetime
from pathlib import Path

import httpx

CLASSLENS_ROOT = Path(__file__).resolve().parents[1]
SAMPLES = CLASSLENS_ROOT / "server" / "samples"
LOG_DIR = CLASSLENS_ROOT / "docs" / "smoke"
VENV_PY = CLASSLENS_ROOT / ".venv" / "Scripts" / "python.exe"


class Smoke:
    def __init__(self, log_lines: list[str]):
        self.lines = log_lines
        self.failures = 0

    def log(self, msg: str):
        stamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{stamp}] {msg}"
        print(line)
        self.lines.append(line)

    def step(self, name: str, ok: bool, detail: str = ""):
        self.log(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  | {detail}" if detail else ""))
        if not ok:
            self.failures += 1
        return ok


def wav_bytes(seconds: float, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return buf.getvalue()


def wait_server(base_url: str, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = httpx.get(f"{base_url}/healthz", timeout=2)
            if r.status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    return False


def spawn_mock(port: int, smoke: Smoke):
    env = {**os.environ, 'ASR_PROVIDER': 'mock',
           'CLASSLENS_DATA_DIR': 'server/data-smoke-daily',
           'CLASSLENS_STAGE_DELAY': '0'}
    smoke.log(f"临时拉起 mock uvicorn（port={port}，隔离 data dir）")
    return subprocess.Popen(
        [str(VENV_PY), "-m", "uvicorn", "server.app:app",
         "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(CLASSLENS_ROOT), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_chain(base_url: str, smoke: Smoke) -> None:
    c = httpx.Client(base_url=base_url, timeout=30)
    day = datetime.now().strftime("%Y%m%d")
    lesson_id = f"ls_smoke_{day}_{int(time.time()) % 100000}"
    course_id = f"crs_smoke_{day}"

    # 1) 健康检查
    r = c.get("/healthz")
    smoke.step("健康检查 /healthz", r.status_code == 200, r.text[:120])

    # 2) 上传音频 + 课件
    audio = wav_bytes(30)
    r = c.post("/api/v1/uploads",
               data={"lessonId": lesson_id, "kind": "audio"},
               files={"file": ("smoke.wav", audio, "audio/wav")})
    ok = smoke.step("上传音频", r.status_code == 201,
                    f"durationMs={r.json().get('durationMs')}" if r.status_code == 201 else r.text[:200])
    if not ok:
        return
    audio_id = r.json()["assetId"]
    slides = (SAMPLES / "slides_pages.json").read_bytes()
    r = c.post("/api/v1/uploads",
               data={"lessonId": lesson_id, "kind": "slides"},
               files={"file": ("smoke_slides.json", slides, "application/json")})
    ok = smoke.step("上传课件", r.status_code == 201,
                    f"pageCount={r.json().get('pageCount')}" if r.status_code == 201 else r.text[:200])
    if not ok:
        return
    slides_id = r.json()["assetId"]

    # 3) 建任务 + 轮询
    r = c.post("/api/v1/jobs", json={
        "lessonId": lesson_id, "courseId": course_id,
        "audioAssetId": audio_id, "slidesAssetId": slides_id,
        "options": {"hotwords": ["洛必达"]}})
    ok = smoke.step("建任务 202", r.status_code == 202, r.text[:160])
    if not ok:
        return
    job_id = r.json()["jobId"]
    job, deadline = None, time.time() + 60
    while time.time() < deadline:
        jr = c.get(f"/api/v1/jobs/{job_id}")
        job = jr.json()
        if job["status"] in ("done", "failed"):
            break
        time.sleep(0.5)
    ok = smoke.step("任务完成", bool(job and job["status"] == "done"),
                    f"status={job and job.get('status')} progress={job and job.get('progress')}"
                    + (f" error={job.get('error')}" if job and job["status"] == "failed" else ""))
    if not ok:
        return
    result = job["result"]
    smoke.step("结果结构", len(result["sentences"]) == 15 and len(result["pages"]) == 3,
               f"sentences={len(result['sentences'])} pages={len(result['pages'])} "
               f"extensions={len(result['extensions'])}")
    r = c.get(f"/api/v1/lessons/{lesson_id}/result")
    smoke.step("结果刷新端点", r.status_code == 200 and r.json() == result)

    # 4) 疑点锚
    r = c.post(f"/api/v1/lessons/{lesson_id}/marks", json={"marks": [
        {"atMs": 14000, "note": "冒烟疑点1"}, {"atMs": 26000}]})
    smoke.step("疑点锚写入", r.status_code == 200 and r.json().get("saved") == 2, r.text[:120])
    doubts = c.get(f"/api/v1/lessons/{lesson_id}/result").json()["doubts"]
    smoke.step("疑点锚映射 doubts", len(doubts) == 2 and doubts[0]["sentenceId"] is not None,
               f"doubts={len(doubts)} first={doubts[0]['sentenceId'] if doubts else None}")

    # 5) 纠错回写 + learnedWords
    s7 = next(s for s in result["sentences"] if s["id"] == "s_7")
    r = c.patch(f"/api/v1/lessons/{lesson_id}/corrections", json={
        "textFixes": [{"sentenceId": "s_7", "text": s7["text"] + "，这是洛必达法则的前提"}],
        "anchorFixes": [{"pageNo": 2, "startMs": 8500}],
        "doubtResolves": ["mk_01"]})
    body = r.json() if r.status_code == 200 else {}
    smoke.step("纠错回写", r.status_code == 200 and body.get("applied") == 3,
               f"applied={body.get('applied')} learnedWords={body.get('learnedWords')}")
    r = c.get(f"/api/v1/courses/{course_id}/stats")
    stats_ok = r.status_code == 200 and r.json()["sessions"]
    smoke.step("纠错曲线 stats", bool(stats_ok),
               json.dumps(r.json()["sessions"], ensure_ascii=False)[:160] if stats_ok else r.text[:120])

    # 6) DELETE 即焚
    r = c.delete(f"/api/v1/lessons/{lesson_id}/audio")
    smoke.step("DELETE 音频 204", r.status_code == 204)
    r = c.get(f"/api/v1/media/{lesson_id}/audio")
    smoke.step("即焚后媒体 410", r.status_code == 410, f"status={r.status_code}")
    final = c.get(f"/api/v1/lessons/{lesson_id}/result").json()
    smoke.step("audioPolicy.serverDeletedAt", bool(final["audioPolicy"]["serverDeletedAt"]),
               final["audioPolicy"]["serverDeletedAt"] or "")
    smoke.step("DELETE 幂等", c.delete(f"/api/v1/lessons/{lesson_id}/audio").status_code == 204)
    c.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="课镜 ClassLens 每日全链路冒烟")
    parser.add_argument("--base-url", default=None,
                        help="显式指定被测服务（须 mock 口径）；默认自拉临时 mock")
    parser.add_argument("--port", type=int, default=8010)
    args = parser.parse_args()

    day = datetime.now().strftime("%Y%m%d")
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"{day}.log"
    lines: list[str] = [f"==== 冒烟开始 {datetime.now().isoformat(timespec='seconds')} "
                        f"base_url={args.base_url} ===="]
    smoke = Smoke(lines)

    proc = None
    if args.base_url:
        base = args.base_url.rstrip("/")
        if wait_server(base, timeout=1.0):
            hz = httpx.get(base + "/healthz", timeout=5).json()
            if hz.get("asrProvider") != "mock":
                smoke.log(f"FAIL  {base} asrProvider={hz.get('asrProvider')}：smoke_daily 仅 mock 口径；"
                          f"cloud/funasr 常驻请用 tools/probe_cloud.py 或 e2e 在线模式")
                smoke.failures += 1
                _write_log(log_path, lines, smoke.failures)
                return 1
            smoke.log(f"复用已在运行的 mock 服务 {base}")
        else:
            port = int(base.rsplit(":", 1)[-1].strip("/"))
            proc = spawn_mock(port, smoke)
            if not wait_server(base, timeout=20):
                smoke.step("服务启动", False, "20s 内 /healthz 未就绪")
                proc.terminate()
                _write_log(log_path, lines, smoke.failures)
                return 1
            smoke.step("服务启动", True)
    else:
        base = f"http://127.0.0.1:{args.port}"
        proc = spawn_mock(args.port, smoke)
        if not wait_server(base, timeout=20):
            smoke.step("服务启动", False, "20s 内 /healthz 未就绪")
            proc.terminate()
            _write_log(log_path, lines, smoke.failures)
            return 1
        smoke.step("服务启动", True)

    try:
        run_chain(base, smoke)
    except Exception as e:  # noqa: BLE001 —— 冒烟异常也要留痕
        smoke.step("冒烟异常", False, f"{type(e).__name__}: {e}")
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            smoke.log("已关闭临时拉起的服务")

    _write_log(log_path, lines, smoke.failures)
    print(f"\n冒烟结果：{'全部通过' if smoke.failures == 0 else f'{smoke.failures} 项失败'}"
          f"，留痕 {log_path}")
    return 0 if smoke.failures == 0 else 1


def _write_log(log_path: Path, lines: list[str], failures: int):
    lines.append(f"==== 冒烟结束 {datetime.now().isoformat(timespec='seconds')} "
                 f"failures={failures} ====")
    with open(log_path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n\n")


if __name__ == "__main__":
    sys.exit(main())
