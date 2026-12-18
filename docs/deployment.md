# 部署与运维

本指南定义 Windows 个人主机上的 FlowWeave 开发部署。该 Windows 主机是当前唯一部署目标；Docker Engine、Git 工作树、镜像构建和 Compose 都运行在该主机的 WSL 中。开发电脑只负责提交和推送；Windows 仅提供 SSH 与 WSL 宿主能力，不维护部署源码工作树。

已恢复的开发栈使用 WSL 中受保护的 Compose 配置目录。该目录包含 `docker-compose.yaml` 和 `.env`，并持有现有 PostgreSQL、Artifact 与工作区数据。它不在 Git 工作树中，不得复制、提交、打印或用 `infra/compose.yaml` 覆盖。

## 标准开发部署流程

日常开发电脑负责修改、验证、提交和推送代码；WSL Linux 文件系统中的独立工作树负责拉取已提交代码、构建镜像并运行现有 Compose 服务。不要复制源码压缩包、传输 Docker 镜像或手工同步数据目录。PostgreSQL、Artifact volume 和宿主机工作区是持久开发数据，正常更新服务时保留它们。

### 运行配置

在 WSL Linux 文件系统的工作树创建 `.local/windows-wsl-deploy.env`，内容从 `deploy/windows-wsl-deploy.env.example` 复制并按本机 WSL 的受保护 Compose 目录填写。该文件只包含本机路径和 Web 镜像标签，已被 Git 忽略。

运行时 `.env` 只保留在受保护 Compose 目录中。它包含密码和密钥，不能复制到工作树、开发电脑、Git 或日志。`infra/compose.yaml` 是源码中的全新本地栈定义，不是已恢复 WSL 栈的更新入口。

### 从其他开发机或 Codex 会话发起

不在 Windows 主机上的操作者不能假设自己有 `wsl` 命令，也不能从仓库推断 Windows 地址、SSH 身份或工作树路径。每台可发起部署的开发机必须有 Git 忽略的 `.local/windows-wsl-control.env`；从 `deploy/windows-wsl-control.env.example` 创建它，并仅在本机填写以下非密钥定位信息：

- `FLOWWEAVE_WINDOWS_SSH_TARGET`：受管 Windows 主机的 SSH 目标。
- `FLOWWEAVE_WSL_REPO_PATH`：WSL Linux 文件系统中的独立工作树绝对路径，必须不在 `/mnt` 下。
- `FLOWWEAVE_WSL_DEPLOY_CONFIG`：工作树内的 WSL 部署配置相对路径。

在任何拉取、构建、迁移或重启前，先在发起部署的电脑执行：

```bash
scripts/verify-windows-wsl-deploy.sh --config .local/windows-wsl-control.env
```

该命令经 SSH 进入目标 WSL，只检查配置文件、仓库身份、LF 换行配置、当前分支和未提交修改。它不会读取或打印运行时 `.env` 的内容，也不会修改远端。预检失败时停止：缺少本机控制配置时向用户索取受管目标；WSL 工作树有修改时由用户决定如何处理。不得用 `git reset --hard` 或工作树覆盖来绕过预检。

### 每次 Web 更新

1. 在开发电脑完成修改、验证、提交并推送目标分支。
2. 在 Windows 的 **WSL** 中使用 WSL Git 快进更新 Linux 文件系统中的工作树。若当前会话运行在另一台电脑，先根据上节的控制配置通过 SSH 进入 Windows，再调用 `wsl.exe` 执行同一命令。若 Git 配置了代理，先确保该代理可用；不要为了部署永久改写系统代理配置。

   ```bash
   cd <WSL Linux 文件系统中的 FlowWeave 工作树>
   git status --short --branch
   git fetch origin
   git pull --ff-only origin <branch>
   git rev-parse --short HEAD
   ```

3. 在 Windows 的 **WSL** 中，以 root 调用定向部署脚本。若当前会话运行在另一台电脑，通过上节已经验证的 SSH 连接调用 Windows 的 `wsl.exe` 进入同一 WSL；不要在发起部署的非 Windows 电脑上直接运行该命令。脚本先验证受保护 Compose 配置，为当前 Web 镜像创建回滚标签，再无缓存构建并只重建 `web`。

   从非 Windows 电脑发起时，使用 `wsl.exe -u root -e bash` 进入 WSL 的 root 用户后再执行脚本。不要在无交互 SSH 会话中调用 `sudo`，否则在未配置免密 sudo 时会等待密码并超时。Windows 本机已在 root shell 中时可直接执行脚本；普通 WSL shell 中仍可使用 `sudo`。

   ```bash
   cd <WSL Linux 文件系统中的 FlowWeave 工作树>
   sudo FLOWWEAVE_REPO_ROOT="$PWD" scripts/deploy-wsl-web.sh \
     --config .local/windows-wsl-deploy.env
   ```

4. 验证容器状态、首页和发布的静态资源。失败时保留日志，使用脚本输出的回滚镜像标签仅重建 `web`；不要删除卷、工作区或数据库。

### WSL 部署配置故障排查

`.local/windows-wsl-deploy.env` 位于 **WSL 独立工作树**，不在发起部署的开发电脑上。`FLOWWEAVE_WSL_CONFIG_DIR` 必须是 WSL 中受保护 Compose 目录的绝对路径，并且该目录必须同时包含 `docker-compose.yaml` 和 `.env`。它不能指向 Git 工作树、`infra/compose.yaml` 或 Windows 挂载路径。

若部署脚本报告 “Protected Compose configuration is incomplete”，先在 WSL 中只检查配置的目录和文件存在性，不输出 `.env` 内容：

