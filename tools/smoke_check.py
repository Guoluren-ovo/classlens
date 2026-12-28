# -*- coding: utf-8 -*-
"""集成冒烟：对运行中的后端按 openapi v0.2 走全链路。仅用标准库。
provider-aware：mock 用静音 fixture＋严格不变量（15 句 3 页）；
cloud/funasr 用 tts_speech.wav 真语音＋放宽不变量（句/页>=1）。
用法：python tools/smoke_check.py [base_url]；成功打印 SMOKE_OK。"""
import sys, io, os, json, time, uuid, urllib.request, urllib.error

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
BASE = (sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8000').rstrip('/')
HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, 'fixtures')
if not os.path.exists(os.path.join(FIX, 'sample_audio.wav')):
    import make_fixtures  # noqa

def req(method, path, body=None, ctype='application/json', expect=None):
    r = urllib.request.Request(BASE + path, data=body, method=method)
    if body is not None:
        r.add_header('Content-Type', ctype)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            code, raw = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        code, raw = e.code, e.read()
    if expect is not None and code not in expect:
        raise AssertionError(f'{method} {path} -> {code}, expect {expect}: {raw[:300]}')
    return code, (json.loads(raw) if raw and raw[:1] in (b'{', b'[') else raw)

def multipart(fields, fname, fpath):
    b = '----clsmoke' + uuid.uuid4().hex
    out = bytearray()
    for k, v in fields.items():
        out += f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    out += f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{fname}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()
    out += open(fpath, 'rb').read() + f'\r\n--{b}--\r\n'.encode()
    return bytes(out), f'multipart/form-data; boundary={b}'

code, hz = req('GET', '/healthz', expect=(200,))
PROVIDER = hz.get('asrProvider', 'mock')
AUDIO_NAME = 'sample_audio.wav' if PROVIDER == 'mock' else 'tts_speech.wav'
SLIDES_NAME = 'sample_slides.txt' if PROVIDER == 'mock' else 'sample_slides.pptx'
for _f in (AUDIO_NAME, SLIDES_NAME):
    if not os.path.exists(os.path.join(FIX, _f)):
        raise SystemExit(f'missing fixture {_f}; pptx 用 tools/fixtures/make_slides_pptx.py 生成')

lesson = 'les_smoke_' + uuid.uuid4().hex[:8]
course = 'crs_smoke'
code, audio = req('POST', '/api/v1/uploads', *multipart({'lessonId': lesson, 'kind': 'audio'}, AUDIO_NAME, os.path.join(FIX, AUDIO_NAME)), expect=(201,))
assert audio['durationMs'] > 0 and audio['kind'] == 'audio'
code, slides = req('POST', '/api/v1/uploads', *multipart({'lessonId': lesson, 'kind': 'slides'}, SLIDES_NAME, os.path.join(FIX, SLIDES_NAME)), expect=(201,))
assert slides['pageCount'] == 3
req('POST', f'/api/v1/lessons/{lesson}/marks', json.dumps({'marks': [{'atMs': 20000, 'note': 'smoke doubt'}]}).encode(), expect=(200,))
jobbody = json.dumps({'lessonId': lesson, 'courseId': course, 'audioAssetId': audio['assetId'], 'slidesAssetId': slides['assetId'], 'options': {'hotwords': ['洛必达', '偏导数']}}).encode()
code, job = req('POST', '/api/v1/jobs', jobbody, expect=(202,))
code2, _ = req('POST', '/api/v1/jobs', jobbody, expect=(202, 409))  # 重复提交：running 时 409
jid = job['jobId']
deadline = time.time() + 120
while True:
    code, j = req('GET', f'/api/v1/jobs/{jid}', expect=(200,))
    if j['status'] in ('done', 'failed'):
        break
    if time.time() > deadline:
        raise AssertionError('job timeout: ' + json.dumps(j)[:300])
    time.sleep(2)
assert j['status'] == 'done', j.get('error')
res = j['result']
for k in ('lessonId', 'durationMs', 'pages', 'sentences', 'trustReport', 'audioPolicy'):
    assert k in res, k
assert res['audioPolicy']['retention'] == 'ephemeral' and res['audioPolicy']['serverDeletedAt']
if PROVIDER == 'mock':
    assert len(res['pages']) == 3 and len(res['sentences']) == 15
else:
    assert len(res['pages']) >= 1 and len(res['sentences']) >= 1
assert all(p['pageNo'] >= 1 for p in res['pages'])
assert res['doubts'] and res['doubts'][0]['sentenceId'] is not None
code, r2 = req('GET', f'/api/v1/lessons/{lesson}/result', expect=(200,))
assert r2['lessonId'] == lesson
code, corr = req('PATCH', f'/api/v1/lessons/{lesson}/corrections', json.dumps({'textFixes': [{'sentenceId': res['sentences'][0]['id'], 'text': 'smoke fix'}]}).encode(), expect=(200,))
assert 'applied' in corr
code, _ = req('GET', f'/api/v1/media/{lesson}/audio', expect=(410,))  # ephemeral 即焚后 410
code, _ = req('DELETE', f'/api/v1/lessons/{lesson}/audio', expect=(204,))
print('SMOKE_OK', lesson, jid, 'provider=', PROVIDER, 'sentences=', len(res['sentences']), 'pages=', len(res['pages']))
