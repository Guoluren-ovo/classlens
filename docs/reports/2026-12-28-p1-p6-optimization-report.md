# 课镜 ClassLens v1.0.0 P1–P6 与全局 UI 升级验收报告

- 日期：2026-12-28
- 版本：`v1.0.0`（`/healthz` 返回 `contract: "1.0.0"`，`docs/contract/openapi.yaml` `version: 1.0.0`）
- 团队口径：ClassLens Team（匿名）
- 技术栈（实际实现）：FastAPI 0.168.1 + SQLite（WAL）+ 原生 H5（零构建、零 CDN）+ 阿里云百炼 DashScope（`qwen-plus` / `qwen3-vl-plus` / `paraformer-v2`）+ 本地离线 RapidOCR（`rapidocr_onnxruntime 1.4.4` / `onnxruntime 1.32.0`）

---

## 1. 目标与方案来源

本轮目标是把前期「寻找 GitHub 类似项目 → 总结可借鉴点 → 形成优化方案」转化为**真实可运行、可测试、可验证**的产品能力，同时完成全局 UI 美化，使课镜从「课堂视频转写 + 基础自测工具」升级为「证据可审计、同源同步产出、笔记可沉淀、测评分级可信、掌握度数据驱动」的完整学习闭环。

方案按用户确认的优先级拆为 6 个建设包（P1–P6）与全局 UI 升级，并同步升级主版本号至 `1.0.0`。

## 2. 开源借鉴映射与许可证合规边界

> 说明：Star 数与活跃信息以 2026-12-28 检索及用户提供的检索值为准，仅作当时社区热度参考。**本项目仅借鉴产品与技术设计思路，未直接复制下列项目的源代码**；其中 NitroAI 为 AGPL-3.0 许可证，严格做到零代码复制，避免传染性许可证污染本项目 MIT 代码。

| 参考项目 | 链接与许可证 | 借鉴的核心设计 | 在课镜 ClassLens 的落地与差异化增强 |
|---|---|---|---|
| lecture-to-notes | https://github.com/drpwchen/lecture-to-notes （MIT） | ① 两级 OCR：轻量 OCR 粗筛＋感知哈希去重得规范页，仅对规范页跑高质量 OCR；② 多源时间轴对齐互相关校验、偏移超阈值标记冲突；③ 独立 `audit_note.py` 机械审计笔记证据 | ① `server/ocr_local.py` 本地 RapidOCR＋`frame_filter.py`/`pipeline.py` 两级协同，`TWO_STAGE_OCR=1`；`consentCloud=false` 强制本地离线 OCR 不上云；② `alignment.py` 非课件间隙保护（`gap`）与偏移冲突检测；③ 独立 `tools/audit_note.py` + 网页审计弹窗，把「是否被证据支撑」做成确定性机械规则而非模型自评 |
| NitroAI | https://github.com/Blueturboguy07/NitroAI （AGPL-3.0） | 一次输入同时联动产出「笔记＋自测题＋闪卡＋问答上下文」的生成流；工作台 UI 布局 | `server/pack.py` 同源学习包（速览/自测/逐页笔记/闪卡四件套共享同一 `materialHash` 指纹与同步状态面板），闪卡工坊、引用 chip 与审计弹窗联动；**未复制任何 AGPL 代码** |
| open-notebook | https://github.com/lfnovo/open-notebook （MIT） | 公开定位理念：笔记（Note）是独立可沉淀、可复用的知识对象，不是聊完即弃的对话记录（仅借鉴该公开定位理念，未复制代码） | `server/vault.py`/`vault_lib.py` + 独立 `notes.html`「我的笔记本」：学伴问答一键沉淀为 `Q1：`/`A1：` 结构化 Markdown，标签/检索/置顶/编辑，发布到「我的资料」幂等同步 |
| 小马错题本 PonyNote（wrong-notebook） | https://github.com/margrop/wrong-notebook （MIT，检索时 ★1,104） | ① 客观题本地规则判分，AI 只审开放题；② 重要度与掌握度分开建模（掌握概率阈值三态）；③ 个人错题↔共享题库隔离、举一反三题库优先；④ 艾宾浩斯间隔复习＋A/B 平行卷 | `grading.py`/`mastery.py`/`assessment*.py` 全面落地上述四点；**额外打通课镜独有闭环**：错题自动携带课堂原句 `sentenceId`/`startMs`/页码溯源，支持跳回原课时间点与一键生成错题复盘笔记；错题本支持 0~5 星重要度恒定不被做题改写 |
| Presenton | https://github.com/presenton/presenton （Apache-2.0） | 参数化模板预览设计思路 | AI PPT 模板化预览卡片与参数面板视觉参考（仅 UI 思路参考） |

## 3. P1–P6 功能实现清单

