# Talos 改名结果与运行环境应用清单

产品名称使用 **Talos**，仓库、命令和 Skill 使用小写 **talos**。
本次用户明确要求连续完成全部可实施项，后续状态以本文件及任务进度中的 TALOS-FINAL 为准。

## 已完成

- GitHub 仓库已改名为 [ZME7777777/talos](https://github.com/ZME7777777/talos)，仓库 ID、默认分支 master 保持，当前共享 Git 仓库 origin 已更新并验证。未推送本次代码或修改远端默认分支。
- Web／管理中心、标题、提示、无障碍标签、登录页、favicon、产品介绍与可编辑文本资产采用 Talos。
- Python 包使用 talos、talos_admin、talos_admin_metrics，发行名与锁文件、imports、构建及启动入口同步；Node workspace 使用 talos／@talos/*。
- Node CLI 使用 talos；开发用 Python CLI 使用 talos-dev，避免争用命令名。
- 新服务配置使用 TALOS_ADMIN_PASSWORD、TALOS_USER_PASSWORD、TALOS_CONTROL_NETWORK_SUBNET、TALOS_DOCKER_CONTROL_NETWORK_SUBNET、TALOS_RUNTIME_NETWORK_POOL、TALOS_RUNTIME_NETWORK_PREFIX，兼容旧 FLOWWEAVE_* 输入，新变量优先。
- WSL 控制脚本接受 TALOS_* 定位键并兼容旧控制配置；新 Compose 模板为旧环境变量提供回退。部署校验的 favicon 路径已修正。
- 浏览器偏好、会话草稿和历史导航元数据迁移到 talos 命名空间，保留现有 Talos 状态；不改用户文本、服务端未读事实或 OpenHands 历史事件。
- 新配置导出使用 talos.case-bundle、talos.continuous-record-config、talos.stepwise-record-config；导入继续接受旧 flowweave 格式。
- 文档正文、可编辑 SVG／HTML／XML、Word 内文字及相关文件名与引用已更新；历史 digest、URL、协议与实际路径按兼容要求保留。
- 本机已通过审核后的 tarball 安装 @talos-ai/cli@0.10.0，talos --help 验证通过，卸载旧 @flowweave-ai/cli。Codex／Agents 的 15 个平台 Skills 已安装为 talos／talos-*，旧 central library 目录保留用于回退。

## 管理员账户迁移

服务初始化现在使用 talos 登录名。固定用户 ID 6311561c-06e4-41ad-8afe-aac35cfa83ec 不变，
既有 flowweave 管理员在 LOCAL／SUPER_ADMIN 校验及重名检查通过后原位改名并轮换密码；
改名或密码变化时只撤销该管理员的 UserSession。其他用户与资源归属不变，重复执行保持幂等。

密码只从受保护 TALOS_ADMIN_PASSWORD（兼容旧变量）输入，不写入源码、镜像、文档或命令参数。
用户指定的新密码尚未写入真实部署配置，也未修改真实数据库；需要在应用本次平台版本时同步。
直接只改数据库用户名而不切换旧启动程序会导致旧程序 identity drift，不应这样操作。

已提供 scripts/migrate-talos-admin.py，在平台安装环境中使用受保护 DATABASE_URL 并通过
隐藏交互或 --password-stdin 输入密码。该工具与启动初始化复用同一事务逻辑；数据库异常不会
输出连接串、SQL 参数或密码。该工具不修改 PostgreSQL role／database 名称。

## npm 发行阻塞

原包是已发布的 @flowweave-ai/cli@0.9.0；已发布包不能原地重命名。
裸包名 [talos](https://registry.npmjs.org/talos) 已有 1.0.1，因此当前新发行目标为 @talos-ai/cli，
执行命令仍为 talos。新包查询 404 不代表已取得 scope 所有权。

本机 npm whoami／npm org ls talos-ai 均返回 E401。尚未执行 npm publish，也未废弃旧包。
需要恢复 npm 登录并取得 @talos-ai 发布权限，然后发布已验证的包，再给旧包添加迁移说明。
本地 tarball 可以安装使用，不能据此声称 npm registry 已发行。

```bash
pnpm --filter @talos-ai/cli test
mkdir -p .tmp
npm pack ./packages/cli --pack-destination .tmp
npm install -g ./.tmp/talos-ai-cli-0.10.0.tgz
talos config migrate
talos auth login
```

config migrate 只迁移基础 URL，不复制登录凭据、不重写实际部署前缀；已有目标需 --force。
新脚本使用 TALOS_CONFIG_PATH／TALOS_AUTH_PATH，CLI 兼容旧路径变量。
Skills 仓库来源使用 npx skills add ZME7777777/talos -g -y；远端尚未包含本机未推送的新技能时，
应使用本机审核副本或先发布对应提交，不能假定远端 master 已同步。

## 运行环境应用边界

Windows／WSL 只读部署预检已通过；未执行拉取、构建、重启或 Runtime replacement。
本次未明确执行部署，因此真实登录账户、密码、页面及持久资源仍以原运行环境为准。
应用本次版本必须遵循 [部署与运维](deployment.md)，使用受保护 Compose 与环境文件，
不能用仓库 infra/compose.yaml 覆盖已经恢复的数据栈。

| 服务 | 新模块入口 |
| --- | --- |
| api／stream-api | uvicorn talos.bootstrap.api:create_app ... --factory |
| runtime-provider | uvicorn talos.bootstrap.runtime_provider:create_app ... --factory |
| worker | python -m talos.bootstrap.worker |
| admin-api | uvicorn talos_admin.app:create_app ... --factory |
| admin-metrics | python -m talos_admin_metrics.main |

保留 host／port／workers、project name、现有 volume、manager scope 和宿主工作目录。
API 与 stream-api 必须从同一提交同步更新；回退镜像时同步回退对应模块路径。

以下旧名称属于已冻结或持久兼容契约，保留是为了已有资源继续可用：

- source lock 的 flowweave_fork、固定 OpenHands 正式扩展字段／协议标记、不可变能力内容与 digest。
- RLS 的 flowweave.user_id／flowweave.bypass，历史 Alembic SQL、数据库 role／database。
- flowweave_session Cookie、旧配置路径、历史导出与正式消息标记的兼容读取。
- Docker label、manager scope、镜像标签、S3 prefix、.flowweave 路径、Git 配置目录与既有 systemd unit ID。
- 历史会话、用户资料、Git 作者、图片／截图中的历史内容；不会通过字符串替换重写用户事实。

全面移除这些旧身份需要真实数据迁移或固定 SDK baseline／Runtime 同步门禁，不能只修改文本。
本次没有推进 baseline，source lock、归档、provenance 和契约探针内容保持一致。

## 仓库目录

远端已改名，当前隔离工作树为 ~/.codex/worktrees/talos/talos，分支 codex/talos-rebrand。
原开发克隆仍位于 WorkSpace/FlowWeave；它与活动 worktrees 共用 Git 元数据，当前 origin 已同步。
在当前会话及其他终端仍使用这些路径时不移动主克隆，以免破坏运行中的工作目录和受管配置。
关闭依赖后可按 Git worktree move／repair 正式流程迁移，再更新 IDE 和 WSL 控制配置。
数据库 volume、受保护 Compose 和持久 Workspace 不随源码目录更名而移动。

## 验证

Web／管理中心完整构建通过，CLI 22 项测试通过；702 项筛选后的服务单元测试通过、9 项原跳过；
7 项定向 Chromium 测试通过，覆盖品牌、登录退出、旧偏好／草稿／导航迁移和历史协议展示。
账户原 ID 改名、冲突与会话撤销，旧／新配置优先级均有回归测试。
Docker 依赖迁移测试、本次真实 PostgreSQL 迁移和 Runtime／WSL 实际部署未执行；
此前已确认的基线失败仍单独记录，不声称全仓业务测试全部通过。


## TALOS-APPLY 部署执行约定（2026-12-19）

用户进一步授权合并推送、部署、管理员指定凭据应用及当前两个 Runtime CLI 更新。
FlowWeave 与 Talos 是同一个平台的旧／新名称，历史 flowweave 标识仍可能存在于不可变
Runtime、持久目录、Cookie、RLS、镜像和旧 Skill 版本中；后续 Agent 不应重新全局替换它们。
新代码入口统一为 talos.*，新 npm 命令是 talos，平台能力使用 talos／talos-*。
本次管理员指平台登录账户，不改变 PostgreSQL role 和数据库名称。

现有 Runtime 的 CLI 属于环境维护工具：在用户授权下安装同一审核 tarball，迁移基础 URL，
保留旧命令兼容入口和旧安装用于回退。平台 Skill 通过正式导入创建新能力，旧冻结版本保留。
未来种子镜像从 packages/cli 源码预装 talos CLI，不依赖新 npm 包已发布；已有 Environment
Version 的镜像 digest 不变，新构建或正式 replacement 才采用新镜像，禁止重写旧冻结镜像。

npm 权限恢复（在用户终端执行，不把验证码或 token 发到聊天）：

```bash
npm login --registry=https://registry.npmjs.org/ --auth-type=web
npm whoami --registry=https://registry.npmjs.org/
npm org ls talos-ai --json
```

若 talos-ai 组织不存在，需在 npm 网站创建该组织；若已属于他人，则由组织 owner 添加当前
账号为有发布权限的成员。登录成功不等于拥有该 scope。权限就绪后从仓库根执行：

```bash
npm publish ./packages/cli --access public --registry=https://registry.npmjs.org/
npm view @talos-ai/cli version
```

旧包的废弃提示应在新包发布并验证安装后再执行；旧发布版本及旧镜像均保留。


## TALOS-APPLY 实际验收结果（2026-12-19）

- GitHub master 已合并并推送本次变更；feat/refactor 与改名分支同时保留，未强推或重写历史。
- 本地主克隆已从 `/Users/zhengmengen/WorkSpace/FlowWeave` 移至 `/Users/zhengmengen/WorkSpace/talos`，所有七个关联工作树均执行 Git repair 并通过仓库定位检查。WSL 源码树和持久资源路径继续保留，避免无关迁移。
- WSL 从已推送的 feat/refactor 提交 b7769071 构建并部署 runtime-provider、api、stream-api、worker、web、admin-api、admin-web、admin-metrics。八项运行状态正常，带健康探针的服务均 healthy；健康与 readiness HTTP 均为 200，实际服务 HTML 标题为 Talos。
- 发布前已备份受保护 Compose／环境文件和 PostgreSQL custom dump，保存服务日志；五类旧服务镜像已加带时间戳回滚标签并逐一核对 image ID。
- 数据库 head 保持 0231_response_listener_bot；管理员原 UUID 不变，登录名 talos 和用户指定新密码均已在真实 HTTP 登录中验证，旧登录名返回 401。PostgreSQL role／database 名称和密码没有改动。
- 15 个 talos／talos-* Skills 通过正式 validate／commit API 导入，新增 15 个能力包；15 个旧 flowweave Skill 包及历史冻结版本保留。旧会话继续使用其冻结绑定，新会话可选择新能力；本次没有冒充已替换全部历史会话的能力。
- 两个 Runtime（139a750b9afb、27827c750c02）在持久 HOME 安装同一审核 Talos CLI，迁移基础 URL；补齐登录 Shell PATH，talos 与旧 flowweave 兼容入口均通过 help 验证。容器 ID、运行镜像 digest 与历史工作区不变。旧安装入口和 Shell 配置已保留回退副本；运行中的旧登录凭据可能因管理员轮换失效，后续使用时按 talos auth login 重新登录。
- 未来 Runtime 种子构建已加入审核源码 CLI 安装步骤；没有重写现有 Environment Version 或重建两个旧 Runtime。镜像升级仍须走平台正式生命周期，不能在运行中盲目自动切换 generation。
- npm registry 发布仍受认证 E401 和 scope 权限未确认阻塞，本机／Runtime 的 tarball 安装不等于公开发行。上节 npm login／whoami／org ls 命令是用户恢复权限的步骤。

本次部署代码与后续验收文档提交应同时保留作为审计链；文档提交本身不要求重新构建服务。


## 产品定位与旧能力收口（2026-12-19）

登录页主标语调整为“智能 Agent / 一站式解决方案”，说明覆盖知识、工具、模型、需求理解、
协作执行与业务闭环。英文使用 ALL-IN-ONE AGENT PLATFORM，能力摘要改为一站集成、
自主协作与可追溯执行，不再将可视化流程编排作为唯一定位。

平台正式 API 已将 flowweave Skill 组合原位改为 talos，成员切换为 15 个新 Skill。
其他 Skills 的旧品牌／命令依赖通过源码编辑接口创建新版本（12 项），保留真实 URL、
原生注入变量和物理兼容路径。随后通过正式批量删除接口删除 29 个旧 flowweave 版本，
未遇到删除阻塞；复核旧 Skill 版本数为 0。旧审计／冻结运行事实仍遵循平台生命周期。

IDE 中 talos [FlowWeave] 的方括号来自 IntelliJ 模块名，而非 Git 仓库名或目录。
本地 .idea/FlowWeave.iml 已改为 talos.iml，modules.xml 与 .idea/.name 同步；
旧配置备份保存在忽略的 .tmp 中。若 IDE 已载入旧模块，需 Reload from Disk 或重新打开项目。
Python SDK 注册名仍保留原配置引用，避免把未注册的新 SDK 名写入项目导致解释器失效。

npm 登录认证现已恢复（账号 flowweave），但 npm org ls talos-ai 与实际 npm publish
均返回 E404 Scope not found。当前阻塞为缺少目标组织／scope，而非登录失效。
需要在 npm 网站创建 talos-ai 组织或取得其发布权限，随后再执行 npm publish ./packages/cli
--access public。未擅自把包名切换到其他 scope，未把失败发布描述为成功。


本次产品定位页面已随 fbb78bb7 发布到 Windows／WSL Web 服务，仅重建 Web，
实际部署资源已验证包含“一站式解决方案”和 ALL-IN-ONE AGENT PLATFORM；
旧 Web 回滚标签保留。Web typecheck／build／定向 ESLint 与两项品牌 E2E 通过。
平台最终复核 95 项当前 Skills、旧 flowweave Skill 版本为 0，五个组合均无旧成员或
过期成员。当前技能内容中的真实 URL、物理兼容路径与注入变量按原契约保留。


## npm scope 确认与发布验证（2026-12-19）

用户确认 talos-ai 为本人已创建组织，最终发行名继续使用 @talos-ai/cli，命令仍为 talos。
最新 npm org ls talos-ai 查询已成功，当前 flowweave 账号角色为 owner。此前 E404 及
浏览器名称不可用不能证明组织不存在；相关早期判断由本段更正。
额外创建的免费 talos-platform 组织保留，未删除，也没有将代码包改到该 scope。

CLI 22 项测试与语法检查再次通过。实际 npm publish @talos-ai/cli@0.10.0 已推进到
一次性验证门禁，返回 EOTP，尚未公开发布。当前阻塞为发布二次验证，不再是组织创建
或 scope 权限。用户可在交互终端执行下列命令，按 npm 提示完成浏览器／2FA 验证；
验证码与临时验证链接不应写入仓库、文档或聊天：

```bash
cd /Users/zhengmengen/WorkSpace/talos
npm publish ./packages/cli --access public --registry=https://registry.npmjs.org/
npm view @talos-ai/cli version --registry=https://registry.npmjs.org/
```

只有 registry 查询到已发布版本并验证安装后，才可将发行标为完成。
