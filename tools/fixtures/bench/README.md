# 12/21 横测样本投放区（工具目录，样本不入库）

本目录放"ASR 双轨横测"的输入样本。**音频与 gold 文本一律不进 git**（`.gitignore` 已忽略本目录内容，只保留本 README），
避免真实课堂录音与学员信息进仓库/提交包。

## 1　需要放什么

| 文件 | 命名 | 要求 |
|---|---|---|
| 音频 | `任意名.wav`（推荐）或 `.m4a/.mp3/.mp4` | ≥10 分钟连续讲授；16kHz 及以上；已获授权（见下方"授权留痕"） |
| gold 文本 | `同名.gold.txt` | 与音频逐字对应的人工校对稿，UTF-8；标点可有可无（比对前统一去标点） |

例：`第03讲-极限.wav` + `第03讲-极限.gold.txt`

放好后跑（工作目录 `classlens/`）：

```powershell
.\.venv\Scripts\python.exe tools\asr_benchmark.py `
  --audio tools\fixtures\bench\第03讲-极限.wav `
  --providers funasr,cloud --hotwords 洛必达,去心邻域,偏导数 `
  --license "已授权：<来源>，授权人 <姓名>，<日期>"
```

产物：`docs/reports/<日期>-asr-benchmark.md`（人读）＋ 同名 `.json`（机读，入 05 材料，替换计划书 ASR 占位）。

## 2　gold 文本怎么来（三条路，按省力排序）

1. **直接用已有文字稿**：课程讲到哪一讲，若已有讲义/字幕/逐字稿，截取对应片段即可（最省力，最可信）。
2. **公开授权课堂片段**：选 CC 授权或明确允许使用的公开课，取其官方字幕作 gold（授权清晰，无需人工）。
3. **校对草稿法**（无现成文字稿时）：先用 cloud 轨转写出一份草稿（横测跑完后
   `docs/reports/<日期>-asr-benchmark.json` 里的 `hyp_text` 字段就是），人工按音频校一遍。
   **此法必须在横测报告里写明**"gold 由 cloud 草稿人工校对而来"，否则 CER 对比对 cloud 有利，属口径瑕疵。

## 3　授权留痕（比赛材料要求）

`--license` 参数会写进报告首表与 JSON。请写清：来源（自录/学校课程/公开课）、授权人、日期、范围。
自录课堂还需确认：**已取得授课教师与出镜同学同意**；音频只在本机（funasr）与百炼临时存储（cloud，48h 失效）处理。

## 4　口径提醒

- 时间戳完整性、RTF、成本由脚本自动算；CER 阈值属计划书口径，`--cer-max` 不指定时脚本只报数值不判达标。
- funasr 轨默认走常驻 worker（12/21 已落地）：首请求含一次性冷启动（`meta.cold_load_s` 单列），计时判定按温推理 RTF（备注 `rtf_warm`）；`FUNASR_SERVE=0` 可回退一次性子进程对照。
- cloud 热词要 `classlens.env` 里配 `ASR_HOTWORD_VOCAB_ID`（百炼热词表）；未配置时脚本把"热词开"标为等同关闭，不伪造热词收益。
- **计时波动**：多音频连跑时 cloud API 排队/本机 CPU 波动可致单轮超时（12/21 实测同段 cloud 11s↔56s）；不达标项先单音频复测确认，闸门计时以稳定复测为准。
- **公开视频替代自录课堂**（12/21 用户决定，样本见 docs/reports/2026-12-21-bench-public-video.md）：`--license` 须写明来源 URL/上传者/仅内部评测/不再分发/不入 git；无官方字幕时 gold 走路线3并在报告披露。B站选集 p 索引＝讲义编号+1，下载后务必 `yt-dlp --print title,duration` 核对；音频转码截段用 tools/prep_bench_audio.py（PyAV，无需 ffmpeg CLI），校对辅助用 tools/bench_draft_review.py。