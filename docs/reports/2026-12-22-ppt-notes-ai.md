# PPT 生成辅助 ＋「课件页 · 笔记要点」改造报告（2026-12-22）

- 分支：`feat/real-ocr-silent-1222`（更新 MR #16）
- 主题：「AI 赋能教育」——AI 自动化产出每一页的**知识点＋讲解＋讲解要点**，课时页、PPT 预览、导出的 `.pptx`（含演讲者备注）、导出的 Markdown 共用同一份 AI 逐页笔记。
- 用户确认的方案：真模型（DashScope qwen-plus）为主，mock/规则模板兜底且如实标注；PPT 白底学术简洁＋课镜蓝点缀、左图右讲解；不伪造、不编造。

## 一、问题（改造前）

1. **PPT 只有图，没有「讲什么」**：预览卡与 `.pptx` 只有画面帧＋OCR 碎片；没有知识点标题、没有讲解、没有要点；`.pptx` 也没有演讲者备注。用户无法知道「这页图和哪个知识点对应」。
2. **「课件页 · 笔记要点」不可用**：
   - 页卡里的「PPT · 第 N 页」是灰色渐变占位（假缩略图），没有真实画面帧；
   - 页头是长原始标题（含 OCR 噪声），要点是 OCR 碎行，没有讲解；
   - OCR 原文整段铺在卡片里，长标题/浮层溢出，窄栏（300px）适配差；
   - 置信 badge 不可点、缩略图不可点（点了无响应），部分元素没有交互意义；
   - 静音录屏课时 `sentences=0`，Markdown 导出只写「没有转写句，暂无可导出的笔记内容」。

## 二、改动

### 2.1 后端（P0）

| 文件 | 改动 |
|---|---|
| `server/study_notes.py`（新增） | `clean_ocr_lines` 清洗 OCR 噪声（菜单栏/版本号/路径/窗口标题/跨页重复行）；`build_payload` 组装每页素材（OCR 行→要点→原句）；`rule_note` 确定性规则模板；`ensure_notes` 按 `AI_PROVIDER` 调 `ai.page_notes`（DashScope qwen-plus，超时 120s、max_tokens 4000），失败回退规则模板且 provider 标 `rule-fallback`；按 job_id 缓存到 `lesson_study_notes`；每课时一把锁防并发重复调模型 |
| `server/storage.py` | 新增表 `lesson_study_notes(lesson_id PK, job_id, provider, notes_json, generated_at)` |
| `server/ai.py` | `BaseAI/MockAI/DashscopeAI.page_notes(lesson)`：返回 `{pageNo, knowledgePoint(≤14 字), explanation(2~3 句≤130 字), keyPoints[3 条≤26 字], source}`；system 要求忽略菜单栏/快捷键/版本号/路径噪声，同窗口标题不同页按内容区分知识点，无文字页写「画面 N」并给回看建议；校验后至少 1 条有效否则 `AIError` |
| `server/learning.py` | `auto_produce` 在 brief→quiz 之后自动 `study_notes.ensure_notes`（best-effort）；新增 `GET /api/v1/lessons/{lessonId}/study-notes` |
| `server/deck.py` | `_visual_chapters/_transcript_chapters` 接入 `notes_map`（标题优先 `knowledgePoint`）；`assemble_slides`：封面=headline＋「N 个知识点 · N 张画面帧 · 时长 · 模式」＋「依据：画面 OCR＋转写＋AI 提炼（真实模型/演示口径模板）」；目录按知识点去重合并页码；每页带 `knowledgePoint/explanation/timeLabel/ocrText`；`_slide_notes_text` 生成演讲者备注（【讲解】【要点】【课堂原句】/【画面 OCR 依据】）；`build_pptx` 重写：16:9，封面色带、目录/内容页蓝色 accent bar，内容页**左图（7.3in）右讲解（4.85in：讲解＋讲解要点＋脚注：来源/画面时间/OCR 置信度）**；`run_deck` 生成前调用 `ensure_notes` 并读 `lesson_briefs` |
| `docs/contract/openapi.yaml` | 新增 `/study-notes` path、`StudyNote`/`StudyNotes` schema；`DeckSlide` 增 `knowledgePoint/explanation/timeLabel` 可选字段 |
| `tests/contract/` | `test_ai_copilot.py` +3（study-notes schema/幂等、OCR 去噪与全覆盖、错误路径）；`test_video_deck.py` +2（deck slides 知识点/讲解/pptx notes、静音视频 study-notes 与 deck）→ 契约 **82 passed** |

