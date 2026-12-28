# 仓库与协作设置（远端为人工闸门）

本地已完成：git init（main）、repo 级匿名提交身份（ClassLens Team / classlens-team@users.noreply.github.com，**不要改回真实姓名**）、基线提交、.gitignore 覆盖密钥/venv/运行时数据/音频/临时目录。

远端平台：**阿里云云效（Codeup 托管＋Flow CI）**。2026-12-15 由 GitHub 切换：当前网络对 GitHub 连接层重置（github.com/api/codeload 实测全 000），云效国内直连且基础版免费额度贴合每日 CI；决策与双人确认状态见 docs/CHANGELOG.md。GitHub 降级为附录备选。

## 远端私库（需用户本人阿里云登录，AI 不代持凭证）

1. 控制台 **devops.console.aliyun.com**（阿里云主账号登录，需实名；实名信息只在平台侧，不进仓库与提交材料）→ 实例管理 > 标准版 → 首次点"开通云效"（按指引创建服务关联角色）→ 新建组织：地域选华东2（上海）；协作模式选**个人使用模式**（免用户许可证费、最多 5 账号，双人队正好；企业协作模式面向 SSO/IP 白名单需求）。组织名称如 `ClassLens Team`（3-100 字符）；**组织标识**建议 `classlens`（3-24 位小写字母/数字，**创建后不可修改**，自动生成访问域名与 Root 账号名称；**不得含真实姓名/拼音/学号**，匿名口径）；管理员密码≥8 位且数字/大小写/特殊字符（@#$%^&*-）三类组合，仅组织管理后台切换"账密登录"后使用，日常登录走阿里云免登；密码只存个人密码管理器，不进仓库/聊天/AI 日志。创建后"访问实例"→ 登录页点"阿里云"图标免登。组织详情 → 成员管理邀成员 B（RAM 子账号直登或手动加账号）。
   开通页计费模式显示"按量付费"属正常：Region 版唯一开通方式、开通本身不收费（详见步骤 7）；"服务关联角色"显示绿色"已创建"即必选项已满足，红色文字为说明性提示。
   注意：**yunxiao.aliyun.com 不存在**（NXDOMAIN，2026-12-15 实测）；中心组织（统一域名 devops.aliyun.com、基础版不限人数）自 2025-12 起停止新建，别找它的入口。地域组织专属域名形如 `<组织标识>-<地域>.devops.aliyuncs.com`。
2. 组织工作台 → 代码管理 Codeup → 新建代码库 `classlens`，可见性**私有**；**不要**勾选初始化 README（本地已有基线提交）。
3. 凭证（Region 版 UI，2026-12-15 用户截图核对）：Region 版个人设置左栏**没有"HTTPS 密码"项**（那是中心版旧 UI）。二选一：① **推荐个人访问令牌**：左栏"个人访问令牌"→ 新建令牌（名称如 classlens-push、到期日覆盖赛期、权限勾代码管理-代码仓库**读写**）→ 创建后**立即复制，仅显示一次**，作推送密码；② 组织账号密码：个人信息页"密码"行（即建组织时设的管理员密码）在 Region 版可作 HTTPS 克隆密码，认证失败则改①。**推送用户名＝个人信息页"登录账号"**（形如 `qwntouiz_classlens`，不是 root 也不是阿里云账号名）。绑定邮箱可选（只影响通知与贡献统计），令牌路径不依赖邮箱。本地推送地址**以库页"克隆/下载"按钮显示的 HTTPS 地址为准**（地域组织为组织专属域名，勿手猜）：
   `git remote add origin <库页克隆地址>`
   `git push -u origin main`（提示输入克隆账号＋密码/令牌；Windows 凭据管理器会缓存）。
   本队真实地址（2026-12-15 用户提供，已配为本地 origin）：`https://classlens-cn-shanghai.devops.aliyuncs.com/codeup/classlens.git`；flow.yml endpoint 已同步替换。
