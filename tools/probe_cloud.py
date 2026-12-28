# -*- coding: utf-8 -*-
"""cloud 路线真实调用验证：对 8001 验证实例（ASR_PROVIDER=cloud，密钥仅进程 env）走
上传→任务→DashScope 录音文件识别→轮询→结果→即焚。静音样本预期 0 句（真实 CER 待 12/21 授权音频）。"""
import sys, io, os, json, time, uuid, urllib.request, urllib.error
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
BASE = (sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8001').rstrip('/')
AUDIO = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures', 'sample_audio.wav')
HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, 'fixtures')

def req(method, path, body=None, ctype='application/json'):
    r = urllib.request.Request(BASE + path, data=body, method=method)
    if body is not None:
        r.add_header('Content-Type', ctype)
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            code, raw = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        code, raw = e.code, e.read()
    return code, (json.loads(raw) if raw and raw[:1] in (b'{', b'[') else raw)

def multipart(fields, fname, fpath):
    b = '----clcloud' + uuid.uuid4().hex
    out = bytearray()
    for k, v in fields.items():
        out += f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    out += f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{fname}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()
    out += open(fpath, 'rb').read() + f'\r\n--{b}--\r\n'.encode()
    return bytes(out), f'multipart/form-data; boundary={b}'

code, h = req('GET', '/healthz')
print('healthz=', json.dumps(h, ensure_ascii=False))
assert h.get('asrProvider') == 'cloud', '验证实例未处于 cloud 模式'
lesson = 'les_cloud_' + uuid.uuid4().hex[:8]
_, audio = req('POST', '/api/v1/uploads', *multipart({'lessonId': lesson, 'kind': 'audio'}, os.path.basename(AUDIO), AUDIO))
_, slides = req('POST', '/api/v1/uploads', *multipart({'lessonId': lesson, 'kind': 'slides'}, 'sample_slides.txt', os.path.join(FIX, 'sample_slides.txt')))
body = json.dumps({'lessonId': lesson, 'courseId': 'crs_cloud', 'audioAssetId': audio['assetId'], 'slidesAssetId': slides['assetId'], 'options': {'hotwords': ['洛必达']}}).encode()
code, job = req('POST', '/api/v1/jobs', body)
print('job create=', code, job.get('jobId'))
jid = job['jobId']
t0 = time.time()
while True:
    _, j = req('GET', f'/api/v1/jobs/{jid}')
    if j['status'] in ('done', 'failed'):
        break
    if time.time() - t0 > 300:
        raise AssertionError('cloud job timeout: ' + json.dumps(j, ensure_ascii=False)[:400])
    time.sleep(3)
el = round(time.time() - t0, 1)
print('status=', j['status'], 'elapsed_s=', el, 'error=', json.dumps(j.get('error'), ensure_ascii=False))
res = j.get('result') or {}
ss = res.get('sentences') or []
print('sentences=', len(ss), 'pages=', len(res.get('pages') or []), 'trustReport=', json.dumps(res.get('trustReport'), ensure_ascii=False))
for s in ss[:10]:
    print(' ', s.get('id'), s.get('startMs'), s.get('endMs'), s.get('conf'), (s.get('text') or '')[:30])
print('sentences_full=', json.dumps(ss, ensure_ascii=False))
print('audioPolicy=', json.dumps(res.get('audioPolicy'), ensure_ascii=False))
code, _ = req('GET', f'/api/v1/media/{lesson}/audio')
print('media after done=', code, '(expect 410)')
assert j['status'] == 'done', 'cloud 真实调用失败: ' + json.dumps(j.get('error'), ensure_ascii=False)
assert code == 410
print('CLOUD_CALL_OK', lesson, jid, 'sentences=', len(ss))
