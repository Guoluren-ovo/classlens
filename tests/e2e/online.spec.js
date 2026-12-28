/* 在线模式 e2e（真后端集成证据，provider-aware）——仅当 CLASSLENS_ONLINE=1 时运行，默认 skip。
 *
 * 前提：
 *   - 后端常驻（默认 http://127.0.0.1:8000，可用 CLASSLENS_API_BASE 覆盖，
 *     兼容旧变量 CLASSLENS_API_ORIGIN）；/healthz 可探活；本 spec 不重启不杀后端；
 *   - webServer 仍由 playwright.config.js 起 8090（或 CLASSLENS_PORT）静态服务；
 *   - fixtures：mock → tools/fixtures/sample_audio.wav（60s 16kHz 静音）；
 *               cloud/funasr → tools/fixtures/tts_speech.wav（约 28s 真语音，
 *               静音在 cloud 下合法返回 done＋空句 no_valid_speech，不能用来验全链路）；
 *               课件统一 tools/fixtures/sample_slides.pptx（3 页中文）。
 *
 * provider 分支（以运行时 GET /healthz 的 asrProvider 为准，不看 .env）：
 *   - mock：保留严格动态断言（15 句/3 页/低置信恰 1 句/s_14 回翻/s_15 gap/拓展段），
 *     时间轴按 60s/1230s 缩放，全部落在音频时长内；
 *   - cloud|funasr：放宽为 sentences>=1、pages>=1、durationMs>0；
 *     低置信/拓展/回翻存在与否都合法，有则校验结构（徽章与数据一致）。
 *
 * 与离线 spec 的区别：不用 helpers.js 的 test（它会注入 forceOffline），
 * 直接用裸 @playwright/test，让 api.js 走真实 HTTP（8090 页面 → 后端 API，跨域）。
 * addInitScript 预置 localStorage['classlens.apiBase']（api.js:13 的 LS_BASE 键名），
 * 保证页面 baseURL 与本 spec 的 API_BASE 一致。
 *
 * 覆盖：首页→导入(wav+pptx)→真轮询 done→双栏结构→
 *       POST /marks 疑点锚（mock atMs=30000；cloud min(30000, durationMs-2000)，
 *       断言映射 sentenceId 非 null）→清单映射→点页回跳音频（第一个 startMs>0 的页头，
 *       没有则第 1 页；currentTime 与目标误差<=0.35s；本地 IndexedDB 副本，服务端音频已即焚）→
 *       PATCH 纠错（目标=低置信首句否则首句）applied>=1 且 wordlistUpdated=true→
 *       刷新后从 GET /lessons/{id}/result 恢复。
 * CORS 证据：收集所有 API 响应的 access-control-allow-origin 头与浏览器 CORS 报错，
 *       末尾断言无 CORS 错误且全部放行；证据 JSON 打到 stdout（ONLINE_E2E_EVIDENCE 前缀，
 *       含 asrProvider 字段）。
 */
'use strict';
const { test, expect } = require('@playwright/test');
const path = require('path');
const { ensureSampleAudio } = require('./helpers');

const ONLINE = process.env.CLASSLENS_ONLINE === '1';
const API_BASE = (process.env.CLASSLENS_API_BASE
  || process.env.CLASSLENS_API_ORIGIN
  || 'http://127.0.0.1:8000').replace(/\/+$/, '');
const FIXTURES = path.join(__dirname, '..', '..', 'tools', 'fixtures');

