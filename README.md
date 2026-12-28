# 课镜 ClassLens

面向高校课堂与自主学习的 AI 学习工作台。系统把课堂录音/视频、课件页、画面 OCR、转写文本与学习行为组织成**可回溯、可验证、可练习、可沉淀、可协作**的学习闭环：「记录 → 理解 → 复习 → 测评」。

- 当前代码版本：**`v1.0.0`**（2026-12-28；接口契约 `docs/contract/openapi.yaml` 版本 `1.0.0`，`GET /healthz` 返回 `contract: "1.0.0"`）。
- 实际架构：**Python FastAPI + SQLite（WAL） + 原生 HTML/CSS/JavaScript H5（零构建、零 CDN） + 阿里云百炼 DashScope 云模型 + 本地离线 RapidOCR**。

## 核心能力总览

| 模块 | 已实现能力 |
|---|---|
| 课堂实录（P1 / P2） | 上传音频/视频/课件（PDF、PPTX、图片）；任务队列；ASR 云转写（可选本地 FunASR）；画面质检裁切与无关截屏过滤；**两级 OCR**（本地 RapidOCR 粗筛去重 → 规范页云 VL 精识）；`consentCloud=false` 自动切纯本地离线 RapidOCR；页级时间轴对齐、偏移冲突检测、**非课件间隙保护（`gap` 不强凑页码）**与真实置信度披露；疑点锚点与转写纠错学习 |
| 学习中心 / 课时页（P4） | **同源学习包**：AI 速览、随堂自测、逐页详细讲解（四段式＋要点＋扩展＋易错）、知识闪卡按同一素材指纹同步生成/失效，状态一目了然；AI 学伴（引用过滤＋历史持久化）；学习计划；AI PPT（封面/目录/内容/小结、PPTX＋speaker notes、无关画面过滤）；**闪卡工坊**（艾宾浩斯 1/2/4/7/15/30 天复习排程、评分记忆、原句定位跳转）；一键导出 Markdown |
| 机械证据审计（P3） | 网页「证据审计」弹窗 + 独立 CLI `tools/audit_note.py` 双入口：逐条机械核对速览/自测/笔记/闪卡是否有真实原句或画面证据支撑；区分 error（无支撑/张冠李戴）、warning（词面弱关联）、info；支持 Markdown/JSON 报告导出与严格模式退出码 |
| 我的笔记本（P5） | 独立第 8 个页面 `notes.html`：学伴问答一键「沉淀为笔记」（自动整理 `Q1：`/`A1：` 结构）、错题一键生成复盘笔记（幂等）；Markdown 编辑与预览、标签、全文检索、置顶、归档；个人私有 ↔「我的资料」幂等同步、发布公共资源/撤回；多账号数据隔离 |
| 资源库 | 公共资源池（140+ 种子/投稿资源）与「我的资料」；AI 三级分类（学科领域/类别/子类）；检索/筛选/详情抽屉；按学生年级专业、教师学科推荐并给出 AI 推荐理由；上传、AI 整理卡、发布公共资源、撤回、删除；错题详情一键联动资源库查资料 |
| 测评中心（P6a / P6b / P6c） | **分级判分**（客观题本地确定性判分不调 AI；非精确填空 AI 语义核验或待人工确认；人工改判幂等）；**掌握度与重要度分离**（掌握概率由做题历史驱动，`0~5` 星重要度恒定不被做题改写；`new/learning/mastered` 三态与到期队列）；**错题课堂溯源**（课堂错题可回跳原句时间点、查看课件页并一键生成复盘笔记）；**举一反三双轨**（题库优先零 AI 抽题 + AI 生成/交叉核验/人工确认后晋升题库）；**受控题库导入**（未确认题绝不进入自动判分与练习抽题）；**智能组卷与 A/B 平行卷**（题集零重合、按分值判分、学生卷与答案解析卷分离打印、可发布为班级任务）；题库优先 AI 搜题 |
| 账号与班级 | 注册/登录、Session 会话、学生/教师身份档案（年级/专业/学科）；用户数据隔离；创建班级、邀请码加入、成员管理、公告、班级资源、班级任务与提交 |
| 离线与可信 | 后端不可达时自动进入离线演示并标注「演示口径」；AI 产出区分真实 AI / 规则兜底 / 演示口径；事实锚定 grounding 拦截材料外实体与术语错配；版本与素材指纹变化自动失效旧缓存 |

