# 课镜 ClassLens

面向高校课堂与自主学习的 AI 学习工作台。系统把课堂录音/视频、课件页、画面 OCR、转写文本与学习行为组织成可回溯、可验证、可练习、可协作的学习闭环。

当前代码版本：`v0.7.0-draft`（OpenAPI `docs/contract/openapi.yaml` v0.7.0-draft，2026-12-23 提交 `1e3fee7`）。

## 核心能力

| 模块 | 已实现能力 |
|---|---|
| 课堂实录 | 上传音频/视频/课件（PDF、PPTX、图片）；任务队列；ASR 转写；关键帧抽取与画面质检裁切；OCR；页级对齐；时间轴与疑点锚点 |
| 学习中心 / 课时页 | AI 速览（全文覆盖 + 原句/画面证据引用，可点击跳页）；逐页详细讲解（概念/原理/用法/易错 + 要点 + 知识扩展）；随堂自测（选项质检、答案复核、原文兜底）；AI 学伴（引用过滤 + 兜底）；学习计划；AI PPT（fusion 画面页、封面/目录/内容页/小结、PPTX + speaker notes）；最近学习实时更新 |
| 资源库 | 公共资源池（142 条种子/投稿资源）与「我的资料」；AI 三级分类（学科领域/类别/子类）；检索/筛选/详情抽屉；按学生年级专业、教师学科推荐；上传、AI 整理卡、发布公共资源、撤回、删除 |
| 测评中心 | 272 道题库（188 道已校验，其中 160 道已校验客观题可自动组卷）；AI 智能组卷；服务端判分；错题本 0~5 星重要度与掌握状态；题库优先 AI 搜题；错题跳转资源库查资料 |
| 账号与个性化 | 注册/登录、Session 会话、学生/教师身份档案（年级/专业/学科）；用户数据隔离；按身份推荐资源 |
| 班级组织 | 创建班级、邀请码加入、成员管理、公告、班级资源、班级任务与提交 |
| 离线与可信 | 后端不可达时自动进入离线演示并标注「演示口径」；AI 输出区分真实 AI / 规则兜底 / 演示口径；事实锚定 grounding v2 拦截材料外实体与术语错配；旧错误缓存自动失效或隐藏 |

## 技术栈（实际实现）

- 后端：Python 3.12、FastAPI、Uvicorn、Pydantic、SQLite（`server/data/classlens.sqlite3`）、本地媒体文件存储。
- 前端：原生 HTML/CSS/JavaScript（零构建、零 CDN），响应式布局（1440 / 900 / 390），IndexedDB 本地缓存；7 个页面：`index.html`、`lesson.html`、`resources.html`、`assessment.html`、`classes.html`、`account.html`、`record.html`。
- AI 服务：DashScope `qwen-plus`（文本/大纲/学伴）、`qwen3-vl-plus`（OCR/视觉）、`paraformer-v2`（ASR）；可选本地 FunASR 子进程（`ASR_PROVIDER=funasr`）；无密钥时可切 mock 演示。
- 契约与测试：OpenAPI 3.0.3 `v0.7.0-draft`；pytest 契约测试、Playwright e2e、选择器兼容检查、对比度网格检查。
- 当前部署形态：单机/小规模模块化单体；所有 AI 调用在服务端执行，浏览器不接触 API Key。

## 快速开始

1. 安装后端依赖（推荐使用独立虚拟环境）：

   ```powershell
   .venv\Scripts\python -m pip install -r server\requirements.txt
   ```

2. 配置：复制 `.env.example` 为 `.env` 并填入所需配置；或使用 `tools\start_backend.py` 读取 `classlens.env`。关键环境变量：
   - `AI_PROVIDER=dashscope|mock`
   - `ASR_PROVIDER=cloud|funasr|mock`
   - `OCR_PROVIDER=dashscope-vl|mock`
   - `OUTLINE_PROVIDER=dashscope|mock`
   - `DATA_DIR`（默认 `server/data`）

