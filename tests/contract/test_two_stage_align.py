# -*- coding: utf-8 -*-
"""第一期契约/单元测试：P1 两级 OCR＋本地降级、P2 非课件间隙保护与真实置信度。"""
from __future__ import annotations

from pathlib import Path

import pytest

# 先导入基线模块：在导入 server.config 前设置 CLASSLENS_DATA_DIR / *_PROVIDER=mock 隔离环境
import test_contract as _base  # noqa: F401
from server import ai as ai_mod
from server import config, frame_filter, ocr_local, pipeline


def _mk_frame(tmp_path: Path, page_id: str, t0: int, t1: int, kind: str = "slide") -> dict:
    from PIL import Image, ImageDraw
    p = tmp_path / f"{page_id}.png"
    im = Image.new("RGB", (640, 360), "white" if kind == "slide" else (30, 90, 60))
    d = ImageDraw.Draw(im)
    d.rectangle([20, 20, 320, 60], outline="black", width=2)
    im.save(p)
    return {"pageId": page_id, "t0Ms": t0, "t1Ms": t1, "kind": kind,
            "framePath": str(p), "ocrPath": str(p), "frameUrl": ""}


# ---------- P2：非课件间隙不并入前页 ----------

def test_non_teaching_gap_not_merged_into_previous_page(tmp_path):
    """0~60s 第1页，70~130s 被删聊天窗口，130s+ 第2页：第1页必须在70s收束，70~130s语音进拓展。"""
    frames = [
        _mk_frame(tmp_path, "vp_01", 0, 60000),
        _mk_frame(tmp_path, "vp_02", 70000, 90000),
        _mk_frame(tmp_path, "vp_03", 90000, 110000),
        _mk_frame(tmp_path, "vp_04", 110000, 130000),
        _mk_frame(tmp_path, "vp_05", 130000, 200000),
    ]
    ocr_mock_vl = {
        "vp_01": {"text": "LoadRunner 性能测试脚本开发\n虚拟用户脚本", "confidence": 0.92,
                  "teachingRelevant": True, "relevance": 0.95, "category": "software_ui"},
        "vp_02": {"text": "群聊 发送消息 请输入消息 Enter", "confidence": 0.8,
                  "teachingRelevant": False, "relevance": 0.05, "category": "chat", "reason": "聊天窗口"},
        "vp_03": {"text": "群聊 发送消息 晚上吃什么", "confidence": 0.8,
                  "teachingRelevant": False, "relevance": 0.05, "category": "chat", "reason": "聊天窗口"},
        "vp_04": {"text": "群聊 发送消息 周末聚餐", "confidence": 0.8,
                  "teachingRelevant": False, "relevance": 0.05, "category": "chat", "reason": "聊天窗口"},
        "vp_05": {"text": "LoadRunner 场景设计与并发参数", "confidence": 0.9,
                  "teachingRelevant": True, "relevance": 0.9, "category": "software_ui"},
    }
    filt = frame_filter.filter_frames(
        [{"frame": f, "ocr": ocr_mock_vl[f["pageId"]]} for f in frames],
        provider="dashscope-vl", duration_ms=200000, min_gap_ms=3000)
    assert len(filt["kept"]) == 2
    kept1, kept2 = filt["kept"][0]["frame"], filt["kept"][1]["frame"]
    assert kept1["t1Ms"] <= 70000, f"第1页不得延伸进聊天时段，实际 t1Ms={kept1['t1Ms']}"
    assert kept2["t0Ms"] == 130000
    assert filt["gaps"], "应产出非课件间隙"
    assert filt["gaps"][0]["t0Ms"] <= 70000 and filt["gaps"][0]["t1Ms"] >= 130000

    vps = []
    pages_meta = []
    for i, k in enumerate(filt["kept"], 1):
        o = k["ocr"]
        vps.append({"pageId": k["frame"]["pageId"], "t0Ms": k["frame"]["t0Ms"],
                    "t1Ms": k["frame"]["t1Ms"], "kind": k["frame"]["kind"],
                    "ocrText": o["text"], "ocrConfidence": o["confidence"]})
        pages_meta.append({"pageNo": i, "title": o["text"].splitlines()[0], "text": o["text"]})
    raw = [
        {"start_ms": 5000, "end_ms": 12000, "text": "我们先学习 LoadRunner 性能测试脚本开发"},
        {"start_ms": 22000, "end_ms": 29000, "text": "虚拟用户脚本的第一行"},
        {"start_ms": 80000, "end_ms": 85000, "text": "大家晚上吃什么周末去哪聚餐"},  # 间隙内闲聊
        {"start_ms": 110000, "end_ms": 115000, "text": "这个外卖送到哪里了"},
        {"start_ms": 135000, "end_ms": 145000, "text": "接下来看 LoadRunner 场景设计与并发参数"},
        {"start_ms": 160000, "end_ms": 170000, "text": "并发用户数的设置方法"},
    ]
    ao = pipeline._timestamp_align(vps, pages_meta, raw, non_teaching_gaps=filt["gaps"])
    # 间隙内两句绝不归前页，pageNo 均为 None，且 alignState == gap
    assert ao["sentencePages"]["s_3"] is None and ao["sentencePages"]["s_4"] is None
    assert ao["sentenceStates"]["s_3"] == "gap" and ao["sentenceStates"]["s_4"] == "gap"
    assert ao["sentencePages"]["s_1"] == 1 and ao["sentencePages"]["s_2"] == 1
    assert ao["sentencePages"]["s_5"] == 2
    # 第 1 页 endMs 不跨过 70s 非课件间隙
    assert ao["pages"][0]["endMs"] <= 70000
    # 置信度为真实计算值而非硬编码 0.9
    assert not all(p["confidence"] == 0.9 for p in ao["pages"])
    assert ao["confidenceScale"] == "contract"
    assert ao["stats"]["gapSentenceCount"] == 2
    # 组装为契约结果，extensions 带 non_teaching 标注
    job = {"lesson_id": "ls_gap", "course_id": None, "options_json": "{}"}
    res = pipeline.assemble_result(job, {"duration_ms": 200000}, pages_meta, raw, ao, [],
                                   "ephemeral", "2026-12-28T00:00:00Z")
    assert res["pages"][0]["endMs"] <= 70000
    nt_exts = [e for e in res["extensions"] if e.get("segmentType") == "non_teaching"]
    assert nt_exts and sum(len(e["sentenceIds"]) for e in nt_exts) == 2
    assert res["sentences"][2]["pageNo"] is None
    assert res["pages"][1]["endMs"] <= 200000