### 关于「正确率」的诚实边界（重要）

- **我们承诺 100% 确定性的范围**：**已校验题库中的客观题**（单选、多选、判断、与标准答案精确匹配的填空）在本地规则判分，**不调用大模型自由发挥**，结果 100% 确定、可复现；多选少选按规则不给满分；主观作答判错绝不改动题目本身的正确标准。
- **不虚标 100% 的部分**：填空题的非逐字表述会走 `ai-semantic`（真实大模型语义判分，明确标注 `aiJudged=true`）或在无 AI 时进入 `pendingReview`（待人工确认）而非硬猜；简答/开放题同样如实标注判分方式；错题均支持一键人工改判（幂等）。
- 未确认导入题、未人工确认晋升的 AI 变式题**绝不**进入已校验自动判分题库。

## 技术栈（实际实现）

- 后端：Python（3.11/3.12 均已适配依赖）、FastAPI、Uvicorn、Pydantic v2、SQLite（默认 `server/data/classlens.sqlite3`，WAL 模式）、本地媒体文件存储；所有 AI 与 ASR/OCR 云端调用均在服务端完成，浏览器不接触 API Key。
- 前端：原生 HTML/CSS/JavaScript（零构建、零 CDN），响应式布局（1440 桌面 / 900 平板 / 390 移动端），IndexedDB 本地缓存，支持亮色/暗色主题。共 **8 个页面**：
  1. `index.html` — 学习中心首页（AI 简报、最近学习、个性化资源推荐）
  2. `record.html` — 课堂实录导入与任务进度
  3. `lesson.html` — 课时详情（同源学习包、闪卡工坊、逐页讲解、AI 学伴、AI PPT、审计弹窗）
  4. `resources.html` — 独立资源库（公共资源 + 我的资料）
  5. `assessment.html` — 独立测评中心（测评、错题本、AI 搜题、智能/A/B 组卷四个 Tab）
  6. `notes.html` — 我的笔记本（学伴沉淀与错题复盘笔记，从头像下拉快捷入口进入）
  7. `classes.html` — 班级组织与协作
  8. `account.html` — 账号中心与身份档案
  - 顶栏主导航与底部移动导航保持 6 项，视觉增强集中在 `web/css/enhance.css`（不改原 `--cl-*` 设计 token）。
- AI 服务（阿里云百炼 DashScope）：`qwen-plus`（文本/大纲/学伴/语义判分/举一反三）、`qwen3-vl-plus`（云视觉精识 OCR）、`paraformer-v2`（录音文件 ASR，支持课程热词表）；可选本地 FunASR 子进程（`ASR_PROVIDER=funasr`）与本地 RapidOCR（`rapidocr_onnxruntime`）；无密钥时可切 `mock` 确定性演示。
- 契约与测试：OpenAPI 3.0.3（`1.0.0`）；pytest 契约测试（13 个测试文件，144 个用例）、Playwright e2e（12 个规格文件）、选择器兼容检查、亮暗主题对比度网格检查、独立机械审计 CLI。

## 快速开始

### 1. 安装依赖

