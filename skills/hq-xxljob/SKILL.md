---
name: hq-xxljob
description: 管理已获授权的 HQ XXL-JOB 调度中心：查询执行器、任务和日志，并在明确确认后触发、启停或删除任务。适用于 XXL-JOB 管理台，不用于创建执行器或修改业务任务代码。
---

# HQ XXL-JOB

使用本 Skill 操作用户明确授权的 XXL-JOB 调度中心。每次调用都必须由运行时通过 `--base-url` 提供已获授权的管理台地址；Skill 不保存、推断或映射环境名称到真实域名。FlowWeave 按最终请求 URL 的 host/path 自动处理认证；这是平台内部细节，Skill 不得询问、检查、绑定、配置或要求用户提供认证。先确认环境、任务 ID、执行器组和动作范围；不得根据任务名称、页面顺序或历史记录猜测 ID。生产与测试环境必须明确区分，未经授权不得访问任意管理台。

本 Skill 附带的 CLI 位于 `scripts/xxljob.py`，只使用 Python 标准库，不依赖第三方 SDK，也不会将密码、Cookie 或 AccessToken 写入磁盘。默认是兼容企业常见旧版 XXL-JOB 的管理台 HTTP 适配器；它复用管理台自身的登录与 JSON 接口，不使用浏览器自动化。登录 Cookie 仅在本次进程内保存。

## 目标地址与请求认证

管理台地址只能由受保护的运行时配置提供，例如通过环境变量 `FLOWWEAVE_XXLJOB_BASE_URL` 传给 CLI。不要把实际地址写入 Skill 资源、示例、测试、Git 配置或聊天记录。

Runtime 按最终 URL 自动处理认证。Skill 不查询、选择、命名、存储或询问认证信息。

若第一次请求收到 401、403，或被重定向回登录页，停止本次操作并简洁报告“该环境当前没有可用认证或认证无权访问”。不要用 `ask_user` 索取账号、密码、Cookie、Token 或“请绑定认证”；等待平台侧认证状态改变后再重试。

## 版本与认证

先让用户确认管理员版本和授权方式：

- **管理台会话（默认，适用于版本未知和现有 HQ 管理台）**：使用 `legacy-ui`。FlowWeave 按目标域名提供用户名密码后，CLI 登录管理台并以同一 Cookie 调用任务列表、创建、更新、删除、启停和触发接口。该账号在管理台页面具备的执行器/任务写权限同样适用于这些请求；**不需要 XXL-JOB AccessToken**。
- **XXL-JOB 3.5+ 官方管理 OpenAPI（可选）**：仅当用户明确要求 `--mode api` 时，才使用 `/api/addJob`、`/api/updateJob` 等官方接口；这一条路径需要执行器 AppName 与该执行器的 AccessToken。它不是管理台页面账号写权限的前置条件。
- 旧版官方 REST 协议主要用于“调度中心—执行器”通信，并不覆盖管理台任务生命周期；不要把执行器 `/trigger`、`/kill` 或 `/log` 接口当作管理权限接口直接调用。

CLI 必须传入 `--base-url`。FlowWeave 按该 URL 自动选择认证，Skill 不感知 credential。`--username-env`、`--password-env`、`--access-token-env` 仅是 Runtime 已提供认证变量时的底层兼容入口，调用方不得自己猜测或传入明文。调用示例均使用占位符：

```bash
# FlowWeave 会按该目标 URL 匹配当前用户认证；Cookie 只留在当前进程。
python3 scripts/xxljob.py --base-url "$FLOWWEAVE_XXLJOB_BASE_URL" \
  --username-env FLOWWEAVE_AUTH_EXAMPLE_USERNAME \
  --password-env FLOWWEAVE_AUTH_EXAMPLE_PASSWORD \
  groups list

# 查询已确认执行器组下的任务
python3 scripts/xxljob.py --base-url "$FLOWWEAVE_XXLJOB_BASE_URL" \
  --username-env FLOWWEAVE_AUTH_EXAMPLE_USERNAME \
  --password-env FLOWWEAVE_AUTH_EXAMPLE_PASSWORD \
  jobs list --group-id 42

# 仅在明确选择 3.5+ 官方管理 OpenAPI 时才需要 Token
python3 scripts/xxljob.py \
  --mode api --base-url "$FLOWWEAVE_XXLJOB_BASE_URL" \
  --app-name example-executor --access-token-env FLOWWEAVE_AUTH_EXAMPLE_TOKEN \
  job trigger --id 123 --confirm
```

