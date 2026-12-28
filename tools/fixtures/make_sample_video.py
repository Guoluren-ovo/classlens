# 生成视频链 fixture：3 个稳定画面（2 投影页＋1 板书）×4s＋正弦音轨 → sample_video.mp4
# 用法：.venv\Scripts\python.exe tools\fixtures\make_sample_video.py
# 依赖：Pillow＋imageio-ffmpeg（server/requirements.txt 已列）；零 cv2。
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
import imageio_ffmpeg

HERE = Path(__file__).resolve().parent
FF = imageio_ffmpeg.get_ffmpeg_exe()
FONT = r"C:\Windows\Fonts\msyh.ttc"


def frame(path, bg, fg, title, lines):
    im = Image.new("RGB", (1280, 720), bg)
    d = ImageDraw.Draw(im)
    try:
        f_t = ImageFont.truetype(FONT, 64)
        f_b = ImageFont.truetype(FONT, 40)
    except OSError:
        f_t = f_b = ImageFont.load_default()
    d.text((80, 80), title, fill=fg, font=f_t)
    y = 220
    for ln in lines:
        d.text((100, y), ln, fill=fg, font=f_b)
        y += 70
    im.save(path)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="classlens_video_"))
    frame(tmp / "f1.png", (255, 255, 255), (23, 42, 79), "第1页 极限的定义",
          ["epsilon-delta 语言", "lim f(x) = A 的严格表述", "例题：证明 lim 2x = 4"])
    frame(tmp / "f2.png", (255, 255, 255), (23, 42, 79), "第2页 洛必达法则",
          ["0/0 与 inf/inf 型", "求导后再取极限", "例题：lim sinx / x"])
    frame(tmp / "f3.png", (24, 62, 44), (240, 240, 230), "板书：重要极限",
          ["lim x->0 sinx / x = 1", "夹逼准则证明思路", "（手写区，OCR 低置信演示）"])
    parts = []
    for i in (1, 2, 3):
        seg = tmp / f"s{i}.mp4"
        subprocess.run([FF, "-y", "-loop", "1", "-i", str(tmp / f"f{i}.png"),
                        "-t", "4", "-r", "10", "-pix_fmt", "yuv420p",
                        "-vf", "scale=1280:720", str(seg)],
                       check=True, capture_output=True)
        parts.append(seg)
    lst = tmp / "list.txt"
    lst.write_text("\n".join(f"file '{p.name}'" for p in parts), encoding="utf-8")
    silent = tmp / "silent.mp4"
    subprocess.run([FF, "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c", "copy", str(silent)], check=True, capture_output=True)
    out = HERE / "sample_video.mp4"
    subprocess.run([FF, "-y", "-i", str(silent),
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=12",
                    "-c:v", "copy", "-c:a", "aac", "-shortest", str(out)],
                   check=True, capture_output=True)
    print("wrote", out, out.stat().st_size, "bytes")


if __name__ == "__main__":
    sys.exit(main())