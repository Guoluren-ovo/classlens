# 课镜 ClassLens · 视频链真 ASR/OCR ＋ 静音录屏笔记兜底（2026-12-22）

> 触发问题：用户上传「软件测试」录屏后，课时笔记仍是高数（洛必达法则）演示内容。
> 结论：**根因是真链路没接通（ASR/OCR 走 mock）＋ 录屏本身是无声视频（数字静音）**。
> 本分支把视频链转写/画面 OCR 切到真实模型，并给「无语音句」的静音录屏补上「画面 OCR → 笔记要点 → AI 速览/自测/学伴」兜底链。

## 1. 一句话结论

- 真 ASR（DashScope `paraformer-v2`）＋ 真 OCR（`qwen3-vl-plus`）已接通：用户 5 分 19 秒软件测试录屏
  66s 跑完，15 帧全部真实 OCR（HPE VuGen / WebHttpHtml5 / web_url / web_submit_data…），`ocrProvider=dashscope-vl`；
- 该录屏音轨是**全程数字静音**（ffmpeg volumedetect：mean/max = −91.0 dB，30,652,414 采样全零），
  真 ASR 合法返回 0 句（不再编造高数句子）；
- **静音也不空笔记**：无语音句的页面用画面 OCR 文本行兜底页要点（`citations=[]`，前端标「画面文字」），
  并让 AI 速览 / 随堂自测 / 学伴问答 / 计划结业测试在 0 句转写时一样能用（不伪造句子出处）；
- 回归：契约 **77 passed**；离线 e2e **13 passed / 2 skipped**；选择器兼容 **119/119**；
  真链路实测 frontend 课时页截图见 `docs/reports/real-ocr-shots/`。

## 2. 根因拆解（用户视频为什么一直没更新）

| # | 根因 | 证据 | 修复 |
|---|---|---|---|
| 1 | `.env` 原为 `ASR_PROVIDER=mock`、`OCR_PROVIDER=mock`，上传后走固定演示脚本（高数「导数定义/洛必达」句子＋投影要点） | `les_20261222_392/774` 结果 `ocrProvider=mock`，句子为 mock 文本 | 真链路配置：`ASR_PROVIDER=cloud`、`OCR_PROVIDER=dashscope-vl`、`OCR_MODEL=qwen3-vl-plus`（`.env.example` 同步注释） |
| 2 | 前端上传 `consentCloud:false` 硬编码（「仅演示口径」），后端收到未同意会把 `dashscope-vl` 静默降级 mock | `web/js/record.js` upload options；`pipeline.run_video_job` `if ocr_provider=='dashscope-vl' and not consent: ocr_provider='mock'` | `record.html` 新增「同意音轨＋帧发阿里云百炼」勾选（默认勾选，可取消）；`record.js` 按勾选传 `consentCloud` |
| 3 | OCR 模型名 `qwen-vl-max` 在本机 key **404 Model not exist**（实测 `qwen-vl-max-latest / qwen-vl-plus / qwen2.5-vl-* / qwen3-vl-flash` 等均 403/404） | `.tmp/probe_vl_models.py` 实测，`qwen3-vl-plus` 200 | `DashscopeVLOCR`：默认模型 `qwen3-vl-plus`（`config.OCR_MODEL` 可配）；qwen3 关思考 `enable_thinking:false`＋`max_tokens:2000`（默认输出长 reasoning 会被截断 JSON） |
| 4 | qwen3-vl 输出不稳定：偶发 `"text"` 是**行数组**（实测板书帧 17 行）、偶发截断 JSON、偶发把 `\n` 双重转义成字面量（整屏挤成一行、标题变千字长串） | 首跑 `real03` → `OCR_FAILED: text 非字符串`；`.tmp/diag_ocr_raw.py` 17 帧逐帧定位 `vp_07_board.png` text=list | `DashscopeVLOCR` 解析容错：list→按行拼接、`strict=False`、截断时剥 `{"text":"` 外壳降级原文（置信度 0.5 → 前端挂低置信）、无真换行时把字面 `\n` 还原成换行；**不编造、不失败** |
| 5 | 用户录屏音轨是**数字静音**（不是 ASR bug）：`demux_audio` 解出 319s/16kHz wav，前 60s `rms=0/peak=0`，全片 volumedetect `mean=max=-91.0dB`（30,652,414 采样全落 91dB 直方图桶） | `.tmp/probe_audio.py`；直调 CloudASR 返回 `NO_VALID_FRAGMENT` 合法空 | 真 ASR 合法返回 0 句（`trustReport.note="no_valid_speech"`），**由画面 OCR 兜底笔记**（见 §3） |
| 6 | 同一课时重跑任务（上次失败/重试）在 Windows 报 `WinError 183`：`seg_001.png -> vp_01.png` 目标已存在 | 复测 `real03` 第 2 次 → `PIPELINE_FAILED` | `extract_keyframes` 改用 `Path.replace`（os.replace 覆盖）；补契约用例 |
| 7 | 静音/0 句时 AI 全链停摆：`auto_produce` / `_ensure_auto_quiz` 以 `sentences` 非空为门槛；`MockAI.lesson_brief` 0 句返回空要点 | 读 `learning.py:152-208`、`ai.py MockAI` | 见 §3.2 |

