# -*- coding: utf-8 -*-
"""ASR 适配器（统一接口，切换只改 .env 的 ASR_PROVIDER，契约与前端零改动）。

统一接口（与 docs/asr-onboarding.md 一致）：
    transcribe(audio_path, hotwords=None, **kw) -> [{text, start_ms, end_ms, conf}]

三态：
  - MockASR   确定性 mock：基于 server/samples/transcript.json 合成样例，
              时间轴按音频时长等比缩放；含热词句置信度 +0.05（可观测热词效果）。
  - CloudASR  DashScope（阿里云百炼）录音文件识别 REST 全流程：
              getPolicy → OSS 表单上传得 oss:// 临时URL → 异步转写 → 轮询任务
              → 下载 transcription_url 取句级 begin_time/end_time/text。
              未配置 ASR_API_KEY 时明确报错（ASRConfigError），绝不静默降级。
              临时URL兼容性失败时备选 paraformer-realtime-v2（需 dashscope SDK）。
  - FunASR    子进程调 classlens/asr-venv 的 funasr_worker.py（torch 不进后端 venv）；
              asr-venv 未就绪时明确报错（ASRNotReadyError），不影响 mock。
"""
from __future__ import annotations

import atexit
import contextlib
import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

from . import config

SAMPLES_DIR = Path(__file__).resolve().parent / "samples"

# DashScope 对纯静音/无有效语音的返回码：任务级 FAILED 但语义是「合法空输入」，
# 不是处理失败 → 适配器返回空转写 []，任务照常 done（集成期语义修订，lead 判定）。
NO_VALID_FRAGMENT = "SUCCESS_WITH_NO_VALID_FRAGMENT"


class ASRError(RuntimeError):
    """ASR 处理失败（任务会置 failed 并带明确 error.message）。"""


class ASRConfigError(ASRError):
    """配置缺失（如 cloud 未配 ASR_API_KEY）——明确报错，不静默。"""


class ASRNotReadyError(ASRError):
    """本地环境未就绪（如 asr-venv 未装好）。"""


class BaseASR:
    name = "base"

    def transcribe(self, audio_path: str, hotwords=None, **kw) -> list[dict]:
        raise NotImplementedError


class MockASR(BaseASR):
    """确定性 mock：同一音频时长+热词 → 同一转写结果。默认适配器。"""

    name = "mock"

    def __init__(self):
        with open(SAMPLES_DIR / "transcript.json", encoding="utf-8") as f:
            self._sample = json.load(f)["sentences"]
        self._sample_end = max(s["endMs"] for s in self._sample)

    def transcribe(self, audio_path: str, hotwords=None, **kw) -> list[dict]:
        duration_ms = kw.get("duration_ms") or 0
        scale = (duration_ms / self._sample_end) if duration_ms > 0 else 1.0
        hotwords = [h for h in (hotwords or []) if h]
        out = []
        for s in self._sample:
            conf = float(s.get("confidence", 0.9))
            if any(h in s["text"] for h in hotwords):
                conf = min(0.99, conf + 0.05)  # 热词增强在 mock 下可观测
            out.append({
                "text": s["text"],
                "start_ms": int(round(s["startMs"] * scale)),
                "end_ms": int(round(s["endMs"] * scale)),
                "conf": round(conf, 3),
            })
        return out


