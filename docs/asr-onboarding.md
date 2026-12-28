# ASR 接入指南（内部工作文档，匿名）

版本 v2 ｜ 2026-12-21 ｜ 配套 classlens/.env.example 与 server/asr.py 适配器

## 0　结论与现状

- 适配器三态：`ASR_PROVIDER=mock|cloud|funasr`。统一接口 `transcribe(audio_path, hotwords) -> [{text, start_ms, end_ms, conf}]`，切换只改环境变量＋重启后端，前端与契约零改动。
- 现状（12/21）：三态全部就绪。cloud 已配 Key 并两次实测走通（12/16 集成、12/21 演练，paraformer-v2＋oss 临时 URL 路线**兼容性实测通过**，即 §1 的 12/21 验证点③）；funasr 本地路线安装完成并实测（见 §2 常驻 worker）；mock 默认全链路可跑。cloud 热词表已创建并配置（vocab-classlens-2352a788ad2e4591a76f045cfd0c2faa，10 词课程词表，status OK，on-run 验收 2/2 ok，见 docs/reports/2026-12-21-cloud-vocab-verify.md）。
- 主备定案：**12/21 正式闸门已通过**——公开视频替代样本（宋浩洛必达前12min，用户决定）＋gold 用户审阅定稿（路线3），CER 线 0.15（lead 提议待 A/B 确认）下双轨双达标 → **云为主（paraformer-v2＋热词表）、funasr 本地为备（离线/隐私、零成本）**。判定与口径披露：docs/reports/2026-12-21-asr-primary-backup-decision.md。代码默认 mock（离线优先/e2e），运维 classlens.env 已 cloud；funasr 为备份与隐私模式。合成/拼接演练音只验证链路与计时，不作 CER 判定。

## 1　路线A：云 ASR（DashScope／阿里云百炼，paraformer-v2）

用户操作步骤（约 3 分钟）：
1. 打开百炼控制台 https://bailian.console.aliyun.com ，用阿里云账号登录（需实名认证；无账号先注册）。
2. 开通模型服务（首次进入按提示同意协议即可）。
3. 控制台右上角「API-KEY 管理」→ 创建 API-KEY → 复制 `sk-` 开头字符串。
4. 二选一交付：把 key 贴给实现者；或自行写入 `classlens/.env` 的 `ASR_API_KEY=`（.env 不入仓库/提交包）。

实现者接线（无需用户参与）：
- 录音文件识别 REST 不支持 base64/本地文件，仅收公网 URL（官方 FAQ 明确）。解法：百炼**免费临时存储**——先 `GET /api/v1/uploads?action=getPolicy&model=paraformer-v2` 拿 OSS 上传凭证，表单上传音频得 `oss://` 临时 URL（48 小时有效、≤1GB、与模型和主账号绑定），再调转写时带 `X-DashScope-OssResourceResolve: enable` 头。任务为异步：`POST /api/v1/services/audio/asr/transcription`（头 `X-DashScope-Async: enable`）→ 轮询 `GET /api/v1/tasks/{task_id}` → 取 transcription_url 内句级时间戳。
- 若临时 URL 与 paraformer-v2 兼容性实测不通（12/21 验证点），降级 `paraformer-realtime-v2` WebSocket 流式：本地音频切块直推，无需任何 URL。
- 热词：百炼热词表 vocabulary_id（.env 的 ASR_HOTWORD_VOCAB_ID）；课程词表由 A 维护。管理工具 tools/hotword_vocab.py（create/get/list/delete；密钥进程内读 classlens.env 绝不打印；API＝POST /api/v1/services/audio/asr/customization，model=speech-biasing，input.action=create_vocabulary/query_vocabulary/list_vocabulary/delete_vocabulary）。现表 vocab-classlens-2352a788ad2e4591a76f045cfd0c2faa：洛必达/去心邻域/等价无穷小/泰勒展开/夹逼准则 weight 4＋无穷小/邻域/导数/微积分/极限 weight 3，lang=zh，target_model=paraformer-v2（须与转写模型一致）。
- 即焚口径：我方服务端任务结束删音频；百炼临时 URL 48h 自动失效。第三方云处理事实须写入授权书告知条款（06 材料修订点）。

