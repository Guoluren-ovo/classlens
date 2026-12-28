/* 课镜 ClassLens · 资源库 v2 独立页 e2e（离线默认模式）
 * 覆盖：AI 知识分区（一级分区 / 二级分类 / 三级知识点）→ 分组卡片 → 关键词搜索
 *      → 类型筛选 → 标签检索 → 详情抽屉（AI 摘要/归类理由/同知识点相关）→ 空态恢复
 *      → URL 参数同步 → 我的资料（离线文件上传 / 规则整理卡 / 手动调整 / 离线禁止发布 / 持久化 / 删除）
 *      → 链接资料与校验错误。
 */
'use strict';
const { test, expect } = require('./helpers');

test('资源库 v2 公共区：AI 分区细分、搜索、标签、抽屉与空态恢复（离线）', async ({ page }) => {
  await page.goto('/resources.html');
  await expect(page.locator('#offline-banner')).toBeVisible();
  await expect(page.locator('.topnav-link[data-nav="resources"]')).toHaveClass(/active/);
  await expect(page.locator('#res-page-title')).toHaveText('资源库');
  await expect(page.locator('#resource-stat-total')).toHaveText('72');

  const cards = page.locator('#resource-list .resource-card');
  await expect(cards.first()).toBeVisible();
  expect(await cards.count()).toBeGreaterThanOrEqual(50);
  expect(await page.locator('.res-group').count()).toBeGreaterThanOrEqual(8);
  await expect(page.locator('#resource-list .resource-source').first()).toContainText('来源：');
  await expect(page.locator('#resource-kind-chips .chip.active')).toContainText('全部');

  /* 一级分区 → 二级分类 → 三级知识点 */
  await page.locator('.res-domain-btn', { hasText: '计算机与软件' }).click();
  await expect(page.locator('#resource-result-count')).toContainText('分区「计算机与软件」');
  await page.locator('.res-cat-btn', { hasText: '软件测试' }).click();
  await expect(page.locator('.res-sub-chip').first()).toBeVisible();
  await page.locator('.res-sub-chip', { hasText: '白盒测试' }).click();
  await expect(page.locator('#resource-result-count')).toContainText('知识点「白盒测试」');
  await expect(cards).toHaveCount(2);
  await expect(cards.first()).toContainText('白盒测试');
  await expect(page.locator('#res-active-filters .res-filter-chip')).toHaveCount(3);

  /* 清除全部筛选 → 回到全池 */
  await page.click('#resource-reset-btn');
  await expect(page.locator('#resource-result-count')).toContainText('当前展示全部');
  expect(await cards.count()).toBeGreaterThanOrEqual(50);

  /* 关键词搜索：白盒测试（同步到 URL） */
  await page.fill('#resource-search', '白盒测试');
  await expect(page.locator('#resource-result-count')).toContainText('关键词「白盒测试」');
  await expect(cards.first()).toContainText('白盒测试');
  await expect(page.locator('#resource-search-clear')).toBeVisible();
  await expect(page).toHaveURL(/q=%E7%99%BD%E7%9B%92%E6%B5%8B%E8%AF%95/);

  /* 类型筛选：在当前搜索结果里选「文章」 */
  await page.locator('#resource-kind-chips .chip', { hasText: '文章' }).click();
  await expect(page.locator('#resource-kind-chips .chip.active')).toContainText('文章');
  const kindTexts = await page.locator('#resource-list .res-kind-badge').allTextContents();
  expect(kindTexts.length).toBeGreaterThanOrEqual(1);
  kindTexts.forEach((t) => expect(t).toContain('文章'));

  /* 清除全部 → 点击卡片标签触发检索 */
  await page.click('#resource-reset-btn');
  await expect(page.locator('#resource-search')).toHaveValue('');
  const firstTag = page.locator('#resource-list .resource-card .resource-tag').first();
  const tagText = (await firstTag.textContent()).trim();
  await firstTag.click();
  await expect(page.locator('#resource-search')).toHaveValue(tagText);
  await expect(page.locator('#resource-result-count')).toContainText('关键词「' + tagText + '」');

  /* 打开详情抽屉：AI 摘要 / 归类理由 / 同知识点相关资源 */
  await page.locator('#resource-list .res-open-detail').first().click();
  await expect(page.locator('#res-detail-drawer')).toBeVisible();
  await expect(page.locator('#res-drawer-title')).not.toBeEmpty();
  await expect(page.locator('#res-drawer-body')).toContainText('AI 摘要');
  await expect(page.locator('#res-drawer-body .res-drawer-ai')).toContainText('为什么这样归类');
  await expect(page.locator('#res-related-box .res-related-item').first()).toBeVisible();
  await page.click('#res-drawer-close');
  await expect(page.locator('#res-detail-drawer')).toBeHidden();

  /* 无结果空态 → 清除筛选恢复 */
  await page.fill('#resource-search', '绝对不存在的关键词xyz');
  await expect(page.locator('#resource-empty')).toBeVisible();
  await expect(page.locator('#resource-empty')).toContainText('没有找到匹配的资源');
  await expect(cards).toHaveCount(0);
  await page.locator('#resource-empty .btn-primary').click();
  await expect(cards.first()).toBeVisible();
  await expect(page.locator('#resource-empty')).toBeHidden();

  /* URL 参数恢复筛选 */
  await page.goto('/resources.html?q=%E6%B4%9B%E5%BF%85%E8%BE%BE%E6%B3%95%E5%88%99&kind=article');
  await expect(page.locator('#resource-search')).toHaveValue('洛必达法则');
  await expect(page.locator('#resource-kind-chips .chip.active')).toContainText('文章');
  await expect(cards.first()).toContainText('洛必达法则');
});

