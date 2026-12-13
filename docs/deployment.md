# 部署与运维

本指南定义 Windows 个人主机上的 FlowWeave 开发部署。该 Windows 主机是当前唯一部署目标；所有构建、迁移、服务重建和排障均直接在该主机的工作树中进行，不使用 SSH、远端发布流程或生产发布上下文。始终先检查工作树，并按实际改动范围更新服务。

## 标准开发部署流程

日常开发电脑负责修改、验证、提交和推送代码；Windows 开发主机只负责拉取已提交的代码、在本机构建镜像并运行 Compose 服务。不要复制源码压缩包、传输 Docker 镜像或手工同步数据目录。Windows 的 PostgreSQL、Artifact volume 和宿主机工作区是持久开发数据，正常更新服务时保留它们。

### Windows 首次准备

在 Windows 主机克隆目标分支，并在该工作树创建仅供本机使用的 `.env`。`.env` 包含密码和密钥，必须保持 Git 忽略，不能从其他机器覆盖或提交。

```powershell
git clone <repository-url> FlowWeave
cd FlowWeave
git switch <branch>
Copy-Item .env.example .env
# 按 docs/environment-reference.md 填写 .env
docker compose --env-file .env -f infra/compose.yaml config --quiet
make rebuild-deploy
```

首次构建完成后，Windows 主机上的卷和工作区会持续保留；后续代码更新不需要重新传输数据集或镜像。

### 每次代码更新

1. 在开发电脑完成修改和必要验证，确认只提交预期变更后推送目标分支：

   ```bash
   git status --short --branch
   git add <changed-files>
   git commit -m "<change summary>"
   git push origin <branch>
   ```

2. 在 Windows 开发主机确认部署工作树没有本地修改，再只进行快进更新。若 `git status` 显示修改，先停止并处理这些修改；不要在部署工作树中制造合并提交。

   ```powershell
   git status --short --branch
   git fetch origin
   git pull --ff-only origin <branch>
   git rev-parse --short HEAD
   docker compose --env-file .env -f infra/compose.yaml config --quiet
   ```

3. 按以下变更范围在 Windows 本机构建并重建服务。拉取 Git 代码本身不会更新已运行容器。

   - **只改 Web**：重建并替换 `web`。
   - **改 Platform API、stream-api、Worker 或 Alembic 迁移**：先运行 `migration`，再替换 `api`、`stream-api` 和 `worker`。
   - **改 Runtime Provider、Docker Provider、Runtime 协议或 `infra/openhands/**`**：先确认没有不允许中断的活跃会话，再按 Runtime 流程同步更新受影响服务和 Runtime。
   - **改 Dockerfile、基础镜像、依赖构建逻辑，或无法可靠判断范围**：执行全量重建。

4. 完成对应的健康检查和页面访问验证。失败时保留日志，只恢复受影响服务；不要删除卷、工作区或数据库来处理更新失败。

## Windows Compose

部署前先确认环境文件和 Compose 配置：

```bash
docker compose --env-file .env -f infra/compose.yaml config --quiet
```

### 全量重建

```bash
make rebuild-deploy
```

该命令无缓存重建 Sandbox、Dependency Builder、固定 OpenHands Runtime 以及平台/Web 镜像，然后重建 Windows 开发栈；它保留 PostgreSQL named volume、Artifact volume 和宿主机工作区。

### 定向更新

只改 Web：

```bash
docker compose --env-file .env -f infra/compose.yaml build --no-cache web
docker compose --env-file .env -f infra/compose.yaml up -d --no-deps --force-recreate web
```

普通 Platform API、stream-api、Worker 代码或 Alembic 迁移变更，先运行迁移，确认退出码为 0，再仅替换这些常驻服务：

```bash
docker compose --env-file .env -f infra/compose.yaml build --no-cache \
  migration api stream-api worker
docker compose --env-file .env -f infra/compose.yaml \
  up --no-deps --force-recreate migration
docker compose --env-file .env -f infra/compose.yaml \
  up -d --no-deps --force-recreate api stream-api worker
```

**不要**因普通 Platform 发布重建 `runtime-provider`：它负责与正在运行的 Agent Workspace / FlowRun Runtime 的连接。只有修改 `runtime-provider`、Docker Provider、Runtime 协议，或 `infra/openhands/**` 时，才使用 `runtime` 范围；该范围先迁移，然后同步重建 `runtime-provider`、`api`、`stream-api` 与 `worker`。发布前必须确认没有不允许中断的活跃会话；即使已运行 Runtime 镜像不原地更新，Provider 重启也会短暂中断正在进行的工具调用。