### P1 画面分级 OCR（两级 OCR）
- 新增 `server/ocr_local.py`：基于 `rapidocr_onnxruntime` 的本地 CPU 离线识别器（模型随包内置，免下载），支持并发工作线程与图像最长边缩放。
- `server/config.py` / `.env.example` 新增 `OCR_PROVIDER`（默认改为 `local-rapidocr`）、`TWO_STAGE_OCR=1`、`LOCAL_OCR_WORKERS=2`、`LOCAL_OCR_MAX_SIDE=1600`。
- `server/frame_filter.py` / `pipeline.py`：
  - `consentCloud=true` 且 `TWO_STAGE_OCR=1`：先本地粗筛/去重得到规范页，仅对规范页调用云 `qwen3-vl-plus` 精识，并在 `frameFilter.twoStage` 中如实披露 `inputFrames / canonicalPages / vlCalled / localScreened / mergedDuplicates / vlFallbackToLocal / vlFailedFrames`。
  - `consentCloud=false`：**即使配置了 `OCR_PROVIDER=dashscope-vl`，也强制使用本地 RapidOCR，不上传任何画面到云端**。

### P2 非课件间隙保护与真实置信度
- 时间轴对齐不再把课件未覆盖的讲解硬凑到最后一页：超出页边界/与课件无关的语句标记 `alignState="gap"`，保留原始时间戳可回听；多源时间轴偏移超过阈值时记录冲突标记。
- 前端逐页笔记与时间轴明确区分「课件覆盖片段」与「课堂拓展/非课件讲解片段」，置信度与对齐状态如实披露。

### P3 机械证据审计（Mechanical Evidence Audit）
- 后端：`server/audit_lib.py` + `server/audit.py`（挂载路由），对课时的速览要点、自测题、逐页讲解与闪卡逐条做确定性规则审计：
  - 引用的 `sentenceId` 不存在、`pageNo` 不存在、或被引原句与结论严重不匹配/跨主题张冠李戴 → 计 `error`；
  - 绑定了真实原句但词面相关度偏弱的 → 计 `warning`（单独披露，绝不混同为 error 或假装满分）；
  - 统计 `totalItems`、`citedItems`、`evidenceCoverageRate`、`errors`、`warnings`、`infos`。
- CLI：`tools/audit_note.py`：
  - `--lesson-id` 审计数据库中指定课时学习包；`--file` + `--source` 审计任意 Markdown 笔记与源材料；
  - `--json` 输出 JSON、`--out` 导出 Markdown 报告、`--strict` 存在 error 时退出码为 `2`。
- 前端：课时页「证据审计」按钮弹出审计报告弹窗，在线/离线 `summary` 与 `grounded` 字段双口径渲染已对齐。

### P4 同源学习包与艾宾浩斯闪卡
- `server/pack.py`：速览（brief）、自测（quiz）、逐页笔记（notes）、闪卡（flashcards）共享同一课堂素材指纹 `materialHash`，`GET /lessons/{id}/learning-pack` 返回 `syncStatus`（`allUpToDate`、`staleItems`、`upToDateCount`、`totalKinds: 4`），支持一键同步重出过期项；素材变化自动判 stale。
- 闪卡工坊：
  - 模型出卡后经代码级过滤与回填（确保每张卡 `sourceQuote` 非空且逐字出自其绑定的 `sourceSentenceId` 原句，页面级卡片用页面要点文本兜底）；
  - 艾宾浩斯复习间隔 **1、2、4、7、15、30 天**（第 1 次评级后再按 1/2/4/7/15/30 天序列推进，评分后更新 `intervalDays`、`dueAt` 与今日已完成计数）；
  - `GET /flashcards/due`、`GET /review/today` 驱动首页与课时页「今日到期复习」卡片，点击可定位原句时间点。

### P5 笔记独立资产化
- `server/vault_lib.py` + `server/vault.py`：新增 SQLite 表存储用户笔记（标题、Markdown 正文、标签、置顶/归档状态、关联课时/来源、对应「我的资料」资源 ID 等）。
- 学伴问答 `POST /lessons/{id}/chat/save-note`：把问答历史整理为 `Q1：… / A1：…` 的 Markdown 笔记保存到笔记本。
- 发布到「我的资料」：`POST /notes/{id}/publish` 幂等（重复发布返回相同 `resourceId`，更新已有资料而不是重复创建）；支持私有/公开发布；**严格按 `user_id` 隔离**，其他账号读取或修改返回 403/404。
- 错题复盘：`POST /notes/from-wrong/{wrongId}` 一键把错题题干、正确答案、解析与课堂原句出处生成复盘笔记，重复点击幂等返回同一笔记。
- 前端新增独立页面 `web/notes.html` + `web/js/notes.js`（不增加顶栏 6 项导航数量，从头像下拉卡 `.cl-quick-grid` 快捷进入），支持列表筛选、搜索、Markdown 编辑与预览、发布与删除（删除采用二次确认防误触）。

### P6a 分级判分与「正确率 100%」诚实边界
- `server/grading.py`：
  - `deterministic`（本地确定性规则，**不调 AI、`aiJudged=false`**）：单选、多选（全对得满分、少选/错选按规则计 0 或部分分，实测少选 `score=0`）、判断、与标准答案精确匹配的填空。对已校验题库客观题，本地规则判分结果 100% 确定。
  - `ai-semantic`：填空非逐字但语义接近、或开放主观题在 AI 可用时交真模型对照标准答案核验，`aiJudged=true` 如实标注；AI 不可用时标 `deterministic-strict` 并 `pendingReview=true` 转人工，不硬猜满分。
  - 人工改判 `regrade` 幂等：同一题重复改判不累加掌握次数、不重复加星。
  - 答题对错**绝不改写**错题 `stars`（0~5 星重要度）。

