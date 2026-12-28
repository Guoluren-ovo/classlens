# -*- coding: utf-8 -*-
"""视频→PPT 契约测试（契约 v0.4.0-draft；设计文档 2026-12-21-video2ppt §4）。

复用 test_contract 的环境准备（临时 DATA_DIR / mock ASR / 快进流水线）、schema
校验器与 helpers。fixture=tools/fixtures/sample_video.mp4（12s、3 稳定画面、
切点 4s/8s、正弦音轨）。全离线 mock 链：OCR_PROVIDER/OUTLINE_PROVIDER 默认 mock。

运行：classlens/.venv/Scripts/python.exe -m pytest tests/contract -q
"""
from __future__ import annotations

import io
import re
import sqlite3
import time
from pathlib import Path

import pytest

# 先导入 base：它在 import 时设置 CLASSLENS_DATA_DIR / ASR_PROVIDER 等环境变量
import test_contract as base
from test_contract import (assert_error, assert_schema, client, new_id,  # noqa: F401
                           resp_schema, upload, wait_status, wav_bytes)
from server import config  # noqa: E402

API = "/api/v1"
SAMPLE_VIDEO = base.CLASSLENS_ROOT / "tools" / "fixtures" / "sample_video.mp4"
PPTX_MIME = ("application/vnd.openxmlformats-officedocument"
             ".presentationml.presentation")


# ---------- helpers ----------

def upload_video(client, lid):
    r = upload(client, lid, "video", "sample_video.mp4",
               SAMPLE_VIDEO.read_bytes(), "video/mp4")
    assert r.status_code == 201, r.text
    return r.json()


def video_job(client, lid, video_id, options=None, title=None):
    body = {"lessonId": lid, "type": "video2lesson", "videoAssetId": video_id}
    if options is not None:
        body["options"] = options
    if title:
        body["title"] = title
    r = client.post(f"{API}/jobs", json=body)
    assert r.status_code == 202, r.text
    return r.json()


def result_of(client, lid):
    r = client.get(f"{API}/lessons/{lid}/result")
    assert r.status_code == 200, r.text
    return r.json()


def wait_deck(client, deck_id, want=("done",), timeout=60.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get(f"{API}/decks/{deck_id}")
        assert r.status_code == 200, r.text
        d = r.json()
        if d["status"] in want:
            return d
        if d["status"] == "failed" and "failed" not in want:
            pytest.fail(f"deck 意外失败: {d.get('error')}")
        time.sleep(0.05)
    pytest.fail(f"deck {deck_id} 在 {timeout}s 内未到 {want}")


def asset_row(asset_id):
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM assets WHERE asset_id=?",
                            (asset_id,)).fetchone()
    finally:
        conn.close()


def create_deck(client, lid, mode="fusion", options=None):
    body = {"mode": mode}
    if options is not None:
        body["options"] = options
    return client.post(f"{API}/lessons/{lid}/deck", json=body)


@pytest.fixture(scope="module")
def video_lesson(client):
    """共享的已完成视频课时（默认 ephemeral）：(lid, result, videoAssetId, jobId)。"""
    lid = new_id("ls")
    asset = upload_video(client, lid)
    job = video_job(client, lid, asset["assetId"], title="极限视频课")
    wait_status(client, job["jobId"], timeout=120.0)
    return lid, result_of(client, lid), asset["assetId"], job["jobId"]


# ---------- uploads / video2lesson job ----------

def test_video_upload_asset_schema(client):
    lid = new_id("ls")
    a = upload_video(client, lid)
    assert_schema(a, resp_schema("/api/v1/uploads", "post", "201"), "Asset")
    assert a["kind"] == "video" and a["lessonId"] == lid
    assert a["mime"] == "video/mp4"
    assert 11000 <= a["durationMs"] <= 13000, a["durationMs"]
    assert "audioUrl" not in a  # 视频资产不暴露播放地址（契约仅音频有）


def test_video_upload_bad_ext_400(client):
    r = upload(client, new_id("ls"), "video", "x.txt", b"123")
    assert_error(r, 400)