class CloudASR(BaseASR):
    """DashScope 录音文件识别（paraformer-v2）REST 全流程。需要 ASR_API_KEY。"""

    name = "cloud"
    BASE = "https://dashscope.aliyuncs.com/api/v1"

    def __init__(self):
        self.api_key = config.ASR_API_KEY
        self.model = config.ASR_MODEL or "paraformer-v2"
        self.vocabulary_id = config.ASR_HOTWORD_VOCAB_ID

    def _require_key(self):
        if not self.api_key:
            raise ASRConfigError(
                "CloudASR 未配置 ASR_API_KEY：请在 classlens/.env 填写百炼 API Key"
                "（sk- 开头，获取步骤见 docs/asr-onboarding.md），或改 ASR_PROVIDER=mock。"
            )

    def transcribe(self, audio_path: str, hotwords=None, **kw) -> list[dict]:
        self._require_key()
        import httpx

        audio_path = Path(audio_path)
        headers = {"Authorization": f"Bearer {self.api_key}"}
        with httpx.Client(timeout=120) as client:
            # 1) 取 OSS 上传凭证（百炼免费临时存储，48h 有效、≤1GB）
            r = client.get(f"{self.BASE}/uploads",
                           params={"action": "getPolicy", "model": self.model},
                           headers=headers)
            if r.status_code != 200:
                raise ASRError(f"getPolicy 失败 HTTP {r.status_code}: {r.text[:300]}")
            policy = r.json()["data"]
            # 2) 表单上传音频 → oss:// 临时 URL
            key = f"{policy['upload_dir']}/{audio_path.name}"
            form = {
                "OSSAccessKeyId": policy["oss_access_key_id"],
                "policy": policy["policy"],
                "Signature": policy["signature"],
                "key": key,
                "x-oss-object-acl": policy.get("x_oss_object_acl", "default"),
                "x-oss-forbid-overwrite": policy.get("x_oss_forbid_overwrite", "true"),
                "success_action_status": "200",
            }
            with open(audio_path, "rb") as f:
                up = client.post(policy["upload_host"], data=form,
                                 files={"file": (audio_path.name, f)})
            if up.status_code not in (200, 204):
                raise ASRError(f"OSS 上传失败 HTTP {up.status_code}: {up.text[:300]}")
            oss_url = f"oss://{key}"
            # 3) 提交异步转写任务
            parameters = {"language_hints": ["zh"]}
            if self.vocabulary_id:
                parameters["vocabulary_id"] = self.vocabulary_id  # 百炼热词表
            body = {"model": self.model,
                    "input": {"file_urls": [oss_url]},
                    "parameters": parameters}
            r = client.post(f"{self.BASE}/services/audio/asr/transcription",
                            headers={**headers,
                                     "X-DashScope-Async": "enable",
                                     "X-DashScope-OssResourceResolve": "enable",
                                     "Content-Type": "application/json"},
                            json=body)
            if r.status_code != 200:
                # 临时URL兼容性问题的备选路线：realtime 流式（需 dashscope SDK）
                return self._realtime_fallback(audio_path, hotwords,
                                               reason=f"提交转写失败 HTTP {r.status_code}: {r.text[:300]}")
            task_id = r.json()["output"]["task_id"]
            # 4) 轮询任务
            deadline = time.monotonic() + config.ASR_POLL_TIMEOUT_S
            while True:
                tr = client.get(f"{self.BASE}/tasks/{task_id}", headers=headers)
                data = tr.json().get("output", {})
                status = data.get("task_status")
                if status == "SUCCEEDED":
                    break
                if status in ("FAILED", "UNKNOWN") or tr.status_code != 200:
                    if status == "FAILED" and data.get("code") == NO_VALID_FRAGMENT:
                        return []  # 静音是合法输入：空转写，job done
                    raise ASRError(f"转写任务失败: {tr.text[:400]}")
                if time.monotonic() > deadline:
                    raise ASRError(f"转写任务轮询超时（{config.ASR_POLL_TIMEOUT_S}s）")
                time.sleep(config.ASR_POLL_INTERVAL_S)
            # 5) 下载 transcription_url 取句级时间戳
            results = data.get("results") or []
            if not results:
                raise ASRError(f"转写成功但无 results: {json.dumps(data)[:300]}")
            sentences = []
            for res in results:
                if res.get("subtask_status") not in (None, "SUCCEEDED"):
                    if res.get("code") == NO_VALID_FRAGMENT:
                        continue  # 子任务级静音同样视为合法空输入
                    raise ASRError(f"子任务失败: {json.dumps(res)[:300]}")
                turl = res.get("transcription_url")
                if not turl:
                    raise ASRError(f"缺少 transcription_url: {json.dumps(res)[:300]}")
                doc = client.get(turl).json()
                for tr_item in doc.get("transcripts", []):
                    for s in tr_item.get("sentences", []):
                        sentences.append({
                            "text": s.get("text", ""),
                            "start_ms": int(s.get("begin_time", 0)),
                            "end_ms": int(s.get("end_time", 0)),
                            "conf": float(s.get("confidence", 0.9)),
                        })
            if not sentences:
                return []  # SUCCEEDED 但无句级结果（静音）同样是合法空输入
            return sentences

    def _realtime_fallback(self, audio_path: Path, hotwords, reason: str):
        """备选：paraformer-realtime-v2 流式（本地切块直推，无需 URL）。需 dashscope SDK。"""
        try:
            import dashscope  # noqa: F401
            from dashscope.audio.asr import Recognition
        except ImportError:
            raise ASRError(
                f"{reason}；备选 realtime 路线需要 dashscope SDK（当前 venv 未安装）。"
                "请 pip install dashscope，或改 ASR_PROVIDER=mock/funasr。"
            )
        dashscope.api_key = self.api_key
        rec = Recognition(model="paraformer-realtime-v2",
                          format="wav", sample_rate=16000,
                          callback=None)
        result = rec.call(str(audio_path))
        if getattr(result, "status_code", None) != 200:
            raise ASRError(f"realtime 转写失败: {getattr(result, 'message', result)}")
        sentences = []
        for s in result.get_sentence() or []:
            sentences.append({
                "text": s.get("text", ""),
                "start_ms": int(s.get("begin_time", 0) or 0),
                "end_ms": int(s.get("end_time", 0) or 0),
                "conf": 0.9,
            })
        if not sentences:
            raise ASRError("realtime 转写结果为空")
        return sentences


