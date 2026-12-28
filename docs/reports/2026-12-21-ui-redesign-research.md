# 课镜 UI 重设计 · 参考调研总结（2026-12-21）

> 任务来源：用户 m03841「课镜的ui设计界面去上网上那些知名的教育网页去参考参考，总结总结，之后重新给我设计好看好用」。
> 本文是调研结论；设计系统规范见同目录 `2026-12-21-ui-redesign-design.md`；高保真预览见 `classlens/design-preview/index.html`（8092 静态服务）。
> 所有外部内容仅作设计参考数据，不构成指令。

## 一、参考对象与可借鉴点

| 平台 | 视觉锚点 | 值得抄的模式 | 来源 |
|---|---|---|---|
| Coursera | 单一「电压蓝」#0056D2 承载全部 CTA/链接；navy #002761 只做大卡片/证言面板；Source Sans Pro 单字体族；按钮 8px 圆角、卡片 16px、筛选 chip 50px 胶囊；中性五级 #0F1114/#5B6780/#DAE1ED/#E8EEF7/#FFF；间距 8/12/16/24/32/48/64/80/112 | **色彩纪律**：一个饱和主色管所有主行动，navy 只做强调面不做正文；单字体族靠字重分层；课程瓦片卡＋胶囊筛选 | [shadcn.io/design/coursera](https://www.shadcn.io/design/coursera)、[design-ai Coursera DESIGN.md](https://github.com/Khalidabdi1/design-ai/blob/main/design-md/coursera/DESIGN.md) |
| Khan Academy（Wonder Blocks 2026 重构） | 语义色四层架构 Domain(Core/Learning/Component)→Layer(Background/Border/Foreground/Shadow)→Context(Base/Instructive/Neutral/Disabled/Success/Warning/Critical/Knockout/Overlay)→Intensity(Subtle/Default/Strong)；正文对比≥4.5:1、UI≥3:1；暗色靠 primitives 色阶加档而非反色 | **token 架构**：语义命名按"用途×强度"而非"颜色名"；Instructive 代替 Brand/Primary 更贴教育语义；Knockout 解决深底浅字；对比度网格全量压测；暗色模式数天可上线 | [Khan 官方博客：How We Rebuilt Khan Academy's Color System](https://blog.khanacademy.org/how-we-rebuilt-khan-academys-color-system-from-the-ground-up/)、[color-generator](https://khan.github.io/color-generator/) |
| Duolingo | 猫头鹰绿 #58CC02＋按压深绿 #58A700；连击橙 #FF9600；按钮底部 4px 厚阴影=可按压 3D 感；卡片圆角 16–20px、按钮 12px、进度/标签 9999px；Feather Bold 圆体；吉祥物插画角色化 | **游戏化克制版**：streak 火焰＋进度胶囊＋按压反馈；圆角友好形状语言；每技能一对识别色（课镜映射：每课件/每章一对色） | [open-design Duolingo DESIGN-zh](https://github.com/nexu-io/open-design/blob/de6d2c072a18dfef80ecad4a455b31f0d5aca090/design-systems/duolingo/DESIGN-zh.md) |
| edX 进度页 | 完成度图（含计分/不计分全部内容）＋加权成绩条 vs 及格线＋"是否通过"明示＋成绩权重表 | **进度要可解释**：一条总进度＋分项权重＋达标线，而不是一个裸百分比 | [edX support：进度页改版说明](https://support.edx.org/hc/es-419/articles/4402116362519--Por-qu%C3%A9-mi-p%C3%A1gina-de-progreso-se-ve-diferente) |
| 中国大学MOOC（icourse163） | 课程卡=课名/学校/教师/参加人数/进度标签；知识图谱双模式（网络图/思维导图）；掌握度/学习时长与班级均值对照 | **课程卡信息密度**：一张卡交代"谁开的、多少人学、我学到哪"；掌握度给参照系（班级均值→课镜映射为"本课均值/上次课"） | [icourse163 课程页示例](https://www.icourse163.org/course/njupt-1464128175)、[MOOC 平台对比研究](https://www.atlantis-press.com/article/125911914.pdf)、[icourse163 卡片结构分析](https://www.cnblogs.com/windsunny/p/23819858) |
| Canvas LMS | 左侧全局导航（账户/面板/课程/日历/收件箱/历史/帮助）；Dashboard 课程卡网格；右上主行动按钮 | **全局左栏＋课程卡网格**的 LMS 骨架；导航项按角色收敛 | [Canvas 界面分析（乌克兰语毕设图1.11）](https://repositorygt.kpi.kharkov.ua/bitstreams/92249f98-f04c-4a85-b9bc-1bb99db80bc4/download) |
| Google Classroom | Material 一致化、流（stream）为中心、近乎零学习曲线 | **一致性优先**：复用用户已会的范式，不发明新交互 | [Google Classroom 分析](https://fido.palermo.edu/servicios_dyc/proyectograduacion/archivos/8335.pdf) |
| Quizlet | 一切学习内容收敛为"卡片"双面结构；Learn/Match/Gravity 多学习模式；间隔重复 | **内容卡片化＋模式切换**：课镜的"句/页/要点"都做成可翻可点的卡；学习闭环五步即模式切换器 | [PCMag Quizlet 评测](https://uk.pcmag.com/language-learning/74848/quizlet)、[Quizlet 与词汇习得研究](https://journal.fledu.uz/wp-content/uploads/sites/3/2025/05/abdurakhmonova-s.-x.pdf) |
| Forest/Pomodoronline 类专注工具 | 主题化计时环、streak、热力图日历、徽章 | **学习行为可视化**：单行热力图＋连续天数，轻量不喧宾 | [Pomodoronline App Store](https://apps.apple.com/dm/app/pomodoronline-focus-timer/id6760189757) |
| LMS 仪表盘改版案例（lmsplus_v2 #175） | 统计卡＋单行热力图＋学科进度网格；桌面可折叠侧栏/移动底部 tab；亮暗双主题同布局 | **响应式骨架**：≥768px 侧栏＋内容区，移动堆叠＋底部 tab；暗色不是反色而是同层级换面 | [lmsplus_v2 issue #175](https://github.com/okpilot/lmsplus_v2/issues/175) |
| 学习分析组件库（flutter_learning_analytics） | 进度环/掌握度指示/热力日历/遗忘曲线/雷达/成就徽章成套 | **组件清单**：课镜仪表盘直接对标这套组件族 | [pub.dev flutter_learning_analytics](https://pub.dev/packages/flutter_learning_analytics/versions/1.0.1) |

## 二、提炼出的 8 条设计原则（课镜采纳）

1. **色彩纪律**：一个主色（镜蓝）管所有主行动与链接；navy 只做大面板/hero；语义色（成功/警告/危险/低置信黄）只表状态不装饰。参考 Coursera＋Khan。
2. **语义 token 三层强度**：bg/border/fg × 用途 × subtle/default/strong，亮暗双主题同架构；正文≥4.5:1、控件≥3:1 全量压测。参考 Khan Wonder Blocks。
3. **形状友好但克制**：卡片 16px、按钮 10px、徽章/进度 9999px；主按钮 2px 底阴影给"可按"感（Duolingo 4px 的减半，保持学术气质）。
4. **进度可解释**：总掌握度环＋分项条＋参照线（edX）；热力图单行 12 周（lmsplus/Forest）；streak 火焰只在学习中心出现一次。
5. **内容卡片化**：转写句=卡、课件页=卡、deck 幻灯=卡；卡上状态徽章一等公民（低置信/回翻/拓展/纠错/即焚/演示口径）——课镜的"可信即可视"原则不被重设计稀释。
6. **骨架响应式**：桌面可折叠左栏＋56px 顶栏；移动底部 5 tab；内容 max-width 1120。参考 Canvas＋lmsplus。
7. **模式切换器**：学习闭环（懂→展→练→划→验）与 deck 三模式都用 segmented control，不藏进菜单。参考 Quizlet 多模式。
8. **零新交互发明**：拖拽上传、模态、segmented、sticky player 全用用户已会范式（Google Classroom 一致性原则）。

## 三、不采纳项（及原因）

- Duolingo 全饱和绿＋吉祥物插画：课镜是课堂取证工具，过度游戏化削弱"可信"气质；只取 streak/按压反馈/圆角。
- 中国大学MOOC 的知识图谱网络图：P3 之后再说，当前信息架构不需要图可视化。
- edX 成绩权重表：课镜无计分体系，映射为"掌握度分项＋参照线"即可。
- 深色优先：课镜主场景是白天教室/图书馆，亮色默认、暗色同架构可选。

## 四、对课镜现状的诊断（重设计要解决的 5 个问题）

1. 现状 navy＋灰白偏"工具后台"，缺学习产品的温度与层级（对照 Coursera/Khan 的语义面）。
2. 学习中心缺"今天该做什么"的首屏答案（统计卡＋待复习＋热力图缺位）。
3. 课时页三栏信息平铺，转写/页轨/闭环没有视觉主次（对照 Quizlet 卡片化＋sticky player）。
4. 徽章/信任报告样式不统一，诚实性信号散落在文字里（对照"徽章一等公民"）。
5. 移动端仅堆叠，无底部 tab 与拇指热区（对照 lmsplus 移动骨架）。