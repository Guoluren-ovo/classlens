/* 视频 → PPT / 语音要点 PPT 辅助能力 e2e（契约 v0.4.0-draft）
 * 离线用例（helpers.js 注入 forceOffline，不依赖 8000 后端）：
 *   ① 上传 sample_video.mp4 → video2lesson job done → lesson 页［生成 PPT］→ fusion 模态
 *      → 预览 slide 卡 >=3 ＋ 帧图可见 ＋ notes 时间戳 ＋ 下载 href 含 /pptx ＋ 演示口径徽章；
 *   ② audio-only 课时选 visual-recover → 422 NO_VISUAL_SLIDES 诚实空态 → 改 keypoints 成功；
 *   ③ 未勾 consent → badges 含演示口径＋mock 横幅；勾选后离线仍 mock（诚实，不假云端）。
 * 在线门控用例：裸 @playwright/test，仅 CLASSLENS_ONLINE=1 才跑（照 online.spec.js 惯例），真链路动态断言：
 *   视频 video2lesson→visualPages(≥2、kinds⊆{slide,board}、低置信标黄)→帧端点 image/png→
 *   deck(fusion) done(slideCount≥4、badges 含 mock-outline/mock-ocr、notes 带 atMs)→pptx 200+PK magic→
 *   GET /lessons/{id}/decks ≥1→音频课时 visual-recover 422 NO_VISUAL_SLIDES 诚实空态→改 keypoints 成功。
 *   一律从真实结果动态取值，不硬编码后端帧数/页数。
 */
'use strict';
const { test, expect, ensureSampleAudio } = require('./helpers');
const { test: bareTest } = require('@playwright/test');
const path = require('path');

const FIXTURES = path.join(__dirname, '..', '..', 'tools', 'fixtures');
const VIDEO_PATH = path.join(FIXTURES, 'sample_video.mp4');
// sample_audio.wav 被 .gitignore 排除（音频不入库）：全新检出/CI 无此文件，缺失时按 tools/make_fixtures.py 同参自动生成
const AUDIO_PATH = ensureSampleAudio();

