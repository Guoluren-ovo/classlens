# ClassLens ASR 双轨横测 · 2026-12-21

协议：docs/asr-onboarding.md §3（同一段≥10 分钟已授权真实课音频＋人工校对 gold；热词开/关各一次）。

## 1　样本

| 音频 | 时长(s) | gold 字数 | 来源/授权 |
|---|---|---|---|
| tts_speech.wav | 28.05 | 96 | TTS 合成音（SAPI 晓晓式女声 zh-CN，演练样本；不计入 CER 决策） |

## 2　结果

| provider | 热词 | 状态 | 端到端(s) | RTF | CER | gold字 | 句数 | 时间戳单调 | 覆盖 | 成本(元/节) | 备注 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| funasr | off | error | 57.03 | 2.0332 | 1.0 | 96 | 0 | True | — | 0（本地） | AttributeError: 'NoneType' object has no attribute 'strip' |
| funasr | on | error | 25.61 | 0.913 | 1.0 | 96 | 0 | True | — | 0（本地） | AttributeError: 'NoneType' object has no attribute 'strip' |
| cloud | off | ok | 7.73 | 0.2756 | 0.0833 | 96 | 3 | True | 0.991 | 0.0022 |  |
| cloud | on | ok | 7.5 | 0.2674 | 0.0833 | 96 | 3 | True | 0.991 | 0.0022 | cloud 热词需 ASR_HOTWORD_VOCAB_ID；未配置⇒本次等同关闭 |

## 3　判定口径

- 耗时预算：10 分钟音频端到端 ≤40 s ⇒ RTF ≤ 0.0667（本表直接可比）。
- CER：编辑距离/gold 字数，去空白与标点（tools/cer.py）。阈值未指定：本次只报数值，达标线由 A/B 依计划书口径定。
- 成本：云按官方单价（paraformer-v2 0.00008 元/秒）× 音频秒数折单节；本地 0 元（电费忽略）。月免费额度 36000 秒，额度内实付 0。
- 主备判定（协议原文）：CER 与耗时双达标者为主；都达标云为主、本地为备；都不达标触发降级。

## 4　复现命令

```powershell
.venv/Scripts/python.exe tools/asr_benchmark.py --audio tts_speech.wav --providers funasr,cloud```
