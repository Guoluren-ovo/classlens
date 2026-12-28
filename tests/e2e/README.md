# 课镜 ClassLens · e2e 测试（Playwright）

三个关键流＋导出扩展流，**默认全部运行在离线演示模式**（`helpers.js` 在每个页面加载前注入
`localStorage.classlens.forceOffline='1'`），不依赖 8000 后端，可重复、可离线运行。
页面会显式出现"离线演示模式"横幅，测试同时断言该横幅存在（诚实标注也是验收点）。
另有 `online.spec.js`（在线全链路，真后端集成证据），**默认 skip**，仅当
`CLASSLENS_ONLINE=1` 时运行，见下文"在线模式"。

## 运行前提

1. Node.js ≥ 18。
2. 安装依赖与浏览器（本目录）：
   ```powershell
   npm i -D @playwright/test
   npx playwright install chromium
   ```
3. 静态服务由 `playwright.config.js` 的 `webServer` 自动拉起（端口 8080，复用已有服务）：
   解释器优先 `CLASSLENS_PYTHON`；未设置时自动探测当前用户目录下 DSH bundled python，找不到退回 PATH 的 `python`；
   换机器时用环境变量覆盖：`$env:CLASSLENS_PYTHON = "C:\path\to\python.exe"`。
   也可手动先起服务等价命令（见 `../../web/README.md`）。
   **端口冲突**：本机 Steam 的 CEF 调试占用 8080，运行前设置 `$env:CLASSLENS_PORT = "8090"`（或其他空闲端口）；
   不设置则默认 8080。
4. 音频 fixture 自愈：`tools/fixtures/*.wav` 按"音频不入库"口径被 `.gitignore` 排除，全新 clone / CI 检出
   没有 `sample_audio.wav`。e2e 加载时（`helpers.ensureSampleAudio`）若缺失，会按 `tools/make_fixtures.py`
   同参（60s / 16kHz / 单声道 PCM16 静音，1,920,044 字节）自动生成——`video-deck.spec.js` 与
   `online.spec.js`（mock 分支）均调用，无需手工准备，也不会产生 git 脏文件（仍被忽略）。
   `tts_speech.wav`（真语音，cloud/funasr 在线模式用）属真实素材不入库，需自备。

## 运行

```powershell
npx playwright test            # 全部
npx playwright test flow-correction-curve.spec.js   # 单文件
npx playwright test --headed   # 有头观察
```

## 在线模式（真后端集成，provider-aware，默认 skip）

前提：后端已常驻（默认 `http://127.0.0.1:8000`，`/healthz` 可探活；测试不重启不杀后端），
fixtures 就绪：`tools/fixtures/sample_audio.wav`（60s 16kHz 静音）、
`tools/fixtures/tts_speech.wav`（约 28s 真语音）与
`tools/fixtures/sample_slides.pptx`（3 页中文；如缺失用服务端 venv 重新生成：
`classlens\.venv\Scripts\python.exe tools\fixtures\make_slides_pptx.py`）。

```powershell
# workdir = classlens/
$env:CLASSLENS_ONLINE='1'; $env:CLASSLENS_PORT='8090'; pnpm e2e
# 只跑在线：pnpm exec playwright test --config tests/e2e/playwright.config.js online.spec.js
```

- 不设 `CLASSLENS_ONLINE=1` 时：7 条离线 spec 照常运行（13 用例：ai-copilot 2 + flow 6 + learning-loop 2 + video-deck 3），在线门控 2 条显示 skipped。
- 在线 spec 用裸 `@playwright/test`（不走 helpers 的 forceOffline 注入），
  页面（8090）直接跨域调后端 API；末尾断言无 CORS 报错且所有 API 响应带
  `access-control-allow-origin: *`，并把证据 JSON（含 `asrProvider` 字段）以
  `ONLINE_E2E_EVIDENCE` 前缀打到 stdout。
- **`CLASSLENS_API_BASE`** 覆盖后端地址（默认 `http://127.0.0.1:8000`；兼容旧变量
  `CLASSLENS_API_ORIGIN`，BASE 优先）。spec 用 `addInitScript` 预置
  `localStorage['classlens.apiBase']`（api.js 的 baseURL 键），保证页面与断言同源。
