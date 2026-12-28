# 测评中心独立页 + 错题本（0~5 星）+ 题库优先 AI 搜题 改造报告（2026-12-22）

- 分支：`feat/real-ocr-silent-1222`（更新 MR #18）
- 主题：「AI 赋能教育」——把首页底部旧「评测 · 测验历史」迁出为独立「测评中心」，形成 **AI 智能组卷 → 判分自动收录错题 → 0~5 星重要度管理 → 重做 / 查资源 / AI 讲解 → 题库标准答案优先的 AI 搜题（含截图 OCR）** 的学习闭环。
- 用户确认方案：独立测评 UI（对标资源库 v2）；三 Tab「测评中心 / 错题本 / AI 搜题」；错题本支持自动收集与手动录入、0～5 星重要度、掌握状态、联动资源库查资料；AI 搜题以已校验题库标准答案优先，评测集准确率 100%，题库外不胡编；两份 docx 解析为扩充题库与测试素材。

## 一、题库扩充（真实 docx 导入，无编造）

| 来源文档 | 题量 | 校验口径 |
|---|---:|---|
| `D:\QQ\软件工程核心知识点2026 (1).docx`（文档自带答案） | **188**（100 单选 + 60 判断 + 20 简答 + 8 综合） | 全部 `verified=true, verifiedBy="source-answer"` |
| `D:\QQ\软件质量保证与测试复习题汇总.docx`（原文档只有题目、没有答案） | **84**（30 单选 + 20 判断 + 18 填空 + 10 简答 + 6 解答题） | 全部 `verified=false, verifiedBy="pending"`，**不进入自动判分，不冒充标准答案**，仅作待校验搜题参考 / 拒答素材 |
| **合计** | **272 题**（无重复） | 软件工程 148 / 软件测试 124；单选题 130、判断题 80、填空题 18、简答题 30、综合题 14 |

- 种子：`server/question_bank_seed.json`（272 题）；前端离线副本：`web/mock/question_bank.json`；解析脚本：`tools/import_question_bank.py`。
- 口径细分：已校验 188 = **已校验客观题（单选/判断）160** + **已校验开放题（简答/综合，参考答案）28**；待校验 84。
- 评测集：`tools/eval_question_search.py` → `.tmp/eval_question_search_report.json`：**标准答案校验 752/752 = 100%**、题库外拒绝率 100%、idMismatch 0、failures 0。

## 二、后端改动

| 文件 | 改动 |
|---|---|
| `server/assessment_lib.py`（新增，约 940 行） | 题库种子自动同步 SQLite `question_bank`；`overview/stats/facets/history`；创建练习 `create_practice`（mode=`bank` 只抽 verified objective，count 1..20；mode=`wrong` 支持 `wrongIds` 或默认待复习客观题；脱敏返回，不下发答案；无题 422 `NO_QUESTIONS`/`NO_WRONG_QUESTIONS`）；`sync_quiz_result` 判分后同步错题（答错 upsert 累加 wrong_count/status review，答对把已有错题置 mastered，回填 `perQuestion[].wrongId`；非题库默认分类 `软件测试/测试基础`）；错题 CRUD、`wrong_resources`/`question_resources` 调 `resource_lib.match_public_resources`；确定性搜题 `search_question`（exact / containment / sequence+bigram；阈值 direct 0.82、ambiguous 0.55、gap 0.025；返回 verified/reference/unverified/ambiguous/not_found；**低置信 <0.55 统一 not_found 直拒，不展示容易误导的低分候选**；AI 讲解缓存 `question_explanations`，调用失败回退 Mock 并标 `rule-fallback`） |
| `server/assessment.py`（新增） | 8 条路由：`GET /api/v1/assessment/overview`、`POST /assessment/practice`、`GET/POST /assessment/wrong-questions`、`GET/PATCH/DELETE /assessment/wrong-questions/{wrongId}`、`GET /assessment/wrong-questions/{wrongId}/resources`、`GET /assessment/questions/{questionId}/resources`、`POST /assessment/search`、`POST /assessment/ocr`（仅 dashscope-vl/dashscope 真调 OCR；mock 返回 `available:false`，不伪造） |
| `server/storage.py` | 新增 `question_bank`、`wrong_questions`、`question_explanations` 表 |
| `server/ai.py` | 新增 `explain_question`（Mock / DashScope；只做讲解不覆盖标准答案） |
| `server/app.py` | 挂载 assessment router |
| `server/learning.py` | `submit_answers` 补充 perQuestion 快照并同步错题（随堂测验答错也能自动进错题本） |
| `docs/contract/openapi.yaml` | 升级 `0.6.0-draft`：新增 assessment 8 条路径及 schemas |
| `tests/contract/test_assessment.py`（新增） | 7 个用例，覆盖题库/组卷/错题/星级/掌握/资源/搜题/OCR，另补低置信题库外 not_found 断言；全套契约测试 **94 passed** |

