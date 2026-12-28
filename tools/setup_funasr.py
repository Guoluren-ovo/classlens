# -*- coding: utf-8 -*-
"""FunASR 本地路线安装验证：加载 paraformer-zh 三件套（首次自动从 ModelScope 下载约1.2~2GB），
用 3 秒静音 wav 证明 pipeline 可加载可调用，并验证 hotword 参数被接受。输出 FUNASR_SETUP_OK 即成功。"""
import sys, io, wave, struct, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

# 本机 ~/.cache ACL 异常（WinError 5 拒绝访问）：ModelScope 权重缓存一律落工作区，
# 与 pip 缓存同类问题的同一种绕法；funasr_worker 子进程也须带同样的环境变量。
os.environ.setdefault('MODELSCOPE_CACHE',
                      os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                   '.modelscope-cache'))

wav_path = os.path.join(os.path.dirname(__file__), 'silence_test.wav')
with wave.open(wav_path, 'wb') as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
    w.writeframes(struct.pack('<' + 'h' * 48000, *([0] * 48000)))

from funasr import AutoModel
model = AutoModel(model='paraformer-zh', vad_model='fsmn-vad', punc_model='ct-punc',
                  device='cpu', disable_update=True)
res = model.generate(input=wav_path, batch_size_s=300)
print('silence result:', res)
res2 = model.generate(input=wav_path, hotword='洛必达 偏导数 拉格朗日中值定理')
print('hotword accepted:', res2 is not None)
print('FUNASR_SETUP_OK')