test('资源库 v2 我的资料：离线文件上传、规则整理卡、离线禁发、持久化与删除', async ({ page }) => {
  await page.goto('/resources.html?tab=mine');
  await expect(page.locator('#res-panel-mine')).toBeVisible();
  await expect(page.locator('#mine-empty')).toBeVisible();
  await expect(page.locator('#mine-mode-hint')).toContainText('离线');

  /* 打开上传弹窗，选择文件 */
  await page.click('#mine-upload-open');
  await expect(page.locator('#res-upload-backdrop')).toBeVisible();
  await page.setInputFiles('#upload-file', {
    name: '白盒测试复习笔记.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from('白盒测试逻辑覆盖：语句覆盖、判定覆盖、条件覆盖与路径覆盖。', 'utf8'),
  });
  await expect(page.locator('#upload-file-info')).toContainText('白盒测试复习笔记.txt');
  await page.fill('#upload-title', '白盒测试复习笔记');
  await page.fill('#upload-note', '软件测试期末复习，重点是白盒测试与逻辑覆盖');
  await page.click('#upload-submit');

  /* AI 整理卡（离线规则归类） */
  await expect(page.locator('#organize-backdrop')).toBeVisible();
  await expect(page.locator('#organize-ai-badge')).toContainText('规则归类');
  await expect(page.locator('#organize-domain')).toHaveValue('cs');
  await expect(page.locator('#organize-category')).toHaveValue(/软件测试/);
  await expect(page.locator('#organize-subcategory')).toHaveValue('白盒测试');
  await expect(page.locator('#organize-title')).toHaveValue('白盒测试复习笔记');
  await expect(page.locator('#organize-summary')).toHaveValue(/白盒测试/);
  await expect(page.locator('#organize-publish')).toBeDisabled();

  /* 手动修改标题与分类 → 徽标变为手动调整 → 保存 */
  await page.fill('#organize-title', '白盒测试复习笔记（已确认）');
  await page.click('#organize-save');
  await expect(page.locator('#organize-ai-badge')).toContainText('手动调整');
  await page.click('#organize-close-btn');
  await expect(page.locator('#organize-backdrop')).toBeHidden();

  /* 我的资料卡片：可见、带分类与规则理由、离线禁止发布 */
  const mineCard = page.locator('#mine-list .mine-card').first();
  await expect(mineCard).toBeVisible();
  await expect(mineCard).toContainText('白盒测试复习笔记（已确认）');
  await expect(mineCard).toContainText('计算机与软件');
  await expect(mineCard).toContainText('白盒测试');
  await expect(mineCard.locator('.mine-ai-reason')).toContainText('离线');
  await expect(mineCard.locator('[data-action="publish"]')).toBeDisabled();
  await expect(page.locator('#res-tab-mine-count')).toHaveText('1');

  /* 刷新后仍在我的资料 */
  await page.reload();
  await expect(page.locator('#mine-list .mine-card').first()).toContainText('白盒测试复习笔记（已确认）');

  /* 预览离线文件（IndexedDB blob） */
  const preview = page.locator('#mine-list .mine-card [data-action="preview"]').first();
  if (await preview.isVisible().catch(() => false)) {
    await preview.click();
    await page.waitForTimeout(400);
  }

  /* 编辑重开整理卡 → 删除 */
  await page.locator('#mine-list .mine-card [data-action="edit"]').first().click();
  await expect(page.locator('#organize-backdrop')).toBeVisible();
  await page.click('#organize-close-btn');
  await expect(page.locator('#organize-backdrop')).toBeHidden();
  page.once('dialog', (d) => d.accept());
  await page.locator('#mine-list .mine-card [data-action="delete"]').first().click();
  await expect(page.locator('#mine-empty')).toBeVisible();
  await expect(page.locator('#mine-list .mine-card')).toHaveCount(0);
  await expect(page.locator('#res-tab-mine-count')).toHaveText('0');
});

