# Talos 改名清单

产品展示名称统一为 **Talos**，命令、Skill 和后续仓库名称使用小写 **talos**。
本文件区分已实现的源码变更与尚待执行的数据／部署／发行迁移，不能据此声称线上已改名。

## 当前状态

TALOS-01：Web 与管理中心品牌、浏览器标题、favicon 文件名、页面提示、登录页产品定位已更新；
Node.js CLI 改为 `talos`，包清单使用拟发布的 `@talos-ai/cli@0.10.0`；15 个平台 Skills
的目录、frontmatter 和互相引用改为 `talos`／`talos-*`。README 与平台概览已同步。
API 文档标题和会直接出现在页面的品牌提示同样更新。

TALOS-02A：Python 源码包改为 `talos`、`talos_admin`、`talos_admin_metrics`，对应
发行名为 `talos-platform`、`talos-admin-api`、`talos-admin-metrics`；根项目与两个 Web
workspace 改为 `talos`、`@talos/web`、`@talos/admin-web`。imports、动态模块路径、
Docker 启动入口、构建 COPY 路径、锁文件和 source lock 检查器的源码位置同步更新。
Python 开发 CLI 单独使用 `talos-dev`，避免覆盖 npm 的正式 `talos` 命令。
配置变量兼容迁移独立为 TALOS-02B，现有部署变量暂时不变。

其余内部命名和所有历史文档尚未全量迁移。数据库内已保存的资源名称、账户名、Git 作者、用户
内容和历史会话不能通过前端字符串替换掩盖，也不在本片中重写。新旧 HTTP／事件协议、固定镜像、
数据库会话变量、导出格式、浏览器存储键、工作区路径及运行中容器保持原有身份，后续需逐项迁移。

## CLI 与 Skills 如何切换

`talos` 是命令名，npm 包名是另一层名称。`@talos-ai/cli` 是当前源码中选定的目标包名，
2026-12-19 只读查询确认 `@talos-ai/cli` 在公开 registry 返回 404，但 scope 所有权和发布权限
仍未确认，也没有发布到 registry。裸包名 `talos` 已存在（latest 为 1.0.1），不能据此占用该名称。
原包是已发布的 `@flowweave-ai/cli@0.9.0`，不是裸包名 `flowweave`。不能直接把既有 npm 包
重命名；拥有目标 scope 后发布新包，再更新旧包的迁移说明。旧包废弃提示需等新包实际可用后添加。

仓库开发验证可执行：

```bash
pnpm --filter @talos-ai/cli test
pnpm --filter @talos-ai/cli lint
mkdir -p .tmp
npm pack ./packages/cli --pack-destination .tmp
```

取得已发布包或审核通过的 tarball 后安装，再迁移旧客户端基础配置：

```bash
npm install -g @talos-ai/cli
talos config migrate
talos auth login
talos auth status
talos health --ready
```

`config migrate` 默认读取旧 XDG 配置目录下的 `flowweave/config.json`，只校验并迁移基础 URL
到 `talos/config.json`，不复制登录凭据或改写真实部署前缀；来源可用 `--from` 指定。
目标已存在时拒绝覆盖，除非显式 `--force`。迁移失败时旧配置保持不变。

新脚本使用 `TALOS_CONFIG_PATH`／`TALOS_AUTH_PATH`；过渡期兼容旧 `FLOWWEAVE_*` 路径变量，
同一变量同时设置时以新变量为准。默认配置目录已经独立，不会自动读取旧登录凭据。
服务端当前仍使用既有 Cookie 契约，因此新 CLI 可连接尚未改名的服务端。

Skills 源码已改名，但 GitHub 仓库尚未改名，此时的真实安装来源仍是：

```bash
npx skills add ZME7777777/FlowWeave -g -y
```

仓库实际更名并验证新地址后再使用：

```bash
npx skills add ZME7777777/talos -g -y
```

