/* 课镜 ClassLens · v0.7 账号 / 班级 / 个性化推荐离线诚实性 e2e
 * 覆盖：离线演示模式下不伪造登录态、不伪造班级数据、不伪造推荐结果；
 *      顶栏新增「班级」入口；资源库推荐区明确标注离线不可用；
 *      首页个性化推荐区在离线/未登录时保持隐藏。
 */
'use strict';
const { test, expect } = require('./helpers');

test('v0.7 离线诚实性：账号中心 / 班级 / 个性化推荐不伪造数据', async ({ page }) => {
  /* 1. 顶栏导航包含「班级」 */
  await page.goto('/index.html');
  await expect(page.locator('#offline-banner')).toBeVisible();
  const nav = page.locator('.topnav-link');
  await expect(nav).toHaveCount(6);
  await expect(page.locator('.topnav-link[data-nav="classes"]')).toHaveText('班级');
  /* 未登录且离线：首页个性化推荐区不显示 */
  await expect(page.locator('#home-recommend')).toHaveClass(/hidden/);

  /* 2. 账号中心：离线诚实提示，不展示登录/注册表单与已登录工作台 */
  await page.goto('/account.html');
  await expect(page.locator('#offline-banner')).toBeVisible();
  await expect(page.locator('#acc-offline')).toBeVisible();
  await expect(page.locator('#acc-offline')).toContainText('离线演示模式');
  await expect(page.locator('#acc-offline')).toContainText('账号');
  await expect(page.locator('#acc-auth-wrap')).toHaveClass(/hidden/);
  await expect(page.locator('#acc-dash-wrap')).toHaveClass(/hidden/);
  await expect(page.locator('#acc-loading')).toHaveClass(/hidden/);
  /* 重试按钮可点击（清除强制离线） */
  await expect(page.locator('#acc-retry')).toBeVisible();

  /* 3. 班级页：离线诚实提示，不展示班级工作台 */
  await page.goto('/classes.html');
  await expect(page.locator('#offline-banner')).toBeVisible();
  await expect(page.locator('#cls-state')).toBeVisible();
  await expect(page.locator('#cls-state')).toContainText('离线演示模式');
  await expect(page.locator('#cls-app')).toHaveClass(/hidden/);
  await expect(page.locator('#cls-state')).toContainText('班级');

  /* 4. 资源库：推荐区明确标注离线不可用 + 引导登录，公共资源仍可浏览 */
  await page.goto('/resources.html');
  await expect(page.locator('#offline-banner')).toBeVisible();
  await expect(page.locator('#res-recommend')).toBeVisible();
  await expect(page.locator('#res-rec-provider')).toHaveText('离线不可用');
  await expect(page.locator('#res-rec-summary')).toContainText('离线演示模式');
  await expect(page.locator('#res-rec-body .rec-empty')).toContainText('连接后端并登录账号');
  await expect(page.locator('#res-rec-body .rec-empty a.btn-primary')).toHaveAttribute('href', 'account.html?next=resources.html');
  /* 公共资源库离线种子仍可展示，不受推荐不可用影响 */
  await expect(page.locator('#resource-list')).toBeVisible();
});