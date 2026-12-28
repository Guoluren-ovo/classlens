/* 课镜 ClassLens · 本轮 P1–P6 前端全量功能离线 E2E
 * 覆盖：同源学习包、闪卡生成与间隔自评、机械证据审计弹窗、学伴持久化沉淀笔记；
 * 智能/A/B 平行卷组卷、答案显隐、在线作答、判分分级徽标、人工改判；
 * 错题掌握度/星级分离、课堂出处面板、错题复盘笔记跳笔记本；举一反三双轨练习；
 * 受控题库导入与逐题确认；笔记本独立页创建/Markdown预览/我的资料沉淀/深链与持久化。
 */
'use strict';
const { test, expect } = require('./helpers');

function watchErrors(page) {
  const errors = [];
  page.on('pageerror', (err) => errors.push(String(err && err.message || err)));
  return () => expect(errors, '页面存在未捕获 JS 异常: ' + errors.join(' | ')).toEqual([]);
}

test('课时页增强：同源学习包、闪卡生成与自评、审计弹窗、学伴问答沉淀笔记（离线）', async ({ page }) => {
  const assertNoErr = watchErrors(page);
  await page.goto('/lesson.html?lessonId=les_20261215_001');

  await expect(page.locator('#cl-pack-card')).toBeVisible();
  await expect(page.locator('#cl-flashcard-card')).toBeVisible();
  await expect(page.locator('#audit-open-btn')).toBeVisible();
  await expect(page.locator('#lesson-notes-link')).toHaveAttribute('href', /notes\.html/);

  // 生成闪卡 → 开始复习 → 翻面 → 三档自评
  const fcCard = page.locator('#cl-flashcard-card');
  await fcCard.getByRole('button', { name: /AI 生成闪卡/ }).click();
  await expect(fcCard.locator('.cl-fc-row').first()).toBeVisible({ timeout: 15000 });
  await fcCard.getByRole('button', { name: /开始复习/ }).click();
  await expect(page.locator('#cl-fc-flipbox')).toBeVisible();
  await page.locator('#cl-fc-flipbox').click();
  await fcCard.getByRole('button', { name: /掌握 晋级下一阶段/ }).click();
  await expect(page.locator('#cl-fc-body')).toContainText(/进度 2 \/|本轮闪卡已完成/);

  // 审计弹窗：KPI + 4 类产物卡 + Escape 关闭
  await page.click('#audit-open-btn');
  const auditOv = page.locator('#cl-audit-overlay');
  await expect(auditOv).toBeVisible();
  await expect(auditOv.locator('.cl-audit-kpi').first()).toBeVisible();
  await expect(auditOv.locator('.cl-audit-art')).toHaveCount(4);
  await page.keyboard.press('Escape');
  await expect(auditOv).toBeHidden();

  // 学伴持久化 UI 与沉淀笔记
  await expect(page.locator('#ai-chat-save-note-btn')).toBeVisible();
  await page.fill('#ai-chat-input', '洛必达法则使用前要确认什么？');
  await page.click('#ai-chat-send');
  await expect(page.locator('#ai-chat-log .ai-msg.user .ai-bubble').last()).toHaveText('洛必达法则使用前要确认什么？');
  await page.click('#ai-chat-save-note-btn');
  await expect(page.locator('#ai-chat-note-card')).toBeVisible();
  const link = page.locator('#ai-chat-note-card a[href*="notes.html?noteId="]').first();
  await expect(link).toBeVisible();

  assertNoErr();
});