test('资源库 v2 链接资料：离线表单校验与归类', async ({ page }) => {
  await page.goto('/resources.html?tab=mine');
  await page.click('#mine-upload-open');
  await expect(page.locator('#res-upload-backdrop')).toBeVisible();
  await page.locator('.res-upload-mode[data-upload-mode="url"]').click();
  await expect(page.locator('#upload-pane-url')).toBeVisible();

  /* 空提交 → 错误提示；非法链接 → 错误提示 */
  await page.click('#upload-submit');
  await expect(page.locator('#upload-error')).toBeVisible();
  await expect(page.locator('#upload-error')).toContainText('http:// 或 https://');

  await page.fill('#upload-url', 'not-a-url');
  await page.click('#upload-submit');
  await expect(page.locator('#upload-error')).toBeVisible();
  await expect(page.locator('#upload-error')).toContainText('http:// 或 https://');

  /* 合法链接 → AI 整理卡 → 保存到我的资料 */
  await page.fill('#upload-url', 'https://junit.org/junit5/docs/current/user-guide/');
  await page.fill('#upload-title', 'JUnit 5 单元测试用户指南');
  await page.fill('#upload-note', 'Java 单元测试框架 JUnit 5，包含断言与测试生命周期');
  await page.click('#upload-submit');
  await expect(page.locator('#organize-backdrop')).toBeVisible();
  await expect(page.locator('#organize-ai-badge')).toContainText('规则归类');
  await expect(page.locator('#organize-category')).toHaveValue(/软件测试/);
  await expect(page.locator('#organize-subcategory')).toHaveValue('单元测试');
  await page.click('#organize-save');
  await page.click('#organize-close-btn');
  const mineCard = page.locator('#mine-list .mine-card').first();
  await expect(mineCard).toContainText('JUnit 5 单元测试用户指南');
  await expect(mineCard).toContainText('软件测试');
  page.once('dialog', (d) => d.accept());
  await mineCard.locator('[data-action="delete"]').click();
  await expect(page.locator('#mine-empty')).toBeVisible();
});