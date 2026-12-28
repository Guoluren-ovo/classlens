# AI 教学内容通用事实锚定 v2（系统性改造）

日期：2026-12-23

## 背景

LoadRunner 课时曾被 AI 速览/自测/部分内容写成 JMeter；上一轮做了止血后，本轮按确认方案把修复通用化，保证任意课程视频在换知识点后不再出现「材料里没有的工具/专名被写进 AI 输出」的驴头不对马嘴问题。

## 本次改动

| 层 | 文件 | 改动 |
|---|---|---|
| 事实锚定 | `server/grounding.py` | 多学科实体族（测试工具/Docker/K8s/Git/Maven/Gradle、数据库、操作系统、语言、框架、TCP/UDP、Java 集合）；材料外英文专名幻觉检测；英文截断词、`XXXXms` 占位符、课时短 ID 十六进制尾串不再误伤；术语错配与证据打分工具 |
| AI 产出 | `server/ai.py` | `BRIEF_VERSION=brief-v3`、`QUIZ_VERSION=quiz-v3`、`GROUNDING_VERSION=grounding-v2`；速览/自测改全文+时间轴分块覆盖；证据 quote 优先改绑，无依据要点剔除；自测选项质检+原文兜底+独立复核答案；学伴引用相关性过滤+兜底；逐页笔记校验只锚定核心字段、允许 deepDive 做横向扩展，避免误杀真实 AI 详细讲解；笔记分批生成遇截断自动拆批重试 |
| 学习闭环 | `server/learning.py` | `_lesson_ctx` 全量句/页/OCR；brief/quiz 缓存版本+指纹+事实/引用体检；旧错误自动失效重算；自动自测失败回退 `rule-fallback` 并诚实标注；计划资源项优先采用当前速览关键词，旧错误主题资源项读取时自动重建 |
| 数据 | `server/storage.py` | `quizzes.meta_json` 记录自测版本/指纹 |
| 逐页笔记 | `server/study_notes.py` | `NOTES_VERSION=v5`；缓存键包含 grounding 版本+材料指纹；违规页回退规则模板 |
| PPT | `server/deck.py` | 大纲生成接入 grounding 校验；新增历史 deck stale 体检，旧错误 PPT 在列表隐藏、详情/PPTX 下载返回 `409 DECK_STALE` |
| 前端 | `web/js/ai.js`、`web/js/lesson.js` | 「规则兜底」诚实徽章；速览引用 chip 展示「原句 s_x / 画面 pN」并可点击跳转对应页面；`window.CLJumpToPage` |
| 契约 | `docs/contract/openapi.yaml` | `BriefPoint` 增 `pageNo/quote`；`QuizQuestion` 增 `sentenceId/pageNo/quote`；`provider` 枚举增 `rule-fallback` |
| 回归 | `tests/contract/test_grounding_systemic.py` | 多学科实体族、专名/截断/占位符/短 ID、证据改绑、缓存版本、长课覆盖、选项质检、答案复核、学伴兜底、笔记/大纲校验、stale deck 检测等 |

## 真实课时验收（`les_20261223_211`）

- AI 速览：`provider=dashscope`，标题「基于LoadRunner的登录脚本调试与3虚拟用户并发测试配置」，5 条要点全部带「原句 s_x / 画面 pN」引用；无 JMeter、无线程组等套错术语；点击「画面 p1」可跳到第 1 页。
- 随堂自测：`qz_fc10b087`，`provider=dashscope`，3 题均 `answerChecked=True`，带原句/画面依据；弹窗内容为登录脚本、思考时间 5 秒、LoadRunner 参数化等，无 JMeter。
- 逐页笔记：`NOTES_VERSION=v5`，`provider=dashscope`，9 页；第 6 页为四段式详细 AI 讲解（概念/原理/用法/易错 + 讲解要点 + 知识扩展 + 易错提醒），不再是简单规则模板。
- PPT：新 deck `dek_feb0290b` 封面为 LoadRunner 主题，大纲校验 0 违规；旧错误 deck `dek_15ff98d4` 已被隐藏，详情/下载均 409 `DECK_STALE`。
- 学习计划：旧计划里的 JMeter 资源项读取时自动重建清除。

> 说明：原始转写/翻译文本里老师口播出现过「线程数」等词，这是源素材内容，不是 AI 生成内容；所有 AI 产出（速览/自测/笔记/PPT/计划）中已无 JMeter。

## 验证结果

- `pytest tests/contract -q`：**121 passed**
- 离线 e2e：**19 passed, 2 skipped**
- `node tools/redesign_compat_check.mjs`：**119/119 全 PASS**
- `python tools/contrast_grid.py`：**FAIL = 0**
- 真实 DashScope 链路复跑见上方验收；截图在 `docs/reports/grounding-v2-shots/`。

## 截图

- `docs/reports/grounding-v2-shots/ai-brief-grounded-v2-1440.png`
- `docs/reports/grounding-v2-shots/study-notes-page6-v5-1440.png`
- `docs/reports/grounding-v2-shots/auto-quiz-grounded-v2-1440.png`