test('测评智能组卷：A/B 平行卷预览、答案显隐、在线作答、分级判分徽标与人工改判（离线）', async ({ page }) => {
  const assertNoErr = watchErrors(page);
  await page.goto('/assessment.html#paper');
  await expect(page.locator('#asm-panel-paper')).toBeVisible();
  await expect(page.locator('#cl-paper-root .cl-paper-grid')).toBeVisible();

  await page.fill('#cl-pf-count', '6');
  await page.fill('#cl-pf-score', '60');
  await page.check('#cl-pf-parallel');
  await page.click('#cl-pf-generate');

  await expect(page.locator('.cl-paper-switch')).toBeVisible();
  await expect(page.locator('.cl-paper-switch button')).toHaveCount(2);
  await expect(page.locator('#cl-paper-preview-body .cl-paper-item')).toHaveCount(6);

  await page.locator('.cl-paper-switch button').nth(1).click();
  await expect(page.locator('.cl-paper-switch button').nth(1)).toHaveClass(/active/);

  await page.getByRole('button', { name: '显示参考答案' }).click();
  await expect(page.locator('#cl-paper-preview-body .pi-ans')).toHaveCount(6);

  await page.getByRole('button', { name: /在线作答/ }).click();
  await expect(page.locator('#asm-quiz-panel')).toBeVisible();
  await expect(page.locator('#asm-quiz-panel .asm-question')).toHaveCount(6);

  const qs = page.locator('#asm-quiz-panel .asm-question');
  for (let i = 0; i < 6; i++) {
    await qs.nth(i).locator('.asm-option').first().click();
  }
  await page.click('#asm-submit-quiz');
  await expect(page.locator('#asm-result-panel')).toBeVisible();
  await expect(page.locator('#asm-result-panel .asm-result-score')).toContainText('/');
  await expect(page.locator('#asm-result-panel .asm-review-item')).toHaveCount(6);
  await expect(page.locator('#asm-result-panel .cl-grade-badge').first()).toBeVisible();

  // 改判第一题
  const firstItem = page.locator('#asm-result-panel .asm-review-item').first();
  await firstItem.locator('[data-regrade-qid]').click();
  const box = firstItem.locator('.cl-regrade-box');
  await expect(box).toBeVisible();
  await box.locator('input[type="radio"][value="true"]').check();
  await box.locator('[data-rg-reason]').fill('人工复核：要点等价');
  await box.locator('[data-rg-submit]').click();
  await expect(firstItem).toHaveClass(/ok/);
  await expect(firstItem.locator('.cl-grade-badge')).toContainText('人工改判');

  assertNoErr();
});

test('错题本增强：星级与掌握度分离、课堂出处面板、错题复盘笔记直达笔记本并生成文件（离线）', async ({ page }) => {
  const assertNoErr = watchErrors(page);
  await page.goto('/assessment.html#wrong');
  await page.evaluate(async () => {
    await window.CLApi.createWrongQuestion({
      stem: '白盒测试中语句覆盖要求每条可执行语句至少执行一次，判断：若满足语句覆盖则一定满足判定覆盖。',
      options: ['正确', '错误'], answerIndex: 1, answerText: 'B', myAnswerIndex: 0, myAnswer: 'A',
      stars: 4, category: '软件测试', subcategory: '白盒测试', analysis: '语句覆盖不要求每个分支取真/假各一次，判定覆盖要求更高。'
    });
  });
  await page.click('#asm-tab-wrong');
  const card = page.locator('.asm-wrong-card').first();
  await expect(card).toBeVisible();
  await expect(card.locator('.cl-mastery-box')).toContainText(/掌握概率/);
  await expect(card.locator('.asm-star-value')).toContainText('4 星');
  await expect(card.locator('.asm-status-pill')).toContainText(/待复习|已掌握/);

  await card.locator('[data-wrong-action="source"]').click();
  await expect(card.locator('.asm-wrong-plus-slot')).toContainText(/课堂出处|未关联具体课堂视频/);

  await card.locator('[data-wrong-action="to-note"]').click();
  const noteLink = card.locator('.asm-wrong-plus-slot a[href*="notes.html?noteId="]').first();
  await expect(noteLink).toBeVisible();
  await noteLink.click();

  await expect(page).toHaveURL(/notes\.html\?noteId=/);
  await expect(page.locator('#note-content-input')).toHaveValue(/答案|解析/, { timeout: 10000 });
  await expect(page.locator('#notes-kind-badge-slot')).toContainText('错题复盘');

  // 在笔记本里直接存入我的资料
  await page.click('#note-save-mine-btn');
  await expect(page.locator('#notes-feedback-slot')).toContainText('我的资料');
  await expect(page.locator('#notes-kind-badge-slot')).toContainText(/已存|我的资料/);

  assertNoErr();
});