更新 `infra/openhands/**` 后，新镜像只会影响之后创建或正式 replacement 的 Runtime；已运行 Runtime 不会原地变更。发布新的 Environment Version 或通过正式 Runtime 生命周期替换 generation。

显式替换 Agent Workspace 时，工作区可切到平台配置的新镜像，已有父子会话的历史授权仍冻结在
原 generation。切换前必须核验空闲状态并备份持久会话；平台通过原生父子身份校验后才开放新
generation。若候选镜像确定性校验失败，平台尝试恢复前一版镜像；需验收实际 digest，不能仅凭
`ACTIVE` 状态判断已升级。

### 独立 Agent Runtime 基线同步

每次推进或发布 FlowWeave 受治理的 OpenHands baseline，都必须将独立 Agent Workspace Runtime
同步到本次 source lock；不能以 SDK 已提交、镜像已构建或平台服务已更新代替运行容器升级。
这项要求覆盖已有会话使用的活跃 generation，不能只验证新建会话。浮动 baseline HEAD
尚未进入本次 source lock 的后续开发不自动成为发布输入。

1. 固定当前 FlowWeave 工作树版本，核对 `infra/openhands/source.lock.json`、SDK 不可变源码归档、
   四包版本、Dockerfile 和 provenance 一致；确认没有不允许中断的活跃会话。
2. 从同一 commit 的最小构建输入构建 `linux/amd64` Runtime 镜像，执行
   `infra/openhands/contract_check.py`，核对实际镜像 digest、源码 commit、归档 SHA-256 和所需
   capability。切换前保留旧镜像的精确 rollback tag、原配置及服务日志。
3. 通过平台正式 Runtime 连接读取目标 Agent Workspace 的全部 OpenHands 原生活动状态，
   `running`／`starting`／`executing`／`stopping` 任一存在时不得切换；等待安全窗口后再次检查。
   保存原 binding／conversation 身份、持久挂载和恢复验证锚点，并在 Windows 主机保护原生持久状态备份。
4. 确认平台配置的 Agent Runtime 镜像引用已经解析到目标 digest 后，使用平台正式 replacement：
   `flowweave agent runtime-replace <workspace-id> -H 'Idempotency-Key: <本次唯一值>'`。
   先 `--dry-run` 核对请求；异步受理后轮询既有 Runtime，不重复提交，也不手工删除容器、
   清空目录或修改数据库 generation。沿用原 Workspace、原生 Conversation 持久状态和 Secret Reference。
5. 验收新的 active generation：实际容器 image digest、四包版本、`/server_info.build_git_sha`、
   provenance 必须与本次 source lock 一致；所需 capability 必须存在。以原 conversation ID
   读取原正式事件，核对 binding 身份及 Workspace／持久挂载保持，验证 readiness 和平台健康。
   认证目录动态同步变更还必须验证 `conversation_dynamic_context_v1` 及原生 late-secret context 契约。
   失败时保留日志，只按原镜像与受保护状态备份恢复受影响 Runtime，不清理业务数据。
6. 在进度文档记录代码 commit、source commit、镜像 digest、generation 和实际验证结果。
   若活跃会话或恢复验证阻止升级，明确记录未完成，不能把本次 baseline 发布记为同步完成。

此流程不改写已发布 Environment Version 或既有 FlowRun 的冻结镜像；这些资源仍按各自版本与
Runtime 生命周期更新。仅升级独立 Agent Runtime 镜像和 generation 时，不无故重启 Provider
或平台服务；确需更新 Provider／协议时，仍同步更新全部受影响服务并完成 Runtime 门禁。

### 部署后验证

```bash
docker compose --env-file .env -f infra/compose.yaml ps -a
docker compose --env-file .env -f infra/compose.yaml logs --tail=100 \
  migration runtime-provider api stream-api worker web
curl -fsS http://127.0.0.1:8080/health
curl -fsS http://127.0.0.1:8080/health/ready
curl -I http://127.0.0.1:5173/
```

不要用 `docker compose down -v`、删除 volume 或清空 Workspace 解决发布故障。保留日志，恢复上一个已知镜像并仅重建受影响服务。

## 局域网访问

Windows 主机本机可访问 `http://localhost:5173`。需要让同一局域网的设备访问时，在 Windows 主机的
`.env` 设置可访问的绑定地址和 API 地址，再重建 `web`：

```dotenv
FLOWWEAVE_BIND_ADDRESS=0.0.0.0
VITE_API_BASE_URL=http://<Windows-LAN-IP>:8080
```

```bash
docker compose --env-file .env -f infra/compose.yaml build --no-cache web
docker compose --env-file .env -f infra/compose.yaml up -d --no-deps --force-recreate web
```