### 2.2 前端（P1/P2）

- `web/js/api.js`：`ruleNotesFromResult` / `offlineStudyNotes` / `getStudyNotes(lessonId)`（GET study-notes，timeout 150s；offline/404/405/501 回退离线模板）；离线 deck 大纲改为带 `knowledgePoint/explanation/timeLabel`、目录按知识点、结尾回顾。
- `web/js/lesson.js`：
  - 页卡改为「页头（第 N 页 · 幻灯/板书 · 知识点短标题）→ 置信按钮（点击展开/收起说明）→ 真实画面帧缩略图（按钮，点开大图）→ 时间 → 置信微条 → AI 讲解 → 讲解要点（ol）→ 原句要点（带 cite-chip 回听，保留可回溯证据）→ 折叠「画面原文（OCR）」`details`」；
  - 新增 `#page-lightbox` 画面大图弹层：大图＋知识点＋时间/类型/OCR 置信（低置信说明）＋讲解＋要点＋OCR 原文 `<pre>`＋有音频时「▶ 跳到本页起点」；点遮罩 / 关闭按钮 / Esc 关闭；
  - `loadStudyNotes()`：进入课时先显示「AI 提炼中…」，返回后按 provider 显示「AI 提炼 / 演示口径 / 规则兜底」徽章并重渲页卡；
  - `buildMarkdown`：每页输出知识点、讲解、讲解要点、画面帧时间；静音录屏（0 转写句但有页卡）不再只写「没内容」，而是导出 OCR＋AI 逐页笔记；空课仍保持原提示。
- `web/js/deck.js`：预览卡改版（知识点标题 2 行截断＋时间标签＋讲解 `.deck-expl`＋「讲解要点」＋标签行（画面帧·非可编辑原 PPT / OCR 置信度）＋`details` 折叠 OCR＋保留 `.deck-note` 原句与 `.low-conf`）；「全部画面帧」卡收敛为横向紧凑条（保留 `#visual-pages-card`、`.visual-frame-card`、`.low-conf` 与徽章文案）。
- `web/css/style.css`：新增第 15 节（页卡/缩略图按钮/置信按钮/讲解/要点/OCR details/lightbox/deck 预览卡 320px/画面帧横滑条）＋三档响应式；全部引用 token，无直写 hex（对比度检查 FAIL=0）。
- `web/lesson.html`：页卡卡头加 `#pages-notes-badge`，提示文案改为「每页：知识点＋AI 讲解＋3 条要点。点缩略图看大图与画面原文；有音频副本时点页头回跳该页起点。」

## 三、验证

| 项 | 结果 |
|---|---|
| 契约测试（mock 四环境变量） | **82 passed**（基线 77 → 82） |
| 离线 e2e（Playwright，含 video-deck / online / jumpback / export-markdown） | **13 passed / 2 skipped**（与基线一致） |
| 选择器兼容 `tools/redesign_compat_check.mjs` | **119/119 PASS** |
| 对比度 `tools/contrast_grid.py` | **FAIL = 0** |
| 真链路 real05（用户静音录屏 319s，DashScope） | job done 69.2s；`ocrProvider=dashscope-vl`；`sentences=0`；`visualPages=15`；`pages=15`；brief `provider=dashscope`；**study-notes `provider=dashscope`，15 条，全部 source=ocr**；deck fusion（consentCloud=true）18 页（封面＋目录＋15 画面页＋小结），3.0s |
| `.pptx` 实开（python-pptx） | 18 页、16:9（13.33×7.5in）；第 3 页：PICTURE x=0.5 w=7.3 / 「讲解」x=8.05 w=4.85 / 「讲解要点」y=3.15 / 脚注 y=6.98；每张内容页（#3–#17）均有 `pics=1`＋「讲解」＋「讲解要点」＋speaker notes（如 #5 notes 314 字、【讲解】【要点】齐全）；第 1 页封面色带；第 2 页目录 accent bar |
| 页面 UI 验证（real05，8090 静态站＋8000 新后端） | notes 徽章「AI 提炼 · provider-badge real」；15 页卡 / 15 缩略图（naturalWidth>0 全加载）/ 15 讲解 / 15 要点块 / 15 OCR 折叠；置信按钮点击展开→再点收起 ✓；缩略图→lightbox（大图已加载、含「画面原文」「置信度说明」）→ Esc 关闭 ✓ → 重开点遮罩关闭 ✓；OCR details 可展开 ✓ |
| 响应式 | 1440 / 900 / 390 三档 `overflowX = 0`；390 切「课件页」列页卡正常显示（无横向溢出） |
| 离线 mock 口径 | 课时页徽章「演示口径」、3 页卡均有讲解/要点；deck 预览 7 页、3 条讲解、15 条 `.deck-note`、`.low-conf=0`（离线无低置信帧） |