```bash
cd <WSL Linux 文件系统中的 FlowWeave 工作树>
set -a
source .local/windows-wsl-deploy.env
set +a
test -d "$FLOWWEAVE_WSL_CONFIG_DIR"
test -f "$FLOWWEAVE_WSL_CONFIG_DIR/docker-compose.yaml"
test -f "$FLOWWEAVE_WSL_CONFIG_DIR/.env"
```

路径失效时，只更新该 Git 忽略配置中的 `FLOWWEAVE_WSL_CONFIG_DIR`，并保留配置副本以便回退。修正后重新执行前置预检；不得以复制、打印或覆盖受保护 `.env` 的方式排障。

### 从 Windows 挂载工作树迁移

不得移动、重置或复用旧的 Windows 工作树。先在 WSL Linux 文件系统创建新的独立克隆，例如
`/home/<wsl-user>/WorkSpace/FlowWeave`，并在其中设置 `core.autocrlf=false`、`core.eol=lf`。仅复制旧
工作树中 Git 忽略的 `.local/windows-wsl-deploy.env` 到新工作树；受保护 Compose 配置目录、其 `.env`、
数据库、Artifact volume 与宿主机工作区全部保持原位。新的工作树预检、构建和部署成功后，旧 Windows
工作树只保留为回退参考，不再作为部署输入。

### 首次创建全新开发栈

只有在没有需要恢复的持久数据的新主机上，才从 `infra/compose.yaml` 与工作树 `.env` 创建全新栈。该初始化流程不能用于覆盖已恢复的 WSL Compose 配置。

```powershell
Copy-Item .env.example .env
docker compose --env-file .env -f infra/compose.yaml config --quiet
make rebuild-deploy
```

## 其他服务更新

平台 API、stream-api、Worker、Alembic 迁移和 Runtime 的更新仍必须使用同一个受保护 Compose 配置，不得改用工作树的 `infra/compose.yaml`。平台更新先迁移，再更新 `api`、`stream-api` 和 `worker`；Runtime 更新先确认没有不允许中断的活跃会话，并同步处理 `runtime-provider`。这些范围必须在执行前完成单独预检，不能以 Web 脚本替代。

更新 `infra/openhands/**` 后，新镜像只会影响之后创建或正式 replacement 的 Runtime；已运行 Runtime 不会原地变更。发布新的 Environment Version 或通过正式 Runtime 生命周期替换 generation。

显式替换 Agent Workspace 时，工作区可切到平台配置的新镜像，已有父子会话的历史授权仍冻结在
原 generation。切换前必须核验空闲状态并备份持久会话；平台通过原生父子身份校验后才开放新
generation。若候选镜像确定性校验失败，平台尝试恢复前一版镜像；需验收实际 digest，不能仅凭
`ACTIVE` 状态判断已升级。

### 独立 Agent Runtime 基线同步

`infra/openhands/source.lock.json` 是当前新构建的唯一源码身份入口。推进锁定版本与归档后执行
`python infra/openhands/sync_baseline.py --write`，复核其生成的发布代码身份、镜像 Dockerfile、
契约探针身份和 provenance，再运行不带 `--write` 的检查。CI、Platform 与 Runtime 镜像构建
均阻止这些资产不一致。该命令只同步身份，不声明新上游自动兼容：正式类型、事件与能力契约仍须
通过固定实际镜像探针；新增受支持的 V5 源码／归档组合必须明确登记并验收。

Environment 发布在导出配置容器前核对 Provider 资产及实际 builder 镜像的四包版本和源码身份；
不一致直接失败，保留配置终端与环境认证卷。确定性契约失败不自动重试；修复后通过原 Setup
Session 的发布入口恢复同一版本，已生成且身份匹配的最终镜像可重新验证并复用。已发布版本与
既有 FlowRun 始终按自身冻结的 manifest 验证，不随当前 source lock 重解释或改写。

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
CONFIG_DIR=<受保护 Compose 配置目录>
docker compose --env-file "$CONFIG_DIR/.env" -f "$CONFIG_DIR/docker-compose.yaml" ps -a
docker compose --env-file "$CONFIG_DIR/.env" -f "$CONFIG_DIR/docker-compose.yaml" logs --tail=100 \
  migration runtime-provider api stream-api worker web
docker compose --env-file "$CONFIG_DIR/.env" -f "$CONFIG_DIR/docker-compose.yaml" ps -q api \
  | xargs docker inspect --format '{{.State.Health.Status}}'
docker compose --env-file "$CONFIG_DIR/.env" -f "$CONFIG_DIR/docker-compose.yaml" port web 80
```

不要用 `docker compose down -v`、删除 volume 或清空 Workspace 解决发布故障。保留日志，恢复上一个已知镜像并仅重建受影响服务。

## 局域网访问

使用受保护 Compose 配置公布的 Web 主机端口。先在 WSL 查询映射，再从 Windows 或同一局域网设备访问该端口：

```bash
CONFIG_DIR=<受保护 Compose 配置目录>
docker compose --env-file "$CONFIG_DIR/.env" -f "$CONFIG_DIR/docker-compose.yaml" port web 80
```

在 PowerShell 使用 `Get-NetIPAddress -AddressFamily IPv4` 确认 Windows 的局域网 IP，再通过
`http://<Windows-LAN-IP>:<Web 端口>/` 访问。改变绑定地址、端口或编译期 `VITE_*` 变量前，先备份受保护 Compose 配置并单独验收；不得为暴露 Web 而顺带向局域网开放 PostgreSQL 或其他内部服务。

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