在 PowerShell 使用 `Get-NetIPAddress -AddressFamily IPv4` 确认 Windows 的局域网 IP，然后通过
`http://<Windows-LAN-IP>:5173` 访问 Web。`FLOWWEAVE_BIND_ADDRESS=0.0.0.0` 会同时向局域网发布
Compose 中的 API 和 PostgreSQL 端口；仅应在受信任局域网使用，并按需要在 Windows 防火墙限制访问来源。
`.env` 仍包含密码、令牌和密钥，必须保持 Git 忽略。

### Alembic 版本号容量检查

Alembic 默认的 `alembic_version.version_num` 是 `VARCHAR(32)`，而 `0138_admin_resource_cleanup_operations` 的编号为 38 个字符。FR-565 的源码在 0138 开头自动将不足 128 字符的有界 VARCHAR 列扩为 `VARCHAR(128)`，随后才执行原有建表和版本记录；已有更宽 VARCHAR、无界 VARCHAR 或 TEXT 保持不变。扩宽与本次迁移同一事务，失败整体回滚，可直接重跑正式 migration 服务。扩宽锁等待上限为 5 秒，成功后恢复调用方原有 lock_timeout；降级不缩窄元数据列。

此兼容仅在包含 FR-565 源码的迁移入口执行。尚未包含修复的旧镜像仍须先检查容量，并在经过预检的目标上以有界锁等待扩为 `VARCHAR(128)`，再重跑；FR-564 已实跑该操作。不得改写已有 revision、手动 stamp head 或删除业务表代替迁移。已到达 0138 的数据库不会重执行该迁移。

可复现容量回归要求通过 `TEST_DATABASE_URL` 提供独立测试 PostgreSQL，并允许创建临时数据库；脚本仅迁移及移除自己创建的唯一数据库，不启动本地服务：

```bash
cd services/platform
uv run python scripts/migration_version_check.py --metadata-only
```

`--metadata-only` 使用无操作的 0137 前置 fixture、原样 0138 与正式迁移 env，验证空 Alembic 元数据、旧 32 字符列、失败回滚／重试、锁等待和既有宽列。这不等于完整业务迁移链验收；去掉该参数会执行真实完整迁移链。

### 历史空库迁移检查

FR-566 将 0003 中 `node_runs` 的定义固定为引入 `name` 前的结构，避免读取当前 ORM 提前创建未来字段；0092 仍正常添加可空 `VARCHAR(220)`。已经执行 0003 的数据库不会重跑该建表代码，revision 和现有表不变。使用独立 TEST_DATABASE_URL 执行真实迁移链与回滚／记录保留专项：

```bash
cd services/platform
uv run python scripts/migration_node_run_check.py
# 另外从独立空库向 head 验证；后续失败会以非零退出码返回
uv run python scripts/migration_node_run_check.py --probe-head
```

FR-566 的 PostgreSQL 16.9 实跑已通过真实空库到 0092、0092 故障回滚／重试与旧记录保留。FR-567 进一步将 0003 的 `flow_runs` 固定为初始十字段及历史约束，让后续迁移顺序引入环境、Lark、自动运行和调度字段；0093 仍正常添加两个可空调度标识及索引。已经执行 0003 的数据库不会重跑建表，已有 revision 不变。调度专项：

```bash
cd services/platform
uv run python scripts/migration_flow_run_check.py
# 完整链仍会以非零退出码报告后续独立阻塞
uv run python scripts/migration_flow_run_check.py --probe-head
```

FR-567 的隔离 PostgreSQL 实跑七项通过，覆盖真实链到 0093、失败回滚／重试和既有运行／调度记录保留；FR-566 七项回归也通过。FR-571 已固定 0004 的产物／绑定历史结构，消除提前引入的租户与 Runtime 字段；FR-572 进一步固定 0006 的 CapabilityImport 历史结构。FR-574／FR-575 已固定 0002 的 FlowEdge／FlowNode 历史结构。FR-576 已固定 0010 的端口映射历史结构。FR-577 已固定 0005 的门禁审计历史结构。FR-578 已固定 GatePolicy。FR-579 已固定 HumanAction 并验证用户内幂等转换。FR-580 已固定 RunEvent。FR-581 已固定 BackgroundTask；当前源码的真实独立空库完整链已通过 `0146_shared_flow_runs`，且完整 0094→0095 任务数据矩阵通过。FR-582 已完成 17 表混合数据的完整 0095 和当前 head 最终验收。上述脚本只创建／迁移／移除自己的唯一临时数据库，不连接正在运行的开发数据库，也不启动 Compose 服务。

