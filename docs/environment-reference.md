# 环境配置参考

从 `.env.example` 创建 `.env` 后按 Windows 开发主机填写。本文件只说明需要理解或调整的变量；完整默认值以 `.env.example` 与 `infra/compose.yaml` 为准。

## 必填项

| 变量 | 要求 |
| --- | --- |
| `FLOWWEAVE_RUNTIME_HOST_WORKSPACE_ROOT` | Docker daemon 可见的绝对目录。存放持久工作区，不能使用相对路径。 |
| `SANDBOX_RUNTIME_NETWORK_MODE` | `egress`（需要访问模型/MCP）或 `isolated`（仅访问显式连接的资源）。 |
| `DOCKER_CONTROLLER_API_KEY` | 至少 32 字符，供 API 调用 Runtime Provider。 |
| `DOCKER_CONTROLLER_WORKER_API_KEY` | 至少 32 字符，且必须与 API key 不同，供 Worker 调用 Runtime Provider。 |

## 数据与平台安全

| 变量 | 用途 |
| --- | --- |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | PostgreSQL 数据库和账号。局域网共享的开发主机应替换示例密码。 |
| `CREDENTIALS_MASTER_KEY` | 加密保存的模型服务凭据主密钥；使用真实凭据时必须设置安全随机值。 |
| `OPENHANDS_SESSION_API_KEY` | Runtime 会话访问密钥；必须替换示例值。 |
| `FLOWWEAVE_ADMIN_PASSWORD` / `FLOWWEAVE_USER_PASSWORD` | 本地认证账号配置。LDAP 模式仍保留 `flowweave` 超级管理员密码；普通用户由 LDAP 验证。 |
| `AUTH_PROVIDER` | `local`（默认）或 `ldap`。LDAP 模式下仅本地 `flowweave` 超级管理员可进入用户管理并授权目录用户。 |
| `LDAP_URL` / `LDAP_BASE_DN` | LDAP 服务地址和搜索根，必须通过受保护的部署配置显式提供，不设私有默认值。生产应优先使用 LDAPS 或启用 StartTLS。 |
| `LDAP_SEARCH_BIND_DN` / `LDAP_SEARCH_BIND_PASSWORD` | 只读搜索账号。LDAP 模式必填；密码只能存放在受保护的部署 Secret 中。 |
| `LDAP_USER_SEARCH_FILTER` / `LDAP_USER_LIST_FILTER` | 登录时按 `uid` 搜索的筛选器和用户管理页目录列表筛选器；前者必须包含 `{uid}`。 |
| `LDAP_START_TLS` / `LDAP_TLS_CA_CERT_FILE` | `ldap://` 默认启用 StartTLS；可配置受信 CA 证书文件。受管内部目录经明确授权可设置 `LDAP_START_TLS=false` 使用明文连接；`ldaps://` 始终使用并校验 TLS。 |
| `FLOWWEAVE_BIND_ADDRESS` | Compose 暴露服务的绑定地址；默认 `127.0.0.1`。 |
| `POSTGRES_PORT` | 宿主机 PostgreSQL 端口；默认 `55432`。 |

密钥只能保存在受权限保护的 `.env` 或受管 Secret Store 中。不要写入 Docker image、Runtime Manifest、Snapshot、工作区、日志或测试夹具。

## Runtime 与工作区