推荐使用独立虚拟环境：

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r server\requirements.txt
```

`requirements.txt` 已包含本地离线 OCR 依赖 `rapidocr_onnxruntime==1.4.4` 与 `onnxruntime==1.32.0`（纯 CPU 可跑，模型随包自带，无需手动下载权重）。

### 2. 配置环境变量

复制 `.env.example` 为 `.env`（`.env` 已被 `.gitignore` 忽略，绝不提交），按需填写：

| 环境变量 | 可选值 / 默认值 | 说明 |
|---|---|---|
| `AI_PROVIDER` | `mock`（默认）/ `dashscope` | 学习闭环 AI（速览、学伴、学习包、语义判分、举一反三等）；设为 `dashscope` 需配置 `ASR_API_KEY` |
| `ASR_PROVIDER` | `mock`（默认）/ `cloud` / `funasr` | 语音转写提供方；`cloud` 为 DashScope 云转写 |
| `ASR_API_KEY` | 空（需自行填入百炼 Key，`sk-` 开头） | 云 ASR、云 VL OCR、DashScope 文本模型共用的密钥（仅保存在服务端 `.env`） |
| `ASR_MODEL` | `paraformer-v2` | 云录音识别模型 |
| `ASR_HOTWORD_VOCAB_ID` | 空 | 可选：百炼自定义热词表 ID，提升课程专有名词识别率 |
| `OCR_PROVIDER` | `local-rapidocr`（默认）/ `dashscope-vl` / `mock` | 画面 OCR 引擎；即使设为 `dashscope-vl`，只要任务 `options.consentCloud=false` 也会自动改用本地离线 RapidOCR，不上传云端 |
| `TWO_STAGE_OCR` | `1`（默认开启）/ `0` | 两级 OCR：本地粗筛去重得到规范页后，仅对规范页调用云 VL 精识（仅 `consentCloud=true` 时调云） |
| `LOCAL_OCR_WORKERS` / `LOCAL_OCR_MAX_SIDE` | `2` / `1600` | 本地 RapidOCR 并发线程数与送检图像最长边 |
| `CLASSLENS_DATA_DIR` | 默认 `server/data` | SQLite 数据库、上传素材、抽帧与导出文件目录（测试/多实例隔离用） |
| `SERVER_PORT` / `WEB_PORT` | `8000` / `8090` | 后端与前端静态服务监听端口 |

> 隐私提示：云端 ASR 与云 VL OCR 仅在用户授权（`consentCloud=true`）时上传素材；音频默认 `ephemeral` 策略在任务完成后由服务端删除。未授权素材自动走本地离线 RapidOCR。

### 3. 启动服务

后端（默认端口 8000）：

```powershell
.\.venv\Scripts\python -m uvicorn server.app:app --host 127.0.0.1 --port 8000
# 或使用封装启动器：.\.venv\Scripts\python tools\start_backend.py --port 8000
```

- 探活：`GET http://127.0.0.1:8000/healthz`（返回 `asrProvider`、`aiProvider`、`contract`）
- 在线接口文档：`http://127.0.0.1:8000/docs`

前端静态服务（另开一个终端，端口 8090）：

```powershell
.\.venv\Scripts\python tools\static_server.py 8090 web
```

浏览器打开 `http://127.0.0.1:8090/index.html`。若未启动后端，前端会自动进入离线演示模式并在界面明确标注「演示口径」。

## 测试与验证

### 契约测试（离线，无需 API Key）

```powershell
# 最近实测：144 passed
.\.venv\Scripts\python -m pytest tests\contract -q
```

覆盖：基础契约、两级 OCR 与非课件间隙保护（`test_two_stage_align.py`）、机械审计与闪卡原句兜底（`test_pack_audit.py`）、分级判分与掌握度（`test_grading_mastery.py`）、笔记资产与越权隔离（`test_vault.py`）、账号角色默认值与共享自测隔离（`test_accounts.py`）等。

### Playwright 端到端测试

```powershell
Set-Location tests\e2e

# 离线批次（最近实测：24 passed, 1 skipped，覆盖 11 个离线规格；在线门控自动跳过）
$env:CLASSLENS_PORT='8088'
node ..\..\node_modules\@playwright\test\cli.js test --config playwright.config.js

# 在线批次（需先按上文启动云端后端于 8000，且 .env 配好真实 DashScope Key）
$env:CLASSLENS_ONLINE='1'
$env:CLASSLENS_API_BASE='http://127.0.0.1:8000'
node ..\..\node_modules\@playwright\test\cli.js test online.spec.js --config playwright.config.js
# 最近一次在独立端口 + 真实云端环境实测：1 passed（约 13.8s）
```

### 在线真链路 13 项专项验收脚本

脚本 `tools/verify_online_features.py` 针对已启动的真实云端后端，自动注册隔离验收账号并逐项验证 P1–P6 与学伴/笔记/越权链路：

