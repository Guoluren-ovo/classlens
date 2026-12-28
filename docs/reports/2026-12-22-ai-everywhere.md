# 课镜 ClassLens ·「AI 无处不在」v1 落地报告（2026-12-22）

> 主题对齐：把「AI 赋能教育」从一句口号做成 **AI 自动化 → AI 引导用户 → AI 满足用户 → AI 常态化** 的完整证据链。
> 诚实铁律不破：`mock` 一律标「演示口径」，`dashscope` 一律标「真实AI」，两种口径同契约、可切换、不伪装。

## 1. 一句话结论

本轮把 5 个 AI 功能（**自动产出 → 问答学伴 → 首页 AI 简报 → 提示阶梯 → 资源推荐理由**）同时落到后端、契约与前端：
mock 口径下 74 契约 + 15 e2e（含新增 2 条 AI 离线用例）+ 28 smoke + 119 选择器兼容全绿；
dashscope（qwen-plus）口径下 5 个功能端到端实测 PASS，真实浏览器实拍见 `docs/reports/ai-everywhere-shots/`。

## 2. 四个「AI 化」对应的功能（评委视角）

| 主题要求 | 落点 | 用户体感 |
|---|---|---|
| **AI 自动化** | 课时任务 `done` 后 `pipeline` 自动调 `auto_produce()` → 生成 **AI 速览**（headline＋要点＋关键词）＋ **3 题随堂自测**；课时页首次打开若尚无计划，前端静默 `POST /plan` 生成学习清单（零点击） | 课一上完，速览/自测/计划已在，不用点任何按钮 |
| **AI 引导用户** | ① 课时页「AI 速览」卡底部 **下一步建议**（开始自测/重做自测/生成计划/查看计划/去提问，由真实作答与计划状态推导，答完自测自动刷新）② 首页 **AI 学情简报**的建议按钮（上传/复习课时/去计划/去自测/看资源） | AI 永远告诉你「现在该干什么」 |
| **AI 满足用户** | ① 右侧 **AI 学伴**：只依据本课转写＋课件作答，回答带 **原句出处 chip**（点击跳句回听）＋追问建议，多轮带 history ② 答错题后的 **提示阶梯**：L1 审题方向 → L2 排除一个错误项 → L3 答案＋解析（L1/L2 服务端保证不泄答案）③ 资源卡 **推荐理由** | 有问题直接问，答错先给台阶而不是直接给答案 |
| **AI 常态化** | 首页每次刷新都有新简报；每个课时页都有速览卡与学伴；每道错题都能求提示；每次找资源都有理由；provider 徽章（演示口径/真实AI）常驻可见 | AI 不是某个按钮，而是每个页面的一部分 |

## 3. 交付清单

### 3.1 契约（`docs/contract/openapi.yaml`）

新增 5 个路径（tags `ai` / `resources`）＋ 13 个 schema（共 30 paths / 57 schemas）：

| 方法与路径 | 作用 |
|---|---|
| `GET /api/v1/lessons/{lessonId}/brief` | AI 速览＋随堂自测＋计划＋下一步建议（无记录时按需生成并落库，幂等） |
| `POST /api/v1/lessons/{lessonId}/chat` | 问答学伴：`{question, history?}` → `{answer, citations, citationDetails, followups, provider}` |
| `POST /api/v1/quizzes/{quizId}/hint` | 提示阶梯：`{questionId, level 1..3}` → `{level, revealAnswer, text, provider}` |
| `POST /api/v1/resources/recommend` | 资源推荐：`{keywords, major?, grade?, limit?}` → 池内匹配＋每条 `reason` |
| `GET /api/v1/home/brief` | 首页 AI 学情简报：`{headline, points, suggestion{text,label,action,lessonId}, provider}` |

