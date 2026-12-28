# 课镜 ClassLens · Web 前端

可验证的 AI 课堂记录：课中 H5 录音 + 疑点锚，课后双栏笔记 + 点句回跳 + 可信度报告 + 纠错学习曲线。

**零构建、零依赖**：纯静态 HTML + 原生 JS + CSS，无框架、无打包器、无 CDN，离线可跑。移动端优先响应式（<960px 单列 + 顶部切换按钮），桌面双栏（≥960px），宽屏三栏（≥1280px）。

## 本地运行

```powershell
# 在 classlens/web/ 目录下（或用 --directory 指向它）；python 不在 PATH 时换任一可用解释器（如 ..\.venv\Scripts\python.exe）：
python ..\tools\static_server.py 8090 .   # no-store，防启发式缓存供旧页
```

浏览器打开 <http://127.0.0.1:8090/index.html>。

> 端口占用提示：本机实测 Steam（steamwebhelper.exe 的 CEF 远程调试）占用 8080，故示例统一 8090；端口被占时换其他空闲端口即可，前端无端口硬编码；e2e 配置用 `$env:CLASSLENS_PORT` 覆盖。

> 必须通过 HTTP 服务打开（不要直接双击 file:// 打开）：fetch mock、IndexedDB、麦克风权限都依赖 http(s) 源。麦克风仅 localhost 或 https 下可用。

## 文件结构

```
web/
├── index.html          课程/课时列表 + API 地址配置 + 本地数据管理
├── record.html         录音页：MediaRecorder / 导入音频 / 演示音频 + "这里没听懂"疑点锚
├── lesson.html         双栏笔记：课件页 | 转写句；疑点清单 / 可信度报告 / 学习曲线
├── css/style.css       学术风样式（低置信标黄、页锚徽章、离线横幅等）
├── js/
│   ├── api.js          API 封装 + 自动离线降级（baseURL 可配置）
│   ├── idb.js          IndexedDB 工具（本地音频副本，库名 classlens-local / 表 audio）
│   ├── common.js       公共 UI：横幅、toast、时间格式化、DOM 构建
│   ├── demo-audio.js   演示音频合成（1260s 提示音 WAV，诚实标注非真实录音）
│   ├── index.js / record.js / lesson.js   各页逻辑
└── mock/
    ├── lesson-result.json   契约 mock 的字节级副本（离线 fallback）
    └── course-stats.json    自建学习曲线样例（契约未提供该 mock，界面已标注离线样例）
```

## 在线 / 离线两种模式

- **在线**：`js/api.js` 默认 baseURL `http://127.0.0.1:8000`（首页可改，存 localStorage `classlens.apiBase`）。走契约路由：`POST /uploads` → `POST /jobs` → 每 2s 轮询 `GET /jobs/{id}` → `GET /lessons/{id}/result`；疑点 `POST /marks`、纠错 `PATCH /corrections`、曲线 `GET /courses/{id}/stats`、删音频 `DELETE /lessons/{id}/audio`。
- **离线**：任一 fetch 网络失败（后端未启动/不可达）自动降级到 `mock/lesson-result.json`，页面顶部出现黄色横幅 **"离线演示模式"**，明确标注数据为本地模拟、不代表真实课堂结果。离线时任务进度、疑点映射、纠错、学习曲线均为本地模拟（存 localStorage），刷新可恢复。首页勾选"强制离线演示"可主动进入该模式。
- 降级是诚实的：离线横幅常驻，任务完成面板、曲线说明、纠错 toast 均带"离线模拟"字样，不假装真实数据。

## 音频本地优先（即焚不影响回跳）

- 录音结束/导入后，音频 Blob **先存 IndexedDB**（`classlens-local` / `audio`，按 lessonId 键），再上传。
- 课后点句回跳一律用本地副本（`URL.createObjectURL`），`audio.currentTime = startMs/1000`。服务端 ephemeral 即焚删除后回跳不受影响。
- 无本地副本时（如换设备）：播放禁用并提示"跨设备需重新导入音频"，课时页提供导入按钮补存副本。这是已知限制，界面不掩饰。

## IndexedDB / 本地数据清理

1. 首页 → "清空本地数据"按钮（确认后删除全部 IndexedDB 音频副本）。
2. 浏览器 DevTools → Application → IndexedDB → `classlens-local` → 右键 Delete database。
3. 控制台执行 `CLIDB.clearAll()`（清空音频表）；离线模拟数据在 localStorage，键前缀 `classlens.off.*`、`classlens.lessons`、`classlens.apiBase`、`classlens.forceOffline`，可逐项删除或 `localStorage.clear()`。
4. 课时页可单独删除某课时的本地副本（"删除本地副本"按钮）；服务端音频用"删除服务端音频"（DELETE，幂等）。

## 已知限制 / 契约备注

- 契约无"课时列表"接口：首页列表来自本机元数据（localStorage）+ IndexedDB 已有副本，页面已注明。
- `POST /jobs` 的 409（契约 v0.2.1 起响应体带必填 jobId）：录音页收到后直接续接轮询该任务；若旧版后端响应无 jobId，则诚实提示并给课时页入口。
- 纠错与课程统计为契约第三周占位接口：离线用本地模拟；在线若 404，曲线显示占位提示。
- 演示音频为本地合成提示音（约 20MB WAV），仅用于无麦克风时体验流程，不是真实课堂录音。
- 全匿名：无学校/真实姓名；课时 ID 形如 `les_YYYYMMDD_###`。

## e2e 测试

见 `../tests/e2e/README.md`（Playwright 三个关键流，默认离线模式，无需后端）。