Artifact 专项入口：

```bash
cd services/platform
uv run python scripts/migration_artifact_check.py
uv run python scripts/migration_artifact_check.py --probe-head
```

该专项真实迁移空库至 0094，然后单独执行原样 0095 的 Artifact／Binding 租户 DDL，验证回填、强制 RLS、事务失败回滚与记录保留；不写入或 stamp 0095，不能替代完整 revision 验收。FR-571 八项通过，FR-566／FR-567 共十四项回归通过；`--probe-head` 的完整链仍会传播后续独立阻塞。只使用独立 TEST_DATABASE_URL、唯一临时数据库及临时角色。

CapabilityImport 专项入口：

```bash
cd services/platform
uv run python scripts/migration_capability_import_check.py
uv run python scripts/migration_capability_import_check.py --probe-head
```

FR-572 八项验证历史十二字段、索引、0006 原子回滚／重试、真实链至 0094 的导入记录保留，以及原样 0095 导入表 owner 回填／RLS 隔离；不记录或 stamp 0095。导入夹具覆盖 VALIDATED／EXPIRED，不覆盖 COMMITTED 内容重编译。既有三组回归共二十二项通过；完整链仍有后续门禁配置阻塞，不能以部分 DDL 成功代替完整 revision 验收。脚本只使用独立 TEST_DATABASE_URL，移除自身唯一临时数据库和角色，不启动服务。

FlowEdge 专项入口：

```bash
cd services/platform
uv run python scripts/migration_flow_edge_check.py
uv run python scripts/migration_flow_edge_check.py --probe-head
```

FR-574 八项验证历史控制边结构、0002 回滚／重试、真实链至 0094 的身份和顺序保留，以及原样 0095 FlowEdge owner 回填／RLS；不记录或 stamp 0095。FR-575 已将夹具调整为真实 NodeAsset 和不带 owner 的历史节点，通过原始 FK 创建控制边。既有四组回归三十项通过；完整链仍在门禁配置重复租户字段阻塞。脚本只使用独立 TEST_DATABASE_URL 和唯一临时数据库／角色，不启动服务。

FlowNode 专项入口：

```bash
cd services/platform
uv run python scripts/migration_flow_node_check.py
uv run python scripts/migration_flow_node_check.py --probe-head
```

FR-575 八项验证历史节点八字段、索引和 FK、0002 回滚／重试、真实链至 0094 的节点身份／配置／坐标保留，以及原样 0095 FlowNode owner 回填／RLS，不记录或 stamp 0095。更新后的 FlowEdge 及其他专项共三十八项回归通过；完整链仍在 GatePolicy 阻塞。只使用独立 TEST_DATABASE_URL 和自身唯一临时数据库／角色，不启动服务。

FlowPortMapping 专项入口：

```bash
cd services/platform
uv run python scripts/migration_flow_port_mapping_check.py
uv run python scripts/migration_flow_port_mapping_check.py --probe-head
```

FR-576 八项验证 0010 历史六字段、唯一目标输入键／索引／FK、原子回滚及真实链至 0094 的映射保留，以及原样 0095 owner 回填／RLS；不记录或 stamp 0095。既有回归四十六项通过；完整链仍在 GatePolicy 阻塞。只使用独立 TEST_DATABASE_URL 和自身唯一临时数据库／角色，不启动服务。

GateEvaluation 专项入口：

```bash
cd services/platform
uv run python scripts/migration_gate_evaluation_check.py
uv run python scripts/migration_gate_evaluation_check.py --probe-head
```

FR-577 八项验证 0005 历史十三字段、审计唯一键／索引／FK、原子回滚与真实空链至 0094，以及原样 0095 owner 回填／RLS 后 FAIL／PASS 审计十三字段保持。夹具在 0094 植入，不覆盖有审计记录的早期完整历史迁移。既有五十四项回归通过；完整链仍在 GatePolicy 阻塞，不记录或 stamp 0095。只使用独立 TEST_DATABASE_URL 和自身唯一临时数据库／角色，不启动服务。

## 回滚与容量维护

发布前记录旧 image ID 并创建时间戳 rollback tag。发生回归时先保留日志和数据库错误状态，再将受影响服务恢复到该镜像并 `--no-deps --force-recreate`。

Windows 开发主机不使用远端容量维护脚本或 Linux `systemd` 定时任务。任何删除操作需要明确授权、先盘点目标并保留日志。不要使用 `docker system prune`、`docker image prune -a`、强制删除镜像或清理 volume/Workspace 作为日常维护手段。详情见[Windows 开发主机的容量维护](storage-maintenance.md)。

