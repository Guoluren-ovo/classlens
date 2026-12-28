# 2026-12-21 学习闭环设计（v0.3.0-draft，未冻结）

授权链：老师反馈（用户截图 m03343 聊天）→ 思路链七环 → 用户 m03345 指令「就先依据这个进行功能添加，同时调整界面 ui，可以根据我给的图片进行参考」＝A 同意；B 评审待 MR。契约 draft 见 docs/contract/openapi.yaml v0.3.0-draft；冻结前不得写回 Desktop 原件。

## 1　思路链 → 端点映射

| 环 | 端点 | 说明 |
|---|---|---|
| 定位 | 既有 result/quotes/marks | 句级回跳＋疑点锚，不变 |
| 理解 | POST /lessons/{id}/explanations | AI 解释＋keywords；provider 披露 mock/dashscope |
| 拓展 | GET /resources?keywords&major&grade | 系统维护资源池 server/resources_seed.json（14 条真实稳定 URL：维基/官方文档/B站宋浩），matchedBy=pool-keyword 诚实披露；**非实时全网检索** |
| 练习 | POST /lessons/{id}/quizzes；POST /quizzes/{id}/answers | 1–5 单选；判分服务端为准 |
| 规划 | GET/POST /lessons/{id}/plan；PATCH /plans/{pid}/items/{iid} | 确定性生成：未解决疑点→doubt、测验错题→weak、关键词资源→resource；重生成保留 done |
| 验证 | POST /plans/{pid}/test | 全 done 才 201，否则 409；结业 Quiz kind=plan-test |
| 分区 | GET/POST /courses；GET/PUT /profile；GET /lessons | major/grade 过滤；profile 单用户演示画像（**无账号鉴权，UI 诚实标注**）；role=student/teacher 视图区分 |

每日签到 POST /profile/checkin：服务端日期算 streakDays；points 按真实活动累计（解释+10/测验通过+20/纠错+5/签到+5），level=1+points//100。**不得虚构他人排行榜**。

## 2　AI 适配器（server/ai.py）

`AI_PROVIDER=mock|dashscope`（env，默认 mock）。统一接口：
- `explain(context_text, question=None) -> {text, keywords}`
- `make_quiz(context_texts, count) -> [{stem, options[4], answerIndex, analysis}]`
mock＝确定性模板（按关键词命中白盒/黑盒/覆盖/性能/自动化/洛必达/极限等 canned 解释与题目；未命中用通用「概念拆解/前提条件/常见误区」三段模板引用原句），离线可跑、e2e 稳定。
dashscope＝qwen-plus，`POST https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions`，复用 ASR_API_KEY（同百炼 key），httpx 同步、timeout 30s、失败 502 Error（不静默假成功）；要求 JSON 输出（response_format json_object 或 prompt 约束＋解析失败重试 1 次）。
存储：sqlite 新表 explanations/quizzes/quiz_answers/plans/plan_items/profile/courses/lessons_meta(title)；沿用 server 现有 db 模块口径。

## 3　UI 规格（参考用户给的讯飞博思智慧学习平台截图 m03343）

零构建 vanilla 不变。配色：顶栏深navy #0e2a47、hero 蓝紫渐变、CTA 青绿 #23e6c0、背景 #f5f7fa、卡片白；保留既有标黄/纠错绿语义色。
- **顶栏**：左 logo「课镜 ClassLens」；中 nav＝首页/学习中心/课堂实录/评测/资源库（锚到页或页内区块）；右头像→下拉卡（头像首字、昵称、Lv/积分/连续签到、三格入口：我的课时/学习任务/我的计划）。
- **首页 hero**：渐变横幅＋一句话定位＋CTA「导入一节课」；下方「最近学习」卡片组（封面色块＋左上徽章 演示/本机＋底部进度条 已学x%＝planProgress 或已完成＋标题），数据源 GET /lessons（离线＝mock）。
- **右栏**：「每日任务」卡（周一–周日签到行＋签到按钮＋今日任务清单：导入1节课/解决1个疑点/完成1组测试，真实完成态勾选）；「我的学习榜」卡＝**本机统计**（学时/句数/纠错数/测验正确率），标注「本机数据」，不做他人排行。
- **分区**：学习中心顶部 major/grade chips（profile＋courses 去重），切换过滤课程与课时卡片；profile 编辑入口在头像卡（昵称/角色/专业/年级）。
- **lesson 页**：疑点行与低置信句行加三按钮［AI 解释］［找资源］［出题］；解释面板（provider 徽章：演示口径/真实AI）；资源卡列表（kind 图标＋source 披露＋外链新窗口）；出题模态（单选四选项＋提交→得分＋逐题解析＋错题进 weak）；计划卡（items 勾选 done＋进度＋「结业测试」按钮全 done 才可用，409 时 toast 提示还剩几项）。
- **评测页/区块**：历史 quiz 列表＋正确率；资源库页/区块：全池浏览＋关键词搜索＋major/grade 过滤。
- 离线降级：web/mock/learning.json 提供 explanations/resources/quizzes/plan/profile/courses/lessons 的 canned 数据；api.js 离线分支返回它并挂既有离线横幅；**离线也能演示完整闭环**。

## 4　分工与门

- backend-dev：server/**（ai.py、learning 路由、db 表、seed 加载）＋tests/contract/** 新增断言（约 +20 条：422/404/409/判分/plan 保留 done/checkin streak/分区过滤）。不动 web/、tests/e2e/。
- frontend-dev：web/**（UI 重做＋闭环交互＋mock/learning.json＋api.js 扩展）＋tests/e2e/learning-loop.spec.js（离线闭环全链断言）。不动 server/、tests/contract/。既有 6 条离线 spec 必须保持绿。
- lead：契约 draft/seed/本设计、集成、CHANGELOG 一行、重启后端跑在线门、截图、MR。
- 合并门：pytest 契约全绿＋e2e 默认（6+新）全绿＋在线门控跑通；CI 不引外网 key。
- 诚实口径：mock AI/资源池/单用户画像三处 UI 徽章＋导出/材料随附披露；不写「全网自主检索」「多用户账号」等未实现表述。

## 5　e2e 新增断言要点（离线）

首页 hero/nav 渲染；profile PUT 改 major 后 chips 过滤生效；lesson 疑点→explain（mock 徽章＋keywords 非空）→resources≥1 且 source 非空→quiz 2 题→answers 判分 score∈[0,2]→plan POST items≥1→逐项 PATCH done→plan/test 201（未全 done 时 409）；checkin 后 checkedInToday=true；刷新恢复计划与解释（服务端或离线 mock 一致性）。