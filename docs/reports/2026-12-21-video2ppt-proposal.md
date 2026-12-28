# ClassLens · 视频→PPT 与语音要点 PPT 方案 v0.1（供评审，未实现）

日期：2026-12-21 ｜ 发起：用户 m03698 ｜ 状态：**用户 m03723 确认 R1/R2/R3（"没问题是这样"）；P1 实施中（分支 feat/video2ppt-1221）**；§11 未逐答项按方案默认执行（fusion 默认/云默认关/即焚默认/HTML 预览/P1 mock 先行/500MB/帧帽 40）
上游契约：v0.3.0-draft（已合并 main 1ee1d74）；本方案拟增 v0.4.0-draft。

## 0. 用户原话与解读

> m03698："我要添加一个功能：可以上传视频，上传后将视频里面的语言或者视频里面所展示的ppt、板书等全部转化为一个新的ppt；里面还要有ppt自动生成功能：将所上传的语音自动筛选关键语言，并将转化的语言转化为ppt，为学生学习知识，当然ppt呈现的是辅助功能要有独立的按钮。为这个实现先给我提供方案我看一下，可以上github上看看有没有相关的技能或者插件等进行参考"

解读为三条需求：
- R1 视频上传 → 抽取**语音转写**＋**画面中的 PPT/板书** → 融合生成一份新 PPT；
- R2 纯音频路径 → 自动筛选关键语句 → 生成学习用 PPT；
- R3 PPT 是**辅助功能**：独立按钮入口，不侵入现有"录音→对齐→笔记→闭环"主链。

## 1. 目标 / 非目标

目标：本地优先的视频/音频→结构化课件→可下载 .pptx；离线 mock 全链可演示（项目惯例）；真 provider 可切换；诚实徽章贯穿。
非目标：不做视频剪辑/转码分发；不做原 PPT 的"可编辑还原"（画面还原=光栅帧＋OCR 文本，见 §10）；不做实时流视频；不引入 Node/Marp 运行时与 cv2/Paddle 重依赖（P3 再议）。

## 2. GitHub 参考调研（2026-12-21 检索）

| 项目 | 链接 | 许可 | 借鉴 | 不采纳原因 |
|---|---|---|---|---|
| video-to-deck | https://github.com/mairp/video-to-deck | 见仓库 | **感知/合成分离**：whisper 转写＋关键帧 OCR＋可选 VLM 描述 → 纯文本 evidence bundle → 作者 agent 只负责合成；本方案同构 | 依赖 Marp/Node 与 tesseract，导出链重 |
| awesome-video-to-slides | https://github.com/itsyujay/awesome-video-to-slides | 列表 | **分类法**：original-slide recovery（还原画面）≠ AI deck generation（摘要新生成）；本方案两模式正对应 | 仅列表 |
| video-slide-extractor | https://github.com/itsyujay/video-slide-extractor | MIT | 帧差换页检测算法（160×90 小图 RGBA 差值＋稳定保持）；零依赖纯函数，可移植为 PIL 版或浏览器版 | JS 生态；我们用 ffmpeg scene score＋PIL dhash 等价实现 |
| Video2Any | https://video2any.com/about | 产品（核心检测器 MIT） | **浏览器本地解码**隐私 stance 与 UX（换页检测→干净帧→PPT/PDF 导出） | 整体闭源产品 |
| PPTAgent | https://github.com/icip-cas/PPTAgent | MIT | 两阶段"大纲→渲染"＋反思修订；**PPTEval 三维度（内容/设计/连贯）作 deck 质检 rubric**；EMNLP2025（arxiv 2501.03936） | 需自训 DeepPresenter-9B，重；只借方法论 |
| PySceneDetect | https://github.com/breakthrough/pyscenedetect | BSD | detect-content/adaptive 阈值思路 | 需 cv2；ffmpeg `select=gt(scene\,t)` 等价且零新依赖 |
| video-subtitle-extractor | https://github.com/YaoFANGUK/video-subtitle-extractor | 见仓库 | 本地 OCR（PaddleOCR）字幕区域检测/过滤水印思路，P3 离线 OCR 候选 | Paddle 重依赖，P1/P2 不引 |
| faster-whisper | https://github.com/SYSTRAN/faster-whisper | MIT | 本地 ASR 备选（现 ASR 链已有 mock/funasr/dashscope） | 不重复建设 |
| Marp | https://github.com/marp-team/marp | MIT | markdown→PPTX/PDF/HTML 备选导出 | 需 Node；python-pptx 已在 .venv，零新运行时 |
| VLAT（ACM 论文） | https://dl.acm.org/doi/10.1145/3746027.3756873 | 论文 | spoken↔visual 语义链接（embedding）作 P3 对齐升级 | 研究原型 |

