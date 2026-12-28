# ClassLens ASR 双轨横测 · 2026-12-21

协议：docs/asr-onboarding.md §3（同一段≥10 分钟已授权真实课音频＋人工校对 gold；热词开/关各一次）。

## 1　样本

| 音频 | 时长(s) | gold 字数 | 来源/授权 |
|---|---|---|---|
| songhao-zhongzhi-12min.wav | 719.96 | 缺 gold | 公开视频替代（用户 12/21 决定）：Bilibili BV1CAxaeHEeH P29 微分中值定理前12分钟，宋浩本人上传；仅本机内部评测，不再分发、不入 git；gold 待人工校对（路线3）；本文件为复测（首轮 cloud 53–56s 疑似 API 侧波动） |

## 2　结果

| provider | 热词 | 状态 | 端到端(s) | RTF | CER | gold字 | 句数 | 时间戳单调 | 覆盖 | 成本(元/节) | 备注 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| funasr | off | ok | 64.61 | 0.0897 | — | — | 92 | True | 1.0 | 0（本地） | 常驻首请求含一次性冷启动 27.55s；温推理 37.0s；温RTF=0.0514（计时按温） |
| funasr | on | ok | 40.67 | 0.0565 | — | — | 92 | True | 1.0 | 0（本地） | 常驻温启动（推理 40.67s） |
| cloud | off | ok | 11.12 | 0.0154 | — | — | 91 | True | 1.0 | 0.0576 |  |
| cloud | on | ok | 17.0 | 0.0236 | — | — | 91 | True | 1.0 | 0.0576 |  |

## 3　判定口径

- 耗时预算：10 分钟音频端到端 ≤40 s ⇒ RTF ≤ 0.0667（本表直接可比）。
- funasr 常驻 worker 冷启动约 25–28 s 为一次性开销；产品路径为温启动，首请求的计时判定按温推理 RTF（见备注「温RTF」）。
- CER：编辑距离/gold 字数，去空白与标点（tools/cer.py）。阈值未指定：本次只报数值，达标线由 A/B 依计划书口径定。
- 成本：云按官方单价（paraformer-v2 0.00008 元/秒）× 音频秒数折单节；本地 0 元（电费忽略）。月免费额度 36000 秒，额度内实付 0。
- 主备判定（协议原文）：CER 与耗时双达标者为主；都达标云为主、本地为备；都不达标触发降级。

## 4　复现命令

```powershell
.venv/Scripts/python.exe tools/asr_benchmark.py --audio tools/fixtures/bench/songhao-zhongzhi-12min.wav --providers funasr,cloud --hotwords 洛必达,去心邻域,等价无穷小,泰勒展开,夹逼准则,无穷小,邻域,导数,微积分,极限
```