`BriefPoint / BriefNextAction / LessonBrief / LessonChatRequest / CitationDetail / LessonChatResponse /
QuizHintRequest / QuizHint / ResourceRecommendRequest / RecommendedResource / ResourceRecommendation /
HomeSuggestion / HomeBrief`（`autoQuiz` 为可选 `$ref`：出题失败时缺省不返回 null；`HomeSuggestion.action ∈ upload|lesson|plan|quiz|resources`）。

### 3.2 后端

- `server/ai.py`：`BaseAI` 增 5 个抽象方法；`MockAI`（确定性抽取/模板，hint L1/L2 assert 不泄答案）与
  `DashscopeAI`（qwen-plus，JSON 输出校验，`citations/sentenceId` 过滤到合法 id）各自实现；
  辅助函数 `_clip / _lesson_sentences / _lesson_keywords / _best_sentences`。
  - **不泄答案双保险**：dashscope `hint` 在 level<3 时**不把正确答案发进 prompt**，且返回文本包含正确选项原文（≥3 字）直接抛 `AIError` → 路由 502。
  - 关键词 prompt 要求「2~6 字常用术语、不要生造长组合词」（实测把「可导与连续」改成了「导数/连续性/洛必达法则」，资源命中率明显提升）。
- `server/storage.py`：新表 `lesson_briefs(lesson_id PK, provider, brief_json, auto_quiz_id, generated_at)`。
- `server/learning.py`：新增 `_lesson_ctx / _weak_points / _ensure_auto_quiz / auto_produce / _brief_next_action / _home_payload` 与 5 个端点；`_plan_candidates` 无解释关键词时回退用 brief 关键词（自动计划也带资源项）。
- `server/pipeline.py`：`run_job`（音频）与 `run_video_job`（视频）在 `done` 落库之后调用 `auto_produce(lesson_id)`（best-effort，失败只记日志，不影响 done）。
- **关键决策**：`auto_produce` 只自动产出「速览＋自测」，**不自动建计划**——既有契约测试要求 done 后 `GET /plan` 仍 404、`planProgress=null`；计划由前端在 `brief.planId === null` 时静默 `POST /plan`（每页面加载一次），既保住 62 旧契约又实现零点击。

### 3.3 前端

- `web/js/ai.js`（新，挂 `window.CLAi`）：
  - 课时页 `#ai-brief-card`：标题「🤖 AI 速览」＋ provider 徽章＋生成时间＋headline＋要点（`.ai-cite-chip[data-sid]` 点跳句）＋关键词 chip（点按关键词找资源）＋下一步按钮 `#ai-next-btn[data-action]`（quiz→开自测弹窗 / plan→滚动或静默建计划 / chat→聚焦学伴输入框）；
  - 右侧 `#ai-chat-card`「💬 AI 学伴」：欢迎语、快捷提问（用 brief 关键词生成）、多轮 `chatHistory`（最近 6 条）、typing 气泡、回答引用 chip（带 `mm:ss`）、followups 可点；
  - `decorateQuizResult`：**答错题**在 `.quiz-question` 内挂「💡 求提示」按钮 → 逐级调用 hint 接口渲染 `.hint-step[data-level]`（L3 带 `.hint-reveal`），按钮文案随级更新至 disabled；若答的是自动随堂自测则静默刷新速览卡「下一步」（答错 → 「重做自测」）；
  - `renderHomeBrief`：首页 `#ai-home-brief`（headline、要点、建议按钮按 action 跳课时页/资源区/录课页）。