4. main 保护（双人团队＝1 个评审通过＋禁直推）：代码库设置 → 保护分支 → 添加 `main`：允许推送＝无人（强制走 MR），允许合并＝开发者＋。合并请求设置 → 评审规则：合并前至少 1 名评审人通过（双人团队即另一人），开启"评审通过后才可合并"。
 5. Flow 流水线：新建流水线 → YAML 模式 → 整份粘贴仓库根 `flow.yml`（endpoint 与服务连接 bot9dxt19e8f8dng 已是真值）。控制台再补两处：
    - 构建环境：YAML 已写 `runsOn: {group: public/cn-hangzhou, container: …/build-steps/alinux3:latest, instanceType: LARGE_4C8G}`——官方公共镜像仅 alinux3（无 ubuntu/node，见 flow-steps/system_images 官方清单），ci/ci-linux.sh 已兼容 dnf/yum；失败时 debugPolicy=onFailure 保留环境 30 分钟供登录排查；
    - 变量和缓存 → 缓存：开启 `/root/.npm`、`/root/.cache`（覆盖 pip 与 Playwright 浏览器），自定义加 `/root/.local/share/pnpm`（pnpm store）与 `/var/cache/dnf`（alinux3 元数据＋包，首跑实测元数据 52MB 占 5 分钟）；
    - 代码源触发：YAML 模式由 `triggerEvents: [push, mergeRequestOpenedOrUpdate]` 声明（MR 门：合并前 CI 必须绿；Flow 自动向 Codeup 注册 scm webhook，触发设置页的两个 Webhook URL 无需手填）。**定时触发开关保持关**（额度护栏）；并发度限制可开。
    - 首跑验证（2026-12-15）：main 禁直推，CI 修正走分支 ci/alinux3-support＋MR；手动运行时在运行对话框选该分支先验证（若不能选分支，把控制台 sources.branch 暂改该分支，merge 后改回 main）。**已验证：build #12 全绿（69s），见 docs/reports/2026-12-15-ci-flow.md。**
6. CI 范围＝`ci/ci-linux.sh`：pytest 契约＋离线 e2e（forceOffline，不依赖后端、不含 key、零调用费）。smoke_check 与在线 e2e 留本地人工门：cloud key 与按量费用不进 CI。
7. 额度护栏（Region 版口径，2026-12-15 核官方《计费说明（Region 版本）》）：
   - 开通页"按量付费"是 Region 版**唯一开通方式**，不是可选加购开关；点"立即开通"即可，开通本身不收费。
   - 免费额度（每个阿里云账号一份、同账号多组织共用）：Git 20GiB、LFS 20GiB、制品 10GiB、流水线 3000 核分/月（每月 1 日重置；核分＝分钟×核数×集群系数，默认集群 1）。我们用量（代码几十 MB、约 300–1000 核分/月）全在额度内 → 0 元。
   - 与中心版差异：Region 版按量强制开通，**超额会真扣费**（流水线 0.03 元/核分；存储 Git 5 元/GiB/月、LFS/制品 1 元/GiB/月，按天计费），不存在"超额停跑"保护。护栏三件：费用中心设**预算/余额告警**（如月 1 元即通知）；触发只留 push main＋MR，不加定时触发；管理后台看流水线核分与存储用量。
   - 真正收费陷阱在下一步建组织的协作模式：**个人使用模式 0 元**（≤5 账号、每账号每 Region 限 1 个）；企业协作模式 2 元/人/天、创建当天起计费（双人≈120 元/月），别选错。
   - 欠费立即停机、停机满 15 天组织释放且数据不可找回 → 账户留小额余额＋告警兜底。AI 助手积分另计费（0.01 元/积分），不用不扣。
   - 不买付费许可证/资源包（618 元/人/年、30 人起购）/高级版；本地合并门兜底 CI 不可用情形。

## 每日流（02 v3 协作规则）

- feature 分支开发 → MR（Codeup 合并请求）→ 1 评审＋Flow CI 绿后 merge 到 main；每日合并跑 smoke（本地）。
- 合并门（本仓库实测命令）：`.venv\Scripts\python -m pytest tests/contract -q`；`.venv\Scripts\python tools\smoke_check.py`（需后端常驻）；`$env:CLASSLENS_PORT='8090'; pnpm e2e`。pnpm 不在 PATH 时用 bundled：`& "<node>\node.exe" "<pnpm>\bin\pnpm.mjs" e2e`（DSH runtime dependencies 目录）；注意 pwsh 里 `2>&1` 管道会把 node 的 stderr banner 报成 NativeCommandError，判定以 `$LASTEXITCODE` 为准。
- CI 复跑（Linux/WSL 或 Flow）：`bash ci/ci-linux.sh`，结尾打印 CI_GATE_OK 即全绿。
- 接口变更：冻结后双人同意＋docs/CHANGELOG.md 记一行。
- AI 会话：docs/ai-log/ 编号存档，1/12 导出前按该目录 README 清单脱敏。
- 每日站会 10 分钟；周末半天缓冲；期末周 60% 容量。

## 附录：GitHub 备选（仅当云效不可用时）

需加速器/代理（当前网络直连被重置）：git 全局 `http.proxy` 或进程 `HTTPS_PROXY`（凭证与代理配置不进仓库）。`winget install --id GitHub.cli` → `gh auth login`（本人）→ `gh repo create classlens --private --source=. --remote=origin --push` → main 保护用 `gh api -X PUT repos/OWNER/classlens/branches/main/protection --input protection.json`（json：`{"required_status_checks":null,"enforce_admins":true,"required_pull_request_reviews":{"required_approving_review_count":1},"restrictions":null}`，用完即删不入仓库）。CI 需另改 GitHub Actions 语法，flow.yml 不通用。
