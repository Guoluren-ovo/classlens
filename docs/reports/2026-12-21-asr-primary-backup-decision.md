# 2026-12-21 ASR 主备判定（12/21 正式闸门通过）

协议：docs/asr-onboarding.md §3——同一段 ≥10 分钟真实课音频＋人工校对 gold，热词开/关各一次，比 CER/耗时/成本；「CER 与耗时双达标者为主；都达标云为主（生产免维护）、本地为备；都不达标触发 01 降级」。

## 1　样本与 gold 定稿

- 主样本：宋浩《高等数学》2.0 版 P30 洛必达法则前 12 分钟（719.96s，16kHz mono），来源/授权口径见 [2026-12-21-bench-public-video.md](2026-12-21-bench-public-video.md) §1（公开视频内部评测，**非权利人明示授权**）。
- gold：`songhao-lhopital-12min.gold.txt`，2618 字（去标点空白后），84 句。路线3＝cloud/on 草稿（`bench_draft_review.py` 生成）＋逐句对照表（`songhao-lhopital-12min.review.md`）。**用户 2026-12-21 人工审阅对照表后确认草稿无问题（原话：「我已经看过了没有问题」），草稿原样定稿**，未改一字。定稿记录写入 `songhao-lhopital-12min.source.json` gold_status。
- 横测：4/4 ok（funasr/cloud × 热词 off/on），单音频稳定跑法。机读 [2026-12-21-asr-benchmark-songhao-gold.json](2026-12-21-asr-benchmark-songhao-gold.json)，人读 [同名 .md](2026-12-21-asr-benchmark-songhao-gold.md)，日志 [-run.log](2026-12-21-asr-benchmark-songhao-gold-run.log)。

## 2　结果

| provider | 热词 | CER | 端到端(s) | RTF（判定口径） | 时间达标(≤40s/10min) | 句数 | 单调/覆盖 | 成本(元/节) |
|---|---|---|---|---|---|---|---|---|
| funasr | off | 0.1280 | 54.83* | 温 0.0385 | ✅ | 97 | True / 0.999 | 0（本地） |
| funasr | on | **0.1241** | 28.28 | 0.0393 | ✅ | 98 | True / 0.999 | 0（本地） |
| cloud | off | 0.0† | 11.12 | 0.0154 | ✅ | 84 | True / 1.0 | 0.0576 |
| cloud | on | 0.0† | 10.83 | 0.0150 | ✅ | 84 | True / 1.0 | 0.0576 |

\* 含一次性冷启动 26.98s（温推理 27.73s）；产品路径为常驻温启动，计时按温 RTF（bench README §4 口径）。
† **循环口径，见 §4 披露①——不构成 cloud 独立准确率证据。**
时间戳完整性：全部单调 True、覆盖 0.999–1.0、funasr ts_repaired=0（12/21 上午修复在真实课堂音频上站住）。

## 3　判定

**CER 达标线取 0.15（lead 提议，待 A/B 确认）**：计划书未定 CER 线（工具口径「阈值属计划书口径，由 A/B 在横测后定」）。提议依据：真实课堂远场＋数学术语场景（演练合成音 0.04–0.08，真实音频 0.12–0.13 符合预期衰减）；产品定位是笔记辅助而非逐字记录，~15% 字错误可接受且可经纠错交互收敛。A/B 可用 `--cer-max <线>` 一键重判。

- funasr/on：CER 0.1241 ≤ 0.15 ✅，温 RTF 0.0393 ≤ 0.0667 ✅ → 双达标
- cloud/on：CER 0.0† ✅，RTF 0.0150 ✅ → 双达标（†披露①）
- **判定：都达标 → 云为主、本地为备。**
  - **主轨＝cloud**（百炼 paraformer-v2＋课程热词表 vocab-classlens-2352a788ad2e4591a76f045cfd0c2faa）：生产免维护、耗时余量大（11s vs 预算 40s）、成本 0.0576 元/节（月免费额度 36000s≈50 节 12min 课，额度内实付 0）。
  - **备轨＝funasr 本地**（paraformer-zh 常驻 worker＋同热词表）：离线/隐私模式、零成本、音频不出本机；CER 0.1241 与主轨差距在可接受带内。