重新安装后检查每个客户端发现的是 `talos`／`talos-*`，并在确认新技能可用后移除旧的
`flowweave`／`flowweave-*` 安装副本及相应客户端引用。本次未改写 `~/.codex/skills` 等全局目录。
已导入平台的 Skill 是不可变能力版本，须通过正式导入／注册新版本升级，不能覆盖旧 blob 或 digest。

## 平台登录账户与 PostgreSQL 账户

用户要求的账户改名按**平台登录账户**理解：将固定管理员 ID
`6311561c-06e4-41ad-8afe-aac35cfa83ec` 对应的登录名改为 `talos`，并轮换为用户指定的密码。
该密码只通过受保护的运行配置输入，不写入迁移、源码、文档、命令参数或日志。
保留 ID、角色及全部资源外键，不删除重建用户。

实施 TALOS-03 时需要：

1. 固定 ID 查询旧账户，校验 LOCAL 来源和 SUPER_ADMIN 角色；已有其他 `talos` 用户时明确拒绝。
2. 同一事务更新用户名与密码摘要，撤销该用户的旧 UserSession；不改其他用户。
3. 同步初始化逻辑与受保护管理员密码配置，确保重启后不会恢复旧登录名或再次触发 identity drift。
4. 验证已有 FlowRun、认证、模型、Case、Agent Workspace 的用户归属仍是原 ID，新登录成功，旧登录失效。
5. 验证幂等执行、重名冲突和回滚；不保存旧明文密码。

当前启动逻辑要求部署配置中的管理员用户名／角色与固定 ID 一致，直接在数据库里执行 UPDATE
而不更新初始化逻辑会导致启动失败。本片未连接或修改实际部署数据库。

PostgreSQL 的 `POSTGRES_USER`、`POSTGRES_PASSWORD` 和 `POSTGRES_DB` 是另一组基础设施配置。
本片不把它们等同于平台登录账户。若还要更改数据库 role／database，须另行协调连接串、所有权、
RLS、备份与连接池切换。修改 `.env` 的 POSTGRES 变量不会重命名已初始化的数据库或 role。

## 内部代码、文档与持久数据迁移

源码包与启动入口已在 TALOS-02A 实施，其余按 TALOS-02B／03／04 逐项验证：

| 范围 | 必须同步的内容 |
| --- | --- |
| Python 包（已改） | `src/talos`、`src/talos_admin`、`src/talos_admin_metrics`，及 imports、entrypoints、pyproject、uv lock、Dockerfile、测试与工具配置。 |
| Node workspace（已改） | 根包 `talos`、Web／管理中心私有包 `@talos/*`、Makefile、pnpm filter 与 Docker 构建脚本。私有 workspace 名称不代表 npm scope 已获得。 |
| 配置与认证 | `FLOWWEAVE_*` 配置、Cookie、CLI／浏览器会话、设置、草稿和存储键；明确兼容读取与失效边界。 |
| 数据库协议 | PostgreSQL RLS 的 `flowweave.user_id`／`flowweave.bypass` 与所有 SQL、连接钩子同步；已发布 Alembic 历史保持可升级。 |
| Runtime | source lock 中的 fork 身份、上游正式扩展字段、契约、镜像／label、网络 manager scope 和持久路径；固定 baseline 与镜像探针证明兼容后切换。 |
| 文件与能力 | `.flowweave` 工作目录、Case 路径、Git includeIf、S3 prefix、内置能力名称、导出格式和历史消息标记；不得让历史资源失联。 |
| 文档与资产 | 操作文档、设计记录、文件名、Markdown 链接、原型、截图、Word／图片内文字；保留历史哈希／provenance 的真实性。 |

旧消息与导出文件需要兼容读取，新的输出再写 Talos 标识；不能把历史 OpenHands 事件重写为新事件。
被冻结的能力／环境版本保持原内容、digest 与 provenance，不能为了消除旧字符串而就地修改。
内置能力已有展示名和用户自定义名称须在数据迁移中明确区分，不能误改用户内容。

