/* 课镜 ClassLens · 学习闭环全链 e2e（离线 / 默认模式）
 * 依据 docs/reports/2026-12-21-learning-loop-design.md §5：
 * hero/nav → profile PUT → chips 过滤 → 疑点 explain(mock 徽章+keywords) → resources(≥1+source)
 * → quiz 2 题 → answers score∈[0,2] → plan items≥1 → 未全 done test 409 / 全 done 201
 * → checkin checkedInToday=true → 刷新恢复。
 * 离线时 409/201 语义由 api.js 离线状态机模拟（plan done 存 localStorage）。
 */
'use strict';
const { test, expect } = require('./helpers');

const LESSON = 'les_20261215_001';

test('学习闭环全链（离线默认模式）', async ({ page }) => {
  /* ---------- 1. 首页 hero / nav / 离线横幅 ---------- */
  await page.goto('/index.html');
  await expect(page.locator('#offline-banner')).toBeVisible();
  await expect(page.locator('#hero h1')).toContainText('可验证的学习闭环');
  const nav = page.locator('.topnav-link');
  await expect(nav).toHaveCount(6);
  await expect(nav.nth(0)).toHaveText('首页');
  await expect(nav.nth(1)).toHaveText('学习中心');
  await expect(nav.nth(2)).toHaveText('课堂实录');
  await expect(nav.nth(3)).toHaveText('测评');
  await expect(nav.nth(4)).toHaveText('资源库');
  await expect(nav.nth(5)).toHaveText('班级');
  await expect(page.locator('#avatar-btn')).toBeVisible();

  /* ---------- 2. profile PUT（头像卡内编辑）→ chips 过滤 ---------- */
  await page.click('#avatar-btn');
  await expect(page.locator('#avatar-card')).toBeVisible();
  await page.click('#profile-edit-btn');
  await expect(page.locator('#profile-modal')).toBeVisible();
  await page.fill('#profile-major', '软件工程');
  await page.fill('#profile-grade', '大三');
  await page.click('#profile-save-btn');
  await expect(page.locator('#profile-modal')).toHaveCount(0);
  // 头像卡反映新画像
  await page.click('#avatar-btn');
  await expect(page.locator('#avatar-card')).toContainText('软件工程');
  await page.click('#avatar-btn'); // 收起
  // chips 过滤：选 软件工程 → 课程只剩软件测试技术
  await page.locator('#major-chips .chip', { hasText: '软件工程' }).click();
  await expect(page.locator('#course-list .course-row')).toHaveCount(1);
  await expect(page.locator('#course-list')).toContainText('软件测试技术');
  await expect(page.locator('#course-list')).not.toContainText('高等数学');
  // 最近学习卡片（演示徽章 + 进度条）
  await expect(page.locator('#lesson-list .recent-card').first()).toBeVisible();
  await expect(page.locator('#lesson-list .recent-badge').first()).toHaveText(/演示|本机/);
  await expect(page.locator('#lesson-list .recent-progress').first()).toBeVisible();
  expect(await page.locator('#lesson-list .recent-progress-fill').count()).toBeGreaterThanOrEqual(1);
  // 资源库已迁出为独立页面：顶栏「资源库」进入后渲染全池
  await page.locator('.topnav-link[data-nav="resources"]').click();
  await expect(page).toHaveURL(/resources\.html/);
  await expect(page.locator('.topnav-link[data-nav="resources"]')).toHaveClass(/active/);
  await expect(page.locator('#resource-list .resource-card').first()).toBeVisible();
  await expect(page.locator('#resource-list .resource-source').first()).not.toHaveText('');

  /* ---------- 3. 课时页：疑点 → explain ---------- */
  await page.goto('/lesson.html?lessonId=' + LESSON);
  await expect(page.locator('#offline-banner')).toBeVisible();
  const doubt = page.locator('.doubt-item[data-mark-id="mk_01"]');
  await expect(doubt).toBeVisible();
  await doubt.locator('[data-loop="explain"]').click();
  const panel = page.locator('#explain-panel-slot .explain-panel');
  await expect(panel).toBeVisible();
  await expect(panel.locator('.provider-badge')).toHaveText('演示口径');
  await expect(panel.locator('.provider-badge')).toHaveClass(/mock/);
  const kwCount = await panel.locator('.keyword-chip').count();
  expect(kwCount).toBeGreaterThan(0);

  /* ---------- 4. 找资源 ≥1 且 source 非空 ---------- */
  await doubt.locator('[data-loop="resources"]').click();
  const resCards = page.locator('#loop-resources .resource-card');
  await expect(resCards.first()).toBeVisible();
  expect(await resCards.count()).toBeGreaterThanOrEqual(1);
  const srcTexts = await page.locator('#loop-resources .resource-source').allTextContents();
  expect(srcTexts.length).toBeGreaterThanOrEqual(1);
  srcTexts.forEach((t) => expect(t.replace('来源：', '').trim()).not.toBe(''));
  // 外链新窗口
  await expect(page.locator('#loop-resources .resource-title a').first()).toHaveAttribute('target', '_blank');

  /* ---------- 5. 出题 2 题 → 提交 → score∈[0,2] + 逐题解析 ---------- */
  await doubt.locator('[data-loop="quiz"]').click();
  await expect(page.locator('#quiz-modal')).toBeVisible();
  const questions = page.locator('#quiz-modal .quiz-question');
  await expect(questions).toHaveCount(2);
  for (let i = 0; i < 2; i++) {
    await questions.nth(i).locator('.quiz-option input').first().check();
  }
  await page.click('#quiz-submit-btn');
  await expect(page.locator('#quiz-score')).toBeVisible();
  const scoreText = await page.locator('#quiz-score').textContent();
  const m = scoreText.match(/得分\s*(\d+)\s*\/\s*(\d+)/);
  expect(m).not.toBeNull();
  const score = Number(m[1]);
  expect(score).toBeGreaterThanOrEqual(0);
  expect(score).toBeLessThanOrEqual(2);
  await expect(page.locator('#quiz-modal .quiz-analysis')).toHaveCount(2);
  await page.click('#quiz-close-btn');
  await expect(page.locator('#quiz-modal')).toHaveCount(0);

  /* ---------- 6. 计划卡：items≥1；未全 done → 409 ---------- */
  await expect(page.locator('#plan-card')).toBeVisible();
  if (await page.locator('#plan-create-btn').count()) {
    await page.click('#plan-create-btn');
  }
  const planItems = page.locator('#plan-card .plan-item');
  await expect(planItems.first()).toBeVisible();
  expect(await planItems.count()).toBeGreaterThanOrEqual(1);
  // 未全 done：UI 按钮禁用 + API 409
  await expect(page.locator('#plan-test-btn')).toBeDisabled();
  const before = await page.evaluate(async (lid) => {
    const plan = await CLApi.getPlan(lid);
    try { await CLApi.planTest(plan.planId); return { status: 201 }; }
    catch (e) { return { status: e.status, code: e.code, remaining: e.body && e.body.remaining }; }
  }, LESSON);
  expect(before.status).toBe(409);
  expect(before.code).toBe('PLAN_NOT_COMPLETE');
  expect(before.remaining).toBeGreaterThanOrEqual(1);

  /* ---------- 7. 逐项 done → 全 done 201（离线=返回结业试卷） ---------- */
  const n = await planItems.count();
  for (let i = 0; i < n; i++) {
    const cb = page.locator('#plan-card .plan-item input[type="checkbox"]').nth(i);
    if (!(await cb.isChecked())) await cb.check();
  }
  await expect(page.locator('#plan-card .plan-item.done')).toHaveCount(n);
  await expect(page.locator('#plan-test-btn')).toBeEnabled();
  const after = await page.evaluate(async (lid) => {
    const plan = await CLApi.getPlan(lid);
    const quiz = await CLApi.planTest(plan.planId);
    return { quizId: quiz.quizId, kind: quiz.kind, questions: quiz.questions.length };
  }, LESSON);
  expect(after.quizId).toBeTruthy();
  expect(after.kind).toBe('plan-test');
  // UI 结业测试打开模态
  await page.click('#plan-test-btn');
  await expect(page.locator('#quiz-modal h3')).toHaveText('结业测试');
  await page.click('#quiz-close-btn');

  /* ---------- 8. 回首页签到 checkedInToday=true ---------- */
  await page.goto('/index.html');
  await page.click('#checkin-btn');
  await expect(page.locator('#checkin-status')).toContainText('今日已签到');
  await expect(page.locator('.checkin-day.today')).toHaveClass(/checked/);
  const prof = await page.evaluate(() => CLApi.getProfile());
  expect(prof.checkedInToday).toBe(true);

  /* ---------- 9. 刷新恢复（签到 + 计划 done 持久化） ---------- */
  await page.reload();
  await expect(page.locator('#checkin-status')).toContainText('今日已签到');
  await expect(page.locator('.checkin-day.today')).toHaveClass(/checked/);
  await page.goto('/lesson.html?lessonId=' + LESSON);
  await expect(page.locator('#plan-card .plan-item.done')).toHaveCount(n);
  await expect(page.locator('#plan-test-btn')).toBeEnabled();
});

