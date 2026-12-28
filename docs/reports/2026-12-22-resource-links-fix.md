# 2026-12-22 · 资源库外链可达性修复（路线1：换国内可达来源）

## 背景
用户实测「打开「白盒测试」卡片发现什么也没有」。排查结论：
- 资源池有 14 条（seed 与 `web/mock/learning.json` 一致），`/api/v1/resources` 检索正常（「白盒测试」命中 4 条）。
- 但 14 条里 10 条指向中文维基百科词条，本机/内地网络访问超时 → 新标签页空白；资源卡只有标题文字是外链，站内无正文。

## 改动（路线1：换来源）
`server/resources_seed.json` 与 `web/mock/learning.json` 同步替换 10 条外链与 `source`（id 保持 `res_wiki_*` 不变，避免破坏既有 refId 引用）：

| id | 标题 | 新来源 | 新链接 |
|---|---|---|---|
| res_wiki_swtest | 软件测试（概述） | 中国大学MOOC（三江学院《软件测试》公开课） | https://www.icourse163.org/course/SJU-1206620812 （kind 改 course） |
| res_wiki_whitebox | 白盒测试 | 百度百科（公开词条） | https://baike.baidu.com/item/白盒测试 |
| res_wiki_blackbox | 黑盒测试 | 百度百科（公开词条） | https://baike.baidu.com/item/黑盒测试 |
| res_wiki_unit | 单元测试 | 百度百科（公开词条） | https://baike.baidu.com/item/单元测试 |
| res_wiki_coverage | 代码覆盖率 | 百度百科（公开词条） | https://baike.baidu.com/item/代码覆盖率 |
| res_wiki_auto | 自动化测试 | 百度百科（公开词条） | https://baike.baidu.com/item/自动化测试 |
| res_wiki_perf | 性能测试 | 百度百科（公开词条） | https://baike.baidu.com/item/性能测试 |
| res_wiki_lhopital | 洛必达法则 | 百度百科（公开词条） | https://baike.baidu.com/item/洛必达法则 |
| res_wiki_derivative | 导数 | 百度百科（公开词条） | https://baike.baidu.com/item/导数 |
| res_wiki_limit | 极限（数学） | 百度百科（公开词条：极限·微积分概念） | https://baike.baidu.com/item/极限/3564509 |

连带修改：
- `web/js/index.js`、`web/js/loop.js`：`KIND_ICON` 补 `course: '🎓'`（契约 enum 本就含 course）。
- `web/mock/learning.json`：计划项标题「阅读资源：洛必达法则（维基百科）」→「（百度百科）」。
- `docs/contract/openapi.yaml`：Resource.source 示例改为 百度百科（公开词条）。

## 验证（2026-12-22 本机）
- Playwright 真实浏览器逐条访问 14 条外链：**14/14 HTTP 200 且有正文**（selenium.dev / jmeter.apache.org 为海外站点，首屏慢但 200）。
- 首页资源库 DOM：14 张卡片来源/域名正确；「软件测试（概述）」图标 🎓 指向 icourse163。
- 契约测试：62 passed。
- e2e 默认离线门禁：11 passed / 2 skipped（与基线一致）。

## 未做（用户未选）
- 路线2（站内摘要/详情）与路线3（整卡可点）未做；历史报告 `2026-12-21-learning-loop-design.md` 中「维基」字样按历史记录保留不改。