### 环境 HOME 缓存边界

固定 Runtime 镜像构建及新建 Runtime／环境配置终端默认关闭 uv、pip 的持久下载缓存。npm 缓存
使用有 1 GiB 上限的独立 tmpfs `/tmp/flowweave-package-cache`，允许 `npx` 执行其中的包入口；
其余 `/tmp` 仍禁止直接执行。HOME 初始化只排除已知的 uv／pip／pnpm／node 下载缓存和
`.npm`，仍保留认证、配置、已安装工具以及 `.cache/ms-playwright` 中的浏览器。已有 HOME 不因初始化
被清空；现有会话不为启用该默认值强制 replacement。用户仍可显式启用下载缓存；此时缓存生命周期
由其环境用途决定，不能与会话、附件、工作区或已安装依赖混为一类。

已有 uv 缓存维护前须确认没有包安装进程、没有安装目录以 symlink 依赖缓存；用原生 `uv cache clean`
回收下载缓存并检查实际可用空间。容器维护助手应挂载缓存的父目录，避免直接挂载 cache root 导致
删除挂载点时返回 EBUSY。JetBrains 缓存只在相关进程和文件引用均不存在时处理，配置与项目保留。

### 环境配置终端中的 npm 和 Meegle CLI

默认种子镜像提供 Node.js 24.22.1、npm／npx 12.2.2 和 Meegle CLI 1.0.28。发布新种子后，
新建环境会锁定新镜像；已有环境及已发布版本继续使用各自冻结的镜像。关闭终端视图不会更换镜像。

镜像构建只全局安装 [Meegle npm 包](https://github.com/larksuite/meegle-cli/tree/v1.0.28)，不运行
会安装 Agent Skill、配置站点并发起登录的向导。需要在 FlowWeave Agent 中使用官方 Skill 时，
可另行导入对应版本的 [meegle Skill](https://github.com/larksuite/meegle-cli/tree/v1.0.28/skills/meegle)
并按会话选择。预装后，在实际使用 CLI 的终端内执行：

```bash
meegle auth login --host project.feishu.cn --device-code
meegle auth status
```

国际版用 `meegle.com`，私有租户用其实际域名。保持登录命令运行，并在浏览器打开终端显示的
授权链接。无系统钥匙串时，CLI 使用 HOME 下的加密凭据文件；该凭据与容器 hostname 和
`USER` 相关，切换容器后如状态未通过，请在目标终端重新登录。无人值守使用时，从受保护的
运行时凭据注入 `MEEGLE_HOST` 与 `MEEGLE_USER_ACCESS_TOKEN`，不要将 token 写入镜像或命令历史。


GatePolicy 专项：`uv run python scripts/migration_gate_policy_check.py`（在 services/platform 执行）；追加 `--probe-head` 运行真实全链并传播后续错误。九项专项及六十二项回归通过，验证正数 timeout 行为与配置保持；专项原样执行该表 0095 _add_owner，不记录／stamp 0095。完整链尚未通过。


HumanAction 专项：`uv run python scripts/migration_human_action_check.py`（services/platform）；`--probe-head` 真实执行全链。九项专项加七十一项回归通过；原样 0095 表 DDL 和该表唯一键元数据子集验证不记录／stamp 0095，不代替完整 revision。


RunEvent 专项：`uv run python scripts/migration_run_event_check.py`（services/platform）；追加 `--probe-head` 执行真实全链。九项专项与八十项回归通过，数据库 cursor sequence 继续递增、事件七字段保持；仅该表 owner DDL 不代替完整 0095，当前 BackgroundTask 阻塞仍存在。


BackgroundTask 专项：`uv run python scripts/migration_background_task_check.py --probe-head`（services/platform）。本专项执行完整正式 0095 迁移、故障回滚／重试／往返、用户内幂等、无 RLS 全局读取，并验证 populated tasks 与独立空库均到 head，后期队列索引保持正确。十二项专项加八十九项回归与空库 head 共 102 项通过；不会连接正在运行的开发数据库或部署镜像。


最终完整链验收：在 services/platform 执行 `uv run python scripts/migration_chain_check.py`，只接收独立 TEST_DATABASE_URL。七项验证 17 表混合样本的完整 0095 故障回滚／重试／往返、owner/RLS 投影、当前 head 原字段保持、long revision 容量和另一独立空库完整链；全部通过。前序专项针对单表的成功结论仍保留原验收边界，最终脚本使用完整正式 revisions，未 stamp／跳步。历史空库链本轮已通过；将这些迁移用于 Windows 开发数据库前仍须执行迁移服务并完成健康检查。