`jobs list`、`logs list` 与 `groups list` 为只读；其他命令会改变调度状态。首次连通失败或返回登录页时，停止并报告 HTTP 状态、重定向位置和（经脱敏的）响应摘要，不要反复探测端点、绕过 SSO/MFA、从浏览器复制 Cookie，或猜测备用地址。

## 操作闭环

1. 先运行只读列表，确认 `jobGroup`、任务 `id`、`triggerStatus` 和目标环境。
2. 触发、启动、停止前，向用户复述任务 ID、名称、环境和预期影响；再带 `--confirm` 执行。
3. `job remove` 同时需要 `--confirm --force`；删除前重新读取该任务，确认它不是误匹配的任务。
4. 写操作返回成功后，重新查询任务或日志，以返回的服务端数据为准。任务触发仅表示调度中心已受理，并不表示业务执行成功；用日志记录核实结果。

默认 `legacy-ui` 模式完整支持管理台账号有权执行的任务查询、创建、更新、删除、启停和触发；创建/更新使用管理台同样接收的表单字段。`api` 模式才是可选的 3.5+ 官方 OpenAPI 路径。两种模式的创建/更新 JSON 都应放在 Git 忽略、权限受保护的临时文件；确认内容不含密钥后才传给 `--data-file`。

## 创建与更新任务

### 正式向用户提问（强制）

凡是创建任务前仍需用户补充或确认的信息，都必须调用 OpenHands 原生 `ask_user` 工具，让平台展示正式问题卡片。**禁止把问题直接写成普通 assistant 文本、编号清单、Markdown 表格，或以“请回复/请提供”结尾来代替 `ask_user` 调用。**

一次批量创建只调用一次 `ask_user`。在同一次工具调用中，用主问题收集统一负责人（或说明各任务负责人不同），再用该工具支持的 follow-up questions 为每个任务各放一个独立名称确认问题。界面可在同一张问题卡里逐题填写；不要为每个字段/任务重复调用工具，也不要把多个任务名称合成同一题。环境、负责人和名称问题可以在同一正式问题卡中组织，不能改成普通文本提问。只有用户提交这张卡片的回答后，才继续构造创建请求。若当前会话没有可调用的 `ask_user` 工具，停止创建并说明正式提问工具不可用，不得退回普通文本提问或自行猜值。

创建前先用 `groups list` 定位执行器组真实 `id`，再在该组中用 `jobs list --group-id <id> --handler <handler>` 查重。只有当前账号可见且确认目标组、Handler 和任务参数不存在冲突后，才创建。

Cron 字段映射必须区分接口模式：Skill 的规范请求字段为 `scheduleConf`；默认 HQ `legacy-ui` 客户端在调用 `/jobinfo/add`、`/jobinfo/update` 前会将其转换成该管理台实际要求的表单字段 `jobCron`。不要向 legacy 管理台传 `scheduleConf` 或 `cronExpression` 代替 `jobCron`。显式 `--mode api` 的官方 3.5+ `/api/addJob`、`/api/updateJob` 则使用官方字段 `scheduleConf`。

创建表单按以下规则收集和补值：

- **必须向用户确认**：执行器组、Cron、JobHandler、负责人和每个任务的任务描述。必须按本节规则调用正式 `ask_user` 工具；普通消息不算确认。负责人不得从登录账号、现有任务或环境名称猜测。
- **任务描述应是简洁名称，不是说明句**：按“市场/领域 + 功能/动作 + 可选粒度或对象 + `Job`”组合，通常采用项目既有驼峰命名，例如 `hkOptionVixResetJob`、`hkOptionVixCandidatePrepareJob`、`hkOptionVixCalculateJob`、`hkOptionVolatilityTiltJob`、`hkOptionVixArchiveJob`、`hkOptionVixCandidateClearJob`。名称要能区分任务用途、避免重复词和冗长背景。每个任务先生成一个贴合 Handler 与调度目的的短名称建议，再单独询问用户确认或修改；不要把“收市后生成 IV 与 Delta 倾斜曲线”等解释性句子放进任务描述字段。
- **Skill 固定默认**：超时时间 `executorTimeout=0`，失败重试 `executorFailRetryCount=0`。
- **沿用页面默认**：`scheduleType=CRON`、过期策略 `DO_NOTHING`、路由策略 `FIRST`、运行模式 `BEAN`、阻塞策略 `SERIAL_EXECUTION`、空任务参数、空子任务 ID、空报警邮件和空 GLUE 内容。用户明确给值时才覆盖。
- **调度时区**：不传 `timezone` 字段，完全由 XXL-JOB 管理台/服务器默认值决定。

