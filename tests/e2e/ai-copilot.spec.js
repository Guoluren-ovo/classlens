/* 课镜 ClassLens · AI 无处不在 v1 e2e（离线演示口径，不依赖 8000 后端）
 * 覆盖：首页 AI 学情简报 → 建议按钮跳样例课时 → AI 速览卡（provider 徽章/要点/关键词/下一步）
 * → 关键词触发资源推荐理由 → AI 学伴多轮问答（带原句出处 chip）
 * → 随堂自测（3 题）全答错 → 提示阶梯 3 级（1~2 级不泄答案，3 级给答案＋解析）→ 下一步建议自适应。
 */
'use strict';
const { test, expect } = require('./helpers');

const LESSON = 'les_20261215_001';

test('首页 AI 学情简报 → 课时 AI 速览 / 问答学伴 / 资源推荐理由（离线）', async ({ page }) => {
  /* ---------- 1. 首页 AI 学情简报 ---------- */
  await page.goto('/index.html');
  await expect(page.locator('#offline-banner')).toBeVisible();
  const homeBrief = page.locator('#ai-home-brief');
  await expect(homeBrief).toBeVisible();
  await expect(homeBrief.locator('.provider-badge')).toHaveText('演示口径');
  await expect(homeBrief.locator('.provider-badge')).toHaveClass(/mock/);
  await expect(homeBrief.locator('.ai-home-headline')).not.toHaveText('');
  expect(await homeBrief.locator('.ai-home-points li').count()).toBeGreaterThanOrEqual(2);
  const sugBtn = homeBrief.locator('#ai-home-next-btn');
  await expect(sugBtn).toBeVisible();
  await sugBtn.click();
  await expect(page).toHaveURL(/lesson\.html\?lessonId=les_/);
  await expect(page.locator('#ai-brief-card')).toBeVisible();
  await expect(page.locator('#ai-brief-card .ai-brief-headline')).not.toHaveText('');

  /* ---------- 2. 课时页 AI 速览卡（自动产出） ---------- */
  await page.goto('/lesson.html?lessonId=' + LESSON);
  const brief = page.locator('#ai-brief-card');
  await expect(brief).toBeVisible();
  await expect(brief.locator('.provider-badge')).toHaveText('演示口径');
  await expect(brief.locator('.provider-badge')).toHaveClass(/mock/);
  await expect(brief.locator('.ai-brief-headline')).toContainText('洛必达');
  expect(await brief.locator('.ai-brief-point').count()).toBeGreaterThanOrEqual(1);
  const kwChips = brief.locator('.ai-kw-btn');
  expect(await kwChips.count()).toBeGreaterThanOrEqual(1);
  // 要点带原句 chip，点击跳句不报错
  const cite = brief.locator('.ai-brief-point .ai-cite-chip').first();
  await expect(cite).toBeVisible();
  await cite.click();
  // 下一步（未做自测 → 开始自测）
  await expect(brief.locator('#ai-next-btn')).toHaveAttribute('data-action', 'quiz');
  await expect(brief.locator('#ai-next-btn')).toHaveText('开始自测');

  /* ---------- 3. 关键词 → 资源推荐理由（.resource-reason） ---------- */
  await kwChips.first().click();
  await expect(page.locator('#loop-resources .resource-card').first()).toBeVisible();
  const reason = page.locator('#loop-resources .resource-card .resource-reason').first();
  await expect(reason).toBeVisible();
  await expect(reason).toContainText('推荐理由');
  // 既有资源卡字段仍在（不破坏既有 e2e 钩子）
  await expect(page.locator('#loop-resources .resource-title a').first()).toHaveAttribute('target', '_blank');
  await expect(page.locator('#loop-resources .resource-source').first()).not.toHaveText('');

  /* ---------- 4. AI 学伴问答（带原句出处） ---------- */
  const chat = page.locator('#ai-chat-card');
  await expect(chat).toBeVisible();
  await expect(chat.locator('#ai-chat-badge')).toHaveText('演示口径');
  await expect(chat.locator('.ai-chat-log .ai-msg.assistant').first()).toBeVisible();
  expect(await page.locator('#ai-chat-followups .ai-followup-chip').count()).toBeGreaterThanOrEqual(1);
  await page.fill('#ai-chat-input', '洛必达法则使用前要确认什么？');
  await page.click('#ai-chat-send');
  await expect(page.locator('#ai-chat-log .ai-msg.user .ai-bubble').last()).toHaveText('洛必达法则使用前要确认什么？');
  const ans = page.locator('#ai-chat-log .ai-msg.assistant .ai-answer').last();
  await expect(ans).toBeVisible();
  await expect(ans).not.toHaveText('');
  await expect(ans).toContainText('原句');
  const citeChips = page.locator('#ai-chat-log .ai-citations .ai-cite-chip');
  expect(await citeChips.count()).toBeGreaterThanOrEqual(1);
  // 追问建议（followups）刷新
  expect(await page.locator('#ai-chat-followups .ai-followup-chip').count()).toBeGreaterThanOrEqual(1);
  // 点击引用 chip 跳句（句子行存在）
  const sid = await citeChips.first().getAttribute('data-sid');
  expect(sid).toBeTruthy();
  await citeChips.first().click();
  await expect(page.locator('.sent[data-sid="' + sid + '"]')).toHaveCount(1);
});