## 三、前端改动

- `web/assessment.html`（新增独立页）：`CLTopbar.init('assessment')`；Hero（标题 / 题库口径 chips / 4 统计：题库总量、已校验、累计正确率、错题总数 / 开始测评、AI 搜题、录入错题）；三 Tab「测评中心 / 错题本 / AI 搜题」。
  - 测评中心：AI 智能组卷（二级分类 / 三级知识点 / 难度 / 题型 / 题量 5 个筛选 + 开始测评 / 重置）、动态答题卡、判分结果（得分环、逐题对错高亮、我的/正确答案、原解析、来源、每题「📚 查资料」/ 去错题本）、最近测评记录；侧栏题库知识地图（分类/知识点点击带入筛选）与错题学习闭环。
  - 错题本：统计（待复习 / 已掌握 / 错题总数）、手动录入、重做待复习、搜索 + 状态/星级/分类 chips、0~5 星按钮、查看解析 / 重做 / 查资料 / AI 搜题讲解 / 标记掌握 / 删除；空态含开始测评/录入错题。
  - AI 搜题：题干输入 + 3 个示例 chip（已校验单选、已校验参考答案简答、待校验题）+ 上传截图 OCR + 清空；结果按 verified/reference/unverified/ambiguous/not_found 诚实展示；已校验题高亮正确选项与标准答案盒；AI 讲解与关键要点；相关公共资源与关键词重搜；加入错题本；候选确认；题库外明确「无法确认」。
  - 弹窗：手动录入错题（单选/判断/简答/填空/综合动态表单 + 校验）、相关资源弹窗（错题/题目知识点匹配理由 + 去资源库搜索）。
- `web/js/assessment.js`（新增，约 1400 行）：全部交互逻辑；支持 hash `#wrong`/`#search`；防竞态（资源弹窗 seq、错题列表 seq）；切 Tab 自动滚动到内容区（`scroll-margin-top: 76px`，移动端不再停留在 Hero）；弹窗聚焦改为同步避免输入竞态；全部状态/错误提示。
- `web/js/api.js`：新增测评在线/离线层（离线读 `mock/question_bank.json`、错题存 `localStorage classlens.off.assessment.wrong`、离线组卷/判分/错题同步/资源匹配/搜题规则讲解、离线 OCR 明确返回不可用）；`submitAnswers` 离线补齐 perQuestion 快照并同步错题；修复离线搜题低置信 <0.55 返回 `not_found`（不展示低分误导候选）。
- `web/css/style.css`：新增第 21 节 `.asm-*` 样式（约 760 行；亮/暗 token、Hero、统计卡、三 Tab、两栏 sticky 侧栏、五列表单、知识地图、答题/判分/历史、错题卡/星级/详情、搜题状态卡/答案盒/AI 块/相关资源、弹窗与表单、1024/900/640 响应式、reduced-motion）。
- 导航迁移：`web/js/topbar.js` 顶栏/底部导航「评测」→「测评」指向 `assessment.html`；`web/index.html` 移除旧 `#assessment` 卡片（含 `#quiz-accuracy` / `#quiz-history`）；`web/js/index.js` 移除旧 `renderQuizHistory` 渲染；`tests/e2e/learning-loop.spec.js` 同步导航文案。
- 修复：原示例 chip「简答 · 参考答案」误指向待校验题（`什么是软件测试？…`）→ 改为真正已校验开放题 `qb_sweng_short_003`（瀑布模型四问）；确保参考例题与徽标口径一致。

## 四、验证