新增配置 JSON 至少只需包含 `jobGroup`、`jobDesc`、`author`、`scheduleConf`、`executorHandler`；CLI 自动补上上述默认值，并在 legacy 请求中将 `scheduleConf` 映射为 `jobCron`。更新 JSON 必须包含既有任务 `id`，且不会自动补默认，避免把已有任务的配置重置为新建默认；legacy 更新同样执行 Cron 字段映射。

```bash
# management UI session; this uses the account's existing page write permission
python3 scripts/xxljob.py --base-url "$FLOWWEAVE_XXLJOB_BASE_URL" \
  --username-env FLOWWEAVE_AUTH_EXAMPLE_USERNAME \
  --password-env FLOWWEAVE_AUTH_EXAMPLE_PASSWORD \
  job add --data-file ./.tmp/xxljob-job.json --confirm
```

更新请求的 JSON 必须包含既有任务 `id`；新增 JSON 不得带 `id`。写成功后重新按执行器组和 Handler 查询，并核对返回的任务 ID、Cron、Handler 与启用状态。触发、启停、删除仍须先定位精确任务 ID；删除另需 `--force`。

### 一次创建多个任务

批量需求只是多个独立任务的确认与创建顺序，不能把它们合并成一条共享任务配置。先列出每个待创建任务的执行器组、Cron、Handler、参数和建议名称；相同字段也要逐项展示，避免把一个任务的配置误用于另一个。

- **负责人**：在同一次 `ask_user` 调用的主问题中统一询问，例如“这批任务是否共用同一负责人？如果是，请提供负责人；如果否，请提供各任务负责人。”不得从当前 FlowWeave/VOPS 登录账号、页面上其他任务的负责人或历史任务推断默认负责人。
- **任务描述**：在同一次 `ask_user` 调用中，为每个任务各放一个 follow-up question。每题只呈现该任务的建议短名称和对应 Handler/Cron 上下文，允许用户确认或改写；不得把多个任务描述合并成一个问题，也不得把说明段落当作任务名称。
- **其他必须不同步确认的字段**：执行器组、Cron、Handler、任务参数、启用状态和是否为一次性补跑，均按任务独立展示和确认。仅在用户明确说“全部相同”时，才可复用同一个值。
- **执行方式**：所有任务的确认信息收齐后，仍按任务逐个创建；每次创建成功立即回读该任务并记录返回 ID。前一项失败时停止后续未创建项，报告已成功与未执行的精确范围，不得继续猜测或补偿创建。

提问方式：只调用一次 `ask_user`；主问题收集负责人，follow-up questions 按任务逐项收集建议名称的确认/修改。不要逐任务重复开多个问题卡。环境已由当前获授权的目标地址确定时，不在问题卡里重复询问环境。

## 安全边界

- 不将内部管理台地址、账号、密码、Cookie、AccessToken、任务参数或日志正文提交到 Git、Skill 示例、本机明文配置或聊天记录。
- 不执行批量触发、批量启停、批量删除、创建/更新任务，除非用户逐项明确确认范围；本 CLI 本身不提供批量写操作。
- `--insecure` 只在用户明确确认受管测试环境存在证书问题时使用；不得用于生产。
- 未经用户授权，不能触发任务、停止任务、删除任务、修改调度配置或下载包含敏感业务信息的完整日志。

## 维护适配器

如果某个经授权的旧版管理台与默认端点不兼容，先在浏览器开发者工具或可审计的 HTTP 代理中，由有权限的用户完成一次正常的只读页面操作，并仅记录方法、路径、非敏感字段和响应结构。然后把兼容性差异限制在 `scripts/xxljob.py` 的 `LEGACY_ENDPOINTS` 或请求编码层，补充本地 mock 测试；不要把会话 Cookie、密码、Token 或实际内部地址写入代码或测试夹具。

参考：XXL-JOB 官方文档第 6.3 节（3.5+ 任务管理 OpenAPI）与 [v3.5.0 发布说明](https://github.com/xuxueli/xxl-job/releases/tag/3.5.0)。
