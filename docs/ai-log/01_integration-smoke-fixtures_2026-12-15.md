# 01 集成冒烟与 fixture 修复 · 2026-12-15

- 目标：MVP 对真后端跑通端到端冒烟（上传→任务→对齐→笔记→纠错→即焚），并核对页级对齐语义不变量。
- 参与：lead（AI）＋backend-dev（子代理）。
- 发现：冒烟 fixture 原为英文标题 PDF，与中文 mock 转写词面相似度≈0 → 全 gap、pages=[]。判定后端行为符合契约（gap 归 extensions），缺陷在 fixture。
- 决策与修复：tools/make_fixtures.py 改产 3 页中文 TXT 课件（server/slides.py 原生支持 `---` 分页）＋60s 静音 wav；smoke_check/probe 改上传 sample_slides.txt；删除英文 PDF fixture。理由：中文页文本与 mock 转写词面匹配才能验证 forward/backtrack/gap 三态。
- 验证：SMOKE_OK les_smoke_aa0a1231 job_2ff572ba，15 句 3 页；s_14「回到上一页」→backtrack 且 p2 revisited=true；s_9/s_15 → extensions（digression/board）pageNo=null；trustReport 计数自洽；done 后 media 410＋serverDeletedAt＋DELETE 幂等 204。
- 产物：tools/make_fixtures.py、tools/smoke_check.py、tools/probe_pages.py、docs/reports/2026-12-15-integration.md。
- 脱敏自检：无姓名/校名/密钥/真实音频；路径相对。
