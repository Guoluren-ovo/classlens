# -*- coding: utf-8 -*-
"""生成集成冒烟用虚构素材：60 秒静音 wav + 3 页中文 TXT 课件（匿名示例，非真实课程）。
课件用 TXT（server/slides.py 原生支持，--- 分页）：中文页文本与 mock 转写词面匹配，
才能验证 forward/backtrack/gap 三态；英文 PDF 与中文转写相似度为 0 会全 gap（契约正确行为）。"""
import os, wave, struct

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, 'fixtures')
os.makedirs(FIX, exist_ok=True)

wav_path = os.path.join(FIX, 'sample_audio.wav')
with wave.open(wav_path, 'wb') as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
    w.writeframes(struct.pack('<' + 'h' * 960000, *([0] * 960000)))

SLIDES = [
    "导数定义回顾\n导数的定义回顾。可导一定连续，但是连续不一定可导。比如 y 等于 x 的绝对值，在零这一点就是尖的，不可导。做题第一步永远是判断类型，不要上来就套公式。",
    "洛必达法则\n洛必达法则：零比零型、无穷比无穷型。分子分母必须在去心邻域内可导。一次洛必达之后还是未定式，可以再用一次。洛必达的条件要记牢。",
    "例题与等价无穷小\n例题：求 x 趋于零时 sin x 比 x 的极限。零比零型，分子分母分别求导，cos x 比 1。x 趋于零的时候 cos x 趋于一，所以极限是一。后面讲等价无穷小还会用到这个结果。",
]
txt_path = os.path.join(FIX, 'sample_slides.txt')
with open(txt_path, 'w', encoding='utf-8') as f:
    f.write('\n---\n'.join(SLIDES))
print('fixtures:', wav_path, txt_path)