- **provider 以运行时 `GET /healthz` 的 `asrProvider` 为准**（不看 .env；后端重启中
  最多等 60s）。fixture 与断言按 provider 分支：

| provider | 音频 fixture | 断言口径 |
|---|---|---|
| `mock` | `sample_audio.wav`（60s 静音） | 严格：durationMs=60000、15 句/3 页、低置信恰 1 句（s_8）、s_14 回翻挂第 2 页、s_15 gap、拓展段 digression+board；疑点锚 atMs=30000 |
| `cloud` / `funasr` | `tts_speech.wav`（约 28s 真语音） | 放宽：sentences>=1、pages>=1、durationMs>0；低置信/拓展/回翻存在与否都合法，有则校验徽章与数据一致；疑点锚 atMs=min(30000, durationMs-2000)，映射 sentenceId 必须非 null |

  静音 fixture 在 cloud 下合法返回 done＋空句（no_valid_speech），不能用来验全链路，故 cloud 必须用真语音。
- 回跳：点第一个 `startMs>0` 的页头（没有则第 1 页），`currentTime` 与目标误差 <=0.35s；
  音频源=本地 IndexedDB 副本（blob:），服务端音频 ephemeral 即焚不影响回跳。
- 纠错目标=低置信首句否则首句；断言 `applied>=1` 且 `wordlistUpdated=true`；刷新恢复断言两 provider 相同。
- mock provider 会把样例转写时间轴按真实音频时长缩放（60s/1230s≈0.0488），
  句/页时间戳都落在 60s 内；真对齐的挂页/低置信句号与离线手工 mock 不同
  （在线低置信句是 s_8，s_14 回翻挂第 2 页），spec 断言从真实结果动态取值。

### 临时 mock 实例（不碰常驻 8000）

常驻后端是 cloud 时，可用隔离实例验证 mock 分支（本机执行策略禁 unsigned ps1，用 Python 启动器）：

```powershell
# 后台起临时实例（独立数据目录，跑完关闭）
classlens\.venv\Scripts\python.exe classlens\tools\start_backend.py --port 8002 --provider mock --data-dir server/data-e2e-mock
# 另开终端：
$env:CLASSLENS_ONLINE='1'; $env:CLASSLENS_API_BASE='http://127.0.0.1:8002'; $env:CLASSLENS_PORT='8090'; pnpm e2e
```

## 视频→PPT / 语音要点 PPT（video-deck.spec.js）

契约 v0.4.0-draft 的辅助能力（独立［生成 PPT］按钮，不侵入笔记主链）。离线 3 用例走
`helpers.js` 的 forceOffline，由 `api.js` 的 local/offline 分支确定性 mock：
`video2lesson` job（约 9.8s，画面帧 3 张）、`createDeck/getDeck/listDecks`（deck 约 4s done，
帧图为内联 SVG data URL，离线可渲染）。fixtures：`tools/fixtures/sample_video.mp4`（12s 3 画面）、
`tools/fixtures/sample_audio.wav`（60s 静音，audio-only 用例）。

- 诚实徽章：mock provider 预览挂"演示口径"横幅；还原页卡挂"画面帧·非可编辑原 PPT"；
  `ocrConfidence<0.6` 标黄；fusion 无画面帧诚实降级（`degraded-no-visual`）。
- 错误态：409 `NO_RESULT` 提示先完成转写；422 `NO_VISUAL_SLIDES` 诚实空态并引导改选语音要点；
  502 显示 code 不假成功。离线勾选 consent 仍 mock（不调用云端，诚实标注）。