def test_video_job_done_result(client, video_lesson):
    lid, result, _aid, job_id = video_lesson
    assert_schema(result, resp_schema("/api/v1/lessons/{lessonId}/result",
                                      "get", "200"), "LessonResult")
    assert result["sourceKind"] == "video"
    vps = result["visualPages"]
    assert len(vps) >= 2, f"稳定画面应≥2，实际 {len(vps)}"
    for vp in vps:
        assert re.fullmatch(r"vp_\d{2,4}", vp["pageId"])
        assert vp["kind"] in ("slide", "board")
        assert vp["t0Ms"] < vp["t1Ms"]
        assert vp["frameUrl"] == f"{API}/media/{lid}/frames/{vp['pageId']}"
        assert "mock-ocr" in vp["badges"]
        assert "raster-not-editable" in vp["badges"]
    # 板书帧（深绿底）必在 fixture 中 → 低置信标黄链路
    boards = [vp for vp in vps if vp["kind"] == "board"]
    assert boards, "fixture 第3画面为板书，应分类为 board"
    assert boards[0]["ocrConfidence"] == 0.55
    assert "low-confidence" in boards[0]["badges"]
    slides = [vp for vp in vps if vp["kind"] == "slide"]
    assert slides and slides[0]["ocrConfidence"] == 0.9
    # pages 由 visualPages 派生，现有 UI 可用
    assert len(result["pages"]) == len(vps)
    for page, vp in zip(result["pages"], vps):
        assert page["title"] == vp["ocrText"].splitlines()[0]
    assert result["sentences"], "解出音轨应走 ASR 链产出句子"
    assert result["ocrProvider"] == "mock"
    assert result["videoPolicy"]["retention"] == "ephemeral"
    assert result["videoPolicy"]["serverDeletedAt"]
    # job 视图带 type
    r = client.get(f"{API}/jobs/{job_id}")
    assert r.status_code == 200
    assert r.json()["type"] == "video2lesson"
    assert_schema(r.json(), resp_schema("/api/v1/jobs/{jobId}", "get", "200"),
                  "Job")


def test_frames_endpoint(client, video_lesson):
    lid, result, _aid, _jid = video_lesson
    for vp in result["visualPages"]:
        r = client.get(vp["frameUrl"])
        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("image/png")
        assert r.content[:4] == b"\x89PNG"
    assert client.get(f"{API}/media/{lid}/frames/vp_99").status_code == 404
    assert client.get(f"{API}/media/{lid}/frames/bogus").status_code == 404


def test_ephemeral_video_deleted(video_lesson):
    lid, result, video_id, _jid = video_lesson
    row = asset_row(video_id)
    assert row["deleted_at"], "ephemeral 应在任务结束后标记删除"
    assert not Path(row["path"]).exists(), "原视频文件应已删除"
    # 关键帧保留（即焚后仍可看画面）
    for vp in result["visualPages"]:
        assert (config.FRAME_DIR / lid / f"{vp['pageId']}.png").is_file()
    # 解出的 wav 随 audioRetention（默认 ephemeral）删除
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        wavs = conn.execute(
            "SELECT * FROM assets WHERE lesson_id=? AND kind='audio'",
            (lid,)).fetchall()
    finally:
        conn.close()
    assert wavs, "demux 应注册音频资产"
    for w in wavs:
        assert w["deleted_at"] and not Path(w["path"]).exists()


def test_video_retention_keep(client):
    lid = new_id("ls")
    asset = upload_video(client, lid)
    job = video_job(client, lid, asset["assetId"],
                    options={"videoRetention": "keep", "audioRetention": "keep"})
    wait_status(client, job["jobId"], timeout=120.0)
    result = result_of(client, lid)
    assert result["videoPolicy"]["retention"] == "keep"
    assert result["videoPolicy"]["serverDeletedAt"] is None
    row = asset_row(asset["assetId"])
    assert row["deleted_at"] is None and Path(row["path"]).exists()


# ---------- deck：三模式 / pptx / 错误体 ----------