### P6b 掌握度建模、错题溯源与数据隔离
- `server/mastery.py`：掌握状态由作答历史驱动（`new` → `learning` → `mastered`），概率随连续正确递增（实测 0.34 → 0.589 → 0.788），达到阈值（默认 `0.75`）且满足非首次作答条件才毕业为 `mastered`；答错回落并重新进入待复习；支持 `mode='due'` 到期队列（全部复习完时返回 422 `NO_DUE_QUESTIONS` 明确空态提示）。
- 错题课堂溯源：`GET /assessment/wrong-questions/{wid}/source` 返回课堂原句、时间点、页码与含 `seekMs=` 的回跳链接；前端错题本显示掌握度盒（标题「掌握概率（由做题历史驱动，达标线 75%）」）与「课堂出处」卡片，可一键生成复盘笔记。
- 个人错题 ↔ 题库隔离：共享题库题目导入不污染个人错题本；用户可单独收藏进错题本。
- **共享自动自测多账号隔离**：课内系统生成的随堂自测（归属公共 `DEMO_USER_ID`）允许任意登录学生作答，提交时为该学生物化一份带 `meta.sharedFrom` 的个人测验副本，成绩、改判、错题与掌握度全部记在该学生名下；学生手动创建的私人测验仍严格返回 `403 QUIZ_FORBIDDEN`。

### P6c 举一反三双轨、受控题库导入与智能/A/B 平行卷
- 举一反三双轨（`mode='bank' | 'ai'`）：
  - 题库轨：按知识点从已校验题库抽同源题（排除源题本身），零 AI 调用、题均 `verified=true`；
  - AI 轨：调用真实 `qwen-plus` 生成变式题并进行答案交叉核验（`verifyStatus='cross-checked'`），**未经人工确认前不进入题库（`promotedBankId=None`）**；确认通过（`approved:true`）后晋升为新的已校验题库题（`promoted=true`，立即可用于练习与判分）；拒绝则删除草稿（`deleted=true`）。
- 受控题库导入：批量导入支持 `confirmAnswers` 开关；未确认答案的导入题 `verifiedCount=0`、不返回答案标签，直接拿去自动判分练习返回 `422`；管理员/用户调用 `/assessment/bank/{id}/confirm` 确认后才进入已校验库。
- 智能组卷与 A/B 平行卷（`POST /papers/assemble` 等）：
  - 按知识点均衡抽题、设定题量与总分；`parallel:true` 生成 A/B 两套平行卷（`groupLabel` A/B，题目 key 零重合 `overlapWithPair=0`，分值合计精确等于 `totalScore`）；
  - 默认 `withAnswers=false` 不在组卷/下发响应中泄露 `answerIndex/analysis`；`withAnswers=true` 单独返回答案；
  - `/print` `answers=0` 输出「学生作答版」、`answers=1` 输出「参考答案与详细解析」；
  - `/start` + 提交按分值（`points`）精确判分（`earnedPoints`/`totalPoints`），答错题目以 `origin='paper'` 自动回流个人错题本；支持一键发布为班级任务。

## 4. 「正确率 100%」口径声明

本报告与 README **不作「所有题目 AI 判分 100% 正确」的虚假承诺**，口径严格限定为：

1. 已校验题库的客观题（单选/多选/判断/精确填空）由本地规则判分，**100% 确定性、可复现、零模型幻觉**；
2. 非精确表述填空与主观题可能为 `ai-semantic`（大模型语义判分）或待人工确认，界面明确显示 `gradingMode` 与「AI 判分」徽标，并提供一键人工改判；
3. 未确认导入题与未确认 AI 变式绝不进入自动判分题库，从入口保证自动判分只基于已校验答案。

## 5. 全局 UI 美化清单

视觉增强集中在 `web/css/enhance.css`（不修改 `web/css/style.css` 原 `--cl-*` 颜色 token，保证品牌一致性），设计参考上述开源学习/笔记产品的现代工作台语言：

- 卡片与工作台：圆角卡片、柔和边框与层级阴影、胶囊徽标（判分方式、掌握状态、同步状态、标签）、网格与侧栏布局；**所有卡片/按钮均无 hover `translateY` 位移跳动**（保持布局稳定）。
- 课时页：同源学习包四卡同步状态条、闪卡 3D/正反面交互面板与艾宾浩斯进度、今日到期复习条、审计弹窗 KPI 指标卡、掌握度进度条。
- 测评中心：四个并列 Tab（测评、错题本、AI 搜题、智能组卷），错题工具栏横排紧凑排布，A/B 平行卷双栏对比预览与打印按钮，举一反三双轨弹窗（题库轨/AI 轨切换、变式题交叉核验徽标、确认晋升/拒绝按钮全部真实调接口）。
- 主题与无障碍：支持亮色/暗色主题，`tools/contrast_grid.py` 全网格对比度检查 **FAIL = 0**；移动端 390px 宽度实测所有页面横向溢出为 **0px**；顶栏 `.topnav-link` 与底部移动导航均严格保持 6 项；所有可点按钮/链接均有真实事件响应（离线时有明确提示或离线分支逻辑，不放假按钮）。
- 兼容性：保留旧测试全部依赖的 DOM id/class 与交互（如错题删除保留 `window.confirm`），`redesign_compat_check.mjs` 119/119 通过。