test('① 视频上传→video2lesson→生成 PPT（fusion）预览＋帧图＋时间戳＋下载', async ({ page }, testInfo) => {
  // 1. 录音页：离线横幅 + 导入视频
  await page.goto('/record.html');
  await expect(page.locator('#offline-banner')).toBeVisible();
  await expect(page.locator('#video-hint')).toContainText('500MB');
  await page.fill('#lesson-title', '高数复习 · e2e 视频流');
  await page.fill('#course-id', 'crs_math2026');
  await page.setInputFiles('#video-file-input', VIDEO_PATH);

  // 2. review：视频徽章 + 视频预览 + 本地副本
  await expect(page.locator('#review-panel')).toBeVisible();
  await expect(page.locator('#video-badge')).toBeVisible();
  await expect(page.locator('#video-badge')).toHaveText('视频');
  await expect(page.locator('#preview-video')).toBeVisible();
  await expect(page.locator('#review-info')).toContainText('导入视频');
  await expect(page.locator('#review-info')).toContainText('IndexedDB');
  await expect(page.locator('#upload-btn')).toBeEnabled();
  await page.click('#upload-btn');

  // 3. 离线 video2lesson 任务按时间推进（约 9.8s 完成）
  await expect(page.locator('#progress-panel')).toBeVisible();
  await expect(page.locator('#done-panel')).toBeVisible({ timeout: 30000 });
  await expect(page.locator('#done-summary')).toContainText('离线模拟');
  await expect(page.locator('#done-summary')).toContainText('视频画面帧 3 张');
  await page.click('#open-lesson');

  // 4. lesson 页：视频画面帧参考卡（诚实标注）＋独立［生成 PPT］按钮
  await expect(page).toHaveURL(/lesson\.html\?lessonId=/);
  await expect(page.locator('#offline-banner')).toBeVisible();
  await expect(page.locator('#visual-pages-card')).toBeVisible();
  await expect(page.locator('.visual-frame-card')).toHaveCount(3);
  await expect(page.locator('.visual-frame-card.low-conf')).toHaveCount(1);
  await expect(page.locator('#visual-pages-card')).toContainText('画面帧·非可编辑原 PPT');
  const openBtn = page.locator('[data-testid="deck-open"]');
  await expect(openBtn).toBeVisible();
  await openBtn.click();

  // 5. 模态：fusion 默认选中 + consent 未勾
  await expect(page.locator('#deck-modal')).toBeVisible();
  await expect(page.locator('[data-testid="deck-mode-fusion"]')).toBeChecked();
  await expect(page.locator('[data-testid="deck-consent"]')).not.toBeChecked();
  await page.click('[data-testid="deck-start"]');

  // 6. 进度态 → 预览（离线 deck 约 4s 完成）
  await expect(page.locator('#deck-progress')).toBeVisible();
  await expect(page.locator('#deck-preview')).toBeVisible({ timeout: 20000 });

  // 7. slide 卡 >=3，含画面还原/板书还原 layout
  const slides = page.locator('.deck-slide');
  await expect(slides.first()).toBeVisible();
  expect(await slides.count()).toBeGreaterThanOrEqual(3);
  await expect(page.locator('.deck-slide[data-layout="visual"]').first()).toBeVisible();
  await expect(page.locator('.deck-slide[data-layout="board"]').first()).toBeVisible();

  // 8. 帧图可见且真实渲染（naturalWidth>0）
  const frame = page.locator('.deck-slide img.deck-frame').first();
  await expect(frame).toBeVisible();
  expect(await frame.evaluate((img) => img.naturalWidth)).toBeGreaterThan(0);

  // 9. notes 时间戳列表 [mm:ss]
  await expect(page.locator('.deck-note').first()).toBeVisible();
  await expect(page.locator('.deck-note').first()).toContainText(/\[\d{2}:\d{2}\]/);

  // 10. 下载链接 href 含 /pptx
  const dl = page.locator('[data-testid="deck-download"]');
  await expect(dl).toBeVisible();
  expect(await dl.getAttribute('href')).toContain('/pptx');

  // 11. 诚实徽章：演示口径 + 画面帧·非可编辑原 PPT + 低置信；mock 横幅（未勾 consent）
  await expect(page.locator('[data-testid="deck-badges"]')).toContainText('演示口径');
  await expect(page.locator('[data-testid="deck-badges"]')).toContainText('画面帧·非可编辑原 PPT');
  await expect(page.locator('[data-testid="deck-badges"] [data-badge="low-confidence"]')).toBeVisible();
  await expect(page.locator('[data-testid="deck-mock-banner"]')).toBeVisible();
  await expect(page.locator('.deck-slide.low-conf').first()).toBeVisible();

  // 12. 截图证据（模态预览）
  await page.locator('#deck-modal .deck-box').screenshot({ path: testInfo.outputPath('deck-modal-preview.png') });
});

test('② audio-only 选 visual-recover→422 诚实空态→改 keypoints 成功', async ({ page }) => {
  // 1. 上传音频（复用现有 fixture）→ done → lesson
  await page.goto('/record.html');
  await expect(page.locator('#offline-banner')).toBeVisible();
  await page.fill('#lesson-title', '高数复习 · e2e 音频流');
  await page.setInputFiles('#audio-file-input', AUDIO_PATH);
  await expect(page.locator('#review-panel')).toBeVisible();
  await expect(page.locator('#video-badge')).toBeHidden();
  await expect(page.locator('#upload-btn')).toBeEnabled();
  await page.click('#upload-btn');
  await expect(page.locator('#done-panel')).toBeVisible({ timeout: 30000 });
  await page.click('#open-lesson');
  await expect(page).toHaveURL(/lesson\.html\?lessonId=/);
  // 音频课时没有画面帧参考卡
  await expect(page.locator('#visual-pages-card')).toHaveCount(0);

  // 2. 打开模态选 visual-recover
  await page.locator('[data-testid="deck-open"]').click();
  await expect(page.locator('#deck-modal')).toBeVisible();
  await page.locator('[data-testid="deck-mode-visual-recover"]').check();
  await page.click('[data-testid="deck-start"]');

  // 3. 422 NO_VISUAL_SLIDES 诚实空态 + 引导改选语音要点
  await expect(page.locator('[data-testid="deck-error"]')).toBeVisible({ timeout: 15000 });
  await expect(page.locator('#deck-error-text')).toContainText('NO_VISUAL_SLIDES');
  await expect(page.locator('#deck-error-text')).toContainText('语音要点');
  await expect(page.locator('[data-testid="deck-switch-keypoints"]')).toBeVisible();
  // 不假成功：此时无预览
  await expect(page.locator('#deck-preview')).toBeHidden();

  // 4. 改选语音要点 → 成功预览（无帧图）
  await page.click('[data-testid="deck-switch-keypoints"]');
  await expect(page.locator('#deck-preview')).toBeVisible({ timeout: 20000 });
  expect(await page.locator('.deck-slide').count()).toBeGreaterThanOrEqual(3);
  await expect(page.locator('.deck-slide img.deck-frame')).toHaveCount(0);
  await expect(page.locator('[data-testid="deck-badges"]')).toContainText('演示口径大纲');
  await expect(page.locator('[data-testid="deck-download"]')).toHaveAttribute('href', /\/pptx/);
});

