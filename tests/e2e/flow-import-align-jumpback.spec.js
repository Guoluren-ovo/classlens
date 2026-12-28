/* 关键流①：导入音频 → 上传建任务 → 对齐完成 → 双栏笔记 → 点句回跳音频
 * 全程离线演示模式（横幅显式标注）；音频为自制的 1320s 静音 WAV，
 * 覆盖 mock 全部句子时间戳（最大 endMs=1230000），保证 seek 可验证。
 */
'use strict';
const { test, expect, buildSilentWav } = require('./helpers');

test('导入→对齐→双栏回跳', async ({ page }) => {
  // 1. 录音页：离线横幅 + 导入音频
  await page.goto('/record.html');
  await expect(page.locator('#offline-banner')).toBeVisible();
  await page.fill('#lesson-title', '高数复习 · e2e 导入流');
  await page.fill('#course-id', 'crs_math2026');
  await page.setInputFiles('#audio-file-input', {
    name: 'e2e-audio.wav', mimeType: 'audio/wav', buffer: buildSilentWav(1320),
  });

  // 2. review：本地副本先入 IndexedDB，再允许上传
  await expect(page.locator('#review-panel')).toBeVisible();
  await expect(page.locator('#review-info')).toContainText('IndexedDB');
  await expect(page.locator('#upload-btn')).toBeEnabled();
  await page.click('#upload-btn');

  // 3. 离线任务按时间推进（约 5.4s 完成），轮询至 done
  await expect(page.locator('#progress-panel')).toBeVisible();
  await expect(page.locator('#done-panel')).toBeVisible({ timeout: 30000 });
  await expect(page.locator('#done-summary')).toContainText('离线模拟');
  await page.click('#open-lesson');

  // 4. 双栏笔记：15 句 / 3 页 / 1 个低置信句 / gap 与回翻标记
  await expect(page).toHaveURL(/lesson\.html\?lessonId=/);
  await expect(page.locator('#offline-banner')).toBeVisible();
  await expect(page.locator('.sent')).toHaveCount(15);
  await expect(page.locator('.sent.low-conf')).toHaveCount(1);
  await expect(page.locator('.page-card')).toHaveCount(3);
  await expect(page.locator('.sent[data-sid="s_15"] .badge-gap')).toBeVisible();
  await expect(page.locator('.sent[data-sid="s_14"] .badge-back')).toBeVisible();
  await expect(page.locator('.page-card[data-page-no="3"] .badge-back')).toBeVisible();
  // 可信度报告：对齐覆盖率 = (15-1)/15 = 93.3%
  await expect(page.locator('.trust-row[data-metric="coverage"]')).toContainText('93.3%');
  // 要点引用可回溯
  await expect(page.locator('.cite-chip').first()).toBeVisible();

  // 5. 音频来自本机 IndexedDB 副本（服务端即焚不影响回跳）
  await expect(page.locator('#play-btn')).toBeEnabled({ timeout: 10000 });
  await expect(page.locator('#audio-source-label')).toContainText('IndexedDB');
  await expect(page.locator('#seek-range')).toHaveAttribute('max', '1320000');

  // 6. 点句回跳：s_9.startMs=741000 → currentTime≈741s，且该句高亮
  await page.locator('.sent[data-sid="s_9"]').click();
  await expect.poll(
    () => page.evaluate(() => document.getElementById('audio-el').currentTime),
    { timeout: 8000 }
  ).toBeGreaterThan(740);
  await expect(page.locator('.sent[data-sid="s_9"]')).toHaveClass(/active/);
});