成本与额度（华北2，官方价格页）：
| 模型 | 单价 | 免费额度 | 45 分钟课折合 |
|---|---|---|---|
| paraformer-v2 录音文件识别 | 0.00008 元/秒 | 36,000 秒（10 小时）/月，每月 1 日发放、有效期 1 个月 | 0.216 元（额度内 0 元） |
| paraformer-realtime-v2 实时 | 0.00024 元/秒 | 同上 10 小时/月 | 0.648 元（额度内 0 元） |
开发＋内测总量（spike＋横测＋5 人内测≈4~6 小时）在月度免费额度内。计划书【0.05–0.2】元/节占位以横测实测替换（0.216 略高于上限，照实改）。

## 2　路线B：FunASR 本地（paraformer-zh，零 key、音频不出本机）

实现者执行（用户零操作）：
1. `classlens/asr-venv` 独立 venv；`pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu`（CPU wheel 约 200MB，避免默认 CUDA 包 2.5GB）；`pip install funasr modelscope`。
2. 首次 `AutoModel(model='paraformer-zh', vad_model='fsmn-vad', punc_model='ct-punc', device='cpu')` 自动从 ModelScope 下载权重约 1.2~2GB；paraformer-zh 实为 SeACo-Paraformer-large（220M，带热词分支）。**本机 ~/.cache ACL 异常，权重缓存必须设 `MODELSCOPE_CACHE` 指向工作区（classlens/.modelscope-cache）**；tools/setup_funasr.py 已用 os.environ.setdefault 内置该默认，funasr_worker 子进程须带同样环境变量。
3. 验证脚本 classlens/tools/setup_funasr.py：静音 wav 跑通＋hotword 参数接受 → 打印 FUNASR_SETUP_OK。
4. 后端 FunASR 适配器以子进程调 asr-venv 的 worker（server/funasr_worker.py），torch 不进后端 venv。

常驻 worker（12/21 落地，server/asr.py FunASR）：
- 动机：冷启动（import＋三模型加载）实测约 25–28 s；10 分钟课音频温推理约 25–35 s。若每任务都付冷启动，端到端 ≈53 s 顶穿 ≤40 s 预算。故 worker 以 `--serve` 常驻：模型只加载一次，stdin 逐行请求 `{"audio","hotwords"}`、stdout 逐行应答 `{"sentences","meta","ok"}`，就绪握手 `{"ready":true,"meta":{"load_s"}}`。
- 实测（i9-14900HX CPU）：27.8 s TTS 样本首请求 29.3 s（含冷启动 27.7 s）、第二请求 1.58 s；**617.1 s 拼接演练音温推理 29.1–30.0 s（RTF≈0.047–0.049），在 ≤40 s 预算内**（12/21 演练横测，docs/reports/2026-12-21-asr-bench-rehearsal.md）。
- 运维：`FUNASR_SERVE=0` 强制回退一次性子进程（排查用）；常驻进程死亡自动回退；`FUNASR_TIMEOUT_S`（默认 1800）控制单请求超时；后端进程退出 atexit 收掉 worker。
- 预热（已实施）：ASR_PROVIDER=funasr 时后端 startup 后台线程预热 worker（server/app.py `_prewarm_funasr`），首节课也走温路径；`FUNASR_PREWARM=0` 关闭；预热失败只告警，首次转写懒加载重试。

本机可行性（已实测硬件）：i9-14900HX 24 核 32 线程 / 31.6GB RAM / C 盘余 188GB、D 盘余 571GB。参考社区实测：M1 Pro CPU 短音频约 4× 实时、长录音约 1.8× 实时；本机预期不低于该水平，12/21 横测出正式数（带硬件配置）。
隐私：音频全程不出本机，与"本地留存"承诺完全一致；授权书无需第三方云告知条款（若最终主轨选云则补）。
热词：generate(hotword='洛必达 偏导数 …') 直接注入，SeACo 看家能力。

## 3　12/21 双轨横测协议（定主备）

