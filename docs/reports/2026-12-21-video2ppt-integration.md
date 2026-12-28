# 2026-12-21 · P1 视频→PPT（R1/R2/R3）集成验收记录

> 分支 feat/video2ppt-1221；MR#12 待创建。后端 backend-video、前端 frontend-video 两子代理并行实施，lead 集成门统一验收。

## 门禁数字
| 门 | 命令/口径 | 结果 |
|---|---|---|
| 契约单测 | `.venv\Scripts\python.exe -m pytest tests/contract -q` | **62 passed**（既有 46＋新增 16），12.7s |
| 集成 smoke | `.venv\Scripts\python.exe tools/smoke_video_deck.py`（8000 常驻 mock） | **28 asserts PASS** |
| e2e 默认离线 | `pnpm e2e --output=test-results-video-deck`（CLASSLENS_PORT=8090） | **11 passed / 2 skipped**，56.1s（既有 8＋video-deck 3；skip=online 门控＋video-deck 在线占位→后补真） |
| e2e 在线门控 | `CLASSLENS_ONLINE=1` online.spec＋video-deck.spec | **4 passed / 1 skipped**，40.6s；CORS PASS（ACAO=* 17 调用零报错） |
| mockup 自检 | `node tools/preview_shot.mjs`（8092） | focusInModal/modalClosed/scrollW=390/零 console error 全绿 |
| 对比压测 | `python tools/contrast_grid.py` | 44 对全 PASS（修 3 处：亮控件边框 #8A94A6、暗控件边框 #64708A、暗主按钮填充 #3B63F0） |

## 关键集成证据
- 上传 sample_video.mp4 → 201 durationMs=12000；video2lesson job done；sentences=15；visualPages=2（vp_01 slide[0,8000] conf0.9；vp_02 board[8000,12000] conf0.55 标黄）——scene 阈值 0.25 对白→白换页只检 1 切点，诚实行为非 bug。
- fusion deck done slideCount=5（cover/toc/visual/board/end），badges=[mock-outline, mock-ocr, raster-not-editable, low-confidence]；pptx 重开 5 slides 16:9，notes 含 `[00:00] …` 时间戳。
- ephemeral：原视频＋wav 即焚（deleted_at 留痕）、关键帧保留、videoPolicy.serverDeletedAt 有值；keep 模式保留。
- consentCloud=false＋OCR_PROVIDER=dashscope-vl → ocrProvider=mock＋mock-ocr 徽章（云授权默认关的诚实降级）。
- 错误体：422 NO_VISUAL_SLIDES（音频 lesson 走 visual-recover）、409 NO_RESULT、409 DECK_NOT_READY、422 INVALID_JOB_REQUEST、fusion 无画面降级 degraded-no-visual。
- 在线旧链无回归：les_20261221_421 60000ms/15 句/3 页/s_8 低置信/s_14 回翻 page2/marks mk_01 映射/PATCH applied=1；新端点 GET /lessons/{id}/decks 200 与 lesson 页历史卡通。
- 良性 console 404：GET /jobs/__probe__（探活）、GET /lessons/{id}/plan（未实现端点诚实降级）。

## 截图
- 模态预览（离线）：test-results-video-deck/video-deck-①-…/deck-modal-preview.png
- 模态预览（在线）：test-results-video-deck-online/ 同名子目录
- 重设计 mockup：docs/reports/preview-shots/{home-light,home-dark,lesson-light,deck-modal,mobile-home,mobile-modal}.png

## 契约偏差登记（v0.4.0-draft 未改形状，语义补充建议下版注明）
1. video2lesson 拒收 audioAssetId/slidesAssetId→422（音轨只来自 demux）。
2. 视频对齐用时间戳（_timestamp_align）而非词面 DP；每 visualPage 必出一页，未覆盖句归 extensions。
3. visual-recover provider 恒 mock；maxSlides<4→422、>24 收敛 24；ocr=false→conf 0.0＋low-confidence。
4. queued deck 不跨重启恢复（options 线程闭包，与 jobs 同语义）；frames frameId ^vp_\d{2,4}$ 防穿越 404 FRAME_NOT_FOUND。