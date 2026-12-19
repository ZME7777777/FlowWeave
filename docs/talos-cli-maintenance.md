# Talos CLI 使用与维护手册

本文供平台维护者和后续 Agent 使用，覆盖安装、平台命令、npm 权限、开发、发布、升级、回退与故障排查。
CLI 源码和测试是命令实现的依据，在线 OpenAPI 是服务端路径、字段、状态和权限的依据。
执行示例中的 `<workspace-id>`、`<binding-id>`、`<version-id>` 等占位符前，先替换为正式查询返回的值。

## 1. 固定名称、入口与发布状态

| 项目 | 当前约定 |
| --- | --- |
| 产品 | Talos |
| Git 仓库 | [ZME7777777/talos](https://github.com/ZME7777777/talos) |
| npm 组织／scope | `@talos-ai` |
| npm 包 | `@talos-ai/cli` |
| 用户命令 | `talos` |
| 当前源码版本 | `packages/cli/package.json` 的 `version`，本次编写时为 `0.10.0` |
| Node.js 要求 | 22 或更高版本 |
| 主实现 | `packages/cli/bin/talos.mjs`，Node.js ESM |
| 测试 | `packages/cli/test/cli.test.mjs`、`test/auth-server.mjs` |
| Python 开发入口 | `talos-dev`，使用 `config.toml`，不是面向用户的 npm 客户端 |

`talos-platform` 是另行创建的免费 npm 组织，**不作为 CLI 的发布 scope**。
npm 账号名称 `flowweave` 可以继续是 `talos-ai` 的 owner，无需为了产品改名更改个人账号。

截至本次编写，组织 owner 已核实，上次发布 `0.10.0` 遇到 `EOTP` 二次验证；本次只读查询未取得
公开包版本。源码版本、本机安装和 Runtime 中的 tarball 安装均不能证明 registry 已发布。
后续以实际查询结果为准：

```bash
npm view @talos-ai/cli version --registry=https://registry.npmjs.org/
npm view @talos-ai/cli dist-tags --json --registry=https://registry.npmjs.org/
```

当前 CLI **没有实现 `talos --version`**；查看已安装版本使用：

```bash
npm ls -g @talos-ai/cli --depth=0
node --version
npm --version
talos --help
```

如果使用了自定义 npm prefix，查询时也要使用同一 `--prefix`。registry 查询的是发行版本，
`npm ls -g` 查询的是当前 npm prefix 的安装版本，两者可能不同。

## 2. 安装、更新和回退客户端

### 从 npm 安装

包实际发布后使用：

```bash
npm install -g @talos-ai/cli@latest
npm ls -g @talos-ai/cli --depth=0
talos --help
```

升级使用同一条 `npm install -g ...@latest`；要保证可复现性，生产脚本或固定 Runtime 构建应安装明确版本。
下面的 `0.10.0` 是示例，需先确认该版本已在 registry 存在：

```bash
npm view @talos-ai/cli versions --json
npm install -g @talos-ai/cli@0.10.0
```

回退也使用 `npm install -g @talos-ai/cli@<已验证旧版本>`。回退客户端不会回滚服务器、数据库或会话事件。
不要通过删除配置目录来代替程序回退。

### 从审核源码打包安装

npm 尚未发布或需要验证候选版本时，从干净的仓库根目录执行：

```bash
pnpm install --frozen-lockfile
pnpm --filter @talos-ai/cli lint
pnpm --filter @talos-ai/cli test
mkdir -p .tmp
npm pack ./packages/cli --pack-destination .tmp
```

本次版本生成 `.tmp/talos-ai-cli-0.10.0.tgz`；以 `npm pack` 实际输出文件名为准：

```bash
npm install -g ./.tmp/talos-ai-cli-0.10.0.tgz --ignore-scripts
npm ls -g @talos-ai/cli --depth=0
talos --help
```

tarball 不包含 `node_modules`，安装仍需解析 `ws` 等依赖，不是完整离线安装包。
临时包、验证结果和请求文件放到仓库根 `.tmp/`，不要提交。

### 无管理员权限安装

Linux／macOS 可使用个人目录作为 prefix：

```bash
npm install -g @talos-ai/cli@latest --prefix "$HOME/.local"
export PATH="$HOME/.local/bin:$PATH"
npm ls -g @talos-ai/cli --depth=0 --prefix "$HOME/.local"
```

需要永久生效时，把 PATH 设置写入实际 Shell 使用的启动文件，并打开新终端验证。
Windows 可通过 `npm prefix -g` 定位全局安装目录，确认该目录在用户 PATH 中，不套用 Unix 的 `.local/bin` 路径。

定位命令冲突：

```bash
# Linux / macOS
command -v talos
type -a talos
npm prefix -g

# Windows PowerShell
Get-Command talos -All
where.exe talos
npm prefix -g
```

卸载命令为 `npm uninstall -g @talos-ai/cli`。旧包为 `@flowweave-ai/cli`，可在新客户端验证可用后
执行 `npm uninstall -g @flowweave-ai/cli`；不要误删用户的配置与认证文件。

## 3. 平台地址、登录与配置

npm 登录授权发布包，`talos auth login` 登录 Talos 平台，模型供应商 OAuth 又是另一种认证。
三者互不替代。

### 第一次连接

`--base-url` 使用平台根地址，不包含 `/api/v1`；如果实际部署有 `/flowweave` 等前缀，必须保留。
不要仅因品牌更名把真实访问路径改为 `/talos`。

```bash
talos config init --base-url https://host.example/flowweave
talos config show
talos health
talos health --ready
talos auth login --username talos
talos auth status
```

交互登录会隐藏密码输入。切换部署地址可以执行 `config init --base-url <实际URL> --force`，然后重新登录；
客户端不会把旧地址的认证发送给另一个平台地址。

非交互环境支持：

```bash
talos auth login --username talos --password-stdin
```

密码由受保护的标准输入提供，不要用带明文密码的 `echo`、命令参数、脚本、Skill 或 Git 文件传递。
`auth login` 不支持 `--dry-run`，避免密码进入预览输出。

退出时：

```bash
talos auth logout
```

该命令先撤销服务端会话，再清理本地认证文件。若服务端不可达，不能仅凭命令失败声称远端会话已撤销。

### 配置路径与变量

| 内容 | 默认位置／行为 |
| --- | --- |
| 基础配置 | `~/.config/talos/config.json`，仅保存 `base_url` |
| 认证 | 配置目录中的 `auth.json`，客户端按 Unix `0600` 写入；包含敏感会话 token |
| `XDG_CONFIG_HOME` | 指定默认配置根目录，CLI 在其下使用 `talos/config.json` |
| `TALOS_CONFIG_PATH` | 显式指定配置文件完整路径，优先于旧 `FLOWWEAVE_CONFIG_PATH` |
| `TALOS_AUTH_PATH` | 显式指定认证文件完整路径，优先于旧 `FLOWWEAVE_AUTH_PATH` |
| `flowweave_session` | 当前服务端 Cookie 兼容契约，不能仅为改名而删除或替换 |

先清理不再需要的旧路径变量，避免新配置与旧认证路径混用。多个环境最好分别配置两个文件路径；
Windows 上文件 ACL 还应按本机用户权限管理，不把 Unix mode 当成完整 Windows 权限保证。

从旧 CLI 迁移：

```bash
talos config migrate
talos auth login
talos auth status
```

`config migrate` 默认读取旧 XDG 根目录下的 `flowweave/config.json`，只迁移基础 URL，不复制会话凭据。
支持 `--from <旧配置文件>`；目标存在时只有显式 `--force` 才能覆盖。迁移不修改旧配置，也不重写实际部署前缀。

## 4. 通用 API 与命令规则

### 发现路径与请求体

```bash
mkdir -p .tmp
talos openapi --paths
talos openapi > .tmp/talos-openapi.json
talos api get /flows
talos api get /capability-collections
```

`talos openapi` 可查看在线 schema；`--paths` 只列出方法与路径，不含完整请求体说明。
API 默认补 `/api/v1`，已有该前缀时不重复补；`--raw` 用于 health 等非标准根路径。
`PATH` 是相对平台路径，不能用另一个绝对 URL 借用平台登录状态。

当前 `talos --help` 与 `talos <域> --help` 返回同一份全局帮助，不是每个子命令的独立参数文档。
本文示例、源码映射、对应 Skill 与在线 schema 一起使用。

### JSON、查询参数、上传与 WebSocket

先按在线 schema 在 `.tmp/request.json` 准备载荷，再执行：

```bash
talos api post /flows --data-file .tmp/request.json --dry-run
# 核对后移除 --dry-run 执行；不要把占位请求直接用于真实创建。

talos api get /flows -q 'query=关键词'
talos upload post /some-upload --file file=./input.pdf --form field_key=source --dry-run
talos ws /some-stream --max-messages 20 --dry-run
```

`/some-upload`、`/some-stream` 及 `query` 是调用语法示例，实际路径和字段取自在线 OpenAPI。
可重复 `-q name=value` 传多项查询参数；`--data` 与 `--data-file` 二选一。
上传和 WebSocket 的具体附件／消息字段也由目标接口定义，不从文件名称猜资源身份。

`api`、`upload`、`ws` 复用平台认证，不能用 `-H Cookie:...` 绕过登录。
`--raw` 只改变 API 前缀，不关闭认证。dry-run 预览不证明服务器会接受请求，且可能包含用户载荷，
不要把敏感数据放入要保存／分享的预览。

### 写入、幂等和并发版本

先读取目标，再按 schema 写入。CLI 仅对明确实现的命令支持 dry-run；不是任意动作的自动安全沙盒。
例如登录会真的认证，`config init` 会写本地文件，不能把它们当作普通 API dry-run。

Runtime replacement、侧栏首条消息和逐步节点启动要求调用方提供幂等键：

```bash
talos agent runtime-replace <workspace-id> -H 'Idempotency-Key: <同一次操作的UUID>' --dry-run
```

重试同一个逻辑操作复用该 UUID，新动作使用新的 UUID。幂等键不能代替 `expected_row_version`、
`expected_generation` 等并发保护；这些值必须来自当前正式读取。

命令成功通常输出 JSON，失败通常输出 `talos: error: ...` 并以退出码 2 结束。
HTTP 202 只表示任务受理，后续读取同一资源等候最终状态，不能据此重复创建。
动态能力加载还可能部分成功，须检查 `completed`、成功列表与 `failure`。

## 5. Talos 常用命令索引

以下以读取为主，写入前准备在线 schema 要求的载荷。管理入口的“能力”与“认证”不等于 Agent 会话或 npm 账户。

| 命令域 | 常用命令 | 用途 |
| --- | --- | --- |
| `node` | `list`、`get <id>` | 节点资产；另有 create／update／delete |
| `node-directory` | `list` | 节点目录；支持 create／delete／delete-many |
| `capability` | `list`、`configurable` | 已发布版本和用户可配置候选 |
| `event-trigger` | `list`、`get <key>` | 运行事件规则；create／version 创建不可变版本 |
| `environment` | `list`、`get <id>` | 终端环境；setup／publish／stop／version-delete 管理生命周期 |
| `credential` | `list` | 网站受管认证；不是平台用户登录 |
| `flow` | `list`、`get <id>` | 流程模板；validate 校验 |
| `run` | `list`、`get <id>`、`runtime <id>` | FlowRun；节点／Attempt 操作需附带正确范围 |
| `schedule` | `list`、`templates`、`occurrences <id>` | FlowRun 定时调度 |
| `model` | `list`、`usage <provider-id>`、`oauth-status <provider-id>` | 模型供应商与模型认证 |
| `case` | `list`、`get <id>` | 场景配置、阶段、协调会话及控制动作 |
| `agent` | `default`、`workspace <id>`、`conversations <id>` | Agent 工作区及其会话 |
| `child` | `list <parent-binding-id>`、`get <parent-binding-id> <child-binding-id>` | OpenHands 原生子会话的父范围操作 |

`list` 是否分页、查询字段名称和返回结构，均以对应在线接口为准。

### Agent Workspace 与历史读取

```bash
talos agent default
talos agent workspace <workspace-id>
talos agent runtime <workspace-id>
talos agent conversations <workspace-id>
talos agent conversation <workspace-id> <binding-id>
talos agent readiness <workspace-id> <binding-id>
talos agent context <workspace-id> <binding-id>
talos agent history <workspace-id> <binding-id> -q 'query=接口设计' -q max_content_chars=4000
```

使用响应的 `history_cursor` 向更早历史分页，不把 `next_cursor` 当成旧历史入口。
过滤只作用于当前页，有游标时当前页无结果不代表整个会话无匹配。

发送、暂停／继续、压缩分别使用 `agent send`、`interrupt`／`resume`、`condense`；
完整请求以在线 schema 为准。压缩是原生控制动作，不发送普通用户消息。
会话 ID、binding ID、workspace ID 是不同身份，不互相猜测替换。

### 能力导入与会话加载

```bash
talos capability configurable
talos capability validate --type SKILL --file .tmp/example-skill.zip --dry-run
# 审核载荷后执行 validate，取得服务端 import_token，再提交：
talos capability commit --import-token <validate返回的import_token> --dry-run

talos capability download <version-id> --output .tmp/reviewed-skill.zip --dry-run
talos agent capabilities-register <workspace-id> <binding-id> --data-file .tmp/capabilities.json --dry-run
```

validate 的 dry-run 仅预览请求，**不会产生真正的 import_token**。提交前运行实际 validate 并审阅报告。
会话加载载荷形如 `{"capability_version_ids":["<version-id>"]}`，实际 ID 来自候选接口。
新 Skill 使用正式导入；已有 Skill 编辑会产生新版本，不能覆盖旧 blob／digest。

平台内置 MCP 由业务生命周期装配，不能从普通会话候选绕过绑定。
删除前读取目标与引用，引用保护拒绝时不能直接改库删除。

### FlowRun、场景与两类定时任务

```bash
talos flow list
talos run list
talos run get <run-id>
talos run runtime <run-id>
talos case list
talos case get <case-id>
talos schedule templates
talos schedule occurrences <schedule-id> --page 1 --page-size 10
talos agent schedules <workspace-id>
talos agent schedule-occurrences <workspace-id> <agent-schedule-id>
```

`schedule` 管理 FlowRun 定时调度；`agent schedule-*` 管理 Agent 自动化，两者不可混用。
暂停／恢复需要当前 `expected_row_version`，如：

```bash
talos schedule pause <schedule-id> --expected-row-version <当前row_version> --dry-run
```

FlowRun Runtime 暂停／恢复另需当前 generation 和 session row version。
Case 的阶段模板只用于复制，不直接启动模板；`case start` 需要幂等键。
细节见 [CLI 包说明](../packages/cli/README.md)和仓库 [Talos Skills](../skills/talos/SKILL.md)。

## 6. npm 维护命令速查

以下命令面向维护者。组织权限、token、2FA 和 registry 发布状态应分别检查。

| 目的 | 命令 |
| --- | --- |
| 查看 registry | `npm config get registry` |
| 登录 npm | `npm login --registry=https://registry.npmjs.org/ --auth-type=web` |
| 当前身份 | `npm whoami --registry=https://registry.npmjs.org/` |
| 核对组织成员角色 | `npm org ls talos-ai --json --registry=https://registry.npmjs.org/` |
| 包版本列表 | `npm view @talos-ai/cli versions --json` |
| 标签 | `npm dist-tag ls @talos-ai/cli` |
| 包元数据与下载摘要 | `npm view @talos-ai/cli name version engines dist.integrity dist.tarball --json` |
| 全局安装位置 | `npm prefix -g` |
| 已安装版本 | `npm ls -g @talos-ai/cli --depth=0` |
| 全局更新／固定安装 | `npm install -g @talos-ai/cli@<版本或tag>` |
| 仅验证包缓存 | `npm cache verify` |
| 退出 npm | `npm logout --registry=https://registry.npmjs.org/` |

排查时显式带 `--registry=https://registry.npmjs.org/`，避免代理源或私有 registry 的结果被误认为 npm 官方结果。
`npm whoami` 成功不代表拥有 scope 发布权，组织 owner 也仍可能需要发布 2FA。
不要打印 `.npmrc`、运行带 token 输出的配置导出，或将 token 放进镜像和仓库。
不需要为了普通排错关闭 2FA 或授予长期 bypass 权限。

## 7. 修改 CLI 的开发流程

### 代码落点

| 路径 | 修改内容 |
| --- | --- |
| `packages/cli/bin/talos.mjs` | 参数解析、公开 API 路由、认证和传输 |
| `packages/cli/test/cli.test.mjs` | 路由／载荷／范围／认证／兼容测试 |
| `packages/cli/test/auth-server.mjs` | HTTP／WebSocket 登录会话测试服务 |
| `packages/cli/package.json` | version、bin、Node 版本、依赖、发布元数据 |
| `pnpm-lock.yaml` | 依赖变化后的锁定结果 |
| `packages/cli/README.md` | npm 包内说明与用户入口 |
| `skills/talos*/SKILL.md` | 平台操作说明，随命令变化同步 |
| `infra/openhands/Dockerfile` | 后续 Runtime 种子构建预装 CLI 的来源 |

新增快捷命令前读取服务端公开路由与 schema。已有 `api`／`upload`／`ws` 能覆盖的新接口，
不必为了可调用性立刻新增快捷命令；快捷命令应降低常见操作的参数错误。
不得在 CLI 中实现私有执行协议、猜测 ID 或绕过服务端权限／Runtime 生命周期。

建议验证：

```bash
pnpm install --frozen-lockfile
pnpm --filter @talos-ai/cli lint
pnpm --filter @talos-ai/cli typecheck
pnpm --filter @talos-ai/cli test
git diff --check
npm pack ./packages/cli --dry-run
```

当前 lint 和 typecheck 都是 `node --check` 语法检查，不是 TypeScript 类型分析，二者不代表业务行为已验证。
影响参数、认证、幂等或路由时更新有实际意义的测试；仅修改说明通常无需新增镜像实现测试。

CLI 无编译产物和单独 build 步骤。当前打包包含 `bin/`、`README.md`，npm 自动带入 package.json 等元数据；
测试和仓库配置不应进入 tarball。依赖变更需运行 `pnpm install` 更新锁文件，再验证 frozen install。
`npm version` 只修改发布版本，不自动更新 Skills、已安装客户端或 Runtime。

## 8. 版本号、打包与发布

### 版本选择与 Git 提交

遵循 SemVer：修复通常 bump patch，向后兼容新增功能 bump minor，不兼容变更先说明迁移方式。
0.x 阶段也应在发布说明中明确兼容性，不能只凭 minor 号要求用户猜测破坏性变更。
**同一名称与版本一旦发布，不可覆盖上传。**

从仓库根进入包目录修改版本，以下三个命令择一，不要依次全部运行：

```bash
cd packages/cli
npm version patch --no-git-tag-version
# 或 npm version minor --no-git-tag-version
# 或 npm version prerelease --preid=next --no-git-tag-version
cd ../..
```

`--no-git-tag-version` 避免在 monorepo 子包中自动创建意外的 Git tag／commit。确认只有预期包版本变化，
提交源码、测试、README、相关 Skills 和需要更新的 lock。按仓库规则完成提交、合并、推送后，再从明确的
干净提交发布；不要把 Git 已推送等同于 npm 已发行。

### 发行前检查

```bash
git status --short --branch
git rev-parse HEAD
npm whoami --registry=https://registry.npmjs.org/
npm org ls talos-ai --json --registry=https://registry.npmjs.org/
node -p "require('./packages/cli/package.json').version"
npm view @talos-ai/cli versions --json --registry=https://registry.npmjs.org/
pnpm --filter @talos-ai/cli lint
pnpm --filter @talos-ai/cli test
npm pack ./packages/cli --dry-run
```

首次发行的包查询 404 时，结合组织角色和浏览器确认，不直接断言组织不存在。
打包审阅必须检查文件清单，尤其排除 `.env`、`.npmrc`、会话认证、临时文件及未审核脚本。
当前源码目录是完整发行输入，不从运行中容器导出包来发布。

### 正式版与预发布

正式公开发行：

```bash
npm publish ./packages/cli --access public --tag latest --registry=https://registry.npmjs.org/
```

完成 npm 提示的浏览器／2FA 验证。`EOTP` 时不要记录或分享临时链接、验证码和恢复码，
也不要不断无参数重试；在可交互终端完成相同命令要求的验证。如果当前 npm 版本需要 OTP，
按其交互提示输入，不把验证码硬编码到命令历史。

预发布必须先把 package.json 改为明确 prerelease 版本，再执行：

```bash
npm publish ./packages/cli --access public --tag next --registry=https://registry.npmjs.org/
```

`--tag next` 不会自动把稳定版本号变成 prerelease。不要将未经验证的预发布推进到 `latest`。

### 发布后的安装验收

版本号应取本次 package.json；以下 `0.10.0` 仅示例：

```bash
npm view @talos-ai/cli@0.10.0 name version engines dist.integrity --json --registry=https://registry.npmjs.org/
npm dist-tag ls @talos-ai/cli
mkdir -p .tmp/talos-cli-verify
npm install --prefix .tmp/talos-cli-verify --no-save --package-lock=false --ignore-scripts @talos-ai/cli@0.10.0 --registry=https://registry.npmjs.org/
node .tmp/talos-cli-verify/node_modules/@talos-ai/cli/bin/talos.mjs --help
```

记录源码 commit、包版本、registry integrity、打包清单及验证结果，不记录认证材料。
随后在受控客户端升级，核对 `auth status`、`health --ready` 和一项已授权的只读查询。

## 9. 撤回推荐版本、废弃旧包与恢复

有回归时优先修复并发布新版本，必要时把 `latest` 指回已验证旧版本：

```bash
npm dist-tag ls @talos-ai/cli
# 下面版本必须已经存在，并经过维护者确认：
npm dist-tag add @talos-ai/cli@0.10.0 latest
```

dist-tag 变化只影响之后按 tag 安装，不会让已安装程序自动降级。需要回退的客户端执行明确版本安装。
发布 tag 调整是外部变更，执行前核对目标版本，不在普通诊断中顺手操作。

确认新包公开安装成功后，才考虑给旧包添加废弃说明：

```bash
npm deprecate '@flowweave-ai/cli@*' 'Renamed to @talos-ai/cli; install it and use the talos command.'
```

该操作需要旧包管理权限；本手册只是操作示例，没有自动废弃旧包。
`deprecate` 不会删除旧版本或自动迁移用户；错误废弃可对同一版本范围设置空消息撤销。
不要以 `npm unpublish` 作为日常回滚手段，已有依赖和审计需要旧版本继续可用。
不要注销旧 npm 组织、删除旧镜像或修改冻结运行记录来“完成改名”。

## 10. 本机、Skills、平台与 Runtime 的同步边界

| 操作 | 实际影响 | 后续动作 |
| --- | --- | --- |
| 提交／推送 Git | 更新仓库源码 | 仍需独立 npm 发布或部署 |
| npm publish | registry 增加新包版本 | 客户端显式安装；不会更新正在运行的容器 |
| 本机 npm install -g | 更新当前机器、当前 prefix | 其他电脑、Windows／WSL 和 Runtime 各自升级 |
| npx skills add | 安装 Agent 客户端技能说明 | 不修改 Talos 能力仓库中的冻结版本 |
| 平台正式 Skill 导入／源码更新 | 创建能力版本 | 新配置选择该版本，既有会话按正式能力升级流程处理 |
| 构建 Runtime 种子镜像 | 新镜像包含审核 CLI | 已有 Environment Version 和旧容器不原地改变 |
| 平台正式 replacement | 按门禁切换 generation | 检查活跃会话、镜像身份、历史恢复，保留旧镜像回退 |

当前种子构建从仓库 `packages/cli` 安装审核源码，不依赖 npm 新包已发布。CLI 源码变化要在后续镜像
构建中生效；固定 Runtime 不能仅因 npm latest 变化而自动升级。

本次历史环境曾在两个 Runtime 的持久 `~/.local` 中安装 CLI，并为旧 `flowweave` 命令保留兼容入口。
其登录 Shell PATH 和安装 prefix 可能不同于机器全局默认值；维护前检查实际环境，不仅运行宿主机的
`npm ls -g` 就认为容器已经更新。容器镜像只读时，不直接改镜像内 `/usr/local/bin`。

安装／更新平台操作技能的来源：

```bash
npx skills add ZME7777777/talos -g -y
```

服务端新增公开字段可能只需升级平台，CLI 的通用 API 已能传入；新增快捷参数则需要发布 CLI。
同时变更 Skill 文案时同步仓库版本，并经平台正式导入登记新版本，不直接修改 frozen blob。

## 11. 排错索引

| 现象 | 含义与处理 |
| --- | --- |
| npm `E401`／whoami 失败 | npm 登录或 token 失效，核对 registry 后重新登录；不是 Talos 用户密码问题 |
| npm `E404 Scope not found` | 核对正确 registry、组织成员权限和浏览器组织页面；404 不能单独证明组织不存在 |
| npm `EOTP` | 发布二次验证，组织 owner 也可能遇到；在交互终端完成验证 |
| npm `E403` | 可能是版本已发布、包权限或组织安全策略；先查询目标版本及错误正文，不盲目改版本或关闭 2FA |
| `talos: command not found` | 检查 Node、npm prefix 和实际 Shell PATH，注意 HOME 与运行用户是否一致 |
| `talos --version` 报未知命令 | 当前没有该选项，用 npm ls／view 查询版本 |
| CLI 提示尚未配置 | 检查 TALOS_CONFIG_PATH、XDG_CONFIG_HOME 与当前 HOME；不要读取并回显 auth.json |
| CLI 提示未登录或 HTTP 401 | 执行 talos auth login；管理员轮换密码可能撤销旧会话 |
| 登录会话属于其他地址 | config URL 与认证文件不匹配；确认目标 URL，再重新登录 |
| HTTP 403 | 当前 Talos 用户缺少权限，npm owner 无法替代平台权限 |
| HTTP 404／HTML 响应 | 检查部署前缀、API 路径和代理；不要猜新品牌前缀 |
| VERSION_CONFLICT／409 | 重新读取正式 row_version／generation，确认操作仍适用再重试 |
| 缺少 Idempotency-Key | 为同一逻辑写入准备稳定 UUID；不凭重试次数生成多个动作 |
| 动态加载 HTTP 成功但能力缺失 | 检查 completed、成功列表与 failure，部分成功不等于全部成功 |
| 下载提示目标存在 | 更换 `.tmp/` 下输出文件名；客户端不覆盖已有审阅文件 |
| npm 发布成功但容器仍是旧 CLI | registry、宿主安装、持久 HOME 安装和镜像生命周期是独立更新步骤 |

排查 API 时只保留必要的错误码、请求 ID、资源 ID、客户端版本和服务端版本。
分享前移除密码、token、Cookie、受保护连接串及包含敏感载荷的请求文件。

## 12. 维护者交接记录

每次发行或升级，在变更记录中填写：

- 源码 commit、目标包名／版本、Node／npm 版本。
- 命令／schema 变化和兼容边界，相关 Skills 是否同步。
- lint、测试、tarball 审阅、registry 查询与安装验收结果。
- latest／next 标签状态，哪些本机或 Runtime 已安装，哪些仍待升级。
- 回退版本／保留镜像，以及权限、2FA 或运行中会话造成的未完成项。

文档中的改名沿革与历史实际部署结果见 [Talos 改名记录](talos-rename.md)。
Windows／WSL 更新及 Runtime 门禁见 [部署与运维](deployment.md)。