- `web/js/api.js`：`getLessonBrief / askLessonAI / getQuizHint / recommendResources / getHomeBrief` 在线走 HTTP，离线走确定性本地模拟（`offlineAutoQuiz / offlineBrief / offlineChat / offlineHint / offlineReason / offlineHomeBrief`），超时 30~40s。
- `web/js/loop.js`：`loadResources` 改走 `recommendResources`（502 时诚实回退纯列表并 toast），资源卡追加 `.resource-reason`；**关键词命中 0 时**给诚实空态「资源池暂无与「X」直接匹配的资源」＋「查看全部资源」一键回退全池；渲染完判分后调 `CLAi.decorateQuizResult`；暴露 `window.CLLoop`。
- `web/lesson.html` / `web/index.html` / `web/js/index.js` / `web/js/lesson.js`：挂载容器、脚本顺序（首页 `ai.js` 必须早于 `index.js`）、`refreshAll` 调 `renderHomeBrief`、`window.CLLesson.showSentence`。
- `web/css/style.css` 第 14 节：仅用既有 token（0 裸 hex / 0 rgba），对比度压测 `FAIL = 0`。

## 4. DashScope 真模型端到端实测（qwen-plus）

环境：仓库根 `.env`（已 gitignore）`AI_PROVIDER=dashscope`＋`ASR_API_KEY=<百炼 key>`；`ASR_PROVIDER=mock`（本轮只切 AI 教学层，录音转写维持演示口径）；8000 后端 `/healthz` → `aiProvider: "dashscope"`。

| 步骤 | 实测 | 证据 |
|---|---|---|
| `GET /lessons/{id}/brief`（新课时，真生成） | **18.4s**（速览＋3 题两次 LLM） | headline「导数连续性与洛必达法则应用要点」；5 条要点全部带原句 id（s_2/s_3/s_5/s_7/s_8）；keywords「导数/连续性/洛必达法则/未定式/等价无穷小」；autoQuiz 3 题（真实题干/4 选项/解析）；二次 GET 0.02s 幂等 |
| `POST /lessons/{id}/chat` 总结类 | 6.96s | 分 4 点作答（可导与连续/洛必达条件/步骤/例题），citations `s_2,s_3,s_5` 与 citationDetails 对齐，followups 3 条 |
| `POST /lessons/{id}/chat` 带 history 追问 | 4.30s | 承接上一轮「第一个重点」展开，citations `s_2,s_3` |
| `POST /lessons/{id}/chat` 无关问题（芜湖天气） | 2.14s | 「课件和课堂转写中没有提到…」`citations: []`（不编造） |
| `POST /quizzes/{id}/hint` L1 / L2 / L3 | 1.61s / 0.90s / 2.01s | L1「题干关键词是…定义…」、L2「不连续的函数不可能可导…」均 `revealAnswer=false` 且**不含正确选项原文**；L3 `revealAnswer=true`「正确选项是 B：可导一定连续，但连续不一定可导…」 |
| `POST /resources/recommend` | 2.20s | keywords「可导与连续/洛必达法则」→ 命中 `res_wiki_lhopital` 带真实推荐理由（零命中时返回空数组，前端有诚实空态＋回退） |
| `GET /home/brief` | 3.23s | 基于真实 stats 生成 headline＋4 条 points＋建议（action 合法、lessonId ∈ recentLessons，服务端校验） |
| 库内证据 | — | `lesson_briefs.provider = dashscope`，`auto_quiz_id = qz_…`（practice） |

真实浏览器（Playwright/Chromium，接 8000=dashscope + 8090 静态）全流程实拍：首页 `真实AI` 徽章简报 → 课时页速览卡 →
学伴提问（3 引用＋3 追问）→ 随堂自测 0/3 → 提示阶梯 L1/L2/L3 → 下一步变「重做自测」→ 关键词「导数」命中 2 条资源带推荐理由。
截图：`docs/reports/ai-everywhere-shots/`（home-ai-brief.png / lesson-ai-brief.png / lesson-ai-chat.png / quiz-hint-ladder.png / loop-resources-reasons.png / lesson-ai-full.png）。

## 5. 踩坑与修复（真模型联调暴露）