### 截图（`docs/reports/real-ocr-shots/`）

- `real05-1440.png`：真链路课时页 1440（页卡真帧＋知识点＋讲解＋要点）
- `real05-900.png`、`real05-390.png`、`real05-390-pages.png`：900 / 390 响应式（390 为切到课件页列后的页卡）
- `real05-lightbox-1440.png`：画面大图 lightbox（大图＋时间/类型/置信＋讲解＋要点＋OCR 原文＋置信说明）
- `deck-preview-offline-1440.png`：离线 mock 口径 deck 预览（知识点标题＋讲解＋讲解要点＋原句）

## 四、诚实限制

1. **deck 大纲 provider=mock**：本机 `.env` 只配了 `AI_PROVIDER=dashscope / OCR_PROVIDER=dashscope-vl`，未配 `OUTLINE_PROVIDER`，因此 deck 的 `provider` 仍按既定契约显示 `mock`（演示口径徽章），fusion 画面页的章节/讲解内容来自 `study-notes`（`provider=dashscope` 真模型）。未擅自改 `.env`。
2. 真链路 15 条 study-notes 全部 `source=ocr`（录屏静音、无转写句）；PPT 内画面帧「非可编辑原 PPT」，讲解为 AI 依据 OCR 清洗文本提炼，不是原 PPT 作者讲稿。
3. 少数知识点名因 ≤14 字被截断带省略号（如 `WorkBuddy智能辅助…`、`web_submit_da…`）；OCR 原文在「画面原文」里保留原始噪声（已明确标注「可能含界面噪声」），清洗只用于 AI 输入。
4. 离线 / mock 口径的规则模板在真实 OCR 噪声上质量一般（预期内，真模型才是主路径）；低置信说明基于 OCR 自评置信（<0.6 标黄）。
5. `tools/smoke_video_deck.py` 在本机 8000 真环境（`ASR_PROVIDER=cloud`＋无声夹具 `sample_video.mp4`）下第 #12 条 `sentences from ASR` 失败——夹具无语音、云端 ASR 返回 0 句，与本次改动无关（mock 环境/有声素材不受影响），如实记录。

## 五、v3 UI 重构（同日跟进用户反馈）：课件页·笔记要点 → 横向缩略图轨＋单页详情（master-detail）

### 问题
用户截图反馈：15 页课件在 300px 窄列里**竖着叠成几千像素**，往下翻不完、读起来很难受；静音视频课时左侧「转写句」列空占 1fr 宽度。