```powershell
# 默认读取仓库内已跟踪夹具 tools/fixtures/sample_slides.pptx 等
.\.venv\Scripts\python tools\verify_online_features.py --base http://127.0.0.1:8000
# 如需指定课堂音频素材（例如本地 10–12 分钟真实课程 wav，不入仓库）：
#   --audio path\to\lesson.wav --slides path\to\slides.pptx --json-out result.json
```

覆盖 13 项检查：健康检查与契约版本、注册签发 token、两级 OCR 云协同视频链、`consentCloud=false` 本地 OCR 隐私保护、客观题本地确定性判分且星级不变、填空严格匹配与 AI 语义/改判幂等、掌握度由作答历史驱动与到期队列、受控导入未确认题拒绝自动判分（422）、举一反三双轨与 AI 变式交叉核验晋升、A/B 平行卷零重合与按分值判分回流错题、真实音频云端 ASR 与时间轴对齐、同源学习包四件套同步＋闪卡原句绑定＋艾宾浩斯复习＋机械审计与 CLI 正负样本、学伴持久化与沉淀笔记＋错题课堂原句溯源＋越权隔离与复盘幂等。

最近一次在独立端口（`http://127.0.0.1:8002`，`asrProvider=cloud, aiProvider=dashscope, contract=1.0.0`）**单次完整实测：13/13 全部通过（0 失败）**。关键实测数字：

- 两级 OCR 云协同视频任务 `18.13s` 完成（`vlCalled=2`）；`consentCloud=false` 隐私模式自动使用本地 `local-rapidocr`（`12.09s`）。
- 约 12 分钟真实公开课堂音频云端 ASR＋对齐任务耗时 `16.07s`，转写 `85` 句；非课件片段 `gap=76`、课件内 `forward=9`（P2 间隙保护生效）。
- 同源学习包 `allUpToDate=true`（`materialHash=a11fe667e423680c`）；闪卡 `8/8` 全部绑定逐字原句；机械审计 `18/18` 有证据支撑、覆盖率 `100%`、`errors=0`、`warnings=1`；CLI 正样本退出码 `0`、篡改样本退出码 `2`。
- 真实随堂自测（`provider=dashscope`）故意答错产生 `3` 道错题，课堂原句溯源定位到 `traceStartMs=129180`（`lessonUrl` 含 `seekMs=`），一键复盘笔记幂等；学伴历史持久化、问答沉淀笔记与私有资料发布幂等（重复发布同一 `resourceId`）及其他账号读取 `403` 均验证通过。

详细逐项耗时、原始指标与验收过程中发现并修复的真实缺陷记录见 [`docs/reports/2026-12-28-p1-p6-optimization-report.md`](docs/reports/2026-12-28-p1-p6-optimization-report.md) 第 7 节。

### 静态与视觉检查

```powershell
# 选择器兼容检查（119/119 PASS）与亮暗对比度网格检查（FAIL = 0）
node tools\redesign_compat_check.mjs
.\.venv\Scripts\python tools\contrast_grid.py
```

## 独立机械审计 CLI 用法

`tools/audit_note.py` 不依赖前端页面，可离线读取本地 SQLite 中的学习资产，也可审计任意 Markdown 笔记文件：

```powershell
# 1. 审计指定课时的速览/自测/逐页笔记/闪卡（输出 JSON）
.\.venv\Scripts\python tools\audit_note.py --lesson-id ls_xxxxxxxx --json

# 2. 输出 Markdown 审计报告到文件
.\.venv\Scripts\python tools\audit_note.py --lesson-id ls_xxxxxxxx --out audit-report.md

# 3. 审计本地 Markdown 笔记文件，并对照课堂源材料；发现错误返回退出码 2（适合 CI）
.\.venv\Scripts\python tools\audit_note.py --file notes.md --source transcript.txt --strict
```

审计结果包含 `passed`、`totalItems`、`citedItems`、`evidenceCoverageRate`、`errors`、`warnings` 与逐条明细：无证据引用或引用句不存在/严重不匹配记为 `error`（`--strict` 时进程退出码为 `2`），词面相关度偏弱但绑定了真实句子的记为 `warning` 单独披露（不谎报为通过或错误）。