def test_deck_fusion_done_and_pptx(client, video_lesson):
    lid, result, _aid, _jid = video_lesson
    r = create_deck(client, lid, "fusion")
    assert r.status_code == 202, r.text
    queued = r.json()
    assert_schema(queued, resp_schema("/api/v1/lessons/{lessonId}/deck",
                                      "post", "202"), "Deck")
    assert queued["status"] == "queued" and queued["provider"] == "mock"
    deck_id = queued["deckId"]
    d = wait_deck(client, deck_id)
    assert_schema(d, resp_schema("/api/v1/decks/{deckId}", "get", "200"), "Deck")
    assert d["slideCount"] > 0
    assert d["pptxUrl"] == f"{API}/decks/{deck_id}/pptx"
    assert d["finishedAt"]
    slides = d["outline"]["slides"]
    assert len(slides) == d["slideCount"]
    assert slides[0]["layout"] == "cover" and slides[-1]["layout"] == "end"
    content = [s for s in slides if s["layout"] in ("visual", "board")]
    assert len(content) == len(result["visualPages"])
    for s in content:
        assert s["frameUrl"] and s["notes"], "fusion 页内应带帧图与转写 notes"
        for n in s["notes"]:
            assert n["sentenceId"] and n["text"] and isinstance(n["atMs"], int)
    badges = set(d["badges"])
    assert {"mock-outline", "mock-ocr", "raster-not-editable"} <= badges
    assert "degraded-no-visual" not in badges
    # 历史列表
    rl = client.get(f"{API}/lessons/{lid}/decks")
    assert rl.status_code == 200
    assert_schema(rl.json(), resp_schema("/api/v1/lessons/{lessonId}/decks",
                                         "get", "200"), "DeckList")
    assert deck_id in [x["deckId"] for x in rl.json()["items"]]
    # pptx 下载 → python-pptx 重开验证
    rp = client.get(d["pptxUrl"])
    assert rp.status_code == 200, rp.text
    assert rp.headers["content-type"] == PPTX_MIME
    assert rp.content[:2] == b"PK"
    from pptx import Presentation
    prs = Presentation(io.BytesIO(rp.content))
    assert len(prs.slides) == d["slideCount"]
    assert abs(prs.slide_width / prs.slide_height - 16 / 9) < 0.01, "应为 16:9"
    notes = "\n".join(s.notes_slide.notes_text_frame.text
                      for s in prs.slides if s.has_notes_slide)
    assert re.search(r"\[\d{2}:\d{2}\]", notes), "speaker notes 应含 mm:ss 时间戳"
    # notes 原句确实来自转写
    texts = {s["text"] for s in result["sentences"]}
    assert any(t in notes for t in texts)


def test_deck_visual_recover(client, video_lesson):
    lid, result, _aid, _jid = video_lesson
    r = create_deck(client, lid, "visual-recover")
    assert r.status_code == 202, r.text
    d = wait_deck(client, r.json()["deckId"])
    assert d["provider"] == "mock"  # 纯画面恢复不调大纲模型
    content = [s for s in d["outline"]["slides"]
               if s["layout"] not in ("cover", "toc", "end")]
    assert content and all(s["layout"] in ("visual", "board") for s in content)
    assert len(content) == len(result["visualPages"])


def test_deck_transcript_keypoints(client, video_lesson):
    lid, _result, _aid, _jid = video_lesson
    r = create_deck(client, lid, "transcript-keypoints")
    assert r.status_code == 202, r.text
    d = wait_deck(client, r.json()["deckId"])
    assert d["slideCount"] > 0
    assert "mock-outline" in d["badges"]
    assert "raster-not-editable" not in d["badges"]  # 无帧图
    layouts = {s["layout"] for s in d["outline"]["slides"]}
    assert layouts & {"keypoints", "section"}


def test_deck_max_slides_cap(client, video_lesson):
    lid, _result, _aid, _jid = video_lesson
    r = create_deck(client, lid, "fusion", options={"maxSlides": 5})
    assert r.status_code == 202, r.text
    d = wait_deck(client, r.json()["deckId"])
    assert d["slideCount"] <= 5
    r2 = create_deck(client, lid, "fusion", options={"maxSlides": 3})
    assert_error(r2, 422)
    r3 = create_deck(client, lid, "fusion", options={"maxSlides": 100})
    assert r3.status_code == 202  # >24 收敛到帽而非报错
    d3 = wait_deck(client, r3.json()["deckId"])
    assert d3["slideCount"] <= 24


def test_audio_only_visual_recover_422_and_fusion_degraded(client):
    # 纯音频课时（align 链）：visual-recover 无画面 → 422；fusion 自动降级
    lid = new_id("ls")
    r = upload(client, lid, "audio", "lesson.wav", wav_bytes(8), "audio/wav")
    assert r.status_code == 201, r.text
    rj = client.post(f"{API}/jobs",
                     json={"lessonId": lid, "audioAssetId": r.json()["assetId"]})
    assert rj.status_code == 202, rj.text
    wait_status(client, rj.json()["jobId"])
    rv = create_deck(client, lid, "visual-recover")
    assert_error(rv, 422)
    assert rv.json()["code"] == "NO_VISUAL_SLIDES"
    rf = create_deck(client, lid, "fusion")
    assert rf.status_code == 202, rf.text
    df = wait_deck(client, rf.json()["deckId"])
    assert "degraded-no-visual" in df["badges"]
    assert df["slideCount"] > 0