### 改动（`web/js/lesson.js` renderPages 重写 ＋ `web/css/style.css` 第 16 节）
- **布局加宽**：`body.lesson-page` 容器 max-width 1200 → 1440；`.lesson-grid` 桌面改为 `0.78fr / 1.55fr / 300px`（课件页列 ~695px）。
- **静音/无转写句课时**：`#lesson-grid.no-sentences` 隐藏空的「转写句」列（含移动端 col-tab），课件页列占满 ~1044px；移动端自动切到「课件页」视图。
- **横向缩略图轨（学 PPT 幻灯片浏览 / 学习平台选页条）**：`#pages-list > .pages-rail`，`overflow-x:auto`＋scroll-snap，每个 `.page-card`＝16:9 真帧缩略图＋页码＋知识点（一行截断）；低置信标黄角标；无帧音频课件用「页码＋知识点」知识卡占位（不再灰占位）；选中态 `.now` 蓝框。
- **单页详情面板**（`#page-detail`，一次只显示当前选中页）：左＝大画面帧按钮（点击开 lightbox，带时间角标/⤢看大图）＋类型/时间/置信按钮（点开说明）/有回翻＋动作按钮（▶跳到本页起点、看大图与画面原文）；右＝`P{no}`＋知识点大标题（18px）＋「AI 讲解」＋「讲解要点」＋「原句要点（cite-chip 可点回听）」＋折叠 OCR＋「老师原话」。
- **切页交互**：工具条「共 N 页 · 当前第 x / N 页」＋「‹ 上一页 / 下一页 ›」；点缩略图即切换（有音频时同步 seek）；缩略图聚焦时 ← → 键切换；选中卡横向居中滚动；音频播放时 `highlightPage` 自动跟随当前页并同步详情。
- **兼容 e2e**：`.page-card` 数量仍 = `R.pages.length`、`.page-card[data-page-no=N] .page-head` 可点（有音频 seek）、`.page-card[data-page-no=N] .badge-back` 仍在选页卡上、默认选中第一页时 `.cite-chip` 可见；`#visual-pages-card` 不变。

### 验证（v3）
- 离线 e2e：**13 passed / 2 skipped**（与基线一致）；兼容 **119/119 PASS**；对比度 **FAIL = 0**。
- real05 真链路（1440）：15 个 `.page-card` 在横向轨（scrollWidth 2096 / clientWidth 1018）；详情首屏＝大图＋讲解＋3 条要点；`#pages-col` 整卡高度 **984px**（改造前 15 张竖卡 ≈ 1 万 px）；`#lesson-grid` class=`no-sentences`，转写句 tab 隐藏。
- 交互实测：点第 2 页 → 详情 kp 切为「WorkBuddy智能辅助…」；下一页 → 第 3 页（计数同步）；上一页 → 回第 2 页；键盘 →/← 切页 ✓；详情置信按钮点开/收起 ✓；大图 lightbox 打开/Esc 关闭 ✓。
- 响应式：1200 / 900 / 390 三档 `overflowX = 0`；1200 详情两栏（347/384px）、900 单栏、390 单栏（缩略图轨 3 张可见）。
- 离线 mock 课（有转写句，1440）：三列 349 / 694 / 300px；点 P3 →「洛必达法则」、上一页回 P2；详情内 3 个 `.cite-chip` 可见、`.badge-back` 可见；无 pageerror。
- 截图：`docs/reports/real-ocr-shots/v3-real05-1440-pages.png`、`v3-real05-1440-full.png`、`v3-real05-1200-pages.png`、`v3-real05-900-pages.png`、`v3-real05-390-pages.png`、`v3-offline-1440-pages.png`。
## 六、首页「最近学习」改造 v2（实时更新 · 按日期分组 · 一次一块 · 可分开处理）

用户反馈：首页最近学习一次铺了十几张卡（本机测试课全堆在一起），希望实时更新（新建学习就更新）、一次只展示一块、可按日期细分并分开处理。

