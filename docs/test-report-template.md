# ClassLens 测试与性能报告（模板 v1，实测后替换【】占位）

日期：【实测日期】｜ 代码版本：【git hash / 冻结标签】｜ 匿名检查：通过/不通过

## 1　契约测试（pytest tests/contract）

- 命令：`.venv\Scripts\python -m pytest tests/contract -q`
- 结果：【N passed / M failed】，覆盖 openapi v0.2 九端点与 409/410/413/422 分支。
- 失败清单与处置：【无 / 列表】。

## 2　集成冒烟（tools/smoke_check.py）

- 命令：`python tools/smoke_check.py`（mock 默认）
- 结果：【SMOKE_OK lesson=… sentences=… pages=…】；即焚验证：media 410＋audioPolicy.serverDeletedAt 有值。
- 真实 ASR 复跑（funasr / cloud 各一次）：【结果行】。

## 3　端到端（Playwright tests/e2e）

- 命令：`npx playwright test tests/e2e`
- 场景：上传→课中疑点锚→轮询→笔记页渲染→标黄→回跳播放（IndexedDB 副本）→纠错占位→离线降级横幅。
- 结果：【N passed】；截图存证：【路径】。

## 4　性能（带硬件配置，评委可复现）

硬件：i9-14900HX 24C/32T / 32GB RAM / Windows / Python【版本】。
| 指标 | 目标（计划书占位） | 实测 |
|---|---|---|
| 10 分钟音频转写端到端 | ≤【40】秒 | 【秒】（funasr cpu / cloud 各一行） |
| 页级对齐＋笔记生成 | ≤【10】秒 | 【秒】 |
| 45 分钟全课端到端 | ≤【5】分钟 | 【秒】 |
| 服务端峰值内存 | ≤【2】GB | 【MB】 |
| 前端首屏（本地静态） | ≤【1】秒 | 【毫秒】 |
方法：同一段已授权真实课音频重复 3 次取中位数；计时含上传不含网络等待（cloud 另记上传耗时）。

## 5　ASR 双轨横测（12/21，定主备）

同音频＋人工校对 gold：`python tools/cer.py gold.txt hyp_cloud.txt --hotwords …` 与 funasr 各跑（热词开/关）。
| 路线 | CER | 热词召回 | 10min 耗时 | 单节课成本 |
|---|---|---|---|---|
| cloud paraformer-v2 | 【】 | 【】 | 【秒】 | 0.216 元（额度内 0） |
| funasr paraformer-zh | 【】 | 【】 | 【秒】 | 0 元 |
判定：CER 与耗时双达标者为主；都达标云为主、本地为备；都不达标触发降级预案。结论：【主/备】。

## 6　扫查清单（1/11 三扫查复用）

- 匿名：全仓库 grep 姓名/学号/校名/联系方式＝0 命中；示例数据虚构。
- 占位：提交包内【】＝0（本模板与计划书待实测项在冻结前替换完毕）。
- 隐私：ephemeral 默认；.env/音频/venv 不入提交包（.gitignore 核对）。