## 目录结构

| 路径 | 内容 |
|---|---|
| `server/` | FastAPI 后端（35 个 Python 文件）：`app.py` 路由入口；`pipeline.py`/`alignment.py`/`asr.py`/`slides.py`/`video.py`/`frame_filter.py`/`ocr_local.py` 课堂流水线与两级 OCR；`ai.py`/`grounding.py`/`study_notes.py`/`deck.py` AI 产出与事实锚定；`pack.py` 同源学习包与闪卡艾宾浩斯；`audit_lib.py`/`audit.py` 机械审计；`vault.py`/`vault_lib.py` 笔记资产；`grading.py`/`mastery.py`/`assessment_lib.py`/`assessment.py` 分级判分、掌握度与测评题库；`resource_lib.py`/`resource_taxonomy.py`/`resources.py`/`recommend_lib.py` 资源库与推荐；`auth_lib.py`/`account.py`/`class_lib.py`/`classes.py` 账号与班级；`storage.py` SQLite 存储与迁移 |
| `web/` | 8 个 HTML 页面、18 个 JS 模块、`css/style.css` 基础 token 与 `css/enhance.css` 全局视觉增强、`notes.html` 笔记本页 |
| `tests/` | `tests/contract/`（13 个测试文件，144 个契约用例）；`tests/e2e/`（12 个 Playwright 规格，含新增 `upgrade-v10.spec.js`） |
| `tools/` | 启动器与静态服务、机械审计 `audit_note.py`、在线 13 项验收 `verify_online_features.py`、契约/对比度/兼容检查脚本、测试夹具 `tools/fixtures/`（不含未授权真实课堂录音） |
| `docs/contract/openapi.yaml` | 接口契约唯一来源（`version: 1.0.0`） |
| `docs/reports/` | 各阶段设计、测试与真链路验证报告与截图（本轮总结见 `2026-12-28-p1-p6-optimization-report.md`；24 张设计态 UI 截图见 `ui-upgrade-v10-shots/`；7 张连接真实 DashScope 后端拍摄的洛必达真实数据截图见 `online-v10-shots/`） |
| `LICENSE` | 本项目 MIT 开源许可证 |
| `docs/CHANGELOG.md` | 接口与版本变更流水 |
| `.env` / `server/data/` | 本机密钥配置与真实运行数据库/上传素材，已被 `.gitignore` 排除，绝不进入仓库 |

## 第三方依赖与开源许可证

本项目代码采用 MIT License 发布，详见根目录 `LICENSE` 文件。运行与测试所使用的主要第三方开源组件许可证如下（按 `importlib.metadata` 实际安装元数据核对）：

| 组件 | 版本（`server/requirements.txt` 锁定） | 许可证 |
|---|---|---|
| FastAPI | 0.168.1 | MIT |
| Uvicorn | 0.57.0 | BSD-3-Clause |
| Pydantic | 2.14.4 | MIT |
| python-multipart | 0.0.34 | Apache-2.0 |
| NumPy | 2.5.5（Python ≥3.12）/ 2.2.6（<3.12） | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| httpx | 0.29.0 | BSD-3-Clause |
| pytest | 9.2.0 | MIT |
| PyYAML | 6.0.5 | MIT |
| pypdf | 7.4.0 | BSD-3-Clause |
| python-pptx | 1.0.2 | MIT |
| imageio-ffmpeg | 0.8.2 | BSD-2-Clause（内含 ffmpeg 二进制遵循其各自许可） |
| Pillow | 13.0.0 | MIT-CMU |
| rapidocr_onnxruntime（RapidOCR） | 1.4.4 | Apache-2.0 |
| ONNX Runtime | 1.32.0 | MIT |
| Playwright（测试 devDependency） | ^1.49.0 | Apache-2.0 |

外部云服务：阿里云百炼 DashScope（`qwen-plus`、`qwen3-vl-plus`、`paraformer-v2`）为商业云服务，按阿里云百炼服务条款与隐私说明使用；需用户自行申请 API Key。

## 开源设计借鉴与致谢

