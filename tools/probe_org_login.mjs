// 渲染组织匿名登录页，dump 可见文本/链接/按钮＋截图，定位"组织账号密码登录"入口。
import { chromium } from '@playwright/test';
import fs from 'node:fs';

const url = process.argv[2] || 'https://classlens-cn-shanghai.devops.aliyuncs.com/users/login';
const out = process.argv[3] || 'docs/reports/org-login-rendered.png';
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
await page.goto(url, { waitUntil: 'networkidle', timeout: 60000 }).catch(async () => {
  await page.waitForTimeout(5000);
});
await page.waitForTimeout(3000);
const info = await page.evaluate(() => {
  const vis = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const pick = (sel) => [...document.querySelectorAll(sel)].filter(vis).map((el) => ({
    tag: el.tagName,
    text: (el.innerText || el.value || '').trim().slice(0, 120),
    href: el.getAttribute('href') || undefined,
    placeholder: el.getAttribute('placeholder') || undefined,
    type: el.getAttribute('type') || undefined,
  }));
  return {
    title: document.title,
    url: location.href,
    bodyText: document.body.innerText.slice(0, 3000),
    links: pick('a'),
    buttons: pick('button'),
    inputs: pick('input'),
    tabs: pick('[role=tab], .next-tabs-tab, [class*=tab]'),
  };
});
fs.writeFileSync(out.replace(/\.png$/, '.json'), JSON.stringify(info, null, 2));
await page.screenshot({ path: out, fullPage: true });
console.log(JSON.stringify(info, null, 2).slice(0, 6000));
await browser.close();