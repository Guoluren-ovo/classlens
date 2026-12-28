# 04 在线 e2e provider-aware 改造 · 2026-12-15

- 目标：在线 e2e 在 mock 与 cloud 双 provider 下都可跑且断言口径正确（静音 fixture 在 cloud 下会误报）。
- 参与：lead（AI）派单＋frontend-dev（子代理）实施。
- 决策：spec 开头 GET /healthz 取运行时 asrProvider（重启中最多等 60s）；mock→sample_audio.wav 严格动态断言，cloud/funasr→tts_speech.wav 放宽（句/页>=1、低置信/拓展/回翻有则校验结构）；疑点锚 atMs cloud 取 min(30000, durationMs-2000)；CLASSLENS_API_BASE 覆盖（兼容旧 API_ORIGIN），addInitScript 预置 localStorage['classlens.apiBase']（键名核对 web/js/api.js:13）。未改 web/ 业务代码与 server/。
- 验证（三跑均 exit 0）：A 默认 4 passed/1 skipped；B 在线 cloud 5 passed——les_20261215_253/job_31664e51，28050ms、3 句 2 页（页号非连续合法）、回跳 15.108s 误差 0、mk_01→s_3、applied=1＋wordlistUpdated=true、刷新恢复一致、CORS 19 调用零报错；C 在线 mock（8002 隔离）5 passed——15 句 3 页、s_8:0.55 标黄、s_14 回翻挂 p2、回跳 16.8s 误差 0、CORS 17 调用。临时 8002 跑完已 kill，常驻 8000 cloud 未受影响。
- 数据观察（非 bug）：cloud 对 28s TTS 只覆盖部分课件页；全 3 页覆盖需更长真语音 fixture，留待 12/21 真实音频横测一并解决。
- 产物：tests/e2e/online.spec.js、tests/e2e/README.md、docs/reports/2026-12-15-e2e.md＋e2e-provider-{default,cloud,mock}.log。
- 脱敏自检：证据 JSON 仅虚构 lessonId/jobId 与相对路径。
