/* 临时 UI 自查截图脚本（非 spec，不会被 playwright test 匹配）。
   运行：node tests/e2e/_shot.cjs  （需 8090 静态服务已在跑） */
'use strict';
const { chromium } = require('@playwright/test');
const path = require('path');
const OUT = path.resolve(__dirname, '..', '..', 'docs', 'reports');

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await ctx.addInitScript(() => { try { localStorage.setItem('classlens.forceOffline', '1'); } catch (e) {} });
  const page = await ctx.newPage();

  await page.goto('http://127.0.0.1:8090/index.html');
  await page.waitForSelector('#lesson-list .recent-card');
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(OUT, 'learning-loop-home.png'), fullPage: true });

  await page.goto('http://127.0.0.1:8090/resources.html');
  await page.waitForSelector('#resource-list .resource-card');
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(OUT, 'resources-page.png'), fullPage: true });

  await page.goto('http://127.0.0.1:8090/lesson.html?lessonId=les_20261215_001');
  await page.waitForSelector('.doubt-item[data-mark-id="mk_01"] [data-loop="explain"]');
  await page.click('.doubt-item[data-mark-id="mk_01"] [data-loop="explain"]');
  await page.waitForSelector('#explain-panel-slot .explain-panel');
  await page.click('.doubt-item[data-mark-id="mk_01"] [data-loop="resources"]');
  await page.waitForSelector('#loop-resources .resource-card');
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(OUT, 'learning-loop-lesson.png'), fullPage: true });

  await page.click('.doubt-item[data-mark-id="mk_01"] [data-loop="quiz"]');
  await page.waitForSelector('#quiz-modal .quiz-question');
  await page.waitForTimeout(200);
  await page.screenshot({ path: path.join(OUT, 'learning-loop-quiz.png') });

  await browser.close();
  console.log('shots written to', OUT);
})().catch((e) => { console.error(e); process.exit(1); });