- **稳健性**：达标线取任何 ≥0.125 的值判定不变；若 A/B 定线 <0.1241，funasr CER 不达标，云仍为主，本地「备」资格需另议（触发 01 降级讨论）。当前 0.15 线下判定对阈值选择不敏感。
- 热词收益（真实音频）：funasr CER off 0.1280 → on 0.1241（−0.4pp），「洛必达」识别次数 6→19（见叙事报告 §3）；cloud off 与 on 输出**逐字一致**（热词对本段无增益，基线已强）。生产配置两轨均开热词。

## 4　口径披露（必读，入 05 材料时须随附）

1. **cloud CER=0.0 是循环口径**：gold 由 cloud/on 草稿定稿，cloud 等于与自己的输出比对。且本段 cloud/off 与 cloud/on 转写逐字一致（热词无增益），故两行皆 0。**cloud 的真实准确率背书是「草稿经用户人工审阅确认与音频一致」，不是 CER=0**；材料中不得把 0.0 表述为独立实测准确率。
2. **funasr CER 偏保守**：以 cloud 草稿为 gold（路线3），部分「错误」可能是 cloud 的误识而非 funasr 的；用户已审阅确认草稿，缓解但不消除该偏置。funasr 真实 CER 可能略低于 0.1241。
3. **授权口径**：公开视频仅内部评测，非权利人明示授权（叙事报告 §1）；比赛材料若要求明示授权须如实披露本替代决定。
4. 计时波动口径：闸门计时以单音频稳定跑法为准（连跑波动见叙事报告 §2）。

## 5　下游动作（判定生效后）

1. **授权书 06 云告知条款启用（2026-12-21 已完成）**：A 审定通过加「不用于模型训练」句（官方隐私说明背书），已并入 06 授权书第一节「第三方语音识别服务告知」并重新生成 docx（B 评审 MR#9）；授权书尚未签署，内测前统一打印新版签署。定稿条款与事实依据见 [authorization-cloud-clause-draft.md](../authorization-cloud-clause-draft.md)。
2. **05 材料替换计划书 ASR 占位**：【40】秒 → 实测 cloud 10.8–11.1s、funasr 温 28.3s；【0.05–0.2】元/节 → 实测 0.0576（免费额度内 0）；准确率按本表＋§4 披露口径表述。机读 JSON 即本目录 -songhao-gold.json。
3. **生产默认轨**：运维 classlens.env 自 12/15 已 ASR_PROVIDER=cloud，本判定将其正式化；代码默认 mock 不变（离线优先/e2e 不依赖外网），funasr 为备份与隐私模式开关。无需代码改动。
4. 五人内测按云主轨进行；内测反馈若暴露云轨问题，备轨切换路径已就绪（ASR_PROVIDER=funasr）。

## 6　复现

```powershell
.venv/Scripts/python.exe -X utf8 tools/asr_benchmark.py `
  --audio tools/fixtures/bench/songhao-lhopital-12min.wav `
  --gold tools/fixtures/bench/songhao-lhopital-12min.gold.txt `
  --providers funasr,cloud `
  --hotwords 洛必达,去心邻域,等价无穷小,泰勒展开,夹逼准则,无穷小,邻域,导数,微积分,极限 `
  --cer-max 0.15 `
  --license "见 docs/reports/2026-12-21-bench-public-video.md §1 口径；gold 路线3 用户审阅定稿" `
  --out-md docs/reports/2026-12-21-asr-benchmark-songhao-gold.md `
  --out-json docs/reports/2026-12-21-asr-benchmark-songhao-gold.json
```

gold/音频不入 git（bench 目录 gitignore）；本报告与横测 md/json/log 入仓。
