// 课镜 UI 重设计（MR#13）真实页面截图自检。
// 仿 tools/preview_shot.mjs 的 Playwright 写法，但打真实 web/ 页面（自起隔离静态服务，不碰常驻端口）。
// 跑法：node tools/redesign_shot.mjs（workdir=classlens）。
// 产出：docs/reports/redesign-shots/{home-light,home-dark,lesson-light,lesson-dark,deck-modal,mobile-home,mobile-lesson}.png
// 断言：移动 390px scrollWidth≤390；deck 模态焦点困留（Tab 循环不出模态、ESC 关闭）；零 console error。
import { chromium } from '@playwright/test';
import { mkdirSync, existsSync } from 'node:fs';
import { spawn } from 'node:child_process';
import { join } from 'node:path';
import os from 'node:os';

const OUT = 'docs/reports/redesign-shots';
mkdirSync(OUT, { recursive: true });

const bundledPython = join(os.homedir(), '.dsh', 'dsh-runtimes',
  'dsh-primary-runtime', 'dependencies', 'python', 'python.exe');
const PYTHON = process.env.CLASSLENS_PYTHON || (existsSync(bundledPython) ? bundledPython : 'python');
const PORT = process.env.CLASSLENS_SHOT_PORT || '8094';
const BASE = 'http://127.0.0.1:' + PORT;
const LESSON = BASE + '/lesson.html?lessonId=les_20261215_001';

// 隔离静态服务（no-store），脚本退出时回收
const server = spawn(PYTHON, ['tools/static_server.py', PORT, 'web'], { stdio: 'ignore' });
async function waitServer() {
  for (let i = 0; i < 60; i++) {
    try {
      const r = await fetch(BASE + '/index.html');
      if (r.ok) return;
    } catch (e) { /* 未就绪 */ }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error('静态服务未在 ' + BASE + ' 就绪');
}

const errors = [];
const report = { focusInModal: false, tabTrap: false, modalClosed: false, homeScrollW: 0, lessonScrollW: 0, tabbarVisible: false, consoleErrors: errors };
let browser;
try {
  await waitServer();
  browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
  page.on('pageerror', (e) => errors.push(String(e)));
  // 与 e2e helpers 同口径：离线演示模式；favicon 由 harness 兜底（页面本身无 favicon 声明）
  await page.addInitScript(() => {
    try {
      localStorage.setItem('classlens.forceOffline', '1');
      localStorage.removeItem('classlens.theme');
    } catch (e) { /* ignore */ }
  });
  await page.route('**/favicon.ico', (route) => route.fulfill({ status: 204, body: '' }));

  // ---- 1440 首页 亮/暗 ----
  await page.goto(BASE + '/index.html');
  await page.waitForSelector('#hero');
  await page.waitForSelector('#course-list .course-row');
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${OUT}/home-light.png`, fullPage: true });
  await page.click('#theme-toggle-btn');
  await page.waitForTimeout(250);
  await page.screenshot({ path: `${OUT}/home-dark.png`, fullPage: true });
  await page.click('#theme-toggle-btn');
  await page.waitForTimeout(150);

  // ---- 1440 课时页 亮/暗 ----
  await page.goto(LESSON);
  await page.waitForSelector('#sentences-list .sent');
  await page.waitForSelector('#pages-list .page-card');
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${OUT}/lesson-light.png`, fullPage: true });
  await page.click('#theme-toggle-btn');
  await page.waitForTimeout(250);
  await page.screenshot({ path: `${OUT}/lesson-dark.png`, fullPage: true });
  await page.click('#theme-toggle-btn');
  await page.waitForTimeout(150);

  // ---- deck 模态（1440 亮）----
  await page.click('#deck-open-btn');
  await page.waitForSelector('#deck-modal');
  await page.waitForTimeout(200);
  report.focusInModal = await page.evaluate(() =>
    document.getElementById('deck-modal').contains(document.activeElement));
  await page.click('#deck-start');
  await page.waitForSelector('#deck-preview:not(.hidden)');
  await page.waitForSelector('#deck-slides .deck-slide');
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${OUT}/deck-modal.png` });
  // 焦点困留：连按 Tab 15 次，焦点必须始终在模态内
  let trapped = true;
  for (let i = 0; i < 15; i++) {
    await page.keyboard.press('Tab');
    const inside = await page.evaluate(() =>
      document.getElementById('deck-modal').contains(document.activeElement));
    if (!inside) { trapped = false; break; }
  }
  report.tabTrap = trapped;
  await page.keyboard.press('Escape');
  await page.waitForTimeout(200);
  report.modalClosed = await page.evaluate(() => !document.getElementById('deck-modal'));

  // ---- 390 移动 首页/课时页 ----
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(BASE + '/index.html');
  await page.waitForSelector('#hero');
  await page.waitForSelector('#course-list .course-row');
  await page.waitForTimeout(400);
  report.homeScrollW = await page.evaluate(() => document.documentElement.scrollWidth);
  report.tabbarVisible = await page.evaluate(() => {
    const t = document.querySelector('.tabbar');
    return !!t && getComputedStyle(t).display !== 'none';
  });
  await page.screenshot({ path: `${OUT}/mobile-home.png`, fullPage: true });
  await page.goto(LESSON);
  await page.waitForSelector('#sentences-list .sent');
  await page.waitForTimeout(400);
  report.lessonScrollW = await page.evaluate(() => document.documentElement.scrollWidth);
  await page.screenshot({ path: `${OUT}/mobile-lesson.png`, fullPage: true });
} finally {
  if (browser) await browser.close();
  server.kill();
}

console.log(JSON.stringify(report, null, 2));
const ok = report.focusInModal && report.tabTrap && report.modalClosed &&
  report.homeScrollW <= 390 && report.lessonScrollW <= 390 &&
  report.tabbarVisible && errors.length === 0;
if (!ok) process.exit(1);
console.log('redesign_shot：全部门通过');