## 6. 自动化测试与静态检查结果

| 测试项 | 命令 / 环境 | 实测结果 |
|---|---|---|
| 后端契约测试 | `pytest tests/contract -q` | **144 passed**（约 33 秒；新增两级 OCR、判分掌握度、学习包闪卡审计、笔记资产、共享自测隔离、闪卡原句回填、学伴数组型回答归一化等回归测试） |
| 离线 E2E | Playwright 11 个非在线规格（独立静态端口） | **24 passed + 1 skipped**（跳过项为未开启 `CLASSLENS_ONLINE` 时的在线门控检查） |
| 在线 E2E | `online.spec.js`，`CLASSLENS_ONLINE=1`，后端为独立端口 8002（`asrProvider=cloud, aiProvider=dashscope, contract=1.0.0`） | **1 passed（13.8s）**；云转写完成导入→轮询→双栏回跳→疑点锚→纠错→刷新恢复全链路；CORS `ACAO=*` 全部放行；前端新增的 `learning-pack`、`flashcards`、`flashcards/due`、`review/today` 请求均返回 200，无未捕获 pageerror（仅预期的未创建 plan 等探测 404） |
| 选择器兼容检查 | `node tools/redesign_compat_check.mjs` | **119/119 全 PASS** |
| 对比度网格检查 | `python tools/contrast_grid.py` | **合计 FAIL = 0** |
| 前端 JS 语法检查 | `node --check web/js/*.js`（全部 18 个 JS 模块） | **0 失败** |
| UI 离线截图复核 | 桌面 1440 亮/暗 + 移动 390 亮/暗，共 **24 张** | 存于 `docs/reports/ui-upgrade-v10-shots/`；逐张复核排版与文案一致，pageerror 0、移动端溢出 0px |
| UI 真实在线数据截图 | Playwright 连接独立 8002 真云后端与 12 分钟真实课堂数据截取 | 见下方「在线真实数据 UI 截图」清单 |

### 在线真实数据 UI 截图

以下 7 张截图均由 Playwright Chromium 直连真实 DashScope 后端（`http://127.0.0.1:8002`）拍摄，使用 12 分钟《洛必达法则》在线真实课时数据，逐张人工视觉复核，页面 `pageerror=0`、后端 `5xx=0`、横向溢出 `0px`、无校名/姓名/个人路径入镜：

| 截图文件（相对本目录） | 主题 | 真实在线数据展示内容 |
| --- | --- | --- |
| `online-v10-shots/online-01-lesson-pack-light.png` | 亮色 · 课时页 | AI 速览「洛必达法则：用于 0/0 与 ∞/∞ 型未定式极限的求导解法」（带 `原句 s_13/s_20/s_66/s_85/s_75` 与 `画面 p3` 引用 chip 和 `✓ 真实AI` 徽标）；同源学习包 `✓ 全部 4 类产物同源一致`，AI 速览 / 随堂自测 3 题(dashscope) / 逐页笔记 2 页 / 知识闪卡 8 张四个子卡全部显示 `✓ 已同步`；下方转写句「无对应页 · 拓展/板书」间隙保护徽标与逐页笔记四段式讲解同框。 |
| `online-v10-shots/online-02-flashcards-real.png` | 亮色 · 闪卡复习会话 | 闪卡工坊会话「进度 1 / 8 · 已复习 0」答案面（三条洛必达适用条件完整展示），下方显示课堂原句逐字引用与「听原句」「看第 3 页课件」按钮，底部「不认识 / 有点模糊 / 掌握」三档评分按钮完整可见；左侧转写时间轴保留非课件间隙标识。 |
| `online-v10-shots/online-03-audit-real-light.png` | 亮色 · 证据审计 | 「课堂内容机械证据审计」弹窗：通过 ✓、`18` 核对项、`100%` 有证据/规则通过比例、`0 错 / 1 警`；四个子模块（AI 速览 5/5、随堂自测 3/3、逐页笔记 2/2、知识闪卡 8/8）全部绿色「核验通过」，如实列出 1 条 `weak-evidence` 词面弱关联提示及匹配证据原句，底部提供「同源同步后复检」「下载审计报告 (.md)」。 |
| `online-v10-shots/online-04-audit-real-dark.png` | 暗色 · 证据审计 | 同一真实审计结果的暗色主题渲染：深海军蓝卡片、浅灰正文与绿色状态徽标对比度清晰，无白字浅底或暗字深底问题。 |
| `online-v10-shots/online-05-notes-real-light.png` | 亮色 · 我的笔记本 | 笔记本独立页真实数据：左侧 3 篇资产笔记（2 篇错题复盘 + 1 篇问答沉淀）；右侧《洛必达法则 · 适用条件与常见误区》含「问答沉淀」「已同步到我的资料」徽标、蓝色来源卡、`Q1：` 原始问题、基于本课的回答与逐条带时间点及 `sentenceId` 的「课堂依据」列表。 |
| `online-v10-shots/online-06-wrong-trace-real.png` | 亮色 · 错题溯源 | 错题本展开「课堂出处」：`《洛必达法则课堂实录（在线真链路验收）》时间点 04:45 · 原句编号 s_39` 与逐字原句卡片、「跳转到课堂并定位原句 →」按钮；上方「掌握概率（由做题历史驱动，达标线 75%）0%」与「手动重要度 ★0 / 0~5 星」独立分区及 9 个真实功能按钮。 |
| `online-v10-shots/online-07-paper-ab-real.png` | 亮色 · A/B 平行卷 | 测评中心「智能组卷」第 4 个 Tab：左侧组卷参数与「同时生成零重题 A/B 平行卷」勾选，右侧「我的历史试卷」真实列出 `[B 卷] 阶段综合模拟卷（B卷）` 与 `[A 卷]`，预览区支持 A/B 切换、「平行卷零重题保障」说明及「在线作答 / 打印学生卷 / 打印答案解析版 / 显示参考答案 / 发布为班级任务」按钮，右下角提示「组卷成功：已生成并保存 2 份试卷」。 |