test('③ 未勾 consent→演示口径徽章＋mock 横幅；勾选后离线仍诚实 mock', async ({ page }) => {
  // 直接用内置样例课时（audio，fusion 会诚实降级）
  await page.goto('/lesson.html?lessonId=les_20261215_001');
  await expect(page.locator('#offline-banner')).toBeVisible();
  await page.locator('[data-testid="deck-open"]').click();
  await expect(page.locator('#deck-modal')).toBeVisible();
  await expect(page.locator('[data-testid="deck-mode-fusion"]')).toBeChecked();
  await expect(page.locator('[data-testid="deck-consent"]')).not.toBeChecked();
  await page.click('[data-testid="deck-start"]');
  await expect(page.locator('#deck-preview')).toBeVisible({ timeout: 20000 });

  // 未勾 consent：演示口径徽章 + mock 横幅 + 无画面降级徽章
  await expect(page.locator('[data-testid="deck-badges"]')).toContainText('演示口径大纲');
  await expect(page.locator('[data-testid="deck-mock-banner"]')).toBeVisible();
  await expect(page.locator('[data-testid="deck-badges"] [data-badge="degraded-no-visual"]')).toBeVisible();
  await expect(page.locator('#deck-meta')).toContainText('mock');

  // 勾选 consent 后离线仍 mock（诚实：离线不调用云端，不假成功）
  await page.click('#deck-close');
  await expect(page.locator('#deck-modal')).toHaveCount(0);
  await page.locator('[data-testid="deck-open"]').click();
  await page.locator('[data-testid="deck-consent"]').check();
  await page.click('[data-testid="deck-start"]');
  await expect(page.locator('#deck-preview')).toBeVisible({ timeout: 20000 });
  await expect(page.locator('[data-testid="deck-mock-banner"]')).toBeVisible();
  await expect(page.locator('[data-testid="deck-badges"]')).toContainText('演示口径');
});

/* ---------- 在线门控（真后端全链路，照 online.spec.js 惯例：裸 @playwright/test） ---------- */
const ONLINE = process.env.CLASSLENS_ONLINE === '1';
const API_BASE = (process.env.CLASSLENS_API_BASE
  || process.env.CLASSLENS_API_ORIGIN
  || 'http://127.0.0.1:8000').replace(/\/+$/, '');