| 变量 | 用途 |
| --- | --- |
| `RUNTIME_ADAPTER` | 正常运行使用 `openhands`；`mock` 只用于明确的测试。 |
| `RUNTIME_BACKGROUND_SEARCH_PER_RUNTIME_CONCURRENCY` / `RUNTIME_BACKGROUND_SEARCH_SLOT_TIMEOUT_SECONDS` / `RUNTIME_BACKGROUND_SEARCH_PAGE_TIMEOUT_SECONDS` | 会话全文搜索每个 Runtime 的后台并发、排队等待及单页请求最长时间；默认 `1`／`300`／`300` 秒。搜索使用独立 HTTP 连接池，不占用 hydration 的正式读取舱壁；hydration 活跃时搜索会在下一页前让出。 |
| 会话搜索结果 | 搜索没有会话数、页数或命中数上限；它会以低优先级逐页遍历所选工作区的完整原生 EventLog，直到结果结束。每个 Runtime 同时只允许一个搜索，每页最多 `2` 秒且 hydration 活跃时先让出，因此搜索可能较慢，但不会因数量上限而遗漏较早结果。 |
| `AGENT_WORKSPACE_RUNTIME_IMAGE` | Agent Workspace 使用的固定 Runtime image。 |
| `AGENT_WORKSPACE_RUNTIME_MEMORY` / `AGENT_WORKSPACE_RUNTIME_CPUS` | Agent Workspace 专属内存／CPU 限额；默认分别为 `4g`、`3.0`，不影响 FlowRun 或 Environment Runtime。 |
| `OPENHANDS_RUNTIME_BUILDER_IMAGE` | 发布 Environment Version 时用于官方 OpenHands 构建链的镜像。 |
| `SANDBOX_MANAGER_SCOPE` | Runtime Provider 所管理资源的作用域标签。 |
| `SANDBOX_RUNTIME_IDLE_TTL_SECONDS` / `SANDBOX_RUNTIME_HARD_TTL_SECONDS` | 可控 Runtime 的空闲/硬性存活上限。 |
| `SANDBOX_STORAGE_SIZE` | 动态 Runtime 的存储配额。 |
| `DOCKER_SOCKET_GID` | Linux Docker socket 所属 GID；Docker Desktop 使用 `0`，Linux 可用 `stat -c '%g' /var/run/docker.sock` 查询。 |

持久根目录由平台按运行分配。不要手工递归 `chmod`、`chown`、删除 `.agent-workspaces` 或 OpenHands state 目录；权限和所有权不符合预期会使分配失败。

## API 并发通道

`API_BLOCKING_POOL_SIZE` 是每个 API worker 的同步数据库／线程总预算，不是每个 Runtime 的并发数。
默认 `8` 分为首屏 hydration `2`、消息派发 `1`、工作区文件／Git `1`、慢生命周期 `1`、普通交互／变更 `3`。
工作区通道从已有预算中预留，SQL pool 不允许 overflow；原有独立 history pool 继续处理历史事件和侧栏分页，
不会再被文件扫描或 Git 操作占用。`/metrics` 的数据库 pool 指标可分别观察 `workspace` 和 `history`。
API blocking 预算小于 `5` 时没有额外预留空间，工作区仍与 history 共用同一个 semaphore、executor 和 SQL pool；
单槽 stream-api 与 Worker 保持原有预算。默认 Compose 总连接预算仍为 `88`，没有增加 PostgreSQL 上限。

模型切换、能力加载、凭据同步、fork、删除、原生重命名和节点创建／宿主预置走独立 lifecycle 通道，
确认决策保留普通 mutation 准入，发送／首屏／中断继续使用各自保留通道。`/metrics` 的数据库 pool 指标包含
`lifecycle`。API blocking 预算小于 `6` 或 Worker 不分配 lifecycle 保留容量，回退到原 mutation 的同一个
准入、executor 与 SQL pool。默认单槽 lifecycle 限制每进程的慢变更压力，不是跨进程或跨 Runtime 的全局锁；
同会话的数据库行锁及 OpenHands 原生状态锁仍然有效。

`RUNTIME_LIFECYCLE_SATURATED` 表示慢变更尚未开始执行，等待 `BLOCKING_POOL_TIMEOUT_SECONDS` 后未获得槽位。
取消排队请求不会启动写操作；取消已提交线程的浏览器请求不代表撤销写操作，槽位一直持有到实际执行、
事务提交／回滚及回调完成。此通道不自动重试写操作，也不把既有同步 API 改为后台任务。