## 7. 在线真链路 13 项验收：实测结果与暴露的真实缺陷修复记录

为了验证「不是只在离线 mock 下好看」，本轮在独立端口 8002（独立隔离数据库目录，绝不触碰用户默认 `server/data` 与 8000/8090 运行实例）启动 `asrProvider=cloud, aiProvider=dashscope, OCR_PROVIDER=dashscope-vl, TWO_STAGE_OCR=1` 真云后端，编写了可重复执行的 `tools/verify_online_features.py` 自动验收脚本。

评测课堂素材说明：12 分钟音频为公开高数课程（洛必达法则章节）的前 12 分钟切片（仅用于本机与百炼临时转写评测，不入 Git、不二次分发，对应公开来源 B 站 BV1CAxaeHEeH 选集片段），配套测试 PPTX 为 `tools/fixtures/sample_slides.pptx`（3 页洛必达法则课件）。

### 7.1 单次完整在线验收结果汇总

单次完整执行结果（`tools/verify_online_features.py --json-out` 落盘汇总，时间 `2026-12-28 11:25:38`）：**`passed=13, failed=0, total=13`（13/13 通过，进程退出码 0）**。

| # | 分组 | 检查项 | 结果 | 耗时 | 关键实测输出 |
|---|---|---|---|---|---|
| 1 | 基础 | 健康检查 /healthz 与契约版本 | PASS | 0.01s | contract=1.0.0，asrProvider=cloud，aiProvider=dashscope |
| 2 | 基础 | 注册独立验收账号并签发会话 token | PASS | 0.12s | 注册 201 签发 token，token 可用于后续全部鉴权接口 |
| 3 | P1/P2 | 两级 OCR（本地 RapidOCR 粗筛 + 云 VL 规范页精识）视频链路 | PASS | 18.3s | job 18.13s，vlCalled=2/2，visualPages=2，VL 失败帧 0 |
| 4 | P1/P2 | consentCloud=false 自动使用本地 RapidOCR、不上传云端 | PASS | 12.17s | local-rapidocr，twoStageEnabled=false（零云端上传），visualPages=2 |
| 5 | P6a | 单选/多选本地规则确定性判分（不调 AI）且不影响星级 | PASS | 0.17s | 单选/多选均 deterministic、aiJudged=false，stars 保持 5，多选少选 score=0 |
| 6 | P6a | 填空本地严格匹配 + 非精确表述 AI 语义核验/待确认兜底 + 改判幂等 | PASS | 1.51s | 精确匹配 deterministic score=1；非精确走 ai-semantic score=1；改判幂等 regradeScore=1 |
| 7 | P6b | 掌握度由作答历史驱动、首对不毕业、连续达标转已掌握且星级恒定 | PASS | 0.19s | 概率 0.34→0.589→0.788，首对不毕业，第 3 次 mastered，dueQueueOk=true |
| 8 | P6c | 受控题库导入：未确认题拒绝自动判分（422），人工确认后进入已校验库 | PASS | 0.09s | 未确认题练习返回 422，确认后正常返回（total=1） |
| 9 | P6c | 举一反三双轨：题库优先零 AI + 真模型生成/交叉核验/人工确认后晋升题库 | PASS | 16.97s | 题库轨 3 题 aiCount=0；AI 轨 2/2 交叉核验通过，确认晋升新题库题 |
| 10 | P6c | A/B 平行卷零重合 + 默认隐藏答案 + 打印版分离 + 作答按分值判分回流错题 | PASS | 0.09s | A/B 重合数 0，答案默认隐藏，得分 89.2/100，回流错题 1 道 |
| 11 | 链路 | 真实音频 DashScope 云端 ASR 转写与课件时间轴对齐 | PASS | 16.33s | job 16.07s 完成，85 句，gap=76 / forward=9 |
| 12 | P3/P4 | 同源学习包四件套同步、闪卡原句绑定、艾宾浩斯复习与机械审计/CLI | PASS | 106.59s | allUpToDate=true，闪卡 8/8 真实逐字原句，审计 18/18 覆盖率 100% errors=0，CLI 退出码 0/2 |
| 13 | P5/P6b | 学伴持久化与沉淀笔记、错题课堂原句溯源、越权隔离与复盘幂等 | PASS | 15.64s | 3 道课堂错题，traceStartMs=129180 含 seekMs，复盘幂等，跨账号 403，重复发布同资源 |

