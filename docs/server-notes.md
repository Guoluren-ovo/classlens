# ClassLens 后端服务笔记（server-notes）

契约版本：**v0.2.1（2026-12-16 冻结）**（来源：Desktop `03_接口契约/openapi.yaml`，只读；入仓快照 `docs/contract/openapi.yaml` 供 CI，`CLASSLENS_CONTRACT` 可覆盖；MR#4 合并后原件回写同字节）。
v0.2.1 修订已实现：`POST /api/v1/jobs` 的 409 响应体 = `allOf[Error, {jobId 必填}]`，
前端拿到已有 running 任务的 jobId 改轮询（契约测试含该断言）。

## 1. 运行

```powershell
# 工作目录 classlens/（venv 已建好，依赖已装）
cd classlens
.venv\Scripts\python.exe -m uvicorn server.app:app --host 127.0.0.1 --port 8000
```

- 默认端口 **8000**（`classlens/.env` 的 `SERVER_PORT` 可改；uvicorn 命令行优先）。
- Swagger 文档：`http://127.0.0.1:8000/docs`。
- 运维健康检查：`GET /healthz` → `{status, asrProvider, storage, contract}`。
  **非契约产品接口**，仅供冒烟/集成检查（`tools/smoke_check.py`、`scripts/smoke_daily.py`）使用。
- 环境契约：启动时读 `classlens/.env`（不存在则全默认 mock）；已存在的系统环境变量优先。
  `.env` 由用户自建（至少填 `ASR_API_KEY` 才启用 cloud 路线），代码不硬编码任何 key。

## 2. 存储选择：sqlite（WAL）+ JSON 列

- 位置：`classlens/server/data/classlens.sqlite3`，上传文件在 `server/data/uploads/`。
  可用环境变量 `CLASSLENS_DATA_DIR` 整体改目录（契约测试即用临时目录，互不污染）。
- 选型理由：单文件、事务安全、多轮询并发友好（WAL）；草案期契约常变，
  `options/result/error` 用 JSON 列存放，免频繁改表。
- 表：`lessons / assets / jobs / marks / corrections / wordlist`。
  `marks` 主键为 **(lesson_id, mark_id)** 复合键（markId 按课时编号 mk_01…，
  跨课时不冲突）；`init_db()` 内置旧库自动迁移。
- `wordlist`：纠错沉淀词按 courseId 存储，同课程后续任务自动并入热词。

## 3. ASR 适配器（server/asr.py，统一接口 transcribe(audio_path, hotwords) → 句级列表）