`RUNTIME_AUXILIARY_SATURATED` 表示 API 工作区通道排队超时；
`RUNTIME_AUXILIARY_READ_SATURATED` 则表示适配器的每 Runtime 展示性读取通道饱和，两者不能混淆。
固定 OpenHands 的会话详情、按 ID 读取事件及无过滤事件窗口共用独立 read executor，默认 `8` 线程。
服务配置 `max_concurrent_reads`（或 Agent Server 启动环境 `OH_MAX_CONCURRENT_READS`）允许 `1`–`32`，
与后台搜索／Context 的两个线程及控制／生命周期通道隔离，deferred init 保留启动配置。
该配置属于 Agent Server；只写入平台 `.env` 不会调整已运行 Runtime。平台的
`RUNTIME_READ_PER_RUNTIME_CONCURRENCY` 仍默认每 API worker、每 generation `2`，四 worker 最多
提供 `8` 个正式读取工作单元，不应随 Runtime 线程数同时放大为每 worker `8`。线程扩容不增加数据库预算，
也不消除同会话原生锁等待；新来源版本须构建镜像并通过正式 Runtime 生命周期生效。
浏览器历史预取每页至少间隔 `1.5` 秒，
隐藏页面时停止并取消浏览器在途请求，恢复可见后从已加载的下一页继续。同入口游标完成后不自动重复扫描，
新入口游标仍可加载；这些措施不限制完整历史条数。取消浏览器请求不会提前释放仍在执行的后端线程。
用户消息刻度使用独立的 `message-index` 请求，在历史读取通道内按正式游标读取同一分支，
一次返回早于首屏窗口的用户消息 ID 和限长预览，不等待浏览器逐页预取。点击未缓存的刻度时，
浏览器仍逐页读取正文并让前台事件读取优先，但跳过页间等待，直到找到目标消息。

## 个人助手长期记忆

| 变量 | 用途 |
| --- | --- |
| `HINDSIGHT_API_URL` | FlowWeave Worker 与经过认证的控制面 API 可访问的内部 Hindsight API 根地址。留空时不进行任何记忆同步、历史回填或记忆库检索。浏览器和 OpenHands Runtime 不得配置或访问此地址。 |
| `HINDSIGHT_API_KEY` | 可选 Hindsight Gateway 凭据，只能写入受保护 Compose `.env`。 |
| `HINDSIGHT_SYNC_SECONDS` | Worker 扫描正式会话变更的间隔，默认 `60` 秒，范围 `10`–`3600`。 |
| `HINDSIGHT_SYNC_BATCH_SIZE` | 每轮最多处理的会话数，默认 `5`，范围 `1`–`50`。 |
| `HINDSIGHT_IMAGE` | Hindsight 容器镜像。部署时应在受保护 `.env` 固定为经过验证的 tag 或 digest；该服务只在 `hindsight` Compose profile 中启动。 |
| `HINDSIGHT_API_LLM_PROVIDER` | Hindsight 用于事实抽取与归并的模型提供商。对于 OpenAI 兼容网关使用 `openai`。 |
| `HINDSIGHT_API_LLM_BASE_URL` | OpenAI 兼容模型网关的 `/v1` 根地址。仅传给 Hindsight 容器，不传给 FlowWeave API、浏览器或 OpenHands Runtime。 |
| `HINDSIGHT_API_LLM_API_KEY` | Hindsight 专用模型密钥，只能写入受保护 Compose `.env`。 |
| `HINDSIGHT_API_LLM_MODEL` | Hindsight 使用的模型 ID，例如网关要求的 `hst-llm/gpt-5.6-luna`。 |
| `HINDSIGHT_API_EMBEDDINGS_PROVIDER` | 记忆语义检索的 embedding 提供商。首版固定为本地 `local`，不需要额外 API Key。 |
| `HINDSIGHT_API_EMBEDDINGS_LOCAL_MODEL` | 本地 embedding 模型。首版固定为多语言的 `hindsight-ai/hs-embed-1`。首次启动会下载模型到 Hindsight 持久卷。 |
| `HINDSIGHT_API_EMBEDDINGS_LOCAL_FORCE_CPU` / `HINDSIGHT_API_EMBEDDINGS_LOCAL_MAX_CONCURRENT` | Windows WSL 开发机默认强制 CPU、单并发，避免 embedding 与数据库、OpenHands Runtime 争抢内存。 |
| `HINDSIGHT_API_WORKER_ID` | Hindsight 稳定 Worker 身份。容器重启后保持不变，避免处理中任务遗留在旧容器 ID 下。 |