- 错题课堂溯源返回的原句预览（ASR 原样文本）：`第二个在A的去心领域内啊曲线领域内，小F1撇和大F1撇啊均存在，并且大F1撇呢不能等于0。`；跳转链接含 `seekMs` 参数（`traceLessonUrlHasSeekMs=true`），回跳定位 `129180 ms`（`02:09`）。
- 学伴关于洛必达法则适用条件的真实回答预览：`第一个核心概念是洛必达法则，其适用条件是：当x趋于a时，分子和分母均趋于0（即0比0型未定式），且在a的去心邻域内分子与分母的导数均存在、分母的导数不为0，且导…`（`historyPersisted=true`，历史记录计数为 4 条；沉淀笔记 `nt_fcb339b1` 含 `Q1：` 结构）。
- 错题复盘笔记 `nt_9acfa284` 重复生成幂等（`wrongNoteIdempotent=true`）；`wrongFromLessonCount=3` 道错题全部来自真实 `provider=dashscope` 自测。

### 7.2 在线验收发现并修复的 5 个真实产品缺陷 + 1 个前端契约偏差

离线 mock 测试全绿并不等于真链路无 bug。本轮多轮真云验收共抓出并修复了以下**真实用户会踩到的缺陷**（每个都补了离线契约回归测试，保证永久防回归）：

1. **注册时省略可选 `role` 报 `422 AUTH_BAD_ROLE`**（`server/auth_lib.py`）
   - 现象：真实接口注册只传 `username/password/displayName` 时返回 422。
   - 根因：`model_dump()` 把未填的 `role` 带为 `None`，`_normalize_profile_payload(partial=True)` 对 `"role" in body` 用 `body.get("role") or ""` 当空串校验。
   - 修复：仅当 `role` 非空字符串时校验并写入；省略或 `None` 时由注册默认 `"student"` 兜底；纯空白串仍严格拒绝 422。补契约测试。

2. **DashScope 自测/速览生成后永远被判缓存过期（stale）反复重出**（`server/learning.py::_quiz_citations_valid`、`server/ai.py::brief_citations_valid`）
   - 现象：12 分钟课时真实 DashScope 自测已生成（`provider=dashscope`、3 题），`meta.fingerprint` 与 `materialHash` 完全一致，但 `learning-pack` 仍显示 `quiz` stale 并每次读取都删旧重出。
   - 根因：出题期证据绑定用「词面分达标 **或** `quote` 逐字命中原句」双通道，而缓存复检 `_quiz_citations_valid` 只算「题干+正确选项」的 `evidence_score`（实测 0.1053 < 阈值 0.12），漏看 `quote` 字段。
   - 修复：缓存复检与出题期绑定口径统一——词面分达标 **或** `quote` 在该被引原句中逐字命中（`ground.quote_supported`）均认可；伪造 `sentenceId` 或错挂他句仍严格判 False。修复后实测 `syncStatus.allUpToDate=true`、`upToDateCount=4/4`。补契约测试。

3. **部分闪卡 `sourceQuote=""` 且 `sourceSentenceId=null`**（`server/pack.py::_extract_ai_cards`）
   - 现象：真实 DashScope 生成的 8 张闪卡中有 3 张只有 `pageNo=3`，`sourceQuote` 为空、`sourceSentenceId` 为 `null`；机械审计证据覆盖率仅 83.33%（15/18）。
   - 根因：旧代码先把非逐字的模型 `quote` 置为 `sent_text`（当 `sid=None` 时 `sent_text=""`），导致下一步 `if not sid and quote:` 永远进不去检索分支，随后又因 `pno` 合法而放行写入空引用卡。
   - 修复：先保留原始 `raw_quote` 并拼接答案/问题在全课真实句中检索最相关原句（词面分阈值＋逐字命中加权）；绑定句后强制 `sourceQuote` 为该句逐字原文（或逐字摘录），页面级兜底取页面标题与要点文本，绝不写空串。
   - 修复后实测（连续两轮）：**8/8 张闪卡全部绑定真实 `sourceSentenceId` 且 `sourceQuote` 逐字出自该句；机械审计 `totalItems=18, citedItems=18, evidenceCoverageRate=1.0, errors=0`**（仅有 1~2 条词面弱关联 `warning` 如实披露，说明模型某条表述与原句词面重合较少但绑定原句真实存在，不虚报为 error）。补契约测试。