| provider | 状态 | 说明 |
|---|---|---|
| `mock`（默认） | 可用 | 确定性：基于 `server/samples/transcript.json`，时间轴按音频时长等比缩放（样例 250s）；含热词句 conf+0.05（上限0.99），热词效果可观测 |
| `cloud` | 需 key | DashScope 录音文件识别 REST 全流程：getPolicy→OSS 表单上传(oss:// 临时URL)→异步转写→轮询→下载句级结果。未配 `ASR_API_KEY` 明确报 `ASRConfigError`，**不静默降级**。临时URL兼容性失败的备选 realtime 路线需要 dashscope SDK（后端 venv 未装，报错信息中注明） |
| `funasr` | 已就绪 | 子进程调 `classlens/asr-venv/Scripts/python.exe server/funasr_worker.py`（torch 不进后端 venv）。funasr 1.4.29 已装好（FUNASR_SETUP_OK）。**MODELSCOPE_CACHE 必须指向 `classlens/.modelscope-cache`**（本机 `~/.cache/modelscope` ACL 拒绝访问 WinError 5，且会连带误报 "model not registered"）；worker 启动前自动设置，asr.py 子进程 env 也显式传入 |

切换只改 `.env` 的 `ASR_PROVIDER=mock|cloud|funasr`，契约与前端零改动。
任务失败 → `status=failed` + `error{code,message}`；ephemeral 策略下 **failed 同样即焚音频**。

**静音 = 合法空输入（v0.2.1 集成期语义修订，2026-12-15）**：DashScope paraformer-v2 对纯静音返回
`task_status=FAILED` + `code=SUCCESS_WITH_NO_VALID_FRAGMENT`。这不是处理失败——`CloudASR` 现在把它
（以及子任务级同 code、以及 SUCCEEDED 但句级结果为空）统一映射为**空转写 `[]`**，任务照常 `done`：
`sentences=[]`、`pages=[]`、`extensions=[]`、`trustReport` 五计数全 0 且加 `note="no_valid_speech"`，
`durationMs` 仍为真实音频时长，即焚策略照旧。其余 FAILED code（如 `INTERNAL_ERROR`）仍 → `ASR_FAILED`→`failed`。
`alignment.align_lesson` 对空句列表早退返回全 0 结果；`pipeline.assemble_result` 补 `note`。MockASR 不受影响。

**cloud 句级 confidence 语义（2026-12-15 验收注明）**：paraformer-v2 录音文件识别**不返回句级置信度**，
`CloudASR` 适配器对每句填默认常量 `conf=0.9`（`asr.py`：`float(s.get("confidence", 0.9))`），字段名 `confidence`
符合契约。这是适配器默认值而非模型真实打分——cloud 路线的 `low_confidence`（<0.6）标黄对 cloud 实际不触发；
真实句级置信度需 FunASR 路线或后续带 confidence 的 ASR。时间戳 `begin_time/end_time`→`startMs/endMs` 首尾相接、
覆盖与 wav 时长一致（lead TTS 含语音 job_d251826f 实证：3 句 2 页 0–27800ms）。

## 4. 对齐与置信度（server/alignment.py + pipeline.py）

- PageAnchor DP 从 `05_spike与评测/align_spike.py` 全量移植：回翻惩罚边（revisited）、
  gap 拓展段、回翻线索词加分，输出与 spike `sample/pred.json` 逐字段一致
  （验证产物 `server/samples/pred_port.json`）。
- 可开关参数：`allowBacktrack`、`gapThreshold`、热词（`params_from_job_options`）。
  **尺度换算**：契约 `gapThreshold=0.35` 是句向量尺度，spike 词面尺度默认 0.22，
  按 `0.22/0.35` 比例映射（与 05 README 口径一致）。
- 置信度校准：页/边界置信度 = 词面相似度 × (0.35/0.22)（锚点对齐，截断[0,1]）；
  **句子 confidence 来自 ASR，不换算**。低于 0.6 → 前端标黄（low_confidence）。
- 热词：命中句相似度 +0.15（S>0.1 时）；课程词表沉淀词自动并入。
- 疑点锚映射：落在句内优先，否则取端点距离最近句；任务完成后补交的 marks 立即写回结果。
- 拓展段 kind 启发式：板书 cues→`board`，课堂事务 cues→`digression`，其余 `other`。
- 要点为抽取式（每页相似度 top3 句），全部带 citations，可回溯。

### 消融实验（--ablation）

```powershell
.venv\Scripts\python.exe server\alignment.py `
  --slides server\samples\slides_pages.json `
  --transcript server\samples\transcript.json `
  --ablation no_backtrack --out pred_no_back.json
```

预设：`full`（默认）/ `no_backtrack` / `no_gap` / `no_cue`（关回翻线索词）/
`no_hotwords` / `all_off`。已验证 `no_backtrack`：s_14 由 backtrack 变 gap，
边界 3→2（产物 `server/samples/pred_no_back.json`）。
服务端任务也可通过 `options.allowBacktrack=false`、`options.gapThreshold` 控制。

## 5. 云端即焚（ephemeral，默认）

- 任务 done/failed 后服务端删除音频源文件，仅留文本/时间戳元数据；
  `result.audioPolicy.serverDeletedAt` 必有值。
- `GET /api/v1/media/{lessonId}/audio`：已删 → **410**；`keep` 模式支持 Range（206）。
- `DELETE /api/v1/lessons/{lessonId}/audio`：幂等 204，并回写 serverDeletedAt。
- mp3/m4a 时长无解码器，按 128kbps 估算；wav 用标准库 wave 精确读取。

## 6. 测试与冒烟

```powershell
# 契约测试（32 项，逐路由对照 openapi schema：$ref/allOf/required/enum）
.venv\Scripts\python.exe -m pytest tests\contract -v
# 结果：32 passed（2026-12-15；含静音→done 空结果 4 项）

# 每日全链路冒烟（自动复用/临时拉起服务；留痕 docs/smoke/YYYYMMDD.log）
.venv\Scripts\python.exe scripts\smoke_daily.py
# 2026-12-15 运行：17 步全 PASS，failures=0

# ASR 双轨横测骨架（12/21 正式横测用，真实音频+gold 届时提供）
.venv\Scripts\python.exe scripts\asr_bench.py --audio xx.wav --gold gold.txt --providers cloud,funasr
```

契约测试覆盖：上传(201/400/413)、建任务(202/409带jobId/422)、轮询与结果 schema、
对齐语义（3页/回翻/2个gap/可信度报告一致性）、即焚（文件不存在+410）、
疑点锚（前后写入/映射/404/400）、纠错回写+learnedWords+课程词表生效、
纠错曲线单调不增、keep+Range(206)+手动DELETE幂等、失败任务即焚、无课件全gap、热词增益、
静音→done 空结果（sentences/pages/extensions 空、trustReport 全 0+note、即焚照旧；CloudASR FAILED code 映射双向）。

## 7. 降级与偏离记录

- **无功能降级**：FastAPI 全栈安装成功，未启用纯标准库 http.server 备选方案。
- pip 网络：tuna 镜像对本机网段 403（表现为 "No matching distribution found"），
  改用腾讯镜像 `https://mirrors.cloud.tencent.com/pypi/simple/` + `--no-cache-dir` 成功。
- 契约外新增（均为运维/HTTP 标准行为，非产品功能）：
  - `GET /healthz` 运维健康检查；
  - 非法 Range → 416（HTTP 标准语义，契约未列）；
  - `Error.requestId` 为服务端附加字段（契约 Error 允许附加属性）。
- 图片课件无 OCR（契约外功能不做）：每图一页、text 为空 → 对齐全 gap，仅转写分段。
- learnedWords 为启发式差异词提取（新文本按虚词/标点切段，取旧文本没有的 ≥2 字段，≤10 个）。
- 代码与注释全匿名；未引入 RAG/多语种/教师端等契约外功能。

## 8. 文件清单（后端所有权范围）

```
classlens/server/            app.py config.py storage.py pipeline.py alignment.py
                             asr.py funasr_worker.py slides.py __init__.py
                             samples/{transcript,slides_pages,gold}.json（参考样例副本）
                             samples/pred_port.json pred_no_back.json（验证产物）
classlens/tests/contract/    test_contract.py（28 项）
classlens/scripts/           smoke_daily.py asr_bench.py
classlens/docs/              server-notes.md smoke/20261215.log
classlens/conftest.py        pytest 根配置（sys.path）
classlens/.venv/             后端虚拟环境（fastapi/uvicorn/pytest/httpx/pyyaml/pypdf/python-pptx…）
```