1. **SQLite 写锁长事务 → 前端误判离线（已修）**
   症状：真模型下首页加载 ~5s 后横幅翻成「离线演示模式 · 后端不可达（signal is aborted without reason）」，顶栏变离线、画像退回演示同学。
   根因：`/home/brief` 的 `_home_payload → _profile_view → _profile_row` 有 `INSERT OR IGNORE`（写事务），随后在 `with storage.db()` 里调 LLM（4~5s）；SQLite 单写者，其它写请求（`GET /profile` 也会 `INSERT OR IGNORE`）被卡到 busy timeout，浏览器 `request()` 5s 超时中止 → `setMode('offline')` 连锁。`/lessons/{id}/brief` 在事务里连调两次 LLM（~19s）同理。
   修复：**所有 LLM 调用移出数据库事务**——`get_home_brief / get_lesson_brief / lesson_chat / quiz_hint` 改「短事务取快照 → 关库 → 调模型 → 短事务落库」；`_ensure_auto_quiz(lesson_id)` 改为自行管理短事务（含并发生成去重）；`auto_produce` 拆分三段。
   复测：LLM 生成简报 4.2s 期间 `/profile` 17~40ms；brief 生成 19s 期间 `/profile` 14ms；首页 3 次新上下文零离线横幅。
2. **真模型关键词命中 0**：LLM 生成的「可导与连续」不在资源池 tags 里 → 推荐空结果且页面无出路。修复：`loop.js` 空态文案＋「查看全部资源」按钮；`ai.js` toast 按命中数区分；brief prompt 约束关键词用 2~6 字常用术语。
3. **首页标题回落**：`_home_payload` 的 `title` 由 `lesson_id` 改为「未命名课时」，简报不再出现 `les_20261222_897` 这类生硬 id。

## 6. 门禁与验证矩阵（全部本机实跑）

| 门禁 | 命令/口径 | 结果 |
|---|---|---|
| 契约测试 | `pytest tests/contract -q`（mock） | **74 passed**（原 62 ＋ `test_ai_copilot.py` 12） |
| 选择器兼容 | `node tools/redesign_compat_check.mjs` | **119/119 PASS** |
| e2e 离线 | `CLASSLENS_PORT=8093 pnpm e2e` | **13 passed / 2 skipped**（含新增 `ai-copilot.spec.js` 2 条） |
| e2e 在线门控 | 追加 `CLASSLENS_ONLINE=1`（mock 后端） | **15 passed**（+`online.spec.js` 全链路、+`video-deck` 在线真链路） |
| 视频→PPT smoke | `python tools/smoke_video_deck.py` | **SMOKE PASS 28 asserts** |
| 对比度 | `python tools/contrast_grid.py` | **FAIL = 0**；style.css 第 14 节 0 裸 hex / 0 rgba |
| 真模型端到端 | `.tmp/dashscope_ai_probe.py`（dashscope 后端） | **DASHSCOPE_AI_PROBE PASS**（5 功能，耗时见 §4） |
| 真模型 UI 实拍 | `.tmp/live_ai_shots.mjs` | 5 功能全链路通过，截图入 `docs/reports/ai-everywhere-shots/` |

> 注：`.tmp/` 为本地临时脚本/日志（不入库）；真模型探测脚本与截图可复现。

## 7. 运行与开关

```powershell
# 真模型（默认演示态）：仓库根 .env 写 AI_PROVIDER=dashscope + ASR_API_KEY=sk-…（模板见 .env.example）
# mock 演示口径：临时覆盖环境变量即可（load_dotenv 不覆盖已有环境变量）
$env:AI_PROVIDER='mock'; $env:OUTLINE_PROVIDER='mock'
# 页面上的区别只有一处：AI 卡片右上角徽章「真实AI」（绿）↔「演示口径」（灰）
```

- 离线演示（无后端 / 强制离线）：五个功能全部有确定性本地模拟，徽章恒为「演示口径」。
- `OUTLINE_PROVIDER` 默认跟随 `AI_PROVIDER`（PPT 大纲也会走 qwen-plus）；想只让教学 AI 用真模型，可显式 `OUTLINE_PROVIDER=mock`。

## 8. 已知限制 / P1 建议（未做，不夸大）