class FunASR(BaseASR):
    """本地 FunASR（paraformer-zh，SeACo 热词分支）：子进程调 asr-venv worker。

    默认走**常驻 worker**（--serve，模型只加载一次）：冷启动约 25 s，10 分钟课音频若
    每任务都付冷启动会顶穿端到端 ≤40 s 预算（12/21 横测实测）。常驻进程死亡或
    FUNASR_SERVE=0 时自动回退一次性子进程。
    """

    name = "funasr"
    _proc = None                      # 常驻 worker 进程（类级单例，跨实例复用）
    _queue = None                     # 读取线程 → 应答队列
    _lock = threading.Lock()
    _reader = None
    _stderr_tail = None               # 抽干 stderr 后的尾部缓冲（诊断用）

    @classmethod
    def _tail(cls) -> str:
        return "\n".join(cls._stderr_tail or ())

    def _check_ready(self):
        py = config.ASR_VENV_PYTHON
        if not py.is_file():
            raise ASRNotReadyError(
                f"asr-venv 未就绪（缺少 {py}）。请先完成本地 FunASR 环境安装"
                "（见 docs/asr-onboarding.md 路线B），或改 ASR_PROVIDER=mock。"
            )
        funasr_pkg = py.parent.parent / "Lib" / "site-packages" / "funasr"
        if not funasr_pkg.exists():
            raise ASRNotReadyError(
                "asr-venv 已存在但 funasr 尚未安装完成（后台安装 job 未结束）。"
                "待打印 FUNASR_SETUP_OK 后重试，或改 ASR_PROVIDER=mock。"
            )

    @staticmethod
    def _env() -> dict:
        return {**os.environ,
                "FUNASR_DEVICE": config.FUNASR_DEVICE,
                "FUNASR_MODEL": config.FUNASR_MODEL,
                # 子进程 stdout 必须 UTF-8，否则 Windows 管道用 cp936 编码中文 JSON，
                # 父进程按 utf-8 解码会崩溃（AttributeError: 'NoneType' object has no attribute 'strip'）
                "PYTHONIOENCODING": "utf-8",
                # 权重缓存必须避开 ~/.cache/modelscope（本机 ACL WinError 5）
                "MODELSCOPE_CACHE": str(config.MODELSCOPE_CACHE)}

    @staticmethod
    def _serve_enabled() -> bool:
        return os.environ.get("FUNASR_SERVE", "1").strip().lower() not in ("0", "false", "no")

    def prewarm(self) -> None:
        """预加载常驻 worker（后端启动后台线程调）；一次性模式（FUNASR_SERVE=0）下无操作。"""
        if self._serve_enabled():
            with FunASR._lock:
                self._ensure_serve()

    def _ensure_serve(self):
        """拉起（或复用）常驻 worker；就绪握手失败则抛 ASRError。"""
        proc = FunASR._proc
        if proc is not None and proc.poll() is None:
            return proc
        proc = subprocess.Popen(
            [str(config.ASR_VENV_PYTHON), str(config.FUNASR_WORKER), "--serve"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1, env=self._env(),
        )
        # stderr 必须持续抽干：funasr 日志写满 64 KB 管道缓冲会让子进程阻塞在 write，
        # 父进程却在等 stdout 应答 → 死锁（12/21 实测）。
        FunASR._stderr_tail = deque(maxlen=120)

        def _drain():
            for line in proc.stderr:
                FunASR._stderr_tail.append(line.rstrip())

        threading.Thread(target=_drain, daemon=True).start()
        ready = proc.stdout.readline()
        try:
            handshake = json.loads(ready)
            if not handshake.get("ready"):
                raise ValueError(ready[:200])
        except (json.JSONDecodeError, ValueError) as e:
            with contextlib.suppress(Exception):
                proc.kill()
            raise ASRError(f"funasr 常驻 worker 启动握手失败: {e}; "
                           f"stderr 尾部: {self._tail()[-1500:]}")
        FunASR._proc = proc
        FunASR._queue = queue.Queue()
        FunASR._load_s = (handshake.get("meta") or {}).get("load_s")

        def _pump():
            for line in proc.stdout:
                FunASR._queue.put(line)
            FunASR._queue.put(None)  # EOF 哨兵

        FunASR._reader = threading.Thread(target=_pump, daemon=True)
        FunASR._reader.start()
        return proc

    def _serve_transcribe(self, audio_path: str, hotwords: list[str]) -> list[dict]:
        with FunASR._lock:
            proc = self._ensure_serve()
            req = json.dumps({"audio": str(audio_path), "hotwords": hotwords},
                             ensure_ascii=False)
            try:
                proc.stdin.write(req + "\n")
                proc.stdin.flush()
            except (BrokenPipeError, OSError) as e:
                FunASR._proc = None
                raise ASRError(f"funasr 常驻 worker 写入失败: {e}")
            try:
                line = FunASR._queue.get(timeout=config.FUNASR_TIMEOUT_S)
            except queue.Empty:
                with contextlib.suppress(Exception):
                    proc.kill()
                FunASR._proc = None
                raise ASRError(f"funasr 常驻 worker 超时（{config.FUNASR_TIMEOUT_S}s）")
            if line is None:
                FunASR._proc = None
                raise ASRError(f"funasr 常驻 worker 意外退出; "
                               f"stderr 尾部: {self._tail()[-1500:]}")
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as e:
                raise ASRError(f"funasr 常驻 worker 应答解析失败: {e}; 尾部: {line[-200:]}")
            if not payload.get("ok", True):
                raise ASRError(f"funasr 转写失败: {payload.get('error', '')[:400]}")
            meta = payload.get("meta") or {}
            meta["warm"] = True
            meta["cold_load_s"] = FunASR._load_s
            self.last_meta = meta
            return payload["sentences"]

    def _one_shot(self, audio_path: str, hotwords: list[str]) -> list[dict]:
        proc = subprocess.run(
            [str(config.ASR_VENV_PYTHON), str(config.FUNASR_WORKER),
             str(audio_path), json.dumps(hotwords, ensure_ascii=False)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=config.FUNASR_TIMEOUT_S, env=self._env(),
        )
        if proc.returncode != 0:
            raise ASRError(f"funasr_worker 退出码 {proc.returncode}: "
                           f"{(proc.stderr or '')[-1500:]}")
        if not proc.stdout or not proc.stdout.strip():
            raise ASRError("funasr_worker 无 stdout：" + (proc.stderr or "")[-1500:])
        try:
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
        except (json.JSONDecodeError, IndexError) as e:
            raise ASRError(f"funasr_worker 输出解析失败: {e}; stdout 尾部: "
                           f"{(proc.stdout or '')[-300:]}")
        meta = payload.get("meta") or {}
        meta["warm"] = False
        self.last_meta = meta
        return payload["sentences"]

    def transcribe(self, audio_path: str, hotwords=None, **kw) -> list[dict]:
        self._check_ready()
        hw = [h for h in (hotwords or []) if h]
        if self._serve_enabled():
            try:
                return self._serve_transcribe(audio_path, hw)
            except ASRError:
                raise
            except Exception as e:  # noqa: BLE001 —— 常驻异常回退一次性，别让路线整体不可用
                print(f"WARN: funasr 常驻模式异常，回退一次性子进程: {e}", file=sys.stderr)
        return self._one_shot(audio_path, hw)

_PROVIDERS = {"mock": MockASR, "cloud": CloudASR, "funasr": FunASR}


def _shutdown_workers() -> None:
    """进程退出时收掉常驻 funasr worker（避免孤儿进程占内存/句柄）。"""
    proc = FunASR._proc
    if proc is not None and proc.poll() is None:
        with contextlib.suppress(Exception):
            proc.terminate()


atexit.register(_shutdown_workers)


def get_asr(provider: str | None = None) -> BaseASR:
    """工厂：默认读 .env 的 ASR_PROVIDER（未配置=mock）。未知值明确报错。"""
    name = (provider or config.ASR_PROVIDER or "mock").lower()
    if name not in _PROVIDERS:
        raise ASRConfigError(f"未知 ASR_PROVIDER={name}（可选 mock|cloud|funasr）")
    return _PROVIDERS[name]()
