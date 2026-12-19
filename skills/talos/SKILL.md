---
name: talos
description: Talos 平台基准技能。用于统一用户登录、资源模型、CLI 配置与操作边界，再管理节点、能力市场、环境、流程、调度、场景、FlowRun、Agent 工作区或原生子会话。
---

# Talos 平台基准

这是所有 `talos-*` 页面 Skill 的共同前置知识。无论任务只涉及一个页面，先阅读并遵守本 Skill，再加载对应页面 Skill。目标是让 Agent 从零开始理解平台并通过 `talos` CLI 完成用户授权的操作，而不是直接操作底层执行器。

## 平台是什么

Talos 是面向交互任务、事件响应和业务流程的 **AI 协作与治理平台**。它管理业务资源、版本、策略、审计与运行投影；OpenHands 只是受平台调度的执行依赖。不能为了完成任务绕过平台去调用 Docker、数据库、Runtime Provider 或 OpenHands 私有 API。

核心对象及关系如下：

```text
能力（Skill / MCP / Plugin / Context / Agent Definition）──可追溯版本、digest──┐
节点资产（输入/输出字段、提示词、目录）──被流程节点引用──┼─> 流程 Flow（可编辑模板）
终端环境 Environment ──发布──> READY Environment Version ───┘        │
                                                                        ▼
                         FlowRun = Flow + 显式选择的 READY 环境版本 + 运行快照
                                                                        │
                   NodeRun / Attempt / Artifact / Gate / 节点会话 ──────┘
```

Agent Workspace 是另一条“交互式 Agent 工作台”路径：它有自己的默认工作区、会话绑定、消息、附件、能力绑定和 Runtime，不等同于某个 FlowRun 的节点会话。

重要边界：

- **Flow 是模板，不绑定环境版本。** 每次创建 FlowRun 都要显式选取一个已发布且状态为 `READY` 的 Environment Version。
- **Environment Version 是不可变快照。** 修改环境应新开 Setup Session 并发布新版本，不能把运行中的版本当作可编辑配置。
- **能力必须经平台导入和版本治理。** 不直接把文件复制进 Runtime；版本、digest、blob/hash 与 Runtime Manifest 是审计依据。
- **运行事实来自平台记录。** `run` 详情中的 Snapshot、NodeRun、Attempt、Artifact、事件和 Runtime 是目标身份来源；不要按页面顺序、名称或时间猜 ID。

## 从新环境开始

先安装 CLI 和 Skills、写入平台地址，再登录平台用户。`@talos-ai/cli` 是尚待发布的新包名，
先确认 registry 可见性；GitHub 来源已为 `ZME7777777/talos`，安装前确认目标分支已有对应新版本。
已有 CLI 配置可用 `talos config migrate` 迁移基础 URL，再重新登录。模型供应商 OAuth 仅用于模型授权，不等于 CLI 用户登录。

```bash
npm install -g @talos-ai/cli
npx skills add ZME7777777/talos -g -y
talos config init --base-url https://host.example/flowweave
talos auth login
talos health --ready
talos config show
```

`--base-url` 必须包含实际部署前缀，例如当前 `/flowweave`（以实际部署为准）。基础配置只保存 URL；登录会话单独保存在权限为 `0600`、且与该 URL 精确绑定的本地认证文件中。默认交互式登录会隐藏密码；非交互环境只用 `--password-stdin`，不得把密码、会话 Cookie 或 token 写进命令参数、Skill、请求文件或日志。用 `talos auth status` 核对当前身份，用 `talos auth logout` 撤销会话。若 CLI 尚未可从 npm 获取，先确认包的发布可见性；不要改用未审计的本地脚本替代发行包。

本文命令对应 `@talos-ai/cli` 的 Node.js 客户端。先检查 `talos --help` 是否包含 `auth`，并确认 PATH 命中已审核的 Node.js 安装入口；Python 开发入口单独命名为 `talos-dev`，不与 npm 的 `talos` 命令争用 PATH。已安装版本缺少新增快捷命令时，按在线 OpenAPI 使用已登录 Node.js 客户端的 `api`、`upload` 或 `ws` 调用对应公开路径。

## 统一调用方式

页面高频操作有快捷命令 `node`、`node-directory`、`capability`、`event-trigger`、`environment`、`credential`、`flow`、`run`、`schedule`、`case`、`model`、`agent` 和 `child`。`credential` 管理网站凭据，CLI 用户登录使用 `auth`。`schedule` 管理 FlowRun 周期调度，Agent 自动化使用 `agent schedules` 和 `agent schedule-*`。两类调度当前均按北京时间 `Asia/Shanghai` 匹配五段 Cron。`child` 通过父 binding 统一处理 Agent Workspace 和 FlowRun 节点下的原生 Task 子会话。

`agent` 与 `run` 提供工作区、Git 历史、会话原生状态、置顶、技能批量注册与升级、上下文压缩等快捷入口。`capability` 覆盖用户市场来源、技能验证、插件发布和冻结包下载，`case` 覆盖配置复制／导入导出与提前结论确认，`model primary|unprimary` 管理主要供应商。其余原子操作按以下入口调用。

```bash
# 先查看当前服务真正暴露的路径和 schema
talos openapi --paths

# 相对路径会自动拼接 /api/v1；用 --data-file 保存复杂 JSON
talos api get /flows
talos api post /some-path --data-file ./request.json --dry-run

# multipart 上传与 WebSocket
talos upload post /some-upload --file file=./input.pdf --form field_key=source
talos ws /some-stream --max-messages 20
```