| 项 | 结果 |
|---|---|
| 契约测试（`pytest tests/contract -q`，mock） | **94 passed, 3 warnings**（含新增 7 条 assessment 用例） |
| 搜题评测 `tools/eval_question_search.py` | **752/752 标准答案检查一致 = 100%**；outOfBankRejectionRate 100%；failures 0 |
| 离线浏览器搜题全量评测（另写一次性脚本遍历 272 题） | 已校验客观 **160/160** 标准答案与 seed 一致；已校验开放 **28/28** 参考答案一致；待校验 **84/84** 返回 `unverified` 且无标准答案；题库外 **6/6** 拒答且不编造（`.tmp/eval_offline_search_report.json`） |
| 新增测评 e2e（`tests/e2e/assessment.spec.js`） | **2 passed**：导航迁入/三 Tab/概览/组卷全错提交/自动收录 3 题/5 星/筛选/看解析/查资料弹窗/标记掌握/删除/手动录入+校验；搜题 verified/reference/unverified/题库外含学科词拒答/加入错题本/空输入/离线 OCR 诚实不可用 |
| 全量离线 e2e（Playwright） | **18 passed, 2 skipped**（2 skipped 为原有在线 gated 用例）；最后改动后复跑 assessment + learning-loop 4 passed |
| 选择器兼容 `tools/redesign_compat_check.mjs` | **119/119 PASS** |
| 对比度 `tools/contrast_grid.py` | **FAIL = 0** |
| 真实链路（8090 静态站 + 8000 新后端 PID 38808 + DashScope） | 浏览器在线：顶栏「在线 · 后端已连接」；概览 272/188；搜题 `螺旋模型…` → `status-verified`，标准答案 `B．强调风险分析`，AI 讲解徽标 **DashScope 真模型**（约 124 字详解 + 4 个关键要点）；上传题目截图 OCR → **DashScope 视觉模型**识别完整题干选项并自动填入 → 再搜题命中 `qb_sweng_single_008`；在线组卷 3 题判分 1/3，答错 2 题自动收录错题本；错题「查资料」弹窗正常（空态诚实提示 + 跳资源库链接）；测试后已清理产生的 2 条错题，页面零 JS 错误（`.tmp/online_assessment_check_report.json`） |
| 真实链路直调后端（`.tmp/real_assessment_report.json`） | verified/reference/unverified 均返回 `explanationProvider=dashscope`；题库外含学科词 `请论述量子纠缠对软件测试的影响。` 修复后返回 `not_found`（candidates 空、无答案无讲解）；OCR 置信度 1.0，识别文本与原题一致 |
| 响应式/暗色截图 | 1440 亮/暗、900、390（中心/错题/搜题）无横向溢出；见 `docs/reports/assessment-v1-shots/` |

### 截图（`docs/reports/assessment-v1-shots/`）

- `v-1440-center.png`：1440 测评中心（Hero + 三 Tab + AI 智能组卷 + 知识地图）
- `v-1440-wrong.png`：1440 错题本（3 条示例错题、0~5 星、筛选、操作按钮）
- `v-1440-search.png`、`v-1440-search-unverified.png`：离线已校验标准答案 / 待校验诚实提示
- `v-1440-center-quiz.png`：答题中状态
- `online-1440-search-dashscope.png`：在线 DashScope 真模型讲解
- `dark-1440-center.png`、`dark-1440-wrong.png`：暗色
- `mid-900-center.png`：900 宽度
- `mobile-390-center.png`、`mobile-390-wrong.png`、`mobile-390-search.png`：390 移动端

## 五、诚实口径与已知边界

1. **100% 准确率口径**：限定为「已校验题库及评测集上标准答案与 seed 一致」（后端评测 752/752，离线全量 160/160）；**题库外不承诺、不猜测、不编造**。第二份 docx 的 84 题原文档无答案，标 `pending/unverified`，只给 AI 参考解析，不计入标准答案准确率、不进入自动判分。
2. **AI 能力标注**：在线接后端时搜题讲解由 DashScope 真模型生成并标 `DashScope 真模型`；离线/后端不可达时使用本地规则讲解并明确标 `离线规则讲解（未调用真模型）`，不伪造真模型结果；OCR 仅在线 `dashscope-vl` 可用，离线明确不可用。
3. **错题 ↔ 资源库**：按三级知识点/标签匹配公共资源池（当前 72 条种子资源）；软件工程类冷门知识点可能暂无直接匹配，弹窗保留空态说明与「去资源库搜索」入口，不伪造资源。
4. **单用户演示**：沿用项目现状无账号鉴权；在线错题/测验历史存服务端 SQLite，离线存本机 localStorage，两端不自动同步。
5. **在线真链路测试数据**：本地后端库中保留了此前若干次演示测评历史（累计正确率因此非零），本轮在线测试新增的错题已清理（`wrongTotal=0`）。