### 改动
- **实时更新**（`web/js/index.js` `startRecentLive` / `renderRecent`）：每 8 秒轮询 `GET /api/v1/lessons`（`document.hidden` 时跳过）；`visibilitychange` / `window focus` 切回页面立即检查；`api.js metaUpsert` 写入 `localStorage['classlens.lessonsPing']`，其他标签页新建课时（上传/任务完成）时 `storage` 事件即时同步；右上角「● 实时更新 · HH:MM:SS」指示器＋「↻ 刷新」手动按钮（有 toast 反馈）。数据签名不变不重绘；发现新课时 toast 提示「最近学习已更新：新增 N 节（标题）」，若新课时属于今天则自动切到今天分组，并联动 `renderHero / renderHome / renderCourses / renderLeaderboard`。序号 token 防竞态（过期响应丢弃）。
- **按日期分组**：日期 tabs（`#recent-tabs`，`.recent-tab` + 节数角标）：「今天 12-22」「昨天 12-21」「12-15 周二」；默认选中今天（无今天则选最新一组）；只有一个日期组时隐藏 tabs。
- **一次只展示一块**：当前日期组内按列宽分块（`recentBlockSize`：按 `#lesson-list` 实际列数、列宽 220px 起，1–3 张/块，桌面＝一行 3 张），组头显示「今天 · 12月22日 周二 · 共 N 节 · 显示第 a–b 节」，超出用「‹ 上一块 / 第 x / y 块 / 下一块 ›」翻页（每块单独记页码）。
- **分开处理（仅本机隐藏，不删后端数据）**：每张卡右上角「✕」单卡移出；组头「移出本组」整组移出；底部「已从最近学习移出 N 节（仅本机隐藏，不删后端数据）＋ 恢复显示」；全部移出时显示空态提示（同样可恢复）。隐藏名单存 `localStorage['classlens.hiddenRecent']`，`storage` 事件跨标签页同步。
- **保留 e2e 选择器**：`#lesson-list .recent-card[data-lesson-id]`（现为 div 容器，内含 `a.recent-card-link`）、`.recent-badge`（演示/本机）、`.recent-progress`、`.recent-progress-fill`、`.recent-title/.recent-meta/.recent-progress-label` 不变。
- 样式：`style.css` 第 17 节（token only，无直写 hex）；`.recent-grid` 改为 `repeat(auto-fill, minmax(min(220px,100%), 1fr))` 与 JS 分块列数对齐；移动端 1 张/块。

### 验证
- 在线真后端 1440：3 个日期组「今天 12-22 24 / 昨天 12-21 13 / 12-15 周二 16」；今天组 24 节分 8 块，首块 3 张（real05 / smoke 视频课 / 604）单行；下一块 → 第 2/8 块（real04 / real03 / real02）；切昨天组 → 13 节 5 块；单卡移出 → 组内 23 节、底部「已从最近学习移出 1 节」；恢复显示 → 复原；移出本组 13 节 → 自动切回今天组、底部计数 13；恢复 → 复原；手动刷新 → 指示器「已刷新 · HH:MM:SS」＋toast「最近学习已刷新」。
- 离线 390 手机：tabs「12-18 周五 1 / 12-15 周二 1」，1 张/块，`overflowX=0`。
- 离线实时轮询：调用 `CLApi.metaUpsert` 模拟新建课时（不手动刷新）→ ≤8s 自动出现「今天 12-22」新 tab 并选中、卡片为新增课时、toast「最近学习已更新：新增 1 节（实时新增 · 软件测试课）」。
- 回归：离线 e2e **13 passed / 2 skipped**；兼容 **119/119 PASS**；对比度 **FAIL = 0**；无 pageerror。
- 截图：`docs/reports/real-ocr-shots/recent-v2-online-1440-today.png`、`recent-v2-online-1440-block2.png`、`recent-v2-online-1440-day2.png`、`recent-v2-online-1440-hidden.png`、`recent-v2-online-1440-group-hidden.png`、`recent-v2-offline-390.png`、`recent-v2-offline-1440-live-added.png`。

## 七、PPT 深度讲解＋画面质检＋视觉重做（同日第三轮，用户确认方案）

用户确认的三项改造：① 杜绝无关截屏进入 PPT/课时页；② 讲解/讲解要点升级为 AI 深度讲解；③ 参考 `ppt-master` 的 workshop-teaching 风格重做 PPT 视觉，并同步课时页「课件页·笔记要点」UI 与 Markdown 导出。

### 7.1 改造 1：画面质检 + 主内容裁切（`server/frame_filter.py` 新增）