部署仅在用户明确要求部署后按 [部署与运维](deployment.md) 执行。先通过受管 Windows／WSL
预检，再使用受保护 Compose 和 `.env`，保留既有 project name、volume、实际路径及回滚镜像。
修改 API 必须从同一提交同步更新 `stream-api`。如果更改 SDK／Runtime 契约，则需完成独立 Agent
Runtime 的正式 replacement、实际 digest／provenance／四包版本核对与原会话恢复验收。
单纯把 Compose 项目名或卷名前缀换成 talos 会产生空的新资源，不能作为迁移方法。

本片更换 Python 包后，旧启动模块名不能继续使用。部署新平台镜像前，在受保护 Compose
中仅按下表同步服务命令，并按部署文档核对配置，不用仓库 Compose 覆盖受保护配置：

| 服务 | 新命令中的 Python 模块 |
| --- | --- |
| api／stream-api | `uvicorn talos.bootstrap.api:create_app ... --factory` |
| runtime-provider | `uvicorn talos.bootstrap.runtime_provider:create_app ... --factory` |
| worker | `python -m talos.bootstrap.worker` |
| admin-api | `uvicorn talos_admin.app:create_app ... --factory` |
| admin-metrics | `python -m talos_admin_metrics.main` |

保留原 host、port、workers 等运行参数及所有持久资源身份；回退旧镜像时同步回退上述模块路径。
Alembic 仍从 `services/platform` 运行并使用 `migrations`，历史 revision ID／数据库内容不变。


## GitHub 仓库如何改名

本次没有重命名远端仓库、修改 origin 或移动现有开发目录。`codex/talos-rebrand` 工作树目录
使用 talos，仅用于隔离实现，不能代表 GitHub 仓库已改名。

2026-12-19 只读核对：当前账号对原仓库具有 admin／push 权限；`ZME7777777/talos`
查询返回 404，当前默认分支为 `master`。404 不是改名成功或名称保留的凭证，实际更名时再校验。

在 GitHub 的 `ZME7777777/FlowWeave` → Settings → General → Repository name 填写 `talos`，
确认名称可用后执行 Rename。随后在**每一个克隆**（开发机、WSL、CI／自动化）更新 remote：

```bash
git remote set-url origin https://github.com/ZME7777777/talos.git
git remote -v
git ls-remote origin HEAD
```

使用 SSH 的克隆应保留 SSH 协议并改成 `git@github.com:ZME7777777/talos.git`。
GitHub 通常提供旧仓库 URL 重定向，但安装源、徽章、文档、webhook、Actions、仓库级环境配置、
外部集成和分支保护仍需逐项检查；不要依赖重定向作为最终配置。

本地文件夹名称与远端仓库名称独立。普通克隆在所有终端、IDE 和任务停止后从父目录将 `FlowWeave`
改为 `talos`，再更新 IDE、控制配置和绝对路径。存在关联 worktree 时使用 Git worktree 的正式
移动／repair 流程，不直接移动 Git 元数据目录。WSL 源码树路径变更须同步受管控制配置并重新预检；
受保护 Compose 目录、数据库 volume 与宿主工作区不随源码目录改名而移动。

## 验收与后续切片

- TALOS-01：当前品牌与客户端切片；验证结果以任务进度文档为准。
- TALOS-02A：依赖 TALOS-01，源码包与入口迁移；验证记录见任务进度。
- TALOS-02B：依赖 TALOS-02A，配置变量与内部命名兼容迁移。
- TALOS-03：依赖 TALOS-02B，迁移平台账户并轮换凭据。
- TALOS-04：依赖 TALOS-03，完成部署与 Runtime／持久数据兼容门禁。
- TALOS-05：依赖 TALOS-04，切换远端仓库与发行、安装来源及其余文档资产。

按照仓库协作规则，每个独立切片验证并提交后停止；后续切片不能因本片已更换页面文案而标为完成。

只读查询来源：[GitHub 原仓库](https://github.com/ZME7777777/FlowWeave)、
[npm talos](https://registry.npmjs.org/talos)、
[npm 原 CLI](https://registry.npmjs.org/@flowweave-ai%2Fcli)。
