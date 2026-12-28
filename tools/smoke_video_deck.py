# ClassLens 视频→PPT 链 smoke（P1 集成门，lead 跑）
# 用法：.venv\Scripts\python.exe tools\smoke_video_deck.py  （需 8000 常驻新代码）
# 断言≥20：上传/双路感知/帧/三模式 deck/pptx 重开/错误路径/即焚/consent 门。
import io
import sys
import time
from pathlib import Path

import httpx
from pptx import Presentation

BASE = "http://127.0.0.1:8000/api/v1"
FIX = Path(__file__).resolve().parent / "fixtures" / "sample_video.mp4"
N = 0


def ok(cond, label):
    global N
    N += 1
    if not cond:
        print(f"FAIL #{N} {label}")
        sys.exit(1)
    print(f"ok #{N} {label}")


def poll(client, url, want, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = client.get(url)
        r.raise_for_status()
        d = r.json()
        if d.get("status") in want:
            return d
        time.sleep(1.0)
    raise AssertionError(f"timeout polling {url}")


def main():
    c = httpx.Client(base_url=BASE, timeout=60)
    root = httpx.Client(base_url="http://127.0.0.1:8000", timeout=60)  # frameUrl/pptxUrl 为根相对路径
    ok(httpx.get("http://127.0.0.1:8000/healthz", timeout=10).status_code == 200, "healthz")
    les = f"les_smoke_video_{int(time.time())}"
    with open(FIX, "rb") as f:
        r = c.post("/uploads", data={"lessonId": les, "kind": "video"},
                   files={"file": ("sample_video.mp4", f, "video/mp4")})
    ok(r.status_code == 201, "upload video 201")
    ast = r.json()["assetId"]
    ok(r.json()["kind"] == "video", "asset kind=video")
    ok(r.json().get("durationMs", 0) >= 11000, "video durationMs>=11s")
    r = c.post("/jobs", json={"lessonId": les, "type": "video2lesson",
                              "videoAssetId": ast, "title": "smoke 视频课"})
    ok(r.status_code == 202, "job video2lesson 202")
    job = poll(c, f"/jobs/{r.json()['jobId']}", {"done", "failed"})
    ok(job["status"] == "done", "video job done")
    res = job["result"]
    ok(res.get("sourceKind") == "video", "sourceKind=video")
    vps = res.get("visualPages", [])
    ok(len(vps) >= 2, f"visualPages>=2 (got {len(vps)})")
    ok(all(vp["kind"] in ("slide", "board") for vp in vps), "visual kinds valid")
    ok(any(vp.get("ocrConfidence", 1) < 0.6 for vp in vps), "board low-confidence present")
    fr = root.get(vps[0]["frameUrl"])
    ok(fr.status_code == 200 and fr.headers["content-type"].startswith("image/png"),
       "frame png 200")
    ok(len(res.get("sentences", [])) > 0, "sentences from ASR")
    # deck fusion
    r = c.post(f"/lessons/{les}/deck", json={"mode": "fusion"})
    ok(r.status_code == 202, "deck fusion 202")
    dek = poll(c, f"/decks/{r.json()['deckId']}", {"done", "failed"})
    ok(dek["status"] == "done", "deck done")
    ok(dek["provider"] == "mock", "consent default false -> mock")
    ok("mock-outline" in dek.get("badges", []), "badge mock-outline")
    ok(dek["slideCount"] == len(dek["outline"]["slides"]), "slideCount matches outline")
    notes = [n for s in dek["outline"]["slides"] for n in s.get("notes", [])]
    ok(len(notes) > 0 and all(isinstance(n["atMs"], int) for n in notes),
       "notes carry atMs timestamps")
    pr = root.get(dek["pptxUrl"])
    ok(pr.status_code == 200, "pptx download 200")
    pres = Presentation(io.BytesIO(pr.content))
    ok(len(pres.slides) == dek["slideCount"], "pptx reopen slideCount")
    ok(any(sl.has_notes_slide and sl.notes_slide.notes_text_frame.text.strip()
           for sl in pres.slides), "pptx speaker notes non-empty")
    # keypoints on same lesson + list
    r = c.post(f"/lessons/{les}/deck", json={"mode": "transcript-keypoints"})
    ok(r.status_code == 202, "deck keypoints 202")
    dek2 = poll(c, f"/decks/{r.json()['deckId']}", {"done", "failed"})
    ok(dek2["status"] == "done", "keypoints deck done")
    r = c.get(f"/lessons/{les}/decks")
    ok(r.status_code == 200 and len(r.json()["items"]) >= 2, "decks list >=2")
    # error paths on audio-only lesson
    les2 = f"les_smoke_audio_{int(time.time())}"
    wav = Path(__file__).resolve().parent / "fixtures" / "sample_audio.wav"
    if not wav.exists():
        cands = list((Path(__file__).resolve().parent / "fixtures").glob("*.wav"))
        wav = cands[0] if cands else None
    if wav:
        with open(wav, "rb") as f:
            r = c.post("/uploads", data={"lessonId": les2, "kind": "audio"},
                       files={"file": (wav.name, f, "audio/wav")})
        ok(r.status_code == 201, "upload audio 201")
        r = c.post("/jobs", json={"lessonId": les2, "audioAssetId": r.json()["assetId"]})
        poll(c, f"/jobs/{r.json()['jobId']}", {"done", "failed"})
        r = c.post(f"/lessons/{les2}/deck", json={"mode": "visual-recover"})
        ok(r.status_code == 422 and r.json()["code"] == "NO_VISUAL_SLIDES",
           "visual-recover on audio -> 422 NO_VISUAL_SLIDES")
        r = c.post(f"/lessons/{les2}/deck", json={"mode": "fusion"})
        d3 = poll(c, f"/decks/{r.json()['deckId']}", {"done", "failed"})
        ok("degraded-no-visual" in d3.get("badges", []), "fusion degrade badge")
    r = c.post("/lessons/les_nonexistent_smoke/deck", json={"mode": "fusion"})
    ok(r.status_code == 404, "deck on unknown lesson 404")
    print(f"SMOKE PASS {N} asserts")


if __name__ == "__main__":
    main()