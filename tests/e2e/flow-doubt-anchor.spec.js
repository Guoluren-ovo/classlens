/* 关键流②：课中疑点锚（"这里没听懂"）→ 上传 → 课后疑点清单 → 回跳 / 已弄懂
 * 用演示音频（本地合成提示音，页面已诚实标注）走完整录音态流程，无需麦克风。
 * 第二个用例验证样例课时的既有疑点清单与"已弄懂"对可信度报告的联动。
 */
'use strict';
const { test, expect } = require('./helpers');

test('疑点锚→课后清单→回跳→已弄懂', async ({ page }) => {
  await page.goto('/record.html');
  await expect(page.locator('#offline-banner')).toBeVisible();

  // 1. 演示录音态（无麦克风降级路径之一）
  await page.click('#demo-audio-btn');
  await expect(page.locator('#doubt-btn')).toBeEnabled({ timeout: 20000 });
  await expect(page.locator('#demo-notice')).toBeVisible();

  // 2. 记一个疑点锚：atMs 为当前录音毫秒
  await page.fill('#doubt-note', '这里没听懂：e2e 疑点');
  await page.click('#doubt-btn');
  await expect(page.locator('.anchor-chip')).toHaveCount(1);
  const atMs = Number(await page.locator('.anchor-chip').first().getAttribute('data-at-ms'));
  expect(atMs).toBeGreaterThan(0);
  await expect(page.locator('#anchor-count')).toHaveText('1');

  // 3. 停止 → 上传（marks 随上传提交）→ 完成
  await page.click('#record-btn'); // 停止（演示）
  await expect(page.locator('#review-panel')).toBeVisible();
  await expect(page.locator('#upload-btn')).toBeEnabled();
  await page.click('#upload-btn');
  await expect(page.locator('#done-panel')).toBeVisible({ timeout: 30000 });
  await page.click('#open-lesson');

  // 4. 课后疑点清单：锚出现在清单里，带时间/备注/最近句映射
  const item = page.locator('.doubt-item[data-mark-id="mk_01"]');
  await expect(item).toBeVisible();
  await expect(item).toHaveAttribute('data-at-ms', String(atMs));
  await expect(item.locator('.doubt-note')).toHaveText('这里没听懂：e2e 疑点');
  await expect(item).toContainText('句 s_'); // 已映射到转写句
  await expect(page.locator('#doubt-unresolved-count')).toHaveText('未解决 1 / 1');

  // 5. 回跳：audio.currentTime ≈ atMs/1000（本地演示音频副本）
  await expect(page.locator('#play-btn')).toBeEnabled({ timeout: 10000 });
  await item.locator('button', { hasText: '回跳' }).click();
  await expect.poll(
    () => page.evaluate(() => document.getElementById('audio-el').currentTime),
    { timeout: 8000 }
  ).toBeGreaterThanOrEqual(atMs / 1000 - 0.3);

  // 6. 已弄懂 → resolved，未解决数归零
  await item.locator('button', { hasText: '已弄懂' }).click();
  await expect(page.locator('.doubt-item[data-mark-id="mk_01"] .badge-ok')).toBeVisible();
  await expect(page.locator('#doubt-unresolved-count')).toHaveText('未解决 0 / 1');
});

test('样例课时疑点清单与已弄懂联动', async ({ page }) => {
  await page.goto('/lesson.html?lessonId=les_20261215_001');
  await expect(page.locator('.doubt-item')).toHaveCount(2);
  // mk_01 未解决（745000 → s_9/页3），mk_02 已解决
  await expect(page.locator('.doubt-item[data-mark-id="mk_01"]')).not.toHaveClass(/resolved/);
  await expect(page.locator('.doubt-item[data-mark-id="mk_02"]')).toHaveClass(/resolved/);
  await expect(page.locator('#doubt-unresolved-count')).toHaveText('未解决 1 / 2');
  await expect(page.locator('.trust-row[data-metric="doubts"]')).toContainText('未解决 1');

  // 无本地副本时诚实提示：回跳不可用 + 可重新导入（跨设备已知限制）
  await expect(page.locator('#play-btn')).toBeDisabled();
  await expect(page.locator('#audio-source-label')).toContainText('无本地音频副本');
  await expect(page.locator('#import-local-btn')).toBeVisible();

  // 已弄懂 mk_01 → 报告卡疑点行联动
  await page.locator('.doubt-item[data-mark-id="mk_01"] button', { hasText: '已弄懂' }).click();
  await expect(page.locator('.doubt-item[data-mark-id="mk_01"] .badge-ok')).toBeVisible();
  await expect(page.locator('#doubt-unresolved-count')).toHaveText('未解决 0 / 2');
  await expect(page.locator('.trust-row[data-metric="doubts"]')).toContainText('未解决 0');
});