def test_deck_no_result_409(client):
    lid = new_id("ls")
    upload_video(client, lid)  # 只上传，不建任务
    r = create_deck(client, lid)
    assert_error(r, 409)
    assert r.json()["code"] == "NO_RESULT"


def test_deck_not_ready_409(client, video_lesson, monkeypatch):
    lid, _result, _aid, _jid = video_lesson
    # 冻结后台线程：deck 停在 queued，确定性验证 409
    monkeypatch.setattr("server.deck.start_deck_thread", lambda **kw: None)
    r = create_deck(client, lid)
    assert r.status_code == 202, r.text
    deck_id = r.json()["deckId"]
    rp = client.get(f"{API}/decks/{deck_id}/pptx")
    assert_error(rp, 409)
    assert rp.json()["code"] == "DECK_NOT_READY"
    g = client.get(f"{API}/decks/{deck_id}")
    assert g.json()["status"] == "queued"
    assert "outline" not in g.json()


def test_consent_false_uses_local_ocr_not_mock(client, monkeypatch):
    # P1 新口径：OCR_PROVIDER=dashscope-vl 但 consentCloud=false → 使用本地离线 OCR，绝不回退 MockOCR 模板假词
    from server import ai as ai_mod
    monkeypatch.setattr(config, "OCR_PROVIDER", "dashscope-vl")
    lid = new_id("ls")
    asset = upload_video(client, lid)
    job = video_job(client, lid, asset["assetId"],
                    options={"consentCloud": False})
    wait_status(client, job["jobId"], timeout=120.0)
    result = result_of(client, lid)
    assert result["ocrProvider"] == "local-rapidocr", result["ocrProvider"]
    assert result["visualPages"]
    mock_canned = ai_mod.MockOCR().ocr("", "slide", 1)["text"]
    mock_canned_b = ai_mod.MockOCR().ocr("", "board", 2)["text"]
    for vp in result["visualPages"]:
        assert "mock-ocr" not in vp["badges"], "consent=false 不得打 mock-ocr 徽章"
        assert "local-ocr" in vp["badges"] or "ocr-unavailable" in vp["badges"]
        assert vp.get("ocrText") not in (mock_canned, mock_canned_b), \
            "consent=false 不得返回 MockOCR 模板罐头文本（应真实识别画面）"
    conn = sqlite3.connect(config.DB_PATH)
    try:
        row = conn.execute("SELECT consent_cloud FROM jobs WHERE job_id=?",
                           (job["jobId"],)).fetchone()
    finally:
        conn.close()
    assert row[0] == 0, "同意留痕应入 job 审计字段"


def test_silent_video_pages_use_ocr_text_points(client, monkeypatch):
    """静音录屏（0 句转写）：页要点由画面 OCR 文本行兜底，citations 空，不伪造句 id。"""
    from server import ai as ai_mod, asr as asr_mod, pipeline as pipe_mod

    class _SilenceASR(asr_mod.BaseASR):
        name = "silence-stub"

        def transcribe(self, audio_path, hotwords=None, **kw):
            return []

    class _TextOCR(ai_mod.BaseOCR):
        name = "text-stub"

        def ocr(self, frame_path, kind, page_index):
            return {"text": f"第{page_index}屏 工作台\n"
                            "web_reg_save_param 关联参数\n"
                            "数据驱动测试 dataset.csv",
                    "confidence": 0.9}

    monkeypatch.setattr(pipe_mod, "get_asr", lambda: _SilenceASR())
    monkeypatch.setattr(pipe_mod, "get_ocr", lambda provider=None: _TextOCR())
    lid = new_id("ls")
    asset = upload_video(client, lid)
    job = video_job(client, lid, asset["assetId"])
    wait_status(client, job["jobId"], timeout=120.0)
    result = result_of(client, lid)
    assert_schema(result, resp_schema("/api/v1/lessons/{lessonId}/result",
                                      "get", "200"), "LessonResult")
    assert result["sentences"] == []
    assert result["trustReport"]["note"] == "no_valid_speech"
    assert result["pages"], "visualPages 应派生出页面"
    for page in result["pages"]:
        assert page["points"], "无语音句页面应由画面 OCR 文本兜底产生要点"
        assert all(pt["citations"] == [] for pt in page["points"]), "不伪造句子 id"
        assert page["points"][0]["text"].startswith("web_reg_save_param"), \
            "首行已是页标题，不重复作要点"
    assert any("数据驱动测试" in pt["text"]
               for p in result["pages"] for pt in p["points"])


