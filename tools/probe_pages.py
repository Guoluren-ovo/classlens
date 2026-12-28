# -*- coding: utf-8 -*-
"""诊断冒烟 pages 断言：打印真实后端对 tools/fixtures 的对齐产物结构。"""
import sys, io, os, json, time, uuid, urllib.request, urllib.error
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
BASE = 'http://127.0.0.1:8000'
HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, 'fixtures')

def req(method, path, body=None, ctype='application/json'):
    r = urllib.request.Request(BASE + path, data=body, method=method)
    if body is not None:
        r.add_header('Content-Type', ctype)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            code, raw = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        code, raw = e.code, e.read()
    return code, (json.loads(raw) if raw and raw[:1] in (b'{', b'[') else raw)

def multipart(fields, fname, fpath):
    b = '----clprobe' + uuid.uuid4().hex
    out = bytearray()
    for k, v in fields.items():
        out += f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    out += f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{fname}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()
    out += open(fpath, 'rb').read() + f'\r\n--{b}--\r\n'.encode()
    return bytes(out), f'multipart/form-data; boundary={b}'

lesson = 'les_probe_' + uuid.uuid4().hex[:8]
_, audio = req('POST', '/api/v1/uploads', *multipart({'lessonId': lesson, 'kind': 'audio'}, 'sample_audio.wav', os.path.join(FIX, 'sample_audio.wav')))
_, slides = req('POST', '/api/v1/uploads', *multipart({'lessonId': lesson, 'kind': 'slides'}, 'sample_slides.txt', os.path.join(FIX, 'sample_slides.txt')))
print('audio durationMs=', audio.get('durationMs'), 'slides pageCount=', slides.get('pageCount'))
body = json.dumps({'lessonId': lesson, 'courseId': 'crs_probe', 'audioAssetId': audio['assetId'], 'slidesAssetId': slides['assetId'], 'options': {'hotwords': ['洛必达', '偏导数']}}).encode()
_, job = req('POST', '/api/v1/jobs', body)
jid = job['jobId']
for _ in range(60):
    _, j = req('GET', f'/api/v1/jobs/{jid}')
    if j['status'] in ('done', 'failed'):
        break
    time.sleep(1)
print('status=', j['status'], 'error=', j.get('error'))
res = j.get('result') or {}
print('durationMs=', res.get('durationMs'))
print('pages=', json.dumps(res.get('pages'), ensure_ascii=False)[:800])
ss = res.get('sentences') or []
print('sentences=', len(ss))
for s in ss[:20]:
    print(' ', s.get('id'), s.get('startMs'), s.get('endMs'), s.get('alignState'), s.get('pageNo'), (s.get('text') or '')[:24])
print('trustReport=', json.dumps(res.get('trustReport'), ensure_ascii=False)[:400])
print('extensions=', json.dumps(res.get('extensions'), ensure_ascii=False)[:300])
