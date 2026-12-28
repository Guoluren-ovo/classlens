# -*- coding: utf-8 -*-
"""契约测试：逐路由校验响应结构与 openapi.yaml（v0.2.1 已冻结）一致。

覆盖：上传/建任务/轮询/结果/疑点锚/纠错回写/统计曲线/即焚 DELETE/媒体 Range，
以及 409 带 jobId（v0.2.1 修订）、纠错曲线单调性、失败任务同样即焚。

运行：classlens/.venv/Scripts/python.exe -m pytest tests/contract -v
"""
from __future__ import annotations

import io
import json
import os
import sqlite3
import tempfile
import time
import uuid
import wave
from datetime import datetime
from pathlib import Path

import pytest
import yaml

# ---- 必须在 import server 之前固定测试环境（独立数据目录、快进流水线、mock ASR）----
_TEST_DATA_DIR = tempfile.mkdtemp(prefix="classlens-contract-")
os.environ["CLASSLENS_DATA_DIR"] = _TEST_DATA_DIR
os.environ["CLASSLENS_STAGE_DELAY"] = "0.02"
os.environ["ASR_PROVIDER"] = "mock"
# 本机 .env 可能配了真模型（AI_PROVIDER=dashscope / OCR_PROVIDER=dashscope-vl）：
# 测试一律默认 mock，避免本地跑 pytest 时意外打真实网络；需要验证真 provider 的用例显式 monkeypatch。
os.environ.setdefault("AI_PROVIDER", "mock")
os.environ.setdefault("OUTLINE_PROVIDER", "mock")
os.environ.setdefault("OCR_PROVIDER", "mock")

from fastapi.testclient import TestClient  # noqa: E402

from server import config, pipeline, storage  # noqa: E402
from server.app import app  # noqa: E402

CLASSLENS_ROOT = Path(__file__).resolve().parents[2]
# 契约快照入仓（docs/contract/openapi.yaml，与 Desktop 原件 v0.2.1 同字节；MR#4 合并后回写原件），CI 不依赖个人目录；
# CLASSLENS_CONTRACT 可覆盖指向 Desktop 原件（只读参考）
CONTRACT_PATH = Path(os.environ.get(
    "CLASSLENS_CONTRACT",
    str(CLASSLENS_ROOT / "docs" / "contract" / "openapi.yaml")))
SAMPLES = CLASSLENS_ROOT / "server" / "samples"

SPEC = yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))
SCHEMAS = SPEC["components"]["schemas"]
SLIDES_JSON = (SAMPLES / "slides_pages.json").read_text(encoding="utf-8")
SAMPLE_SENTENCES = json.loads(
    (SAMPLES / "transcript.json").read_text(encoding="utf-8"))["sentences"]
SAMPLE_END = max(s["endMs"] for s in SAMPLE_SENTENCES)  # 250000ms


# ---------- openapi schema 校验器（$ref/allOf/required/enum/nullable） ----------

def _resolve(schema: dict) -> dict:
    while "$ref" in schema:
        name = schema["$ref"].split("/")[-1]
        schema = SCHEMAS[name]
    return schema


def assert_schema(value, schema, where="response"):
    schema = _resolve(schema)
    if "allOf" in schema:
        for sub in schema["allOf"]:
            assert_schema(value, sub, where)
        return
    if value is None:
        assert schema.get("nullable"), f"{where}: 非 nullable 字段出现 null"
        return
    t = schema.get("type")
    if t == "object":
        assert isinstance(value, dict), f"{where}: 期望 object，得到 {type(value)}"
        for req in schema.get("required", []):
            assert req in value, f"{where}: 缺少必填字段 {req}"
        for key, sub in schema.get("properties", {}).items():
            if key in value:
                assert_schema(value[key], sub, f"{where}.{key}")
    elif t == "array":
        assert isinstance(value, list), f"{where}: 期望 array"
        if "items" in schema:
            for i, item in enumerate(value):
                assert_schema(item, schema["items"], f"{where}[{i}]")
    elif t == "string":
        assert isinstance(value, str), f"{where}: 期望 string"
        if schema.get("format") == "date-time":
            datetime.fromisoformat(value.replace("Z", "+00:00"))
    elif t == "integer":
        assert isinstance(value, int) and not isinstance(value, bool), \
            f"{where}: 期望 integer，得到 {value!r}"
    elif t == "number":
        assert isinstance(value, (int, float)) and not isinstance(value, bool), \
            f"{where}: 期望 number"
    elif t == "boolean":
        assert isinstance(value, bool), f"{where}: 期望 boolean"
    if "enum" in schema:
        assert value in schema["enum"], f"{where}: {value!r} 不在 enum {schema['enum']}"