- `server/config.py`：新增 `FRAME_RELEVANCE_MIN=0.55`、`FRAME_MIN_MS=1200`。
- `server/ai.py`：`DashscopeVLOCR` OCR prompt 增加教学相关性/分类/`mainBBox`（主内容区域），明确要求排除任务切换器、聊天窗口、浏览器标签/地址栏/工具栏/侧栏、输入框、任务栏；返回非 JSON 时首次重试一次；`MockOCR` 返回教学元数据保证 mock 不过滤。
- `server/frame_filter.py`（新建）：`normalize_bbox` / `heuristic_unrelated` / `assess_keep` / `semantic_duplicate` / `crop_frame` / `filter_frames` / `_retime`。低于 1.2s 的瞬态画面（任务切换、弹窗闪现）合并到相邻帧并剔除；`mainBBox` 裁切主内容区域，原图备份 `vp_NN_orig.png`，丢弃帧文件删除。
- `server/pipeline.py`：OCR 后调用 `filter_frames`；`visualPages` 增加可选 `relevance/category/cropped`；`result.frameFilter={provider,total,kept,droppedCount,dropped,cropped,fallback}`；课时页副标题显示「画面质检过滤 N 张无关画面」。

### 7.2 改造 2：AI 深度讲解（`server/study_notes.py` v2 + `server/ai.py`）

- 数据结构：`NOTES_VERSION=v2`，`EXPL_MAX=460`、`DEEP_MAX=260`、`KP_MAX=24`、`KEYPOINT_MAX=46`、`PITFALL_MAX=60`。
- 四段式讲解：`① 概念 ② 原理 ③ 用法 ④ 易错`，每页还有 4–5 条完整要点（≤46 字）、`deepDive` 知识扩展（120–220 字）、1–2 条 `pitfalls` 易错提醒。
- 真模型：`DashscopeAI.page_notes` 强化 system prompt（概念定义/原理/通用用法/知识扩展可调动学科与工程知识库，画面 OCR 为事实锚点，不编造具体数字或虚构命令），每批 5 页并发、`max_tokens=7000`、timeout 180s；`_chat_json` 对 `finish_reason=length` 报错；`_clean` 先清洗字面量 `\n`，讲解上限放宽到 1200 交给 `study_notes._clip_expl` 收口。
- 规整：`_fmt_expl` 兼容模型把 ①②③④ 写在同一行/输出字面量 `\n`；`_clip_expl` 超 460 字时按四段均分预算并加 `…`，保证 ④ 易错段不被整段截掉；`_clip_kp` 标题智能截断（不在括号内/英文单词中间硬切）；缓存键 `job_id:v2` 让旧缓存自动失效；dashscope 失败记录 warning 后回退 `rule-fallback`，诚实标注。

### 7.3 改造 3：PPT 视觉重做（`server/deck.py` `build_pptx` 重写）

- 16:9 深墨蓝封面（几何圆环/胶囊 chips：N 个知识点 · N 张教学画面 · 时长 · 模式 / 知识脉络 / 依据脚注）。
- 目录：编号卡片两列（最多 12 条）。
- 内容页：左 7.2" 白色画面卡（等比 fit、时间胶囊、教学主画面·已裁切标记、OCR 置信脚注）＋右 4.75" 白色面板（◆ AI 深度讲解 四段彩色段标 ①②③④、✓ 讲解要点 1–5 自适应字号防溢出、浅蓝知识扩展卡；无 deepDive 时展示橙色易错提醒卡）。要点区按中英文显示宽度估算行数，自动选 8.8→8.4→8.0→7.6pt，优先保留全部 5 条。
- 结尾页：深蓝 2×3 知识清单卡＋复习建议。
- speaker notes 增加【知识扩展】【易错提醒】并取 5 条要点；中文字体通过 lxml `a:ea` 设置 Microsoft YaHei；`split_sections` 兼容模型单行 ①②③④。
- 前端同步：`web/js/lesson.js`（`buildExplEl` 彩色段标、`buildNoteExtras` 知识扩展/易错、lightbox 同步、导出 Markdown 增加知识扩展/易错）；`web/js/deck.js`（预览卡四段讲解/知识扩展/易错/结尾卡/页码/裁切徽章）；`web/js/api.js` 离线模板升级；`web/css/style.css` 第 18 节；`web/lesson.html` 副标题文案更新为「四段式 AI 深度讲解（概念/原理/用法/易错）＋5 条要点＋知识扩展」。
- 契约同步：`docs/contract/openapi.yaml`（StudyNote required 加 deepDive/pitfalls、keyPoints 4–5、VisualPage 可选 relevance/category/cropped、LessonResult.frameFilter、DeckSlide 新字段）；`tests/contract/test_ai_copilot.py`、`tests/contract/test_video_deck.py` 断言升级。