配置 `HINDSIGHT_API_URL` 后，Worker 会从 OpenHands 的正式事件树读取每个未删除会话的完整活动分支，
再通过 FlowWeave Gateway 写入对应用户独立的 Hindsight bank。仅用户的 Agent Workspace 会话属于个人记忆范围；FlowRun 节点会话是共享执行记录，绝不进入个人记忆。已归档会话同样会回填；尚在创建中的会话先
建立空水位，首条正式消息出现后自动同步。首次启用时，未建立同步水位的现有会话自动分批回填；同一会话固定
使用一个 Hindsight `document_id`，成功重试会替换该文档，不会累积重复记忆。
FlowWeave 只在本地保存同步水位、正式事件身份和正文摘要，不复制会话正文。会话删除时会删除本地同步水位；
Hindsight 文档的保留与删除由后续记忆保留策略处理，不能通过删除本地行假装已清除外部记忆。

Hindsight 容器只加入 FlowWeave 默认 Docker 网络，未发布 `8888` API 端口或 `9999` 控制面端口到宿主机。Worker 和 API 只在该内网中调用它；启用时将
`HINDSIGHT_API_URL` 设为 `http://hindsight:8888`，并以 `docker compose --profile hindsight ... up -d hindsight`
启动。模型网关必须支持 OpenAI Chat Completions 兼容接口与 JSON Schema 结构化输出。

embedding 模型必须在第一次写入记忆前确定。后续变更模型时，需按 Hindsight 的正式 `reembed` 流程重建既有向量，
不能让不同模型生成的向量混在同一个索引中。

## 网络、集成与开发体验

| 变量 | 用途 |
| --- | --- |
| `VITE_API_BASE_URL` | Web 镜像构建时的 API 基础地址。本机默认 `http://localhost:8080`；局域网访问时填写 Windows 主机的 `http://<Windows-LAN-IP>:8080`，修改后必须重建 `web`。 |
| `MAVEN_SHARED_HOST_ROOT` | 可选的只读 Maven 根目录，需含 `Repository/` 和 `conf/settings.xml`，且必须是绝对路径。 |
| `IDE_SSH_HOST` / `IDE_SSH_USER` / `IDE_SSH_PORT` | 可选 JetBrains Gateway SSH Remote 入口。 |
| `PLUGIN_RESOLVER_ALLOWED_HOSTS` | Plugin resolver 可访问的来源域名白名单。 |
| `RATE_LIMIT_REDIS_URL` | 可选 Redis/Valkey 限流后端；未配置时每个 API 进程独立计数。 |
| `RATE_LIMIT_READ_REQUESTS_PER_MINUTE` | 每个登录用户的只读请求额度，默认 `600`；用于页面轮询、列表和状态查询。 |
| `RATE_LIMIT_USER_REQUESTS_PER_MINUTE` | 每个登录用户的普通操作请求额度，默认 `120`；不包含只读请求和会话消息。 |
| `RATE_LIMIT_CONVERSATION_MESSAGES_PER_MINUTE` | 同一用户在同一会话中的消息请求额度，默认 `20`。 |

三类请求分别计数，页面轮询不会消耗普通操作或会话消息额度。超限响应为 HTTP `429`，并携带 `Retry-After: 60`。

`egress` 只代表 Runtime 可以使用 Docker NAT；它不是出站白名单或代理策略。需要限制出站时，在 Windows 主机或局域网网关配置网络规则。

## 环境版本与凭据

在 Web 中创建 Environment 后，使用 Setup Session 安装工具或完成受支持的登录，然后发布为不可变 Environment Version。发布记录实际 image digest；后续 FlowRun 使用已冻结版本，而非浮动 tag。

例如，需要 Lark CLI 时，在该 Environment 的 Setup 终端中执行：

```bash
lark-cli config init --new
lark-cli auth login --domain all
```

CLI 状态由 Controller 管理的环境凭据卷保存，不应复制到代码仓库、节点工作区、镜像层或 Agent 消息。