def resp_schema(path: str, method: str, status: str) -> dict:
    return SPEC["paths"][path][method]["responses"][status]["content"][
        "application/json"]["schema"]


def assert_error(resp, status: int):
    assert resp.status_code == status, resp.text
    assert_schema(resp.json(), resp_schema_error(status), "Error")
    body = resp.json()
    assert body.get("requestId"), "Error 必须带 requestId"


def resp_schema_error(status: str) -> dict:
    return {"$ref": "#/components/schemas/Error"}


# ---------- 工具 ----------

def wav_bytes(seconds: float, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return buf.getvalue()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


def upload(client, lesson_id, kind, filename, content, mime=None):
    return client.post("/api/v1/uploads",
                       data={"lessonId": lesson_id, "kind": kind},
                       files={"file": (filename, content,
                                       mime or "application/octet-stream")})


def new_lesson(client, seconds=30.0, with_slides=True):
    """上传音频(+课件)，返回 (lessonId, audioAssetId, slidesAssetId|None)。"""
    lid = new_id("ls")
    audio = wav_bytes(seconds)
    r = upload(client, lid, "audio", "lesson.wav", audio, "audio/wav")
    assert r.status_code == 201, r.text
    slides_id = None
    if with_slides:
        r2 = upload(client, lid, "slides", "slides.json",
                    SLIDES_JSON.encode("utf-8"), "application/json")
        assert r2.status_code == 201, r2.text
        slides_id = r2.json()["assetId"]
    return lid, r.json()["assetId"], slides_id


def create_job(client, lid, audio_id, slides_id=None, course_id=None, options=None):
    body = {"lessonId": lid, "audioAssetId": audio_id}
    if slides_id:
        body["slidesAssetId"] = slides_id
    if course_id:
        body["courseId"] = course_id
    if options is not None:
        body["options"] = options
    return client.post("/api/v1/jobs", json=body)


def wait_status(client, job_id, want=("done",), timeout=30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get(f"/api/v1/jobs/{job_id}")
        assert r.status_code == 200, r.text
        job = r.json()
        if job["status"] in want:
            return job
        if job["status"] == "failed" and "failed" not in want:
            pytest.fail(f"任务意外失败: {job.get('error')}")
        time.sleep(0.05)
    pytest.fail(f"任务 {job_id} 在 {timeout}s 内未到 {want}")


def audio_path_of(lesson_id) -> Path:
    conn = sqlite3.connect(config.DB_PATH)
    try:
        row = conn.execute(
            "SELECT path FROM assets WHERE lesson_id=? AND kind='audio' "
            "ORDER BY created_at DESC LIMIT 1", (lesson_id,)).fetchone()
        return Path(row[0]) if row else None
    finally:
        conn.close()


def scaled(ms: int, seconds: float) -> int:
    return int(round(ms * (seconds * 1000) / SAMPLE_END))


# ---------- 基础 ----------

def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["asrProvider"] == "mock"


# ---------- uploads ----------

def test_upload_audio_asset_schema(client):
    lid = new_id("ls")
    audio = wav_bytes(30)
    r = upload(client, lid, "audio", "lesson.wav", audio, "audio/wav")
    assert r.status_code == 201, r.text
    assert_schema(r.json(), resp_schema("/api/v1/uploads", "post", "201"), "Asset")
    a = r.json()
    assert a["kind"] == "audio" and a["lessonId"] == lid
    assert a["size"] == len(audio)
    assert a["mime"] == "audio/wav"
    assert a["durationMs"] == 30000
    assert a["audioUrl"] == f"/api/v1/media/{lid}/audio"


def test_upload_slides_asset_schema(client):
    lid = new_id("ls")
    r = upload(client, lid, "slides", "slides.json",
               SLIDES_JSON.encode("utf-8"), "application/json")
    assert r.status_code == 201, r.text
    assert_schema(r.json(), resp_schema("/api/v1/uploads", "post", "201"), "Asset")
    assert r.json()["pageCount"] == 3


def test_upload_invalid_kind_400(client):
    r = upload(client, new_id("ls"), "document", "x.mp4", b"123")
    assert_error(r, 400)


def test_upload_bad_audio_ext_400(client):
    r = upload(client, new_id("ls"), "audio", "x.txt", b"123")
    assert_error(r, 400)


def test_upload_missing_fields_400(client):
    r = client.post("/api/v1/uploads", data={"kind": "audio"})
    assert_error(r, 400)


def test_upload_too_large_413(client, monkeypatch):
    monkeypatch.setattr(config, "MAX_UPLOAD_BYTES", 1024)
    r = upload(client, new_id("ls"), "audio", "big.wav", wav_bytes(1))
    assert_error(r, 413)


def test_upload_invalid_slides_json_400(client):
    r = upload(client, new_id("ls"), "slides", "bad.json", b"{oops")
    assert_error(r, 400)


# ---------- jobs ----------

def test_job_422_unknown_lesson(client):
    r = create_job(client, new_id("ls"), "ast_nonexistent")
    assert_error(r, 422)


def test_job_422_missing_audio_asset_id(client):
    r = client.post("/api/v1/jobs", json={"lessonId": new_id("ls")})
    assert_error(r, 422)


def test_job_422_bad_retention(client):
    lid, aid, sid = new_lesson(client, seconds=5)
    r = create_job(client, lid, aid, sid, options={"audioRetention": "forever"})
    assert_error(r, 422)


def test_job_404_unknown(client):
    r = client.get("/api/v1/jobs/job_nonexistent")
    assert_error(r, 404)


def test_job_full_lifecycle_result_schema_and_burn(client):
    """全链路：202→轮询 done→LessonResult 结构/对齐语义→ephemeral 即焚→410。"""
    seconds = 30.0
    lid, aid, sid = new_lesson(client, seconds=seconds)
    course = new_id("crs")
    r = create_job(client, lid, aid, sid, course_id=course)
    assert r.status_code == 202, r.text
    assert_schema(r.json(), resp_schema("/api/v1/jobs", "post", "202"), "Job")
    job_id = r.json()["jobId"]

    job = wait_status(client, job_id)
    assert_schema(job, resp_schema("/api/v1/jobs/{jobId}", "get", "200"), "Job")
    assert job["progress"] == 100 and job["finishedAt"]
    result = job["result"]
    assert_schema(result, resp_schema("/api/v1/lessons/{lessonId}/result",
                                      "get", "200"), "LessonResult")

    # 结果刷新端点与 job.result 一致
    r2 = client.get(f"/api/v1/lessons/{lid}/result")
    assert r2.status_code == 200
    assert r2.json() == result

    # 对齐语义（MockASR 文本=样例，DP 结果确定）：3页、回翻、2个gap拓展段
    assert result["lessonId"] == lid and result["courseId"] == course
    assert result["durationMs"] == 30000 and result["slidesPageCount"] == 3
    assert len(result["sentences"]) == 15
    by_id = {s["id"]: s for s in result["sentences"]}
    expect_pages = {**{f"s_{i}": 1 for i in range(1, 5)},
                    **{f"s_{i}": 2 for i in range(5, 9)},
                    "s_9": None,
                    **{f"s_{i}": 3 for i in range(10, 14)},
                    "s_14": 2, "s_15": None}
    for sid, pg in expect_pages.items():
        assert by_id[sid]["pageNo"] == pg, f"{sid} 页锚错误"
    assert by_id["s_14"]["alignState"] == "backtrack"
    assert by_id["s_9"]["alignState"] == "gap"
    assert by_id["s_15"]["alignState"] == "gap"
    # 时间轴按音频时长等比缩放
    assert by_id["s_1"]["startMs"] == scaled(SAMPLE_SENTENCES[0]["startMs"], seconds)

    assert len(result["pages"]) == 3
    p2 = next(p for p in result["pages"] if p["pageNo"] == 2)
    assert p2["revisited"] is True
    for p in result["pages"]:
        assert p["confidence"] >= 0.6  # 校准到契约尺度后页置信度
        for q in p["quotes"]:
            assert q["sentenceId"] in by_id
            assert q["startMs"] == by_id[q["sentenceId"]]["startMs"]
        for pt in p["points"]:
            assert pt["citations"] and all(c in by_id for c in pt["citations"])

    ext_ids = [e["sentenceIds"] for e in result["extensions"]]
    assert ["s_9"] in ext_ids and ["s_15"] in ext_ids
    kinds = {tuple(e["sentenceIds"]): e["kind"] for e in result["extensions"]}
    assert kinds[("s_9",)] == "digression"   # 作业提醒
    assert kinds[("s_15",)] == "board"       # 板书推导

    # 可信度报告与实体严格一致；样例唯一低置信句 s_8(0.55)
    t = result["trustReport"]
    assert t["sentenceCount"] == 15
    assert t["lowConfidenceSentences"] == 1 and t["highConfidenceSentences"] == 14
    assert by_id["s_8"]["confidence"] < 0.6
    assert t["boundaryCount"] == 3 and t["extensionSentenceCount"] == 2

    # 云端即焚：ephemeral 完成后服务端音频文件必须不存在
    assert result["audioPolicy"]["retention"] == "ephemeral"
    assert result["audioPolicy"]["serverDeletedAt"]
    assert not audio_path_of(lid).exists()
    r3 = client.get(f"/api/v1/media/{lid}/audio")
    assert_error(r3, 410)


def test_job_409_carries_jobid(client, monkeypatch):
    """v0.2.1：409 = allOf[Error, {jobId 必填}]，前端改轮询已有任务。"""
    monkeypatch.setattr(config, "STAGE_DELAY", 1.5)
    lid, aid, sid = new_lesson(client, seconds=5)
    r1 = create_job(client, lid, aid, sid)
    assert r1.status_code == 202, r1.text
    first_id = r1.json()["jobId"]
    r2 = create_job(client, lid, aid, sid)
    assert r2.status_code == 409, r2.text
    assert_schema(r2.json(), resp_schema("/api/v1/jobs", "post", "409"), "409")
    assert r2.json()["jobId"] == first_id
    assert r2.json()["requestId"]
    wait_status(client, first_id, timeout=60)


def test_job_without_slides_all_gap(client):
    lid, aid, _ = new_lesson(client, seconds=10, with_slides=False)
    r = create_job(client, lid, aid)
    assert r.status_code == 202
    job = wait_status(client, r.json()["jobId"])
    result = job["result"]
    assert_schema(result, resp_schema("/api/v1/lessons/{lessonId}/result",
                                      "get", "200"), "LessonResult")
    assert result["pages"] == []
    assert "slidesPageCount" not in result
    assert all(s["pageNo"] is None and s["alignState"] == "gap"
               for s in result["sentences"])
    covered = [sid for e in result["extensions"] for sid in e["sentenceIds"]]
    assert sorted(covered) == sorted(s["id"] for s in result["sentences"])


def test_hotwords_boost_mock_confidence(client):
    lid, aid, sid = new_lesson(client, seconds=30)
    r = create_job(client, lid, aid, sid, options={"hotwords": ["洛必达"]})
    assert r.status_code == 202
    job = wait_status(client, r.json()["jobId"])
    by_id = {s["id"]: s for s in job["result"]["sentences"]}
    boosted = 0
    for i, sample in enumerate(SAMPLE_SENTENCES, 1):
        if "洛必达" in sample["text"]:
            expect = min(0.99, sample["confidence"] + 0.05)
            assert by_id[f"s_{i}"]["confidence"] == pytest.approx(expect, abs=1e-3)
            boosted += 1
    assert boosted > 0, "样例中应存在含「洛必达」的句子"


def test_failed_job_burns_audio_and_reports_error(client, monkeypatch):
    lid, aid, sid = new_lesson(client, seconds=5)

    def boom():
        raise pipeline.ASRError("模拟 ASR 故障")

    monkeypatch.setattr(pipeline, "get_asr", boom)
    r = create_job(client, lid, aid, sid)
    assert r.status_code == 202
    job = wait_status(client, r.json()["jobId"], want=("failed",))
    assert_schema(job, resp_schema("/api/v1/jobs/{jobId}", "get", "200"), "Job")
    assert job["error"]["code"] == "ASR_FAILED"
    assert "模拟 ASR 故障" in job["error"]["message"]
    assert not audio_path_of(lid).exists()  # failed 同样即焚


# ---------- marks ----------

def test_marks_before_and_after_job(client):
    seconds = 30.0
    lid, aid, sid = new_lesson(client, seconds=seconds)
    s8 = SAMPLE_SENTENCES[7]
    at_inside = scaled((s8["startMs"] + s8["endMs"]) // 2, seconds)
    r = client.post(f"/api/v1/lessons/{lid}/marks", json={"marks": [
        {"atMs": at_inside, "note": "这里没听懂"}, {"atMs": 0}]})
    assert r.status_code == 200 and r.json() == {"saved": 2}

    rj = create_job(client, lid, aid, sid)
    job = wait_status(client, rj.json()["jobId"])
    doubts = job["result"]["doubts"]
    assert len(doubts) == 2
    assert doubts[0]["markId"] == "mk_01" and doubts[1]["markId"] == "mk_02"
    assert doubts[0]["sentenceId"] == "s_8"      # 句内命中
    assert doubts[0]["note"] == "这里没听懂"
    assert doubts[0]["pageNo"] == 2

    # 完成后再补一个疑点锚 → 立即写回结果
    r2 = client.post(f"/api/v1/lessons/{lid}/marks",
                     json={"marks": [{"atMs": scaled(215000, seconds)}]})
    assert r2.status_code == 200 and r2.json() == {"saved": 1}
    result = client.get(f"/api/v1/lessons/{lid}/result").json()
    assert len(result["doubts"]) == 3
    assert result["doubts"][2]["markId"] == "mk_03"
    assert result["doubts"][2]["sentenceId"] == "s_14"  # 回翻句


def test_marks_404_and_400(client):
    r = client.post(f"/api/v1/lessons/{new_id('ls')}/marks",
                    json={"marks": [{"atMs": 1}]})
    assert_error(r, 404)
    lid, _, _ = new_lesson(client, seconds=5)
    r2 = client.post(f"/api/v1/lessons/{lid}/marks", json={"marks": []})
    assert_error(r2, 400)
    r3 = client.post(f"/api/v1/lessons/{lid}/marks", json={"marks": [{"atMs": -1}]})
    assert_error(r3, 400)


# ---------- corrections ----------

def test_corrections_flow_and_learned_words(client):
    seconds = 30.0
    lid, aid, sid = new_lesson(client, seconds=seconds)
    course = new_id("crs")
    rj = create_job(client, lid, aid, sid, course_id=course)
    job = wait_status(client, rj.json()["jobId"])
    old_text = job["result"]["sentences"][6]["text"]  # s_7
    client.post(f"/api/v1/lessons/{lid}/marks", json={"marks": [{"atMs": 100}]})
    new_start = scaled(70000, seconds) + 500
    r = client.patch(f"/api/v1/lessons/{lid}/corrections", json={
        "textFixes": [{"sentenceId": "s_7",
                       "text": old_text + "，这是洛必达法则的前提"}],
        "anchorFixes": [{"pageNo": 2, "startMs": new_start}],
        "doubtResolves": ["mk_01"],
    })
    assert r.status_code == 200, r.text
    assert_schema(r.json(), resp_schema("/api/v1/lessons/{lessonId}/corrections",
                                        "patch", "200"), "CorrectionResponse")
    body = r.json()
    assert body["applied"] == 3
    assert body["wordlistUpdated"] is True
    assert "洛必达法则" in body["learnedWords"]
    assert "已学会" in body["message"]

    result = client.get(f"/api/v1/lessons/{lid}/result").json()
    s7 = next(s for s in result["sentences"] if s["id"] == "s_7")
    assert s7["corrected"] is True and "洛必达法则" in s7["text"]
    p2 = next(p for p in result["pages"] if p["pageNo"] == 2)
    assert p2["startMs"] == new_start
    assert result["doubts"][0]["resolved"] is True

    # 课程词表沉淀：同课程下一任务自动带上热词（mock 下可观测 conf+0.05）
    learned_words = body["learnedWords"]
    lid2, aid2, sid2 = new_lesson(client, seconds=seconds)
    rj2 = create_job(client, lid2, aid2, sid2, course_id=course)
    job2 = wait_status(client, rj2.json()["jobId"])
    boosted = 0
    for i, sample in enumerate(SAMPLE_SENTENCES, 1):
        if any(w in sample["text"] for w in learned_words):
            s = job2["result"]["sentences"][i - 1]
            assert s["confidence"] == pytest.approx(
                min(0.99, sample["confidence"] + 0.05), abs=1e-3)
            boosted += 1
    assert boosted > 0, "沉淀词应命中样例中的句子（如 s_5 含「洛必达法则」）"


def test_corrections_404_without_result(client):
    lid, _, _ = new_lesson(client, seconds=5)
    r = client.patch(f"/api/v1/lessons/{lid}/corrections",
                     json={"textFixes": [{"sentenceId": "s_1", "text": "x"}]})
    assert_error(r, 404)


def test_corrections_400_bad_body(client):
    lid, aid, sid = new_lesson(client, seconds=5)
    job = wait_status(client, create_job(client, lid, aid, sid).json()["jobId"])
    assert job["status"] == "done"
    r = client.patch(f"/api/v1/lessons/{lid}/corrections",
                     json={"textFixes": [{"sentenceId": 123}]})
    assert_error(r, 400)


# ---------- stats（每百句纠错数曲线） ----------

def test_stats_curve_monotonic(client):
    course = new_id("crs")
    counts = []
    for n_fix in (6, 1):  # 先多后少 → 曲线应单调不增（产品目标：越用越准）
        lid, aid, sid = new_lesson(client, seconds=10)
        job = wait_status(client, create_job(client, lid, aid, sid,
                                             course_id=course).json()["jobId"])
        assert job["status"] == "done"
        fixes = [{"sentenceId": f"s_{i}",
                  "text": job["result"]["sentences"][i - 1]["text"] + "（订正）"}
                 for i in range(1, n_fix + 1)]
        r = client.patch(f"/api/v1/lessons/{lid}/corrections", json={"textFixes": fixes})
        assert r.status_code == 200 and r.json()["applied"] == n_fix
        counts.append((lid, n_fix))
        time.sleep(1.1)  # createdAt 秒级分辨率，保证课时先后有序

    r = client.get(f"/api/v1/courses/{course}/stats")
    assert r.status_code == 200, r.text
    assert_schema(r.json(), resp_schema("/api/v1/courses/{courseId}/stats",
                                        "get", "200"), "CourseStats")
    stats = r.json()
    assert stats["courseId"] == course
    assert [s["lessonId"] for s in stats["sessions"]] == [lid for lid, _ in counts]
    per100 = []
    for session, (lid, n_fix) in zip(stats["sessions"], counts):
        assert session["sentenceCount"] == 15
        assert session["correctionCount"] == n_fix
        assert session["correctionsPer100"] == round(n_fix * 100 / 15, 2)
        per100.append(session["correctionsPer100"])
    assert per100 == sorted(per100, reverse=True), "每百句纠错数曲线应单调不增"


def test_stats_404_unknown_course(client):
    r = client.get(f"/api/v1/courses/{new_id('crs')}/stats")
    assert_error(r, 404)


# ---------- keep 保留 + Range 播放 + 手动 DELETE ----------

def test_keep_retention_media_range_and_delete(client):
    lid, aid, sid = new_lesson(client, seconds=5)
    audio = wav_bytes(5)
    rj = create_job(client, lid, aid, sid, options={"audioRetention": "keep"})
    job = wait_status(client, rj.json()["jobId"])
    assert job["result"]["audioPolicy"]["retention"] == "keep"
    assert job["result"]["audioPolicy"]["serverDeletedAt"] is None
    path = audio_path_of(lid)
    assert path.is_file()  # keep 模式任务完成后不删

    r = client.get(f"/api/v1/media/{lid}/audio")
    assert r.status_code == 200
    assert r.headers["accept-ranges"] == "bytes"
    assert r.content == path.read_bytes()

    r = client.get(f"/api/v1/media/{lid}/audio", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206
    assert len(r.content) == 100
    assert r.headers["content-range"] == f"bytes 0-99/{path.stat().st_size}"

    r = client.get(f"/api/v1/media/{lid}/audio", headers={"Range": "bytes=-50"})
    assert r.status_code == 206 and len(r.content) == 50

    r = client.delete(f"/api/v1/lessons/{lid}/audio")
    assert r.status_code == 204 and r.content == b""
    assert not path.exists()
    assert_error(client.get(f"/api/v1/media/{lid}/audio"), 410)
    # 幂等：再删一次仍 204
    assert client.delete(f"/api/v1/lessons/{lid}/audio").status_code == 204
    result = client.get(f"/api/v1/lessons/{lid}/result").json()
    assert result["audioPolicy"]["serverDeletedAt"]


def test_media_404_unknown_lesson(client):
    r = client.get(f"/api/v1/media/{new_id('ls')}/audio")
    assert_error(r, 404)


def test_result_404_unknown_lesson(client):
    r = client.get(f"/api/v1/lessons/{new_id('ls')}/result")
    assert_error(r, 404)


def test_delete_audio_404_unknown_lesson(client):
    r = client.delete(f"/api/v1/lessons/{new_id('ls')}/audio")
    assert_error(r, 404)


# ---------- 静音 = 合法空输入（v0.2.1 集成期语义修订） ----------

def test_silence_job_done_empty_result(client, monkeypatch):
    """纯静音音频：job done，空转写/空页锚，trustReport 全 0 + note，即焚照旧。"""
    from server import asr as asr_mod

    class _SilenceASR(asr_mod.BaseASR):
        name = "silence-stub"

        def transcribe(self, audio_path, hotwords=None, **kw):
            return []

    monkeypatch.setattr(pipeline, "get_asr", lambda: _SilenceASR())
    lid, aid, sid = new_lesson(client, seconds=5)
    r = create_job(client, lid, aid, sid)
    assert r.status_code == 202
    job = wait_status(client, r.json()["jobId"])
    assert job["status"] == "done"
    assert_schema(job, resp_schema("/api/v1/jobs/{jobId}", "get", "200"), "Job")
    result = job["result"]
    assert_schema(result, resp_schema("/api/v1/lessons/{lessonId}/result",
                                      "get", "200"), "LessonResult")
    assert result["sentences"] == []
    assert result["pages"] == []
    assert result["extensions"] == []
    assert result["durationMs"] == 5000
    t = result["trustReport"]
    for k in ("sentenceCount", "lowConfidenceSentences", "highConfidenceSentences",
              "boundaryCount", "extensionSentenceCount"):
        assert t[k] == 0, f"trustReport.{k} 应为 0"
    assert t["note"] == "no_valid_speech"
    # 即焚不受空结果影响
    assert result["audioPolicy"]["retention"] == "ephemeral"
    assert result["audioPolicy"]["serverDeletedAt"]
    assert not audio_path_of(lid).exists()
    assert_error(client.get(f"/api/v1/media/{lid}/audio"), 410)
    # 结果刷新端点一致
    r2 = client.get(f"/api/v1/lessons/{lid}/result")
    assert r2.status_code == 200 and r2.json() == result


class _FakeResp:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = json.dumps(self._payload, ensure_ascii=False)

    def json(self):
        return self._payload


def _fake_dashscope_client(task_output: dict):
    """伪造 httpx.Client：getPolicy→OSS 上传→提交任务→轮询返回指定 output。"""
    import httpx

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, **kw):
            if url.endswith("/uploads"):
                return _FakeResp(200, {"data": {
                    "upload_dir": "tmp-dir", "oss_access_key_id": "fake-ak",
                    "policy": "fake-policy", "signature": "fake-sig",
                    "upload_host": "https://fake-oss.invalid"}})
            if "/tasks/" in url:
                return _FakeResp(200, {"output": task_output})
            return _FakeResp(404, {})

        def post(self, url, **kw):
            if url == "https://fake-oss.invalid":
                return _FakeResp(200)
            if url.endswith("/transcription"):
                return _FakeResp(200, {"output": {"task_id": "t-fake"}})
            return _FakeResp(404, {})

    return _FakeClient


@pytest.mark.parametrize("code,expect_empty", [
    ("SUCCESS_WITH_NO_VALID_FRAGMENT", True),   # 静音 → 空转写 []
    ("INTERNAL_ERROR", False),                  # 其余 FAILED 仍 ASR_FAILED
])
def test_cloud_failed_code_mapping(monkeypatch, tmp_path, code, expect_empty):
    from server import asr as asr_mod

    monkeypatch.setattr(config, "ASR_API_KEY", "sk-test-dummy")
    wav = tmp_path / "silence.wav"
    wav.write_bytes(wav_bytes(1.0))
    monkeypatch.setattr(
        "httpx.Client",
        _fake_dashscope_client({"task_status": "FAILED", "code": code,
                                "message": "fake", "request_id": "req-fake"}))
    cloud = asr_mod.CloudASR()
    if expect_empty:
        assert cloud.transcribe(str(wav)) == []
    else:
        with pytest.raises(asr_mod.ASRError):
            cloud.transcribe(str(wav))


def test_cloud_succeeded_empty_transcript_returns_empty(monkeypatch, tmp_path):
    """SUCCEEDED 但句级结果为空（另一种静音形态）同样返回 []。"""
    from server import asr as asr_mod

    monkeypatch.setattr(config, "ASR_API_KEY", "sk-test-dummy")
    wav = tmp_path / "silence.wav"
    wav.write_bytes(wav_bytes(1.0))

    fake_cls = _fake_dashscope_client({
        "task_status": "SUCCEEDED",
        "results": [{"subtask_status": "SUCCEEDED",
                     "transcription_url": "https://fake-result.invalid/doc.json"}]})
    orig_get = fake_cls.get

    def get_with_doc(self, url, **kw):
        if url == "https://fake-result.invalid/doc.json":
            return _FakeResp(200, {"transcripts": [{"sentences": []}]})
        return orig_get(self, url, **kw)

    fake_cls.get = get_with_doc
    monkeypatch.setattr("httpx.Client", fake_cls)
    assert asr_mod.CloudASR().transcribe(str(wav)) == []