在线 OpenAPI 与服务端返回是路径、字段、枚举、状态和响应结构的唯一权威。不要根据文档示例臆造字段；先以 `--dry-run` 审核最终 URL/方法/JSON，再执行写操作。对会被网络重试的写命令，用唯一的 `-H 'Idempotency-Key: <uuid>'`；同一逻辑操作重试时复用同一个 key。Runtime replacement、临时侧栏首条消息和逐步节点草稿启动必须带该键，且只能在用户明确确认目标 ID 与动作后执行。

## 通用工作闭环

1. **定位与读取**：先列出或读取资源，确认真实 ID、状态、版本与引用关系。
2. **检查前置条件**：例如 FlowRun 需要已校验的 Flow 与 READY 环境版本；执行节点需要来自 Run 详情的 Attempt 和 `row_version`。
3. **最小写入**：只修改用户指明的资源，复杂请求存为 JSON 文件；不知道请求体时先看 OpenAPI。
4. **写后验证**：重新读取目标资源，必要时读取事件、Runtime、产物或校验结果。异步请求返回 `202` 时，轮询对应的读取接口，不要重复发起创建。
5. **失败诊断**：保留 HTTP 错误、资源 ID 和事件上下文；先读状态再决定重试、取消或替换。未经用户明确授权，不删除、取消、完成、拒绝、撤销或替换已有资源。

## 维护性删除与版本说明

删除前先读取精确资源 ID，并先用 `--dry-run` 核对请求。节点目录删除会保留节点资产和子目录并提升到父级，若会造成同名目录冲突则被平台拒绝；不要把“删除目录”理解成删除其中全部节点。认证可用 `talos credential delete-many --id <id> --id <id>` 批量删除，Secret 一经删除无法恢复。

Agent Workspace 的工作目录删除会级联清理其历史版本关联会话和私有附件，默认同时删除所选目录文件。保留磁盘文件时显式传 `-q delete_files=false`，该模式仍会删除平台记录和原生会话，操作前须确认范围。工作区文件删除支持递归目录树，范围限当前授权路径中的普通文件和目录，根目录、隐藏路径、符号链接和会话私有附件受保护。环境发布可以用 `talos environment publish <setup-session-id> --description '说明'` 记录可选版本说明，该说明随发布版本冻结。

## 生命周期推荐顺序

当用户从空白开始创建可运行流程，按依赖顺序协作：

1. 配置 CLI、登录并核对身份，再检查平台健康；需要模型时先配置、发现并测试模型供应商。
2. 创建或检查节点目录和节点资产，确定稳定输入/输出 `field_key`。
3. 导入并验证能力，保留平台返回的能力版本与 digest。
4. 创建终端环境，进入 Setup Session 配置，再发布为 READY Environment Version。
5. 使用节点资产创建 Flow，校验控制边与端口映射。
6. 使用该 Flow 和显式选择的 READY Environment Version 创建 FlowRun。
7. 在 FlowRun 工作台依据 Run 详情处理节点、输入产物、门禁、人工输出和运行诊断。

需要重复执行时，在 Flow、READY 环境版本、起点、启动配置与输入都已明确后创建周期调度；调度是独立配置，不替代手动创建 FlowRun，也不允许绕过运行前置条件。

用户只要求其中一项时，不强行创建全部依赖；应先说明缺失的必要条件并读取现有资源。

## 页面 Skill 路由

- 节点目录、节点、字段或执行提示词：`talos-node-assets`
- Skill、MCP、Plugin、Context、Markdown Agent Definition 与受控 OpenHands Hook 的导入/版本/检测：`talos-capabilities`
- 运行事件触发器的读取与不可变版本创建：`talos-event-triggers`
- 终端环境、Setup Session、不可变版本：`talos-environments`
- Flow 节点、控制边、端口映射与校验：`talos-flows`
- FlowRun 创建、状态、取消、完成、Runtime：`talos-runs`
- 周期 FlowRun 调度、暂停/恢复、手动触发和 occurrence：`talos-schedules`
- 场景空间（Case）的路径阶段、资料、协调 Agent 会话、受控动作与暂停恢复：`talos-cases`
- 节点执行、Attempt、Artifact、人工门禁与节点会话：`talos-flowrun-workbench`
- 大模型供应商、测试和 Codex OAuth：`talos-model-providers`
- 顶层 Agent Workspace、会话、消息、工作目录与附件：`talos-agent-workspace`
- Agent Workspace 或 FlowRun 节点下的原生 Task 子会话、消息、控制与配置同步：`talos-agent-children`
- 顶层 Agent Workspace 会话定时任务、暂停/恢复、手动触发和 occurrence：`talos-agent-schedules`
- CLI 用户登录、身份检查或退出：`talos-auth`
- 认证条目与批量删除：使用本 Skill 的 `credential` 快捷命令；不把 Secret 写入 Skill、命令历史或请求快照。

## 不可跨越的边界

- 不得通过 Docker、Runtime Provider、数据库或 OpenHands 私有端点绕过 Talos。
- 不把密码、会话 Cookie、API Key、OAuth 令牌、恢复码或其他明文 Secret 写入 Skill、仓库、示例、日志或 shell 历史；CLI 认证文件只由 CLI 管理且必须保持 `0600`。
- 不以节点名、显示顺序、事件顺序推测 `run_id`、`node_run_id`、`attempt_id`、版本、cursor 或 `row_version`。
- 删除、取消、完成、拒绝、撤销、替换 Runtime 与覆盖更新均会改变平台状态；先读取目标，确认精确 ID 与用户意图。