def test_short_alt_tab_below_threshold_merges_not_gap(tmp_path):
    """小于阈值的瞬态无关闪切（<3s）不切碎为间隙，保证短切窗不会把连续讲课劈开。"""
    drops = [{"t0Ms": 10000, "t1Ms": 11200, "reason": "切屏"}]
    kept = [{"frame": {"t0Ms": 0, "t1Ms": 30000}}]
    gaps = frame_filter.compute_non_teaching_gaps(drops, kept, min_gap_ms=3000)
    assert gaps == []


# ---------- P1：两级 OCR 粗筛、只调规范页云 VL、单帧失败降级 ----------


class _FakeVL(ai_mod.DashscopeVLOCR):
    def __init__(self, fail_names=()):
        self.api_key = "test-key"
        self.model = "qwen3-vl-plus"
        self.calls = []
        self.fail_names = set(fail_names)

    def ocr(self, frame_path, kind, page_index):
        self.calls.append(page_index)
        if page_index in self.fail_names:
            raise ai_mod.OCRError("模拟云端超时/解析失败")
        return {"text": f"云VL精细识别 规范页{page_index}\n教学要点{page_index}",
                "confidence": 0.93, "teachingRelevant": True, "relevance": 0.92,
                "category": "slide", "mainBBox": [0, 0, 1, 1], "reason": "核心课件"}