## 3. 交付内容

### 3.1 视频链真 ASR / 真 OCR

- `server/config.py`：新增 `OCR_MODEL`（默认 `qwen3-vl-plus`）。
- `server/ai.py` `DashscopeVLOCR`：模型名可配（默认 `qwen3-vl-plus`）；`max_tokens:2000`＋`enable_thinking:false`（qwen3 系）；解析容错（行数组 / `strict=False` / 截断剥壳降级 / 字面 `\n` 还原）。
- `server/pipeline.py` `run_video_job`：OCR 4 路并发（`ThreadPoolExecutor(max_workers=4)`，pool.map 保序；真模型单帧 ~11-22s，15+ 帧串行会超 5 分钟）；mock 或单帧仍串行。
- `web/record.html` / `web/js/record.js`：review 面板新增云端同意勾选（默认勾选，切重录自动隐藏）；上传按勾选传 `consentCloud`。
- `.env.example`：补 `OCR_PROVIDER`、`OCR_MODEL` 注释；`tests/contract/test_contract.py` 补 `AI/OUTLINE/OCR` 的 `setdefault("…","mock")`，防本机 `.env` 真模型配置泄漏进离线契约测试。

### 3.2 静音录屏（0 句转写）笔记 / AI 兜底

- `server/pipeline.py` 新增 `_text_points(text, title, limit=3)`：页无句子时取画面 OCR（或课件页）文本行作要点，
  **跳过与页标题重复的首行**，每行 ≤80 字，`citations: []`（不伪造 `s_*` 句 id——契约 `Point.citations` 允许空数组）。
- `web/js/lesson.js` `renderPages`：无句子出处的要点在行尾标 `画面文字` 徽章（title 提示「来自画面 OCR 文本（本页无语音句，无句子出处）」）。
- `server/learning.py`：`_ctx_material_texts / _ctx_has_material`；`auto_produce`、`_ensure_auto_quiz`、`plan_test` 在 `sentences=[]` 时回退页面要点（OCR）作为速览/出题素材 → 静音录屏仍自动产出 AI 速览＋3 题随堂自测＋可结业测试。
- `server/ai.py`：`MockAI.lesson_brief / chat` 对 0 句课时用页面要点出速览与回答（不伪造句子出处）；`DashscopeAI.lesson_brief / chat` 提示词补「若 sentences 为空，依据 pages[].title/points（画面 OCR 文字），sentenceId 填 null / citations 返回空数组」。
- `web/js/ai.js`：`renderBrief` 时按 `brief.provider` 同步校正学伴徽章（真模型下不再先闪「演示口径」）。

### 3.3 契约测试

- `tests/contract/test_video_deck.py` 新增：
  - `test_silent_video_pages_use_ocr_text_points`：静音（0 句）＋ OCR 文本 → 每页要点来自 OCR、`citations==[]`、首行不重复作要点、schema 合法；
  - `test_extract_keyframes_rerun_same_lesson_overwrites`：同目录重跑关键帧不因残留 `vp_NN.png` 失败。
- `tests/contract/test_ai_copilot.py` 新增 `test_silent_ocr_lesson_brief_chat_and_quiz`：0 句＋页面 OCR 要点 → `GET /brief` 200（要点 `sentenceId=null`、关键词非空、自动 3 题自测）、`POST /chat` 200（`citations=[]` 且回答非空）。

## 4. 验证记录（全部本机实测，2026-12-22）

### 4.1 回归