test('AI 速览 → 随堂自测 → 提示阶梯 3 级不泄答案 → 下一步自适应（离线）', async ({ page }) => {
  await page.goto('/lesson.html?lessonId=' + LESSON);
  const brief = page.locator('#ai-brief-card');
  await expect(brief).toBeVisible();
  await expect(brief.locator('#ai-next-btn')).toHaveAttribute('data-action', 'quiz');

  // 拿自动随堂自测的正确答案（离线确定性）
  const quizInfo = await page.evaluate(async () => {
    const b = await window.CLApi.getLessonBrief('les_20261215_001');
    return {
      quizId: b.autoQuiz.quizId,
      questions: b.autoQuiz.questions.map((q) => ({
        id: q.id, options: q.options, answerIndex: q.answerIndex, analysis: q.analysis
      }))
    };
  });
  expect(quizInfo.questions.length).toBe(3);

  await brief.locator('#ai-next-btn').click();
  const modal = page.locator('#quiz-modal');
  await expect(modal).toBeVisible();
  await expect(modal.locator('h3')).toHaveText('随堂练习');
  const qBoxes = modal.locator('.quiz-question');
  await expect(qBoxes).toHaveCount(3);

  // 全部故意答错（选 answerIndex+1）
  for (let i = 0; i < 3; i++) {
    const wrong = (quizInfo.questions[i].answerIndex + 1) % 4;
    await qBoxes.nth(i).locator('.quiz-option[data-choice="' + wrong + '"] input').check();
  }
  await page.click('#quiz-submit-btn');
  await expect(page.locator('#quiz-score')).toHaveText('得分 0 / 3');
  await expect(modal.locator('.quiz-analysis')).toHaveCount(3);
  const hintBtns = modal.locator('.hint-btn');
  await expect(hintBtns).toHaveCount(3);

  // 第 1 题走完 3 级提示
  const q0 = quizInfo.questions[0];
  const correctText = q0.options[q0.answerIndex];
  const box0 = modal.locator('.quiz-question[data-question-id="' + q0.id + '"]');
  const btn0 = box0.locator('.hint-btn');
  await btn0.click();
  const step1 = box0.locator('.hint-step[data-level="1"]');
  await expect(step1).toBeVisible();
  await expect(step1).not.toContainText(correctText);
  expect(await btn0.getAttribute('data-hint')).toBe('2');
  await expect(btn0).toContainText('第 2 级');

  await btn0.click();
  const step2 = box0.locator('.hint-step[data-level="2"]');
  await expect(step2).toBeVisible();
  await expect(step2).not.toContainText(correctText);
  expect(await btn0.getAttribute('data-hint')).toBe('3');
  await expect(btn0).toContainText('第 3 级');

  await btn0.click();
  const step3 = box0.locator('.hint-step[data-level="3"]');
  await expect(step3).toBeVisible();
  await expect(step3).toHaveClass(/hint-reveal/);
  await expect(step3).toContainText(correctText);
  await expect(step3).toContainText(q0.analysis.slice(0, 10));
  await expect(btn0).toBeDisabled();
  // 既有判分层不动
  await expect(modal.locator('.quiz-analysis')).toHaveCount(3);

  await page.click('#quiz-close-btn');
  await expect(modal).toHaveCount(0);
  // 提交后 AI 速览卡静默刷新：答错 → 下一步变为「重做自测」
  await expect(brief.locator('#ai-next-btn')).toHaveText('重做自测');
  await expect(brief.locator('#ai-next-btn')).toHaveAttribute('data-action', 'quiz');
});