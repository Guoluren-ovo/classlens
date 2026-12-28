/* 关键流④（扩展）：导出 Markdown 笔记 —— 纯客户端、离线可用
 * 样例课时 les_20261215_001（courseId=crs_math2026，15 句 / 3 对齐页）：
 * 导出必须反映"当前所见"：先纠错再导出 → 纠错后文本＋✏️；低置信⚠️；回翻↩；
 * 未对齐片段/拓展板书节；❓没听懂清单（未解决/已弄懂）；刷新后本机纠错仍在导出中。
 * 空课边界：拦截 mock 返回空结果 → 仅头部＋提示，不报错。
 */
'use strict';
const { test, expect } = require('./helpers');
const fs = require('fs');

test('导出笔记：页分节/时间戳/纠错后文本/❓清单', async ({ page }) => {
  await page.goto('/lesson.html?lessonId=les_20261215_001');
  await expect(page.locator('#offline-banner')).toBeVisible();
  await expect(page.locator('.sent[data-sid="s_1"]')).toBeVisible();

  // 1. 先对低置信句 s_9 纠错（离线存本机），导出必须用纠错后文本
  const row = page.locator('.sent[data-sid="s_9"]');
  await row.locator('[data-action="correct"]').click();
  const newText = '洛必达法则要求分子分母同时趋于零或无穷，这里需要先验证条件。';
  await row.locator('textarea').fill(newText);
  await row.locator('button', { hasText: '保存纠错' }).click();
  await expect(row.locator('.sent-text')).toHaveText(newText);

  // 2. 点导出 → 捕获 download（文件名＝课程代号，样例课本机无标题元数据）
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.locator('#export-md-btn').click(),
  ]);
  expect(download.suggestedFilename()).toBe('crs_math2026-笔记.md');
  const md = fs.readFileSync(await download.path(), 'utf8');

  // 3. 头部：标题/时长/页数句数/离线诚实标注/导出时间
  expect(md).toContain('# 课时笔记 · les_20261215_001');
  expect(md).toContain('- 课程：crs_math2026');
  expect(md).toContain('- 时长：46:00');
  expect(md).toContain('对齐 3 页 · 句数：15');
  expect(md).toContain('离线演示');
  expect(md).toContain('- 导出时间：');

  // 4. 页分节标题＋[mm:ss] 时间戳（s_1 238000ms=03:58）
  expect(md).toContain('## 第 2 页 · 导数与极限的复习');
  expect(md).toContain('## 第 3 页 · 洛必达法则');
  expect(md).toContain('## 第 4 页 · 例题：求 lim(x→0) sin x / x');
  expect(md).toContain('- [03:58] 上节课我们讲完了导数的定义');

  // 5. 纠错后文本＋✏️（s_9 741000ms=12:21）；原转写文本不得出现
  expect(md).toContain('- [12:21] ' + newText);
  expect(md).toContain('✏️ 已纠错');
  expect(md).not.toContain('一次洛必达之后还是未定式');

  // 6. 低置信⚠️ / 回翻↩（s_14 backtrack 挂第 3 页）/ ❓疑点（mk_01 未解决挂 s_9）
  expect(md).toContain('⚠️ 低置信 0.55');
  expect(md).toContain('↩ 回翻');
  expect(md).toContain('❓ 疑点');
  expect(md).toContain('- [18:20] 等一下，我们回到上一页');

  // 7. 未对齐片段（s_15 gap，1150000ms=19:10）＋拓展/板书节
  expect(md).toContain('## 未对齐片段');
  expect(md).toContain('- [19:10] 这个结论我在黑板上推一下');
  expect(md).toContain('## 拓展 / 板书段');
  expect(md).toContain('板书推导');
  expect(md).toContain('关联句：s_15');

  // 8. ❓没听懂清单：mk_01@745000=12:25 未解决＋备注；mk_02 已弄懂
  expect(md).toContain('## ❓ 没听懂清单');
  expect(md).toContain('[12:25] 第 3 页');
  expect(md).toContain('未解决');
  expect(md).toContain('这里为什么可以再用一次洛必达');
  expect(md).toContain('已弄懂 ✓');

  // 9. 尾部署名
  expect(md).toContain('由 ClassLens 导出');

  // 10. 刷新后本机纠错仍在 → 再导出仍含纠错后文本（离线数据一致性）
  await page.reload();
  await expect(page.locator('.sent[data-sid="s_9"] .sent-text')).toHaveText(newText);
  const [download2] = await Promise.all([
    page.waitForEvent('download'),
    page.locator('#export-md-btn').click(),
  ]);
  const md2 = fs.readFileSync(await download2.path(), 'utf8');
  expect(md2).toContain('- [12:21] ' + newText);
  expect(md2).toContain('✏️ 已纠错');
});

test('空课导出：仅头部＋提示，不报错', async ({ page }) => {
  // 拦截内置样例，返回空结果（契约字段齐全，句/页/疑点/拓展均空）
  await page.route('**/mock/lesson-result.json', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({
      lessonId: 'les_empty', courseId: null, durationMs: 0,
      pages: [], sentences: [], doubts: [], extensions: [],
      trustReport: {
        sentenceCount: 0, highConfidenceSentences: 0, lowConfidenceSentences: 0,
        boundaryCount: 0, lowConfidenceBoundaries: 0, extensionSentenceCount: 0,
        generatedAt: new Date().toISOString()
      },
      audioPolicy: { retention: 'ephemeral', serverDeletedAt: new Date().toISOString() }
    }),
  }));
  await page.goto('/lesson.html?lessonId=les_empty');
  await expect(page.locator('#offline-banner')).toBeVisible();
  await expect(page.locator('#sent-count')).toHaveText('0 句 · 低置信 0 句');

  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.locator('#export-md-btn').click(),
  ]);
  expect(download.suggestedFilename()).toBe('les_empty-笔记.md');
  const md = fs.readFileSync(await download.path(), 'utf8');
  expect(md).toContain('# 课时笔记 · les_empty');
  expect(md).toContain('暂无可导出的笔记内容');
  expect(md).not.toContain('## 第');
  expect(md).not.toContain('## ❓ 没听懂清单');
  expect(md).toContain('由 ClassLens 导出');
});