test('weak 复合键与答对移除＋未全答拦截（离线默认模式）', async ({ page }) => {
  /* 回归 frontend-loop2 复核发现的盲区：离线 weak 曾以裸 questionId 为键，
   * 跨测验串号且答对不移除；现与后端同口径 quizId:questionId、最近作答为准。 */
  await page.goto('/lesson.html?lessonId=' + LESSON);
  const data = await page.evaluate(async (lid) => {
    const quiz = await CLApi.createQuiz(lid, { sentenceIds: ['s_01'], count: 2 });
    const wrong = quiz.questions.map((q) => ({ questionId: q.id, choice: (q.answerIndex + 1) % q.options.length }));
    const r1 = await CLApi.submitAnswers(quiz.quizId, wrong);
    const plan1 = await CLApi.createPlan(lid);
    const weak1 = plan1.items.filter((i) => i.kind === 'weak').map((i) => i.refId);
    const right = quiz.questions.map((q) => ({ questionId: q.id, choice: q.answerIndex }));
    const r2 = await CLApi.submitAnswers(quiz.quizId, right);
    const plan2 = await CLApi.createPlan(lid);
    const weak2 = plan2.items.filter((i) => i.kind === 'weak').map((i) => i.refId);
    return { quizId: quiz.quizId, score1: r1.score, score2: r2.score, weak1, weak2 };
  }, LESSON);
  expect(data.score1).toBe(0);
  expect(data.score2).toBe(2);
  expect(data.weak1.length).toBe(2);
  data.weak1.forEach((r) => expect(r.startsWith(data.quizId + ':')).toBe(true));
  expect(data.weak2.filter((r) => r.startsWith(data.quizId + ':')).length).toBe(0);

  /* UI 门：未全答点提交 → toast 拦截、不判分、模态保留 */
  await page.locator('.doubt-item[data-mark-id="mk_01"] [data-loop="quiz"]').click();
  await expect(page.locator('#quiz-modal')).toBeVisible();
  await page.click('#quiz-submit-btn');
  await expect(page.locator('#toast-root .toast')).toContainText('未作答');
  await expect(page.locator('#quiz-result-slot')).toBeEmpty();
  await expect(page.locator('#quiz-submit-btn')).toBeEnabled();
  await page.click('#quiz-close-btn');
});
