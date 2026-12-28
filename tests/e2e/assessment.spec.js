/* 课镜 ClassLens · 测评中心独立页 e2e（离线默认模式）
 * 覆盖：导航迁入 → 三 Tab / 概览 / 知识地图 → 智能组卷 → 全错提交 → 自动收录错题本
 *      → 0~5 星重要度 / 筛选 / 查看解析 / 联动资源库 / 标记掌握 / 删除
 *      → 手动录入错题 → AI 搜题（已校验标准答案 / 开放题参考答案 / 待校验 / 题库外拒答 / 加入错题本）
 *      → 离线 OCR 诚实不可用。
 */
'use strict';
const { test, expect } = require('./helpers');

async function lastQuizQuestions(page) {
  return page.evaluate(() => {
    const store = JSON.parse(localStorage.getItem('classlens.off.quizStore') || '{}');
    const list = Object.values(store).sort((a, b) => String(b.createdAt).localeCompare(String(a.createdAt)));
    const q = list[0];
    return (q.questions || []).map((x) => ({ id: x.id, answerIndex: x.answerIndex, n: (x.options || []).length }));
  });
}

test('测评中心：导航入口、三 Tab、智能组卷、自动收录错题与 0~5 星管理（离线）', async ({ page }) => {
  /* ---------- 1. 顶栏导航迁入独立页（首页旧评测卡片已迁出） ---------- */
  await page.goto('/index.html');
  await expect(page.locator('#assessment')).toHaveCount(0);
  await expect(page.locator('#quiz-accuracy')).toHaveCount(0);
  const nav = page.locator('.topnav-link[data-nav="assessment"]');
  await expect(nav).toHaveText('测评');
  await nav.click();
  await expect(page).toHaveURL(/assessment\.html/);
  await expect(page.locator('.topnav-link[data-nav="assessment"]')).toHaveClass(/active/);

  /* ---------- 2. 概览与三 Tab ---------- */
  await expect(page.locator('#offline-banner')).toBeVisible();
  await expect(page.locator('#asm-page-title')).toHaveText('测评中心');
  await expect(page.locator('#asm-stat-bank')).toHaveText('272');
  await expect(page.locator('#asm-stat-verified')).toHaveText('188');
  await expect(page.locator('#asm-tab-center-count')).toHaveText('160');
  await expect(page.locator('#asm-tab-wrong-count')).toHaveText('0');
  await expect(page.locator('#asm-facet-map .asm-map-cat')).toHaveCount(2);
  await expect(page.locator('#asm-facet-map .asm-map-sub').first()).toBeVisible();
  await expect(page.locator('#asm-practice-hint')).toContainText('160');

  /* Tab 切换 */
  await page.click('#asm-tab-wrong');
  await expect(page.locator('#asm-panel-wrong')).toBeVisible();
  await expect(page.locator('#asm-panel-center')).toBeHidden();
  await expect(page.locator('#asm-wrong-empty')).toContainText('错题本还是空的');
  await page.click('#asm-tab-search');
  await expect(page.locator('#asm-panel-search')).toBeVisible();
  await expect(page.locator('#asm-search-input')).toBeVisible();
  await page.click('#asm-tab-center');
  await expect(page.locator('#asm-panel-center')).toBeVisible();

  /* ---------- 3. 智能组卷：3 题，故意全部答错 ---------- */
  await page.selectOption('#asm-filter-count', '3');
  await page.click('#asm-start-btn');
  await expect(page.locator('#asm-quiz-panel')).toBeVisible();
  const questions = page.locator('#asm-question-list .asm-question');
  await expect(questions).toHaveCount(3);
  const meta = await lastQuizQuestions(page);
  expect(meta.length).toBe(3);
  for (let i = 0; i < 3; i++) {
    const wrongChoice = (meta[i].answerIndex + 1) % meta[i].n;
    await questions.nth(i).locator(`.asm-option[data-choice="${wrongChoice}"]`).click();
    await expect(questions.nth(i).locator('.asm-option.active')).toHaveCount(1);
  }
  await expect(page.locator('#asm-quiz-progress')).toHaveText('已作答 3 / 3');
  await page.click('#asm-submit-quiz');

  /* ---------- 4. 判分结果：0/3 + 逐题原解析 + 去错题本 ---------- */
  await expect(page.locator('#asm-result-panel')).toBeVisible();
  await expect(page.locator('#asm-result-panel .asm-result-score')).toContainText('0');
  await expect(page.locator('#asm-result-panel .asm-review-item.bad')).toHaveCount(3);
  await expect(page.locator('#asm-result-panel .asm-analysis-block').first()).toBeVisible();
  await expect(page.locator('#asm-result-panel .asm-q-source').first()).toContainText('来源：');
  await expect(page.locator('#asm-result-panel .asm-review-wrong')).toHaveCount(3);
  await expect(page.locator('#asm-history-list .asm-history-item')).toHaveCount(1);
  await page.click('#asm-result-wrong-btn');

  /* ---------- 5. 错题本：自动收录 3 条 ---------- */
  await expect(page.locator('#asm-panel-wrong')).toBeVisible();
  await expect(page.locator('#asm-wrong-list .asm-wrong-card')).toHaveCount(3);
  await expect(page.locator('#asm-wrong-stat-total')).toHaveText('3');
  await expect(page.locator('#asm-wrong-stat-review')).toHaveText('3');
  const firstCard = page.locator('#asm-wrong-list .asm-wrong-card').first();
  await expect(firstCard.locator('.asm-wrong-my-chip')).toContainText('我的答案：');
  await expect(firstCard.locator('.asm-status-pill')).toContainText('待复习');

  /* 0~5 星重要度：把第一题设为 5 星 */
  await firstCard.locator('[data-wrong-action="star"][data-stars="5"]').click();
  await expect(page.locator('#asm-wrong-list .asm-wrong-card').first().locator('.asm-star-value')).toContainText('5 星');
  await expect(page.locator('#asm-wrong-list .asm-wrong-card').first().locator('.asm-star-btn.on')).toHaveCount(5);

  /* 星级筛选 5 星 → 只剩 1 条 → 清除筛选 */
  await page.locator('#asm-wrong-star-chips [data-wrong-stars="5"]').click();
  await expect(page.locator('#asm-wrong-list .asm-wrong-card')).toHaveCount(1);
  await expect(page.locator('#asm-wrong-reset')).toBeVisible();
  await page.click('#asm-wrong-reset');
  await expect(page.locator('#asm-wrong-list .asm-wrong-card')).toHaveCount(3);
  await expect(page.locator('#asm-wrong-reset')).toBeHidden();

  /* 查看解析 */
  const card1 = page.locator('#asm-wrong-list .asm-wrong-card').first();
  await card1.locator('[data-wrong-action="toggle-detail"]').click();
  await expect(card1.locator('.asm-wrong-detail')).toBeVisible();
  await expect(card1.locator('.asm-wrong-detail')).toContainText('标准答案');
  await expect(card1.locator('.asm-wrong-detail')).toContainText('解析 / 笔记');
  await card1.locator('[data-wrong-action="toggle-detail"]').click();
  await expect(card1.locator('.asm-wrong-detail')).toBeHidden();

  /* 联动资源库：打开弹窗 → 命中关键词 / 空态二选一均诚实展示 → 跳转链接 */
  await card1.locator('[data-wrong-action="resources"]').click();
  await expect(page.locator('#asm-res-backdrop')).toBeVisible();
  await expect(page.locator('#asm-res-title')).toContainText('相关资源');
  await expect(page.locator('#asm-res-sub')).toContainText('命中关键词：');
  const resItems = page.locator('#asm-res-list .asm-res-item');
  const resEmpty = page.locator('#asm-res-list .asm-res-empty');
  await expect.poll(async () => (await resItems.count()) + (await resEmpty.count())).toBeGreaterThan(0);
  await expect(page.locator('#asm-res-link')).toHaveAttribute('href', /resources\.html\?q=.*&domain=cs/);
  await page.click('#asm-res-close-btn');
  await expect(page.locator('#asm-res-backdrop')).toBeHidden();

  /* 标记已掌握 → 统计变化 */
  await page.locator('#asm-wrong-list .asm-wrong-card').first().locator('[data-wrong-action="toggle-status"]').click();
  await expect(page.locator('#asm-wrong-stat-mastered')).toHaveText('1');
  await expect(page.locator('#asm-wrong-stat-review')).toHaveText('2');
  await page.locator('#asm-wrong-status-chips [data-wrong-status="review"]').click();
  await expect(page.locator('#asm-wrong-list .asm-wrong-card')).toHaveCount(2);
  await page.click('#asm-wrong-reset');

  /* 删除一条错题 */
  page.once('dialog', (d) => d.accept());
  await page.locator('#asm-wrong-list .asm-wrong-card').first().locator('[data-wrong-action="delete"]').click();
  await expect(page.locator('#asm-wrong-list .asm-wrong-card')).toHaveCount(2);

  /* ---------- 6. 手动录入错题（单选） ---------- */
  await page.click('#asm-add-wrong-btn');
  await expect(page.locator('#asm-add-wrong-backdrop')).toBeVisible();
  await page.fill('#aw-stem', '手工录入：下列哪个属于黑盒测试方法？');
  await page.fill('#aw-opt-0', '等价类划分');
  await page.fill('#aw-opt-1', '语句覆盖');
  await page.selectOption('#aw-answer-index', '0');
  await page.fill('#aw-my-answer', 'B');
  await page.selectOption('#aw-stars', '4');
  await page.fill('#aw-analysis', '等价类划分只关注输入输出，不关心内部代码结构。');
  await page.click('#aw-submit');
  await expect(page.locator('#asm-add-wrong-backdrop')).toBeHidden();
  const manualCard = page.locator('#asm-wrong-list .asm-wrong-card', { hasText: '手工录入：下列哪个属于黑盒测试方法？' });
  await expect(manualCard).toBeVisible();
  await expect(manualCard).toContainText('手动录入');
  await expect(manualCard.locator('.asm-star-value')).toContainText('4 星');
  await expect(page.locator('#asm-wrong-stat-total')).toHaveText('3');

  /* 校验：空题干拦截 */
  await page.click('#asm-add-wrong-btn');
  await page.click('#aw-submit');
  await expect(page.locator('#aw-error')).toBeVisible();
  await expect(page.locator('#aw-error')).toContainText('请填写题干');
  await page.click('#aw-cancel');
  await expect(page.locator('#asm-add-wrong-backdrop')).toBeHidden();
});

