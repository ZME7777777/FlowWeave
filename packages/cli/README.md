# @talos-ai/cli

`@talos-ai/cli` 是可独立安装的 Talos 平台命令行客户端，要求 Node.js 22 或更高版本。包中不包含 Python、Docker 或平台源码依赖。

完整的 npm 权限、版本发布、安装回退、平台命令与排错步骤见[CLI 使用与维护手册](https://github.com/ZME7777777/talos/blob/master/docs/talos-cli-maintenance.md)。

```bash
npm install -g @talos-ai/cli
talos config init --base-url https://host.example/flowweave
talos auth login
talos health --ready
```

配置只保存基础 URL 到 `~/.config/talos/config.json`（优先使用 `TALOS_CONFIG_PATH`，兼容旧变量）。登录会话单独保存到同目录的 `auth.json`（优先使用 `TALOS_AUTH_PATH`，兼容旧变量），文件权限为 `0600`，并且只会发送给登录时的同一平台地址。使用 `talos auth status` 检查当前身份，使用 `talos auth logout` 撤销服务端会话并删除本地文件。默认登录会隐藏密码输入；非交互环境使用 `--password-stdin`，不要把密码写进命令参数、脚本或日志。

仓库 Python 开发入口使用 `talos-dev`、`config.toml` 和 `resource` 命令。面向平台用户及 skills 的客户端为本 npm 包，`talos --help` 应包含 `auth`。若 PATH 命中了 Python 入口，需切换到 npm 安装入口。本文新增快捷命令随 CLI 发行版本提供，较旧安装可先通过已登录 Node.js 客户端的通用 `api`／`upload`／`ws` 调用对应公开契约。

页面域命令包括 `node`、`node-directory`、`capability`、`event-trigger`、`environment`、`credential`、`flow`、`run`、`schedule`、`case`、`model` 和 `agent`。它们分别覆盖节点资产、能力仓库、运行事件触发器、终端环境、网站认证条目、流程编排、FlowRun、FlowRun 周期调度、大模型配置与 Agent 工作台的常用原子操作。`credential` 管理网站凭据，不等于 `auth` 用户登录；Agent 会话定时任务通过 `agent schedules` 与 `agent schedule-*` 管理，不能与顶层 `schedule` 混用。每个命令的 JSON 请求体与在线 OpenAPI 一致；运行 `talos <域> --help` 查看映射。

工作区浏览支持按需详情、增量目录、受授权的 Git 历史/提交/Diff 与创建普通文件或目录：使用 `agent workspace-details [--full-index]|workspace-directory|workspace-git-repositories|workspace-git-log|workspace-git-commit|workspace-git-diff|workspace-entry-create` 处理顶层 Agent Workspace；在 FlowRun 节点范围内使用对应的 `run workspace-* <run-id> --attempt <attempt-id>`。`--full-index` 只在用户确实需要完整索引时使用，默认优先按目录读取。Git 操作只接受由工作区 API 返回的 `repository_path`、commit 和文件路径，不能从本地或显示名称猜测。`agent hydration|head` 与 `run hydration|head` 读取会话原生状态；它们不修改 Conversation。

连续自动记录的可移植初始配置使用 `run automatic-config-export <parent-run-id> --data-file ./.tmp/export.json` 和 `run automatic-config-import <parent-run-id> --data-file ./.tmp/import.json`。导出只接受已读取的连续记录 ID；导入会创建记录，先 dry-run 审阅格式版本、起始节点与节点计划。遇到明确的原生完成动作未投影时，才可在读取当前 Attempt 后使用 `run reconcile-runtime-completion <attempt-id> --data '{"expected_state_version": 3}'`；该操作必须携带当前状态版本，不能用来猜测或强制完成运行。

常用命令示例：

`talos node-directory delete-many --id <directory-id> --id <directory-id> --dry-run`、`talos credential delete-many --id <credential-id> --id <credential-id>`、`talos environment publish <setup-session-id> --description '升级 Python 依赖'`、`talos agent file-delete <workspace-id> --path <workspace-api-returned-path>`、`talos run workspace-delete <run-id> --attempt <attempt-id> --path <attempt-workspace-api-returned-path>`。

节点目录批量删除、Agent Workspace 文件树删除和 FlowRun 节点工作区删除都使用 JSON 数组请求体。重复传入 `--id` 或 `--path` 即可批量选择；先读取真实资源与路径，并用 `--dry-run` 核对 DELETE URL、范围 query 和请求体。FlowRun 工作目录删除使用 `talos run work-directory-delete <run-id> --attempt <attempt-id> --work-directory <directory-id>`。

读取 FlowRun 中的记录使用 `talos run node <run-id> --node <node-run-id>`；只有用户明确要求时才能执行 `node-copy` 或 `node-delete`。暂停或恢复 Runtime 前，必须先读取 `run runtime`，将返回的 `generation` 与 session `row_version` 写入 `expected_generation`、`expected_session_row_version` 后传给 `run pause` 或 `run resume`。供应商上游余额/用量使用 `talos model usage <provider-id>`，它可能依赖该供应商的有效 API 凭据。

场景空间使用 `case list|get|create|update|path|session-config|material-upload|stage-rerun|plan-create|plan-execute|start|round|pause|resume|delete` 等（完整列表见 `talos --help`）。暂停/恢复须传 `--expected-row-version`；`case start` 会新建协调 Agent 会话并要求 `-H 'Idempotency-Key: <uuid>'`；阶段模板只复制不直接启动。

周期任务使用 `schedule list/templates/occurrences/create/pause/resume/trigger/delete`。先用 `schedule templates` 读取可作为冻结母版的已就绪连续运行记录；创建请求必须使用在线 `FlowRunScheduleWrite` schema：只提交任务名称、母版 `source_flow_run_id` 和五段 `cron_expression`，节点、环境、输入和启动提示词均来自该记录的冻结母版。`schedule occurrences <schedule-id> --page 1 --page-size 10` 按需读取该调度的执行历史及其 FlowRun/NodeRun，而不预加载所有记录。暂停或恢复前从 `schedule list` 读取当前 `row_version`，再传入 `--expected-row-version`。手动触发会新增一次 occurrence，不会改写既有运行；删除生成的 FlowRun 不会删除调度，而有生成记录的调度删除会被平台拒绝。环境发布现在会返回 `202`：发布后读取对应 Environment，等待新版本进入 `READY`，不要重复提交同一 Setup Session。

Agent 自动化使用 `agent schedules <workspace-id>`、`agent schedule-create`、`agent schedule-update`、`agent schedule-pause|schedule-resume`、`agent schedule-trigger|schedule-delete` 和 `agent schedule-occurrences|schedule-conversations`。创建体包含 `name`、`prompt`、按北京时间 `Asia/Shanghai` 匹配的五段 `cron_expression`、模型与可选能力／认证配置。`workspace_mode` 可为默认 `AUTOMATION` 或带 `work_directory_id` 的 `EXISTING`，`conversation_mode` 可为默认 `NEW` 或 `CONTINUE`。更新使用完整 `AgentConversationSchedulePatchWrite` 和当前 `expected_row_version`，工作区模式与目录在创建后固定。运行身份从 occurrence 或运行会话列表读取。已失败且没有会话的 occurrence 可用 `agent schedule-occurrence-delete ... --occurrence <id>` 删除，操作前读取目标并核对 dry-run。

能力命令还支持受治理的 OpenHands Plugin Marketplace：`capability marketplace` 读取服务端固定到完整 commit 的公开目录；使用返回的 `source`、`commit`、`repo_path` 与插件名称调用 `capability marketplace-resolve --data-file ./marketplace-plugin.json`，随后读取 `capability plugin-resolution <resolution-id>`，并以当前 `state_version` 调用 `capability plugin-publish <resolution-id> --data '{"expected_state_version": 1}'`。自定义受信任 Marketplace 可先用 `capability marketplace-preview --data-file ./marketplace.json` 审阅目录。Skill 的已冻结 ZIP 使用 `capability download <capability-id> --output ./skill.zip` 下载；输出文件不能已存在，避免覆盖本地审计产物。Agent Definition 只能以 UTF-8 `.md`/`.markdown` 的 OpenHands YAML frontmatter + Markdown 正文通过 `capability validate|import --type AGENT_DEFINITION --file <file>` 导入。Hook 使用受控表单参数：`capability validate --type HOOK --file ./hook.md --hook-name <name> --hook-event <event> --hook-mode <PROMPT|SCRIPT>`；可选 `--hook-description` 与工具事件的 `--hook-matcher` 会被编译为 OpenHands 原生 `hook_config`，不能提交任意 Hook JSON。

事件触发器是用户拥有的不可变版本：先 `event-trigger list` 或 `event-trigger get <trigger-key>` 读取，再用 `event-trigger create --data-file ./trigger.json --dry-run` 创建，或用 `event-trigger version <trigger-key> --data-file ./trigger.json --dry-run` 新建版本。请求体必须使用在线 `EventTriggerWrite` schema；`actions[].config` 不得包含 token、password、secret 等明文凭据，Webhook/OAuth 等凭据应通过平台受控引用提供。

`api`、`upload`、`ws` 是完整契约入口：任意当前或未来的 REST、multipart、WebSocket 原子接口均可直接调用，不需要等待 CLI 发布。三者都会使用当前 `auth login` 会话；不得用 `--header` 手工传 Cookie。写操作支持 `--dry-run`，并可使用 `-H 'Idempotency-Key: …'` 传入一次性幂等键。对于没有快捷命令的新接口，先运行 `talos openapi --paths`，再通过通用命令调用。

安装页面域 skill：

```bash
npx skills add ZME7777777/talos -g -y
```

`@talos-ai/cli` 是确定的发行名称，组织 owner 已核实；此前发布遇到 EOTP 二次验证，是否已发行以 `npm view @talos-ai/cli version` 为准。registry 尚无版本时，从仓库根执行 `npm pack ./packages/cli --pack-destination .tmp`（先创建 `.tmp`），再安装其实际生成的 tarball。发布需要 npm 权限和二次验证；本仓库不会自动发布。

## 当前平台新增入口

`capability market-sources|market-sources-update|market-skills|market-plugins|market-skill-validate` 管理用户市场来源并执行受治理验证，验证后用原有 `capability commit` 提交。普通配置候选使用 `capability configurable`，平台内置 MCP 由业务生命周期装配。

`agent capabilities-register` 和 `run capabilities-register` 接受 `capability_version_ids`，支持动态安装 Skill/MCP/Plugin 与同一独立 Skill 的更高版本。HTTP 成功后仍须检查 `completed`、`loaded_capability_version_ids`、`already_loaded_capability_version_ids` 与 `failure`，部分成功时只重试未成功项。`agent credentials|credentials-sync` 使用受管凭据 ID，`agent readiness|context|pending-question|condense` 读取或控制原生会话。节点会话同样可用 `run readiness|context|condense --attempt <id> --binding <id>`。

`child list <parent-binding-id>` 从父会话读取原生 Task 子会话，`child get|events|hydration|readiness|context`、`child send|interrupt|resume|condense|model`、`child capabilities-register|credentials|credentials-sync|pending-confirmation|confirm|read|unread` 均继续传入父 binding 与子 binding。两类宿主共用此入口，子会话创建由原生 Task 生命周期完成。

`agent activity|management-workspaces` 读取活动与管理分组，`agent archive|restore|read|unread` 管理单条会话，`agent work-directory-archive|work-directory-restore` 管理工作区。`agent sidebar-current` 按主 binding 恢复有效侧栏会话。工作区恢复涉及整组会话，执行前确认恢复范围。`model primary|unprimary <provider-id>` 设置或取消主要供应商。

`case copy|export|import` 复用平台场景配置复制契约，`case conclusion-confirm|conclusion-reject` 携带 `expected_row_version` 处理用户对提前结论的选择。`run stepwise-config-export|stepwise-config-import` 管理逐步记录配置，`run stepwise-runtime-ports` 以当前 `expected_active_snapshot_version` 保存运行端口和连接，提交的节点端口是完整集合，遗漏会删除对应端口。

## 0.7.0：会话管理、置顶与 Skill 下载

`agent conversation-management` 按工作目录读取可管理会话，`agent conversation-management-delete <workspace-id> --id <binding-id>` 只删除用户明确选定的会话，`agent pinned-conversations` 和 `agent pin|unpin` 管理 Agent Workspace 会话置顶。FlowRun 节点会话使用 `run pin|unpin <run-id> --attempt <attempt-id> --binding <binding-id>`。临时侧栏会话的模型配置继承主会话，创建请求不再接受模型供应商、模型名称或推理程度字段；跨会话引用使用来源 binding、可选正式 event 与可选选区，均须来自公开读取结果。

## 0.6.0：Runtime、临时侧栏与逐步草稿

`agent runtime-replace <workspace-id>`、`agent sidebar-create|sidebar|sidebar-close` 与 `run stepwise-draft|stepwise-start` 已同步当前公开 API。Runtime replacement、侧栏首条消息和逐步草稿启动均会改变受控状态，CLI 要求 `-H 'Idempotency-Key: <uuid>'`；保存逐步草稿不创建 Attempt，只有显式 `stepwise-start` 才会原子预留并启动。可恢复分片上传继续通过通用 `api`/`upload`：先读取创建上传响应，再用响应的 upload ID 与分片编号上传和完成，不能猜测 upload ID、分片或 owner。

## 只读会话历史

已登录的客户端可读取当前用户有权访问的 Agent Workspace 会话正文：

```bash
talos agent history <workspace-id> <binding-id>
talos agent history <workspace-id> <binding-id> -q history_cursor=<返回的游标>
talos agent history <workspace-id> <binding-id> -q query=关键词 -q max_content_chars=4000
```

每次读取一个 OpenHands 正式事件窗口；使用 `history_cursor` 向更早历史分页，直到它为空。
`next_cursor` 是当前正式事件锚点，不是旧历史分页游标。关键词仅过滤当前页；某页没有匹配
且仍有 `history_cursor` 时，可继续翻页，不能据此断言整个会话没有匹配。单条正文默认最多
2,000 字符，可通过 `max_content_chars` 调整为 1–10,000；`truncated` 和 `content_chars`
明确说明是否截断及原始长度。只返回用户／助手可见正文，不返回工具输出或隐藏引用背景。

此命令沿用 `talos auth login` 的用户认证与权限；它不自动为 Runtime 授权，也不替代
后续面向 Agent 的受限 MCP 接入。不要将平台登录凭据放进消息或复制给 Agent。

## Talos 改名过渡

命令入口改为 `talos`，默认配置为 `~/.config/talos/config.json`（遵循 `XDG_CONFIG_HOME`），
认证文件仍为同目录下权限 `0600` 的 `auth.json`。`TALOS_CONFIG_PATH`／`TALOS_AUTH_PATH`
优先于兼容的旧 `FLOWWEAVE_CONFIG_PATH`／`FLOWWEAVE_AUTH_PATH`，后者适用于显式保留旧路径的脚本。

```bash
talos config migrate
talos auth login
talos auth status
```

`config migrate` 只从旧 `~/.config/flowweave/config.json` 读取并校验基础 URL，不复制 Cookie 或
认证文件，也不会改写 `/flowweave` 等实际部署前缀。可用 `--from <文件>` 指定旧配置；已有目标配置
需要显式 `--force` 才能覆盖。默认命令不会自动发现或修改其他已安装客户端的配置。
服务端会话 Cookie 和公开 API 仍遵循当前在线契约；更换 CLI 名称无需先部署 API。

Skills 从已改名的真实仓库安装：`npx skills add ZME7777777/talos -g -y`，技能名已改为
`talos` 和 `talos-*`。安装前确认远端目标分支已包含 Talos Skills；本地未推送提交不会自动出现在远端。
已冻结的能力版本继续保留原名称和 digest；新 Skills 通过新版本导入／注册。
完整迁移顺序见 [改名清单](../../docs/talos-rename.md)。