### 7.4 验证（改造 1/2/3）

| 项 | 结果 |
|---|---|
| 契约测试（mock 四环境变量） | **82 passed** |
| 离线 e2e（Playwright） | **13 passed / 2 skipped** |
| 选择器兼容 | **119/119 PASS** |
| 对比度 | **FAIL = 0** |
| 真链路 real08（用户静音录屏 319.3s，DashScope qwen-plus + qwen3-vl-plus） | 上传/转写/切帧/OCR 72.2s done；`frameFilter: total=15, kept=7, droppedCount=8, cropped=7, fallback=false`；丢弃 vp_02/vp_04/vp_11/vp_14（Windows 任务视图）、vp_12（开发日志/CI）、vp_07/vp_08/vp_13（瞬态 <1.2s）；保留 7 页全部裁切；study-notes `provider=dashscope` 7 条，讲解 432–460 字、4 行 ①②③④ 完整、5 条要点、知识扩展 190–260 字、易错 2 条；PPTX 10 页（封面+目录+7 内容页+小结） |
| `.pptx` 实开（WPS COM 导出 PDF/PNG 像素级目检） | 10 页 16:9；封面/目录/内容页/小结均按新视觉渲染；内容页 7 页均 `pics=1`、含四段讲解/5 条要点/知识扩展/页码/时间胶囊；重点目检第 3/5/7/9 页：无要点与知识卡重叠，无标题溢出，第 7 页重裁后去掉任务栏/桌面只保留两个教学对话框；`real08_deck.pptx` 1,188,591 字节 |
| 前端 UI（real08，1440/900/390） | 7 页卡横向轨；详情四段彩色段标（①蓝 ②绿 ③橙 ④红）、5 条要点、1 个知识扩展卡、1 个易错卡；lightbox 大图加载、含四段/要点/知识扩展/易错/OCR；deck 预览 10 页、7 讲解、28 段标、7 知识扩展、7 易错、1 结尾卡、7 图、4 chips；置信按钮/lightbox Esc/弹层 Esc 关闭 ✓；三档 `overflowX=0` |
| 截图 | `docs/reports/real-ocr-shots/r8-page-1440.png`、`r8-deck-preview-1440.png`、`r8-lightbox-1440.png`、`r8-page-390.png`、`r8-top-1440.png`、`r8-deck-modal-1440.png`；PPTX 导出图 `.tmp/real08_slides/slide_01..10.png`、`.tmp/real08_slides/real08_deck.pdf` |

### 7.5 诚实限制

1. **deck 大纲 provider 仍为 mock**（`.env` 未配 `OUTLINE_PROVIDER`）；PPT 的标题/结构由 mock outline 组织，但每页知识点/讲解/要点/知识扩展/易错来自 `study-notes`（`provider=dashscope` 真模型），PPTX 中 `provider=mock`，封面依据脚注标注「画面 OCR + AI 提炼（真实模型）」。
2. 语义画面过滤/裁切依赖 qwen3-vl-plus 的 `mainBBox`：real08 已剔除 8 张无关/瞬态帧并裁切全部 7 页；但第 3 页（WorkBuddy 文档截图）与第 9 页仍残留源窗口自带的共享屏幕提示条/底部输入栏等边缘 UI，属于源视频画面内容，不是新混入的无关截屏；后续可继续收紧裁边规则。
3. 无 PowerPoint/LibreOffice，PPTX 像素级验证使用本机 WPS COM（`KWPP.Application`）打开并导出 PDF/PNG；未在 Microsoft PowerPoint 实开。
4. 模型偶发在四段内用省略号（如 real08 第 3 页 ④ 尾「如userSession...」），已在 prompt 增加「每段写完整句子，段内不要用省略号截断」，需新生成时生效。
5. 真链路验证使用本机 DashScope 账号，产生少量模型调用；未修改 `.env` 与用户数据。