- 在线门控用例用裸 `@playwright/test`，仅 `CLASSLENS_ONLINE=1` 才跑（照 `online.spec.js` 惯例），
  真链路动态断言（不硬编码后端帧数/页数）：上传 `sample_video.mp4`→video2lesson done→
  `visualPages>=2` 且 `kinds⊆{slide,board}`、低置信页标黄徽章、帧端点 `image/png`＋PNG magic、
  `sentences>=10`→模态 fusion done→`slideCount>=4`、badges 含 `mock-outline`/`mock-ocr`、
  notes 带 `atMs`→pptx 下载 200＋`PK` magic→`GET /lessons/{id}/decks` >=1→
  新建音频课时选 visual-recover→422 `NO_VISUAL_SLIDES` 诚实空态→改 keypoints 成功（无帧图）。
  provider 以运行时 `/healthz` 为准：mock 严格断言低置信页存在，cloud 放宽为有则校验结构。
- **并发隔离**：lead 可能同时跑门，运行务必 `--output=test-results-video-deck` 隔离产物；
  勿重启/勿杀常驻 8000（后端）与 8090（webServer）。新 spec 全量运行等 lead "go"（backend 就绪）。

## AI 无处不在 v1（ai-copilot.spec.js，离线 2 用例）

覆盖 2026-12-22 新增的 5 个 AI 功能前端（离线演示口径走 `api.js` 的 offline 分支，不依赖 8000）：

- 用例 1「首页 AI 学情简报 → 课时 AI 速览 / 问答学伴 / 资源推荐理由」：首页 `#ai-home-brief`
  可见＋`.provider-badge` 文案「演示口径」类 `mock`＋正文/要点≥2＋点 `#ai-home-next-btn` 跳课时页；
  课时页 `#ai-brief-card` 可见（徽章/headline 含「洛必达」/要点≥1/关键词 chip≥1/原句 chip 点击跳句/
  `#ai-next-btn[data-action=quiz]` 文案「开始自测」）；点关键词 chip → `#loop-resources .resource-reason`
  含「推荐理由」且既有 `.resource-title a[target=_blank]`/`.resource-source` 不破坏；`#ai-chat-card`
  发问「洛必达法则使用前要确认什么？」→ 助手气泡 `.ai-answer` 含「原句」＋`.ai-cite-chip[data-sid]`
  点击定位 `.sent[data-sid]`＋followups≥1。
- 用例 2「AI 速览 → 随堂自测 → 提示阶梯 3 级不泄答案 → 下一步自适应」：从 `#ai-next-btn` 打开
  `#quiz-modal`（`h3`=随堂练习，3 题）→ 全部故意答错 → `#quiz-score`「得分 0 / 3」、`.quiz-analysis` 仍有 3 条、
  `.hint-btn` 3 个 → 第 1 题逐级点：L1/L2 `.hint-step[data-level]` 可见且**不含正确选项原文**、
  `data-hint` 2→3、按钮文案「第 2 级/第 3 级」；L3 `.hint-reveal` 含正确选项与解析片段、按钮 disabled；
  关闭模态后速览卡静默刷新 → `#ai-next-btn` 变「重做自测」。

## 覆盖点

