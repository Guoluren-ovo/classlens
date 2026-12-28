/* 关键流③：纠错（改转写文本）→ PATCH corrections → 每百句纠错数学习曲线更新
 * 样例课时 les_20261215_001（courseId=crs_math2026）：
 * 离线 stats = mock/course-stats.json 四会话 + 本机纠错合并重算。
 */
'use strict';
const { test, expect } = require('./helpers');

test('纠错→学习曲线', async ({ page }) => {
  await page.goto('/lesson.html?lessonId=les_20261215_001');
  await expect(page.locator('#offline-banner')).toBeVisible();

  // 1. 初始曲线：4 个会话，样例课时纠错数为 0，整体趋势下降
  await expect(page.locator('#curve-canvas')).toBeVisible();
  const wrap = page.locator('#curve-wrap');
  await expect.poll(async () => (await wrap.getAttribute('data-session-count'))).toBe('4');
  expect(Number(await wrap.getAttribute('data-last-corrections'))).toBe(0);
  const before = JSON.parse(await wrap.getAttribute('data-sessions'));
  expect(before[0].correctionsPer100).toBeGreaterThan(before[1].correctionsPer100);
  expect(before[1].correctionsPer100).toBeGreaterThan(before[2].correctionsPer100);

  // 2. 对低置信句 s_9 纠错
  const row = page.locator('.sent[data-sid="s_9"]');
  await expect(row).toHaveClass(/low-conf/);
  await row.locator('[data-action="correct"]').click();
  const newText = '洛必达法则要求分子分母同时趋于零或无穷，这里需要先验证条件。';
  await row.locator('textarea').fill(newText);
  await row.locator('button', { hasText: '保存纠错' }).click();

  // 3. 句子更新 + 已纠错徽章
  await expect(row.locator('.sent-text')).toHaveText(newText);
  await expect(row.locator('.badge-ok')).toBeVisible();

  // 4. 曲线更新：correctionsPer100 = 1/15*100 ≈ 6.7 > 0
  await expect.poll(
    async () => Number(await wrap.getAttribute('data-last-corrections')),
    { timeout: 8000 }
  ).toBeGreaterThan(0);
  const after = JSON.parse(await wrap.getAttribute('data-sessions'));
  expect(after).toHaveLength(4);
  const last = after[after.length - 1];
  expect(last.lessonId).toBe('les_20261215_001');
  expect(last.correctionCount).toBe(1);
  expect(last.correctionsPer100).toBeCloseTo(6.7, 1);

  // 5. 刷新后纠错仍在（离线存本机 localStorage，诚实标注）
  await page.reload();
  await expect(page.locator('.sent[data-sid="s_9"] .sent-text')).toHaveText(newText);
  await expect(page.locator('.sent[data-sid="s_9"] .badge-ok')).toBeVisible();
});