3. 启动后端（端口 8000）：

   ```powershell
   .venv\Scripts\python tools\start_backend.py --port 8000
   # 或：.venv\Scripts\python -m uvicorn server.app:app --host 127.0.0.1 --port 8000
   ```

   探活：`GET http://127.0.0.1:8000/healthz`；接口文档：`http://127.0.0.1:8000/docs`。

4. 启动前端静态服务（端口 8090）：

   ```powershell
   .venv\Scripts\python tools\static_server.py 8090 web
   ```

   浏览器打开 `http://127.0.0.1:8090/index.html`。后端不可达时前端自动降级离线演示。

## 测试与验证

```powershell
# 契约测试（最近记录：121 passed）
.venv\Scripts\python -m pytest tests\contract -q

# 离线/在线 e2e（最近记录：19 passed, 2 skipped）
$env:CLASSLENS_PORT='8095'; Set-Location tests\e2e
node ..\..\node_modules\@playwright\test\cli.js test --config playwright.config.js

# 选择器兼容检查（119/119）与对比度检查（FAIL=0）
node tools\redesign_compat_check.mjs
.venv\Scripts\python tools\contrast_grid.py
```

真实 DashScope 链路验证记录：课时 `les_20261223_211`（LoadRunner 课堂视频，9 页、53 句）生成 AI 速览（LoadRunner 主题、5 条带原句/画面引用）、3 题随堂自测、9 页 v5 逐页笔记（64.1 秒）与新 PPT deck；旧错误 PPT 返回 `409 DECK_STALE` 并隐藏。

## 目录结构

| 路径 | 内容 |
|---|---|
| `server/` | FastAPI 后端 27 个 Python 文件：`app.py` 路由入口；`pipeline.py`/`alignment.py`/`asr.py`/`slides.py`/`video.py` 课堂流水线；`ai.py`/`grounding.py`/`study_notes.py`/`deck.py` AI 学习产出与事实锚定；`resource_lib.py`/`resource_taxonomy.py`/`resources.py`/`recommend_lib.py` 资源库与推荐；`assessment_lib.py`/`assessment.py` 测评与错题；`auth_lib.py`/`account.py`/`class_lib.py`/`classes.py` 账号与班级；`storage.py` SQLite 存储与迁移 |
| `web/` | 7 个页面与 15 个 JS 模块、样式与离线演示数据；`web/js/api.js` 统一 API/离线回退 |
| `tests/` | `tests/contract/` 契约测试（含 `test_grounding_systemic.py` 11 组系统性回归）；`tests/e2e/` Playwright 端到端测试 |
| `tools/` | 静态服务、启动器、契约/对比度/兼容检查、夹具与验证脚本 |
| `docs/contract/openapi.yaml` | 接口契约唯一来源（v0.7.0-draft） |
| `docs/reports/` | 各阶段设计、测试与真链路验证报告与截图（最新：`2026-12-23-grounding-v2.md`） |
| `docs/CHANGELOG.md` | 接口与版本变更流水 |
| `.env` / `server/data/` | 本机配置与真实运行数据，已 `.gitignore`，不入仓库/分享包 |

## 匿名与隐私

- 仓库提交身份与文档使用匿名团队名 `Team Mirror` / `ClassLens Team`，不写学校名称、成员姓名、学号、电话、邮箱等个人信息。
- `.env`、API Key、真实数据库、上传素材与音频不进入 Git；音频默认 `ephemeral`（任务结束服务端删除）。
- 提交参赛材料前需执行匿名与敏感信息扫描（见 `docs/reports` 与参赛材料包中的合规检查报告）。

## 已知限制与后续计划

- 当前为响应式 Web H5，尚未交付 Android 原生客户端；移动端可直接使用浏览器访问。
- 当前单机 SQLite + 本地文件存储，面向演示与小规模试用；大规模部署需替换持久化存储、引入任务队列与反向代理/HTTPS。
- AI 生成质量依赖外部大模型与课堂素材质量，已通过 grounding、证据绑定、答案复核、规则兜底与三态标注降低风险，但仍需真实用户试用与更大样本验证。
- 详细阶段报告见 `docs/reports/`，最新系统性改造见 `docs/reports/2026-12-23-grounding-v2.md`。