结论：**架构借 video-to-deck 的 evidence-bundle 分离，检测借 video-slide-extractor/PySceneDetect 思路，质检借 PPTEval，导出用 python-pptx**；不整体引入任何重框架。

## 3. 总体架构

```
视频上传(kind=video) ─┬─ ffmpeg 解复用 → 音轨 → 现有 ASR 链(mock/funasr/dashscope) → 句级转写(带时间戳)
                     └─ ffmpeg 场景切点(select scene) → 候选帧 → PIL dhash 去重 → 帧分类(slide/board/talking)
                         → OCR(mock | dashscope qwen-vl， consent 门) → visualSegments[{t0,t1,kind,text,thumb}]
转写 × visualSegments 时间戳对齐 → lesson.visualPages（复用现有 align 思路）
音频上传(既有) ─→ 转写 ─→ 关键句筛选(抽取式打分 | dashscope qwen-plus 大纲) ─→ outline
outline ＋ visualPages ─→ deck builder(python-pptx) → decks 表 ＋ .pptx 资产 ＋ outline JSON
前端独立按钮[生成 PPT] → 模态(模式三选/进度/outline 预览/下载) —— 不自动触发
```

两种 deck 模式＋融合：`visual-recover`（画面还原：每稳定画面一页，帧图＋OCR 文本＋对应讲述句入 notes）、`transcript-keypoints`（语音要点：关键句 bullets＋章节页）、`fusion`（默认：章节=画面换页边界，页内=该段关键句＋帧图/板书图）。

## 4. 后端设计

- 新模块 `server/video.py`（解复用/切帧/去重/分类/预处理）、`server/deck.py`（关键句筛选/outline/pptx 构建）、扩展 `server/ai.py`（VL OCR 与大纲 adapter，失败 502 不假成功）。
- 端点（v0.4.0-draft）：
  - `POST /uploads` kind 增加 `video`（mp4/webm/mkv/mov；上限 `VIDEO_MAX_MB` 默认 500）；
  - `POST /jobs` type 增加 `video2lesson`（videoAssetId, options{ocr:bool}）→ stages: probe/demux/asr/frames/ocr/align；result 增 `visualPages`；
  - `POST /lessons/{id}/deck` {mode, options{maxSlides, includeBoard}} → 202 job；`GET /decks/{deckId}` → {outline, pptxUrl, slideCount, provider, badges}；`GET /decks/{deckId}/pptx` 下载；
  - `GET /lessons/{id}/decks` 列表（历史 deck）。
- 关键句筛选（抽取式，mock 默认）：score = 关键词 tf-idf 命中(资源池 tags 词表)＋段首位置权重＋问句/低置信/纠错标记加权＋时间密度去冗；每章节 top-K（K=3 默认）；dashscope 模式=qwen-plus 产 outline JSON（schema 校验失败→502）。
- 帧处理零 cv2：ffmpeg（**imageio-ffmpeg pip wheel 自带可执行**，本机 PATH 无 ffmpeg 已实测）`-vf select='gt(scene,0.25)',showinfo` 取切点；稳定段取中段帧；PIL dhash(16×16) 汉明≤6 去重；分类启发式：文字区占比/边缘密度/肤色占比 → slide/board/talking；board 预处理=灰度＋自适应二值化(PIL)；帧上限 40（成本帽）。
- pptx 版式：封面/目录/章节页/要点页(bullets＋右图)/板书页(图＋OCR 文本)/结尾页；**speaker notes=该页对应转写原句＋时间戳**（可回溯，呼应主链"可验证"）；16:9。
- 预览不装 LibreOffice：outline JSON → web 模态 HTML 幻灯预览（结构忠实）；P3 可选 LibreOffice 渲 png。
- 存储：assets.kind 增 video/frame/deck；新表 decks(deck_id, lesson_id, mode, provider, outline_json, pptx_asset_id, slide_count, created_at)；**原视频默认即焚**（处理完删除，仅留音轨副本/关键帧/转写，沿用音频即焚口径，可选项保留）。