def test_extract_keyframes_rerun_same_lesson_overwrites(tmp_path):
    """同一课时重跑（上次失败/重试）：残留 vp_NN.png 不应让重命名失败（Windows WinError 183）。"""
    from server import video
    segs = [(0, 4000), (4000, 8000)]
    out1 = video.extract_keyframes(str(SAMPLE_VIDEO), segs, tmp_path)
    out2 = video.extract_keyframes(str(SAMPLE_VIDEO), segs, tmp_path)
    assert out1 and [f["pageId"] for f in out1] == [f["pageId"] for f in out2]
    assert all(Path(f["framePath"]).is_file() for f in out2)
    for f in out2:
        if f["kind"] == "board":
            assert Path(f["ocrPath"]).is_file()


# ---------- 条件校验 / 错误体 ----------

def test_job_conditional_validation(client, video_lesson):
    lid, _result, _aid, _jid = video_lesson
    r = client.post(f"{API}/jobs", json={"lessonId": lid, "type": "align"})
    assert_error(r, 422)
    assert r.json()["code"] == "INVALID_JOB_REQUEST"
    r2 = client.post(f"{API}/jobs",
                     json={"lessonId": lid, "type": "video2lesson"})
    assert_error(r2, 422)
    assert r2.json()["code"] == "INVALID_JOB_REQUEST"
    r3 = client.post(f"{API}/jobs",
                     json={"lessonId": lid, "type": "video2lesson",
                           "videoAssetId": "ast_x", "audioAssetId": "ast_y"})
    assert_error(r3, 422)  # video2lesson 拒收 audio/slides 资产
    r4 = client.post(f"{API}/jobs",
                     json={"lessonId": lid, "type": "bogus",
                           "audioAssetId": "ast_y"})
    assert_error(r4, 422)
    assert r4.json()["code"] == "INVALID_REQUEST"


def test_deck_and_frame_error_bodies(client, video_lesson):
    lid, _result, _aid, _jid = video_lesson
    r = create_deck(client, lid, "bogus-mode")
    assert_error(r, 422)
    assert r.json()["code"] == "INVALID_REQUEST"
    assert_error(client.get(f"{API}/decks/dek_nonexistent"), 404)
    assert client.get(f"{API}/decks/dek_nonexistent").json()["code"] == \
        "DECK_NOT_FOUND"
    assert_error(client.get(f"{API}/lessons/{new_id('ls')}/decks"), 404)
    r404 = create_deck(client, new_id("ls"))
    assert_error(r404, 404)
    assert r404.json()["code"] == "LESSON_NOT_FOUND"

# ---------- 逐页学习笔记 → PPT（知识点 / 讲解 / 封面 / 目录 / speaker notes） ----------

def test_deck_slides_knowledge_explanation_and_pptx_notes(client, video_lesson):
    """PPT 不再只有图：每张画面页带知识点＋讲解＋3 要点＋时间；封面有概览、目录去重；notes 有讲解与原句。"""
    lid, result, _aid, _jid = video_lesson
    r = create_deck(client, lid, "fusion")
    assert r.status_code == 202, r.text
    d = wait_deck(client, r.json()["deckId"])
    slides = d["outline"]["slides"]
    cover = slides[0]
    assert cover["layout"] == "cover"
    assert any("知识点" in b for b in cover["bullets"]), "封面应给知识点概览，不再只有课时 id/模式"
    assert any("教学画面" in c for c in (cover.get("chips") or [])), "封面应有结构化标签（知识点/画面/时长/模式）"
    assert cover.get("topicLine"), "封面应有知识脉络行"
    assert cover.get("footNote"), "封面应有依据脚注"
    toc = next(s for s in slides if s["layout"] == "toc")
    assert toc["bullets"] and len(toc["bullets"]) == len(set(toc["bullets"])), "目录按知识点去重"
    assert any("第" in b and "页" in b for b in toc["bullets"])
    assert toc.get("tocTotal"), "目录应带知识点总数"
    vis = [s for s in slides if s["layout"] in ("visual", "board")]
    assert len(vis) == len(result["visualPages"])
    for s in vis:
        assert s.get("knowledgePoint") == s["title"], "画面页标题=知识点"
        assert s.get("explanation") and len(s["explanation"]) >= 60
        assert all(m in s["explanation"] for m in ("①", "②", "③", "④")), "讲解应为四段式"
        assert 4 <= len(s.get("bullets") or []) <= 5, "画面页应有 4–5 条讲解要点"
        assert s.get("deepDive"), "画面页应有知识扩展"
        assert 1 <= len(s.get("pitfalls") or []) <= 2, "画面页应有易错提醒"
        assert isinstance(s.get("pageNo"), int) and s["pageNo"] >= 1
        assert "cropped" in s
        assert re.match(r"^\d{2}:\d{2}–\d{2}:\d{2}$", s.get("timeLabel") or "")
        assert "文件(F)" not in (s.get("ocrText") or ""), "预览 OCR 原文应已清洗菜单栏"
    end = next(s for s in slides if s["layout"] == "end")
    assert end.get("endItems") and all(it.get("title") for it in end["endItems"]), "结尾应有知识清单卡"
    assert result.get("frameFilter") and result["frameFilter"]["provider"] == "mock"
    assert result["frameFilter"]["droppedCount"] == 0, "mock 演示口径不过滤画面"
    rp = client.get(d["pptxUrl"])
    assert rp.status_code == 200, rp.text
    from pptx import Presentation
    prs = Presentation(io.BytesIO(rp.content))
    notes = "\n".join(sl.notes_slide.notes_text_frame.text for sl in prs.slides)
    assert "【讲解】" in notes and "【要点】" in notes and "【课堂原句】" in notes
    assert "无对应转写原句" not in notes
    texts = []
    for sl in prs.slides:
        for sh in sl.shapes:
            if sh.has_text_frame:
                texts.append(sh.text_frame.text)
    alltext = "\n".join(texts)
    assert "知识点" in alltext and "讲解" in alltext and "讲解要点" in alltext
    assert "知识扩展" in alltext and "复习清单" in alltext