同一段 ≥10 分钟已授权真实课音频＋人工校对 gold 文本：
- 准确率：CER（字错误率，编辑距离/ gold 字数），热词开/关各跑一次；
- 耗时：10 分钟音频端到端秒数（目标 ≤40 秒，计划书占位待实测）；句级时间戳完整性；
- 成本：云按秒计费折单节课；本地记 0 元＋电费忽略；
- 判定：CER 与耗时双达标者为主；都达标云为主（生产免维护）、本地为备；都不达标触发 01 降级（换 ASR/半自动锚点）。
横测报告入 05 材料，替换计划书全部 ASR 占位。

**12/21 判定已出**：见 docs/reports/2026-12-21-asr-primary-backup-decision.md（云主本地备；CER 线 0.15 为 lead 提议待 A/B 确认；cloud CER=0 系循环口径已披露；授权书 06 云告知条款已于 12/21 审定并入，见 docs/authorization-cloud-clause-draft.md）。

## 4　FAQ

- 没有 key 也不想装本地？mock 继续跑全链路，不阻塞任何代码工作。
- pip 网络失败：首选腾讯镜像 https://mirrors.cloud.tencent.com/pypi/simple/ （实测可用）。清华 tuna 可能对校园网段 403 封禁，pip 表现为 "from versions: none"（空索引页），遇此立即换腾讯/阿里云镜像，勿反复重试 tuna。pypi.org 直连读超时亦常见。
- pip 构建 sdist 报 WinError 5 拒绝访问 pip\cache\wheels：本机用户 pip 缓存目录 ACL 异常。解法＝--no-cache-dir 并把 PIP_CACHE_DIR 指到工作区内（classlens/.pip-cache），绕开缓存目录；勿去改系统缓存 ACL。
- 模型下载报 WinError 5 拒绝访问 ~/.cache\modelscope，并连带 RuntimeError: model 'paraformer-zh' is not registered：同一 ACL 问题的第二种表现（下载失败→别名未注册，非真缺模型）。解法＝MODELSCOPE_CACHE 指工作区（见上）。funasr 1.4.29 启动时列出的 pytorch_wpe/einops/whisper 等 import 失败属可选件缺失，核心 Paraformer/SeacoParaformer 已注册，勿误判。
- ModelScope 下载慢/失败：设 MODELSCOPE_CACHE 到 D 盘；或改用 modelscope 命令行预下载后离线加载。
- key 泄露怀疑：百炼控制台禁用旧 key 重建；.env 永不入仓库（.gitignore 已列）。
- 常驻 worker 卡死不应答：stderr 是 PIPE 却无人读时，funasr 日志写满 64 KB 管道缓冲会让子进程阻塞在 write、父进程空等 stdout → 死锁。server/asr.py 已起抽干线程（deque 保留尾部供报错）。
- `model 'paraformer-zh # …' is not registered`：classlens.env 的 FUNASR_MODEL 行带行内注释，被朴素注入环境变量后整个串成了模型名。config._get 与 load_dotenv 同口径剥 `#` 注释；任何注入 classlens.env 的脚本都必须剥行内注释。
- 报错只看到 import 扫描警告、看不到真错误：funasr 启动会列几十条可选件 import 失败（正常噪声），真正的 RuntimeError 在它们上面。适配器报错尾部已放宽到 1500 字符；排查时看完整 stderr 或设 FUNASR_IMPORT_DEBUG=1。
- 句级时间戳尾部整段 start/end=0（覆盖率骤降、单调性 False）：funasr 无 sentence_info 时走兜底切句，而字级 timestamp 只覆盖发音字符（isalnum），标点/空白没有 ts（实测 2367 字文本仅 2014 个 ts）。旧实现按位置 zip 让标点挤占槽位→尾部错位归零。已修＝按字符类对齐消费 ts（server/funasr_worker.py `_transcribe` 兜底）＋`_repair_spans` 安全网（末句 end=0 用音频时长/邻句补全），修复句数经 `meta.ts_repaired` 披露。与 batch_size_s 无关（单批 3600 实测同样丢）。
