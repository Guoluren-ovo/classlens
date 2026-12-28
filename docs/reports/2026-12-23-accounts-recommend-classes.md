# 课镜 ClassLens v0.7.0 · 多用户账户 / 个性化推荐 / 班级组织

日期：2026-12-23　分支：`feat/real-ocr-silent-1222`　MR：#18（`https://classlens-cn-shanghai.devops.aliyuncs.com/codeup/classlens/classlens/change/18`）

## 一、交付范围

### 1. 多用户账户体系 + 单 SQLite 用户数据隔离

- 账号认证：`POST /api/v1/auth/register`（201）、`POST /api/v1/auth/login`、`POST /api/v1/auth/logout`（204）、`GET /api/v1/auth/me`、`PUT /api/v1/auth/profile`、`POST /api/v1/auth/password`、`GET /api/v1/auth/options`。
- 用户名规则 `^[A-Za-z0-9_\u4e00-\u9fff]{3,24}$`，密码 6~64 位；PBKDF2-HMAC-SHA256 + 随机盐；会话只存 token 的 SHA-256 哈希，Bearer 认证，30 天有效。
- 角色档案：
  - 学生：年级（大一 / 大二 / 大三 / 大四 / 研究生）+ 专业；
  - 教师：学科（软件工程 / 软件测试 / 高等数学 / 大学英语 / 通识）+ 授课年级 + 教学重点。
- 数据隔离：`users`、`sessions`、`user_profiles` 以及在原有表上增量迁移的 `user_id`；错题、测验历史、我的资料、学习记录按登录用户隔离，越权访问返回 `403 RESOURCE_FORBIDDEN / QUIZ_FORBIDDEN`；未带 token 的旧接口继续走 `u_demo` 演示账号，不破坏历史数据与测试。
- 公共资源种子从 72 条扩充到 **142 条**：72 条通用 + 30 条学生向（大四 / 研究生）+ 40 条教师向（5 个学科 × 备课 / 课堂讲授 / 作业与测评 / 复习），由幂等脚本 `tools/expand_resources_seed.py` 生成。

### 2. AI 按身份 + 学习行为个性化推荐公共资源

- 接口：`GET /api/v1/recommendations/resources?scene=home&limit=8`、`GET /api/v1/recommendations/explain?resourceId=...`。
- 排序依据：
  - 学生：年级、专业、学科、错题知识点薄弱项、学习目标；
  - 教师：学科、授课年级、教学重点、教学阶段；
  - 在线时调用 DashScope `qwen-plus`，**只从真实候选资源中挑选 id 并生成理由**，返回后逐条校验；结果缓存 300 秒。
- 诚实标注：在线真实模型返回 `provider = "dashscope"`，界面显示「DashScope 真模型推荐」；离线或调用失败自动回退为规则评分并显示「规则推荐（非真模型）」，同时附带 `note` 说明回退原因，不伪造 AI 结果。
- 前端接入：
  - 首页 `#home-recommend`：仅在在线且登录后显示，含档案摘要、provider 徽章、4 张推荐卡、刷新、骨架屏、失败重试；
  - 资源库顶部 `#res-recommend`：登录后展示推荐，未登录引导登录，离线明确显示「离线不可用」且公共资源仍可浏览；
  - 账号中心 `account.html`：档案编辑 + 个性化推荐卡 + 学习资产入口。

### 3. 班级组织

- 全部接口需登录：教师建班（非教师 `403 CLASS_TEACHER_ONLY`）、邀请码 `CL` + 6 位不区分大小写、学生邀请码入班、成员管理、公告、班级资源（引用公共资源或外部链接）、轻量任务与学生完成打卡、教师查看提交明细与完成率。
- 独立页面 `classes.html`：双栏布局 + 创建班级 / 加入班级 + 详情 5 个 Tab（概览、公告、资源、任务、成员）+ 模态框；学生只读公告、标记任务完成、查看成员；教师可发布 / 删除公告、添加 / 移除资源、创建任务并查看未提交名单与完成率。
- 顶栏新增第 6 个导航「班级」，账号区提供登录 CTA、头像下拉卡、账号中心入口、退出登录；底部移动端导航同步补充班级入口。

## 二、本阶段修复的稳定性问题