def test_silent_video_study_notes_and_deck(client, monkeypatch):
    """静音录屏（0 句转写）：study-notes 每页照样有知识点＋讲解；PPT 画面页带讲解与 OCR 依据，不伪造句子 notes。"""
    from server import ai as ai_mod, asr as asr_mod, pipeline as pipe_mod

    class _SilenceASR(asr_mod.BaseASR):
        name = "silence-stub"

        def transcribe(self, audio_path, hotwords=None, **kw):
            return []

    class _TextOCR(ai_mod.BaseOCR):
        name = "text-stub"

        def ocr(self, frame_path, kind, page_index):
            return {"text": f"第{page_index}屏 工作台\n"
                            "web_reg_save_param 关联参数\n"
                            "数据驱动测试 dataset.csv\n"
                            "文件(F)  编辑(E)  查看(V)  帮助(H)",
                    "confidence": 0.9}

    monkeypatch.setattr(pipe_mod, "get_asr", lambda: _SilenceASR())
    monkeypatch.setattr(pipe_mod, "get_ocr", lambda provider=None: _TextOCR())
    lid = new_id("ls")
    asset = upload_video(client, lid)
    job = video_job(client, lid, asset["assetId"])
    wait_status(client, job["jobId"], timeout=120.0)
    result = result_of(client, lid)
    assert result["sentences"] == []

    r = client.get(f"{API}/lessons/{lid}/study-notes")
    assert r.status_code == 200, r.text
    notes = r.json()
    assert notes["provider"] == "mock"
    assert [it["pageNo"] for it in notes["items"]] == list(range(1, len(result["pages"]) + 1))
    for it in notes["items"]:
        assert it["knowledgePoint"] and it["explanation"]
        assert 4 <= len(it["keyPoints"]) <= 5
        assert all(m in it["explanation"] for m in ("①", "②", "③", "④"))
        assert it.get("deepDive")
        assert "未识别出可用文字" not in it["explanation"]
        assert "文件(F)" not in it["explanation"]

    r = create_deck(client, lid, "fusion")
    d = wait_deck(client, r.json()["deckId"])
    content = [s for s in d["outline"]["slides"] if s["layout"] in ("visual", "board")]
    assert len(content) == len(result["visualPages"])
    for s in content:
        assert s.get("knowledgePoint") and s.get("explanation")
        assert 4 <= len(s.get("bullets") or []) <= 5
        assert s.get("deepDive") and s.get("pitfalls")
        assert s["notes"] == [], "无转写句不得伪造 sentenceId/notes"
    from pptx import Presentation
    prs = Presentation(io.BytesIO(client.get(d["pptxUrl"]).content))
    all_notes = "\n".join(x.notes_slide.notes_text_frame.text for x in prs.slides)
    assert "【讲解】" in all_notes and "【画面 OCR 依据】" in all_notes
    assert "无对应转写原句" not in all_notes