test.describe('在线全链路（真后端集成，provider-aware）', () => {
  test.skip(!ONLINE, '默认跳过：设 CLASSLENS_ONLINE=1 且后端常驻后运行');
  test.setTimeout(180000);

  test('导入→真轮询→双栏回跳→疑点锚→纠错→刷新恢复（含 CORS 证据）', async ({ page, request }) => {
    // 0. 探活：以运行时 /healthz 的 asrProvider 为准（lead 可能正在 mock→cloud 切换，
    //    最多等 60s；后端不可达则直接失败并给出明确信息）。
    let health = null;
    for (let i = 0; i < 30; i++) {
      try {
        const resp = await request.get(API_BASE + '/healthz', { timeout: 5000 });
        if (resp.ok()) { health = await resp.json(); break; }
      } catch (e) { /* 后端重启中，继续等 */ }
      await new Promise((r) => setTimeout(r, 2000));
    }
    expect(health, '后端 /healthz 60s 内不可达：' + API_BASE).toBeTruthy();
    const provider = String(health.asrProvider || 'unknown');
    const isMock = provider === 'mock';
    const audioFixture = isMock ? 'sample_audio.wav' : 'tts_speech.wav';
    if (isMock) ensureSampleAudio(); // 静音 fixture 不入库：全新检出缺失时自动生成（与 make_fixtures 同参）

    const evidence = {
      apiOrigin: API_BASE,
      asrProvider: provider,
      audioFixture,
      corsErrors: [],
      consoleErrors: [],
      apiCalls: [],          // {method, path, status, acao}
      jobCreated: null,      // POST /jobs 响应体
      resultSummary: null,   // 首次 GET result 的关键字段
      marksResp: null,
      patchResp: null,
      reloadResultOk: false,
    };

    // 页面 baseURL 与 spec 一致（api.js 读 localStorage['classlens.apiBase']）
    await page.addInitScript((base) => {
      localStorage.setItem('classlens.apiBase', base);
    }, API_BASE);

    page.on('console', (m) => {
      if (m.type() === 'error') {
        const t = m.text();
        evidence.consoleErrors.push(t);
        if (/CORS|Access-Control-Allow-Origin|cross-origin|been blocked/i.test(t)) {
          evidence.corsErrors.push(t);
        }
      }
    });
    page.on('pageerror', (e) => evidence.consoleErrors.push('pageerror: ' + e.message));
    page.on('response', (r) => {
      const u = r.url();
      if (!u.startsWith(API_BASE + '/api/')) return;
      const rec = {
        method: r.request().method(),
        path: u.slice(API_BASE.length),
        status: r.status(),
        acao: r.headers()['access-control-allow-origin'] || null,
      };
      evidence.apiCalls.push(rec);
      if (rec.method === 'POST' && rec.path === '/api/v1/jobs' && r.status() === 202) {
        r.json().then((b) => { evidence.jobCreated = b; }).catch(() => {});
      }
    });

    // 1. 首页 → 录音/导入页（在线：不注入 forceOffline，离线横幅必须不出现）
    await page.goto('/index.html');
    expect(await page.evaluate(() => localStorage.getItem('classlens.forceOffline'))).toBeNull();
    expect(await page.evaluate(() => localStorage.getItem('classlens.apiBase'))).toBe(API_BASE);
    await page.click('#start-record-link');
    await expect(page).toHaveURL(/record\.html/);
    await expect(page.locator('#offline-banner')).toBeHidden();

    // 2. 填课时信息，按 provider 选音频 + 3 页 PPTX（UI accept 只收 pdf/pptx/图片）
    await page.fill('#lesson-title', '在线集成 e2e · 极限与洛必达（' + provider + '）');
    await page.fill('#course-id', 'crs_online_e2e');
    await page.setInputFiles('#audio-file-input', path.join(FIXTURES, audioFixture));
    await page.setInputFiles('#slides-file', path.join(FIXTURES, 'sample_slides.pptx'));
    await expect(page.locator('#slides-name')).toContainText('sample_slides.pptx');

    // 3. review：音频先入 IndexedDB，再上传（真 POST /uploads ×2 + POST /jobs）
    await expect(page.locator('#review-panel')).toBeVisible();
    await expect(page.locator('#review-info')).toContainText('IndexedDB');
    await expect(page.locator('#upload-btn')).toBeEnabled();
    await page.click('#upload-btn');

    // 4. 真轮询（每 2s GET /jobs/{id}）至 done —— 非离线时间模拟
    //    cloud 真转写耗时更长，done 等待放宽到 90s。
    await expect(page.locator('#progress-panel')).toBeVisible();
    await expect(page.locator('#done-panel')).toBeVisible({ timeout: isMock ? 60000 : 90000 });
    await expect(page.locator('#offline-banner')).toBeHidden();
    const href = await page.locator('#open-lesson').getAttribute('href');
    const lessonId = new URL(href, 'http://x/').searchParams.get('lessonId');
    expect(lessonId).toBeTruthy();
    evidence.lessonId = lessonId;
    expect(evidence.jobCreated && evidence.jobCreated.jobId).toBeTruthy();

    // 5. 进入双栏笔记：真 GET /lessons/{id}/result
    await page.click('#open-lesson');
    await expect(page).toHaveURL(/lesson\.html\?lessonId=/);
    await expect(page.locator('#offline-banner')).toBeHidden();

    // 断言一律从真实结果动态取值，不硬编码 mock 的页号/句号。
    const R = await page.evaluate((lid) => window.CLApi.getLessonResult(lid), lessonId);
    const lowSents = R.sentences.filter((s) => s.confidence < 0.6);
    const lowSent = lowSents[0] || null;
    const backtracks = R.sentences.filter((s) => s.alignState === 'backtrack');
    const gaps = R.sentences.filter((s) => s.alignState === 'gap');
    const fixTarget = lowSent || R.sentences[0];
    evidence.resultSummary = {
      durationMs: R.durationMs,
      sentences: R.sentences.length,
      pages: R.pages.length,
      lowConfSentences: lowSents.map((s) => s.id + ':' + s.confidence),
      extensions: (R.extensions || []).map((x) => x.id + ':' + x.kind),
      backtracks: backtracks.map((s) => s.id + ':page' + s.pageNo),
      gaps: gaps.map((s) => s.id),
      doubts: (R.doubts || []).length,
      audioPolicy: R.audioPolicy,
      correctionTarget: fixTarget && fixTarget.id,
    };
    expect(R.sentences.length).toBeGreaterThanOrEqual(1);
    expect(R.pages.length).toBeGreaterThanOrEqual(1);
    expect(R.durationMs).toBeGreaterThan(0);
    await expect(page.locator('.sent')).toHaveCount(R.sentences.length);
    await expect(page.locator('.page-card')).toHaveCount(R.pages.length);

    if (isMock) {
      // mock 严格断言：60s fixture 缩放时间轴，15 句/3 页/低置信恰 1 句（s_8）、
      // s_14 回翻挂第 2 页、s_15 gap、拓展段 digression+board。
      expect(R.durationMs).toBe(60000);
      expect(R.sentences.length).toBe(15);
      expect(R.pages.length).toBe(3);
      const s14 = R.sentences.find((s) => s.id === 's_14');
      expect(s14.alignState).toBe('backtrack');
      await expect(page.locator('.sent[data-sid="s_14"] .badge-back')).toBeVisible();
      await expect(page.locator('.page-card[data-page-no="' + s14.pageNo + '"] .badge-back')).toBeVisible();
      expect(R.pages[s14.pageNo - 1].revisited).toBe(true);
      await expect(page.locator('.sent[data-sid="s_15"] .badge-gap')).toBeVisible();
      await expect(page.locator('#extensions-card')).toBeVisible();
      expect(await page.locator('.ext-card').count()).toBeGreaterThanOrEqual(1);
      expect(lowSents.length).toBe(1);
      await expect(page.locator('.sent.low-conf')).toHaveCount(1);
      evidence.resultSummary.s14 = { pageNo: s14.pageNo, alignState: s14.alignState };
    } else {
      // cloud/funasr 放宽：低置信/拓展/回翻存在与否都合法，有则校验结构一致。
      await expect(page.locator('.sent.low-conf')).toHaveCount(lowSents.length);
      if ((R.extensions || []).length > 0) {
        await expect(page.locator('#extensions-card')).toBeVisible();
        expect(await page.locator('.ext-card').count()).toBe(R.extensions.length);
      }
      for (const s of backtracks) {
        await expect(page.locator('.sent[data-sid="' + s.id + '"] .badge-back')).toBeVisible();
        await expect(page.locator('.page-card[data-page-no="' + s.pageNo + '"] .badge-back')).toBeVisible();
        expect(R.pages[s.pageNo - 1].revisited).toBe(true);
      }
      for (const s of gaps) {
        await expect(page.locator('.sent[data-sid="' + s.id + '"] .badge-gap')).toBeVisible();
      }
    }
    if (lowSent) {
      await expect(page.locator('.sent[data-sid="' + lowSent.id + '"]')).toHaveClass(/low-conf/);
    }
    // ephemeral：服务端音频已即焚，但本地副本仍可回跳
    expect(R.audioPolicy.serverDeletedAt).toBeTruthy();
    await expect(page.locator('#audio-source-label')).toContainText('IndexedDB');
    await expect(page.locator('#play-btn')).toBeEnabled({ timeout: 10000 });

    // 6. 疑点锚：真跨域 POST /marks（done 后提交 → 后端立即映射 doubts 写回结果）
    //    mock 30000ms；cloud 用 min(30000, durationMs-2000)，保证落在真实音频内。
    const atMs = isMock ? 30000 : Math.max(0, Math.min(30000, R.durationMs - 2000));
    const marksResp = await page.evaluate(([lid, ms]) =>
      window.CLApi.postMarks(lid, [{ atMs: ms, note: '在线 e2e 疑点锚：这里没听懂' }]), [lessonId, atMs]);
    evidence.marksResp = marksResp;
    evidence.marksAtMs = atMs;
    expect(marksResp.saved).toBe(1);
    await page.reload(); // 重新 GET result，拿到映射后的 doubts
    await expect(page.locator('.doubt-item[data-mark-id="mk_01"]')).toBeVisible();
    await expect(page.locator('.doubt-item[data-mark-id="mk_01"]')).toContainText('这里没听懂');
    await expect(page.locator('#doubt-unresolved-count')).toContainText('未解决 1 / 1');
    const doubt = await page.evaluate(async (lid) => {
      const r = await window.CLApi.getLessonResult(lid);
      return r.doubts[0];
    }, lessonId);
    expect(doubt.sentenceId).toBeTruthy(); // 映射到了具体句（非 null）
    evidence.doubtMapped = doubt;

    // 7. 点页回跳音频：第一个 startMs>0 的页头（没有则第 1 页），音频源=本地 blob 副本
    const seekPage = R.pages.find((p) => p.startMs > 0) || R.pages[0];
    const target = seekPage.startMs / 1000;
    await page.locator('.page-card[data-page-no="' + seekPage.pageNo + '"] .page-head').click();
    await expect.poll(
      async () => {
        const ct = await page.evaluate(() => document.getElementById('audio-el').currentTime);
        return Math.abs(ct - target);
      },
      { timeout: 8000 }
    ).toBeLessThanOrEqual(0.35);
    const ct = await page.evaluate(() => document.getElementById('audio-el').currentTime);
    expect(Math.abs(ct - target)).toBeLessThanOrEqual(0.35);
    expect(await page.evaluate(() => document.getElementById('audio-el').src.startsWith('blob:'))).toBe(true);
    evidence.seek = { pageNo: seekPage.pageNo, targetSec: target, actualSec: ct };

    // 8. 纠错：真跨域 PATCH /corrections（目标=低置信首句否则首句），
    //    applied>=1 且 wordlistUpdated=true（后缀引入新词，server/app.py:380）。
    const fixId = fixTarget.id;
    const row = page.locator('.sent[data-sid="' + fixId + '"]');
    const oldText = await row.locator('.sent-text').textContent();
    const newText = oldText + '（在线 e2e 已纠错）';
    await row.locator('[data-action="correct"]').click();
    await row.locator('textarea').fill(newText);
    const patchPromise = page.waitForResponse(
      (r) => r.url() === API_BASE + '/api/v1/lessons/' + lessonId + '/corrections'
        && r.request().method() === 'PATCH',
      { timeout: 15000 }
    );
    await row.locator('button', { hasText: '保存纠错' }).click();
    const patchHttp = await patchPromise;
    expect(patchHttp.status()).toBe(200);
    const patchBody = await patchHttp.json();
    evidence.patchResp = patchBody;
    expect(patchBody.applied).toBeGreaterThanOrEqual(1);
    expect(patchBody.wordlistUpdated).toBe(true);
    await expect(row.locator('.sent-text')).toHaveText(newText);
    await expect(row.locator('.badge-ok')).toBeVisible();

    // 9. 刷新：结果从真 GET /lessons/{id}/result 恢复（纠错/疑点/页数都在）
    const resultPromise = page.waitForResponse(
      (r) => r.url() === API_BASE + '/api/v1/lessons/' + lessonId + '/result'
        && r.request().method() === 'GET',
      { timeout: 15000 }
    );
    await page.reload();
    const resultHttp = await resultPromise;
    expect(resultHttp.status()).toBe(200);
    evidence.reloadResultOk = true;
    await expect(page.locator('#offline-banner')).toBeHidden();
    await expect(page.locator('.sent[data-sid="' + fixId + '"] .sent-text')).toHaveText(newText);
    await expect(page.locator('.sent[data-sid="' + fixId + '"] .badge-ok')).toBeVisible();
    await expect(page.locator('.page-card')).toHaveCount(R.pages.length);
    await expect(page.locator('.doubt-item[data-mark-id="mk_01"]')).toBeVisible();
    const restored = await resultHttp.json();
    expect(restored.sentences.find((s) => s.id === fixId).text).toBe(newText);
    expect(restored.sentences.find((s) => s.id === fixId).corrected).toBe(true);
    expect(restored.doubts.length).toBeGreaterThanOrEqual(1);

    // 10. CORS 结论：无浏览器 CORS 报错；所有 API 响应都带放行头
    expect(evidence.corsErrors).toEqual([]);
    expect(evidence.apiCalls.length).toBeGreaterThanOrEqual(8);
    for (const c of evidence.apiCalls) expect(c.acao).toBe('*');
    evidence.corsVerdict = 'PASS: 8090 → ' + API_BASE + ' 跨域全部放行（ACAO=*），无 CORS 报错';

    console.log('ONLINE_E2E_EVIDENCE ' + JSON.stringify(evidence, null, 1));
  });
});