bareTest.describe('video-deck 在线门控（真后端全链路，动态断言）', () => {
  bareTest.skip(!ONLINE, '默认跳过：设 CLASSLENS_ONLINE=1 且后端常驻新 /deck 端点后运行');
  bareTest.setTimeout(180000);

  bareTest('在线 video2lesson→deck(fusion)→pptx＋帧 PNG＋422 诚实空态（动态断言）', async ({ page, request }, testInfo) => {
    // 0. 探活（后端可能重启中，最多等 60s）；provider 以运行时 /healthz 为准
    let health = null;
    for (let i = 0; i < 30; i++) {
      try {
        const r = await request.get(API_BASE + '/healthz', { timeout: 5000 });
        if (r.ok()) { health = await r.json(); break; }
      } catch (e) { /* 重启中，继续等 */ }
      await new Promise((r) => setTimeout(r, 2000));
    }
    expect(health, '后端 /healthz 60s 内不可达：' + API_BASE).toBeTruthy();
    const isMock = String(health.asrProvider || '') === 'mock';
    const evidence = { apiOrigin: API_BASE, asrProvider: health.asrProvider };

    // 页面 baseURL 与 spec 一致；不注入 forceOffline（真 HTTP）
    await page.addInitScript((base) => { localStorage.setItem('classlens.apiBase', base); }, API_BASE);

    // 1. 上传视频 → video2lesson → 真轮询 done
    await page.goto('/record.html');
    expect(await page.evaluate(() => localStorage.getItem('classlens.forceOffline'))).toBeNull();
    await expect(page.locator('#offline-banner')).toBeHidden();
    await page.fill('#lesson-title', '在线视频 e2e · 画面帧→PPT');
    await page.fill('#course-id', 'crs_online_video_e2e');
    await page.setInputFiles('#video-file-input', VIDEO_PATH);
    await expect(page.locator('#review-panel')).toBeVisible();
    await expect(page.locator('#video-badge')).toBeVisible();
    await expect(page.locator('#upload-btn')).toBeEnabled();
    await page.click('#upload-btn');
    await expect(page.locator('#progress-panel')).toBeVisible();
    await expect(page.locator('#done-panel')).toBeVisible({ timeout: 90000 });
    const href = await page.locator('#open-lesson').getAttribute('href');
    const lessonId = new URL(href, 'http://x/').searchParams.get('lessonId');
    expect(lessonId).toBeTruthy();
    evidence.videoLessonId = lessonId;
    await page.click('#open-lesson');
    await expect(page).toHaveURL(/lesson\.html\?lessonId=/);
    await expect(page.locator('#offline-banner')).toBeHidden();

    // 2. 结果动态断言：sourceKind=video、visualPages≥2、kinds⊆{slide,board}、sentences≥10
    const R = await page.evaluate((lid) => window.CLApi.getLessonResult(lid), lessonId);
    expect(R.sourceKind).toBe('video');
    const vps = R.visualPages || [];
    expect(vps.length).toBeGreaterThanOrEqual(2);
    for (const vp of vps) expect(['slide', 'board']).toContain(vp.kind);
    expect(R.sentences.length).toBeGreaterThanOrEqual(10);
    const lowPages = vps.filter((vp) => vp.ocrConfidence != null && vp.ocrConfidence < 0.6);
    evidence.visualPages = vps.map((vp) => ({ pageId: vp.pageId, kind: vp.kind, ocrConfidence: vp.ocrConfidence }));
    evidence.sentences = R.sentences.length;
    evidence.lowConfPages = lowPages.map((vp) => vp.pageId);

    // 画面帧参考卡：数量与结果一致；低置信页标黄徽章（mock 必有低置信板书页）
    await expect(page.locator('#visual-pages-card')).toBeVisible();
    await expect(page.locator('.visual-frame-card')).toHaveCount(vps.length);
    if (isMock) {
      expect(lowPages.length).toBeGreaterThanOrEqual(1);
      await expect(page.locator('.visual-frame-card.low-conf')).toHaveCount(lowPages.length);
      await expect(page.locator('.visual-frame-card.low-conf .badge-low').first()).toBeVisible();
    } else if (lowPages.length) {
      await expect(page.locator('.visual-frame-card.low-conf')).toHaveCount(lowPages.length);
    }
    const fimg = page.locator('#visual-pages-card img.deck-frame').first();
    await expect(fimg).toBeVisible();
    expect(await fimg.evaluate((im) => im.naturalWidth)).toBeGreaterThan(0);

    // 帧端点：image/png ＋ PNG magic（frameId=VisualPage.pageId）
    const frameResp = await request.get(API_BASE + vps[0].frameUrl);
    expect(frameResp.status()).toBe(200);
    expect(frameResp.headers()['content-type'] || '').toContain('image/png');
    const fbuf = await frameResp.body();
    expect([fbuf[0], fbuf[1], fbuf[2], fbuf[3]]).toEqual([0x89, 0x50, 0x4e, 0x47]);
    evidence.frameContentType = frameResp.headers()['content-type'];

    // 3. 模态 fusion → done → 动态断言 slideCount≥4 / badges / notes atMs
    await page.locator('[data-testid="deck-open"]').click();
    await expect(page.locator('#deck-modal')).toBeVisible();
    await expect(page.locator('[data-testid="deck-mode-fusion"]')).toBeChecked();
    await expect(page.locator('[data-testid="deck-consent"]')).not.toBeChecked();
    await page.click('[data-testid="deck-start"]');
    await expect(page.locator('#deck-preview')).toBeVisible({ timeout: 60000 });
    const deckId = await page.locator('[data-testid="deck-download"]').getAttribute('data-deck-id');
    expect(deckId).toBeTruthy();
    const deck = await page.evaluate((id) => window.CLApi.getDeck(id), deckId);
    expect(deck.status).toBe('done');
    expect(deck.provider).toBe('mock'); // consentCloud=false → 必 mock（契约）
    expect(deck.slideCount).toBeGreaterThanOrEqual(4);
    expect(deck.badges).toContain('mock-outline');
    expect(deck.badges).toContain('mock-ocr');
    const slides = (deck.outline && deck.outline.slides) || [];
    expect(slides.length).toBeGreaterThanOrEqual(4);
    const noted = slides.filter((s) => (s.notes || []).length);
    expect(noted.length).toBeGreaterThanOrEqual(1);
    expect(typeof noted[0].notes[0].atMs).toBe('number');
    expect(noted[0].notes[0].atMs).toBeGreaterThanOrEqual(0);
    expect(slides.some((s) => s.frameUrl)).toBe(true);
    evidence.deck = { deckId, slideCount: deck.slideCount, slides: slides.length, badges: deck.badges, provider: deck.provider };

    // UI 与数据一致：slide 卡数 / 中文徽章 / notes 时间戳 / 下载 href
    await expect(page.locator('.deck-slide')).toHaveCount(slides.length);
    await expect(page.locator('[data-testid="deck-badges"]')).toContainText('演示口径大纲');
    await expect(page.locator('[data-testid="deck-badges"]')).toContainText('演示口径 OCR');
    await expect(page.locator('.deck-note').first()).toContainText(/\[\d{2}:\d{2}\]/);
    await expect(page.locator('[data-testid="deck-download"]')).toHaveAttribute('href', /\/pptx/);
    await page.locator('#deck-modal .deck-box').screenshot({ path: testInfo.outputPath('deck-online-preview.png') });

    // 历史列表 ≥1
    const list = await page.evaluate((lid) => window.CLApi.listDecks(lid), lessonId);
    expect((list.items || []).length).toBeGreaterThanOrEqual(1);
    evidence.decksListCount = (list.items || []).length;

    // pptx 下载：200 ＋ PK magic（zip/pptx 签名）
    const pptxResp = await request.get(API_BASE + deck.pptxUrl);
    expect(pptxResp.status()).toBe(200);
    const pbuf = await pptxResp.body();
    expect([pbuf[0], pbuf[1]]).toEqual([0x50, 0x4b]);
    evidence.pptxBytes = pbuf.length;

    // 4. 音频课时（新建）→ visual-recover → 422 NO_VISUAL_SLIDES 诚实空态 → 改 keypoints 成功
    await page.goto('/record.html');
    await page.fill('#lesson-title', '在线音频 e2e · 422 空态');
    await page.setInputFiles('#audio-file-input', AUDIO_PATH);
    await page.setInputFiles('#slides-file', path.join(FIXTURES, 'sample_slides.pptx'));
    await expect(page.locator('#upload-btn')).toBeEnabled();
    await page.click('#upload-btn');
    await expect(page.locator('#done-panel')).toBeVisible({ timeout: 90000 });
    const aHref = await page.locator('#open-lesson').getAttribute('href');
    const audioLessonId = new URL(aHref, 'http://x/').searchParams.get('lessonId');
    expect(audioLessonId).toBeTruthy();
    evidence.audioLessonId = audioLessonId;
    await page.click('#open-lesson');
    await expect(page).toHaveURL(/lesson\.html\?lessonId=/);
    await expect(page.locator('#visual-pages-card')).toHaveCount(0);
    await page.locator('[data-testid="deck-open"]').click();
    await expect(page.locator('#deck-modal')).toBeVisible();
    await page.locator('[data-testid="deck-mode-visual-recover"]').check();
    await page.click('[data-testid="deck-start"]');
    await expect(page.locator('[data-testid="deck-error"]')).toBeVisible({ timeout: 30000 });
    await expect(page.locator('#deck-error-text')).toContainText('NO_VISUAL_SLIDES');
    await expect(page.locator('#deck-error-text')).toContainText('语音要点');
    await expect(page.locator('[data-testid="deck-switch-keypoints"]')).toBeVisible();
    await expect(page.locator('#deck-preview')).toBeHidden(); // 不假成功
    evidence.noVisual422 = true;
    await page.click('[data-testid="deck-switch-keypoints"]');
    await expect(page.locator('#deck-preview')).toBeVisible({ timeout: 60000 });
    await expect(page.locator('.deck-slide img.deck-frame')).toHaveCount(0); // keypoints 无帧图

    console.log('VIDEO_DECK_ONLINE_EVIDENCE ' + JSON.stringify(evidence, null, 1));
  });
});
