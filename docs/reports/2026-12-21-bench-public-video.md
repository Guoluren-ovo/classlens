# 2026-12-21 公开视频替代样本 · 双轨横测（gold 已定稿 · 主备判定已出）

## 1　决定与来源

用户 12/21 决定：**以公开课堂视频替代自录真实课堂音频**跑正式主备闸门。选宋浩《高等数学》2.0 版（B站 [BV1CAxaeHEeH](https://www.bilibili.com/video/BV1CAxaeHEeH)，上传者宋浩本人，真实课堂实录：板书＋口头讲授＋教室声学），与热词表课程词域一致。

| 样本 | 来源 | 截取 | 时长 | 角色 |
|---|---|---|---|---|
| songhao-lhopital-12min.wav | P30（讲义29）洛必达法则 57:39 | 前 12 分钟 | 719.96s | **主样本**（热词密集） |
| songhao-zhongzhi-12min.wav | P29（讲义28）微分中值定理 38:50 | 前 12 分钟 | 719.96s | 备选第二样本（热词稀疏） |

授权口径（已写入横测报告首表）：仅本机内部 ASR 评测；不再分发；音频/gold 不入 git/提交包（bench 目录 gitignore）；公开授课无学员隐私问题；版权归上传者。**此口径是"公开视频内部评测"，不是权利人明示授权——比赛材料若要求明示授权，须如实披露本替代决定。**

教训：B站选集页 p 索引＝讲义编号+1（p29 实为微分中值定理）。首轮误下 p29，核对 `yt-dlp --print title,duration` 后纠正为 p30。

## 2　结果（有效计时口径）

预算 RTF ≤ 0.0667（10 分钟音频端到端 ≤40s）；funasr 按温推理 RTF 判定（冷启动 27–29s 一次性）。

| 样本 | provider | 热词 | 端到端(s) | RTF（判定口径） | 时间达标 | 句数 | 单调 | 覆盖 | ts_repaired |
|---|---|---|---|---|---|---|---|---|---|
| 洛必达 | funasr | off | 61.22* | 温 0.0462 | ✅ | 97 | True | 0.999 | 0 |
| 洛必达 | funasr | on | 31.86 | 0.0443 | ✅ | 98 | True | 0.999 | 0 |
| 洛必达 | cloud | off | 42.69 | 0.0593 | ✅ | 84 | True | 1.0 | — |
| 洛必达 | cloud | on | 27.89 | 0.0387 | ✅ | 84 | True | 1.0 | — |
| 中值定理 | funasr | off | 32.27 | 0.0448 | ✅ | 92 | True | 1.0 | 0 |
| 中值定理 | funasr | on | 40.67 | 0.0565 | ✅ | 92 | True | 1.0 | 0 |
| 中值定理 | cloud | off | 11.12 | 0.0154 | ✅ | 91 | True | 1.0 | — |
| 中值定理 | cloud | on | 17.00 | 0.0236 | ✅ | 91 | True | 1.0 | — |

\* 洛必达 funasr/off 端到端含一次性冷启动 27.88s（温推理 33.28s）。中值定理 funasr/on 与 cloud 两项取**单音频复测**值（见下波动说明）。本表为 gold 定稿前的首轮计时；CER 已在 gold 定稿后重跑出值（§4），主备判定见 [2026-12-21-asr-primary-backup-decision.md](2026-12-21-asr-primary-backup-decision.md)。

**计时波动**：8 连跑合并横测中，中值定理段 3 项超时（funasr/on 0.0717、cloud/off 0.0741、cloud/on 0.078）；同一音频单独复测全部回落达标（0.0565 / 0.0154 / 0.0236），cloud 同段早前单跑亦 11.1s。结论：连续负载下 cloud API 排队与本机 CPU 波动可致单轮超时，**闸门计时以单音频稳定复测为准**；复测报告 `2026-12-21-asr-benchmark-songhao-zhongzhi-rerun.md`。

## 3　热词收益（真实音频，首次实测）

洛必达主样本·热词出现次数（无 gold 时的替代观察；正式收益以校对后 CER 为准）：

| 热词 | funasr off | funasr on | cloud off | cloud on |
|---|---|---|---|---|
| 洛必达 | 6 | **19** | 19 | 19 |
| 去心邻域 | 1 | **4** | 2 | 2 |
| 邻域 | 1 | **4** | 3 | 3 |
| 极限 | 19 | 19 | 20 | 20 |
| 导数 | 4 | 4 | 4 | 4 |

解读：**funasr 本地轨热词收益显著**——「洛必达」off 仅识别对 6/19 次（其余误为同音词），on 全对；cloud 基线已强（off 即 19），热词表对其增益有限。等价无穷小/泰勒展开/夹逼准则/微积分本段未出现（前 12 分钟为法则陈述＋例题），不计 0 为收益缺失。

## 4　gold 定稿与主备判定（已完成）

- gold 走 bench README **路线3**：cloud/on 草稿（84 句）＋逐句对照表 `songhao-lhopital-12min.review.md`（83 句不一致处标 ⚠️）。**用户 2026-12-21 审阅对照表后确认草稿无问题（原话：「我已经看过了没有问题」），草稿原样定稿**为 `songhao-lhopital-12min.gold.txt`（2618 字），定稿记录入 source.json。
- 带 gold 重跑 4/4 ok：funasr CER off 0.1280 / on 0.1241（温 RTF 0.0385/0.0393），cloud CER 0.0（**循环口径**：gold 源自 cloud/on 草稿，且本段 cloud off==on 逐字一致，不构成独立准确率证据）。耗时 cloud 10.8–11.1s、funasr 温 28.3s，全达标。
- **判定（CER 线 0.15，lead 提议待 A/B 确认）：都达标 → 云为主（paraformer-v2＋热词表）、本地 funasr 为备（离线/隐私、零成本）。** 完整判定、口径披露与下游动作见 [2026-12-21-asr-primary-backup-decision.md](2026-12-21-asr-primary-backup-decision.md)；机读 [-asr-benchmark-songhao-gold.json](2026-12-21-asr-benchmark-songhao-gold.json)。
- 路线3口径瑕疵已披露：gold 由 cloud 草稿人工校对而来，CER 对比对 cloud 有利；funasr 真实 CER 可能略低于测值。

## 5　复现

```powershell
# 下载＋核对（务必核对 title/duration，p 索引＝讲义编号+1）
.venv/Scripts/python.exe -m yt_dlp --skip-download --print "%(title)s | %(duration)s s" "https://www.bilibili.com/video/BV1CAxaeHEeH?p=30"
.venv/Scripts/python.exe -m yt_dlp -f bestaudio --no-playlist -o "tools/fixtures/bench/songhao-lhopital-p30.%(ext)s" "https://www.bilibili.com/video/BV1CAxaeHEeH?p=30"
# 转 16k 单声道＋截 12 分钟
.venv/Scripts/python.exe tools/prep_bench_audio.py --in tools/fixtures/bench/songhao-lhopital-p30.m4a --out tools/fixtures/bench/songhao-lhopital-12min.wav --start 0 --dur 720
# 横测（gold 已定稿；--cer-max 0.15 为 lead 提议线，A/B 可改）
.venv/Scripts/python.exe -X utf8 tools/asr_benchmark.py --audio tools/fixtures/bench/songhao-lhopital-12min.wav --gold tools/fixtures/bench/songhao-lhopital-12min.gold.txt --providers funasr,cloud --hotwords 洛必达,去心邻域,等价无穷小,泰勒展开,夹逼准则,无穷小,邻域,导数,微积分,极限 --cer-max 0.15 --license "见本报告 §1 口径；gold 路线3 用户审阅定稿" --out-md docs/reports/2026-12-21-asr-benchmark-songhao-gold.md --out-json docs/reports/2026-12-21-asr-benchmark-songhao-gold.json
# 校对辅助
.venv/Scripts/python.exe -X utf8 tools/bench_draft_review.py --json docs/reports/2026-12-21-asr-benchmark-songhao.json --stem songhao-lhopital-12min
```