| spec | 流程 | 关键断言 |
|---|---|---|
| `ai-copilot.spec.js` | ⑥ AI 无处不在 v1（离线 2 用例，不依赖 8000） | 首页 AI 学情简报（演示口径徽章/要点/建议按钮跳课时）→ 课时页 AI 速览卡（headline/要点原句 chip/关键词→资源推荐理由/下一步）+ AI 学伴问答（带原句出处 chip 跳句＋followup）；AI 速览 → 随堂自测 3 题全答错 → 提示阶梯 L1 审题/L2 排除项均不泄答案、L3 给答案＋解析 → 下一步自适应「重做自测」 |
| `flow-import-align-jumpback.spec.js` | ① 导入→对齐→双栏回跳 | 离线横幅；导入 1320s 静音 WAV（helpers 现做，覆盖 mock 最大时间戳 1230s）；review 先存 IndexedDB；上传→任务轮询→done（离线模拟约 5.4s）；双栏 15 句/3 页/1 低置信标黄；gap/回翻徽章；对齐覆盖率 93.3%；音频源=本机副本；点句 s_9 → `audio.currentTime>740s` 且该句高亮 |
| `flow-doubt-anchor.spec.js` | ② 疑点锚→课后清单 | 演示音频进入录音态（无麦克风降级路径）；"这里没听懂"记锚 atMs>0；上传后清单出现 mk_01（时间/备注/最近句映射）；回跳 currentTime≈atMs/1000；"已弄懂"→resolved、未解决数归零。第二用例：样例课时 mk_01/mk_02 状态、无本地副本时诚实禁用回跳+导入入口、已弄懂与可信度报告联动 |
| `flow-correction-curve.spec.js` | ③ 纠错→曲线 | 初始曲线 4 会话、样例课时纠错数 0、趋势下降；对低置信句 s_9 改文本→保存→"已纠错"徽章；`correctionsPer100` 由 0 → ≈6.7（1/15×100）；刷新后纠错持久（本机存储） |
| `flow-export-markdown.spec.js` | ③＋ 导出 Markdown（离线扩展，2 用例） | 先纠错 s_9 再点「导出笔记」→捕获 download，文件名 `crs_math2026-笔记.md`；内容断言：页分节标题（第 2/3/4 页）、`[mm:ss]` 时间戳（03:58/12:21/18:20/19:10）、纠错后文本＋✏️（原转写文本不得出现）、⚠️低置信 0.55、↩回翻、❓疑点、未对齐片段、拓展/板书节（关联句 s_15）、❓没听懂清单（mk_01@12:25 未解决＋备注、mk_02 已弄懂）、离线演示诚实标注、尾部署名；刷新后再导出仍含本机纠错。第二用例：拦截 mock 返回空结果→仅头部＋"暂无可导出的笔记内容"，无页分节/清单，不报错 |
| `video-deck.spec.js` | ⑤ 视频→PPT / 语音要点 PPT（离线 3 用例＋在线门控真链路 1 用例） | ①上传 `sample_video.mp4`→video2lesson job done（离线~9.8s）→done-summary 含"视频画面帧 3 张"→lesson 页画面帧参考卡（3 帧/1 低置信）→［生成 PPT］模态 fusion 默认→预览 slide>=3（visual/board layout）＋帧图 naturalWidth>0＋notes `[mm:ss]`＋下载 href 含 `/pptx`＋演示口径/画面帧·非可编辑原 PPT/低置信徽章＋mock 横幅（未勾 consent）；②audio-only 选 visual-recover→422 NO_VISUAL_SLIDES 诚实空态＋引导改选→keypoints 成功（无帧图）；③样例课时未勾 consent→演示口径徽章＋mock 横幅＋无画面降级徽章，勾选后离线仍诚实 mock。在线门控裸 `@playwright/test`，仅 `CLASSLENS_ONLINE=1` 才跑：video2lesson→visualPages>=2/kinds⊆{slide,board}/低置信标黄/帧 PNG/sentences>=10→deck fusion done slideCount>=4＋mock-outline/mock-ocr＋notes atMs→pptx 200+PK→decks 列表>=1→音频课时 visual-recover 422 空态→改 keypoints 成功（动态断言，不硬编码帧数/页数） |
| `online.spec.js`（CLASSLENS_ONLINE=1） | ④ 在线全链路（真后端，provider-aware） | healthz 定 provider→按分支选 fixture→真 POST /uploads×2 + POST /jobs(202)→真轮询 GET /jobs 至 done；mock 严格断言（60000ms/15 句/3 页/s_8 低置信/s_14 回翻/s_15 gap/拓展段），cloud 放宽（>=1 句/>=1 页/durationMs>0，有则校验结构）；ephemeral 即焚但本地 IndexedDB 副本可回跳（误差<=0.35s、blob: 源）；POST /marks→mk_01 映射 sentenceId 非 null；PATCH /corrections applied>=1、wordlistUpdated=true；刷新后 GET /lessons/{id}/result 恢复纠错/疑点/页数；CORS：全部 API 调用 ACAO=*、零 CORS 报错（证据含 asrProvider） |

## 说明

- 浏览器安装与运行由集成者负责；本目录只交付 spec/配置/工具文件。
- 在线模式联调见 `online.spec.js`（默认 skip，`CLASSLENS_ONLINE=1` 启用）；离线 7 条 spec 不受影响。
- 每个用例独立浏览器上下文，localStorage/IndexedDB 互不污染；`workers: 1` 保证时序稳定。
