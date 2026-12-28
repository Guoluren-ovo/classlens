// 课镜 UI 重设计预览截图自检：亮/暗、三屏、移动 390px 无横滚、模态焦点。
// 跑法：node tools/preview_shot.mjs（workdir=classlens，需 8092 静态服务在跑）
import { chromium } from '@playwright/test';
import { mkdirSync } from 'node:fs';

const OUT = 'docs/reports/preview-shots';
mkdirSync(OUT, { recursive: true });
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const errors = [];
page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
page.on('pageerror', e => errors.push(String(e)));
await page.goto('http://127.0.0.1:8092/index.html');
await page.waitForTimeout(300);
await page.screenshot({ path: `${OUT}/home-light.png`, fullPage: true });
await page.click('#themeBtn');
await page.waitForTimeout(150);
await page.screenshot({ path: `${OUT}/home-dark.png`, fullPage: true });
await page.click('#themeBtn');
await page.click('.side .nav[data-screen="lesson"]');
await page.waitForTimeout(150);
await page.screenshot({ path: `${OUT}/lesson-light.png`, fullPage: true });
await page.click('#deckOpen');
await page.waitForTimeout(200);
const focusInModal = await page.evaluate(() => document.querySelector('.modal').contains(document.activeElement));
await page.screenshot({ path: `${OUT}/deck-modal.png` });
await page.keyboard.press('Escape');
const modalClosed = await page.evaluate(() => !document.querySelector('#deckOverlay').classList.contains('open'));
// 移动 390
await page.setViewportSize({ width: 390, height: 844 });
await page.click('.tabbar [data-screen="home"]');
await page.waitForTimeout(150);
const homeScrollW = await page.evaluate(() => document.documentElement.scrollWidth);
await page.screenshot({ path: `${OUT}/mobile-home.png`, fullPage: true });
await page.click('.tabbar [data-screen="lesson"]');
await page.waitForTimeout(150);
const lessonScrollW = await page.evaluate(() => document.documentElement.scrollWidth);
await page.click('#deckOpen');
await page.waitForTimeout(200);
await page.screenshot({ path: `${OUT}/mobile-modal.png` });
console.log(JSON.stringify({ focusInModal, modalClosed, homeScrollW, lessonScrollW, consoleErrors: errors }, null, 2));
await browser.close();
if (!focusInModal || !modalClosed || homeScrollW > 390 || lessonScrollW > 390 || errors.length) process.exit(1);