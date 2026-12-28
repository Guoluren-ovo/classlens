# AI 速览事实纠偏：LoadRunner 视频被误写成 JMeter（2026-12-23）

## 问题与定位

- 用户上传的 LoadRunner 课堂视频（课时 `les_20261223_211`）原始材料中：
  - 画面 OCR 标题明确为 `循环新增用户（20位） - HPE Virtual User Generator - Web - HTTP/HTML`、`HP Web Tours`；
  - 帧质检说明也记录了「展示 LoadRunner Web Tours 用户数据路径与列表」；
  - 整份原始材料中**没有任何 JMeter 字样**。
- 但 DashScope 生成的 AI 速览写成：
  - 标题：`基于JMeter的登录性能测试：线程数、思考时间与监控配置`
  - 关键词：`JMeter、线程数、思考时间、响应时间、事务数`
- 原因：
  1. 转写口语里出现「线程组 / 线程数」等词，触发模型对 JMeter 的通用先验；
  2. 旧提示词只要求「不要编造」，没有要求「具体工具/产品名必须来自材料、不得用同类工具替换」；
  3. 旧上下文只把页面标题/要点交给模型，没有把画面 OCR 原文作为工具名强锚点；
  4. 后端只校验 JSON 结构与 `sentenceId`，未校验工具实体是否超出材料；
  5. 速览缓存不会自动失效；PPT 封面优先取速览 headline，错误会连带进入 PPT 标题；随堂自测也出现「并发线程数」术语。

## 修复内容

### 1. 工具实体 grounding（新增 `server/grounding.py`）
- 工具词族表：LoadRunner 族（`LoadRunner`、`HPE Virtual User Generator`、`VuGen`、`HP Web Tours` 等）、JMeter 族及其他常见测试工具。
- 规则：
  - 输出中出现的具名工具必须在该课时原始材料（转写＋画面 OCR）里有同族依据，否则判违规；
  - 材料确定为 LoadRunner 且没有 JMeter 时，`线程组 / 线程数 / 取样器 / 聚合报告 / 察看结果树 / CSV 数据文件设置` 等 JMeter 术语也判违规，并可将残留术语规范化为 LoadRunner 口径（虚拟用户 Vuser、场景组等）；
  - 混合材料（同时讲解 LoadRunner 与 JMeter）不会误伤。
- `brief_grounding_violations` / `brief_is_grounded` 同时覆盖 headline、points、keywords。

### 2. AI 速览生成加固（`server/ai.py`、`server/learning.py`）
- `_lesson_ctx` 新增 `visualTexts`（从 `visualPages[].ocrText` 提取并截断），与页面标题一起提供给速览/命题模型。
- `DashscopeAI.lesson_brief`：
  - 提示词加入事实铁律 + 动态事实锁定（如「材料是 LoadRunner，没有 JMeter，禁止出现 JMeter/线程组/线程数」）+ 材料实锤工具清单；
  - 首轮输出若含材料外工具名或 JMeter 术语，自动带纠错说明重写一次；
  - 两轮后仅剩术语残留时做确定性规范化；若仍张冠李戴，改用材料原句确定性兜底并标记 `_provider=rule-fallback`（前端显示为非真实 AI 徽章），**绝不持久化错误品牌**。
- 速览缓存自愈：`GET /brief` 与 `auto_produce` 命中旧缓存时先做 grounding 校验，不合格自动重算并覆盖；旧错误速览重开页面即恢复。
- `DashscopeAI.make_quiz`：接收画面 OCR 提示（`material_hints`），同样锁定工具与术语、违规重写、术语规范化；`_ensure_auto_quiz` 对**尚无作答记录**的旧错误自测自动作废重出，已有作答历史的测验保留不删；失败时记录 warning 日志。
- `server/deck.py`：读取 AI 速览做 PPT 封面标题前先做 grounding 校验，不合格直接弃用退回 deck 标题，防止错误工具名进入 PPT。
- `server/learning.py` 导出 `_quiz_grounded`、`_ctx_material_hints`，新增自愈逻辑。

### 3. 真实课时修复结果（`les_20261223_211`，DashScope 真模型）
- 修复后 headline：`使用LoadRunner录制登录脚本，配置3个虚拟用户（Vuser）并发运行60秒并添加思考时间`
- keywords：`LoadRunner / 虚拟用户 / 思考时间 / 响应时间 / 事务数`
- 5 条要点均基于原句，无 JMeter、无线程组/线程数。
- 自动自测重建为 3 题（新 quiz `qz_420aee76`），题目明确询问 `HPE Virtual User Generator / Web - HTTP/HTML`，答案索引与选项一致，无 JMeter/线程术语。
- 课时页实测：`hasJmeter=false`、`hasThreadWord=false`，无控制台错误。

## 新增测试与验证

- 新增 `tests/contract/test_brief_grounding.py`（9 个用例）：
  - 工具词族别名与 grounding 误判/漏判；
  - LoadRunner 术语规范化与混合材料不误伤；
  - 速览模型首轮写错 → 重写纠偏；
  - 仅残留 JMeter 术语 → 重写纠偏；
  - 两轮仍写错 → 确定性兜底且不写错品牌；
  - 命题（make_quiz）带 OCR 提示重写纠偏；
  - `material_text_from_result` 包含画面 OCR；
  - `GET /brief` 历史错误速览缓存自愈；
  - 无作答错误自测自愈且不破坏已有作答记录。
- 全量验证（2026-12-23）：
  - 契约测试：**110 passed**
  - 离线 e2e：**19 passed, 2 skipped**
  - 选择器兼容核对：**119/119 PASS**
  - 对比度检查：**FAIL = 0**

## 截图

- `docs/reports/brief-grounding-shots/ai-brief-loadrunner-1440.png`：修复后的 AI 速览卡（LoadRunner / 虚拟用户）。
- `docs/reports/brief-grounding-shots/auto-quiz-loadrunner-1440.png`：重建后的随堂自测弹窗（HPE Virtual User Generator / HTTP/HTML）。