# ClassLens ASR 双轨横测 · 2026-12-21

协议：docs/asr-onboarding.md §3（同一段≥10 分钟已授权真实课音频＋人工校对 gold；热词开/关各一次）。

## 1　样本

| 音频 | 时长(s) | gold 字数 | 来源/授权 |
|---|---|---|---|
| tts_speech.wav | 28.05 | 96 | TTS 合成/拼接演练音（非真实课堂录音；仅验证链路与计时，CER 不作闸门判定） |
| tts_lecture_rehearsal.wav | 617.1 | 缺 gold | TTS 合成/拼接演练音（非真实课堂录音；仅验证链路与计时，CER 不作闸门判定） |

## 2　结果

| provider | 热词 | 状态 | 端到端(s) | RTF | CER | gold字 | 句数 | 时间戳单调 | 覆盖 | 成本(元/节) | 备注 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| cloud | off | ok | 4.16 | 0.1483 | 0.0833 | 96 | 3 | True | 0.991 | 0.0022 |  |
| cloud | on | ok | 3.78 | 0.1348 | 0.0833 | 96 | 3 | True | 0.991 | 0.0022 | cloud 热词需 ASR_HOTWORD_VOCAB_ID；未配置⇒本次等同关闭 |
| funasr | off | ok | 30.42 | 1.0845 | 0.0417 | 96 | 3 | True | 0.982 | 0（本地） | 常驻首请求含一次性冷启动 28.55s；温推理 1.81s；温RTF=0.0645（计时按温） |
| funasr | on | ok | 1.44 | 0.0513 | 0.0312 | 96 | 3 | True | 0.982 | 0（本地） | 常驻温启动（推理 1.42s） |
| cloud | off | ok | 10.89 | 0.0176 | — | — | 37 | True | 1.0 | 0.0494 |  |
| cloud | on | ok | 10.94 | 0.0177 | — | — | 37 | True | 1.0 | 0.0494 | cloud 热词需 ASR_HOTWORD_VOCAB_ID；未配置⇒本次等同关闭 |
| funasr | off | ok | 29.14 | 0.0472 | — | — | 64 | True | 0.999 | 0（本地） | 常驻温启动（推理 29.14s） |
| funasr | on | ok | 30.03 | 0.0487 | — | — | 64 | True | 0.999 | 0（本地） | 常驻温启动（推理 30.03s） |

## 3　判定口径

- 耗时预算：10 分钟音频端到端 ≤40 s ⇒ RTF ≤ 0.0667（本表直接可比）。
- funasr 常驻 worker 冷启动约 25–28 s 为一次性开销；产品路径为温启动，首请求的计时判定按温推理 RTF（见备注「温RTF」）。
- CER：编辑距离/gold 字数，去空白与标点（tools/cer.py）。阈值未指定：本次只报数值，达标线由 A/B 依计划书口径定。
- 成本：云按官方单价（paraformer-v2 0.00008 元/秒）× 音频秒数折单节；本地 0 元（电费忽略）。月免费额度 36000 秒，额度内实付 0。
- 主备判定（协议原文）：CER 与耗时双达标者为主；都达标云为主、本地为备；都不达标触发降级。

## 4　复现命令

```powershell
.venv/Scripts/python.exe tools/asr_benchmark.py --audio tools/fixtures/tts_speech.wav --audio tools/fixtures/tts_lecture_rehearsal.wav --providers cloud,funasr --hotwords 洛必达,去心邻域
```

## 5　演练注记（lead，2026-12-21）

- 本表为**修复后复跑**结果。首轮演练曾暴露 funasr 兜底切句时间戳对齐 bug：617 s 音频尾部 9 句 start/end=0（单调 False、覆盖 0.985–0.986），27.8 s 样本末句 end=0（覆盖 0.56）。根因＝funasr 字级 timestamp 只覆盖发音字符（isalnum），标点/空白无 ts（2367 字文本仅 2014 个 ts），旧实现按位置 zip 让标点挤占槽位→尾部错位归零；与 batch_size_s 无关（单批 3600 实测同样丢）。修复＝按字符类对齐消费 ts＋`_repair_spans` 安全网（server/funasr_worker.py），回归测试 tools/test_funasr_worker.py 10 项全过；复跑 617 s 单调 True、覆盖 0.999、ts_repaired=0。首轮证据留档 docs/reports/2026-12-21-asr-bench-dryrun-funasr.md（一次性子进程口径）。
- 计时结论（演练口径，非正式闸门）：10 分钟级两轨均在 ≤40 s 预算内——cloud ≈11 s（RTF≈0.018，余量大）；funasr 温启动 29.1–30.0 s（RTF≈0.047–0.049，贴近上限但达标）。冷启动 28.55 s 为一次性开销，产品已加启动预热（server/app.py `_prewarm_funasr`，ASR_PROVIDER=funasr 时后台加载）。
- CER 仅 27.8 s TTS 样本可算（gold 96 字）：funasr off 0.0417 / on 0.0312，cloud 0.0833（热词表未配，on 等同 off）。**合成音 CER 不作主备判定依据**；热词使 funasr CER 下降为预期方向（SeACo 分支）。
- 617 s 演练音为 tts_speech.wav ×22 拼接（tools/make_rehearsal_audio.py），内容重复，VAD/标点行为与真实课堂不同；正式判定仍须 ≥10 分钟真实已授权课堂音频＋人工校对 gold（投放契约 tools/fixtures/bench/README.md）。
- cloud 首轮 dry-run 曾现 74.58 s 首调用（一次性 HTTP/SDK 开销），复跑 4.16 s 恢复正常；正式横测以稳定态计时。
- 后续（同日 09:15）：cloud 热词表已创建并配置（vocab-classlens-2352a788ad2e4591a76f045cfd0c2faa，tools/hotword_vocab.py），本表「on 等同关闭」备注仅反映演练当时状态；配置后验收 2/2 ok 见 docs/reports/2026-12-21-cloud-vocab-verify.md（合成音 CER 开/关持平 0.0625，热词增益待真实音频）。