4. **登录用户本人无法提交自己课时的自动随堂自测（403 `QUIZ_FORBIDDEN`）**（`server/learning.py`、`server/assessment_lib.py`）
   - 现象：注册登录用户在 `/brief` 拿到 `autoQuiz` 后提交答案，服务端返回 `403 QUIZ_FORBIDDEN：无权提交其他账号的测验`。
   - 根因：课内自动自测由系统统一生成，归属默认公共用户 `DEMO_USER_ID`（`u_local`），提交接口却按「谁创建 quiz 谁才能提交」校验；同时 `_ensure_auto_quiz` 用「课时最早的 practice 测验」做查询/删除对象，还可能误删用户手动创建的自测。
   - 修复：新增 `_is_shared_auto_quiz` 区分系统共享模板与用户私有测验；登录用户提交共享自动自测时为其物化（或复用）带 `meta.sharedFrom` 的个人副本，成绩、错题、掌握度与改判只归属该用户；查询成绩接口自动解析到该用户的个人副本（未作答返回 404 而非 403）；`_ensure_auto_quiz` 只匹配共享模板、绝不删改用户手动 quiz；用户手动 quiz 对其他账号依然严格 403。补契约测试。

5. **学伴问答偶发 `502 AI_FAILED`：模型把 `answer` 返回为字符串数组**（`server/ai.py`）
   - 现象：真实学伴问答中，模型返回了内容正确、引用真实（`s_70/s_60/s_22`）的回答，但接口 502：`dashscope chat 输出不符合约定: {"answer": ["常见误区是…", "误将…", "忽视…"], ...}`。
   - 根因：当学生问「易错点/有哪些注意点」时，`qwen-plus` 偶发把 `answer` 输出为字符串列表而非单个字符串，旧解析只接受 `str`。
   - 修复：`answer` 为列表时过滤字符串项并拼接为多行要点（加 `• ` 前缀），随后照常走 `ground.entity_violations` 实体过滤与引用相关性过滤；同时对 `citations` 增加 `isinstance(c, str)` 防护，避免模型混入对象元素时 `c in valid_ids` 抛 unhashable `TypeError`。补契约测试。

6. **前端「掌握概率」标题在 UI 美化时被改文案导致 E2E 失败**（`web/js/assessment.js`）
   - 将卡片主标题恢复为契约/测试锁定的「掌握概率」，副标题补充「（由做题历史驱动，达标线 75%）」，复测 E2E 通过。

### 7.3 验收脚本自身的口径修正（与产品缺陷严格区分）

以下属于脚本最初假设与真实接口契约不一致，修正的是测试脚本而非放宽产品约束：

- 知识点三级分类 `subcategory` 需传系统合法枚举（如 `"测试基础"`），脚本初稿自造 `"静态测试"` 被接口正确拒绝为 `ASSESSMENT_BAD_CLASSIFICATION`——证明分类校验在正常工作。
- `mode='due'` 在当天到期题已被前序步骤全部复习完后返回 `422 NO_DUE_QUESTIONS`（正常业务空态）；脚本改为先新造一道到期错题再测到期队列。
- `POST /lessons/{id}/quizzes` 按契约要求 `sentenceIds` 或 `explanationId` 至少提供一个；脚本改用 `/brief` 返回的 `autoQuiz`（自带真实 `sentenceId` 绑定）模拟学生故意答错来验证错题溯源，更贴近真实使用路径。
- 闪卡含 `……` 省略号的分段摘录不能整串子串匹配；脚本改为按省略号拆段后逐段核对「是否逐字出现在该卡自己的 `sourceSentenceId` 原句内」，规则与后端 `ground.quote_supported` 一致且更严格（校验归属到具体句而非全课任意位置）。

## 8. 在线真链路关键性能与质量测量（本机隔离环境实测）