| 项 | 命令/范围 | 结果 |
|---|---|---|
| 契约测试（离线 mock） | `pytest tests/contract -q` | **77 passed**（16.0s，含 2 条新静音/重跑用例） |
| 离线 e2e | `playwright test --config tests/e2e/playwright.config.js` | **13 passed / 2 skipped**（在线门控 2 条按设计 skip） |
| 选择器兼容 | `node tools/redesign_compat_check.mjs` | **119/119 PASS** |

### 4.2 真链路端到端（用户原始无声录屏）

- 输入：`屏幕录制 2026-12-22 104536.mp4`（90,934,692 B、319.3s、H.264 1152×726、AAC 48k 立体声但**全静音**）。
- 环境：`ASR_PROVIDER=cloud`、`OCR_PROVIDER=dashscope-vl`、`OCR_MODEL=qwen3-vl-plus`、`AI_PROVIDER=dashscope`；`consentCloud=true`。
- 结果课时：`les_20261222_real04`（job `job_77ee11f2`），脚本 `.tmp/real_video_probe4.py`，结果 `.tmp/real_video_probe4_result.json`。

| 阶段 | 结果 |
|---|---|
| 上传 | 201，0.4s，asset `ast_a10e193f` |
| 任务 | `done` 100%，**66.1s**（transcribing 15% → framing 35% → ocr 50% → done） |
| 结果 | `durationMs=319296`，`ocrProvider=dashscope-vl`，`sentences=0`，`visualPages=15`，`pages=15` |
| 画面 OCR | 15 帧全部真实文字：HPE Virtual User Generator / WebHttpHtml5 / `web_url()` / `web_submit_data()` / `lr_think_time()` / `web_add_header` / WorkBuddy 5.5.6 …；页标题为 OCR 首行（换行还原后不再有千字长标题） |
| 页要点（OCR 兜底） | 15 页 × 3 条＝45 条，全部 `citations=[]`，前端 `.point` 均带 `画面文字` 徽章；样例：第1页「① 您现在可以使用 Web - HTTP/HTML 协议录制任何应用程序。」 |
| AI 速览 | `GET /brief` 200（20.7s，`provider=dashscope`，真实AI）：headline「HPE VuGen Web-HTTP/HTML协议录制能力与脚本配置要点」，4 条要点 `sentenceId=null`，keywords `[VuGen, Web-HTTP/HTML, 协议录制, HTTP头, SSL配置]`，自动随堂自测 `qz_f37453e9`（3 题），nextAction=开始自测 |
| 问答学伴 | `POST /chat` 200（26.6s，`provider=dashscope`）：依据页面 1/4/6/7/8/9/10 回答录制能力与脚本配置，`citations=[]`（静音无句，不伪造出处）＋ 3 条追问建议 |
| 前端课时页 | Playwright 实拍：`#ai-brief-card` 显示「真实AI」、15 张 `.page-card` 要点带「画面文字」、`#visual-pages-card` 在、AI 学伴卡在；无控制台报错（唯一 404 为首次 `GET /plan` → 前端按设计静默 `POST /plan` 201） |

### 4.3 截图

- `docs/reports/real-ocr-shots/lesson-les_20261222_real04-notes.png`（首屏：AI 速览＋笔记要点＋学伴）
- `docs/reports/real-ocr-shots/lesson-les_20261222_real04-full.png`（整页）

## 5. 诚实口径与已知限制

- **静音录屏没有句子可引用**：`sentences=[]` 是视频本身无音轨声音的真实结果；所有要点/速览/回答的依据是**画面 OCR 文字**，
  所以 `citations` / `sentenceId` 一律为空/null，前端标「画面文字」；想获得「老师原话＋句子出处」需录制带系统/麦克风声音。
- **耗时**：真模型视频链约 66~75s/15 帧（qwen3-vl-plus 4 并发 ~11-22s/帧）；OCR 偶发低置信（如板书/局部截屏），前端自动挂 `low-confidence` 标黄。
- **mock 口径不变**：`ASR_PROVIDER=mock / OCR_PROVIDER=mock / AI_PROVIDER=mock` 仍可离线跑，徽章显示「演示口径」；
  82 条旧契约语义不变（`Point.citations` 仍为字符串数组，静音页为空数组，不新增字段）。
- **前提**：云端 OCR 需在上传页勾选「同意音轨＋帧发阿里云百炼」（默认勾选）；未勾选时 `dashscope-vl` 仍按原契约降级 mock 并写审计 `consent_cloud=0`。