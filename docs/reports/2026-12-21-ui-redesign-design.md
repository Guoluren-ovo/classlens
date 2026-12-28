# 课镜 UI 重设计 · 设计系统规范 v1（2026-12-21）

> 依据：`2026-12-21-ui-redesign-research.md`（Coursera/Khan/Duolingo/edX/中国大学MOOC/Canvas/Quizlet 等调研）。
> 高保真预览：`classlens/design-preview/index.html`（学习中心＋课时页＋生成PPT模态，三屏合一，亮/暗切换）。
> 实施门：用户批准本规范 ＋ MR#12（视频链）合并后，开 MR#13 改 `web/`；本规范不改任何业务代码。
> **批准记录**：用户于 2026-12-21 18:53 对 8092 预览目视批准（m04157：「可以」）。实施依 m03952「继续不要停直到全部做完」先行落地为 MR#13（stacked 于 MR#12，评审顺序 #12→#13）。

## 0. 品牌方向

**「镜蓝 · 纸白 · 一点暖」**：学术可信（Coursera 式色彩纪律）＋学习温度（Duolingo 式圆角与按压反馈，克制版）＋取证诚实（徽章一等公民，课镜独有）。
- 主色 **镜蓝 Mirror Blue `#2456E6`**（比 Coursera #0056D2 略暖略亮，屏显更活；pressed `#1B43B8`；soft `#E8EEFF`；xsoft `#F4F7FF`）。
- 强调面 **深navy `#0E2A5C`**：只用于 hero 卡/侧栏底/模态头，不做正文色。
- 暖点缀 **琥珀 `#F59E0B`**：streak 火焰、低置信黄底徽章（与警告语义共用一族，色盲友好靠形状＋文字双编码）。
- 语义：成功 `#16A34A`／警告 `#D97706`／危险 `#DC2626`／信息 `#2456E6`；各配 soft 底（`#E9F7EF`/`#FEF3E2`/`#FDECEC`/`#E8EEFF`）。
- 中性五级（亮）：`#101418` 正文 / `#5B6472` 次级 / `#D7DDE6` 发丝线 / `#EEF1F6` 面tint / `#FFFFFF` 画布；页面底 `#F7F8FB`。
- 暗色同架构换面：画布 `#0F1420`、面 `#171E2C`、tint `#1E2635`、发丝 `#2A3345`、正文 `#E8ECF4`、次级 `#9AA5B8`；主色提亮 `#6D8DFF` 仅用于链接/文本（暗底≥4.5:1），**主按钮填充 `#3B63F0`**（白字 4.92:1；`#6D8DFF` 白字仅 3.04 不达标，压测修正）；navy 面 `#12203A`。**暗色不是反色**：层级关系与亮色一致（Khan 原则）。
- 控件边框 `--cl-border-neutral-default`：亮 `#8A94A6`（白底 3.07:1）、暗 `#64708A`（面底 3.38:1）——UI 非文本对比≥3:1；发丝装饰线仍用 subtle 级（豁免）。压测表：docs/reports/contrast-grid.md（tools/contrast_grid.py 生成，44 对全 PASS）。

## 1. Token 架构（Khan Wonder Blocks 简化三层）

命名 `--cl-{layer}-{context}-{intensity}`，layer∈bg/border/fg/shadow；context∈base/instructive/neutral/success/warning/critical/lowconf/knockout/overlay；intensity∈subtle/default/strong（base 仅 bg）。
例：`--cl-bg-instructive-subtle:#E8EEFF`、`--cl-fg-critical-strong:#B91C1C`、`--cl-border-neutral-subtle:#D7DDE6`。
- 组件只许引用语义 token，禁止直写 hex（现状 web/css 的硬编码色全部收编）。
- 对比压测表（正文≥4.5:1、UI≥3:1）随 MR#13 附 `docs/reports/contrast-grid.md`，亮暗各一张。
- 学科/章节识别色对（Duolingo 每技能一对色）：章 chip 用 8 色循环 tint 底＋strong 字：blue/teal/violet/amber/rose/green/cyan/slate。