| 场景 | 实测耗时 | 关键实测指标 |
|---|---|---|
| 视频链：两级云协同 OCR（`sample_video.mp4` + `consentCloud=true`） | 18.1 ~ 20.13 s（三轮实测区间） | `ocrProvider=dashscope-vl`；`twoStage={enabled:true, inputFrames:2, canonicalPages:2, vlCalled:2}`；`visualPages=2`；`nonTeachingGaps` 数组存在；`alignmentMeta` 完整 |
| 视频链：未授权云隐私保护（`consentCloud=false`） | 10.1 s | `ocrProvider=local-rapidocr`，`twoStageEnabled=false`（纯本地单阶段识别，零画面外传），`visualPages=2` |
| 真实 12 分钟音频云端 ASR＋课件对齐（719.956s 音频） | **12.06 ~ 16.07 s**（多轮实测区间，最快 RTF ≈ 0.017） | 转写 **85 句**；对齐状态分布 `{gap: 76, forward: 9}`——3 页测试课件只覆盖课堂部分内容，**76 句非课件片段如实标 `gap` 不强凑页码**（P2 生效的直接证据）；首句 ASR 原文「那下个内容啊叫做罗比达法则。」（如实记录 ASR 同音字「罗/洛」，系统支持纠错与词表学习） |
| 同源学习包首次四件套生成（速览＋自测＋逐页讲解＋闪卡，真 qwen-plus） | 约 109 ~ 113 s（后台自动产出并行触发后首次拉取同步耗时） | 四件套 `provider=dashscope`、`syncStatus.allUpToDate=true`（4/4）；自测 3 题；闪卡 8 张全部带真实逐字 `sourceQuote` |
| 机械审计（真云产物，修复后） | < 0.2 s（纯本地规则） | `totalItems=18, citedItems=18, evidenceCoverageRate=1.0, errors=0`，warnings 为 1~2 条词面弱关联提示；CLI 正样本 exit 0、篡改负样本 exit 2 且检出 error |
| P6a 客观题本地判分 | 单批 < 0.25 s | 单选答错/多选少选/多选全对/填空精确匹配全部 `gradingMode='deterministic', aiJudged=false`，错题星级保持 5 不变；非精确填空 `"语句覆盖准则"` 走真实云端 `ai-semantic` 判对（约 1.3~1.5 s），人工改判幂等 |
| P6b 掌握度推进与到期队列 | 单批 0.18 ~ 0.25 s | 掌握概率序列 `0.34 → 0.589 → 0.788`，状态 `learning → learning → mastered`，首次答对不毕业，`stars` 不变；到期队列正常返回 |
| P6c 举一反三题库轨 / AI 轨 | 题库轨 < 0.05 s（零 AI）；AI 轨 **14.6 ~ 17.0 s** | 题库轨 3 题全部 `verified=true` 且非源题、`aiCount=0`；AI 轨生成 2 个变式全部 `verifyStatus='cross-checked'`，确认第 1 题晋升题库（可立即练习）、拒绝第 2 题删除草稿 |
| 受控导入与 A/B 平行卷 | 各 < 0.15 s | 未确认题练习返回 422；确认后 200 且不泄露 `answerIndex`；A/B 卷 `overlapCount=0`、总分 100、学生卷答案隐藏、学生版/答案解析版分离打印；模拟作答得分 **89.2/100**，错题回流错题本 1 道（`origin='paper'`） |
| 学伴持久化、笔记沉淀与错题溯源（修复后） | 15.64s | 两轮真实云问答非空且 `historyPersisted=true`；`save-note` 含 `Q1：`；私有发布幂等且其他账号 403/404；错题 `/source` 返回 `hasSource=true` 与含 `seekMs=` 的回跳链接；复盘笔记幂等 |

## 9. 隐私、匿名与安全合规检查

- 账号与密钥：所有 DashScope 密钥只从服务端 `.env` 读取；`.env`、`*.env`、`server/data/`、`tools/fixtures/*.wav`、`tools/fixtures/bench/*`（除公开投放说明 `README.md`）均已被 `.gitignore` 排除。
- 本次上传 GitHub 的快照在导出后执行**UTF-8 与 UTF-16LE 双编码字节扫描**：检查作者真实姓名、学校名称及变体、本机个人用户路径（`C:\Users\...`）、API Key/Token 前缀（`sk-`、`ghp_`、`github_pat_`）均要求 **0 命中**，且快照内不存在 `.env`、SQLite 数据库与评测音频。
- 仓库提交作者统一使用匿名身份 `ClassLens Team <classlens-team@users.noreply.github.com>`。
- 根目录新增标准 MIT `LICENSE` 文件（版权持有人 `ClassLens Team`）。

## 10. 复现指南（开发与验收环境备注）

常规环境直接用仓库根目录创建的虚拟环境 `.venv\Scripts\python`（见 `README.md`）。若在某些托管运行时中 `.venv\Scripts\python.exe` 因重定向/缺少标准库路径无法独立启动，可用宿主 Python 解释器并将项目 `.venv\Lib\site-packages` 与项目根目录加入 `PYTHONPATH`，同时把 `TEMP/TMP/TMPDIR` 指向项目内可写目录（例如 `<项目根目录>\.tmp\pytest-temp`），并设置 `PYTHONUTF8=1`。示例：

```powershell
# 变量按本机实际路径设置（切勿把个人路径提交到仓库）
$env:PYTHONPATH = "<项目根目录>\.venv\Lib\site-packages;<项目根目录>"
$env:PYTHONUTF8 = "1"
python -m pytest tests\contract -q
```

运行在线 13 项验收前，请另起一个独立端口后端（避免与默认 8000 上正在运行的旧实例混用），用 `CLASSLENS_DATA_DIR` 指向独立临时数据目录，并显式设置 `ASR_PROVIDER=cloud`、`AI_PROVIDER=dashscope`、`OCR_PROVIDER=dashscope-vl`、`TWO_STAGE_OCR=1`（`server/config.py` 的 `load_dotenv()` 不覆盖进程级已存在环境变量，因此进程显式环境变量优先生效）。