test('AI 搜题：已校验标准答案 / 开放题参考答案 / 待校验 / 题库外拒答 / 加入错题本（离线）', async ({ page }) => {
  await page.goto('/assessment.html#search');
  await expect(page.locator('#asm-panel-search')).toBeVisible();

  /* 已校验单选题：标准答案高亮 + AI 讲解 + 相关资源 */
  await page.locator('.asm-example-chip[data-query="螺旋模型的核心特点是（ ）。"]').click();
  const verified = page.locator('#asm-search-result .asm-search-result-card.status-verified');
  await expect(verified).toBeVisible();
  await expect(verified.locator('.asm-sr-badge')).toContainText('题库标准答案');
  await expect(verified.locator('.asm-answer-box.verified')).toContainText('题库标准答案');
  await expect(verified.locator('.asm-sr-options li.correct')).toHaveCount(1);
  await expect(verified.locator('.asm-ai-block')).toBeVisible();
  await expect(verified.locator('.asm-ai-block .asm-ai-provider')).toContainText('离线规则讲解');
  await expect(verified.locator('.asm-sr-source')).toContainText('题库编号');
  await expect(verified.locator('.asm-sr-related')).toBeVisible();

  /* 加入错题本（0 星） */
  await verified.locator('#asm-search-add-wrong').click();
  await expect(verified.locator('#asm-search-add-wrong')).toContainText('已加入错题本');
  await page.click('#asm-tab-wrong');
  await expect(page.locator('#asm-wrong-list .asm-wrong-card')).toHaveCount(1);
  await expect(page.locator('#asm-wrong-list .asm-wrong-card').first()).toContainText('螺旋模型');
  await page.click('#asm-tab-search');

  /* 开放题：参考答案（非客观标准答案） */
  await page.locator('.asm-example-chip', { hasText: '简答 · 参考答案' }).click();
  const reference = page.locator('#asm-search-result .asm-search-result-card.status-reference');
  await expect(reference).toBeVisible();
  await expect(reference.locator('.asm-sr-badge')).toContainText('题库参考答案');
  await expect(reference.locator('.asm-answer-box.reference')).toContainText('题库参考答案');
  await expect(reference.locator('.asm-answer-box.reference .asm-answer-value')).not.toHaveText('—');

  /* 待校验题：明确标注待校验，不冒充标准答案 */
  await page.locator('.asm-example-chip[data-query="软件测试的目的是什么（）。"]').click();
  const unverified = page.locator('#asm-search-result .asm-search-result-card.status-unverified');
  await expect(unverified).toBeVisible();
  await expect(unverified.locator('.asm-sr-badge')).toContainText('待校验');
  await expect(unverified.locator('.asm-answer-box.unverified')).toContainText('不猜测、不伪造标准答案');
  await expect(unverified.locator('.asm-ai-block.warn')).toBeVisible();

  /* 题库外：明确无法确认，不编造 */
  await page.fill('#asm-search-input', '今天晚饭应该吃什么？');
  await page.click('#asm-search-btn');
  const notFound = page.locator('#asm-search-result .asm-search-result-card.status-not_found');
  await expect(notFound).toBeVisible();
  await expect(notFound.locator('.asm-sr-badge')).toContainText('题库未收录');
  await expect(notFound.locator('.asm-notfound')).toContainText('无法确认标准答案');
  await expect(notFound.locator('.asm-answer-box')).toHaveCount(0);

  /* 题库外（含学科词但整体无关）：明确无法确认，不展示低分误导候选 */
  await page.fill('#asm-search-input', '请论述量子纠缠对软件测试的影响。');
  await page.click('#asm-search-btn');
  const relatedNotFound = page.locator('#asm-search-result .asm-search-result-card.status-not_found');
  await expect(relatedNotFound).toBeVisible();
  await expect(relatedNotFound.locator('.asm-notfound')).toContainText('无法确认标准答案');
  await expect(relatedNotFound.locator('.asm-candidate')).toHaveCount(0);
  await expect(relatedNotFound.locator('.asm-answer-box')).toHaveCount(0);

  /* 空输入拦截 + 清空 */
  await page.click('#asm-search-clear');
  await page.click('#asm-search-btn');
  await expect(page.locator('#asm-search-error')).toBeVisible();
  await expect(page.locator('#asm-search-error')).toContainText('请先输入');

  /* 离线 OCR 诚实不可用 */
  await page.setInputFiles('#asm-ocr-file', {
    name: 'question.png', mimeType: 'image/png',
    buffer: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==', 'base64'),
  });
  await expect(page.locator('#asm-ocr-info')).toBeVisible();
  await expect(page.locator('#asm-ocr-info')).toContainText('离线');
  await expect(page.locator('#asm-search-input')).toHaveValue('');
});