## 2. 字体 / 字阶 / 间距 / 形状

- 字体族单族：`"Source Sans 3","Noto Sans SC","PingFang SC","Microsoft YaHei",system-ui,sans-serif`（Coursera 单族纪律；中文回退 Noto Sans SC）。数字/时间码用 `font-variant-numeric: tabular-nums`。
- 字阶：display 28/700/-0.28px；h1 24/700；h2 20/600；h3 16/600；body 14/400/1.6；body-strong 14/600；caption 12/400；label 12/600/0.14px 大写感（中文不真大写，用字距）；timecode 12/600 tabular。
- 间距 4 基：4/8/12/16/24/32/48/64（Coursera 8 起跳＋4 微调档）。
- 圆角：卡 16、模态 20、按钮 10、输入 10、chip/徽章/进度 9999、缩略图 12。
- 阴影三级：e1 `0 1px 2px rgba(16,20,24,.06)`；e2 `0 4px 12px rgba(16,20,24,.08)`；e3 `0 12px 32px rgba(16,20,24,.16)`（模态/抽屉）。主按钮底阴影 `0 2px 0 var(--cl-bg-instructive-strong)`（Duolingo 4px 减半）；:active  translateY(1px)＋阴影消失。
- 描边发丝 1px `--cl-border-neutral-subtle`；focus ring 2px `--cl-border-instructive-strong`＋offset 2（键盘可见）。

## 3. 组件清单（MR#13 实现对照）

| 组件 | 规格要点 | 现状文件映射 |
|---|---|---|
| AppShell | 顶栏 56px（logo＋全局搜索＋主题切换＋头像）；左栏 232px 可折叠至 64px（图标＋tooltip）；移动<768px 左栏隐藏→底部 5 tab（学习中心/课件/复习/统计/我的） | web/index.html 骨架重写 |
| StatCard | 数值 28/700 tabular＋caption 标签＋7 日 sparkline（SVG polyline）＋环比 chip | 学习中心新增 |
| ProgressRing | SVG 双环：外=总掌握度、内弧=本周目标；中心百分比 20/700；参照线刻度（edX 达标线） | 学习中心新增 |
| Heatmap | 单行 12 周×7 格 10px 圆角 3；4 档 tint→strong；hover tooltip 日期＋分钟 | 学习中心新增 |
| StreakFlame | 琥珀火焰 SVG＋天数 16/700；断签灰态＋"补签"文案不惩罚 | 学习中心顶 |
| CourseCard | 缩略图 16:9 圆角 12＋标题 h3＋教师/学校 caption＋进度条 6px＋状态 chip（进行中/待复习/已掌握）＋悬停 e2＋整卡可点 | web/js/home.js 卡片重写 |
| SegmentControl | 胶囊容器 tint 底；选中项白底 e1＋字 600；键盘左右切换；用于闭环五步与 deck 三模式 | 课时页/模态 |
| SentenceCard | 时间码 chip（tabular）＋正文 14/1.6＋状态徽章行（低置信黄/回翻/拓展/纠错/标记）＋左 3px 状态色条；当前播放句 bg-instructive-subtle＋ring；点击跳转音频 | web/js/lesson.js 转写列 |
| PageRailCard | 页缩略 16:9＋页码 chip＋置信度微条＋回翻徽章挂页头；当前页 ring | 课时页右列 |
| Badge | 9999 圆角、12/600、soft 底＋strong 字＋前置 8px 图标点；**形状双编码**：低置信=▲、回翻=↩、拓展=＋、纠错=✎、即焚=🗑(SVG)、演示口径=◐、mock=⚗；色盲可辨 | 全局统一 |
| TrustPanel | 折叠卡：五步闭环勾选链＋证据计数＋"演示口径/mock"横幅（warning soft 底＋strong 字，永不隐藏） | 课时页底 |
| UploadDropzone | 虚线 2px 圆角 16；拖入 bg-instructive-subtle；类型 chip（音频/课件/视频 NEW）；500MB 上限文案常显 | web/js/upload.js |
| Modal | 遮罩 overlay token＋面板 20 圆角 e3；头 navy 面 knockout 字；宽 720（deck 模态 880）；ESC/遮罩点击关闭；focus trap | deck 模态/授权书 |
| DeckSlideCard | 16:9 预览卡＋章色 chip＋要点列表＋notes 时间码 chip＋"来源页"缩略角标；HTML 预览免 LibreOffice | 模态内 |
| StickyPlayer | 课时页底吸底 64px：播放/进度/倍速/当前句字幕一行；移动缩为 48px | 课时页 |
| EmptyState | 插画位（线性 SVG，非吉祥物）＋一句文案＋主行动按钮 | 各列表空态 |
| Toast | 右下 e2 卡＋语义色条＋4s 自动消；错误不自动消 | 全局 |