1. **资源池偏小（14 条）且偏软件工程/高数**：真模型给出的学科化关键词（如「连续性」「等价无穷小」）常命中 0～2 条 → 建议 P1 扩池或接入外部检索；当前已用「诚实空态＋一键回退全池」兜底。
2. **`GET /lessons/{id}/brief` 首次生成约 18s**（速览＋出题两次串行 LLM）：已做幂等缓存，二次 0.02s；P1 可把出题拆为异步或与速览并行。
3. **在线 e2e 尚无「真模型」专属用例**：现有门禁用 mock 保证确定性；真模型验证靠 `.tmp/dashscope_ai_probe.py` 与实拍脚本（未入库）。P1 可加一条 `CLASSLENS_AI_LIVE=1` 门控 spec。
4. **本机运行库 `server/data/classlens.sqlite3` 累积了 39 个测试课时**（e2e/smoke 产物，首页统计/简报会体现）：演示前若想要干净数据，建议备份后重置该库（未擅自清理）。
5. 其他可选项：答对题也可给「换种解法/拓展」入口；学伴流式输出（SSE）；提示阶梯记录进学习报告；README/演示文稿加本报告截图。

## 9. CI 门禁补丁：`sample_audio.wav` 未入库导致 video-deck ② 在 CI ENOENT（12/22 上午）

- **现象**：MR #15 的云效 Flow 合并门（alinux3 容器执行 `ci/ci-linux.sh` → `CLASSLENS_PORT=8090 pnpm e2e`）
  报 `1 failed / 2 skipped / 12 passed`，失败为 `tests/e2e/video-deck.spec.js:101` ② audio-only 用例，耗时仅 283ms。
- **真实报错**（流水线日志）：`Error: ENOENT: no such file or directory, stat '…/tools/fixtures/sample_audio.wav'`，
  位置 `video-deck.spec.js:106` → `page.setInputFiles('#audio-file-input', AUDIO_PATH)`。
- **根因**：`.gitignore` 有 `tools/fixtures/*.wav`（"即焚口径：音频不入库"），`sample_audio.wav`（60s 静音合成素材）
  从未被 git 追踪；本机 Windows 工作区有 12/15 遗留的该文件所以本地 e2e 全绿，CI 全新检出没有它 → 必现。
  属**历史存量缺陷**，与本次 AI 改动无关（MR #14 的 CI 同样会撞上）；`tools/make_fixtures.py`、`tools/smoke_check.py`
  本就有"缺失即生成"约定（smoke_check 缺文件时 `import make_fixtures`），e2e 侧漏了这一步。
- **复现**：`git worktree add .tmp/ci-repro 7b90928`（干净检出）→ 跑 `video-deck.spec.js -g "②"`
  → 与 CI 一字不差的 ENOENT（`…\.tmp\ci-repro\tools\fixtures\sample_audio.wav` @ 106 行）。
- **修复**（同 MR #15 追加提交）：
  1. `tests/e2e/helpers.js` 新增 `ensureSampleAudio()`：缺失时按 `tools/make_fixtures.py` 同参写入
     60s / 16kHz / 单声道 PCM16 静音 WAV（1,920,044 字节，与 make_fixtures 产物一致），返回绝对路径；
  2. `video-deck.spec.js` 用 `const AUDIO_PATH = ensureSampleAudio();`；`online.spec.js` mock 分支同样调用；
  3. `tests/e2e/README.md` 运行前提补第 4 条（自愈说明；`tts_speech.wav` 真语音仍需自备）。
  - 不改 `.gitignore`、不入库音频（守住"音频不入库"口径）；不改 `ci/ci-linux.sh`（自愈对本地与 CI 通用）。
- **验证**：把修复提交套到干净 worktree 上重跑：
  `video-deck.spec.js` → 3 passed / 1 skipped（在线门控）；全量离线 → 13 passed / 2 skipped（与本地口径一致）。