## 5. 前端设计（R3 独立按钮）

- record/首页上传区接受视频＋"视频"徽章＋大小提示；课时列表卡片增 deck 徽章。
- lesson 页工具栏**独立按钮［生成 PPT］**（辅助区，与三按钮闭环面板并列但不混入）；首页最近学习卡片次级入口同按钮。
- 模态：模式三选（默认融合）→ 进度（复用 job 轮询 UI）→ outline 预览（HTML 幻灯，含帧缩略图/板书图/关键句）→ ［下载 .pptx］；空结果诚实态（NO_VISUAL_SLIDES → 提示改选语音要点模式）。
- 诚实徽章：mock OCR/大纲="演示口径"；还原页="画面帧·非可编辑原 PPT"；板书 OCR 低置信标黄；cloud provider 未 consent 时自动降级 mock 并挂横幅。

## 6. 隐私与同意（治理硬约束）

本地处理默认（视频不出本机）；**qwen-vl OCR / qwen-plus 大纲 = 第三方云处理** → 复用授权书 06 告知＋同意门：未同意仅 mock；同意状态入 job options 审计字段。视频含人脸 → 默认即焚原视频、关键帧仅本地；内测知情书增补视频条款（A 审定后并入）。

## 7. 依赖与环境

新增 pip：**imageio-ffmpeg**（自带 ffmpeg 可执行，免系统安装）；其余 python-pptx/PIL/numpy/fastapi/httpx 已在 .venv（实测 True）。不引 cv2/Paddle/Node/tesseract。ffmpeg 不可用 → 502 `FFMPEG_MISSING` 诚实报错。CI（alinux3）需验证 imageio-ffmpeg wheel 可用（manylinux 自带二进制，预期可）。

## 8. 分期与门

- **P1（mock 全链）**：video 上传/解复用/切帧去重/分类/mock OCR/对齐/三模式 deck/独立按钮/HTML 预览/下载；契约测试＋e2e（fixture 视频=ffmpeg lavfi testsrc＋sine 音轨合成，或 PIL 帧序列＋wav）＋smoke 脚本；MR＋B 评审。
- **P2（真 provider）**：qwen-vl OCR＋qwen-plus 大纲＋consent 门＋成本帽实测；在线门控 e2e 增 video 用例；MR＋B。
- **P3（增强）**：outline 可编辑再导出、LibreOffice 预览 png、板书增强、embedding 语义对齐（VLAT 思路）、浏览器端检测（video-slide-extractor 移植）隐私模式。
每期独立 MR；契约冻结核照旧流程。

## 9. 验收标准

pptx 可被 PowerPoint/LibreOffice 打开（python-pptx 重开断言 slideCount/notes 时间戳）；e2e 默认离线全链绿＋在线门控绿；smoke ≥20 断言；诚实徽章三处以上； consent 未同意时云 provider 零外联（抓包/日志断言）。

## 10. 风险与诚实边界

- 还原≠可编辑：输出帧为光栅图，OCR 文本可编辑但版式不重建（徽章明示）；
- 手写板书 OCR 置信低 → 标黄＋保留原图；
- 纯人头讲课视频 → `NO_VISUAL_SLIDES` 诚实空＋引导语音要点模式；
- 长视频耗时：500MB/2h 帽＋帧帽 40＋ASR 分段；进度 stage 可见；
- OCR/LLM 成本：帧帽＋outline 单次调用＋失败不重试风暴（重试 1 次）。

## 11. 待用户确认决策

1. 默认模式=融合（画面＋语音）是否 OK？
2. 云 OCR/大纲默认**关**（consent 门后才可用）是否 OK？
3. 原视频默认即焚（仅留关键帧/音轨/转写）是否 OK？
4. 预览=HTML 幻灯（不装 LibreOffice）是否 OK，P3 再议 png？
5. 分期 P1 mock 先行（项目惯例）是否 OK？上限 500MB/帧帽 40 是否调整？

确认后排期 P1（预计 1 个工作段：backend＋frontend 并行＋lead 集成门＋MR）。