test('举一反三双轨练习与受控题库导入逐题确认（离线）', async ({ page }) => {
  const assertNoErr = watchErrors(page);
  await page.goto('/assessment.html#wrong');
  await page.evaluate(async () => {
    await window.CLApi.createWrongQuestion({
      stem: '以下哪项属于黑盒测试的等价类划分关注点？',
      options: ['内部语句执行次数', '输入域有效与无效等价类划分', '代码圈复杂度', '分支判定真假组合'],
      answerIndex: 1, answerText: 'B', stars: 3, category: '软件测试', subcategory: '黑盒测试'
    });
  });

  // 举一反三（题库轨）
  await page.click('#asm-variants-open-btn');
  const vOv = page.locator('#cl-variant-overlay');
  await expect(vOv).toBeVisible();
  await vOv.locator('#cl-var-mode').selectOption('bank');
  await vOv.locator('#cl-var-count').selectOption('3');
  await vOv.locator('#cl-var-gen-btn').click();
  await expect(vOv.locator('input[data-var-bank-id]').first()).toBeVisible({ timeout: 10000 });
  await vOv.locator('#cl-var-start-btn').click();
  await expect(vOv).toBeHidden();
  await expect(page.locator('#asm-quiz-panel')).toBeVisible();
  expect(await page.locator('#asm-quiz-panel .asm-question').count()).toBeGreaterThanOrEqual(1);

  // 受控题库导入 → 默认待确认 → 逐题确认入库（练习启动后页面已切回测评中心 Tab，先切回错题本）
  await page.click('#asm-tab-wrong');
  await page.click('#asm-import-bank-btn');
  const iOv = page.locator('#cl-bank-import-overlay');
  await expect(iOv).toBeVisible();
  await iOv.getByRole('button', { name: '填入示例题目' }).click();
  await iOv.locator('#cl-bi-submit').click();
  await expect(iOv.locator('#cl-bi-result .cl-variant-item')).toHaveCount(2, { timeout: 10000 });
  await expect(iOv.locator('#cl-bi-result')).toContainText('待确认答案');
  await iOv.locator('#cl-bi-result').getByRole('button', { name: /确认此题标准答案并入库/ }).first().click();
  await expect(iOv.locator('#cl-bi-result .cl-pill.ok').first()).toContainText('已确认');

  assertNoErr();
});

test('我的笔记本独立页：Markdown 预览、保存、我的资料同步、URL 深链持久化与头像快捷入口（离线）', async ({ page }) => {
  const assertNoErr = watchErrors(page);
  await page.goto('/notes.html');
  await expect(page.locator('.topnav-link')).toHaveCount(6);
  await expect(page.locator('#notes-hero-new')).toBeVisible();

  await page.click('#notes-hero-new');
  await page.fill('#note-title-input', '等价类划分复习卡');
  await page.fill('#note-content-input', '## 核心要点\n\n- **有效等价类**：符合规格说明的输入\n- 无效等价类：非法输入\n\n> 边界值常与等价类配合');
  await page.click('#notes-mode-preview');
  await expect(page.locator('#note-preview-box')).toBeVisible();
  await expect(page.locator('#note-preview-box h2')).toHaveText('核心要点');
  await expect(page.locator('#note-preview-box li')).toHaveCount(2);
  await expect(page.locator('#note-preview-box blockquote')).toContainText('边界值');

  await page.click('#note-save-btn');
  await expect(page.locator('#notes-feedback-slot')).toContainText('已保存');
  await expect(page.locator('#notes-list')).toContainText('等价类划分复习卡');

  await page.click('#note-save-mine-btn');
  await expect(page.locator('#notes-feedback-slot')).toContainText('我的资料');
  await expect(page.locator('#notes-kind-badge-slot')).toContainText('已同步到我的资料');

  const url = page.url();
  expect(url).toMatch(/noteId=/);
  await page.reload();
  await expect(page.locator('#note-title-input')).toHaveValue('等价类划分复习卡');
  await expect(page.locator('#note-content-input')).toHaveValue(/有效等价类/);

  // 头像下拉卡快捷入口
  await page.click('#avatar-btn');
  await expect(page.locator('#avatar-entry-notes')).toBeVisible();
  await expect(page.locator('#avatar-entry-paper')).toBeVisible();
  await expect(page.locator('#avatar-entry-review')).toBeVisible();

  assertNoErr();
});