def test_two_stage_only_calls_vl_on_canonical_and_falls_back_per_frame(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TWO_STAGE_OCR", True)
    monkeypatch.setattr(config, "LOCAL_OCR_WORKERS", 2)
    # 10 帧：第 3、4 帧是任务视图（本地判非课程）；第 6、7 帧与第 1 帧文字高度重复；第 5 帧云 VL 会失败
    frames = [_mk_frame(tmp_path, f"vp_{i:02d}", (i - 1) * 10000, i * 10000) for i in range(1, 11)]
    quick_texts = {
        1: "LoadRunner 性能测试 负载生成器",
        2: "LoadRunner 场景控制器 并发用户数设置",
        3: "任务视图 新建桌面 桌面 1 桌面 2 关闭",
        4: "任务视图 新建桌面 桌面 1 桌面 2 关闭",
        5: "虚拟用户脚本 VuGen 参数化",
        6: "LoadRunner 性能测试 负载生成器",
        7: "LoadRunner 性能测试 负载生成器",
        8: "关联函数 web_reg_save_param 用法",
        9: "集合点 rendezvous 事务响应时间",
        10: "分析器 Analysis 图表合并",
    }

    fake_loc = ocr_local.LocalOCR()

    def fake_local_ocr(self, frame_path, kind, page_index):
        txt = quick_texts[page_index]
        bad = ocr_local.local_non_course_reason(txt)
        return {"text": txt, "confidence": 0.9, "teachingRelevant": False if bad else None,
                "category": "", "reason": bad or "本地离线 OCR", "ocrEngine": "local-rapidocr"}

    monkeypatch.setattr(ocr_local.LocalOCR, "ocr", fake_local_ocr)
    monkeypatch.setattr(ocr_local, "available", lambda: True)

    vl = _FakeVL(fail_names=[5])  # 第 5 帧云 VL 故意抛错

    def fake_get_ocr(provider=None):
        name = (provider or "dashscope-vl").lower()
        if name in ("local-rapidocr", "local"):
            return fake_loc
        return vl

    monkeypatch.setattr(pipeline, "get_ocr", fake_get_ocr)
    vps, label, info = pipeline._run_video_ocr(
        "ls_ts", frames, "dashscope-vl", consent=True, ocr_enabled=True, duration_ms=100000)

    # 云 VL 只调用了规范代表页（非全部 10 帧）：3、4 被粗筛，6、7 被合并 → 最多 6 帧
    assert info["twoStage"]["enabled"] is True
    assert info["twoStage"]["vlCalled"] < 10
    assert info["twoStage"]["localScreened"] == 2
    assert info["twoStage"]["mergedDuplicates"] == 2
    assert set(vl.calls) == {1, 2, 5, 8, 9, 10}
    # 第 5 帧 VL 失败 → 降级本地 OCR（未整任务失败）
    assert info["twoStage"]["vlFallbackToLocal"] == 1
    assert label == "dashscope-vl"
    texts = "\n".join(vp["ocrText"] for vp in vps)
    assert "云VL精细识别" in texts and "参数化" in texts  # 第 5 帧走了本地真实文字
    # 任务视图被剔除且形成了非课件间隙（20s~40s）
    assert any("粗筛" in d["reason"] for d in info["dropped"])
    assert info["gaps"] and info["gaps"][0]["t0Ms"] >= 15000 and info["gaps"][0]["t1Ms"] <= 45000
    for vp in vps:
        assert "mock-ocr" not in vp["badges"]


def test_local_only_no_key_consent_false_no_fake_words(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OCR_PROVIDER", "dashscope-vl")

    def fake_local_ocr(self, frame_path, kind, page_index):
        return {"text": "Spring Boot 自动配置原理\n@EnableAutoConfiguration", "confidence": 0.91,
                "teachingRelevant": None, "category": "", "reason": "本地离线 OCR",
                "ocrEngine": "local-rapidocr"}

    monkeypatch.setattr(ocr_local.LocalOCR, "ocr", fake_local_ocr)
    monkeypatch.setattr(ocr_local, "available", lambda: True)
    frames = [_mk_frame(tmp_path, f"vp_{i:02d}", (i - 1) * 8000, i * 8000) for i in (1, 2)]
    vps, label, _info = pipeline._run_video_ocr(
        "ls_loc", frames, "dashscope-vl", consent=False, ocr_enabled=True, duration_ms=16000)
    assert label == "local-rapidocr"
    assert vps and all("local-ocr" in vp["badges"] and "mock-ocr" not in vp["badges"] for vp in vps)
    assert all("Spring Boot" in vp["ocrText"] for vp in vps)