## 4. 三屏布局

### 4.1 学习中心（home）
- 首屏答案区：左 hero navy 卡「今天继续：《xxx》第 3 讲 · 还差 2 个待复习」＋主 CTA「继续学习」；右 2×2 StatCard（本周分钟/掌握度/待复习/连续天数）。
- 第二行：ProgressRing＋Heatmap＋Streak 横排（移动堆叠）。
- 第三行：课程卡网格 auto-fill minmax(260px,1fr)；筛选 chip 行（全部/进行中/待复习/已掌握/视频课 NEW）。
- 空态：UploadDropzone 大卡居中。

### 4.2 课时页（lesson）
- 顶：面包屑＋课名 h1＋来源 chip（音频/视频）＋信任横幅（若 mock/演示）。
- 主体三列 1fr 360px 300px（≥1200px）：转写 SentenceCard 流／页轨 PageRailCard／闭环 SegmentControl＋TrustPanel＋标记列表。
- 900–1200px：右两列合并为 tab（页轨/闭环）；<900px：单列＋底部 tab 切换三视图＋StickyPlayer。
- 工具栏：［生成 PPT］独立按钮（instructive default）＋［导出］＋［纠错］；不自动触发。

### 4.3 生成 PPT 模态
- 头 navy：标题＋来源 chip；体：SegmentControl 三模式（画面恢复/语音要点/融合 NEW 默认）＋每模式一句说明＋选项行（OCR 开关/云授权勾选/视频即焚说明）＋进度条（阶段文案：解封装→抽帧→OCR→对齐→合成）＋预览 DeckSlideCard 横滑＋底栏［下载 .pptx］［下载 HTML］［关闭］。
- 错误态：422 NO_VISUAL_SLIDES → 内联 warning 卡＋建议切融合/要点模式按钮（不甩裸错误码）。

## 5. 无障碍 / 响应式 / 动效

- 对比：正文 4.5:1、大字与 UI 3:1（亮暗全压测）；徽章色＋形状＋文字三编码；focus ring 全键盘可达；模态 focus trap＋ESC；prefers-reduced-motion 关动画。
- 响应式断点：≥1200 三列；900–1199 两列＋tab；<900 单列＋底部 tab；<480 字阶降一档、StatCard 2 列。
- 动效：150ms ease-out 微交互（hover/press/展开）；进度环 600ms 描边动画仅首屏一次；无 parallax、无自动播放动画。
- 暗色：顶栏切换＋跟随系统（prefers-color-scheme）＋localStorage 记忆。

## 6. 实施与验收（MR#13）

- 顺序：tokens.css 新建→组件 css 收编硬编码→home/lesson/模态 markup 重写→e2e 选择器保持 data-testid 不变（现有 5 spec 不红）→新增 redesign.spec.js（亮暗对比/移动 tab/模态 trap）→contrast-grid.md。
- 验收：① 现有 e2e 全绿（选择器兼容）；② 亮暗正文对比全≥4.5:1；③ <480px 无横滚；④ 徽章三编码抽查；⑤ 用户目视批准 mockup 与实现一致。
- 不做：知识图谱、吉祥物、全饱和游戏化、深色优先（见调研§三）。