本项目 P1–P6 部分设计思路参考了以下优秀开源项目（Star 数以 2026-12-28 检索/用户提供的检索结果为准，仅作当时社区热度参考；**本项目仅借鉴产品与技术设计思路，未直接复制上述项目的源代码**，尤其未复制任何 AGPL-3.0 项目代码）：

1. **[lecture-to-notes](https://github.com/drpwchen/lecture-to-notes)**（MIT）：
   - 借鉴「两级 OCR」思路——先用轻量本地 OCR 粗筛和感知哈希去重得到规范页，再只对规范页做高质量精识，节省长录屏处理时间；
   - 借鉴独立 `audit_note.py` 机械审计脚本理念——用独立、确定性的脚本专门检查笔记是否有原句证据支撑，而不是让大模型自我表扬。
   - 在此之上课镜补充了**非课件间隙保护**与**多源偏移冲突保护**（实测仅 2 页课件覆盖 12 分钟音频时，76 句非课件区间如实标 `gap` 而不强凑页码）。
2. **[NitroAI](https://github.com/Blueturboguy07/NitroAI)**（AGPL-3.0）：
   - 借鉴「一次输入联动产出笔记＋自测题＋闪卡＋问答上下文」的生成流理念，对应课镜上传录屏后同源学习包同步更新；UI 工作台布局亦作参考。**严格遵守其 AGPL-3.0 边界，未复制其任何代码。**
3. **[open-notebook](https://github.com/lfnovo/open-notebook)**（MIT）：
   - 借鉴公开定位理念「笔记（Note）应是独立可沉淀、可复用的知识对象，而不是聊完即弃的对话记录」，对应课镜独立的「我的笔记本」资产页与学伴问答一键沉淀。
4. **[小马错题本 PonyNote（wrong-notebook）](https://github.com/margrop/wrong-notebook)**（MIT，检索时约 ★1.1k）：
   - 借鉴四项测评机制：① 客观题本地规则判分、AI 仅审开放题以保障判分正确率；② 重要度（0~5 星）与掌握度（由作答历史驱动概率，阈值默认 0.75）分开建模；③ 个人错题与共享题库隔离、举一反三优先从已校验题库抽题（零 AI 成本），不足再生成并人工确认晋升；④ 艾宾浩斯间隔复习（1/2/4/7/15/30 天）与 A/B 平行卷组卷。课镜额外打通了「错题 → 课堂原句时间戳溯源 → 一键复盘笔记」与「错题 ↔ 课堂学习包」闭环。
5. **[Presenton](https://github.com/presenton/presenton)**（Apache-2.0）：
   - 借鉴参数化模板与结构化预览的 PPT 生成界面设计思路。

## 匿名与隐私

- 仓库提交身份与文档统一使用匿名团队名 `ClassLens Team`，文档与代码不写入学校名称、成员真实姓名、学号、私人邮箱或本机个人用户路径。
- `.env`、API Key、真实数据库 `*.sqlite3`、上传素材、本地评测音频不进入 Git；音频默认 `ephemeral`（任务完成后服务端删除，前端可查询 `audioPolicy.serverDeletedAt`）。
- 第三方评测音频（如公开课堂片段）仅在本地与云端临时转写评测使用，遵循「不入库、不二次分发」原则。

## 已知限制

- 当前交付形态为响应式 Web H5，尚未提供 Android/iOS 原生安装包；移动端可直接通过浏览器访问（已适配 390px 宽度零横向溢出）。
- 当前为单机 SQLite + 本地文件存储的模块化单体，适合课程项目答辩、演示与数十人规模班级试用；大规模公网部署需替换持久化数据库、引入分布式任务队列与反向代理/HTTPS。
- 语音识别对同音专有名词仍可能出错（如实测将「洛必达」同音识作「罗比达」），系统已通过画面 OCR 术语参照、用户一键纠错与词表学习、事实锚定与机械审计降低影响，但仍建议保留人工复核入口。
- AI 生成质量依赖外部大模型与素材质量，已通过 grounding 事实绑定、缓存复检、机械审计与规则兜底控制风险，不承诺主观开放题 100% 自动判分无误（均支持人工改判）。