1. **班级页启动竞态**：`boot()` 触发 `cl-auth` 又触发 `boot()` 造成请求循环；增加 `state.booting` 防重入与 `finishBoot()` 收尾。
2. **概览统计卡渲染中断**：`renderOverview()` 误用 `$('cls-ov-stats')`（实际为 `cls-overview-stats`）抛 `TypeError` 导致后续面板不渲染；修正 ID 并逐个核对 JS 引用与 HTML ID。
3. **DashScope 推荐长请求阻塞全站**：`storage.db()` 每建连接都执行 `PRAGMA journal_mode=WAL`，被长连接持有期间其他请求等服务约 3 秒（实测 404 与列表接口异常变慢）；改为仅 `init_db()` 设置一次 WAL，`db()` 保留 `PRAGMA foreign_keys=ON`，后端接口恢复 10–30 ms。
4. **资源库推荐卡按钮原生黑框**：为 `button.rec-link` 补齐无边框、透明背景、字体继承与 focus-visible 样式。
5. **账号 / 班级 / 推荐离线诚实态**：离线时清楚提示「离线演示模式」，不伪造登录态、班级数据与推荐结果；资源库公共种子仍可浏览。

## 三、验证结果（2026-12-23 最终复跑）

| 检查项 | 结果 |
| --- | --- |
| 契约测试 `pytest tests/contract -q` | **101 passed**（20.26s） |
| 离线 e2e（含新增 `accounts-classes.spec.js`） | **19 passed, 2 skipped**（1.2m；2 skipped 为在线门控 video-deck） |
| 选择器兼容核对 `tools/redesign_compat_check.mjs` | **119/119 PASS** |
| 对比度检查 `tools/contrast_grid.py` | **FAIL = 0** |
| 在线真实 UI 全流程走查 `.tmp/v7_ui_walkthrough.cjs` | 全部通过，**NO CONSOLE ERRORS** |
| 真实 DashScope 推荐 | 教师（软件测试 · 大三）与学生推荐均返回「DashScope 真模型推荐」4 张卡，候选池 142 条 |

在线 UI 走查覆盖：注册（教师）、档案编辑、退出、教师建班、发布公告、引用公共资源 + 外部链接、创建任务、查看提交明细、学生邀请码（小写）入班、只读公告、完成任务、首页与资源库个性化推荐与详情抽屉、390px 移动端、离线诚实态。

## 四、截图索引（`docs/reports/v7-shots/`）

| 截图 | 内容 |
| --- | --- |
| `v7-01-account-auth-1440.png` | 账号中心未登录双栏页 |
| `v7-02-account-register-teacher-1440.png` | 教师注册动态字段 |
| `v7-03-account-dashboard-teacher-1440.png` | 教师工作台与真实 AI 推荐 |
| `v7-04-classes-empty-teacher-1440.png` | 班级页教师空态 |
| `v7-05-classes-create-modal-1440.png` | 创建班级弹窗 |
| `v7-06-classes-teacher-overview-1440.png` | 教师班级概览（5 张统计卡） |
| `v7-07-classes-resources-1440.png` | 班级资源 Tab（公共引用 + 外链） |
| `v7-08-classes-tasks-teacher-1440.png` | 班级任务 Tab |
| `v7-09-classes-submissions-modal-1440.png` | 任务提交情况模态 |
| `v7-10-topbar-avatar-teacher-1440.png` | 顶栏账号下拉卡 |
| `v7-11-classes-login-required-1440.png` | 班级页未登录提示 |
| `v7-12-classes-student-overview-1440.png` | 学生入班概览 |
| `v7-13-classes-student-announcements-1440.png` | 学生公告只读态 |
| `v7-14-classes-tasks-student-done-1440.png` | 学生标记任务完成 |
| `v7-15-classes-members-student-1440.png` | 学生成员列表 |
| `v7-16-home-recommend-student-1440.png` | 首页个性化推荐区 |
| `v7-17-resources-recommend-student-1440.png` | 资源库顶部 AI 推荐区（按钮样式已修正） |
| `v7-18-resources-rec-drawer-1440.png` | 资源库推荐详情抽屉 |
| `v7-19-account-mobile-390.png` | 账号中心 390px |
| `v7-20-classes-mobile-390.png` | 班级页 390px |
| `v7-21-account-offline-1440.png` | 账号中心离线诚实提示 |
| `v7-22-classes-offline-1440.png` | 班级页离线诚实提示 |
| `v7-23-resources-offline-rec-1440.png` | 资源库推荐区离线不可用提示 |

## 五、运行与数据说明

- 本地服务：后端 `127.0.0.1:8000`、静态站 `127.0.0.1:8090`；由既有启动脚本或命令启动，前端静态资源 `no-store`。
- 数据库：`server/data/classlens.sqlite3` 已在本机完成幂等迁移（新增 `users / sessions / user_profiles / classes / class_members / class_announcements / class_resources / class_tasks / class_task_submissions / recommendation_cache` 等表及 `user_id` 列）；旧 `u_demo` 数据保持可用。
- 说明：联调过程中在本机 SQLite 写入了若干临时验收账号与含「UI 联调」字样的班级记录，用于真机走查；如需要干净演示库，可在交付前单独清理。
- 在线个性化推荐需要 `.env` 中 DashScope 配置可用并连接后端；离线时统一按诚实降级展示，不会伪造模型推荐。