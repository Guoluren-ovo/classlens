// 在组织账密表单提交一次登录，dump 结果文本/URL＋截图（诊断账号是否存在/密码错误文案）。
import { chromium } from '@playwright/test';
import fs from 'node:fs';

const [url, account, password, out] = process.argv.slice(2);
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
await page.goto(url, { waitUntil: 'networkidle', timeout: 60000 });
await page.waitForTimeout(2000);
await page.fill('input[placeholder="请输入登录账号"]', account);
await page.fill('input[placeholder="请输入密码"]', password);
const posts = [];
page.on('response', async (res) => {
  const req = res.request();
  if (req.method() === 'POST' || req.resourceType() === 'xhr' || req.resourceType() === 'fetch') {
    let body = '';
    try { body = (await res.text()).slice(0, 500); } catch {}
    posts.push({ method: req.method(), url: req.url(), status: res.status(), body });
  }
});
await page.click('button[type=submit]');
await page.waitForTimeout(1500);
const early = await page.evaluate(() => document.body.innerText.slice(0, 2000));
await page.waitForTimeout(4500);
const info = await page.evaluate(() => ({
  title: document.title,
  url: location.href,
  bodyText: document.body.innerText.slice(0, 2000),
}));
info.earlyBodyText = early;
info.posts = posts;
info.submitDisabled = await page.evaluate(() => document.querySelector('button[type=submit]')?.disabled);
fs.writeFileSync(out.replace(/\.png$/, '.json'), JSON.stringify(info, null, 2));
await page.screenshot({ path: out, fullPage: true });
console.log(JSON.stringify(info, null, 2));
await browser.close();
