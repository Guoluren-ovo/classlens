# 02 cloud 静音语义修复 · 2026-12-15

- 目标：验证 DashScope cloud 真调用链路（鉴权→临时存储上传→异步转写→即焚）。
- 参与：lead（AI）＋backend-dev（子代理）。
- 发现：静音音频返回 SUCCESS_WITH_NO_VALID_FRAGMENT 被映射为 job failed，违反契约「done 必有 result、failed 必有 error」中静音应属成功空结果的语义。
- 决策与修复：server/asr.py 将该码映射为 done＋空转写＋note；契约测试补 4 条静音语义断言（28→32）。理由：静音是合法输入，不应让前端进入失败重试死路。
- 验证：8001 隔离实例 CLOUD_CALL_OK×2——TTS 27.8s→3 句 2 页；静音→done 空结果＋note；pytest 32 passed。
- 产物：server/asr.py、tests/contract/test_contract.py、docs/reports/2026-12-15-asr-setup.md。
- 脱敏自检：key 仅存 classlens.env（被 .gitignore 覆盖），未入任何文档/命令行/日志。
