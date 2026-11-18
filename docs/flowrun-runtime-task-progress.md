# FlowRun OpenHands Runtime 重构进度

> 创建日期：2026-08-21
> 状态：`FORK LOCAL VERIFIED`
> 当前执行切片：`NONE`
> 下一可执行切片：`NONE`
> 架构设计：`docs/flowrun-openhands-runtime-design.md`
> Agent 工作台设计：`docs/agent-workbench-technical-design.md`
> 子会话设计：`docs/agent-child-conversations-design.md`

## 1. 跟踪边界

本文是 FlowRun OpenHands Runtime 重构的唯一任务进度来源，从零开始记录本次架构的决策、任务、依赖、
验证和恢复信息，不继承此前重构任务的阶段编号、完成状态、实现结论或验收结果。

此前的重构决策不能作为本任务已经完成、可以跳过验证或必须保留现有实现的依据。现有源码只作为
“当前行为”的审计对象；是否保留必须重新按照本设计、固定 OpenHands 源码和真实运行证据判断。

OpenHands `baseline` 是持续合并上游 `main` 后承载 FlowWeave Runtime 扩展的基线分支。当前上游锚点为
`ce5716a3c0a955a85bb0cc4dcfaa94d5fefcda50`，四个发布包版本均为 `1.58.2`；每个切片的实际 Runtime
源码身份由对应的固定 `baseline` commit、归档 SHA-256 与 source lock 共同决定。
此前完成记录中的旧版本号继续表示当时实际验收的历史基线，不做追溯改写。

## 2. 最终目标

- 不存在顶层共享 OpenHands Agent Server。
- 不存在默认 Environment Version 或共享 Server fallback。
- 用户必须创建并发布自定义 Environment Version，并在每次创建 FlowRun 时选择；Flow Definition 不绑定
  环境，Run 与 Snapshot 冻结本次选择。
- 新建 Environment 不要求用户预先提供基础镜像；平台内部启动镜像只用于创建配置终端，
  不是默认 Environment Version。
- 每个 FlowRun 对应一个宿主机持久工作空间、一个稳定 Runtime Session 和一个可替换的 OpenHands
  Agent Server generation。
- 同一 FlowRun 的全部 Conversation 由该 Agent Server 原生管理，不因节点执行或用户新建会话重复启动
  容器。
- FlowWeave 不保存 Conversation 消息、事件树、HEAD、cursor 或运行状态，只保存
  `flow_run_id + runtime_session_id + openhands_conversation_id` 等最小 locator、授权和独立审计事实。
- Sandbox Controller 收缩为 Runtime Provider，只管理镜像、持久目录、容器、网络、配额、generation、
  健康、替换和删除，不实现 Agent 或 Conversation 功能。
- Skill、MCP、Plugin、Hook、Agent Definition、Profile、Policy 和 Memory 只通过 OpenHands 正式类型、
  创建字段、Loader、Tool、事件和生命周期加载执行。
- 产品统一为“会话、提问、回复”；OpenHands 线路层保留正式 `user/assistant` role，认证和审计 actor 独立。

## 3. 不可突破的约束

1. 容器是可替换计算载体，不能成为 Workspace、Conversation 或 Secret 的唯一持久位置。
2. 任意时刻一个 FlowRun 最多一个 generation 可写 OpenHands Conversation 状态。
3. replacement 必须恢复原 conversation ID 和正式事件身份，不得创建空会话冒充恢复。
4. Environment 和 Runtime Image 必须按 digest 冻结，禁止浮动 tag 和隐式默认值。
5. FlowWeave 不得以提示词、文本约定、私有 JSON、私有 HTTP 或平台执行器模拟 OpenHands 已有能力。
6. 历史数据不能安全转换时保持只读归档或要求显式重跑，不猜测迁移。
7. 一个 FlowRun 的 Runtime 故障不能影响其他 FlowRun 或 FlowWeave 控制面可用性。
8. 产品界面不得使用浏览器原生 `<select>` 控件；需要选择列表时必须使用可访问、可测试且样式受产品控制的自定义菜单/列表框。

## 4. 当前基线

- Git 分支：`feat/refactor`。
- Alembic 唯一 head：`0051_physical_delete`。
- 当前有 Environment 时，自动执行按 Attempt、人工会话按 Conversation 分配受管容器。
- 当前无 Environment 时会回退到共享 Agent Server。
- 当前 Sandbox Controller 直接启动包含 Agent Server 的容器，并把 `/runtime/workspace` 放在 tmpfs。
- 当前 FlowWeave 自行维护 Conversation、Message、状态机、cursor 和 Sandbox 绑定。
- 当前固定 OpenHands 不支持“中央 Agent Server + 多个纯远程执行 DockerWorkspace”；
  `DockerWorkspace` 启动的远端本身也是完整 Agent Server。

上述条目都是待改变或重新验证的当前事实，不是目标设计。

## 5. 状态规则

- `PENDING`：依赖未满足。
- `READY`：依赖满足，可以成为下一个执行切片。
- `CURRENT`：当前唯一正在实施的切片。
- `DONE`：切片实现且受影响代码通过基础语法/解析/编译检查；不代表任何业务功能已经验证。
- `BLOCKED`：有可复现阻塞、安全降级和明确解锁条件。
- `COMPLETE`：仅用于整个重构；全部切片完成且 `FR-12` 最终门禁通过。

任何时刻最多一个 `CURRENT`。一次只完成一个最小可独立验收切片，更新本文并提交该切片代码和文档；
确认提交成功后立即停止，不自动开始下一项。如果实现发现任务边界过大，先在本文拆分任务和依赖，
再继续编码。

### 普通切片检查规则

FR-01–FR-11 完成时只允许：

- 对受影响 Python 文件执行最窄 `py_compile`/等价语法检查；
- 对受影响 TypeScript/JavaScript 或其他语言文件执行最窄解析/编译检查；
- 检查迁移、配置和脚本文件可以被对应语言解析，但不连接数据库、不启动服务或容器；
- 运行 `git diff --check` 并核对任务状态唯一性。

FR-01–FR-11 不运行任何业务行为单元测试、集成测试、迁移 upgrade/downgrade、OpenAPI 生成、完整 Lint/
类型检查/构建、OpenHands contract/smoke、真实 Runtime、安全/恢复矩阵或 E2E。所有功能和系统验证统一
放到 FR-12；普通切片即使涉及安全或迁移，也只实现代码并做基础语法检查。

## 6. 任务清单

### FR-738 Fork 按源会话防重与独立会话并发 — DONE

依赖 FR-735 DONE。用户确认 Fork 记录属于左侧原工作区会话列表，不属于受管子会话列表。
本片将 FR-735 的整个工作台共用锁改为用户／宿主／工作区／源 binding 范围的锁：同一源会话
从确认窗口打开至后台响应结束只接受一次 Fork，点击其他回复或切走再切回也不重复请求；
其他源会话可以独立创建 Fork。取消或请求结束仅释放对应源会话的锁，不影响仍在处理的 Fork。
置灰占位、成功替换、失败提示与原请求回调隔离沿用 FR-735，不改变服务端授权与 Runtime。
完成本片后下一可执行切片仍为 FR-736；已有未提交改动继续保留。

验收：Web typecheck 与 `git diff --check` 通过；完整 Fork 定向浏览器套件 **8 passed**，含新增的
不同源会话各自创建、同源不同回复及切换返回时拦截、乱序完成只释放对应锁、成功后再次显式确认、
失败后再次尝试；既有置灰占位、成功去重、取消及回调隔离回归保持通过。受影响 ESLint 无错误，
仅保留 FR-735 已核实的 `bootstrap` Hook 依赖告警。Alembic 唯一 head 仍为
`0205_model_capabilities`，CURRENT 为零。只验证当前工作台的点击防重，不扩大为跨标签页或
网络结果未知时的服务端互斥保证；服务端正式幂等与授权 Fork 验收继续由 FR-737 覆盖。
本片未改动 API、SDK、source lock 或线上服务，FR-736 仍为下一可执行切片。

### FR-735 Fork 创建即时反馈与异步来源隔离 — DONE

本次用户要求从指定回复原生 Fork，分叉应具有独立子会话授权，并在后台创建期间立即显示置灰记录。
按最小独立验收边界拆分：本片先实现 Web 创建反馈，依赖现有 FR-28／FR-86 原生 Fork 入口；
两项前置均为 DONE。确认后在原工作区左侧会话列表显示不可打开的创建记录；成功以后端 binding
替换，失败保留可移除的失败提示。请求冻结来源 binding／event／工作区，切换页面后的迟到回调
不得操作新会话。现有服务端子会话授权检查保持，不能将 UI 反馈完成视为授权 Fork 已可用。

后续 FR-736 负责原生 Fork 新父授权契约，FR-737 再接入平台及 Runtime 基线同步验收。
原有未提交阶段说明样式、E2E 与浏览器设计文档属于已有工作，本片保留且不纳入提交。

实现：确认窗口通过后立即在源工作区顶部添加置灰行与加载动画，展开源工作区及会话侧栏，滚动
到新记录；占位不伪造服务端 binding，不支持打开、拖拽或会话菜单。同步锁覆盖确认窗口及请求，
防止重复点击。成功后用正式结果展示正常行，并在列表未追上时保留该结果，后续按 binding 去重。
失败显示可移除的失败行及原请求错误，不自动重复提交；切换 binding 后成功不抢路由，失败不污染
当前会话。占位记录仅为当前页面的交互状态，刷新后的会话事实仍完全来自服务端。

验收：Web typecheck 通过；新增六项真实 Chromium 用例及三项既有定向回归共 **9 passed**。
覆盖根／目录归属、收起侧栏与分组自动展开、占位置灰且禁用、重复点击、旧列表下成功记录保留、
正式历史截断、成功去重及刷新、取消、失败记录移除、切换 binding 后成功／失败回调隔离。
已检查根／目录两张浏览器截图。受影响 ESLint 无新增问题；原有 `startGoalFromComposer` 的
`bootstrap` Hook 依赖告警在 HEAD 与工作树均存在，本片保留。`git diff --check` 与状态唯一性
通过，Alembic 唯一 head 为 `0205_model_capabilities`，未变更迁移、SDK、source lock 或线上服务。
当前切片 NONE，下一可执行 FR-736；本片不表示带子会话授权的 Fork 已解除后端限制。

### FR-736 原生 Fork 独立子会话授权契约 — DONE

依赖 FR-735 完成后执行。扩展固定 SDK baseline 的正式 Fork 类型及生命周期，允许为分叉装配
新父身份的子会话工具配置，持久化／重启一致，原子拒绝错误目标身份。保留所选回复正式祖先路径，
不复制已有子会话，不重放历史子会话动作；新配置不能管理原父或兄弟的子会话。覆盖新旧 Fork
兼容、独立父身份、持久恢复、失败清理与实际 HTTP 契约。不得直接删除平台授权检查。

SDK baseline `7f17d4b2f2955ea0545baffd5187c28803820298` 提供正式 `child_authority` 字段，
并通过 `/server_info` 声明 `governed_conversation_fork_v1`。对受管父会话，原生服务验证目标
会话／作用域、Runtime Session、generation、工具配置和历史边界，再将新配置随原生分叉持久化。
所选路径上未完成的子会话工具调用会在创建前拒绝。普通分叉仍采用既有 API。

定向回归 **26 passed**，含真实 Uvicorn TCP 请求、缺失和错误授权的拒绝、相同 ID 重复冲突、
原会话与新会话配置隔离、原生持久重载、正式事件边界和未完成动作拒绝。Ruff 与 diff 检查通过。
另一次较宽的 macOS 测试在既有远程 SDK WebSocket 订阅等待超时，未算入通过数。

### FR-737 平台授权 Fork 集成与固定 Runtime 本地验收 — DONE

依赖 FR-736 DONE。工作台和 FlowRun 节点的正式 Fork 均为新 binding 冻结独立子会话授权，
保留源目录版本和已冻结的治理能力。平台读取原生 Fork 的来源、事件边界和目标工具参数后才
激活 binding。同一源会话的请求由 PostgreSQL 事务锁互斥，同一来源、事件和幂等键重试使用
同一目标身份。原子拒绝旧 Runtime 和不匹配的授权。已发布的 Environment Version 保持原冻结记录。

source lock 和构建身份指向 SDK `7f17d4b2f2955ea0545baffd5187c28803820298`，归档 SHA-256
为 `531512e03579fd34fb6d75055894a1da6626aaccfe2876131b7814381f8e949c`。已构建本地
Linux arm64 和 amd64 镜像，核实四包 1.58.2、实际镜像身份、原生能力和归档 provenance。
两种镜像均通过真实 HTTP 拒绝原授权、按 ID 重试、按边界保留历史、重启与后续输入验证。
另用隔离状态目录完成旧 V5 镜像到新 arm64 镜像的交接，验证原会话 HEAD 恢复并可创建独立分叉。

定向 PostgreSQL 与宿主测试 **7 passed**，适配器／版本锁定测试 **9 passed**，浏览器 **8 passed**，
Web 类型检查、SDK TypeScript 构建、新增 Ruff 问题核对和 diff 检查通过。较宽的平台回归
286 passed / 10 skipped，既有子会话 prepare 超时测试在两次运行的不同参数上未通过；
定向 Fork 测试和实际镜像验证通过。Alembic 唯一 head 为 `0205_model_capabilities`。

按用户要求，本地切片至此全部完成。生产发布、独立 Runtime replacement 和线上验收留待另行执行。
带子会话授权的旧镜像仍无法使用该功能。

### FIX-WORKSPACE-IMAGE-HANDOFF Agent 工作区手动切换镜像 — DONE

显式替换选用平台配置的 Runtime 镜像，自动恢复继续使用工作区当前镜像。旧容器先停止接收新请求，
保留至原生父子身份核验，再由 Provider 停止旧 writer。候选 generation 通过恢复核验后才激活；
确定性错误会围栏候选容器并回退至上一版镜像。父子会话原始冻结记录与旧 generation 工具授权
不变，已验证的新 generation 可继续承载原用户会话；FlowRun 镜像选择不变。

验收：父子恢复套件和工作区定向测试覆盖跨镜像读取与续聊、旧授权拒绝、失败回退与普通自动恢复。
实际发布须单独验证固定镜像的原生历史读取、替换前备份及空闲门禁、实际 digest 和原会话恢复。

### FIX-RUNTIME-NPM-MEEGLE 默认配置终端 npm 与 Meegle CLI — DONE

2026-11-12。默认 Runtime 种子在 Node 24.22.1 上固定 npm／npx 12.2.2，预装 Meegle CLI
1.0.28。保留镜像内原有工具的安装策略；不在构建时运行 Meegle 安装向导或发起 OAuth。
Setup 和 Agent Runtime 为 npm 分配独立、限额且可执行的临时缓存，普通 `/tmp` 仍为 `noexec`。
旧环境的已冻结镜像不变；目标终端的设备码登录流程见部署文档。

验收：完整 Linux arm64 Runtime 镜像构建通过，包含 OpenHands 契约、镜像安全和 Chromium 探针。
Docker 复现旧挂载下的 `npx` 权限错误；新镜像以 root 和 UID 10001 分别验证 npm／npx 12.2.2、
离线 `npx` 执行、Meegle 1.0.28 和设备码参数。镜像无 Meegle 登录配置，离线认证状态为未登录。
HOME 缓存定向测试 3 passed，Dockerfile 静态检查、Ruff lint、Alembic head 与
`git diff --check` 通过。未执行远程发布。

### FIX-RESTORED-IMAGE-SEND 恢复草稿后随消息发送图片 — DONE

2026-11-10。浏览器草稿和待发送消息只保存附件引用；发送前按宿主授权恢复图片内容，
现有会话、首条消息及重发均可继续提交内联图片。普通文件仍按路径传递。

按用户授权发布 Web 提交 `622b04435157d65d65a55a66e289d49b692714be`，包含模型能力表格和
已发布的草稿图片预览修复。受管上下文 SHA-256 为
`4fca48aec834bb884d01d2a452eddd64f044a16511407b0de8e482fcbe05dd71`，
运行镜像 ID 为 `sha256:58cfbbdd2af1feb3a5d7f8e2b350a1923dfa98f9b5c4c2ef4ad984ecb956f4c2`。

线上 130 个页面及 JS／CSS 资源与运行镜像一致。Web、API 和 stream-api 健康检查、四个
FlowWeave 入口、根登录页及 API 401 均通过；全新 Chromium 的四项 API 请求均使用部署前缀。
使用已发布资源和隔离 API 夹具跑通两项浏览器回归，核对恢复的图片进入发送载荷以及模型能力
表格可搜索、编辑与恢复默认。正式 release-finish 后复核上一版回滚镜像、40 个未更新容器及
服务器配置指纹均通过。

### MODEL-VISION-CATALOG 全局模型视觉能力 — DONE

2026-11-10。超级管理员可从账户设置的「模型能力」页按精确模型名查看跨供应商去重的模型，
设置视觉能力或恢复默认。DeepSeek 系列默认关闭，其他模型默认开启；同名模型的覆盖值
跨供应商和账号生效。目录只投影模型名称和能力，不读取其他用户的供应商配置或认证。

平台在创建或重新绑定模型时将有效配置传给固定 OpenHands 的 `capability_overrides`。
文本模型的交互消息及 FlowRun 图片输入保留工作区文件路径，不发送内联图片内容；
工具可访问原文件，文本模型仍不能直接理解图像。运行中的会话沿用其当前原生模型配置。

本地通过 16 项 OpenHands 适配器用例、2 项 PostgreSQL 集成用例和 6 项浏览器用例。
隔离数据库验证 0205 升级、回退和重升，以及启用 RLS 时普通数据库角色下的管理权限
和供应商隔离。Web typecheck、受影响代码 lint 与 diff 检查通过；Pyright 相对基线无新增
诊断。两项日志断言与数据库测试同进程运行时在基线同样失败，独立运行通过。
Alembic 唯一 head 为 `0205_model_capabilities`。

#### MODEL-VISION-CATALOG 发布验收

2026-11-10。按用户授权发布 `b59c40153af21f5454f4f9b8989e42ac8749ecde`。
Platform／Web 两个 commit 绑定最小上下文的源码 SHA-256 分别为
`71beef150bf4b492ce0baa9f8571af2c45343d9118d553f1b9eab9652a3738e4`、
`0e91c5bc2407b17049b0aa4e46002a566d59fc68591c1dfd4960a13159e55218`；
实际运行 linux/amd64 镜像 ID 分别为
`sha256:b60fa2532d373363db825e677b6aa3e94367e60a67498df772f6726144bdcd73`、
`sha256:52fae397ffeffb3c6333c4854408b0f1963c4909e3395b0a545ba2000b5b63be`。

迁移退出码为 0，数据库 revision 与模型能力表核验通过；API、stream-api、Worker 和 Web
均运行发布提交。API 与流式 API health／readiness、128 个线上资源哈希、四个 FlowWeave
登录入口与深层路由、根登录页和新 API 未认证 401 通过。全新 Chromium 核对四项请求均使用
部署前缀且无页面错误；已发布的模型能力页使用隔离 API 夹具验证，未修改生产模型配置。

两项正式 release-finish 完成，回收两个过期受管上下文及三个历史 tag，保留上一版回滚镜像。
收尾后复核运行版本、迁移、健康、37 个未更新容器与服务器配置指纹均通过；Runtime Provider
及会话运行容器保持原镜像和启动时间。

### FIX-WORKSPACE-INTERACTION 工作区标签切换与文件分栏性能 — DONE

2026-11-10。基于已提交的工作区文件预览与分栏实现，无前置待完成切片。
全屏会话／文件标签切换、轮询与分栏拖动会重复执行整份源码高亮及行号树协调。
按内容、语言和预览类型缓存源码 DOM，同时缓存 Markdown 渲染，并用 CSS
containment 隔离文件预览的固有宽度、布局与绘制。

900 行 Java 受控 Chromium 场景中，三次标签往返和一次 30 步分栏拖动，重复高亮
从 38 次降为 0 次，ScriptDuration 从约 725ms 降至约 194ms。该数字仅表示本机
受控交互样本。新增回归验证拖动实时跟随、滚动位置保留及切换文件后的内容／高亮
更新，截图核验通过。13 项定向用例中 11 项通过，两项失败分别为复制路径快捷键
仍使用旧 Alt 断言、最小宽度折叠仍使用旧阈值断言；以 HEAD 原始 TSX／CSS 在独立
本地 Vite 服务复跑，两项均出现相同失败。

Web typecheck、新增测试 ESLint、受影响 TSX ESLint 零 error 与 diff 检查通过。
TSX 的既有 bootstrap Hook 依赖 warning 在 HEAD 源码 stdin 检查中同样存在，严格
零 warning 检查因此失败。Alembic 唯一 head 为 0204_case_flow_run_ownership。
本片仅涉及 Web，已完成下述发布验收。当前与下一可执行切片均为 NONE。

#### FIX-WORKSPACE-INTERACTION Web 发布验收

2026-11-10。按用户授权发布 Web 提交
`55f13e90da59a7a2113d4cc5dd8a1d46d9d3d48b`。正式远端预检、commit 绑定最小
上下文、linux/amd64 构建和定向 recreate 通过。源码包 SHA-256 为
`24a6d9febeb5f278475028142c5292c120fa4b90162788b7f6469b0a76518481`，
镜像 ID 为 `sha256:10d5719cd129b80edc2aa827ebd1b79c9adead5c3c75bf6a941739e31eb09149`。

旧 Web 镜像已保留为回滚版本。实际运行 revision、Web HTTP、API／stream-api
health 与 readiness 通过，46 个其余容器的镜像／启动时间及服务器配置哈希核对一致。
127 个外部页面及 JS／CSS 文件 SHA-256 与运行镜像一致，四项 Agent 入口与深层路由、
根登录页及 API 401 边界通过。全新 Chromium 四个 FlowWeave 登录入口均通过，
四项 API 请求使用部署前缀，根 API 请求和页面错误均为 0。

以实际发布资源配合隔离 API 夹具，四项浏览器回归通过，覆盖文件标签往返、实时
分栏宽度、滚动位置、切换文件高亮更新、折叠／展开及全屏／标签样式。
正式 remote-release-finish 完成，回收两个过期受管上下文和两个精确历史镜像标签，
沿用最近三份成功上下文、24 小时内上下文、实际路径引用与每仓库一个回滚镜像保留策略。
发布收尾后复核运行 revision、健康、46 个保护容器和服务器配置通过。

### CLI-SKILL-SYNC 当前平台 CLI 与 Skills 对齐 — DONE

2026-11-06。按当前公开路由与请求 schema 复核 npm CLI 和全部 FlowWeave
skills。补齐用户技能／插件市场来源、会话能力批量注册与 Skill 升级、认证同步、
原生上下文与压缩、归档／恢复／未读、自动化运行会话与失败 occurrence 删除、
主要供应商、Case 复制／导入导出／提前结论确认、逐步记录配置与运行端口快捷入口。
新增跨 Agent Workspace 和 FlowRun 节点宿主的 `child` 命令域及
`flowweave-agent-children` skill。

修正 README 和测试中仍使用来源 binding 的旧 Agent 自动化载荷，统一说明北京时间
Cron、独立模板、工作区／会话模式及更新时不可变工作区字段。更新现有 7 个 skills，
删除旧内置 Case MCP 手工配置说明，补充受管自动安装和可配置能力候选边界、目录递归
删除与保留文件模式。对 npm 客户端和开发用 Python 同名入口明确区分，已安装旧 npm
版本缺少快捷命令时沿用公开通用 API。同步本机的 8 个新增／修改 skills，原副本保留于
忽略目录 `.tmp/skill-sync-before/`。本切片交付 CLI 源码与 skills，npm 发行待单独发布。

验证通过 CLI 20 项测试、58 组 dry-run 请求与当前公开路径／方法／必需 query／JSON
schema 的本地匹配、全部 15 个 skills 的 `quick_validate`、JS 语法与
`git diff --check`。契约探针只加载路由生成本地 OpenAPI，未启动业务服务。
Alembic 唯一 head 为 `0202_add_oh_fw_v5_protocol_profile`，当前无 `CURRENT` 切片。

按用户确认，本轮工作已收尾，当前执行切片与下一可执行切片均为 `NONE`。

### OPS-CAPABILITY-SYNC-RELEASE 技能同步修复发布验收 — DONE

2026-11-06。用户授权提交并部署技能同步修复。发布版本为
cc4959c386e680d5ab8ddb4aea39571b41a5d8ad，包含 FIX-CAPABILITY-SYNC，
及其前一条已提交的 FIX-SEND-RECOVERY。发布前四个服务实际运行版本均为
98c32172193b9d633a42c0d102db078748931548。子会话补充排查的 15 项本地
回归通过，覆盖两宿主的动态加载、升级、部分重试、权限隔离及父能力分叉门禁。

platform／web 正式预检、受管最小上下文和 linux/amd64 镜像构建通过。
平台源码包 SHA-256 为 27b54f11e27ba864e52e663855990d83b63c9bcec427c83527402b204b8f7cd0，
Web 源码包为 e324d2903734ad541043ef2c49334e33fc0f23b46c521c79d7925a5d4d54c52c。
平台镜像为 sha256:df377d0cb735686b6116127e8280de0e47d928bbb762365c46e3501515866b07，
Web 镜像为 sha256:1e295657217a837ddde832966efeca201ffc1bec7f81a60cbe05c7c0dfe43b42。

迁移命令成功，数据库 head 为 0202_add_oh_fw_v5_protocol_profile。
api、stream-api、worker、web 实际镜像 revision 全部为发布提交且健康，
api／stream-api 的 health 和 readiness 通过。六个受影响平台源码文件在三个
平台容器中的 18 份 SHA-256 与固定发布上下文逐一匹配。

公网首页、Agent 深层路由、定时任务及根应用返回成功，126 个 JS／CSS 资源
SHA-256 与实际 Web 镜像一致，认证边界返回 401。全新浏览器验证两个应用
登录页及 Agent 深层路由通过，FlowWeave 请求使用部署前缀，页面错误为 0。
取回实际 Web 镜像静态资源后，以隔离 API 夹具运行技能同步四项浏览器回归，
覆盖成功、失败重试、旧版不在目录、28 技能滚动与跨筛选全部同步，全部通过。
此功能验收使用发布资源与受控接口，线上既有会话的真实同步仍由用户操作确认。

两种范围均完成 remote-release-finish，保留三份成功上下文、24 小时内受管
上下文及受管回滚镜像。44 个非目标容器镜像与启动时间、服务器配置哈希核对通过。
收尾后再次确认四服务版本、健康和成功发布记录。下一可执行切片沿用 OPS-84。


### FIX-CAPABILITY-SYNC 会话技能同步与继承市场定位 — DONE

依赖 FIX-SEND-RECOVERY DONE。修复原生分叉会话继承来源能力市场后，平台仍按新 binding
生成市场名称导致动态加载 404 的问题。读取正式会话配置，仅使用相同受控能力根目录中的
规范市场注册，区分能力加载失败与会话缺失。会话配置固定技能升级前后位置，可更新技能
靠前，增加全部技能同步暂存，选择新版后显示待保存。覆盖 Workspace 与 Flow Node。

2026-11-06。运行日志确认原生会话 GET 成功、动态加载因能力市场未注册返回 404。
正式源码证明分叉继承来源市场注册，旧加载路径却使用新 binding 名称。现在从正式
ConversationInfo 读取注册并核对规范 UUID、同一受控能力根与 auto_load=false，既有
分叉无须新建即可使用继承市场。加载器 404 通过会话读取区分资源缺失，400 加载拒绝
使用通用安全提示，不把全部加载错误转成会话不存在或市场缺失。

可更新技能稳定置顶，同名技能替换版本保持行顺序及滚动位置。全部同步覆盖当前会话
所有可更新技能，包括被搜索或组合隐藏的项，统一保存后生效，暂存状态改为已选择／
待保存。更新旧浏览器夹具以使用正式用户可配置能力入口及当前组合筛选器。

验证。两宿主、普通／分叉、成功／失败／运行中 12 项数据库回归通过；加载错误分类与
注册路径隔离 9 项通过；原生市场加载和有序部分批次 2 项既有回归通过。4 项浏览器
回归通过，覆盖取消、重试、旧版不在目录、28 技能滚动及跨筛选全部同步和窄屏按钮。
Web typecheck、定向 ESLint、受影响 Python Ruff 与 git diff --check 通过。
Python 定向 Pyright 与原 HEAD 隔离源码对比均为 152 条既有诊断，无新增诊断。
Alembic 唯一 head 仍为 0202_add_oh_fw_v5_protocol_profile，无迁移。下一切片沿用 OPS-84。
本片完成源码及本地验证，发布验收见 OPS-CAPABILITY-SYNC-RELEASE。


### FIX-SEND-RECOVERY 消息提交确认前的浏览器恢复 — DONE

依赖 FIX-ASK-USER-EVENTS DONE。发送前持久化完整消息快照，输入框立即清空，
正式提交回执确认后清理恢复副本。刷新或请求失败恢复文本、附件、引用和注释，
保留发送后新草稿。原消息重试沿用 submission ID，复用服务端提交防重。
覆盖普通发送、运行中立即发送／调整方向、队列出队与新会话首条消息。
仅调整浏览器恢复与已有 bootstrap 幂等核对，不改 OpenHands 生命周期。

2026-11-06。恢复副本与当前 Composer 草稿共用带宿主／工作区／binding 的本地存储，
清空发送框保留待确认副本，成功回执的正式 event_id 或已持久化容量错误 cursor 才确认
送达。恢复内容和已恢复标记原子保存，多次刷新不会重复追加；请求失败只恢复本次
提交，发送后新写的草稿一同保留。原消息按完整载荷匹配原 submission ID，包含附件、
会话／文件引用、注释及 answered_question，继续复用服务端提交栅栏。结果不确定时
显示核对提示，保留草稿供用户检查历史后决定重试；浏览器不会自动重新发送普通消息。

运行中立即发送、队列调整方向和后台出队复用恢复机制，后台 POST 失败停止自动重发，
重新打开对应会话可恢复。首条消息在 HTTP 前持久化既有 bootstrap 幂等句柄，网络错误／
超时进入有界核对。回执到达及 pagehide／beforeunload 时保存当前草稿，避免延迟保存被
刷新打断。本地恢复写入失败则保留原输入并提示处理存储，取消／明确失败后转回草稿。

验证。新增八项及邻接三项定向 E2E 共 11 项通过，覆盖 idle／running 刷新、重复刷新、
相同提交 ID、完整上下文重试、成功清理与下一条草稿、断网、存储失败、首条消息恢复和
旧 binding 隔离。扩展回归 27 项通过，含九种正式消息身份／传输时序、取消提交四种结果、
运行中立即发送、草稿附件保留及首条消息路由。扩展的 11 项失败全部在修改前 HEAD
62f2029e 的隔离工作树逐项复现，涉及旧 readiness 读取断言、侧边引用 DOM、两宿主的
陈旧窗口／导航返回和新会话目标模式入口，保留为既有问题。

Web typecheck、定向 ESLint（0 errors，保留既有 bootstrap hook 依赖 warning）、
git diff --check 与 CURRENT 唯一性通过；Alembic 唯一 head 为
0202_add_oh_fw_v5_protocol_profile。下一可执行切片沿用 OPS-84。

### OPS-TODAY-20261106 今日提交统一发布验收 — DONE

2026-11-06。用户要求将今日提交统一部署并核对显示版本遗漏。发布前 api、stream-api、
worker、web 的实际镜像 revision 均为 441fe1d4b32d425bfa54912fc60f610adeb01f9e，
缺少后续 Case 与侧边聊天／ask_user 修复。统一发布 commit 为
98c32172193b9d633a42c0d102db078748931548，包含北京时间当日 14 个祖先提交。

platform／web 正式预检及受管最小上下文通过。平台归档 SHA-256 为
400f09c351985116b01c0da57090446b44c65c759e6e5a354dc1484d7025e6a2，Web 归档为
4b7648790265ad4069c41ed5720b17caf892e68be2a293070851453f6ee088d2。linux/amd64
平台镜像为 sha256:077293c8550b230e82e6aac045eb2e400bcf71fcca91ba9bd310ac992a768e6f，
Web 镜像为 sha256:bea5cd238409ca67335f0485aefaca4832de8880869120173f320c979f612cf9。
迁移退出码 0，数据库 head 为 0202_add_oh_fw_v5_protocol_profile。四个服务实际 revision
全部一致且 healthy，api／stream-api 的 health 与 readiness 通过。今天涉及的 16 个
平台源码文件在 api／stream-api／worker 三个容器内均逐文件 SHA-256 匹配发布提交。

公开 HTML／JS／CSS 共 127 个文件 SHA-256 与 Web 镜像一致。全新浏览器首页、Agent
深层路由、定时任务页与根登录页均返回 200，JavaScript 错误和错误根 API 请求为 0。
实际发布静态资源配合隔离 API 夹具复测提问卡片及侧边聊天 11 项通过；原报错会话的
pending-question 只读请求成功且 pending=false。Case 协调提示与运行端口本地 5 项通过。

本次相对已部署提交的 source lock 与 Provider 代码一致。实际 Agent Runtime 四包
1.58.2、server_info／provenance commit 805bb3fe0a57cdc3e383e26019fa216a6892e608
及归档哈希与本次 source lock 匹配。43 个非目标容器的镜像与启动时间、服务器配置
哈希核对通过。platform／web 均完成 remote-release-finish，保留三份成功上下文、
24 小时内受管上下文及受管回滚镜像；收尾后再次验证服务版本、源码哈希与健康通过。

### FIX-ASK-USER-EVENTS 待回答问题事件触发与长历史分页 — DONE

2026-11-06。依赖 FIX-SIDEBAR-LATEST DONE。pending-question 从正式 HEAD 开始复用
倒序事件窗口，沿 parent_id 跨页寻找最近 ask_user 或用户答复，找到后立即停止；共享
8 秒读取期限与最多 8 页预算，保留事件身份、缺失锚点和循环检测。返回当前正式 HEAD
作为 cursor，避免只读取最早 100 条历史后误报当前叶子缺失。

Web 以最近未回答的正式 ask_user 事件 ID 触发并缓存卡片读取，普通工具／回复事件不
触发查询。首次恢复等待输入但当前事件窗口缺少问题时允许一次读取；正式用户答复
清除卡片，新 ask_user 使用新查询身份。活动列表后台探针仅检查原生
waiting_for_user_input，会话完成／空闲等状态不再逐条查询问题历史。

验证。定向后端 10 项通过，覆盖最新问题、跨页问题、已回答、非活动分支、空会话、删除、
循环、页数／期限及后台探针门控；邻接事件分页／确认回归共 18 项通过。提问卡片 E2E
10 项通过，普通运行推进 35 秒及新事件后问题查询数为 0，同一问题查询一次，正式答复
关闭、新问题重新读取，等待恢复与跳过／重开通过。Web typecheck、修改源文件 Ruff、
diff 检查通过；ESLint 保留既有 bootstrap 依赖 warning。扩展 OpenHands 适配器测试
275 项通过、2 项超时；用提交前源码执行相同范围确认该两项失败原已存在（266 通过、
2 失败）。测试文件既有行长告警保留。Alembic 唯一 head 为
0202_add_oh_fw_v5_protocol_profile，当前 NONE，下一可执行切片沿用 OPS-84。

### FIX-SIDEBAR-LATEST 侧边聊天最新能力继承与恢复查询收敛 — DONE

2026-11-06。按本次用户要求，临时侧边聊天按主会话当前能力的类型和名称，解析当前用户
可见的最新 PUBLISHED 版本并冻结到新 binding。解析不依赖旧版本记录仍存在，缺少可用
版本时保留能力名称并返回明确错误。平台内置历史 MCP 继续由引用生命周期装配。

恢复查询仅依赖宿主工作区、主 binding 和已恢复的临时 binding 标识，草稿文本、附件和
发送失败恢复不再重复触发 GET sidebar。该读取用于找回一小时 TTL 内的临时聊天。
整会话引用继续只提供元数据与受限 MCP 授权，Agent 按需读取历史；pending-question 是
主会话 ask_user 卡片的独立读取，其长历史分页 502 已定位，待独立切片修复。

验证。真实隔离 PostgreSQL 下三种旧能力状态（PUBLISHED、RETIRED、记录缺失）均通过
创建入口验证，检查最新版本冻结与主会话历史引用授权。侧边聊天隔离／连续输入不增加
恢复请求及定时文件中侧栏草稿用例共两项 E2E 通过。Web typecheck、修改源文件 Ruff、
diff 检查通过；测试文件原有六处行长告警保留。Alembic 唯一 head 为
0202_add_oh_fw_v5_protocol_profile。下一可执行切片沿用 OPS-84。

### OPS-MERGED-RELEASE-20261106 远程增量合并与服务器发布 — DONE

2026-11-06。按用户授权合并 origin/feat/refactor 的四项增量，远程锚点 9a6a7efd，
本地锚点 2686f237。ConversationSurface 的冲突同时保留历史编辑权限门控、模型变更
分隔与子会话引用，加入 240px 自适应编辑框及运行中从已完成历史回复分叉的入口。
Case 未提交工作树改动另行保护，发布输入仅为本次已提交合并版本。

合并检查。Web typecheck、历史编辑与 Markdown 两项浏览器测试、八项 Runtime
分叉定向测试及 diff 检查通过。Alembic 唯一 head 为 0202_add_oh_fw_v5_protocol_profile。
受影响 Python 源码 Ruff 通过，test_openhands.py 保留三处既有 E501；新增分叉用例
不涉及这些行。正式 runtime／platform／web 预检通过。

发布验收。用户明确选择 441fe1d4b32d425bfa54912fc60f610adeb01f9e，构建输入固定
为该提交的归档。构建期间另一发布将平台与 Web 推进至 700e25d4，待其完成后按用户
选择切回 441fe1d4，并保留 700e25d4 的平台／Web 回滚镜像。迁移退出码为 0，
生产 Alembic head 为 0202_add_oh_fw_v5_protocol_profile。api、stream-api、worker、
runtime-provider 和 web 均核对为本次提交的 linux/amd64 镜像且 healthy。
平台镜像为 sha256:178c3024b605baf6e7e35145e37b31bdf3b6999ca69c378c7ed64158e582a122，
Web 镜像为 sha256:9178a25c84c390a7a9c4cb01905a443a0558cb7958eea994f3079860b1a399ce。

Runtime 镜像从同一提交的最小输入在本机构建 linux/amd64，经契约、安全与浏览器工具
检查后传输，并在服务器复核层、配置、provenance 和契约。构建镜像为
sha256:f2bf95fd314a53e942fb5d019159cc6c7891d7fb5959a97589cce0cbdc05deb1。
正式 replacement 完成，Agent Workspace generation 为 61、ACTIVE 且可写。
该工作区的 V5 parent manifest 冻结镜像为
sha256:7ed73c052537ba2f40c847e5f936bc37bcf86d2a7ab080e25cf7109f2f244c02，
新 generation 按正式冻结契约使用此镜像，新构建镜像已用于后续分配的受管 tag。
实际运行镜像四包均为 1.58.2，server_info 与 provenance 的源码提交均为
805bb3fe0a57cdc3e383e26019fa216a6892e608，归档校验值为
eaf4322c182d2ea80202840b43834cb72697371e479eca91aaf03dc458adb208，符合本次 source lock。
实际运行容器契约检查通过。原生状态备份在服务器内完成并校验，369 个原生会话的
恢复核对覆盖原 conversation ID 集合、两个正式事件 ID／内容哈希和全部持久挂载。

公开前缀首页、Agent 深层路由与定时任务页在全新浏览器上下文返回 200，
JavaScript 错误和错误根路径 API 请求均为 0，根登录页返回 200。四份公开静态资源
SHA-256 与服务器镜像一致。通过线上静态资源及隔离 API 夹具复测历史消息编辑与
完整 Markdown 展示，两项通过。Compose／环境配置哈希核对通过，41 个非目标容器
的镜像与启动时间核对通过。平台／Web 均完成 remote-release-finish 并记录 succeeded，
按受管策略保留三份成功上下文、24 小时内上下文及回滚镜像。Case 暂存的七个文件
与 700e25d4 提交内容逐一相符，任务专用保护 stash 已移除。

### FIX-MERGE-REGRESSIONS 历史编辑恢复与合并遗漏复核 — DONE

2026-11-06。依赖 FR-734 DONE。按用户要求复核合并提交 829afbb8 的两个父版本、
冲突解决差异及当前实现，恢复所有已渲染用户消息的编辑入口。保留 onRewrite 宿主
权限门控，沿用正式消息重写、附件引用和旧分支迟到事件处理。

同一合并遗漏了 Runtime source-build 依赖组、构建工具锁文件元数据和既有依赖约束，
导致 Dockerfile 的 frozen sync 在安装前拒绝缺失依赖组；恢复两侧构建配置的一致性。
定时会话 E2E 文件被追加了 70 个重复用例、重复辅助声明及一项已有新版本替代的
旧 Git 身份编辑用例，导致整份测试无法解析；保留前半部更新后的用例和独有子会话
路由覆盖，移除追加副本。更新所选回归用例的用户可配置能力接口夹具、内置 MCP
隔离、已同步认证计数、跨平台光标定位和松手后吸附的拖拽断言。

复核范围含冲突解决涉及的 38 个文件，以及两侧 Python 入口删除、前端会话事件
缓存／文件链接提取、配置与 Runtime 来源差异。后台父子清理进度已有任务投影承接；
侧边聊天创建前乐观消息的合并遗漏已在 FR-729 修复。

验证。历史编辑用例先复现 2 个编辑按钮实际仅 1 个，再恢复通过，并增加实际点击更早
消息的入口验证。38 项不同浏览器用例通过，其中定时／配置／工具／子路由 23 项、
侧边聊天／文件预览／未读／后台删除 14 项、历史编辑 1 项。定时文件已可正常发现
163 项用例；首轮 6 项旧夹具／断言失败，更新后其中 4 项通过，剩余工具恢复入口和
旧认证计数文案两项再次修正后通过。没有将旧断言对应的设计变更认定为产品回退。

Runtime 修复前实际 frozen sync dry-run 报 source-build 未定义，补全项目与 lock
metadata 后通过；离线 lock check、定向架构测试 1 项和 Ruff 通过。Web typecheck、
production build、定向 ESLint（0 error）与 diff 检查通过，保留既有 Fast Refresh
两项 warning 及构建大 chunk 提示。Alembic 唯一 head 为 0202_add_oh_fw_v5_protocol_profile，
CURRENT 唯一性通过。Runtime 验收范围为依赖同步 dry-run 与静态构建契约，实际镜像
重建及线上发布验收待另行执行；下一可执行切片沿用 OPS-84。

### FR-734 子会话能力注册与上下文统计 — DONE

2026-11-06。子会话复用主会话能力配置，从当前用户有权访问的仓库追加 SKILL／MCP／PLUGIN，
支持 Skill 升级、MCP 检测与部分成功后的重试。Context／Agent／Hook 保持创建时冻结。
两宿主共用直属子会话授权入口，继承原生 Marketplace，以子 binding 命名空间隔离物化包。
同一子会话注册串行执行，共享市场清单加锁合并，Runtime I/O 不占用 DB 连接。
MCP 认证通过原生 Secret Registry 或请求传递，检测认证不进入物化文件。
子发送框复用主会话 Token／活动 View 事件指示器，独立读取子 `/context`，支持压缩后下降、
未知状态与标签隔离；窄侧栏同时显示两项统计。

验证。后台共 185 项用例通过，其中全量回归 181 项通过，1 项测试数据库清理超时后复测通过，
另通过并发 Marketplace 与两个普通会话原生加载入口用例。前端 32 项用例通过，其中 4 项
页面打开超时后单独复测通过。Web typecheck、production build、定向 ESLint、Python Ruff／
格式检查通过，新增应用模块／路由／HTTP 调度的定向 Pyright 无诊断。共享 workspace.py
既有 17 项类型诊断、主工作台既有 Hook 依赖警告和 CSS／chunk 构建提示保留。
原生加载由模拟 Runtime 验证，SDK 正式加载契约按固定 baseline 源码核对。
2026-11-06 发布完成。代码 commit `118e57253bcb31d751832251532f31badaf470d6`，
Platform＋Web 从相同 commit 的受管最小上下文构建并发布，包含此前 FR-733 配置与认证展示修正。
平台镜像 `sha256:50e4b7f0cac6b5512ba5633134447069f1663cb74c6e7d27afead68d8b9f1616`，
Web 镜像 `sha256:4163e05c62e9e91f47df1b244989c0cf483c5f77602b55787099988920c0475c`，
均核对 linux/amd64 与 OCI revision。正式迁移退出码 0，API／stream-api／Worker／Web
健康及版本核对通过，两个新增能力入口在 API 与 stream-api 镜像中均已确认。
线上构建产物的 8 项浏览器回归通过，覆盖两宿主的能力追加／Skill 升级、认证配置、all
筛选与子上下文统计；这些用例使用隔离 API 夹具，原生动态加载仍由模拟 Runtime 验证。
另完成真实公开登录页、Agent 深层路由、根应用、API 前缀与未登录认证拦截验证，以及 6 项
公开静态资源 SHA-256 核验。页面无 JavaScript 错误，截图已检查。服务器配置哈希和 43 个
非目标容器的 image／StartedAt 核对一致；回滚镜像及服务日志已保留。
Platform 与 Web 的正式 remote-release-finish 均通过，按既定保留规则完成受管发布资产收尾。

### FR-733 父子配置 all 一致与认证继承展示 — DONE

2026-11-06。修复普通会话 all 隐藏已装配 Context／Agent／Hook、子会话 all 却
展示它们的筛选差异，按实际绑定显示全部已装配类型，冻结项保持只读。
子认证读取正式原生 ConversationInfo.secret_registry.secret_sources，以完整变量
集合核对平台认证，返回安全的 inherited_from_binding_id 供界面展示“已继承”。
既有子会话没有版本记录时不推断 CURRENT，不复制父当前版本或解密比较秘密，
仅显式同步成功后记录当前版本并显示“已同步”。原生缺少变量或凭据仅部分存在时
继续显示未记录／新增。该修正兼容既有子会话，无迁移或 SDK／协议来源变更。

验证。两宿主与 V4／V5 的认证定向测试 8 passed，覆盖继承变量、部分／缺失变量、
脱敏、无虚假版本记录及同步后 CURRENT。四项浏览器用例通过，覆盖父 all／只看
已选／类型切换以及两宿主子继承状态、同步、换模和确认入口。前端首轮新增父
配置夹具误拦截文档路由，已限制为 API 路径后四项复测通过。Web typecheck、
production build、定向 ESLint、Python Ruff／格式及 diff 检查通过，保留既有
构建 chunk 提示与 LDAP 依赖弃用告警。截图核验通过，尚未部署。

子会话新增能力仍为首版只读边界，已向用户询问允许范围，后续接入待范围选择，
本片不将该新增入口记为完成。

### FR-731 子会话预览、详情标签与全屏交互 — DONE

依赖 FR-730 DONE。按最新交互要求，悬浮卡只预览前两项，超过两项通过“查看全部”
进入右侧唯一子会话详情标签，详情复用来源列表样式，不在卡内分页。子会话图标改为
双对话气泡，并保留运行、异常和未读投影。子标签支持双击、全屏按钮与拖动展开，
从全屏详情打开具体子会话继续保持全屏；切到父标签时子视图退出前台交互。
验证两宿主的预览、完整列表、目标打开、草稿／历史及配置 Escape 优先级。

完成（2026-11-05）。悬浮卡预览前两项并按来源样式提供“查看全部”，完整列表进入
父 scope 内唯一详情标签，行点击打开真实子会话。图标采用双对话气泡与淡紫色背景，
继续显示正式活动与未读。移除子标签双击、顶部按钮和拖动展开的全屏限制，并保留
全屏中从详情打开子会话的布局。子视图前台激活、快捷键与活动选择同步排除父全屏
标签；Escape 尊重弹窗已消费事件。冻结协议、执行逻辑和后台接口不在此片范围。

验证。子会话浏览器首轮 24 passed／2 failed，失败为旧图标断言；修正断言及详情
打开后显式恢复悬浮卡的测试操作，四项预览／详情／全屏用例复测全部通过，26 项
不同子会话用例完成验证。普通工具双击全屏、全屏布局与来源摘要三项定向回归通过，
沿用 FR-730 的 AST 临时提取方式绕过原 schedules spec 重复声明。Web typecheck、
production build、定向 ESLint（0 error）及 diff 检查通过；保留既有 bootstrap
Hook 依赖警告与构建 chunk 提示。两宿主 1024／1440 预览、完整详情与子全屏截图
核验通过。本片 Web 已按下述记录完成发布。

#### FR-731 与侧边聊天图标 Web 发布验收

2026-11-06。发布 `789e21a71dd99adca516a3d52ea7e3ceb78943bd`，包含 FR-731
及侧边聊天入口、标签和选中文本菜单的加号气泡图标。正式 Web 预检、最小上下文
准备与 linux/amd64 镜像构建通过，源码归档 SHA-256 为
`cdd6f542cb293767cc3c41fd974fd9a22dcc0ee267447fbcb2758e2cd7af74f3`，
运行 Web 镜像为
`sha256:6f51d017b5e818893eba25a93062d5bec81a6848c50b10245715d2d3740003e1`。

旧镜像回滚标签和服务日志保留，仅重建 Web。实际 revision、架构、HTTP 入口、
API／stream-api 健康与 readiness 通过。两项公网 HTML 和六项入口／工作台资源
SHA-256 与运行镜像一致，包含完整子会话列表及 MessageCirclePlus／MessagesSquare
图标，卡内分页样式已移除。服务器配置及其余 37 个容器镜像／启动时间核验通过。

服务器网络中的全新 Chromium 验证平台登录页、Agent 深层路由及根登录页通过，
根路径 API 请求和 JavaScript 错误为 0。线上静态资源配合隔离 API 夹具的五项
浏览器用例全部通过，覆盖两宿主的两项预览／完整详情、子标签全屏／草稿／历史／
配置 Escape 与侧边聊天入口／标签图标。本地首轮验收因临时 SSH 通道结束而连接
失败，保留通道后重跑通过；临时浏览器和通道均已关闭。

remote-release-finish 成功，无过期上下文候选；按受管规则回收一个过期 Web 回滚
标签并保留最新回滚镜像。收尾后实际版本、平台健康、服务器配置及其余 37 个容器
复核通过。本记录仅覆盖 Web 发布，FR-732 后台发布状态仍见其自身记录。

### FR-732 移除 FlowWeave 子会话调用指导注入 — DONE

依赖 FR-730 DONE。用户要求删除与 OpenHands 工具描述重复的 FlowWeave 提示词。
父能力装配不再追加 CHILD_USAGE_GUIDANCE，传入 AgentContext 完整保留；调用指导
由 OpenHands 工具自身描述提供。历史 V3／V4／V5 Manifest 的 usage_guidance 仅为
冻结摘要兼容而保留，不再从该入口进入模型系统上下文。已有 OpenHands 会话的
持久化上下文沿用其原生命周期，新创建会话在本次代码发布后使用新装配逻辑。

验证（2026-11-05）。两宿主、三种协议、空／非空原有系统后缀及父能力冻结／授权
定向测试 32 passed，Ruff 检查与格式检查通过；三种 Manifest 的完整内容及 digest
与修改前逐项一致。唯一 Alembic head 为 0202_add_oh_fw_v5_protocol_profile。
本片源码、测试和验收记录独立提交，后台仍待部署。并行 FR-731 的 Web 范围
发布不代表本片后台已经发布。

### FR-730 子会话悬浮卡列表与共享配置弹窗 — DONE

依赖 FR-729 DONE。子会话直接在悬浮卡中按来源列表样式展示，标题与状态同列，
每页两项并提供卡片内分页；随悬浮卡显隐与宽度缩放，不引入滚动或额外列表弹窗。
子会话配置复用正式会话配置弹窗，冻结能力只读，认证同步只调用当前子会话入口。
核对父模型当前 Task／子会话指导，保留已冻结工具和 Runtime 协议。
验收覆盖两宿主的标签、列表、长标题、配置、关闭、认证和普通配置回归。

完成（2026-11-05）。移除子列表浮层，卡片内展示标题、状态与未读，按两项分页，
支持长标题截断及显隐后页码保留。抽出既有 CapabilityManager 和宿主上下文供主／子
共用，原导出入口保持兼容。子配置仅显示冻结能力，支持能力搜索／类型筛选；认证
沿用现有自定义复选交互，按 parent＋child 隔离读取与同步，已同步项锁定，运行中
禁止同步。只对冻结能力 ID 补充目录展示信息，不展示新增能力或最新 Skill 升级。

验证。子会话定向浏览器 23 passed，补充目录含最新／无关能力后的两宿主配置复测
2 passed；覆盖列表分页、长标题、卡片显隐、独立标签／草稿、认证／换模／确认、
Escape／外部关闭及删除恢复。普通／定时会话的共享配置与来源定向回归 6 项通过，
含认证全选、列表／footer 几何、能力／认证行样式及配置保存。原 schedules spec 有
已提交的重复顶层声明，直接运行解析失败；上述 6 项由 TypeScript AST 提取到
.tmp/fr730 后运行，修正临时夹具的 user-configurable-capabilities 路由、已同步项
统计及创建草稿能力弹窗的认证入口，原测试文件保持原状。临时首轮 2 passed／
4 failed，适配后 5 passed，最后一项布局复测 1 passed，未记为原文件全量通过。

Web typecheck、production build、定向 ESLint（0 error）与 diff 检查通过；原
Workbench 的 bootstrap Hook 依赖警告及构建大 chunk 提示仍存在。1024／1440 卡片
及两宿主配置截图核验通过。唯一 Alembic head 为 0202_add_oh_fw_v5_protocol_profile，
CURRENT 唯一性与 FR-729 依赖核对通过。本片只含 Web 与必要设计／进度文档，
已完成下述 Web 发布；后续任务仍按原 OPS-84 记录执行。

#### FR-730 Web 发布验收

2026-11-05。发布代码 `d7fccf0fb5b61286de22c956bd502c5f9750f525`，通过正式 Web
预检及 commit-bound 最小上下文构建。源码归档 SHA-256 为
`2d3528a5a6db6c5ffe891ae21c7e60d2330d42b1a71dc88b61724be37d202b66`，
linux/amd64 Web 镜像为
`sha256:d5e87c62114f14cda5d828b88c8211e3c3ff25a4487feb95d4bbdb22d04908f0`。

更新前保留旧 Web 镜像回滚标签及服务日志，仅重建 Web；revision、架构、容器
HTTP 入口和 API／stream-api 健康／readiness 通过。服务器配置哈希及其余 37 个
运行容器的镜像／启动时间核验通过。公网首页、Agent 深层路由为 200，未认证 API
为 401，根应用正常；两项 HTML 及六项入口／工作台静态资源 SHA-256 与运行镜像
一致，实际资源包含卡内子列表和共享配置弹窗。

本机直连公网入口返回 502，服务器网络访问同一入口正常；改用通过服务器网络的
全新 Chromium 完成平台登录页、Agent 深层路由、根登录页及部署前缀检查，根路径
API 请求和 JavaScript 错误均为 0。实际线上静态资源配合隔离 API 夹具完成三项
浏览器验收，覆盖卡片分页／长标题／显隐与两宿主冻结能力、认证同步、配置关闭；
3 passed。该交互验收使用夹具，未改写真实用户会话。临时浏览器及网络通道已关闭。

remote-release-finish 成功，按受管规则回收三份过期上下文和一个过期 Web 回滚
标签，保留最近三份成功上下文、24 小时内及被引用资产和最新回滚镜像。收尾后
再次核验实际 Web 版本、平台健康、服务器配置及 37 个其他容器通过。

### FR-729 feat 集成与当前分支发布 — DONE

依赖 FR-717、FR-728 DONE。用户明确授权将 feat/refactor 的已提交内容及远端新增提交
合入 codex/child-conversations，并从当前分支发布。feat 工作树未提交的 Case 改动不在范围内。

集成保留双方会话功能，合并两条 Alembic 图，新增 OH_FW_V5 明确绑定已部署的
805bb3fe0a57cdc3e383e26019fa216a6892e608 及其归档。V3/V4 来源与已冻结父能力保持。
后台批量删除等待父子清理任务完成；有父子会话的工作区先通过会话删除入口完成清理，
之后才能删除工作区目录。发布使用当前分支已提交版本，复用已验证 Runtime，配置新会话
子能力入口并完成服务健康、版本、路由与实际子会话验收。

实现与发布准备（2026-11-05）。本地 feat 合并提交 829afbb8，远端增量
58b591d2 合并提交 294fd6a7。新增 0201 merge 与 0202 V5 allow-list 迁移。
139 项旧子契约、12 项新增协议／迁移／发布保留验证通过。后台首轮 568 passed，
定向修正后 25 passed，V5 扩展矩阵另有 232 passed，失败项已在定向复测收口。
子会话浏览器 21 passed 加最后两项复测 2 passed。固定 805bb 源码两宿主真实 HTTP
测试 2 passed。线上现有镜像执行本次 contract_check.py 通过，四包与源码身份吻合。
Web typecheck 和生产构建通过，受影响 Python Ruff 通过。

扩展检查未全通过。普通会话／架构全量检查 170 passed、112 failed，包含缺少
Node Attempt 的旧 locator 调用、直接应用测试缺少用户上下文和历史架构规则。Python
全量严格类型检查也未通过。它们未计为本次通过门禁，原始结果位于忽略的本地验证目录。
浏览器宽范围首轮 95 passed，失败中的旧文案、右键菜单、门户弹层和虚拟列表用例已按
现行界面调整。宽范围定向续跑仍有 13 failed、2 passed，未计为通过。
临时侧边聊天的创建前乐观消息在合并后漏显，已恢复并通过取消／即时与延迟 hydration／
隐藏保留四项验证。子会话的最终定向结果为 23 项全部通过。

发布完成。代码 commit 309aa05ae1596256a67f20dcc27f2a79a9fb647e，API／stream-api／Worker
镜像 sha256:98ea2960cd07299a6b2ef31fe4b8dbd4e6f29c8851bcbf4b59fa6e4dff004cf0，
Web 镜像 sha256:b269ad5857b333eb7266688181a085e1380ca1216a58ce6a89a92f463cae34d7。
四服务 revision 与 linux/amd64 校验、health/readiness 和数据库 0202 head 通过。
Runtime Provider 代码相对线上版本无差异，本次按 platform／web 范围发布。Agent Workspace
继续使用已验证的 805bb 源码镜像，历史 1.54 FlowRun 按原冻结版本运行。

服务端为配置创建权限保持的备份后，仅补充三服务的子入口与新普通会话 OH_FW_V5 配置。
使用当前 CLI 已登录用户和线上 gpt-5.6-luna，经正式平台接口创建验收父会话、由模型
原生创建一子、list/read/wait 取回正式子回复，父 FinishAction 含验收标记。用户随后向同一
子会话续聊并取得正式 MESSAGE。仅本次创建的验收父子由正式 family 删除任务清理完成，
两端读取均为 404。公网深层路由与登录页、部署前缀、JavaScript 无错误验证通过。
两个发布范围均完成 remote-release-finish，保留每范围最近三份成功上下文及引用资产。

feat/refactor 本地指针仍为 d3262537，远端增量固定 58b591d2。所有集成修复提交位于
codex/child-conversations，未提交的 Case 工作树改动未纳入发布。

### FR-702 原生子会话产品与接入契约冻结 — DONE

依赖：FR-701 DONE。按用户确认在独立工作树开展子会话接入；Git Worktree 产品能力取消。
冻结两宿主 shared 原生子会话、悬浮卡入口、每个子会话按标题独立右侧标签、用户续聊、
父 Agent 正式交互、绑定级凭据、关闭保留、未读与删除恢复契约；将上游全量合入和后续
实现拆成独立切片，不以设计完成声称功能已上线，不部署。

完成（2026-10-26）：创建并附加独立工作树，分支 `codex/child-conversations`。
新增 `docs/agent-child-conversations-design.md`，并同步架构设计第 18 节；明确一律 shared、
普通入口隐藏、每子一个标题标签、续聊／父工具、正式身份、预留后运行、重签绑定级凭据、
关闭保留、父删除及 replacement。原生尚缺的幂等／治理接入点与父管理工具单独标明，
不得用现有临时聊天或平台执行器代替。后续 FR-703–FR-717 分别覆盖合并、Runtime、
后台、前台和实际验收，完整上游目标固定为 `ce5716a3c`，本片不执行 SDK merge。

验收：固定目标相对当前上游锚点的 132 个提交、四包 1.58.2 与当前 source lock／baseline
文件树一致性复核通过；设计内链接、16 个新增编号唯一性、依赖存在／无向后循环及
CURRENT 唯一性检查通过。历史重复编号 FR-506／528／553 保持原状，未混入清理。
独立工作树的 Alembic heads 为唯一 `0174_agent_workspace_user_defaults`，
`git diff --check` 通过。仅文档变更，未运行业务测试、镜像构建、迁移实跑或 E2E，
未修改 source lock／数据库／API／Web／SDK，未部署。提交后停止，下一可执行 FR-703。

### FR-703 固定 upstream main 完整合入 SDK baseline — DONE

依赖：FR-702 DONE。以设计固定的 `ce5716a3c0a955a85bb0cc4dcfaa94d5fefcda50`
完整合入 SDK baseline，保留 FlowWeave 扩展和已撤回浏览器改动的历史，逐项处理冲突。
不 cherry-pick 子会话提交，不开放 Worktree 产品功能，不部署。

完成（2026-10-26）：SDK baseline 原 HEAD `2c8025ff1` 完整合入固定 upstream
`ce5716a3c0a955a85bb0cc4dcfaa94d5fefcda50`，产生独立双父 merge commit
`ecf0aec091463fb242b0c5ab59d155c65d96ded8`，四包源码及本地依赖身份为 1.58.2。
五个冲突文件逐块合并：保留后台／生命周期／交互执行器、当前 View 指标、动态凭据
上下文和读取容量测试，同时保留上游标题 prompt、FileUploadResult、正式结束生命周期、
丢失租约元数据保护、事件追加时钟／失败诊断及 condenser 409。原生新 child finalize 与
Goal reload 对账进入既有生命周期执行器，避免重新引入默认线程池饥饿。

验收：13 个核心模块共 550 个不同用例，初次剩余的一项标题 Laminar 测试在修正后台
执行器夹具后定向通过；另有 9 项原生 child 工具测试、13 项真实 TCP 用例通过，共
572 个不同用例。TCP 使用真实 Uvicorn／HTTP／WebSocket 和受控 LLM，覆盖默认后台池
饱和下正式读取、暂停／原 ID 恢复、WebSocket 绑定与正式事件读取及原生 child，不等同真实模型或镜像验收。
新增四项参数化回归验证默认 executor 饱和时 shared 子创建及 reload 可用，live／reloaded
两路径均通过。标题后台夹具和 trace probe 适配了原生 save_meta／后台执行器；暂停夹具
只在 close 屏障内断言禁止 hydration，消除 gate 释放后已恢复请求的合法调度竞态。

1442 个受控跟踪 Python 文件 AST 解析通过，手工冲突／测试适配文件的 pre-commit
格式、Ruff、PEP8、Pyright、动态属性、导入和工具注册检查通过。全量 source diff（排除
上游 `.pr` 证据目录）及相对固定 upstream 的扩展 diff 检查通过；完整上游 diff 的空白
检查仍指出原样引入的 `.pr/intent-ledger.md` 尾空格与 `.pr/intent-runtime-overlay.md`
结尾空行，不修改上游证据文档掩盖告警。相对 upstream 只保留原 20 个扩展路径及一处
必要标题 trace 测试适配，SDK 工作树干净，两个精确 parent 已核对，未推送。

测试临时目录放在本工作树 `.tmp/fr703`，设置 Git discovery ceiling 防止非 Git 场景误识别
外层 FlowWeave 仓库；此前因此产生的三项环境失败不计作产品故障或通过。忽略的 SDK
build 副本影响全局动态属性扫描，验证时只临时移至 `.tmp`，完成后原样恢复，未提交生成物。
FlowWeave source lock／归档／依赖锁仍为原 1.54.0，本片不构建镜像、不运行迁移／Web E2E、
不开放子工具或 Worktree、不部署。Alembic 唯一 head 仍为 0174；后续 FR-704 负责完整
扩展／实际契约回归和来源依赖冻结，不能把本次源码合并当作 Runtime 已升级。

### FR-704 上游合并回归与 Runtime 来源依赖身份 — DONE

依赖：FR-703 DONE。验证全部 FlowWeave 扩展、受影响原生回归和实际可执行契约，
核对 Profile／Settings schema、四包、来源归档及自有 Docker／依赖链；正式冻结身份。

完成（2026-10-26）：固定来源为 `ecf0aec091463fb242b0c5ab59d155c65d96ded8`，
upstream anchor 为 `ce5716a3c0a955a85bb0cc4dcfaa94d5fefcda50`，四包 1.58.2；
归档 SHA-256 为 `5e4a53a2fab54bd3435b7ea29d6c6ea98fc181c3d0f2299cf85a7414a658d927`。
来源锁、provenance、平台身份、插件 resolver 与构建路径同步；旧归档保留。通过正式
fetch_source 校验并解包归档，独立 frozen 环境安装四包后完整可执行 contract 通过。
Profile 4、Settings 9 及退役开关不能重新启用工具的迁移探针通过；平台自有 Profile 2
输入继续由原生迁移，未重写既有能力、Snapshot 或 V1／V2 adapter。

依赖链保留固定 upstream 的安全约束及具名截止时间，新增 first-party 精确截止时间，
第三方七天观察期保持。上传时间核对确认，本次七天内第三方变更仅有固定 upstream
已有的 certifi CA distrust 例外；未添加新的第三方例外。源码构建工具 setuptools 84.0.0／
wheel 0.48.0 纳入同一依赖锁，四包以 --no-build-isolation 安装，避免构建期再解析工具。
uv frozen lock、独立环境 pip check 通过。完整依赖与构建工具发布时间审计在忽略的
`.tmp/fr704/`，正式来源归档进入 vendor，不提交测试缓存或临时环境。

自有 Dockerfile 同步固定 Node 24.22.1、Python 3.13.15、uv 0.13.5、npm 11.21.0，
保留原 OpenSandbox 与 Docker CLI 基础输入；采用固定 upstream 的 pip 26.2.2 vendoring
修复和 Debian 20261021 快照／CA 信任边界。各新增语言／构建基础镜像均锁定 digest。
系统和 Runtime venv 安装同一修复 wheel，移除 Debian 的旧 pip 命令包；新增离线探针
验证 pip urllib3 2.8.0、msgpack 1.2.1、移除 pkg_resources，系统／certifi／pip 三类 CA
均不再信任退役根。自有固定镜像未安装 OpenVSCode，相关 upstream 构建修复由原生 builder
源码保留；未引入 Worktree 或新的默认 Tool。

实际 linux/amd64 验收镜像构建成功，本地 OCI index digest 为
`sha256:d23a80d81fa87ff919a6e17656d283c45b4eeb9d2b8a45cf936ce81dd9ccb5e8`，
平台 manifest 为 `sha256:ede6ff179aef785b8775fb05e1a65ee8a8fd0c21980fd6447ec288908ae4658c`。
镜像内完整 contract、原生 Chromium 可用性和已知安全修复探针通过。随后在不挂载宿主
目录、不发布端口、--network none 的独立容器再次执行契约／安全探针；安装的四包
522 个 Python 文件逐字节匹配归档（Server 98、SDK 313、Tools 97、Workspace 14）。
这属于所列已知修复验收，不替代 FR-717 的完整安全／业务端到端门禁。

验收：SDK 扩展／迁移／中断主套件 1028 passed，原生 child Tool 9 passed，真实
Uvicorn／HTTP／WebSocket 13 passed。镜像内五个原生终端模块 58 passed，含 socket
超长路径、池隔离、旧终端身份、环境脱敏和优先级。测试依赖取固定 SDK uv.lock 的六个
纯 Python wheel 并校验 hash，只在该一次性容器离线安装；安装后再次复核四包源码不变。
补充扩展回归 90 passed／2 failed 的两项 tmux 环境用例已由上述 Linux 套件实际通过，
不把前次失败计作通过；subprocess 环境用例单独重跑亦通过，明确记录测试间干扰。

平台 adapter／contract／plugin 独立套件 271 passed，来源／静态 V1／V2 10 passed；
冻结契约组合 17 passed 与前述重叠，不累加总数。最初从仓库根运行的相对路径失败已在
正式 platform 目录重跑；合并套件中的 container fixture 重置全局 logger，九项日志
测试失败在隔离 adapter 进程后全部通过。未修改实现或断言掩盖该全局测试干扰。

镜像内真实 TCP 读取容量探针完成 50 次请求：最大 0.4842 秒、P95 0.1166 秒，保持
原两秒门槛，覆盖后台线程／七路读取、取消仍占槽、释放后恢复、interrupt、drain／reload
及原事件恢复。128 PID 上限的一次性容器耗尽进程达到 errno 11，释放 60 个测试子进程
后原生终端恢复。原生 server 进程终止／重启保留原 Conversation、五个既有事件及
原 tool-call 身份，产生一个正式恢复事件，重复读取不追加恢复事件。此探针在本机
arm64 → amd64 CPU 模拟下先触及默认 30 秒冷启动预算，新增显式且有界的 1–180 秒
startup 参数并以 180 秒通过；默认仍为 30 秒，HTTP／运行和读取容量阈值未放宽。

受影响 Ruff、AST／TOML、provenance 一致性、平台身份模块 Pyright（零错误）、diff
和任务状态／依赖检查通过。contract 的既存 E402 启动导入边界按原约定独立排除，
未全量格式化探针；新增安全探针 format 通过。Alembic 唯一 head 仍为
`0174_agent_workspace_user_defaults`，无新增迁移；平台定向测试仅使用独立临时数据库。
所有模型响应均为受控夹具，未执行真实 LLM。SDK baseline 未追加代码、未推送或部署；
本地验收使用独立标签，现有 Runtime 镜像／generation 与冻结协议未替换。
当前 NONE，下一可执行切片 FR-705。

### FR-705 原生子创建身份与持久受理原语 — DONE

依赖：FR-704 DONE。原切片同时涉及持久幂等身份、配置物化、运行前治理和首条任务投递，
按可独立验收边界拆分。本片建立 SDK 正式稳定创建身份、请求摘要及原生服务的持久原子
预留／同请求查回，覆盖线程／进程并发、冲突、响应丢失和进程退出后的恢复。不开放新
创建路由、不创建或运行 child；纯身份预留不是已受理执行，也不宣称具备 429／首轮门禁。

完成（2026-10-26）：SDK baseline 独立提交
`c1f092aa71980b327633d931cb6f7db85d063c45`。正式
`ChildConversationCreationIdentity` 以 parent UUID 和受信 creation UUID 为 v1 命名空间
生成稳定 child UUID，并校验序列化身份不可替换 child。`ChildConversationCreationReceipt`
为独立 schema 1，记录三项 UUID、task／title／isolation 的 SHA-256 与 UTC 创建时间，
不保存任务正文、Secret、事件或执行状态。原生 `ChildConversationCreationStore` 使用
有界跨进程 FileLock 和 SDK 原子写入／fsync／rename，返回 receipt＋是否首次预留；
相同意图重试保持回执和时间，改变意图明确冲突。只读查回不创建目录；未知 schema、
截断、非法编码和身份错配均明确拒绝，禁止损坏回执被覆盖或误认为未受理。

验收：新增 21 项定向用例通过；合并既有 parent／child 和 executor isolation 模块后
65 passed（含前述 21 项），覆盖 16 次八线程竞争、三个独立进程竞争、进程提交后在
返回响应前 os._exit、写入前／提交后故障恢复、原回执不可变及损坏拒绝。进程测试经
真实文件锁与持久目录，不用进程内 mock 代替跨进程互斥；模型／原生子会话运行未执行。
四文件逐项及最终 pre-commit 的 Ruff format／lint、PEP8、Pyright、动态属性、导入和
工具注册检查全部通过；staged diff、状态及依赖检查通过，Alembic 唯一 head 仍为
`0174_agent_workspace_user_defaults`。忽略的 SDK build 副本验证时临时移出，提交后原样
恢复，不提交生成物。使用 verify-agent-server 技能核对验证边界；本片没有新增／修改
REST 或 WebSocket，不能把本次存储测试当作新 API、实际 Runtime 镜像或模型验收。

本片未实例化 store 到 ConversationService，未修改原 children 路由／请求／事件，
未启用任何工具或浏览器入口；跨用户／父 Tool 权限继续由 FR-706 负责。FlowWeave source
lock、归档和验收镜像仍固定 FR-704 的 `ecf0aec09`，新扩展须在 FR-709 与其余扩展一起
锁定；本片不构建／部署、不推送，不更改旧 V1／V2 或现有 Runtime。当前 NONE，下一可执行
FR-718；原计划 FR-705 的 429、子准备、首轮治理／投递及 native 创建中崩溃恢复明确保留
为 FR-718 的必验内容，不视为已完成。

### FR-718 原生子准备与运行前治理生命周期 — DONE

依赖：FR-705 DONE。消费正式创建身份，接入 native child 配置物化、准备后查回、治理
放行和首条任务的原子受理。覆盖 429 无执行副作用、并发／未知结果、创建中和首轮投递
阶段崩溃恢复、普通 send／run 不得绕过准备门禁；保留旧 children 默认契约。此片完成后
才进入 launcher 身份和产品集成。必要时继续按可独立验收边界拆分。

实现：SDK baseline 提交 `085a838aff2177bae6256794d591e7bc1ebcdfd4` 新增正式
prepare／查询／release 路由及 shared-only 类型。先经 RunSlot 准入再预留身份，以子
Cipher 整体加密不可变启动计划，覆盖 base_state 已写但 meta 未写的恢复窗口。准备后
不投递消息、不运行、不初始化 Git 或创建 Worktree；普通 send／run／goal／ask／condense
和 live Conversation 访问受门禁保护，只读与凭据配置仍可用。release 再经容量准入后，
按正式稳定 event ID 受理首条任务；并发、取消、响应未知和服务重载均复用原身份。
started 但后台任务尚未真正运行的崩溃窗口，仅在无活动任务、原生 IDLE 且 HEAD 为初始
event ID 时补启动；已完成／暂停／异常或事件已推进时不重跑。删除持久标记身份并清除
加密计划，旧 creation_id 不可复活。旧 immediate children 默认契约保留，fork 不继承
准备门禁，旧元数据不新增空 gate；creation UUID 不代替 launcher 授权。

验收：受影响 SDK／Agent Server 主回归 364 passed；真实 Uvicorn HTTP／WebSocket
受控 LLM 回归 5 passed。覆盖 429 无执行副作用、稳定事件去重与冲突、准备／投递中
失败、并发准备、取消写入围栏、重载／未知响应、已删除身份及调度未启动恢复。
11 个受影响 Python 文件的 Ruff format／lint、PEP8、Pyright、动态属性／导入规则和
Tool 注册 pre-commit 全通过。独立真实 Agent Server 的 F35.prepare 检查通过，含认证
doctor、准备／查回／重试、409 运行门禁、实际进程重启及删除后拒绝重建；在上述已提交
SDK HEAD 上重跑同一 recipe 通过，测试服务已停止且无残留受管进程。真实模型
F35.release 因无 DEEPSEEK_API_KEY 记录 blocked，不能将受控 LLM 回归当作真实模型
验收，后续 FR-717 仍须补齐。feature-map check 通过，三个新路由均已归属并有驱动；
全局 coverage 仍有既存 activity／context 两条未归属路由，不宣称全图通过。

FlowWeave 本片只更新设计和进度，无迁移；唯一 Alembic head 仍为
0174_agent_workspace_user_defaults。source lock／归档／镜像仍固定 `ecf0aec09`，最终
扩展归档与 V3 消费由 FR-709 冻结；未更新包版本、TypeScript 发布客户端 schema 或旧
V1／V2，未接入平台／Web 产品入口，未部署、推送或替换已有 Runtime。当前 NONE，
下一可执行切片 FR-706，提交后停止。

### FR-706 原生子 launcher 调用身份与权限策略 — DONE

依赖：FR-718 DONE。建立可信原生 action／tool-call 关联、直属关系、shared 隔离、
一层深度及并发门禁；Runtime key 不能单独授权任意父 binding。

实现：SDK baseline 提交 `2cf2bd7bdcd7a624d38aca7d5a9082199fbb46f5`。新增正式
`start_governed_child_conversation` Tool，模型只提交 task／title；旧同类工具及无受治理
配置的旧 children／preparation 默认契约保留。原生 Agent 单次执行边界绑定当前
ActionEvent／Conversation，executor 按正式 action ID／tool-call ID 生成稳定 creation，
以独立于 Runtime key 的 Cipher 签发十分钟 scope／generation／Manifest／audience／
任务摘要证明。新增正式 launcher/verify 路由，按父正式配置、原生事件及当前分支祖先
关系复核；无证明、伪造、跨父、generation 变化或废弃分支拒绝。过期 token 只能恢复
已预留身份，不能首次准入；token 沿用 SecretStr、正式 serializer 与脱敏，不回显错误正文。

prepare／release 接收可选 launcher_token；受治理父必须提供，旧请求无新配置时仍兼容。
父生命周期与跨进程非等待锁串行准入，按持久回执与正式状态最多允许三个创建中／活动
子会话，超限 429 不预留新身份，重试复用既有名额；删除未完成不提前释放。受治理子
去掉新旧创建工具并重建独立执行器，服务端同时拒绝孙会话及绕过 immediate／通用 parent
创建入口。release 核对最初受理的调用身份和策略。verifier 只证明原生来源，平台仍须
在 FR-711 按父 binding 解析用户／宿主，校验 active generation、Manifest 和操作权限；
本片不把 Runtime key 或原生验签成功等同于平台授权。

验收：SDK／Agent Server／并行分发／旧 children 受影响主套件 354 passed，含新增八项
原生来源、伪造／任务变化／跨父／generation／废弃分支、准备与释放门禁、深度、并发、
服务重载配额、过期恢复和 Runtime key fallback 拒绝回归。三项真实 Uvicorn HTTP 回归
通过，覆盖带 Runtime 认证的 verifier／prepare／release／旧入口拒绝，以及原准备释放
和旧 fresh-workspace 创建兼容。12 个 Python 文件 pre-commit（Ruff format／lint、PEP8、
Pyright、动态属性、导入及 Tool 注册）通过；diff 检查通过。测试临时目录受 Git ceiling
隔离，避免夹具误认当前仓库为待测工作区。

verify-agent-server 独立进程 F35.launcher recipe 通过，实际认证、prepare／旧入口拒绝、
重启后仍拒绝、无子会话副作用均有证据；在上述已提交 SDK HEAD 上重跑亦通过，测试
服务已停止且无残留受管进程。真实模型原生 launcher 调用
因无 DEEPSEEK_API_KEY 记录 blocked，受控原生 dispatch／HTTP 不能代替真实模型验收，
仍留 FR-717。feature-map check 通过，新增路由已归属且有驱动；全局 coverage 仍有既存
activity／context 两条未归属路由，无重复归属或未驱动新路由。

FlowWeave 仅更新设计与进度，无迁移，Alembic 唯一 head 仍为
0174_agent_workspace_user_defaults。source lock／包／镜像维持 FR-704 的 `ecf0aec09`，
最终扩展冻结与静态 V3 消费由 FR-709 完成。未开放产品入口、未推送、部署或替换现有
Runtime；当前 NONE，下一可执行 FR-707，提交后停止。

### FR-707 原生子 list read wait 工具 — DONE

依赖：FR-706 DONE。实现正式直属子查询、事件／最终结果分页及最多 30 秒的可取消
等待；只认正式身份，不自动唤醒已结束父会话或将截断结果标成完整读取。

实现：SDK baseline 提交 `66ccd2da020d75155169b6938f7aa8a2d65b0278` 新增三个正式
Tool、typed query／响应及 queries/verify、queries 两条正式路由。工具冻结父策略与可信
access_url，按原生 action／tool-call 和所有查询参数签发专用用途 token；验证当前分支、
冻结 scope／generation／Manifest／audience，再校验目标原生 parent、确定性 child ID、
创建回执、受理策略及 shared 目录。子会话移除父查询工具；仅 Runtime key、跨父／跨子
cursor、伪造 token、参数变化或非直属目标均拒绝，异步返回前复核权限与关系。

list 使用 UUID keyset 分页，每页至多 50 条，标题超 256 字符显式标记。read 从正式 HEAD
沿分支从新到旧读取，返回进度身份／工具元数据与正式 assistant 文本；results 只读后者，
不导出系统／用户消息、工具参数／正文或隐藏推理。每页扫描至多 100 个事件、返回 50 条
摘录和 12000 个 Unicode 文本字符；正文用正式 event ID 和字符 offset 续读，页／摘录
分别标记完整性。游标绑定 scope／generation／child／mode／HEAD，HEAD 变化返回 409
要求重读。wait 比较正式状态／HEAD 等 checkpoint，最多 30 秒，超时是正常结果；父
cancellation 关闭 HTTP 请求，断连取消服务端任务，不运行或中断任何父子会话、不取
child run-slot、不激活已关闭子 EventService，不建立平台轮询执行器。

真实原生工具 HTTP 回归暴露父 run lock 的自等待，已修复 queries 与 FR-706 launcher
verifier／准备配置检查：校验读取不可变正式事件与冻结配置，子查询读取原子持久状态，
不等待正在执行的父／子工具持有的 state lock；身份／分支／关系仍在返回前复核。

验收：受影响 SDK／Agent Server／并行分发／旧 children 主回归 360 passed；最终冻结
配置标准化修正后，14 项原生调用与查询回归全部复验通过（已含主套件，不累加）。新增
六项覆盖 Unicode 分段还原、完整性／扫描预算、跨子游标／伪造／未知目标、HEAD 变化、
等待变化／超时／取消、等待中撤销、父取消关闭 HTTP、keyset 翻页和关闭子会话只读。
三项真实 Uvicorn HTTP 回归通过，含受控 LLM 实际调用原生 list 工具，经认证 HTTP 得到
正式 observation 后正常结束，以及既有 launcher 拒绝与 prepare／release 兼容。八个
受影响 Python 文件 pre-commit（Ruff format／lint、PEP8、Pyright、动态属性、导入和
Tool 注册）及 diff 检查通过。

verify-agent-server 独立进程 F35.queries recipe 通过，覆盖两个新路由的无证明拒绝、
30 秒上限校验、实际进程重启后仍拒绝及无子会话副作用；在上述已提交 SDK HEAD 上
重跑亦通过，测试服务已停止且无残留受管进程。真实模型 list／read／wait 因
缺少 DEEPSEEK_API_KEY 记录 blocked，受控 LLM 和拒绝探针不代替真实模型验收，仍由
FR-717 补齐。feature-map check 通过，两个新路由均有归属和驱动；全局 coverage 仍有
既存 activity／context 两条未归属路由，无重复归属或未驱动新路由。

FlowWeave 仅更新设计和进度，无迁移；Alembic 唯一 head 仍为
0174_agent_workspace_user_defaults。source lock／包版本／镜像保持 FR-704 的 `ecf0aec09`，
最终扩展归档及 V3 消费由 FR-709 冻结。未开放平台／Web 入口、未推送、部署或替换
已有 Runtime；当前 NONE，下一可执行 FR-708，提交后停止。

### FR-708 原生子 send interrupt 与输入并发 — DONE

依赖：FR-707 DONE。实现父工具正式投递／中断、来源关联、稳定 invocation 幂等和
原子忙碌门禁；用户与父 Agent 竞争不重复写消息，不建立平台执行／消息队列。

实现：SDK baseline 提交 `3a4f5f1f61082430e8a2ccf8d59e52c9f4eab5dc`。新增正式
send_child_conversation_message／interrupt_child_conversation Tool、typed command／
invocation／响应及 commands/verify、commands 路由；专用 token 绑定正式 action／tool-call、
全部命令参数、父冻结策略和可信 access_url。复用 FR-707 分支／scope／直属身份验证，
子会话不继承两工具；仅 Runtime key、跨父／未知目标、篡改内容均拒绝。平台用户与
active generation 的复核继续由 FR-711 接入，原生验签不单独授予平台操作权限。

受治理 child 用户发送通过原生 events 路由追加 submission_id 和 run=true，返回正式
event_id；父 command UUID 与用户 submission UUID 在 child 内确定稳定输入事件 ID。
普通旧会话请求／响应保持兼容。用户／父 send 与 run／pause／interrupt／condense 共用
原生输入锁，goal 输入路径对受治理 child 明确拒绝；运行中或等待确认等不可写状态返回
409，不排队、不自动 interrupt，不触发 ACP supersede。先准入 RunSlot 再落消息，429
无新消息副作用。重试匹配原正式事件及正文／来源，已执行轮次不再启动；仅当前 HEAD
恰为未启动输入且原生 idle／paused 的恢复窗口可补启动。请求取消仍等写入与调度收口，
保持原生围栏。首条交办和后续父 send 均保留 user role，MessageEvent 的正式可选
parent_instruction 记录父、action／tool-call 及冻结策略，旧事件不新增空字段。

父 interrupt 使用原生中断并先持久写入受 lease 保护的控制回执，只保存命令来源、原目标
input／HEAD 和原生事件身份，不保存正文或形成执行队列。实际 InterruptEvent／同步
fallback PauseEvent 带稳定 ID 和同一来源，线程锁保护待写来源。原生调用返回后，等待
run 收口五秒未完成则 pending=true、同 ID 对账；同步 fallback 沿用原生 cooperative pause，
可先等待当前工具退出，期间保持输入围栏。已完成／效果已落盘的重试仅查回，待完成回执
发现新用户轮次时不再中断，避免迟到请求停止新输入。故障和取消恢复保留原身份。

验收：主套件 369 passed，含新建九项命令回归与既有父子准备／查询／执行／并行分发。
覆盖用户与父输入竞争、容量无副作用、来源及初始任务来源、写后失败、正文冲突、伪造／
跨父／未知目标、正式异步中断、旧中断不影响新轮次、丢失确认、用户重载重试与取消围栏。
真实 Uvicorn HTTP／WebSocket 定向六项通过；新增完整受控 LLM 链路由原生工具生成
launcher 证明并通过正式 prepare／release 创建 child，再验证父 send、用户稳定 ID 重试
和父异步中断，正式事件均核对来源；同服其他五项旧行为回归通过。线程来源保护最终
调整后，九项命令及该真实 HTTP 用例共十项复验通过，已含上述套件，不累加计数。
十八个 Python 文件 pre-commit（Ruff format／lint、PEP8、Pyright、动态属性、导入和
Tool 注册）及 diff 检查通过，未将受控 LLM 记为真实模型成功。

verify-agent-server 的 F35.commands 独立进程 recipe 通过，两个新路由拒绝无正式证明
的 send／interrupt，非法命令形状 422，实际重启后仍拒绝，普通父无新增 child；在上述
已提交 SDK HEAD 上复验亦通过，测试服务已停止且无残留受管进程。真实模型
父指令／中断因缺 DEEPSEEK_API_KEY 记为 blocked，仍由 FR-717 补齐。feature-map check
通过，两个新路由均有归属和驱动；全局 coverage 仍有既存 activity／context 两条未归属
路由，无重复归属或未驱动新路由。

FlowWeave 只更新设计和进度，无数据库迁移，唯一 Alembic head 仍为
0174_agent_workspace_user_defaults。source lock／包版本／镜像仍固定 FR-704 的 `ecf0aec09`，
本片不改 V1／V2、发布客户端 schema 或既有 Runtime；最终扩展归档与 V3 消费由 FR-709
冻结。未开放平台／Web 入口、未部署、推送或替换运行时。当前 NONE，下一可执行 FR-709，
提交后停止。

### FR-709 子会话扩展归档与 V3 冻结兼容 — DONE

依赖：FR-708 DONE。冻结最终 SDK 扩展 commit／归档／digest 与 ToolSet／策略 Manifest，
注册 V3 adapter 和追加式允许值迁移；V1／V2 与旧 Runtime 请求形状保持兼容。

完成（2026-10-27）：最终 SDK 来源固定为
`3a4f5f1f61082430e8a2ccf8d59e52c9f4eab5dc`，四包维持 1.58.2，upstream anchor 不变。
完整 commit 归档 SHA-256 为
`f63ecb0d046c1a6a20e39540c1cb6b37570c105c788916b782bc76c5881b3846`；source lock、
provenance、平台身份、Docker 构建输入与可执行探针同步，旧归档保留。SDK baseline 本片
没有追加源码变更；归档、安装和固定 commit 的 536 个 Python 文件逐字节一致。

新增静态 OH_FW_V3 adapter／契约及 `oh-fw-child-v1` 能力 Manifest，冻结六个父工具、
shared／一层／三个活跃子、正式分页预算、稳定提交、prepare-release 和父使用说明。
能力摘要为 `c50549595d98880f44c2f97edd7fed834c8ebef83ff67aa6f7e4fb9eaf3320a1`。
V3 契约显式要求八个 native method/path，Environment 门禁同时核对 source commit／
archive／四包／Manifest，缺少身份或能力时拒绝。新构建和恢复发布仅在实证来源吻合时
声明能力；选择 V3 的新 Snapshot 冻结同一能力文档，五处 Snapshot 编译入口均传入其
Environment 的冻结 profile。工具编译仅接收宿主授权后的身份与可信 URL，实证可由归档
中的六个正式工厂解析；本片不自动安装父工具，FR-711 负责两宿主接入及绑定凭据。

V3 继承 V2 原生 timeout／Task 边界及既有普通消息 429 恢复路径；独立 child 的原子
submission/send 入口继续留 FR-712。V1／V2 的 adapter、默认 profile、请求形状及
Snapshot 字段不变，未更新已有发布记录、Runtime 镜像／generation 或 SDK 发布 TS schema。
新增 0175 只追加三表允许值；downgrade 锁住三表并禁止 RLS 隐藏检查，逐表发现 V3
即拒绝，不重写历史 profile。唯一 Alembic head 为 0175_add_oh_fw_v3_protocol_profile。

验收：平台 adapter／冻结 contract／V1–V3／来源主套件 268 passed；最终五项 child
contract 与一项真实 PostgreSQL 迁移回归全部通过（其中三项已含主套件，不累加）。
Snapshot／能力定向套件 15 passed（含上述三项）；构建架构定向两项通过。真实 PostgreSQL
临时容器完成全迁移链到 0175；独立迁移回归验证三张表各自含 V3 时阻止回退、旧 V1／V2
行保留、清空测试 V3 后可回退且再次拒绝 V3。离线 upgrade／downgrade SQL 亦通过。
全部操作只在本片临时测试资源，不迁移业务数据库。

扩展 Environment 套件 40 passed／11 failed，修改前 HEAD 同批为 39 passed／11 failed；
多出的通过项是新迁移用例，失败集合完全一致。宿主／replacement／持久化／逐步端口套件
105 passed／18 failed，与修改前 HEAD 同批通过数及失败集合完全一致。既存失败涉及旧
provider／workspace／Settings 夹具、显式身份缺失和列表排序预期，不能称扩展全套通过。
未修改既存失败的断言或业务逻辑掩盖结果。

独立 frozen 依赖环境通过 pip check、正式 fetch_source 归档校验、四包安装及完整可执行
contract（含六个原生 child 工厂、八条路由、shared-only、稳定提交／来源字段），未调用模型。
实际 FlowWeave Tool.params 编译结果经归档的 native resolve_tool 解析，未产生事件／run。
本片没有构建新镜像；完整 Runtime／真实模型／双宿主业务门禁继续由 FR-717 完成。
新增模块 Pyright 零错误，受影响旧模块七项诊断与 HEAD 逐项相同；新增及受影响 Ruff
检查除六条原有长提示词 E501 外通过，源码 AST、diff、来源一致性与状态／依赖核对通过。
所有临时环境／证据在 `.tmp/fr709/`，测试容器由 fixture 清理；未推送、部署、开放产品
入口或替换已有 Runtime。当前 NONE，下一可执行 FR-710；提交后停止。

### FR-710 子会话关联 RLS 与普通入口隔离 — DONE

依赖：FR-709 DONE。新增用户隔离关系和唯一约束，维护强制 RLS 与表清单；两宿主
校验直属身份，普通列表／置顶／活动／搜索及主会话路由不暴露 child 独立入口。

完成（2026-10-27）：新增用户隔离 `agent_child_conversations` 关系与 0176 追加式迁移，
登记 `_USER_ISOLATED_TABLES`、模块及兼容 ORM 导出。仅保存父子 locator、宿主／scope／
Runtime、原生创建调用身份、generation／Manifest 受理审计和创建时间，不保存任务正文、
事件树、执行状态或明文凭据。唯一约束保护 child、多父、creation 和 invocation；强制 RLS
同时提供 USING／WITH CHECK。数据库触发器按稳定顺序锁住两端，复核 owner／宿主／
scope／Runtime／原生 ID／shared 目录及版本，拒绝自关联、孙会话、临时聊天和门禁 sidecar。
关系及绑定身份不可变，子不持有 NodeRun／Attempt；并发 A→B 与 B→C 只能受理一条关系。
回退持锁并禁止 RLS 隐藏，非空关系明确拒绝；不清空关系以掩盖仍存在的子会话。

新增共享直属关系／正式 native 身份比对服务；当前用户、已授权 host context 和正式父子 ID
共同约束读取，trusted tenant bypass 也不能替代显式 owner 校验。`accepted_generation`
仅是原受理审计，后续请求仍须经 active generation fence，FR-711 负责实际原生调用和治理。
普通列表／分页／置顶／排序／管理／活动、搜索扫描与已保存命中均在 SQL 中排除 child。
普通按 binding 访问、创建／bootstrap 幂等重放、fork、历史引用及工作区文件／终端不能
复用 child。工作区及 FlowRun 主路由在校验用户与宿主后返回已授权父 binding；共享 Web
组件只构造当前宿主的父路由并 replace，不打开子标签，迟到响应不能改变新选择。
父删除和记录清理在原生调用前拒绝仍有关系的 binding；逐子可恢复清理继续由 FR-713 接入。

验收：最终父子关系／历史／用户隔离套件 72 passed、2 skipped，其中关系用例使用
真实独立 PostgreSQL，覆盖两宿主、跨用户／宿主／Runtime／目录、ORM trusted bypass、
非特权角色 RLS 读取及越权写拒绝、唯一性、一层并发、绑定漂移、普通入口拒绝、搜索、
原生删除前门禁及实际迁移回退拒绝／清理后回退重升。全迁移链到 0176、离线 upgrade／
downgrade SQL 与唯一 head 检查通过。SQLite 历史夹具仅补建空关系表，不能代替上述 RLS 验收。

扩展旧套件初次 170 passed／102 failed／2 skipped；修改前 HEAD 同批为
171 passed／101 failed／2 skipped。新增失败来自历史锁测试替身的查询假设，已将过滤
合入原 SQL 以保持原锁范围和查询次数，并定向通过。随后按基线精确排除原 101 项既存
失败，171 项此前通过用例全部复验通过、2 skipped；这不是扩展全套通过。既存失败
涉及旧模型／Runtime／Workspace／Settings 夹具和已有授权／排序预期，不在本片修改。

Chromium 四项定向验证通过：Workspace、嵌入式定时会话及 Flow Node 的子主路由回父，
以及迟到子拒绝不跳离用户的新会话；断言无 child hydration／写入或侧边聊天打开。首次
Node 夹具缺少 workspace scope、迟到夹具误拦 HTML 导航，均已修正夹具并复验，不计作
产品故障或原生端到端成功。Web typecheck／受影响 ESLint、新模块及 ORM Pyright（零错误）、
受影响 Ruff／AST、diff 与任务依赖／状态检查通过；旧文件 E501 只保留 HEAD 已有提示词／
文件逻辑长行。本机仅按既有 pnpm lock 补装依赖，锁文件未改。测试证据在 `.tmp/fr710/`，
测试容器／自建角色和本片 Vite 已清理或停止。

未改 SDK／source lock／Runtime 镜像，不调用真实模型，不部署、推送或替换 Runtime。
尚未开放子创建、续聊或浮卡入口；专用入口与完整两宿主／原生验收仍按后续切片执行。
当前 NONE，下一可执行 FR-711；提交后停止。

### FR-711 原生子创建 HTTP 适配与治理核对 — DONE

依赖：FR-710 DONE。原范围跨 Runtime transport、父工具装配／调用鉴权及子准备／凭据／
释放恢复，拆成可独立验收的 FR-711、FR-719、FR-720。本片只实现静态 V3 的正式
launcher verifier、prepare／read／release 和配置核对适配，保留原生幂等／门禁及错误语义；
不注册平台入口、不安装父工具、不预留产品子 binding，不表示两宿主创建已可用。

实现：新增共享 typed request／invocation／receipt／preparation／公开配置 DTO，RuntimePort
和 OpenHands adapter 消费正式 verifier、prepare／read／release 及完整配置读取。仅显式 V3
可用；未声明 profile、旧 V1／V2 和 Mock 在 HTTP 前拒绝。核对正式父／creation／child
身份、原生 UUID5 不变量与 exact task 摘要；只有 reconcile 的真实 404 返回不存在。
明确拒绝状态沿用原生 401／403／404／409／422／429；超时、连接中断、5xx 和不可信写响应
保留结果未知。prepare 不自动 release／run，失败不重试、不新建 UUID；错误不回显 task／
token／响应正文。配置按正式公开 Agent 文档核对，不能把脱敏相等当作凭据治理完成。
原生 verifier 未导出 SDK 的 creation_id property，适配明确不提供猜测字段，后续 FR-720
必须通过正式 native 事实解决受管入口的创建身份来源。

验收：定向 child transport／V3／既有 OpenHands adapter 与 Runtime contract 共 **354 passed**，
包含一项独立原生进程真实 TCP 回归。该进程使用固定 source commit
`3a4f5f1f61082430e8a2ccf8d59e52c9f4eab5dc` 的非 editable 四包 1.58.2，启动前复核归档
SHA-256 及全部 536 个安装 Python 文件一致；实际原生父工具签发证明，完成 verifier、
prepare、同 UUID 重试／查回、公开配置核对、未释放 409、首轮 release／重复 release 与
正式单条用户／assistant 事件验证，shared 目录没有新建 .git。只替换 LLM completion，
不调用真实模型，也没有接通产品 launcher；子进程正常停止，无 Runtime 镜像替换。

受影响 Ruff check／format、diff 与任务状态／依赖核对通过。新增 DTO Pyright 零错误，
base／mock／openhands 三文件与提交前 HEAD 的 47 项既存诊断按文件／消息／规则逐项相同，
零新增；不能宣称整个 legacy 模块严格类型检查全绿。Alembic 唯一 head 保持
`0176_agent_child_conversations`，无迁移；证据位于 `.tmp/fr711/`。
未改 SDK／source lock／Runtime 镜像或 Web，不部署、不推送；两宿主创建、授权、凭据治理
仍由 FR-719／FR-720 完成。当前 NONE，下一可执行 FR-719；提交后停止。

### FR-719 两宿主父能力冻结与 launcher 调用授权 — DONE

依赖：FR-711 DONE。按父 binding 冻结原生工具／使用说明／策略与可信地址，接入两宿主
新建父会话配置和只接受 native invocation 的受管入口；校验用户、宿主、active generation、
Manifest／audience 和版本。不升级 V1／V2 或既有会话；未知源码／旧 Runtime 拒绝。

实现：0177 为 binding 追加可空 `child_parent_manifest_json`，历史 NULL 不回填。
新 PROVISIONING 父绑定冻结 source／archive、能力 Manifest、Runtime Manifest／摘要、
image digest、用户／宿主／scope／父 UUID、Runtime Session／generation 和三个可信目标 URL；
复用 binding 用户隔离和 RLS。数据库 trigger 禁止旧 ACTIVE 记录升级、冻结内容或其身份
漂移；保留标题／未读／lifecycle 更新，存在冻结记录时拒绝 downgrade。

Agent Workspace 默认仍为 V1，仅显式 `AGENT_WORKSPACE_RUNTIME_PROTOCOL_PROFILE=OH_FW_V3`
的新父会话装配能力；实际创建通过固定来源／版本／路由契约握手，旧镜像不能凭配置获得能力。
FlowRun 使用冻结 Environment profile 与 Snapshot 摘要，覆盖手动创建、bootstrap 和自动启动
Worker；Worker 校验 lease 后提交冻结配置，再释放事务并调用 native start。六个原生父工具
通过正式 `tool_module_qualnames` 加载，模型只有 native 工具定义允许的参数；使用说明来自
固定能力版本。临时 sidebar 显式关闭装配，gate-sidecar／child 不得成为父。

新增精确 UUID 的受管 `/api/v1/agent-child-launchers/{owner}/{binding}/start`，仅此入口独立于
浏览器 cookie 登录；必须核对当前资源派生的 Runtime key、仍有权限的活动用户、ACTIVE 普通
父 binding、宿主／目录／generation／镜像，FlowRun 还核对未取消 Attempt、未终结 Run、原
Snapshot 与 V3 connection。短 DB 授权 → 不持有 DB Session 的正式 native verifier → 新 DB
复核，再比对全部 policy 和精确 audience；原生 key 本身、自填 claim 或 cookie 都不能授权。
错误与请求格式拒绝不回显 task／token，256 KiB 上限，用户停用／权限撤销／删除／替换
发生在验证期间也拒绝。配置入口通过显式可信基址生成，不从 Host／模型／public URL 猜测。
本地 env example 与 Compose 只增加默认关闭的配置传递，未操作任何远端配置。

边界：授权成功仍返回明确 `AGENT_CHILD_CREATION_NOT_ENABLED`，不伪造回执或调用 prepare／
release；实际创建／凭据／恢复留给 FR-720，queries／commands 平台入口留给 FR-712。
新 V3 父能力会话的 fork 和需要换 native ID 的旧恢复旁路明确拒绝，避免 native fork 复制
原父 UUID 的 resolved policy；旧普通会话不受影响。replacement 后旧 generation 不能自动
获得新授权，正式重绑定／继承需要后续单独实现，不能改写不可变 Manifest 绕过门禁。

验收：两宿主授权／关联／历史主套件 **162 passed、2 skipped**，含真实 PostgreSQL 全迁移
upgrade、0177 downgrade 非空拒绝与空表回退重升、旧 binding 保持 NULL、原生证明字段
错配、root／其他 key／cookie 拒绝、权限／generation／Snapshot 漂移、冻结触发器和两项真实
TCP 探针。两项探针使用同一固定 source commit `3a4f5f1f61082430e8a2ccf8d59e52c9f4eab5dc`
独立安装的四包 1.58.2，每次复核归档 SHA-256 及全部 536 个 Python 源码一致；真实 native
父工具／ActionEvent → 实际平台 HTTP → native verifier → 平台复核 → 显式创建门禁。
completion 为受控 LLM，容器挂载与 FlowRun 物理连接由夹具提供，不当作实际 Runtime 镜像
或真实模型全链路验收。进程正常退出，无遗留监听。

适配器／V3／旧协议定向回归 **359 passed**。补充 Worker 持久化与无持有事务检查通过；
其两项定向运行含一项已在主套件的迁移用例，新增一个不同 Worker 用例，不重复累计。
旧 Workspace 四项相关用例为 1 passed／3 failed，已在提交前 HEAD 重跑，失败集合完全相同，
均为既存无用户 principal 夹具问题；新增真实 binding 的 Workspace 装配开／关用例均通过，
不宣称旧宿主测试全套通过。新增模块 Pyright 零错误，八个受影响既有模块的 340 项原有
诊断与 HEAD 逐项相同、零新增。受影响 Ruff、变更函数格式、Compose YAML 解析、diff、
任务状态／依赖核对通过，Alembic 唯一 head 为 `0177_agent_child_parent_manifest`。
证据保存于 `.tmp/fr719/`；未改 SDK／source lock／Runtime 镜像或前端，未部署、推送、
替换 Runtime 或调用真实模型。当前 NONE，下一可执行 FR-720；提交后停止。

### FR-720 原生创建身份与准备凭据冻结 — DONE

依赖：FR-719 DONE。原计划包含原生契约修正、不可变归档／静态适配和产品两宿主恢复，
按独立验收边界拆分。本片只补正式 HTTP 创建身份投影与 prepare 时的绑定级凭据／MCP
隔离覆盖，将覆盖写入原生加密不可变计划，证明 reload 与部分初始化恢复不会回灌父凭据。
旧 verifier／prepare／release、V1／V2／V3 固定契约不改；不开放产品创建或更新 source lock。

实现：SDK `baseline` 提交 `b9f976b2ca05b947ee28eb34ebe590ff0409307f`。
新增 POST `children/launcher/resolve`，由原生 verifier 返回 invocation 与正式
parent／creation／child identity，类型校验二者相符；不改变旧 verifier 的 HTTP JSON。
新增 POST `children/preparations/{creation_id}/governed`，接收正式 overrides：governance UUID、
移除 secret 名、替换的原生 SecretSource、移除 MCP server 名。初始化前同时剔除 AgentContext
secret 种子、调整 StoredConversation secrets 与 Agent MCP 配置，再创建原生 registry；
不解析 source，不改变普通未选中凭据或 LLM key。受管子配置移除六个父工具和旧 launcher，
重验 Agent 丢弃父实时 executor。覆盖只处理平台显式选定来源，不宣称自动清除任意嵌入秘密。

覆盖与最终 Agent／StoredConversation 在初始化前写入完整加密不可变计划，同 creation 的
覆盖改值、改治理 UUID、遗漏或移除列表变化一律 409；原生 reload 和 base_state 已写但 meta
未写的恢复均复用原计划。受管计划丢失或不一致时 prepare／release 拒绝，准备阶段没有首条
用户消息。旧 gate／preparation／plan 未配置治理时省略新增字段，旧路由和立即 children
语义保留。新路由沿用 native 认证／证明，UUID 是配置身份，不是用户／资源授权。

验收：定向原生套件 **366 passed**，其中 14 项新治理测试和正式身份／旧形状回归；另有
**2 passed** 的真实 Uvicorn HTTP／受控 LLM 回归，核对 resolve、旧 verify 相等、governed
prepare、首轮 release、后续发送与 interrupt。最初三项 Git 目录失败由 `.tmp` 位于 FlowWeave
仓库内触发；设置本轮临时根的 GIT_CEILING_DIRECTORIES 后三项独立复测及全套通过，未改生产
Git 行为。受影响九个 Python 文件的 Ruff／PEP8／Pyright、动态属性／依赖／注册检查通过。

`verify-agent-server` CLI 独立进程完整 F35 为 **5 pass／1 blocked**；最终提交再重放本轮两个
新路由的治理及拒绝配方，并记录真实模型 release 为 blocked。实际 prepare／GET／相同与
变更覆盖重试／原生 409／重启／registry 和 MCP／加密落盘／删除后拒绝重建均已验证；非法
resolve proof 为 403。全部 run 均 doctor 后驱动并停止，只操作本轮所有进程。完整配方首次
执行暴露旧 release 的行内 Needs 未被 CLI 识别，导致模型前置条件未门控；保留失败证据并修为
独立 Needs 行，最终运行明确 blocked，不把受控 LLM 或不可达 provider 当成真实模型成功。
缺少 DEEPSEEK_API_KEY／LLM_API_KEY，模型驱动 resolve 成功及真实首轮执行继续作为 FR-717
门禁。新两条 route 均有唯一 owner 和可执行 recipe；map check 为 35 文件／956 ID 通过。
全局 coverage 仍有既存 activity／context 两条未归属，不能宣称全图覆盖通过。

证据位于 `.tmp/fr720/`；SDK 忽略的 generated build 已原样恢复。Alembic 唯一 head 保持
`0177_agent_child_parent_manifest`，本片无迁移。FlowWeave source lock 仍固定
`3a4f5f1f61082430e8a2ccf8d59e52c9f4eab5dc`，没有重解释 V3／旧 Manifest、修改镜像、
平台／Web 产品入口或任何远端。FR-721 冻结新增能力版本和静态契约，FR-722 接两宿主预留／
凭据重签／恢复并解决首轮 PROVISIONING 授权时序；FR-712 依赖 FR-722。当前 NONE，
下一可执行 FR-721；提交后停止。

### FR-721 子创建治理扩展归档与静态契约冻结 — DONE

依赖：FR-720 DONE。归档本片新 native 扩展，以新增能力版本／静态 profile 消费身份和
准备覆盖；保留 FR-709 原有 V3 来源／Manifest 和既有记录，不重解释已冻结版本。

完成（2026-10-27）：SDK 来源固定 `b9f976b2ca05b947ee28eb34ebe590ff0409307f`，
完整 commit 归档 SHA-256 为
`4f53a19445c7c5cfabe022414dd33942fc3c086b0be5b60fd87e9fa0ccc5899f`；四包仍为 1.58.2，
upstream anchor 不变。source lock、provenance、Docker COPY／build SHA、平台 current 身份与
可执行探针同步；旧归档保留，SDK baseline 无本片源码改动。归档的 537 个包内 Python 文件
与固定 commit 逐字节一致，两套独立安装环境分别按对应归档验证旧 V3 536 个／新 V4 537 个文件。

新增静态 `OH_FW_V4` adapter／schema 7，冻结原八条路由以及 resolve／governed 两条新路由；
`oh-fw-child-v2` 能力摘要为
`d7c28b472a8667139698ddcc10211d325514d12f50bc39c21ce3caa3154ad365`。固定正式创建身份、
四个 overrides 字段、初始化前治理、加密不可变计划与相同配置重放；沿用六个父工具、shared／
一层／三个活动子、查询预算与父使用说明。Environment 校验 source／ref／archive／完整四包／
capability／timeout，构建与恢复发布只按实证来源声明对应能力；Snapshot 原编译入口冻结 V4。
FR-709 的 V3 source／archive／schema 6／v1 Manifest 与摘要不改，两个版本互相拒绝；默认 V1。
Workspace V3 创建／恢复使用固定 V3 身份作期望，不再误读构建基线 current，实际握手仍拒绝错误
镜像。0178 只追加三张版本／Runtime 表的 V4 允许值，downgrade 持锁并禁止 RLS 隐藏，任一表
有 V4 时拒绝，不改历史行。唯一 Alembic head 为 `0178_add_oh_fw_v4_protocol_profile`。

RuntimePort／OpenHands adapter 增加独立 V4 resolve 与 governed prepare 方法，正式 DTO 校验
返回的 parent／creation／child、调用不变量和精确任务摘要，不发明服务未返回的字段。
覆盖当前仅投影平台所需的原生 StaticSecret，repr／普通 JSON 脱敏，请求边界展开；governed
prepare 必须取得相同治理 UUID，read／release 保留 V4 回执。旧 V3 方法／线路形状保留，
V1／V2／V3 对新操作在 HTTP 前拒绝，Mock 不伪造。没有自动 release／run／重试或改创建 ID。

验收：契约／DTO／HTTP 边界主套件 **120 passed**；额外两项真实 PostgreSQL 迁移回归通过，
其中旧 V3 回退也重新验证（三表逐一拒绝、旧值保留、清理测试新增值后回退并拒绝再插入）。
**2 passed** 的独立原生 TCP 回归分别使用旧 V3 和新 V4 的固定归档／安装包；实际 native
Tool／ActionEvent 证明 → resolve／verify → prepare／重放／read → 未释放 409 → release／
重复放行 → 单条正式 user／assistant 事件，V4 还核对治理 UUID 与原生 registry。completion
为受控 LLM，不计为真实模型成功；父工具不经过平台产品 launcher，不声称两宿主产品已开放。
原生进程均正常退出。完整归档可执行探针、pip check、两个构建架构定向用例通过；没有构建镜像。

扩展平台同顺序回归与修改前 HEAD 均为 **353 passed／9 failed／2 skipped**，失败集合逐项
一致；九项分别独立重跑在两边均 **9 passed**，属于既存组合顺序下日志断言问题，不改断言掩盖，
不宣称扩展全套通过。父能力定向套件另为 **97 passed／2 skipped**（与主套件重叠，不累计）。
新 DTO／capability／profile Pyright 零错误，十个受影响旧模块的 102 项诊断与 HEAD 按文件／
规则／消息逐项一致、零新增；不能称整个旧模块类型检查全绿。Ruff、语法、变更范围格式、diff
检查通过；probe 原有动态导入 E402 和 runtime_config 六条原有提示词 E501 保持，不扩大格式清理。
全迁移链由独立测试数据库实跑至 0178，离线 upgrade／downgrade SQL 和状态／依赖检查通过。

证据在 `.tmp/fr721/`。未更新任何已发布版本／Snapshot／binding／generation，没有平台 V4
父工具装配、两宿主子创建／恢复或前端改动；未调用真实模型、部署、推送或替换 Runtime。
FR-722 必须再接 V4 父能力与用户／资源授权、预留、重签／禁用绑定凭据及首轮恢复；实际镜像、
真实模型与两宿主故障链仍由 FR-717 验收。当前 NONE，下一可执行 FR-722；提交后停止。

### FR-722 两宿主 V4 父能力与首轮授权 — DONE

依赖：FR-721 DONE。原范围同时覆盖 V4 父能力、首轮调用时序和子创建治理恢复，按
独立验收边界拆分。本片为两宿主新父会话追加 V4 不可变能力装配和正式 resolve 授权；
受管 PROVISIONING 父仅在正式 native invocation 校验后可通过网关，创建前持久冻结、
native I/O 前释放事务，避免首轮等待自身提交。旧 V3 不升级，仍不开放实际子创建。

实现：新增独立 schema 2／V4 的 GovernedParentCapability，固定 FR-721 的 source／archive／
v2 Manifest；保留原 schema 1／V3 的字段形状和来源。沿用 binding JSON 的不可变 trigger、
用户隔离和 RLS，无迁移。新 Workspace 显式支持 V4、默认仍 V1，既有 binding 从冻结 profile
恢复，不由当前设置升级。两宿主手动／bootstrap 与自动 Worker 装配相同六个正式 Tool；先
校验版本能力，再复用不变的 Tool 参数编译器，native adapter 按固定 source 与八／十条路由
契约识别 V3／V4，返回相应 handle。sidebar、gate、child、fork 和 replacement 的边界保留。

V4 在 native create 前持久提交父 binding 与冻结能力；Workspace bootstrap 首轮 send 前也
提交后续历史授权事务。Flow Node 两个创建入口同样结束事务；Worker／inline V4 在冻结后
提交，附件准备后再核对 lease、提交再 start，避免父 Tool 等待自身首轮事务。原 V1／V2／V3
不扩展此事务边界。网关只把 ACTIVE 或冻结 V4 的 PROVISIONING 父视为候选，旧 V3
PROVISIONING 和 FAILED／DELETE_PENDING 均拒绝；候选仍先核对用户、宿主、资源派生 key、
Snapshot、image、generation。释放数据库会话后 V4 调正式 resolve，V3 保持 verifier，再在
新事务中重新授权，严格核对 policy／audience 和 DTO 版本；裸 invocation 不能通过 V4。
创建中转 ACTIVE 的正常推进不改冻结能力，撤权／删除／取消／replacement 期间的变化拒绝。

验收：父能力及授权用例分批共 **149 个不同用例通过**：首批 **139 passed／4 skipped**，
后补六项独立入口／版本切换用例 **6 passed**，四项原生 TCP **4 passed**（对应首批 skip，
不重复累计）。覆盖 V3／V4 冻结互不改写、候选 lifecycle、用户撤权、generation／镜像漂移、
Runtime-key-only／cookie／伪 proof 拒绝、前后独立数据库阶段及显式创建门禁。Workspace、
Flow Node 手动／bootstrap、leased／inline Worker 均验证 native I/O 前无事务，独立数据库
会话可读已冻结 PROVISIONING 父。真实 PostgreSQL 全迁移链仍到唯一 head 0178。

四项 TCP 使用两宿主 × 两个固定原生归档／四包安装，复核旧 536／新 537 个 Python 文件；
真实 native Tool／ActionEvent → 平台 HTTP → native verifier／resolve → 平台复核。V4 保留
PROVISIONING，断言首次 Tool 调用期间就完成实际授权，并按正式 action id 关联；之后仍只
返回 AGENT_CHILD_CREATION_NOT_ENABLED，关系表无 child。不是靠执行结束后的重放冒充首轮
成功。加强测试观察时曾因观察器离开 tenant_user 后再次读 RLS 表取得 None，已仅为观察读取
补齐租户范围并复验；授权实现未绕过 RLS。completion 为受控 LLM，物理连接由夹具提供，
不声称实际 Runtime 镜像或真实模型全链路。原生／网关进程正常退出，证据位于 `.tmp/fr722/`。

另有 **120 passed** 的 DTO／原生 HTTP 边界／V3–V4 契约回归，旧 adapter 创建／启动／工具／
profile 定向 **18 passed**。两个父授权模块 Pyright 零错误，六个受影响既有模块的 337 项诊断
与修改前 HEAD 按文件／规则／消息逐项相同、零新增；不能宣称旧模块严格类型检查全绿。
受影响 Ruff、变更函数格式、Python AST、diff、任务状态／依赖及 head 检查通过。SDK、source
lock、Manifest digest 和归档未改，无数据库迁移、前端、部署、推送或 Runtime 替换。

实际子预留、凭据重签／禁用、首轮 release 与恢复仍由 FR-723 完成；FR-712 依赖 FR-723。
当前 NONE，下一可执行 FR-723；提交后停止。

### FR-723 两宿主子预留凭据重签与首轮恢复 — DONE

依赖：FR-722 DONE。先预留 binding 再原生 prepare，核对正式父子／shared 目录／配置，
复制冻结能力并重签或明确禁用 binding 级授权后 release；短事务、同 invocation 并发、
generation fence、原身份查回及各阶段崩溃恢复。

实施结果（2026-10-27）：V4 gateway 已接通真实原生子创建，V3 保持原 verifier 与显式 503
产品门禁并保留已授权调用的用户审计归属。新 `child_creation` 服务通过正式 resolve 身份和父配置，在父 row lock 内预留子
binding／关系，随后分别短事务授权 → 原生 prepare／读配置 → 核对治理，再重新授权 → 原生
release → 受理投影；Runtime I/O 期间不保留 DB 连接。首轮父仍 PROVISIONING 时可完成整链，
不等待父 Tool 自身结束或父 ACTIVE 提交。并发同 invocation 仅一个 binding／creation；原生
prepare／release 及稳定首事件负责消息去重，平台不制造消息或另建执行器。

迁移 `0179_agent_child_creation_audit` 添加创建策略、请求／预期公共配置摘要及原生持久目录，
旧关系全空兼容，新治理行不允许部分字段空；既有关系不可变 trigger 继续覆盖，存在治理审计
时拒绝有损 downgrade。平台审计不保存 task、proof、Secret 或整个 Agent 文档。准备核对
parent／child ID、shared 目录、持久目录、治理 UUID 和公共 Agent 配置；仅剔除原生 finalize
会刷新的 `AgentContext.current_datetime` 后取摘要。ACTIVE 表示 locator 治理完成，之后原身份
重放不阻止用户更改原生模型；身份、目录、请求与治理 UUID 检查始终保持。

`binding-isolated-v1` 在原生准备时移除父历史 Secret `FLOWWEAVE_HISTORY_ACCESS` 与 MCP
`flowweave-reference-history`，同步排除其能力引用；其余冻结版本／摘要／位置复制。子不装配
父六工具／旧创建工具，不分配 Attempt／NodeRun／Runtime。普通 Secret 沿原生创建配置继承；
后续 additive `/secrets` 的 registry 更新不保证继承，故不复制父 credential-sync 记录或谎报
已同步；独立同步留 FR-712。ACP 的 activation 与 native Conversation 关联，当前在预留前明确
拒绝，不能将其当作普通 Secret 复制。SDK 源码及 source lock、V4／V3 身份和归档均未改。

恢复重放原请求与证明，查回相同预留和原生准备计划；429、写入响应未知和超时均不删除预留
或换身份。release 阶段权限复核失败返回结果未知，避免错误宣布未受理；native 操作返回晚于
共享响应 deadline 时不得再投影数据库。证明过期时，仅原生准备回执存在且证明、父配置／分支
仍有效可重放；平台预留本身不豁免过期，撤权／generation 变化仍失败关闭。没有无人值守
重放循环或无限期恢复承诺。

验证：相关 PostgreSQL／launcher／关系隔离／HTTP DTO／V3–V4 契约／迁移套件 **335 passed**，
另补充共享 ASGI 循环中的 resolve／prepare／release 真实超时与迟到 worker 拒绝投影
**6 passed**（共 341 个不同用例，不叠加之前重复运行）。覆盖两宿主同 invocation 四并发预留、
准备前后／配置读取／释放前后响应丢失、配置错配、阶段间撤权、容量不足／证明拒绝、能力引用
复制与认证同步未伪报、ACP 拒绝、有损迁移保护及历史普通入口隔离。两宿主 × V3／V4 的真实
TCP 共四用例纳入 335：固定非 editable 安装逐文件校验（V3 536／V4 537），正式 Tool 调用进入
平台再 resolve／prepare／release，V4 真实子首轮完成及服务进程完整重启后同证明重放，始终一个
首条用户事件，创建时普通 Secret 继承且父历史 Secret 不继承；V3 仍 503。仅模型 completion、
物理挂载与 Runtime 连接使用夹具，不代表实际镜像／真实模型验收。所有 run-owned 原生／平台
服务已退出，日志位于 `.tmp/fr723/`。

新增核心服务、gateway 与治理 DTO 的 Pyright **零错误**；六个受影响既有模块检查 47 项
诊断与修改前 HEAD 按文件／规则／消息逐项相同，零新增，未宣称旧模块全绿。受影响 Ruff、
新改函数格式、AST、diff、任务状态与依赖检查通过。Alembic 唯一 head 为
`0179_agent_child_creation_audit`。无前端、部署、推送或 Runtime 替换。当前 NONE，下一可执行
FR-712；提交后停止。

### FR-712 两宿主子续聊控制附件与结果引用 — DONE

依赖：FR-723 DONE。接入正式消息／控制／模型／condense、附件 owner 和正式结果引用，
用户与父工具共用受理门禁，不借用父 token 或跨 binding 路径。

完成（2026-10-28）：新增两宿主共用、cookie 认证的专用子资源
`/api/v1/agent-session-children/{parent_id}/{child_id}`，包含详情、正式 events／hydration／
readiness／context、消息、控制、模型、待确认／decision、附件上传／移除／文件读取、普通凭据
查询／显式同步及正式结果引用。父工具精确 `queries`／`commands` 回调同时开放；Runtime key
与原生 proof 都必须满足，并在 native verify 前后重做用户／宿主／policy／audience／generation
复核。只有已经验证 proof 的原生调用可在父 V4 PROVISIONING 首轮操作其已治理子；浏览器
父仍须 ACTIVE。V3 创建继续明确拒绝，不新增旧协议能力或向浏览器暴露 Runtime 连接。

新增不可变 ChildLocator 由服务端解析当前用户、直属关系、宿主、Runtime／image／generation、
shared 目录、创建审计和原生持久目录；操作前正式 read 回执／子配置核对 started、governance UUID
及原生父子身份。取消节点的子可读不可写，不取得 Attempt／NodeRun 权限。原生调用采用短 DB
prepare → I/O → 重新授权／project，Session 不进入新子运行操作；未知受理结果保留提交身份，
原生已送达后权限／定位变化返回结果未知，既有响应 deadline 禁止迟到 worker 投影。

用户消息必须携带稳定 submission UUID，经正式 `/events` 的 submission_id／user／run=true
受理；不通过前后历史差集猜 event ID，不建平台消息队列。父 send 与用户 send 都进入固定 SDK
同一原生输入锁／run-slot 门禁，busy／429 不追加新输入；相同提交重放取得同一正式事件，附件
元数据在 child row lock 下幂等记录。模型只解析当前用户可见的已测试供应商并只更新子 binding；
暂停／继续／待确认均调用原生控制。condense 复用既有单次持久任务，Worker 再授权子 locator 后
调用 native condense；单独投影 task 状态，不伪造 native RUNNING，child 内 Idempotency-Key
隔离并发受理。认证同步仅为子显式发送普通用户 Secret，原生成功且复核授权后才记录子版本；
不借用父历史 token／MCP，不将 Secret 明文写入平台元数据。

附件只属于子 binding UUID 的 uploads 前缀；发送／读取均检查精确附件投影与宿主根，拒绝父、
兄弟、未登记路径及越界／非规范路径，移除复用现有宿主文件安全清理；下载保留 sandbox CSP
与 nosniff。正式 assistant 结果引用最多一万字，不自动发送或改父草稿；两宿主父消息入口只对
其直属子重新取正式 event_id／正文，不接受浏览器伪造结果或兄弟引用。普通父消息原有引用
路径继续保留，Flow Node 新子 locator 在 prepare 冻结后再读 Runtime；Workspace 复用其既有
引用装配阶段。完整历史仍在原生，不新建数据库 transcript／HEAD／cursor 状态机。

父 list／read／wait 保持原生分页、完整性、text offset、checkpoint；list 过滤没有已启动平台
locator 的 Runtime-only／尚未治理子，read 最多 50 项／12000 字，wait 最多 30 秒并使用有界
history lane／35 秒整体 deadline。同步等待取消后 slot 可保留至原生返回或超时，不承诺抢占
线程，也不因父等待取消而暂停子。新 DTO／适配方法只消费现有 V4 正式类型与路由。原生事件
投影另保留类型校验后的 parent_instruction 与 sender，start／send／interrupt 的正式
parent/action/tool-call/scope/session/generation/manifest 作为来源，不按文本／顺序猜测。

验证：最终相关 PostgreSQL／两宿主子 API／launcher／父子隔离／压缩／消息 ACK／引用／独立
事件读取阶段／HTTP DTO 契约套件 **484 passed／2 deselected**，另补充物理 Runtime 镜像漂移
拒绝 **1 passed**；共 485 个不同用例通过，不叠加中间重复运行。新增关系查询使既有轻量引用／
压缩测试夹具需要 scalar 空查询，已补齐接口而未放宽生产判断。两项 deselected 为修改前 HEAD
同一组合顺序也失败的既存用例：压缩日志测试 StopIteration、Flow Node 流投影测试漏传已有
working_directory 参数；独立 HEAD 对照 **49 passed／2 failed**，保留失败证据，未宣称旧测试
全绿。最终主套件与对照日志均在 `.tmp/fr712/`。

四项真实 TCP（两宿主 × V3／V4）包含在主套件：按各自固定归档核对 V3 536／V4 537 个已安装
Python 文件；V4 父在 PROVISIONING 时实际执行全部六个正式工具，经平台 verify→授权→原生
queries／commands，核对关联 action／tool-call 的成功 observation、父 send 正式来源；父
ACTIVE 后用户通过专用 HTTP 续聊，重复 submission 只有一个事件，再完整重启原生服务、按原
创建证明恢复并核对共三条 user 事件（初始、父追加、用户追加）及 Secret 隔离。V3 保持原拒绝。
模型 completion、容器挂载映射和 Runtime 物理连接为夹具，正式 API／Tool／事件／加密持久化／
重启真实；不等同于实际 Runtime 镜像或真实模型全链路验收。所有测试服务正常退出。

新核心／gateway／DTO 的 Pyright **零错误**；12 个受影响旧模块当前 101 项诊断与 HEAD 按
文件／规则／消息逐项相同、零新增。受影响 Ruff 通过；Flow Node router 的 13 条既有 E501
未扩散，不清理无关格式。新文件格式、AST、diff、状态／依赖核对通过。Alembic 唯一 head
保持 `0179_agent_child_creation_audit`，无迁移；SDK、source lock、归档、V3／V4 Manifest
和镜像未改。无前端、部署、推送、Runtime 替换或 Worktree 产品功能。当前 NONE，下一可执行
FR-713；提交后停止。

### FR-713 子活动与独立未读聚合 — DONE

依赖：FR-712 DONE。父列表聚合子运行／未读但不伪造父运行态；直属子列表与逐子已读，
关闭保留。原范围包含三条独立故障链，拆出 FR-724 可恢复删除与 FR-725 replacement。

实现（2026-11-04）：新增用户鉴权的直属子列表和逐子 unread API，运行时离线仍可读取
已有治理记录及确认已读，关闭视图没有生命周期操作。两宿主复用单次原生活动目录，
仅投影同用户、同宿主／scope／Session、原生身份相符的已审计直属子；父列表分页提供
纯控制面子数量／未读摘要，活动响应附独立子状态与父入口。子运行、压缩或待终态同步
可以保留父活动入口，父自身 running／failed／possibly_stuck ID 集合不混入子状态。
目录缺失或路由暂不可用保持 unknown，之前观察到运行的子保持有界正式终态补读待办，
只有 OpenHands 正式 ASSISTANT_MESSAGE 完成身份生成普通未读与最小预览，按事件 ID 去重。
SYSTEM 异常、手工普通未读、系统已读确认沿用既有规则；行锁后重读防止旧 ORM 快照
覆盖并发确认。选中父不会清子未读，激活具体子仅确认该子；续聊受理及原生运行观察
清除过期最终回复预览。子压缩任务按显式 owner 过滤，不能伪造父运行态。

验收：隔离 PostgreSQL 的新增两宿主 38 项通过，覆盖运行与未知状态、正式完成／非消息
完成、超时／缺失重试、重复通知、焦点与父子／兄弟隔离、并发已读、离线元数据、普通分页、
异常确认、压缩任务所有者及跨用户拒绝。既有子接口／关系／活动回归 96 项通过，与新增
合计 134 个不同用例。宿主历史定向 cohort 为 5 passed／6 failed；六项均在创建夹具时
缺少用户主体，当前 HEAD 隔离副本复跑得到同样 5／6，未计为通过。上述使用受控 Runtime
响应，不代表实际 Runtime 镜像或真实模型验收。

新聚合、子接口与子核心 Pyright 零错误；四个受影响旧模块的 66 条诊断与 HEAD 按文件／
规则／消息相同。受影响 Ruff、定向格式、diff 检查通过；节点 router 的 13 条既有 E501
保持原状。Alembic 唯一 head 为 0179，未新增迁移或修改 SDK／source lock。父删除与
replacement 的实现／故障验证分别由 FR-724／725 承担，前端由 FR-714–716 承担。
用户已授权完成全部切片，按片独立验证与提交后继续；全部完成后由用户决定集成与发布。

### FR-724 父删除围栏与逐子恢复清理 — DONE

依赖：FR-713 DONE。父删除围栏新增创建，逐子持久清理与故障重试，保留删除中父入口；
两宿主直接删除与 FlowRun 记录清理共用，原生删除缺失幂等，绝不删除共享工作目录。

实现（2026-11-05）：含已治理子会话的父删除转为持久后台任务，返回 202／原任务 ID 和
原子冻结的 child binding 清单；父行锁与 FR-723 预留共用创建围栏，父／子 DELETE_PENDING
关闭普通交互。两宿主普通／分页／活动列表保留父入口与安全任务投影，可继续查看子关联、
重试同一失败任务；无子关联删除维持同步 204，批量管理将 pending 与 deleted 分开。

任务在原生 I/O 前后使用短事务和 lease／generation／原父子定位复核；每子先删除、再以
原生父删除等待在途准备／释放完成、最后逐子复核清理关系、附件与绑定。原生明确 404
可重复收口，超时不丢定位，部分成功逐步提交；任务审计独立于 binding，并在父仍删除中时
排除终态任务回收。固定 b9f976b2 的 `_governed_child_operation` 与 `delete_conversation`
共用父生命周期锁，是第二次子清理覆盖已受理在途 prepare 的源码依据，未修改 SDK。

FlowRun 记录删除仅遍历普通父记录，复用相同原生围栏并保留现有外层事务，不提前提交
NodeRun／Attempt 清理；仅完整 Runtime owner 记录允许沿用已授权 inactive 清理路径，
借用 Runtime 不得因不可达丢弃子定位。私有附件立即精确清理并登记独立十分钟兜底回收，
覆盖 Runtime 级文件 API 的晚到上传；已存在正式 binding 时不清理，保护共享工程、其他
UUID 的附件和持久 Workspace。新任务均进入正常维护队列；新任务和两种记录清理任务
在 Worker 恢复任务 owner 后执行。

验收：新增隔离 PostgreSQL／真实文件定向 37 passed，三个 Workspace 参数因仅适用
FlowRun 记录删除而跳过；覆盖两宿主创建／写入围栏、可见删除中入口、先子后父再复核、
原生调用前／成功后超时、原任务重试、租约丢失、附件部分失败、晚到文件与既有 binding
保护、借用 Runtime fail-closed、记录事务回滚及正常 Worker 执行器／用户恢复。现有子会话、
关联、活动和任务回归 152 passed／6 failed；Worker lane 回归 8 passed／2 failed。
HEAD 隔离副本的任务／lane cohort 得到同样八个失败，涉及旧模型／Runtime 夹具、临时聊天
未注册 lane 及单 Worker 配置夹具校验，未计为通过。本片共 197 个不同用例通过，受控
Runtime 响应不代表真实镜像或模型验收；原生 TCP 全链路继续由 FR-717 承担。

新删除模块 Pyright 零错误，九个旧模块的 314 条诊断与 HEAD 按文件／规则／消息一致。
受影响 Ruff 与定向格式、diff／状态／依赖检查通过；node router 保留原有 13 条 E501。
Alembic 保持唯一 head 0179，未新增迁移、修改 SDK／source lock／镜像或前端。下一片
FR-725 处理原父子身份替换恢复；按用户指示继续逐片完成。

### FR-725 父子原身份 Runtime 替换恢复 — DONE

依赖：FR-724 DONE。replacement 核对原父子会话及正式事件身份，用户恢复路由与冻结
父工具授权分开，过期 generation 不得重获权限。

实现（2026-11-05）：新增宿主通用的只读恢复证据，收集不可变父／子治理定位，按正式
parent ID、创建 action ID／tool_call_id、receipt／请求摘要／governance ID、共享目录及
persistence 对账。source 可读时保留临时正式事件身份，在 target 重读同一事件；source
不可达时仍校验已审计创建事件及 started 子的非空正式事件。允许保留未物化预留与尚未
首轮释放的原生准备态，探针不 create、send、run 或重放任务，不保存消息／HEAD 副本。

FlowRun 共享与 Attempt 独占 Session 共用持久替换任务、原 allocation／secret 和冻结镜像；
独占 ensure／健康入口围栏并登记同一任务，普通 provisioning 不得绕过恢复直接激活。
原生停止未确认时保留同一 N+1 重试，任务租约检查后释放 SQL 再进行等待／原生 I/O。
FlowRun 在 drain 后重新取得完整关联并验证所有子，CAS 激活前再次核对恢复集合；明确
删除中的父由独立清理任务接续，不能阻塞其余会话替换。Workspace 的 V4 父冻结契约阻止
恢复时选择当前配置镜像，沿用原 digest，并增加父子 reload、优雅 drain 与非正常停止
45 秒租约接管校验；失败保留同一 N+1 重试，不跳过身份校验激活。两宿主的 ACTIVE＋READY
新 generation 可以沿原 ID 恢复用户读取／续聊，旧 locator 迟到响应被拒绝；旧 generation
父工具策略仍 fail-closed，没有重签其冻结授权。用量 Worker 改为从所属父解析 child 的
V4 handle，避免把 child 当普通会话路由或错误使用默认协议。

验收：新增两宿主恢复与用户 HTTP 45 passed／4 个不适用宿主的参数跳过，覆盖原始
创建事件和父子身份漂移、空事件拒绝、预留与 prepared 过渡、两宿主
真实控制面激活顺序／失败重试同一 N+1、模拟时钟的 45 秒租约等待且不占 SQL、READY
门禁、原回复与续聊／用量恢复、旧父工具拒绝及 Workspace 默认镜像冻结。既有子接口、
活动、删除、关系及 FlowRun replacement 回归 178 passed／3 个仅 FlowRun 的 Workspace
参数跳过；压缩回归 8 passed，既有日志夹具失败一项排除。Workspace Runtime 历史
cohort 为 9 passed／1 failed，HEAD 隔离副本同为 9／1，失败仍为旧 RECOVERING 展示
预期，不计通过。Attempt／provisioning 历史 cohort 为 3 passed／2 failed，HEAD 隔离
副本同为 3／2，失败涉及旧 owner 模式与已存在的资源清理夹具。新增验证真实任务 claim／
handler、Attempt 身份、ensure 幂等准入、连续健康失败、未确认停止与过期 task lease，
恢复后经实际 active Attempt connection 读取和续聊。本片共 243 个不同用例通过；
受控 Runtime／Provider 和模拟时间不代表实际 Runtime 镜像、真实租约等待或真实模型验收，全链路继续由 FR-717 承担。

八个受影响模块 Pyright 仅 runtime_sessions 保留四条历史诊断，与 HEAD 按文件／规则／
消息一致，其余七个零错误；受影响 Ruff、格式、diff、状态／依赖核对通过。Alembic
保持唯一 0179，无迁移或 SDK／镜像变更；source.lock 与归档 SHA-256 仍固定 b9f976b2／
4f53a194。只读检查发现共享 SDK 工作树 HEAD 已推进到后续 600fe6a88，本片始终取固定
b9f976b2 及其归档作证，未从浮动 HEAD 构建。复核发现首轮／续聊若早于首次活动轮询完成
会漏未读，新增独立 FR-726 收口该窗口，再继续前端切片。

### FR-726 快速完成与恢复首轮的子未读对账 — DONE

依赖：FR-725 DONE。以原生 started／正式发送受理证据登记终态补读，覆盖首轮和续聊
在第一次活动目录轮询前已完成、创建回执丢失后恢复等窗口；仅正式 assistant 完成事件
生成未读，不伪造运行状态或重复提醒。

实现（2026-11-05）：原生 started 首次回执、用户正式发送和父 Tool send 受理均登记
终态补读并清除旧预览，不写伪造 RUNNING。新增可空 `child_completion_checked_activity_at`
读取节流水位，原生活动更新时间变化只触发正式事件补读，覆盖响应丢失与快速完成；
读取失败／准备态不推进水位，正式终态后才完成对账，最终回复仍按正式 event ID 去重。
旧数据在首次目录观察时自动补读。升级／降级仅影响读节流，不删除父子定位或通知事实。

验收：新增回归先得到 14 failed，修复后活动专项 56 passed，覆盖两宿主首轮／用户续聊／
父指令快速完成、首轮／续聊回执丢失、超时重试、prepared 不误报、同 event ID 不重报与
真实 PostgreSQL 0180→0179→0180 往返保持原 ID／未读。五个受影响模块 Pyright 零错误，
Ruff／格式及 diff 检查通过，唯一 Alembic head 0180。既有创建／子接口／删除回归为
282 passed／2 failed／7 skipped；两个失败均为 capability 降级测试原来写死 0179，
更新为记录迁移前的实际 head 后两宿主定向复验通过。七个跳过为未配置的四项原生 TCP
与三个宿主不适用的删除参数，本片共 340 个不同用例通过。
本片受控 Runtime 响应不替代 FR-717 的真实 TCP／镜像／浏览器验收。

### FR-714 通用侧边会话交互边界 — DONE

依赖：FR-712 DONE。最小抽取两宿主通用展示与 binding 隔离的 hydration／输入逻辑；
临时侧边聊天保留现有一小时 TTL／关闭删除，子会话不能复用这套生命周期。

实现（2026-11-05）：抽取共用侧边 ConversationSurface 布局、按真实 scope 隔离的正式
hydration／历史读取协调器和用户气泡认领。两宿主主工作台继续使用原来的事件合并实现，
将其移入共享模块供侧边读取复用；仅正式 parent ID 保留祖先，分支切换移除旧后代。
侧边首屏取得同批 events／readiness／context 后再展示，120ms 合并选择，单飞读取、
最新窗口信号排队、history 低优先级及耗尽游标记忆、前台恢复和重连补读、卸载 Abort。
暂存快照仅存当前组件内存，选择恢复仍取得正式最新窗口；StreamContext 正文不参与展示。
用户气泡保留稳定 renderKey，POST 返回正式 event ID 后认领原气泡；异步完成按 scope
校验。临时聊天继续独立创建／一小时过期／关闭删除，补齐正常 Worker maintenance lane
和任务 owner 恢复，防止过期任务留在队列；未增加子会话的临时生命周期或主路由。

验收：13 项不同 Chromium 定向通过，包含五项侧边聊天、慢响应加载／发送门禁及焦点
信号合并／并发峰值一、附件／引用／气泡／暂停，以及主会话 hydration、历史重试、发送
去重、快速选择和两宿主子入口路由拒绝。新增慢用例最初错误断言 contenteditable，
改为实际 textarea 的 disabled 后通过；协调器门禁完善后定向复验再次通过。Worker
正常 lane 与 TTL owner 定向 3 passed，既有 lane cohort 8 passed／1 failed，保留原有
DELETE_FLOW_RUN_SCHEDULE 未注册造成的全集检查失败；single-worker 旧配置夹具未运行。
共 22 个不同用例通过。Web typecheck、受影响 ESLint、Worker Pyright 零错误、Ruff／
格式与 diff 检查通过，Alembic 唯一 0180。浏览器使用受控 API／WebSocket，原生全链路
继续由 FR-717 承担；本片仅抽取复用边界，下一片接入父悬浮卡和子标题标签。

### FR-727 子会话正式流代理与游标失效恢复 — DONE

依赖：FR-726 DONE、FR-714 DONE。增加两宿主统一的父作用域原生 WebSocket 授权代理，
关闭浏览器时释放上游；按原 locator 复核并拒绝删除／generation 漂移。修复 child hydration
在游标不属于当前分支时的正式全窗口回退，不能把失效游标响应标成增量。

实现（2026-11-05）：新增 `/agent-session-children/{parent_id}/{child_id}/stream`，先以
同一正式 locator 执行原生身份校验、释放 SQL、再次授权后连接 OpenHands 原生 stream；
原 after_seq 原样传递。每个可见帧之前及空闲时每 15 秒复核用户／父子／generation，
失效关闭连接；文本 delta 不转发，不创建平台事件。原两宿主常规流保留各自内容投影，
三条入口共用断开观察与上游关闭原语；ASGI 同时取消时用最长五秒 shield 完成清理。
子 hydration 仅对正式游标不属于当前分支的错误回退最新窗口，在同一读取预算内重新
取得同批事件／readiness／context；其他错误仍返回原错误，不把无效游标标成 incremental。

验收：25 个不同用例通过，包含两宿主 cookie／非直属／跨用户拒绝、原 seq 续接、
文本 delta 拒绝、浏览器断开关闭空闲上游、父／子删除和 Session 围栏时拒绝迟到帧、
模拟时间的空闲授权复核，以及正式增量／脱离分支／显式 anchor 失效／超时保持。
包含原 Workspace 流关闭回归。初次测试暴露 WebSocket 路径未绑定 Runtime 上下文与
TestClient 同时取消导致的清理异常，修复后全部通过。三个新增／受影响模块 Pyright
零错误，两种旧宿主 router 的 18 条历史诊断与提交前按文件／规则／消息一致；Ruff／
格式和 diff 检查通过，Node router 保留旧 E501。无迁移，唯一 head 仍为 0180。
本片使用隔离 PostgreSQL 与受控原生适配器，真实镜像／TCP／浏览器继续在 FR-717 验收。

### FR-715 悬浮卡子列表与标题多标签 — DONE

依赖：FR-727 DONE、FR-714 DONE。新增不撑开悬浮卡的子摘要／选择浮层，每个 child
一个右侧标题标签；入口只来自父卡，不新建主标签、独立路由或弹出窗口。

实现（2026-11-05）：两宿主父悬浮卡增加独立子摘要，直属子标题／状态／未读在独立
浮层内按六项分页；卡片自身无滚动，计数和箭头固定可见。仅点击浮层行打开一个 child
标题标签，使用 child 正式 hydration／历史和原生 WebSocket；单一侧边读取器串行追赶
最后选择，迟到结果仅留原 scope。活动父入口加入 child 聚合但父圆环保持自身状态。
子标签按父 scope 在当前页面内保留，关闭只移除视图并选择右侧、否则左侧相邻标签；
从持久工具布局的读写两端排除 child，刷新不会自动重开。子标签双击与工具全屏均禁用，
仅在父卡中发现和打开。已正式加载的选中子单独确认已读，取消旧列表读取后发布新值，
不修改父或兄弟未读。共用 ConversationSurface 在没有 fork 回调时隐藏无效分叉按钮。
本片为浏览／多标签边界，独立输入和草稿等继续由 FR-716 完成。

验收：14 项不同 Chromium 回归通过，覆盖两宿主子卡／标签／正式独立历史、父无子运行
圆环、单子已读与兄弟保留、快速切换时原生请求峰值一和迟到内容隔离、父切换恢复、
关闭／隐藏不删除不暂停、刷新不重开、双击不全屏，以及独立分页／卡片无滚动；同时
回归五项临时侧边聊天和三宿主主路由拒绝／迟到重定向隔离。初次夹具对未声明列表返回
空对象造成页面失败，改为正常 404；子状态图标增加了 accessible name，标签增加显式
标题 aria-label。截图核对发现子面板误落自动高度行，修正为剩余高度行并追加高度断言，
五项子 UI 复验通过；已核对父卡和双子标签截图。Web typecheck、受影响 ESLint 和 diff
检查通过，无迁移，唯一 head 仍为 0180。受控接口不替代 FR-717 的实际原生全链路。

复核普通父删除入口仍把 202 当完成移除，新增 FR-728 接入已实现的可恢复删除投影，
在最终验收前收口，避免隐藏尚在删除的子会话唯一入口。

### FR-716 子标签续聊草稿快捷键与引用 — DONE

依赖：FR-715 DONE。独立发送框、模型、附件、队列、草稿／滚动和两次 Esc；正式
结果引用加入父草稿不自动发送，迟到回调不污染其他父子 scope。

实现：子标签使用自己的发送框、模型／推理程度、附件、工作区引用、注释、消息队列和
滚动快照。完整草稿按用户／宿主／父／子 scope 写入 sessionStorage；关闭或切换保留，
刷新从悬浮卡重新打开后恢复。未激活标签的队列在激活并完成正式 hydration 后继续发送。
发送使用稳定 submission ID 和正式 cursor 认领同一气泡；发送结果不明时保留原身份，
需用户显式确认重试。接受但尚未进入正式窗口的消息阻挡自动队列，不阻挡终态视觉恢复。

复用既有文件路径解析和中央预览，child 文件始终走自身授权；私有 uploads 仅预览／下载，
共享文件可显式进入父文件工具。子正式结果加入原父草稿，迟到响应不写新父；父引用按钮
和历史引用只预览结果，不构造 child 主路由。可信 parent_instruction 显示父指令来源。
两次 Esc 仅操作焦点子会话，弹层／能力菜单优先关闭；压缩仅调用原生控制、保持输入可编辑
且全部发送进入队列，等待正式完成。模型、认证同步和工具确认均使用 child 专用接口。
历史补页先捕获锚点再恢复；独立滚动在切换后保留。后端新增工作区／注释载荷沿用现有
消息封装，按 child 私有附件、规范目录、直属 parent／child 与正式 event ID 复核可见来源。
注释 compact offset 是渲染导航提示，保留用户选区文本，不冒充 Markdown 源文位置。

验收：子用户接口套件 80 passed（含新增两宿主上下文与拒绝边界 18 项）；21 个不同
子 UI Chromium 用例、9 项临时侧聊／child 路由回归、3 项主文件预览／Esc 回归通过。
后续四项草稿／父指令／Esc 用例复验通过，计入原 21 项，不重复累加。覆盖两宿主草稿、
附件预览、父兄弟切换、刷新、排队／正式确认／同气泡、失去回执重试、模型／认证／工具
确认、压缩、注释／拖拽、直接发送、父结果迟到隔离、前台完成视觉和历史滚动恢复。
已核对双子标签和恢复草稿截图。Web typecheck、受影响 ESLint、Python Ruff／format、
子接口模块 Pyright 零错误、diff 和状态／依赖检查通过；唯一迁移 head 仍为 0180。
受控接口与模型夹具不替代 FR-717 的真实镜像／模型验收。下一可执行 FR-728。

### FR-728 父子删除任务与恢复状态的前端投影 — DONE

依赖：FR-716 DONE、FR-724 DONE。浏览器区分同步 204 与 family 删除 202，删除中保留
父入口、任务进度／失败重试和子清单，关闭写交互，不把受理当作已经删除。

实现：两宿主 DELETE 返回值显式区分普通 204 和 family 202。浏览器等待正式响应后才
改变归属；202 保留父入口、已打开子视图和服务端原任务清单，立即关闭父子写交互并停止
其正式流／hydration。按用户／宿主／工作区保存删除投影，后台元数据补读持续更新阶段、
确认数量和安全失败码；刷新恢复原任务，失败按钮重试同一父清理任务，只有授权元数据
确认 404 才移除入口。普通列表、置顶和活动列表都保留清理状态，不显示父运行圆环或旧子
运行计数。已有子关联时，确认弹窗先读取并列明子标题和 binding 清单。批量管理受理的
pending_ids 显示原父进度入口提示，不当作已完成删除。

验收：两宿主 202／延迟受理／清单／写门禁／活动入口／失败／原任务重试／刷新／后台最终
移除各链路通过，包含在 10 项子标签／路由 Chromium 回归；普通 204、陈旧删除 404 和后台
正式缺失 3 项通过，批量管理布局／pending 提示 1 项通过，共 14 个不同浏览器用例。
额外两项删除链路复验通过，不重复计数；已查看实际删除进度截图。管理页旧用例的导航
名称调整为当前 AI 工作台和 Agent 工作区，未改产品导航。真实隔离 PostgreSQL 删除套件
37 passed、3 个不适用 Workspace 宿主的 FlowRun 清理参数跳过；原生操作为受控故障夹具，
不等同 FR-717 的实际 Runtime 门禁。Web typecheck、受影响 ESLint、diff、唯一 CURRENT／
依赖核对通过；无迁移，唯一 head 仍为 0180。下一可执行 FR-717，继续按整目标完成验收。

### FR-717 原生子会话全链路故障与两宿主验收 — DONE

依赖：FR-725 DONE、FR-728 DONE。固定真实 Runtime／TCP、隔离 PostgreSQL、两宿主
Chromium 验证创建、续聊、父工具、并发、RLS、未读、多标签、删除和 replacement，
确认没有 Worktree 创建且 V1／V2 不变；不自动发布或升级已有 Runtime。

验收（2026-11-05）：使用本地独立 PostgreSQL、真实平台 API、固定 linux/amd64 Runtime
镜像和线上已配置的 `gpt-5.6-luna`，以 low reasoning 完成 Workspace、FlowRun node-session
两宿主完整用例，最终 2 passed。线上模型凭据始终留在原服务进程，测试经受保护的临时转发
调用真实上游 HTTP／SSE。测试数据库仅保存临时转发凭据，生产会话不参与该样本。

实际镜像为 `sha256:7e7ee2e0b91be6d51d8a308fff83b030c24eef63d8ef61ceb26e907794b55056`，
source lock 为 `b9f976b2ca05b947ee28eb34ebe590ff0409307f`，归档 SHA-256 为
`4f53a19445c7c5cfabe022414dd33942fc3c086b0be5b60fd87e9fa0ccc5899f`，四包 1.58.2。
真实 Dockerfile 构建中的 contract/security 检查通过，Chromium 可用。每次原生服务启动还逐字节
核对固定归档对应的 537 个已安装 Python 文件。完整 main 与既有扩展均由此固定身份承载。

两宿主均验证正式父工具 start/list/read/wait/send/interrupt、首轮 PROVISIONING 授权、同 proof
重放返回原 child、用户 submission 重试返回原 cursor、直属身份和共享目录、绑定级凭据过滤。
关闭原容器后以同一镜像、外部挂载和持久密钥启动新容器，恢复原父子 ID、首轮及续聊事件，
并由正式 child recovery 探针核对原 action/tool-call、receipt、governance、workspace 和 persistence。
随后 Chromium 从父悬浮卡打开子标题标签，读取真实历史、上传及中央预览附件、续聊获得真实
`BROWSER_READY`，核对四条正式用户气泡、结果引用保留父草稿，以及关闭视图的请求与路由。
两个实际页面截图均已检查。

完整链路最后执行真实原生家族删除。首个 child 删除成功后人为丢失回执，Worker 任务保持
原父子定位，显式重试复用同一任务，完成 child → parent barrier → child 复核及私有记录清理。
直接核对原生 GET 404、父子持久目录缺失、任务 COMPLETE/SUCCEEDED，私有附件移除而共享
文件及无关 owner 附件保留。最终缺失按实际 HTTP 与持久目录确认，避免把 child adapter 的
404 包装码误当作普通会话错误码。所有测试原生容器均已退出。

独立综合回归为 463 passed、9 skipped，其中两项真实模型用例已在上述独立门禁通过，七项
为宿主不适用参数。140 项契约／传输／迁移单测、6 项旧 V1/V2 协议回归通过，四项 V3/V4
两宿主真实 TCP 包含在综合套件中。23 项子标签／队列／草稿／快捷键／未读／删除 Chromium
回归通过，使用受控 API 与 WebSocket。并发预留、权限/RLS、消息竞争、断流及游标恢复、
多标签迟到结果、删除失败恢复和 replacement 控制面矩阵由这些定向测试覆盖。Provider
编排矩阵使用受控物理 Provider，原生持久恢复另经上述真实容器重建验证，两类证据分别保留。

本片修正实际验收发现的两项产品问题。原生子标题在准备治理时投影到 binding，重试保留
已有标题。Workspace launcher 保留宿主正式用户根，恢复探针也以冻结 owner 取得用户根，
并继续独立核对父子的实际子目录，修复把工作子目录误作 Runtime 根导致恢复拒绝的问题。
新增标题／原根定向回归均通过。Web typecheck、受影响 ESLint、Ruff format/check、子模块
Pyright、diff 和状态依赖核对通过。对依赖独立 SDK 环境的测试夹具额外执行 strict Pyright
出现未安装 SDK 及未标注测试类型诊断，未将该额外检查记为通过。无新增迁移，唯一 head 为 0180。

固定上游普通会话启动／重载会原生 git init，实际样本已观察并记录在子会话设计中。
shared 子会话没有 linked Worktree 或 worktrees 注册，目录没有切换。现有 V1/V2、旧
generation 父工具拒绝策略、V4 Workspace 冻结镜像，以及非活动子队列待选中并正式 hydration
后恢复的边界继续遵守原设计。全部子会话切片现已闭环，当前与下一切片均为 NONE，代码保留
在 `codex/child-conversations`，合并和发布交由用户决策。

### FIX-GIT-BRANCH 分支切换与远端推送状态核验 — DONE

2026-11-05。Git 侧栏的当前分支复用 LaunchOptionMenu 和 ViewportPopover，
提供本地分支及远程跟踪分支选择。远程项创建同名本地跟踪分支，已有同名
本地分支时提示选择本地项。菜单支持键盘、Escape 和外部点击，切换错误
就地展示并可关闭。当前会话运行、压缩或不可写时禁用切换。

Workspace 和 FlowNode 两种宿主均提供严格的分支目录与切换接口，沿用
各自用户、binding、工作目录和 Attempt 授权。写操作要求整个仓库位于
授权文件范围内，携带 expected_head 和 expected_ref，并通过 Git 目录锁
串行化平台切换请求。保留 Git 原生文件冲突、工作树占用和索引锁保护，
禁止覆盖忽略文件，关闭 checkout hook。重试已完成的切换可幂等收口。

同步和切换通过 OpenHands 正式 /api/bash/execute_bash_command 下发固定
脚本，继承 Runtime 的 Git 配置和认证上下文。当前 source lock 对应的
805bb3fe0 原生路由已取证。同步当前上游 remote 的所有远程分支后，再
核对本地状态；刷新期间 branch／HEAD／upstream 发生变化则状态待确认。
Runtime、认证或网络不可用时仍可读取提交历史，推送标记保持待确认。
原先直接将本地旧上游引用差异显示为“待推送”的问题在此切片修复。

Git Query 按宿主和会话范围隔离。正式核验结果同步至侧栏、文件树和
概览缓存，未经核验的领先数字不展示。切换后刷新分支、历史、本地改动
及文件目录，清理文件选择和工作树 Diff 快照，递增目录读取 epoch，
阻止旧请求重新插入已切换分支的文件。会话切换后的迟到回调不更新新宿主。

验证通过20项定向后端检查，覆盖真实 Git、中文分支、跟踪关系、非覆盖
切换、忽略／未跟踪文件冲突、同名分支、锁、CAS、Runtime 配置、旧引用
误标、刷新竞态、原生路由封装及两种宿主接口转发。8项 Chromium 回归
通过，含分支选择、错误、文件树刷新、远端重试与原全屏滚动行为，截图
检查通过。Web typecheck、新组件／菜单／API／测试 ESLint、受影响新增
Python Ruff 与 diff 检查通过。既有工作台 Plug 未使用及 bootstrap 依赖
问题、三项旧 Python 模块的20处既有行长提示已与 HEAD 对照，无新增诊断。
唯一 Alembic head 为0200_message_model_changes，任务无 CURRENT。
代码待 Platform／Web 发布，线上实际远端认证状态仍以发布后核验为准。

### FIX-WORKSPACE-RETURN 文件全屏返回会话的阅读位置 — DONE

2026-11-05。修复工具全屏隐藏会话后切回、或退出全屏进入分栏时，
会话宽度变化导致已在底部的长回复停在中途。仅观察会话视口的显隐和
宽度变化，按原有 followLatest 与用户阅读意图恢复底部或历史位置；
隐藏视口不写入零尺寸滚动快照、不触发历史分页。内容高度、计时文案
和过程动画不作为此次滚动触发源。

新增底部／历史两项定向浏览器用例，覆盖文件全屏、会话 Tab 返回和退出
全屏后的分栏恢复。既有全屏布局用例在读取几何尺寸前等待动画完成，
避免把过渡中的宽度作为断言基准。两项 Git 历史纯函数测试更新为实际
仓库根路径，修正旧夹具在授权仓库定位阶段提前失败的问题。

经正式只读远端预检及平台会话定位，在对应活跃 Runtime 容器核验两项
Git 状态。hq-calculator-option 的 daily 相对本地 origin/daily 领先6项，
含当天2项及历史4项 merge；hq-service-usoptioncalcore 领先8项，含当天
2项及历史6项 merge。两项工作树干净，均非浅克隆。实时 ls-remote 因
非交互命令缺少 Git 用户名认证失败，未能判定远端最新分支指针；本地
跟踪引用与当前服务器状态的差异仍待取得有效认证后核对。

验证通过8项定向浏览器回归（底部／历史、全屏、手动滚动及正式过程事件
追加）和3项 Git 历史／同步纯函数检查。Web typecheck、定向 ESLint
（排除原文件已有的两项 react-refresh 导出警告）、diff 检查通过。
额外尝试的旧 product-flow 顶层会话用例因导航仍匹配“Agent 会话”而超时，
未到达 Git 断言；未宣称完整 E2E 通过。唯一 Alembic head 为
0200_message_model_changes，任务无 CURRENT。修复待 Web 发布，无后续实现切片。

### FIX-CASE-NAV 场景会话隐藏后的导航抢占 — DONE

2026-11-05 复现从场景协调会话切换至 AI 工作台后，地址被改回场景会话、
页面却显示节点中心的问题。RetainedPages 保留后台场景页挂载，其共享会话
工作台仍读取全局 URL。切换后旧宿主无法从 /agent 解析自身 binding，自动
选中首条场景会话并执行导航，而 App 的 view 仍为 agent-workbench，最终触发
节点中心兜底。自动选中与无效会话路由恢复现均要求当前宿主页面处于前台。

新增两项定向浏览器用例，覆盖会话目录已加载与离开后请求才返回。修改前
两项均重现地址／页面错位，修改后两项通过，并检查经过轮询周期后地址、
顶部选择和可见工作台一致。Web typecheck、新增测试 ESLint、diff 检查通过，
唯一 Alembic head 为 0197_case_pause_reason，任务无 CURRENT。

额外十二项既有浏览器回归三项通过、九项失败。全部九项已在独立的
bd3160fa 未修改源码服务器对照复现，涉及场景文案／启动按钮断言、会话
回复读取、隐藏 DOM 定位及流程列表旧夹具。工作台 ESLint 的未使用 Plug
与 bootstrap 依赖提示亦在 HEAD 原源码复现。本片完成导航抢占修复，页面
导航由本次两项隔离 API 专项验证，正式发布验收见下。

#### FIX-CASE-NAV Web 发布验收

2026-11-05 正式 Web 预检、commit-bound 最小上下文和发布收尾通过，发布
0f55feb63a15fd6cee494659747a048e657c1f59。源码归档 SHA-256 为
cec9946c663dfb4e4c6c0e46db8dbe9e2d4199df10d659e156682fbe8a8efce4，
linux/amd64 Web 镜像 ID 为
sha256:7d80506129791e319fefea6655408840294992661832a5fc27c0831338c2392a。
保留旧 Web 回滚镜像及服务日志，定向 recreate Web 后 revision 与 HTTP
健康通过。服务器配置哈希及其余 47 个容器的镜像和启动时间复核通过。

公网首页、Agent 深链、根登录页和 API 鉴权边界通过，HTML、入口 JS／CSS
与会话工作台 JS／CSS 共五项资源的 SHA-256 与实际运行镜像一致。全新
Chromium 的平台登录页、Agent 深链与根登录页通过，应用 JavaScript 错误
为零，两个 API 请求均带部署前缀。以实际运行镜像静态资源及隔离 API
夹具执行本片两项交互回归通过，71 个 API 请求均带部署前缀。

remote-release-finish 完成四项过期受管上下文及一个精确 Web 历史 tag
回收，保留 24 小时上下文、实际引用和每仓库一个回滚镜像。收尾后 Web
revision／健康、API／stream-api 健康与 readiness、服务器配置及 47 个保护
容器再次复核通过。交互验收使用隔离夹具，真实业务资源未参与写入。

### OPS-87-CS 会话管理事件数与累计 Token — DONE

依赖 OPS-86 DONE。用户明确选择同时展示完整历史事件数与累计 Token，并支持
按统计值排序。OpenHands 正式 ConversationInfo 暴露事件日志计数，复用后台
用量同步写入用户隔离投影，管理列表一次批量读取。验证旧数据未知态、零值、
归档／工作区／用户隔离、排序与分页。未知统计显示 —，零值保留，
升降序均将未知置后，筛选后先排序再分页。后台计数以原生累积日志为准，
使用条件 UPDATE 防止迟到快照回退，不读取或保存完整历史正文。

SDK 固定来源 366cd8ecf0f833705f6b92957621905af5b85d8a 已合入 baseline。
四包仍为 1.54.0，新增 conversation_stored_event_count_v1；新快照持久化计数，
旧快照只由原生 EventLog 文件名索引补齐，保留压缩与分支历史。源码归档
SHA-256 为 af2a07ff01b94117fd5bf2e43dbf3acc47ef9f2a9b203cdb3c096e033c42c8f6。
固定源码 65 项及合并 baseline 67 项定向测试通过，SDK 变更文件 hooks、
TypeScript lint／build／coverage／format 检查通过。baseline 动态属性全量
hook 命中既有 build/lib 生成目录，改对本片两个 SDK 源文件检查通过。

独立 PostgreSQL 实跑完整迁移链及 7 项定向测试通过，覆盖归档与用户隔离、
零值／未知、跨连接迟到快照、0194 downgrade／upgrade 保留原记录及源码锁。
Alembic 唯一 head 为 0194_conversation_event_count。会话管理 Playwright
14 项通过，Web typecheck、受影响 ESLint、production build 与 diff 检查
通过。窄屏布局检查通过。正式发布验收如下。

#### OPS-87-CS 正式发布验收

2026-11-04 正式 runtime 预检与 Web／platform commit-bound 最小上下文通过。
发布提交 b07b8e680fab8cd845f09f6fdb9f39b4919e84e8，包含实现提交 f1e0b36d
及探针来源常量修正。首次镜像构建由来源一致性断言拒绝旧探针常量，
修正后重新从已提交版本构建，完整契约及独立 network=none 探针通过，
含事件数在 fork／恢复后的契约验证。

实际 linux/amd64 镜像如下。

- Runtime sha256:6939d9a0afe593f5cf4eb945e4d8f22fe38c833d0d89221982d801c23c12647f
- Platform sha256:555165b4bdb28174803d08ff95f59b9b8744991d6b8bea2b9b10f24a08e45817
- Web sha256:d81d74506c7cb07b57b2362de98a1c7ce7caa2ce2c280f12ec03758ca0cf501f

迁移退出码 0，唯一 head 为 0194_conversation_event_count；API、stream-api、
Worker 和 Web 同步更新并通过健康验证。Runtime 原生活动门禁为空闲，
服务器侧保留原状态备份与回滚镜像，通过正式 replacement 恢复至 generation 54。
实际运行 digest、四包 1.54.0、server_info.build_git_sha、provenance、归档 SHA
及 conversation_stored_event_count_v1 一致。326 个原生会话 ID 与持久挂载
保留，原会话恢复后正式计数 411。33 个保护容器的镜像和启动时间、配置
哈希核验通过。

通过用户认证的正式只读接口核验两个新字段，当前根组 102 条记录中
100 条已有累计 Token。实际读取样本回填 113 个事件及 3979914 累计 Token，
后台同步亦已回填其他会话；其余未知统计继续由后台渐进补齐。

公开首页、Agent 深链、根登录页、鉴权边界及四个静态资源哈希验证通过。
本机直连公开静态代理返回 502，改用 SSH 只读取得运行镜像的同版资源，
并以已验证的公开资源哈希确认一致。隔离模拟用户／API 的已发布前端
浏览器专项通过，覆盖两列升降序、未知置后、跨页排序、选择不串扰、重置、
1024 布局、全部 API 使用部署前缀与无 JavaScript 错误。远端 Chromium CLI
直连 smoke 超时，已停止本片自建探针容器；该额外检查不记为通过。

Web 与 platform 的 remote-release-finish 成功，上下文回收候选均为零，
精确回收三个旧镜像的历史 tags，保留 24 小时受管上下文、实际引用和每仓库
一个回滚镜像。收尾后再次验证版本、健康、资源哈希、generation、来源、
原会话读取、配置与保护容器通过。

本片在隔离分支 codex/conversation-size 实施与发布。收尾时主分支已并发
提交 7801771b 的大模型配置 OPS-87，因此本片跟踪标识补为 OPS-87-CS；
既有提交与发布资产中的 OPS-87 指向本会话统计切片。后续合并时，原本未提交的
模型 Provider 用量查询迁移已改为 0195_model_provider_usage_query，并衔接于
线上已应用的 0194_conversation_event_count 之后，以保持唯一 Alembic head。
会话统计代码与验收记录现已合并至 feat/refactor。

### OPS-87 大模型配置单行列表与详情信息布局 — DONE

2026-11-04 按用户请求完成。服务列表将名称与连接状态收为单行，保留名称打开
详情、行空白区域勾选、搜索与分页。测试连接、Codex 登录／断开、编辑和删除
统一置于详情右上角，测试反馈在详情顶部按服务独立呈现。

连接配置与上游预算并排展示，补充认证方式、调用协议和创建／更新时间。
模型表展示启停数量、推理档位、默认推理档位及上下文窗口，缺失模型元数据
明确显示未提供；沿用现有 API 数据与按需预算查询。窄屏调整为纵向概览，
模型表在自身容器内滚动。

Web typecheck、受影响 TS／E2E ESLint、diff 检查通过。模型布局及设置管理
定向 Playwright 共 8 项通过，含 1920／1440／1024 宽度单行布局、右上角操作、
服务切换反馈隔离、预算查询、模型配置、Codex 登录／断开与批量删除。
该切片验收时 Alembic head 为 `0193_case_copy_stepwise_execution`，无迁移变更。
验收使用受控 API 响应与本地 Chromium 页面。

### FR-706 最终回复后的新消息直接发送 — DONE

依赖 OPS-86 DONE。未完成轮次恢复只检查最新用户轮次，正式结束判断统一
使用最新正式用户轮次，避免本地 activeTurnEventId 指向旧分支时重新开启
运行状态。新消息 POST 到正式用户事件可读之间继续由原提交交接门控管理。

新增四项受控 Chromium 回归覆盖 Workspace／Flow Node 的首屏和运行中
REST 恢复。原实现先于“最终回复后暂停按钮消失”的断言复现失败；修复后
四项均验证新消息实际 POST、队列为空、单一用户气泡和提交交接运行态。
另十项相关既有回归通过，覆盖运行中排队、调整方向、message_complete、
最终回复不可降级、Goal 循环和异常／暂停交接。

扩展检查有四项既有失败，在未修改的 HEAD e6e182ec 隔离 Web 上均于相同
断言复现。其中两项为旧会话返回后的正式回复可见性，两项为子任务摘要
旧文案断言。Web typecheck、新增测试 ESLint、diff 检查和 CURRENT 唯一性
通过；唯一 Alembic head 保持 0193_case_copy_stepwise_execution。
本片实现验收为本地前端与受控 API 行为，正式 Web 发布验收如下。

#### FR-706 Web 发布验收

2026-11-04 按用户授权完成正式 Web 预检、commit-bound 最小上下文构建、
定向服务更新与受管发布收尾。发布提交为
36df3b290166ccd43cce740d1b918be0b2f6d5f6，源码归档 SHA-256 为
e439250c2fb04a48c35a54c8bdfdb60ec82c21b6cfc9def3da27543ff7e9443d。
实际 linux/amd64 Web image ID 为
sha256:153860b6968692767e19fe5fbca9d6eafaad25575cd2234fdb1f739cc2a20b5f。

服务器侧保留旧 Web 镜像回滚 tag 与服务／构建日志，仅定向 recreate Web。
实际镜像 revision、Web HTTP、API／stream-api health 与 readiness、Worker
和 Provider 健康通过；47 个保护容器的镜像及启动时间、服务器配置哈希
核验通过。公网首页与 Agent 深链返回相同 HTML，入口 JS／CSS 和工作台
模块 SHA-256 与运行镜像一致，前缀 API 未认证入口为 401，根登录页可读。

通过本机只读静态资源代理加载实际已发布资源，受控 API 的五项浏览器回归
通过，覆盖两类宿主的首屏／REST 恢复与 message_complete 后再次发送。
另两项全新浏览器上下文验证首页／会话深链登录入口、前缀 API 请求和
无 JavaScript 错误。浏览器行为验收使用隔离模拟身份与响应。

remote-release-finish 成功，受管上下文回收候选为零，精确回收一个旧
Web 历史 rollback tag，保留 24 小时上下文与每仓库一个回滚镜像。收尾后
再次核验正式版本、资源哈希、服务健康、47 个保护容器和配置哈希通过。

### OPS-86 长会话历史渲染与事件索引优化 — DONE

依赖 FR-705 DONE。2026-11-04 按用户请求优化持续上拉直至全部展开的长会话。
每个 transcript 共用一个 IntersectionObserver，按实测高度卸载视口外轮次正文，
保留浅层占位及正式事件身份；最新轮次、编辑／搜索／引用目标和活动文本选择
保留挂载。高度与原生详情展开状态按稳定 renderKey 保存，随 binding 的阅读
快照恢复；已完成过程详情首次展开前延迟渲染。共享正式 parent 链的归属索引，
缓存祖先解析，移除每轮重复全历史扫描及普通分支的无效祖先遍历；事件排序
改用迭代遍历，保留原有顺序与环保护。

受控 Chromium 完整展开 180 轮、540 个事件及 11 页历史，视口附近仅挂载
8—9 轮正文，节点数约 729—797；同一数据的未修改版本有 13141 个节点。
验证搜索跳转与高亮、历史阅读位置、展开状态、会话往返、1024／1440 布局；
12000 个深链事件的排序及环保护通过。另覆盖运行中正式文本增长、历史
退让与父链桥接、乱序事件、消息双身份及 Workspace 增量 hydration。
共 30 项不同定向检查通过，最后 7 项发布回归通过。

扩展检查有 10 项既有失败，均在 HEAD 9bac1c2f 的隔离未修改 Web 上同位置
复现，未改断言或计为通过。其中 1 项查找旧导航名称，7 项为 Flow Node 的
全局重复元素严格断言，2 项为旧会话返回后的正式回复断言。
Web typecheck、新模块／事件排序／测试 ESLint、production build、diff 检查
通过。两个既有大组件原有 3 条 ESLint 诊断与 baseline 对比一致，构建仍有
既有 topbar CSS 语法及大 chunk 提示。唯一 Alembic head 保持
0193_case_copy_stepwise_execution。Web 发布验收如下。

#### OPS-86 Web 发布验收

2026-11-04 正式 Web 预检、commit-bound 受管最小上下文与收尾通过。
发布提交 `4981e7d8649c1f7fc3377d03c41fbd93eb03e7c8`，源归档 SHA-256 为
`05db914dd9fe57e7c5f461952df18764de14b10dffb1267eb98195b81c792ddd`。
实际 linux/amd64 Web image ID 为
`sha256:7595a8e8ea8539de20af8daaf639688ee8fbbbc65e1d504d4e3ea4ceef22d817`。
保存旧镜像回滚 tag 和服务日志，定向 recreate Web；实际 revision、HTTP、
API／stream-api health 与 readiness 通过，37 个保护容器的镜像和启动时间、
服务器配置哈希核验通过。

公网 HTML 与 Agent 深层路由一致，两个入口资源及工作台模块的 SHA-256
与运行镜像一致，模块含本次窗口化实现，两项 API 鉴权边界为 401。
三个全新 Chromium 登录／深层路由／根登录页检查通过。

经本机只读静态资源代理加载实际已发布 Web，以独立模拟账号及受控 API
重跑完整长会话专项，全部 180 轮历史展开后挂载 8 轮正文、729 个页面节点。
搜索、高亮、历史阅读锚点、工作过程展开／恢复、会话往返、1024 布局均通过，
无页面 JavaScript 错误；39 项 API 请求使用部署前缀，根 API 请求为 0。
该结果验证已发布前端与浏览器交互，真实用户历史和模型未参与负载验收。

remote-release-finish 已回收两个过期且无引用的受管上下文及一个精确旧 Web
历史 tag，保留 24 小时上下文、实际引用和每仓库一个回滚镜像。收尾后再次
核验版本、健康、资源哈希、服务器配置和 37 个保护容器通过。无后续实现切片。

### FR-704 Fork 后摘要模型凭据持久化与实际压缩回归 — DONE

依赖 FR-585、OPS-12 DONE。固定线上源码 `73e3cd8e` 的故障为原生 Fork
创建临时 LocalConversation 时遗漏 cipher，模型凭据落盘被脱敏；重新加载后
主模型切换恢复自身凭据，而摘要器与主模型的 stream／stream_idle_timeout
差异阻止摘要模型跟随更新。实现已在同一固定源码上完成最小修复：本地
Fork 继承原 cipher，Agent Server 显式传入目标会话 cipher；默认摘要模型
跟随切换时忽略两项传输差异，并重新校验摘要器以正确应用流式要求。
独立摘要模型的模型与认证配置继续参与身份比较。

不可变修复提交为 `9bf1678d86ca51b334c51f3f97677585e5b1064e`，已通过
`842fefa` 合入 SDK baseline；本次 source lock 固定该纯修复提交，避免携带
baseline 中其他后续变更。四包保持 `1.54.0`。源码归档 SHA-256 为
`4481e401c09c23b88402807b99d46bbda8f7e998524d858ee1d35deb5c3a0ab9`。
同步更新 Dockerfile 构建身份、平台固定身份、provenance 和架构断言。

固定修复源码的 SDK／原生服务定向回归共 60 项通过。新增真实 TCP HTTP
回归覆盖事件边界 Fork、持久状态重载、模型切换、原生 condense、正式
Condensation 事件、再次重载、历史保留及继续回复；服务级共用 cipher 与
每会话独立 cipher 两种方式均通过。相同 HTTP 回归在旧固定源码上于
condense 复现失败。baseline 合入后的 54 项定向回归通过。
模型响应使用确定性替身，此结果不代表线上真实模型验收。

不可变归档校验／提取、五项无数据库 source supply／架构检查、Python
语法检查、目标 Ruff、SDK pre-commit、diff 检查通过。baseline 的动态
属性扫描改用全部 Git 跟踪 SDK 源文件，以排除原有 build/lib 副本的扫描
干扰，其余 pre-commit 检查通过。新增镜像探针在固定源码下独立执行通过，
要求 Fork 重载和切换后确实生成摘要且正式历史保留。完整固定镜像构建、
镜像内完整契约和实际独立 Agent Runtime 同步由 OPS-85 验收。
当前 Alembic 唯一 head 保持 `0193_case_copy_stepwise_execution`。

### OPS-85 Fork 压缩修复 Runtime 发布与线上验收 — DONE

依赖 FR-704 DONE。用户明确要求开始发布切片，并验证已有受损会话是否恢复。
2026-11-04 以提交 `ffd567cc04dfe809afcd4245c09ad734ed545178` 通过正式
runtime 预检，从 commit 归档的最小输入构建 linux/amd64 Runtime 镜像。
构建内完整契约及独立、无网络、无业务挂载的镜像契约均通过，包含 Fork
凭据重载、模型切换和实际生成原生摘要的探针。实际 Runtime image ID 为
`sha256:8042dd4cbb1e367fd4cf61003174d7cf67fa1871c542bece76567a213614c459`。
四包均为 `1.54.0`，实际 `/server_info.build_git_sha`、provenance 和 source
lock 一致固定 `9bf1678d86ca51b334c51f3f97677585e5b1064e`。

用户同时询问后续终端环境能否采用新 Runtime。本片同步构建平台镜像
`sha256:64872c1633cd422e406269ee8a504b0eed9887bc49c71a69bf4bcbbf954f5ef5`，
由受管 platform 最小上下文构建并冻结完整 revision。API、stream-api、Worker
和 Runtime Provider 全部同步至同一提交及源码身份。终端创建 seed、OpenHands
原生 Runtime builder 和独立 Agent Runtime 的实际配置均解析到上述 Runtime
digest，终端入口验收覆盖配置与构建身份。后续发布的新环境版本按此固定
源码执行正式打包，既有环境版本及 FlowRun 仍由各自冻结快照决定。

首次活跃会话门禁发现运行项，等待结束后再次检查全部受影响 Runtime，确认
无 running／starting／executing／stopping 才继续。服务器侧完成受保护的
原生状态备份与回滚镜像保留，Compose／env 哈希验收通过。正式 migration
退出码为 0，唯一 head 为 `0193_case_copy_stepwise_execution`。受影响常驻
服务定向更新后健康检查通过，再通过平台正式 replacement 将独立 Agent
Runtime generation 51 更新为 52，恢复 ACTIVE／可写。322 个原生持久化
目录、既有 Binding 的原 native ID 和全部持久挂载验收通过，33 个保护
容器的镜像及启动时间核验通过。

线上新建 Fork 使用真实模型完成压缩，已读取正式 CONDENSATION_REQUESTED
和 CONDENSATION_COMPLETED 事件。原生当前 View 从 49 个事件降至 24 个，
可信 token 指标从 100926 降至 67211；源会话正式事件保留。压缩后发送
独立验收消息，收到正式 assistant 最终回复并恢复 COMPLETED。原受损 Fork
也经正式接口重试，Worker 任务最终为 DEAD，受保护 Runtime 日志继续报告
`Summarization LLM call failed`／`Missing credentials`，其摘要器 api_key
仍为空，而主模型凭据和父会话摘要器凭据仍有加密值。该已有会话尚未恢复
压缩，后续由 FR-705 处理认证恢复。

受管 `remote-release-finish` 完成，随后 API／stream-api 的 health、readiness、
Worker、Provider、Runtime 实际身份及配置哈希再次验收通过。保留服务器侧
受保护状态备份、失败日志、24 小时内受管上下文和受管回滚镜像。临时资料
仅保存在忽略目录及服务器受保护发布上下文。本片只补记实际发布与验证结果，
文档 diff 及 CURRENT 唯一性检查通过。

### FR-705 已有受损 Fork 摘要模型认证的正式恢复 — DONE

依赖 OPS-85 DONE。2026-11-04 完成原受损 Binding
`b3a07bbd-eb2b-4f24-ab80-76d71528e3f4` 的认证恢复、真实压缩和继续对话验收。
原生 `switch_llm` 正式接口增加显式、可发现的缺失摘要器认证恢复选项。
LocalConversation 在原生状态锁内核对摘要模型完整配置，仅允许 API Key
缺失时补齐，保留摘要策略和既有用量，拒绝配置不匹配及运行中恢复。
EventService 在线程生命周期边界执行恢复，响应返回安全的认证存在标记。
平台公开恢复动作只解析当前用户 Binding 的供应商与模型，不接受调用方
提供的认证或模型配置，并拒绝活动压缩任务及忙碌会话。

纯修复源码固定为 `4c563c0f96700b6b331c4a70cd244b287749e980`，经
`8a7cafb69` 合入 SDK baseline；`46ba1f9` 适配 baseline 后续测试夹具。
Runtime 归档 SHA-256 为
`08039bd770dcaf6b5fbb289a862577b0eb1776d49106177575643c03ae5138ff`，
四包保持 `1.54.0`。固定修复源码定向回归 59 项、合入后的 baseline 定向
回归 63 项、平台适配器回归 4 项、源码供应链／架构检查 6 项通过。
新增真实 TCP HTTP 回归覆盖恢复拒绝、重复恢复、持久重载、实际摘要生成、
原历史保留及继续回复。镜像探针覆盖缺失认证恢复后持久重载和实际生成摘要。
SDK 定向 pre-commit 通过；baseline 原有 build/lib 副本干扰动态属性扫描，
改以全部 Git 跟踪 SDK Python 文件验证通过。平台 adapter 类型检查仍有
42 条既有诊断，与改动前逐条消息一致，无新增诊断；四条既有行长问题
保持原范围，受影响文件其余 Ruff、Python 语法及 diff 检查通过。

发布输入绑定 FlowWeave 提交 `c9d9627ddbd65df2ad4c042c06bad8f34b1f7cbd`。
正式 runtime 预检、受管 platform 最小上下文、linux/amd64 镜像构建、构建内
及独立无网络完整镜像契约均通过。Runtime 实际 image ID 为
`sha256:130a14ec283d8faf704b8d1a155f82afa659f2218a4a36cedbc9cad99e6dc33c`，
平台 image ID 为
`sha256:86bf0e5f90f5b27640ff708c23e19906bcbb9c1bab049c195b90026309dc6f16`。
API、stream-api、Worker、Provider 全部使用同一发布提交；终端 seed、原生
Runtime builder 和独立 Agent 镜像引用均解析为本次 Runtime digest。

全部受影响 Runtime 的正式活动分页门禁无运行项后，服务器侧完成 323 个
原生会话目录备份和回滚镜像保留；迁移退出码 0，唯一 Alembic head 为
`0193_case_copy_stepwise_execution`。通过平台正式 replacement 单次受理，
独立 Agent Runtime generation 52 更新为 53，恢复 ACTIVE／可写。
实际容器 digest、四包版本、build_git_sha、provenance 和恢复 capability
与 source lock 一致；原 Binding、原 native ID、工作区、持久挂载及全部
323 个会话目录保留，33 个保护容器的镜像和启动时间核验通过。

在原 Binding 通过平台正式恢复动作补齐认证，随后正式压缩任务
`996ce01a-9087-40e2-9ad5-0f118ae1fef3` 为 SUCCEEDED。读取到正式请求事件
`a2f75afa-178b-4bc4-bda7-038850391420` 和完成事件
`5f9a3c44-e0bd-4bb8-9c06-27fc2e53bbf1`。真实模型生成摘要后，当前 View
从 318 个事件降至 159 个，可信 token 从 409661 降至 193095。
压缩后读取到的原有 320 个正式事件逐项一致。

继续在同一原会话发送一条仅文字验收消息，正式用户事件为
`167c3e66-2c9d-4a92-a18b-6f854f20de12`，assistant 最终回复事件为
`b5a86d21-06d3-416e-8320-b67426aa625c`，正文为“FR-705 原会话恢复验证通过”。
正式结果为 COMPLETED，最终 hydration 为 ready／finished，当前 View 为
161 个事件、193160 tokens。最终分页包含 324 个正式事件；原事件 ID 与
正文保持，仅上一条最终回复的展示投影 final_reply 随新轮次正常更新。
服务器侧对照备份核验 377 个原生正式事件文件，全部内容哈希一致。
摘要器 Key 已加密持久化；恢复操作本身保留主模型和摘要配置。正常续聊入口
按既有逻辑更新 primary usage_id 和摘要器 stream_idle_timeout，模型、
供应商、摘要策略及工作区身份核验一致。

受管 remote-release-finish 完成，收尾后 API／stream-api health 与 readiness、
Worker、Provider、Runtime 实际身份及服务器配置哈希再次验收通过。
保留受保护备份和回滚镜像，临时证据只在忽略目录及服务器受保护发布上下文。
CURRENT 唯一性核验通过；本片完成后停止，下一可执行切片为 OPS-84。

### OPS-12 独立 Agent Runtime baseline 同步升级 — DONE

用户明确授权将独立 Agent Runtime 同步到受治理 baseline，并要求后续每次 baseline
更新都同步升级该 Runtime。目标使用当前已提交 source lock：`73e3cd8e`／四包 `1.54.0`，
不将浮动 baseline 后续开发直接作为本次发布输入。只读诊断确认旧 generation 50
运行 `d3a9a1f9`／`1.49.5`，缺少 `conversation_dynamic_context_v1`，因此平台在写入
新增认证前以 `AGENT_CREDENTIAL_CONTEXT_UNSUPPORTED` 拒绝同步。

AGENTS 与部署文档已加入 baseline 发布必须同步独立 Agent Runtime 的规则：镜像构建
不是收尾，必须经活跃门禁、正式 replacement 和实际容器身份／原会话恢复验收；
仍有运行会话时明确保留未完成状态。同步纠正 AGENTS 中过期的上游锚点与四包版本。
已有 FlowRun 的冻结镜像与 Environment Version 不因此改写。

实际升级完成于 2026-10-27。发布输入绑定已提交 FlowWeave
`40dad3e9f120b3fbb07fe77f9eca1a9a575a9dd5`，正式 runtime 远端预检通过。
服务器已备有与当前 source lock 一致的 linux/amd64 镜像，本片复用该不可变镜像，
未声称重新构建。实际 image ID 为
`sha256:280d92c5711e442eb77a65002ffb5e52571089f907e74a5678134e975125ca80`；
provenance、四包 `1.54.0`、`/server_info.build_git_sha` 均与锁定
`73e3cd8e4d74ff30c9ed794baf72d977800509d7` 一致，源码归档 SHA-256 为
`5fcd3fc5e628572a7e223c954e8fd792b78d768f1d8eba9419a4d88d6490308a`。
镜像内 contract_check.py SHA-256 与本提交输入相同；隔离、无网络、无业务挂载
的完整固定镜像契约通过，包含 late-secret 注入后动态认证目录进入模型上下文、
Secret 不出现在目录正文、正式历史事件不改写和命令环境按需解析 Secret 的探针。

首次门禁存在运行项，未切换；用户随后明确暂停会话并要求直接部署。备份前与
切换前再次确认全部 619 条 OpenHands 原生会话均无 running／starting／executing／
stopping。服务器侧保留权限受限的原生持久状态备份和旧镜像 rollback tag；备份
SHA-256 为 `fb9035d52e84a7fb4188bb839457fae31f7171e6acc5f6a146ebb8371337f968`，
不复制业务状态或私有配置进入仓库。通过正式平台 Runtime replacement 单次受理，
generation 50 升为 51，恢复 ACTIVE／可写；未直接操作数据库 generation。

升级后实际容器 digest 与验证镜像一致，四包／源码身份／归档 provenance 核对通过，
`conversation_dynamic_context_v1` 已存在。617 个 binding 的用户、Runtime Session、
原 conversation ID 和工作目录身份摘要不变；619 条原生会话及状态计数保留。
原目标会话的正式 event id 可读取；平台返回的 79 个原正式事件逐项相同，cursor
不变。全部持久挂载的来源、目的及读写属性不变。其余 37 个运行容器的 image
和 StartedAt 不变，api／stream-api 的 health／readiness 通过，Alembic 唯一 head
仍为 `0176_agent_temporary_services`。未更新服务器 Compose／env、Provider 或平台
镜像，没有向业务会话发送、继续或重放消息，也未修改用户实际认证的同步选择。
新增认证路径以实际镜像的 capability 与隔离完整契约验证，未冒称真实业务认证操作。
文档 diff／CURRENT 唯一性检查通过；当前与下一可执行切片均为 NONE。

### FR-703 内置浏览器大模块响应与错误可读性 — DONE

依赖：FR-630 DONE。实际预览入口和 CasesPage 返回 200，但其依赖的工作台模块
被 2 MiB 代理上限拒绝，返回 AGENT_BROWSER_RESPONSE_TOO_LARGE；错误响应缺少
CORS 头，浏览器最终只报告动态模块加载失败。本片已将单响应预算调整至有界的
16 MiB，同步子进程读取、Base64 传输和解码检查；为已授权预览的错误响应保留
隔离与 CORS 响应头。保持所有权校验、只读 loopback、超时与连接并发限制。
真实 HTTP 回归验证 3 MiB、恰好 16 MiB、超限拒绝和后续连接可用；正式 API
验证 413／502／503 响应保留 CORS、禁缓存和 sandbox 隔离，普通平台 API 不获得
预览 CORS 权限。传输／预览／用户隔离定向套件 19 项通过，错误边界用例在闭包
静态检查修正后单独复测通过，不累加用例数。真实 Vite 的大于 2 MiB 懒加载模块
经正式代理管线在 Chromium 隔离 iframe 渲染成功；该 1 项 E2E 使用本地 HTTP
与受控 Docker exec 替身，不代表生产原会话已恢复。Web typecheck、受影响 E2E
ESLint、Ruff、目标传输／预览模块 Pyright、diff 与切片状态检查通过。唯一
Alembic head 为 0176_agent_temporary_services，本片无迁移或 OpenHands 修改。
不发布或替换 Runtime；线上生效仍需独立预检、Runtime 范围发布和活跃会话门禁。
当前与下一可执行切片均为 NONE。

### OPS-08 一天构建保留与单版本回滚维护 — DONE

依赖：OPS-07 DONE。按用户明确授权，平台／Web 各保留当前与一个不同版本回滚镜像，
构建资产超过 24 小时且无实际引用／近期写入时回收；将已核验历史源码／导出包和
显式开启的 24 小时 dangling BuildKit 缓存纳入原定时任务。业务数据、环境镜像、
HOME、卷、工作区和备份保留。实施、定向验证后以固定提交更新同一目标并实际执行，
复核所有容器、持久资产、配置与健康状态。当前无后续重构切片。

本地 28 项定向测试、Python 3.9 目标 Ruff、Bash 语法及 diff 检查通过。线上新策略
只读预览为 21 个受管目录、16 个历史构建资产、93 个平台／Web 镜像与约 16.2 GiB
过期缓存。已记录容器、挂载、卷、备份与配置不变量；准备固定提交安装和实际验收。

首轮固定提交 `3e0e571` 已安装执行成功：删除 21 个受管目录、16 个旧构建资产和
93 个历史平台／Web 镜像；Docker 报告回收 1426 个缓存记录、21201723824 字节。
文件系统净增加约 10.8 GiB 可用空间，不能将缓存层报告重复累加为实际释放量。
48 个容器的 ID／image／StartedAt、卷、Compose／env、备份元数据与业务数据根
身份一致，health／readiness／Web HTTP 通过。复核补齐旧源码的一至两层解包目录
和显式历史 releases 子目录；只含空白 .gitkeep 的源码占位目录可识别为非业务
数据，真实工作区文件仍拒绝。扩展后本地 31 项测试与 Ruff 通过。

最终固定脚本提交 `e95220d59070a3837329417f80acc9e31171d6e1` 已安装，四份
线上脚本／unit SHA-256 与该提交逐项一致，配置目标与正式预检一致且启用缓存维护。
补充实际删除 13 份旧构建资产，回收 7 个缓存记录、42680812 字节。两轮累计删除
21 个受管目录、29 个历史构建资产、93 个历史镜像，Docker 报告回收 1433 个缓存记录、
21244404636 字节；镜像／缓存共享层不可与目录或文件系统释放量重复相加。
从本次维护前到最终复核，文件系统可用空间由约 45.6 GiB 增至 58.1 GiB，净增
约 12.5 GiB；已用约 140.8 GiB。31 项本地专项、Python 3.9 源码解析、Ruff、Bash
语法、diff 与任务状态检查通过；Alembic 唯一 head 仍为 0174_agent_workspace_user_defaults。

最终只读审计：过期受管上下文、历史构建资产和镜像候选均为零；保留七份未满一天的
受管上下文。另有约 277 KiB 缓存记录仍由 Docker 原生 dangling GC 的依赖边界保留，
不通过文件删除强制绕过。平台／Web 的额外镜像若仍有容器或其他仓库 tag 引用继续保护，
只对独立可回收历史版本执行单回滚策略，未清理 Environment／Runtime 镜像。

48 个容器 ID／image／StartedAt、卷、Compose／env、备份元数据与业务数据根身份在
整个维护前后相同，API／stream-api health/readiness 与 Web HTTP 通过；挂载条目按
稳定顺序归一后在首轮完成至最终复核一致。首次摘要未归一挂载列表顺序，不能将其
原始散列差异误作挂载变更。没有重建生产容器或删除业务持久数据。
任务 Result=success、ExecMainStatus=0，timer enabled／active，下一次北京时间
2026-10-27 03:34:24，之后每天 03:30 起随机延后十分钟。安装保留上一固定版本及
配置备份；未创建新的并行定时任务。当前与下一可执行切片均为 NONE。


### FR-702 远程收起侧栏与草稿默认配置合并发布 — DONE

依赖：FR-701 DONE。按用户明确授权拉取远程 feat/refactor 至 `d878a44a`，
保留本地 `3e77df74` 及其祖先。远程两个提交均只修改 Web；实现自动合并，
浏览器测试发生一处文本冲突，保留本地侧栏／草稿／配置保存用例和远程新增的
默认能力／认证继承用例。同步更新旧草稿导航测试：主页切换侧栏，恢复草稿应
点击显式恢复入口，不再假定主页按钮自动离开既有会话。

合并验证：Web typecheck、受影响 TSX／测试 ESLint、diff 检查通过。九个不同
Chromium 定向用例通过，覆盖配置保存与继承、草稿恢复、侧栏保持、悬浮信息卡、
工具区域伸缩和浏览器启动页；旧草稿用例首次因过期导航预期失败，更新后单独
复测通过。使用受控 API／WebSocket，不记为真实模型业务验收。Alembic 唯一
head 仍为 `0174_agent_workspace_user_defaults`。服务器实际平台版本已含本地
平台代码，差异仅为 Web，按用户授权继续完成同一切片的 web 发布与验收。
当前与下一可执行切片均为 NONE。

正式发布（2026-10-26）：合并／部署代码版本为
`ec93ce058f5cc0a474f41e5be868a4238fa91997`，原本地和远程 HEAD 均为其祖先。
web 正式预检与 commit-bound 最小上下文 prepare 通过，归档 SHA-256 为
`47d8cf98406e0422543835955fc19e3106df32da1239c407e3990e57c73fe397`；
实际 linux/amd64 Web 镜像为
`sha256:50fc8436effb5ac15fa4a9891c210d9798271403629b14a7ff11e52c585edcc3`，
已核实 OCI revision。保留旧镜像 rollback tag 和服务日志后仅 recreate Web；
Web HTTP、API／stream-api health/readiness 通过，服务器配置和其余 47 个
容器 image／StartedAt 不变；无迁移、Provider 重启或既有 Runtime replacement。

实际部署镜像导出的静态资源以受控 API／WebSocket 重跑上述九项 Chromium
回归，全部通过；浏览器实际加载的 45 个 JS／CSS 文件 SHA-256 与运行容器
一致。此九项与本地用例重叠，不累加，也不记为真实模型执行验收。服务器侧
全新 Chromium 验证公开前缀登录、Agent 深层路由和根登录页，Network 验证
API 请求使用部署前缀、没有根路径 API；两项公开认证 API 均为 401。
remote-release-finish 的版本、健康及容量收尾通过，本次无过期受管上下文或
精确 rollback 镜像待回收，保留各 scope 最近三份成功上下文及引用版本。
收尾后再次复核健康、代码身份、配置及其他容器不变；未操作业务会话、卷、
Workspace 或共享 BuildKit。补记提交仅记录验收，不改变实际部署代码身份。

### FR-701 远程侧栏与草稿修复合并发布 — DONE

依赖：FR-700 DONE。按用户明确授权拉取远程 feat/refactor 至 `3cbdfe69`，
保留本地 `f0005a4a` 及其祖先；远程四个提交均只修改 Web。Git 自动合并无文本
冲突。集成回归发现同路由活动会话双击不再展开折叠工作区，补回同 binding 的显式
定位；普通列表点击继续保持滚动位置。发布范围为 web，服务器已运行本地平台版本，
无需重启 API、stream-api、Worker、Provider 或既有 Runtime。

合并验证：Web typecheck、四个受影响 TS/TSX 文件 ESLint、diff 检查通过，
Alembic 仍为唯一 head `0174_agent_workspace_user_defaults`。已通过 27 个不同
Chromium 定向用例，覆盖点击位置、两类工作区显式定位／折叠、置顶与取消置顶、
增量 hydration、会话引用、文件预览、侧栏卡片、空草稿和附件隔离、文件目录收起
阈值与恢复。最初两个同路由定位用例失败，补齐实现后均通过。旧综合 product-flow
用例在已更名的“Agent 会话”入口超时，未运行到文件目录；已用当前入口的独立用例
覆盖该改动，不将旧综合用例计为通过。以上使用受控 API／WebSocket，不代表真实
模型执行验收。另一个运行中开草稿旧用例补齐现行 hover 操作和标签定位后通过；
首次失败仅在测试入口，未进入业务断言。

正式发布（2026-10-26）：合并／部署代码版本为
`648ca747658078ee43ca90127245808ea8951ead`，原本地和远程 HEAD 均为其祖先。
web 正式预检与 commit-bound 最小上下文 prepare 通过，归档 SHA-256 为
`25463c2fe2cef896dcae9288e8d5314f8bb87c8a0580c966b46449e2254fab9f`；
构建并核实 linux/amd64 与 OCI revision，实际 Web 镜像为
`sha256:24e05da717374d4c235439b4be7ebdb35c93ddfd349c1f25d1f42d5038c61656`。
保留旧 Web 日志和精确 rollback tag 后，仅 force-recreate Web。Web HTTP、API 和
stream-api health/readiness 均通过，服务器配置和其余 47 个容器 image／StartedAt
不变；无迁移、无 Provider 重启、无 Runtime replacement，持久数据保留。

从实际运行镜像导出静态资源，在前缀入口以受控 API／WebSocket 重跑其中 12 项
关键 Chromium 用例，全部通过；浏览器实际加载的 46 个 JS／CSS 文件 SHA-256
与运行容器一致。这些用例与本地 27 项重叠，不累加为不同用例，也不代表真实
模型业务执行。服务器侧全新 Chromium 验证实际公开登录页、Agent 深层路由和根
登录页，两个 FlowWeave 页面均观察到 `/flowweave/api/v1/` 请求且无根路径 API；
两项公开认证 API 均为 401，未向业务会话发送、暂停或重放消息。

正式 remote-release-finish 通过版本、健康和容量收尾，回收一份过期受管 Web
成功上下文，保留各 scope 最近三份成功上下文和引用／回滚版本；精确镜像保留
流程无待删镜像。未清理共享 BuildKit、卷、Workspace 或数据库备份。当前与下一
可执行切片均为 NONE；本地收尾提交仅补充验收记录，不改变实际部署代码身份。


### FR-700 增量会话与远程工作区配置合并发布 — DONE

依赖：FR-699 DONE。按用户授权将远程 feat/refactor 四个提交至 69eec9d7 合并到本地
62a9b331，保留增量 hydration、一体展示与远程 FlowRun 容器控制、正文能力触发、
侧栏切换、工作区默认会话配置。Git 自动合并没有文本冲突；集成复核发现远程默认
认证字段位于共享宿主，改为按用户／工作区唯一的独立表，启用并强制 RLS，认证
选择始终验证当前用户可见性。0173 保持原 revision，0174 不认领旧共享字段，
降级若已有保存配置则拒绝丢弃数据；新会话继承显式空选择或当前用户配置。

验收（2026-10-26）：后端 hydration／OpenHands／缓存 289 passed；隔离临时
PostgreSQL 16.9 完整迁移链到唯一 head 0174，以及双用户默认值、外部认证拒绝、
RLS 读写、bootstrap 原生能力继承和降级数据保护四项通过。Web typecheck 与
受影响文件 ESLint、后端修正文件 Ruff、diff 检查通过。合并后 Chromium 增量八项、
完成恢复四项、标签返回六项及侧栏草稿／正文触发、默认配置继承、FlowRun 容器
暂停恢复三项通过（受控 API／WebSocket，非真实模型执行）。原工作区全模块
测试 42 passed／84 failed，失败涉及旧无 principal 夹具、历史路径与状态预期；
product-flow 两个旧入口／登录夹具超时，不计为通过，当前定向用例覆盖相关合并功能。
正式发布（2026-10-26）：用户明确确认受管服务器并授权直接部署。已提交的合并
版本 `7fd33714f2f7d6af16c7cbb2998750752f23889a` 完成 platform／web 两范围正式
预检及 commit-bound 最小上下文，构建并核实 linux/amd64 和 OCI revision。实际
平台镜像核对五个源码哈希，隔离临时 PostgreSQL 验证空库到 0174、0172 原记录
保留、强制 RLS、空配置降级／重升级；临时数据库已回收。实际 Web 镜像在前缀
静态入口执行增量原子展示八项与默认配置／正文触发／侧栏／容器控制三项，共
11 passed，使用受控 API，不记为线上真实会话或模型执行验收。

正式 migration 成功到唯一 head `0174_agent_workspace_user_defaults`，随后同步
recreate api／stream-api／worker／web；四服务镜像 revision 一致，health/readiness
通过。生产表 RLS 和六种能力约束核对通过，公开 HTML／深层路由／入口资源及
54 个浏览器已加载资源 SHA-256 与运行镜像一致。全新 Chromium 的前缀登录、
深层会话登录和根登录页通过，认证 API 为 401 且没有根路径 API 请求。两个
scope 均完成 `remote-release-finish`，仅执行受管上下文和精确 rollback tags 收尾；
旧服务日志与回滚镜像保留。服务器配置及 43 个非发布容器的 image／StartedAt
保持不变，未重建 Provider 或替换已有 Runtime，会话与持久数据保留。

### FR-699 会话历史缓存与原生增量 hydration — DONE

依赖：FR-698 DONE、FR-692 DONE。保留同标签页已正式 hydration 的历史缓存，仅失效
最新状态；通过 OpenHands 正式 cursor 补读新增事件与同批 readiness／context，避免
重复恢复整轮历史。前端始终保持“正在加载会话”，待历史与增量校验、合并后一次
渲染；游标失效或分支变化时回退正式完整 hydration。两种宿主共同覆盖，不部署。

实现：浏览器将可信历史与 `needsRefresh` 分开保留，运行中或已失效的会话切回时
统一加载，不再先删除历史。两种宿主的 hydration 接受可选正式 cursor，以原生
`read_active_events` 的 HEAD／parent 关系验证并返回新增事件和同批 readiness／context；
跳过重复 reload 与整轮历史补齐。HEAD 与游标相同时直接返回空增量，不查事件页。
响应显式携带 `incremental_from`，旧服务仍返回完整响应时保持兼容。游标不在活动
分支或增量超出读取预算时，仅回退一次完整 hydration；完整分支合并只保留有正式
父链证明的缓存祖先，丢弃旧分支后代。父事件已在缓存时不再重复读取 bridge 页。

前端在历史、增量与同批状态全部合并后一次发布，加载期间旧正文、预览和输入均不
抢先显示；更新失败保留缓存但显示可重试错误，发送／队列仍门控。服务端增量只做
按用户、宿主、binding、Runtime 身份、cursor 和命令 epoch 的在途单飞，不写入完整
current／branch／event 缓存，取消单个等待者不会取消共享读取。首次进入、刷新或
无正式内存快照时仍走完整 hydration。AGENTS.md 同步用户要求的一体展示约束。

验收（2026-10-26）：后端 hydration／OpenHands adapter／缓存回归 289 passed，包含
同批状态、游标失效、未变化 HEAD 零事件请求、并发合并、取消隔离、命令 epoch 与
双用户隔离；使用受控原生响应，不记为实际 Runtime 镜像或模型执行验收。固定 SDK
73e3cd8e 源码核对原生 page_id 与 HEAD 事件身份语义，未改 SDK／source lock。
Chromium 共 41 个不同用例通过：新增两宿主的空增量／新增／分支回退／失败重试八项，
原回复恢复四项，跨顶栏返回六项，缓存／历史／首屏十项，定时与活动／历史引用十一项，
hydration 不可用回退与超时两项。验证加载期间无旧正文闪现、合并后历史与新消息
同时出现、旧分支不残留；使用受控 API／WebSocket，不重复累计重跑结果。

Web typecheck、受影响 ESLint、Python AST、受影响 Ruff、定向 format、diff 和状态／
依赖检查通过。node router 的全文件 Ruff 仍为 HEAD 已有的 13 项 E501，零新增；
保留无关上传路由原格式，仅格式化本片 hydration 函数。Alembic 唯一 head 仍为
0172_case_configuration；无迁移、远端操作或部署。当前与下一可执行切片均为 NONE，
提交后停止。

### FR-698 顶部导航分隔间距收紧 — DONE

依赖：FR-697 DONE。按用户截图缩小固定导航与临时标签分隔线两侧的空白，
只调整该交界的间距，保持标签收缩、窄屏图标模式及横向滚动。
实现：将顶部列间距提取为响应式变量，仅在临时标签交界抵消该列间距，
分隔线左侧固定为 6px，右侧标签内边距同步收紧。无临时标签时仍不显示分隔线。
验收：Web typecheck、diff 检查通过；既有临时标签创建／切换／关闭／刷新恢复的
Chromium 定向回归 1 项通过。受控 API 的浏览器布局检查覆盖 1920／1440／1200／
1024 宽度，分隔线左侧均为 6px，右侧图标间距 10–12px，页面无横向溢出；
1440／1024 截图已核对。本片只修改 CSS，无后端、数据库或 Runtime 变更。
当前与下一可执行切片均为 NONE；按用户授权继续完成本片 Web 发布。

FR-698 发布验收（2026-10-25）：按用户授权仅发布 Web，代码版本为
`37cbc67c6541bead18fabe555f8f542673ee4368`。正式预检与 commit-bound 最小上下文
prepare 通过；源码归档 SHA-256 为
`52c0c08a683f4f3cc64623e03e4eeb7ebcb725f18f817380db5cce96e19b5bd8`，
本地复算与远端一致。实际 linux/amd64 Web 镜像为
`sha256:adc7bfe8bf5ec7b1f46978505e82374279986bb4824aa795aa5c46ffe0cbc4ba`，
OCI revision 与代码版本一致。镜像实际资源和受控 API 重跑同一临时标签用例通过；
四尺寸间距复核均为 6px，无页面横向溢出。51 个实际加载 JS／CSS 的 SHA-256
与线上运行镜像一致；受控回归不替代真实业务或 Runtime 执行验收。

切换前保留旧 Web 日志和精确 rollback tag，仅 recreate Web。Web HTTP、
API／stream-api health／readiness、公开前缀 HTML 和入口资源哈希、未认证 API
401 边界通过；服务器真实 Chromium 验证前缀登录、Agent 深层路由及根登录。
全新浏览器上下文认证请求使用 `/flowweave/api/v1/`，根 `/api/v1/` 请求为零。
其余 47 个容器的镜像和启动时间不变，服务器 Compose／env 摘要不变；
没有修改数据库、Runtime 或业务会话。

正式 remote-release-finish 通过版本／健康门禁，回收一份过期受管成功上下文，
保留各 scope 最近三份成功上下文及所有引用／回滚版本；精确镜像保留审计无候选。
没有清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后复核 Web 版本、健康、
API／stream-api readiness、服务器配置和其余 47 个容器均通过。当前与下一可执行
切片均为 NONE；本补记不改变部署代码身份。

### FR-697 单行流程工具栏与统一场景资料添加 — DONE

依赖：FR-696 DONE。按用户反馈将流程库搜索、新建、删除合为一行并移除全选；
流程目录再次点击收起；场景资料改为统一弹窗，名称与地址输入配合文件导入，
复用 Case 上传接口回填工作区相对路径，保持失败／取消与版本锁行为。
手动资料地址不再限定 HTTP／HTTPS，展示时禁止执行活动脚本协议。
实现：搜索在前、新建与删除在后，工具栏保持单行且移除全选与独立计数行；
原单选复选框、批量删除、复制与画布预览保留。流程目录整行再次点击收起。
资料只保留“添加资料”入口，弹窗使用名称与地址两项，地址旁直接导入文件；
导入成功后显示正式 Case 上传接口返回的工作区相对路径，不按链接协议强制校验。
手动地址作为引用文本保存，活动脚本协议只显示为不可执行文本。保留资料预览、
重命名与移除；导入取消只撤回本次引用，沿用既有文件保留边界，不删除工作区数据。
新场景首次导入先建立场景身份；上传失败保留身份并在重试时复用，避免重复创建。
导入与取消使用当前版本锁，保留表单未保存编辑；弹窗提交阻止冒泡到场景保存，
并提供焦点约束、Esc 取消及回到添加入口的焦点恢复。

验收：Web typecheck、受影响 ESLint、Ruff check／format、diff 检查通过。
11 个不同 Chromium 定向用例通过，覆盖单行工具栏、目录折叠、创建／筛选／删除／
复制、场景路径和会话配置既有行为、四尺寸布局、地址透传、活动脚本不可执行、
上传失败／重试／取消、旧编辑保留、新场景身份复用与工作区相对路径；1440／1024
截图已核对。Case 资料与配置后端套件 12 项通过，含实际临时目录文件往返、符号
链接拒绝、伪造文件与用户隔离。浏览器使用受控 API；SQLite／本机临时目录测试不
替代真实 PostgreSQL、Runtime 或业务上传验收。schemas.py 的 Pyright 与 HEAD
基线同为既存 17 项诊断，零新增；不将其记为 Pyright 全部通过。
Alembic 唯一 head 仍为 `0172_case_configuration`，无迁移或 Runtime 改动；未部署。
当前与下一可执行切片均为 NONE，提交后停止。

FR-697 发布验收（2026-10-25）：按用户授权发布 platform／web，代码版本为
`7fa9ce6860e7dbe386ccaaad2887f1dcc2d93967`。正式远端预检和 commit-bound 最小
上下文 prepare 通过；源码归档 SHA-256 分别为
`13111b550c59869761d7f521015bc31fec62f1cbfc4840bdc760be8767745852`、
`e5c61c187cedcf774f53223e51ce19cc8e1feda952ee194cca8b38c150c97289`，
本地与远端复核一致。实际 linux/amd64 平台、Web 镜像分别为
`sha256:a3476c932dc39cfc3d2453785cc2d84ccddd2e5707fe648fa9bdbfa8727759d5`、
`sha256:66d5d2899138a8b932187fbc8da3e955d535f5d03d5c0a89670df2313e5a329b`，
OCI revision 均与代码版本一致。

实际新平台镜像的隔离、只读、无网络 schema 探针通过，覆盖五类资料引用的创建／
更新透传及空名称拒绝；生产 Case 既有字段与强制 RLS 只读核对通过。以新 Web
镜像实际静态资源和受控 API 重跑相同 11 个 Chromium 用例全部通过，54 个实际加载
JS／CSS 的 SHA-256 与线上运行镜像一致。上述探针和受控浏览器回归不替代真实
PostgreSQL 写入、Runtime、业务资料上传或模型执行验收；未向业务会话发送测试消息。

切换前保留原服务日志与精确 rollback tags；正式 migration 成功，唯一 Alembic head
仍为 `0172_case_configuration`。同步 recreate api／stream-api／worker／web，四服务
运行同一代码版本，health／readiness／Web HTTP 通过。公开前缀 HTML、入口资源哈希、
深层路由和未认证 API 401 边界通过；服务器真实 Chromium 验证前缀登录、Agent 深层
路由及根登录。全新浏览器上下文认证请求使用 `/flowweave/api/v1/`，根 `/api/v1/`
请求为零。其余 43 个容器的镜像和启动时间不变，包括 Runtime Provider 与既有
Runtime；服务器 Compose／env 摘要不变，没有修改服务器配置、OpenHands 或业务数据。

platform／web remote-release-finish 均通过版本／健康门禁，回收两份过期受管成功
上下文，保留各 scope 最近三份成功上下文及引用／回滚版本；精确镜像保留流程回收
一个旧平台镜像的三个 rollback tags，随后审计无候选。未清理共享 BuildKit、卷、
Workspace 或数据库备份。收尾后再次复核四服务版本／健康、迁移头、配置摘要及其余
43 个容器不变。当前与下一可执行切片均为 NONE；本补记不改变部署代码身份。

### FR-696 流程目录与运行记录工作台交互调整 — DONE

依赖：FR-695 DONE。按用户八项界面反馈，调整流程库侧栏操作与滚动、全幅编排、
节点说明区、流程运行目录／容器标签、定时记录行、创建环境菜单，以及外层新增记录
与左配置右画布的启动入口。复用既有创建／导入及启动校验，不修改 Runtime 或数据库。
实现：参考 `4fab351e` 之前的目录与现存记录创建／启动逻辑，流程库操作与搜索
移入左栏，取消分页并保留筛选、全选、批量删除和复制；编排区显式铺满可用宽度。
节点说明独立成块、默认三行，完整编辑弹窗保留。流程目录单击展开并移除独立箭头；
FlowRun 行只显示运行名称、快照／环境和正式容器可用性标签，环境信息与终端在右侧。
定时连续记录复用统一行样式；运行环境改用支持键盘、焦点恢复和分层 Esc 的自定义菜单。
外层“新增运行记录”直接复用逐步／连续创建及导入表单，创建后打开记录；修复草稿
起始节点在 React 重复初始化中被清空的问题。工作台固定左侧配置、右侧画布，启动
使用原逐步草稿／待确认与连续 readiness 条件及版本锁；空白点击只清除节点选择。

验收：Web typecheck、受影响 ESLint、diff 检查通过；22 个不同 Chromium 定向
用例通过（流程库／记录工作台 10 项，节点编辑 12 项），覆盖两类创建／导入、错误格式
拒绝、未就绪禁启、原启动请求载荷、失败恢复、仅 READY 且有 digest 的环境选择、
1440／1024 全幅与无横向溢出，及四尺寸节点编辑布局；相关截图已逐张核对。
浏览器使用本地 Vite 和受控 API，不替代真实模型／Runtime 业务验收。
Alembic 唯一 head 仍为 `0172_case_configuration`；无数据库、Runtime 或部署改动。
当前与下一可执行切片均为 NONE，提交后停止。

FR-696 发布验收（2026-10-25）：按用户授权，仅发布 Web，代码版本为
`305e161c5cdcbd3b9abdacb00b34b0feeb6b6a72`。正式远端预检与受管最小上下文
prepare 通过，源码归档 SHA-256 为
`b7d0364164877751f9100b17b5cbcff2abcbca7909acbcd42b66df189146e923`。
实际 linux/amd64 Web 镜像为
`sha256:585149ddd41dc0eeb9403c301fc176b06799c3a77deaafafb37c469a29f4dfcf`，
OCI revision 与代码版本一致。以该镜像实际静态资源和受控 API 重跑相同 22 个
浏览器用例全部通过；54 个实际加载 JS／CSS 的 SHA-256 与线上运行镜像一致。
该回归不替代真实模型／Runtime 业务执行验收。

切换前保留旧 Web 镜像的精确 rollback tag 与原日志，只 recreate Web。Web HTTP、
API／stream-api health 和 readiness、公开前缀 HTML 与入口资源哈希、未认证 API
401 边界均通过。服务器真实 Chromium 验证前缀登录、Agent 深层路由及根登录；
全新上下文的认证请求使用 `/flowweave/api/v1/`，没有根 `/api/v1/` 请求。
其余 47 个容器的镜像及启动时间不变，服务器 Compose／env 摘要不变；没有修改
数据库、Runtime 或业务会话。正式 remote-release-finish 通过版本／健康门禁，
仅回收一份过期受管成功上下文，保留各 scope 最近三份与所有引用／回滚版本；
精确镜像保留审计无候选，没有清理共享 BuildKit、卷、Workspace 或数据库备份。
当前与下一可执行切片均为 NONE；本补记不改变部署代码身份。


### FR-695 远程全幅画布与定时目录合并发布 — DONE

依赖：FR-694 DONE。按用户明确授权合并远程三个 Web 提交，保留本地十个提交；
Git 自动合并无文本冲突。纳入可拖动的流程库预览、全幅编排画布、连续运行定时目录
分组及 Case 资料确认按钮对齐。定向浏览器验收发现从目录进入逐步记录时初始化
清除了显式选择，修复为保留同一 FlowRun 的一次性记录定位；避免旧栏移除后无法
恢复目标记录。更新既有浏览器回归，验证分组折叠、逐步／连续入口、预览拖动、
严格复制与末页删除分页，以及 1440／1024 宽度布局。

合并阶段 Web typecheck、受影响 ESLint、diff 与任务状态／依赖检查通过；
14 个不同 Chromium 定向用例通过，覆盖上述入口、Case 资料、四尺寸布局及
定时创建／删除／历史。上述受控 API 回归不等于真实模型执行验收。

服务器现有平台与本地平台／迁移／Runtime 构建输入一致，本次仅发布 Web；
Alembic 唯一 head 仍为 0172_case_configuration，无数据库或 OpenHands 改动。
发布验收（2026-10-25）：合并／部署代码为
`5e9e2727398a82e7bb1206a6bfaff6b4739f8503`，原本地 `fbc44453` 与远程
`b184998d` 均为其祖先。正式 Web 预检和 commit-bound prepare 通过；源码归档
SHA-256 为 `205ad729a7a647545aadaac76e110f8fcf442b37628a2a0edb126e7440bc0ccf`。
实际 Web 镜像为
`sha256:b1af4cd9dfd10aea34ea3cd91df7b03a2b3be1027044c9f2a7091500a44f8f49`，
linux/amd64 与 OCI revision 校验通过。保存旧 Web 日志及精确 rollback tag 后仅
recreate Web，配置摘要及其余 47 个既有容器（含停止容器）的镜像与启动时间不变。

实际镜像导出的静态资源完成同一组 14 个不同 Chromium 定向用例，全部通过；
临时定时历史夹具补齐部署前缀处理后单独通过，不将重复运行累加。加载的 53 个
JS／CSS 文件 SHA-256 与运行镜像一致。服务器实际 Chromium 验证公网前缀登录、
Agent 深层路由和根登录；全新浏览器网络日志确认 auth/me 使用部署前缀，根 API
请求为零。公网 HTML 与镜像一致，两个入口 JS／CSS 摘要一致，两项未认证 API
边界为 401；Web HTTP、api／stream-api health／readiness 全部通过。未向真实
业务会话发送、暂停、继续或重放消息，未替换 Provider 或已有 Runtime generation。

正式 remote-release-finish 通过版本、健康与受管容量门禁，回收一份过期成功 Web
上下文，保留各 scope 最近三份成功上下文和引用／回滚版本；精确镜像回收候选为零。
未清理共享 BuildKit、卷、Workspace 或数据库备份。当前与下一可执行切片均为 NONE，
本次验收提交仅记录部署事实，实际生产源码身份仍绑定 5e9e2727，未推送本地提交。

### FR-694 远程流程画布与运行分组界面合并发布 — DONE

依赖：FR-693 DONE。按用户授权合入远程五个提交并部署受管内部服务器；保留本地
八个提交，解决流程库和运行列表的两处文本冲突。采用正式流程画布预览与按流程分组
的 FlowRun 目录，同时保留严格复制载荷、末页删除分页修复及既有后台会话缓存边界。
另解决无文本冲突的 CSS 顺序覆盖，让新版窄列表与画布布局实际生效，并在 1440／1024
宽度核对侧栏和页面无横向溢出。
本次远程仅含 Web 改动；当前服务器平台代码与本地平台相同，只发布 Web。
校验后使用正式预检、commit-bound 最小上下文、版本与健康／路由验收及容量收尾；
保留旧 Web 精确 rollback 镜像，不修改服务器 Compose／env 或持久数据。

合并阶段：Web typecheck、受影响 ESLint、diff 与状态／依赖检查通过；Alembic 唯一
head 仍为 0172_case_configuration，无后端、迁移或 OpenHands 改动。34 个不同 Chromium
定向用例通过，覆盖节点、Case 四尺寸与资料上传、流程画布、严格复制与末页分页、
FlowRun 分组与记录入口、节点会话返回、定时记录弹窗。旧测试按新版分组／按钮定位，
切回运行标签后按默认全部列表重新选中记录，避免连续列表二次点击取消选择。
扩展检查的两个既有记录创建布局用例仍依赖旧版入口／Git 身份展示，不计为通过；
本次未改其对应产品实现。上述受控 API 浏览器回归不等于真实模型执行验收。
部署与最终验收见下；不开始后续切片。

发布验收（2026-10-25）：合并／部署代码为
`5bccb49017b2983be373957d6447240d3a5bf077`，原本地 `bdc6709d` 与远程
`02148f94` 均为其祖先；远程五个提交与本地八个提交均保留。正式 Web 预检、
commit-bound 最小上下文 prepare 与 finish 全部通过。源码归档 SHA-256 为
`1d5cb3dae5ebc4484a2cee8f8ae9d6e4ebcada5b9eb8c7b80d0b2a6f0f54b1fd`，
实际 Web 镜像为
`sha256:44aa36b2f67e37a55e0fa0e9108bd3d16d94297b4cf42793a5dca429cab2a0d6`；
校验 linux/amd64 与 OCI revision 后，仅定向 recreate Web。

从实际构建镜像导出的资源在部署前缀下通过 37 个不同 Chromium 用例，其中包含
本地 34 项与三项定时认证配置回归；不累加重复用例。临时定时历史夹具补齐前缀
处理后单独通过。加载的 57 个 JS／CSS 文件 SHA-256 与运行 Web 容器一致。
服务器真实 Chromium 验证前缀登录、Agent 深层路由和根登录；全新浏览器网络日志
确认 auth/me 请求使用部署前缀、根 API 请求为零。公网 HTML 与运行镜像一致，
两个入口静态资源摘要一致，两项未认证 API 边界为 401。上述受控回归不代表真实
模型执行验收，未向业务会话发送、暂停、继续或重放消息。

Web HTTP 及 api／stream-api health／readiness 全部通过；其余 47 个既有容器
（含停止容器）的镜像与启动时间、服务器 Compose／env 摘要均保持不变。平台代码
与现有平台部署相同，本次无迁移、Runtime Provider 或已有 Runtime generation 更新。
已保存旧 Web 日志和精确 rollback tag。正式容量收尾无待回收上下文或镜像，保留
各 scope 最近三份成功上下文及引用／回滚版本，未清理共享 BuildKit、卷、Workspace
或数据库备份。当前与下一可执行切片均为 NONE；本次验收提交仅记录部署事实，
实际生产源码身份仍为 5bccb490，未推送本地提交。

### FR-693 远程界面与节点字段合并发布 — DONE

依赖：FR-692 DONE。按用户授权拉取远程八个提交，保留本地六个提交；解决流程库、
运行工作台和样式冲突，保留已验收的会话缓存、复制写入与分页边界。
合入远程场景空间、定时历史、草稿定位、节点字段名称与记录布局；补齐空字段标识
接口兼容和自动标识避让全部显式标识。验证后将同一已提交版本发布 platform／web，
完成健康、版本、路由与受管容量收尾，不更新 Runtime Provider 或已有 Runtime。

实现阶段：保留远程三栏运行工作台与可调侧栏，将本地记录管理操作接回原生记录栏；
流程库保留严格复制载荷和删除末页后的分页修复。新增字段同时接受省略及空标识，
自动生成时预先避让当前方向的全部显式标识，保留编辑后的稳定字段身份。
Web typecheck、受影响 ESLint、Ruff 与七项无数据库字段校验通过。数据库接口回归
将使用本次实际平台镜像与独立 PostgreSQL；本机 Docker 未运行，未将本地夹具启动
失败记为测试通过。当前唯一 Alembic head 为 0172_case_configuration，无新增迁移。
生产发布及最终验收将在已提交版本完成构建与真实隔离接口验证后补记。

发布验收（2026-10-25）：合并／部署代码为
`84ec87c8d9520e7639a61687cec4ed169bd88b8f`。原本地 `2176278a` 与远程
`296ddbe5` 均为其祖先；远程八个提交、本地六个提交全部保留，三处文本冲突已解决。

本地 51 个不同 Chromium 定向用例最终通过，覆盖节点字段、场景空间四种尺寸、
流程库严格复制与分页、定时历史、记录创建／复制／分页／可调侧栏、节点会话返回、
草稿定位、跨标签恢复和两种宿主的后台完成缓存。旧测试的按钮／标签／默认筛选与
新版布局不匹配，按实际产品入口更新后通过；节点会话返回仍验证原自动记录与正式
执行详情保留，默认筛选为“全部”。Web typecheck、受影响 ESLint／Ruff、diff、
任务状态与依赖检查通过。实际平台 linux/amd64 镜像配合独立 PostgreSQL 执行
字段标识 HTTP／Schema 与节点 Context 回归，16 passed；不覆盖应用源码，测试
数据库和测试容器均已移除，38 个既有业务容器在验收期间保持原镜像与启动时间。

正式 platform／web 预检及 commit-bound 最小上下文 prepare 通过。源码归档
SHA-256 分别为
`aafe9f13c37c5b844a4b6b46672db097bcef7254e7f5a80d76c1df572beb34a1`、
`0b970a70e359d41e023c6caf43faf5ee9009a4874171508a34cc373cf8357cc1`。
实际平台镜像为
`sha256:149a43f680a3c30ad0129d4f9c7f7d09bd1dffa1dfaa975a6e08855820ac5a05`，
Web 镜像为
`sha256:ecc68ea756adc83877b71f7c2ebed4f8b6c93d7a0fd6ceaaaa7280951fb533af`；
均为 linux/amd64，OCI revision 与代码提交一致。

从实际 Web 镜像导出静态资源，在部署前缀下使用受控 API／WebSocket 重跑相同
51 个浏览器用例全部通过，不累加重复用例；两处临时夹具的前缀断言／URL 比较
补齐后通过。实际加载的 61 个 JS／CSS 文件 SHA-256 与运行镜像一致。服务器真实
Chromium 验证前缀登录、Agent 深层路由和根登录；全新浏览器确认 auth/me 使用
部署前缀，根 API 请求为零。公网入口／深层 HTML 与运行镜像一致，两项入口静态
资源摘要一致，两项未认证 API 边界为 401。上述受控回归不记为真实模型业务执行，
未向业务会话发送、暂停、继续或重放消息。

服务器保存旧服务日志和精确 rollback tags 后执行正式 migration，退出码为零；
随后同步 recreate api／stream-api／worker／web。四服务为同一代码版本，health／
readiness／Web HTTP 正常，Alembic 唯一 head 仍为 0172_case_configuration。
其余 34 个既有容器的镜像与启动时间、服务器 Compose／env 摘要不变；Runtime
Provider 和已有 Runtime generation 保持原状态。

platform／web remote-release-finish 均通过版本、健康与受管容量门禁，回收两份过期
成功上下文，保留各 scope 最近三份成功上下文与引用／回滚版本，并执行精确镜像
保留收尾。未清理共享 BuildKit、卷、Workspace 或数据库备份。当前与下一可执行
切片均为 NONE；本次验收提交仅对齐返回会话的默认列表断言并记录部署事实，实际
生产源码身份仍为 84ec87c8，未推送本地提交。

### FR-692 后台完成会话的可信缓存恢复 — DONE

依赖：FR-691 DONE。修复旧终态 hydration 被新一轮发送和后台完成继续复用，导致切回
会话只显示发送气泡、正式过程与最终回复需刷新才能恢复的问题。以正式 completion
event id 校验缓存，保留前台读取优先、单并发预热与两种会话宿主的已有隔离契约。
本片仅修改 Web、定向浏览器回归和协作文档；Web 发布验收见下。

实现：新一轮消息开始投递时将浏览器可信缓存转入需热恢复的活动租约，保留原始
hydration 时间，不伪造 Runtime readiness。后台活动目录出现普通完成预览时，按其
正式 event id 检查已有事件快照，缺失则同时失效组件与 Query 中的可信标记；即使
错过 running 采样也不能继续复用旧终态。仅刚从运行转为正常终态且有正式回复预览的
会话进入单并发预热；既有缓存不再阻止补读。显式打开也执行同一身份校验，先门控
正式 hydration，再恢复可写界面。预览仅在相同正式回复已恢复或本次新 hydration
确认当前分支后清除；宿主卸载后迟到的预热响应不能重新发布。

验收（2026-10-25）：Web typecheck、受影响 ESLint、diff 与任务状态／依赖核对通过。
本地 Chromium 共 29 个不同用例通过：新增两种宿主的实时过程／过期 POST 确认及
旧终态缓存预热四项，跨顶栏返回六项，首屏／缓存／最新窗口／未读与迟到响应十三项，
定时会话与工作区活动恢复六项。新用例同时核对最终回复、过程事件、用户气泡唯一、
读取期间输入门控与后续完整快照复用；使用受控 API／WebSocket，不记为真实模型
执行验收。未读预览旧用例首次因同名顶栏与侧栏按钮导致 strict locator 失败，限定
binding 行后通过；后台完成夹具同步投影 idle，避免把 unknown 误记为正常终态。
Alembic 唯一 head 仍为 0172_case_configuration；实现不涉及平台、迁移或 OpenHands
改动。当前与下一可执行切片均为 NONE，提交后停止。

发布验收（2026-10-25）：按用户授权，仅发布 Web 代码提交
`a39b098e6dc8acafab9e883190843be1024992c7`。正式预检与受管最小上下文 prepare
通过，本地／远端源码归档 SHA-256 均为
`675eb06e8ed9f00318aaebf31e8a4bc4321fc23703099550ce71bc1b62693f53`。
实际 linux/amd64 Web 镜像为
`sha256:94028b348f62cca2ad6b95235528fc2394e7bf5d1f9bc98b1d27e88faf693992`，
OCI revision 与代码提交一致。发布前从实际镜像导出静态资源，在部署前缀下使用
受控 API／WebSocket 重跑同一 29 项 Chromium 回归全部通过，不重复累计用例。
回归实际加载的 46 个 JS／CSS 文件 SHA-256 与发布后运行镜像一致。

在服务器保留旧服务日志与精确 rollback tag 后，仅定向 recreate Web。公网前缀
入口和 Agent 深层路由返回的 HTML 与运行镜像完全一致，两项入口 JS／CSS 摘要
一致；两个未认证 API 边界为 401。服务器真实 Chromium 验证前缀登录、会话深层
路由和根登录，全新浏览器确认 auth/me 使用部署前缀，根 API 请求为零。上述测试
未读取或向真实业务会话发送、暂停、继续或重放消息，不记为真实模型执行验收。

Web remote-release-finish 的版本、健康及容量门禁通过，回收一份过期受管成功
上下文及一份精确旧 rollback 镜像，保留各 scope 最近三份成功上下文与引用／回滚
版本。收尾复核确认 Web 运行目标代码且 HTTP 正常，api／stream-api／worker／
Runtime Provider 健康；其余 47 个既有容器的镜像与启动时间、服务器 Compose／env
摘要均不变。未替换 Runtime generation，未清理共享 BuildKit、卷、Workspace 或
数据库备份。当前与下一可执行切片均为 NONE；本验收提交仅更新文档，实际部署
源码身份仍为 a39b098e，未推送本地提交。

### FR-691 远程运行目录与会话缓存合并发布 — DONE

依赖：FR-690 DONE。按用户明确授权拉取远程 feat/refactor 三个提交至 e44e900d，
保留本地 27896798 及其验收修复；解决 FlowsPage 唯一文本冲突，恢复新版列表所需
分页、勾选、批量删除状态。复制流程仅发送正式写入字段，避免将只读 ID、审计字段
和节点 asset 传入 extra-forbid API；删除末页后将有效页限制在剩余页数内。

保留远程 FlowRun 目录／记录详情布局、跨标签可信 hydration 和 Context 直接文本／
点击查看能力；以独立管理弹窗保留原有记录创建、复制、删除、导入和启动入口。
详情默认和选择记录后统一显示“信息与配置”，不再停留在已移除的 FLOW 标签。
清除上述布局遗留的未使用声明，更新新版流程库与记录界面的回归。

Web typecheck、受影响 ESLint 和 diff 检查通过；Chromium 定向覆盖 Context／能力
十项、两个会话宿主返回六项、首屏与缓存／附件六项、流程库与记录三项。
定时任务／设置导航两项通过，共 27 个不同用例。当前 Alembic 唯一 head 为
0172_case_configuration；本次远程仅有 Web 变更，
不发布平台、Provider 或 Runtime。当前与下一可执行代码切片均为 NONE。


发布验收（2026-10-25）：合并／发布代码为
`ab7363a94b886330566d2700d1efb79bbdcf51c7`，原本地 27896798 和远程 e44e900d
均为其祖先。正式 Web 预检及 commit-bound 最小上下文 prepare 通过，源码归档
SHA-256 为 `0a43509e4289ced2b17f307768e24c96661634e5a9cebe705f6dff1beff44cf2`。
实际 linux/amd64 镜像为
`sha256:86f74e713674e9dc75bad413e61f7cab40c0aef25edbb23297a66e27db02498b`，
OCI revision 匹配发布代码。实际构建镜像导出的静态资源在部署前缀下，以受控
API／WebSocket 重跑同一 27 项 Chromium 用例全部通过，不将重复运行累加计数；
首次复制用例包因缺少 ESM 声明未能收集，补齐临时包声明后通过。

保存旧日志和精确 rollback tag 后仅 recreate Web。生产实际加载的 58 个 JS／CSS
文件 SHA-256 与验收资源一致。服务器实际 Chromium 验证前缀登录、Agent 深层
路由与根登录；全新浏览器确认 auth/me 使用部署前缀，根 API 请求为零，两项
未认证 API 边界均为 401。该浏览器回归不等于真实模型业务执行验收，未向业务
会话发送、暂停或重放消息。平台 api／stream-api／worker 仍运行 38b7e356，已核对
其平台源码与本次代码完全一致；未重建 Provider 或替换既有 Runtime generation。

Web remote-release-finish 通过版本、健康与容量收尾，回收一份过期受管 Web
上下文，保留每个 scope 最近三份成功上下文及引用／回滚版本，执行精确 rollback
镜像保留流程。收尾后再核对 Web 版本与健康、服务器 Compose／env 摘要和其余
37 个容器镜像／启动时间均符合预期。未清理共享 BuildKit、卷、Workspace 或
数据库备份。当前与下一可执行切片均为 NONE；本验收提交只补充记录，部署
源码身份仍为 ab7363a9，未推送本地提交。


### FR-690 远程流程草稿与统一运行记录同步发布 — DONE

依赖：FR-689 DONE。按用户明确授权快进同步远程三个提交至 1348e934，原本地
5757108d 是其祖先，无文本合并冲突。保留远程草稿恢复、流程库与统一运行记录界面，
移除改版遗留的未使用声明，修正 Python 行宽；增加空流程保存／拒绝启动、正常启动
及混合运行记录选择、详情分区和流程库草稿的定向回归。

Web typecheck、受影响 ESLint／Ruff 和 diff 检查通过；草稿定向 Chromium 五项
及新版流程库／运行记录两项通过。旧运行工作台三项用例仍依赖已移除的返回按钮、
旧标签或默认中性画布，本轮未宣称旧全套通过；新记录界面使用独立定向验收。
Alembic 唯一 head 仍为 0172_case_configuration，无新增迁移。平台实际镜像独立
数据库验收与 platform／web 正式发布、路由验收和容量收尾将在部署后补记。
仅发布本次 Web／平台范围；当前与下一可执行代码切片均为 NONE。

发布验收（2026-10-25）：正式发布代码为
`38b7e3563925580bd3399bed0a3af2e98d872b86`，包含远程三个提交及上述检查修复。
实际平台镜像以独立 PostgreSQL 验证五项通过，包括空流程保存、手动／连续启动
拒绝、正常启动和既有运行端口冻结／保护；同时完成独立空库到当前 head 的迁移。
首次测试收集因缺少共享 test_api 辅助模块失败，补齐测试包后通过，未覆盖镜像内
应用源码；临时测试容器已移除，38 个业务容器在测试阶段均保持镜像和启动时间不变。

导出实际构建 Web 镜像资源，在部署前缀下以受控 API 重跑同一七项 Chromium
回归全部通过，未把重复运行累加为独立用例。线上 59 个实际加载 JS／CSS 资源
SHA-256 与验收资源一致。服务器实际 Chromium 验证公网前缀登录、Agent 深层路由
与根登录，全新浏览器确认 auth/me 使用部署前缀，根 API 请求为零；两个未认证
API 边界均为 401。未向真实业务会话发送、暂停或重放消息。

platform／web 正式预检及 commit-bound 最小上下文 prepare 均通过，源码归档
SHA-256 分别为 `ec8da0db4136e7c321f7fbccc250d16c27b4bd987e6b17e09d806bc061c809a4`
和 `15c7e9c26eb017caa697bc844ffd943a3bee62d2698711baee2cbd4b0d653f70`。
linux/amd64 实际平台／Web 镜像分别为
`sha256:a64c57e1ac2237f7852537283159350a8c75253b90481c55ba80f239621bfc62`、
`sha256:76f73e94e7216d78b79e5b3a315c6557a4dd20fdf934b1d49091776dbbff155b`，
OCI revision 均匹配发布代码。保存旧日志与精确 rollback tags 后先执行正式 migration，
再同步 recreate api／stream-api／worker／web，四服务版本与健康一致，Alembic
唯一 head 保持 0172_case_configuration。其余 34 个容器镜像及启动时间、服务器
Compose／env 摘要均不变，Runtime Provider 和已有 Runtime generation 未替换。

两个 scope 的 remote-release-finish 均通过，保留各 scope 最近三份成功上下文及
引用／回滚版本，回收三份过期受管上下文和一个旧平台镜像的三个精确 rollback tags。
未清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后再次复核四服务健康、
版本一致、配置与其余容器不变；本验收提交仅补充记录，部署代码仍绑定 38b7e356。
当前与下一可执行切片均为 NONE，未推送本地补充提交。


### FR-689 远程草稿恢复与定时记录联动删除合并发布 — DONE

依赖：FR-688 DONE。按用户明确授权，将远程 feat/refactor 的三个提交合入本地，
保留本地 Case 与节点改动，处理测试中的旧 Case 界面与导航名称冲突。
验证草稿恢复、定时创建与删除、Case 和节点回归后，以已提交版本发布 platform／web；
执行正式预检、最小上下文、迁移、同版本 api／stream-api／worker 更新、Web 验收
与容量收尾。不改变 Runtime Provider、固定 OpenHands 或已有 Runtime generation。

发布验收（2026-10-24）：远程三个提交合入本地，发布代码为
`ee2dd7adb4b9e9f8cf2da3fe8bcaeda0b6d8f0e9`，原本地 `a7cbd367` 和远程
`576b877c` 均为其祖先。唯一文本冲突位于 Case 浏览器测试；保留本地 Case
新界面断言并适配远程 AI 工作台名称，生产代码无冲突标记。

Web typecheck、受影响 ESLint／Ruff、diff 和任务状态核对通过。本地 Cron／时区
套件 33 passed；数据库删除用例因本机 Docker 未运行，改用服务器独立 PostgreSQL
临时容器与实际平台镜像验证。该用例补齐直接调用应用服务所需的 settings 与
artifact-store context 后通过，完整空库迁移到 0172 也通过；应用源码未被测试
载荷覆盖。所有隔离测试容器均移除，测试前后 38 个业务容器镜像与启动时间不变。
该数据库验证覆盖控制面删除／父记录保留，不声称覆盖真实活动模型和 Runtime 删除。

本地定向 Chromium 29 项通过；导出实际构建 Web 镜像资源，以受控 API 在部署
前缀下重跑同一 29 项全部通过。覆盖新建草稿返回工作台、FlowRun 筛选与连续记录
选择、删除确认、Case 配置／认证／四尺寸布局，以及既有节点的 11 项回归。
44 个实际加载 JS／CSS 文件 SHA-256 与线上运行容器一致，不将重复运行累加为
独立用例数。服务器实际 Chromium 验证公网前缀登录、Agent 与 Case 深层路由及
根登录；全新浏览器网络日志确认 auth/me 使用部署前缀，根 API 请求为零，两个
公网 API 未认证边界均为 401。未向业务会话发送消息或删除真实定时任务／记录。

正式 platform／web 预检、commit-bound 最小上下文 prepare 均通过；归档 SHA-256：
platform 为 `bd62b79b11ae5551dfa5ff51db29d4f160456a9e7f86f83fb02ab22e5e127387`，
web 为 `2082b06950dc5482485ecaf1b10a7a86b2dea57cca3d2990750bcbea3d0dd998`。
实际 linux/amd64 镜像分别为
`sha256:1542eade5f44f8046bd6afe02281678f563d77ab66c9931adcb1650300765e76`、
`sha256:de41181cfc648edcbcdceafc4303b1cc7517718501e3a9088f6b8f0a8f70c2fa`，
OCI revision 均与发布代码一致。服务器保留旧日志和精确 rollback tags 后，正式
migration 成功，唯一 head 为 0172_case_configuration；同步 recreate api／stream-api／
worker／web，四服务版本与健康一致，其余 34 个运行容器镜像和启动时间不变，
Compose／env 摘要不变。未修改 Runtime Provider、OpenHands 或已有 generation。

platform／web remote-release-finish 均通过，保留各 scope 最近三份成功上下文及
引用／回滚版本，仅回收两份过期受管上下文和两个旧镜像的精确 rollback tags。
不清理共享 BuildKit、卷、Workspace 或数据库备份；容量收尾后再次核对版本、
健康、配置及其余容器不变。本收尾提交只包含测试上下文修正和验收记录，部署代码
仍绑定 ee2dd7ad；当前与下一可执行切片均为 NONE。

### FR-688 Case 运行候选、默认认证与紧凑表单 Web 发布 — DONE

依赖：FR-687 DONE。用户明确要求部署，源码固定为
`82b4a38f3ec9ee7634f92560c8172a8aff3c6c94`。仅发布 Web，使用正式预检、
commit-bound 最小上下文和受管容量收尾，保留已上线的节点修复。
发布验收（2026-10-24）：正式预检、prepare 与 finish 通过，最小源码归档 SHA-256
为 `072504b5135366315cc32735b5f59b9e89288110f834e4d8e30cbe503395660f`。
实际 linux/amd64 镜像为
`sha256:dc1f302a17b0a237d0dc2dc90e69af74e39b65b36de5d3925c63657802a015d7`，
OCI revision 与上述源码一致。先保存旧 Web 日志和精确 rollback 镜像，再仅 recreate
Web。API／stream-api health、readiness 正常；其余 37 个容器镜像与启动时间不变，
服务器 Compose／env 摘要不变，平台、迁移、Runtime Provider 与既有 Runtime 未更新。

实际镜像静态资源完整导出后，以受控 API 完成 8 项 Case 和 11 项节点 Chromium
回归，共 19 项全部通过。覆盖运行状态／Runtime 就绪筛选、选中后停止禁用提交、
认证默认全选与显式子集／空选择恢复、目录失败与重试，以及四尺寸固定表单与
100 项资料列表；现有节点修复继续通过。43 个实际加载 JS／CSS 文件的 SHA-256
与线上运行容器一致。验证未写真实业务资料、节点或会话，不等于真实模型运行验收。
服务器实际 Chromium 验证公网前缀登录、Case／Agent 深层路由与根登录；全新
浏览器网络日志确认 auth/me 使用部署前缀、根 API 请求为零，两项公网 API
未认证边界均为 401。

受管容量收尾保留各 scope 最近三份成功上下文及全部引用／回滚版本，仅回收一份
超过保留范围的旧受管 Web 上下文；精确镜像回收候选为零。未清理共享 BuildKit、
卷、Workspace 或数据库备份。收尾后再次核对版本、健康、配置与其余容器不变。
当前与下一可执行切片均为 NONE，本验收提交不改变已部署代码身份。

### FR-687 Case 运行候选、默认认证与固定基础表单 — DONE

依赖：FR-684、FR-686 DONE。仅显示运行中且 Runtime 可写就绪的 FlowRun，选择后
停止的候选不得继续提交。未配置 Case 会话认证时默认选择当前用户全部认证，保留
显式保存的子集或空集合。基础配置改为两列紧凑表单和固定保存区，资料列表独立容纳
长内容，页面不滚动。复用已有 API、乐观锁及用户隔离，不改变 Runtime 或迁移。
验证：Web typecheck、受影响 ESLint 与 diff 检查通过。8 项 Case 定向 Chromium
回归通过，覆盖非运行状态／未就绪 Runtime 候选排除、选中后停止禁用添加、默认
全部认证、不打开认证页直接保存、子集／全部取消后恢复、认证目录读取失败阻止
保存与重试恢复，以及已有 Case 新建、三级筛选、排序／删除保护。
1440×900、1440×700、1024×768、1280×620 下分别验证已有 Case 的长文本／100 项
资料、新建空表单及打开链接配置：页面和主内容不滚动、顶部导航保持原位、保存按钮
始终可见，资料末项可在独立列表内访问。截图核对后关闭 Case 页的视口滚轮回弹，
不通过裁切表单隐藏内容。认证变更仅作用于 Case 预设，未改共享会话认证逻辑。
浏览器使用受控 API，未操作业务资料或会话；Alembic 唯一 head 仍为
0172_case_configuration。本轮仅 Web 变更，没有远程发布。
当前与下一可执行切片均为 NONE，提交后停止。

### FR-686 Case 交互与节点修复 Web 联合发布 — DONE

依赖：FR-684、FR-685 DONE。用户明确要求部署本轮 Case 更新，发布源码固定为
`b18539651e45e1d29e82f697ce8d57cf82da88bf`，同时保留已上线节点表单修复。
范围仅 Web，使用正式预检、commit-bound 最小上下文及受管容量收尾。
发布验收（2026-10-24）：正式预检、prepare 与 finish 通过。最小源码归档 SHA-256
为 `1670f7f506155b58546a29683ca0a366ea834fce17489d06b7cc4d14d7faa017`；
实际 linux/amd64 镜像为
`sha256:89f3d565d95a28ad7373e92cd1a01f8cf9ab5c5c21a0427bc9df3189321dc44f`，
OCI revision 与上述源码一致。先保留旧 Web 日志及精确 rollback 镜像，再仅 recreate
Web；API／stream-api health 与 readiness 正常，其余 37 个容器镜像和启动时间不变，
服务器 Compose／env 摘要不变，未更新平台、迁移、Runtime Provider 或既有 Runtime。

从实际构建镜像导出静态资源，配受控 API 执行 3 项 Case 和 11 项节点 Chromium
回归，共 14 项全部通过。覆盖资料上传前后改名、工作区搜索、三级记录过滤、拖拽
排序失败保留与恢复，以及已合并节点表单修复；43 个实际加载 JS／CSS 文件的
SHA-256 与线上运行容器一致。该验证不等于真实模型业务执行验收，未操作真实业务
节点、资料或会话。服务器实际 Chromium 验证公网前缀登录、Case 与 Agent 深层
路由及根登录；全新浏览器网络日志确认 auth/me 使用部署前缀，无根 API 请求，
两项公网 API 未认证边界均为 401。没有将本机转发当作公网直连验收。

受管容量收尾保留每个 scope 最近三份成功上下文与引用版本，本次无目录回收候选；
按正式工具仅移除一个超出保留范围的精确旧 rollback tag，保留当前及最近三个回滚
镜像。不清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后再次核对版本、
健康、配置及其余容器不变。当前与下一可执行切片均为 NONE，本验收提交不改变
已部署代码身份。

### FR-685 节点固定目录与独立字段草稿 — DONE

依赖：FR-683 DONE。按用户反馈移除节点目录表单项，保留创建目录；新节点提示词默认为空。
收紧主表单与单条字段弹窗，取消打开字段配置时的主表单校验。未命名新节点的字段先存于
当前草稿，保存节点时一并提交；已有节点及已命名新节点继续即时保存，失败保留编辑内容。
仅 Web 变更，不包含主工作树正在实施的 FR-684 Case 改动。

验收：Web typecheck、受影响 ESLint、diff 和 11 项 Chromium 定向回归通过。覆盖未命名
新节点先创建／修改输入输出草稿、打开配置不触发主表单 invalid、节点保存时原创建目录
与空提示词准确提交；保留已有节点即时 CRUD、错误重试、版本串行与其他草稿隔离。
1440×900、1440×700、1024×768、1280×620 下主表单与页面无滚动、绿色新增及固定
提示词入口通过；单字段弹窗两列对齐且高度小于 460px，截图已核对。浏览器使用当前
工作树 Vite 和受控 API，未改真实业务节点。Alembic 唯一 head 仍为 0172_case_configuration。
当前与下一可执行切片均为 NONE。

FR-685 Web 发布补记（2026-10-24）：正式预检、commit-bound prepare 与 finish 通过，
发布代码 `bd842dfedc0f8379489d0f24eb2fbad0ec57b82c`，最小归档 SHA-256 为
`3db1b1b03541b5e6553e4d2ed191e8fcba2ea20b63e7118b92572b0afc00dcf1`。
实际 linux/amd64 镜像为
`sha256:5d7e0b764cfc94cb306a82db4740abc0c405b458ec8e9be49f9be1520010dafd`，
OCI revision 一致。先保留旧 Web 日志和精确回滚镜像，再只 recreate Web；平台 health／
readiness 正常，其他 37 个容器镜像与启动时间不变，远端 Compose／env 摘要不变。
实际镜像资源配受控 API 重跑同一 11 项节点回归全部通过，41 个实际加载 JS／CSS
文件 SHA-256 与运行容器一致。服务器实际 Chromium 验证公网前缀登录、Agent 深层
路由与根登录，公网 API 401 边界通过；全新浏览器通过声明 Web 入口的 SSH 转发验证
前缀请求与 401，无页面异常；转发不记为本机公网直连。未操作真实业务节点或会话。
容量收尾按正式工具保留各 scope 最近三份成功上下文及引用／回滚版本，未清理共享
BuildKit、卷、Workspace 或数据库备份。收尾后再次核对版本、健康和其余容器不变。

### FR-684 Case 自定义选择、资料改名与拖拽路径 — DONE

依赖：FR-681、FR-682、FR-683 DONE。按用户截图反馈，Case 页面全部选择改为
可搜索、可键盘操作的自定义列表框；工作区输入检索已有目录。资料支持待上传文件与
已保存链接／文件改名。路径按 FlowRun、运行方式、具体记录三级选择，卡片使用
纵向连接和拖拽排序，失败保留服务端顺序；会话配置使用对齐网格。
复用现有 API、模板完整性、用户隔离与乐观锁，不修改 Runtime 或迁移。

验证：Web typecheck、受影响 ESLint／Ruff、diff 检查通过。3 项 Case 定向
Chromium 用例通过，覆盖右侧新建、搜索／无匹配／Esc／外部点击、资料上传前后改名
与预览、三级级联清空／跨 FlowRun 过滤、空记录提示、真实拖拽及失败保留顺序、
键盘排序、卡片删除和能力保存恢复；1440／1024 截图及控件边界核对表单与资料按钮
对齐、无原生选择器及详情横向溢出。浏览器使用受控 API，不操作业务会话。
7 项 SQLite 控制面测试通过，扩展文件改名往返验证显示名持久化、存储路径／内容／
MIME 保留；不替代 PostgreSQL／Runtime 验收。本轮仅 Web 实现与测试，后端服务
及迁移无改动，Alembic 唯一 head 仍为 0172_case_configuration；没有远程发布。
当前与下一可执行切片均为 NONE，提交后停止。

### FR-683 节点无滚动表单与输入输出即时保存 — DONE

依赖：FR-680 DONE。按用户截图反馈移除节点主内容滚动，按可用高度收缩预览而不隐藏
表单入口；提示词卡采用定时 Agent 的标题／“查看全文”设计，移除放大图标。输入输出
列表每条一行，仅展示名称、说明和修改／删除操作；单条打开后配置，创建、修改、删除
均通过已有节点 API 即时保存，没有列表级取消／应用。复用 row_version，串行写入，
服务端成功才更新列表；失败保留原记录或编辑内容。字段保存仅使用最后可信节点快照，
不夹带未提交的名称／提示词；后续整体保存使用最新字段与版本。新节点首条字段提交
时正式创建节点并保留列表，切换编辑器后的迟到保存不改变新选中节点。

本片使用独立工作树，基于已发布 FR-680，不包含主工作树正在进行的 FR-681 Case
配置、0172 迁移及其他未提交改动。仅 Web 变更，Runtime、API 与迁移不在发布范围。
Web typecheck、受影响 ESLint、diff 与 10 项 Chromium 定向回归通过；覆盖即时 CRUD、
失败重试、重复字段拒绝、row_version 串行递增、其他草稿保留、刷新读取、新节点首次
创建、提示词 Esc／焦点与保存、复制节点，以及 1440×900／1440×700／1024×768／
1280×620 下主页面与浏览器外层滚轮不移动、无横向溢出。截图已核对紧凑列表及低高度
页面。浏览器使用受控 API，不改业务节点。

发布验收（2026-10-24）：独立工作树发布代码提交为
`3793c69c11f13b70989b5b42f7007104f8ee41de`，正式 Web 预检及 commit-bound 最小
上下文 prepare 通过，源码归档 SHA-256 为
`e46fd2eec6eb40b2a9bfed5faba1d4ee588e2ee1567da750d6f71e540fcd86c6`。
实际 linux/amd64 Web 镜像为
`sha256:79ddfb35aa6b6a98abac4e9401e3b3db97912fc5f35256b488aab454d6bf4c7d`，
已核对 OCI revision。构建镜像实际静态资源重跑上述 10 项 Chromium 回归全部通过，
实际加载的 21 个 JS／CSS 文件 SHA-256 与发布后运行镜像一致。

服务器保留原 Web 日志与精确 rollback tag 后只 recreate Web；其余 37 个运行容器
镜像及启动时间、Compose／env 摘要不变，Web HTTP、平台 health／readiness 正常。
服务器实际 Chromium 验证公网登录、Agent 深层路由与根登录页通过，两项公网 API
认证边界为 401。另在新浏览器上下文通过已验证 Web 入口的 SSH 转发核对 API 部署
前缀和无页面异常，不计为本机公网直连。未修改业务节点或服务器配置。

Web remote-release-finish 通过版本、健康及容量收尾，保留最近三份成功上下文和
引用／回滚版本；随后再次核对服务版本、其他容器及配置不变。不清理共享 BuildKit、
卷、Workspace 或数据库备份。FR-681 后续独立提交只供本地集成，未随本次发布。
当前与下一可执行切片均为 NONE，后续验收与合并提交不改变本次发布代码身份。


本地集成补记：Case 独立代码已提交为 `12c913e0` 后，将本片四个 Web 文件的变更
应用到当前 feat/refactor，保留 Case 全部代码与样式；仅在样式文件尾部并列保留两边
独立规则，集成提交为 `6ac9a0c0`。Web typecheck、diff 与 12 项定向 Chromium
（本片十项及两项 Case 配置／路径回归）通过。以该固定提交的独立 linux/amd64
Web 镜像再次重跑相同 12 项通过，镜像为
`sha256:518e3bd47305fa9f4affece24f9ebe087f7076fd04019d03abd671af4cb56f8b`；
对应源码最小上下文归档 SHA-256 为
`19727096e84b5f4ae7d4ea39dc42fe8f9cd3a24516f1b8a6ff2fd7f65141532e`。
该整合镜像先以独立 tag 构建，不覆盖另一 Case 发布的候选镜像。等待 Case 发布
`3df600e8` 的 platform／web 受管上下文均成功后，重新记录现有 Web 回滚镜像、日志、
37 个其他运行容器和配置摘要，再只切换 Web 至 `6ac9a0c0`，保留该 Case 发布的
API／stream-api／worker 及 0172 数据库迁移。最终 Web 实际运行上述整合镜像，
加载的 43 个 JS／CSS 文件 SHA-256 一致；公网登录、Agent 深层路由、根登录页、
两项 API 401 边界、浏览器部署前缀及平台健康检查全部通过。

最终 Web remote-release-finish 成功，保留最近三份成功上下文和引用／回滚版本；
随后再次核对 Web revision、37 个其他容器及配置不变。仅回收过期受管上下文和精确
rollback tags，不清理 BuildKit、卷、Workspace、数据库备份或业务数据。本片最终
正式 Web 发布版本为 `6ac9a0c0`；后续协作合并提交不改变此身份。主工作树原改动与
Case 功能全部保留，未推送。

FR-683 后续联合发布补记：Case 发布完成平台验收后，FR-682 将最终 Web 同步为
`ed2332fe`，完整保留本片节点编辑器源码并与 Case 一起通过 13 项实际镜像回归；
最终线上身份与容量收尾以紧随其后的 FR-682 记录为准。

### FR-682 Case 详情配置 platform／Web 联合发布 — DONE

依赖：FR-681 DONE。用户明确要求部署 Case 详情配置。最终平台源码为
`3df600e871fdbb820ce7e1d924ff6626677d578a`，最终 Web 源码为
`ed2332fe446b1b4f0f8476f224f5d3d57c1dd7c0`；Web 合并保留本次 Case 功能及
并行 FR-683 已发布的节点编辑器更新，平台不混入无关执行变更。

发布门禁在实际候选镜像的隔离 PostgreSQL 中发现：直接 `Session.commit()` 后仍
登记的创建补偿，会在后续删除事务回滚时误删已保存目录。修复为回滚后查询正式目录
记录，仅在记录不存在时补偿删除；不依赖可能被弱引用身份映射淘汰后重新加载的 ORM
对象状态。追加创建回滚用例，保留已提交目录删除回滚的回归用例。两次未通过的候选
均未切换线上服务，服务器保留受保护诊断。修复已合并回主工作树，临时工作树已归档。

platform／web 正式预检及 commit-bound 最小上下文 prepare 通过。最终源码归档
SHA-256 分别为
`ea5607dbb7ba28bb7345e9fef8645f8df2e0a25fd790ba8a87279cc3f814c984` 和
`d6d7383fab95a342b6f79704a91511c83b124aeb97d4650592149b17b1c45286`。
实际 linux/amd64 镜像为：

- platform：`sha256:7ccd1590bba1228509f98a2a80f61343566e7281409d89a9acdad44cb2f975a5`。
- web：`sha256:333038d40827cd6d47d52c8d54fb33dba33590445dccb77d21870e3bf067e440`。

实际平台镜像的隔离 PostgreSQL 回归 23 passed，覆盖全链迁移、Case API、目录
创建／删除／回滚与路径保护，以及本次配置测试。临时测试数据库和容器已移除，
测试前后 38 个业务容器的镜像和启动时间不变。最终联合 Web 镜像的真实静态资源
通过 13 项定向 Chromium 回归（3 项 Case、10 项节点编辑）；覆盖资料与模型能力
配置、卡片排序删除、节点即时字段保存，以及桌面／低高度布局。

保留旧服务日志和精确 rollback tags 后，正式迁移成功到
`0172_case_configuration`，同步替换 api／stream-api／worker，最终 Web 切换到
上述联合版本。OCI revision 按各自发布范围核对通过，平台 health／readiness、Web
HTTP、Case 新列以及强制 RLS／用户隔离策略检查正常。平台发布阶段其余 34 个运行
容器不变，最终 Web 切换阶段其余 37 个容器不变；含 Runtime Provider 与既有
Runtime，服务器 Compose／env 摘要保持一致。

最终版本的服务器真实 Chromium 验证 FlowWeave 登录、Case 路由、Agent 深层路由
和根登录页均通过，公网未登录 API 正确返回 401。全新浏览器确认认证请求带正式
部署前缀，无根 `/api/v1/` 请求；线上实际加载的 43 个 JS／CSS 文件 SHA-256 与
联合 Web 回归产物一致。没有向生产写入测试 Case 或业务节点。

platform／web remote-release-finish 均通过健康、版本及受管容量收尾，按规则保留
每个范围最近三份成功上下文及全部引用版本，回收过期受管上下文和精确 rollback
标签。未完成候选仍按至少七天规则保留，未清理共享 BuildKit、卷、Workspace 或
数据库备份。收尾后再次核对最终版本、平台健康、其他容器及配置正常。
当前与下一可执行切片均为 NONE；本验收提交不改变平台和 Web 的发布源码身份。

### FR-681 Case 详情配置与有序路径卡片 — DONE

依赖：FR-680 DONE。按当前用户需求，缩小左侧 Case 标题块，新建改为右侧详情
配置。基础配置独立保存名称、说明、目标、链接／文件资料和可选已有工作区；不选
工作区时使用 Case 专属目录，均复用当前用户的 Agent Runtime。已有会话冻结工作区。
保存后开放 Case 路径、会话配置页签，不自动创建初始路径卡片。

按用户澄清，路径卡片引用完整的流程运行记录（不是单个 NodeRun），使用现有
完整配置模板候选与独立执行副本契约，提供逐个添加、上下移动和删除。乐观锁拒绝
陈旧写入，排序通过临时非冲突位置满足数据库唯一约束；有执行／控制计划／任务
历史的卡片拒绝删除，源运行始终保留。会话配置保存供应商、模型、正式支持的思考
程度、不可变能力版本和用户认证；复用现有能力选择器，启动时传递这些配置。
移除会话页的工作区模式、系统上下文介绍和创建协调会话区块。

资料文件落在当前用户 Case 专属目录，上传限制 64 MB，资料总数最多 100 项。
授权读取以已登记的当前 Case 引用为准，逐级拒绝符号链接与非普通文件，文本／图片／
PDF 在中央弹窗预览，其他格式提供下载；未提交上传使用事务补偿。新迁移
`0172_case_configuration` 仅在已有隔离表 `cases` 上增加基础配置列，沿用现有
RLS／用户隔离清单，不创建新的共享数据表；Case 专属目录不出现在自由对话工作区
候选中。没有远程发布或修改运行中的 Runtime。

验证：Web typecheck、受影响 Web ESLint、Python Ruff／语法与 diff 检查通过；
7 项 SQLite 控制面／迁移测试覆盖基础配置、陈旧写入、资料越界与符号链接、路径
排序／删除保留源运行、用户隔离、模型配置及迁移往返保留历史数据。3 项定向
Chromium 回归覆盖右侧新建、多资料、已有工作区、多卡片排序／删除、能力配置恢复
和删除保护；截图核对 1440 三个页签及 1024 基础配置，无详情区横向溢出。
定向 Pyright 检查仍有原有诊断，本次新增行无诊断。

完整 PostgreSQL API 回归尝试未能启动：本机 Docker daemon 不可用，未执行
PostgreSQL 实库迁移、真实 Runtime 或远程验收；SQLite 通过不替代这些门禁。
当前与下一可执行切片均为 NONE；本切片完成后提交并停止。

### FR-680 节点紧凑单页表单与窄侧栏 — DONE

依赖：FR-679 DONE。按用户截图反馈，将节点详情改为单列单页表单；输入／输出各以
一行摘要展示，点击在弹窗内增删和配置字段。启动提示词与上下文各为固定高度预览块，
点击查看完整正文并编辑；弹窗应用仅更新本地表单，统一由“保存节点”持久化，取消／
Esc 不改正文且不关闭底层表单。目录选择使用可键盘操作的自定义列表。侧栏改为桌面
240px、小屏 216px，增加与删除按钮使用独立语义样式，未分类加号为绿色。

Web typecheck、受影响 ESLint、diff 检查及 7 项定向 Chromium 回归通过；截图核对
1440／1024 宽度的侧栏、字段行、固定高度文本块及详情弹窗。覆盖单次完整保存载荷、
取消、Esc／焦点恢复、重复字段拒绝、类型切换、目录键盘选择与复制节点。回归使用
受控 API，不写业务节点。仅修改 Web；Alembic head 仍为
`0171_remove_flow_run_revision_drafts`。

发布验收（2026-10-24）：代码及 Web 发布版本为
`0c30d7864268445df42d202e85b456c03ae22a53`。正式 Web 预检及 commit-bound 最小
上下文 prepare 通过，源码归档 SHA-256 为
`bbe365db9f82aaa97c90f312ed7548a1dacef305380ec4516067ebd7ed10509c`。
实际 linux/amd64 Web 镜像为
`sha256:003341766028a7d8adea95c75575d1dc9029170c81fdb91ab655e61e71002f2d`，
OCI revision 与发布提交一致。切换前导出构建镜像的实际静态资源，以受控 API 重跑
相同 7 项 Chromium 回归，全部通过；切换后核对实际加载的 21 个 JS／CSS 文件
SHA-256，均与线上运行镜像一致。截图已核对表单及输入／文本详情弹窗。

服务器保留原 Web 日志与精确 rollback tag 后只 recreate Web；其余 37 个运行容器
的镜像及启动时间均不变，包括 api／stream-api／worker／Runtime Provider 和既有
Runtime。Compose／env 摘要未变，Web HTTP 和平台 health／readiness 正常。
服务器实际 Chromium 验证公网前缀登录、Agent 深层路由与根登录页通过，两项公网 API
认证边界为 401。新浏览器上下文另经已验证 Web 入口的 SSH 转发核对 API 部署前缀、
401 边界及无页面异常；不记为本机公网直连。未修改服务器配置或业务节点。

Web remote-release-finish 通过版本、健康与路由验收，回收一份过期受管上下文及精确
过期 rollback tag，保留最近三份成功上下文与引用／回滚版本；收尾后再次核对 Web
版本、平台健康、其他容器和配置均正常。不清理共享 BuildKit、卷、Workspace 或数据库
备份。当前与下一可执行切片均为 NONE；验收文档提交不改变已发布代码身份，未推送。

### FR-679 远程事项删除与节点表单同步发布 — DONE

依赖：FR-678 DONE。按用户明确授权合并远程 feat/refactor 的 `c44b86fe`、
`1baf5103`，保留本地全部提交；原本地 HEAD 为 `30882560`。Git 自动合并没有
文本冲突。同步节点字段卡片布局、事项及控制会话删除、定时任务删除入口，并补齐
事项目录删除的父目录符号链接拒绝、提交后路径身份复核及回归。

发布前 Web typecheck、受影响 ESLint、平台产品模块及 API 测试 Ruff、Python AST、
diff 与任务状态检查通过；10 项定向 Chromium 回归通过，使用受控 API／WebSocket。
Alembic 唯一 head 仍为 `0171_remove_flow_run_revision_drafts`，迁移及 Runtime 未改。
平台／Web 正式预检通过。

发布验收（2026-10-24）：合并与部署代码提交为
`4cf036b33e5f2d53ce57cc659c56e04ce5551b06`，原本地与远程 HEAD 均为其祖先。
测试夹具补充提交 `2f742249` 仅补齐显式用户上下文、用户项目根与主页导航，未改变
镜像内应用源码。固定实际平台镜像、独立 PostgreSQL 临时容器的 10 项定向回归通过，
覆盖删除控制元数据而保留关联 FlowRun、活动执行与未完成计划拒删、提交前保留目录、
回滚保留目录及记录、父目录／末级符号链接拒绝、提交后替换路径拒绝。临时测试容器与
网络已移除，不操作业务数据。初次扩展旧目录套件还暴露 11 项缺少用户身份或沿用旧根
路径断言的既有夹具失败；本片未修改这些旧用例，也未将扩展套件计为全套通过。

Web typecheck、受影响 ESLint、产品模块及 API 测试 Ruff、工作目录模块 Pyright
（显式使用项目 Python，零错误）、AST、diff 与任务状态检查通过。新增事项删除确认／
取消／服务端拒绝后保留，以及定时任务删除而保留会话的 Chromium 回归均通过；连同
此前十项共 12 个不同用例。构建镜像导出的实际静态资源又完成相同 12 项回归，使用
受控 API／WebSocket，不替代真实模型执行或业务会话删除验收。加载的 47 个 JS／CSS
文件 SHA-256 与切换后的运行镜像一致。

正式 commit-bound 最小上下文源码归档 SHA-256：platform 为
`72194c261b95ed48236a7c3913f830234d3e05d89d6994e8305ebba3b913521c`，web 为
`f379d591e6246a2263c49ccf92bdc381dcb4938b762270888b27a5215db7151e`。
实际 linux/amd64 镜像：platform 为
`sha256:a8fb01afc3ee1ae4cc7f27e85be60c363a1916ad1838417a9cc68a26587c537a`，web 为
`sha256:c8208d3a088a62811e27c9dd59d28abdddb78a1d304e1c6aed159f82e1cb57dd`。
均校验 OCI revision；服务器保留原服务日志和精确 rollback tags，正式 migration
成功后同步 recreate api／stream-api／worker／web。四服务同一代码版本，health／
readiness／Web HTTP 正常，Alembic head 不变；其余 34 个运行容器的镜像与启动时间、
会话 Binding 身份摘要和服务器 Compose／env 摘要均不变，未修改或替换现有 Runtime。

服务器实际 Chromium 验证公网前缀登录、Agent 深层路由及根登录页通过，两项公网 API
认证边界均为 401。另在新浏览器上下文经已验证 Web 入口的 SSH 转发核对 API 请求均
使用部署前缀、无页面异常；不将转发记为本机公网直连。未向业务会话发送、暂停、继续
或删除请求。platform／web remote-release-finish 均通过健康、版本与路由门禁，回收
两份过期受管上下文并完成精确 rollback tag 保留，保留每 scope 最近三份成功上下文
和引用版本。未清理共享 BuildKit、卷、Workspace 或数据库备份。当前与下一可执行
切片均为 NONE；后续验收文档提交不改变已发布应用代码身份，未推送。

### FR-678 远程场景与节点界面合并发布 — DONE

依赖：FR-677 DONE。按用户明确授权合并远程 feat/refactor 的两个新提交
`33ee3f36`、`73533f13`，保留本地全部提交；原本地 HEAD 为 `3ae14637`。
Git 自动合并没有文本冲突。远程改动只涉及 Web 的 Case 工作区、节点详情编辑和
直接复制节点；同步调整场景回归的旧标题断言，并验证新版 Case 路径导航。

发布前验收：Web typecheck、受影响 ESLint、git diff --check 通过，10 项定向
Chromium 回归通过，涵盖节点详情、完整配置、复制载荷、提示词编辑、场景创建与路径、
会话配置、路由返回以及活动列表恢复。浏览器使用受控 API／WebSocket，未向业务
会话发送消息。Alembic 唯一 head 仍为 `0171_remove_flow_run_revision_drafts`。
服务器只读核对确认平台与 Web 均运行 FR-677 的 `0771943c`；本次仅发布 Web，
不涉及平台、迁移、OpenHands 或 Runtime。

发布验收（2026-10-24）：合并与发布代码提交为
`379a341dd8a7443ba6e88afd4aa87393195c6f47`，原本地与远程 HEAD 均为其祖先。
正式 Web 预检、commit-bound 最小上下文 prepare 通过，源码归档 SHA-256 为
`9989b9ad5d46e172887753463773b87722fd4553f5f97d1b05ea022f94b93628`。
实际 Web 镜像为
`sha256:ea91a660940d1dcbc0a3671a3e1f4a13f59bce74050af9714917e1c0aa6c9d6b`，
已核对 linux/amd64 与 OCI revision。切换前从构建镜像导出静态资源，使用受控
API／WebSocket 重跑同一批 10 项 Chromium 回归，全部通过；切换后核对其加载的
46 个 JS／CSS 文件 SHA-256，均与线上运行镜像一致。此回归不替代真实模型执行。

服务器保留原 Web 日志及精确 rollback tag 后，仅 recreate Web；其余 37 个运行
容器的镜像和启动时间均未变化，包括 api／stream-api／worker／Runtime Provider
与既有 Runtime。Compose／env 摘要未变，Web HTTP 及平台 health／readiness 正常。
服务器实际 Chromium 验证公网前缀登录、Agent 深层路由与根登录入口通过；两项
公网 API 认证边界为 401。公网 HTML 与两项入口静态资源的内容摘要和运行镜像一致，
部署前缀与 MIME 正确；私有地址、配置和日志未复制进 Git。

Web remote-release-finish 通过版本、健康与容量收尾，本次无过期受管上下文候选，
保留各 scope 最近三份成功上下文与引用／回滚版本，并完成精确 rollback 镜像
保留流程。未删除卷、Workspace 或数据库备份，未清理共享 BuildKit。当前与下一
可执行切片均为 NONE；本地验收补记提交不改变上述已发布代码身份，未推送。

### FR-672 暂停控制直达、异步归属与历史鉴权隔离 — DONE

依赖：FR-671 DONE。用户授权继续暂停与 23 日发布后 503 排查。显式暂停直接调用
既有 OpenHands interrupt，不被事件补读的新进展或读取通道故障跳过／阻塞；请求与
异步回调冻结并校验 workspace／binding。历史 MCP 鉴权使用已有低优先级 history lane，
为原生暂停保留控制通道，不增加线程或数据库连接。以受控 API 的真实浏览器和实际
MCP handler 并发回归验证，再按本片授权执行 platform／web 发布。
只读线上排查的其他独立异常单独记录证据，不在本片改写 Runtime、迁移或服务器配置。

验收：OpenHands adapter／HTTP 执行器 282 项、历史 MCP／会话授权／正文／用户隔离
及新增双向通道阻塞回归 83 项通过，另 4 项 SDK 环境相关用例跳过。新增回归使用实际
MCP handler、真实线程池与信号量，在历史鉴权和暂停任一侧阻塞时验证另一侧可完成；
数据库和授权使用受控替身。Web typecheck、产品组件／新增测试 ESLint、产品模块／
新增测试 Ruff 与 format、diff／任务状态唯一性检查通过。真实 Chromium 共 7 项通过，
覆盖新事件／503 下点击仍提交 interrupt、迟到成功／失败不污染新会话，以及既有
暂停、Esc 双击确认和正式终态优先。浏览器采用受控 API／WebSocket，不替代生产
模型执行；未向业务会话发送消息、暂停或继续指令。

完整旧 product-flow 主工作台用例未计通过：原入口仍查询旧导航名“Agent 会话”，
临时适配入口后，又在进入暂停阶段之前被页头遮挡旧夹具的新建按钮；仅保留本片
暂停预期更新，不以强制点击绕过问题，也不在本片修改导航或布局。其既存 prefer-const
lint 仍保留，新增用例和产品组件无新增诊断。迁移未改，唯一 head 为
0170_revision_draft_owner；真实 PostgreSQL 业务／迁移测试未重跑。

线上只读取证（2026-10-24）：两个截图会话的正式 readiness 均为 error、正式结果
FAILED，历史有终端 Errno 11 资源暂不可用，以及重启后未完成工具的正式恢复错误。
当前对应 Runtime 未 OOM、进程数低于既定限制；这不能证明历史故障时未耗尽，也
不能据此将原因全部归于 23 日提交。暂停预检问题追溯至 20 日 e4063f23，历史鉴权
占用控制 lane 来自 23 日 13:15 的 7716e53a。现存 API 日志另有 5 次事件读取 503，
集中在 24 日 02:37–02:41；服务 DNS 异常、Worker 连接池超时和一次语句超时集中
在凌晨，检查时数据库无阻塞／长事务。这些是分开的故障证据，不能声称单个补丁
已经解决全部历史 503。发布前先保存受影响服务日志，再仅发布本片 platform／web；
实际版本／健康／路由与受管收尾结果在发布后补记。当前与下一可执行代码切片均为 NONE。


FR-672 发布补记（2026-10-24）：代码提交
`4a974b0f35c71769c01c53be98fa5e27bc4baf8b`。正式 platform／web 预检、commit-bound
最小上下文 prepare 通过，源码归档 SHA-256 分别为
`4c1b89918feed1bdb7c199f16dee733d7918cca27c97f290be1864ec93240faf`、
`1cf7c8dea1b6e20b922c261765d65b33653a9553826df478ecb144905c97efd7`。
构建并检查 linux/amd64／OCI revision，平台与 Web 镜像分别为
`sha256:16c8fb4d8653619dde9b0e7273b7c8800d2dab5b9b48db681b86e27e8e4e8b9d`、
`sha256:c3651ef1f7a49b01d357a9ce587160b45f95985fe6817b894ed737429e9ab5c1`。
先在服务器受保护发布上下文内保存原 API／stream-api／Worker 的带时间戳完整日志，
再保留精确 rollback tags；日志未复制到 Git 或本机源码。正式 migration 成功，
仅同步 recreate api／stream-api／worker／web；四服务运行同一代码版本，health／
readiness／Web HTTP 正常，历史 MCP 模块摘要与冻结上下文一致。Alembic 唯一 head
仍为 0170_revision_draft_owner；服务器 Compose／env 摘要及其余 34 个容器的镜像、
启动时间均未变，包括 Runtime Provider 和既有 Runtime。

原两个会话的 owner／host／binding／Runtime Session／原生 Conversation／工作目录
身份摘要前后完全相同，发布后直接正式只读检查仍为原生 error；没有暂停、续跑或重放
业务任务。数据库检查无阻塞／长事务，发布后现存服务日志未发现新 503 或后台异常，
但观察窗口短且未发送真实业务消息，不能以此宣称历史资源／DNS／连接池故障已根治。
服务器实际 Chromium 完成公网前缀登录、Agent 深层路由、根登录及 API 401 边界；
导出运行 Web 镜像的实际资源，使用受控 API／WebSocket 重跑同样 7 项 Chromium
回归全部通过，实际加载的 45 个 JS／CSS SHA-256 与运行镜像一致。

platform／web remote-release-finish 的版本／健康门禁与容量收尾均通过，回收两份
过期受管成功上下文和对应旧镜像四个精确 rollback tags，保留最近三份成功上下文及
引用／回滚版本。不清理共享 BuildKit、卷、Workspace 或数据库备份。当前切片 NONE，
下一可执行切片 FR-673，仅登记后续故障取证，不在本片开始实施。

### FR-673 原生失败终态下未闭环工具会话的界面收口 — DONE

依赖：FR-672 DONE。用户再次确认两条会话仍显示运行；正式只读检查均为 ready=true、
execution_status=error，事件窗口有工具失败／重启恢复 AgentErrorEvent，但没有最终回复。
修复旧工具活动覆盖原生失败终态的问题，统一输入控制、侧栏圆环和过程展示；
AgentErrorEvent 本身仍可恢复，不独立判为终态。保持新消息提交确认与 binding 隔离，
失败不自动投递排队消息。完成定向 Chromium／静态检查后仅发布 Web，不重启业务 Runtime。

本片取证：两个用户指定 binding 的直接原生 readiness 与原生活动目录均返回 error，
没有仍在运行的证据；业务 Runtime 保持原镜像和原会话。前端旧逻辑让历史未闭环工具
覆盖失败终态，超过终态补读期限后仍保留暂停按钮和圆环。新增 Chromium 用例先在
修复前稳定失败（暂停按钮持续存在），修复后原生 error／stuck 均立即恢复控制、
停止运行展示，并将无结果工具与子任务标为结果未返回，不伪造完成事件。
后台正式事件补读仍保持有界、静默；队列在失败时保留且不自动发送。当前提交后的
readiness 仅采用该次发送后实际完成的原生读取，不把浏览器节流缓存当新观测；
前台恢复和消息确认会强制刷新，保留 POST 到正式用户事件的提交桥接。

验收：Web typecheck、受影响组件／新增用例 ESLint 与 diff 检查通过；真实 Chromium
17 项定向用例通过，覆盖失败无最终回复、暂停后 error、可恢复 AgentErrorEvent 仍
运行、新发送与陈旧失败竞态、队列、暂停直达／503、Esc、跨会话迟到回调及既有正式
终态补读。新增 5 项另以未返回 TaskAction 检查过程、悬浮摘要和子智能体详情。
浏览器 API／WebSocket 受控，未向真实业务会话发送消息、暂停、继续或重放命令；
线上只读检查两条原生状态与活动目录，未替换 Runtime。迁移不变，Alembic 唯一 head
仍为 0170_revision_draft_owner。源码提交时 Web 发布待完成，结果见下方发布补记；
历史资源／DNS／数据库 503 转 FR-674，不在本片声称根治。

FR-673 发布补记（2026-10-24）：代码提交
`26e938c41925b1e39e8b3e4662ad2137025a2bc3`。正式 web 预检与 commit-bound prepare
通过，最小源码归档 SHA-256 为
`6734df2e9874b979addfad8e06b3c6599791bbf6ad75a699edf9ebe4b4658434`；
实际 linux/amd64 Web 镜像为
`sha256:3491576efbc8c5fd4680607e31afbfa8c6bb72bd5bc8c7dbabb49abc99cbfef5`，
OCI revision 与代码提交一致。保留原 Web 日志和精确 rollback tag 后仅 recreate Web；
服务器 Compose／env 摘要及其余 37 个容器镜像、启动时间保持不变，包括全部平台
服务、Runtime Provider 和业务 Runtime。两个会话绑定身份摘要前后相同，直接原生
readiness／活动目录仍均为 error；无消息、暂停、续跑或任务重放。

公网前缀登录、Agent 深层路由、根登录及 API 401 边界均通过。导出运行 Web 镜像
的实际静态资源，以受控 API／WebSocket 重跑最终 17 项 Chromium 回归全部通过，
包括未返回子任务的过程、悬浮摘要和详情展示；45 个实际加载 JS／CSS 的 SHA-256
与运行镜像一致。这不替代真实 Runtime 的资源耗尽／数据库／DNS 故障复现。
remote-release-finish 的版本／健康门禁与受管容量收尾通过，保留最近三份成功上下文
及引用版本，回收一个过期精确 rollback tag；没有清理共享 BuildKit、卷、工作区或
数据库备份。当前切片 NONE，下一可执行 FR-674；本片结束，不开始后续实现。

### FR-674 历史终端资源错误与短时 503 复现实证 — DONE

依赖：FR-673 DONE。基于已保存日志及固定 Runtime 的正式事件，在隔离测试资源中
复现终端 Errno 11／未完成工具恢复，并区分 API 读取容量、数据库池／锁等待和 DNS
错误对 503 的影响；先取得可复现实证，再确定最小修复边界。当前生产检查无持续故障，
不能猜测提高资源上限、改写服务器配置或重启业务 Runtime；不自动继续原任务，不修改
OpenHands 源码，不用受控 HTTP 替身代替真实 Runtime／数据库故障验收。


验收：[本片取证报告](runtime-incident-2026-10-24.md) 保留已确认事实、复现条件和因果边界。
新增 incident_recovery_check.py 与 database_incident_check.py 两个可重复执行的隔离探针；
显式 opt-in／Docker 边界、固定原生 source、数据库固定 loopback URL／空库检查均存在。
实际故障 Runtime 镜像为四包1.49.5、source d3a9a1f99b144d8799df170c1e1ee9ca0bf4b19d，
同一容器9月30日创建；23日发生停启，未原地切换到仓库当前1.54.0。Runtime 时区核对为UTC。
真实 PID 耗尽复现原生 libtmux/subprocess BlockingIOError／errno11，释放后恢复；真实
Agent Server HTTP 的工具运行中杀进程、同目录重启，保留原 conversation、tool_call_id 和
五个正式事件，追加一个原生重启恢复错误，状态error且无assistant最终回复，不修改安装源码。

独立 PostgreSQL 完整正式迁移到0170_revision_draft_owner；真实同步池耗尽、Worker实际
claim 的普通异步池耗尽、环境版本父行锁／SQLSTATE57014、同一行锁阻塞两个读取线程后
第三次 run_blocking 产生 RUNTIME_READ_SATURATED 503，以及无外网 .invalid 解析失败均
复现。锁释放后读取／control／普通异步查询恢复；所有池 checked-out 归零。七类故障与
恢复场景全部通过，原生两项及数据库完整组在最终源码／边界检查下重跑通过。Ruff、format、
Python语法、无 opt-in 拒绝执行、diff与任务唯一性检查通过；Alembic唯一head未变。

只读历史证据确认23日23:34资源错误先于23:39停启，23:41才发生工具未完成的原生恢复；
凌晨DNS、Worker claim池超时、五条events GET503与一次环境锁语句超时为其他时间段的
独立记录。已无该时间段Docker事件和原始资源错误调用栈；现有日志也无五条503的响应
错误码和当时阻塞者。PID实验不能证明生产512配额曾触顶，不能将所有异常归因同一
23日提交。下一最小修复边界为保留安全关联信息并缩短既有Runtime观测中的不必要环境
锁持有；不简单删除引用／删除互斥锁，也不盲目加连接或重启业务Runtime。

本片未发布平台／Runtime、未改服务器配置／生产配额；只创建并移除自身隔离测试容器，
前后38个既有容器镜像与启动时间一致。当前切片NONE，下一可执行FR-675；提交后停止。

### FR-675 读取 503 的安全关联证据与 Runtime 观测锁边界 — DONE

依赖：FR-674 DONE。先为既有读取失败保留安全的错误码、lane和request-id关联，验证临时
饱和、原生Runtime错误、数据库错误可区分且不输出私有入口、Secret或消息内容。以FR-674
真实行锁复现为入口，核对已激活Runtime的冻结引用和generation fencing，在保留环境引用／
删除互斥、新建与replacement保护的前提下确定并实施最小观测锁修复。必须使用真实独立
PostgreSQL验证竞争、失败恢复和隔离，不靠提高配额或受控HTTP替身宣称生产根因解决。
历史资源与DNS具体触发者继续保留证据缺口，不自动续跑用户任务。

实现：读取准入／执行和 HTTP 错误日志关联同一 UUID、安全错误码、lane／phase／分类与
路由模板；不记录异常正文、SQL、参数、请求原始 URL 或不可信 request-id，未处理异常
也不输出 traceback。Runtime 观测只读取已有持久化 FlowRun 引用并核对冻结版本、镜像
digest 和协议，避免获取引用创建锁并持有到外部观察结束；新引用、删除检查、原有 Provider
ensure／owner 锁和 generation CAS 保留，不绕过物理 Runtime 丢失后的恢复。

验收：本地定向 HTTP／诊断／观测路由 52 项通过。独立 PostgreSQL 正式完整迁移、真实
环境锁竞争、两个并发既有读取、新建引用仍阻塞及释放后恢复、实际锁超时的安全分类、
观测不持有父行／版本锁、删除保护、冻结身份、私有子执行隔离与共享顶层可见性，以及
replacement lease 后拒绝旧 generation 命令均通过；所有连接归还。实际 Provider／模型 I/O
未纳入新锁探针，完整 replacement 由既有回归另行覆盖，不能称为生产路由验收。

扩展回归在独立 PostgreSQL 中 112 passed、17 failed；同一容器环境用未修改 HEAD
对照为 98 passed、18 failed，没有新增失败。剩余失败为既有 wakeup 夹具／返回值、
环境发布／终端／清理夹具和两项未认证错误路由预期，不计通过。修复受影响日志测试的
Alembic fileConfig logger 隔离后，新诊断用例在混合顺序下全部通过，慢请求脱敏回归
也通过。随后收紧未知异常日志并修正慢请求用例单独执行的迁移依赖，最终同环境定向
HTTP／诊断／观测路由 53 项全部通过，测试容器中的十个受影响 Python 文件与最终源码
逐字节一致。本机 Docker 未运行，未以本地数据库 fixture 错误替代远端独立数据库验收。

受影响 Ruff／format／语法、新诊断模块 Pyright（零错误）、diff／任务状态及依赖检查
通过；迁移未改，唯一 head 为0170_revision_draft_owner。探针前后38个既有容器镜像及
启动时间不变，仅移除自身隔离资源；未修改业务数据库、服务器配置、OpenHands 或 Runtime
镜像，未部署或续跑用户任务。详情见[取证报告](runtime-incident-2026-10-24.md)。历史五条
503 不追溯归为同一根因；当前NONE，下一可执行FR-676，提交后停止。

### FR-676 关联诊断与观测锁修复发布验收 — DONE

依赖：FR-675 DONE。使用已提交版本及正式 platform 预检／commit-bound 发布流程，
同步 API、stream-api 与 Worker，完成健康、版本、路由及安全错误关联验证后收尾受管
上下文；保留回滚证据，不修改服务器配置、业务 Runtime／配额或用户会话。仅对当前仍
存在的错误按新分类继续取证，不主动制造业务故障或把历史资源／DNS 证据缺口标为解决。

发布验收（2026-10-24）：代码版本为
`ef9f7c4027f390473ba3788700c14b01a73ccf63`。正式 platform 预检复述全部本地私有入口并
通过只读拓扑校验，commit-bound 最小上下文 prepare 成功，归档 SHA-256 为
`1a8d3f207bb887ecc382da730662a8be98a10ff3d8dd63bf23c764d0aac926fc`。
实际 linux/amd64 平台镜像为
`sha256:742a006544763aa2009287683bd165768a8e3ce62e178c01607b3cbc458519ad`，
OCI revision 与代码提交一致。没有覆盖应用源码，在该实际镜像及独立空 PostgreSQL 上
完成正式全量迁移、FR-675 锁竞争／恢复／删除保护／隔离／旧 generation fencing 探针，
并通过全部53项 HTTP／安全日志／观测路由回归；测试脚本和 pytest 库仅写入可丢弃测试
容器，六个受影响应用模块先与提交内容逐文件 SHA-256 核对。只移除自身测试容器，
此阶段38个既有容器镜像及启动时间不变，不记为业务故障注入或生产端到端执行。

服务器内保留原 API／stream-api／Worker 带时间戳日志及精确 rollback tags 后，正式
migration 成功，数据库 head 仍为0170_revision_draft_owner；仅同步 recreate 三个
平台服务。三服务使用同一镜像，六个应用模块与不可变发布上下文摘要一致，API 与
stream-api 的 health／readiness 通过；其余35个容器（包括 Web、Runtime Provider 和
全部业务 Runtime）的镜像及启动时间不变，Compose／env 摘要未变。

实际 Chromium 新上下文验证公网前缀登录、Agent 深层路由及根登录，公网 API 两项
401边界通过。另通过真实公网请求确认合法 UUID request-id 保留、非法头重新生成 UUID，
响应头与错误体一致。日志异常分类与脱敏由上述实际镜像隔离测试验证，没有为了产生
503而阻塞业务数据库或 Runtime。发布后148秒日志窗口未发现新503、错误分类日志、连接池、
DNS或语句超时；数据库检查无阻塞或超过30秒的其他事务。此观察不证明历史故障根治。

两个用户指定 binding 的身份摘要前后不变。发布前已观察到两条原生 readiness 和活动
目录均为 finished，发布后仍为 finished；这区别于 FR-673 取证时的 error，变化发生在
本次发布之前，不归因为本次修复。没有发送、暂停、继续或重放这两条业务会话，也未
读取最终回复正文或声称其任务内容已验收。

remote-release-finish 版本／健康门禁及容量收尾通过：保留各 scope 最近三份成功上下文
及所有引用／回滚版本，移除两份过期受管上下文和六个精确旧 rollback tags。不清理共享
BuildKit、卷、Workspace 或数据库备份。本片不改 OpenHands、Runtime 镜像、服务器
配置或资源配额；当前和下一可执行切片均为NONE，提交后停止。历史资源耗尽及DNS
触发者仍有证据缺口，不能把五条历史503逐条归为本片修复的环境锁机制。


### FR-671 活动状态读取失败的展示保留与后台核对隔离 — DONE

依赖：FR-670 DONE。修复切换路由后的活动查询首次 503 导致 placeholderData 消失、
运行集合被解释为空的问题；按用户／宿主／工作区／已知 Runtime 状态身份保留本标签页
最近成功活动快照，暂时失败有界重试并明确提示待更新。旧快照仅用于展示，不触发后台
队列投递或完成预热。Workspace 与 Flow Node 均在单会话后台完成核对暂时失败时保留
pending，继续返回已读取的正式活动目录；授权、协议与身份错误仍传播。
完成定向后端与真实 Chromium 故障回归后提交并按用户明确授权发布 platform／web；
不修改 OpenHands、Runtime 镜像、迁移或服务器配置。

验收：独立 PostgreSQL 临时容器完成当前完整迁移链，17 项活动／完成核对回归通过；
覆盖 Workspace／Flow Node 暂时饱和、超时、连接失败、pending 的 commit／刷新、
恢复后正式最终回复未读，以及其他运行会话仍正常返回。权限、缺失身份、协议错误
继续传播。初次扩大筛选另命中一个无关标题任务旧夹具，因缺少用户主体失败；未修改
授权边界，精确活动筛选全部通过。临时 PostgreSQL 使用独立内存存储，已仅移除自身
测试容器，未操作业务库。Web typecheck、受影响 ESLint／产品模块 Ruff、diff 检查通过。
3 项真实 Chromium 定向回归通过：切换后首次 503／504 重试耗尽仍保留运行圆环，
403 清除旧展示且不重试；下一轮成功空快照在不点击会话时立即清除圆环和待更新提示。
旧路由缓存不覆盖更晚成功快照，保留数据不触发后台队列或完成预热。
Alembic 唯一 head 保持 0170_revision_draft_owner。代码提交后按用户授权继续本片发布，
不开始其他实现；实际上线验收另补记。当前与下一可执行切片均为 NONE。

FR-671 发布补记（2026-10-24）：代码版本
`ef39c4fdbf15cf3af2566fae45f79758e2c20cee`。正式 platform／web 预检及
commit-bound 最小上下文 prepare 通过；两份归档 SHA-256 分别为
`b5f66c3ff1576833b424d25680a019c74c6ba0ee11aad8013de40a794de5c585`、
`2ce8b4bac19960271b46239cad8bb7ef83624efdc45cecc91ff45e705fc0a26e`。
linux/amd64 平台、Web 镜像分别为
`sha256:579ead6dad2c0aa06a3a1d8f4b0b9aac1b892c04d48a49415ce8f6e40f18c060`、
`sha256:68f6ff646fa60b430b6a162642464344da80357dc12125ddfc2a297ded4e290b`，
OCI revision 均为上述代码版本。保留精确 rollback tags 后，正式 migration 退出码为 0，
仅 recreate api／stream-api／worker／web；四服务版本、API health／readiness、
Worker 与 Web HTTP 验证通过。三个平台服务的新增完成核对模块摘要均与发布上下文一致；
Alembic 唯一 head 保持 `0170_revision_draft_owner`。

部署连接曾暂时中断，原操作最终成功返回；恢复后重新通过正式预检和只读版本／健康验收，
未重复激活或盲目回滚。服务器 Compose／env 摘要及其余 34 个容器的镜像／启动时间未变，
包括 Runtime Provider 和既有 Runtime；未替换 generation 或修改持久数据。
服务器实际 Chromium 的带前缀登录、Agent 深层路由、根登录页及公网 API 401 边界通过。
从运行 Web 镜像导出实际静态资源，以受控 API／WebSocket 完成六项 Chromium 回归，
覆盖新增 503／504 保留与自动恢复、403 清除，以及既有排队发送、后台完成未读与活动展示。
实际加载的 45 个 JS／CSS 文件 SHA-256 与运行容器一致；这些浏览器用例不替代真实
Runtime 业务消息验收，未向业务会话发送测试消息。
platform／web 的正式 remote-release-finish 均通过版本／健康门禁和受管容量收尾，
本次无待回收上下文或镜像。保留最近三份成功上下文及引用／回滚版本；未清理共享
BuildKit、卷、Workspace 或数据库备份。当前与下一可执行切片均为 NONE。

### FR-670 会话操作错误的紧凑提示与有界展示 — DONE

依赖：FR-669 DONE。按用户反馈，将会话发送等操作错误改为输入框上方的紧凑单行优先提示，
移除重复标题和大面积警告卡，提供显式关闭。普通操作错误八秒后清除，悬停／键盘聚焦时
暂停计时；新错误、重试、切换会话与卸载隔离旧计时器。读取失败仍保留正式 hydration
门控与显式重新读取，不自动消失或影响草稿／队列及实际投递状态。仅修改 Web，不改 Runtime。
验收：Web typecheck、受影响 ESLint 与 diff 检查通过。七项 Chromium 定向用例通过，
覆盖实际三次 bootstrap 模糊确认后的草稿恢复提示、1440／1024 宽度与约 36px 紧凑布局、
手动关闭、八秒自动清除、同文案重试的新计时器、悬停与键盘聚焦暂停、会话切换、迟到失败
隔离，以及 hydration 读取超时后持续保留重试入口并成功恢复。测试使用真实浏览器和受控 API，
不代表真实 Runtime 业务消息验收；未向业务会话发送测试消息。两种宽度实际截图核对通过。
Alembic 唯一 head 仍为 0170_revision_draft_owner，未修改迁移。按既有直接部署授权仅发布 Web，
实际发布验收完成后补记；当前与下一可执行切片均为 NONE。

FR-670 发布补记（2026-10-23）：代码提交 `c5930598016a6cf883e9f454b709884e068d9af5`。
正式 web 预检、commit-bound 最小上下文 prepare 与 linux/amd64 镜像构建通过，验证 OCI revision，
保存原 Web 镜像的精确 rollback tag 后仅 recreate web；其他 37 个容器的镜像及启动时间、
服务器 Compose／env 摘要均未变。Web HTTP、带前缀登录与 Agent 深层路由、根登录页的实际
服务器 Chromium 验证和未授权 API 401 边界通过。以线上 Web 镜像的实际 JS／CSS 重跑上述
七项受控 API Chromium 用例全部通过，实际加载的 45 个 JS／CSS 文件 SHA-256 与运行容器一致；
未访问业务会话或发送真实消息。正式 remote-release-finish 的版本／健康门禁与受管容量收尾通过。
未修改 API、stream-api、worker、Provider、Runtime 或业务数据；当前与下一可执行切片仍为 NONE。

### FR-669 正式消息查询契约与首发核对恢复 — DONE

依赖：FR-668 DONE。用户报告首发及继续发送报错后，在正式预检的目标只读检查日志、
服务／Runtime 状态、当前和回滚镜像中的实际适配器代码。九次创建请求均返回 504，
后续发送仍使用原草稿幂等键走创建核对；保留的原生事件包含一条用户消息、工具事件
和最终回复。查询短 `kind=MessageEvent` 返回空，而完整 Python 类型名查询得到唯一
用户事件。消息已执行，平台却因确认失败一直保留 PROVISIONING／AMBIGUOUS。
这不是网络超时的实证，页面“超时”是三次核对失败后的兜底文案。

根因定位到 17:59 的 `14838e27` 正式消息 ID 确认补丁。当前平台镜像和两个先前
发布镜像的 openhands.py SHA-256 相同，均包含错误筛选；最新案例合并未修改它，
但不能以“此前代码已有”推断上线功能正常或排除发布回归。原生 Runtime 未重启；
控制面无重启／OOM，健康正常，四核负载约 1、可用内存约 12 GiB、磁盘约 46 GiB。
这些状态仅排除检查时的资源耗尽，不能替代消息端到端验证。

修复仅涉及 FlowWeave：查询使用原生 EventService 要求的完整类身份，响应仍验证
短 JSON discriminator；首发丢响应核对沿正式 parent_id 允许唯一的 SystemPromptEvent
祖先链，拒绝任意其他事件、缺失祖先、循环与多个候选，不扫描正文／猜测时间或重发。
既有 reservation 可由相同幂等键重试完成激活，不自动重放用户操作或手工改业务数据库。
未修改 OpenHands 源码、source lock、Runtime 镜像、迁移或前端。

验收：新增 11 项回归修复前四项失败，修复后和完整适配器套件共 255 passed；
真实 PostgreSQL 首发明确失败、MCP 失败、丢响应不重发与系统提示祖先恢复共 5 passed。
这五项旧夹具补入显式用户主体，保留原产品权限边界；未修复无关旧工作区夹具。
新增 `scripts/openhands_message_ack_check.py` 在独立、无网络／挂载的实际 Runtime
容器启动原生 TCP 服务，用确定性 LLM 替身执行原生首发及续聊。旧发布代码复现
DomainError，修复代码两次发送均取得各自正式事件 ID；核对函数直接从平台源码加载，
验证懒生成系统提示后的恢复、两次核对仍只保留两条用户事件。没有向业务会话发送
测试消息，没有调用外部模型或修改安装的 SDK。新增脚本／测试 Ruff、受影响模块 Ruff、
Python AST、diff／状态检查通过，Alembic 唯一 head 保持 0170_revision_draft_owner。
发布验收将在实际完成后补记。

FR-669 发布补记（2026-10-23）：代码提交
`db7f58a8352c735004a13a5b62d0b3ea0124adea`。实际 Runtime 验收还使用受影响会话
当前冻结镜像创建另一独立测试容器，首发、续聊、懒生成系统提示恢复及不重发同样通过；
生产会话容器／SDK 未修改。两种镜像均使用真实原生 HTTP 与确定性模型替身，未调用
外部模型。正式私有预检、platform remote-release-prepare 通过，源码归档 SHA-256 为
`7476a2f213f339c4fe2d45c810b418dbe95b76f88f3f35aa70211fd3cd2b1f17`。
构建 linux/amd64 平台镜像
`sha256:d9cf03623785c226cce353f3be17fc634aa53ea9b953747374189d53c751bcdb`，
验证 OCI revision 并保留精确回滚镜像。完成无新增 revision 的正式 migration，再同步
recreate api／stream-api／worker；三个服务运行同一提交且 health／readiness 正常，
正式 head 仍为 0170_revision_draft_owner。Web／Runtime／Provider 及其他共 35 个容器
镜像和启动时间未变，原 binding 身份摘要及服务器 Compose／env 摘要未变。

上线后以正式 adapter 对原受影响 reservation 做只读核对：完整类型筛选取得唯一原生
用户事件，首发核对准确恢复相同事件 ID，native finished；未写数据库、激活记录、
读取消息正文或重发消息。用户保留的同 UUID 草稿可由正常创建接口重试完成激活，
不需要手工改库或重做已经执行的操作。公网登录、Agent 深层路由、根登录与 401
认证边界在服务器实际 Chromium／HTTP 通过，上线后服务日志错误标记为零。
platform remote-release-finish 的版本／健康门禁与受管容量收尾通过；未删除卷、
Workspace 或业务记录。当前与下一可执行切片均为 NONE。


### FR-668 远程案例分支合并与平台／Web 发布 — DONE

依赖：FR-667 DONE。按用户本会话授权拉取并合并 origin/feat/refactor 的 36 个新提交，
保留本地会话修复、定时任务独立选择／展开、置顶顺序和工作区图片预览。合入案例空间、
控制计划、运行时修订及导航调整；筛选菜单采用远程无覆盖布局，节点会话继续沿用旧草稿／
队列存储键，缺失导航偏好时使用场景空间。未改 OpenHands／Runtime Provider 输入。

追加无操作的 0169 merge revision 连接两侧迁移；0170 补齐新运行修订表的租户字段、
按所属 FlowRun 回填、强制 RLS 与用户隔离注册，活动草稿唯一键加入 owner，保证共享
顶层运行中的各用户草稿独立。新双用户 API 回归验证列表、直接读取、修改拒绝与独立创建。
远程新增测试按现行错误信封、延迟 URL 输入、仅执行副本可纠偏及显式模型／Runtime
夹具更新；未放宽产品契约。案例／修订／逐步模板定向 PostgreSQL API 回归 14 passed，
历史引用套件 121 passed、4 skipped；全 test_api 尝试中既有节点确认夹具因未提供显式
模型失败，未将其计为通过。浏览器 11 项通过，包括新增场景空间默认导航／创建、
八项定时／置顶／图片回归与两项节点历史回归；采用受控 API，不替代生产业务会话。
独立 PostgreSQL 容器实跑现线上 head 到合并 head、旧草稿 owner 回填、非特权角色
双用户强制 RLS，以及 0170 downgrade／重升后的记录保留均通过，仅操作自建测试库。
Web typecheck、受影响 ESLint、追加迁移 Ruff、Python AST、diff 与状态唯一性核对通过。
发布执行仍按用户授权继续；部署验收另追加实际结果，不提前声明线上成功。

FR-668 发布补记（2026-10-23）：合并代码提交为
`46d6bd203b70b5fa2adc74fa513ccf755526076f`，远程 36 个提交均已成为其祖先；
发布收尾时远程跟踪分支也已指向该合并提交。使用正式预检与 commit-bound 最小上下文
发布 platform／web，归档 SHA-256
分别为 `f5e9535963529af5d6bca7605988fdae65683b06ee1aea1fe6a19c743ad74bf6`、
`45ae8873dc446e27b373f4845e31da765ea30b44b0ea6151e6771a3b3c65177a`。
最终平台和 Web 镜像分别为
`sha256:264a82c280fc740e7591a526c287ec8cee20dfc972a5f2c8352fb52dcf17eb09`、
`sha256:b6a813df1c1f028d4a0f885501ac7ec9577ff790274457a4afacca3207684dcb`；
均校验 linux/amd64 和 OCI revision。保存旧镜像精确回滚标签后，先正式 migration，
再同步 recreate api／stream-api／worker 和 Web；四个服务均运行同一提交，health／
readiness、Web HTTP 及上线后日志检查通过，错误标记为零。线上唯一 head 为
0170_revision_draft_owner；只读核对七张表强制 RLS、草稿 owner 非空及用户唯一键通过。
已有会话 binding 身份摘要保持一致；服务器 Compose／env 内容未变，其他 34 个容器的
镜像与启动时间未变。未更新或替换 Runtime Provider／OpenHands Runtime。

公网 FlowWeave 登录页、Agent 深层路由及根登录页在服务器侧实际 Chromium 通过；
公网无凭据 API 返回 401。浏览器经已验证 Web 入口的 SSH 转发核对 API 部署前缀、
授权边界与零页面错误；不将其描述为本机公网直连。按需转发大型 JS 曾导致测试加载
超时，后改为提取运行 Web 容器的实际 JS／CSS，缓存同锁定版本字体，并逐项与该容器
比对 SHA-256，51 项一致。基于这些实际产物和受控 API／WebSocket 的 11 项回归全部
通过；临时测试按部署前缀调整路径期望，未修改发布代码或访问业务会话内容。

platform／web remote-release-finish 均通过版本和健康门禁；按既定策略回收一份过期
受管成功上下文与精确 rollback tags，保留最近三份成功上下文和所有引用版本。
未清理共享 BuildKit、卷、Workspace 或业务数据库。当前与下一可执行切片均为 NONE。


### FR-667 撤回 Runtime 扩展并收敛工作区文件交付 — DONE

依赖：FR-666 DONE。用户明确要求不修改 OpenHands 后，撤回 FR-666 的原生工具扩展，
恢复先前 source lock、归档／provenance、Dockerfile 和平台契约。保留 FlowWeave 的
当前工作区相对图片解析、binding 授权及预览修复；将工具自动输出的真实复制／存在核验
纳入平台交付上下文。工作目录只决定默认相对路径，交付指令不声称能强制模型或工具的
任意写入位置；不把模型生成的错误路径改写成不存在的文件，也不开放内部状态目录。
原发布在只读预检、上下文准备和 rollback tag 保存后停止，未构建镜像、迁移或重启服务。
新发布仅使用修正后的 platform／web commit，旧 Runtime 上下文不会用于构建或发布。

验收：OpenHands 撤回提交 `2c8025f` 的整棵源码树与原锁定 `73e3cd8e` 无差异，
FlowWeave 的六个 Runtime 输入／契约文件均逐字节恢复到本任务前版本，删除未发布的新 SDK
归档。工作区文件路径／符号链接边界及 Runtime 工作目录适配 14 项、图片投影 36 项、
源码供应链与固定归档 5 项通过；交付上下文 AST 通过，Ruff 与提交前基线相同
（六项既存 E501、零新增）。FR-666 的两项浏览器 E2E 和 Web 静态检查仍覆盖保留的
前端变更，本片未再次修改 Web。diff／staged scope／状态唯一性检查通过，迁移未改。

原准备的两个受管发布上下文已标记失败／被替代，Runtime 上下文标记取消；服务运行
版本未变，Runtime 镜像构建和服务替换均未开始。不删除上下文、工作区或任何业务数据。
本片完成后按仓库切片规则提交并停止，尚未执行修正后 platform／web 发布。
当前与下一可执行代码切片均为 NONE。


FR-667 发布补记（2026-10-23）：按用户重新授权，发布代码版本
`19e07e3b0bc6c03801e958323bf1de6174ffcd5f` 的 platform／web；没有构建、更新或替换
OpenHands Runtime／Runtime Provider。发布前逐字节确认 Runtime source lock、Dockerfile、
provenance、契约及平台身份常量与此前线上代码 `58d1028e` 一致，继续使用原固定源码。

platform 与 web 均执行正式私有配置预检、commit-bound remote-release-prepare，归档 SHA-256
分别为 `063455d71fbbd1699ad9bb52e5a8cb9509b801c4e07c917c37c7555b58981725`、
`72262196a82ab83da7a0899e3cd28166cac59b78228434e4f494b554be596974`。
两个 linux/amd64 镜像均检查 OCI revision；platform 镜像为
`sha256:784fe6c9ae50f13793482c7453590f6cf9c2c17739d3ff545a1c6c1901ae188c`，
web 镜像为 `sha256:caa76a973d56e59825af3405476b38af32a535b8c1817e993264eca16a3a4a16`。
保留旧镜像 rollback tag 后先运行正式 migration，退出码为 0，唯一 head 仍为
0162_merge_history_credential；随后只 recreate api、stream-api、worker、web，四个服务
运行同一代码 revision。API／stream-api health 与 readiness、Worker 状态及 Web HTTP
均通过，容器内工作区交付配置源码 SHA-256 与冻结构建上下文一致。

实际服务器 Chromium 验证公网 FlowWeave 登录、Agent 深层路由及根登录页均成功，两个
未认证 API 入口返回 401。经 SSH 转发已声明的 Web 入口，在全新浏览器上下文核对实际
API 请求使用 /flowweave/api/v1，根 /api/v1 无请求，页面无 JavaScript 错误；该转发
验证不记作本机公网直连。使用部署后的实际静态资源与受控 API 完成工作区图片 E2E，
覆盖中文相对／绝对／sandbox 图片、当前 binding 重绑定、越界拒绝和中央预览；为部署
前缀仅调整临时测试副本的路径断言，没有修改正式产品或测试源码。实际加载的 43 个
JS／CSS 文件 SHA-256 均与新 Web 镜像一致。未向业务会话发送测试消息或读取私有历史。

两个 scope 的 remote-release-finish 均通过版本、健康及路由门禁，回收三份过期受管
成功上下文和两张无引用旧镜像的四个精确 rollback tags；保留每个 scope 最近三份成功
上下文、回滚和所有引用版本。原已取消上下文仍遵循失败保留策略，不扩大清理范围。
收尾后再次验证四个服务版本／健康与配置源码；包含 Runtime Provider 和现存 Runtime
在内的其余 34 个容器镜像与启动时间未变，服务器 Compose／环境文件摘要未变。
没有清理共享 BuildKit、容器、卷、Workspace 或数据库备份。当前与下一可执行切片均为 NONE。

### FR-666 浏览器截图归属当前会话工作区 — DONE

后续纠正：本片原生工具扩展及新 Runtime source lock 已按用户要求在 FR-667 撤回；
下述记录保留为历史审计，不表示当前版本仍包含该 OpenHands 改动。

依赖：FR-665 DONE。固定 OpenHands 浏览器在每次原生 Tool 调用返回时，以正式
conversation.state.workspace.working_dir 和 conversation ID 冻结本次 Observation 的
输出目录为 `<当前工作区>/artifacts/browser/<原生会话 ID>/`；不修改共享执行器的目录，
截图与长输出不再沿用首个会话的内部 observations 路径。阻止输出目录及截图文件符号
链接；事件序列化／恢复保留当次目录。OpenHands baseline 独立提交
`680013269c1852af8670aec19bbdcd396dcdd614`，同步 source lock、不可变归档、Dockerfile、
provenance 和平台／镜像契约，归档 SHA-256 为
`77de1e6ad3ac15ffc6c68b8f31670e2bd47e544b21e4ae4345bb99defcddc02d`。

Agent Workspace 相对图片支持绑定的任意规范子工作区；FlowRun 的 REST 和 WebSocket
图片投影显式使用绑定／已授权 handle 的工作目录，不再回退共享 project 根。
Markdown 图片在 URL 清洗前解析为当前 binding 的文件接口，支持相对、绝对、sandbox
及历史 API 图片地址；拒绝其他用户目录、内部状态与越界地址，保留中央预览。
不改变工作区绑定、共享浏览器生命周期，也不迁移历史内部文件或部署。

验收：原生浏览器输出／Observation／ToolSet 36 项、平台图片投影 36 项、源码供应链与
固定归档架构检查 5 项、既有图片投影接口 1 项通过。新归档经正式 fetch_source 校验和
解包，四包版本一致，使用该归档模块执行新增原生输出探针通过；覆盖两个用户、同工作区
多会话、实际截图字节落盘、事件恢复和符号链接拒绝。Web typecheck、受影响 ESLint、
Pyright 新路径模块零错误、受影响 Ruff／Python AST、diff／依赖／状态核对通过。
Chromium 两项定向 E2E 通过，覆盖子工作区中文图片、旧 binding 重绑定、越界拒绝、
中央图片预览及 FlowRun 文件预览；同步修正既有 HTML 预览测试过时的 sandbox 断言，
与已有 popup 约定一致，产品 sandbox 行为未变。实际预览截图已核对。

扩展检查为 112 passed／28 failed；在修改前提交的隔离源码与测试中逐项复现相同 28 个
失败（会话夹具 18、既有架构检查 10），无新增失败。额外目录／文件作用域检查为
1 passed／3 failed，三个旧夹具失败亦在修改前提交逐项复现。原生 executor 扩展套件因
既有浏览器初始化超时中止（16 passed、3 setup errors），不将其计为通过；独立输出、
Observation 和 ToolSet 的上述 36 项全部完成。未执行模型、重建完整 Runtime 镜像或
生产会话验收；新镜像构建时仍须运行完整 contract_check。Alembic 唯一 head 保持
0162_merge_history_credential，无迁移。当前与下一可执行切片均为 NONE。

### 稳定性审计修复清单（2026-09-12）

| 切片 | 风险 | 状态 | 范围 |
| --- | --- | --- | --- |
| FR-335 | 已删除受管 Sandbox 的 generation 悬空引用 | DONE | 恢复两个 generation ledger 的 `ON DELETE SET NULL` 约束，升级时清理历史悬空引用，并让 reconcile 显式解绑。 |
| FR-336 | 初次 Runtime 供应遇到临时 Provider 不可用会永久降级 | DONE | 将短暂后端故障保持为可重试供应意图，限制 generation churn。 |
| FR-337 | FlowRun 初次供应任务耗尽后无受控恢复入口 | DONE | 增加安全、幂等且可审计的终态投递恢复。 |
| FR-338 | Diff 源文件跳转路径、树定位与 Git 历史入口修复 | DONE | 统一当前文件路径解析、懒加载目录展开和会话／Git Diff 行级跳转。 |
| FR-339 | Diff 跳转的规范文件坐标与逐层树定位 | DONE | 目录接口逐层确认祖先并返回规范路径后才打开预览，避免展示路径残留触发 404。 |
| FR-340 | Git 并排 Diff 的仓库根坐标修复 | DONE | 并排视图的每行跳转使用已授权仓库绝对根加仓库内相对路径，避免遗漏 `repos/<repository>` 前缀。 |
| FR-341 | 源文件预览行号与非破坏性跳转反馈 | DONE | 代码预览展示同步行号，跳转行短暂高亮；已打开文件仅从当前滚动位置就近、平滑定位。 |
| FR-342 | 根工作区 Git 历史展示修复 | DONE | 不再将与工作目录根重合的真实仓库误判为容器路径并过滤，保留最深仓库匹配。 |
| FR-343 | 历史 FlowRun Memory 隔离目录兼容回填 | DONE | 仅在完整验证既有 allocation 的所有权、锁、路径和权限后，补齐 FR-316 新增的空只读 Memory 挂载目录。 |
| FR-344 | 终态节点会话的只读 Runtime 恢复 | DONE | 终态 FlowRun 停止计算后，已有节点 Conversation 的只读查看会按冻结规格恢复同一持久 Runtime，同时保留写入拒绝。 |
| FR-345 | 历史冻结 Environment Runtime 契约兼容 | DONE | 只读恢复已绑定历史 Conversation 时，严格接受经审计的 OpenHands 1.44 冻结 manifest；新发布、执行和写入路径继续只接受当前 1.47 契约。 |
| FR-346 | 历史节点身份 Snapshot 只读兼容 | DONE | 已绑定历史 Conversation 的只读 host 可验证并投影无 Tool Policy 的 OpenHands 1.44 节点身份 Snapshot；新建与执行路径继续拒绝。 |
| FR-347 | 连续运行备用模型冻结回显 | DONE | 连续运行草稿保存时保留 `fallback_models`，避免严格写入投影将已选额度备用模型清空。 |
| FR-348 | 历史 Runtime 重建的冻结 Server 身份探针 | DONE | Runtime Provider 重建容器时按已验证 Environment Version 的冻结 OpenHands 身份探针，不再把全局当前版本错误套用于历史只读会话。 |
| FR-349 | 备用模型供应商选择状态回显 | DONE | 空选择不再伪装为列表首个供应商，避免模型依赖菜单保持空白而无法加入备用顺序。 |
| FR-350 | 备用模型优先级编辑分区 | DONE | 添加区与已选优先级列表分离，支持拖拽调整顺序，并统一保存语义。 |
| FR-351 | FlowRun 侧栏记录区固定与分页 | DONE | 侧栏摘要、运行方式和操作栏固定；记录区独立滚动并以每页 5 条显示，移除操作栏下方的冗余说明。 |
| FR-353 | Environment 发布基础镜像扁平化与失败诊断 | DONE | 将 Setup 容器在发布前扁平化为单层受控基础镜像，阻断版本继承造成的 RootFS 深度累积；GHCR TLS 超时返回稳定、无 Secret 的诊断码。 |
| FR-354 | OpenHands 基线升级的历史 Runtime 连续性 | DONE | 删除历史 Environment、Snapshot、节点和会话对 OpenHands 版本／commit／ref 的运行时准入；仅保留实际协议、路由、工具和能力校验。 |
| FR-364 | 节点会话 MessageEvent 完成投影与认证连续性 | DONE | 将 OpenHands 已结束活跃分支的 agent MessageEvent 作为正式完成身份投影；恢复节点协作会话的受控认证注入，并统一中文失败说明与候选输出卡片。 |
| FR-365 | 已完成 FlowRun 节点会话原生 Fork | DONE | 流程完成时保留节点源会话只读，但放开与普通会话一致的原生 Fork；取消流程／取消 Attempt 继续拒绝所有会话写入。 |
| FR-363 | 连续运行记录摘要查询修复 | DONE | 纠正 RunEvent 事件存在性子查询的主键字段，恢复连续运行记录列表与摘要加载。 |
| FR-362 | Environment 固定 provenance 跨 Docker Socket 隔离 | DONE | 固定 provenance／condenser overlay 通过 tar 流从 Runtime Provider 注入临时治理容器，杜绝 Docker daemon 将 `/app` 误解析为宿主机历史文件。 |
| OPS-01 | Docker rollback image / BuildKit cache 容量增长 | DONE | 建立带运行引用保护、dry-run 和显式确认的回收工具，并完成生产候选边界核验。 |
| OPS-02 | Docker rollback image / BuildKit cache 容量增长 | DONE | 已按授权使用 OPS-03 tag 级路径回收，并完成生产不变量与入口验证。 |
| OPS-03 | 多 rollback tag image 的安全回收 | DONE | 改为逐 tag、重查 Container 引用、不使用 `--force` 的回收路径。 |
| OPS-04 | 管理中心服务快照被串行 Docker 资源采样拖至请求超时 | DONE | Runtime Provider 将 Compose 与受管 Runtime 的资源采样改为最多 16 路并发、3 秒有界的 best-effort 收集；服务清单始终返回，超时样本仅显示为空。 |
| OPS-05 | 管理页并发读取导致 Agent Workspace 资源快照相互竞争 | DONE | Runtime Provider 在同一 3 秒只读窗口内优先采集 Agent Workspace，随后才用剩余预算采集 FlowRun 与 Compose 服务；独立有界线程池隔离工作容量，Docker daemon 串行部分 stats 请求时也不会让较低优先级样本挤掉 Agent Workspace 指标。 |
| OPS-06 | 发布上下文与环境 HOME 下载缓存持续堆积 | DONE | 按授权回收 76 个旧发布资产及 uv／闲置 IDE 缓存，现有 HOME 启用 uv 临时缓存，新增最小源码上下文与健康／引用门禁后的发布保留收尾。 |

### 模型调用重试与终态诊断（2026-09-23）

| 切片 | 风险 | 状态 | 范围 |
| --- | --- | --- | --- |
| FR-514 | 模型调用内部重试没有真实进度投影，最终错误以高干扰错误卡片展示 | DONE | OpenHands baseline commit `4e130c408745934743bc9be5c4b18c830020957b` 新增非持久化结构化 retry frame，真实投影 `1/5` 至 `5/5`，保留正式终态错误与脱敏分类；FlowWeave 按 binding/session 隔离状态，区分模型重试与 WebSocket 恢复，不重发用户消息、不删除会话、不显示红色错误卡片。源码归档固定为仓库内不可变包，SHA-256 `13a1812371687a4f57a4874cbb6b8cabe91fce041b1ba758affd5140ea4ee770`；未推送远端、未创建 PR。 |

### OpenHands 1.47 最小 Backport（2026-09-24）

| 切片 | 风险 | 状态 | 范围 |
| --- | --- | --- | --- |
| FR-515 | 1.47 Runtime 丢弃孤立 Observation、跨 Responses 输出项混合 delta，或在 Secret masking 时损坏 opaque Base64 Tool payload | DONE | 在隔离 worktree 的 `codex/openhands-1.47-backports` 分支，从已冻结 `5efe25b00698d39bc615b9dbe759c793e0617a13` 依次以 `-x` 移植 `dd8d9f6f3a280ab01a00fb7a3dc9ca791a372674`、`bf0c72c4164464e70347147afe7ea9476131080a` 和 `e8b1b26fdd828dc8421993fac1241999d14d1d93`，对应 fork commits 为 `f725a46a20abe65aee44e484b37c383f1d9a2d0d`、`a3b33a3863ebdc116556b5ba4efbe2d164d04e9c` 与 `d4b16bc434a42315f8f9ce1b56d550e92f716f38`。上游定向回归 `46 passed`；四个包仍均为 `1.47.0`，工作树及 whitespace 检查通过。尚未构建或发布该源码对应镜像，现有 FlowWeave contract probe 严格锁定已发布的 `4e130c…` provenance，故本切片不将 Runtime contract probe 记为已通过；它必须在 provenance／镜像切片中针对新 digest 执行。 |
| FR-516 | 最新 OpenHands 功能已合并到 `baseline`，但 FlowWeave Runtime 构建输入仍指向旧 fork 来源，导致构建身份不可追溯 | DONE | 已以不可变 `baseline` merge commit `a5ae33a9477f657d7d32cb348190c77a326f25e7` 创建本地归档，SHA-256 为 `fb98f3e408236817df3b20dc7a012101ebc7cd3b0813554de4c5a57fb6ed2d8b`；source lock、provenance、Runtime image build identity、共享身份与架构断言均指向该来源，上游合并父提交为 `5b36cacccc2bbe6f8fbce9e1d3ff4b0a3dcddadb`。归档内四个包元数据仍均为 `1.47.0`。完成归档/锁定一致性、Python 编译、Ruff、无数据库 fixture 的静态架构断言与 whitespace 检查；pytest 目标受本机无 Docker socket 的全局 Testcontainers fixture 阻断，未记为通过。未构建镜像、未运行容器 contract probe、未修改 Runtime Provider 或 Conversation 路由，故未伪造新的 image digest 或 Runtime Manifest 验证结论。 |
| FR-517 | FlowWeave 尚未将 OpenHands 原生 Conversation Runtime 状态路由纳入受治理恢复决策 | DONE | 在已冻结的 `baseline` source/input 之上，接入 `conversation_runtime_routes_v1`、`GET /api/conversations/{id}/runtime` 与 `POST /api/conversations/{id}/runtime/reprovision` 的正式状态契约；优先读取原生状态，并将非 `available`（含 `missing`、`ownership_lost`、`error`）映射为既有只读门禁。适配器仅暴露 reprovision 正式路由，不在生产恢复路径调用它；FlowWeave Runtime Provider 继续独占 generation replacement，不采用上游 per-conversation Docker 生命周期，也不自行推断可恢复性。 |
| FR-518 | 原生上下文压缩在 512k 边界才触发，压缩失败缺少安全、可行动的原因 | DONE | 新会话和新 Fork 将 OpenHands 原生 `LLMSummarizingCondenser.max_tokens` 冻结为 384,000（512,000 的 75%），保留原生 condense 生命周期；仅对正式 `NoCondensationAvailableException` 投影脱敏结构化压缩失败原因，并在会话工作过程呈现可展开终态，不重试或伪装成模型重连。既有会话保持其已持久化的原生阈值。 |
| FR-519 | 新建会话、Fork 与恢复路径冻结了不同的事件压缩阈值，Fork 可退回 10,000 | DONE | 将原生 `LLMSummarizingCondenser.max_size` 收敛为共享的 500，覆盖 Agent Workspace 新建、Fork、摘要器凭据恢复及 FlowNode Fork；不在线改写既有 Conversation 的持久化 condenser。 |
| FR-524 | 用户无法按需触发原生上下文压缩 | DONE | Agent Workspace 与 FlowRun node-session 的 `/` 菜单恢复“压缩上下文”；选择后只调用受授权的 OpenHands 原生 condense 控制接口，不追加用户 MESSAGE，压缩进度与结果继续仅由正式 `CONDENSATION_REQUESTED` / `CONDENSATION_COMPLETED` 事件渲染。 |
| FR-520 | 最新 baseline 的 ACP 代码引用了 1.47 固定 schema 中不存在的 `AcpMcpServer`，导致 Runtime image contract build 失败 | DONE | 在隔离 baseline 中移除不可用的 ACP-only 类型分支，保留固定 schema 已支持的 HTTP、SSE 与 stdio MCP transports；不更新依赖、lockfile、镜像基础 tag 或四个 OpenHands 包版本。FlowWeave source lock、provenance、Runtime Docker build identity 与 contract identity 已原子切换到新 compatibility commit。 |
| FR-521 | 旧 1.47 ACP schema 兼容补丁与新上游依赖图不兼容，且 FlowWeave Runtime provenance 仍指向过时来源 | DONE | `baseline` 已直接对齐 upstream `e21d77673b738f056676044600c4ad81c5a575c8`；FlowWeave Runtime source archive、依赖锁、contract/provenance、Fork 请求和受控 Codex catalog 已迁移至 1.49.5，移除私有 fork-condenser overlay，并以真实固定源码 contract probe 校验。 |
| FR-527 | 上游 1.49.5 基线不含当前 View 的精确 Token／事件指标路由，导致所有会话降级为未知 | DONE | 在合并上游后的 FlowWeave `baseline` 追加 `1d9e232635059f89c3015205f98e588894b9277c` 与 `7c432d8188ffe026ed15598683aba05bd72881f3`，恢复 `/api/conversations/{id}/context` 的 `total_tokens`、`event_count` 契约；FlowWeave Runtime source lock、归档、镜像 identity、domain identity 与 contract probe 都锁定新 commit，前端既有精确投影和未知态保护继续生效。 |
| FR-525 | 已发布的新 Runtime 镜像不会替换仍健康的 Agent Workspace generation，用户无法将旧 `/context` 契约升级为新镜像 | DONE | 新增受认证的 `POST /agent-workspaces/{workspace_id}/runtime/replacements`。它仅 fence 当前 active generation 并投递既有 Provider provisioning 任务；持久 Workspace、OpenHands Conversation/Event 与 Secret reference 不变，替换成功后由 Provider 绑定 N+1。 |
| FR-526 | 底栏把原生压缩触发值误展示为上下文窗口，且新会话仍在 75% 提前压缩 | DONE | 产品窗口固定为 512,000 Token；新会话与 Fork 把 OpenHands 原生压缩触发值冻结为该窗口的 80%（409,600）。底栏展示窗口而非触发值，并明确 80% 压缩策略。 |
| FR-522 | Agent 首屏 hydration 读取池暂时饱和时，浏览器在 503 后扇出 events、readiness、context 与 confirmation 回退读取，导致所有会话持续不可读 | DONE | `AGENT_RUNTIME_UNAVAILABLE` 503 保持单一 hydration 协调器并以 5 秒退避重试；不再启用四条独立 Runtime 读取。404 等非容量兼容错误仍保留既有回退，避免旧 Runtime 缺少 hydration 时无法打开会话。 |
| FR-523 | API Runtime read lane 忽略已声明的排队超时并将每个 worker 的三个短读槽在 250ms 后过早拒绝 | DONE | lane 现使用 `BLOCKING_POOL_TIMEOUT_SECONDS` 的受控 2 秒等待预算；API 默认互动读取容量从每 worker 3 提升到 4，四个 worker 的总数据库容量预算仍为 70/100，保留 20 条 PostgreSQL 连接余量。 |

### Agent 首屏 Runtime 读取隔离（2026-09-24）

| 切片 | 风险 | 状态 | 范围 |
| --- | --- | --- | --- |
| FIX-01 | 会话列表在 ASGI worker 内同步读取多个 OpenHands Conversation 状态；供应商限流或 Runtime 慢响应会耗尽 API worker，进而使普通首屏请求长期 pending | DONE | Agent Workspace 和 FlowRun 节点会话列表只返回受控数据库投影与明确 `unknown` 状态，不再从列表路由读取 Runtime；当前选中会话继续经既有受限 Runtime-read lane 对账。分页、排序、未读、写入权限与能力投影保持，且新增“列表不得触发 Runtime”回归。 |
| FIX-02 | FIX-01 将未选中会话状态统一为 `unknown`，导致后台运行会话的侧栏图标消失 | DONE | 保持会话列表零 Runtime 调用；新增独立活动快照接口，经低优先级有界读取通道单次调用 OpenHands running search，并将授权范围内的原生 Conversation ID 映射为 binding ID。前端独立轮询该投影，选中会话仍以精确 readiness／事件状态为准。 |
| FIX-03 | 长时间没有正式事件的运行会话被误呈现为“正在思考”，而原生 `error`／`stuck` 终态仍被普通未读蓝点覆盖 | DONE | 活动快照只读地投影运行中会话的正式事件空窗与原生 `error`／`stuck` 状态；侧栏以红色感叹号优先显示异常，终态异常抑制蓝点的视觉呈现但不改写 `unread`，运行中异常仍可同时显示正常蓝色未读点。会话内改为中性的“后台长时间未产生可确认进展。可暂停后继续以重新建立调用。”提示；不暂停、重试、重建或持久化任何会话状态。 |
| FIX-04 | 同一红色异常标记无法区分“仍在运行但无进展”与已异常终止 | DONE | 仍处于 native running 的长期无进展会话令红色感叹号以克制心跳动画显示；原生 `error`／`stuck` 终态保持静态。动画只反映既有只读活动投影，并尊重系统“减少动态效果”偏好。 |
| FIX-05 | 已读的历史异常仍长期显示红色感叹号，且运行中异常与蓝色未读点并排 | DONE | 红色感叹号现在是服务端 `unread` 的异常同位样式：未读且异常时替代蓝点并固定在相同位置；进入会话沿用既有已读写回后立即消失。运行中长期无进展时为心跳样式，原生终态异常保持静态；不新增持久状态或会话控制。 |
| FIX-06 | 用户手动标记未读被异常投影误显示为红色感叹号，且删除按钮与红标重叠 | DONE | `AgentConversationBinding.unread_origin` 区分 `MANUAL` 与 `SYSTEM`：手动未读始终为蓝点并可覆盖既有系统异常来源；只有系统来源的未读异常显示红色感叹号。历史未读保持普通蓝点。侧栏悬停显示删除按钮时同时隐藏红标；不改变 OpenHands、Runtime 或会话控制。 |
| FIX-07 | 已打开会话的“后台长时间无响应”提示只有文字，没有运行中心跳感叹号 | DONE | 会话内正式 `possibly_stuck` 投影现在显示红色心跳感叹号；它仅在原生会话仍运行且实时连接正常时出现，后续正式事件、连接恢复提示或终态会自动移除。不改变未读、OpenHands 或 Runtime 控制。 |

### FlowWeave Docker 网络收敛（2026-09-12）

| 切片 | 风险 | 状态 | 范围 |
| --- | --- | --- | --- |
| FR-366 | FlowWeave 固定控制面与动态 Runtime 共用 Docker 默认地址池 | DONE | 已为 control、docker-control 与 Runtime 动态地址池建立强制、显式且互不重叠的配置契约；未改变现有 Runtime 所有权或远端网络。 |
| FR-367 | Node Attempt 独占 Runtime/网络，偏离每个 FlowRun 单 Runtime 模型 | DONE | 新节点 Attempt 只解析并复用 FlowRun Runtime Session、容器、持久目录和专属网络；历史 Attempt Runtime 只读兼容与回收策略另行明确。 |
| FR-368 | FlowRun Runtime 网络仍由 Docker 默认池按大网段分配 | DONE | Runtime Provider 从 FR-366 冻结地址池为每个 FlowRun 分配小型、可审计、可回收的专属子网；临时构建网络也不得回退 Docker 默认池。 |
| FR-369 | 远程控制面删除 FlowRun 时仍可能在 API 内直连 Docker | DONE | 远程删除委托 Runtime Provider 回收历史 generation 网络候选，再回收当前 FlowRun 共享网络；API 保持无 Docker socket。 |
| FR-371 | Git 提交 Diff 返回文件页时丢失提交详情 | DONE | 将 Git 侧栏的已选提交提升为工作区范围状态；在文件与 Diff 页签切换时保留同一仓库的提交详情。 |
| FR-372 | 提交／改动审查缺少层级文件导航 | DONE | 提交审查与代码审查均使用仅含目标改动文件及其父目录的可折叠文件树，并在当前标签中切换 Diff。 |
| FR-374 | 会话完成后工作过程默认收起 | DONE | 已完成回复上方的工作过程默认收起为耗时／项目数摘要；执行中仍展开，用户可显式展开已完成详情。 |
| FR-375 | 输入区实时任务摘要紧凑化与悬停详情 | DONE | 实时任务摘要与工作区路径同列展示，避免压住会话底线；悬停或键盘聚焦显示原生任务快照详情。 |
| FR-376 | 输入区任务摘要行内收拢与详情层级 | DONE | 任务标签紧随工作区路径并缩至 20px；详情浮层在标签上方以独立层级显示，避免贴住会话边界或被输入区遮挡。 |
| FR-377 | 会话历史浏览与最新回复浮层恢复 | DONE | 历史分页不再吞掉用户上滑；离开底部后保留阅读位置并显示动态“跳到最新”浮层。 |
| FR-378 | 运行中上划的滚动竞争消除 | DONE | 自动内容更新不再以平滑滚动抢占用户手势；上划在捕获阶段立即取消未完成滚动并保持历史阅读锁。 |
| FR-379 | 会话历史异步分页与原始跳转样式恢复 | DONE | 首屏定位最新消息后仍在运行中读取更早历史；加载态仅覆盖实际请求，跳转控件恢复无波纹的简洁三点。 |
| FR-380 | 会话真实底部定位稳定性 | DONE | 首屏与“跳到最新”按真实内容高度即时定位；长历史不再因虚拟高度或平滑滚动停在中途。 |
| FR-381 | 共享 FlowRun Runtime 的节点工作区路径误判 | DONE | 新 Attempt 传入其记录级工作区上下文，并继续使用 FlowRun allocation，避免按旧节点目录错误拒绝。 |
| FR-382 | 会话／文件协作注释协议与呈现 | DONE | 固定系统提示词定义注释 ID 锚点回复；用户消息按完整注释结构传入；前端宽松按 ID 呈现，不校验模型输出。 |
| FR-383 | 发送区协作注释管理与评论编辑 | DONE | 发送区可查看、定位及编辑会话／文件注释；回复卡片复用定位并支持直接编辑评论。 |
| FR-384 | 引用与注释的统一上下文呈现 | DONE | 选区“添加到会话”直接建立可评论的锚点；发送区沿用会话／文件引用 chip 与定位交互，不再要求用户选择两套概念。 |
| FR-385 | 引用锚点的可见创建反馈与选区操作样式 | DONE | 会话／文件选区使用产品化按钮；创建成功立即显示引用 chip，失败可见；定位会话原文会高亮。 |
| FR-386 | 协作注释归属 OpenHands 消息元信息 | DONE | 注释随当前用户消息原生持久化并从消息回显；移除 FlowWeave 注释表 CRUD，不校验模型 marker。 |
| FR-387 | 协作注释草稿交互修正 | DONE | 精确定位引文、发送区详情浮层、可选评论和文件选区添加可用；不改变消息封套或服务端校验。 |
| FR-388 | 协作引用草稿删除 | DONE | 会话／文件引用 chip 可在发送前移除，且不会修改已发送消息或服务端数据。 |
| FR-389 | Web 镜像离线运行层修复 | DONE | 移除非运行必需的 Alpine 镜像源／vim 安装，避免无缓存 Web 发布受镜像源权限影响。 |
| FR-390 | Composer 非文本上下文发送 | DONE | 发送按钮与提交快捷键统一识别注释、图片/附件、会话引用和工作区路径为可发送内容。 |
| FR-391 | 文件注释定位与坐标呈现 | DONE | 文件锚点以缩略文件名和起止行列呈现；定位会重新打开锚定文件并保留精确选区高亮。 |
| FR-392 | 注释详情浮层与文件树导航完善 | DONE | 固定注释浮层并截断超长引用；支持外部／ESC 关闭和直接评论；文件定位逐层展开目录树。 |
| FR-393 | 协作锚点定位与紧凑呈现修正 | DONE | 注释气泡不与 Composer 控件重叠且位于跳转按钮上层；文件锚点以原生选区样式短暂呈现并定位至预览上三分之一；会话锚点按选区偏移精确复原。 |
| FR-394 | 已发送注释上下文与回复锚点呈现 | DONE | 发送后的会话／文件注释从原生用户消息元数据投影为可定位 chip；草稿内容优先显示发送操作；文件 chip 与会话引用同尺寸；回复锚点呈现为可点击链接。 |
| FR-395 | 回复注释链接的一次点击定位 | DONE | 回复中的已知注释链接阻断会话选区冒泡，并在展开详情时立即复用原文定位。 |
| FR-396 | 嵌套连续记录的共享 Runtime 与 Attempt 归属分离 | DONE | Runtime request builder 保留子记录的逻辑 FlowRun ID 用于 Attempt／工作区校验，仅以父 FlowRun ID 解析共享 allocation 与能力物化，避免导入记录启动门禁误报 owner invalid。 |
| FR-397 | 历史 Runtime owner 阻塞无法在修复后恢复 | DONE | 仅对明确记录旧 `RUNTIME_ALLOCATION_OWNER_INVALID` 的自动启动 Runtime 投递失败，以 CAS 重新投递同一 Attempt 的启动任务；继续复用 FlowRun Runtime。 |
| FR-398 | 长会话消息被手动展开按钮截断 | DONE | 删除长 Markdown 的预览阈值与“渲染完整消息”按钮；已完成回复／历史会话直接完整渲染，运行中继续由现有 native delta 流逐步追加并遵守阅读锁。 |
| FR-399 | 共享 FlowRun 项目根被 Runtime 误判为非法工作区 | DONE | 将共享物理 `project` mount 下的规范记录目录作为 OpenHands 逻辑根，并将明确的历史工作区身份失败纳入同一启动恢复。 |
| FR-400 | 记录工作区根入口统一 | DONE | 所有新建／共享 Attempt 和节点会话入口统一传入记录根，不再传物理 mount、Attempt 或逻辑子目录。 |
| FR-401 | 记录 ID 与 Runtime owner 身份分离 | DONE | 恢复以产品记录 ID 而非 FlowRun Runtime owner 选择 `project/<record-id>`，使共享 Runtime 中的不同记录继续隔离。 |
| FR-403 | 共享记录工作区的门禁／Provider 路径贯通 | DONE | 门禁 sidecar、Runtime replacement probe 与 Provider terminal 准入均使用 `project/<record-id>`；物理 `project` mount 仅作为多记录存储根。 |
| FR-405 | 共享记录工作区中的 FILE Artifact 输入隔离 | DONE | 自动 FILE Artifact 输入以 Attempt（而非执行或门禁 Conversation binding）作为受控上传所有者；私有会话附件仍只允许原 binding 使用。历史自动启动因旧 owner 校验失败时可重试并重新物化冻结输入。 |
| FR-406 | 自动启动 Runtime 投递失败的文本无关恢复 | DONE | 自动 Attempt 的 `START_BLOCKED + AUTOMATIC_RUNTIME_DELIVERY_FAILED` 是已知 `START_RUNTIME` 耗尽投影；恢复只依据该受控状态重投同一 Attempt，不再依赖可能截断的内部错误文本，`END_BLOCKED` 仍维持不可自动恢复。 |
| FR-407 | 流式回复 Markdown 重排闪烁 | DONE | 运行中 delta 以稳定的纯文本片段追加到独立回复气泡；正式完成事件才一次性切换为完整 Markdown，避免未闭合结构反复重排。 |
| FR-408 | Mermaid 全屏预览与缩放 | DONE | 已渲染 Mermaid 图表可打开全屏预览，并在其中缩小、放大或复位比例；保留图片／文本切换与源码复制。 |
| FR-409 | Mermaid 全屏自适应缩放与平移 | DONE | 100% 自动适配全屏可用视区；支持滚轮缩放、左键拖拽平移和视图复位。 |
| FR-410 | 回复注释直达定位 | DONE | 点击回复注释链接只执行既有原文定位，不再展开注释详情卡片。 |
| FR-411 | Mermaid 全屏 SVG 舞台坐标修正 | DONE | SVG 直接填充适配舞台，100% 居中；缩放只改变舞台尺寸，不再漂移至左上。 |
| FR-412 | 网站认证源变量命令级映射指导 | DONE | 平台继续按域名选择源凭据变量，同时允许 Agent 在匹配域名的单条命令中将其命令级映射到 Skill/脚本所需变量；禁止全局 export、跨域映射与凭据泄露。 |
| FR-413 | 网站认证变量映射说明泛化 | DONE | 移除提示词中所有特定 Skill/脚本变量示例，只保留与实现无关的域名匹配、命令级映射和安全边界说明。 |
| FR-419 | 网站认证结构化提示词目录 | DONE | 将不含明文的凭据目录改为明确的认证协议与动态 JSON，逐条声明主机匹配范围、认证类型及平台源变量映射。 |
| FR-414 | FlowRun 独立终端记录目录预创建 | DONE | FlowRun 终端在服务端创建并验证自身的规范记录目录后再连接，避免不存在的 cwd 使 OCI exec 失败；保持 Provider 的记录级隔离校验。 |
| FR-416 | 子智能体模型请求策略与墙钟耗时语义 | DONE | 工作台明确展示每次模型请求的 120 秒／3 次重试策略，并将耗时标为 TaskAction 到当前或正式结果的墙钟时间；不伪造 OpenHands 未发布的逐次重试事件。 |
| FR-418 | 暂停会话时的子智能体状态投影 | DONE | 当 OpenHands 正式会话状态为 paused 时，未返回 TaskObservation 的子任务在主对话活动卡中显示“已暂停，结果未返回”，并停止运行态头像；不伪造成已完成或子 Agent 进程已退出。 |
| FR-420 | 主会话异常终止时的子智能体状态投影 | DONE | 同一正式用户轮次出现 ERROR 后，未返回 TaskObservation 的子任务显示“主会话异常结束，结果未返回”，停止计时并不再计入运行中；不伪造成子任务自身失败。 |
| FR-421 | FlowRun 列表共享终端子弹窗 | DONE | 列表终端按钮在当前页面打开以 FlowRun 名称命名的子弹窗，复用 Runtime Terminal 的授权连接、拖拽选择、复制／输入与 tmux 操作；不打开浏览器新窗口。 |
| FR-422 | 流式工具活动在补读窗口中闪退 | DONE | 按正式事件 ID 合并 REST 与流式投影，并累积同一活动分支的最新页，避免工具卡在运行中被空过程和“正在思考”替代。 |
| FR-423 | Agent 会话 Runtime 投递短事务与无阻塞连接审计 | DONE | 消除 Agent Workspace 与 FlowNode 消息投递跨 OpenHands I/O 的 binding 行锁，并使会话读取不写连接审计行。 |
| FR-424 | Agent Workspace 运行中消息三阶段原生投递 | DONE | 运行中追加消息在独立 Runtime 段调用 OpenHands，前后仅保留短事务授权和投影。 |
| FR-425 | Agent 会话原生终态与收尾状态统一 | DONE | 所有会话运行／结束提示以 OpenHands `input-readiness` 为唯一终态事实；回复先到时明确显示原生收尾状态。 |
| FR-426 | 瞬态 native idle 不得收起运行过程 | DONE | 仅当同一轮已有正式回复／错误且 native 状态确认终态时自动收起；短暂 idle 后恢复 running 保留展开详情。 |
| FR-427 | FlowNode 运行中消息三阶段原生投递 | DONE | 运行中节点会话的授权和投影与 OpenHands user-event append 分离，Runtime 段不得访问或锁定 FlowWeave 数据库。 |
| FR-428 | FlowNode 空闲边界无数据库原生投递 | DONE | 节点会话直接发送也在独立 Runtime 段完成模型重绑和原生事件追加，短事务只负责授权、冻结与投影。 |
| FR-429 | 浏览器队列可靠性交付 | DONE | 浏览器本地队列持久、可恢复；只在正式 OpenHands cursor 返回后移除，歧义投递绝不自动重发。 |
| FR-430 | 已认证端到端可靠性交付验收 | DONE | 为现有 Agent 工作台产品流补足测试范围内的认证前置，使 FR-429 歧义投递持久化与不自动重发断言能实际执行；不改变生产认证或投递逻辑。 |
| FR-431 | 主会话／子智能体事件连续补读 | DONE | 原生 readiness 短暂报 idle 时，只要正式用户轮尚未出现终态，持续用正式 OpenHands cursor 补读；迟到的 TaskAction 无需暂停或继续即可进入主会话投影。 |
| FR-456 | 会话事件投影、完成同步与历史滚动锚点可靠性 | DONE | 运行中的会话固定增量追赶当前 OpenHands 事件；`next_cursor` 缺失或 WebSocket 假活时回读有界最新页，不再要求暂停／继续触发补齐。完成、断流重连和暂停／继续只协调当前会话事件、readiness 与确认状态，不再全量刷新 Runtime、列表或上下文。历史页推迟到本轮终态后加载，历史 prepend 以显式视口事务和关闭浏览器 scroll anchoring 保持阅读位置。 |
| FR-472 | 运行中压缩会话历史即时恢复 | DONE | 会话仍在运行、压缩中或压缩完成后刷新，历史分页立即继续读取，压缩前事件不再等本轮结束才显示。 |
| FR-473 | Agent 会话事件压缩阈值收紧 | DONE | 新建 Agent 会话冻结 OpenHands `LLMSummarizingCondenser.max_size=1,000`；达到第 1,001 个 view 事件即触发原生事件型压缩，256,000 token 阈值不变。既有会话保留创建时冻结的阈值。 |
| FR-475 | 会话用量累计 Token 实时投影 | DONE | 右侧既有“会话用量”仅将已有的累计 Token 数优先投影为 OpenHands `/context` 的累计供应商 usage；不新增字段、样式或底栏内容。 |
| FR-476 | 会话当前 View 用量未知态投影 | DONE | 仅对真实空 metrics 投影零 Token；唯一同模型正式 usage bucket 可恢复，非空但歧义的统计保持未知，前端不得将缺失当前 View 用量显示为 0。 |
| FR-478 | Markdown 文件预览相对链接跳转 | DONE | 点击工作区 Markdown 预览中的本地文件链接时，按当前文件目录解析并在文件工具中选择目标文件；不得让浏览器导航到拼接后的 FlowRun URL。 |
| FR-479 | 逐步运行当前节点详情与样式复用 | DONE | 逐步记录选中后，右侧展示同一记录当前节点；已有 Attempt 复用共享详情，待配置节点复用连续配置面板组件与样式，仅保留人工配置／启动差异。 |
| FR-480 | 连续／逐步旧节点会话续聊一致性 | DONE | 连续和逐步运行的旧节点统一复用共享 Agent 会话权限：原会话只读，但可新建可写会话或从已完成回复 Fork 继续。 |
| FR-481 | 普通 Agent 历史会话可写权限恢复 | DONE | 普通 Agent Workspace 会话 DTO 显式投影共享 Runtime 的可写状态；Runtime ACTIVE 时历史会话可继续输入，恢复中保持只读，FlowRun 节点会话权限不变。 |
| FR-482 | 终态事件缺失的会话同步有界收敛 | DONE | 当 OpenHands readiness 已终态但正式 user turn 没有 assistant、ERROR 或 Finish 后代时，按会话与用户事件限定补读窗口；超时解除同步锁、停止补读并将同步期间队列项标为结果不确定，不伪造终态。 |
| FR-486 | 连续／逐步候选输出 Gate 门禁一致性 | DONE | 两种模式都只能向后继节点流转 `GATE_PASSED` 的候选输出；删除逐步历史产物回退，并以定向服务回归锁定两条入口。 |
| FR-487 | 逐步／连续记录选择与操作栏一致性 | DONE | 逐步记录复用连续记录的多选、批量删除和即时隐藏交互，并恢复直接启动与连续记录删除操作。 |
| FR-488 | 嵌套 Markdown 源码围栏约束 | DONE | 平台系统上下文要求展示含代码块的 Markdown 源码时使用更长或不同类型的外层围栏，避免源码后段被渲染为会话内容。 |
| FR-489 | 既有会话认证同步可用性与会话配置层级 | DONE | 缺失认证同步迁移时返回可行动的稳定错误；会话配置以能力／认证顶层导航和能力类别二级导航呈现。 |
| FR-490 | 逐步／连续工作台选中与初始配置复制一致性 | DONE | 逐步记录创建、重新选中和复制均立即聚焦记录当前或起始节点并打开共享侧栏；复制首节点初始配置，保留启动门禁差异。 |
| FR-491 | 终态补读超时的误导提示移除 | DONE | 补读窗口到期仍解除同步、保护未提交队列项，但不再将本地兜底判断展示为页面级错误。 |
| FR-493 | OpenHands 当前 View Token 精确投影 | DONE | 固定用户授权的 OpenHands `1.47.0` fork 源码与不可变归档；FlowWeave 读取正式 `/context` 端点并将 `total_tokens` 投影为当前 View 用量，不累加或回退 `per_turn_token`。 |
| FR-496 | 会话侧栏置顶、活动聚合与命中定位 | DONE | 浏览器本地置顶仅改变侧栏展示位置；运行中或未读会话按更新时间聚合，并在活动或搜索选择后定位到对应会话和事件。 |
| FR-497 | 会话配置组合收拢与认证同步异常兼容 | DONE | Skill 组合收拢至能力工具栏菜单；既有会话认证同步兼容包装后的 PostgreSQL 缺失 schema 错误，并保留会话配置入口命名。 |
| FR-498 | 会话直接发送、暂停续答与队列原地编辑 | DONE | 普通发送同步显示用户消息并异步投递；暂停会话直接续答；浏览器投递队列保留原项原地编辑。 |
| FR-500 | 会话投递契约兼容与工作台连续定位交互 | DONE | 将缺失可选 `/context` 路由从会话启动硬失败中剥离；Skill 组合菜单支持外部点击关闭；用户消息定位条按指针连续产生波纹式刻度反馈。 |
| FR-503 | 逐步运行导入、拷贝与连续运行前端交互对齐 | DONE | 逐步运行新增、导入、记录选中、起始节点聚焦、右侧栏展示、配置下载/复制及首节点配置拷贝均复用连续运行的交互投影；后端导入重新生成 URL artifact 与 Gate ID，并保持待启动状态。 |
| FR-504 | OpenHands 当前 View 事件数精确投影 | DONE | OpenHands `/context` 在同一活动 View 快照中返回正式 `event_count`；FlowWeave 底栏只展示该值，旧 Runtime 缺字段时保持未知，不再使用完整历史事件数。 |
| FR-505 | 会话认证增量勾选收敛 | DONE | 移除认证页的撤销提示；已选择认证锁定且不能取消，只允许将未选择认证新增到本次同步。 |
| FR-506 | 会话后台刷新滚动稳定性 | DONE | 运行中会话的定时事件对账仅在可见事件身份或真实内容高度变化时对齐最新内容，避免无可见变化的刷新重复写入底部滚动位置。 |
| FR-507 | 会话前台恢复终态即时同步 | DONE | 浏览器从后台恢复或窗口重新聚焦时，立即从最新 OpenHands 事件窗口对账并刷新会话 readiness；合并连续恢复事件，避免完成结果必须刷新页面才显示。 |
| FR-512 | 会话乐观删除与相邻会话切换 | DONE | 确认删除后立即从本地会话投影移除目标并切换到可见列表中的相邻会话，DELETE 请求在后台执行；失败时恢复会话、置顶和未读投影，避免删除延迟造成“新会话”闪屏。 |
| FR-513 | 模型服务连接测试可行动错误 | DONE | 将可识别的上游订阅／额度、认证、限流、地址、连接和服务故障映射为安全、可行动的模型配置提示，不回显上游正文。 |
| FR-506 | 会话上下文 512k 默认压缩阈值 | DONE | 新建 Agent Workspace、FlowNode 会话及新 Fork 将 OpenHands `LLMSummarizingCondenser.max_tokens` 冻结为 512,000；工作台缺失正式阈值时使用同一默认值，既有会话继续展示并使用其已冻结配置。 |
| FR-457 | OpenHands 空响应自恢复与运行状态一致性 | DONE | 空 Agent Message 与 `source=environment` 的原生 corrective nudge 不再被识别为最终回复；纠正事件以“模型返回空响应，OpenHands 正在自动重试”呈现，左侧会话状态与底部按钮继续统一服从原生 execution status。 |
| FR-458 | 空响应恢复提示瞬时化与会话状态统一 | DONE | corrective nudge 只在它是当前最新事件且原生会话仍运行时复用实时状态行显示；后续事件或终态立即隐藏，历史工作过程不保留该提示。工作台所有运行控件复用同一原生状态投影。 |
| FR-459 | 原生错误事件的终态／可恢复呈现分流 | DONE | 仅 OpenHands ConversationErrorEvent 呈现为“本轮未能完成”的会话级终态卡片；AgentErrorEvent 与未知历史 ERROR 保持原生审计事实，按其正式父事件留在工作过程中呈现为可恢复异常，后续正式回复会明确标注 Agent 已继续完成，避免暂停／继续后的正常回复被历史错误卡片误覆盖。 |
| FR-460 | 会话发送框草稿持久化与工作区隔离 | DONE | 新会话草稿按宿主、工作区及工作目录隔离；已创建会话按工作区与会话隔离。文本、服务端已授权附件元数据、会话／工作区引用和协作注释在切换、Tab 切换及刷新后静默恢复；账号切换会清除这些本地记录。 |
| FR-462 | 过程解释文本会话引用 | DONE | 已持久化的 `ThinkAction` 与 Tool Action 可见 `thought` 可作为 FlowWeave 会话引用／协作锚点；工具参数、命令、Observation 与工具输出继续禁止作为隐式引用上下文。 |
| FR-464 | 新会话首条消息页面闪烁 | DONE | 创建响应返回后先写入本地会话与列表投影，再切换稳定 URL，避免草稿清除与路由会话水合之间短暂渲染空状态。 |
| FR-432 | 最终回复的临时 delta 呈现回退 | DONE | 停止将 WebSocket `delta` 累积或渲染为最终回复；最终 Markdown 只在 OpenHands 正式 assistant／完成事件持久化并投影后一次显示，过程状态与正式工具事件保持可见。 |
| FR-433 | OpenHands 错误终态工作台收束 | DONE | 将 OpenHands 原生 `ready=true, execution_status=error/stuck` 识别为可安全结束的终态，停止错误卡后的运行标记、停止按钮与“正在处理”，不以浏览器事件自行伪造状态。 |
| FR-434 | 错误终态与运行中追加投递呈现修正 | DONE | 空闲或原生错误终态的新消息仍先持久化浏览器投递意图，但不得短暂显示为消息队列；运行中直接追加在收到正式 cursor 前不伪装为已发送气泡或队列，流先到达同一正式 OpenHands 用户事件时立即确认收起，歧义／拒绝项保持可见、可恢复。 |
| FR-435 | 运行中追加消息的直觉式气泡确认 | DONE | 运行中“调整方向”立即显示用户消息气泡；气泡下方仅在正式 OpenHands user event 或 cursor 未确认前显示“正在追加到当前回复”，拒绝或歧义仍回到可操作投递项。 |
| FR-440 | 队列“调整方向”的同步气泡投影 | DONE | 队列按钮与空 composer 快捷键在将条目标记为原生追加的同一同步交互中创建临时用户气泡，不再等待 dispatch mutation，随后复用该气泡并按正式事件／cursor 收敛。 |
| FR-441 | 文件与 Diff 可读性、语法高亮统一 | DONE | 工作区文件、改动审查与 Git 提交 Diff 统一提升等宽正文与文件树字号；审查／Git 的统一和并排 Diff 按文件扩展名复用既有 Highlight.js 语法高亮。 |
| FR-442 | 会话文件变更按正式父事件归属 | DONE | 回复下的文件变更按 OpenHands `parent_id` 回溯至正式 user turn；工具活动保留既有呈现顺序，历史缺失父链时仍回退原线性活动范围。 |
| FR-443 | Git 统一 Diff 字号层叠修正 | DONE | Git 专用统一 Diff 的 `font` 简写不再覆盖共享 13px 基线，统一／并排模式保持同等正文尺寸与行高。 |
| FR-444 | 暂停后附件重思考归属校验 | DONE | 重思考首条含附件消息时，以会话共享项目根而非冻结子目录校验同一 binding 的私有附件；跨会话附件继续拒绝。 |
| FR-436 | 错误终态精确列表投影与首屏收束 | DONE | 会话列表不再把 OpenHands eventually-consistent `search?status=running` 当作运行事实；有界页面逐项读取精确 native readiness。浏览器在 exact readiness 尚未返回时，若最近正式 user turn 已有 OpenHands ERROR／完成事件，立即清除本地运行桥接，不显示转圈、停止或运行中输入提示。 |
| FR-437 | Responses 不完整终态关联诊断 | DONE | 在 FlowWeave 的正式 OpenHands 事件／状态读取边界，为原生错误终态写入一次脱敏关联日志，区分 Responses 不完整／缺少 completed／其他终态形态；不记录消息、输出、详情、凭据、端点或原始标识。 |
| FR-438 | Conversation／Fork 模型绑定一致性诊断 | DONE | 为创建、模型切换、原生 Fork 继承及错误终态记录脱敏 LLM 绑定证据，区分旧模型未切换与异常 Conversation 状态随 Fork 继承；不改变模型、Fork、重试或会话历史。 |
| FR-439 | 会话投递／Fork 全链路脱敏诊断 | DONE | 在 Agent Workspace 与 FlowNode 的 running／idle 投递选择、正式 user event append 成败、Fork 父子状态及 Responses 不完整终态增加脱敏诊断；记录有界事件计数、精确状态、上下文、压缩／恢复／重绑决策和匿名关联摘要，不记录正文、凭据、端点或原始身份。 |
| FR-446 | 会话上下文 256k 绝对压缩阈值 | DONE | Agent Workspace 与 FlowNode 不再按模型窗口的 80% 计算压缩阈值；可信当前 View 用量达到 256,000 tokens 时在空闲发送／恢复边界先执行经校验的 OpenHands 原生压缩，新会话和新 Fork 冻结同一原生 `max_tokens`。 |
| FR-450 | 会话 Token 进度展示真实压缩阈值 | DONE | 工作台 Token 进度以会话冻结的原生 `condenser_max_tokens` 为上限，缺失时使用当前 256,000 默认值；不再向用户展示模型物理 922k 窗口。 |
| FR-451 | Chat 模型协议与思考强度冻结 | DONE | API Key Chat Completions 模型显式绑定 OpenHands `api_mode=chat`，并在创建、切换与 fallback profile 中传入冻结的 `reasoning_effort`（含显式空值）；切换后校验 Runtime 实际思考档位，避免从 Responses 模型继承或由 SDK 默认补成 `high`。 |
| FR-452 | 模型切换 Registry 身份收敛 | DONE | OpenHands `switch_llm` 的 LLM registry 为 first-write-wins；主模型 usage_id 从供应商级身份收敛为 Runtime 会话密钥 HMAC 的完整有效配置身份，避免同供应商切换模型、思考强度、协议、地址或轮换凭据时复用旧 LLM。切换后仍严格校验供应商、模型、地址、协议和思考强度。 |
| FR-453 | 默认思考强度持久化一致性 | DONE | FlowWeave 的空思考强度表示采用固定 OpenHands 1.47 默认值；Runtime LLM payload 解析为可跨 `exclude_none` 持久化往返的正式 `high`，避免切换后立即回读为 high 并被误判漂移。显式选择的其他档位保持不变。 |
| FR-454 | 逐步运行同节点独立记录 | DONE | 中性画布中再次选择同一节点保存配置会建立独立的逐步记录与首个 Attempt，不会被已有待启动／运行记录拒绝；仅 `FLOW_TRANSITION` 下游占位可被配置或流转复用。 |
| FR-449 | 历史会话摘要器凭据恢复 | DONE | 仅当正式 OpenHands 活跃分支终态为 `NoCondensationAvailableException`，且详情明确为摘要 LLM 的认证失败时，替换 locator 指向同一工作区、当前冻结模型与能力配置创建的全新原生 Conversation，再只投递当前消息；不使用 Fork，因为固定 OpenHands Fork 会深拷贝失效摘要器。原失败会话与历史保留只读，不再产生 Fork 链或重复投递。页面将该情形准确显示为上下文压缩失败，而不再误报当前模型凭据无效。 |
| FR-415 | FlowRun 独立终端全局项目根修正 | DONE | FlowRun 级终端进入已挂载的全局 `project` 根，因此无需创建节点即可完成对整个 FlowRun 生效的配置；会话／Attempt 终端继续保持记录级路径。 |
| FR-417 | FlowRun 独立终端挂载感知路径选择 | DONE | FlowRun 级终端按活跃 Runtime 的固定挂载契约选择共享 `project` 根或记录直挂载根，避免历史 Runtime 因不存在 cwd 失败。 |

### FR-366 FlowWeave 专属 Docker 地址规划 — DONE

依赖：无（生产网络耗尽修复的最小配置边界）。

目标：

- Compose 的 `flowweave_control` 与 `flowweave_docker_control` 必须使用部署环境显式提供的独立 IPv4 子网，不能再由 Docker 默认地址池隐式选择。
- Runtime Provider 必须接收独立的 FlowWeave 动态 Runtime 地址池和每网络前缀配置；配置值必须是可解析 IPv4 CIDR，动态子网应比地址池更小，并禁止与控制面网段重叠。
- 不修改 Docker daemon 全局 `default-address-pools`，不改变现有 Docker 网络、容器、volume、Workspace 或任何 Runtime/Attempt 的所有权和恢复语义。
- 部署时由运维在目标主机路由核验后写入现有 `.env` 的变量名和值；本切片不部署、不重启 Docker。

验收：受影响 Python 和 Compose YAML 可解析、设置校验覆盖有效/无效/重叠地址规划、`git diff --check` 与任务状态唯一性。真实 Docker 创建、远端 Compose 切换、Runtime 子网租约、Attempt Runtime 收敛和端到端验证分别留给后续切片。

完成：`infra/compose.yaml` 现在要求由部署 `.env` 显式提供两个固定控制面子网，并把完整网络规划传入所有控制面进程；`Settings` 校验三个 IPv4 CIDR 互不重叠，且 Runtime 子网前缀必须比 Runtime pool 更细。`.env.example` 给出仅用于本地起点的 `10.250.0.0/24`、`10.250.1.0/24` 与 `10.251.0.0/16`/`28` 规划，生产必须先依据主机路由重新确认。`py_compile`、Ruff、手工设置校验、渲染 Compose 安全检查和 `git diff --check` 通过。定向 pytest 受仓库全局 Testcontainers PostgreSQL fixture 阻断：本机 Docker socket 不存在，测试未进入断言，未记为通过。未部署、未修改远端 Compose、未重启 Docker、未创建或删除任何生产 Runtime 网络。

### FR-367 FlowRun 单 Runtime／共享网络收敛 — DONE

依赖：`FR-366`。

目标：

- 所有新建节点 Attempt（首次进入、流程流转与拒绝后重试）不得再分配 Attempt 专属 Runtime allocation、Secret、Runtime Session、ManagedSandbox 或 Docker 网络。
- 新 Attempt 的工作目录继续按 NodeRun／FlowRun 记录隔离，但其 Conversation、Agent Server、持久 Runtime root 与网络必须解析为所属 FlowRun 的唯一 Runtime。
- 已有 `node_attempt_id` allocation、Attempt Runtime Session 和 Conversation 不迁移、不删除、不改写；仅保留现有兼容路由，使历史会话可按原冻结资源只读恢复。
- 不改 Docker daemon、Compose、全局地址池或 OpenHands 源码。

验收：受影响 Python 可编译；新增回归断言新节点 Attempt 仅有 FlowRun allocation／session，且通过共享 Runtime 路由；Ruff、`git diff --check` 与任务状态唯一性。数据库 pytest 需要 Testcontainers Docker socket，若不可用则如实记录；不在本切片部署或运行真实 Runtime。

完成：首次进入、流程流转和拒绝后重试三个新 Attempt 创建路径不再分配 Attempt 专属 Runtime allocation、Secret、Runtime Session、ManagedSandbox 或网络；它们仍按记录创建工作目录，并由既有 `node_attempt_workspace_context()` 回落到所属 FlowRun 的唯一 Runtime。`allocate_node_attempt_runtime()` 已从公共 facade 移除，仅保留为历史 allocation 的私有兼容工具；已有 Attempt-owned allocation／session 不迁移、不删除、不改写。受影响 Python `py_compile`、Ruff format/check、`git diff --check` 与任务状态唯一性通过。定向 pytest 在 Testcontainers PostgreSQL fixture 初始化时因本机 Docker socket 缺失受阻，未进入断言，未记为通过；未部署、未创建或删除 Docker 网络，也未修改 Docker daemon、Compose 或 OpenHands 源码。

### FR-368 FlowRun 专属小型网络分配 — DONE

依赖：`FR-366`、`FR-367`。

目标：

- 每个新建 FlowRun Runtime 网络必须从 `FLOWWEAVE_RUNTIME_NETWORK_POOL` 按 `FLOWWEAVE_RUNTIME_NETWORK_PREFIX` 分配一个小型 IPv4 子网，Docker 创建命令不得依赖 daemon 默认地址池；同一 FlowRun 的节点 Attempt 继续使用其唯一 Runtime 网络。
- Environment Setup、依赖构建和插件解析等 FlowWeave 受管临时 Docker 网络同样必须显式从该地址池分配，不得回退 Docker 默认地址池。
- 网络须携带可审计的实际子网标签，并验证它属于冻结 FlowWeave 池且前缀正确；历史未标注网络保持现有兼容读取，不被本切片在线迁移或删除。
- 子网选择以稳定资源 ID 为起点并对 Docker 报告的地址冲突有限探测，绝不因冲突改用未声明网络或默认地址池。

验收：受影响 Python 可编译；纯地址规划和命令构造断言覆盖确定性、池边界、冲突候选和 `--subnet`／审计标签；Ruff、`git diff --check` 与任务状态唯一性。真实 Docker 创建、现有网络迁移、远端 Compose 切换和端到端网络验证留给后续部署验收。

完成：Runtime Provider 以稳定资源 ID 在已冻结的 FlowWeave Runtime 地址池中选择最多 16 个确定性候选小网段，Docker 明确收到 `--subnet`，遇到明确地址冲突仅在该池内有界探测，绝不回退 daemon 默认地址池。新 FlowRun Runtime 的网络身份固定为 `flow_run_id`，因此 replacement generation 和节点 Attempt 复用同一网络；仅在 FlowRun 永久删除后回收该共享网络。Environment Setup、依赖构建与插件解析的临时网络同样携带显式子网和 `flowweave.network-subnet` 审计标签。新标签网络在 inspect 和控制面客户端重连时验证 IPv4 池／前缀／IPAM 一致性；历史未标注网络仍可兼容读取并按其原资源身份回收。`py_compile`、Ruff format/check、独立地址规划探针和 `git diff --check` 通过；全部 pytest 仍在 Testcontainers PostgreSQL fixture 初始化时因本机 Docker socket 缺失受阻，未进入断言，未记为通过。未部署、未创建或删除任何真实 Docker 网络，也未修改 Docker daemon、Compose 或 OpenHands 源码。

### FR-369 远程 FlowRun 删除网络回收 — DONE

依赖：`FR-368`。

目标：

- API 使用远程 Docker Controller 时，FlowRun 永久删除不得在 API 进程内探测 Docker 网络或访问 Docker socket。
- 当前由 `flow_run_id` 共享的网络和历史由 generation sandbox ID 归属的网络都必须只由 Runtime Provider 在完成容器回收后清理。

验收：远程删除路径不得调用本地 legacy 网络探测；其 Runtime Provider 删除请求必须携带历史 sandbox 网络身份，并保留后续 FlowRun 共享网络回收；受影响 Python 编译、Ruff、定向回归与 `git diff --check`。

完成：远程 FlowRun Runtime 删除先将 container 与历史 sandbox-ID 网络候选委托给 Runtime Provider；候选不存在时保持幂等，随后既有 FlowRun-ID 共享网络删除继续在 Runtime Provider 内执行。API 未挂载 Docker socket，历史和新网络都不由 API 直接操作。受影响 Python `py_compile`、Ruff format/check 通过；定向 pytest 在仓库会话级 Testcontainers PostgreSQL fixture 初始化时因本机 Docker socket 缺失受阻，未进入断言，未记为通过。

### FR-370 FlowRun 列表运行资源与宿主机路径分列 — DONE

依赖：`FR-256`。

目标：FlowRun 列表不再展示误导性的 FlowRun“运行状态”列；流程级状态由节点执行和 Attempt 承担。保留既有运行环境就绪判断，仅用于进入、暂停与启动操作的可用性。将异步 Runtime 资源摘要中的规范化宿主机项目挂载路径拆为独立“宿主机路径”列，保持现有按 FlowRun、当前 generation、所有权保护的只读资源接口和加载边界。

验收：Web TypeScript typecheck、受影响文件 ESLint、production build、`git diff --check` 与任务状态唯一性；不修改 API、数据库、Runtime Provider 或 OpenHands。

完成：运行列表删除“运行状态”列，不再将 FlowRun 的汇总状态呈现为执行状态；既有运行环境就绪判断仍只控制进入与生命周期操作。运行资源单元格只保留容器、generation、CPU 与内存实时用量；规范化的宿主机项目挂载路径另列显示。两个单元格仍共享既有单次、按 FlowRun 异步请求的受保护资源摘要，不增加 Docker 观测或更改任何后端契约。

验收结果：Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性通过。production build 仅报告既有 bundle 大小建议；无迁移、无 API、数据库、Runtime Provider 或 OpenHands 改动。

### FR-373 FlowRun 列表运行资源完整呈现 — DONE

依赖：`FR-370`。

目标：运行资源列不能因表格通用的单行省略样式截断 CPU 或内存用量。容器、CPU 和内存信息须以清晰的层级分行排版；资源列在可用宽度内完整显示数值，且不改变异步资源读取、宿主机路径、API 或 Runtime 契约。

验收：Web TypeScript typecheck、受影响文件 ESLint、production build、`git diff --check` 与任务状态唯一性；不修改 API、数据库、Runtime Provider 或 OpenHands。

完成：资源摘要现在按容器、CPU、内存三行呈现；CPU 与内存各自占用完整可用行，且解除运行资源单元格的通用单行省略。资源列最小宽度略增，宿主机路径的独立列与异步加载、错误和空态行为不变。

验收结果：Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性通过。production build 仅报告既有 bundle 大小建议；无迁移、无 API、数据库、Runtime Provider 或 OpenHands 改动。

### FR-371 Git 提交详情跨 Diff／文件页签保留 — DONE

依赖：`FR-338`。

目标：从 Git 提交详情选择文件打开中央 Diff 页签后，重新激活文件页签时，右侧 Git 侧栏必须保留此前选择的同一仓库提交详情与文件树，不能因侧栏条件卸载重新显示提交历史列表。显式返回提交历史、选择另一提交或切换到另一仓库时，仍须按原有语义清理或替换详情。

完成：已选提交 ID 与所属仓库路径提升到既有工作区作用域状态；Git 侧栏重新挂载时从该状态恢复详情。关闭中央 Diff 页签只清除局部已选 Diff 文件，保留提交身份；仓库改变时局部文件选择仍会清空，避免跨仓库复用路径。

### FR-372 提交／改动审查层级文件树 — DONE

依赖：`FR-338`。

目标：提交审查标签的左侧必须显示该提交改动文件与必要父目录组成的可展开文件树，选择叶子文件后在当前提交标签内加载其 Diff。代码审查标签也必须以相同树结构替代扁平文件列表；不得混入未改动的工作区文件。

完成：新增共享的变更文件树，目录默认展开且可以收起，叶子项在当前审查标签内切换 Diff。提交文件叶子保留 Git 状态，代码审查叶子保留新增／删除统计；提交中的其他文件按需读取对应 Diff。

### FR-374 会话完成后工作过程默认收起 — DONE

依赖：`FR-25`。

目标：会话最终回复输出后，其上方已完成的工作过程必须默认收起，仅保留耗时与项目数摘要；执行中的过程继续展开以呈现实时进展。用户点击摘要后仍可查看全部工作过程与工具详情。

完成：`ActivityGroup` 以执行状态作为初始展开值，并在原生执行从活动态转为完成态时于布局阶段收起，避免完成回复出现时短暂展示展开内容。历史完成过程同样默认收起；摘要和用户显式展开行为不变。

验收结果：Web TypeScript typecheck、ESLint、production build、Playwright 定向产品流用例收集、`git diff --check` 与任务状态唯一性通过。定向 Playwright 已尝试，但本机 API 未运行，登录后等待“Agent 会话”导航入口装配超时，未进入本切片任务预览断言；不修改 API、数据库、Runtime Provider 或 OpenHands。

### FR-375 输入区实时任务摘要紧凑化与悬停详情 — DONE

依赖：`FR-25`。

目标：会话运行中输入区下方的实时任务摘要不得以绝对定位贴住或压过会话底线；摘要保持低干扰的进度提示，悬停或键盘聚焦时展示同一 OpenHands `TaskTrackerObservation` 快照中的任务标题、状态与说明。

完成：实时任务摘要改为与当前工作区路径同一安全行的 24px 紧凑标签，并以 flex 布局取代原有绝对定位。悬停／聚焦预览在标签上方显示原生任务快照详情；摘要本身仍仅保留完成数，不把任务内容常驻在输入区。未新增平台持久化、私有任务状态或运行时协议。

验收结果：Web TypeScript typecheck、ESLint、production build、Playwright 定向产品流用例收集、`git diff --check` 与任务状态唯一性通过。本机未运行 Web/API 服务，故未执行需完整产品栈的 Playwright 断言；不修改 API、数据库、Runtime Provider 或 OpenHands。

### FR-376 输入区任务摘要行内收拢与详情层级 — DONE

依赖：`FR-375`。

目标：实时任务摘要必须作为工作区路径后的紧凑行内状态，而非输入区右下角的独立块；标签高度不得再接近会话边界。悬停／聚焦详情必须保持在标签上方且有足够堆叠层级，不受输入区布局遮挡。

完成：输入区底部先展示工作区路径，再紧随 20px 任务标签；移除了将标签推至右端的自动边距，收紧底部间距与路径图标。任务详情浮层改为从标签左上方展开，并由 composer 底部和浮层的明确堆叠层级覆盖邻近输入区。继续只读取既有 OpenHands `TaskTrackerObservation` 快照，未新增持久化、私有协议或运行时状态。

验收结果：Web TypeScript typecheck、ESLint、production build、Playwright 定向产品流用例收集、`git diff --check` 与任务状态唯一性通过。完整浏览器用例仍需本地 API／认证服务，当前未启动，故仅收集并静态校验相关断言；不修改 API、数据库、Runtime Provider 或 OpenHands。

### FR-377 会话历史浏览与最新回复浮层恢复 — DONE

依赖：`FR-27`。

目标：流式输出和后台会话历史分页不能阻止用户上滑、拖动滚动条或键盘浏览较早记录。用户离开最新消息后，后续输出不得抢回滚动位置，页面必须显示可识别的动态“跳到最新”浮层；历史仍在分页读取时应明确提示加载状态。

完成：历史分页不再使滚动事件失效；会话视口的真实位置统一决定是否继续自动跟随。滚轮、触控拖拽、滚动条和键盘上行都可解除贴底，点击浮层或主动回到末行后才重新开启。浮层提升层级和对比度，生成中继续使用脉冲与三点动画；历史分页期间在会话顶部显示“正在载入更早的会话记录”。

### FR-378 运行中上划的滚动竞争消除 — DONE

依赖：`FR-377`。

目标：流式渲染、内容尺寸观察和压缩状态更新不得启动或续接平滑滚动，从而与用户上划、触控拖拽或滚动条操作竞争。用户开始向上浏览时，尚未执行的自动滚动帧和浏览器平滑动画必须立刻停止。

完成：自动贴底统一改为可取消的即时位置更新，仅“跳到最新”按钮保留用户主动触发的平滑过渡。会话视口在滚轮和触控捕获阶段先取消残余动画、设置阅读锁，再允许浏览器处理滚动；流式输出、ResizeObserver 和压缩状态只在阅读锁未解除时更新底部位置。

### FR-379 会话历史异步分页与原始跳转样式恢复 — DONE

依赖：`FR-377`、`FR-378`。

目标：打开会话继续先展示最新窗口，随后异步读取更早历史；模型运行、未完成轮次和 input-readiness 轮询不得阻止这一只读分页。页面只能在真实历史请求期间显示加载提示，分页游标循环或请求失败不得留下永久“正在载入”状态。生成中的“跳到最新”控件恢复为最初无外圈波纹、无整体震动的简洁三点样式。

完成：将“存在下一页”与“正在加载”拆分为独立状态；最新窗口绘制 100ms 后立即后台分页，无论当前会话是否运行。分页期间按 scope 显示加载提示，完成或失败均清理；同一游标重复被明确拒绝并显示错误，失败游标不自动无限重试。跳转控件恢复 34px 原始视觉基线，仅三点保留呼吸动画。

### FR-380 会话真实底部定位稳定性 — DONE

依赖：`FR-377`、`FR-378`、`FR-379`。

目标：首次进入会话和点击“跳到最新”必须直接落到真实最新消息底部。长会话不得由于未渲染行的估算高度或平滑滚动的中间 `scroll` 事件而停在中途。

完成：取消每个会话轮次的 `content-visibility`／固有高度估算，使首屏与跳转均基于完整内容高度；用户点击跳转改为即时设置底部位置，并在同一帧布局稳定后再次校准。自动跟随、用户上滑阅读锁和流式输出不变。

### FR-381 共享 FlowRun Runtime 的节点工作区路径恢复 — DONE

依赖：`FR-367`。

目标：新建 Node Attempt 已不再拥有私有 Runtime allocation，但其记录级工作目录必须仍作为启动请求的受校验上下文传入。请求构造不得把该目录当作历史 `nodes/<asset>/sessions/...` 布局而误报 `RUNTIME_WORKSPACE_INVALID`；私有 Attempt Runtime 与历史 FlowRun 路径的所有权、路径和符号链接门禁不放宽。

完成：`_runtime_request()` 现在始终传递当前 Attempt 身份，令请求构造解析其服务端派生的记录工作目录。构造器根据该上下文的 `attempt_owned` 标志选择私有 Attempt allocation 或唯一 FlowRun allocation；共享 Runtime 使用其规范的 in-container 记录级 working directory，不再调用旧节点 sessions 路径校验。新增无数据库适配器回归，覆盖共享 Attempt 仍只请求 FlowRun allocation、且请求保留受验证的记录工作目录。

验收：受影响 Python `py_compile`、Ruff check、`test_openhands.py -k shared_flow_run_runtime_uses_attempt_record_workspace`（1 passed）与 `git diff --check`；无迁移、Docker、OpenHands 源码或远端操作。

### FR-396 嵌套连续记录的共享 Runtime 与 Attempt 归属分离 — DONE

依赖：`FR-367`、`FR-381`。

目标：新增或导入的嵌套连续运行记录必须继续复用其父 FlowRun 的唯一 Runtime、allocation、能力物化目录和网络；同时，节点 Attempt／工作区校验必须保留子记录的逻辑 FlowRun ID，不得把物理 Runtime owner ID 当作 Attempt owner。

完成：Runtime request builder 现在显式区分逻辑 `flow_run_id` 与可选共享 `runtime_owner_flow_run_id`。节点 Attempt 的 workspace／归属校验始终使用子连续记录 ID；普通共享路径仍只从父记录获取 allocation 并在父记录的冻结能力目录物化。回归覆盖同时断言这两个 ID 的用途，防止导入记录在启动门禁阶段再次出现 `RUNTIME_ALLOCATION_OWNER_INVALID`。未恢复 Attempt-private Runtime、Secret、Session 或网络分配，也未修改历史 allocation、数据库、Runtime Provider、Docker 或 OpenHands。

验收：受影响 Python `py_compile`、Ruff check、定向 `test_openhands.py`、`git diff --check` 通过；未运行 Docker／数据库／远端环境验证。

### FR-397 自动运行历史 Runtime owner 阻塞受控恢复 — DONE

依赖：`FR-396`。

目标：已在 FR-396 部署前因嵌套连续记录把物理 Runtime owner 错用为 Attempt owner 而耗尽的自动启动任务，必须能在修复部署后由操作者恢复。恢复只能匹配 `START_BLOCKED`、`AUTOMATIC_RUNTIME_DELIVERY_FAILED` 且失败详情明确含 `RUNTIME_ALLOCATION_OWNER_INVALID` 的当前 Attempt；以状态版本 CAS 重新投递该 Attempt 的启动 Runtime 任务，保留冻结输入、会话绑定与唯一 FlowRun Runtime。其他 Runtime 投递失败继续拒绝，绝不创建 Attempt 私有 Runtime、Secret、Session 或网络。

完成：`retry-gates` 现在仅对上述明确的历史兼容失败，将同一 Attempt 以状态版本 CAS 恢复为 `EXECUTING/STARTING`，清除旧失败投影并投递新的、独立幂等键的 `START_RUNTIME` 任务；记录操作与运行事件后重新聚合 FlowRun 状态。其余 `AUTOMATIC_RUNTIME_DELIVERY_FAILED` 仍按原安全限制拒绝。工作台会把该精确故障说明为可恢复的历史 Runtime owner 错误，明确重试继续复用当前 FlowRun Runtime。新增集成回归覆盖恢复后的状态、任务和重试上限，并保留通用 Runtime 投递失败的拒绝断言。

验收：受影响 Python `py_compile`、Ruff check/format、Web TypeScript typecheck、ESLint、`git diff --check` 和任务状态唯一性通过。定向 pytest 已尝试，但本机没有 Docker socket，Testcontainers PostgreSQL fixture 在收集时失败，未进入断言；未部署、未修改数据库、Runtime Provider、Docker 或 OpenHands。

### FR-399 共享 FlowRun 项目根工作区准入与历史恢复 — DONE

依赖：`FR-381`、`FR-396`、`FR-397`。

目标：共享 FlowRun Runtime 的记录级 working directory 位于 `/runtime/workspace/project/<canonical-record-id>`。物理 mount root 不能被误当作 OpenHands 逻辑工作区根；请求必须使用其下规范记录目录，且只接受该路径、既有规范记录根或用户根。不得接受 `/runtime/workspace`、`nodes`、物理 `project` root、非规范 UUID 或越过记录级 working directory 的路径。已在此校验遗漏修复前耗尽的自动启动任务，只有失败详情明确包含 `RUNTIME_WORKSPACE_INVALID` 时才可按 FR-397 同样的 CAS／独立任务键恢复；其他 Runtime 失败继续拒绝。

完成：共享 Attempt 的 Runtime request 现在将 `runtime_working_directory`（`project/<record UUID>`）作为 OpenHands workspace root，而不再传入共享物理 mount root；OpenHands 校验严格接受该规范记录根，继续拒绝裸 `project` 和其他非规范路径。FR-397 的受控启动恢复同时精确覆盖 `RUNTIME_WORKSPACE_INVALID`，保留对 owner invalid 的恢复及对全部其他 Runtime 投递失败的拒绝。回归覆盖共享 Attempt 仍只使用父 FlowRun allocation、请求根／working directory 均为记录目录、两类历史兼容失败可恢复，以及非法裸 project root 仍被拒绝。

验收：受影响 Python `py_compile`、Ruff check/format、`test_openhands.py`（139 passed）、Web TypeScript typecheck、ESLint、`git diff --check` 与任务状态唯一性通过。自动运行集成回归需要 Testcontainers PostgreSQL；本机 Docker socket 不存在，未进入断言。未部署、未修改数据库、Runtime Provider、Docker 或 OpenHands。

### FR-400 FlowRun 记录工作区语义统一 — DONE

依赖：`FR-399`。

目标：所有入口都必须传入 `/runtime/workspace/project/<record-id>`；不得再传物理 mount、Attempt ID 或工作目录子路径作为 OpenHands workspace root。嵌套导入记录继续用自身的记录 ID 作为逻辑根，同时复用父 FlowRun 的唯一 Runtime allocation。历史 Attempt-private Runtime 仅保持既有只读兼容，不迁移、不合并或重新创建。

完成：新建共享 Attempt、节点会话创建／重载、locator 恢复、附件上传和工作目录选择全部使用记录根，物理 `project` mount、Attempt 与逻辑子目录不再进入 OpenHands workspace root。记录身份始终由服务端解析，嵌套记录仍使用自身记录 ID 并继续解析父 FlowRun allocation。只对已有 Attempt-private Runtime 保留原冻结路径的只读兼容；未迁移、合并或重建其历史文件。

验收：受影响 Python `py_compile`、Ruff check/format、`test_openhands.py`（143 passed）、`git diff --check` 与任务状态唯一性通过；无迁移、Docker、OpenHands 源码或远端操作。

### FR-401 记录 ID 与 Runtime owner 身份分离 — DONE

依赖：`FR-400`。

目标：共享 Runtime 的物理 owner 仅用于 allocation／网络／能力物化；工作区根必须使用产品记录 ID。连续嵌套记录使用自身 ID，非连续记录使用其 NodeRun 记录 ID；不同记录不得因共享 FlowRun Runtime 而共用目录。

完成：保留 `project/<record-id>` 的规范 OpenHands 根和全部入口的统一传递，但恢复 `flow_run_record_id()` 的产品记录解析：嵌套连续记录使用自身 ID，非连续记录使用 NodeRun 记录 ID。Runtime owner 继续只用于共享 allocation／网络／能力物化，不能进入 workspace root。新增回归覆盖两类记录身份及其规范路径，确保同一 Runtime 下不同记录隔离。

验收：受影响 Python `py_compile`、Ruff check/format、`test_openhands.py`（143 passed）、`git diff --check` 与任务状态唯一性通过；无迁移、Docker、OpenHands 源码或远端操作。

### FR-402 CLI 与 Skill 新增公开接口同步 — DONE

依赖：无（公开 CLI/Skill 契约同步）。

目标：以 `3c06c479`（FR-267 CLI 生成基线）为起点整理后续新增的公开 API，并为高频、安全边界明确的操作提供 CLI 快捷命令与操作 Skill 指引；其余接口继续由通用 `api`、`upload`、`ws` 入口覆盖。不得臆造 OpenAPI 字段、绕过平台控制面，或将异步 Environment 发布误作同步成功。

完成：CLI 新增顶层 Agent Workspace 与 FlowRun 节点范围的工作区详情／增量目录、授权 Git repositories/log/commit/diff、普通条目创建和 Conversation hydration/head 读取；新增连续自动记录配置导入／导出及带 Attempt 状态版本的 Runtime 完成投影对账。工作区 Git/路径操作要求来自公开读取结果；完整索引需显式 `--full-index`，默认使用增量目录。Environment 发布说明更新为异步 `202` 后重新读取直至 `READY`。基准 Skill、Agent Workspace、FlowRun 工作台与 Environment Skill 已同步这些边界和命令。

验收：CLI `node --check`、Node 测试（13 passed）、`npm pack --dry-run`（仅 README、入口和 package metadata）、全部 FlowWeave Skill frontmatter 校验、`uv run --directory services/platform alembic heads`（唯一 `0115_agent_annotations`）、`git diff --check` 与任务状态唯一性通过；未修改 API、数据库、Runtime Provider、Docker、OpenHands 或远端环境。

### FR-403 共享记录工作区的门禁／Provider 路径贯通 — DONE

依赖：`FR-399`、`FR-400`、`FR-401`。

目标：所有共享 FlowRun Runtime 的 OpenHands Conversation 路由都必须以
`/runtime/workspace/project/<record-id>` 作为逻辑工作区。门禁 sidecar、Runtime replacement identity probe
和 Provider terminal 准入不得重新使用裸 `project` 物理 mount。物理 Runtime 仍由所属 FlowRun 共享，
不同记录仍以其产品 record ID 隔离；既有 Attempt-private Runtime 只保留其原冻结路径的只读兼容。

完成：门禁 sidecar 从记录级 `runtime_working_directory` 创建 binding、request root 与 working directory，
不再把 `/runtime/workspace/project` 传给 OpenHands；Attempt Conversation handle 与 replacement 前后
identity probe 同样解析记录根。Runtime Provider terminal schema 现在接受规范
`project/<record-id>`（及其子目录），同时继续拒绝裸 `project`；用户工作区优先走既有
`project/users/<user-id>` 身份分支。Docker 的共享 FlowRun 容器继续只挂载物理项目存储根，不将某一
record 误设为整个容器的唯一 mount；旧 `/runtime/workspace/<record-id>` 仅保留历史
Attempt-private Runtime 兼容，不成为新共享路径。

验收：`test_openhands.py` 144 passed；记录根的 OpenHands request／Provider terminal 契约探针通过；
受影响 Ruff check/format、Python `py_compile` 和 `git diff --check` 通过。
`test_sandbox_controller.py`、`test_runtime_wakeup.py` 需要 Testcontainers PostgreSQL，但本机 Docker
socket 不存在，fixture 在断言前失败，未记为通过。无迁移、无 OpenHands 源码修改、无本地 Docker
Runtime 创建或远端操作；下一步为从该提交执行受控平台部署与生产验收。

### FR-404 FlowRun 列表独立终端入口 — DONE

依赖：`FR-403`。

目标：保留既有会话／Attempt 范围终端不变，并在 FlowRun 列表提供独立终端入口。用户无需先创建节点或
Conversation，即可连接该 FlowRun 唯一 active Runtime 容器进行运行环境配置；浏览器不得接收物理
endpoint 或调用方可控的容器／路径参数。独立子窗口标题必须使用 FlowRun 名称。

完成：移除运行列表中与整行点击重复的进入箭头，新增仅在 Runtime 就绪时可用的终端按钮。新窗口复用
现有 xterm 终端和 FlowWeave 授权代理，标题为 `FlowRun · <运行名称>`；新增 FlowRun 范围 WebSocket
仅由服务端解析 active generation、受管 Runtime ID 与规范 `project/<record-id>` 起始目录。会话内终端
继续使用原有 Conversation／Attempt 路由和子窗口语义，未被泛化或替换。

验收：Web TypeScript typecheck、Web ESLint、受影响 Python `py_compile`、Ruff check、`git diff --check`
与任务状态唯一性通过；未修改数据库、OpenHands、Docker 或远端环境。

### FR-405 共享记录工作区中的 FILE Artifact 输入隔离 — DONE

依赖：`FR-403`。

目标：同一记录内的执行 Conversation、门禁 sidecar 与所有节点 Attempt 继续共享
`/runtime/workspace/project/<record-id>`，但自动物化的 FILE Artifact 不得被误当成任一
Conversation 的私有上传附件。私有用户附件必须继续严格绑定到创建它的 Conversation；不同记录
不得因共享 FlowRun Runtime 互相读取 Artifact 输入。

完成：自动启动上传的 FILE Artifact 以 Attempt ID 作为受控 owner 前缀，且投影到正式初始事件前
同时校验 Attempt ID 与规范记录根。门禁 sidecar 仍没有 input attachment、仍只读取其显式门禁
上下文，因此不会继承执行会话的私有附件。历史自动 Attempt 如果因旧的
`AGENT_ATTACHMENT_INVALID` owner 校验而在启动阶段卡住，"重新执行门禁" 会安全地复用当前
FlowRun Runtime、既有原生 Conversation 与冻结输入继续运行；不会创建 Attempt Runtime、重新导入
或删除 Artifact。

验收：新增 Attempt owner 与 gate-sidecar binding 隔离回归，并保留 gate request 无 input attachment
断言；其余定向 Python / Web 静态检查与部署验收见本切片验证日志。未修改数据库、OpenHands
源码、Runtime Provider、Docker 或持久数据。

### FR-406 Mermaid 会话图表渲染与源码切换 — DONE

依赖：`FR-398`。

目标：会话 Markdown 中的 Mermaid 代码块（以及以标准 Mermaid 声明起始的兼容代码块）默认应渲染为可缩放的
SVG 图表，而不是只显示源码。用户可在“图片／文本”之间切换；文本模式必须在源码下方提供“一键复制”，并在
浏览器 Clipboard API 受限时使用用户手势回退。渲染只在浏览器按需加载，图表源码不得写入平台消息、副本、
Runtime 或 OpenHands 状态；无效语法必须保留可见的文本查看和复制路径。

完成：共享 `ConversationMarkdown` 以严格安全级别按需加载 Mermaid，识别显式 `mermaid` 代码块及
`sequenceDiagram` 等标准声明，默认以可滚动的 SVG 图表呈现。图表组件提供可访问的“图片／文本”切换；
文本模式显示完整源码和一键复制反馈，权限受限时回退到浏览器用户手势复制。解析失败只在图片模式展示安全错误，
仍可切换文本查看或复制。改动同时覆盖 Agent Workspace 与 FlowRun 节点会话的共享 Markdown 呈现层，未修改
API、数据库、OpenHands、Runtime Provider、Docker 或持久化契约。

验收：Web TypeScript typecheck、全量 Web ESLint、production build 与 `git diff --check` 通过。Mermaid 作为
会话 Markdown 的懒加载 chunk 产出，避免非会话页面载入图表渲染器；无迁移、无远端操作。

### FR-407 流式回复稳定追加渲染 — DONE

依赖：`FR-398`。

目标：运行中的原生 delta 不得每帧重新解析完整 Markdown，也不能只在工作过程行中闪烁刷新。内容应在独立的实时回复气泡中按稳定文本片段逐步追加；用户上滑后的阅读锁和自动贴底行为保持不变。OpenHands 正式 assistant／完成事件到达后，实时气泡才让位给完整 Markdown，历史与已完成会话始终直接完整呈现。

完成：实时回复现按至多 72 字符、优先换行或自然断点切为不可变 DOM 片段追加，并只在尾部显示轻量光标；流式阶段不解析 Markdown、表格、代码或 Mermaid，因此未闭合结构不会造成页面抖动。完成时继续使用既有原生事件投影渲染完整 Markdown，不增加任何平台消息副本、事件协议或持久化。新增的 Playwright 回归会发送两帧 delta，验证内容以两个片段稳定累积，并在正式工具事件到达时清除实时气泡。

验收结果：Web TypeScript typecheck、全量 Web ESLint、production build、`git diff --check`、唯一 Alembic head `0115_agent_annotations` 与任务状态唯一性通过。定向 Playwright 已启动，但本机未运行支撑 Agent 工作台导航的 API，测试在进入流式断言前等待“Agent 会话”入口超时；该环境限制未记为通过。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

### FR-408 Mermaid 全屏预览与缩放 — DONE

依赖：`FR-406`。

目标：已渲染 Mermaid SVG 必须可从会话内预览打开全屏视图；全屏视图允许用户在有限范围内缩小、放大及复位比例，并有明确的关闭入口。关闭按钮、点按遮罩与 Escape 均须返回原会话；不修改图表源码、会话消息、Runtime 或 OpenHands 状态。

完成：共享 `ConversationMarkdown` 为已成功渲染的图片视图添加“全屏放大”入口。预览层通过 Portal 覆盖整个应用窗口，提供 50%–300% 的缩放控制、当前比例、复位、关闭、遮罩关闭和 Escape 关闭；原会话中的图片／文本切换和“一键复制”保持不变。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或持久化契约。

验收：Web TypeScript typecheck、全量 Web ESLint、production build 与 `git diff --check` 通过；无迁移、无远端操作。

### FR-409 Mermaid 全屏自适应缩放与平移 — DONE

依赖：`FR-408`。

目标：全屏图表的 100% 必须表示按当前 SVG 宽高比铺满可用视区，而不是 SVG 的固定原始尺寸。用户可使用鼠标滚轮缩放，并通过按住鼠标左键拖拽平移较大的图表；缩放与拖拽不应让页面或底层会话滚动，复位应回到适配视图。

完成：全屏视图在打开和窗口尺寸变化时读取 Mermaid SVG 的 `viewBox`，按画布可用宽高计算 contain 比例并作为 100% 基准。缩放控制范围扩大至 50%–500%；画布捕获滚轮以 10% 增减缩放，捕获左键 Pointer 事件以平移图表，并提供操作提示。复位同时恢复适配比例和居中位置；未修改消息、API、Runtime 或 OpenHands 状态。

验收：Web TypeScript typecheck、全量 Web ESLint、production build 与 `git diff --check` 通过；无迁移、无远端操作。

### FR-410 回复注释直达定位 — DONE

依赖：`FR-395`。

目标：回复中的注释链接点击后只跳转至其对应的会话文本或文件范围，不显示详情卡片或额外操作。

完成：移除回复注释链接的详情状态与卡片渲染，保留既有 pointer 事件隔离及直接定位回调；未改变消息元数据、模型 marker、服务端校验或持久化。

验收：受影响 Web TypeScript typecheck、定向 ESLint、production build、`git diff --check` 与任务状态唯一性。

### FR-411 Mermaid 全屏 SVG 舞台坐标修正 — DONE

依赖：`FR-409`。

目标：修复 Mermaid SVG 内联百分比尺寸与额外 transform 缩放叠加造成的全屏适配失效、初始位置偏向左上和放大漂移。100% 必须显示居中且按视区最大可容纳尺寸铺放；放大或缩小时只调整同一舞台大小，平移才改变位置。

完成：全屏舞台尺寸仍由 SVG `viewBox` 与可用视区计算，但 SVG 改为直接以 `width/height:100%` 填充舞台，强制覆盖 Mermaid 的内联百分比／最大宽度约束；移除 SVG 二次 transform。缩放仅改变居中的舞台宽高，拖拽才应用位移；每次打开全屏重新测量图表尺寸，避免沿用旧视图数据。

验收：Web TypeScript typecheck、全量 Web ESLint、production build 与 `git diff --check` 通过；无迁移、无远端操作。

### FR-412 网站认证源变量命令级映射指导 — DONE

依赖：无（认证提示词修正）。

目标：

- 平台继续只提供按目标主机匹配的认证源变量和不含明文的认证说明，不把 Skill/脚本的变量名固化为平台变量名。
- Agent 可以在同一条实际访问匹配主机的命令中，以命令级环境变量赋值把源变量传给 Skill/脚本要求的变量名；不得使用全局 `export`、跨主机/条目映射、猜测变量或泄露凭据。

完成：移除限制变量改写的提示词，并明确允许命令级映射。凭据仍仅在 OpenHands 原生 Conversation Secret 请求边界注册，不进入浏览器、镜像、Snapshot、日志或普通持久化字段。

验收：受影响 Python Ruff format/check、`py_compile`、认证提示词定向 pytest 与 `git diff --check` 通过；无迁移、无 OpenHands 源码改动、无 Docker 或远端操作。

### FR-413 网站认证变量映射说明泛化 — DONE

依赖：`FR-412`。

目标：认证提示词不得假设任何具体 Skill/脚本变量名或命名模式；只需说明平台按域名选择源凭据变量，以及 Agent 可在单条匹配域名的命令中以命令级环境变量赋值适配当前 Skill/脚本。

完成：删除特定变量示例；提示词仅保留通用映射用法、安全边界与列出的实际源变量。

验收：受影响 Python Ruff format/check、`py_compile`、认证提示词定向 pytest 与 `git diff --check` 通过；无迁移、无 OpenHands 源码改动、无 Docker 或远端操作。

### FR-419 网站认证结构化提示词目录 — DONE

依赖：`FR-412`、`FR-413`。

目标：认证系统提示词应将不含明文的凭据目录以动态 JSON 提供给模型，逐条清晰声明
`target_host`、精确或子域范围、认证类型和平台源变量映射；固定协议必须明确主机选择、命令级映射、
无匹配拒绝以及泄露防护。不得改动 OpenHands 原生 Secret 请求注入、数据库凭据或网络执行边界。

完成：认证上下文现在以固定的“受控认证协议”说明执行步骤，并在 JSON 代码块内动态提供
`schema_version` 与 `credentials`。每条目录项明确包含 `target_host`、`host_scope`、`auth_type` 和
按认证类型命名的 `source_env`；明文继续只经 OpenHands 原生 Conversation Secret 请求字段传入。

验收：受影响 Python Ruff format/check、`py_compile`、认证上下文定向 pytest、Alembic head、
`git diff --check` 与任务状态唯一性通过；无迁移、无 OpenHands 源码改动、无 Docker 或远端操作。

### FR-483 网站认证路径范围与优先级 — DONE

依赖：`FR-419`。

目标：

- 网站认证条目新增规范化 `target_path`；`/` 表示整个主机，具体路径以完整目录边界前缀匹配，不能将
  `/admin` 误用于 `/administrator`。
- 同一主机存在多套认证时，凭据目录必须让 Agent 先选择最长匹配路径；没有路径范围命中时才按最具体的
  主机逐层回退。父域名条目继续必须显式开启子域匹配，且不得把公共后缀当作认证范围。
- API、数据库迁移、页面 DTO 与编辑界面同步更新；系统提示词只公开路径／主机范围、认证类型和环境变量名，
  不公开凭据值。

完成：认证条目增加 `target_path`，旧记录经迁移统一回填为 `/`；同一域名可按路径保存不同凭据。路径输入
拒绝 query、fragment、反斜杠与 dot segment，并将尾随 `/` 规范化。凭据目录升级为 schema `2`，明确最长
目录边界前缀优先、无具体路径范围时再按显式子域许可逐层回退主机、同优先级拒绝任选的规则。认证管理页面
可编辑和查看路径范围。未改变 OpenHands 原生 Secret 注入边界，也未将 Secret 写入目录、页面或日志。

验收：受影响 Python `py_compile`、Ruff format/check、Alembic 唯一 head
`0118_credential_target_path`、认证目录／路径边界／路径 schema 定向 pytest（3 passed）、Web TypeScript
typecheck、定向 ESLint 与 `git diff --check` 通过；无 OpenHands 源码、Docker 或远端操作。

### FR-484 网站 Token 认证方案无关化 — DONE

依赖：`FR-483`。

目标：

- 网站认证的 Token 类型不得隐含 HTTP `Bearer` 方案；GitHub Personal Access Token 等由目标系统定义格式的
  Token 必须能够原样保存和注入。
- API、数据库约束、认证目录和认证管理页面统一使用通用 `TOKEN` 名称；短暂兼容旧客户端发送的
  `BEARER_TOKEN`，但不再将其保存或回显。
- 固定认证协议必须明确平台不添加 `Bearer` 或其他前缀；Agent 仅在目标服务的实际协议要求时，在单条
  已匹配命令中构造相应认证表达。
- 不改变 OpenHands 原生 Secret 注入边界，不将 Secret、HTTP Header 或认证方案持久化到目录、日志或页面。

完成：认证类型已统一为通用 `TOKEN`。GitHub PAT 等 Token 原样加密保存，并以原值作为 OpenHands Secret
注入；平台不添加 `Bearer`、`token` 或其他前缀。旧客户端的 `BEARER_TOKEN` 请求会在 API schema
入口归一化为 `TOKEN`，数据库迁移将已有记录转换为 `TOKEN` 并更新约束。认证目录明确要求 Agent 仅在
目标服务协议需要时，在单条已匹配命令中构造认证表达；认证管理页面同步以 Token 标签和说明呈现。

验收：受影响 Python Ruff format/check、`py_compile`、Alembic 唯一 head
`0119_website_credential_generic_token`、认证目录／路径／Token 兼容定向 pytest（4 passed）、Web
TypeScript typecheck、定向 ESLint 与 `git diff --check` 通过；无 OpenHands 源码、Docker 或远端操作。

### FR-485 既有会话认证手动同步 — DONE

依赖：`FR-484`。

目标：

- 新建会话继续默认注入所有当前认证；既有会话不进行后台扫描或自动同步。
- 在当前会话的“能力”面板新增“认证”页，用户显式选择认证后才调用固定 OpenHands `POST
  /conversations/{conversation_id}/secrets`，新增变量追加、同名变量覆盖为当前值。
- 持久化仅保存认证 ID、已同步版本和安全元数据；不保存明文 Secret、认证目录正文或 HTTP 认证方案。
- 明确既有历史会话的此前同步状态未知；取消选择、删除认证或改变认证类型不能撤销 OpenHands 已注入变量，
  真正轮换必须新建会话。

完成：新建 Agent Workspace 与 FlowRun 节点会话均在 OpenHands 原生创建成功且身份校验后，默认注入全部当前
认证，并以不含明文的认证 ID／版本账本记录本次注入。既有与原生 Fork 会话始终保持 `UNRECORDED`，没有后台
扫描、推断或自动同步。当前会话的“能力”面板新增懒加载“认证”页：初次读取默认勾选当前认证，但只有用户点击
同步才调用 OpenHands 正式 `/api/conversations/{conversation_id}/secrets`；新变量追加、同名变量覆盖。账本仅记录
已同步版本，认证更新显示需同步；删除、取消选择或认证类型变化不会声称撤销 Runtime 变量，页面要求新建会话完成
轮换。认证目录继续在新会话的系统提示词后缀中按路径优先、域名逐级回退指导选择；Token 原样注入，不自动添加
`Bearer` 或其他前缀。

验收：受影响 Python Ruff／语法检查、Alembic 唯一 head
`0120_agent_conversation_credential_sync`、Web TypeScript typecheck、定向 ESLint 与 `git diff --check` 通过；
无 OpenHands 源码、Docker、迁移实跑、远端或业务 E2E 操作。

### FR-414 FlowRun 独立终端记录目录预创建 — DONE

依赖：`FR-404`。

目标：FlowRun 列表的终端入口必须能在尚未创建节点 Attempt 或 Conversation 时启动。它继续只能进入
该 FlowRun 自己的规范 `project/<record-id>` 目录，不得放宽 Runtime Provider 对裸 `project` 根的拒绝，
也不得改变既有 Conversation／Attempt 终端的工作目录。

完成：FlowRun 终端解析 active Runtime 后，在服务端按已验证 allocation 创建并校验其规范记录目录，
再返回同一个 Runtime 内路径给终端 Relay。Provider 的记录级目录校验保持不变，因此不会暴露共享
Runtime 中的其他记录；不再因 Docker exec 在不存在的 `cwd` 上 `chdir` 而失败。

验收：新增 FlowRun 终端目录预创建回归；受影响 Python Ruff check/format、`py_compile`、直接
运行时断言与 `git diff --check` 通过。定向 pytest 需要 Testcontainers PostgreSQL，但本机 Docker
socket 不可用，fixture 在断言前失败，未记为通过；未修改数据库、OpenHands、Docker 或远端环境。

### FR-416 子智能体模型请求策略与墙钟耗时语义 — DONE

依赖：`FR-278`、`FR-197`。

目标：子智能体详情必须明确区分 FlowWeave 冻结的单次模型请求策略与 Task 的实际墙钟时间。展示每次请求的
120 秒上限和最多 3 次失败重试；耗时须明确表示从正式 `TaskAction` 到当前时间或正式
`TaskObservation` 的经过时间，包含模型调用、退避等待和工具执行。不得将没有正式 OpenHands 事件支持的
内部 LiteLLM 重试猜测为“已重试 1/3”，不得修改 OpenHands、事件持久化、Runtime 或 API 契约。

完成：子智能体详情新增“模型请求策略：单次最长 120 秒；失败最多重试 3 次”，并将原“运行耗时”改为
“子任务墙钟耗时”，附加其正式 Task 生命周期的计时边界。页面同时说明当前 OpenHands 只发布 Task 开始、结果
和终态错误，单次模型重试在上游内部完成而没有正式事件，因而不伪造动态 `1/3` 计数。

验收：Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性通过。新增的
Agent 工作台 Playwright 断言会覆盖策略与墙钟耗时标签；本机执行时在既有登录准备阶段等待“Agent 会话”入口超时，
尚未进入本切片断言，未记为通过。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

### FR-418 暂停会话时的子智能体状态投影 — DONE

依赖：`FR-416`。

目标：当 OpenHands 正式 conversation execution status 为 `paused` 时，主对话工作过程里尚未收到
`TaskObservation` 的 `TaskAction` 不得继续显示“子智能体 · 运行中”。它必须明确表示暂停后结果未返回；
不得把父会话暂停推断为 Task 已完成，也不得声称底层工具／外部进程已同步退出。

完成：主对话活动卡使用既有正式 native pause 状态，仅为无结果的 `TaskAction` 显示
“子智能体 · 已暂停，结果未返回”，并使用非运行态头像；右侧子智能体面板的既有相同语义保持一致。
未新增 Task 状态、内部事件、超时控制或任何 OpenHands／API／持久化改动。

验收：新增 Agent 工作台 Playwright 断言，覆盖暂停后主对话活动卡的子智能体状态；Web TypeScript
typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性通过。定向 Playwright 在既有登录
准备阶段等待“Agent 会话”入口超时，未进入本切片断言，未记为通过。

### FR-420 主会话异常终止时的子智能体状态投影 — DONE

依赖：`FR-418`。

目标：当一个正式用户轮次的事件树出现正式 `ERROR`，而其 `TaskAction` 尚未收到正式
`TaskObservation` 或以正式 `tool_call_id` 对应的 `AgentErrorEvent` 时，右侧子智能体记录和主对话
工作过程不得继续显示“运行中”。它必须明确表示主会话异常结束、子任务结果未返回；不得把父会话
错误推断为子任务已经完成或自身失败。

完成：子智能体投影仅沿正式 `id`／`parent_id` 关系定位所属用户轮次的正式父 `ERROR`。无结果的
Task 保持其原生 `RUNNING` 生命周期事实，但 UI 显示“主会话异常结束，结果未返回”、停止运行态头像、
从运行中汇总移除，墙钟耗时冻结在父错误的正式时间；详情额外说明不会把该状态伪装成子任务失败。
主对话相同轮次的工作过程也以“本轮异常结束，结果未返回”及非运行态头像呈现；已有正式 Task 结果
继续按自身完成／失败状态显示。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

验收：Web TypeScript typecheck、受影响文件 ESLint、production build、`git diff --check` 与任务状态唯一性通过。
新增 Agent 工作台 Playwright 回归断言，覆盖正式父 `ERROR` 后未返回 Task 的工作过程与右侧记录状态；
定向执行结果按本机实际前置条件记录于验证日志。

### FR-421 FlowRun 列表共享终端子弹窗 — DONE

依赖：`FR-415`、`FR-417`。

目标：FlowRun 列表的终端入口必须在当前页面打开子弹窗，标题使用该 FlowRun 名称；不得再创建浏览器
独立窗口。终端须复用 Runtime Terminal 与 Agent 会话已验证的拖拽文本选择、右键复制／输入和 tmux
窗格操作，且不改变既有授权 WebSocket、Runtime 工作目录或容器连接协议。

完成：列表入口改为渲染页面内 `FlowRunTerminalDialog`，在同一个 `RuntimeTerminal` Surface 中连接既有
FlowRun 终端代理。共享终端组件现在按 Agent 会话终端的公共选择和右键交互处理 tmux mouse reporting，
支持复制选中内容／当前行、输入选中文本、左右／上下分屏和标记窗格；复制同时保留受限嵌入浏览器的
剪贴板回退。菜单样式移入 Runtime Terminal 样式表，确保流程列表和工作台的呈现一致。ESC、遮罩点击
和关闭按钮均关闭该子弹窗；FlowRun 仍以全局项目根连接，未修改 API、数据库、OpenHands、Runtime
Provider、Docker 或远端环境。

验收：Web TypeScript typecheck、受影响文件 ESLint、production build、`git diff --check`、Alembic
head 与任务状态唯一性通过。新增定向 Playwright 断言：点击列表按钮显示名为 FlowRun 的页面内 dialog，
WebSocket 连接到既有 FlowRun terminal 路由，且没有创建 popup。

### FR-422 流式工具活动在补读窗口中闪退 — DONE

依赖：`FR-407`。

目标：同一 OpenHands 工具 Action 在浏览器流式事件中已显示后，若 REST 最新页只返回其部分投影或暂未
覆盖该 Action，运行中的工作过程不得变为空卡片，也不得把工具状态退回泛化的“正在思考”。

完成：前端以 OpenHands 正式 event ID 合并 REST 与流式事件；同 ID 的最新 REST 字段覆盖已持久字段，
而流式投影已经获得的 command、thought 与 details 在 REST 还未携带时保留。最新页读取也与当前已加载
分支按身份累积，避免有界 cursor 读取清除本轮已显示活动；不按事件顺序或文本推断关联。

验收：新增 Agent 工作台 Playwright 回归断言，模拟同一 `TerminalAction` 的不完整 REST 投影在流式
工具卡已显示后到达，确认工具说明与“正在运行 pwd”持续可见。

### FR-423 Agent 会话 Runtime 投递短事务与无阻塞连接审计 — DONE

依赖：无（会话消息可靠性交付审计发现的独立根因修复）。

目标：运行中的 OpenHands standard Agent 可以原生追加正式用户消息，但 FlowWeave 不得在该 Runtime
HTTP 调用期间持有 `agent_conversation_bindings` 的 `FOR UPDATE` 行锁。否则一个可能等待当前 Agent
步骤完成的投递会阻塞同一会话的读取、WebSocket 重连和后续投递。会话读取也不得仅为连接审计更新该
同一 binding 行。

完成：Agent Workspace 和 FlowNode 的普通消息入口均改为无锁读取已授权 binding；引用仍按正式 native
event ID 解析，附件、工作区引用、模型选择、OpenHands 原生 `send_message` 和 native running-turn append
语义均不变。Runtime 返回后才继续写入既有附件、活动时间和 FlowNode wakeup 投影。Agent Workspace
`get_conversation`、FlowNode `get_node_session_view` 与 `get_node_conversation` 不再修改
`last_connected_at` 或 flush，因此读取／realtime 握手不再为了连接审计竞争 binding 行。新增回归断言：
运行中追加与 FlowNode END_BLOCKED 唤醒投递都不请求 `lock=True`；会话读取保留既有连接审计时间。

验收：受影响 Python 文件和回归用例通过 `uv run ruff format --check`、`uv run ruff check` 与
`py_compile`；`git diff --check` 通过。三条定向 pytest 在本机 Testcontainers 初始化 PostgreSQL 前因
Docker socket 不可用而阻断，未记为通过。

### FR-424 Agent Workspace 运行中消息三阶段原生投递 — DONE

依赖：`FR-423`。

目标：运行中的标准 OpenHands Agent 接收追加用户消息时，FlowWeave 必须在 Runtime HTTP 调用前完成并提交
本地授权／附件／工作区引用校验；OpenHands 正式事件追加不得持有数据库事务；成功返回后才在新短事务中
锁定同一 locator、校验 conversation identity 并投影附件和活动时间。

完成：Agent Workspace `/messages` 路由现在将运行中会话拆为 prepare、Runtime-only dispatch、finalize
三段。dispatch 使用不访问数据库的 DTO，仍按正式 native event ID 解析引用，保留 OpenHands 原生 running-turn
append；finalize 仅在 binding 仍指向准备阶段的同一 OpenHands conversation 时投影本地元数据。空闲边界的
模型重绑、fork recovery 与 compaction 暂留原路径，FlowNode 和浏览器队列可靠性交付由后续独立切片处理。

验收：受影响 Python 文件通过 `uv run ruff format --check`、`uv run ruff check`、`py_compile` 与
`git diff --check`。未运行数据库回归：本机 Testcontainers 仍无 Docker socket。

### FR-425 Agent 会话原生终态与收尾状态统一 — DONE

依赖：`FR-424`。

目标：Agent 工作台不得把浏览器本地 `turnState` 或已渲染的 assistant 回复当成会话终态。会话列表转圈、输入区
状态、暂停／继续按钮和流式活动必须以 OpenHands `input-readiness` 的正式 execution status 为同一事实来源；在
回复已经可见、但原生会话仍为 running 的短暂窗口，明确显示“正在收尾”，并继续保持运行控制，直到 OpenHands
返回正式终态。浏览器本地状态只可桥接发送、暂停和继续请求，不得提前宣布结束。

验收：新增定向 Agent 工作台浏览器回归，覆盖“最终回复先可见、native status 仍为 running”时的统一收尾状态，
以及 native idle 后才恢复发送状态；受影响 Web TypeScript typecheck、ESLint、production build、`git diff --check`
与任务状态唯一性通过。本切片独立提交并停止。

完成：工作台现在将 OpenHands `input-readiness` 的 execution status 作为会话是否仍在运行的唯一事实来源；
浏览器本地状态只桥接已发送、暂停和继续命令。选中会话的左侧运行标记、输入区状态、暂停／继续按钮、队列操作
与流式活动均以同一 native 状态收敛。assistant 回复先于 native idle 到达时，输入区明确显示“回复已生成，正在收尾”，
并保留暂停控制；只有正式状态进入 idle／completed／stopped／finished 才恢复发送。新增 Playwright 回归覆盖该
收尾窗口及 native idle 后的收敛。

### FR-426 瞬态 native idle 不得收起运行过程 — DONE

依赖：`FR-425`。

目标：运行中的过程详情不得因单次延迟、乱序或短暂的 OpenHands `input-readiness=idle` 渲染而自动收起；随后的
`running` 快照必须继续显示已展开的活动。历史及确认完成的同轮过程仍默认收起，暂停过程保留当前可见详情。

完成：`ActivityGroup` 不再以泛化的 `active → inactive` 转换收起。它只在本组件曾实际运行、当前轮已有正式
assistant/error 且会话已不再运行时自动收起；因此短暂 idle 再回到 running 时，加载状态与详情不会分离。产品流回归
模拟一次 idle 后恢复 running，断言过程一直展开；暂停也不再隐式关闭用户正在查看的过程。

验收：Web TypeScript typecheck、受影响 Web ESLint、定向 Agent 工作台 Playwright、`git diff --check` 与任务状态唯一性。

### FR-427 FlowNode 运行中消息三阶段原生投递 — DONE

依赖：`FR-423`。

目标：FlowNode 会话的运行中追加必须与 Agent Workspace 保持相同的可靠性边界：本地授权、Attempt／binding
lineage、附件和工作区引用在短事务中冻结；运行中的 OpenHands `input-readiness`、正式 event ID 引用解析和
`POST /events` 仅在不使用 FlowWeave 数据库的 Runtime 段执行；成功后再以短事务围栏检查同一 native
conversation 并投影附件／活动时间及 END_BLOCKED 唤醒。若 Runtime 返回超时或服务端错误，必须返回
`AGENT_MESSAGE_DELIVERY_AMBIGUOUS`，不得按历史或最新消息推测并自动补发。

验收：受影响 Python Ruff format/check、`py_compile`、无数据库依赖的 Runtime dispatch 回归、`git diff --check`
与任务状态唯一性；数据库回归仅在 Testcontainers 可用时执行。

完成：FlowNode `/messages` 在运行中先通过 `run_sync` 提交并冻结授权、lineage、附件／工作区引用和
Runtime handle；随后 `run_blocking` 仅调用 OpenHands readiness、按正式 event ID 读取引用并追加正式 user
event；确认返回后才以新的短事务检查原 conversation locator，写入附件投影、活动时间与 END_BLOCKED
wakeup。dispatch 在 DTO 上工作，不持有或访问 FlowWeave 数据库。OpenHands 服务端错误或超时仍明确归为
`AGENT_MESSAGE_DELIVERY_AMBIGUOUS`，不做猜测性自动重发。native 已转 idle 的竞态回退原有空闲边界路径，
其模型重绑、恢复和 compaction 将单独拆分。

### FR-428 FlowNode 空闲边界无数据库原生投递 — DONE

依赖：`FR-427`。

目标：FlowNode 的空闲直接发送不得回退到长事务同步路径。短事务仅完成可写性、lineage、附件／工作区引用、
Runtime locator 和冻结模型配置解析；独立 Runtime 段先按正式 event ID 验证引用，再以冻结的 OpenHands
provider 执行 `switch_llm` 并追加正式 user event；成功后才在短事务内围栏校验同一 conversation 并投影附件、
活动时间和 END_BLOCKED wakeup。

完成：将 FlowNode prepare DTO 扩展为包含已解析的冻结 `RuntimeProvider`；统一 dispatch 根据正式
`input-readiness` 决定运行中原生追加或 idle 重绑＋发送，并返回该事实给 finalize。节点 HTTP 路由不再在
`run_sync` 内回退 `send_node_message`。引用验证发生在 model rebind 前；任一 Runtime 服务端错误／超时仍归为
ambiguous，绝不根据最后消息自动重发。自动返工 Worker 的同步调用不在此 HTTP 边界切片内。
冻结模型配置无法解析时，运行中的标准 Agent 仍可原生追加；仅在正式 readiness 确认 idle、确实需要 rebind 时
按原错误 fail closed，保持历史 running-turn 连续性。

验收：受影响 Python Ruff format/check、`py_compile`、运行中与 idle Runtime-only dispatch 的直接回归、
Alembic head、`git diff --check` 与任务状态唯一性；数据库定向回归仅在 Testcontainers 可用时执行。

### FR-429 浏览器队列可靠性交付 — DONE

依赖：`FR-424`、`FR-425`、`FR-428`。

目标：浏览器里的 Enter 队列、运行中 Command/Ctrl+Enter 原生追加和空闲直接发送不得在 HTTP 调用前从
内存队列消失。浏览器只保存有限的、本会话隔离的投递意图；OpenHands 正式 event cursor 仍是唯一送达事实。
网络中断、超时、5xx 或后端 `AGENT_MESSAGE_DELIVERY_AMBIGUOUS` 必须保留为用户可见的歧义项并在刷新后恢复，
不得依据最新消息、事件顺序或复用请求自行重发。

完成：队列统一为浏览器持久的 `queued → dispatching → accepted | ambiguous | rejected` 投递意图。
Enter、空 composer 的 Command/Ctrl+Enter“调整方向”、运行中直接追加和空闲直接发送都先同步保留条目，
再开始单次 HTTP 请求；只有 `accepted=true` 且返回正式 OpenHands cursor 才删除。页面恢复把残留的
`dispatching` 转为 `ambiguous`，在当前 host/workspace/binding 隔离的 sessionStorage 中继续显示，
提示用户刷新正式会话确认，且永不自动重发。明确忙碌回复回到 queued，明确 4xx 拒绝显示为 rejected；
用户可移除或“编辑为新消息”，歧义项可显式刷新确认。队列不写入 FlowWeave 数据库，也不作为 OpenHands
消息、cursor 或会话状态事实。FlowNode 历史会话迁移会把本地意图转移到新 binding 的隔离键后再投递。

验收：受影响 Web TypeScript typecheck、定向 ESLint、production build、唯一 Alembic head、任务状态唯一性与
`git diff --check`。新增产品流回归模拟 `AGENT_MESSAGE_DELIVERY_AMBIGUOUS`，断言刷新后歧义条目仍在且没有
第二次 POST；定向 Playwright 在到达该断言前因本机登录页缺少既有“Agent 会话”入口而超时，未记为通过。

### FR-434 错误终态与运行中追加投递呈现修正 — DONE

依赖：`FR-429`、`FR-433`。

目标：原生错误终态已经可安全重试时，浏览器本地投递意图不得短暂伪装为用户可见的消息队列。运行中的
“调整方向”追加在获得正式 OpenHands 送达事实前，也不得同时显示为已发送用户气泡、正在提交的队列项和
composer 提交状态；当 WebSocket 比 HTTP 返回更早投影同一正式用户 `MESSAGE` 时，应立即收起等待状态，
但不能把不确定或拒绝的投递误判为成功、自动重发或丢弃。

完成：空闲与原生错误终态的 `dispatching` 意图继续在浏览器本地持久化，却从空闲范围的可见队列中排除。
运行中原生追加不再建立猜测性的用户气泡；其 HTTP 请求等待时仅在 composer 显示“正在追加到当前回复”。
流式正式 user `MESSAGE` 会匹配当前会话唯一的 in-flight 追加内容并同步移除该本地意图，防止 HTTP 因当前
原生 turn lock 延迟返回时持续显示队列；HTTP cursor 仍是同等的确认回退。歧义、拒绝及真正等待发送的项目
继续可见、持久并需要用户显式处理，页面恢复中的 `dispatching` 仍降级为歧义而不自动重发。

验收：受影响 Web TypeScript typecheck、定向 ESLint、production build 及 `git diff --check` 通过。产品流
增加错误终态直接投递、追加等待时无虚假气泡/队列、正式 stream user event 先于 HTTP 返回即收起状态的回归
断言。定向 Playwright 在本地当前源码 Vite 服务上启动，但在到达新增断言前卡于既有
`.conversation-file-changes > button` 入口（页面当前没有该元素）并超时，未记为通过；未修改 API、数据库、
Runtime Provider、OpenHands 或远端环境。

### FR-435 运行中追加消息的直觉式气泡确认 — DONE

依赖：`FR-434`。

目标：运行中以“调整方向”直接追加时，用户应立即看见自己刚发出的消息，而不是只能在 composer 或队列
推断其状态。消息气泡必须清楚且紧凑地表达尚待 OpenHands 确认，不能把浏览器乐观投影冒充正式事件；
正式 stream user event 或 HTTP cursor 到达后，应无缝移除临时状态，歧义或拒绝仍返回既有可恢复投递项。

完成：运行中原生追加恢复立即渲染用户消息气泡，并在气泡下方以“正在追加到当前回复”标识其浏览器
本地等待状态。该标识仅由临时 optimistic event 携带，不进入 OpenHands 或 FlowWeave 持久化事实；正式用户
event 先到时移除该 event 并投影正式消息，HTTP cursor 先到时也以正式 event 替换。composer 不再重复显示
同一状态；请求失败时移除临时气泡，并继续以队列中的歧义／拒绝项让用户显式处理。

验收：Web TypeScript typecheck、定向 ESLint、production build 与 `git diff --check` 通过。产品流断言覆盖
气泡、其下临时标识、composer 不重复标识及 stream 确认后的标识移除；完整串行 Playwright 仍在该段之前被
既有文件改动入口选择器阻断，未记为通过。未修改 API、数据库、Runtime Provider、OpenHands 或远端环境。

### FR-440 队列“调整方向”的同步气泡投影 — DONE

依赖：`FR-435`。

目标：从消息队列点击“调整方向”与直接使用 Command/Ctrl+Enter 必须具有同一即时反馈。点击后队列条目会
隐藏并等待 dispatch effect；在这段时间里用户消息气泡不能缺席，也不得为同一投递创建第二个临时气泡。

完成：抽取以浏览器 intent ID 去重的临时原生追加气泡创建器。队列按钮和空 composer 的快捷键在同步更新
`nativeGuidance` 前先调用它；后续 send mutation 复用已创建的 event ID。正式 stream user event、HTTP cursor
和失败清理路径继续使用同一 ID 收敛、替换或移除气泡，因此不改变 OpenHands 正式事件为唯一送达事实的边界。

验收：Web TypeScript typecheck、定向 ESLint、production build 与 `git diff --check` 通过。产品流将原来的
快捷键提升动作改为实际点击“调整方向”队列按钮，并验证消息气泡及其“正在追加到当前回复”标识立即可见。
完整串行 Playwright 仍在此段之前被既有文件改动入口选择器阻断，未记为通过。未修改 API、数据库、
Runtime Provider、OpenHands 或远端环境。

### FR-441 文件与 Diff 可读性、语法高亮统一 — DONE

依赖：`FR-338`、`FR-371`、`FR-372`。

目标：工作区源文件预览、会话改动审查和 Git 提交 Diff 的等宽正文不得继续使用难以阅读的小字号；文件树中的文件名也应与调整后的正文保持可读比例。审查 Diff 与 Git Diff 的统一／并排模式必须按当前文件扩展名复用现有 Highlight.js 语言映射，而非只输出无语义的纯文本。增删行的背景、行号、点击源文件跳转、统一／并排模式、受控路径解析和安全文本转义均保持原有语义。

完成：工作区源码预览和所有 Diff 正文统一为 13px 等宽字号，Diff 行高与行号 gutter 同步扩展；工作区与 Git 文件树名称同步提升。新增 `HighlightedDiffCode` 仅将已解析的 Diff 源码行交给既有 `highlightedCode()` 和扩展名语言映射，因而会话改动审查与 Git Log 提交 Diff 都获得与文件预览相同的语言 token 渲染。Diff 仍由 Highlight.js 转义源文本，新增／删除背景与其余导航、滚动和视图模式逻辑未改变。

验收：Web TypeScript typecheck、受影响组件 ESLint、production build、`git diff --check` 与任务状态唯一性通过。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

### FR-443 Git 统一 Diff 字号层叠修正 — DONE

依赖：`FR-441`。

目标：Git 提交 Diff 的统一模式必须与并排模式采用相同的 13px 等宽正文与 1.6 行高；Git 专用统一视图的历史 `font` 简写不得以更高选择器优先级覆盖共享可读性基线。不得改变语法高亮、增删背景、行号、源文件跳转、滚动或统一／并排切换语义。

完成：共享 Diff 基线新增 `.agent-git-file-diff-review > .agent-diff-unified` 专用选择器，明确覆盖 Git 历史规则的 10px `font` 简写；会话审查的统一模式与两种并排模式仍使用同一 13px／1.6 基线。

验收：Web TypeScript typecheck、受影响组件 ESLint、production build、`git diff --check` 与任务状态唯一性通过。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

### FR-444 暂停后附件重思考归属校验 — DONE

依赖：`FR-26`、`FR-432`。

目标：用户在新会话首条消息上传附件、暂停后编辑该消息并选择“重新思考”时，附件必须仍可由同一会话重新发送；任何其他会话的私有附件仍必须拒绝。冻结工作目录不能把会话共享项目根目录中的首条草稿附件误判为外部附件。

完成：重思考路径继续以当前 binding ID 验证附件的不可伪造 owner，但根目录改为 Runtime handle 的会话共享项目根，与草稿上传、首条 bootstrap 和普通消息路径一致。新增回归覆盖冻结子目录后的首条图片附件暂停／重思考，确认附件路径和原生图片内容均会再次发送。

验收：受影响 Python 文件 `py_compile` 与 `git diff --check` 通过；新增定向 pytest 已准备，但本机 Python 开发依赖缺失且 Docker Unix socket 不可用，Testcontainers 数据库 fixture 无法启动，未伪记为通过。未修改数据库、OpenHands、Runtime Provider、Docker 或远端环境。

### FR-436 错误终态精确列表投影与首屏收束 — DONE

依赖：`FR-433`、`FR-434`。

目标：OpenHands `/api/conversations/search?status=running` 是用于搜索的 eventually-consistent 索引，不能在正式
`ERROR` 已持久化且 Conversation exact readiness 已为 `ready=true/error` 时继续驱动会话列表转圈。浏览器首次
进入、刷新或 Runtime reconnect 期间，exact readiness 请求尚未完成时，也不得因本地旧 turn bridge 将已经有
正式终态事件的最近 user turn 再次显示为运行中。仍在执行的 native turn 必须继续以精确 readiness 或无终态
正式事件显示运行中；不得以 UI 文字或定时猜测终态。

完成：有界的会话列表页（最多五项）逐项通过 OpenHands `input_readiness` 读取 exact execution status，连接暂
不可用时返回 `unknown` 而非错误声称 `running`；删除对 stale search projection 的生命周期依赖。工作台从正式
事件树确认最近 user turn 的 ERROR／assistant／Finish terminal 事实，并在 readiness 延迟窗口清理本地运行桥接；
一旦存在更新的、未结束的正式 user event，既有恢复路径仍显示其运行状态。选中行的正式终态同样压过滞后的
列表快照。新增平台回归使旧 search API 一旦被调用立即失败，并断言 exact `error` 被投影；产品流模拟列表
仍回传 `running`、exact readiness 回传 `error`，断言停止按钮、Composer 运行状态和左侧转圈消失且可直接发送
下一条消息。

验收：受影响 Python `py_compile`、Ruff F/E 静态检查和格式检查、Web TypeScript typecheck、全量 Web ESLint、
production build、`git diff --check` 与任务状态唯一性通过。定向 pytest 因本机 Docker socket 缺失，
Testcontainers fixture 初始化失败、未进入断言；定向 Playwright 的本切片 error 收束断言已执行，随后在既有
工作区工具菜单将 `menuitem` 作为 `button` 查找处超时，未记为完整浏览器通过。未修改数据库、OpenHands 源码、
Runtime Provider、Docker 或持久数据。

### FR-437 Responses 不完整终态关联诊断 — DONE

依赖：`FR-436`。

目标：当正式 OpenHands Conversation／Agent Error 终态在 FlowWeave 投影为失败时，必须保留足以关联同一
Conversation、原生事件、Runtime、state leaf 和响应终止形态的服务端诊断事实，以区分浏览器投影、
FlowWeave adapter、OpenHands／LiteLLM Responses 流终态与上游请求级差异。诊断不得新增 Conversation 事实、
重试、续写、模型切换或 OpenHands 私有协议；不得把用户输入、模型输出、事件 detail、prompt、凭据、endpoint
或原始 ID 写入日志。

完成：OpenHands Runtime adapter 在正式 REST event page 与 active branch 读取路径中，对每个
`ConversationErrorEvent`／`AgentErrorEvent` 仅记录一次有界、进程内去重的诊断。日志只携带 SHA-256 截短
关联摘要、白名单错误码／classification、native execution status 和安全终态 signature；已识别
`ResponseIncompleteEvent`、缺少 completed response 与其他非预期 terminal event。所有事件文本仅在内存中用于
signature 分类，绝不传给 logger。

验收：新增无 Docker fixture 的单元回归，模拟含假 Bearer token 的 `ResponseIncompleteEvent` detail，确认重复读取
只产生一条日志，且日志保留 `LLMNoResponseError`、`responses_incomplete_event` 与 retryable 分类，却不含原始
event／parent／response／leaf ID 或假 token。受影响 Python Ruff check／format、`py_compile`、两项定向 pytest
与 `git diff --check` 通过。未修改数据库、OpenHands 源码、Runtime Provider、Docker 或持久数据。

### FR-438 Conversation／Fork 模型绑定一致性诊断 — DONE

依赖：`FR-437`。

目标：当同一模型的新 Conversation 成功，而既有 Conversation 及其原生 Fork 重复出现 Responses 不完整终态时，
必须区分 FlowWeave 选择已更新但 OpenHands 仍使用旧 LLM，以及 OpenHands 已使用目标 LLM、但异常事件树／Agent
持久状态随原生 Fork 继承。诊断不得读取或记录消息正文、API Key、OAuth token、endpoint 明文、原始 provider／
Conversation ID，也不得改变模型、Fork、重试、事件树或会话历史。

完成：OpenHands adapter 在 Conversation 创建、`switch_llm` 后正式 state 回读、原生 Fork 父子状态返回和正式错误
终态读取处写入脱敏诊断。模型名仅在严格安全字符白名单内明文显示；provider、base URL、Conversation、父
Conversation 与 Runtime 仅记录 SHA-256 截短摘要。日志逐项标明 provider/model/base URL/API mode/reasoning 是否
匹配；Fork 同时记录 `fork_inheritance` 和 FlowWeave 保存配置的 `fork_binding`。错误终态附加当时 active model、
API mode、reasoning、当前 token 使用、窗口和累计 usage；日志异常被隔离，不得影响正式会话读取。

验收：无 Docker fixture 的定向回归覆盖 switch 成功、旧 LLM 漂移拒绝、Fork 父子 LLM 继承／保存配置匹配，以及
`ResponseIncompleteEvent` 错误时 active model/reasoning 投影；断言 endpoint、provider 原值、密钥、event／response
原始 ID 和假 Bearer token 均不进入日志。受影响 Python Ruff check／format、`py_compile`、四项定向 pytest 与
`git diff --check` 通过。未修改数据库、OpenHands 源码、Runtime Provider、Docker 或持久数据。

### FR-439 会话投递／Fork 全链路脱敏诊断 — DONE

依赖：`FR-437`、`FR-438`。

目标：对今天异常最可能经过的 Agent Workspace／FlowNode 消息入口、running 快速追加、idle 重绑与主动
压缩、异常 Fork 恢复、原生 Fork、正式 user event append 以及 Responses 不完整终态建立同一套可关联诊断。
日志只能记录截短 SHA-256 摘要、安全枚举、字符／事件计数、精确 execution status、上下文用量与策略决策；
不得记录用户消息、模型输出、事件 detail、API Key、OAuth token、endpoint 明文或原始 Conversation／Runtime／
event／response 身份。诊断读取失败不得改变发送、Fork、重试、历史或终态。

完成：Agent Workspace 和 FlowNode 在 running／idle 分流后、正式发送前记录 readiness、active HEAD 的有界
事件数、叶子类型、user／assistant／error 数量、当前模型/API mode/reasoning、上下文与 condenser 阈值，以及
是否重绑模型、执行异常 Fork 恢复或主动压缩。OpenHands user event append 对已接受与结果不确定分别记录
匿名 cursor 来源、请求长度／图片数或安全错误码；Fork 记录父子有界事件量、指标重置、上下文和 LLM 继承
匹配。`ResponseIncompleteEvent` 额外输出白名单 `incomplete_reason`；固定 OpenHands 未暴露结构化原因时明确为
`not_exposed`，不再把缺失原因猜成模型、网关或长度限制。

验收：受影响 Python Ruff check／format、`py_compile`、完整无 Docker `test_openhands.py`（154 passed）、
`git diff --check` 与任务状态唯一性通过。回归覆盖不完整原因白名单、重复终态去重、投递状态／事件计数、
append 接受／歧义和诊断读取失败隔离，并确认消息、输出、Bearer、endpoint、provider 与所有原始身份不进入
日志。三项 Conversation 投递定向测试因本机 Docker socket 缺失，在 Testcontainers PostgreSQL fixture 初始化
时失败且未进入断言，未记为通过。未修改数据库、迁移、OpenHands 源码、Runtime Provider 或持久数据。

### FR-415 FlowRun 独立终端全局项目根修正 — DONE

依赖：`FR-414`。

目标：FlowRun 列表的终端入口必须在节点 Attempt 和 Conversation 尚未创建时可用，并作用于该
FlowRun 的全局项目工作区。它不得把 FlowRun ID 误当成记录 ID 或假设
`project/<record-id>` 已映射到活跃 Runtime；既有 Conversation／Attempt 终端继续使用各自的
记录级工作目录。

完成：FlowRun 终端现在始终使用活跃 Runtime 已挂载的
`/runtime/workspace/project` 全局项目根。Runtime Provider 只额外接受这一精确受管路径，仍在
启动 PTY 前校验 manager scope 和 Runtime 容器所有权；其余记录级、用户级、绝对路径和 traversal
校验均保持不变。

验收：更新 FlowRun 全局项目根和 Provider 精确路径的回归断言；受影响 Python Ruff check/format、
`py_compile`、直接运行时断言与 `git diff --check` 通过。定向 pytest 需要 Testcontainers
PostgreSQL，若本机 Docker socket 不可用则在 fixture 初始化前受阻，不记为通过；无数据库、
OpenHands 或迁移改动。

### FR-417 FlowRun 独立终端挂载感知路径选择 — DONE

依赖：`FR-415`。

目标：FlowRun 终端必须兼容活跃 Runtime 的两种已受管挂载：共享 allocation 的
`/runtime/workspace/project` 和历史／直挂载 allocation 的
`/runtime/workspace/<flow-run-id>`。不得通过容器探测或浏览器输入决定路径。

完成：活跃 Runtime 连接携带其已冻结的 `project_record_id`；终端仅在该 ID 缺失时选择共享
项目根，存在时严格校验其 canonical UUID 和 FlowRun 所有权后选择记录直挂载根。Provider 既有
路径与容器所有权校验不变。

验收：新增共享与记录直挂载目录选择回归；受影响 Python Ruff check/format、`py_compile`、
直接断言与 `git diff --check` 通过。定向 pytest 若因本机 Testcontainers Docker socket 缺失而在
fixture 初始化前受阻，不记为通过；无数据库、OpenHands 或迁移改动。

### FR-398 长会话 Markdown 完整渲染 — DONE

依赖：无（会话呈现交互修正）。

目标：会话正文不能因字符数出现“渲染完整消息”按钮或截断预览。已完成回复和后续进入历史会话时必须直接完整解析 Markdown；仍在回复时继续消费既有 OpenHands native delta，并随 delta 到达逐步追加内容、仅在用户保持最新位置时自动贴底。不得引入客户端消息副本、改变原生事件投影或取消用户上滑后的阅读锁。

完成：移除了 6,000 字符 Markdown 预览阈值、2,000 字符截断和手动展开控件。`MessageMarkdown` 始终直接渲染传入内容；现有 `liveText` 增量和自动跟随逻辑不变，因此运行中的回复仍按实时到达内容逐步向下输出，完成／历史消息首次显示即为完整 Markdown。回归用例以 7,500 字符的正式 assistant 消息验证全文可见且页面没有“渲染完整消息”按钮。

验收：Web TypeScript typecheck、全量 Web ESLint、production build、定向 Playwright、`git diff --check` 与任务状态唯一性；未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

### FR-382 会话／文件协作注释协议与呈现 — DONE

依赖：无（沿用已有 Agent Workspace／FlowRun 节点会话和 OpenHands Conversation）。

目标：会话文本和文件选区均可附带独立用户评论；下一条用户消息以序号、`annotation_id`、锚点类型和位置、选中文本、用户评论的完整结构传入。稳定回复规则必须位于创建 OpenHands Conversation 的系统提示词，模型以 `::flowweave-annotation{id="..."}` 指向已回应注释。服务端不得解析、补全、校验或持久化模型回复的注释关联；前端只宽松渲染已知 ID，未知／遗漏标记保持原文。

完成：共享 `build_agent_spec()` 为 Agent Workspace 与 FlowRun 节点会话追加固定协作注释协议；注释输入投影生成完整、按创建顺序编号的模型结构，移除了用户消息中的临时回复指令。会话和文件选区都可创建评论，文件选区在显示操作时冻结 quote。前端将已知 ID 标记渲染为可打开的注释卡片，显示锚点原文与用户评论；没有任何模型输出集合校验、重试或服务端回复关联。

验收：受影响 Python Ruff format/check、`py_compile`、Web TypeScript typecheck、受影响 Web ESLint、`alembic heads`（`0115_agent_annotations`）与 `git diff --check` 通过；直接运行时断言覆盖双锚点输入结构和无回复校验 payload。定向 pytest 已收集但在会话级 Testcontainers PostgreSQL fixture 初始化前因本机 Docker socket 缺失阻断，未记为通过。未修改 OpenHands 源码、Runtime Provider、Docker 或远端环境。

### FR-383 发送区协作注释管理与评论编辑 — DONE

依赖：`FR-382`。

目标：未发送下一轮时，用户必须可在发送区查看当前 OPEN 注释、跳转至原会话文本或文件选区，并编辑已有用户评论。模型回复中的注释卡片也必须复用同一定位语义；编辑仅更新用户注释，不得解释、校验或改写模型回复标记。

完成：两个宿主路由新增受 binding 授权的注释评论 PATCH；发送区增加可展开的注释清单和行内评论编辑。会话锚点滚动至原 OpenHands event，文件锚点打开现有工作区抽屉并高亮保存的范围；模型回复卡片复用该定位回调，且同样提供评论编辑。未增加任何服务端模型输出处理。

验收：受影响 Python Ruff format/check、`py_compile`、直接 application 更新断言、Web TypeScript typecheck、受影响 Web ESLint、`alembic heads`（`0115_agent_annotations`）与 `git diff --check` 通过。未修改 OpenHands、Runtime Provider、Docker、迁移或远端环境。

### FR-384 引用与注释的统一上下文呈现 — DONE

依赖：`FR-382`、`FR-383`。

目标：会话文本和文件内容的既有“添加到会话”必须统一为可带评论的精确锚点；用户不应在一次性引用和协作注释之间作选择。发送区继续采用既有会话／文件引用 chip 的紧凑呈现，点击后可查看原文、定位及编辑评论。

完成：会话与文件选区浮层均收敛为唯一“添加到会话”动作，优先创建持久协作锚点并收集用户评论；兼容无注释能力的旧宿主时才回退为原有一次性引用。发送区的持久锚点沿用会话引用／文件引用 chip 视觉，展开后显示评论与定位／编辑操作。没有增加对模型回复的解析、校验、补发或服务端关联。

验收：Web TypeScript typecheck、受影响 Web ESLint 与 `git diff --check` 通过；Alembic head 保持 `0115_agent_annotations`。未修改 OpenHands、Runtime Provider、Docker、迁移或远端环境。

### FR-385 引用锚点的可见创建反馈与选区操作样式 — DONE

依赖：`FR-384`。

目标：会话与文件选区的“添加到会话”必须保留产品化视觉，不能回退为浏览器默认按钮；有此操作入口就必须能够打开评论输入。创建成功后，发送区立即出现对应的会话／文件引用 chip，失败则显示可见错误；从 chip 定位会话文本时必须给出短暂高亮反馈。

完成：两个浮层均对实际 `<button>` 设置产品样式，消除外层容器样式与浏览器默认按钮叠加的问题。移除一次性引用降级路径，文件选区仅在可创建协作锚点时显示操作；创建响应直接写入当前注释查询缓存后再刷新，失败写入工作台错误区。会话定位复用引用高亮样式。浏览器回归覆盖会话选区、评论输入、立即呈现 chip、展开、定位与高亮。

验收：Web TypeScript typecheck、受影响 Web ESLint、当前源码 Vite 的定向 Playwright（1 passed）、`git diff --check`、唯一 Alembic head `0115_agent_annotations` 通过。未修改 OpenHands、迁移、Runtime Provider、Docker 或远端环境。

### FR-386 协作注释归属 OpenHands 消息元信息 — DONE

依赖：`FR-385`。

目标：移除 FlowWeave 对协作注释的独立存储，使会话和文件锚点、评论与 ID 成为当前用户消息的一部分；历史呈现从同一 OpenHands 原生 MessageEvent 投影，服务端不校验或关联模型回复 marker。

完成：前端选区只维护发送前草稿，发送时将注释随消息封套提交；首条消息草稿刷新后仍恢复其注释，会话历史从同一封套还原注释并据已知 ID 宽松渲染回复 marker。会话与文件锚点共用这套草稿机制；两个宿主均移除 `/annotations` CRUD、ORM 模型与删除逻辑；旧表不再访问，且不做破坏性删表。已发送消息中的注释按原生消息冻结，评论只能在发送前编辑。

验收：受影响 Python 编译与 Ruff、Web TypeScript typecheck、注释封套往返断言、唯一 Alembic head（仍为 `0115_agent_annotations`）及 `git diff --check`。数据库 pytest 仍需要本机 Docker Testcontainers，当前环境不可用。

### FR-387 协作注释草稿交互修正 — DONE

依赖：`FR-386`。

目标：发送前注释应立即成为本地草稿，评论可留空；详情必须是悬浮层而非撑高 Composer；会话定位应定位到选中引文而非整条消息；文件选区的“添加到会话”仅在真实回调存在时出现并可靠创建草稿。

完成：新建会话／文件注释不再弹出必填评论框，直接创建带空评论的草稿并自动打开详情浮层；评论编辑允许保存空值。详情卡片以 Composer 上方的独立 Popover 渲染，不改变输入框高度。会话定位在目标 native event 内按已保存 quote 建立 DOM Range、滚动到该范围并短暂选择高亮，找不到精确文本时回退消息卡片定位。文件预览仅将真实注释回调传入选区组件，并阻止操作按钮的 `mouseup` 回流到选区捕获逻辑。没有新增 API、数据库、消息校验、模型 marker 校验或任何 OpenHands 改动。

验收：Web TypeScript typecheck、受影响 Web ESLint、生产构建与 `git diff --check`。

### FR-388 协作引用草稿删除 — DONE

依赖：`FR-387`。

目标：发送前的会话／文件引用 chip 应与其他 Composer 上下文一致，支持明确移除；删除不得影响已发送的 OpenHands 原生消息。

完成：每个协作引用 chip 新增可访问的移除按钮，删除对应本地草稿注释；若该 chip 的详情或评论编辑已展开则同步关闭。未发送的消息继续使用更新后的注释封套，已发送消息保持冻结。

验收：Web TypeScript typecheck、受影响 Web ESLint、生产构建与 `git diff --check`。

### FR-389 Web 镜像离线运行层修复 — DONE

依赖：`FR-388`。

目标：Web 生产镜像的运行层只应包含固定 Nginx 基础镜像和已构建静态文件；不得因非运行必需的调试工具安装或镜像源切换，使无缓存发布依赖额外 Alpine 包仓库权限。

完成：移除运行层的 Alpine 镜像源改写与 `vim` 安装。固定 digest 的 Nginx 基础镜像、静态产物复制和 Nginx 配置完全不变；生产运行不需要包管理器或 `vim`。

验收：Web TypeScript typecheck、受影响 Web ESLint、生产构建与 `git diff --check`。

### FR-390 Composer 非文本上下文发送 — DONE

依赖：`FR-388`。

目标：发送区只要存在文字、协作注释、图片／附件、会话引用或工作区文件／目录路径任一上下文，即应允许发送；纯空 Composer 继续禁用。按钮状态必须与 Enter／⌘/Ctrl+Enter 的实际提交路径一致。

完成：将发送按钮的禁用条件收敛为与实际提交路径相同的 `composerHasContent` 判定，纳入 `workspaceReferences` 与 `composerAnnotations`。首条 bootstrap 与既有会话均继续通过既有消息封套发送这些上下文；未改动服务端空消息门禁、OpenHands 或消息元信息结构。

验收：Web TypeScript typecheck、受影响 Web ESLint、生产构建与 `git diff --check`。

### FR-391 文件注释定位与坐标呈现 — DONE

依赖：`FR-387`、`FR-388`。

目标：文件内容注释不得继续显示泛化的“文件引用 N”；其 chip 要清晰呈现可省略的文件名与精确 `起始行:列–结束行:列`。点击“定位原文”应切换至已锚定文件并使该文件区间持续可见；重复定位同一注释也必须重新执行定位，不能因 React 状态身份未变而失效。

完成：文件注释使用双行文件卡片，显示文件名和 `文件名 · 起始行:列–结束行:列`，完整路径保留在悬停提示；会话注释仍保留“会话引用 N”。定位时为选区创建新的状态身份，工作区抽屉重新激活文件标签并打开对应文件。文件预览在原有精确 Range 滚动和短暂浏览器 selection 之外保留独立高亮层，直到用户在文件中开始新的选择，因而不会在 1.6 秒后失去可见定位。

验收：Web TypeScript typecheck、受影响 Web ESLint、production build、`git diff --check` 与任务状态唯一性。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

### FR-392 注释详情浮层与文件树导航完善 — DONE

依赖：`FR-391`。

目标：注释详情气泡必须使用固定尺寸且不出现滚动条；超长引用仅在固定预览区域截断。气泡要能由 ESC、关闭按钮或点击外部关闭。创建注释后评论应立即可输入；既有评论只需双击编辑，关闭时保留修改，不再要求额外编辑／保存按钮。文件定位必须展开锚定文件的全部父目录，并持续以清晰高亮显示区间。

完成：详情气泡固定高度并隐藏溢出，文件／会话引文均限制为固定截断预览；评论输入区在新建锚点时自动打开，已有评论双击进入编辑，输入即时写入草稿，外部点击、ESC 和关闭按钮均会收起。文件锚点复用现有 source navigation 的逐级懒加载与目录展开路径，在树中选中叶文件；精确 Range 的常驻高亮增强为高对比度，重复定位时重新触发导航与预览高亮。

验收：Web TypeScript typecheck、受影响 Web ESLint、production build、`git diff --check` 与任务状态唯一性。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

### FR-393 协作锚点定位与紧凑呈现修正 — DONE

依赖：`FR-392`。

目标：Composer 注释详情不应让评论区与定位按钮重叠，且必须覆盖会话中的“跳到最新”控件。文件锚点的卡片应紧凑显示一行省略文件名和一行坐标；定位要把选区放在文件预览上三分之一，并以连续的浏览器选区样式短暂反馈。会话注释和历史会话引用均须定位至精确引文，而不是突出整条消息；同一消息有重复引文时，新建注释必须能回到原先选中的那一处。

完成：Composer 浮层改为固定高度的 flex 布局，footer 不再绝对定位，并提升其宿主层级；文件卡片收紧为两行，第二行只保留起止坐标且文件名按可用宽度省略。文件 Range 的高亮矩形按视觉行合并，使用与文本选中一致的蓝色并在短暂展示后清理；定位采用即时滚动，把选区置于预览视口约上三分之一。新会话注释随同一 OpenHands 用户消息元数据保存 whitespace-free `compact_start`，定位时优先以该偏移加引文校验复原，旧元数据继续按引文兼容回退。历史会话引用同样改用精确 Range 选择并移除整条消息卡片高亮；未增加注释 CRUD、服务端校验或独立持久化。

验收：Web TypeScript typecheck、受影响 Web ESLint、production build、`git diff --check` 与任务状态唯一性。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

### FR-394 已发送注释上下文与回复锚点呈现 — DONE

依赖：`FR-393`。

目标：注释必须在已发送的原生用户消息气泡中可见，而不能因消息文字为空显示为空白。无论会话是否暂停，只要 Composer 中有文字、附件、引用或注释，主操作都应显示并执行“发送”；清空后才恢复暂停／继续操作。文件注释 chip 要与会话引用保持同一紧凑尺寸。模型回复需被提示逐条回应相关注释，并使用原注释 ID 生成可点击的前端锚点；客户端只宽松呈现其认识的 marker，不建立服务端回复校验。

完成：会话 Surface 直接从 OpenHands 用户消息的 `collaboration_annotations` 元数据投影会话／文件注释 chip，点击复用既有原文定位；没有新增注释存储、API 或模型回复校验。Composer 的内容态优先于暂停／运行态，点击使用既有发送／排队路径，清空后恢复原控制；文件 chip 回归与会话引用相同的 28px 单行截断布局。系统提示词要求对相关多条注释逐条给出对应回应并原样附带 ID marker；回复 marker 前端以可点击的注释链接呈现。

验收：受影响 Web TypeScript typecheck、ESLint、production build；受影响 Python Ruff／`py_compile`；`git diff --check` 与任务状态唯一性。定向 pytest 在 Testcontainers 创建数据库前因本机 Docker socket 不可用而阻断，未记为通过。未修改数据库、OpenHands、Runtime Provider、Docker 或远端环境。

### FR-335 Runtime generation Sandbox 引用完整性 — DONE

依赖：无（稳定性审计发现，FR-334 后独立处理）。

目标：

- `runtime_generations.managed_runtime_id` 和 `agent_workspace_runtime_generations.managed_runtime_id`
  对 `managed_sandboxes.id` 必须持久保持 `ON DELETE SET NULL`。
- 迁移升级前清理历史悬空引用，随后建立受命名约束保护的关系。
- reconciliation 成功清理物理 Sandbox 时显式解绑两个 generation ledger，不依赖历史数据库是否存在 FK。
- 保留 generation 审计事实，绝不删除 Workspace、FlowRun、Conversation 或持久 Runtime 状态。

验收：受影响迁移和 Python 文件可解析/编译、`git diff --check`、任务状态唯一性；定向 pytest 若本机 Docker
可用则运行，否则如实记录 Testcontainers 前置条件阻断。

### FR-336 初次 Runtime 供应的暂时性后端故障恢复 — DONE

依赖：`FR-335`。

目标：

- `SANDBOX_BACKEND_UNAVAILABLE` 等明确可恢复的 Provider 故障不得把尚未激活的 Runtime generation 标记为永久 `FAILED`，也不得把受管 Sandbox 的期望状态改为 `DELETED`。
- 重试必须复用同一个 `PROVISIONING` generation 与受管 Sandbox 意图，不能因每次短暂 Docker／Provider 断连生成新的 generation、泄漏审计行或触发重复物理创建。
- 规格、权限、Workspace、镜像、所有权和其他确定性错误继续按现有永久失败语义收敛，不把它们伪装成无限重试。
- FlowRun 与 Agent Workspace 的初始 provisioning 都必须维持 generation fence 与唯一 active-writer 约束；不得修改 OpenHands。

验收：受影响 Python 文件可解析／静态检查、`git diff --check`、任务状态唯一性；定向 pytest 若本机 Docker
可用则运行，否则如实记录 Testcontainers 前置条件阻断。生产部署后核验临时 Provider 不可用不会新建或删除 generation，
并保持服务健康与现有 Runtime 容器。

### FR-337 FlowRun 供应任务耗尽后的受控恢复 — DONE

依赖：`FR-336`。

目标：

- Worker 启动与周期恢复必须能识别已耗尽的 `PROVISION_FLOW_RUN_RUNTIME` 任务：仅当最后错误为
  `SANDBOX_BACKEND_UNAVAILABLE`、FlowRun 仍可执行、没有 active generation，且同一持久 Sandbox／generation
  仍为 `RUNNING`／`PROVISIONING` 意图时，恢复该任务。
- 每个任务只允许一次额外重投递预算；在 task payload 中留下恢复标记，二次耗尽保持 `DEAD`，禁止无限重试。
- 不恢复 `DRAFT`／`COMPLETED`／`CANCELLED` 或已物理删除的 FlowRun，不恢复确定性错误，也不将历史
  `FAILED`／`DELETED` generation 伪装为安全的同 generation 重试。
- 恢复必须使用 `SKIP LOCKED` 与既有 task row，清除 lease 并重置 attempts，但不新建物理 Sandbox、generation
  或 OpenHands Conversation。

验收：受影响 Python 文件可解析／静态检查、`git diff --check`、任务状态唯一性；定向 pytest 若本机 Docker
可用则运行，否则如实记录 Testcontainers 前置条件阻断。生产部署后只读确认不存在符合条件的积压任务，
且已删除 Run 的历史 `DEAD` task 未被复活。

完成：恢复入口在 Worker 启动与周期维护中复用；每轮最多锁定并检查 100 个候选。它只将同一持久
Sandbox／`PROVISIONING` generation 的明确 Provider 暂时不可用任务从 `DEAD` 受控重投递一次，保留
物理资源和 generation，不创建新的 Runtime 或 Conversation。

### FR-338 Diff 源文件跳转、树定位与 Git 历史入口修复 — DONE

依赖：无（工作台交互回归修复）。

目标：

- 会话审查 Diff 的“查看源文件”和每行跳转必须将 OpenHands 传回的绝对路径、相对路径及带展示前缀的
  `runtime/workspace/project/...` 路径唯一解析为当前受授权工作区内的源文件，不能二次拼接工作目录。
- 目标文件位于懒加载目录树深处时，必须依次展开并加载所有祖先目录，保留选中文件和行高亮，不能因目录页尚未
  返回而丢弃展开意图。
- Git 提交 Diff 必须与会话审查共用该导航链路，提供文件级和行级跳转；删除行使用相邻存活行的当前坐标。

完成：新增工作区源路径归一化，遇到展示前缀时从唯一 Runtime 根
`/runtime/workspace/project/` 重新定位；导航同时保留祖先目录的扩展状态，使目录分页按层加载。会话审查和 Git
提交审查均可通过“查看源文件”或点击 Diff 行打开当前工作区文件，Git 路径先以已授权仓库根解析。

验收：Web TypeScript typecheck、ESLint、production build 和 `git diff --check` 通过。既有广覆盖
Playwright Agent 工作台用例在 WebSocket 流恢复阶段超时，未将其记为通过；其前端服务器连接与页面加载已恢复，
超时发生在该历史用例的后续长流断言而非本切片的编译或构建。

### FR-339 Diff 跳转的规范文件坐标与逐层树定位 — DONE

依赖：`FR-338`。

目标：

- Diff 跳转不得直接把事件中携带的展示路径作为预览路径；必须以当前受权目录分页接口返回的文件路径为准。
- 懒加载目录树必须顺序确认每一层目录，再展开并请求下一层；不存在或过期路径必须停止，不能遗留在展开集合并持续请求 404。
- Git 仓库显示前缀与工作目录同名时，须去除重复前缀，避免形成 `<working-directory>/<label>/...` 的错误坐标。

完成：工作区源路径归一化会去除重复的工作目录标签；新增待导航状态，按根目录到目标文件逐层验证目录分页条目、
展开已确认目录，并仅在最终文件由接口返回后设置预览、行高亮与树选中。目标行出现后自动滚动至可见区域。

验收：Web TypeScript typecheck、ESLint、production build 与 `git diff --check` 通过。新增目标 Playwright
断言覆盖审查 Diff 打开深层文件时的根目录／`src` 逐层请求及最终规范预览路径；本机实际执行时在该断言之前因
登录后未出现“Agent 会话”入口而超时，未记为通过。

### FR-340 Git 并排 Diff 的仓库根坐标修复 — DONE

依赖：`FR-339`。

目标：

- Git 提交 Diff 的每一个行级跳转均须使用提交详情中经过授权的 `repository.path` 作为仓库根，并拼接 Git
  返回的仓库内相对文件路径；不得把后者直接按工作目录根解析。
- 会话 Diff 继续使用其工作目录坐标，不能因 Git 路径修复被改变。

完成：Git 统一视图、文件级“查看源文件”和并排视图左右两侧的行点击现在共用同一
`<repository.path>/<diff.path>` 源文件坐标。通用导航随即按既有受权目录接口逐层展开
`repos/<repository>/...`，只在目标文件被目录接口确认后请求预览。

验收：Web TypeScript typecheck、ESLint、production build 与 `git diff --check` 通过；既有目标 Playwright
受登录入口阻断时如实记录，不将其视为通过。

### FR-341 源文件预览行号与非破坏性跳转反馈 — DONE

依赖：`FR-340`。

目标：

- 代码和纯文本源文件预览必须显示与内容同步的行号。
- Diff 跳转后的目标行须有短暂、可见的行级高亮反馈。
- 目标文件已经打开时，跳转不得重新加载文件或把滚动位置重置到固定高度；目标在可视区域内保持当前位置，
  否则仅从当前阅读位置平滑滚动至刚好可见。

完成：代码预览改为可横向滚动的行号 gutter 与源码内容双栏，行号跟随源码行高。导航以当前滚动容器的
可视边界计算最小滚动位移，目标行以短暂的琥珀色行级遮罩提示；Markdown 保持现有富文本与选择引用行为。

验收：Web TypeScript typecheck、ESLint、production build 与 `git diff --check` 通过。

### FR-342 根工作区 Git 历史展示修复 — DONE

依赖：`FR-341`。

目标：

- 根工作区或当前工作目录本身是 Git 仓库时，选中该目录或其子文件必须展示该仓库的提交历史。
- 继续在嵌套仓库场景选择最深匹配仓库，不放宽后端的工作目录／仓库路径授权边界。

完成：前端仓库选择不再排除恰好等于 `details.root` 或 `details.working_directory` 的仓库。此前这条
容器路径过滤导致根工作区的 `hq-interface` 虽被后端正确发现却永远无法挂载 Git 侧栏；现在与子工作区一致，
按选中路径的最深包含仓库显示历史。

验收：Web TypeScript typecheck、ESLint、production build 与 `git diff --check` 通过。

### FR-343 历史 FlowRun Memory 隔离目录兼容回填 — DONE

依赖：`FR-316`。

目标：

- FR-316 新增 `state/persistence/memory` 只读隔离挂载后，旧 FlowRun 与 Node Attempt allocation 仍可安全打开工作台，不能因缺少这个空目录返回 `RUNTIME_ALLOCATION_MISSING`。
- 仅允许在 allocation 根目录、marker、lock、既有必需目录、所有者和权限全部通过既有 fail-closed 校验后创建该目录；符号链接、错误 owner 或权限异常必须继续拒绝。
- 不迁移、删除或修改既有 Conversation、Workspace、Capability、Secret Reference 或数据库记录。

完成：allocation 的全部既有读取／供应入口都会先以不含该新增目录的历史布局完成完整验证，再创建唯一的空 `state/persistence/memory`（`0700`、同 root owner），并再次执行完整布局验证。新增定向回归覆盖历史 Node Attempt allocation 的安全回填。

验收：`test_runtime_persistence.py`（4 passed）、受影响 Python Ruff format/check、`py_compile`、Alembic 唯一 head `0114_runtime_sandbox_fk`、`git diff --check` 与任务状态唯一性通过。

### FR-344 终态节点会话的只读 Runtime 恢复 — DONE

依赖：`FR-343`。

目标：

- 流程完成或节点取消后停止物理 Runtime 以回收计算资源，但已有 OpenHands Conversation 的“查看节点会话（只读）”必须可按其冻结 Environment、持久 Workspace、OpenHands 状态和 Secret 重启原 Runtime。
- 只读恢复不得创建新 Conversation、修改事件树或放宽完成／取消后的创建、消息发送、控制等写权限。
- 全局页面懒加载过渡必须改为与浅色产品界面一致的表面，消除黑色全屏闪烁。

完成：节点 host 解析在 `require_start_permission=false` 且已有 Conversation 时，包含终态 Attempt 在内都会重启同一 Attempt Runtime；恢复会先将同一受管 Sandbox 的 `STOPPED` 意图切回 `RUNNING/PENDING`，随后复用既有 generation fence 激活 Runtime。权限构造仍只授予读取和终端访问。新增回归覆盖取消 Attempt 的已有会话恢复与写权限拒绝，以及停止的 immutable Runtime 恢复后重回 `RUNNING/ACTIVE`。全局 `auth-loading` 改为浅灰／白色过渡表面和低对比绿色标识。

验收：Web TypeScript typecheck、ESLint、production build 通过；受影响 Python Ruff format/check 与 `py_compile` 通过。两条定向 pytest 依赖 Testcontainers PostgreSQL，本机 Docker socket 不可用而在 fixture setup 阶段阻断，未记为通过；生产以目标终态节点会话 host 接口及原 Conversation 读取路径验收。

### FR-345 历史冻结 Environment Runtime 契约兼容 — DONE

依赖：`FR-344`。

目标：

- 已发布且完整审计的历史 Environment Version 继续按其原有 image digest、OpenHands source 和包版本恢复已绑定的只读 Conversation；不得把它重建、升级或改写成当前 Runtime。
- 新 Environment 发布、FlowRun 创建、首次 Runtime 供应、Conversation 创建及所有写入路径仍只接受当前 OpenHands `1.47.0` 固定契约。

完成：Runtime manifest 校验把当前 1.47 契约与唯一允许的历史 1.44 事实分开。后者要求四个包均为 `1.44.0`、`9a24f6c8866f353042a57df0514ccc900e3a0691`、对应 source archive digest、精确审计 overlay、正式 builder/image digest、成功 contract/tool probe 以及完整 build spec；任一字段漂移继续拒绝。只有 Attempt 已有 Conversation 且通过只读恢复分支时才显式开启该窄口，完成/取消后的创建、消息、控制和其他新运行时路径不改变。

验收：新增纯 manifest 回归覆盖默认拒绝历史 1.44、显式只读恢复接受、混合包版本继续拒绝；取消 Attempt 会话恢复回归断言唯一调用点传入该显式开关。

### FR-346 历史节点身份 Snapshot 只读兼容 — DONE

依赖：`FR-345`。

目标：

- 在已有节点 Conversation 的只读恢复中，继续使用不可变、hash 校验过的历史节点身份 Snapshot；不得把旧 Agent Tool Policy 重新带回新执行模型。
- 新 Conversation、消息发送、Attempt 执行和所有其他 Snapshot 使用路径继续只接受当前 OpenHands `1.47.0` Runtime manifest。

完成：`runtime_node` 增加唯一显式只读投影开关。该开关只接受 schema `3`、OpenHands `1.44.0` 且每个节点只包含非空 `node_asset_id` 的映射；任何额外字段、旧 schema、错误 hash 或错误节点身份均继续失败。节点 host 只有在 Attempt 已有 Conversation 且恢复只读 Runtime 时传入开关，因此历史 Tool Policy 不会参与创建或执行。

验收：取消 Attempt 的只读恢复回归同时断言历史 Environment 与历史 Snapshot 两个兼容开关；纯 Runtime manifest smoke 覆盖默认拒绝、只读接受和额外字段拒绝。

### FR-348 历史 Runtime 重建的冻结 Server 身份探针 — DONE

依赖：`FR-345`、`FR-346`。

目标：

- Runtime Provider 在新建或 replacement generation 的 `/ready`、`/server_info` 探针中，必须验证该 Environment Version 已冻结且审核过的包版本、source commit 与 source ref；不得固定校验控制面当前 OpenHands 版本。
- 只读恢复之外，任意新建 FlowRun、Attempt、Conversation、写入与不完整／混合 provenance 继续仅接受当前 `1.47.0` 契约。
- 历史旧 Docker label／ledger 可以只为已验证的历史只读恢复增加身份字段；它们不得借此绕过 image digest、所有权、spec hash、manifest hash 或环境 provenance 校验。

完成：Environment manifest admission 现在先验证完整冻结 provenance，再导出不可变 Server identity。Flow node host 仅在已有 Conversation 的只读恢复分支把此 identity 传给 Runtime allocation；其它调用仍使用当前 `1.47.0` 默认身份。Provider 将 identity 纳入持久 Runtime spec 和远端请求 schema，容器新建探针由该身份验证四包版本、build SHA 和 build ref。对旧 ledger/container 的 pre-identity label hash 只作为已审核 Environment identity 的兼容桥接接受；任何已存在但不同的 identity 继续以 `SANDBOX_SPEC_CONFLICT` 拒绝。

验收：受影响 Python Ruff check/format、`py_compile`、`git diff --check` 通过；纯导入 smoke 验证唯一允许的 1.44 历史 manifest 导出其冻结 identity，Provider probe 使用该 identity，且 Remote Provider schema 拒绝不完整 identity。数据库 pytest 因本机 Docker socket 缺失，Testcontainers PostgreSQL fixture 初始化阶段阻断，未记为通过。

### FR-347 连续运行备用模型冻结回显 — DONE

依赖：无（连续运行草稿配置回归修复）。

目标：

- 用户在连续运行草稿中配置并冻结额度失败备用模型后，保存其他配置或重新打开草稿时必须保留已选顺序，不能显示为“未配置”。
- 继续剥离仅用于审计展示的冻结能力字段，不能把整份服务端响应直接回写到严格命令 API。

完成：前端将连续运行节点计划从服务端冻结投影还原为严格写入形状时，显式携带 `agent_preset.fallback_models`。后端既有严格校验与冻结路径会继续校验供应商、模型、顺序和额度策略，随后返回同一冻结清单供 UI 回显。

验收：Web TypeScript typecheck、ESLint、production build 与 `git diff --check`。

### FR-349 备用模型供应商选择状态回显 — DONE

依赖：`FR-347`。

目标：

- 备用模型配置中的空供应商值必须明确显示“未选择”，不能渲染为可选列表的首项。
- 用户必须实际选中供应商后才能看到对应模型并加入顺序，避免错误显示造成“已选供应商但模型为空”的死路。

完成：自定义选择菜单只展示与当前 value 精确匹配的 option；空值不再回退到首个 option。模型与思考程度仍严格依赖已选供应商，加入顺序继续要求供应商与模型均有效。

验收：Web TypeScript typecheck、ESLint、production build 与 `git diff --check`。

### FR-350 备用模型优先级编辑分区 — DONE

依赖：`FR-349`。

目标：

- 将供应商／模型选择和已添加备用模型列表分为清晰的两个区域。
- 添加区始终展示供应商、模型、思考程度和添加按钮；没有可用思考程度档位时显示默认值。
- 列表必须显示实际供应商名称、优先级和可操作的拖拽把手、移除控件。
- 保存动作使用“保存”，不再把临时编辑操作表述为“冻结”。

完成：上方添加区将供应商、模型、思考程度和单一“添加备用模型”按钮并排展示；思考程度没有支持档位时仍显示“默认”。列表按运行时尝试顺序展示，只能从左侧把手拖拽重排，避免误触调整；模型的默认思考程度仍随所选模型保存。

验收：Web TypeScript typecheck、ESLint、production build 与 `git diff --check`。

### FR-351 FlowRun 侧栏记录区固定与分页 — DONE

依赖：无（运行工作台可用性修复）。

目标：

- FlowRun 工作台左栏的运行摘要、运行方式切换和当前方式的操作栏必须固定在侧栏顶部；仅记录内容区域可独立滚动，不能再让整个侧栏连同操作栏滚走。
- 逐步运行、连续运行和直接启动三种记录均每页显示 5 条；分页只收敛浏览器渲染窗口，不能改变现有 API、记录选择、Command/Control／Shift 批量选择、删除、复制或连续记录详情契约。
- 移除操作栏下方仅重复说明多选、复制或启动方式的文字，保留简洁的记录类别标题和空态。

完成：左栏拆分为固定 `run-rail-fixed` 与可收缩的记录面板；记录面板的内容区独立 `overflow:auto`，分页控件固定在其底部。三种模式共用每页 5 条的本地分页，切换模式回到第 1 页；已选记录若落在其他页面则自动定位到所属页。原有三条冗余操作说明均已删除；定时目录仅对当前页记录分组，既有选中、删除、复制、启动与详情请求不变。

验收：Web TypeScript typecheck、ESLint、production build、`git diff --check`，以及本地 Vite 服务上的 FlowRun 侧栏定向 Playwright（固定区、独立滚动和第 6 条记录翻页显示）。

### FR-353 Environment 发布基础镜像扁平化与失败诊断 — DONE

依赖：无（生产发布事故修复）。

目标：

- 发布不得再将已发布 Runtime 的完整 RootFS 层链经 `docker commit` 继续传入 OpenHands 正式构建；必须在 Runtime Provider 内仅使用 Docker 正式导出／导入边界生成单层、不可变的用户基础镜像，且不修改 OpenHands 源码或其 `BuildOptions` 契约。
- 发布快照必须保持与原 `docker commit --pause` 同等的文件系统一致性，并在成功或失败后恢复 Setup 容器可交互性；临时扁平化 image 只可被当前 Environment Version 使用。
- 对 `ghcr.io` 元数据／token TLS 超时等安全可识别的构建基础镜像网络错误，保存稳定、无 Secret 的错误码和宿主名；不得把构建输出、认证文件或任意终端内容写入数据库、日志或前端。
- 现有发布幂等、镜像所有权、digest／manifest、能力冻结、Runtime contract、失败清理与异步任务重试语义必须保持。

验收：Environment 定向 pytest（扁平化命令、暂停恢复、失败恢复、稳定网络错误分类、既有发布契约）；受影响 Ruff／Pyright 与 `git diff --check`；固定 OpenHands `1.47.0` source-minimal 真正构建及重试在生产 Linux/amd64 上验证。部署前后保留 `.env`、Compose、Volume 和 Workspace，且只重建受影响 platform 服务。

完成：发布适配层不再以 `docker commit` 继承 Setup 容器的 Runtime 父层链。它会暂停容器，使用 Docker
`export | import` 生成只含一个 RootFS layer 的、版本唯一的临时基础镜像，并在成功或异常路径恢复容器；
对导入结果重新 inspect，层数不是恰好 1 时 fail closed。后续 Runtime 仍完全交给固定 OpenHands
`BuildOptions`／`build_with_telemetry` 的正式 `source-minimal` 链构建。`ghcr.io` 的 TLS handshake timeout
被归类为 `ENVIRONMENT_BUILD_REGISTRY_UNAVAILABLE`，只暴露 registry 和传输故障类别，不保留原始 BuildKit 输出。

验收：新增的扁平化与稳定错误分类覆盖已随 Environment 定向测试收集；Ruff、`py_compile` 及当前切片的
`git diff --check` 通过。本机 Testcontainers 在 fixture 初始化时找不到 Docker socket，因而无法执行任何
Environment 断言，未记为 pytest 通过；固定 OpenHands `1.47.0` 的真实 Linux/amd64 构建与新的发布重试
转入已授权生产部署验收。

### FR-354 OpenHands 基线升级的历史 Runtime 连续性 — DONE

依赖：FR-348（历史 Runtime 的冻结 Server 身份探针）。

目标：

- OpenHands 基线只定义新构建与新 Snapshot 的默认契约；升级不能将既有 FlowRun、节点、Conversation、调度或已发布 Environment Version 统一标记为冻结、禁止打开或拒绝执行。
- 历史 Environment、Snapshot、节点和会话可以保留 OpenHands 版本、source commit/ref 等 provenance 作为审计信息，但不得以其存在、完整性或与运行中 Server 的相等性作为打开、创建、恢复或执行的准入条件。
- 保留对损坏的 FlowWeave 对象身份、缺少必需协议字段、路由、工具或能力规格漂移的明确拒绝；这些是实际功能兼容性诊断，不能被基线升级掩盖。

完成：删除将 `runtime_frozen`／`FLOW_RUN_RUNTIME_FROZEN` 投影到列表、节点会话、运行、Runtime 操作和调度入口的全局基线冻结层。Environment、Snapshot Runtime contract、Runtime Provider ledger、Hook 物化和 Agent Server 探活均不再比较 OpenHands 版本、四包版本、source commit 或 source ref；这些字段若存在只作为审计 provenance。节点与会话创建／恢复只校验 FlowWeave 对象身份和实际 OpenHands 协议：服务 ready、必需 HTTP 路由、创建字段、能力与工具。前端继续显示和选择所有具备镜像摘要的 `READY` Environment Version。

验收：`test_runtime_contract.py` 证明任意 Server 版本、包版本、commit/ref 漂移不再拒绝连接，同时路由、创建字段与工具缺失仍拒绝；`test_runtime_capabilities.py` 证明历史 Snapshot 版本元数据不再阻断节点投影。受影响 Python Ruff format/check、`py_compile` 和 `git diff --check` 通过。完整数据库 pytest 仍受本机 Docker socket 缺失造成的 Testcontainers fixture 初始化阻断，未记为通过；受影响 Pyright 定向运行仅报告 `environments/application/service.py` 中 3 条既有、未触及行的诊断。

### FR-364 节点会话 MessageEvent 完成投影与认证连续性 — DONE

依赖：无（节点会话稳定性修复）。

目标：

- OpenHands 在当前活跃分支已正式标为 `finished` 时，agent 的 assistant `MessageEvent.id` 必须与 `FinishAction` 一样可作为完成身份登记候选输出；不得使用 leaf cursor 或文本／事件顺序猜测身份。
- 节点协作会话必须和独立 Agent 会话一样，在创建边界注入认证管理的 native Secret 与仅含域名／变量名的受控上下文；Secret 明文不得进入浏览器、普通数据库字段、镜像或审计记录。
- 合法 `---FLOWWEAVE_OUTPUTS---` 协议在两种正式回复路径中均渲染候选产物卡片；节点完成、对账和平台校验说明面向用户使用中文。

完成：`RuntimeResult` 记录 `FINISH_ACTION` 或 `ASSISTANT_MESSAGE` 的正式事件类型。OpenHands 适配器仅在 native `execution_status=finished` 的当前活跃分支接受 assistant MessageEvent，并保留其正式 `id`；`FinishAction` 路径不变。产物登记、幂等对账、审计事件和人工补登均记录该身份类型，数据库原有字符串 ID 约束无需迁移。协作会话不再在快路径丢弃认证 Secret，模型上下文明确只能使用列出的完整变量名，禁止猜测 `ES_QUERY_*` 别名。

验收：OpenHands MessageEvent／FinishAction、协作认证与无 Docker fixture 的补登回归通过；受影响 Python Ruff check、`py_compile`、Web TypeScript typecheck、ESLint、production build 与 `git diff --check` 通过。完整 `test_runtime_wakeup.py` 需要 Testcontainers PostgreSQL，但本机 Docker Unix socket 不可用，5 项在 fixture 初始化前阻断；未记为断言失败或通过。

### FR-365 已完成 FlowRun 节点会话原生 Fork — DONE

依赖：FR-344（终态节点会话只读恢复）。

目标：

- FlowRun 为 `COMPLETED` 时，节点源会话仍禁止消息、改名、模型切换、暂停／继续、删除和执行恢复，但允许从一条完成回复调用与普通 Agent 会话相同的 OpenHands 原生 Fork。
- 浏览器继续使用现有 Fork 图标、确认弹窗、文案、样式与路由；不得引入“追问会话”、跨 Workspace 引用或另一套会话模型。
- `CANCELLED` FlowRun 和 `CANCELLED` Attempt 保持完全只读，不能借此例外创建任何新分支。

完成：节点 Runtime 投影新增受服务端控制的 `fork_available`。完成态源会话以既有原生 Fork 路由、同一冻结工作目录和模型配置创建新分支，但分支 locator 明确清空 `node_run_id`／`node_attempt_id`：它仅保留来源页面的访问 scope，不再属于节点 Attempt 或驱动节点状态。UI 按会话自身的 `write_available` 渲染，故源会话继续只读，而 Fork 可正常发送、改名、切换模型、暂停／继续、压缩、删除和继续 Fork。取消路径仍走原有写入拒绝。

验收：受影响 Python Ruff check/format、`py_compile`、Pyright，Web TypeScript typecheck、ESLint、production build、Alembic 唯一 head、`git diff --check` 与任务状态唯一性通过。新增完成态允许 Fork、完成态保留只读与取消 Attempt 拒绝的定向 pytest 已收集，但在业务断言前因本机 Docker Unix socket 缺失、Testcontainers PostgreSQL 初始化失败而阻断，未记为通过。

### FR-363 连续运行记录摘要查询修复 — DONE

依赖：无（线上故障修复）。

完成：连续运行详情和轻量摘要列表用于排除已请求删除记录的 `RunEvent` 存在性子查询，均改用该表实际主键 `cursor`，不再引用不存在的 `id` 属性。此前摘要端点会在构建 SQLAlchemy 查询时抛出 `AttributeError` 并返回 500，使前端将失败误渲染为空列表；现有记录、删除语义和持久数据均未改变。

验收：纯逻辑回归同时调用详情与摘要列表入口，确保二者可构建删除过滤查询；受影响 Python Ruff format/check、`py_compile`、`git diff --check` 和任务状态唯一性通过。

### FR-362 Environment 固定 provenance 跨 Docker Socket 隔离 — DONE

依赖：FR-360、FR-361。

完成：生产取证表明 Setup 继承的 v17 生成物仍携带 1.44 的 `/runtime/openhands-source-provenance.json`
与 condenser overlay。根因是 Runtime Provider 经 Docker Socket 执行 `docker cp /app/...` 时，来源路径会被
错误解析为宿主机文件系统路径。现在仅允许固定的两个平台资产作为 tar 流经 Docker 正式 `cp -` 注入临时
治理容器；随后才 commit 最终治理层。该流程不写入用户 Setup 容器、Workspace、HOME 或持久 Runtime 状态。

验收：定向单元测试覆盖治理容器与 tar 流复制边界；Ruff、Pyright、`py_compile` 与 `git diff --check` 通过。

### OPS-01 Docker rollback image / BuildKit cache 容量治理 — DONE

依赖：`FR-337`。

目标：

- 将私有生产环境上不停累积的 FlowWeave platform/web rollback image 与可回收 BuildKit cache 纳入可审计的
  保留策略，避免磁盘空间持续减少导致后续运行时创建、迁移或发布失败。
- 默认只读列出候选；始终保护 current `remote-amd64`、任意 Container（包括已退出受管 Runtime）引用的
  image、每个仓库最新三个不同 rollback image，以及非 FlowWeave 仓库复用的 image。
- 删除必须要求明确 token，并禁止使用 `docker system prune`、`docker image prune -a`、删除 volume、
  Workspace、Container、network 或覆盖服务器 Compose／`.env`。BuildKit cache 清理必须单独显式选择。
- 本切片先交付脚本和操作规程，并用生产 dry-run 核验候选边界；实际删除属于高影响操作，仅在用户明确
  授权的维护窗口内执行和记录。

验收：Bash 语法、help／dry-run 参数拒绝路径、`git diff --check`、任务状态唯一性；生产 dry-run 证明
工具固定目标并保护现有服务 image、volume、Workspace 和最近 rollback。

完成：维护工具从私有本地配置读取目标，默认 dry-run；其候选
仅包含没有任意 Container 引用、没有外部 repository tag 且全部非空 tag 都是 FlowWeave rollback 的 image
ID。它保护 current image 和每个仓库最新三个不同 rollback image ID。生产 dry-run（2026-09-12）确认
279 个候选均不被任何运行或已退出 Container 引用；36 个 image ID 受保护，其中包括 30 个 Container
引用、6 个最近 rollback。`--apply` 还必须匹配确认 token 且受 `--max-delete` 熔断；实际删除和 BuildKit
cache 回收拆入 OPS-02，等待明确授权。

### OPS-02 Docker 容量维护窗口执行 — DONE

依赖：`OPS-01`。

目标：

- 在用户明确授权的维护窗口，使用 OPS-01 工具的精确候选删除未引用 rollback image；可选地以独立显式
  开关清理超过保留期的 BuildKit cache。
- 操作前后确认所有 Container 引用 image、named volume、持久 Workspace、远端
  `deploy/compose.yaml` 和 `.env` 均未变更；不得使用任何 broad prune。
- 记录实际删除 ID、Docker/文件系统容量、服务健康和外部入口验证；出现异常时停止并用保留 rollback tag
  仅重建受影响服务。

验收：实际操作需要本用户对精确删除范围和可选 cache 回收的明确授权；未获授权前保持 `PENDING`。

执行记录（2026-09-12）：用户已授权删除候选 rollback image 并清理超过 7 天的 BuildKit cache；实际执行在
首个多 tag candidate `87fed…` 处被 Docker 的非强制 image-ID 删除拒绝安全停止（`image is referenced in
multiple repositories`）。没有 image、cache、Container、volume、network 或 Workspace 被删除，Docker 容量
统计未变化。该失败暴露工具执行路径不能处理同一 image 的多个受控 rollback tag，转入 OPS-03 修复；用户
授权范围保持有效，修复后须重新做只读候选/服务预检再继续。

完成（2026-09-12）：在私有生产环境以已提交的 OPS-03 工具重新预检后，
从 280 个无 Container 引用、仅含受控 FlowWeave rollback tag 的候选中逐 tag 回收 322 个 tags，释放
280 个 image ID；最终 dry-run 的候选数为 0。以 `--cache-until 168h` 单独清理 BuildKit，工具报告
回收 13.01GB cache。没有使用 broad prune 或 `--force`，也没有删除 Container、volume、network、
Workspace、Compose 或 `.env`。维护前后全部 Container image ID、15 个 named volume、Workspace 顶层
目录和 `deploy/compose.yaml`／`.env` SHA-256 均一致；根分区可用空间由 77GB 增至 83GB。

### OPS-03 多 rollback tag image 的安全回收 — DONE

依赖：`OPS-01`；由 OPS-02 首次执行的安全失败发现。

目标：

- 禁止使用 `docker image rm <image-id>` 或 `--force` 删除候选 image；逐个删除已验证为 FlowWeave rollback
  的精确 tag，使 Docker 仅在最后 tag 消失时自然释放 image。
- 每个 image 改动前重新读取所有 Container（包括已退出）引用，若出现引用或 tag 不再全为受控 rollback，
  fail-closed 停止，不触及该 image。
- 完成后仍须保留 current image、最近 rollback、所有 Container/volume/Workspace；恢复 OPS-02 已授权维护。

验收：Bash 语法、逐 tag 删除路径静态审查、`git diff --check`、任务状态唯一性；提交后使用 commit 绑定的
脚本重新 dry-run，未验证前不恢复实际删除。

完成：回收路径改为逐个 untag 已验证的精确 rollback tag；每次改动前重新读取所有运行和已退出
Container 的 image 引用，并重新校验其 tags 仍全部属于受控 FlowWeave rollback。路径不使用
`docker image rm <image-id>` 或 `--force`，最后一个 tag 由 Docker 自然释放 image。修复后的生产
dry-run 确认 280 个候选、36 个受保护 image ID，且未执行删除。

### FR-00 架构、边界和实施顺序冻结 — DONE

交付：

- 新建独立架构设计，冻结最终拓扑、持久化、generation、Conversation locator、Runtime Provider 和能力
  原生加载边界。
- 建立本独立进度跟踪，不继承此前重构任务状态。
- 将仓库恢复和验证说明切换到 `FR-*` 主线。

验证：设计覆盖用户全部明确约束；固定 OpenHands 源码事实与目标拓扑一致；文档引用和 whitespace 检查
通过。本切片不修改运行时代码。

### FR-01 强制绑定用户自定义 Environment Version — DONE

目标：

- Environment 必须由用户创建，Flow/Flow Snapshot 必须绑定一个不可变 `READY` Environment Version。
- 冻结用户 base image digest、OpenHands source/package/overlay provenance 和最终 Runtime Image digest。
- 使用 OpenHands 正式 `openhands.agent_server.docker.build` 链打包用户 base image；运行和 replacement 只
  启动已经发布的 digest 镜像。
- 删除默认 Environment、无 Environment 运行和隐式共享 Agent Server fallback。
- 历史无绑定 Flow/Snapshot fail closed，不猜测回填。

本切片退出条件：完成上述代码改造；受影响代码通过基础语法/解析/编译检查；`git diff --check` 通过。
数据库/API/发布/运行行为、镜像构建、迁移实跑和拒绝路径全部延后到 FR-12 验证。

### FR-02 FlowRun 外置 Workspace 与 OpenHands state allocation — DONE

依赖：`FR-01`。

目标：每个 FlowRun 分配租户隔离的 `workspace/project`、`state/conversations`、`state/bash-events`、
`state/persistence` 和只读 capability 目录；配置稳定 `OH_SECRET_KEY` Secret Reference；删除持久状态
tmpfs 依赖；完成路径、符号链接、权限、删除保护和失败回滚。

### FR-03 Sandbox Controller 收缩为 Runtime Provider — DONE

依赖：`FR-02`。

目标：主执行 owner 收敛为 `FLOW_RUN`；保留 Runtime Image、挂载、容器、网络、配额、健康、TTL、日志和
删除；移除 ATTEMPT/CONVERSATION 容器所有权及 Agent/Conversation 管理语义。构建、验证、OAuth 等临时
Runtime 必须使用明确的非会话 owner。

### FR-04 Runtime Session 与 generation 数据模型 — DONE

依赖：`FR-03`。

目标：建立或收敛 `flow_run_runtimes`、`runtime_generations`；保证每 Run 一个 stable session、generation
单调递增、active generation 唯一、命令 CAS fencing 和历史可审计。物理 endpoint、容器 ID 和连接凭据
不得成为 Conversation 身份。

### FR-05 同 FlowRun 多 Conversation 与最小 locator — DONE

依赖：`FR-04`。

目标：建立 `flow_run_conversation_bindings`；所有新建和连接都路由到 FlowRun active Agent Server；
同 Run 多 Conversation 不重复创建容器。Node/Attempt 只可引用 OpenHands conversation ID，不拥有会话。

### FR-06 OpenHands 原生状态外置与原 ID reload — DONE

依赖：`FR-05`。

目标：把 Workspace、Conversation/Event、Bash Event 和 `OH_PERSISTENCE_DIR` 全部挂载到 FlowRun 持久目录；
使用稳定 secret 和原 conversation ID reload；证明 Workspace 文件和 OpenHands 正式事件 identity 跨进程
重启不变。禁止平台消息、cursor、HEAD 或空会话替代恢复。

### FR-07 generation fencing、drain 与 replacement — DONE

依赖：`FR-06`。

目标：实现 replacement lease、N+1 预热、平台写入冻结、OpenHands 正式
`POST /api/conversations/prepare-for-sandbox-pause`、默认 45 秒 Conversation lease 协调、原 ID reload、
active generation CAS、旧 generation 隔离/停止/删除和 Worker 重启幂等。任意时刻最多一个 writer。

### FR-08 删除共享 Agent Server 和旧 Runtime 分支 — DONE

依赖：`FR-07`。

目标：删除 Compose 顶层 Agent Server、`OPENHANDS_BASE_URL` fallback、共享 Runtime 分支、
source-container mount、Attempt/Conversation 新启容器和持久状态 tmpfs；新增架构测试防止回归。

### FR-09 Conversation 模型 FlowRun 化与去角色化 — DONE

依赖：`FR-08`。

目标：停止并删除 AUTO/HUMAN_CREATED、节点/用户会话角色、平台 `AgentMessage` 真相、Conversation 状态机、
完整事件和 cursor 投影；只保留 locator、授权、流程引用和独立审计 actor。OpenHands `user/assistant` 只在
线路适配层存在。

### FR-10 OpenHands 能力原生加载复核 — DONE

依赖：`FR-09`。

目标：逐项复核 Skill、MCP、Plugin、Hook、Agent Definition、Profile、Policy 和 Memory 的创建、注册、
加载、执行和恢复路径；FlowWeave 显式传入的能力只允许固定 OpenHands 正式字段、Loader、Tool、
事件和生命周期。删除平台注册器、Agent 执行器、提示词/文本/私有 JSON 旁路以及 OpenHands 源码
补丁。真实固定镜像 create/smoke 按阶段规则集中在 FR-12。

范围决策：

- OpenHands 1.42.0 原生 `LocalConversation._ensure_plugins_loaded()` 对 HOME/项目目录的 ambient Plugin
  扫描允许保留，不再要求它受 Snapshot Runtime Manifest 唯一性约束。FlowWeave 不传入私有
  `load_ambient_plugins` 字段，也不在 Runtime Image 构建时修改 OpenHands 源码。
- FlowWeave 显式绑定的 Plugin 仍按冻结 `PluginSource` 交给 OpenHands 正式 Loader；ambient Plugin
  是上游默认行为，不成为 FlowWeave 注册器或执行器。
- 冻结 Memory 的 USER/PROJECT 内容合并为 digest-scoped 只读 bundle，由每个 Conversation/Attempt
  的工作目录暴露为 `<working_dir>/.openhands/memory/MEMORY.md`，并只通过 OpenHands 正式
  `AgentContext.load_memory`/`load_memory()` 生命周期加载。不再创建 Attempt/Conversation 私有 Memory
  mount 或清理状态机。

### FR-11 API、UI、历史数据与运维收口 — DONE

依赖：`FR-10`。

目标：客户端只持 FlowRun/locator，通过 FlowWeave 授权代理连接 active generation；统一“会话、提问、
回复”和 `RECONNECTING/DEGRADED` 展示；不暴露物理 endpoint。旧 Run 只读归档或显式重跑；补齐健康、
替换、删除、保留、诊断和运维入口。

### FR-12 最终故障恢复、安全与 E2E 门禁 — DONE

依赖：`FR-01`–`FR-11` 全部 `DONE`。

集中验证：

1. 平台 Ruff/Pyright/全量测试，Web lint/typecheck/build，OpenAPI 和架构边界。
2. PostgreSQL 空库、当前库、历史数据和 downgrade/upgrade 迁移矩阵。
3. 固定 OpenHands source/image provenance、contract check 和真实 Runtime smoke。
4. 多 Conversation 单 Runtime、原 ID reload、Workspace/事件 identity 持久化。
5. kill、进程崩溃、健康失败、网络分区、替换中 Worker 重启、旧容器复活和双 writer 拒绝。
6. 一个 FlowRun 故障不影响其他 FlowRun 或控制面。
7. Environment 强制绑定、镜像 digest、Secret、路径、权限、租户隔离和删除保护。
8. Skill/MCP/Plugin/Hook/Agent Definition 等 OpenHands 原生加载，无平台 Agent 旁路。
9. 会话/提问/回复、reconnecting、历史归档和 FlowRun 删除产品 E2E。

全部通过后将本文件顶层状态改为 `COMPLETE`；失败项必须回到对应 `FR-*` 修复，不能以历史验收结果覆盖。

### FR-13 内部 Setup 启动镜像与 Environment 创建语义收口 — DONE

依赖：`FR-12`。

目标：新建 Environment 只接收名称和说明；由平台配置的 Setup 启动镜像创建首次隔离终端，
并在 Environment 创建边界解析、冻结内容 digest。用户不能通过公开 API 或 UI 传入或修改该内部
启动镜像，且它不再作为 Environment 业务字段展示。发布后的自定义 Environment Version 仍是 Flow 唯一可绑定的不可变运行环境，不引入默认
Environment Version 或运行 fallback。

验收：定向平台环境测试、OpenAPI 契约、Web lint/typecheck/build 和定向 E2E 静态断言通过；
Alembic head 不变；`git diff --check` 和任务状态唯一性通过。

### FR-14 Runtime Provider Setup 镜像引用契约修复 — DONE

依赖：`FR-13`。

目标：修复 Runtime Provider 的 `resolve-base-image` 请求模型仍只接受 digest 引用、导致 FR-13 配置的
本地平台 Setup 镜像 tag 在到达 Docker 解析前被 422 拒绝的问题。该控制接口只接受受限镜像引用语法，
并继续由 `resolve_setup_image` 在创建 Environment 时解析和冻结实际内容 digest；不放宽用户公开 API，
不引入默认 Environment Version 或运行 fallback。

验收：Runtime Provider 定向单元测试、受影响 Python 格式/静态检查、Compose 配置解析、实际 Compose
创建 Environment、Alembic head、`git diff --check` 和任务状态唯一性通过。

### FR-15 FlowRun 启动环境与会话交互闭环 — DONE

依赖：`FR-14`。

目标：Flow Definition 不再保存或要求 Environment Version；创建每个 FlowRun 时显式选择一个 `READY`
Environment Version，并由 Run、Snapshot 和 Runtime Session 冻结，使同一流程模板的不同运行可使用不同
基础镜像。FlowRun 即使尚未创建节点执行，也必须能基于冻结 Snapshot 的默认入口上下文创建 OpenHands
原生 Conversation；Web 启动成功后创建首会话并直接进入会话工作台，手动新建、错误反馈和流程取消必须
立即产生可见结果。取消 Run 后禁止新会话和新写入，已有 Runtime 进入只读终态。

验收：新增迁移 upgrade/downgrade、平台定向测试与 OpenAPI、Ruff/Pyright、Web lint/typecheck/build、
定向 Playwright、Alembic head、任务状态唯一性与 `git diff --check` 通过；不修改 OpenHands 源码。

### FR-16 FlowRun Runtime 预置与按节点显式启动会话 — DONE

依赖：`FR-15`。

目标：纠正 FR-15 的会话启动语义。Flow Definition 和流程编排页不绑定或选择 Environment Version；
用户仅在创建 FlowRun 时选择本次运行的基础镜像。FlowRun 创建后由 Worker 静默预置唯一 Runtime
generation 并绑定该 Run 的持久工作空间，Web 保持在流程运行界面，不自动创建 Conversation，也不跳转
会话页。用户必须在运行界面选择一个节点并显式启动，届时才基于该节点的冻结 Snapshot 上下文创建
OpenHands 原生 Conversation 并进入会话页；未选节点、Runtime 未就绪或 Run 已取消时均禁止创建。

验收：平台定向测试与 OpenAPI、Ruff/Pyright、Web lint/typecheck/build、定向 Playwright、真实 Compose
Runtime 预置与按节点启动会话、取消流程、Alembic head、任务状态唯一性和 `git diff --check` 通过；
重新编译打包部署且服务健康；不修改 OpenHands 源码。

### FR-17 流程编排页面恢复与异常数据容错 — DONE

依赖：`FR-16`。

目标：修复进入“流程编排”后发生前端渲染异常的问题；不再把渲染异常归因为浏览器版本不兼容，也不向用户
暴露“重置页面状态”入口。浏览器刷新必须自动迁移或丢弃过期的深层运行导航上下文，并回到安全页面；流程
画布必须对历史或异常的流程、节点资产、端口、门禁和目录数据做只读容错，单条异常数据不能令整个控制面
页面崩溃。

验收：受影响 Web lint/typecheck/build、流程编排定向 Playwright、损坏浏览器状态回归、`git diff --check`、
任务状态唯一性与实际部署后页面验证通过；不修改 OpenHands 源码。

### FR-18 独立 Agent 工作台架构与实施边界冻结 — DONE

依赖：`FR-17`。

目标：在不修改业务代码的前提下，冻结与 Flow、FlowRun、节点和 Attempt 完全解耦的一级“Agent 会话”
工作台技术方案。平台启动时必须主动预置并持续保活一个 Agent Workspace 专属 OpenHands Runtime；浏览器
进入页面不得触发容器创建。Workspace、OpenHands Conversation/Event、Bash Event、持久 Store、稳定
Secret 和会话 locator 必须位于容器外，物理容器只能作为可替换计算载体。方案还必须覆盖独立领域模型、
默认镜像 digest、Runtime generation/fencing、OpenHands 正式 API、外层导航和刷新恢复、错误状态、数据
删除边界、故障恢复、安全、可观测性、真实 E2E 以及后续最小实施切片。

验收：新增详细技术设计；固定 OpenHands `1.42.0` 源码契约与现有 FlowWeave 代码边界取证一致；方案明确
不以隐藏 FlowRun、共享 FlowRun fallback、平台消息副本或浏览器重置实现工作台；文档引用、任务状态唯一性
和 `git diff --check` 通过。本切片不修改数据库、API、Worker、Runtime Provider、Web 或部署行为。

### FR-19 Agent Workspace 持久化与预启动 Runtime — DONE

依赖：`FR-18`。

目标：新增一等 Agent Workspace、外置 allocation、稳定 Secret、Runtime Session/generation 模型和迁移；
Runtime Provider 显式支持 `AGENT_WORKSPACE` 持久 owner；Worker 在平台启动恢复阶段幂等创建默认 Workspace
并主动预置唯一 Runtime。浏览器访问不得触发 provision；物理容器 kill/delete 后外置数据不被清理，且
reconcile 使用同一 Workspace 启动受 fence 保护的新 generation。

### FR-20 独立 Conversation API 与 OpenHands 契约 — DONE

依赖：`FR-19`。

目标：新增独立 binding/command/locator 和 Workspace 嵌套 API，使用已测试的默认模型配置创建 OpenHands
正式 Conversation；实现 events、message、interrupt、resume、rename、delete、stream 和 Workspace
terminal。按固定源码把 `persistence_dir` 校验为
`/runtime/state/conversations/<conversation_id.hex>`，加入 create 幂等、消息不确定投递和非瞬态错误停止规则。

### FR-21 顶层 Agent 会话工作台 — DONE

依赖：`FR-20`。

目标：在最外层新增一级 `Agent 会话` Tab 和稳定 URL，完成会话列表、新建、对话、停止、文件/终端抽屉、
刷新恢复、Runtime 产品状态和 WS 断线补洞；独立页面不得出现 FlowRun、Node、Attempt、Environment
Version、generation、Runtime Session ID、容器 ID、事实边界或用户重置入口。保留现有 FlowRun 按节点显式
启动会话逻辑，不把独立工作台回接为 FlowRun fallback。

### FR-22 Agent 工作台故障恢复、安全与真实 E2E — DONE

依赖：`FR-21`。

目标：执行完整迁移、静态检查、测试、构建、Compose 安全、固定 OpenHands contract/smoke 和真实产品
E2E；证明平台启动前置 Runtime、双 Conversation 单容器、真实模型/Tool/terminal、浏览器刷新、物理容器
kill/delete、lease takeover、旧 writer 拒绝、无缓存重新部署和数据保留。全部通过后重新编译、打包和部署；
FR-22 完成前不扩展 Agent Workspace 与 Flow/节点/流程运行的集成。

### FR-23 Agent 工作台模型配置显式切换 — DONE

依赖：`FR-22`。

目标：在一级 Agent 工作台持续展示“新会话模型配置”选择器，列出“大模型配置”中连接测试成功且存在启用
默认模型的全部供应商。用户可显式切换或清空该配置；不得自动选用 Codex OAuth、最近创建项或任意隐藏
fallback。切换仅影响后续新建会话，已有 OpenHands Conversation 保持其创建时冻结的模型。补齐页面定向
Playwright 和 Web 质量检查；不新建 Runtime、不切换既有 Conversation LLM，也不改变 FlowRun 语义。

### FR-24 Agent 工作台 Codex 风格会话呈现基础 — DONE

依赖：`FR-23`。

目标：以 OpenHands 正式事件树为唯一内容来源，建立可复用的 Web 会话呈现基础，并首先接入一级 Agent
工作台。WebSocket `delta` 必须直接驱动临时可见正文，`message_complete` 后以正式 REST 事件回填；`TOOL_CALL`
与 `TOOL_RESULT` 必须以可折叠的工作过程卡片展示，空 `STATE` 等内部噪声不得占用消息流。不得展示或传输
供应商隐藏的原始推理；仅展示已由 OpenHands 事件安全投影的活动摘要。将“新会话模型配置”从标题栏迁入
左侧会话栏，仍只影响后续会话。不得修改 Runtime、OpenHands、FlowRun 或 Conversation 持久化契约。

### FR-25 Agent 工作台会话状态机与 Codex 交互收口 — DONE

依赖：`FR-24`。

目标：修复新建会话 URL 被旧缓存列表重定向覆盖的问题；将停止/继续收口为 OpenHands 原生 pause/run
控制，运行时允许将新输入暂存于浏览器队列并在当前轮完成后顺序投递，后端仍以当前正式 execution status
拒绝任何绕过队列的并发发送。最后一条用户消息始终可编辑并重新发送：服务端按正式 event id/parent_id
将 OpenHands HEAD navigate 到该消息之前，再发送编辑内容触发重新思考；旧分支保留在 OpenHands append-only
日志中但不再作为活动对话呈现。一级 Agent 工作台重做为 Codex 风格的简洁问答：用户消息仅右侧气泡，
Agent 正文直接渲染，无头像或身份标签；已安全投影的思考和工具活动在完成后归组折叠于最终回复上方、
执行中保持展开；输入区采用紧凑圆角 composer 和明确的发送/暂停/继续状态。不得持久化平台会话状态、
消息或推理，且不迁移 FlowRun 节点会话页面。

### FR-26 Agent 工作台真实附件、会话配置与上下文呈现 — DONE

依赖：`FR-25`。

目标：把 Agent 工作台输入区中的静态或误导性状态替换为固定 OpenHands 1.42.0 的正式能力。左侧 `+`
通过正式 Workspace file upload 路由把文件写入外置共享工作区，FlowWeave 固定目标路径、文件名、大小与
类型边界；图片同时按正式 `SendMessageRequest.content` 的 `ImageContent.image_urls` 传给模型，普通文件
以真实工作区路径作为消息上下文。会话内模型和思考强度调用正式 `/{conversation_id}/switch_llm`；强度
仅对模型配置明确声明支持的值开放。上下文信息只展示 OpenHands `ConversationInfo.stats` 与 LLM 已提供
的窗口容量，不得编造比例。原生 `CondensationRequest` 与 `Condensation` 事件在对话流以低干扰状态呈现，
且不由平台自行总结。最后一条消息的编辑/重跑继续只调用正式 `navigate` 与 `events`，前端改为
Codex/ChatGPT 风格的悬停编辑、无双边框自动增高输入区和会话内配置菜单。不得写入平台消息、事件、HEAD、
上下文或推理副本；不修改 OpenHands 或 FlowRun 语义。

### FR-27 Agent 工作台最新回复导航提示 — DONE

依赖：`FR-26`。

目标：在独立 Agent 工作台会话流中提供纯浏览器端的最新回复导航控件。Agent 正在生成时，控件显示低干扰的
动态三点提示；本轮结束后切换为向下箭头。两种状态点击均平滑定位到当前会话的最新内容，且用户上滚阅读历史
时不被每一个 WebSocket delta 强制拉回底部。该控件不得写入或重解释 OpenHands Conversation、事件、HEAD
或运行状态，也不改变 FlowRun 会话。

### FR-28 Agent 工作台原生分叉与手动压缩 — DONE

依赖：`FR-27`。

目标：在 Agent Workspace 的每个已完成回复下提供“从此处分叉会话”，使用固定 OpenHands 原生 fork API，
以用户选择的正式事件身份创建一个新的独立 Conversation 与最小 locator，并导航至它；在会话标题栏提供
手动“压缩上下文”，调用原生 condense，并继续从正式 Condensation 事件读取状态。Fork/condense 在会话
运行中必须 fail closed；分叉命令与绑定必须可幂等、可审计，且不复制消息、事件、HEAD 或 Runtime。不得
修改 FlowRun 会话或模拟 OpenHands 分支/摘要能力。

### FR-29 Agent 工作台会话供应商冻结与模型简化 — DONE

依赖：`FR-28`。

目标：新建 Agent Conversation 时冻结其已显式选择的模型供应商；会话内模型切换只能使用该供应商的已启用
模型，后端不得接受或执行跨供应商的 `switch_llm`。模型选择器仅显示模型名称，不泄露供应商名称、OAuth
账户或其他配置标识。历史会话若缺少可审计的供应商绑定，不猜测回填或静默改写 OpenHands 状态，而是保留
读取与继续能力并禁用模型切换；用户可新建会话使用明确供应商。分叉会话继承源会话的冻结供应商。

### FR-30 Agent 工作台根事件分支读取修复 — DONE

依赖：`FR-29`。

目标：修复 OpenHands 正式事件树以 `parent_id = "__root__"` 结束时，被 FlowWeave 误判为“活动分支不完整”
并返回 409 的问题。该修复只把 `__root__` 识别为树的合法终止符，不按时间或文本重建分支、不重发已接收
的用户消息，也不屏蔽 OpenHands 已返回的真实模型错误。页面应能读取并渲染正式 ERROR 事件，而不是显示空白
会话与误导性的“处理中”提示。

### FR-31 Agent 工作台实时事件中继与最新回复导航修复 — DONE

依赖：`FR-30`。

目标：修复 Runtime Provider 事件中继每次仅转发一个 OpenHands WebSocket 帧便退出、导致状态帧抢占 token
delta 或完成消息，从而出现“发送下一条才看到上一条回复”的问题。中继必须在同一已授权连接中持续转发正式
OpenHands 事件，直到客户端断开或上游关闭；FlowWeave 仍只安全投影可见文本 delta 和完成通知，不持久化或
泄露原始推理。Agent 工作台的“跳到最新回复”控件仅在用户离开会话底部时显示；生成中显示动态提示，完成后
显示向下箭头，处于底部时不显示。不得修改 OpenHands 源码、模拟流式输出或改写 Conversation/Event/HEAD。

### FR-32 Agent 工作台失败可见性、延迟换模与上下文容量 — DONE

依赖：`FR-31`。

目标：保留并显示 OpenHands 正式 `ConversationErrorEvent` 的安全错误详情，避免上游模型调用失败后页面仅
显示用户消息；模型和思考强度选择在浏览器中保持为“下次发送生效”，不得因选择控件变化立即调用
`switch_llm`。下一条消息发出前才通过该会话创建时冻结的供应商调用正式 OpenHands `switch_llm`，随后创建
同一条正式 user event。上下文区域显示 OpenHands 持久累计 token 使用与已声明的窗口容量；只对固定模型
目录已明确声明的容量显示数值，其他模型保持“容量未返回”，不得伪造实时窗口占用百分比。

### FR-33 Agent 工作台实时过程投影与友好工具呈现 — DONE

依赖：`FR-32`。

目标：修复发送后 OpenHands 尚未切入执行态时，浏览器以短暂 `ready` 响应错误结束本轮渲染，导致正式事件只能
在刷新后才显示的问题。会话必须持续处于生成态，直到收到同一轮正式 assistant/error 终止事件；暂停路径仍以
原生 readiness 确认。实时通道除安全可见正文 delta 外，还要在浏览器内存中转发并合并 OpenHands 已安全投影的
Thought、Tool Action/Observation、Condensation 与错误事件，REST 事件继续是刷新恢复的唯一事实源。用户界面不
显示 `TerminalAction`、`FileEditorAction` 或原始 JSON，而是按正式事件语义显示简洁的分析、查看/编辑文件、运行
命令、浏览器操作、Skill/MCP 调用及完成状态；运行中展开、完成后折叠。不得保存前端临时事件、伪造思考内容、
传输供应商隐藏推理或修改 OpenHands 源码/FlowRun 契约。

### FR-34 Agent 工作台可靠排队发送 — DONE

依赖：`FR-33`。

目标：当用户在当前轮回复尚未完成时发送下一条消息，浏览器必须保留原始文本、附件与下次发送生效的模型选择，
显示为排队并在 OpenHands 原生会话可接收输入后按顺序投递；不能显示“Agent 正在处理”错误。即使浏览器的实时
状态与 Runtime 短暂不同、首次投递收到正式 `AGENT_CONVERSATION_BUSY`，也要转为本地排队并从 readiness 恢复，
而非丢弃输入或向用户报错。当前轮完成必须关联到本轮正式 user event，不能因历史已完成回复提前清空运行状态。
队列仅存在于当前浏览器会话；刷新前未投递项明确丢弃，不写入 FlowWeave 或 OpenHands。不得改写 OpenHands
并发输入约束、伪造已发送消息或修改 FlowRun。

### FR-35 Agent 工作台会话绑定与终端可靠性 — DONE

依赖：`FR-34`。

目标：会话流按 OpenHands 正式 `parent_id` 拓扑渲染，确保 user event 先于其所有后代 assistant/activity
呈现；最后一条 user 消息的编辑入口为气泡外独立图标。每个 Conversation 明确显示其当前生效的模型供应商，
新建会话在创建时显式选择供应商，不再写入或依赖 Workspace 全局默认配置；已有 Conversation 可以在下一次
发送时原生切换到任一已测试成功的供应商及其启用模型，成功后更新该会话的受审计绑定。模型/思考选择器只显示
当前有效值一次，不制造重复的空占位选项。修复 Agent Workspace 常驻 Runtime 终端被误按 Environment Setup
容器校验、导致 Runtime Provider 返回 422 的问题；终端必须使用同一受 owner/fence 校验的 `agent-runtime`
容器连接，不得把容器地址、Docker socket 或未校验的资源暴露给浏览器。不得修改 OpenHands 源码、持久化消息、
事件、HEAD 或另建按会话容器。

### FR-36 Agent 会话免确认默认值、自动压缩与单一动作按钮 — DONE

依赖：`FR-35`。

目标：顶层 Agent Conversation 创建时显式使用 OpenHands `NeverConfirm` 与
`LLMSummarizingCondenser`，避免 `pwd` 等工具动作因 FlowWeave 内部默认值进入不可见的确认等待；历史显式确认
配置仍可通过 OpenHands 原生批次确认完成处理。平台统一覆盖客户端或 Agent Profile 的确认选择，所有新保存流程
节点均持久化免确认；新建节点默认 LLM 摘要压缩，并迁移既有可变节点配置。不可变 Snapshot 与 Attempt 不回写。
Agent 工作台在模型尚未返回首个文本或工具进度时展示可计时等待状态，
并将发送、暂停、继续收敛为输入框右下角同一个状态按钮；不得扩大 Runtime 隔离边界或授予宿主机权限。

### FR-37 Agent 会话工作过程与最终回复分层呈现 — DONE

依赖：`FR-36`。

目标：顶层 Agent 工作台每轮固定按“用户消息 → 可折叠工作过程 → 最终回复或失败结果”呈现。安全投影的
流式文本、Thought、Tool Action/Observation、Condensation 与错误均属于工作过程；运行中保持展开并显示
实时耗时，正式 assistant Message 或错误到达后自动折叠并在其下方显示唯一终态。REST 与实时投影携带
OpenHands 正式事件 timestamp，使刷新后仍可按 user 到 assistant/error 的墙钟时间恢复耗时；缺失或非法时间
不猜测。不得持久化消息、事件或耗时，不得泄露隐藏推理、修改 OpenHands 源码或扩展 FlowRun/Runtime 边界。

验收：OpenHands 事件投影定向测试、Web lint/typecheck/build、Agent 工作台定向 Playwright、
`git diff --check`、Alembic head 与任务状态唯一性通过；本切片使用独立 Git commit。

### FR-38 Agent 会话 UTC 计时修正 — DONE

依赖：`FR-37`。

目标：按固定 OpenHands `1.42.0` 在 UTC Runtime 中生成的无时区 ISO-8601 Event timestamp 正确计算
运行中耗时和模型等待时间，避免浏览器按本地时区解释后叠加 UTC offset；显式携带 `Z` 或 offset 的正式
时间保持原语义。等待详情与工作过程摘要统一使用格式化时长。不得修改 OpenHands、事件原值、持久化或
Runtime 边界。另取证实际停滞会话的正式事件和受保护日志，区分前端计时错误与模型供应商不可达。

验收：Web lint/typecheck/build、非 UTC 浏览器时区下的 Agent 工作台定向 Playwright、部署后真实页面检查、
`git diff --check`、Alembic head 与任务状态唯一性通过；本切片使用独立 Git commit。

### FR-39 Agent 会话 Codex 式输入区与上下文进度 — DONE

依赖：`FR-38`。

目标：将顶层 Agent 工作台输入区收口为紧凑的 Codex 式圆角 composer；会话供应商、模型和推理强度使用同一
轻量浮层，且所有选择继续只在下一条正式消息发送时生效。OpenHands stats 必须仅按当前 LLM `usage_id`
匹配正式 bucket，读取 `per_turn_token` 与 `context_window`，不得混入 condenser 或子任务用量。只有这两个
正数同时存在时，输入区才显示对应进度图标和紧凑 `k`/`m` 数值；读取中、缺失、非法或只有累计 token 的统计
一律不渲染上下文占位。不得估算 token、持久化浏览器状态、修改 OpenHands、Runtime、FlowRun 或 API 契约。

验收：Agent 工作台定向 Playwright 覆盖可用和缺失上下文、模型浮层与发送；Web lint/typecheck/build、
`git diff --check`、Alembic head 与任务状态唯一性通过；本切片使用独立 Git commit。

### FR-40 Agent 会话 Codex OAuth 流式切换与 IME 发送保护 — DONE

依赖：`FR-39`。

目标：所有顶层 Agent Conversation 从首个供应商开始即通过 OpenHands 正式 `LLM.stream` 启用 token callback，
使 Event Service 在创建时绑定流式回调，后续原生 `switch_llm` 到 Codex OAuth 等只接受流式请求的供应商时
不会因缺少 callback 被降级为非流式；不得将 FlowWeave 托管的 OAuth 凭据复制到 OpenHands 自有凭据存储或
修改 OpenHands。Agent 工作台发送框在中文等 IME 组合输入期间必须忽略 Enter，只允许组合完成后的独立
Enter 发送；Shift+Enter 仍换行。

验收：OpenHands 适配器定向测试覆盖初始 LLM 与 Codex OAuth 切换的正式 stream 配置；Agent 工作台定向
Playwright 覆盖 IME 确认候选不发送和后续独立 Enter 正常发送；Web lint/typecheck/build、平台定向测试、
部署后真实配置与健康检查、`git diff --check`、Alembic head及任务状态唯一性通过；本切片使用独立 Git commit。

### FR-41 Agent 会话消息复制与选区隔离 — DONE

依赖：`FR-40`。

目标：在顶层 Agent Workspace 的用户消息气泡旁增加快速复制按钮；浏览器原生复制时，如选区从该用户消息
开始却意外跨入后续工作过程或回复，剪贴板内容必须收敛为该用户消息正文。不得改变正式 OpenHands event、
回复内容、持久化、Runtime 或 FlowRun 边界；不影响助手回复、代码块和工作过程的正常浏览器复制。

验收：Agent 工作台定向 Playwright 覆盖快速复制、选区跨越时的剪贴板隔离与普通回复复制不受影响；Web
lint/typecheck/build、`git diff --check`、Alembic head 与任务状态唯一性通过；本切片使用独立 Git commit。

### FR-42 Agent 会话正式终态、过程输出与供应商一致性 — DONE

依赖：`FR-41`。

目标：按固定 OpenHands `1.42.0` 正式契约同时识别 assistant `MessageEvent` 与
`FinishAction.message` 两种 Agent 最终回复；实时流在正式 Finish 生命周期到达后结束当前轮，刷新后仍从
同一正式事件恢复唯一最终回复。工具 `ActionEvent.thought` 中的安全可见模型文本必须进入工作过程，
`TaskTrackerAction/Observation` 按正式 `command=view/plan` 显示具体“任务跟踪”动作，其他工具不得退化为
无法识别的泛化文案。由于 OpenHands 正式 `switch_llm` 不持久化替换 LLM，每次发送正式 user event 前必须
按 Conversation binding 重新应用当前供应商/模型；失败时阻止发送并明确报错，不得让 Runtime reload 后
静默回退到创建会话时的旧供应商。通过 OpenHands 正式 LLM 重试与超时字段缩短额度耗尽、网关不可达等
失败形成正式终态的等待时间。不得展示隐藏 reasoning、修改 OpenHands、持久化消息/事件或新增数据库字段。

验收：固定 OpenHands `FinishAction`、response dispatch 与 `switch_llm` 源码取证；OpenHands 适配器和
Agent Workspace 定向 pytest；Agent 工作台定向 Playwright 覆盖过程 commentary、任务跟踪名称、
Finish 最终回复与完成态；定向测试覆盖正式 LLM 重试配置；Web lint/typecheck/production build、部署后真实
会话探针、`git diff --check`、Alembic head 与任务状态唯一性通过；本切片使用独立 Git commit。

### FR-43 历史会话流式模型切换迁移 — DONE

依赖：`FR-42`。

目标：修复创建时未绑定 token callback 的历史 Agent Conversation 在切换 Codex OAuth 等强制流式模型后
仍产生 `Stream must be set to true` 的问题。Conversation binding 必须记录创建时是否具备正式流式回调；
历史值不得猜测为可用。历史会话下一次发送前，平台使用 OpenHands 正式 `switch_llm` 设置目标 LLM，再以
当前正式 HEAD 原生 fork 完整活动事件分支，使新 Event Service 从 `stream=true` Agent 绑定 token callback；
Web 自动切换到新 binding URL 后只发送一次原用户消息。服务端必须拒绝绕过迁移直接写入历史 binding，
迁移失败不得向源会话追加 user event，不得复制消息到 FlowWeave、修改 OpenHands 或按错误文本猜测能力。

验收：新增迁移 upgrade/downgrade；Agent Workspace/OpenHands 定向测试覆盖历史标记、正式 switch→fork 顺序、
事件/HEAD/provider identity 与失败不发送；Agent 工作台 Playwright 覆盖发送时自动迁移、URL 切换和消息只发
一次；平台 Ruff/Pyright/pytest、Web lint/typecheck/build、真实 Maven 会话迁移探针、Compose 重建部署、
`git diff --check`、Alembic head 与任务状态唯一性通过；本切片使用独立 Git commit。

### FR-44 Agent Workspace 持久化项目根目录 — DONE

依赖：`FR-43`。

目标：将独立 Agent Workspace 的项目根目录明确为唯一持久化的用户项目边界。新建会话通过 OpenHands
正式 `agent_context.system_message_suffix` 告知 Agent：所有应保留的代码、配置、文档和用户产物必须写入
`/runtime/workspace/project` 或其自行创建的需求/功能子目录；不得向用户暴露宿主机或 Docker 挂载细节。
Agent 工作台共享终端在本地和 Runtime Provider 远程控制器两条路径中均以该目录作为初始工作目录；用户仍可在
项目根内创建任意目录或自行切换目录。不得把这一产品约束伪装成 OpenHands 私有协议、限制用户正常终端操作，
或将 HOME/凭据卷作为项目文件位置。

验收：Agent Workspace 创建请求、终端本地执行和 Runtime Provider 远程终端的定向测试覆盖固定项目根目录；
受影响 Python 格式/类型检查、`git diff --check`、Alembic head 与任务状态唯一性通过；本切片使用独立 Git commit。

### FR-45 Agent 会话模型选择持久化与浮层关闭 — DONE

依赖：`FR-44`。

目标：Agent 工作台输入区选择会话供应商、模型或推理强度时立即调用独立配置 API，在 OpenHands 正式
`switch_llm` 成功后把完整期望配置持久化到 Conversation binding；刷新从 binding 恢复，不再等待下一条消息
发送才保存。由于固定 OpenHands `1.42.0` 不持久化替换 LLM，每次发送前仍重新应用已保存配置，但消息请求
不再携带或改变模型选择。历史非流式 binding 先保存选择，并在原生流式 fork 时应用。模型浮层点击外部区域
自动关闭，且不阻止被点击的原页面控件继续响应。

验收：新增迁移 upgrade/downgrade；Agent Workspace 定向测试覆盖创建、选择即持久化、发送前重应用和原生
fork 继承；Agent 工作台定向 Playwright 覆盖选择后刷新恢复、消息不再承载模型字段、打开浮层、点击外部关闭
和重新打开后正常选择；平台 Ruff/Pyright/定向 pytest、Web lint/typecheck/build、`git diff --check`、
Alembic head 与任务状态唯一性通过；本切片使用独立 Git commit。

### FR-46 Agent Workspace 终端贴底与滚轮滚屏修复 — DONE

依赖：`FR-45`。

目标：修复 Agent Workspace 共享终端的两个独立浏览器交互问题。终端抽屉尺寸变化后必须重新计算 xterm
行列数，使可见 viewport 始终填满终端容器，连续回车或持续输出到达末行时光标贴近终端底部，不保留由过期
fit 尺寸产生的大块空白。鼠标滚轮必须只滚动终端 scrollback，不得在没有可滚动历史或已位于边界时把 wheel
事件转换成 shell 上下方向键并切换命令历史；终端键盘方向键的原生行为保持不变。不得修改 OpenHands、PTY、
Runtime Provider 权限、Workspace 持久化或 FlowRun 语义。

验收：Agent 工作台定向 Playwright 覆盖抽屉打开与尺寸变化后的终端贴底、滚轮只改变 scrollback 且不向
WebSocket 写入方向键序列；Web lint/typecheck/build、相关终端单元或组件测试、`git diff --check`、Alembic
head 与任务状态唯一性通过；本切片使用独立 Git commit。

### FR-47 Agent 会话模型摘要显示思考程度 — DONE

依赖：`FR-46`。

目标：Agent 工作台输入区右下角的模型摘要同时显示当前模型与思考程度，并将已知思考程度显示为紧凑中文
标签。长模型名或窄视口下模型名称可以省略，但思考程度必须保持可见；模型配置浮层、选择即持久化和发送行为
保持不变。

验收：Agent 工作台定向 Playwright 覆盖模型摘要初始值、选择后立即更新和刷新恢复；Web
lint/typecheck/build、桌面与窄视口浏览器检查、`git diff --check`、Alembic head 与任务状态唯一性通过；
本切片使用独立 Git commit。

### FR-48 Agent Workspace tmux 滚屏与终端底部布局修复 — DONE

依赖：`FR-46`。

目标：修复持久 tmux 终端的鼠标滚轮交互和抽屉底部布局。滚轮应进入 tmux 原生复制模式滚动终端历史，
不得被 shell 解释为方向键或切换命令历史；终端宿主按边框盒计算高度，连续输出和回车到达末行时最后一行
保持完整可见。不得修改 OpenHands、PTY、Runtime Provider 权限、Workspace 持久化或 FlowRun 语义。

验收：Agent 工作台定向 Playwright 覆盖终端宿主无垂直溢出、底部行可见和滚轮事件不产生 shell 输入；
持久 tmux 脚本定向测试；Web lint/typecheck/build、受影响 Python 语法检查、`git diff --check`、Alembic
head 与任务状态唯一性通过；本切片使用独立 Git commit。

### FR-49 Agent 会话正式 Action commentary 与最终回复定位修复 — DONE

依赖：`FR-48`。

目标：修复平台把固定 OpenHands 1.42.0 的 `ActionEvent.thought` 错误地从嵌套 `action` 读取，导致真实工具
调用 commentary 在正式事件到达时消失的问题。REST 与实时安全投影必须读取事件顶层正式 `thought` 和
`summary`，继续屏蔽 `reasoning_content`、`thinking_blocks` 与 `responses_reasoning_item`；普通 Tool Action
的正式 commentary 接替浏览器流式 delta，`FinishAction` 同一事件的顶层 thought 与 `action.message` 分别
进入工作过程和唯一最终回复。工具标题优先使用正式 summary，工具类型作为辅助状态。长最终回复完成时视口
定位到回复开头，“跳转到最新”控件不得因自身布局造成假未到底状态。不得修改 OpenHands、持久化消息或事件，
不新增数据库字段或 FlowRun/Runtime 协议。

验收：固定 OpenHands `ActionEvent` 源码取证；平台事件投影定向 pytest；Web lint/typecheck/production build；
Agent 工作台定向 Playwright 覆盖真实 Tool Action 顶层 commentary、Finish thought/final 分层、长回复开头定位
和真实尾部判断；API/Web 无缓存重建部署与真实历史会话复验；`git diff --check`、Alembic head 和任务状态
唯一性通过；本切片使用独立 Git commit。

### FR-50 Agent Runtime exhausted recovery task 自愈 — DONE

依赖：`FR-49`。

目标：修复 Agent Workspace Runtime 的 Docker 后端故障耗尽 20 次重试后，`DEAD` provision/recovery task
永久阻塞、导致历史 Conversation 的 events/context 持续返回 503 的问题。仅当当前 generation 的受管资源
同时满足 `desired_state=RUNNING`、`observed_state=READY` 且已有后端资源 ID 时，才视为可写活动 Runtime；
残留的 `CREATING/ERROR` 资源不得抑制恢复。启动恢复和 Worker 周期维护均需识别最新的 `DEAD` provision
task，将其重置为 `RETRY` 并清零尝试计数，且不能被已成功的旧 provision task 遮蔽。不得修改 Conversation、
事件、FlowRun 或 Runtime 持久化协议，不新增迁移。

验收：Agent Workspace 定向 pytest 覆盖残留不健康资源和旧 task 遮蔽；受影响 Python `py_compile`、
`git diff --check`、Alembic head 与任务状态唯一性通过；本切片使用独立 Git commit。

### FR-51 Agent 会话工具操作详情与正式结果关联 — DONE

依赖：`FR-50`。

目标：将 Agent 工作过程中的工具事件从笼统的“文件操作已完成/命令已执行”改为可核对的具体操作。
平台安全投影补齐固定 OpenHands 正式 `action_id`、`tool_call_id` 与 `tool_name`，前端只按这些身份把
Action 与 Observation 合并为一条工具记录，不按相邻顺序或文本猜测。折叠标题直接说明操作、对象与状态，
例如“已读取 工作区/src/a.ts”“已编辑 工作区/src/b.ts”“已运行 git status”；每条记录附带默认折叠的
详情，Shell 显示原命令、退出码和安全投影输出，File Editor 显示命令、路径、行范围或变更片段，其他工具
显示脱敏后的正式输入与结果。工作过程整体的运行时展开、完成后折叠语义保持不变；不得展示隐藏 reasoning、
Secret、未经安全投影的原始事件或宿主机实现信息，不修改 OpenHands、数据库或事件持久化协议。

验收：平台投影定向 pytest 覆盖 REST/实时一致的正式关联字段及敏感字段剔除；Agent 工作台定向 Playwright
覆盖 Action/Observation 正式合并、明确文件/命令标题、工具详情默认折叠及展开后的原始操作与结果；Web
lint/typecheck/production build、API/Web 重建部署、真实历史会话复验、`git diff --check`、Alembic head 与
任务状态唯一性通过；本切片使用独立 Git commit。

### FR-52 Agent Workspace 工作目录模型与安全 API — DONE

依赖：`FR-51`。

目标：在默认 Agent Workspace 的持久项目根 `/runtime/workspace/project` 下建立一等“工作目录”上下文。
一个工作目录可选择一个或多个项目根子目录；单目录版本的 OpenHands 工作目录为该子目录，多目录版本的
OpenHands 工作目录为共同项目根，所选路径只作为产品分组与导航范围，不伪装成 OpenHands 多 Workspace 或
安全隔离。根工作区保持隐式上下文，不创建默认项目记录。新增不可变版本和路径明细，工作目录修改时追加
版本，使后续 Conversation 能冻结原版本。公开 CRUD API 只接受相对普通目录，拒绝绝对路径、`..`、反斜杠、
符号链接、非目录、重复路径和父子路径同时选择；归档保留版本供历史引用。不得创建 Conversation、调用模型、
修改 OpenHands 或 FlowRun。

验收：新增 migration upgrade/downgrade；Agent Workspace 定向测试覆盖根上下文、单/多目录、版本追加、
归档与路径拒绝；平台 Ruff/Pyright/定向 pytest、OpenAPI、`git diff --check`、Alembic head 与任务状态唯一性
通过；本切片使用独立 Git commit。

### FR-53 Agent 会话首条消息原子创建 — DONE

依赖：`FR-52`。

目标：新建会话仅在浏览器内形成绑定根工作区或工作目录版本的草稿；首条消息时通过幂等 bootstrap 命令创建
OpenHands Conversation、投递唯一正式 user event 并激活 binding。发送前不写数据库、不出现在列表、不产生
稳定会话 URL；明确失败清理隐藏空会话，不确定投递按正式事件身份对账且不得重发。Conversation 冻结工作目录
版本及最终 working directory，根会话的版本引用保持 NULL。

### FR-54 Agent 会话一次性标题元数据任务 — DONE

依赖：`FR-53`。

目标：首条正式 user event 被接受后启动一次性标题元数据任务；使用独立供应商调用，只更新展示标题和生成
状态，不向 OpenHands Conversation 写事件或污染上下文。手动双击改名以 CAS 阻止延迟自动标题覆盖，失败时
使用首句规范化标题，不生成带序号的未命名会话。

### FR-55 Agent 工作台工作目录分组与内存草稿 — DONE

依赖：`FR-54`。

目标：左侧顶层“新建会话”绑定根工作区并与所有工作目录平级；每个工作目录提供独立新建入口并在其下展示
已激活会话。所有新建入口只打开浏览器内草稿，发送前左侧无临时会话项、无持久化；首条消息 bootstrap 成功
后才插入标题生成中的正式会话并导航。刷新或离开未发送草稿时直接丢弃。

### FR-56 Agent Workspace 右侧工作区与文件/IDE 信息 — DONE

依赖：`FR-55`。

目标：实现默认收缩的右侧工作区摘要及概览、文件、终端多 Tab；展示当前根/工作目录范围、各 Git 仓库、
会话输入附件和 IDEA/Gateway 连接信息。文件第一版只读并按授权范围列树、预览和下载；终端复用现有 Runtime，
以 Conversation 冻结 working directory 启动。标题栏移除编辑/缩放按钮，保留双击标题修改。

### FR-57 工作目录与懒创建会话完整门禁 — DONE

依赖：`FR-52`–`FR-56`。

目标：集中完成迁移矩阵、静态检查、平台/Web 测试、OpenAPI、Compose 安全、真实 Runtime/OpenHands、根与
单/多目录会话、草稿刷新丢弃、首条消息幂等、标题隔离、文件/终端/IDE 和部署后 E2E；确认多目录只表达产品
范围而非权限隔离，既有根工作区 Conversation 保持可读写且不猜测迁移。

完成：迁移矩阵、Compose 安全、Ruff、Pyright、Web lint/typecheck/build、OpenAPI、跨模块 façade 门禁和
Agent Workspace 定向 Playwright 已通过；Runtime 镜像恢复、会话恢复期间的工作区读取及右侧栏交互问题已
修复并部署。用户完成部署后验收并明确确认本切片标记为 `DONE`。

### FR-58 新会话完整能力与显式新增工作区 — DONE

依赖：`FR-57`。

目标：延迟创建只影响 Conversation 持久化时机，发送首条消息前的页面、模型供应商、模型、推理强度、
附件、工作区摘要、文件和独立终端能力必须与正式会话一致，且界面不强调“草稿”概念。首条消息通过既有
幂等 bootstrap 原子冻结当前工作目录、模型配置和附件，成功后才创建列表项和稳定 URL，并将发送前打开的
工具状态迁移到正式 binding。左侧工作区分组提供明确的“新增工作区”按钮，复用既有工作目录创建契约，
允许从 `/runtime/workspace/project` 下选择一个或多个合法子目录并创建可新建会话的工作区；不得因新增
工作区、会话、文件或终端启动第二个 Agent Runtime 容器。同步收口 Codex 式会话列表、标题双击编辑、默认
环境摘要、可调宽度工具区、单文件页签、多独立终端、目录树和显式关闭终端生命周期的产品回归。

验收：实现完成后集中执行平台全量测试、Ruff/Pyright、Web lint/typecheck/production build、OpenAPI、
PostgreSQL 迁移矩阵、Compose 安全、固定 OpenHands contract/smoke、Agent Workspace 定向 Playwright、
部署后真实新增工作区与首条消息、附件、文件树、多终端隔离/关闭及单 Runtime 容器检查；最后核对唯一
Alembic head、任务状态和 `git diff --check`。本切片使用独立 Git commit。

完成：新会话在首条消息前已具备正式会话同款的模型、推理强度、附件、环境摘要、文件和多终端能力；
显式新增工作区复用服务端目录校验并保持单一 Agent Runtime。工具页签状态在 bootstrap 后迁移到正式
binding，终端显式关闭会调用服务端销毁接口；会话列表固定为紧凑两行。平台全量、迁移、OpenAPI、
Compose、固定 OpenHands contract/smoke、Web 静态构建和 3 项部署后 Agent E2E 均已通过。

### FR-59 Agent Workspace 终端空间与宽屏重排修复 — DONE

依赖：`FR-58`。

目标：增大右侧工具区终端的有效显示面积，使终端宿主始终占满页签内容区剩余高度，并以更清晰的字号、
行高、内边距和连接状态呈现。修复工具区连续拖宽至上限时 xterm、FitAddon、WebSocket PTY 与持久 tmux
窗口尺寸不同步导致的右侧重复竖线/点阵残影；宽度变化必须在布局稳定后合并重排，前后端只接受当前有效
行列数，隐藏页签重新显示时再次同步。不得重建 Agent Runtime、共享终端实例、修改 OpenHands 或改变
终端关闭/最小化生命周期。

验收：Agent 工作台定向 Playwright 覆盖终端占满可用高度、最小/默认/最大宽度重排、xterm screen/viewport
边界一致、列数随宽度增长且无横向残影或溢出；Web lint/typecheck/production build、相关平台终端测试、
真实 Runtime/tmux 尺寸同步与单容器检查、`git diff --check`、Alembic head 和任务状态唯一性通过。本切片
与 FR-58 后续审计修复一并形成独立 Git commit，排除用户已有 README 和项目总览文档改动。

完成：右侧终端使用完整工具主体高度，字号、行高、内边距和连接状态样式同步优化；拖动宽度时由
FitAddon 在布局稳定后更新 xterm，并合并向 PTY 发送最终行列数。持久 tmux 不再被 `resize-window` 切换为
`manual`，而以 `window-size latest` 跟随当前客户端，消除宽屏后的竖线和点阵空白。正式会话工具区仅传
binding，未发送会话仅传工作目录，历史工作目录会话可正常打开文件和终端。真实部署在 1280×720 视口下
将抽屉从 300px 拖至 580px 后，终端宿主高 569px、screen 宽 515px，screen/viewport 无水平溢出；tmux
client/window 均为 `66×25`、模式为 `latest`，Agent Runtime 容器数量保持 1。

### FR-60 Agent 会话实时反馈、重思考与终端关闭交互收口 — DONE

依赖：`FR-59`。

目标：修复 Agent 工作台发送首条流式正文前即丢失“正在思考”反馈、计时错误显示为 0 秒，以及高频
WebSocket delta 逐帧同步 React state 导致的可见流式卡顿。浏览器必须从正式请求提交起连续展示可计时的
等待/工作过程，并以动画帧合并安全可见 delta；同一轮收到正式 assistant、FinishAction 或 ERROR 后按其
正式 event identity 收束临时运行状态，不再把已完成的分析保留为“分析中”。最后一条用户消息编辑并重新
思考时，页面只按正式 `parent_id` 拓扑裁剪该 user event 的活动后代和临时投影，保留更早轮次，等待新的
active branch 回填；不得全会话刷新、残留旧回复或按文本/时序猜测分支。终端关闭确认改为符合工作台样式的
应用内无障碍对话框，明确确认后才关闭并停止运行命令，取消不改变终端。不得修改 OpenHands、事件持久化、
Conversation HEAD、工作区或 Runtime 容器边界。

验收：补充 Agent 工作台定向 Playwright，覆盖请求提交即显示动态等待、连续 delta 可见追加、正式终态结束
过程、编辑重思考只移除目标后代、关闭终端的应用内确认/取消/确认关闭；集中运行 Web lint/typecheck/
production build、相关平台 OpenHands 投影测试、Ruff/Pyright、`git diff --check`、Alembic head 和任务状态
唯一性。完成后独立 Git commit，排除用户已有 README 与项目总览文档改动。

完成：前端在正式消息请求提交的同一渲染周期插入浏览器内的临时 user event 并启动“正在思考”计时，
不会因标题异步更新而重置当前轮。安全可见 delta 使用 `requestAnimationFrame` 批量追加；正式 commentary、
assistant、FinishAction 或 ERROR 到达后清除临时文本，并将已完成 Thought 显示为“分析 / 已完成”。重思考按
正式 `parent_id` 递归隐藏被编辑 user event 及其活动后代，再以新 user event 局部替换，较早轮次不刷新。
终端关闭改为可取消、支持 Escape 的工作台内确认对话框，确认后才调用关闭 API。Web lint/typecheck/production
build、源码 Vite 上 3 个相关 Playwright 场景、Ruff/Pyright 和 Agent Workspace/OpenHands 定向 pytest
（103 passed）通过；全量平台 pytest 仍有 23 个未改动的 API/Environment/Sandbox 既有失败项，未将其伪记为
通过。唯一 Alembic head 为 `0068_agent_title_metadata`，`git diff --check` 通过。

### FR-61 Agent 会话用户消息刻度导航 — DONE

依赖：`FR-60`。

目标：在 Agent 会话内容区增加仅针对正式 user MessageEvent 的左侧刻度导航。刻度必须按各用户消息在
滚动内容中的实际位置分布，当前阅读位置清晰高亮；悬停或键盘聚焦显示经规范化、截断的消息摘要，点击后在
会话内容容器内平滑定位到对应消息。锚点仅使用 OpenHands 正式 user event `id`，不按文本、时序或虚构
位置猜测，不持久化阅读位置，不修改 Conversation/Event/HEAD、OpenHands、Runtime 或工作区边界。窄屏隐藏
该辅助导航，避免覆盖消息内容。

验收：补充 Agent 工作台定向 Playwright，覆盖多个用户消息的刻度数量、正式 event id 锚点、摘要、当前态与
点击定位；集中运行 Web lint/typecheck/production build、Alembic head、任务状态唯一性与 `git diff --check`。
本切片使用独立 Git commit，排除用户已有 README 与项目总览文档改动。

完成：会话内容区在宽屏显示仅对应正式 user MessageEvent 的左侧刻度；每个刻度以事件 `id` 绑定用户消息，
由 ResizeObserver、MutationObserver 和滚动事件按真实内容高度重算位置及当前阅读项。悬停或键盘聚焦可查看
规范化、截断的消息摘要，点击在自身滚动容器内平滑定位；窄屏不显示导航。未新增接口、持久化数据或
OpenHands 会话状态。

### FR-62 Agent 会话标题栏重复工作区入口移除 — DONE

依赖：`FR-61`。

目标：移除 Agent 会话标题栏中与右侧工作区摘要重复的“打开/关闭工作区工具”按钮，避免同一侧边栏
出现两个入口。保留右侧“环境信息”摘要本身的展开入口，以及已打开工具区内的关闭入口；不得改变
工作区、文件、终端、会话或 Runtime 行为。

验收：补充 Agent 工作台定向 Playwright，确认标题栏不再含工作区工具按钮、环境信息摘要入口仍可见；
集中运行 Web lint/typecheck/production build、Alembic head、任务状态唯一性与 `git diff --check`。
本切片使用独立 Git commit，排除用户已有 README 与项目总览文档改动。

完成：标题栏仅保留正式会话可用的删除入口，不再提供与右侧栏重复的工作区工具开关。右侧“环境信息”
摘要仍保留展开入口，打开后的工具区仍保留关闭入口；不改变文件、终端或会话生命周期。

### FR-63 Agent Runtime 事件中继清理与控制面故障隔离 — DONE

依赖：`FR-62`。

目标：修复 Agent Workspace 浏览器会话断开、页面刷新或重新部署后，API 未能取消 Runtime Provider 内
`docker exec` 事件中继，持续累积子进程与线程并耗尽 Provider PID 配额的问题。WebSocket 路由必须在
客户端断开时主动关闭上游异步事件迭代器，使 Provider 可靠终止对应 relay；同一条连接不得残留
孤儿 relay。Sandbox reconcile 遇到 Docker 控制面暂不可用等暂态验证错误时，只记录可诊断降级并保留
当前受管 Runtime，不得把它误判为物理丢失、删除容器或切换为 `RECONNECTING`。真正确认资源不存在的
路径仍按既有 fenced recovery 执行。不得修改 OpenHands、Conversation/Event 持久化、Workspace 外置
存储或 Runtime 容器隔离边界。

验收：新增 Provider relay 取消、Agent Workspace WebSocket 断开和暂态 reconcile 故障定向测试；平台
Ruff/Pyright、相关 pytest、Web lint/typecheck/build、`git diff --check`、Alembic head 和任务状态唯一性
通过；在实际 Compose 中验证 Provider PID 不会随重复连接累积，重新部署后 Runtime 收敛回可写状态。本
切片使用独立 Git commit，排除已有附件功能的未提交改动。

完成：Agent Workspace 与 FlowRun Conversation WebSocket 现在并行监听 Runtime 上游事件和浏览器
断连；空闲断连时取消 pending 读取并显式关闭异步生成器，Runtime Provider 随即终止对应
`docker exec` relay。Sandbox reconcile 仅在确认 `RUNTIME_LOST` 或资源冲突时触发 Agent Runtime
replacement；Docker 控制面暂时不可用只写入可诊断错误与退避，保留受管资源的 `RUNNING` 意图和
既有活动 Runtime。新增 relay 终止、空闲 WebSocket 断连和控制面 503 隔离回归。

### FR-64 Agent 会话刷新恢复与连续过程反馈 — DONE

依赖：`FR-63`。

目标：Agent 工作台在浏览器刷新、重连或初始 REST 回填时，必须通过 OpenHands 正式 input-readiness
和正式事件树恢复尚未终止的当前轮，持续显示动态“正在思考”或具体工具执行状态与墙钟耗时；不能把仍在
运行的过程错误呈现为静态“耗时 0 秒”。安全可见 delta 和过程事件使用动画帧批量合并，流式阶段不重复
解析整段 Markdown，避免高频输出卡顿。收到本轮正式 assistant、FinishAction 或 ERROR 后，过程区域必须可靠
自动折叠，最终回复或失败结果单独显示。不得持久化浏览器运行状态、伪造 Agent 思考、修改 OpenHands、
Runtime 或 FlowRun 契约。

完成：刷新后的当前轮仅在 OpenHands 正式 `input-readiness` 返回不可接收输入、且正式事件树存在未终止 user
event 时恢复为运行中；过程摘要按正式 Action 语义显示思考、后台命令、文件、浏览器、MCP、Skill 或任务状态。
流式正文和过程事件均在动画帧合并，正文在终态前以轻量文本呈现；正式 assistant、FinishAction 或 ERROR
到达后过程卡片受控关闭，最终内容独立呈现。未新增平台会话状态或 OpenHands 旁路。

### FR-65 Agent 会话原生动态能力加载 — DONE

依赖：`FR-64`。

目标：为每个新建 Agent 会话在创建时通过正式 `AgentContext.registered_marketplaces` 注册会话专属、只读的
FlowWeave Marketplace，并维持现有创建时的显式能力加载。会话设置可在空闲时追加已发布的 Skill、MCP 或
Plugin；FlowWeave 必须将固定版本/digest 物化为原生 Marketplace Plugin，再调用固定 OpenHands 1.42.0 的
`POST /api/conversations/{conversation_id}/load_plugin`。Skill 的 `$` trigger、Plugin 的 `/plugin:command` 与
MCP runtime tools 必须由 OpenHands 原生 Loader 生效；Runtime 拒绝时不得写入会话能力引用。历史会话如果创建时
没有该 Marketplace，不得伪造已加载状态，应清晰提示上游正式 API 无法原地补注册。不得修改 OpenHands 源码、
直接修改 OpenHands persisted state，或使用 prompt/私有执行器模拟能力。

验收：新增动态 Marketplace/原生 `load_plugin` 定向测试，受影响 Python Ruff/Pyright、Web
lint/typecheck/build、固定 OpenHands contract（含 load_plugin route）、`git diff --check` 与任务状态唯一性；
完成后以 Compose 部署并在新建会话上真实验证动态添加能力和 `$`/`/` 候选。单独提交本切片，排除无关改动。

完成：每条新 Agent Conversation 创建前均物化并注册独立的空 Marketplace，后续追加的已发布 Skill、MCP
或 Plugin 都以固定版本/digest 进入该 Marketplace，并只在 OpenHands 正式 `load_plugin` 成功后写入会话
能力引用。Skill wrapper 明确声明 `$<capability_key>` trigger；Composer 按当前会话已加载能力提供 `$`
Skill、`/plugin:command` 和 MCP 入口候选。创建时没有注册 Marketplace 的旧会话保持可读写，但追加能力返回
明确的上游限制错误，不伪造已加载状态。

### FR-66 历史会话能力入口与迁移指引 — DONE

依赖：`FR-65`。

目标：消除历史会话在 Composer 输入 `$` 或 `/` 时无候选、无解释的静默失败。当前会话尚未加载任何
Skill、Plugin 命令或 MCP 时，Composer 必须直接提供“管理能力”入口；对于固定 OpenHands `1.42.0`
因创建时没有 `registered_marketplaces` 而拒绝动态加载的历史会话，能力设置必须保留明确失败原因，并提供
创建一个带当前“新会话默认能力”的新会话入口，同时保持源会话和其原生事件历史不变。不得伪造旧会话能力已
加载、修改 OpenHands persisted state、修改 OpenHands 源码、复制会话事件或以提示词模拟能力。

验收：Web lint/typecheck/production build；源码 Vite 定向浏览器验证 `$`/`/` 空能力提示、管理入口和历史
Marketplace 拒绝后的新会话入口；`git diff --check`、任务状态唯一性通过。完成后独立 Git commit 并部署。

完成：当当前会话没有已加载的能力时，Composer 的 `$` 显示“当前会话还没有加载 Skill”，`/` 显示
“当前会话还没有加载命令或 MCP”，均可直接打开能力管理。历史会话加载能力被正式 OpenHands API 拒绝时，
弹窗说明创建时缺少原生能力市场，并提供“新建可使用能力的会话”；它使用当前新会话默认能力、保留源会话
及其事件历史，未伪造旧会话已加载状态。

### FR-67 当前会话能力增量注册与锁定 — DONE

依赖：`FR-66`。

目标：当前 Agent 会话在 Composer 输入 `$` 或 `/` 时，无论是否已有匹配候选，均保留“管理当前会话能力”
入口。能力管理器对已经通过固定 OpenHands 原生 `load_plugin` 注册的能力必须置灰、禁用且不可取消；用户只能
选择并注册新的已发布能力。新会话默认能力仍可自由调整，且只影响后续新会话。不得伪造 OpenHands 卸载、
删除已加载 Runtime 工具、修改 OpenHands persisted state 或修改 OpenHands 源码。

完成：Composer 的 `$` 和 `/` 候选面板始终提供管理入口；当前会话已注册项带有锁定视觉和“不能取消”说明，
禁用交互，新增项继续经原生 `load_plugin` 追加。全局默认配置保留可编辑语义。

### FR-68 Agent 工作台分栏独立滚动 — DONE

依赖：`FR-67`。

目标：一级 Agent 工作台在桌面浏览器中必须始终占用可用视口，不能再由页面根纵向滚动而将全局导航、会话标题
或右侧工作区标题滑出视野。左侧会话列表应独立滚动，同时底部“能力”入口固定；中间仅会话内容滚动，标题和
输入区保持固定；右侧环境摘要、文件树/预览与终端分别在自身区域滚动。不得修改 OpenHands、Conversation、
Runtime、工作区或 FlowRun 协议。

完成：Agent 路由使用视口高度的 flex 外壳，移除工作台的外层最小高度溢出；三栏全部在受限高度内布局。左侧
只让会话列表滚动并保留能力入口，中央只让 Conversation Surface 滚动，右侧摘要与工具内容维持其各自的
滚动容器；窄屏仍保留原有的堆叠式浏览行为。

### FR-69 Agent 首条消息不确定投递恢复 — DONE

依赖：`FR-68`。

目标：修复新会话首条消息在网络响应丢失或 Runtime 暂时不可用后，客户端为每次重试生成新的幂等键、导致
服务端无法继续按原生事件身份对账，页面停留在新会话且刷新后失去恢复入口的问题。首发与所有对账必须重用
同一个草稿 UUID；结果不确定时浏览器仅保留可恢复的草稿、模型和附件引用并自动有限次重试原命令。刷新后必须
恢复该上下文并继续安全对账；不得重新投递 user event、持久化平台消息或将未确认的 Conversation 伪装进列表。

完成：bootstrap API 现在显式接收并复用草稿 UUID 作为 `Idempotency-Key`。不确定结果被浏览器暂存为会话级
恢复记录，自动以同一 key 有限次执行原生身份对账；刷新后恢复该草稿并继续对账。成功后清理恢复记录并导航到
激活的会话；仍未确认时提供明确的安全重试提示，保证不会重复发送。服务端错误文案不再要求用户刷新页面。

### FR-70 Agent Workspace MCP 就绪状态与首发故障隔离 — DONE

依赖：`FR-69`。

目标：Agent Workspace 的能力管理必须在同一受管 OpenHands Runtime 中，以正式
`POST /api/mcp/test` 显示每个选中 MCP 的检测中、已连接或不可用状态；失败信息只说明超时、连接失败或未知，
不得返回 URL、Secret、原始异常或 MCP Tool 内容。保存新会话默认能力前必须复检所有选中 MCP，任何一个
不可用均拒绝保存，避免把已知坏配置冻结到下一条首发消息。检测不创建 Conversation、不写入消息、事件、HEAD
或 Runtime 私有状态；能力管理器应提供重新检测入口。

首条 bootstrap 若遇到已经明确可归类的 MCP 初始化故障，必须删除不可见预留并返回对应 MCP 可用性错误，不能
伪装成不确定投递或安全核对。真正网络响应丢失的原生 event identity 对账与 `FR-69` 的稳定草稿 UUID 语义保持
不变。不得修改 OpenHands 源码或用平台私有执行器模拟 MCP。

验收：新增 Agent Workspace MCP readiness/首条失败清理定向 pytest；Web lint/typecheck/production build
与定向 Playwright 覆盖检测中、已连接、失败提示、重新检测和阻止保存；固定 OpenHands MCP probe 契约、
`git diff --check`、Alembic head 与任务状态唯一性通过。完成后单独提交并部署 API、Worker（如受影响）和 Web。

完成：能力管理器对每个已选 MCP 自动显示“检测中 / 已连接 / 连接超时、连接失败或不可用”，并提供
“重新检测 MCP”。检测通过当前 Agent Workspace 的受管 OpenHands Runtime 正式 `POST /api/mcp/test`，不创建
Conversation 或写入消息/事件；保存默认能力或向当前会话追加能力前会重新检测，失败 MCP 不会被保存。
OpenHands 明确的 `MCPTimeoutError` 和连接错误在首条 bootstrap 中会释放不可见预留、返回对应 MCP 名称与安全
状态，保留真正不确定投递的原生 event identity 对账。API 与 Web 已重建部署，全部服务健康。

### FR-71 新会话斜杠能力入口可见性 — DONE

依赖：`FR-70`。

目标：新会话草稿尚未拥有 Conversation binding 时，输入 `/` 也必须打开能力候选面板。已经保存为新会话默认能力的
MCP 应直接列为候选；尚未加载 MCP 时，面板必须说明当前没有可用 MCP，并提供进入“能力”管理的入口，不能静默地
让 `/` 看似失效。该入口只管理默认能力，不创建 Conversation、不改变消息或 Runtime 状态。

验收：Web lint/typecheck/production build、定向浏览器用例覆盖新会话 `/` 的空态管理入口与已加载 MCP 候选，
以及 `git diff --check` 和任务状态唯一性检查。完成后单独提交并部署 Web。

完成：新会话草稿也把“管理能力”入口传递给斜杠候选组件，因此输入 `/` 始终显示候选面板。默认已加载的 MCP
继续直接列出；没有默认命令或 MCP 时，面板明确说明未加载并提供“管理”按钮，用于打开新会话默认能力管理，不会创建
Conversation 或触发 Runtime 写入。

### FR-72 Agent 工作区会话分组折叠 — DONE

依赖：`FR-71`。

目标：左侧 Agent 工作区的根工作区、活动工作目录和归档工作目录分组标题支持单击折叠与展开，只影响当前分组
下的会话列表。标题必须提供 `aria-expanded` 与明确的展开/收起名称；右侧“+”继续作为独立的新建会话入口，不能
因切换分组而触发创建或被隐藏。默认保持展开，不持久化浏览器状态，不修改 Conversation、OpenHands、Runtime、
工作区或 FlowRun 契约。

验收：Web ESLint/typecheck/production build；定向 Playwright 覆盖根工作区和普通工作目录的会话列表隐藏/恢复、
ARIA 状态及独立“+”入口；Alembic head、任务状态唯一性与 `git diff --check` 通过。本切片使用独立 Git commit。

### FR-73 Agent 工作区会话行紧凑样式回归修复 — DONE

依赖：`FR-72`。

目标：修复 FR-72 为会话列表加入折叠容器后，原先仅匹配分组直接子按钮的紧凑会话行样式失效问题。根工作区、
活动工作目录和归档工作目录中的会话行必须继续使用 38px 两行布局、截断标题和活动态样式；分组标题与独立“+”
入口不受影响。不得改变 Conversation、OpenHands、Runtime、工作区或 FlowRun 契约。

验收：Web ESLint/typecheck/production build；定向 Playwright 验证折叠容器内会话行保持 38px 紧凑高度，并保留
既有折叠/展开与独立“+”入口行为；Alembic head、任务状态唯一性与 `git diff --check` 通过。本切片使用独立 Git commit。

### FR-74 OpenHands 1.44.0 精确源码基线升级 — DONE

依赖：`FR-73`。

目标：把 FlowWeave 的 OpenHands 事实基线从四包 `1.42.0`、commit
`f09e03eac772290feeb51b7d7390ffaefeca1a09` 升级到用户已拉取并审计的四包 `1.44.0`、精确 commit
`9a24f6c8866f353042a57df0514ccc900e3a0691`（`v1.44.0-6-g9a24f6c88`）。冻结新的源码 archive digest、
四包依赖、Runtime build provenance、Tool catalog 与正式 HTTP/Event/Plugin/Task/Condenser 契约；历史已经发布的
Environment Runtime image 和 Snapshot 继续引用原 digest，不就地漂移。升级只修改 FlowWeave，不修改 OpenHands
源码，不以浮动 `main`、PyPI 最新版或私有 overlay 代替精确 source lock。

验收：源码锁下载与四包版本校验；Runtime 镜像无缓存构建、provenance、`contract_check.py` 和真实 smoke；
受影响平台 Ruff/Pyright/pytest、OpenAPI/架构契约、Compose 安全、Alembic head、任务状态唯一性与
`git diff --check`。确认现有 Conversation 原 ID reload、Plugin/MCP/Skill/Task/Condenser 和事件流契约在新镜像中
保持正式可用。本切片独立提交，提交后停止。

### FR-75 OpenHands 事件订阅隔离与远程结构化 Tool 收缩 — DONE

依赖：`FR-74`。

目标：利用 `1.44.0-6` 正式的按订阅者定向 delta 投递和远程结构化内置 Tool 解析，复核并删除 FlowWeave 中
已经重复的广播隔离、Tool spec 展平或文本兼容逻辑；保留 FlowWeave 授权代理、安全投影和正式事件身份关联。

### FR-76 OpenHands Profile、Secret、Condenser 与标题兼容收缩 — DONE

依赖：`FR-75`。

目标：利用正式 Profile 持久迁移/预检、read-at-use connection、Secret serializer 探测、订阅模型 condenser
dispatch 和远程标题生成修复，删除可由 OpenHands 生命周期接管的 FlowWeave 兼容分支；保留不可变供应商引用、
权限、用量、手动标题 CAS 和产品状态投影。

### FR-77 OpenHands Oracle、结构化 Task Outcome 与可选 ACP — DONE

依赖：`FR-76`。

目标：以 FlowWeave 冻结的模型 Profile、Tool Policy、预算和审计启用原生 `ask_oracle`，消费结构化 Task Outcome；
仅在产品明确选择 ACP Agent 时使用上游 `INSTALL_ACP_PROVIDERS` 构建参数，默认 Runtime 不安装或暴露未治理 Provider。

### FR-78 Agent 会话裸链接识别与安全跳转 — DONE

依赖：`FR-77`。

目标：在 Agent 工作台共享的消息 Markdown 渲染层启用 GFM 裸链接识别，使已发送的用户输入、Agent 回复与可见
过程文本中的 `https://…` 和 `www.…` 可以直接点击跳转。所有外部链接必须以安全的新标签页打开，并保留
`noopener`/`noreferrer` 隔离；代码块、图片渲染和流式 delta 的纯文本显示保持现有语义，避免在高频 token
期间反复解析 Markdown。不得修改 OpenHands、Conversation/Event、Runtime 或 FlowRun 契约。

验收：Web ESLint/typecheck/production build、定向浏览器验证用户输入和回复中的裸链接可点击、链接安全属性、
流式过程不触发 Markdown 重解析，以及 `git diff --check`、任务状态唯一性通过。完成后单独提交并部署 Web。

完成：共享消息渲染使用 `remark-gfm` 自动识别 `https://…` 与 `www.…`，用户输入、回复和可见过程文本
共用该路径；外部 HTTP(S)/邮件链接统一带 `target="_blank"` 与 `noopener noreferrer`。流式 delta 仍按纯文本
渲染，只有正式消息回填才解析 Markdown。补充了用户输入与 Agent 回复裸链接的浏览器回归，Web 已无缓存重建并
替换部署，未重启 API、Worker 或 Agent Runtime。

### FR-79 Agent 会话来源统一管理 — DONE

依赖：`FR-78`。

目标：将 Agent 工作台右侧环境摘要中的“本会话附件”改为“来源”，统一展示当前会话用户消息提供的文件、
图片及 HTTP(S) URL；URL 必须从用户输入中安全提取并提供受隔离的新标签页打开，文件/图片继续复用现有工作区
文件预览。去重后的来源须有明确类型，草稿附件与已发送来源不得混淆。不得持久化消息或来源副本，不修改
OpenHands、Runtime 或 FlowRun 契约。

验收：Web lint/typecheck/build、定向浏览器验证用户 URL、图片与文件来源的聚合、打开/预览入口以及
`git diff --check`、任务状态唯一性通过；独立提交本切片。

完成：右侧环境摘要的“本会话附件”已替换为“来源”。它仅从当前会话正式 user/human MessageEvent 聚合
HTTP(S) URL、文件与图片；同一 URL 或路径只出现一次。链接以隔离的新标签页打开，文件与图片继续打开既有
工作区预览。尚未发送的附件会明确标记为“待发送”，不会与已发送来源混淆；不保存平台来源副本。

### FR-80 Agent 会话终端选择与复制 — DONE

依赖：`FR-79`。

目标：修复 Agent 会话工作区终端在持久 tmux 开启鼠标上报时，拖拽选区会在松开鼠标后被 xterm 当作
PTY 鼠标输入清除的问题。普通左键拖拽必须始终创建并保留 xterm 选区，随后可用系统复制快捷键复制；
不向 PTY 发送该次选择手势。终端管理页、滚动、右键、显式 Shift 强制选择、键盘输入、tmux 和 Runtime
协议保持不变。

验收：Agent 工作台定向 Playwright 覆盖启用 xterm 鼠标上报后的普通拖拽选区、复制内容及无 PTY 鼠标
输入；Web lint/typecheck/production build、`git diff --check`、任务状态唯一性通过；独立提交本切片。

完成：持久 tmux 开启 xterm 鼠标上报时，终端捕获普通左键拖拽，以公开的 Buffer 与 selection API 建立
选区并拦截整段拖拽事件；松开鼠标后选区仍可由浏览器 `copy` 事件复制，PTY 不再收到这次鼠标按下、移动或
释放。终端管理页和现有滚轮/键盘语义未修改。

### FR-81 Agent 会话当前轮末尾动态运行提示 — DONE

依赖：`FR-80`。

目标：Agent 工作台只要当前轮仍由 OpenHands 正式 readiness 与事件状态判定为运行中，就必须在当前轮可见内容
末尾持续显示低干扰动态状态，避免已完成工具记录与后续模型思考之间的空白被误认为页面卡住。没有未完成工具时
显示“正在思考”；正式工具 Action 尚无按 `action_id` / `tool_call_id` 关联的 Observation 时显示对应的后台执行
状态；收到安全可见流式正文时显示“正在生成回复”。提示随当前轮正式 assistant、FinishAction 或 ERROR 终态
立即消失，不持久化或伪造思考内容，不修改 OpenHands、Conversation/Event、Runtime 或 FlowRun 契约。

验收：Web ESLint/typecheck/production build；定向 Playwright 覆盖工具完成后仍显示当前轮末尾动态“正在思考”、
未完成后台命令与正式终态移除提示；Alembic head、任务状态唯一性与 `git diff --check`。完成后独立提交本切片。

完成：当前运行轮在已有工作过程之后持续追加低干扰动态状态。尚无进度或已关联到正式 Observation 的工具全部
完成时显示“正在思考”；存在尚无正式结果的工具 Action 时显示具体后台状态；安全可见流式正文到达后显示
“正在生成回复”。正式 assistant、FinishAction 或 ERROR 收束当前轮后提示立即移除；未新增平台状态或事件推断。

### FR-82 Agent 会话运行反馈去重 — DONE

依赖：`FR-81`。

目标：当前轮只在内容末尾保留一处轻量动态状态。删除工作过程内占据大块空间的“等待模型响应”提示卡；运行中
工作过程标题只显示墙钟耗时，不再重复显示“正在思考”或工具状态。工具明细继续展示各自正式执行状态，当前轮
末尾继续按 FR-81 显示“正在思考”“正在后台执行命令”或“正在生成回复”。不得改变 OpenHands 正式 readiness、
事件关联、终态判定或任何持久化契约。

验收：Web ESLint/typecheck/production build；定向 Playwright 覆盖无等待卡、纯耗时标题、唯一末尾动态状态与
正式终态收束；Alembic head、任务状态唯一性与 `git diff --check`。完成后独立提交本切片。

完成：删除等待模型时的大块提示卡及其延迟警告样式。尚无过程明细时，工作过程只显示不可展开的“已耗时”；
有正式过程明细时仍可展开核对，但标题不再重复“正在思考”或工具状态。当前运行语义只在轮末轻量动态提示中
出现一次，正式终态到达后照常移除。

### FR-84 Agent 上下文压缩连续性与部署恢复 — DONE

依赖：`FR-83`。

完成：新 Agent 会话将 OpenHands 原生 summarizing condenser 的常规触发改为正式模型窗口的 90%，
事件数 10,000 仅保留为兜底，并以 `keep_first=4` 保留早期上下文。主动或手动压缩必须等待新的
`CondensationRequest → Condensation` 正式父链；摘要需保留 `USER_CONTEXT`、`COMPLETED`、`PENDING`，
且不得遗忘首条用户目标或最近纠偏。验收失败时恢复压缩前 HEAD，下一条用户消息不发送。历史
`max_size=240` 会话保持可浏览但禁止发送、重写、继续和手动压缩，页面可在相同工作目录创建新会话。

部署时发现无缓存镜像替换会将 Runtime 置为 `STARTING`，但固定幂等 provision 任务若已 `SUCCEEDED`
则不会再次被领取。恢复逻辑现仅在不存在 Provider 确认的健康可写 Runtime 时，将最新 `SUCCEEDED`
或 `DEAD` provision 任务重置为 `RETRY`；健康 writer 存在时绝不重复创建 generation。部署后原
Conversation ID 恢复可读，真实 `/context` 返回 90% 阈值并将旧 240 策略标记为只读。

### FR-85 Agent 会话模型网络失败有界重试与终态 — DONE

依赖：`FR-84`。

目标：模型网关无法连接、服务暂不可用、请求超时或无响应时，使用 OpenHands 正式 LLM 重试链总计最多尝试
5 次，并以短退避和有界单次超时避免页面长时间停留在“正在思考”。重试耗尽后必须由 OpenHands 原生
`ConversationErrorEvent` 结束当前轮；页面显示明确的网络问题和已停止状态，不暴露上游连接细节。额度、鉴权、
上下文等非网络错误继续保留独立语义，不由浏览器假超时篡改正式运行状态。

验收：固定 OpenHands `stop_after_attempt`、网络异常映射和正式错误事件链取证；OpenHands 适配器定向 pytest
覆盖创建、切换模型与 condenser 的 5 次策略；Web lint/typecheck/production build；Agent 工作台定向
Playwright 覆盖网络错误终止“正在思考”并展示安全提示；Alembic head、任务状态唯一性与 `git diff --check`。

完成：主模型与 condenser 均通过 OpenHands 正式 LLM 配置使用总计最多 5 次调用、1–4 秒短退避和 20 秒
单次超时。连接失败、服务不可用、超时或无响应在重试耗尽后继续由原生 `ConversationErrorEvent` 结束当前轮；
页面停止动态“正在思考”，显示不含上游连接细节的网络问题提示。额度等非网络错误保持原有独立提示。

### FR-86 Agent 会话最终回复分叉完整边界与历史恢复 — DONE

依赖：`FR-85`。

目标：用户对已完成的最终回复执行分叉时，新会话必须完整、空闲且可继续输入。`FinishAction.message` 仍是
产品层唯一最终回复；FlowWeave 在调用 OpenHands 原生 fork 前，使用正式 `id`、`action_id` 与
`tool_call_id` 将其解析到配对 `FinishObservation` 所形成的完整执行边界，并在创建后回读验证 HEAD 与输入
readiness。不得要求用户理解或规避 Action/Observation 生命周期，也不得把旧最终回复重新执行为下一轮结果。

完成：新分叉以配对 `FinishObservation` 作为原生 HEAD，并处理 Observation 在边界解析期间落盘导致源 HEAD
合法推进的竞态。历史上停在旧 `FinishAction`、且后续活动父链仅包含用户重试与同一旧 Action 的补偿
Observation 的异常分叉，会在下一次发送前以确定性原生 Conversation ID 幂等重建；FlowWeave binding ID、页面
URL、冻结模型和能力保持不变，用户消息只投递一次。已产生新 assistant/Action/error 的正常分叉不会重建。
`FinishObservation` 只投影为无正文的 `TOOL_RESULT` 执行确认，不再生成第二份最终回复或错误收束当前轮。

### FR-87 Agent 会话共享页面唯一入口 — DONE

依赖：`FR-86`。

目标：将当前一级 Agent Workspace 的完整会话页面从路由页迁移至唯一的共享 `agent-session` 页面模块；
`/agent` 保留为只装配该模块的薄入口。共享页面必须原样保留会话草稿、首发 bootstrap、事件流、模型与能力、
附件、来源、工作目录、文件和终端等已验证行为；不得新增第二套 reducer、WebSocket、Composer 或终端逻辑，
不得改动 `/agent-workspaces/**` API、数据库、OpenHands 事件身份、FlowRun、节点或旧节点会话代码。此切片只
建立前端唯一入口与静态依赖边界，不接入节点。

验收：受影响 Web ESLint/typecheck/production build；现有 Agent 工作台定向 Playwright；`git diff --check`、
Alembic head 与任务状态唯一性检查。完成后独立提交；后续后端内核迁移另开切片。

完成：完整 Agent 会话实现已移入 `components/agent-session/AgentSessionWorkbench.tsx`，路由页
`AgentWorkbenchPage` 只装配该共享页面；会话状态、Composer、事件流、能力、工作目录、附件、文件和终端
均未复制或改写。`/agent` 原有 URL 和 API 调用保持不变。同步修正两条已落后于当前页面的浏览器断言：
空会话展示“会话已就绪”，Plugin 命令保留原生命名空间 `/lark-tools:summarize`。

### FR-88 Agent 会话后端唯一 facade — DONE

依赖：`FR-87`。

目标：将完整 Agent Workspace Conversation 应用服务迁移到中性 `modules/agent_sessions`，以唯一 facade
承载 bootstrap、事件安全投影、消息与控制、模型、能力、附件和会话上下文。`agent_workspaces` 仅作为
当前宿主、模型与 Runtime 适配器，继续保留原有公开路由和响应；不得复制会话逻辑、改变数据库、API、
OpenHands identity、FlowRun、节点或 Runtime 行为。此切片不接入节点。

验收：Agent Workspace 定向 pytest；受影响 Python Ruff/Pyright；`git diff --check`、Alembic head 与
任务状态唯一性检查。完成后独立提交。

完成：完整 Conversation 与标题服务已移至 `modules/agent_sessions/application`；
`agent_workspaces` 的历史导入路径改为指向相同 Python 模块对象的兼容别名，路由、工作区工具与任务处理
均直接使用共享实现。保留现有路由、API、数据库模型、OpenHands 调用和测试 monkeypatch 语义，未复制任何
会话业务代码；`agent_sessions.public` 是后续新宿主的唯一入口。

### FR-89 Agent 会话共享前端传输网关 — DONE

依赖：`FR-88`。

目标：将共享 `AgentSessionWorkbench` 对 Agent Workspace 的 API、文件/终端 URL 和事件订阅依赖收敛为一个
可注入的宿主网关；`/agent` 继续注入现有 Agent Workspace 网关并保持全部产品行为不变。共享组件必须仍独占
会话草稿、首发 bootstrap、实时流、模型/能力、附件、工作目录、文件与终端渲染及交互；网关仅承接既有传输，
不得创建第二个页面、复制状态逻辑、改变公开 API、数据库、OpenHands identity、FlowRun、节点或 Runtime 行为。
本切片不实现 FlowRun/节点网关。

验收：受影响 Web ESLint/typecheck/production build；现有 Agent 工作台首发/URL 恢复和 Runtime 恢复抽屉
定向 Playwright；`git diff --check`、Alembic head 与任务状态唯一性检查。完成后独立提交。

完成：`AgentSessionWorkbench` 通过 `AgentSessionGateway` 注入完整宿主传输；Agent Workspace 的默认网关
仅封装现有 API、文件/终端 URL 与事件订阅。会话状态、页面渲染、Composer、事件流、能力、附件、工作目录、
文件和终端仍只有共享组件一份实现，`/agent` 不传参即保留原有行为。共享组件不再直接引用 Agent Workspace
传输函数；本切片未新增 FlowRun/节点网关，也未修改其代码。

### FR-90 Agent 会话 FlowRun 节点宿主整合设计 — DONE

依赖：`FR-89`。

目标：以现有代码和固定 Runtime 设计为证据，冻结 FlowRun/节点接入唯一 Agent 会话页面和内核的宿主合同、
数据迁移、API/路由、工作目录隔离、首发提示词、删除边界、实施切片及最终验收；明确旧 FlowRun 聊天页和
服务必须被替换而不是继续维护。此切片只建立后续实现的可审计边界，不修改业务代码、数据库或部署。

验收：设计覆盖独立 Agent Workspace 不变、同 Run 单 Runtime、节点 N 对 N 会话、节点隔离工作目录、首发
提示词、稳定 URL、无重复内核与真实部署验收；文档引用、任务状态唯一性和 `git diff --check` 通过。完成后
独立提交。

完成：新增 `docs/agent-session-flowrun-integration-design.md`，冻结唯一共享 Workbench/网关/内核与两个
宿主 adapter 的关系。FlowRun 节点只提供 Run Runtime、Attempt 门禁、服务端推导的节点工作目录和可选首发
提示词；旧 FlowRun 会话页面与重复服务被列为最终删除对象。后续实现依次收敛共享 binding/host protocol、
FlowRun adapter、完整 gateway 和共享页面装配，未在本切片修改业务代码。

### FR-91 Agent 会话共享前端宿主路由合同 — DONE

依赖：`FR-90`。

目标：将 `AgentSessionWorkbench` 的绑定 URL 解析、会话 URL 生成、根路径回退与首发恢复存储键从组件
硬编码的 `/agent` 中抽为可注入的宿主合同；一级 Agent Workspace 使用默认合同且产品行为不变。该合同只
描述页面路由与浏览器恢复边界，不能承载会话状态或传输逻辑；本切片不新增 FlowRun 页面、路由或节点代码。

验收：受影响 Web ESLint/typecheck/production build、既有 Agent Workspace 首发/URL 恢复定向 Playwright、
宿主合同依赖扫描与 `git diff --check`。完成后独立提交。

完成：新增 `AgentSessionHost`，共享 Workbench 从宿主读取根路径、会话路径、URL binding 解析和首发恢复
存储键；所有页面导航和恢复操作不再硬编码 `/agent`。默认 Agent Workspace host 保持原 URL 与
`sessionStorage` key，工作台状态和传输网关职责不变。本切片未新增 FlowRun 页面、路由或节点代码。

### FR-92 Agent 会话中性前端传输协议 — DONE

依赖：`FR-91`。

目标：将 `AgentSessionGateway` 与共享 Workbench 内部调用使用的 Agent Workspace 专有方法名收敛为中性
会话 host 协议；默认 gateway 仅逐项映射至原 Agent Workspace API，不能改变任何请求、URL、响应或产品
行为。此协议是将来 FlowRun node host 实现完整 gateway 的前置；本切片不新增 FlowRun/节点 API 或页面。

验收：受影响 Web ESLint/typecheck/production build、既有 Agent Workspace 首发/URL 恢复定向 Playwright、
内部组件不得出现专有 gateway 方法调用，以及 `git diff --check`。完成后独立提交。

完成：`AgentSessionGateway.api` 的内部协议已改为 `defaultHost`、`runtime`、`conversations`、
`workspaceDetails`、`bootstrapConversation`、`conversationEvents`、`sendMessage` 等中性会话操作；默认
Agent Workspace gateway 逐项映射到原有 API。共享 Workbench 不再调用 Agent Workspace 专有 gateway
方法，网络请求、响应、URL 和产品行为均未变化。本切片未新增 FlowRun/节点 API 或页面。

### FR-93 FlowRun 节点会话宿主解析器 — DONE

依赖：`FR-92`。

目标：在 `agent_sessions` 中建立 FlowRun/node Attempt 的唯一宿主解析器，集中验证 Run、Snapshot、节点、
Attempt 归属与启动门禁、active Runtime session 和服务端冻结工作目录，并暴露不含物理 endpoint 的宿主
上下文。旧 FlowRun 会话创建入口改用该解析器，保留公开 API 和错误语义；本切片不迁移 binding 表或新增
完整 FlowRun gateway。

验收：新增/调整 FlowRun 会话定向 pytest，受影响 Python Ruff/py_compile，`git diff --check`、Alembic head
与任务状态唯一性检查。完成后独立提交。

完成：`agent_sessions` 现有唯一 FlowRun/node 宿主解析器，集中校验 Run、Snapshot、NodeRun、Attempt、
启动门禁、active Runtime 与服务端工作目录；它返回带 Runtime/目录/策略/权限冻结副本的中性
`AgentSessionHostContext`，不暴露物理 endpoint。旧 FlowRun 会话创建入口先解析该宿主，后续仍沿用既有
OpenHands 创建路径及公开错误语义；未引入新的 binding 或页面。

### FR-94 Agent 会话内核回归基线 — DONE

依赖：`FR-92`。

目标：以一级 `/agent` 为唯一会话产品，建立可执行的完整能力回归和静态边界护栏，覆盖共享页面、共享
gateway、共享 facade、OpenHands 正式事件与默认 Agent Workspace 宿主。此切片不修改 FlowRun、节点、
Attempt、旧节点会话或 Runtime 拓扑；`FR-93` 保持待办，不能混入本切片。

验收：补齐/调整 Agent 会话定向 pytest、Web Playwright 和架构断言，覆盖首发 bootstrap、URL 刷新恢复、
流式事件、控制操作、模型/能力、附件、文件/终端和默认 Runtime 恢复；受影响 Python/Web 静态检查、
`git diff --check`、Alembic head 与任务状态唯一性检查。完成后独立提交。

### FR-95 Agent 会话中性宿主合同 — DONE

依赖：`FR-94`。

目标：在不改变 `/agent` 行为的前提下，完成共享 Web host/gateway DTO 与后端 host context 合同收敛，
使 `AgentSessionWorkbench` 和 `agent_sessions` 不再依赖默认 Agent Workspace 的私有传输或宿主语义。只
实现默认 Agent Workspace 适配器；不接入 FlowRun/节点。

验收：共享 Web gateway 显式声明中性 `AgentSessionApi`，共享 Workbench 的 query 与浏览器工具状态均通过
宿主命名空间隔离；后端 host context 复制并冻结 Runtime、工作目录、策略和权限事实，默认 Agent Workspace
仅作为其 ORM/Runtime 适配器。定向 pytest、Ruff/py_compile、Web lint/typecheck/build、既有 `/agent` 首发/
URL 恢复 Playwright、Alembic head、任务状态唯一性和 `git diff --check` 通过。

完成：默认 `/agent` 的公开路由、API URL、浏览器交互与 Runtime 行为保持不变；新增合同未引入 FlowRun、
节点、Attempt 或第二套会话页面/服务。

### FR-96 共享 Agent 会话 locator 与默认宿主所有权 — DONE

依赖：`FR-95`。

目标：将 Agent 会话 binding、能力冻结、附件投影、命令幂等与标题 projection 的 ORM 所有权从
`agent_workspaces` 收敛到 `agent_sessions`，但维持表名、SQL 身份、迁移历史、公开导入路径和 `/agent`
行为完全兼容。此切片不改变 host 字段或接入 FlowRun/节点。

验收：共享 persistence model 与历史 Agent Workspace 导入路径必须为同一个 Python ORM 类；共享会话、标题
和 shared model export 必须只引用共享映射；核心 Agent Workspace 定向 pytest、共享架构 pytest、Ruff、
py_compile、Alembic head 和 `git diff --check` 通过。无需数据库迁移，因为表定义与 SQL 身份未变。

完成：会话 binding、命令、能力冻结与附件投影已由 `agent_sessions.infrastructure.models` 唯一声明；
`agent_workspaces.infrastructure.models` 只保留兼容导出，不再声明第二套 ORM 映射。`/agent` 的数据、
API 和行为不变。

### FR-97 Agent 会话内核与默认宿主分层 — DONE

依赖：`FR-96`。

目标：让 `agent_sessions` 的 OpenHands 会话逻辑只依赖中性 host context、共享 locator 和 OpenHands bridge；
Agent Workspace 仅作为默认 Runtime、工作目录、能力、文件/终端和策略解析器及 API 适配。保持 `/agent`
全部功能和历史身份兼容，不改动 FlowRun、节点或 Attempt。

完成：共享会话内核不再导入 Agent Workspace 的 application/infrastructure 私有模块；默认工作区通过
公开宿主适配面提供 Runtime allocation、工作目录冻结和附件清理。所有历史兼容模块、ORM 导出和标题任务同样
只通过 `agent_sessions.public` 访问共享能力，公开 facade 使用惰性 application 导出避免宿主模型与共享内核
之间的导入环。未接入 FlowRun、节点或 Attempt，也未复制任意会话逻辑。

### FR-98 FlowRun 共享 locator 切换 — DONE

依赖：`FR-93`、`FR-97`。

目标：将 FlowRun 的活跃 OpenHands locator、确认审批、Run 删除和 Runtime replacement 从
`flow_run_conversation_bindings` 切换为共享 `agent_conversation_bindings`，并以 `FLOW_NODE`
宿主、FlowRun/NodeRun/Attempt lineage 与冻结工作目录隔离节点会话。

完成：新 FlowRun 会话、自动 Attempt、确认审批、Runtime replacement 和删除路径均查询共享 binding；
旧 locator 与无法证明节点 scope/目录的审批历史在 `0072_flow_node_locator` 中显式清除，而非猜测迁入。
共享 binding 的 OpenHands identity 扩展为 100 字符，且唯一活跃 locator 表由迁移检查验证。

### FR-99 FlowRun 节点共享 Agent Workbench gateway — DONE

依赖：`FR-90`、`FR-98`。

目标：为一个 FlowRun/node Attempt 提供完整的共享 Workbench 宿主 gateway、稳定 URL、事件流、文件和终端
代理；让节点会话复用唯一 `AgentSessionWorkbench`，并删除旧 FlowRun 平行聊天页、Zustand 聊天视图及其
重复 composer/timeline 状态机。

完成：节点 gateway 使用 `FLOW_NODE` binding 和服务端验证的 Run/Attempt scope，公开 host、runtime、
规范化会话、事件、消息、原生压缩、暂停/继续、文件、终端和 WebSocket 路由。Web 在
`/flow-runs/{run}/nodes/{node}/attempts/{attempt}/agent-sessions[/binding]` 装配同一个
`AgentSessionWorkbench`；节点启动控制直接创建 scoped session 并导航至该 URL。节点 adapter 显式隐藏未
实现的 Workspace 专属目录/能力/附件/模型/删除/fork/rewrite/确认操作，不会回退调用旧 FlowRun API。
`AgentChatPage`、其 CSS、Zustand `agent-chat` 视图和旧启动路径已删除。

### FR-100 能力仓库与新会话能力选择收口 — DONE

依赖：`FR-99`。

目标：在能力仓库为 MCP 提供与不可变版本模型一致的编辑入口；收紧仓库页面为固定模块导航和标题区、局部数据滚动；将 Skill 组合显示为紧凑的逻辑选择项；新建 Agent 会话默认不冻结任何能力，并允许在会话能力管理中一键展开 Skill 组合。

完成：MCP 编辑会读取冻结配置及本地脚本、禁止更改 Server 身份、经既有校验与对象存储发布新的 MCP Version，且不重绑历史消费者。能力仓库移除了重复的大标题，模块导航和操作头固定于页面视口，只有数据区滚动；Skill 组合改为单行摘要。新会话的能力选择存于浏览器草稿并在 bootstrap 时显式冻结具体 version ID，未选择时传入空集合；组合仅作为紧凑逻辑快捷项，展开并冻结其包含的真实 Skill Version。

### FR-101 环境发布中状态与终端重连隔离 — DONE

依赖：`FR-100`。

目标：环境配置终端开始发布时，服务端必须先持久化 `PUBLISHING` 会话状态，再执行容器冻结、OpenHands Runtime 打包与契约探针。发布期间不得重新附着终端、创建第二个配置会话或停止并丢弃该会话；关闭视图后重新进入应展示可关闭的后台发布状态，而非误导为终端重连。发布失败时会话恢复为可继续配置的 `RUNNING` 状态，已创建的 Version 仍按既有失败语义保留诊断。不得改变不可变镜像构建链、Runtime digest、OpenHands 或 FlowRun 契约。

验收：环境服务定向测试覆盖发布中状态、禁止终端连接/二次创建/停止、成功完成及失败回退；Web 定向 Playwright 覆盖关闭后重新进入显示发布中、不建立终端 WebSocket；受影响 Python/Web 静态检查、Alembic head、任务状态唯一性和 `git diff --check` 通过。本切片使用独立 Git commit。

### FR-102 页面局部滚动与 Skill 组合删除 — DONE

依赖：`FR-101`。

目标：大模型配置、流程编排和流程运行均固定页面标题和操作区，只允许其数据区域滚动；流程编排的资源库、画布和配置器分别使用独立滚动边界。Skill 组合仅为逻辑选择模板，删除未被运行时消费者引用的 Skill 时应自动从组合移除该版本，并在组合清空后删除该空模板；页面应刷新组合状态并说明变更。不得放宽 Agent Workspace、治理记录或系统内置策略的删除保护。

验收：受影响 Web typecheck/lint/build；Skill 组合定向 pytest 覆盖删除自动解除逻辑组合关系；`git diff --check`、任务状态唯一性和独立提交通过。

完成：模型配置与流程运行将标题/操作区固定在视口内，只有其数据区滚动；流程编排的资源库、画布和配置器在固定标题下各自占用独立滚动区域。删除 Skill 会同步移除组合中的逻辑成员，自动清理空组合，并刷新组合列表和提示信息；真实工作区、治理与内置策略引用仍继续阻止删除。

### FR-103 终端视图隐藏连接保活 — DONE

依赖：`FR-101`。

目标：关闭环境配置终端视图只能隐藏界面，不能卸载 xterm、关闭 WebSocket 或在重新打开时创建新的终端连接；终端不可用、停止丢弃或会话从服务端消失时才释放本地连接。发布期间已附着的连接可在后台保留，但重新打开的界面仍只展示发布进度，绝不重新附着。

验收：Web 定向 Playwright 覆盖发布中关闭/重新进入零次终端 WebSocket，以及运行中终端关闭/重新打开保持一次既有连接；受影响 Web typecheck、ESLint、production build 和 `git diff --check` 通过。本切片使用独立 Git commit。

### FR-104 节点会话草稿首发与工作台一致性 — DONE

依赖：`FR-103`。

目标：节点进入共享 Agent 工作台时必须直接打开浏览器草稿，不创建 OpenHands Conversation、不显示会话标题、也不在左侧列表持久化会话；首条用户消息以同一幂等命令创建、reload 并发送，随后才产生标题、绑定 URL、可用终端和正式事件。节点路径继承 FlowRun 冻结工作目录，并保持与一级 Agent 工作台一致的会话表面；唯一额外产品差异是可见且尺寸正确的“返回节点执行”按钮。修复首发的 native 初始化 NotFoundError 和客户端 optimistic/正式 user event 双重渲染。不得修改 OpenHands 源码、不得复制第二套 Workbench、不得在草稿阶段打开需要绑定的终端。

验收：节点入口/草稿首发定向 Web 回归，节点服务首发与 native reload 定向 pytest，受影响 Python/Web 静态检查、Alembic head、任务状态唯一性和 `git diff --check` 通过。本切片使用独立 Git commit。

完成：节点入口不再在进入页面时创建 binding；共享 Workbench 在节点根路径立即创建仅浏览器可见的草稿，并隐藏草稿标题。首条消息经过节点原子 bootstrap 路由，在原生 Conversation reload 后发送、以正式 cursor 完成身份确认，再持久化标题和启用绑定终端。首发 optimistic bubble 在路由切换后清除，只由正式事件渲染；返回按钮采用文字按钮尺寸，不再被通用图标动作样式压缩。

### FR-105 节点会话模型与会话可见性一致性 — DONE

依赖：`FR-104`。

目标：节点会话继续装配唯一共享 Agent 工作台，并补回与一级 Agent 会话相同的模型选择、会话标题、会话列表和
OpenHands 原生上下文信息。首条消息必须将用户所选的已连接模型供应商、模型和推理强度冻结到该节点 binding，
而非静默忽略浏览器选择或回退到其他 Workspace；同一节点 Attempt 只列出、打开和操作自己的会话。节点标题由
服务端解析的节点名称提供，不显示泛化的“FlowRun 会话”。所有会话仍复用创建 FlowRun 时预置的唯一 Runtime，
并固定在节点 Attempt 的服务端工作目录；不修改 OpenHands、不会启动新容器，也不恢复旧聊天页面。

验收：节点会话服务与共享 Workbench 的定向回归覆盖节点名称、模型首发冻结、节点作用域列表、上下文读取和
消息发送；受影响 Python/Web 静态检查、Alembic head、任务状态唯一性与 `git diff --check` 通过。本切片使用
独立 Git commit。

完成：节点侧恢复了与一级会话相同的模型选择和模型切换，首发冻结选中的 provider/model/reasoning；同一
Attempt 只能列出和操作自己的 binding，节点页显示具体节点名称。共享 Workbench 以固定 OpenHands 1.44.0
Runtime 已声明的模型窗口显示真实零基线（`Token 0 / window`、`工具 0 / 10k 事件`），首轮完成后按正式
active `usage_id` bucket 的 `per_turn_token` 更新；不再把 `0` 误判为无上下文数据。

### FR-106 FlowRun Runtime 初始化门禁与可见状态 — DONE

依赖：`FR-105`。

目标：创建 FlowRun 后立即持久化运行记录并异步预置唯一 Runtime，但浏览器必须留在运行列表。Runtime
尚未达到可写 ACTIVE 状态时，运行行明确显示“运行环境初始化中”、置灰且不可进入；Runtime 可写后自动变为
可进入。不得把 Runtime 初始化、节点启动门禁或 OpenHands Conversation 创建笼统显示为“正在创建”。流程运行
页和节点会话只允许在 Runtime 就绪后进入，因此节点首发不再承担容器冷启动等待。恢复/替换期间沿用明确的
“运行环境恢复中”不可写状态，不新增容器或改变单 FlowRun 单 Runtime 拓扑。

验收：新建 FlowRun 记录在 Runtime 启动期间可见但不可进入，状态/提示可随轮询或事件刷新；Runtime 变为
ACTIVE 后可进入流程运行页；运行页及节点启动不再承担冷启动等待。平台与 Web 定向回归、受影响静态检查、
Alembic head、任务状态唯一性和 `git diff --check` 通过。本切片使用独立 Git commit。

完成：运行摘要以 Runtime 的逻辑状态聚合为只读字段，不泄露 generation 或容器连接信息。创建成功后浏览器留在
运行列表；`STARTING`、恢复和降级状态的运行行会明确展示状态、置灰并禁止打开，轮询发现可写 `ACTIVE` 后才
恢复入口。运行环境更新时间也计入摘要更新时间，避免列表继续显示过期时间。

### FR-107 节点 Agent 会话完整功能对等 — DONE

依赖：`FR-106`。

目标：节点 Agent 会话与外层 Agent 会话在能力、交互、页面和权限语义上完全一致；唯一允许的差异是其工作
目录固定为当前 Attempt 的冻结目录。不得以 FlowRun Runtime、节点宿主、gateway feature flag、路由或服务端
拒绝为由删减任何外层 Agent 会话能力。对照共享 Workbench，节点必须同样支持草稿/正式会话的附件上传、
图片粘贴和多模态发送、文件与来源、独立终端、会话列表/标题、模型/推理强度、暂停/继续、压缩、重思考、
分叉、删除及原生 NeverConfirm 交互；唯一额外 UI 为返回节点执行。节点页显示具体节点名称。固定已知模型的
窗口容量优先于漂移的 usage bucket：`gpt-5.6-sol` 等显示 922k，并在首发前显示真实 0 基线。不得复制第二套
Workbench、启动第二个容器或改变 OpenHands 正式事件身份。

验收：外层/节点 gateway 全量能力矩阵无非宿主差异；节点附件、粘贴图片、终端、模型、上下文、控制操作与
共享 Workbench 定向回归；固定 Runtime/正式 API 验证单 Run 单 Runtime；受影响 Python/Web 静态检查、
Alembic head、任务状态唯一性与 `git diff --check` 通过。本切片使用独立 Git commit。

完成：节点 gateway 不再包含能力禁用项，所有会话操作都由带 FlowRun/Attempt 授权的薄路由转接到同一
OpenHands 原生 Runtime：附件上传/图片粘贴、草稿附件、会话删除、原生确认、分叉、重思考、暂停/恢复、
压缩、模型切换、能力加载和终端均已可用。草稿终端不再要求已创建 Conversation，仍使用唯一 FlowRun Runtime。
节点唯一保留的产品差异是服务端固定的 Attempt 工作目录：工作目录列表只投影该目录，不能创建或选择另一目录。
已知 Runtime 模型以固定 catalog 窗口优先，`gpt-5.6-sol` 的界面容量稳定为 922k；token 用量仍读取同一
active OpenHands usage bucket。

### FR-108 统一 Agent 工具集并删除 Tool Policy — DONE

依赖：`FR-107`。

目标：从能力仓库、导入/发布、节点/Runtime manifest、Agent Profile 引用、运行时契约和前端彻底移除
`TOOL_POLICY`。节点不再保存、选择或冻结任何 Agent 工具/确认配置。所有 FlowRun 节点与顶层 Agent
会话都使用同一固定的 OpenHands 1.44.0 可用 Tool 集，并在正式 `NeverConfirm` 策略下执行；不复制工具执行器，
不以 FlowWeave 私有规则模拟确认。历史含 Tool Policy 的 Snapshot 保持只读可审计或要求显式重跑，绝不猜测
转换为新的运行配置。

验收：固定 Runtime 的可用 Tool 集探针、创建/恢复/发送的正式 Agent payload、删除/拒绝旧 Tool Policy API
和能力仓库 UI 定向回归；受影响 Python/Web 静态检查、迁移和 `git diff --check` 通过。本切片使用独立 Git commit。

完成：Tool Policy 已从能力类型、导入/发布、前端能力仓库、API、节点 Runtime manifest、Agent Profile
关联和运行时编译中删除。顶层与节点会话共同使用固定 OpenHands 1.44.0 全工具集合
(`ask_oracle`、`file_editor`、`task`、`task_tool_set`、`task_tracker`、`terminal`、`workflow`、
`workflow_tool_set`)，统一传入正式 `NeverConfirm`；不再存在按节点、容器或宿主原因产生的工具差异。
历史包含已移除配置的 Snapshot fail-closed 并要求重跑，不转换其冻结语义。

### FR-109 通用节点输入输出与流程编排体验 — DONE

依赖：`FR-108`。

目标：节点资产输入输出定义从仅支持飞书 URL 扩展为正式的 `URL` 与 `FILE` 类型；运行节点时严格按照
冻结节点定义生成逐字段表单，允许绑定同类型已有产物、输入安全 HTTP(S) URL 或上传任意受大小、文件名和
MIME 约束的文件。自动提示词启动必须把字段名、类型和输入来源写入首条正式用户消息，图片继续使用
OpenHands 正式多模态内容，附件使用 Runtime 工作区上传路径，使共享 Agent Workbench 的来源区自然投影
URL、图片和文件。节点运行页新增清晰的本轮输出区，URL 可打开、文件可预览或下载，文案不再绑定飞书。
Flow Definition 删除历史飞书 Wiki 根节点字段及数据库列；流程设计器默认进入流程走向模式，同时保留独立的
流程边和端口映射边，避免将控制流错误地从数据映射猜测出来。只修改 FlowWeave，不改变单 FlowRun 单
Runtime、Snapshot 冻结和 OpenHands 正式事件/API 边界。

验收：Flow/Node Asset/Artifact schema 与迁移 upgrade/downgrade、URL 安全校验、文件上传与 Artifact Store、
节点人工/自动启动输入上下文、Runtime 输入输出契约和节点输出展示的定向回归通过；Web TypeScript、ESLint、
production build、相关 Playwright、受影响 Python 静态检查与 pytest、Alembic 唯一 head、任务状态唯一性和
`git diff --check` 通过。本切片使用独立 Git commit。

### FR-110 节点逻辑工作区可见性隔离 — DONE

依赖：`FR-109`。

目标：FlowRun 项目根继续是同一 Run 的共享根目录，但节点进入会话时只能看见、创建、选择和冻结当前
Node Attempt 所拥有的逻辑工作区。不得把其他节点创建的工作区分组带入当前节点的新会话，也不得允许
通过工作区 ID 选择、读取或冻结另一节点的目录。历史 FlowRun 级工作区没有可证明的创建 Attempt 时保留
迁移/审计数据但不向任一节点展示，不猜测其归属。

完成：`agent_work_directories` 新增 `node_attempt_id` 归属与同节点唯一名称约束；节点 gateway 的列表、
创建、会话 bootstrap/创建和工作区文件范围均以当前 Attempt 校验。共享项目根的根会话保持不变，跨节点
工作区 ID 返回不存在。新增定向回归覆盖两节点共享根、一个节点可见自己的工作区、另一节点列表为空且
无法读取该工作区。

### FR-111 节点冻结 Context 能力与模型列表分页修复 — DONE

依赖：`FR-110`。

目标：删除节点输入输出定义中已废弃的“参考 URL”字段及其运行时提示投影；能力仓库新增可上传 UTF-8
文本文件、追加不可变版本的 `CONTEXT` 模块。节点可按顺序多选已发布 Context Version，且与现有自由输入的
上下文提示词同时生效。创建自动执行或节点 Agent 会话时，FlowWeave 必须把两类 Context 与节点工作目录事实
一起编译为固定 OpenHands `AgentContext.system_message_suffix`：不得把它们伪造为用户消息、私有 HTTP 字段或
平台消息副本。FlowRun Snapshot 必须携带已选 Context 的版本、digest、content hash 与文本，使节点后续改配
或删除关联不改写已创建 Run 的会话上下文。Agent Workspace 的新会话能力管理同样可选择 Context；仅在
首条消息创建前冻结，创建后不提供新增、编辑或注册 Context 的路径。创建请求将其编译进正式
`AgentContext.system_message_suffix`，不得伪造 user event。能力删除应在当前节点资产或会话仍引用该
Context Version 时 fail closed。
同时修复“大模型配置”按可见卡片容量分页，首屏不可因隐藏的卡片而提前出现下一页。不得修改 OpenHands 源码、
启动额外 Runtime 或改变单 FlowRun 单 Runtime 拓扑。

验收：新增 Context 导入/节点冻结/系统后缀与删除保护定向 pytest，受影响 Python 静态检查；Web 定向回归覆盖
Context 上传、节点多选与自由文本并存、参考 URL 列移除和模型卡片分页；Web lint/typecheck/build、Alembic
upgrade/downgrade、唯一 head、`git diff --check` 与任务状态唯一性通过。本切片使用独立 Git commit。

完成：节点资产已移除废弃的参考 URL；Context 以 UTF-8 文本导入为不可变 Capability Version，并按节点顺序
冻结到 Snapshot 及 OpenHands `AgentContext.system_message_suffix`。Agent Workspace 仅在新会话首发前冻结
Context；已被节点或会话引用的 Context 不能删除。大模型配置按当前可见卡片容量分页。

### FR-112 已有 Agent 会话 Context 装配只读可见性 — DONE

依赖：`FR-111`。

目标：已有 Agent 会话的能力管理器必须保留 `Context` 标签，并仅展示该会话创建时冻结的 Context Version（包括
已不是最新版本的历史版本）。这些条目和 Context 标签均只读：不能新增、选择、取消、编辑或删除；其他 Skill、
MCP、Plugin 的既有增量注册语义不变。页面只使用 binding 已持久化的 capability id/type/key/digest 与能力仓库
版本目录展示装配事实，不修改 OpenHands、会话、系统后缀、Runtime 或 Snapshot。

验收：补充 Agent 工作台定向 Playwright，覆盖当前会话 Context 标签、冻结历史版本的可见性和无注册入口；运行
Web lint/typecheck/build、`git diff --check`、Alembic head 与任务状态唯一性检查。本切片使用独立 Git commit。

完成：当前会话能力管理器保留 `Context` 标签；该标签只显示 binding 创建时冻结的 Context Version，并可从
完整能力版本目录读取已非最新的历史版本。条目均锁定，标签内不显示批量选择、MCP 检测或注册按钮；其他能力
标签继续保留原有增量注册行为。源码 Vite Playwright、Web lint/typecheck/production build 通过。

### FR-113 Agent 工作台左栏空会话提示移除 — DONE

依赖：`FR-112`。

目标：移除左侧会话栏在没有正式会话且未打开新会话时显示的重复空状态卡片。左下角继续仅保留既有“能力／为新会话选择能力”入口，与新建会话视图保持一致；不得改变会话草稿、模型引导、能力选择、Runtime 或 OpenHands 行为。

验收：受影响 Web lint/typecheck/build、`git diff --check`、Alembic head 与任务状态唯一性通过。本切片使用独立 Git commit。

### FR-114 节点输入绑定与运行侧栏体验收口 — DONE

依赖：`FR-109`–`FR-113`。

目标：移除节点资产中不参与执行合同的图标编辑项，并将 URL／文件字段类型切换为平台统一的分段控件。运行快照图必须以实际输入／输出端口渲染冻结的数据映射线；每一个人工 URL 或文件输入必须只绑定到定义它的节点，不能从 FlowRun 级产物池被其他节点选择。节点输入编辑只允许通过按冻结字段定义生成的弹窗表单完成，侧栏仅展示名称、值和说明，文件选择使用平台样式。节点执行详情侧栏按概览、输入、门禁、输出分 Tab 呈现，并支持在合理区间内拖拽调整宽度。

完成：运行快照节点使用正式 React Flow input/output handles，映射边精确连接 `output:<field>` 到 `input:<field>`；右侧输入和输出不再挤在单一表单中。新建人工输入经节点 scoped API 创建不可变 Artifact，并带 `consumer_node_key`；服务端拒绝将无 producer 的人工输入绑定到其他节点，同时保留上游节点输出沿冻结映射传递的语义。新增 `0082_node_bound_inputs` 迁移并兼容历史 metadata 建表路径。

### FR-115 仅创建会话启动的人工导向语义 — DONE

依赖：`FR-114`。

目标：将“仅创建会话启动”明确为人工导向的节点会话入口：创建 Attempt 时不要求、绑定或上传节点输入；不冻结或执行输入/输出门禁；不创建输出目标、不启动自动 Runtime 执行，也不按流程端口映射流转输出。该入口只建立受当前 FlowRun 与节点 Attempt 授权的共享 Agent Workbench 草稿，后续由人工在会话中引导 AI。发送启动提示词继续保留现有 AI 主导的输入校验、门禁、输出与流程流转语义。

验收：补充平台 API 回归，证明会话启动可跳过必填输入且不产生输入绑定、门禁、输出目标或 Runtime 任务；补充 Web 回归，证明会话模式按钮无需输入即可打开节点会话草稿，提示词模式仍要求输入。运行受影响 Python/Web 静态检查、`git diff --check`、Alembic head 与任务状态唯一性检查；完成后独立提交。

完成：`CHAT` 启动模式直接创建只用于节点会话授权的 `WAITING_START_CONFIRMATION` Attempt，输入绑定、门禁策略/结果、输出目标和该 Attempt 的 Runtime 任务均为空；请求中误传的输入 URL 与门禁也不会持久化。前端会话模式隐藏输入和门禁配置，只显示人工导向说明并直接进入共享 Agent Workbench 草稿。`PROMPT` 模式继续经原输入校验、启动门禁、自动执行、输出门禁与端口映射路径流转。

### FR-116 节点运行上下文的显式选择与展示 — DONE

依赖：`FR-115`。

目标：在节点侧栏概览中统一展示当前节点上下文。待创建 Prompt 启动时，节点定义的手动 Context 与 Context 能力使用同一列表样式供用户多选、查看详情，并将当次选择冻结到 Attempt；允许不选。仅创建会话启动不应用节点 Context，进入会话后由用户自行决定上下文。已创建 Attempt 的概览只展示该轮实际冻结的上下文，自动运行和节点会话均不得回退为节点定义中的全量 Context；历史 Attempt 保留原全量 Context 语义。

验收：平台 API 回归覆盖 Prompt 的空集/选择冻结、运行请求 Context 过滤和 CHAT 的空 Context；Web 回归覆盖待创建多选、详情弹窗和已创建概览；受影响 Python/Web 检查、迁移、Alembic head、任务状态唯一性与 `git diff --check` 通过；完成后独立提交。

完成：新建 `PROMPT` Attempt 将用户选择的手动 Context 与 Context 能力版本 ID 冻结到自身，空选择不注入节点 Context；自动运行请求和后续节点会话均按该冻结子集构造系统上下文。新建 `CHAT` Attempt 明确冻结为空选择，不注入节点定义 Context。历史 Attempt 保持 `NULL`，继续按原来全量 Context 解释。待创建及已创建侧栏概览均复用 Context 列表和详情弹窗，已创建记录只显示本轮实际选择。

### FR-117 SSH Remote IDEA 工作区连接 — DONE

依赖：`FR-116`。

目标：为一级 Agent Workspace 和 FlowRun 节点会话提供同一份、由部署配置驱动的 SSH Remote 连接描述。描述必须把 Runtime 内 `/runtime/workspace/project` 工作目录映射到 Docker 宿主机持久工作区，并给出 JetBrains Gateway 可填写的主机、端口、用户和目录；未配置时维持明确的不可连接状态。不得连接可替换 Runtime 容器、暴露容器 ID、Docker Socket 或持久化凭据。

验收：平台定向回归覆盖 Agent Workspace 与 FlowRun 节点目录映射、缺失配置降级；Web 展示和复制连接信息；受影响 Python/Web 静态检查、Alembic head、任务状态唯一性与 `git diff --check` 通过；完成后独立提交。

完成：一级 Agent Workspace 与 FlowRun 节点会话共用 SSH Remote 描述器，将 Runtime 内项目目录及节点子目录安全映射到 Docker 宿主机持久 Workspace。部署方通过 `IDE_SSH_HOST`、`IDE_SSH_USER`、`IDE_SSH_PORT` 和既有宿主机根目录启用；缺失配置或无法证明路径映射时明确拒绝连接。工作台展示并可复制 SSH 命令和宿主机目录，文档说明 JetBrains Gateway 应连接宿主机持久目录而非可替换 Runtime 容器。

### FR-118 单节点与自动运行记录领域基础 — DONE

依赖：`FR-117`。

切换决策：本轮按新运行模型直接切换，不为历史数据或旧调用形态增加推断、回填或兼容分支；缺少新领域事实的
旧记录不进入自动运行机制，需要时重新创建运行记录。

目标：保留既有 FlowRun 作为单节点运行组，为每条运行记录增加明确的 `MANUAL`／`AUTOMATIC` 模式，并建立
可保存但不预置 Runtime、不创建 NodeRun 的自动运行草稿。自动草稿冻结流程快照、Environment Version、任意
起始节点以及逐节点的输入、启动提示词、Agent 预设和独立门禁 Agent 配置；草稿可按 row version 整体更新，
现有单节点运行创建、Runtime 和节点执行行为保持不变。自动草稿必须在详情和列表中投影模式、配置及就绪缺项，
且不得通过现有单节点入口启动节点。本切片不实现自动运行启动、下游调度或 Web 双 Tab。

验收：新增 migration upgrade/downgrade；平台定向测试覆盖历史/新单节点模式、自动草稿创建、更新、冻结快照、
无 Runtime/NodeRun、副作用隔离及非法节点拒绝；受影响 Python Ruff/Pyright、OpenAPI、Alembic head、任务状态
唯一性与 `git diff --check` 通过。本切片使用独立 Git commit。

完成：FlowRun 已具有明确的 `MANUAL`／`AUTOMATIC` 模式；自动运行可从任意节点创建和整体更新草稿，
冻结流程快照、Environment Version、可达节点、输入 Artifact／URL、启动提示词、主 Agent 与独立门禁 Agent
配置。草稿不会分配 Runtime、创建 NodeRun 或进入单节点启动／同步快照／人工完成路径，并对冻结的 Artifact、
能力版本和模型供应商建立删除保护。列表和详情投影草稿状态、计划与就绪缺项；未实现启动和自动调度。

### FR-119 流程工作台双运行 Tab 与记录选择投影 — DONE

依赖：`FR-118`。

目标：把流程运行工作台左栏收口为“单节点运行／自动运行”两个 Tab；记录选择是流程图运行状态的唯一投影
上下文，首次进入、刷新和切换 Tab 均不默认选中记录。选中行可再次点击或通过明确入口取消，取消只改变视图，
不停止后台执行。无选择时画布只显示中性流程定义，并允许从任意节点创建新的单节点运行组；右侧全局执行历史
移入左栏，节点侧仅保留当前 NodeRun 的 Attempt 记录。本切片不改变节点完成流转和自动调度。

完成：流程运行导航只装配唯一 Workbench，旧 `RunsPage` 已删除。左栏按单节点／自动运行分 Tab 展示记录，
进入、刷新和切换 Tab 均保持无记录选择；再次点击已选记录或“取消选择”只清除投影视图。无选择时显示中性流程
定义，可从任意节点显式创建新的单节点运行组并直接打开该节点配置。FlowRun 全局 NodeRun 历史已移入左栏，
节点侧只保留当前 NodeRun 的 Attempt 切换；自动草稿仅投影 FR-118 已冻结的就绪事实，不接入编辑或调度。

### FR-120 单节点运行组手动完成与产物流转 — DONE

依赖：`FR-119`。

目标：同一单节点运行组中每个流程节点最多一条 NodeRun，重试继续使用 Attempt。结束门禁通过后由用户显式执行
“完成节点并流转”，平台按冻结端口映射把当前输出绑定到下游输入，只把下游节点置为可配置而不自动启动；用户
点击已到达节点后沿用现有单节点表单配置并启动。未到达节点不能加入当前组，取消记录选择后从任意节点启动会
创建新的独立组。分支按流程方向展示，第一版拒绝同一组内重复进入节点的循环。

完成：单节点运行组以 FlowRun 行锁串行化节点创建和流转，同一冻结节点只保留一条 NodeRun；退回修改继续
追加 Attempt。结束门禁通过后，“完成节点并流转”只按冻结流程边创建 `WAITING_INPUT` 下游工作项，并按冻结
端口映射绑定产物，不启动下游 Agent 或门禁。真实分支可同时到达多个下游，汇聚节点合并多个上游映射且保持
唯一 NodeRun；未到达节点和同组重复启动被拒绝，流程定义循环在发布边界拒绝，运行边界另有重复到访保护。
页面点击已到达节点时复用完整单节点表单并预填映射输入，未到达节点只显示等待提示；移除重复 NodeRun 入口，
刷新后仍从持久 NodeRun 与 Artifact 事实恢复可配置状态。

### FR-121 自动运行逐节点编排与草稿页面 — DONE

依赖：`FR-119`、`FR-120`。

目标：增加“编排自动运行”入口，使用与单节点启动一致的输入、提示词、Agent、Context、能力和门禁表面配置
任意起始节点及其可达节点。已映射的后续输入只显示上游来源，未覆盖的必填输入形成就绪缺项。保存后在自动运行
Tab 生成可继续编辑的草稿；启动前完成就绪检查，启动后冻结且只能复制为新编排。本切片只完成草稿产品闭环，
不执行自动调度。

完成：中性流程工作台提供“编排自动运行”入口，可选择流程、READY Environment Version 和任意起始节点；
草稿按冻结可达图逐节点复用 URL／FILE 输入、启动提示词、主 Agent 模型、Context、能力和独立门禁 Agent 配置。
冻结端口映射覆盖的下游输入只读展示上游来源，未映射输入和缺失节点预设形成服务端就绪缺项。草稿保存采用
row version 乐观锁；启动命令幂等地把就绪计划冻结为 `FROZEN`，不分配 Runtime、不创建 NodeRun／Attempt。
FR-122 在同一冻结事务中增加唯一持久调度投递，但 Runtime 与节点执行副作用仍全部由 Worker 接管。冻结计划只读且
只能复制为新草稿，复制会重新归属输入 Artifact，不会跨 FlowRun 引用源 Artifact。

### FR-122 门禁／流转 Agent 自动调度 — DONE

依赖：`FR-121`。

目标：自动运行启动后不跳入会话，按冻结预设创建节点 Agent；独立门禁 Agent 只读取门禁上下文包并形成结构化
决定。通过后，流转 Agent 只能在冻结拓扑和端口映射允许的操作集合中选择下游，平台完成权限、类型、幂等和
状态裁决后创建下游 NodeRun，直到终点完成。人工审核、失败、取消和恢复必须形成可见终态，Agent 不得直接写
平台状态或绕过门禁。

完成：冻结命令原子投递 `START_AUTOMATIC_RUN`，Worker 幂等分配单 FlowRun Runtime 并创建起始 NodeRun。各节点按
冻结输入、Agent 预设与门禁自动执行；门禁使用独立零能力 Conversation，只读取显式上下文包并返回结构化决定。
结束门禁通过后，独立流转 Agent 仅接收冻结后继动作集合，外部 I/O 在短事务边界外执行；平台以任务 lease、Attempt
state/version CAS、冻结拓扑和端口映射再次裁决，越权、空选择或无效结果进入可见人工介入状态且不创建下游。
自动持久阶段均可由 Worker 启动／周期扫描恢复丢失投递，任务重试耗尽投影为 FlowRun／Attempt 错误事件；人工完成
命令不能绕过自动调度器，取消仍可用。终点由平台自动验收并完成 FlowRun。

### FR-123 双模式运行完整门禁与部署验收 — DONE

依赖：`FR-118`–`FR-122`。

目标：集中完成迁移矩阵、平台/Web 静态检查与测试、OpenAPI、真实单节点手动串联、自动草稿冻结、自动运行、
分支、门禁失败、人工介入、刷新恢复、Runtime replacement 和部署后 E2E；证明两种模式共享同一 Flow Version
事实、单 FlowRun 单 Runtime 和 OpenHands 原生 Conversation/Event 边界。

完成：双模式共享同一冻结 Flow Version、Environment Version、NodeRun／Attempt、Artifact 和事件投影；自动记录在
刷新后展示持久节点执行历史、门禁／流转阻断详情和安全恢复入口，人工完成不能越过调度器，取消与复制草稿保持
可用。门禁／流转失败允许按原阶段重试，Runtime 或调度交付耗尽使用独立错误语义并禁止伪装成门禁重试。迁移矩阵、
完整平台／Web／OpenAPI／架构／replacement 回归和无缓存部署均通过。部署后真实手动与自动单节点运行分别使用独立
FlowRun Runtime Session、单一 active generation 和 OpenHands 原生 Conversation/Event；自动运行完成为
`COMPLETED/ACCEPTED`，手动运行正式验收后同样完成。真实 replacement 将手动 Runtime 从 generation 1 切换至 2，
旧 generation 删除，原 Conversation ID 与全部事件 ID 保持不变。外网 Codex Provider 因部署网络无法连接
`chatgpt.com:443` 正确投影为 `RUNTIME_FAILED`；改用容器内可达的 `kiro-go` 后双模式真实链路通过。

### FR-124 运行记录显式投影与自动草稿保存反馈 — DONE

依赖：`FR-123`。

目标：流程运行工作台首次进入且未选择左侧记录时，画布只显示中性冻结流程，不投影任何节点的“当前激活”、
完成／取消状态或运行次数；只有用户显式选择单节点执行记录，或选择已经启动的自动运行记录后，才展示对应的
持久执行事实。自动运行草稿的节点配置即使仍使用页面提供的默认值，也必须在点击“保存配置”时把当前节点计划
实际写入更新请求；保存成功后在按钮附近明确显示成功及剩余就绪缺项，服务端拒绝时显示友好错误，不能只在长
侧栏底部静默失败。不得改变 FlowRun、NodeRun、自动调度、Runtime、OpenHands 或数据库契约。

验收：补充 FlowRun 工作台定向 Playwright，覆盖未选记录的中性画布、选择单节点记录后才出现执行投影、默认
首节点计划实际提交、保存成功／待补齐反馈和拒绝提示；运行 Web ESLint、TypeScript typecheck、production
build、Alembic head、任务状态唯一性与 `git diff --check`。本切片使用独立 Git commit。

完成：手动模式只有在用户显式选择左侧 NodeRun 后才把当前激活、终态和运行次数投影到冻结流程图；首次进入、
取消选择和模式切换后的画布保持中性，仍允许从节点发起新的单节点运行。自动草稿只展示配置状态，启动后的自动
记录才展示持久执行状态。自动草稿保存会把当前可见节点的页面默认计划一并写入 `node_plans`，不会再因本地计划
尚未触发字段变更而发送空对象；成功后在保存按钮旁显示已保存及剩余就绪缺项，服务端拒绝则原位显示明确错误。
定向浏览器回归覆盖中性／选中投影、首次默认计划提交、未就绪成功反馈和拒绝反馈；未改变后端、迁移、Runtime
或 OpenHands 契约。

### FR-125 节点资产页完整首屏分页 — DONE

依赖：`FR-124`。

目标：节点资产页的紧凑桌面网格在一行可显示 5 张卡片时，首屏应容纳完整的 5×5 卡片，不能因固定每页 24 条而把第 25 条提前分到第二页。不得改变节点资产数据、目录、搜索、批量选择或分页组件契约。

完成：节点资产页每页容量调整为 25，并新增浏览器回归覆盖 25 个节点在首页完整显示且不出现分页控件。

### FR-126 Context Bundle 不可变导入与自动 Manifest — DONE

依赖：`FR-125`。

目标：保持唯一业务能力类型 `CONTEXT`，在既有单个 UTF-8 文本 Context 之外，允许上传一个只含 UTF-8
`.txt`、`.md` 或 `.markdown` 文档的 ZIP 资料包。导入必须安全拒绝路径穿越、绝对路径、重复规范路径、符号链接、
非普通文件、嵌套压缩包、超限条目／深度／大小、空文件、非 UTF-8 内容和明文 Secret。系统应从 ZIP 文件名、
根 `README.md` 和文档路径确定性生成内部 Manifest：资料包名称、说明建议、可选资料入口、自然排序文档目录、
展示标题、内容哈希和显式默认冲突规则；不得要求用户上传或维护 YAML／JSON Manifest，也不得引入
`CONTEXT_BUNDLE` 能力类型。

所有资料包文档必须被确定性编译为当前 `runtime_config["text"]` 兼容的完整文本，以便既有 OpenHands
`AgentContext.system_message_suffix` 注册路径能够继续加载全部文档。原始 ZIP 仍作为不可变导入源保存，
Context 查看接口在资料包场景返回可阅读的编译文本。首个切片不实现表单中的文档重命名、排序、入口或冲突规则
编辑，也不改变运行时渲染；这些在后续 UI／发布确认切片完成。

验收：新增 Context Bundle 导入定向测试，覆盖确定性 Manifest／全量编译、根目录归一化、查看接口及安全拒绝；
运行受影响 Python Ruff、pytest、`py_compile`、Alembic head、任务状态唯一性和 `git diff --check`。完成后独立
Git commit 并停止。

完成：`CONTEXT` 导入现可接受单个 UTF-8 文本或 Context Bundle ZIP，资料包仍只发布一个不可变 Context
Version。ZIP 资料在安全校验后自动去除单一顶层目录，生成带文档路径、展示标题、内容哈希、可选 README
入口和默认“后文覆盖前文”规则的 Manifest；所有文档编译为清晰分界的完整文本，并继续经现有
`AgentContext.system_message_suffix` 路径加载。查看接口对 Bundle 返回该编译文本，原 ZIP 保留为版本来源；
未增加新能力类型、迁移或 OpenHands 私有协议。

### FR-127 Workbench 选择退出与保存反馈可见性 — DONE

依赖：`FR-126`。

目标：自动草稿保存结果必须在标题栏下方使用独立反馈条完整展示，不能被固定标题高度、Flex 收缩或下方内容
裁切。手动和自动运行记录都必须支持再次点击当前记录取消选择，并允许点击左栏空白、运行标题空白或流程图画布
空白退出当前选择；退出后关闭右侧详情并恢复中性流程图。自动运行 Tab 未选择自动记录时，流程图必须是不可交互
的只读中性定义，不能允许节点出现无效选中；选择自动草稿后才允许点击其已解锁节点配置。不得改变 FlowRun、
NodeRun、自动运行计划、Runtime、OpenHands 或数据库契约。原计划的 Context Bundle 表单编辑与资料包预览顺延为
`FR-128`。

验收：扩展 FlowRun Workbench 定向 Playwright，覆盖反馈条完整可见、手动／自动记录再次点击取消、左栏／标题／
画布空白取消选择、自动中性图拒绝无效节点点击，以及选中自动草稿后恢复节点配置；运行 Web ESLint、TypeScript
typecheck、production build、Alembic head、任务状态唯一性和 `git diff --check`。本切片使用独立 Git commit。

完成：手动节点执行记录和自动运行记录均支持再次点击取消选择；点击左栏非交互区域、运行标题区域或流程图画布
空白也会统一清除记录、节点与 Attempt 选择，关闭右侧详情并恢复中性流程定义。自动运行 Tab 未选择记录时使用
不可选的中性节点，不再响应节点点击；选择自动草稿后才恢复已解锁节点配置。自动草稿保存成功、待补齐和失败信息
改为标题栏下方的独立反馈条，长文本可换行且不会被固定标题高度裁切。未改变后端、Runtime、OpenHands 或数据库
契约。

### FR-128 Context Bundle 表单编辑与资料包预览 — DONE

依赖：`FR-126`。

目标：保持唯一业务能力类型 `CONTEXT` 与 FR-126 的安全 ZIP 导入边界，在 Web 中提供 Context Bundle 的两阶段发布体验：先由服务端解析并生成资料目录，再允许用户在表单中调整已经验证文档的展示标题、顺序和阅读入口，确认后发布同一个不可变 Context Version。资料包查看页必须展示冻结目录、入口和“全部文档均已加载”的事实，再显示编译文本；不得允许前端伪造路径、内容、哈希、文件集合或绕过全量加载规则。

验收：新增平台定向测试覆盖受限 Manifest 覆盖、完整文档集合校验、文本 Context 拒绝 Bundle Manifest 与查看投影；扩展能力仓库 Playwright 覆盖 ZIP 解析、目录编辑、确认发布和已发布资料包预览；运行受影响 Python Ruff、Context 定向 pytest、Web ESLint／TypeScript／production build、源码 Vite Context Playwright 与 `git diff --check`。本切片使用独立 Git commit。

完成：Context 表单支持 UTF-8 文本和 ZIP 资料包；ZIP 首次校验只返回服务器生成的安全目录，用户可编辑标题、顺序和入口后才用白名单 Manifest 再校验并发布。服务端仍以原始 ZIP 重新解析，要求每个已验证文档恰好一次，保留内容哈希、拒绝伪造条目，且仅接受固定的“后文覆盖前文”冲突规则；普通文本 Context 明确拒绝 Bundle Manifest。查看接口返回内容格式与冻结 Manifest，前端先展示资料目录、入口和全量加载事实，再展示完整编译文本。未新增 `CONTEXT_BUNDLE` 类型、迁移、Runtime 或 OpenHands 私有协议。

### FR-129 自动运行节点配置与单节点配置对齐 — DONE

依赖：`FR-127`。

目标：自动运行记录中的节点配置必须复用单节点运行的配置结构，包括启动方式、输入与上下文、Agent 配置、
门禁配置和执行记录，不再维护一套纵向自动配置表单。切换到自动运行 Tab 但尚未选择自动记录时，流程图仍是
可发起普通单节点运行的中性流程；只有选择自动记录后，流程图和节点配置才绑定到该记录。不得改变自动运行计划、
FlowRun、NodeRun、Runtime、OpenHands 或数据库契约。

完成：单节点与自动记录共享配置页签、输入摘要、启动提示词、Agent、门禁和执行记录组件；自动记录仅将顶部动作
替换为“保存配置”，并继续写入既有节点计划。自动记录没有会话启动计划字段，因此保留同位入口但明确禁用，避免
伪造不可持久化配置。自动 Tab 未选记录时恢复可点击的中性流程，点击节点打开普通单节点控制台；选择记录后才
显示该记录的可达范围、解锁状态和节点计划。FR-128 已在并行切片完成，两项功能合并后保持相互独立。

### FR-130 运行态投影与人工会话产出闭环 — DONE

依赖：`FR-120`、`FR-122`、`FR-129`。

目标：自动运行记录启动后，右侧不得继续显示草稿配置器；流程图和详情必须投影该自动记录自己的持久 NodeRun／
Attempt，明确区分当前执行、尚未激活、已完成和需要人工处理的节点，并为已有门禁、Runtime 或调度失败提供可操作的
查看、重试或人工输入入口。自动运行仍由平台调度，不要求用户进入会话推动正常执行。

单节点的“会话启动”升级为可完成的人工会话执行：保持 OpenHands Conversation/Event 为会话唯一事实源，平台不把
任意聊天文本猜成产物；用户必须按冻结输出合同显式提交 URL 或受管节点工作区文件引用。服务端重新校验输出字段、
类型、路径和 Attempt CAS，登记候选 Artifact 后运行既有结束门禁；通过后继续使用“确认完成”将正式产物沿冻结端口
映射流转。不得给 CHAT Attempt 启动自动 Runtime 轮询，不得让 Agent 直接写流程状态，也不得改变自动运行调度契约。

验收：平台定向测试覆盖 CHAT 输出合同、URL／文件登记、非法或缺失输出、CAS 与结束门禁；Web 定向回归覆盖自动运行
启动后的节点执行详情、未激活节点置灰、人工处理入口，以及会话节点提交产出和完成流转提示。运行受影响 Python
Ruff/Pyright/pytest、Web ESLint/typecheck/build、Alembic head、任务状态唯一性与 `git diff --check`。完成后独立提交。

完成：已启动自动记录只投影其自身持久 NodeRun／Attempt，未激活节点保持置灰，执行、等待人工、失败和完成状态在
流程图与右栏一致呈现；自动 Attempt 不再显示会被服务端拒绝的人工验收或取消动作，门禁／调度失败按既有恢复合同
展示详情和重试入口。CHAT Attempt 仍不启动自动 Runtime，也不解析 Conversation 文本；用户按冻结输出合同显式提交
全部 URL 或共享项目工作区文件路径，服务端重新校验字段、类型、HTTP(S)、路径范围和 CAS，将文件复制为不可变
Artifact，再运行冻结的完成门禁。通过后复用既有人工验收和 FR-120 端口流转；未修改数据库、自动调度或 OpenHands。

### FR-124A Agent 会话标题与最近发送排序修复 — DONE

依赖：`FR-123`。

目标：修复一级 Agent Workspace 会话在首条消息完成后仍停留于首句兜底标题，以及已有会话发送新消息后未按
最近发送活动上移的问题。标题继续遵守固定 OpenHands `1.44.0` 基线的既有架构边界：关闭不可靠的原生
`autotitle`，由 FlowWeave 一次性独立元数据任务按供应商正式协议生成展示标题，并以 generation CAS 保证
手动改名不被延迟结果覆盖；任务失败保留首句兜底且不污染 OpenHands Conversation/Event。正式 user event
被 Runtime 接受后更新 binding 活动时间，一级工作区和 FlowRun 节点会话均按该时间倒序返回。标题任务完成不得
伪造新的发送活动。

完成：标题任务支持 Chat Completions 与 streaming Responses 正式协议，失败保留首句兜底，generation CAS
保护手动改名，处理后脱敏首条消息种子。固定 OpenHands 原生 `autotitle` 关闭，源码 overlay 不再修改标题路径。
一级工作区和 FlowRun 节点会话在正式发送或重发被 Runtime 接受后更新活动时间，列表使用稳定次级键倒序；
标题元数据更新保持原活动时间。Web 仅在可见会话存在 `PENDING` 标题时轮询。

### FR-131 全量物理删除与应用层引用治理 — DONE

依赖：`FR-130`。

目标：系统中所有用户显式删除的业务资源都以数据库行真实消失为完成事实，不再用 `DELETED`、`ARCHIVED`
或 `deleted_at` 墓碑隐藏；异步外部资源清理可保留短暂删除中状态，但清理成功后必须删除账本行。移除现行数据库
全部外键约束及 ORM 外键声明，引用保护、子记录清理和删除顺序统一由应用服务显式执行。修复已取消 FlowRun 永久
删除被遗漏 Attempt 级引用阻塞的问题；顶层与节点会话、工作目录删除改为物理删除。业务执行状态、不可变版本生命周期、
审计和 Runtime generation 替换历史不因名称相似被误当作逻辑删除。

验收：新增迁移清理历史墓碑并移除全部外键；架构测试阻止 ORM 和数据库外键回归；定向测试覆盖取消 FlowRun、会话与
工作目录物理删除及应用层引用保护；运行受影响 Ruff、Pyright、pytest、迁移矩阵、Alembic head、任务状态唯一性与
`git diff --check`。完成后独立提交。

完成：顶层 Agent 会话、FlowRun 节点会话、内部门禁／流转 sidecar 会话和工作目录均以完整记录图物理删除；工作目录
存在会话引用时由应用层明确拒绝。FlowRun 永久删除显式递归清理嵌套自动运行、确认批次、会话、目录、Attempt、Artifact、
Runtime 与任务记录，遗漏的 `runtime_confirmation_approvals` 不再阻塞已取消运行删除。迁移清理历史会话／目录墓碑并移除
PostgreSQL 全部外键，ORM 元数据同步保持零外键；索引、唯一约束、检查约束及应用层引用门禁继续保留。Runtime generation
替换审计和外部资源短暂删除中状态保持原有生命周期边界。

### FR-132 FlowRun Runtime 替换误判修复 — DONE

依赖：`FR-131`。

目标：修复 FlowRun Runtime generation 替换时误选已删除或未完成的 Conversation binding，导致健康的新
generation 被错误标记为 `RUNTIME_CONVERSATION_MISSING`。替换身份探针只允许使用仍可恢复的 `ACTIVE`
Flow 节点会话；运行列表的动态 GET 不得复用恢复前的浏览器缓存。

完成：生产事故 Run 已在验证原 `ACTIVE` Conversation、外置 persistence 和 generation 2 容器身份后，以 CAS
事务恢复为 `ACTIVE`。replacement 查询现在明确排除 `PROVISIONING`、`DELETE_PENDING`、`FAILED` 以及历史
`DELETED` binding；新增回归覆盖“更早无效预留 + 后续 ACTIVE 会话”，只以 ACTIVE 原 ID 和事件身份完成
N→N+1 验证。Web 动态 API GET 使用 `no-store`，Runtime 恢复后列表不再长期显示旧故障响应。

### FR-133 Agent 会话能力数量上限移除 — DONE

依赖：`FR-132`。

目标：移除 FlowWeave 对会话 Skill、MCP、Plugin、节点 Context 和运行预设合计 30 项的人为限制。前端单选、
筛选结果批量选择和 Skill 组合不得在第 30 项静默截断；API 请求模型与领域校验不得用同一固定数量拒绝请求。
能力版本唯一性、同类型同名版本冲突、发布状态、类型、MCP readiness 和 OpenHands 原生加载校验继续生效。

验收：平台回归覆盖 31 项请求模型与领域校验；Web 定向回归覆盖新会话一次选择并显示 31 项；运行受影响
Python Ruff/Pyright/pytest、Web ESLint/typecheck/build、Alembic head、任务状态唯一性与 `git diff --check`。
完成后独立提交，并按用户要求部署到本地 Compose。

完成：前端单选、筛选结果批量选择和 Skill 组合不再按 30 项静默截断，计数只显示实际已选择／已注册项数；
Agent Workspace 默认能力、会话首发、节点 Context 和运行 Agent 预设请求模型及领域校验均移除 FlowWeave 固定数量
限制。能力版本唯一性、同类型同名冲突、发布状态、类型、MCP readiness 和 OpenHands 原生加载门禁保持不变。
本地 Compose 已用当前源码重建并统一替换 Migration、Runtime Provider、API、Worker 和 Web；实际 5173 页面已验证
新会话一次选择 31 项及当前会话从 30 项追加第 31 项。

### FR-134 流程编排端口展示名称 — DONE

依赖：FR-133。

目标：流程编排画布中的节点输入／输出端口、产物流转连线标签和连接成功提示统一优先展示节点资产定义的
展示名称，不再把供机器识别的变量名作为正常人机界面文案；历史或异常资产缺少展示名称时才回退变量名。
端口 Handle、流程映射保存载荷和后端合同继续使用不可变的 field_key，不得因展示文案改变连接身份或
已保存流程语义。

验收：流程编排定向 Playwright 覆盖节点端口、连线标签和连接提示仅显示展示名称；Web ESLint、TypeScript
typecheck、production build、Alembic head、任务状态唯一性与 git diff --check 通过。

完成：流程画布节点端口、已保存与新建产物流转连线、连接成功提示均优先使用节点资产展示名称，缺失时
回退 field_key；Handle 和保存载荷继续使用 field_key。Web ESLint、TypeScript typecheck、production
build、源码 Vite 上的定向 Playwright、唯一 Alembic head、任务状态唯一性与 git diff --check 均通过。

### FR-135 远端终端环境动态镜像 ACP-free 构建 — DONE

依赖：FR-134。

目标：修复远端终端环境发布调用固定 OpenHands 1.44.0 正式动态构建入口时，隐式采用上游独立镜像的
ACP 全量默认值，导致无 ACP 产品需求的 Environment Runtime 在 `acp-providers` 阶段额外访问 HTTP Debian
源并因远端网络返回 `NOSPLIT` 失败。FlowWeave 必须通过正式 `BuildOptions.install_acp_providers` 显式冻结
空集合，与平台 Runtime 种子既有 ACP-free 边界一致；不得修改 OpenHands 源码、生成 Dockerfile、
Runtime Provider 权限或既有 Environment Version。该构建输入必须进入最终 Runtime manifest。

验收：固定 OpenHands 1.44.0 `BuildOptions` 和 Dockerfile 空集合早退契约取证；Environment 定向 pytest
覆盖正式构建参数与 manifest；受影响 Ruff、Pyright、Python 语法、Alembic head、任务状态唯一性与
`git diff --check`；构建 linux/amd64 平台镜像并按共享代码边界更新远端 Migration、Runtime Provider、
API 和 Worker；发布新的不可变版本，确认 BuildKit 不再执行 ACP APT、版本进入 READY、Runtime
contract/probe 通过且正式 Environment API 可读。

完成：动态发布通过正式 `BuildOptions.install_acp_providers=""` 冻结 ACP-free 输入，并将该事实写入最终
镜像标签和 Runtime manifest；上游 `acp-providers` 阶段在 APT 前明确早退。同步修正环境校验器中已落后于
当前受跟踪补丁文件的精确 overlay SHA-256，并以读取真实补丁文件的测试防止再次漂移。原失败 v2 与旧会话
已按产品删除语义物理清理，因此使用正式 API 发布追加式 v3；唯一 `source-minimal` 构建 5 分 38 秒完成，
幂等重试复用同一最终镜像。v3 为 `READY`、`runtime_compatible=true`，contract/tool probe 均为 `PASSED`。
远端 Migration 退出 0，Runtime Provider/API healthy、Worker Up，四个共享进程统一运行 linux/amd64 镜像。

### FR-136 节点资产紧凑卡片布局修复 — DONE

依赖：FR-135。

目标：修复节点资产页紧凑卡片的隐式网格列与摘要选择器错误，避免长说明被挤成逐字换行并越过卡片边界。
复选框与图标、标题与说明、操作按钮必须分别占据稳定的左、中、右列；标题和说明在中间弹性列内省略，
不得改变节点资产数据、分页数量或卡片操作语义。

验收：Web ESLint、TypeScript typecheck、production build、当前源码 Vite 定向 Playwright、
`git diff --check`、Alembic head 与任务状态唯一性通过。

完成：紧凑节点卡片改为明确的三列两行布局，摘要段落选择器准确命中 `.node-list-summary p`，并以单行
省略和卡片裁切双重约束长内容。定向浏览器回归使用长说明测量段落与卡片几何边界，同时保留桌面 25 张
卡片首屏与无分页行为。

### FR-137 已保存流程校验读写模型边界修复 — DONE

依赖：FR-136。

目标：修复 `POST /flows/{flow_id}/validate` 把带数据库只读字段的流程读取投影直接交给严格写模型，导致
合法已保存流程因流程、节点、边、端口映射和门禁的 `id`／时间戳／内容哈希字段触发未捕获 Pydantic
校验错误并返回 500。校验路径必须显式构造写模型所需的业务字段，并为流程定义不持久化的门禁启动级
Agent 预设使用空预设，不得放宽公开写模型的 `extra="forbid"` 约束或改变流程读取响应。非法的已保存图仍
必须经过既有领域规则返回 `FLOW_GRAPH_INVALID`，不能被转换层吞掉。

验收：平台 API 定向 pytest 覆盖带持久化 ID／时间戳／门禁内容哈希的合法流程校验、门禁写模型重建和
非法已保存图的正常 422；运行受影响 Python Ruff、Pyright、`py_compile`、Alembic head、任务状态唯一性与
`git diff --check`。完成后独立提交并停止，不在本切片部署或继续创建远端流程模板。

完成：已保存流程校验显式从读取投影重建严格 `FlowWrite`，只选择公开写合同字段，并为不持久化的门禁
启动级 Agent 预设补空对象；读取响应和 `extra="forbid"` 均保持不变。合法持久流程校验恢复为 200，数据库
中的非法自环仍由领域校验返回 `FLOW_GRAPH_INVALID` 422。共享平台镜像已更新部署，Migration 退出 0，
API／Runtime Provider healthy、Worker Up；原先稳定返回 500 的远端流程现返回
`{"valid":true,"errors":[]}`。

### FR-138 环境配置终端文本选择修复 — DONE

依赖：FR-137。

目标：环境配置终端与 Agent 会话终端同样使用持久 tmux，并开启 xterm 鼠标上报以支持滚动历史。普通左键拖拽不得再被转发到 PTY 后清除浏览器选区；必须使用 xterm 的公开 Buffer/selection API 保留选区，使认证链接等终端文本可复制，同时保留 Shift 强制选择、滚动、键盘输入、终端连接保活和发布语义。

验收：环境配置终端定向 Playwright 覆盖启用鼠标上报后的普通拖拽选区、复制内容以及不向 PTY 转发鼠标事件；Web ESLint、TypeScript typecheck、production build、Alembic head、任务状态唯一性与 `git diff --check` 通过。构建 linux/amd64 Web 镜像，仅重建远端 Web 服务并验证带 `/flowweave` 前缀的静态资源和终端交互。

完成：环境配置终端现使用与 Agent 会话终端相同的 xterm 公开 Buffer/selection API，在 tmux 鼠标上报开启时捕获普通左键拖拽并阻止该手势进入 PTY。Shift 拖拽、滚动、键盘输入、连接保活和发布语义不变。新增浏览器回归确认鼠标序列不转发且选区可复制；远端仅更新 Web 镜像，新的内容哈希静态脚本与本机构建一致。

### FR-139 Web 前缀部署静态资源路径回归修复 — DONE

依赖：FR-138。

目标：公网 FlowWeave 部署固定在 `/flowweave/` 前缀下。Web Dockerfile 未显式传入构建参数时必须默认生成带 `/flowweave/` 前缀的 Vite 静态资源 URL，不能生成会落到根站点 FastGPT 的 `/assets/*`。本地 Vite 开发仍可保持根路径；Docker Nginx 同时兼容前缀与直接根路径访问。

验收：前缀生产构建的 HTML 只引用 `/flowweave/assets/*`；替换远端 Web 后公网 HTML、前缀 JS/CSS、FlowWeave API 和 FastGPT 登录页均可访问，根路径错误 JS 请求不再是页面依赖。仅更新 Web 镜像并独立提交。

完成：Web Dockerfile 的 `VITE_BASE_PATH` 默认值改为 `/flowweave/`。生产 HTML 现在引用带部署前缀的静态 JS/CSS；本地 Vite 开发仍在未设置该变量时使用根路径。远端仅替换 Web 镜像，公网浏览器已验证应用外壳可装配。

### FR-140 FlowRun 快照图编排交互与样式一致性 — DONE

依赖：FR-139。

目标：流程运行中的冻结快照图必须复用流程编排的节点、端口、控制流边和产物流转边视觉规格；用户可以在运行页自由拖拽节点并平移、缩放画布，但这只调整当前浏览器视图，绝不改写冻结 Snapshot 或流程定义。运行状态、节点选择和只读连线语义继续保留。

完成：运行快照图改为使用编排页同款节点卡片、可见端口和 `flow-direction-edge`／`flow-mapping-edge` 样式；节点位置由浏览器内存维护，状态刷新与选择不会重置已拖拽布局，Snapshot 内容仍完全只读。定向浏览器回归覆盖控制/产物流转边、可见端口与节点拖拽。

### FR-141 FlowRun 节点配置侧栏统一 — DONE

依赖：FR-129。

目标：单节点运行与自动运行草稿的节点配置侧栏必须使用同一个前端面板壳，统一标题、启动方式、提示词执行四个配置页签、内容滚动和保存反馈位置；两种运行方式只通过注入的内容与动作表达业务差异。单节点保留可用的会话启动与开始执行动作；自动草稿继续只支持提示词执行、保存节点计划且不改变自动调度、Runtime、OpenHands 或数据库契约。

完成：新增唯一 `NodeConfigurationPanel`，手动节点控制台和自动运行草稿编辑器均由其装配。自动草稿通过受控参数禁用会话启动，并继续提供既有保存、输入、Agent、门禁与执行记录内容；手动面板保持原有会话启动、输入校验和错误反馈。新增浏览器断言确认两个入口均渲染同一受测面板壳。

### FR-142 Web 前缀部署 API 基址空值回归 — DONE

依赖：FR-139。

事故与根因：FR-139（`7667c4d`）将 Docker 生产构建的 `VITE_BASE_PATH` 默认值从 `/` 改为
`/flowweave/`，修复了静态 JS/CSS 被根站 FastGPT 接管的问题；但 Dockerfile 仍无条件声明
`VITE_API_BASE_URL`。未传构建参数时 Vite 将它编译为空字符串。前端原先使用
`import.meta.env.VITE_API_BASE_URL ?? deploymentBasePath`，而空字符串不是 nullish 值，因而覆盖了
`/flowweave`。浏览器错误请求根域 `/api/v1/node-assets`，被 FastGPT 返回 404；React Query 将请求
失败降级为默认空数组，页面误显示“0 个节点”。这不是资产、流程、运行、Workspace 或 PostgreSQL 数据删除。

数据取证：事故发生时远端 PostgreSQL `node_assets=3`、`node_io_fields=38`、
`node_executor_configs=12`、`flow_nodes=9`、`flow_runs=2`；受保护的 FlowWeave API
`/flowweave/api/v1/node-assets` 返回三条完整资产，而真实浏览器网络记录确认错误的根路径
`/api/v1/node-assets` 返回 FastGPT HTML 404。普通 Web 镜像替换没有数据库凭据、迁移或卷删除操作，
不得将“空列表”叙述为数据丢失或尝试从镜像包恢复数据库。

预防与完成：API 基址改为真值回退 `VITE_API_BASE_URL || deploymentBasePath`，使未设置和空字符串都
使用 Vite `BASE_URL` 推导的部署前缀；显式非空 API 覆盖继续生效。新增前缀部署浏览器回归：以
`VITE_BASE_PATH=/flowweave/ VITE_API_BASE_URL=''` 启动 Web 时，节点资产页必须请求
`/flowweave/api/v1/node-directories` 和 `/flowweave/api/v1/node-assets`，并渲染返回资产。
今后所有非根路径 Web 部署必须同时验收 HTML 静态资源**与**至少一个真实 API 请求的完整前缀；
`VITE_*` 变量的空字符串必须视为未配置，不能使用 `??` 覆盖部署默认值。

### FR-143A Agent 工作台新会话原生能力可见性 — DONE

依赖：`FR-143`。

目标：新建 Agent 会话尚未创建 OpenHands Conversation 时，`/` 能力菜单也必须展示已由固定 Runtime 提供的原生能力，而不能被“未加载命令或 MCP”的注册能力空态遮蔽。每项原生能力必须按其真实生命周期标记可调用性；当前 `压缩上下文` 在首条消息创建正式 Conversation 前只读展示，不能被插入或调用。命令与 MCP 的加载状态保持独立展示，为后续原生能力按同一模型扩展入口。

完成：Composer suggestion 增加可调用状态。新会话的 `/` 菜单现在展示禁用的 OpenHands 原生 `/condense`，明确说明“首条消息创建 OpenHands 原生会话后可调用”；已有可写空闲会话仍可按原路径调用，运行中的会话同样只读展示。命令/MCP 尚未加载的提示与原生能力分区并列，避免将两类能力混为一谈。

验收：Web TypeScript typecheck、ESLint、production build，以及定向 Playwright（新会话同时显示禁用的原生压缩、独立命令/MCP 空态和能力管理入口）通过；`git diff --check` 通过。本切片不修改 Runtime、OpenHands API、会话持久化或 FlowRun 契约。

### FR-143 节点标准输出路径去耦与候选文件受控预览 — DONE

依赖：`FR-142`。

目标：执行节点会话只接收冻结输出槽位的 `field_key`、展示名称、说明与 `URL`／`FILE` 类型；不得在
系统后缀、输出合同或 Skill 指令中披露节点持久目录、Artifact 路径、下游消费者或流转规则。作为现有
Finish JSON 兼容桥，FILE 只能提交相对于当前工作目录的规范相对 POSIX 路径；Runtime 适配器仅在服务端把
它解析到受管 Attempt 工作区，拒绝绝对路径、`.`／`..` 和越界形式。该兼容桥不是新的长期 Tool 协议：后续
必须替换为固定 OpenHands 原生 Tool/MCP 的受管输出提交能力。

候选 FILE 输出在会话中必须可点击预览，但浏览器不得把 Agent 返回的路径直接当作文件 URL。FlowRun 节点宿主
须以已冻结 FILE 槽位、当前 Attempt 的服务端工作目录、普通文件／非符号链接、预览大小与 MIME 推断重新校验
后提供 inline 响应；URL 候选保持原有安全新窗口打开。该预览只证明候选文件当前可读取，不登记 Artifact、
不写入门禁结果、不决定流转，也不改变“正式 Artifact 只能由平台接受服务登记”的后续目标。

后续拆分：`FR-144` 建立候选输出持久化与受限读取；`FR-145` 将结束门禁后的 Artifact 创建改为平台接受服务
对已选候选的显式晋升；`FR-146` 将动态下游建议与平台流转裁决进一步分离。三个切片均不得让执行 Agent、
审阅 Agent 或其 Conversation 直接写 Artifact、绑定或流程状态。

完成：执行 Agent 的可见输出合同已移除 `workspace_root`、节点持久目录和目录细节，只保留字段名、展示名称、
说明和类型；FILE 的 Finish JSON 只接受规范相对路径，并在 Runtime 内部解析为受管 Attempt 路径以兼容现有
后续下载逻辑。节点会话中的候选 FILE 现提供“预览”链接，服务端按冻结 FILE 字段、Attempt 工作区、普通文件、
非符号链接和 25 MiB 限制复核后以 sandboxed inline 响应返回；它不创建 Artifact 或改变门禁／流转。
自动化服务层回归因本机 Docker 守护进程不可用、无法创建测试 PostgreSQL 而未执行；适配器输出回归、Python
语法／Ruff、Web TypeScript／ESLint 和 `git diff --check` 已通过。

### FR-144 候选输出受限读取与完成态协调 — DONE

依赖：`FR-143`。

目标：将未接受 FILE 候选的受限预览与实际 FlowRun 共享项目根对齐。候选路径继续只能是冻结 FILE 槽位提交的
规范相对 POSIX 路径；服务端必须以当前 Attempt 已授权的共享项目根重新校验普通目录、非符号链接、普通文件、
范围和大小，且不得将候选读取登记为 Artifact、门禁结论或流转结果。Runtime 的私有 FILE 解析根必须使用实际
冻结的 Agent 工作目录，而不是已弃用的节点持久目录。

同时修复无 wake-up 通知或 wake-up 通道暂不可用时无法再次观察 OpenHands 正式 Finish 生命周期的问题：Worker
必须以有界、幂等的 REST 轮询补偿进入既有状态机，由该状态机决定候选输出、门禁、Artifact 晋升和 FlowRun
状态；不得直接改写 Attempt、Artifact 或流程状态。FR-145 仍负责把结束门禁后的 Artifact 创建明确收敛为平台
接受服务对已选候选的晋升，FR-144 不扩展候选的持久化或自动晋升边界。

完成：候选 FILE 预览现在从已授权 FlowRun 共享项目根重新校验并读取，继续拒绝路径穿越、符号链接、非普通文件、
越界解析和超限内容。自动执行的私有 FILE 输出解析根由实际冻结 Agent 工作目录提供，且仍不会出现在执行 Agent
可见合同中。每次 Conversation wake-up 无通知或不可用时，Worker 都会按 Attempt 版本和 wake-up 序号幂等投递一
次 `POLL_RUNTIME` REST 协调；正式 FinishAction/Observation 继续由既有输出、门禁和流转状态机处理，未直接
写入 Attempt、Artifact 或流程状态。

### FR-145 终态输出合同恢复与共享项目文件准备 — DONE

依赖：`FR-144`。

目标：Worker 或 Runtime 适配器进程重启后，已完成 OpenHands Conversation 的正式 FinishAction 必须继续使用
Attempt 冻结的输出字段、类型和 FlowRun 共享项目根解析。该私有恢复合同不得进入 Agent 可见提示或公开 API；
它只用于重建正式 Finish 的候选输出并交给既有结束门禁与 Artifact 准备状态机。FILE 输出准备必须与候选预览
使用同一受管项目根，继续拒绝绝对路径越界、符号链接和未声明字段；不得用数据库补丁伪造 Attempt、Artifact
或流程状态。

完成：Worker 现在在每次轮询时从冻结 Attempt 与已绑定 Conversation 重建私有输出合同；OpenHands 适配器也把
该合同随瞬态 RuntimeHandle 保留，因此进程重启不会把已持久化 FinishAction 的有效输出解析为空。FILE 的
Finish 路径与候选预览统一限制在 FlowRun 共享项目根，仍由既有状态机下载、准备与校验，未直接修改流程或
Artifact 记录。

### FR-146 自动运行终态输出受限重试 — DONE

依赖：`FR-145`。

目标：自动运行因已修复的 `RUNTIME_OUTPUT_MISSING` 进入 `END_BLOCKED` 后，允许操作者通过既有“重试当前阶段”
动作恢复一次受限协调。服务端只接受 `AUTOMATIC_RUNTIME_DELIVERY_FAILED` 且原始错误明确为该缺失输出类型的
`END_BLOCKED` Attempt；它必须以版本 CAS 恢复 `EXECUTING/RUNNING` 并投递一次幂等 `POLL_RUNTIME`，再由正常
Finish、Artifact、门禁和流转状态机决定结果。其他运行时失败、门禁失败和状态均必须继续拒绝，且不得直接
修改 Artifact 或 FlowRun 状态。

完成：既有重试入口现仅为上述可判定的自动运行输出缺失失败恢复 `EXECUTING/RUNNING`，并以 Attempt 新版本
投递有界 `POLL_RUNTIME`。自动运行页面也为该安全错误显示“重试当前阶段”；其他 Runtime 和门禁错误保持
不可重试。

### FR-147 目录、认证和环境版本维护操作 — DONE

依赖：`FR-146`。

目标：补齐产品维护面的受控删除与可追溯版本说明。节点目录删除不得丢弃节点资产或子目录；Agent 工作区目录
与文件删除必须继续由授权工作区范围、冻结会话目录和附件保护约束；认证管理支持一次性删除多个精确 ID；
终端环境发布可选记录不可变版本说明，历史版本不得被后续请求改写。

完成：节点目录删除会将直接节点与子目录提升到父级并在同名冲突时 fail closed；Agent 会话目录和文件栏提供
确认后删除，其中只允许当前范围的普通文件或空目录，私有附件、隐藏路径、符号链接和工作区根继续拒绝。认证
管理增加当前页选择与批量删除，服务端锁定并校验完整 ID 集合。Environment Version 新增可选 description 字段、
迁移和发布表单提示，并在版本历史中展示；重复发布已冻结版本不会覆盖其说明。

### FR-148 维护操作 CLI 与 Skill 交付 — DONE

依赖：`FR-147`。

目标：将 FR-147 的受控删除与版本说明能力暴露为可审查的 FlowWeave CLI 快捷命令，并更新随仓库发布的页面
Skill，使执行者先读取真实 ID、用 `--dry-run` 审核请求，并遵守目录提升、工作目录引用、文件范围与版本不可变
约束。

完成：CLI 新增节点目录删除、认证 CRUD/批量删除、Agent 工作目录与文件删除快捷命令；环境发布支持可选
`--description`。CLI 测试覆盖部署前缀、请求体与文件范围 query。平台基准、节点、Agent Workspace 与环境 Skills
均补充了实际命令和删除/不可变性边界；不会引导直接访问 Docker、数据库或 Runtime。

### FR-149 FlowRun 运行画布标题收口与节点选择反馈 — DONE

依赖：`FR-148`。

目标：移除 FlowRun 运行工作台中与左侧运行栏重复的主标题、运行摘要和状态区，使流程快照图优先占用主体可视区域；保留返回运行列表、快照同步、终态删除和既有运行操作。画布节点被选中时必须以高对比边框、外圈与明确的“已选中”标识呈现，不能只依赖右侧配置栏标题判断。不得改变 FlowRun、NodeRun、自动调度、Runtime、OpenHands 或数据库契约。

验收：补充 FlowRun Workbench 定向 Playwright，覆盖重复主标题不渲染、返回入口保留，以及单击节点后画布内出现明确选中反馈；运行 Web ESLint、TypeScript typecheck、production build、Alembic head、任务状态唯一性与 `git diff --check`。本切片使用独立 Git commit。

完成：运行工作台已移除与左侧栏重复的主标题、摘要和状态区；返回列表、手动快照同步及终态运行的永久删除仍保留在紧凑工具栏中。选中的流程节点以深色边框、外圈、阴影和“已选中”徽标反馈，右侧栏不再是唯一判断依据。

### FR-150 工作区批量维护 CLI 与 Skill 同步 — DONE

依赖：`FR-149`。

目标：将节点目录批量删除、Agent Workspace 文件／目录树批量删除、FlowRun 节点会话工作区批量删除和
FlowRun 逻辑工作目录删除接口同步到可审查的 FlowWeave CLI 快捷命令，并更新对应页面 Skill。所有删除命令
必须使用精确 ID 或路径、支持 `--dry-run` 审核最终 DELETE URL、范围 query 与 JSON 数组请求体；不得绕过平台
直接操作 Runtime、宿主机或数据库。

完成：`@flowweave-ai/cli` 升级至 `0.1.3`，新增 `node-directory delete-many`、
`run workspace-delete` 和 `run work-directory-delete`，并将 `agent file-delete` 切换到可重复 `--path` 的批量
接口，保留单路径调用方式。节点资产、Agent Workspace 与 FlowRun 工作台 Skill 已同步递归删除、引用保护、
范围校验和单目录提升／批量递归语义差异。CLI 仅映射公开平台 API，未修改 Runtime 或 OpenHands 契约。

### FR-151 npm 用户级全局安装路径 — DONE

依赖：`FR-150`。

目标：环境配置终端、FlowRun Runtime 和默认 Agent Workspace Runtime 均应把 npm 全局包安装到各自持久
HOME 下的 `.local`，并让交互终端、Agent Server 及其子进程默认发现 `.local/bin`，无需用户重复执行
`export`，同时不得覆盖自定义镜像原有 PATH。

完成：Environment Setup 容器使用 `/root/.local`，全部 Agent Runtime 使用
`/home/flowweave/.local` 作为 `NPM_CONFIG_PREFIX`；两者映射同一环境／工作区持久 HOME 语义。交互 Shell
和 Agent Server 入口只在启动时把 `$NPM_CONFIG_PREFIX/bin` 前置到镜像原 PATH。FlowRun 与默认 Agent
Workspace 继续共用受管 Runtime 启动边界，均继承该配置。

### FR-152 FlowRun 节点会话暂停状态收敛 — DONE

依赖：`FR-151`。

目标：修复 OpenHands 原生 Conversation 已明确进入 `paused`，但 FlowRun NodeAttempt 因中间并发状态转换未落库仍为 `EXECUTING/RUNNING` 时，页面显示已暂停而“继续”被平台 `VERSION_CONFLICT` 拒绝的问题。不得将普通运行中、状态未知或传输失败的会话误判为已暂停；不得弱化 generation、Attempt 状态或 CAS fencing。

完成：节点会话恢复前仅在同一受权 Conversation 的原生 `input_readiness.execution_status` 精确为 `paused`、且 Attempt 仍为 `EXECUTING/RUNNING` 时，使用既有 state-version CAS 先补写 `PAUSED/PAUSED`、`ATTEMPT_PAUSED` 审计事件和 FlowRun 等待状态，再走既有恢复链路。CAS 未命中、任何非 `paused` 原生状态和原有暂停以外状态继续 fail closed。定向回归覆盖受控收敛后的恢复、审计／唤醒任务，以及原生 `running` 状态继续拒绝。

### FR-153 FlowRun 执行记录拷贝 — DONE

依赖：`FR-152`。

目标：在 FlowRun 工作台的单节点运行和自动运行记录列表提供受控“拷贝”。单节点副本仅从首个 Attempt
重建启动配置、直接人工输入副本、Agent、上下文、门禁及已选择的提示词／Skill 启动配置；自动记录副本
继续归属同一父 FlowRun，并以独立可编辑草稿冻结原计划和输入副本。两类副本都不得复用输入 Artifact
标识，也不得携带 OpenHands Conversation、Runtime phase、输出合同、产物、门禁结果、错误、验收或执行历史。

完成：新增嵌套自动记录和单节点记录的复制命令与工作台入口。自动副本保留 `parent_flow_run_id`，刷新后
仍显示在当前 FlowRun 的自动记录列表；单节点副本创建新的记录、Attempt 和人工输入 Artifact，并回到既有
启动前状态机。浏览器会选中刚创建的副本，页面明确说明拷贝不包含会话、输出或结果。

### FR-154 执行记录拷贝命名确认 — DONE

依赖：`FR-153`。

目标：单节点运行和自动运行记录点击“拷贝”后，先展示可编辑的副本名称与明确确认动作；取消不得创建记录。
单节点副本必须持久化并展示该名称，自动副本继续使用同一名称作为新草稿的 `FlowRun.name`。两类副本仍只复制
初始配置和独立输入，不带入会话、输出、产物、门禁结果或执行历史。

完成：两类“拷贝”入口均先打开命名确认对话框，副本名称默认附加“副本”、可编辑且必须确认才创建；取消不会写入。
单节点记录新增可选持久名称并在列表中优先展示，自动副本继续使用确认名称作为新草稿名。前端请求、服务端验证、
复制审计和浏览器回归均覆盖两种记录类型。

### FR-155 执行记录 Command／Shift 多选删除 — DONE

依赖：`FR-154`。

目标：FlowRun 工作台的单节点运行与自动运行记录支持 Command/Control 切换选择及 Shift 连续范围选择。多选只
用于批量删除；“拷贝”始终只针对最后点击的单条记录。单节点多选必须继续沿用现有运行中不可删除保护，任一
选中记录不满足删除条件时不得批量删除；自动记录则保持原有逐条删除的服务端状态语义。删除后清空选区。

完成：两类记录均以 Command/Control 切换和 Shift 区间选择展示选区，删除按钮会显示选中数量并依次删除
精确记录。单节点选区中包含运行中记录时，删除继续禁用；拷贝与右侧详情始终跟随最后点击记录，不会复制整组
选区。复制、新增自动记录、切换运行或完成删除后会收敛为单一选区或清空，避免残留选择。

### FR-156 运行方式语义与三类记录统一 — DONE

依赖：`FR-155`。

目标：将原“单节点运行”统一命名为“逐步运行”，将原“自动运行”统一命名为“连续运行”，并把立即进入人工
节点会话的方式独立为“直接启动”。逐步运行与连续运行必须共用节点执行、开始／完成门禁、隔离审查 Agent、
平台事件和产物流转；两者只在完成门禁通过后的后继节点启动策略上不同：逐步运行自动验收并创建下游待配置
记录，但不自动启动下游，连续运行继续由流转 Agent 选择并自动启动后继。逐步运行必须先保存完整初始配置并在
左侧生成记录，再由用户点击该记录的“启动”；直接启动仍可立即进入会话，并以独立记录展示。左侧固定分为
“逐步运行／连续运行／直接启动”三类，右侧继续复用统一面板壳且不再二次切换启动方式。

完成：工作台左侧已拆为三类记录，逐步与连续记录保留 Command／Shift 多选删除和最后点击单条拷贝，直接启动
记录独立展示且不提供拷贝。逐步配置保存时冻结输入、提示词、Agent 和门禁并创建待启动记录，启动时禁止覆盖
已冻结提示词；完成门禁通过后平台自动验收当前节点并创建下游 `WAITING_INPUT` 记录，用户配置并启动后才继续。
连续运行继续使用相同门禁与审查事实，并由既有流转 Agent 自动推进。直接启动创建独立 `HUMAN_CHAT` NodeRun，
可与同节点逐步记录并存且不占用图流转槽。为兼容历史 API／旧记录，只有带
`STEP_RUN_CONFIGURATION_SAVED` 审计事件的新逐步记录启用自动验收，下游返工 revision 会继承该语义。

### FR-157 会话文本引用附件化 — DONE

依赖：`FR-156`。

目标：用户在 Agent Workspace 或 FlowRun 节点会话中选中既有提问或回复文字时，可将其加入当前输入。编辑器中的
引用须与图片、文件附件使用同一紧凑 chip 交互，支持移除和排队恢复；发送后，用户消息必须仅显示紧凑“会话引用”
卡片，不能把已选原文展开为消息正文。OpenHands 继续持有原生消息／事件事实，FlowWeave 不创建消息副本。

完成：前端以正式 event ID 和选中文本提交受限 `references`；服务端将引用上下文附加到同一 OpenHands 原生
用户消息，并在事件读取投影时去除该内部上下文、返回引用元数据。会话流把元数据渲染为与附件同类的紧凑卡片，
原文只保留在卡片 title 中。引用与普通附件可组合，草稿、首条消息恢复、排队编辑和节点会话路由均保留该字段。

### FR-158 会话引用内容预览 — DONE

依赖：`FR-157`。

目标：已发送消息中的“会话引用”附件卡片必须可点击查看所选原文，并能够使用引用中保存的正式 event ID 定位
回当前会话中对应的原始消息；预览不展开到消息正文，也不新增后端存储或会话事件副本。

完成：引用卡片改为可访问按钮；点击后在只读预览中展示保留的所选文本，支持 Esc、遮罩或按钮关闭。预览提供
“定位原消息”，仅依据已投影事件的正式 ID 平滑滚回源消息。引用卡片继续保持附件式紧凑展示。

### FR-159 Runtime Provider 规格哈希兼容与 Agent Runtime 恢复 — DONE

依赖：`FR-158`。

目标：修复 Runtime Provider 请求模型新增可选空字段后，既有 FlowRun／Attempt 与 Agent Workspace 容器因
不可变规格哈希发生非语义漂移而被错误拒绝的问题。新容器使用不受可选空字段影响的稳定哈希，同时只兼容
新增 `node_attempt_id` 前后的明确历史 Runtime schema，真实 owner、镜像或规格变化继续 fail closed。统一
Agent Runtime 的物理健康态为 Docker `RUNNING`，并在逻辑镜像已更新而旧 generation 仍残留时完成旧资源
删除和 N+1 创建，不改写历史 OpenHands Conversation 或其工作目录。

完成：Agent Runtime 新规格哈希忽略顶层可选空字段，Runtime Provider 仅额外接受新增
`node_attempt_id` 前后的两个已知完整 schema 哈希；未知字段和真实规格漂移仍拒绝。Agent Workspace 健康
查询改用物理 `RUNNING`，镜像漂移恢复会先删除旧 generation 并从外置状态创建单调递增的 N+1。历史绑定
继续使用其冻结工作目录，不猜测迁移 OpenHands Conversation。

### FR-160 记录级 Runtime Workspace 根目录 — DONE

依赖：`FR-159`。

目标：同一条执行记录中的多个节点共享一个服务端推导的记录级根目录；节点不再把
`/runtime/workspace/<node>/sessions/<attempt>` 当作项目根。FlowRun 的项目、OpenHands
workspace、FlowWeave 文件与输入输出附件均按记录 UUID 隔离并挂载到
`/runtime/workspace/<record-id>`，不同记录之间保持独立。节点 Runtime 仍可拥有自己的
状态与能力目录，但共享所属 FlowRun 的记录项目目录；历史旧路径继续只读兼容，不隐式搬迁。

完成：新增记录根路径解析、共享项目挂载和规格字段；节点会话、终端、附件、文件 API、输出
合同与 OpenHands reload 均携带并校验记录根；Agent Workspace 也将其持久项目提升为 workspace
记录根。新增跨节点共享与部分规格拒绝测试，保留 UUID、租户、符号链接和权限校验。

验收：受影响 Python `py_compile`、Ruff format/check、OpenHands 定向 pytest（95 passed）、
`git diff --check` 通过；容器/数据库定向测试因本机 Docker daemon 未运行无法执行，未伪记为通过。
唯一 Alembic head 未变，任务状态无 `CURRENT`。

### FR-161 嵌套自动记录与历史 Runtime 规格兼容 — DONE

依赖：`FR-160`。

目标：允许嵌套自动记录在自己的 Attempt Runtime 中运行，同时使用父 FlowRun allocation 下按记录 UUID
隔离的项目目录；历史 FlowRun Runtime 规格缺少记录字段时可继续重连，尚未创建记录的 FlowRun 预置
Runtime 使用项目根，并继续校验 allocation marker、权限、记录目录和状态挂载的完整性。

完成：共享项目规格校验改为验证显式项目 allocation owner 的 UUID 与 allocation 根目录一致，保留
记录目录 `/runtime/workspace/<record-id>` 的独立 bind mount；历史旧路径和缺少 `project_record_id` 的
持久规格继续走兼容挂载，尚未绑定记录的 FlowRun Runtime 不再要求不存在的记录目录；历史旧路径在
进入或确认节点会话时按 FlowRun allocation 幂等恢复 Runtime。恢复激活时仅对物理资源缺失或已停止的
stale active generation 清除旧指针，仍运行的 generation 继续触发 fencing。新增父 allocation／子记录
回归覆盖，并将原 Attempt Runtime 挂载断言更新为记录级路径。

验收：受影响 Python `py_compile`、Ruff、定向 Runtime Provider 规格单测和 `git diff --check` 通过；
涉及 Docker/数据库的完整定向 pytest 因本机 Docker daemon 未运行、Testcontainers PostgreSQL fixture
无法启动而未执行断言，未伪记为通过。

### FR-162 记录级工作目录会话绑定约束 — DONE

依赖：`FR-161`。

目标：数据库对 Agent Conversation binding 的工作目录约束必须接受当前记录级 Runtime 根
`/runtime/workspace/<record-id>` 及其子目录，同时继续接受历史 `/runtime/workspace/project` 路径。

完成：新增 `0097_record_workspace_binding_path` 迁移并同步 ORM 检查约束；补充记录 UUID 工作目录绑定回归。
远端故障日志确认此前所有新 Attempt 均在 binding insert 阶段被旧约束拒绝，返回的通用 `DATA_CONFLICT`
并非重名或重复关联。

验收：受影响 Python `py_compile`、`git diff --check` 通过；本机缺少 SQLAlchemy 且 Docker daemon 不可用，
未运行数据库行为测试，部署后使用远端 PostgreSQL 迁移和真实启动请求复验。

### FR-163 FlowRun 启动失败反馈 — DONE

依赖：`FR-162`。

目标：逐步运行和连续运行的启动请求失败时必须保留并展示服务端错误，不能因未处理的 Promise rejection
让按钮恢复后表现为无响应。

完成：为两类启动调用补充失败处理，在启动请求异常时显示原始 API 错误信息，同时保留现有刷新和忙碌状态收尾。

验收：受影响 Web TypeScript/ESLint/production build、`git diff --check` 与任务状态唯一性通过；远端仅更新
Web 后，真实逐步运行 `confirm-start` 返回 200，Attempt 进入 `EXECUTING`，记录级 Conversation binding
以 `/runtime/workspace/<record-id>` 激活且深层会话页可进入；API、Runtime Provider 继续健康。

### FR-164 手动暂停中断事件展示收口 — DONE

依赖：`FR-163`。

目标：OpenHands 在用户手动暂停工具调用时会写入用于补齐工具调用历史的合成 `AgentErrorEvent`；该事件不得被
误显示为“本轮没有生成回复”或模型配置错误，也不应额外显示暂停提示。真实 Conversation／Agent 错误继续保留
原有失败展示，OpenHands 正式事件与恢复语义不得改写。

完成：Runtime 适配器补齐 `AgentErrorEvent.error` 和正式 classification 投影；Web 仅对固定 OpenHands 明确标记
“工具调用因会话暂停而中断”的合成事件静默隐藏，暂停状态仍由原生 execution status 驱动底部“已暂停”和继续
按钮。新增适配器投影断言，并在既有 Agent Workspace 浏览器场景加入暂停合成事件与无错误卡片断言。

验收：适配器定向 pytest（2 passed）、Python `py_compile`、Ruff、Web ESLint、TypeScript typecheck／production
build、`git diff --check` 与任务状态唯一性通过；唯一 Alembic head 为 `0097_record_ws_path`。定向 Playwright 因
本地 API 未启动，登录后的 `/api/v1/auth/me` 代理连接失败并在导航前超时，未执行暂停断言、未伪记为通过。

远端发布：commit `2f2311003b4cfd058e89d317279ebb0a5c13c144` 以 commit 绑定源码包发布至
私有生产环境；源码包 SHA-256 为
`b749ae63182c543c85ccc6cdfcd041dd493f5c33f2b612483d635a7486e103ca`。Platform／Web 镜像分别为
`sha256:61440f3f8bef14654309137548b0db2008df4dea5a1eea6158828182486bb66b` 和
`sha256:1b4d3e7644b5eea27ed9a54a49e5b9c4b173072000754fe758d71086d94fb434`，均为 `linux/amd64`；Migration
`Exited (0)`，API 与 Runtime Provider healthy，Worker 与 Web 为 Up。内外网 `/flowweave/`、公网 Agent
深层路由、静态 JS 和 FastGPT `/login` 均返回 200，浏览器登录态 API 请求使用 `/flowweave/api/v1/...`。
真实暂停浏览器验收未执行：既有 Agent Workspace Runtime 将 `/runtime/workspace` 挂载为只读，新会话创建
工作目录时由 OpenHands 抛出 `Errno 30` 并返回 502；该环境阻塞与本切片暂停事件展示无关，未伪记为通过。

### FR-165 流程节点目录折叠与顶部导航间距 — DONE

依赖：`FR-164`。

目标：流程编排左侧节点资产按现有目录路径提供独立的展开／收起入口，目录标题显示节点数量，折叠仅隐藏该目录
节点且不影响搜索、拖拽或点击添加。顶部一级导航与品牌区之间增加起始留白，并适度扩大桌面 Tab 间距，使首个
Tab 与 Agent 会话左栏边界更协调；窄屏继续按现有断点收紧。不得改变节点目录、流程定义或导航路由契约。

完成：节点资产目录标题改为带文件夹、展开状态和数量的可访问按钮，各目录默认展开且可独立折叠；节点按钮仍
保留既有拖拽与点击添加行为。桌面主导航增加起始偏移和 Tab 间隔，1260px 与 1080px 断点逐级恢复紧凑布局。
新增流程编排浏览器断言覆盖目录的 `aria-expanded`、隐藏与恢复；未修改平台 API、Runtime 或 OpenHands。

验收：Web ESLint、TypeScript typecheck、production build、Alembic head、任务状态唯一性与
`git diff --check` 通过。定向 Playwright 因本地 Web／API 服务未运行未执行目标断言，未伪记为通过。

### FR-166 Agent 会话 Runtime 身份与节点 Runtime 丢失恢复 — DONE

依赖：`FR-165`。

目标：独立 Agent 会话的项目根严格按当前用户绑定为 `/runtime/workspace/<user-id>`，Runtime 挂载、
OpenHands 工作目录和文件/终端 API 使用同一用户根；不得新建或继续回退到 `/runtime/workspace/project`。
节点 Attempt 的物理 Runtime 丢失时，保留原 Runtime Session、Conversation ID、记录级项目目录和外置状态，
通过幂等重建生成新的物理 Runtime，不再因缺失 Sandbox 直接返回 `RUNTIME_SESSION_NOT_ACTIVE`。

完成：独立 Agent 的用户项目根统一为 `/runtime/workspace/<user-id>`；Agent Workspace 持久项目目录整体
挂载到 `/runtime/workspace`，OpenHands 环境变量、会话 Handle、工作目录、文件和终端 API 使用同一用户根，
并保留旧 binding/Conversation 的外置状态。节点 Attempt 的物理 Runtime 丢失时，reconcile 将旧资源标记为
待清理并冻结 Session 为 `RECONNECTING`；已有会话入口复用原 Session/Conversation，经
`ensure_node_attempt_runtime` 幂等创建单调递增的新 generation。

验收：受影响 Python `py_compile`、`git diff --check` 通过；本机未安装 Ruff，未运行 Ruff；真实 Docker/
PostgreSQL/Runtime replacement 验证留待 FR-12 最终门禁，不以静态检查替代运行时验收。

### FR-167 独立 Agent 用户目录数据迁移 — DONE

依赖：`FR-166`。

目标：独立 Agent 只使用 `/runtime/workspace/project/users/<user_id>`，历史默认用户使用随机 UUID；迁移旧
共享项目数据、Conversation 工作目录、附件路径和 Runtime 规格，不保留旧路径兼容分支。

完成：应用层仅生成用户隔离根；远端已备份数据库与 Workspace，历史项目数据和 OpenHands 状态已迁移，
租户引用、会话 binding、附件路径和 Agent Runtime 规格已更新为随机用户 UUID。当前共享 Runtime 仍无法
提供操作系统级跨用户目录隔离；该要求需后续按用户独立 Runtime/bind mount 拓扑实施。

验收：远端 PostgreSQL 事务提交成功，Workspace 备份和迁移后目录检查完成；受影响 Python `py_compile`
与 `git diff --check` 通过。真实新 Runtime 重建与原 Conversation reload 待部署后验证。

### FR-168 Agent 工作区分组操作按钮视觉收口 — DONE

依赖：`FR-167`。

目标：Agent 会话左栏的工作区分组操作复用节点目录的轻量图标语义。分组“新建会话”和“删除工作区”按钮
默认均不得显示独立边框、白色按钮底或红色危险背景；删除风险继续由明确的无障碍名称和应用内二次确认表达，
悬停／键盘聚焦反馈保持清晰。不得改变会话创建、工作区删除、折叠、Runtime、OpenHands 或 FlowRun 行为。

验收：补充 Agent 工作台定向 Playwright，覆盖两种操作按钮默认无边框、无独立底色且删除按钮不使用红色；
运行 Web ESLint、TypeScript typecheck、production build、Alembic head、任务状态唯一性与
`git diff --check`。本切片使用独立 Git commit。

完成：工作区分组的新建会话与删除按钮收敛为 26px 透明图标动作，默认无边框、白底或红色危险底，颜色与
节点目录操作一致；悬停使用浅绿反馈，键盘聚焦保留清晰外圈。删除入口的危险语义继续由无障碍名称和应用内
确认对话框表达，未改变创建、删除或折叠行为。

### FR-169 用户登录、周期调度 CLI 与 Skill 同步 — DONE

依赖：`FR-168`。

目标：审计 `fdede57e` 之后全部提交及中途 CLI 同步边界，将其后新增的用户会话认证、周期 FlowRun 调度和
记录级／用户级工作区语义同步到 `@flowweave-ai/cli` 与仓库页面 Skill。CLI 新增类似
`lark-cli auth login` 的 `flowweave auth login`，通过交互式隐藏输入或 `--password-stdin` 获取密码，保存与
平台 URL 绑定且权限为 `0600` 的独立会话文件；后续 HTTP、上传和 WebSocket 请求自动携带会话，输出、dry-run
和配置展示均不得泄露 token。补充 `auth status/logout`、调度 list/create/pause/resume/trigger/delete
快捷命令，并以当前 `row_version` 保护状态切换。Skill 必须移除“无需登录”和旧固定工作区根假设，新增认证与
周期调度路由，保留平台 OpenAPI、权限、幂等、删除和 Runtime 边界。

验收：CLI 单元测试覆盖登录、会话持久化、HTTP/WebSocket 鉴权、退出与调度请求映射；Node 语法检查、npm
pack 清单、全部 FlowWeave Skill `quick_validate.py`、Alembic head、任务状态唯一性及 `git diff --check`
通过。本切片只修改 CLI、Skill 与对应文档，不修改平台认证、调度、Runtime 或 OpenHands 契约；完成后使用
独立 Git commit 并停止。

完成：审计 `fdede57e..5a0997a` 共 103 个提交，确认中途 `c81d904` 已同步运行记录、Runtime 暂停／恢复、
门禁补救与模型用量，其后的新增公开路由为用户认证和周期调度。`@flowweave-ai/cli` 升级至 `0.2.0`，新增
`auth login/status/logout` 与 `schedule list/create/pause/resume/trigger/delete`；HTTP、multipart 和
WebSocket 统一使用 URL 绑定的 `0600` 会话文件，登录密码不会进入参数、dry-run 或输出。新增认证／调度
Skill，并将 Agent 与 FlowRun 工作区说明同步为用户级／记录级 API 返回路径，不再硬编码旧项目根。未修改
平台认证、调度、Runtime 或 OpenHands 实现。

### FR-171 会话消息时间与能力提示布局 — DONE

依赖：`FR-170`。

目标：在共享 Agent 会话视图中仅使用 OpenHands 正式消息事件的 timestamp，分别显示用户发送与 Agent 最终回复的墙钟时间；缺失或非法 timestamp 不得猜测。能力仓库的成功提示必须提供可访问的关闭入口，并以不占用数据流高度的浮层呈现，保证能力列表与分页继续保有自身的可滚动可见区域。通用输入对话框必须在中文等 IME 组合输入期间忽略 Enter，避免环境版本说明的候选词确认误触发发布。不得修改 OpenHands、Conversation/Event 持久化、Runtime、FlowRun 或能力导入契约。

完成：会话界面使用 OpenHands 正式 user／assistant 事件的 timestamp 显示 `HH:mm`，缺失或无效时间不渲染且不影响用户消息操作。能力仓库成功提示改为可关闭、带焦点样式的 sticky 零高度浮层，因此不会挤占列表与分页；通用输入对话框在 `isComposing` 或 `keyCode=229` 时忽略 Enter，中文候选词确认后需独立 Enter 才会提交发布。

### FR-172 节点完成事件回投、记录工作区清理与失败态可见性 — DONE

依赖：`FR-171`。

目标：当节点 Attempt 已因 Runtime 失败进入 `END_BLOCKED` 后，仍持续监听同一 OpenHands Conversation；若正式活动分支随后以 FinishAction 完成，必须把该完成事件重新投影到既有 Artifact 准备、结束门禁与流转状态机，而不能因为观察时 native status 已为 `finished` 丢弃。不得把浏览器候选卡片当作 Artifact 真相，也不得取消事件订阅或伪造会话事件。

删除逐步运行记录时，事务提交后递归删除其受管 `workspace_ref` 记录根及全部后代文件／目录；删除目标必须是受管理根中的普通目录，拒绝符号链接、文件、工作区根与范围外路径。画布上的 `START_BLOCKED`／`END_BLOCKED` 必须优先于自动配置与选中态渲染为红色，并维持失败状态文字。

完成：`END_BLOCKED` 的长期原生事件订阅现在一旦读到活动分支中的后续 FinishAction，会先以 CAS 清除旧失败投影，再将同一正式事件交给既有 Artifact 准备、登记与结束门禁流程；无需浏览器确认候选输出。逐步运行记录删除在事务提交后仅递归清理经 `workspace_root` 约束和普通目录校验的记录根，空路径或已不存在路径可安全忽略，符号链接／文件／工作区根／范围外路径均拒绝。失败节点的状态优先于自动配置和选中状态，选中失败节点继续使用红色边框与标识。

### FR-173 Agent 工作区级联删除、用户根附件与队列直发 — DONE

依赖：`FR-172`。

目标：删除 Agent 工作区分组时，必须永久删除该分组所有冻结版本关联的会话、会话私有附件及目录版本，不能再以“会话引用中”冻结目录。当前用户级项目根
`/runtime/workspace/project/users/<user-id>` 的图片粘贴与普通附件上传必须通过同一受限附件协议，继续拒绝其他会话或其他用户根伪造的路径。会话运行中，Enter
继续加入浏览器顺序队列；Command/Ctrl+Enter 必须暂停当前原生回合并在其正式就绪后优先发送该条引导消息，不能被当成普通排队或悄然新建会话。

完成：工作目录删除按所有历史版本显式定位对应 Agent Conversation binding，并依次调用既有原生删除和私有附件清理后物理删除目录记录图；确认文案同步为不可恢复的级联删除。附件路径合同扩展为用户根，并在上传返回和正式发送时同时核对不透明 owner UUID 与实际 Runtime 根；浏览器投影的 sandbox 图片路径使用同一用户根语法。Composer 现在区分 Enter 与 Command/Ctrl+Enter：前者保留队列，后者请求安全暂停并在 OpenHands `input_readiness` 就绪后优先发送；暂停请求失败会恢复草稿及附件，不丢失输入。

### FR-174 OpenHands 原生运行中引导消息 — DONE

依赖：`FR-173`。

目标：纠正 Command/Ctrl+Enter 的“立即引导”语义。会话正在运行时，不得调用 OpenHands `/interrupt`、取消当前 LLM／Tool 步骤或等待暂停；应通过固定 OpenHands 1.44.0 正式 events 接口追加同一条 user event，并由 OpenHands 在当前步骤结束后的下一次模型调用中消费。普通 Enter 继续仅使用浏览器内顺序队列。一级 Agent Workspace 与 FlowRun 节点共享 Workbench 必须保持一致；运行中投递不得执行仅空闲时安全的换模、分叉恢复或上下文压缩。显式“暂停当前 Agent”仍使用原生 interrupt。

完成：运行中的 Agent Workspace 与节点会话均以正式 `POST /api/conversations/{id}/events` 追加 user event，不再将 Command/Ctrl+Enter 映射为 interrupt。后端仅在 native `running`／`executing` 状态跳过模型重绑、分叉恢复和压缩；停止或确认状态仍关闭写入。前端将连续快捷键输入置于浏览器 FIFO，逐条提交但不清空当前流式内容；上一个回合结束时通过正式 user event identity 跟随下一未完成回合，普通 Enter 队列不会抢先发送。正式 events 请求可等待当前原生状态锁释放，避免短控制超时诱导重复投递；显式暂停和重写仍保留 interrupt。

### FR-175 取消节点 Attempt 的原生暂停与只读围栏 — DONE

依赖：`FR-174`。

目标：取消节点 Attempt 后，FlowWeave 必须立即冻结该 Attempt 的会话、终端和工作区写入口，同时保留 OpenHands Conversation、正式事件和文件历史的只读访问。后台 `CANCEL_RUNTIME` 继续使用 OpenHands 原生 interrupt 并确认暂停；在其完成或重试期间，页面不得继续接收可写状态、暂停／继续／消息或其他会话控制。已取消 Attempt 不得被会话页面的 Runtime ensure 路径重新激活；“继续”必须返回明确的已取消只读错误，不能伪装成乐观锁冲突。

完成：新增节点 Attempt 统一写入围栏，覆盖消息、附件、会话控制、确认、分叉、重跑、模型／能力、删除与终端，以及节点工作区删除。节点 Runtime 投影在 `CANCELLING` 和 `CANCELLED` 均返回 `write_available=false` 与明确说明；节点会话入口不再为已取消 Attempt 调用 Runtime ensure。前端对节点会话定期刷新该投影，显示只读说明并移除会话编辑、继续、暂停、分叉、重跑、能力、终端和工作区写入入口。新增回归覆盖取消后立即拒绝继续／发消息及只读投影。

### FR-176 定时任务记录母版与 Cron 调度 — DONE

依赖：`FR-175`。

目标：定时任务必须只能从一条已满足启动条件的连续运行 FlowRun 记录创建，不论该记录是否已经启动；创建时冻结该记录的流程快照、运行环境、逐节点计划、输入、提示词、Agent 与门禁配置为执行母版。定时任务界面不得再配置流程、环境、节点或启动提示词，只负责名称和标准五段 Cron。每次触发均从冻结母版生成独立自动 FlowRun，并在定时任务名称目录下显示，与用户手动启动的 FlowRun 区分。删除一次生成记录不得静默删除其定时任务；母版记录被引用时不得删除。

完成：调度创建 API 与 Web 均只接受／展示已就绪连续运行记录和 Cron 表达式，服务端冻结源记录的 Snapshot 与完整自动化计划，后续触发不读取可变源配置。生成的自动 FlowRun 带 `schedule_id`／occurrence 身份并在现有 Flow→定时任务→FlowRun 目录内展示。调度器实现标准五段 Cron 的数值、范围、列表和步长，按 UTC 计算下一槽位；旧分钟间隔任务在迁移后暂停，避免以不完整配置继续执行。删除生成记录保持调度目录和母版；引用中的母版 FlowRun 受显式删除保护。

### FR-177 定时任务母版目录与执行记录详情 — DONE

依赖：`FR-176`。

目标：定时任务页固定按“流程 → FlowRun 母版 → 定时任务名称”三级目录展示，一个定时名称只对应一个已冻结母版。定时名称提供“查看详情”入口；详情以应用内弹窗按触发时间倒序、分页加载所有 occurrence，每条生成 FlowRun 下必须列出可点击进入的 NodeRun 执行记录。首页不得为所有定时任务预加载完整历史，且手动 FlowRun 不得混入定时任务详情目录。

完成：调度列表投影新增母版 FlowRun 摘要，Web 按源记录分组为三级目录；“查看详情”使用新的分页 occurrence API，按 `scheduled_for`、创建时间倒序返回。弹窗中每个 occurrence 显示其生成 FlowRun 与全部 NodeRun，NodeRun 点击直接打开对应 FlowRun 工作台的节点执行记录。首页只加载目录摘要，历史执行记录按当前弹窗页按需读取。

### FR-178 会话能力标签术语统一 — DONE

依赖：`FR-177`。

目标：统一 Agent 会话能力管理器的标签术语，避免同一组筛选项混用中文“技能／插件”和英文 `Context`。标签固定显示为 `all`、`plugin`、`MCP`、`skill` 与 `context`；只改变呈现文案，不改变能力类型、冻结、注册、加载、权限或 OpenHands 契约。

完成：当前会话和新会话共用的能力管理器已采用上述英文标签。`Hook` 与 `Agent Definition` 不在本切片加入当前会话选择器：固定 OpenHands 1.44.0 没有对应原生热注册接口，仍须在产品字段与创建期冻结方案明确后单独实现。

### FR-179 Hook 下线、OpenHands Marketplace 与 Markdown Agent Definition — DONE

依赖：`FR-178`。

目标：将独立 Hook 能力从 FlowWeave 产品入口下线，避免将未接入当前会话能力加载路径的配置暴露给用户；旧的已存储数据保持兼容可读，但任何新的 Hook 导入必须被服务端明确拒绝。Plugin 模块以固定受信任的公开 `OpenHands/extensions` 仓库作为 Marketplace，浏览时先解析远端 `HEAD` 为完整 commit，再交给既有隔离解析器浏览与发布；本地 Plugin ZIP 导入继续保留。Agent Definition 移除 JSON／表单创建，改为上传 OpenHands 原生 Markdown（YAML frontmatter + Markdown 正文），展示无标记摘要、触发示例与只读详情；缺省权限／压缩设置必须冻结为当前治理的安全默认值，显式的非治理字段继续拒绝。

完成：能力仓库不再显示 Hook 模块或编辑器，Hook 编辑组件已删除，通用导入接口对 `HOOK` 返回 `410 HOOK_CAPABILITY_RETIRED`，未删除旧能力数据。Plugin 页面新增 OpenHands Marketplace：服务端读取固定公开仓库 HEAD、返回不可变目录快照；用户选择条目后仍经既有隔离解析、内容 hash 与发布流程冻结，ZIP/Git 导入未改变。Agent Definition 仅接收 UTF-8 `.md`／`.markdown` 文件；解析 `<example>` 为适用示例，正文冻结为系统提示词，缺省 `permission_mode` 和 `condenser` 冻结为 `never_confirm`／`NoOpCondenser`。卡片摘要隐藏 example 标签，详情显示模型、权限、工具、示例、预算与系统提示词。

### FR-180 CLI 与页面 Skill 同步最新公开能力 — DONE

依赖：`FR-179`。

目标：将 FR-170–FR-179 中新增或变更的公开能力同步到可发布的 `@flowweave-ai/cli` 和仓库页面 Skill。CLI 必须补齐定时任务母版目录、分页 occurrence 详情及 OpenHands Marketplace 的受治理浏览、解析、状态读取和发布快捷命令；页面 Skill 必须反映 Cron 母版、执行详情、Hook 下线、Markdown Agent Definition、Agent 工作区级联删除和取消节点 Attempt 的只读围栏。不得以 CLI 或 Skill 引导直接访问 Docker、数据库、Runtime Provider 或 OpenHands 私有端点。

完成：CLI 升级至 `0.3.0`，新增 `schedule templates`、`schedule occurrences` 和 `capability marketplace`、`marketplace-preview`、`marketplace-resolve`、`plugin-resolution`、`plugin-publish`；命令验证 occurrence 分页边界并保留全部写请求 dry-run。调度、能力、Agent Workspace、FlowRun 工作台、FlowRun 和平台基准 Skill 已同步最新冻结与删除边界。未修改平台 API、Runtime 或 OpenHands 实现。

### FR-181 OpenHands Marketplace HEAD 解析镜像依赖 — DONE

依赖：`FR-179`。

目标：修复 OpenHands Marketplace 在 platform API 镜像中读取公开仓库 HEAD 时失败的问题。该路径使用受限的 `git ls-remote` 仅将可信的公开仓库 HEAD 转换为完整不可变 commit；platform 运行镜像必须提供 Git 可执行文件，且不得改变解析器隔离、来源 allowlist、内容冻结或 Runtime 不访问远端仓库的边界。

完成：platform runtime image 安装 `git`，使 Marketplace HEAD 解析与已有 `subprocess` 调用匹配；新增静态架构回归同时断言 API 镜像包含 Git 和 Marketplace 使用固定官方仓库的 `git ls-remote` 请求。未改变 Git Plugin、ZIP 导入、解析器网络隔离或发布流程。

### FR-182 OpenHands Marketplace API 解析器上下文绑定 — DONE

依赖：`FR-181`。

目标：修复已认证的 Marketplace 目录请求在 API 进程中丢失 Plugin Resolver `ContextVar` 绑定、进而返回 500 的问题。请求必须继续使用控制面构造的受限 Resolver，并保留官方源 allowlist、固定 commit、隔离解析和 Runtime 不访问远端仓库边界。

完成：API 请求上下文绑定并在 finally 中重置 Plugin Resolver，使 `asyncio.to_thread` 目录浏览继承正确的 Resolver；新增已认证 API 路由回归，验证官方 HEAD 解析后目录请求返回 200。未改动 Resolver 实现、源校验、权限或发布流程。

### FR-183 OpenHands Marketplace 分页弹窗布局 — DONE

依赖：`FR-182`。

目标：将 Marketplace 弹窗改为无需滚动即可完整操作的“目录／解析器”双分区：搜索与刷新同行、目录以固定分页展示、解析与发布固定在底部；移除冗余的顶部说明与大块来源信息，避免窄视口下标题、搜索或操作按钮被截断。

完成：目录区每页固定展示 6 个 Plugin，搜索会重置分页，且目录卡片文本截断而非撑开弹窗；解析器区独立呈现当前选择、状态、冻结信息与失败反馈，底部操作栏始终可见。目录与 Plugin 解析继续使用已固定的 commit，未改变解析、发布或安全校验策略。

### FR-184 OpenHands Marketplace 弹窗视口边界收口 — DONE

依赖：`FR-183`。

目标：使 Marketplace 弹窗的固定高度与遮罩层的上下留白一致，避免短视口中底部操作栏被裁切；同时保证每页固定 6 项在窄视口仍以两列完整呈现，而不是因单列媒体规则被隐藏。

完成：弹窗高度改为扣除遮罩层上下各 28px 的可用视口高度，目录仍为 2 列 × 3 行；不再在 900px 以下改为单列。未改变分页、解析、发布或任何 Runtime／安全边界。

### FR-185 创建会话 Agent Definition 能力冻结 — DONE

依赖：`FR-179`。

目标：在顶层 Agent 会话与节点自动启动首个会话的能力选择器中增加英文 `agent` Tab，并让它对应已发布的 `AGENT_DEFINITION`。Agent Definition 与 Context 同为仅创建会话时可选、随会话冻结的能力；不得通过已有会话的动态加载接口新增、替换或删除。

完成：新会话与节点首会话的能力配置器统一展示 `all`／`plugin`／`MCP`／`skill`／`context`／`agent`；创建请求可冻结 Agent Definition，并在创建 native OpenHands Conversation 时编译为正式 `agent_definitions` 字段。已有会话只可在 `agent`／`context` 标签查看创建时已冻结版本，不提供写操作；Skill、MCP、Plugin 的既有动态注册路径不变。

### FR-186 逐步运行历史清理与直接启动流转隔离 — DONE

依赖：`FR-156`。

目标：逐步运行的完成验收只为图流转记录创建下游待配置节点；`HUMAN_CHAT` 直接启动无论通过普通验收还是人工接受门禁风险，都不得创建或绑定下游节点。已停止且已验收的手动节点记录应与已取消记录一样可经既有受保护删除链路清理；仍需保留下游引用、受管工作区、产物和会话定位的完整检查，禁止直接按名称删除或猜测修复历史数据。

完成：普通验收与人工接受门禁风险都明确排除 `HUMAN_CHAT`，因此直接启动保持单节点且无下游流转。手动记录在 Attempt 已完成（或以人工输出完成）且无运行时写入时，可走原有删除链路；该链路仍拒绝活跃执行、下游产物引用和越界工作区。新增 API 回归覆盖直接启动提交输出后验收不会创建 `design_b`，并验证该已验收记录可删除。受影响 Python `py_compile`、Ruff 和 `git diff --check` 通过；定向 pytest 因本机 Docker daemon 不可用，Testcontainers PostgreSQL fixture 在执行断言前失败，未伪记为通过。

### FR-170 节点 Runtime 持久化与原生事件订阅恢复 — DONE

依赖：`FR-169`。

目标：修复 Attempt-owned OpenHands Runtime 被后台 TTL／owner grace 回收、导致正在执行的 Tool 被中断并由
新 generation 重新加载的缺陷；`FLOW_NODE_ATTEMPT` 与 FlowRun、Agent Workspace 同属显式生命周期的持久
Runtime，只有永久删除所属 FlowRun 才可释放。Runtime Provider 必须允许 Worker 订阅已授权 Runtime 的原生
事件流，使节点状态始终由 OpenHands 原生事件投影。Runtime 意外丢失继续进入受控重连和原 Conversation ID
reload，禁止后台静默创建空 Server；不得删除或迁移现有会话。

验收：Runtime Provider 角色授权回归、节点 Runtime TTL／missing-container 回归、FlowRun 显式删除清理回归；
受影响 Python 格式、静态和定向测试、Alembic head、任务状态唯一性及 `git diff --check`。完成后使用独立 Git
commit，并按生产部署基线一并更新 API、Worker、Runtime Provider 与 stream-api。

完成：Runtime Provider 的原生事件端点已同时授权 API 和 Worker，而 scope、签名和 immutable Runtime
ownership 校验保持不变。`FLOW_NODE_ATTEMPT` 进入单一持久 Runtime owner 集合，后台 reconciliation 不再按
idle、hard TTL 或 owner grace 删除它；物理容器确实消失时也只标记为 `RECONNECTING`，由后续原生会话访问以
原 Conversation ID 恢复，绝不静默启动空会话。FlowRun 的永久删除改为在 Attempt 记录仍可关联时显式释放
所有 Attempt Runtime、generation 与 session，防止持久化修复造成泄漏；不删除现有 OpenHands 状态。

### FR-187 Agent 事件中继回收与控制面并发隔离 — DONE

依赖：`FR-186`。

目标：修复浏览器刷新和 Platform／stream-api 重启后，Runtime 容器内 `docker exec` 事件中继失去客户端却不退出，
持续累积并阻塞 OpenHands 会话锁与事件读取的问题。中继必须有心跳、绝对寿命、每会话并发上限和显式远端进程
终止；Runtime Provider 必须记录启动、回收、异常与活动数。Agent 会话的事件、上下文、就绪和确认读取改到有界
阻塞执行池，不能在 FastAPI 事件循环内执行同步 OpenHands 网络请求；数据库连接池继续有明确上限且不允许溢出。
API 使用多 Worker 承担普通控制面请求，并记录慢请求的路由、耗时、状态和请求 ID。单个 Runtime 会话超时、锁死
或中继泄漏不得再拖慢登录、能力、模型或其他控制面接口。完成后以 commit 绑定方式更新远端 Platform、
Runtime Provider、API、Worker 与 stream-api，验证原会话 ID／事件保持、登录与 Agent 会话延迟、孤儿中继
收敛、数据库连接和服务健康。

完成：Agent 会话的事件、上下文、输入就绪和待确认读取已从 ASGI 事件循环移入容器自有的有界线程池；线程池、
同步数据库连接池和信号量使用同一硬上限，普通异步连接池也禁止 overflow 并限制等待时间。客户端取消只取消等待，
后台线程及数据库槽位在真实网络调用结束后才回收；交互式 OpenHands 读取使用 8 秒上限。REST API 使用 4 个独立
Worker，单 Worker 的普通／阻塞池分别收口为 5／2，stream-api 阻塞池为 1。Runtime 事件中继携带随机实例标识和
容器内 PID，每 10 秒心跳、最长运行 5 分钟、每会话通道最多 4 个；新中继会清理同会话旧版孤儿，Provider 在消费端
关闭时以 PID、标记、会话、通道和实例标识二次校验后显式终止容器内进程。中继控制记录不进入产品事件流；API、
OpenHands 请求和中继生命周期日志记录路由／Runtime、状态、耗时与请求 ID，不记录查询值、请求内容或凭据。

### FR-188 Agent 流断连主动回收闭环 — DONE

依赖：`FR-187`。

目标：补齐浏览器 WebSocket、OpenHands Runtime 适配器、HTTPX 流式响应和 Runtime Provider 中继之间的取消传播。
消费端断开后必须显式关闭每层异步生成器；Provider 的远端 PID 清理必须屏蔽 Starlette
`StreamingResponse` 断连取消域，不能在收到取消后再次中断。验收需证明嵌套控制器流被关闭、取消域内的远端清理
完成，并在生产原故障会话上确认数秒内记录 `remote_terminated=true` 且活动中继数回到连接前水平。

完成：Agent WebSocket 转发器继续显式关闭 Runtime 流，OpenHands 远端适配器新增对控制器子流的确定性
`aclose()`，从而使 HTTPX streaming response 及时关闭。Runtime Provider 在 Starlette 取消
`StreamingResponse` 生产任务时，以 AnyIO shield 完成已有 3 秒远端 PID 回收和 2 秒本地进程退出上限；取消仍向
调用方传播，但不能再次打断回收。回归覆盖浏览器断连关闭外层流、OpenHands 关闭控制器子流、HTTPX response
关闭，以及 AnyIO 取消域内的远端回收完成。

### FR-189 Agent 事件页容错、工具反馈与子代理停止入口 — DONE

依赖：`FR-188`。

目标：修复 OpenHands `events/search` 在包含未转义控制字符的历史 Action/Observation 文本时使受权代理严格
JSON 解析失败、继而在刷新后丢失未终态工具身份并误显示为“正在思考”的问题。只对受管 OpenHands 响应采用
兼容 JSON 解码，随后继续执行既有对象、正式 event id、parent_id、action_id 与 tool_call_id 校验和安全投影；
无效结构不得被吞掉。当前轮必须显示正在执行的具体工具或子代理说明，不能只显示泛化“正在执行工具”。
子代理详情应提供“停止当前 Agent”入口，并明确固定 OpenHands 1.44.0 原生 Task 没有按单个 child cancel 的
公开接口：该入口使用父 Conversation 正式 interrupt，因此会中止当前回合及其中运行的子代理，不能伪装成单子代理
独立取消。不得修改 OpenHands、持久化消息／事件或 FlowRun Runtime 拓扑。

完成：受管 OpenHands HTTP 响应改用兼容控制字符的 JSON 解码；解码后仍要求对象响应，事件页继续执行既有正式
身份、分页锚点、对象形状与安全投影校验。当前轮状态优先显示安全投影的具体工具名称、摘要或子代理任务说明。
运行中的子代理详情新增“停止当前 Agent”入口，明确说明这是父 Conversation 的正式 interrupt，会中止该回合内
所有运行中的子代理；固定 OpenHands 1.44.0 没有公开的单 child cancel API。

### FR-190 定时连续运行归属与记录删除闭环 — DONE

依赖：`FR-189`。

目标：定时任务每次 occurrence 必须在原始用户 FlowRun 内物化为连续运行记录，并按定时任务名称形成仅由记录派生的
目录；目录不提供删除操作，最后一条记录删除后自然消失。定时详情进入记录时必须恢复原父 FlowRun、连续运行 Tab、
目标连续记录及其 NodeRun／Attempt，不得把内部子 FlowRun 当作新的顶层逐步运行。定时任务流程／母版行的可点击区域
铺满空白区，整行均可展开；“立即运行”提供防重复忙碌态及成功／失败反馈。

逐步与连续运行的活跃记录都允许直接请求删除：平台先以正式 Attempt 状态机发起后台取消，再在 Runtime 停止后删除
精确绑定的 OpenHands 原生 Conversation、FlowWeave 会话投影、记录工作区、产物和执行图。删除任务必须持久、幂等、
可恢复，不能删除共享父 FlowRun Runtime／Workspace，也不能绕过下游产物引用保护。连续运行 Attempt 同时提供
“取消本轮节点执行”入口。验收覆盖调度父归属／详情导航／派生目录、触发反馈、整行展开、活跃记录异步删除、原生
会话与工作区回收，以及失败可见反馈；完成后提交独立 Git commit 并停止，不进入部署。

完成：定时 occurrence 继续复用正式连续运行内部子记录，但父归属固定为母版所在的原始人工 FlowRun；公开详情携带
schedule identity，工作台据此派生不可删除的定时目录，并从定时详情恢复父 FlowRun、连续运行 Tab、记录、NodeRun
和 Attempt。流程／母版整行均可展开，“立即运行”提供忙碌态与成功／错误反馈。逐步和连续记录删除统一返回 202，
后台先以 Attempt 状态机取消活跃执行，确认 Runtime 停止后删除精确绑定的 OpenHands Conversation、FlowWeave
投影、记录工作区、产物和执行图；共享父 FlowRun Runtime 保留。连续运行面板同时开放单 Attempt 取消入口。

### FR-191 Agent Workspace 子智能体超时隔离与父会话续跑 — DONE

依赖：`FR-189`。

目标：只使用固定 OpenHands 1.44.0 正式 Conversation、Event、interrupt、reload 和 run 契约，为直接 Agent
Workspace 会话中的原生 Task 增加 FlowWeave wall-clock watchdog。watchdog 必须只按正式 `action_id`、
`tool_call_id` 和事件时间识别未完成 Task；自然完成与超时竞态不得触发 Runtime 替换。到期后先正式 interrupt
父 Conversation 并确认匹配的 `AgentErrorEvent`，再通过现有受管 generation N→N+1 路径物理清除可能仍在运行的
Task worker，验证原 Conversation ID 和事件身份后自动执行正式 run，使父 Agent 接收失败工具结果并继续回复。
BackgroundTask 幂等键和 generation fencing 必须保证重复轮询、Worker 重试及并发恢复只处理一次；恢复失败保持可见，
不得创建空 Conversation、伪造 `TaskObservation` 或修改 OpenHands 源码。同步修正页面对手动 interrupt 的过强终止
承诺，并将正式 `AgentErrorEvent.tool_call_id` 投影为对应子智能体失败状态。

验收：不依赖 Docker 的 watchdog 身份匹配、自然完成竞态、interrupt 确认、generation replacement 调度、原身份
reload 与父会话续跑定向测试；受影响 Python Ruff／`py_compile`、Web ESLint／TypeScript typecheck、Alembic head、
任务状态唯一性与 `git diff --check`。完成后使用独立 Git commit，并停止，不进入部署或下一切片。

完成：服务端在每次消息成功交付后以及事件读取补偿路径读取 OpenHands active events，按正式 Task action/tool identity
登记幂等 wall-clock watchdog；不依赖浏览器持续连接。到期先调用父 Conversation 的正式 interrupt，确认匹配
`AgentErrorEvent` 后进入现有 Runtime generation replacement，复用原 Conversation ID 和事件身份 reload，并以正式
`run` 续跑父会话。手动 interrupt 会撤销自动 deadline、fence 已 claim 但尚未执行的 watchdog，并把确认任务标记为
`resume_parent=false`；自然完成竞态不替换 Runtime。未修改 OpenHands 源码、Conversation/Event 内容或 FlowRun 拓扑。

### FR-192 会话显式模型与工作区默认模型移除 — DONE

依赖：`FR-191`。

目标：删除工作区默认模型的运行时、API 和持久化概念。节点会话、直接会话和自定义门禁必须在创建或冻结时
显式选择已授权的模型供应商与模型；标题生成、压缩、分叉等派生操作只复用当前会话 binding 的冻结模型，不能
回退到工作区配置。工作区默认模型历史字段和偏好表以迁移删除，不对历史会话猜测回填。

验收：受影响 Python `py_compile`、Ruff；Web ESLint、TypeScript typecheck、production build；迁移脚本解析、
Alembic head、任务状态唯一性与 `git diff --check`。完成后提交独立 Git commit，并停止，不进入流转 Agent 删除切片。

完成：工作区默认模型 API、返回字段、运行时 fallback、ORM 字段和偏好表已移除；新增 `0099` 迁移清理历史
数据结构且提供可逆 downgrade。节点会话创建、节点自动执行预设和自定义门禁均要求显式供应商／模型；标题、
压缩和分叉继续使用当前会话 binding 的冻结模型。

### FR-193 平台确定性自动流转与流转 Agent 删除 — DONE

依赖：`FR-192`。

目标：删除自动运行中为多后继节点创建的 `automatic-transition` 门禁 sidecar／流转 Agent。完成门禁通过后，
平台只按冻结流程定义的控制边枚举全部后继，并由既有端口映射与输入输出类型校验绑定产物、创建或合并下游
等待记录；不调用模型、不创建流转 Conversation，也不从文本或 Agent 输出选择后继。保留可恢复的
`ADVANCE_AUTOMATIC_ATTEMPT` 平台任务，因其负责持久化调度而非 Agent 决策。

验收：自动流转定向回归、受影响 Python `py_compile`、Ruff；Web TypeScript typecheck；Alembic head、
任务状态唯一性与 `git diff --check`。完成后提交独立 Git commit，并停止，不进入后续切片。

完成：`ADVANCE_AUTOMATIC_ATTEMPT` 现在直接按冻结控制边接受当前 Attempt，并将全部后继交给平台端口映射、
输入输出合同和幂等下游记录逻辑处理。多后继不再创建 `automatic-transition` sidecar Conversation，不调用模型或
Gate Agent；平台持久任务仍保留，以支持 Worker 重启后的可恢复调度。回归新增扇出流程，断言两个后继都以
`AUTOMATIC_PORT_MAPPING` 绑定同一上游 Artifact，并在任何流转阶段 Gate 调用时失败。历史
`AUTOMATIC_TRANSITION_INVALID` 仅保留重试兼容，不再以“流转 Agent”向用户描述。

### FR-194 自动输出修订 Fork 与失败终态 — DONE

依赖：`FR-193`。

目标：自动／连续运行的完成输出不符合要求时，从本次未通过的节点会话完成边界 Fork 一条修订会话；每一轮失败
继续从上一次修订会话 Fork，而不修改任一历史会话或原始输出。修订会话收到的消息只包含具体输出缺口和本轮输出
类型，不说明平台流程、门禁或校验机制。最多执行 3 次修订；第 4 次仍失败时，节点标记 `FAILED`，自动流转停止并
转为人工处置，但会话与产物继续可写可查看。用户可继续该会话，或按冻结输出字段补填 URL／FILE 并明确确认降级，
由平台记录人工决定后直接流转；不再自动创建更多修订会话。

验收：自动输出修订链、第三次 Fork 与第四次失败终态定向回归；受影响 Python `py_compile`、Ruff；Web
ESLint、TypeScript typecheck、production build；Alembic head、任务状态唯一性与 `git diff --check`。完成后提交独立
Git commit 并停止，不进入后续切片。

完成：每次完成输出失败均从当前失败会话 Fork；三次修订分别形成连续分支，第四次失败后仅将当前
`NodeRun` 标记为 `FAILED`，运行保持 `WAITING_HUMAN`，既不关闭也不只读会话。修订消息只列出待补齐或
类型不匹配的输出和冻结输出字段，不包含平台、门禁或流程叙述。人工可继续最后一条会话，或填写冻结输出
表单并在二次确认后强制流转；提交值、版本、强制标记与幂等键会以 `AUTOMATIC_OUTPUT_OVERRIDE` 写入审计，
并以 `HUMAN_OVERRIDE` 产物来源保留。

### FR-195 定时任务全宽布局回归修复 — DONE

依赖：`FR-194`。

目标：定时任务页必须复用产品全宽页面布局，不能保留独立的 1280px 宽度上限并在宽屏右侧留下空白。仅修复
页面容器 CSS，不改变定时任务、FlowRun、运行记录或 OpenHands 契约。

完成：移除了定时任务页遗留的独立宽度上限，页面继续继承统一 `.page` 的全宽与响应式内边距；浏览器回归断言
定时任务容器宽度与视口一致，防止后续样式覆盖再次压缩页面。

### FR-196 Agent Runtime 失响应隔离与进程资源回收 — DONE

依赖：`FR-195`。

目标：直接 Agent 会话的 OpenHands 事件读取或手动暂停在 Agent Server 默认线程池耗尽时，必须自动将失响应的
Agent Workspace Runtime 标记为不可写并通过既有 generation N→N+1 路径恢复，不能持续占满 API 的阻塞读取
槽位。暂停控制必须使用独立于普通读取的有界线程、数据库连接和并发槽位，即使全部读取槽位被卡住也能进入
故障隔离；暂停过程中已登记的 Task watchdog 不得在恢复后擅自续跑父会话。Task 超时的正式 interrupt 已接受但
原生 Task 仍未终止，或事件控制面已失响应时，watchdog 必须使用中断前冻结的正式 Conversation/Event 身份执行
有界的 generation replacement，不能无限重试并最终遗留失控进程。所有受管 Runtime 容器必须启用 Docker init
进程回收孤儿子进程，避免长期运行积累僵尸 `tmux`／shell 并耗尽 PID 配额；不得修改 OpenHands 源码或伪造事件。

验收：不依赖 Docker 的控制通道隔离、事件失响应自动恢复、手动暂停幂等恢复、watchdog 有界 replacement 与身份
恢复定向测试；Docker 启动命令 `--init` 契约；受影响 Python Ruff／`py_compile`、Alembic head、任务状态唯一性
与 `git diff --check`。完成后提交独立 Git commit，再按 commit 绑定的平台发布流程更新
`migration/runtime-provider/api/stream-api/worker`，替换默认 Agent Runtime 并验证原会话事件、暂停、服务健康及
公网入口。

完成：普通 Runtime 读取使用独立有界线程／连接池，Agent 暂停与失响应隔离使用保留的控制 lane；事件读取或
手动暂停遇到 `EXECUTOR_UNAVAILABLE`／读取槽位耗尽时，通过正式 Runtime replacement 将工作区置为
`RECONNECTING`，并对已登记 watchdog 做 lease fencing，禁止人工暂停后父会话自动续跑。超时确认冻结
Conversation/Event 身份，原生 Task 中断未形成正式结果时直接走有界 generation replacement；所有受管 Docker
Runtime 启用 `--init` 回收孤儿进程。

### FR-197 子智能体运行观测投影 — DONE

依赖：`FR-196`。

目标：在不暴露 OpenHands Task Prompt、内部 reasoning 或原始日志的前提下，向 Agent 工作台提供受治理的子智能体
运行状态、动态耗时、最近正式事件、工具／任务摘要和 OpenHands 正式 Task usage 快照。不得持久化新的
Conversation 状态，不改变 Task Action/Observation 的正式身份关联。

完成：事件批次新增临时 `task_usage` 投影；子智能体详情按正式 TaskAction/TaskObservation/AgentErrorEvent
显示最近事件、摘要和动态运行耗时，并展示模型、输入／输出／推理／缓存 Token、当前轮 Token、上下文窗口与累计
费用。OpenHands 私有 Prompt、reasoning、stdout/stderr 和独立消息树仍不进入 API 或页面。

### FR-198 连续／逐步运行启动语义可见性 — DONE

依赖：`FR-193`。

目标：连续运行的下游节点在通过启动门禁后必须由既有持久 Worker 自动启动，页面不得把其短暂的
`WAITING_START_CONFIRMATION` 状态误导为需要在逐步运行记录中人工点击。逐步运行保持在同一状态停住，并在左侧
对应记录显示“启动”按钮，由用户点击后启动当前节点。不得新增人工旁路、改变冻结配置或绕过自动运行的持久任务／
恢复机制。

完成：连续记录在自动启动任务交接期间显示“正在自动启动”，说明平台会启动当前节点并在完成后继续流转；不再错误
提示用户到逐步运行记录点击启动。逐步记录仍只在左侧记录的 `WAITING_START_CONFIRMATION` 状态显示“启动”按钮，
点击后继续使用冻结提示词调用既有节点启动 API。新增浏览器回归覆盖自动交接不出现手动启动入口；既有连续运行
持久 Worker 调度与恢复路径未变。

### FR-199 子智能体 watchdog 控制状态投影 — DONE

依赖：`FR-197`、`FR-191`。

目标：在不修改 OpenHands 或复制 Conversation 状态的前提下，将 FlowWeave watchdog 的观察、超时确认、Runtime
恢复和失败事实投影到 Agent Workspace 与 FlowRun 节点会话事件响应；前端不得把未收到 Observation 的 Task 直接
显示为已取消或已完成。

完成：事件响应新增按正式 `action_event_id`／`tool_call_id` 关联的 `task_control` 投影，包含截止时间、后台任务
状态、控制阶段、重试次数和脱敏错误；子智能体面板区分运行中、长时间无新事件、正在确认中断、Runtime 恢复中、
处理失败和已完成，并保留最近正式事件与平台处理时间。未暴露 Prompt、reasoning、容器身份或原始日志。

### FR-200 中断确认后的子智能体状态修正 — DONE

依赖：`FR-199`。

目标：父会话已暂停且 watchdog 已返回 `INTERRUPT_CONFIRMED` 时，前端不得继续把没有
`TaskObservation` 的子智能体计入“运行中”或持续累加墙钟耗时。

完成：`INTERRUPT_CONFIRMED`、`RECOVERED` 和恢复失败阶段不再计入活动任务；耗时在平台控制阶段结束时冻结，
页面明确显示“中断已确认，结果未返回”或对应恢复状态，保留 OpenHands 结果未确认的事实边界。

### FR-201 用户主动停止提示样式 — DONE

依赖：`FR-200`。

目标：用户主动停止 Agent 后，Conversation Surface 不应展示底层模型/工具异常卡片；仅在错误事件能够通过正式
`tool_call_id` 对上中断控制记录时，显示与会话风格一致的停止提醒。

完成：新增绿色中性“本轮已按你的操作停止”提醒，说明部分子智能体结果尚未返回；普通 LLM、工具和网络错误仍按
原错误卡片展示，避免把真实故障误归因于用户停止。

### FR-202 会话级暂停与全体子智能体状态 — DONE

依赖：`FR-201`。

目标：停止控制只属于父会话；不得在单个子智能体卡片上提供会误导为“单独停止”的按钮。父会话进入暂停时，所有
尚未收到正式结果的子智能体必须同时显示停止状态和一致说明。

完成：移除子智能体停止入口，仅保留 Composer 的会话暂停按钮；暂停提交后立即将全部未完成子智能体从运行计数
中移除，显示“会话已停止，结果未返回”，并在子智能体面板展示会话级提示。后端既有实现仍按正式未完成
TaskAction 身份为全部任务安排中断确认／Runtime 隔离，不新增私有子 Agent 控制协议。

### FR-203 连续运行自动启动自愈、进度可见性与节点上下文装配展示 — DONE

依赖：`FR-202`。

目标：修复连续运行的下游 Attempt 已进入 `WAITING_START_CONFIRMATION`，但 FlowRun 被中间状态汇总为
`WAITING_HUMAN` 后，`START_AUTOMATIC_ATTEMPT` 每次成功领取却因只接受 `ACTIVE` 而无操作返回，维护扫描又
持续恢复同一任务形成无限“正在自动启动”的问题。自动机器驱动阶段必须保持运行态；已受该问题影响的记录应在
下一次持久任务处理时自愈并继续使用冻结配置启动，不能要求用户修改数据库或重建运行。

节点执行侧栏必须展示当前连续运行所处的机器阶段、后台任务状态、尝试次数、最近处理时间、下次重试与脱敏错误，
让用户能区分排队、处理中、重试、异常和已交接 Runtime。节点上下文区域同时展示节点自定义提示词与本轮冻结的
Skill／MCP／Plugin／Context／Agent 等能力装配；Context 能力仍可查看冻结文本，其余能力只展示不可变类型、名称和
digest，不伪装为文本 Context。未应用的节点定义上下文必须明确标记，不得冒充本轮已冻结事实。

验收：平台自动运行定向 pytest 覆盖下游 `WAITING_HUMAN` 自愈、无重复 Conversation 和机器阶段状态；API 投影
测试覆盖任务进度及冻结能力；Web 定向 Playwright 覆盖自动启动进度、重试／异常提示和两类节点上下文；运行受影响
Python Ruff／Pyright、Web ESLint／TypeScript typecheck／production build、Alembic head、任务状态唯一性与
`git diff --check`。完成后提交独立 Git commit 并停止，不进入部署。

### FR-204 运行事件触发器领域契约与故障分类 — DONE

依赖：`FR-203`。

目标：为节点会话和 FlowRun 运行事件冻结一个平台拥有的增强回调契约。事件信封必须保留 OpenHands 正式
`event_id`、`parent_id`、`action_id`、`tool_call_id` 及 FlowRun/NodeRun/Attempt 关联；普通消息、思考和工具
观察事件只能作为可选动作输入，错误、完成、人工输入要求和平台状态变化才属于可驱动编排的状态事实。故障
分类必须保守区分网络、超时、不可用与鉴权、额度、策略、上下文超限、参数错误等故障；未知故障保持未知。
动作仅允许 Webhook、通知和创建待办这类用户可选的外部增强，严禁恢复会话、暂停 Attempt、替换 Runtime 或
改变 OpenHands 生命周期；并提供基于触发器版本、正式事件身份和动作位置的稳定幂等键。此切片只实现无框架
领域匹配与分类，不接入数据库、Outbox、Worker 或 Conversation 控制。

验收：受影响 Python 文件通过 `py_compile`；新增领域回归覆盖过滤匹配、瞬态分类边界、未知故障 fail-closed、
禁用触发器和动作幂等键；`git diff --check` 与任务状态唯一性通过。完成后提交独立 Git commit 并停止；下一切片
`FR-205` 实现触发器版本与动作策略的持久化模型。

### FR-205 触发器版本与动作策略持久化 — DONE

依赖：`FR-204`。

目标：持久化用户拥有的事件触发器版本和有序动作链。触发器版本使用 `owner_user_id + trigger_key +
version_no` 唯一键，过滤条件作为不可变 JSON 快照；动作使用独立记录并按 `position` 唯一排序，动作类型由
平台允许集合约束。表之间保留显式业务标识但不创建数据库外键，遵循当前物理删除和租户治理边界；本切片不
提供 CRUD API、不投递 Outbox、不执行动作，也不修改 OpenHands Conversation。

验收：新增 ORM 映射和 Alembic `0100` upgrade/downgrade 脚本可解析，元数据导入完整，受影响 Pyright/Ruff/
`py_compile`、Alembic head 和 `git diff --check` 通过。完成后提交独立 Git commit 并停止；下一切片 `FR-206`
实现触发器版本的应用服务和 API 校验。

### FR-206 触发器版本应用服务与 API 校验 — DONE

依赖：`FR-205`。

目标：提供用户隔离的事件触发器版本读取和追加 API。创建首版本使用 `POST /event-triggers`，后续版本使用
`POST /event-triggers/{trigger_key}/versions`；不提供原地更新或删除，避免破坏已被后续 Outbox 引用的不可变
版本。请求校验限制事件类型、来源、故障分类、过滤 ID、动作数量和配置大小，递归拒绝 Secret 字段；服务端
只按当前租户读取并按动作位置投影。此切片不消费运行事件、不创建 Outbox、不发送外部请求，也不触发会话或
Runtime 控制。

验收：新增 Pydantic 请求校验回归；应用服务、路由、元数据和迁移引用通过受影响 Ruff/Pyright/`py_compile`；
OpenAPI 路由可导入，`git diff --check` 与任务状态唯一性通过。完成后提交独立 Git commit 并停止；下一切片
`FR-207` 接入事件投影到 Outbox 的可靠投递边界。

### FR-207 运行事件到 Outbox 的可靠投递边界 — DONE

依赖：`FR-206`。

目标：在统一 `RunEvent` 投影入口完成事件触发器匹配，并为每个命中的动作创建持久 Outbox 投递意图。投递
记录使用触发器版本、动作位置和正式事件身份生成稳定幂等键，允许后续 Worker 实现至少一次投递；载荷只保留
FlowRun/NodeRun/Attempt、Conversation 及 OpenHands 正式关联字段和脱敏故障分类，不复制原始错误正文、推理或
Secret。未知来源和非法触发器快照 fail closed。本切片不发送 Webhook/通知、不执行会话或 Runtime 动作，且
直接构造旧 `RunEvent` 的兼容路径不纳入自动投影，后续统一事件入口切片处理。

验收：新增 Outbox ORM 与 Alembic `0101` 迁移；统一编排事件写入后可生成匹配投递且重复事件幂等；受影响
Ruff/Pyright/`py_compile`、Alembic head、路由/元数据导入和 `git diff --check` 通过。完成后提交独立 Git commit
并停止；后续外部通知适配器必须保持本节冻结的无会话副作用边界。

### FR-208 Agent／子 Agent 只读事件监控与自动补救退役 — DONE

依赖：`FR-207`。

目标：将用户关注点收敛为 OpenHands 正式 Agent 事件与 `TaskAction`／`TaskObservation` 子 Agent 事件的可见性。
REST 事件读取在不持久化 Conversation 状态的前提下，投影最近正式事件、距离最近事件的墙钟时间、活动子 Agent
的正式 `action_event_id`／`tool_call_id`、以及“可能长时间无新事件”的提示；它是帮助用户判断是否卡住的观测，
不是失败裁决，不能自动中断、重发消息、恢复 Conversation、替换 Runtime 或继续父会话。历史子 Agent watchdog
任务在 Worker 中退役为无副作用完成；读取 Runtime 暂不可用时返回明确不可读状态，不再借读取路径触发恢复。
触发器动作同时收紧为 `WEBHOOK`、`NOTIFY`、`CREATE_TASK` 三类外部增强，历史会话／Attempt／Runtime 变更动作
迁移后不可再创建或投递。

验收：新增只读监控纯函数的直接断言覆盖主 Agent／子 Agent 的 stale 与终态判定；受影响 Python Ruff、格式、
`py_compile`、Alembic head、Web TypeScript typecheck 与 `git diff --check` 通过。定向 pytest 仍由仓库统一
Testcontainers PostgreSQL fixture 在 Docker daemon 不可用时于断言前阻断，未伪记为通过。完成后提交独立 Git commit
并停止。

### FR-209 资源治理与会话性能架构冻结 — DONE

依赖：`FR-208`。

目标：以 `docs/resource-governance-performance-design.md` 冻结 Agent Workspace、FlowRun 节点会话、stream-api、
Runtime Provider、Worker、PostgreSQL 与 Compose 的统一资源治理边界。明确会话仅在发送时建流并在回合结束后保留
5 分钟、列表每组首屏 5 条/展开追加 5 条/折叠重置、不得扫描完整 OpenHands 历史、保持一 FlowRun 一隔离 Runtime
容器、tmux TTL、真实 worker 并发、共享 HTTP transport、数据库/SSE 预算、服务 CPU/内存/PID 起点、指标与分布式
限流前置条件。此切片只新增设计和后续任务，不修改运行时代码、数据库或部署。

验收：设计明确资源所有者、上限、取消/空闲回收、指标、失败语义和最终 load/soak 验收；任务状态唯一性与
`git diff --check` 通过。完成后独立提交并停止。

### FR-210 会话列表 cursor 分页、批量读取与五条渐进展示 — DONE

依赖：`FR-209`。服务端为 Agent Workspace 与 FlowRun 节点会话列表增加稳定 cursor、`limit <= 5` 与批量 DTO
读取，删除工作目录/能力/活动摘要 N+1；Web 每组首次显示 5 条、展开每次追加 5 条、折叠后重置。不得以客户端
截断替代服务端分页。

### FR-211 OpenHands 事件窗口、官方 cursor 增量与历史按需读取 — DONE

依赖：`FR-209`。停止从游标起点分页至末尾；以固定 OpenHands 正式 cursor/事件身份读取当前活动分支窗口与
增量，历史由显式分页触发。固定 1.44 具有 `TIMESTAMP_DESC`/`page_id` 但没有 HEAD 分支反向迭代器，因此当前
窗口只按 HEAD 及其单页父链构造，缺失父事件通过只读 `history_cursor` 按需继续；不建立 FlowWeave 事件副本。

### FR-212 按需会话流生命周期与轮询收敛 — DONE

依赖：`FR-210`、`FR-211`。删除侧栏逐会话 1.5 秒轮询和全列表 observer；仅发送后的当前会话订阅实时流，
回合结束或暂停后保留 5 分钟并由空闲策略回收。当前运行会话保留一个退避 readiness 兜底，页面不可见时暂停。
侧栏不再显示需逐会话探测的运行/未读状态；当前会话仍在运行时保留删除保护，其他会话继续由服务端执行最终状态校验。

### FR-213 Runtime Provider Relay Hub 与五分钟空闲宽限 — DONE

依赖：`FR-209`。以 Runtime generation/Conversation/channel 为键共享单个上游 relay，设置订阅者、队列、Hub
与远程进程上限；generation 变化、取消、断开及 5 分钟空闲均可靠清理，不改变 FlowRun 容器隔离。

### FR-214 共享 PostgreSQL LISTEN 与 SSE 有界扇出 — DONE

依赖：`FR-209`。将 SSE 客户端与 PostgreSQL 连接解耦为每 stream-api 进程一条 LISTEN 及有界 fanout；慢消费者
丢弃并使用 cursor 重连，LISTEN 连接和客户端配额进入指标与数据库预算。

完成：`RunEventListener` 改为每个实际提供 SSE 的进程按需创建一条 autocommit PostgreSQL `LISTEN` 连接，
再按 FlowRun ID 扇出到有界本地队列。进程上限默认为 256 个订阅者、每订阅者 8 个通知；达到容量时返回可恢复的
`503 RUN_EVENT_SSE_CAPACITY_EXHAUSTED`，慢消费者被标记并断开，浏览器使用 `Last-Event-ID` 和既有 cursor 查询补齐。
应用关闭先取消监听任务、关闭订阅和独立连接，连接不进入 SQLAlchemy pool。SSE 的 cursor 查询继续是唯一事实源。

### FR-215 持久 tmux 活动账本与 TTL 回收 — DONE

依赖：`FR-209`。增加 30 分钟空闲与 8 小时绝对 TTL，按 owner/附着连接安全回收 tmux、PTY 与临时资源，提供
活动和回收指标。

完成：持久 tmux 会话在自身 user options 中记录创建时间和最后附着活动时间，Provider 重启不会重置 TTL。
Runtime Provider 的账本按受验证 container/session 记录附着数量，30 分钟空闲或 8 小时绝对 TTL 到期后仅在
无附着连接时回收对应 tmux 和 PTY；显式关闭也先关闭该会话的附件。reaper 仅扫描当前 manager scope 下带
`agent-runtime` ownership label 的容器和 `flowweave-*` 会话，容器消失时不跨 owner 处理。Compose 暴露
`DOCKER_CONTROLLER_TERMINAL_IDLE_SECONDS=1800` 与 `DOCKER_CONTROLLER_TERMINAL_HARD_TTL_SECONDS=28800`。

### FR-216 有界 worker_concurrency 与任务执行 lanes — DONE

依赖：`FR-209`。使 `worker_concurrency` 真正限制任务领取和执行；同步阻塞处理进入专用 executor，并按 Runtime、
投递和维护类别隔离并发、取消与指标。

完成：Worker 以 `worker_concurrency` 创建同样数量的有界执行槽和专用线程池，并按 Runtime、投递、维护三类
不重叠任务类型分别 `SKIP LOCKED` 领取；单并发时退化为一条通用 lane，双并发时为 Runtime 与其余任务各保留一条，
三并发以上保留 Runtime 容量、投递容量与一条维护容量。同步 handler 使用 Worker 独立的非溢出数据库连接与 executor，
不再阻塞 asyncio loop；成功状态与业务变更同一事务提交。停止时不取消已在线程中执行的任务，而是维持 lease heartbeat
直到其收束，避免另一 Worker 并发领取同一任务。

### FR-217 进程级共享 HTTP transport 与连接池 — DONE

依赖：`FR-209`。为 OpenHands、Docker Controller 及相关出站调用复用有生命周期的 HTTP client，配置连接数、
keepalive、超时和关闭；控制通道与普通读取独立限额。

完成：新增进程级 `HttpTransportPool`，普通请求池限制 20 条连接/10 条 keepalive、30 秒 keepalive，控制与
流式请求池限制 4 条连接/2 条 keepalive、15 秒 keepalive；两类池均配置 connect/read/write/pool timeout。
Container 在生命周期结束时统一关闭 sync/async client。OpenHandsRuntime 的 API、工作区、上传和 ask-agent
请求复用普通池；Docker Controller 的控制请求、Runtime SSE 和 wake-up 复用独立控制池，流式响应仍由上下文
管理器在取消或断开时释放。未注入的遗留 DockerControllerClient 通过按端点/作用域共享注册表复用同一池。

### FR-218 控制面资源限制、数据库连接预算与准入 — DONE

依赖：`FR-214`、`FR-216`、`FR-217`。将 CPU/内存/PID、Docker init、DB pool/overflow/timeout、PgBouncer 边界和
SSE/Relay/终端/消息并发配额写入部署与应用配置；按实测 PostgreSQL 上限复核容量。

完成：Settings 增加 `pool_max_overflow`（默认 0）及 Relay Hub 容量/队列/空闲宽限配置；async、blocking、control
和同步兼容数据库引擎统一使用显式 overflow 与 pool timeout，避免连接池在高峰隐式扩张。Compose 为
`migration`、`runtime-provider`、`api`、`stream-api`、`worker` 和 `web` 写入 Docker init、CPU、内存及 PID
上限；API/stream-api/worker 分别使用 8/4/8 条业务连接、无 overflow，blocking pool 按 2/1/4 配置，控制池
固定单连接。SSE 与 Runtime Relay 的订阅者、队列和 Hub 上限通过环境变量下发，终端 TTL/并发继续由 Settings
约束。该容量仍是首轮保护预算，待 FR-219/220 以指标和压测复核后调整。

### FR-219 指标、告警与分布式限流闭环 — DONE

依赖：`FR-212`–`FR-218`。增加 Prometheus 指标、仪表盘/告警与 Redis/Valkey 支持下的跨进程用户/会话限流和
并发租约；没有分布式后端时明确降级为进程内保护。

完成：新增依赖无关的 Prometheus 文本指标端点；API 导出低基数路由耗时/状态、数据库池水位和限流决策，
Runtime Provider 导出 Relay Hub/订阅者及终端附件/tmux session 水位。用户请求与会话消息使用固定一分钟窗口；
配置 `RATE_LIMIT_REDIS_URL` 时通过 Redis/Valkey pipeline 协调跨进程计数，未配置或不可用时明确降级为进程内
窗口并导出 backend 标签。新增 Redis 依赖锁定、Compose 限流环境变量、Prometheus 告警规则和 Grafana 概览面板，
覆盖 API p95、数据库池/Relay 容量、分布式限流失效及拒绝率。指标绝不使用用户、会话、请求或消息内容作为标签。

### FR-220 资源泄漏、故障恢复与性能最终门禁 — DONE

依赖：`FR-210`–`FR-219`。执行分页、事件增量、断连/重连/部署、Relay、SSE、tmux、Worker、HTTP/DB pool、
服务限额和长时间 soak/load 的综合验收；冻结 p95/p99 和资源水位基线，证明回收后回到基线且单个 Runtime
故障不拖慢控制面。

当前进展：修复 FR-217 的验证回归。`OpenHandsRuntime` 与 `DockerControllerClient` 在应用 `Container`
生命周期中继续使用并复用其注册的进程级 HTTP pool；在容器外的单测或一次性工具中改为惰性私有 pool，并提供
显式 `aclose()`，不会继承其他测试或已关闭容器的全局 client。该调整恢复了对 MockTransport 与流响应关闭的
验证，且不改变生产池的连接上限或关闭所有权。

完成边界：用户决定以已部署的基础回归和健康验证收口本切片。2026-09-08 已将 commit `7f5673f` 构建为
linux/amd64 平台镜像并发布至远端；migration 以 0 退出，API、stream-api、Runtime Provider 均 healthy，
Worker 为 Up，页面、Agent 深链、静态资源、指标端点与 FastGPT 登录入口均可用。

运行中验证：本机 Docker/Testcontainers、Redis/Valkey、Prometheus 抓取端及固定 OpenHands Runtime 仍不可用，
因此数据库/SSE、跨进程限流、真实 Runtime 重连/替换、容器资源水位、p95/p99、长时间 soak/load 与部署恢复矩阵
转为实际使用期间的持续观测，不追溯伪记为已执行。完整 Pyright 既有跨模块类型基线诊断继续单独治理。

### FR-221 自动门禁终态投影去重 — DONE

依赖：`FR-220`。

目标：修复自动／连续运行中自定义 Gate 缺少稳定 policy ID 时抛出 `KeyError: 'id'`，并阻止其失败后把同一
OpenHands 已完成事件反复投影为新的 Runtime 完成、重复登记输出 Artifact 和重复派发结束门禁。自动计划冻结时必须
为每条 Gate 生成稳定 ID；历史缺失 ID 的冻结计划不得以未处理异常失败，而应返回可诊断、不会写 Artifact 的受控错误。
`END_BLOCKED` 状态只可由正式新完成事件身份（而非重复读取相同的 active terminal result）恢复执行。对同一
Attempt 与同一正式完成身份，输出准备、Artifact 登记和 END Gate 派发必须只发生一次；现有会话读取／用户主动继续
后产生的新正式完成事件仍可正常进入新一轮投影。不得修改 OpenHands、伪造 event identity 或清理既有 Artifact。

验收：新增自动 Gate ID 冻结、缺失 ID fail-closed、相同完成事件重复读取不新增 Artifact／Gate 任务、以及正式
新完成事件可恢复投影的定向回归；受影响 Python Ruff／`py_compile`、Alembic head、任务状态唯一性与
`git diff --check`。完成后独立 Git commit 并停止；后续 `FR-222` 建立输出版本异常增长熔断。

### FR-222 输出登记幂等与异常增长熔断 — DONE

依赖：`FR-221`。

目标：为 Runtime 输出登记建立持久幂等边界，并在同一 Attempt／输出字段短时间异常增长时停止后续写入、保留
诊断并进入可见故障态；不删除或静默合并历史 Artifact。

### FR-227 Fork 完成边界分页定位修复 — DONE

依赖：`FR-220`。修复长会话中 Fork 从全量事件历史第一页读取 FinishObservation、导致已持久化的完成边界被误判为缺失的问题。必须从用户选择的正式 FinishAction ID 作为 OpenHands 原生 `page_id` 锚点读取后续事件，并按既有 `action_id` / `tool_call_id` 正式关联唯一的 FinishObservation；不得扫描、猜测或重写历史事件。

验收：OpenHands 适配器定向回归覆盖目标事件游标；受影响 Python Ruff／`py_compile`、定向 pytest、`git diff --check`、Alembic head 与任务状态唯一性通过。完成后提交独立 commit 并停止。

完成：Fork 先按正式事件 ID 读取目标 FinishAction，再以同一 ID 作为 OpenHands 原生事件搜索锚点，仅在其后的窗口内按 `action_id` 与 `tool_call_id` 寻找唯一 FinishObservation。长会话不再受最早 100 条历史事件窗口限制；已持久化完成边界可正常传入原生 Fork，事件身份和历史数据均不改写。

### FR-228 Agent 会话首屏与空闲历史预取 — DONE

依赖：`FR-211`、`FR-227`。共享 Agent 工作台必须优先展示 OpenHands 最新活动分支窗口；浏览器在首屏绘制后异步读取全部更早正式事件页，不显示用户触发的“加载更早记录”。事件全量与历史唯一保留在 OpenHands，FlowWeave 不在后台补写、缓存或重建会话。运行中、直接会话与节点会话均适用。UI 的加载窗口不得参与 Fork 边界判断；Fork 只使用用户选择的正式事件 ID 和 OpenHands 正式关联字段。

验收：Web TypeScript typecheck、production build、`git diff --check` 与任务状态唯一性通过；不改变 Runtime 事件身份或任何 OpenHands 历史数据。

完成：共享工作台首次取得 `history_cursor` 后，以浏览器 `setTimeout(0)` 在首屏绘制后逐页读取全部更早记录，并在每页间让出浏览器事件循环；不会建立服务端历史副本，也不显示人工加载入口。该行为不读取或改变 Fork 输入，后端 Fork 仍只向 OpenHands 查询选中的正式事件及其执行边界。

### FR-229 会话列表原生运行态圆环修复 — DONE

依赖：`FR-210`、`FR-212`。每个已加载列表项均按 OpenHands 原生运行状态显示持续旋转的圆环，不能只依赖当前选中会话的本地发送状态。圆环在悬停时必须继续可见；运行会话不显示删除入口，避免替代或遮挡运行提示。运行状态读取继续为一条原生分页 `status=running` 列表快照，不能恢复逐会话 readiness 轮询。

完成：列表项复用全量运行态归一化判断，当前会话仅在一次发送/暂停操作与下一次列表快照之间使用本地状态过渡。OpenHands 运行列表的分页回归覆盖全部运行 conversation ID；页面在可见时继续以 10 秒边界刷新该单个快照。

### FR-223 自动门禁失败语义与操作反馈 — DONE

依赖：`FR-221`。

目标：将自动门禁执行／投递故障与真实输出合同或 Gate `FAIL` 区分展示，避免把平台异常错误呈现为“节点输出不符合要求”。

完成：Gate `ERROR` 保留原始审计记录并进入 `AUTOMATIC_GATE_EXECUTION_FAILED`／`WAITING_HUMAN`，不再自动
Fork 输出修订会话、消耗修订轮次或允许接受为输出风险；自动门禁投递失败、执行失败、输出修订投递失败、启动
Gate `FAIL` 与完成 Gate `FAIL` 在工作台分别展示。只有真实完成 Gate `FAIL` 才会触发自动输出修订；技术故障
可重试当前阶段。

### FR-224 连续运行记录摘要 API — DONE

依赖：`FR-221`。

目标：将连续运行列表收敛为摘要 DTO，只返回列表所需的运行、计划、进度与计数；不得在轮询响应中返回完整
Artifact、Snapshot、NodeRun 或 Gate 详情。

完成：新增 `GET /flow-runs/{parent_run_id}/automatic-runs/summaries`，按一次聚合查询返回连续运行列表所需的
运行标识、名称、状态、定时信息、计划/就绪计数和 NodeRun 进度计数。摘要不包含 `automation_plan` 原文、
Snapshot、NodeRun、Attempt、Artifact 或 Gate 详情；原完整详情端点保留给选中记录后的按需读取。

### FR-225 连续运行详情按需加载与 Artifact 分页 — DONE

依赖：`FR-224`。

目标：前端列表改用摘要 API，选中记录后才读取完整运行详情；Artifact 元数据及内容按需分页／读取，避免运行级与
Attempt 级重复传输。

完成：工作台连续运行左侧 Rail 只轮询摘要；选中记录后才以受父 FlowRun 作用域约束的详情 API 读取该记录。
自动运行详情不再嵌入运行级或 Attempt 级完整 Artifact 数组。新增
`GET /flow-runs/{parent_run_id}/automatic-runs/{run_id}/artifacts`，对 Artifact 元数据实施父记录、Attempt
及可选精确 Artifact ID 作用域校验和分页；响应不包含 `storage_key` 或 `inline_content`。工作台只在
自动运行的输出页读取当前 Attempt 的一页元数据；草稿编辑仅按已绑定 Artifact ID 读取所需输入元数据。预览和
下载继续走已有的单 Artifact content 端点。

### FR-226 自动运行回归验收 — DONE

依赖：`FR-222`–`FR-225`。

目标：完成自动门禁、终态恢复、摘要列表轮询、按需详情和 Artifact 分页的端到端回归；验证历史 Artifact
不会因读路径、轮询或失败恢复被重复投影、重复写入或隐式删除。

验收：覆盖 Gate `PASS`／`FAIL`／`ERROR`、自动终态恢复、摘要响应边界、按需详情、分页 Artifact 作用域以及
历史 Artifact 保留；禁止本切片调用任何删除 Artifact、工作区或自动记录的写路径。

完成：补齐自动 Gate `PASS` 的持久推进断言，并回归 `FAIL` 的第三次修订与第四次转人工、`ERROR` 的受控
阻断、原生运行及完成事件对 `END_BLOCKED` 的恢复，以及同一正式完成身份的幂等保护。摘要 DTO、按需轻量详情
和分页 Artifact 元数据只经读取路径验证；测试不调用 Artifact、工作区或自动记录删除接口，历史 Artifact 保持不变。

### FR-230 历史重复数据只读审计与受确认清理方案 — DONE

依赖：`FR-226`。

目标：为受历史重复 Artifact 影响的自动运行提供只读、可分页且作用域受限的审计报告，精确列出候选重复项、
引用关系、工作区影响和不可自动删除原因；仅生成待用户确认的清理计划，禁止该切片删除 Artifact、工作区、
Attempt 或 FlowRun。

验收：审计不写入业务数据、不读取 Artifact 内容、不触发 Runtime、取消或删除；跨 FlowRun／Attempt 作用域
请求 fail closed。实际清理必须另建依赖本计划且要求用户显式确认的独立切片。

完成：新增受父 FlowRun 约束的
`GET /flow-runs/{parent_run_id}/automatic-runs/{run_id}/artifact-audit`。报告按候选组分页，只读取
Artifact 元数据及关联表，不读取 `inline_content`、`storage_key` 或对象存储内容；也不创建任务、触发
Runtime 或调用取消／删除路径。候选区分“同一正式 Runtime completion identity”的重放证据与仅内容
哈希相同的历史核验线索，并列出 Attempt 输入绑定、冻结计划引用与工作区影响。所有候选均为
`CONFIRMATION_REQUIRED`／`NO_ACTION_IN_THIS_RELEASE`；跨记录 Attempt 关联 fail closed，实际清理仍须在
用户明确确认后另建独立切片。

### FR-231 Agent 会话状态提示与创建时间排序 — DONE

依赖：`FR-229`。会话列表必须以创建时间稳定排序，新消息、标题任务或连接时间更新都不得改变会话的位置。每个会话左侧状态位在 OpenHands 原生运行快照为运行中时显示旋转圆环；已观测到的后台会话完成后继续显示蓝色未读点，直至用户打开该会话。

完成：服务端列表和分页 cursor 改为 `created_at DESC, id DESC`，前端在已加载页面合并后按同一稳定键显示。运行圆环和未读点均位于会话行左侧状态位，互斥呈现；删除按钮仍仅在闲置会话悬停时显示。

### FR-232 历史连续运行门禁标识恢复 — DONE

依赖：`FR-221`。修复 FR-221 对旧冻结计划的安全阻断缺少用户恢复闭环的问题。复制任何旧连续运行计划时，新的可编辑草稿必须补齐缺失 Gate ID；已因 `AUTOMATIC_PLAN_GATE_ID_MISSING` 阻断的历史记录，只有仍为冻结计划、`WAITING_HUMAN`、零 NodeRun 且版本匹配时，才能显式补齐 ID 并重新投递启动任务。完整记录详情必须投影 FlowRun 级阻断代码及节点／门禁位置；工作台针对该精确阻断显示原因和“升级计划并重新启动”，不得将其他人工处理状态误导为可恢复。

完成：复制草稿和受审计恢复命令均只添加缺失 Gate ID，不改写已存在的执行、会话或产物。恢复命令记录 `UPGRADE_LEGACY_AUTOMATIC_PLAN` 人工操作与升级事件，按新的行版本重新投递 `START_AUTOMATIC_RUN`；任何已有 NodeRun、非历史缺失 ID 事件、非冻结或非阻断状态均 fail closed。连续运行详情新增轻量 `automatic_block` 投影，前端显示具体节点和第几条门禁，并要求确认后执行受父 FlowRun 作用域限制的恢复命令。

### FR-233 Agent 会话状态指示器右侧布局修复 — DONE

依赖：`FR-231`、`FR-232`。

目标：恢复会话列表行右侧的运行圆环和完成未读蓝点；状态指示器无论会话是否选中都可见，悬停时隐藏并由同一位置的删除按钮替换；运行中的会话继续禁止删除。

完成：运行圆环和未读蓝点从会话选择按钮左侧状态位移至行右侧绝对定位，保留运行态／未读态互斥和创建时间稳定排序。悬停会话行隐藏状态指示器并显示删除按钮，未选中会话与当前会话使用同一渲染路径。

### FR-234 OpenHands 运行会话列表端点修复 — DONE

依赖：`FR-233`。

目标：让 Web 会话列表使用 OpenHands 正式的运行会话搜索端点，确保未选中的运行中会话也能获得运行态快照。

完成：`running_conversation_ids()` 改用 `/api/conversations/search?status=running`，并保留 OpenHands 分页游标；更新适配器定向测试，避免将按 ID 批量读取端点误作搜索端点。

### FR-235 门禁失败诊断、自动重试与详情弹窗修复 — DONE

依赖：`FR-234`。

目标：门禁执行异常必须保留可诊断的错误证据；自动运行的技术性 `ERROR` 在同一冻结阶段最多重试三次，之后才转人工；门禁详情应明确显示尝试次数和技术原因，并保持弹窗上下留白。

完成：Attempt 详情投影 `error_code` 对应的 `log_excerpt`，前端在异常门禁中显示错误代码、执行原因和审查会话不可用的明确说明。自动门禁 `ERROR`（配置错误除外）按阶段重新投递并记录 `AUTOMATIC_GATE_RETRY_SCHEDULED`，第三次仍失败才进入 `AUTOMATIC_GATE_EXECUTION_FAILED`；既有真实 `FAIL` 的三轮输出修订语义保持不变。详情弹窗高度扣除 backdrop 留白，避免顶部无间隙。

### FR-236 门禁执行配置、供应商切换重试与失败文案收口 — DONE

依赖：`FR-235`。

目标：门禁详情必须显示该次评估实际冻结的门禁 Agent 供应商、模型和思考强度；历史评估缺少单次记录时只可回退到本 Attempt 的冻结门禁策略，不得猜测工作区或当前默认模型。对可重试的门禁技术异常，用户可在对应门禁详情中显式选择另一可用供应商／模型后重新执行当前阶段；旧评估和其原配置必须保留，新的执行记录必须携带新的冻结配置并写入独立审计事件。平台输出合同校验不得显示供应商切换入口。失败说明必须覆盖自动和人工触发的用户自定义门禁技术故障，不能将其误称为“平台自动门禁”；弹窗在所有视口保持与页面顶部的安全间距。

验收：平台定向回归覆盖单次配置投影、受限供应商切换重试、平台门禁拒绝切换和历史配置回退；Web 类型检查／构建覆盖详情中的配置及重试入口；受影响 Python／TypeScript 基础检查、`git diff --check` 与任务状态唯一性通过。完成后使用独立 Git commit 并停止。

完成：每条新的 GateEvaluation 将本次实际使用的供应商、模型与思考强度写入结果审计；详情 DTO 优先读取该不可变记录，旧记录仅回退到同一 Attempt 的冻结门禁策略。技术性 `ERROR` 的当前自定义门禁可在详情中切换到显式选择的可用供应商／模型并重试当前阶段；平台输出合同和非当前历史评估没有该入口。原错误评估保持不变，下一次门禁使用新配置并写入 `GATE_PROVIDER_RETRY_CONFIGURED` 审计事件。详情弹窗提升至导航层之上，并保留 28px 顶部留白；自动门禁失败的概览文案改为覆盖用户自定义门禁、供应商及服务故障。

### FR-237 连续运行当前流转节点保持与默认选中 — DONE

依赖：`FR-236`。

目标：连续运行记录打开时必须默认选择该记录最后一个已持久流转到的 NodeRun。该“当前流转节点”只随新的 NodeRun 流转，不能因节点失败、完成或整个记录进入终态而消失；执行结果仍以独立状态呈现。用户查看历史节点时，当前流转标识继续保留在最后流转节点。

完成：工作台按最大的 NodeRun `sequence_no` 解析稳定的当前流转位置，并在连续记录详情加载后选中其最新 Attempt；历史会话返回携带的精确 NodeRun 继续优先恢复。画布将当前流转标识与失败／完成状态独立渲染，失败的最终节点仍显示失败样式、可被默认选中并保持“当前流转节点”标记。新增三节点浏览器回归覆盖前两节点完成、第三节点失败后的默认选中以及查看历史节点不丢失流转标记。

### FR-238 Gate 决策契约纠正重试 — DONE

依赖：`FR-236`。

目标：Gate Agent 返回合法 JSON 但使用 `INSUFFICIENT_EVIDENCE` 等非契约决策时，必须保持
`PASS`／`FAIL`／`ERROR` 三值协议，不能把“证据不足”误投影为技术执行异常。门禁提示词应明确证据不足、
不完整、冲突或不可验证时使用 `FAIL`；执行器对无效 JSON 和无效决策均只在同一隔离审查会话中纠正一次，
不得猜测或放宽公共枚举。纠正仍无效时保留原有可诊断 `GATE_RESULT_INVALID`。

完成：Gate sidecar 的一次纠正请求现在同时覆盖损坏 JSON、字段契约错误和不支持的 decision；纠正指令明确
`INSUFFICIENT_EVIDENCE` 必须表示为 `FAIL`，只有技术上无法审查时才使用 `ERROR`。节点 Gate 提示词同步
固定该语义，旧失败审计保持不变，后续重试使用严格、可恢复的三值结果。

### FR-239 Gate 审查可解释性与原生过程留存 — DONE

依赖：`FR-238`。

目标：自定义 Gate 的单次评估必须投影其冻结的判定标准以及安全裁剪后的审查输入，令用户能区分“没有输出”
与“有输出但无法证明符合标准”。Gate 的完整审查过程必须由 OpenHands 原生会话事件承载；不得继续使用
不会记录事件的 `ask_agent` 诊断接口冒充可审计对话，也不得在 FlowWeave 另存会话或事件历史。详情页必须
清晰展示结论、标准、审查证据与只读原生过程；历史记录缺少这些冻结投影时应如实说明。

完成：Gate 不再使用不会写入事件的 OpenHands `ask_agent`；每次审查和一次可能的契约纠正均作为同一
隔离 Gate Conversation 的原生用户回合执行，详情可以读取其正式事件。每条新评估还会冻结并安全投影
文字判定标准、可选脚本、输入／候选输出元信息、preview 类型和下游合同；不复制 Artifact 正文、URL、
storage key 或会话事件到控制面。END Gate 提示词明确 `outputs` 是候选产物来源，非空时逐项审查并引用
Artifact ID。旧评估保留原状，页面会明确说明其当时没有可恢复的原生过程。

### FR-240 门禁定义与审查历史分层展示 — DONE

依赖：`FR-239`。

目标：工作台门禁页先按冻结 Gate policy 展示三条可点击定义记录（判定提示词、可选 Python 脚本、模型），
再按该 Gate 展示所有单次审查记录。审查记录按创建时间倒序并在客户端分页；`PASS`、业务判断 `FAIL` 与
技术性 `ERROR` 均不得折叠或遗漏，每条均可进入其只读详情。

完成：每个自定义 Gate 现在先展示冻结的“判定提示词／可选 Python 脚本／模型配置”三条记录，均可只读查看；
其下按创建时间倒序分页展示每次审查。`PASS`、`FAIL` 与 `ERROR` 均保留独立行，技术失败显示为“执行异常”，
旧 Gate 定义缺失的历史记录与平台确定性输出合同也保留各自的只读记录列表。单次详情的冻结标准改标为审计副本，
避免与上方定义混淆。

### FR-242 门禁侧栏按门禁维度收口 — DONE

依赖：`FR-241`。

目标：门禁结果侧栏只展示每个 Gate 的紧凑入口（自定义 Gate 显示为“门禁 1／门禁 2”，平台确定性校验显示为
“平台交付与映射校验记录”），辅以最新状态和记录数。门禁定义与逐条执行记录均为内部详情：用户打开对应 Gate
后才显示冻结定义、按时间倒序分页的执行记录与单条详情入口。不得折叠、删除或重写 GateEvaluation。

验收：Web 类型检查、构建和定向浏览器回归覆盖紧凑侧栏、Gate 详情打开、定义查看、执行记录分页与单条详情；
`git diff --check`、任务状态唯一性通过。完成后独立提交并停止。

完成：门禁结果侧栏现在仅展示按 Gate 维度聚合的紧凑入口，显示最近一次状态、摘要和记录数；自定义 Gate 以
“门禁 1／门禁 2”呈现，平台校验保留“平台交付与映射校验记录”。点击入口后才打开对应 Gate 的冻结定义、
倒序分页执行记录和单条详情入口，避免内部执行记录撑满侧栏。门禁失败操作文案同步改为“根据门禁结果调整”，
不再提示自动返工。Web `typecheck`、生产构建和 `git diff --check` 通过；全量 ESLint 仍被既有
`AgentSessionWorkbench.tsx:1836` Hook dependency warning 阻断，未伪记为本切片问题。

### FR-243 门禁执行异常的 Attempt 级配置编辑与重试 — DONE

依赖：`FR-242`。

目标：自定义 Gate 的技术性 `ERROR` 可在当前 Attempt 中修改提示词、可选 Python 脚本和模型配置，然后重试
当前 Gate 阶段。变更只能写入 `NodeAttempt.gate_policies_json` 的已复制副本，既有 GateEvaluation 保持不变，
不得回写节点资产、流程预设或后续复制节点的预设。平台确定性校验与历史 Gate 一律不可编辑。

验收：定向服务回归证明 Attempt 副本更新、旧评估不被改写、系统 Gate 拒绝修改；Web 类型检查／构建与
`git diff --check`、任务状态唯一性通过。完成后独立提交并停止。

完成：技术 `ERROR` 的自定义 Gate 详情现在允许编辑当前 Attempt 副本中的判定提示词、可选 Python 脚本和
模型配置，再以同一状态版本重试当前阶段。服务端只更新 `NodeAttempt.gate_policies_json` 中匹配的 Gate，
并在 `GATE_RETRY_CONFIGURED` 事件中记录模型与字段是否变化，不记录用户文本；旧 GateEvaluation 的配置和
结果不变。平台确定性校验、历史 Gate 及业务 `FAIL` 均继续拒绝该入口。Attempt 级直接回归、Python 编译、
Alembic head、Web typecheck／生产构建与 `git diff --check` 通过。

### FR-241 自动门禁业务失败停止 — DONE

依赖：`FR-240`。

目标：自动／连续运行中的 Gate 业务判断 `FAIL` 必须立即停止自动流转并保持当前 Attempt 的
`START_BLOCKED` 或 `END_BLOCKED` 状态，进入 `WAITING_HUMAN`。不得再按次数自动 Fork 主节点会话、
发送修订提示词、修改当前会话 locator，或把第三／第四次失败伪装成单条门禁记录。技术性 `ERROR` 保持
其既有受控故障与人工重试边界；人工风险接受和后续显式“根据门禁结果调整”仍作为独立动作处理。

验收：定向回归证明自动 END Gate `FAIL` 不调用修订 Fork、不会产生 `AUTOMATIC_OUTPUT_REMEDIATION_*`
事件，并以 `AUTOMATIC_GATE_REVIEW_REQUIRED`／`decision=FAIL` 进入人工处理；受影响 Python 语法、Ruff、
Alembic head、任务状态唯一性与 `git diff --check` 通过。完成后独立 Git commit 并停止。

完成：自动运行的 `FAIL` 现在保留在当前 Gate 阻断状态，并把 FlowRun 置为 `WAITING_HUMAN`；不再创建
自动修订 Fork、不再改写 Attempt 的主会话、也不再写入三轮修订耗尽事件。运行事件显式携带
`decision=FAIL`，供工作台区分业务判断失败与技术执行异常。定向回归直接通过；完整 pytest 因本机 Docker
daemon 不可用、Testcontainers 数据库 fixture 初始化失败而未能执行。受影响模块 `py_compile`、Alembic 唯一
head、任务状态唯一性与 `git diff --check` 通过；Ruff 仅报告修改前已存在的 import 排序及第 8048 行超长问题，
本切片未扩大该无关差异。

### FR-244 门禁历史弹窗可读性收口 — DONE

依赖：`FR-243`。

目标：门禁历史弹窗在较矮视口中仍应保留明确的顶部安全间距，完整展示三条门禁定义，并只保留右上角关闭
入口；不应再用重复的底部“关闭”按钮占用执行记录的可视高度。

完成：Gate 历史弹窗改为从视口顶部预留 48px，底部保留 28px；移除底部 footer 和重复关闭按钮，释放记录区
高度。三条冻结定义记录均设置了稳定的最小行高，内容过长时继续由弹窗正文滚动，不会压缩或遮蔽模型配置。
Web TypeScript typecheck、production build、唯一 Alembic head `0103_runtime_artifact_proj_idem` 与
`git diff --check` 通过；无迁移。

### FR-245 降级流转改为选择已有节点输出 — DONE

依赖：`FR-241`。

完成：自动门禁失败不再进入隐藏三轮返工；新记录停在门禁阻断状态，人工可重新执行门禁、根据门禁结果调整并重试，或填写理由接受风险。历史三轮返工耗尽记录不做兼容改造，由人工按既有降级入口处理。降级强制流转改为从当前节点已有 Artifact 输出中按字段选择并复用，服务端按 FlowRun、节点执行记录、字段和类型校验产物归属后再创建人工降级产物，不要求用户填写 Runtime 文件路径。门禁 Agent 的结果契约和纠正提示统一要求中文，详情只显示中文结论和原生审查对话入口。

Web TypeScript typecheck、Python `compileall` 与 `git diff --check` 通过；新增定向 API 回归覆盖同一节点输出复用和跨 FlowRun 产物拒绝。该回归在本机因 Docker daemon 不可用、Testcontainers PostgreSQL fixture 初始化失败而无法执行；无迁移。

### FR-246 终态输出缺失即时阻断与连续记录状态收敛 — DONE

依赖：`FR-245`。

目标：自动／连续运行已由 OpenHands 明确完成、但缺少冻结必填输出时，`RUNTIME_OUTPUT_MISSING` 必须被识别为确定性业务结果，首次确认即进入 `END_BLOCKED`／`WAITING_HUMAN`，不得按 Worker 的通用指数退避继续重复对账。保留在 `END_BLOCKED` 后对同一原生会话的新用户回合的正式事件订阅；只有新原生执行才能恢复 Attempt，不把历史 Finish 重复投影为运行。连续记录左栏摘要和右侧详情在选中同一记录时必须使用同一详情快照的状态，避免独立 5 秒轮询短暂显示“运行中”与“等待人工处理”互相跳变。

验收：补充 Worker 对确定性缺输出的永久失败回归、连续记录选中详情的状态覆盖浏览器回归；受影响 Python／Web 静态检查、Alembic head、任务状态唯一性与 `git diff --check` 通过。无迁移，不修改 OpenHands。

完成：Worker 将 `POLL_RUNTIME` 的 `RUNTIME_OUTPUT_MISSING` 分类为永久失败，首次读取到“本轮已完成但缺少必填输出”便由既有自动运行失败投影写入 `END_BLOCKED`／`WAITING_HUMAN`，不再进行 10 次指数退避；`END_BLOCKED` 的原生会话订阅与后续新回合恢复语义不变。选中连续记录后，左侧状态使用该记录详情快照，且暂停同一记录摘要的独立轮询，避免摘要滞后时与右侧详情反复显示冲突状态。新增确定性错误分类与摘要滞后浏览器回归。

### FR-247 FlowRun 候选输出集与门禁流转语义 — DONE

依赖：`FR-246`。

目标：将一次正式完成事件的必填输出冻结为后台候选输出集；重复投影按完成事件身份幂等，END 门禁只审查当前集并记录门禁结论，Fork 修订时替代旧集。页面和读取接口只返回当前集；下游只使用最新且门禁通过集中的固定 Artifact ID，拒绝历史输出和无序同字段查询结果。门禁业务失败与执行异常保持独立状态，旧 Artifact/门禁记录继续作为审计保留。

验收：受影响 Python `py_compile`、Ruff、候选集状态单元测试、迁移脚本解析、`git diff --check` 与任务状态唯一性通过；集成测试因本机 Docker daemon 不可用未运行。本切片使用独立 Git commit。

### FR-248 FlowRun 列表执行概览去单节点化 — DONE

依赖：`FR-247`。

目标：FlowRun 列表不得将最后创建的 NodeRun 伪称为唯一“当前节点”，因为一个 Run 可同时保留多条节点执行记录、重试与人工等待。列表状态列只呈现 FlowRun／Runtime 状态；执行概览必须按全部 NodeRun 提供总数、未结束、已完成、失败、已取消和需人工处理计数，且“需人工处理”须汇总全部活动记录的最新 Attempt，不能只取最后一条记录。

完成：`GET /flow-runs` 删除虚假的 `current_node_*` 与 `current_attempt_state` 摘要字段，修正 `active` 为真实的活动 NodeRun 数，并新增总数、失败、已取消和需人工处理计数。运行列表改为“运行状态／执行概览”，不再搜索或展示“当前节点”；无记录时如实显示“尚无执行记录”。

### FR-249 FlowRun 当前容器资源摘要 — DONE

依赖：`FR-248`。

目标：FlowRun 列表不得展示任何 NodeRun 或 Attempt 信息。改为展示当前 active Runtime generation 的截短 Docker Container ID、generation 与 CPU、内存、容器可写层存储上限。物理 Runtime replacement 或恢复期间必须清空旧容器摘要；只有新 generation 成为 `ACTIVE` 且容器观察为 `RUNNING` 后，才展示其新 ID 和该容器冻结的资源上限。持久工作区不作为容器存储误报。

完成：运行列表将“执行概览”替换为“运行资源”，不再返回或显示节点进度、当前节点或待处理计数。Runtime 资源摘要按 active generation 关联当前 ManagedSandbox，仅返回截短 Container ID、generation、镜像/创建时间和资源上限；新建 Runtime 将 CPU、内存与容器存储上限冻结到受控 Provider spec，replacement 复制相同 spec，新容器激活后列表自动切换。

### FR-250 FlowRun 当前容器资源用量 — DONE

依赖：`FR-249`。

目标：运行资源不能只显示配置上限，必须同时展示当前绑定容器的 CPU 实时使用百分比、内存已用字节数和容器可写层已用字节数。用量必须经 Runtime Provider 从 Docker 当前观测读取，不能复用历史 generation、节点或 Attempt 数据。Docker 宿主不支持可写层配额时，不得将目标配置误报为已生效上限，应明确显示“无硬上限”。

完成：Runtime Provider 新增受 scope、资源 ID 和所有权标签验证保护的只读 usage 接口；仅对当前 `RUNNING` Agent Runtime 返回 Docker `stats` 和 `inspect --size` 的 CPU、内存、可写层用量及真实存储配额。FlowRun 摘要必须同时取得该实时观测才展示容器信息；列表以“已用 / 上限”显示 CPU、内存和存储，对无 StorageOpt 的容器明确标注“无硬上限”。replacement 或统计读取失败期间不保留旧 generation 的资源值。

### FR-251 FlowRun 容器资源摘要精简 — DONE

依赖：`FR-250`。

目标：运行列表的资源区只保留当前容器、CPU/内存实时用量及其上限，并显示该容器绑定的宿主机项目目录；不再展示容器可写层存储或镜像引用。宿主机路径只能由当前 Runtime 的规范化 FlowRun allocation 相对路径和受控 Docker host workspace root 推导，任何缺失或非法分配值均不得显示。

完成：资源投影新增经过固定 `.flow-run-runtimes/<scope-digest>/<run-id>` 格式校验的宿主机项目挂载源路径；页面将其呈现为“宿主机挂载 `<host>/workspace/project` → `/runtime/workspace/project`”，并移除存储和镜像行。路径仍只随 `ACTIVE`、`READY`、`RUNNING` 的当前 generation 返回，因此 replacement 后自动切换。

### FR-252 连续运行历史输入与输出按需展示 — DONE

依赖：`FR-247`、`FR-251`。

目标：连续运行详情继续不内嵌运行级或 Attempt 级 Artifact 数组；用户选中任一历史或已完成 Attempt 后，工作台必须通过既有受父 FlowRun 和精确 Artifact ID 作用域约束的分页元数据接口，展示其已冻结的输入绑定与当前候选输出集。不得将 Artifact 内容、`storage_key` 或完整 Artifact 集重新加入轮询详情，不得改写候选输出集、输入绑定、Artifact、Attempt 或 FlowRun。

验收：补充浏览器回归覆盖已完成连续记录的输入和输出元数据展示；Web typecheck／production build、`git diff --check`、Alembic head 与任务状态唯一性通过；无迁移。

完成：连续运行历史 Attempt 的概览页现在从既有、受父 FlowRun 和精确 Artifact ID 作用域限制的元数据端点按需读取输入绑定；输出页按当前候选输出集冻结的 Artifact ID 读取，不再依赖轻量详情中刻意省略的 Artifact 数组。响应继续不含 Artifact 内容或 `storage_key`，不修改任一 Artifact、输入绑定、候选集或执行状态。

### FR-253 OpenHands Token 用量主动对账 — DONE

依赖：`FR-252`。

目标：不再只在用户打开会话、读取事件或门禁刚完成时才更新 Token 用量。Worker 必须定期从每个活跃的 Agent 会话和节点会话读取 OpenHands 正式的累计 usage，并写入已有的单调高水位 bucket，使会话、NodeRun、Attempt、FlowRun 和门禁的已有汇总投影在无人打开页面时也能更新。对账不得创建会话、写 OpenHands 事件或重复累计费用；Runtime 恢复失败时应保持读侧可用并重试。

完成：Worker 复用维护循环、以持久化 due-time 和 `SKIP LOCKED` 每轮认领有限会话；默认每 5 分钟对账 5 条，连接失败后 30 秒重试。OpenHands 读取始终在数据库事务外且受现有 Worker I/O 上限约束，成功结果只经现有 high-water usage 投影落库。新增调度字段与迁移；Worker 以 bypass 扫描时会将 bucket 明确归属到 binding 原用户，以保证租户读取不会把新 usage 过滤成 0。

### FR-254 模型服务删除与 OpenAI Responses API Key 协议 — DONE

依赖：无。

目标：管理员可以直接删除模型服务，不再因 Agent 会话或自动运行计划引用而阻塞。既有会话不得被静默换模，删除后清空其模型绑定并要求用户在下次发送前显式选择其他模型；自动运行计划则只可稳定选择其余已连接服务中的启用默认模型，无替代项时清空配置并安全要求重新配置。新增 API Key 服务的 OpenAI 调用协议选择，兼容既有 `/chat/completions`，并支持最新 `/responses`；Codex OAuth 必须固定走 Responses。

完成：删除服务会保留会话绑定但清空 `model_provider_id`、模型名和推理强度；自动计划按服务名称、ID 稳定选择替代 `CONNECTED` 默认模型，或在没有可用替代时清空模型配置。删除响应返回会话和自动计划的重配统计。API Key 服务持久化 `CHAT_COMPLETIONS`／`RESPONSES` 协议，并将 Responses 配置贯通 Runtime、会话标题和 Prompt Gate；API Key 继续加密保存。模型服务弹窗提供对应协议选项及新的删除反馈。新增迁移 `0108_model_provider_api_protocol`，顺接 `0107_usage_reconcile`。

### FR-255 FlowRun 列表移除同步容器监控 — DONE

依赖：`FR-251`。

目标：`GET /flow-runs` 必须只读取数据库中的 FlowRun、Snapshot、Runtime 生命周期和 Token 用量投影，不能为列表轮询同步读取 Docker Runtime 的 CPU、内存、存储、容器 ID 或宿主机路径。运行列表不再展示容器资源列；Runtime Provider 的受所有权保护 usage 接口保留给未来按需监控使用。

完成：列表 readiness 投影移除了对每个 active Runtime 的 Docker usage 调用及关联容器查询，`runtime_resource` 不再出现在列表 DTO。前端删除“运行资源”列和实时 CPU／内存／宿主机路径展示，保留逻辑 Runtime 状态、暂停／启动操作和 Token 用量。

### FR-256 FlowRun 列表异步容器资源加载 — DONE

依赖：`FR-255`。

目标：恢复运行资源列，但首个 `GET /flow-runs` 响应只能读取数据库投影并优先渲染记录。当前容器的 Docker usage、容器 ID 和宿主机挂载路径必须经单独、按 FlowRun 请求的只读接口异步加载，任何 Docker 慢响应或失败均不得延迟列表。

完成：新增 `GET /flow-runs/{run_id}/runtime/resource`，仅在 owner Runtime 为 `ACTIVE`、当前 generation 为 `READY` 且受管容器仍为 `RUNNING` 时读取受所有权校验保护的 Docker usage；其他生命周期或 Docker 观测错误均安全返回 `resource: null`。运行列表先渲染数据库记录，随后只为 `ACTIVE` 条目独立请求资源信息；单元格加载时明确提示“不影响运行列表加载”，10 秒低频刷新，不随 1.5 秒列表轮询重复查询。

### FR-257 会话引用原消息定位反馈 — DONE

依赖：无。

目标：会话引用预览中的“定位原消息”除平滑滚动到原 OpenHands 事件外，还要在滚动完成后短暂强调目标消息，使用户能立即确认引用来源；不得改变事件内容、引用 identity 或会话状态。

完成：引用定位先关闭预览并平滑滚动到由正式 `event_id` 标识的原消息，随后为该条用户或助手消息添加 1.8 秒短暂高亮；高亮自动清除，重复定位会重置计时器，组件卸载时清理计时器。减少动态效果偏好下保留静态短暂强调。新增浏览器回归覆盖定位、可视区和高亮自动清除。

### FR-258 Agent 会话失败原因细分 — DONE

依赖：`FR-257`。

目标：Agent 会话不得把模型流不完整、空响应、超时、网关连接失败、服务不可用、额度/限流、凭据/权限、上下文限制、请求协议、安全策略或未知执行错误笼统呈现为“网络连接异常”。页面只依据 OpenHands 正式安全投影的 `error_code` 与 `content` 分类，不改写事件、持久化错误副本或推断物理 Runtime。

完成：会话失败卡片改为分类标题和可操作说明；`LLMNoResponseError` 中含 `ResponseIncompleteEvent` 明确显示“模型返回不完整响应”，不再误导为浏览器断网。未知错误保留安全详情与错误码，并明确标为未分类执行错误。新增浏览器回归覆盖模型服务暂不可用与不完整流响应两个容易混淆的类别。

### FR-259 简化 Hook 能力仓库与 OpenHands 原生注册 — DONE

依赖：无（新需求切片）。

目标：将 Hook 恢复为能力仓库的受治理能力，但只暴露一个固定的产品表单：名称、说明、一个正式 OpenHands 回调事件；对 `pre_tool_use` / `post_tool_use` 明确填写工具 Matcher 并提供 `*`、`terminal`、`browser`、`mcp_.*`、`file_.*` 示例；再从上传文件二选一配置提示词或 Shell 脚本。不得暴露 JSON HookSet、多事件、多 Hook、Agent Hook、异步、超时、命令或平台执行器。

完成：前端使用能力仓库既有 modal、按钮选择器和文件上传样式增加第六个 Hook 模块，不使用原生 select。后端将 UTF-8 `.md` / `.markdown` / `.txt` 提示词或 `.sh` 脚本编译为固定 OpenHands 1.44.0 `hook_config`；提示词直接形成 Prompt Hook，脚本按 artifact digest 校验后物化到会话能力只读挂载，并形成 Command Hook。Hook 只允许在创建 Agent Conversation 时冻结，既有会话的动态能力接口拒绝 Hook。新增数据库约束迁移以保存 `HOOK`（并与现有创建期 Agent Definition 对齐）引用；OpenHands 仍是 Hook 生命周期、执行与事件的唯一所有者。

验收：受影响 Python Ruff/格式检查、语法编译、Alembic 唯一 head、Web typecheck 和 production build、Hook 编译/脚本物化/会话冻结的无容器直接冒烟、`git diff --check` 与任务状态唯一性通过。定向 pytest 因本机 Docker daemon 未运行，无法启动其 PostgreSQL Testcontainers fixture；未将其记为通过。

### FR-260 Hook 编辑弹窗小视口可用性修复 — DONE

依赖：`FR-259`。

目标：修复新建 Hook 弹窗在较矮视口中由整体弹窗滚动造成的表单与底部发布操作被裁切问题，不改变 Hook 的事件、Matcher、上传文件、冻结或 OpenHands 注册语义。

完成：Hook 弹窗改为受限高度的纵向弹性容器：标题区和底部“取消／发布 Hook”操作栏固定可见，只有中间表单区独立滚动；窄高度下进一步缩小内边距、事件卡片间距和按钮间距，保留所有字段与可访问操作。

验收：Web TypeScript typecheck、production build、受影响 `CapabilitiesPage.tsx` ESLint 与 `git diff --check` 通过。

### FR-262 Hook 编辑弹窗标题顶部留白修复 — DONE

依赖：`FR-260`。

目标：在保留标题与底部操作栏固定、中段表单独立滚动的前提下，恢复 Hook 编辑弹窗标题相对于弹窗上沿的产品留白，避免“新建 Hook”紧贴弹窗顶部。

完成：常规视口的标题区顶部内边距提升到 30px；较矮视口仍保留 22px 的明确顶部留白，不再将标题压缩到弹窗边缘。

验收：Web TypeScript typecheck、production build、受影响 `CapabilitiesPage.tsx` ESLint 与 `git diff --check` 通过。

### FR-263 Hook 编辑弹窗常用桌面视口紧凑布局 — DONE

依赖：`FR-262`。

目标：让 Hook 的短配置流在常用桌面视口内尽量一次完整可见，无需滚动读取回调事件、工具 Matcher、执行方式、文件上传和发布操作；极窄或极矮视口继续保留可达性兜底。

完成：编辑器加宽为适合六项回调事件同排展示的桌面布局；事件卡、Matcher 示例、执行方式、上传区和说明区均缩小内边距与排版密度。常用桌面宽度显示六项事件一行，并将工具 Matcher／执行方式及文件上传／运行语义分别成对横排，消除主要配置流的纵向滚动；宽度不足时有序回退为三列，极窄或极矮视口才保留中段滚动。

验收：Web TypeScript typecheck、production build、受影响 `CapabilitiesPage.tsx` ESLint 与 `git diff --check` 通过。

### FR-264 Hook 紧凑布局标题留白优先级修复 — DONE

依赖：`FR-263`。

目标：防止 Hook 紧凑视口样式覆盖标题区的产品留白，确保在压缩表单密度后，“新建 Hook”仍与弹窗上沿保持清晰距离。

完成：将标题区的顶部内边距置于 Hook 样式最后并固定为常规 30px、较矮视口 24px，使其不再被紧凑布局覆盖；其他区域保持 FR-263 的一次可见布局。

验收：Web TypeScript typecheck、production build、受影响 `CapabilitiesPage.tsx` ESLint 与 `git diff --check` 通过。

### FR-265 Hook 中等桌面宽度紧凑布局修复 — DONE

依赖：`FR-264`。

目标：使 Hook 紧凑桌面布局适配浏览器缩放后的中等有效宽度：六个事件仍在一行展示，标题顶部留白稳定；仅在真正窄屏时才回退为三列。

完成：移除不必要的三列事件回退：FlowWeave 的桌面最小宽度下，约 780px 编辑器已经可承载六个紧凑事件卡，因此浏览器缩放后的中等有效宽度也固定使用六项同排和双列主体布局；标题留白规则使用 `section.modal.hook-editor` 最终精确选择器。

验收：Web TypeScript typecheck、production build、受影响 `CapabilitiesPage.tsx` ESLint 与 `git diff --check` 通过。

### FR-266 Hook 编辑器紧凑规则优先级收口 — DONE

依赖：`FR-265`。

目标：保证 Hook 专属紧凑布局不被通用能力编辑器或 Modal 样式覆盖：在当前桌面有效宽度保持六项事件一行、下方四个模块两列，以及稳定的标题顶部留白。

完成：以 `section.modal.capability-source-editor.hook-editor` 和直接子元素选择器锁定编辑器宽度、六列事件网格、两列主体和标题完整内边距；不再依赖通用 `.hook-editor` 规则的层叠顺序。

验收：Web TypeScript typecheck、production build、受影响 `CapabilitiesPage.tsx` ESLint 与 `git diff --check` 通过。

### FR-267 CLI 与 Skill 运行事件／Hook 同步 — DONE

依赖：`FR-266`。

目标：将 FR-204–FR-207 的用户可用运行事件触发器与 FR-259 的受控 OpenHands Hook 导入同步到可发布的 `@flowweave-ai/cli` 和仓库页面 Skill。CLI 必须提供事件触发器的读取、创建和追加版本命令，并让 Hook 导入传递受控元数据；Skill 必须删除“Hook 已下线”的过期断言，新增事件触发器治理、安全和不可变版本说明。不得引导 Docker、Runtime Provider、数据库或 OpenHands 私有 API 旁路。

完成：CLI 升级至 `0.4.0`，新增 `event-trigger list|get|create|version`，并让 `capability validate|import --type HOOK` 接收名称、事件、matcher、模式与说明的受控字段；新增事件触发器页面 Skill，修正能力与基准 Skill、npm CLI 文档和包 README。所有写路径继续支持 `--dry-run`；事件动作配置禁止明文 Secret。未修改平台 API、Runtime 或 OpenHands 实现。

### FR-261 动态 Runtime 共享只读 Maven 仓库与配置 — DONE

依赖：无（部署运维新需求）。

目标：保留 Runtime 镜像内已验证的 `mvn` 二进制；由 Runtime Provider 以显式配置将宿主机 Maven 根目录整体只读挂载到每个 Environment Setup、FlowRun Runtime 与 Agent Workspace Runtime 的同一绝对路径。该根目录必须含 `Repository/` 与 `conf/settings.xml`，以保留现有 `localRepository` 路径。Provider 在创建前 fail closed 校验根目录、仓库、配置目录和 settings 文件，拒绝符号链接。所有受控 Maven 调用通过 `MAVEN_ARGS=-s <root>/conf/settings.xml` 使用共享配置。现有 Runtime 通过正式 generation replacement/recreate 恢复，不能删除 Workspace、Volume 或 Conversation 状态。

验收：Runtime Provider 定向测试、Python 格式／静态检查、Compose 渲染与安全检查；使用 commit 绑定的远端预检、定向平台镜像部署、既有动态容器受控重建，验证只读挂载、`mvn -version` 与 settings 生效；`git diff --check` 和任务状态唯一性通过。

完成：增加 `MAVEN_SHARED_HOST_ROOT` 显式配置；Runtime Provider 仅在该根目录、`Repository/`、`conf/` 和 `conf/settings.xml` 均为非符号链接的受控路径时创建动态容器。共享根按同一绝对路径只读挂载，settings 同时只读挂载为容器默认 `~/.m2/settings.xml`，并导出 `MAVEN_ARGS`。空环境变量明确禁用功能，避免误将 Provider 当前目录作为宿主 Maven 根。远端部署后须由本切片 commit 绑定构建，已运行 FlowRun 通过正式 replacement、Agent Workspace 通过受管 recreate 更新挂载；不删除 Workspace、Volume 或 Conversation 状态。

### FR-268 Runtime 基础工具链预装 Vim — DONE

依赖：无（部署运维新需求）。

目标：在所有 FlowWeave 自维护的默认镜像（平台、OpenHands Runtime、依赖构建器、两类 Sandbox、Web、PostgreSQL 和初始化 Alpine）的工具链中显式安装 `vim`。后续 Environment Setup、Agent Workspace 与基于新基础镜像发布的 FlowRun Runtime 可直接使用该命令。已发布 Environment Version 的镜像 digest 保持不可变；既有 FlowRun 通过新版本和正式 generation replacement 切换，Agent Workspace 通过受管 recreate 切换，禁止进入容器临时安装或直接操作历史 Attempt 容器。

验收：所有 Dockerfile 的 commit 绑定远端 `linux/amd64` 构建及 `vim --version` 镜像探针通过；所有已运行 Compose 服务定向重建，使用正式受管生命周期验证新 Agent Workspace Runtime 与新发布 Environment Version 的 Runtime 均可解析 `vim`，且 Workspace、Volume 与 Conversation 状态不变。

完成：在各自镜像安装层添加 `vim`，并将 OpenHands Runtime 的逐命令 fail-closed 探针纳入 `vim`。

### FR-269 OpenHands 完成事件投影与人工对账 — DONE

依赖：无（运行投影修复）。

目标：以 OpenHands 当前活跃分支的正式 `ActionEvent(id) / FinishAction` 作为节点输出完成事实；FlowWeave 的完成投影仅为可重放、可审计的派生记录，不能作为承认新 OpenHands 完成事件的前提。修复历史 `END_BLOCKED / RUNTIME_COMPLETION_IDENTITY_UNKNOWN` 记录可由人工发起受限对账：系统重新读取同一节点会话的活跃分支、冻结输出合同和受管工作区文件，以正式 FinishAction ID 幂等补登候选 Artifact 并重新进入完成门禁。不得接受人工指定事件 ID、路径、文件或直接数据库写入；缺少正式 FinishAction、合同不符、文件越界或内容读取失败必须拒绝补登。

验收：OpenHands 适配器定向回归证明完成身份为 FinishAction ID 而非 leaf cursor；Runtime wakeup 定向回归覆盖无历史 FlowWeave 完成投影时的新正式 FinishAction 仍可投影、相同 FinishAction 不重放；人工对账命令只接受当前活跃分支正式完成、写入审计并复用正常 Artifact/Candidate/Gate 路径。受影响 Python Ruff/格式/`py_compile`、Web ESLint/typecheck/build、Alembic head、任务状态唯一性与 `git diff --check` 通过。

完成：`RuntimeResult.completion_event_id` 现在只承载 OpenHands 正式 `FinishAction ActionEvent.id`，而 `cursor` 继续保留 leaf/读取锚点语义。`END_BLOCKED` 状态下的原生新完成不再要求存在历史 `RUNTIME_COMPLETION_PROJECTED` 记录；相同 FinishAction 仍由既有 Candidate/Artifact 唯一约束幂等拒绝重放。历史 `RUNTIME_COMPLETION_IDENTITY_UNKNOWN` 或 `RUNTIME_COMPLETION_IDENTITY_MISSING` 记录可通过 `POST /node-attempts/{attempt_id}/reconcile-runtime-completion` 受控重放：服务端只读取当前活跃分支结果，重新校验冻结输出合同和受管工作区，并写入人工动作与运行审计。补登成功后直接进入既有 `_apply_runtime_result`，派发 END Gate；自动运行的 Gate PASS 保持既有 durable advance/后继节点流转，人工运行保持既有验收语义。

### FR-270 无理由完成对账与候选输出集模式修复 — DONE

依赖：FR-269。

目标：完成事件对账仅需提交 Attempt 状态版本，禁止要求用户填写理由；补登审计只记录服务端验证得到的正式 FinishAction 身份。同时修复 `CandidateOutputSet` 继承租户基础模型却缺失 `owner_user_id` 数据库列的问题，确保历史候选集按所属 Attempt、NodeRun 和 FlowRun 的所有者回填，避免对账读取候选集时出现模式漂移。

验收：定向 Runtime 对账回归覆盖无理由请求与无理由审计载荷；迁移语法解析与 Alembic 唯一 head 通过；受影响 Python 与 TypeScript 静态检查、Web 构建、`git diff --check` 和任务状态唯一性通过。

完成：`POST /node-attempts/{attempt_id}/reconcile-runtime-completion` 现仅接受 `expected_state_version`，工作台删除“对账原因”输入并可直接确认补登。新增迁移 `0110_candidate_output_set_owner` 回填并强制 `candidate_output_sets.owner_user_id`，使部署中现有模型查询与 PostgreSQL 模式一致。

### FR-273 节点会话首屏运行态与历史预取隔离 — DONE

依赖：`FR-228`、`FR-229`。节点会话打开时必须先恢复最新 OpenHands 窗口和原生运行态；旧历史页只能在会话空闲后低优先级预取，不能占用 `input-readiness` 或确认读取的 Runtime/数据库预算，更不能让尚未确认状态的会话错误显示为暂停／继续。

完成：浏览器在最新窗口存在未完成正式用户事件、原生运行态读取尚在进行或明确运行中时暂停旧历史预取；首次 Runtime 状态延迟时由该正式事件暂时维持“正在处理”，只有 OpenHands 明确返回 `paused` 才显示继续。平台为 `history_cursor` 旧页增加独立的单并发线程与数据库连接 lane，节点和独立 Agent 路由均从该 lane 读取；交互事件、`input-readiness`、确认读取继续保留互动 lane。API 互动 lane 从每进程 2 提升为 4，旧页不再能耗尽会话状态预算。模型网关 502 仍按 OpenHands 正式错误显示，绝不伪装为暂停。

验收：Python `py_compile`、历史／交互 lane 定向 pytest、Web TypeScript typecheck、受影响 Web ESLint、production build、Compose 渲染、Alembic head、任务状态唯一性与 `git diff --check`；以 commit 绑定方式部署共享平台镜像，先运行 migration，再重建 runtime-provider、api、worker 与 stream-api，验证节点会话运行态、历史预取与公网入口。

### FR-271 Agent 会话模型无事件等待上限 — DONE

依赖：无（运行稳定性修复）。

目标：修复 Agent Workspace 与节点会话的流式模型请求将 OpenHands/LiteLLM `timeout` 传为 `None`，使上游在不产出 token、错误或正式事件时无限占用当前轮，已配置的重试链永远无法开始。统一 LLM payload 必须对每次请求使用 60 秒上限，并保留短退避的有界重试；超时后只能由 OpenHands 写入正式失败事件，禁止浏览器重发用户消息、伪造回复、修改会话事件或替换 Runtime。该规则同时覆盖新建会话、会话内换模、FlowRun 节点会话和 summarizing condenser。

验收：OpenHands 适配器定向 pytest 断言标准模型、Codex OAuth Responses、会话内换模及 condenser 均使用 `timeout=60` 和 `num_retries=2`；受影响 Python 静态检查、`git diff --check`、Alembic head 和任务状态唯一性通过；本切片使用独立 Git commit。

完成：统一 OpenHands LLM payload 不再禁用 HTTP 读超时，所有 FlowWeave 管理的流式模型调用均在 60 秒无响应后进入既有 OpenHands 重试／正式错误路径；不再要求用户手动暂停后继续才能解除无限等待。

### FR-272 历史 Agent 会话继续时模型超时策略刷新 — DONE

依赖：FR-271。

目标：补齐直接 Agent Workspace 会话的正式 `resume` 路径。节点会话已经会在 `run` 前按 binding 重新下发冻结模型，直接 Agent Workspace 会话此前遗漏该步骤，因此部署 FR-271 后，已创建且暂停的历史会话仍会继续使用其创建时的无界 LLM timeout。继续前必须只重下发同一 binding 的冻结供应商／模型／推理强度，借由统一 payload 刷新 timeout/retry；不得换模型、追加或重发 user event、重写 OpenHands 历史或替换 Runtime。

验收：Agent Workspace 定向 pytest 断言 resume 先按同一冻结模型调用 `switch_model`，再正式 `run`，无消息发送；受影响 Python Ruff/格式/语法检查、`git diff --check`、Alembic head 与任务状态唯一性通过；本切片使用独立 Git commit。

完成：直接 Agent Workspace 的 resume 现与节点会话路径一致，会在正式 run 前重下发当前 binding 的冻结模型；历史会话用户手动暂停后继续即可获得 FR-271 的 60 秒有界等待策略。

### FR-274 Agent 主会话异常终止状态收敛 — DONE

依赖：FR-271。

目标：当浏览器已观察到独立 Agent 或节点会话的主轮正在运行，但 OpenHands 随后明确返回可输入的终态，且该轮没有对应的正式 assistant、error 或 Finish 事件时，不得让浏览器本地 `running` 状态无限覆盖原生状态。会话列表的动态标识必须停止，输入恢复可用，并明确告知用户本轮结果未返回；不得伪造完成事件、重发用户消息、改写 OpenHands 历史或 Runtime。

完成：工作台在原生 `ready + idle/completed/stopped` 连续保持四秒后，且当前轮仍无正式终止事件时，将浏览器临时运行态收敛为空闲，保留会话历史与短时流连接宽限，并显示“Agent 已异常停止，本轮结果未返回”。暂停和刚提交消息时 OpenHands 尚未进入运行态的正常竞态不受影响。

### FR-276 门禁审查问答摘要与调整分叉契约修复 — DONE

依赖：`FR-239`、`FR-245`。

目标：门禁详情不再嵌入完整 Agent 工作台会话流，而只展示一条审查提问和一条审查回复摘要；两条记录均可点击打开各自完整内容，技术过程事件继续保留在 OpenHands 原生会话中但不撑开审查弹窗。修复“根据门禁结果调整并重试”在原生 Fork 已返回共享 Workbench DTO 后仍读取已移除的 `openhands_conversation_id` 字段导致的 500；调用方必须用返回的 binding ID 在同一 FlowRun／Attempt 作用域重新解析内部 locator，不向 Web DTO 暴露 OpenHands 身份。既有 GateEvaluation、Conversation/Event、Artifact 和候选输出集保持不变。

验收：服务层定向回归覆盖共享 DTO 不含 OpenHands ID 时仍可完成分叉和发送调整消息；Web 类型检查、受影响 ESLint、production build、门禁问答摘要浏览器回归、Alembic head、任务状态唯一性与 `git diff --check` 通过。本切片独立提交并停止。

完成：门禁详情将原生审查会话收敛为固定的一条“审查提问”和一条“审查回复”摘要，点击后在只读弹窗查看对应全文，Tool／Thought 等技术过程事件不再撑开详情。完成门禁调整分叉只依赖共享 Workbench DTO 的 binding ID，并在同一 FlowRun／Attempt 作用域重新解析服务端 OpenHands locator，修复浏览器 DTO 移除内部会话 ID 后的 500，同时不扩大公开契约。

### FR-277 门禁调整会话即时反馈与定向进入 — DONE

依赖：`FR-276`。

目标：修复“根据门禁结果调整并重试”成功创建原生 Fork 后仍停留在旧 `END_BLOCKED` 页面、用户只能进入节点会话后自行发现新会话的问题。命令响应必须显式返回当前 Attempt 与安全的目标 binding ID，幂等重放返回同一目标；Web 在确认后立即显示创建中状态，成功后直接进入该调整会话，失败则保留当前页面并显示错误，不按 Attempt ID 是否变化猜测结果。

验收：服务层定向回归覆盖首次创建与幂等重放的 binding 身份；Web 定向 Playwright 覆盖确认、提交中反馈与成功后带 binding ID 的节点会话路由；受影响 Python/Web 静态检查、production build、Alembic head、任务状态唯一性与 `git diff --check` 通过。本切片独立提交并停止。

完成：门禁调整命令响应显式返回当前 Attempt 和新建 FlowWeave binding ID，并将该 binding 写入人工动作审计供同幂等键重放；历史动作缺少 binding 时可从当前 Attempt 的服务端 locator 安全恢复。Web 确认文案明确成功后会直接进入调整会话，提交期间显示“正在创建并进入调整会话”和阶段说明，成功后直接打开精确 binding 路由，不再等待旧 `END_BLOCKED` 页面自行刷新或按 Attempt ID 变化猜测结果。

### FR-278 OpenHands 原生模型超时与会话故障呈现 — DONE

依赖：`FR-275`。

目标：撤回 FlowWeave 的用户事件无输出 watchdog，不再创建超时后台任务、调用 OpenHands interrupt、投影超时暂停或自动续跑。所有会话、节点会话、换模和 condenser 的模型请求统一由 OpenHands/LiteLLM 使用 `timeout=120`、`num_retries=3` 及既有指数退避处理；页面仅消费 OpenHands 正式事件。上游网关异常不得向用户泄露 502 HTML、LiteLLM 类名、错误码或调用栈。

完成：FlowWeave 已移除会话响应超时设置、任务投递、worker handler 与原生 pause 投影，兼容读取仅返回空控制集。正式 OpenHands 事件仍是会话终态与手动暂停／继续的唯一事实来源。模型服务的 502／503／504、网关超时及未知失败统一收敛为简洁的中文提示；故障卡片不再显示原始错误码或文本，并缩小为紧凑提示。

### FR-279 FlowRun 终态节点会话只读进入与工作区操作 — DONE

依赖：无（终态会话可用性修复）。

目标：已完成或已取消的 FlowRun 必须允许用户从每个历史节点重新进入 Agent 会话；会话事件和内容只读，新建会话、发送消息、重命名、分叉、模型切换、确认和其他会话控制继续由服务端拒绝。右侧持久工作区不随会话只读而失效：用户仍可浏览、新建和删除受范围保护的文件，并可打开交互式终端。不得恢复流程执行、重新创建 OpenHands Conversation，或放宽既有路径、租户和 Runtime 授权边界。

完成：Workbench 对终态节点显示“查看节点会话（只读）”，进入工作台后不自动创建不可发送的草稿。节点 Runtime DTO 新增独立 `terminal_available`，会话写入状态不再误禁用终端；终态 Run/Attempt 的会话写入统一以 `FLOW_RUN_TERMINAL`/既有取消栅栏拒绝。节点工作区文件树新增与现有受限范围一致的创建接口，既有删除路径不再依赖会话可写权限；两者继续使用 Attempt、工作目录、普通文件、符号链接和根目录校验。

### FR-280 Agent 会话部署刷新中断保护 — DONE

依赖：FR-279。

目标：修复 Web 入口脚本版本变化时，浏览器在正在进行的 Agent 会话中由 30 秒部署探测或窗口重新获得焦点触发 `window.location.reload()`，丢失浏览器内尚未成为 OpenHands 正式事件的实时过程投影。活动会话路由必须延后自动重载，保留 WebSocket 与内存过程状态；离开该会话路由后仍可正常加载新版本。不得持久化或伪造 Tool/Thought/Event，也不得修改 OpenHands、Runtime、Conversation 或 FlowRun 契约。

完成：入口版本探测现在识别带部署前缀的精确 `/agent/conversations/:bindingId` 路由。检测到新入口脚本时，活动 Agent 会话不再被自动 `window.location.reload()` 打断；其它页面与离开会话后的后续检查仍按既有方式刷新新版本。实时过程继续仅属于浏览器内存，正式 Tool／Thought／Finish 仍只由 OpenHands 事件流提供。

### FR-281 Agent 会话过程输出同级呈现与长命令截断 — DONE

依赖：FR-280。

目标：将共享 Agent 会话 Surface 的中间文本输出和工具调用收敛为与最终回复同级、同字号的可折叠过程区域，移除活动列表的左侧竖线与额外缩进；工具调用摘要和长命令必须受会话内容宽度约束，以单行省略展示，展开后仍可查看完整命令和结果。不得改动 OpenHands 事件、会话传输、Runtime 或后端数据合同。

完成：过程摘要、工具调用和中间文本统一为 14px／最终回复同级的可折叠区域，删除左侧竖线和额外内缩。过程组、列表、行和摘要均以 `min-width: 0`／`max-width: 100%` 约束在会话列内；普通活动行及工具摘要均以可收缩主标题列和固定状态列组成网格，长文件路径与命令摘要只在主列显示省略号。工具详情展开后仍展示完整命令与结果，并保留独立滚动。

### FR-282 Agent 会话文本／工具视觉分层与工作区相对路径 — DONE

依赖：FR-281。

目标：过程中的文本输出直接使用与最终回复一致的正文呈现，不显示工具图标、状态或额外卡片样式；真实工具调用改为更小、低对比度的灰色辅助信息。工具和文件变更处显示的路径必须以当前会话绑定工作目录为根，展示为 `./…` 相对路径；不得修改 OpenHands 事件、会话传输、Runtime 或后端合同。

完成：过程 Thought 与实时输出直接使用正文 Markdown 呈现；真实工具调用以低对比度辅助信息显示。命令、工具结果、结构化详情和文件变更统一按当前工作目录显示 `./…` 相对路径。三个 xterm 入口（Agent 工作区、FlowRun Runtime 与环境配置终端）会取消浏览器原生右键菜单默认行为，但不停止事件传播，因此终端自身的右键操作仍可处理。

### FR-283 xterm Canvas 原生右键菜单捕获修复 — DONE

依赖：FR-282。

目标：修复 xterm 内部 canvas 在外层终端容器之前接收 `contextmenu`，导致 FR-282 的容器级浏览器菜单抑制未生效的问题。仅取消终端区域的浏览器原生菜单，不停止事件传播、不改变终端右键操作栏、会话传输或 Runtime。

完成：三个 xterm 入口均改为在所属 `document` 捕获阶段判断事件目标是否属于当前终端后调用 `preventDefault()`。xterm/tmux 仍接收同一事件，因此终端自身右键操作继续可用；组件卸载会移除对应 document listener。

### FR-284 Agent 会话内容列与输入框对齐 — DONE

依赖：FR-282。

目标：Agent 工作台内的会话滚动区与底部输入框使用相同的居中内容列宽度；会话内容两侧保留小幅安全留白，不再随主面板整宽铺开。不得影响通用会话 Surface、门禁只读弹窗、OpenHands 事件、会话传输、Runtime 或后端合同。

完成：仅在 Agent 工作台覆盖会话滚动区，将其内容列设为与 composer 相同的 860px 居中宽度，并保留 16px 两侧安全留白；通用 Conversation Surface 和只读弹窗继续使用原有布局。

### FR-285 Agent 工作台三栏标题基线对齐 — DONE

依赖：FR-284。

目标：一级 Agent 工作台的左侧操作区、中间会话标题区和右侧环境信息区共享同一条标题区底部基线；左侧只保留新建会话和新增工作区按钮，中间不显示重复的英文会话眉题，右侧保持原有内容与交互。

完成：修正工作台壳层覆盖规则，使中间标题区从 80px 收口为与左右两栏一致的 64px；三栏分隔线现完全对齐。

### FR-287 Agent 工作区终端稳定右键菜单 — DONE

依赖：FR-283。

目标：修复 tmux 原生鼠标菜单依赖终端鼠标协议、在浏览器中只要轻微移动就被新的 MouseMove 事件撤销的问题。Agent 工作区终端右键必须显示稳定的产品菜单，移动指针不关闭；复制、输入、分屏、标记与关闭窗格继续使用既有终端/tmux 语义。

完成：终端在 document 捕获阶段拦截完整右键按下／抬起／浏览器菜单序列，不再让 tmux 接收该次右键。菜单以 FlowWeave DOM 浮层显示，只有显式点击动作或左键点击菜单外才会关闭；复制文本／整行走浏览器剪贴板，输入和 tmux 窗格命令仍通过同一受管 WebSocket 发送。菜单不显示快捷键提示；关闭当前窗格改为后端直接对当前受管 tmux 会话执行 `kill-pane`，不经过浏览器键盘模拟，不触发 `y` 确认，也不会留下 tmux `:` 命令提示。

### FR-286 Agent 会话过程与最终回复分隔 — DONE

依赖：FR-282。

目标：当一轮 Agent 会话同时包含工作过程和最终回复时，在两者之间显示一条低对比度横线，提供清晰但不抢眼的阅读边界。不得影响无过程的普通回复、进行中的会话、OpenHands 事件、会话传输、Runtime 或后端合同。

完成：每轮在存在过程块和最终 Assistant 回复时插入语义 separator；使用低对比度 1px 横线及适度上下间距，普通回复、生成中状态和失败卡片不显示该边界。

### FR-288 Agent 工作区完整 Git 历史审查 — DONE

依赖：FR-287。

目标：Git 侧栏必须展示当前已授权工作区范围内的完整仓库选择，而非仅依赖当前文件选择；历史返回的每条提交都必须可读取详情。选择提交后，受影响文件与 Diff 必须在中间工作区文件审查区域显示，复用现有改动审查的信息层级，右侧仅保留仓库与提交历史。不得放宽工作目录、路径或 Git 对象授权边界。

完成：Git 侧栏默认使用当前选中路径所属仓库、工作目录根仓库或当前授权范围内首个仓库，并在多个仓库时提供明确切换。历史接口改为 NUL 分隔记录，修复第二条及后续提交 SHA 被记录换行污染而无法读取详情的问题；提交文件清单与路径校验同样使用 NUL 分隔，安全覆盖带特殊字符路径。选择提交后在中间区域打开“提交审查”页签，文件清单和 Diff 不再嵌入右侧历史栏。

### FR-289 Agent 工作区 Git 提交详情审查 — DONE

依赖：FR-288。

目标：中间提交审查页签不再展示原始 Diff；其上部将受影响文件按可展开目录树展示，下部展示完整提交说明、作者／提交者、邮箱、时间和完整 SHA。两个区域必须可上下拖拽调整高度，且不得放宽工作目录、路径或 Git 对象授权边界。

完成：提交详情接口补充作者／提交者姓名、邮箱和 ISO 时间以及完整 message；中间审查页以目录树取代平铺文件清单，移除原始 Diff 请求和渲染。文件树与提交详情之间加入可上下拖拽分隔条；详情区显示完整 SHA、多行提交说明、作者和提交者元数据。

### FR-290 Agent 工作区 Git 历史目录范围回归 — DONE

依赖：FR-289。

目标：Git 历史只跟随用户最初在文件树中选中的目录或其子路径所属仓库；不得自动回退到工作目录根、授权范围内的首个仓库或跨仓库选择。未选中仓库路径时，侧栏应明确提示用户先选择目录。

完成：Git 侧栏仅以文件树当前选中目录／文件路径匹配最深层所属仓库；移除工作目录根和首个授权仓库回退以及跨仓库切换。未选中属于仓库的路径时，不发起历史读取并显示选择目录提示。

### FR-291 Agent 工作区 Git 侧栏详情与中间 Diff 分流 — DONE

依赖：FR-290。

目标：点击 Git 提交后，右侧侧栏必须转入该提交的详情层，在侧栏中展示提交文件树和完整提交信息；点击侧栏文件后，才在中间工作区打开该文件的 Git Diff。提交详情不得占用中间展示区，仍遵循当前选中目录的仓库范围。

完成：提交点击仅打开右侧侧栏详情层；文件树、可调整高度的提交信息和返回历史操作均留在侧栏。选择侧栏中的具体文件后，才读取 Diff 并在中间独立“提交”页签展示，切换其他文件复用该 Diff 页签。

### FR-292 Agent 工作区 Git 条件侧栏与结构化 Diff — DONE

依赖：FR-291。

目标：Git 侧栏只在当前文件树选中的目录或文件属于 Git 仓库时显示；普通文件与非 Git 路径必须让中间工作区填满原有宽度，不显示空态侧栏。侧栏继续仅按当前选中路径的最深仓库匹配，不能恢复工作目录根或首个仓库回退。点击侧栏中的提交文件后，中间区域必须以带行号、删除／新增高亮的统一或并排 Diff 渲染文本补丁，而不是原始 `git diff` 输出。

完成：Git 仓库选择解析提升到工作区布局层，只有当前选中路径命中最深仓库时才挂载侧栏、预留右侧宽度并为文件视图启用 Git 网格；非 Git 路径和普通文件恢复全宽。提交文件 Diff 解析统一补丁 hunk，提供带行号的统一／并排视图、修改前后滚动对齐和新增／删除高亮；无可解析文本时保留明确空态。

### FR-293 Agent 工作区 Git 侧栏重复网格预留修复 — DONE

依赖：FR-292。

目标：在 Git 侧栏显示时，文件树、分隔条与文件预览仍只能使用三列；Git 侧栏由工作区容器的右侧预留宽度和绝对定位承载，文件视图不得再创建第四列，从而在文件预览与 Git 侧栏间留下空白。

完成：移除全屏 Git 文件视图的第四个网格轨道；文件预览现在用尽由工作区容器为绝对定位 Git 侧栏预留之前的全部宽度，Git 侧栏继续保持在右侧。

### FR-294 Agent 工作区 Git 侧栏精确路径门禁 — DONE

依赖：FR-293。

目标：Git 侧栏只能由用户最后直接点击的单个文件或目录路径启用；多选集合、旧目录状态或工作区根的容器 Git 元数据都不得使侧栏在普通目录、普通文件或仅包含子仓库的目录上残留。只有所选路径本身属于工作区内独立 Git 仓库或其子路径时，才显示 Git 侧栏。

完成：Git 显示上下文改为最后直接点击的单一路径，不再从多选集合或遗留目录状态推断；显式排除工作区根与当前工作目录的容器 Git 仓库。普通目录、普通文件和仅容纳子仓库的目录均隐藏侧栏，只有被直接选中的独立子仓库或其内部文件显示。

### FR-295 Agent 工作区 Git Diff 页签关闭后可重开 — DONE

依赖：FR-294。

目标：关闭中间的 Git Diff 页签后，右侧提交文件树不得保留该文件的选中状态；再次点击同一文件必须重新打开对应 Diff。

完成：关闭 Git Diff 页签时清除工作区作用域中的 Git 文件选择，并向侧栏发送关闭事件；侧栏同步清空其本地选中路径和已打开 Diff 缓存，因此同一文件可立即再次点击并重新打开。

### FR-296 Agent 工作区提交详情返回操作左置 — DONE

依赖：FR-295。

目标：提交详情侧栏的“返回提交历史”操作应位于标题左侧，符合从详情返回列表的阅读与导航直觉。

完成：提交详情头部改为左侧返回箭头、右侧紧邻提交标题与短 SHA；按钮保留原有无障碍标签、点击行为和悬停反馈。

### FR-297 Agent 工作区 Git 详情控制样式统一 — DONE

依赖：FR-296。

目标：提交详情的返回操作与 Git Diff 的“统一／并排”切换，应与审查 Diff 的紧凑控制风格统一，避免同一 Git 视图中出现不同的按钮语言。

完成：提交详情返回操作调整为带文字的紧凑描边控制；Git Diff 继续复用审查 Diff 的同一模式切换组件，并统一其悬停与键盘焦点反馈。

### FR-298 Agent 会话刷新时空改动审查页签恢复修复 — DONE

依赖：FR-297。

目标：修复用户刷新已打开的 Agent 会话时，浏览器会话存储恢复“改动审查”页签、但新的会话事件尚未返回任何文件改动时，工作台读取缺失选中项 `id` 并触发全局错误页的问题。空页签必须保留既有安全空态，不得清除用户已恢复的工作区页签、重写会话／事件，或修改 Runtime 与 OpenHands 契约。

完成：`WorkspaceChangesReview` 的 split-diff 重置 effect 现在以可选的 selected change ID 为依赖，因此会在现有空态分支之前安全完成首帧渲染；会话事件返回改动后仍按既有逻辑选择并展示文件。

验收：Web ESLint、TypeScript typecheck、production build 与 `git diff --check` 通过；production build 仅保留既有 Rollup chunk-size 提示。

### FR-299 Agent 工作区 Git Diff 模式页签式横向布局 — DONE

依赖：FR-297。

目标：Git Diff 的“统一／并排”必须采用顶部“审查”页签的无描边、浅绿激活样式，并始终横向并排，不得在窄空间堆叠为纵向按钮。

完成：模式切换在共享 Diff 基础样式之后显式覆盖为不可换行的横向 Flex，移除遗留描边容器；两个按钮使用与审查页签一致的圆角、文字色、悬停与激活反馈。

### FR-300 Agent 工作区 Git 提交树可导航性与详情精简 — DONE

依赖：FR-299。

目标：深层提交文件树不能因默认全展开而把文件叶节点挤出可视区；提交详情不重复展示“提交信息”标题或完整提交 ID，返回历史使用无文字的图标按钮。

完成：文件树初始只展开首层目录，目录图标及整行均可展开／收起，且树区域固定在可滚动的分割面板内；保留完整提交说明、作者与时间等详情，但移除冗余标题和完整 Hash，仅在顶部显示短 Hash；返回控件调整为带无障碍文字的箭头图标按钮。

### FR-301 Agent 工作区信息收口与输入区目录提示 — DONE

依赖：FR-300。

目标：右侧工作区概览不再显示“当前工作区”的绝对路径或 Runtime 容器身份；当前会话／草稿所属工作区应在输入框正上方仅显示名称，悬停时显示相对根工作区的 `./…` 路径。

完成：移除右侧概览中的“当前工作区”和“运行环境”卡片；输入区上方新增与 composer 同宽的工作区标识，名称来自当前绑定工作目录，`title` 和无障碍名称只使用相对根工作区路径，根目录显示为 `.`，不暴露绝对 Runtime 路径或容器 ID。

### FR-302 Agent 输入区工作区标签直线对齐 — DONE

依赖：FR-301。

目标：输入框上方的工作区标签不得与 composer 圆角外沿对齐；它应内缩至输入内容所在的直线区域。

完成：工作区标签保持与 composer 相同的整体宽度，但使用 border-box 和 14px 水平内边距，使文件夹图标及目录名与输入内容左侧直线区域对齐，不再落在圆角起弧处。

### FR-303 Agent 工作区 Git 详情字段去重与文件树横向滚动 — DONE

依赖：FR-300。

目标：提交详情需保留短 Hash，但不重复显示与作者相同的提交者信息；深层目录中的文件名必须可完整辨认。

完成：详情字段恢复短 Hash（完整 Hash 仅作悬浮提示），仅保留作者与作者时间；提交树默认展开全部目录以直接显示变更文件，按内容原宽度布局，超过右侧栏时提供横向滚动，不再使用省略号截断文件名。

### FR-304 Agent 输入区工作区标签位置微调 — DONE

依赖：FR-302。

目标：工作区标签整体应再向右移动到输入区上方的指定视觉区域，文件夹图标和目录名必须作为一个整体移动。

完成：工作区标签的水平内缩从 14px 调整为 38px，整体向右移动 24px；标签继续与 composer 同宽，并保持移动端宽度规则不变。

### FR-305 Agent 输入区工作区路径一键复制 — DONE

依赖：FR-304。

目标：输入框上方的工作区标签可直接点击复制相对根工作区路径；不得复制或展示 Runtime 绝对路径。

完成：工作区标签改为可访问的复制按钮，复制 `.` 或 `./子目录`；在 Clipboard API 受限时回退至用户手势复制，成功后短暂显示“已复制”，同时保留既有目录名、定位和悬浮路径提示。

### FR-306 Agent 输入区工作区复制光标收口 — DONE

依赖：FR-305。

目标：工作区标签点击复制时不得显示带绿色加号的系统复制光标。

完成：工作区标签保留点击复制及成功反馈，但悬停使用普通箭头光标，不再显示系统复制加号。

### FR-307 Agent 输入区工作区标签下移 — DONE

依赖：FR-306。

目标：工作区标签不得占用会话内容与输入区之间的阅读空间，应显示在发送框下方。

完成：将可点击复制的工作区标签移动至 composer 之后，并以紧凑间距贴近发送框下沿；composer 与标签作为主面板底部悬浮层，不再创建 Grid 行或预留空白。会话内容可一直延伸到发送框边界，只有在发送框本身的覆盖范围内才被遮挡。当前会话运行期间，如已有来自成功正式工具结果的文件修改，发送框上方会显示可点击的紧凑增删行摘要，点击直接进入改动审查；会话停止、完成或暂停后自动隐藏。

### FR-308 OpenHands 1.47.0 精确源码基线升级 — DONE

依赖：FR-307。

目标：将 FlowWeave 的固定 OpenHands Runtime 从 `1.44.0` /
`9a24f6c8866f353042a57df0514ccc900e3a0691` 升级为四包 `1.47.0`、精确源码提交
`30cf5832e42c71c24daa82a1a4fd5d25eb70d1b9`（`v1.47.0-4-g30cf5832e`）。该点包括
`v1.47.0` 与其后的 `StreamContext`、libtmux/API-key 脱敏、硬额度立即 fallback 等已审计修复。
必须冻结 codeload archive SHA-256、四包依赖与 lock、Runtime build provenance、契约探针、动态
Environment build 输入、受治理 Hook/Profile/Plugin 元数据和新产物测试 fixture。历史已发布
Environment Runtime、Snapshot 与迁移记录继续引用其原 digest/版本事实，不就地改写。

边界：本切片不直接使用 `/sockets/session/{id}`，不改浏览器协议、FlowWeave Relay、安全投影、
产品标题策略或 Runtime 能力选择；只升级和验证基础 Runtime 契约。不得修改 OpenHands 源码，不使用
浮动分支、未固定 PyPI 最新包或私有上游 fork。

验收：不可变 archive 下载 SHA-256 与四包 `1.47.0` 校验；`uv lock --check`；固定源码 overlay
可应用；契约探针可编译并在可用 Runtime 镜像中运行；受影响平台架构/Environment/Hook/Plugin/
Runtime contract pytest、Ruff、Pyright、`py_compile`、Alembic head、任务状态唯一性与
`git diff --check`。Docker 可用时构建 linux/amd64 Runtime 并执行 `contract_check.py`；不可用时
不得把该镜像级验证记为通过。

完成：固定并验证 codeload archive SHA-256
`70128f691ba58f0a1a1f6987c24738bb144209c61ba1b44a349a5504a98ea6b5`、
四包 `1.47.0`、commit `30cf5832e42c71c24daa82a1a4fd5d25eb70d1b9` 和 overlay SHA-256
`bc06937d2214df9265b348ab8e11356e8a82f13bf592b238f9eeb51073359d10`。FlowWeave 的
source lock、依赖 lock、Runtime 构建 provenance／contract probe、动态 Environment build 输入、
受治理 Capability 元数据与相关 fixture 已同步；历史已发布事实未改写。

### FR-309 OpenHands 持久化目录统一与恢复收敛 — DONE

依赖：FR-308。

目标：采用上游对全部 `~/.openhands` 辅助状态尊重 `OH_PERSISTENCE_DIR` 的修复，删除仅为旧 SDK
兼容而存在的 `$HOME/.openhands/profiles` 单独挂载。Profile、Memory、Plugin、凭据和会话辅助状态
必须只经外置、受权限/租户边界校验的 `state/persistence` 恢复；验证 generation replacement、fork
与原 Conversation ID reload 后不产生双事实源。

完成：移除旧 SDK 兼容所需的 `$HOME/.openhands/profiles` bind mount 与控制面 child-store
预创建；Runtime 只验证并挂载 `state/persistence`，由 OpenHands 正式 `OH_PERSISTENCE_DIR` 路径
按需创建 Profile、Provider Connection 及其他辅助状态子目录。静态命令契约和无 Docker 的 SDK 探针
均确认默认 `LLMProfileStore` 的 Profile／Provider Connection 路径都位于该唯一根目录；既有
allocation 不删除历史子目录，仍可由正式 loader 读取。

### FR-310 Runtime 子进程密钥隔离与多层日志脱敏 — DONE

依赖：FR-309。

目标：验证上游从 Agent 子进程剥离 `OH_SECRET_KEY`、`SESSION_API_KEY`、
`OH_SESSION_API_KEYS_*` 的行为，并以注入式探针覆盖模型消息、Tool Observation、tmux/libtmux
日志、Runtime Provider/Relay 日志与 FlowWeave 安全投影的秘密不可见性；覆盖 `sk-oh-*` API key。
不得把 Secret 写入测试输出、数据库或受版本控制文件。

完成：固定 `1.47.0` 的 `sanitized_env()` 契约已锁定，Agent 驱动子进程会剥离
`OH_SECRET_KEY`、`SESSION_API_KEY` 与所有 `OH_SESSION_API_KEYS_*`。FlowWeave 在此上增加
独立第二边界：Runtime Provider handler 对日志记录脱敏，OpenHands event/Tool/模型投影递归屏蔽
敏感字段、`env`/`environment`/`headers` 容器、URL 凭据和可识别 API-key 字面量（含 `sk-oh-*`）。
这些值不进入浏览器安全投影、Provider 日志或审计载荷；实际 Runtime 仍只在 Agent Server 启动边界
接收所需密钥。

### FR-311 事件持久顺序、正式 sequence 与恢复对账 — DONE

依赖：FR-310。

目标：基于上游“先持久化、后发布、返回 EventLog sequence”契约，收敛 FlowWeave 对 event-id
inclusive anchor 的兼容读法，且不将平台 cursor 重新变为 Conversation 事实。验证断连、重放、
replacement 和 FinishAction 对账不会遗漏、重复或跨分支投影事件。

完成：固定 `1.47.0` 的 `EventLog.append()` 现在由 Runtime 合同探针锁定为“成功落盘后返回
正式整数 index”；`/sockets/session/{conversation_id}` 已被列为上游可用端点，但本切片不提前让
浏览器改连该 Socket（授权 Relay 适配仍属于 FR-313）。FlowWeave 的活动会话恢复不再把
`events/search?page_id=<event-id>` 的时间序兼容页当作当前分支事实：它从 OpenHands 正式
`leaf_event_id` 沿 `parent_id` 回溯到仅存在于内存请求中的 event-id anchor，跨页继续读取，
仅投影该 HEAD 支的 descendants。找不到 anchor、循环、重复 identity 或缺失页面 anchor 会
fail closed；已发生 native navigate/fork/replacement 的 detached FinishAction 不会跨支完成当前
Attempt。普通历史读仍保留上游 inclusive `page_id` 兼容裁剪；平台不新增 sequence、cursor、
EventLog 或 Conversation 持久化事实。

### FR-312 StreamContext 生命周期与流式会话状态收敛 — DONE

依赖：FR-311。

目标：使用上游 stream `item_id`、attempt、顺序和 abort 语义，改进授权 Relay 的短暂流投影，确保
重试、取消、异常及无 durable reply 时浏览器不会遗留运行中气泡。不得持久化 delta、隐藏 reasoning
或让浏览器直连 Runtime。

完成：授权 Relay 的连接内投影现在识别 OpenHands `item_started`、`delta`、`item_aborted` 及
durable/transient envelope 的正式 `item_id`、attempt 与 order：只有已启动 slot 的递增 text delta
可到达浏览器，reasoning、无启动身份、过期 attempt 与重复/乱序 order 全部丢弃；较高 attempt 发送
短暂 reset 而非把重试内容追加到旧回复。matching durable event 或 abort 会关闭 slot，Relay 正常结束
也会关闭未完成 slot。该状态仅存在于一次授权 Relay 连接和浏览器内存，不写入 Conversation、cursor、
数据库或审计；旧 `/sockets/events` 的无身份 StreamingDeltaEvent 继续作为兼容 UX 通道。
`/sockets/session` 的实际接入、seq replay 与背压仍由 FR-313 独立实施。

### FR-313 Session Socket 授权 Relay 适配 — DONE

依赖：FR-312。

目标：评估并在 FlowWeave 授权代理内采用上游 `/sockets/session/{conversation_id}` 的 durable seq replay、
背压和慢消费者断开语义；浏览器仍只能访问 FlowWeave SSE/WS，且只接收安全投影。不得暴露 Runtime
endpoint、session key 或未经授权的 Event。

完成：三条浏览器 WebSocket 路由仍只连接 FlowWeave 授权 Relay；浏览器只在当前订阅 closure
保留已安全投影的最大 durable `seq`，重连时作为上游正式排他 `after_seq` 传回，页面卸载即丢弃，
不写入 browser storage、Conversation、locator、数据库或审计。OpenHands adapter 统一改接
`/sockets/session/{conversation_id}`，Provider relay 和直连路径均保留 Runtime 派生 session key
在受保护边界认证。Relay 忽略 sync、只安全投影 durable/transient 内层正式 Event，并以
`durable_cursor` 让浏览器仅更新内存锚点；未知或不安全帧不外泄。每个 replay 请求携带一次性
nonce，因此不会接入已越过其 replay 段的共享 Relay；live-only Relay 继续共享。Provider 总 hub
容量与慢消费者有界队列仍保护资源，Runtime 内遗留 Relay 的每会话清理上限提高至 16，避免一个
浏览器 replay 误中断另一浏览器的 live/replay 连接。

### FR-314 长会话 EventLog 性能与有界读取门禁 — DONE

依赖：FR-313。

目标：验证 upstream length marker 使 EventLog append 不随历史线性退化；以长会话、子 Agent 和
频繁 Tool Event 负载复核 FlowWeave 分页、按需历史读取、Relay fan-out 与数据库资源预算。

完成：固定 `1.47.0` 的 `EventLog.append()` 合同现额外锁定为先检查长度 marker、仅在 marker
不能证明同一长度时才目录扫描；普通单 writer append 不随 EventLog 历史线性退化。FlowWeave 不复制
该 marker、index 或 event cursor；Session Socket replay 保持由 OpenHands 逐页读盘。平台的按需
REST active-HEAD reconciliation 与遗留 fork branch recovery 共享 8 秒交互读 deadline，最多跨 8 个
原生 100-event 页面（800 个正式 Event）。超过预算返回明确 `RUNTIME_EVENT_HISTORY_BUDGET_EXHAUSTED`，
不会让一次恢复/状态读扫描无限长历史；显式历史分页与授权 Relay durable replay 仍为完整历史入口。
Provider Relay 的 hub、subscriber 和队列上限继续作为 fan-out 资源门禁，不新增平台 EventLog 或状态存储。

### FR-315 异步运行中用户消息与流式 idle 保活 — DONE

依赖：FR-314。

目标：验证异步 step 内新增 user message 被继续消费，及仅有 streaming delta 的长输出不会被 Runtime
误判 idle 回收；保持 FlowWeave 显式暂停、排队发送和 generation fence 的产品语义。

完成：固定 `30cf5832e` 源码契约锁定 `LocalConversation.arun()` 在异步 step 后重新比较
`last_user_message_id` 并继续消费运行中抵达的正式 user event，及 `EventService` 从 streaming delta
生产端以节流方式刷新 Server 的 idle clock。FlowWeave 不复制 run loop 或 heartbeat：普通 FlowRun 提问入口
现在与 Agent Workspace／节点会话一致，仅在正式 `running/executing` 状态直接提交原生
`POST /events` user message（`run=true`），不在活动 turn 内重绑模型、fork、压缩或中断；停止、暂停、
确认等非可续处理状态继续 fail closed。Adapter 对该原生 append 使用 3600 秒单请求等待边界，避免 Agent
持有 step lock 时短超时触发重复发送；仍只返回正式 cursor，不持久化 stream delta 或 idle 信号。
FlowRun Runtime 仍由显式生命周期持有且没有 idle TTL，stream heartbeat 只属于 OpenHands Server 的会话
内存回收时钟。

### FR-316 Memory 创建路径与恢复一致性 — DONE

依赖：FR-315。

目标：验证 `load_memory` 在新建、fork、reload、Agent Workspace 与 FlowRun 节点全部正式创建路径生效，
并继续只从冻结、只读、工作目录 scoped 的 Memory bundle 加载。

完成：固定 `30cf5832e` 的 Agent Server 会在所有 launch path 对已解析 agent 盖上 stored
`load_memory` preference，SDK `LocalConversation` 再从实际 `working_dir/.openhands/memory/MEMORY.md`
走原生 best-effort loader。FlowRun Attempt 与 Conversation 现在均从冻结的 binding Memory Policy
解析 Snapshot-held source ref、校验 digest，并在创建前物化同一只读 capability bundle 与工作目录 scoped
loader symlink；`ATTEMPT` scope 用于节点执行，`CONVERSATION` scope 用于节点协作会话的新建与
missing-conversation 重建。原生 fork 保持源会话的相同工作目录和 OpenHands 原生 agent 配置，因而继续
读取相同 bundle。Runtime persistence 的 ambient `memory/` tier 被单独只读空挂载，避免上游 stored
preference 使 HOME/persistence 的用户 Memory 覆盖冻结 bundle；Profile、Provider Connection 等其余
持久化能力仍保留在 `OH_PERSISTENCE_DIR`。Agent Workspace 没有 FlowRun Snapshot，显式保持
`load_memory=false`，并将 ambient user tier 与每个用户 project tier 的 `.openhands/memory` 都只读遮蔽
为空目录；即使上游 stored preference 强制开启，也不得加载非冻结 Memory。Memory 内容不进入 Snapshot、DTO、
事件或审计。

### FR-317 MCP OAuth 刷新与 subscription 凭据预检 — DONE

依赖：FR-316。

目标：验证上游 FastMCP OAuth token 刷新和 subscription credential pre-flight；FlowWeave 继续只保存
加密 Secret Reference，维护 read-at-use、审计和不向 Snapshot/日志泄露 OAuth state 的边界。

完成：固定 `30cf5832e` 已包含 FastMCP `>=3.2.0` 的 expired OAuth token refresh 修复，以及 subscription
LLM 在 upstream pre-flight 前经 `create_subscription_llm_from_config()` 恢复凭据的路径。Runtime 镜像
lock 当前为 `fastmcp==3.4.5`，合同探针锁定最低 major/minor 版本与 subscription 恢复源代码；不复制
OpenHands 的 OAuth refresh 生命周期。FlowWeave 保留既有加密 OAuth state Secret Reference、CAS refresh
和 read-at-use 注入；OAuth state 与明文凭据均不进入 Snapshot、报告、审计 DTO 或日志。控制面额外将
Provider 的 Runtime 就绪条件收敛为实际可启动凭据：API key 必须存在，Codex OAuth 必须同时有 access 与
refresh token；连接状态、默认启用模型和凭据缺一时均不展示、不替换且 Runtime request fail closed。

### FR-318 Plugin/Extension 路径 containment 与本地 source 解析 — DONE

依赖：FR-317。

目标：使用上游祖先路径判定与 local `repo_path` containment 修复，强化 Marketplace/Plugin Source 的
commit、repo_path、symlink 和越界拒绝验证；显式冻结 Plugin 生命周期保持不变。

完成：固定 `30cf5832e` 已包含 nested Git repository 按真实路径祖先而非字符串前缀过滤的修复，
以及 local Plugin source 与 `repo_path` 组合后解析路径必须保持在 source root 内的修复。Runtime
合同探针现在验证安全 local 子路径可用，`..` 与符号链接越界均被上游拒绝；FlowWeave 不开放本地
Plugin Source 作为治理输入，仍只允许 allowlisted HTTPS Git、完整 commit 和受限 repo_path。对于直接
Git Plugin，控制面新增精确冻结坐标 gate：resolver 回传的 source、commit、repo_path 必须与用户已
冻结选择完全一致，任一改写均 fail closed。Marketplace 保持其正式语义，可由已固定 Marketplace
commit 解析到单独 allowlisted、完整 commit 固定的 Plugin Source；其内容与 resolved coordinates
继续进入审计 report，实际 Runtime 仍只加载发布后的 immutable Blob。

### FR-319 Runtime 能力分层构建规格 — DONE

依赖：FR-318。

目标：将上游 `INSTALL_CAPABILITIES` 映射为 FlowWeave 受治理的 Environment 发布规格与不可变
manifest（最小 Runtime、browser、vscode、docker）；不能公开为任意 Docker build arg，不能改变
已发布 Environment image digest。

完成：Environment 发布接口仅接收固定的 `browser`、`vscode`、`docker` 产品能力集合；空集合表示
最小 Runtime，未知、重复或任意 Docker build argument 均拒绝。集合按固定顺序规范化，在创建
Environment Version 时写入持久化字段并冻结；重试、远程 Runtime Provider 和最终 manifest 都只能使用
该冻结值，任何 image target、profile 或 capability 串与版本不一致都会 fail closed。最小镜像使用
OpenHands `source-minimal`，其余组合使用正式 `source` target，且只有计算得到的
`INSTALL_CAPABILITIES` 会传入上游 `BuildOptions`。最终 label/manifest 记录 capability profile 与
canonical install string，既有已发布版本不会被改写。产品发布确认页只显示这三项受治理复选项和
最小 Runtime 默认值，不公开 Docker 参数；版本历史展示冻结组合。

同步修复 Environment compatibility gate 中遗留的 1.44 source archive SHA，改为当前固定 1.47
archive SHA；这只影响新 Runtime manifest 的验证，不改写历史 Environment image digest。

### FR-320 硬额度失败的显式模型 fallback 策略 — DONE

依赖：FR-319。

目标：采用上游硬额度错误立即 fallback 分类，但默认不静默换模。只有 Snapshot/Policy 显式冻结
主模型、允许 fallback 集、用量归属与审计可见性时才允许切换；否则快速、可解释地失败。

完成：自动运行主 Agent preset 可按顺序冻结最多三个显式备用模型；默认空集合仍在硬额度／用量
限制时快速失败，Gate、独立 Agent Workspace 与手动会话换模不继承该策略。冻结时逐项验证已连接
供应商、运行凭据、启用模型和 reasoning effort；binding 持久化规范化策略，reload 遇到损坏、重复、
主模型回退或超额条目均 fail closed。活跃 Runtime 只在请求边界解析 primary/fallback 凭据，并以稳定
受控 profile 名写入 OpenHands 加密 persistence；主 LLM 仅接收正式
`fallback_strategy.fallback_llms`，不把明文凭据写入 FlowWeave 数据库、Snapshot、前端或日志。
供应商删除／禁用校验同时覆盖冻结 fallback 引用。

### FR-322 平台重建后的 Agent Runtime 网络恢复 — DONE

依赖：FR-321。

目标：修复共享平台服务 force-recreate 后，新的 API、Stream API 或 Worker 容器因 Docker network attachment
绑定旧 container ID 而无法读取既有 Agent Runtime Conversation 的回归。恢复只能重新接入当前、带受信标签的
Runtime client 到同一 manager scope 且完整标签校验通过的 Agent Runtime 专属网络；不得重建 Runtime、创建
替代 Conversation、修改 OpenHands state、放宽网络隔离或接入任意网络。

完成：Runtime Provider 启动后及每 10 秒以独立线程发现当前带 runtime-client=true、角色为 api 或 worker 的
容器；仅枚举同 scope、受管理、资源类型为 network、用途为 agent-runtime 的网络，并复核 resource UUID、确定性
名称、bridge/internal 模式和完整标签后，只对 inspect 结果中缺失的当前 client ID 执行 network connect。API、Stream API 与 Worker 任一被重建时，已有
Runtime 的正式 Conversation 读取路径会恢复可达，不替换 Agent Server 或持久会话。新增单元回归覆盖新 client ID
重接、Provider 早于 client 启动时的无害空结果，以及 Provider 启动即触发恢复循环。

### FR-323 终态 FlowRun Runtime 停止与持久状态保留 — DONE

依赖：FR-322。

目标：FlowRun 完成或取消后，停止其 FlowRun/Node Attempt Agent Runtime 容器以回收 CPU、内存和网络，
但保留外置 Workspace、Conversation/Event、persistence 与 generation 审计；只有显式永久删除 Run 才能删除
这些持久资源。停止必须在既有取消任务完成后发生，以免与原生 cancel 并发。

完成：完成、自动完成或取消 FlowRun 时写入唯一 `STOP_FLOW_RUN_RUNTIMES` Runtime lane task。该任务先等待
所有 `CANCELLING/CANCEL_FAILED` Attempt settle，再将本 Run 的共享与 Attempt-owned Runtime Session fence 为
`STOPPED`，通过受管 Docker Provider drain 容器，并把 generation/ledger 投影为 `STOPPED`。外置 Workspace、
OpenHands state、secret、generation 审计与永久删除路径均不改变；重试保持幂等，且永久删除仍是唯一物理删除
authority。

### FR-324 Runtime Provider 临时不可达后的账本状态收敛 — DONE

依赖：FR-323。

目标：Provider `ensure`/inspect 短暂 503 不能将仍实际运行的受管容器永久投影为 `ERROR`。恢复后必须重新
验证 Docker ownership、更新 observed state、清除临时错误，并对真正丢失的容器保留 generation fence/replacement
语义。

完成：reconcile 将 `SANDBOX_BACKEND_UNAVAILABLE` 与确定的 Runtime 丢失分开投影。前者保留最后一次
可信的 `observed_state`，记录临时错误并使用正常 reconcile 间隔再次确认；下次成功 Docker observation
会清除错误、更新 backend ID。真实 `RUNTIME_LOST`、ownership conflict 与其他错误仍维持原有 fail-closed
generation fence/replacement 语义，临时 Provider 503 不再触发长退避或错误 replacement。

### FR-325 Background Task 终态保留与分批清理 — DONE

依赖：FR-324。

目标：为 `SUCCEEDED`/`DEAD` task 建立可配置、可审计、分批且不干扰 active lease 的保留期清理，阻止
poll/wakeup 高频任务无限增长；保留诊断窗口，且永久删除 FlowRun 的既有强制清理语义不变。

完成：新增默认 30 天终态保留期、每日 maintenance cadence 与每次 500 条的可配置批次。清理查询只锁定
`SUCCEEDED`/`DEAD` 且 `updated_at` 早于 cutoff 的记录，并以 `SKIP LOCKED` 分批删除；`PENDING`、`RETRY`、
`RUNNING` 和任何 lease 不会成为候选。新增 `(state, updated_at)` 索引，避免 retention scan 随 ledger 增长退化。

### FR-326 OpenHands persistence 单一事实源挂载 — DONE

依赖：FR-325。

目标：移除遗留 `state/persistence/profiles -> HOME/.openhands/profiles` 双重可写挂载，只保留
`OH_PERSISTENCE_DIR` 单一持久根；验证 profile、Provider credential 与原 ID replacement 恢复均只读取该根。

完成：固定 OpenHands `30cf5832e`/1.47 源码取证确认 `OH_PERSISTENCE_DIR` 覆盖 `~/.openhands` 的
profile、provider connection、credential、memory、cache 与 plugin 路径。Runtime 继续只挂载
`state/persistence → /runtime/state/persistence`；不再在 credential HOME 初始化中创建 `.openhands`，并以
受限 tmpfs 遮蔽旧 HOME volume 可能遗留的 `.openhands`，不删除历史凭据卷数据。由此旧状态既不参与
profile/provider 恢复，也不会成为第二个可写事实源。

### FR-327 Background Task 积压批次追赶 — DONE

依赖：FR-325。

目标：终态任务的首次 retention 清理若达到批次上限，不能在存在历史积压时等待完整日常 cadence，
否则大表回收速度不足以抑制增长。

完成：若单次删除数等于配置 batch size，Worker 仅等待默认 60 秒的 backlog cadence 后领取下一小批；
直到删除数小于 batch size 后才恢复默认每日 cadence。删除筛选、事务边界、`SKIP LOCKED` 与 active lease
保护均不变。

### FR-328 历史终态 FlowRun Runtime 停止任务恢复 — DONE

依赖：FR-323。

目标：FR-323 发布前已经完成或取消的 FlowRun 不会自然产生
`STOP_FLOW_RUN_RUNTIMES` task，导致其仍受控的 Runtime 容器长期占用 CPU、内存和网络。Worker 启动与
维护恢复必须从终态 FlowRun/未停止 Runtime Session 这一持久事实幂等回补停止任务；不得触及
`ACTIVE`/`WAITING_HUMAN` Run、删除 Workspace／OpenHands persistence／allocation，或以停止旧容器替代正式
生命周期。

完成：`recover_runtime_tasks()` 现先以 `FOR UPDATE SKIP LOCKED` 扫描
`COMPLETED`/`CANCELLED` 且仍有非 `STOPPED`/`DELETING` Runtime Session 的 Run，并复用既有的
`stop-flow-run-runtimes:<run-id>` 唯一 key 回补停止任务。启动恢复与周期 maintenance 均经同一 delivery
恢复入口执行，重复扫描不会创建第二条任务；`ACTIVE`/`WAITING_HUMAN` Run 和停止／删除中的 Session 不在候选
范围。停止仍由既有 Runtime lane handler 执行，外置 Workspace、OpenHands persistence、Secret、allocation
与 generation 审计均不删除。

### FR-329 Sandbox reconcile advisory lock 泄漏修复 — DONE

依赖：FR-324。

目标：受管 Sandbox reconciliation 的 PostgreSQL session advisory lock 不得随着 SQLAlchemy
连接回到连接池。泄漏的锁会使后续 Worker maintenance 全部跳过 reconciliation，导致临时
`SANDBOX_BACKEND_UNAVAILABLE` 永远无法重新观察为 `RUNNING`，并阻塞资源状态收敛、过期回收与真正丢失
Runtime 的正式恢复。保持跨 Docker I/O 的全局互斥和短事务边界，但在一次持锁 reconciliation 收尾后必须
保证该物理 PostgreSQL session 不再携带任何该 session lock。

完成：reconcile 在取得全局 PostgreSQL session advisory lock 后，无论 Docker observation、
数据库投影或 unlock 本身是否出现异常，都会在 finally 中 invalidate 该控制连接，禁止其回到
SQLAlchemy pool。物理 PostgreSQL session 随之关闭，既有 lock 的全部重入计数均被服务器释放；
正常路径仍先显式 unlock/commit，Docker I/O 与数据库短事务边界、资源所有权校验和生命周期决策均不变。
新增一槽连接池回归：预先污染同一物理 session 的 reentrant lock 后运行 reconcile，独立 observer 必须
立即重新取得该 lock，防止下一轮 Worker maintenance 永久饥饿。

### FR-330 历史存活 Runtime 的 reconcile 观察与新 generation 启动验收分离 — DONE

依赖：FR-329。

目标：固定 OpenHands `1.47.0` 的严格 `/ready`、`/server_info` version、四包版本和 source commit
验证只能作为新 Agent Runtime generation 的启动准入，不能在 reconcile 时把仍运行、ownership/spec/网络
契约均正确的历史 generation 静默视为新 generation。否则仍在服务 Conversation 的 `1.44.0` 历史
容器会被每次观察误投影为 `ENVIRONMENT_RUNTIME_UNAVAILABLE`，尽管 Docker 和 Agent Server 实际健康。

范围：既有 Runtime 继续完整复核受管 owner、manager scope、resource id、immutable spec hash，并恢复
受信 client 网络和容器隔离；但不重做当前基线的启动 provenance admission，不创建／替换 generation，
不停止活跃 FlowRun，也不修改 Conversation、persistence 或 allocation。新建容器及本进程遇到
deterministic-name 创建竞争后确认的并发新容器，仍必须完成严格 `1.47.0` admission。历史停止容器的
启动不在 reconcile 中隐式升级其 generation。

完成：`ensure_running()` 对已存在的受管 Runtime 在完成 ownership/spec、受信 Runtime client 网络
和隔离校验后直接作为 observation 返回，不再把当前 `1.47.0` Agent Server build admission 套用于
历史计算载体。普通新建与确定性名称创建竞争的并发创建路径保持严格 readiness/provenance probe。
新增回归覆盖历史 existing Runtime 不再重验、普通新建 Runtime 必须验收，以及创建竞争后取得的
新 Runtime 仍必须验收。

### FR-331 平台重建时终态 Runtime 网络的错误重接修复 — DONE

依赖：FR-323、FR-322。

目标：平台服务 force-recreate 后，Runtime Provider 的网络恢复只可把当前 API、Worker 和 Stream API
重新接入仍运行的受管 Agent Runtime。终态 FlowRun 保留其 Docker network、外置 Workspace 和 generation
审计，但 drain 已断开并停止 Agent Server；这些保留的空网络不得在每次平台重建后被重新附着数据平面
client，否则会造成连接数按历史 Runtime 数量增长并扩大已终态资源的网络暴露面。

范围：继续严格验证 network 的确定性名称、resource id、manager scope、bridge/internal 模式与标签；
在 connect 前额外要求 Docker 报告同一 resource id、scope、`agent-runtime` 标签的容器处于 running 且
实际附着在该网络。若同一已附着受管 Runtime 明确为 `exited`/`dead`，只断开当前受信 client 以收敛
历史错误连接；不删除终态 network/container/allocation。空网络或启动中的 Runtime 不断开，避免与新
generation 的启动序列竞争；不能因短暂数据库不可用放宽 Docker ownership gate，也不得影响活跃
FlowRun 或 Agent Workspace Runtime 的重接。

完成：网络恢复现在按 network resource id 只读取受管、同 scope 的 Runtime Docker state。仅当 running
Runtime 实际附着该 network 时才重接当前 trusted client；若已附着的同一受管 Runtime 已明确
`exited`/`dead`，恢复循环只断开已有 trusted client 并保留 network、容器和外置状态。新增回归覆盖
活跃 Runtime 的正常重接、保留终态 Runtime network 的不重接和既有错误连接收敛。

### FR-332 终态 Runtime 成功观察后的错误账本收敛 — DONE

依赖：FR-324、FR-323。

目标：已停止的 Runtime 在 Docker 确认 `STOPPED` 后必须清除历史的临时 Provider 或旧观测错误。当前
reconcile 对 `RUNNING` success 清除 `last_error_*`，但对 `STOPPED` success 仅更新 observed state，导致
已稳定终态的资源永久显示 `SANDBOX_BACKEND_UNAVAILABLE`，污染告警、操作员诊断和控制面状态。

范围：只在成功 `STOPPED` observation 时清除 `last_error_code`/`last_error_detail`；不启动、替换、删除
或重新连接 Runtime，不改变 terminal FlowRun 的容器、network、allocation、Conversation 或审计保留策略。

完成：`STOPPED` success outcome 与 `RUNNING` success outcome 一样清除 `last_error_code` 和
`last_error_detail`；新增回归覆盖从 `SANDBOX_BACKEND_UNAVAILABLE` 到 Docker 确认停止的收敛。

### FR-333 Background Task 并发幂等投递原子化 — DONE

依赖：FR-325、FR-328。

目标：Background Task 的 idempotency key 是 Runtime provision/recovery/replace/stop、Environment
cleanup 与其他异步操作的单一交付 identity。现有 `enqueue()` 先查询再插入：两个并发事务可同时看不到
记录，其中一个随后触发 unique constraint，而不是复用赢家 task，造成不必要的 API/Worker 失败并可能中断
恢复链。

范围：使用 PostgreSQL 唯一约束
`(owner_user_id, idempotency_key)` 的原子 conflict-do-nothing，再读取权威 task。不得覆盖既有
payload/state/lease/attempt/error，不复活 `DEAD` task，不改变 terminal retention 或 worker claim/fencing
语义。

完成：`enqueue()` 改为 PostgreSQL `INSERT ... ON CONFLICT (owner_user_id,
idempotency_key) DO NOTHING` 后读取唯一权威记录。并发交付会由数据库唯一约束串行化并返回赢家 task，不再把
唯一键冲突泄露给 API、恢复或 Worker 调用方；已存在记录的 payload、状态、lease、attempt 和错误账本均未修改。
新增双 Session 并发回归，断言两个调用返回同一 task id，且数据库中仅一条记录。

### FR-334 Runtime replacement 重复投递与崩溃接管 fencing — DONE

依赖：FR-333、FR-330。

目标：Runtime replacement 的 Background Task lease（短）与 durable replacement lease（启动、drain 和
OpenHands lease 等待所需的较长时间）有不同生命周期。进程在两者之间崩溃后，同一 task 被重新认领时不得
因自己上一 attempt 的有效 replacement lease 而反复重试至 `DEAD`；同一 source generation 的另一条
重复投递若已有 live replacement lease，也不得耗尽重试并在 terminal failure 路径清除真正执行者的 lease，
否则会把健康恢复链误投影为 `DEGRADED` 并重开替换竞争。

范围：只允许当前重新认领的同一 Background Task 接管其旧 replacement attempt；不同 task 遇到同
generation 的 live replacement 视作已交付而无副作用结束。终态 task failure 只可收敛自身的
replacement lease，绝不撤销另一 task 的 live lease。保持 generation、row-version、advisory lock、
OpenHands lease 与唯一 N+1 target 的现有 fencing 语义。

完成：replacement lease owner 保留 Background Task ID；同一 task 被重新认领时可接管其上一
attempt 的 live durable lease 并继续既有 N+1，不会产生第二 target。不同 task 遇到同 generation 的
live replacement 直接完成，不再把 `RUNTIME_REPLACEMENT_LEASE_HELD` 重试到 `DEAD`。terminal failure
现在携带 task ID，只会影响自身 replacement lease；不同 task 的穷尽失败无法清除实际执行者 lease 或将
Session 错投影为 `DEGRADED`。新增回归覆盖同 task crash takeover、重复 delivery no-op 与 duplicate
terminal failure isolation。

### FR-321 OpenHands 1.47 增强最终安全、恢复与性能门禁 — DONE

依赖：FR-309–FR-320。

目标：统一验证所有增强切片的完整安全、恢复、流、Socket、性能、Memory、MCP、Plugin、动态镜像和
fallback 矩阵；发布前确认原 ID reload、generation fencing、FlowWeave 授权边界与跨 FlowRun 隔离不回归。

完成：以不可变 commit `029ff0931a88b816f50f03f2667bf39feb106005` 在
私有生产环境构建并发布全部受影响镜像。镜像内实际执行
固定 OpenHands `30cf5832e42c71c24daa82a1a4fd5d25eb70d1b9`、四包 `1.47.0` 的
`contract_check.py`，覆盖 persistence root、子进程密钥隔离与脱敏、Stream/Session Socket、
EventLog、Memory、MCP OAuth、Plugin containment、动态 capability build 与 profile fallback
正式契约。Migration 实际从 `0110_candidate_output_set_owner` 升级到
`0111_env_runtime_caps → 0112_agent_fallback`；`api`、`runtime-provider` 健康，
`worker`、`stream-api`、`web` 已从同一 platform/web image 强制重建。带前缀的 FlowWeave
页面和 Agent 深层路由返回 200，未认证 Flow API 在内外网均返回预期 401，FastGPT `/login`
保持 200。未创建真实用户模型调用、硬额度耗尽或新的 FlowRun，因而未将外部凭据/用量驱动的
fallback 或有状态 conversation replacement 伪记为本次生产探针；这些机制由实际 Runtime
contract、冻结策略与既有受控生命周期约束覆盖。

### FR-445 Agent 工作区会话自定义拖拽排序 — DONE

依赖：FR-231。

目标：保持会话列表按创建时间的默认稳定排序，同时允许用户仅在当前 Agent 工作区内把一个会话拖到任意相邻位置。未被拖拽的会话不得被写入人工顺序，仍按 created_at 排列；节点会话宿主不得获得该跨产品的展示控制，跨工作区排序请求必须 fail closed。

完成：agent_conversation_bindings.manual_sort_rank 以可空高精度排序键记录单个被移动会话的局部覆盖值；空值由服务端创建时间推导。分页 cursor、服务端列表和浏览器已按同一有效排序键排序。受保护的排序命令只接受同一 workspace、同一工作区的相邻 binding，拖拽把手仅出现在默认 Agent 工作区；新建或未移动会话持续按创建时间自然进入列表。新增 0116_agent_manual_order 迁移与服务层回归，覆盖仅移动目标拥有覆盖值。

验收：受影响 Python py_compile、Web TypeScript typecheck、Web ESLint、Alembic 唯一 head 0116_agent_manual_order 与 git diff --check 通过。两条定向 pytest 在 Testcontainers PostgreSQL 夹具创建前因本机 Docker daemon 不可用而阻断，未伪记为通过；待 Docker 可用时重跑。完成后提交独立 Git commit 并停止。

### FR-447 Agent 工作区拖拽排序目录边界修复 — DONE

依赖：FR-445。

目标：修复拖拽排序服务端将列表 DTO 的 work_directory_id 误当作 AgentConversationBinding ORM 字段，导致任意排序请求触发 AttributeError 并返回 500。根工作区和受版本绑定的子工作区都必须正确解析目录归属；跨工作区排序继续拒绝。

完成：将目录归属解析收口为 AgentWorkDirectoryVersion 的正式映射，并由排序边界检查复用；新增根会话与子工作区会话跨范围排序的 fail-closed 回归。

验收：受影响 Python py_compile、Ruff format/check 与 git diff --check 通过。定向 pytest 仍受本机 Docker daemon 缺失导致的 Testcontainers PostgreSQL fixture 阻断；不伪记为通过。

### FR-446 会话上下文 256k 绝对压缩阈值 — DONE

依赖：FR-83、FR-428、FR-439。

目标：Agent Workspace 与 FlowNode 的 token 压缩保护使用 256,000 tokens 绝对阈值，不再按模型目录窗口的 80% 计算。新会话与新 Fork 必须通过 OpenHands 正式 `LLMSummarizingCondenser.max_tokens` 冻结该阈值；空闲发送、旧 FlowRun 问答和恢复入口必须只依据 OpenHands 当前主模型正式 usage，在达到阈值时先执行既有安全压缩验收。运行中追加不得并发修改 condenser；922,000 模型目录窗口、供应商配置、事件树和会话历史保持不变。

完成：共享 Agent spec、Agent Workspace 异常恢复 Fork 与普通 Fork、FlowNode Fork 均改为 `max_tokens=256000`，不再传 80% 比例。Agent Workspace、FlowNode 三阶段投递、旧直接问答和恢复入口在 native idle 边界按 `used_tokens >= 256000` 调用同一安全原生压缩，255,999 不触发；运行中排队消息仍只做正式 user event append。上下文 API 与页面明确展示 256,000 绝对阈值，保留 922k 模型窗口；FlowNode 脱敏投递诊断在保护决策后记录 `compaction`。固定 OpenHands 1.47.0 没有替换既有 Conversation 持久 condenser 的正式入口，因此历史会话不会被伪装为已原地升级：其可信 usage 仍受发送前保护，完整原生自动阈值需从安全边界创建新 Fork。未部署，未修改数据库、迁移、OpenHands 源码、Runtime Provider、供应商或持久事件。

### FR-450 会话 Token 进度展示真实压缩阈值 — DONE

依赖：FR-446。

目标：工作台的 Token 进度条必须展示用户实际触发 OpenHands 原生压缩的上下文阈值，不得以模型的物理输入窗口替代该产品上限。既有会话应读取自身冻结的 `condenser_max_tokens`；新会话草稿和历史 Runtime 未返回该字段时使用当前平台冻结的 256,000 默认值。

完成：前端上下文类型纳入 Runtime 已返回的 `condenser_max_tokens`；Token 进度优先使用该值，缺失时固定回退至 256,000，不再读取或展示 `window_tokens`／模型目录的 922k 窗口。悬停说明明确为“自动压缩阈值”，产品流 mock 同时返回 922,000 物理窗口和 256,000 冻结阈值，以防止展示逻辑回归。未修改模型目录、压缩策略、API、数据库、Runtime Provider 或 OpenHands。

### FR-455 Agent 工作区 `.properties` 文件文本预览 — DONE

依赖：FR-441。

目标：工作区中以 `.properties` 结尾的配置文件必须进入既有受限文本预览链路，不得错误显示为仅可下载；其语法高亮应与 INI/配置文件保持一致。

完成：文本预览白名单加入 `.properties` 以及 `application/x-java-properties` MIME；Highlight.js 映射把 `.properties`、`.ini` 和 `.conf` 统一按 INI 渲染。既有产品流增加 `.properties` 文件选择与预览请求断言。未修改文件读取授权、文件大小限制、下载接口、API、数据库、Runtime Provider 或 OpenHands。

### FR-457 OpenHands 空响应自恢复与运行状态一致性 — DONE

依赖：FR-425、FR-436、FR-456。

目标：固定 OpenHands 1.47.0 在模型返回“无工具调用、无可见文本”时，会先持久化空 Agent Message，再以
`source=environment` 写入 corrective nudge 并继续 Agent loop。FlowWeave 不得把这两个非终态事件识别为最终
回复、停止左侧运行标记或把英文框架消息显示成普通对话正文。只有带可见正文的正式 Agent Message、
FinishAction 或 ERROR 才可成为事件树终态证据；纠正事件应显示为低干扰的中文自动恢复状态。底部动作、左侧
会话行和工作过程继续以 OpenHands 精确 `execution_status` 为运行事实，不修改 OpenHands、事件树或恢复循环。

验收：固定 OpenHands 1.47.0 `response_dispatch` 源码取证；Web TypeScript typecheck、受影响 ESLint、
production build、定向 Agent 工作台 Playwright、`git diff --check`、Alembic head 与任务状态唯一性通过；本切片
使用独立 Git commit。

完成：新增共享的 OpenHands MessageEvent 分类，只把来源为 Agent／Assistant 且含可见正文的消息作为正式回复。
空 Agent Message 不渲染且不结束当前轮；固定 `source=environment` corrective nudge 作为工作过程显示中文自动恢复
状态，其余 environment 消息继续作为非终态过程信息呈现。Agent 工作台的完成判定、回复收尾和 FlowRun 门禁审查
问答均复用该分类，因此原生 `execution_status=running` 时左侧运行标记与底部停止按钮不会再因纠正事件分叉。未修改
OpenHands、事件树、Runtime、API、数据库或自动恢复行为。

### FR-458 空响应恢复提示瞬时化与会话状态统一 — DONE

依赖：FR-457。

目标：OpenHands 的空响应 corrective nudge 继续保留在原生事件树中，但 FlowWeave 不得把它渲染成持久工作过程。
仅当该 nudge 是当前最新正式事件且 OpenHands 精确 execution status 仍为 running 时，复用“正在思考”所在的实时
状态行显示“模型返回空响应，OpenHands 正在自动重试”；任一后续事件到达、暂停、同步终态或本轮结束后立即恢复
普通状态且历史会话不显示该提示。左侧运行标记、会话 Surface、Composer 和动作按钮复用同一运行状态投影，避免
瞬态或终态窗口再次出现控件分叉。不修改 OpenHands、原生事件、Runtime、API 或数据库。

验收：Web TypeScript typecheck、全量 ESLint、production build、定向 Agent 工作台 Playwright、`git diff --check`、
Alembic head 与任务状态唯一性；本切片使用独立 Git commit。

完成：corrective nudge 不再生成任何会话 `Item` 或历史工作过程，只在选中会话的统一状态为 running 且它是
当前投影最后一个正式事件时覆盖动态状态行；后续 Thought／Tool／回复事件、暂停、终态同步或会话结束都会立即
撤销覆盖。选中会话的左侧标记、Surface、Composer busy 状态、主动作和模型配置禁用统一复用
`conversationActivity`；readiness 已终态但正式终态事件尚未补读时显式显示同步状态，不会提前开放发送或让控件
互相矛盾。OpenHands 原生事件树保持不变，未新增任何 FlowWeave 持久状态。

### FR-460 会话发送框草稿持久化与工作区隔离 — DONE

依赖：FR-429、FR-459。

目标：新会话发送框中的文本、已上传附件、会话引用、工作区引用与协作注释不得因查看其他会话、切换产品
Tab 或刷新页面而丢失。新会话草稿必须按当前 Agent Workspace 及其根／子工作目录隔离；既有会话草稿必须
按工作区和会话 ID 隔离。异步本地存储失败不得阻塞编辑、上传或发送，也不得显示干扰提示。

完成：新会话从 host 级临时键迁移到版本化 `localStorage` 键，键包含 host、经授权的 workspace ID 和
工作目录 ID；恢复只能在该授权工作区加载后发生。既有会话 composer 使用独立的 workspace + binding ID
持久键，完整保存文本、最多 20 条去除预览数据的附件元数据、会话／工作区引用和协作注释。所有读写与
解析失败均静默降级；附件二进制和图片 data URL 不写入浏览器存储。账号置换同时清理 session/local storage
中的 Agent composer 和新会话草稿，避免共享浏览器跨账号泄露。新增 Playwright 回归覆盖两条会话草稿、上传
附件、切换与刷新恢复；不修改 API、数据库、Runtime Provider、OpenHands 或远端环境。

### FR-461 Agent 工作区全局会话消息搜索 — DONE

依赖：FR-460、FR-234。

目标：将 Agent 工作台左上角主“新建会话”入口替换为“搜索会话”；保留根工作区和子工作区标题行的局部
“+”会话创建入口。用户输入关键词并按回车后，搜索全部当前授权 Agent 工作区会话的原生 OpenHands 消息；
居中搜索窗口可关闭且不得取消后台搜索。顶栏按钮在搜索中展示运行状态、完成后展示完成状态；命中结果显示
会话名称和消息片段，点击后进入对应会话并定位正式事件。

完成：新增受用户/工作区约束的持久搜索请求及命中事件 locator（仅 `binding_id + event_id`，不复制或持久化
消息正文）；Worker 在独立任务中逐会话调用固定 OpenHands `events/search?body=…`，只接受 user/human/agent/
assistant 的正式 MessageEvent，并以正式 identity 幂等落入命中 locator。搜索扫描前释放数据库事务，关闭弹窗不会
取消任务；状态读取时重新从同一受控 Runtime 按正式 event ID 读取并投影正文。顶栏搜索按钮替换“新建会话”，
根及子工作区行的“+”继续创建其局部会话。未修改 OpenHands 源码、Conversation 事件树、Runtime Provider 或远端环境。

### FR-462 过程解释文本会话引用 — DONE

依赖：FR-394。

目标：用户应能选择已持久化的 Agent 过程解释文本并加入下一条会话上下文，包括原生 `ThinkAction` 和
Tool Action 附带的可见 `thought`。这不是把工具调用、命令参数或工具返回值作为引用能力：命令、工具详情、
Observation／stdout／stderr 与内部 `reasoning_content` 均不得成为可选锚点或被重新送入模型上下文。

完成：过程说明文本复用已有 `data-conversation-event-id` 选区锚定与“添加到会话”交互，Tool Action 仅在
存在可见 `thought` 时暴露锚点。服务端仍从当前受授权 OpenHands Conversation 按正式 event ID 回读来源；
引用来源白名单扩展为 `MESSAGE`、`THOUGHT` 与 `TOOL_CALL.payload.thought`，并只提取该解释文本。
`TOOL_RESULT` 和任何无解释文本的 Tool Action 一律拒绝。引用继续由 FlowWeave 封装为普通 OpenHands
用户消息的背景上下文，不改变 OpenHands 协议、事件树或 Runtime Provider。

### FR-463 逐步运行终态投影与连续运行收敛 — DONE

依赖：FR-16、FR-425。

目标：逐步运行与连续运行必须共享 OpenHands 完成事件、候选产物冻结、完成门禁和端口映射语义。两者唯一的
产品差异是：逐步运行在节点通过并由用户验收后，只创建并绑定下游节点的待启动工作项，不自动执行下游节点。
任何已耗尽的逐步运行生命周期后台任务都不得遗留 `EXECUTING` 假状态。

完成：连续运行既有的终态任务失败可见化规则已扩展至逐步运行：readiness、门禁、Runtime 启动／轮询／
wakeup／恢复／确认任务在耗尽后，按当前阶段收敛为 `START_BLOCKED` 或 `END_BLOCKED`、写入审计并将
FlowRun 置为等待人工处理。已完成的 Runtime 输出固化错误（含缺失／无效／不可读／超过 25 MiB）被识别为
确定性 `POLL_RUNTIME` 失败，不再无限重试同一完成事件；界面明确说明候选交付物未被冻结，用户可在同一
节点会话修订输出后产生新的原生完成事件。逐步运行的成功验收继续复用既有
`_create_configurable_targets`：冻结产物按端口映射绑定至下游 `WAITING_INPUT` 工作项，但不会创建自动启动
任务。

验收：受影响 Python Ruff format/check、Web TypeScript typecheck 与 ESLint、受影响 Python `py_compile`、
`git diff --check`、任务状态唯一性通过。新增定向 pytest 覆盖超过 25 MiB 的 Artifact 固化失败与逐步运行
`END_BLOCKED` 投影；本机 Docker Unix socket 不可用，Testcontainers PostgreSQL fixture 在断言前受阻，未
伪记为通过。对生产记录的只读 Runtime 下载核验确认其一份 Markdown 输出为 26,608,720 B，超过 25 MiB
上限 394,320 B；另一份为 2,653,476 B。未修改 OpenHands、数据库迁移、Runtime Provider 或远端持久数据。

### FR-464 新会话首条消息页面闪烁 — DONE

依赖：FR-460。

目标：新会话发送首条消息后，浏览器在从草稿 `/agent` 切换至稳定会话 URL 时应连续保留会话界面，不能在
创建响应和路由专属读取之间短暂退回空状态。

完成：创建成功回调在清除草稿与导航前，将服务端返回的最小 Conversation 投影同步写入 route-specific
query cache 及已加载的会话列表首页。稳定 URL 的后续读取继续作为权威刷新，但不会再让工作台在该读取完成前
重挂载为“新建会话开始协作”。新增浏览器回归刻意阻塞路由详情读取，确认 URL 已变更时标题持续可见且空状态
不存在。未修改 API、数据库、OpenHands、Runtime Provider 或部署配置。

### FR-465 逐步运行记录目录与节点历史收敛 — DONE

依赖：FR-463。

目标：逐步运行必须与连续运行使用同一层级的记录交互：先创建一条命名的运行记录，再在记录内保存节点配置、
显式启动节点；完成 N1 后创建的 N2 待配置工作项仍属于同一条记录。已完成 N1 必须可随时回看会话、输入、
门禁和产物，不得因为选择 N2 或自动定位后继节点而丢失；逐步运行绝不自动启动后继节点。

完成：新增受父 FlowRun 作用域保护的 `stepwise-runs` 创建、列表、详情和删除 API。每条记录是独立的
`MANUAL` 子 FlowRun，冻结父记录的 Environment Version 与 Snapshot，并分配自身的 Runtime、工作区、
Conversation 与 Artifact lineage；创建记录本身不创建 NodeRun 或 Conversation。工作台左侧逐步运行区域改为
记录目录，`新增`先要求命名记录，选中后才展示该记录的 N1/N2 节点轨迹。已验收 N1 的选择不再被重定向至
N2；选择 N2 待配置项保留 N1 的映射产物，保存后才出现显式启动。节点会话返回和运行态刷新保留
`stepwiseRecordId`，因此返回会恢复原记录。历史上直接挂在父 FlowRun 的逐步 NodeRun 作为一条只读兼容
“历史逐步运行”记录显示，不再平铺为多条记录。未修改 OpenHands 源码、迁移、远端环境或部署配置。

### FR-466 逐步运行节点完成态与会话回跳收敛 — DONE

依赖：FR-463、FR-465。

目标：逐步运行在节点完成并流转后必须像连续运行一样选中已到达的后继节点并展示其右侧配置／状态；节点完成态在图和详情中统一显示为“已完成”，不将单个节点表述为整条记录“已验收”。已完成节点的原始会话保持只读，但用户仍可从其作用域创建独立可写会话或原生 Fork；逐步运行会话的返回不得因刷新失败而停留在会话页面，必须恢复对应父记录、节点和 Attempt。

范围：只调整逐步运行的工作台选择、节点会话权限投影／创建边界与返回导航；不改变 OpenHands 事件树、节点完成门禁、端口映射、FlowRun Runtime、数据库迁移或远端部署。新会话继续使用同一受控 Attempt Runtime 与冻结工作目录，但清除原节点的写归属；取消的 Attempt 仍严格只读。

完成：逐步运行接受节点后按刚完成节点的冻结拓扑优先定位已创建的后继工作项，右侧随即展示其输入／配置状态；无后继时才回退到当前活动节点。节点 Attempt 的 `ACCEPTED` 投影统一显示“已完成”，保留“验收”只用于流程级结果语义。已完成节点的源会话不再继承 Runtime 的通用写权限，服务端和列表 DTO 都投影为只读；同一受控 Attempt 作用域可创建或 Fork 一个清除节点归属的独立 OpenHands 会话，并在 FlowRun 完成后继续保持该独立会话的写边界，取消 Attempt 仍拒绝。会话返回现在在投影刷新失败时也必定导航回带有 `stepwiseRecordId` 的记录页面。

### FR-467 连续／逐步后继节点准备统一 — DONE

依赖：FR-463、FR-465、FR-466。

目标：连续运行与逐步运行在节点完成后必须共享同一套冻结输出校验、拓扑后继解析、端口映射、既有后继
工作项补齐及事件投影语义。两者唯一差异是后继节点的启动时机：连续运行完成准备后交给既有 readiness
调度；逐步运行保留同一待配置节点，等待用户补充配置并显式启动。工作台两种记录详情均应将后继作为
当前执行节点呈现，且保留节点、输入、门禁、产物和会话的相同回看入口。

范围：收敛后端后继工作项准备的公共逻辑，并补充连续／逐步端口映射与启动时机的定向回归；不改动
OpenHands 事件树、数据库迁移、Runtime Provider 或远端部署。

完成：后继节点的冻结输出选择、候选产物校验、拓扑解析、端口映射和既有工作项补齐已经由同一组服务函数
执行；新的端口映射统一记录为 `PORT_MAPPING`，不再把连续运行暴露为另一种映射语义。连续运行仅在公共准备
完成后继续调用 readiness 调度；逐步运行继续保留 `WAITING_INPUT` 工作项，等待用户补齐配置并显式启动。
既有连续／逐步记录详情均继续以实际到达的后继节点作为当前焦点，且已完成节点的会话、输入、门禁和产物仍可
回看。

### FR-474 Agent 会话 Office 附件 Runtime 上传时限 — DONE

依赖：FR-471。

目标：会话附件在通过 FlowWeave 已校验的 25 MiB 上限后，向 OpenHands Runtime 的正式工作区文件上传不得仍受普通交互请求的 30 秒时限影响。17 MiB 级 PPTX 必须保留原始二进制、Office MIME、会话鉴权和受限工作区路径；不得修改 OpenHands 源码、附件大小上限、数据库、Runtime Manifest 或部署配置。

完成：OpenHands Runtime adapter 将附件上传单独限制为 120 秒，仍复用 OpenHands 1.47.0 正式 `/api/file/upload` 端点和既有 25 MiB 平台校验。新增适配器级回归，锁定中文 PPTX 文件名的安全路径、PPTX MIME、二进制 multipart 内容、会话 API key 与 120 秒受限时限。发送框的中间换行此前已由 FR-471 的 `pre-wrap` 回读投影保留；发送链仅裁剪首尾空白，不改写中间换行。

验收：OpenHands adapter 定向 pytest（1 passed）、受影响 Python Ruff／编译、Web TypeScript typecheck／ESLint／production build、`git diff --check`、Alembic head 与任务状态唯一性通过。受管 Pyright 在既有 OpenHands adapter 与其大测试文件中仍报告基线类型问题，未指向本切片新增行，故未伪记为通过；未修改 OpenHands、数据库、Runtime Provider、Docker 或远端环境。

### FR-475 会话用量累计 Token 实时投影 — DONE

依赖：无。

目标：右侧既有“会话用量”只补充当前会话的 OpenHands 累计供应商 Token；不得新增用量字段、卡片、样式或底部 composer 内容，费用继续沿用已有持久化投影。

完成：右侧既有“累计 … Token”优先显示当前 `/context` 返回的 `cumulative_tokens`，缺失或瞬时零值时回退到既有持久化 usage summary。正式会话事件同步后使既有 context 查询失效并回读，因此供应商 usage 到达 OpenHands 后可更新右侧现有数值；未改变底部 Token／事件压缩指示器或任何视觉结构。

验收：Web TypeScript typecheck、受影响 ESLint、production build、定向产品流 Playwright 尝试、`git diff --check` 与任务状态唯一性；未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

### FR-476 会话当前 View 用量未知态投影 — DONE

依赖：FR-475。

目标：区分 OpenHands 当前 View 用量尚不可确认与真实零 Token 的新会话，避免将缺失或歧义统计误投影为零；不得按事件顺序、文本或多个候选 usage bucket 猜测当前模型用量。

完成：Runtime adapter 新增 `usage_current`，仅在 `usage_id` 精确命中、旧会话只有一个非 Task／非 Condenser 且模型相同的正式 usage bucket，或 metrics 完全为空时确认当前用量；非空但存在多个同模型候选时保持 `used_tokens=null`、`usage_current=false`。工作台只在当前 View 用量可确认时显示数字，否则显示“Token待模型更新”并明确不会将缺失数据展示为 0；产品流 fixture 与断言同步覆盖未知态。

验收：OpenHands conversation context 定向 pytest（4 passed）；受影响 Python Ruff format/check；Web 受影响 ESLint、TypeScript typecheck、production build；`git diff --check`、Alembic head 与任务状态唯一性通过。受管 Pyright 对 adapter 仍报告与提交前相同的 3 项既有类型错误，未指向本切片新增逻辑，故未伪记为通过；未运行完整 Playwright。未修改数据库、OpenHands 源码、Runtime Provider、Docker 或远端环境。

### FR-473 Agent 会话事件压缩阈值收紧 — DONE

依赖：无。

目标：将新建 Agent 会话冻结传给 OpenHands `LLMSummarizingCondenser` 的事件阈值从 `10,000` 收紧到 `1,000`，使当前 view 在超过 1,000 个事件时由 OpenHands 原生触发事件型压缩；不得改变 `256,000` token 阈值、既有会话已冻结配置、Conversation 事件、数据库或 OpenHands 源码。

完成：共享 Runtime 配置将 `CONDENSER_MAX_EVENTS` 设为 `1,000`。新建会话的 Runtime Agent spec 因而传入 `max_size=1,000`、`max_tokens=256,000`；OpenHands 继续以 `len(view) > max_size` 判定事件压力，故第 1,001 个 view 事件触发原生压缩。既有 Conversation 的 condenser 已由 OpenHands 持久化，保留原创建阈值，不进行隐式在线重配。

验收：定向 Runtime Agent spec pytest 尝试、受影响 Python Ruff／编译、`git diff --check`、Alembic head 与任务状态唯一性；未修改 OpenHands、数据库、Runtime Provider、Docker 或远端环境。

### FR-472 运行中压缩会话历史即时恢复 — DONE

依赖：`FR-456`、`FR-379`。

目标：会话仍在运行、上下文压缩正在进行或已完成时，浏览器刷新后必须继续读取 OpenHands 历史分页；压缩前的正式事件不得等待当前回复完成才重新显示。只读历史分页不得改变 OpenHands Condensation、活跃事件分支、实时事件追赶或现有视口锚定语义。

完成：移除前端以 `isGenerating` 暂停历史分页的条件。最新活跃窗口绘制后，无论 native Conversation 是否仍为 `running`，均按既有 `history_cursor` 继续异步读取、更早事件以前置方式合并，并复用既有滚动位置保护和失败游标收敛。新增隔离 Playwright 回归，模拟运行中的 Condensation 会话刷新后立即请求历史页并显示压缩前消息。

验收：Web TypeScript typecheck、全量 ESLint、production build、隔离 Playwright 回归、`git diff --check`、Alembic head 与任务状态唯一性通过；未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

### FR-471 Agent 会话已发送消息换行保留 — DONE

依赖：FR-469。

目标：用户在 Agent 会话发送框输入的换行必须在 OpenHands 持久化消息回读后仍按原始行距呈现，不能被浏览器默认的段落空白折叠为单行；普通消息仍可安全换行，现有附件、引用和消息操作不受影响。

完成：用户消息内容容器继续以 `pre-wrap` 呈现；新增独立 Vite 上的定向 Playwright 覆盖，向正式用户 MESSAGE 事件写入两行文本，并断言回读后的气泡保留换行及对应样式。

验收：受影响 Web ESLint/typecheck/production build；定向 Playwright（1 passed）；`git diff --check` 与任务状态唯一性通过。未修改 API、数据库、OpenHands、Runtime Provider 或远端环境。

### FR-470 Agent 会话紧凑标签样式提交纠正 — DONE

依赖：FR-469。

目标：恢复 FR-469 的实际消息附件与引用紧凑标签样式，使其以可换行的行内控件展示，而不改变消息文本渲染、附件／引用身份、预览或定位行为。

完成：附件容器使用可换行 flex 布局；附件、会话引用、工作区引用和注释均以缩小图标、内边距和同排标题／元数据展示，条目最大宽度受限且长文本继续省略。并行中的消息渲染改动保持未触碰。

验收：Web TypeScript typecheck、全量 ESLint、production build、`git diff --check` 与任务状态唯一性通过；未修改 API、数据库、OpenHands、Runtime Provider 或远端环境。

### FR-469 Agent 会话附件与引用紧凑标签布局 — DONE

依赖：FR-460、FR-462。

目标：已发送 Agent 会话消息下方的附件、会话引用、工作区引用和注释不得各自占用整行。它们应以可换行的紧凑标签并排展示，同时保留文件名、类型／大小、引用标识、键盘可达性、完整标题提示和原有点击打开行为；窄宽度下自然换行，不裁切整个控件。

完成：消息附件容器由纵向网格改为可换行的 flex 标签组；每个条目缩小图标、圆角、间距、内边距及文字字号，并将标题与元数据收口在同一行。附件、会话引用、工作区引用和注释继续复用同一安全预览／定位交互，长文本仍以省略号和原有 title 保持可访问。

验收：Web TypeScript typecheck、受影响 Web ESLint、production build、`git diff --check` 与任务状态唯一性通过；未修改 API、数据库、OpenHands、Runtime Provider 或远端环境。

### FR-468 连续／逐步运行记录工作台统一 — DONE

依赖：FR-465、FR-466、FR-467。

目标：连续运行与逐步运行的前端必须复用同一条记录选择、流程图状态、节点详情、会话回跳、输入／门禁／
产物查看与节点完成呈现链路。逐步运行只在一个已到达的后继节点上停留，保留用户配置及显式启动操作；
连续运行则在相同位置自动继续。除这个后继启动时机外，不得因运行方式产生不同的记录详情或节点交互。

范围：收敛 Workbench 的运行记录上下文、流程图和节点详情渲染分支，并补充逐步／连续记录的前端回归；
不修改 OpenHands、数据库迁移、Runtime Provider 或远端部署。

完成：已启动的连续／逐步记录现在统一解析为同一执行记录上下文，流程图使用相同的记录、当前节点和
Attempt，右侧详情也复用同一个 `AttemptPanel` 与会话返回上下文。输入、门禁、产物和节点完成状态不再因
运行方式进入另一套详情路径；连续运行仅在同一详情之后维持后台自动启动／流转，逐步运行则在到达的后继
节点保留配置与显式启动操作。连续草稿仍是启动前的批量配置入口，直接启动仍保持独立单节点会话模式。

### FR-477 连续／逐步运行前端交互与节点呈现完全对齐 — DONE

依赖：FR-468。

目标：连续运行与逐步运行必须复用同一套记录选择、当前节点解析、流程图节点呈现和右侧执行详情代码。
再次点击当前记录均可取消选中；选择已启动记录后均恢复并展示当前节点侧栏；相同流程定义和执行状态下节点
尺寸与缩放不得因运行模式不同。两种模式唯一保留的行为差异是：连续运行完成当前节点后自动启动后继节点，
逐步运行只自动填充后继输入并等待人工配置、显式启动。

范围：仅修改 FlowRun 工作台前端派生状态、共享组件调用与定向浏览器回归；不修改 OpenHands、平台 API、
数据库迁移、Runtime Provider、后端调度或远端部署。

完成：逐步记录按连续运行既有的显式 NodeRun、图节点与最终持久流转位置顺序恢复当前节点，并将结果接入
连续运行已经使用的 `SnapshotGraph`、`AttemptPanel` 与会话返回上下文；连续运行分支和自动调度逻辑未改。
两类记录再次单击当前项都会取消选择；重新选择已启动记录会恢复当前节点和详情侧栏。定向浏览器回归在相同
流程定义与执行状态下切换两种模式，验证节点选择、详情恢复、取消选择以及节点渲染宽高一致。逐步运行仅在
未配置后继节点继续使用人工配置面板和显式启动，连续草稿及自动后继调度语义保持不变。

### FR-478 Markdown 文件预览相对链接跳转 — DONE

依赖：FR-69。

目标：工作区 Markdown 文件预览中的本地链接必须在用户点击时，按当前 Markdown 文件所在目录解析目标路径，
并复用文件工具既有的目录加载、选中与预览链路打开对应文件；不得触发浏览器向 FlowRun／Agent 会话路由后
拼接文件路径的页面级导航。支持 URL 编码、中文、空格、`.`、工作区内 `..` 与多层目录；外部协议、纯锚点
以及越出当前授权工作目录的路径不得作为工作区文件打开。

范围：仅修改 Agent 工作台 Markdown 文件预览的链接解析、点击处理与定向浏览器回归；不依据页面 URL 自动
展开目录，不修改 API、数据库、OpenHands、Runtime Provider、FlowRun 路由或远端部署。

完成：Markdown 文件预览为本地链接增加显式点击处理，以当前预览文件的父目录为相对路径基准，规范化 URL
编码、反斜杠、`.`、`..` 与多层目录后，复用既有文件工具的祖先目录加载、选中和预览链路。页面初始加载
不会按 URL 自动展开目录，点击后也不向 FlowRun／Agent 会话浏览器 URL 拼接文件路径；外部协议与纯锚点
保留原行为，越出授权工作目录的本地路径被拦截并显示明确错误。

验收：隔离 Playwright 从会话消息打开汇总 Markdown 后，点击预览中的 `hq-admin` 相对链接，确认目标文件
内容加载、目录链路可解析且浏览器始终停留在原 Node Session URL；同时覆盖 `../outside.md` 越界拒绝。
Web TypeScript typecheck、受影响 ESLint、production build、`git diff --check` 与 Alembic head 核对均通过。

### FR-479 逐步运行当前节点详情与样式复用 — DONE

依赖：FR-477。

目标：选中逐步运行记录后，画布当前节点与右侧详情必须由同一条记录、同一个当前 NodeRun／Attempt 事实解析。
对于已到达且等待输入的节点，右侧直接展示节点配置和自动填充的上游输入；对于已有可查看 Attempt 的节点，展示共享
`AttemptPanel`。不得要求用户再次点击画布才能看到详情，也不得回退为“该记录尚未到达节点”。

范围：仅修改逐步记录选中后的前端定位，并让逐步待配置节点直接复用连续运行既有 `NodeConfigurationPanel` 与
`automatic-record-editor` 样式；已有 Attempt 继续复用同一个 `AttemptPanel`。连续运行分支作为只读基线，不修改其调度、
选择或详情逻辑，不新增逐步专属样式，不修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

完成：逐步记录选择会立即复用列表中已返回的完整运行投影，不再等待独立详情请求后才定位当前节点。显式画布节点
选择优先于旧的 NodeRun／Attempt store 定位，选择 N2 时不会继续显示 N1 的侧栏；已到达且待配置的节点进入共享
`NodeConfigurationPanel` 并直接复用连续配置面板的 `automatic-record-editor` 样式，已有 Attempt 继续进入共享
`AttemptPanel`。未创建后继节点的映射输入从所选逐步记录的冻结端口映射与已完成上游节点解析，保持自动填充。

验收：定向 Playwright 覆盖逐步详情请求延迟时仍立即显示 N2 配置、N1／N2 侧栏准确切换、历史后继节点自动填充、
连续记录最终失败节点详情以及连续／逐步画布尺寸对齐，共 5 passed。Web TypeScript typecheck、受影响 ESLint、
production build、`git diff --check` 与 Alembic head 核对均通过。

### FR-480 连续／逐步旧节点会话续聊一致性 — DONE

依赖：FR-466、FR-479。

目标：连续运行和逐步运行必须进入同一个 `FlowNodeSessionPage`、`flowNodeSessionGateway` 与
`AgentSessionWorkbench`。节点 Attempt 完成后，原始会话保持只读；只要节点未取消且 Runtime 仍可使用，用户仍可在同一
节点工作区新建 detached 会话，或从原会话已完成回复执行 OpenHands 原生 Fork，随后在新会话中继续输入。模式不得参与
会话功能判断。

范围：收口共享 Agent 会话前端中旧节点新会话草稿仍误用 Runtime 原会话写权限的条件，并补连续运行旧节点的新建／Fork
浏览器回归及后端活跃记录已完成 Attempt 权限回归；不复制逐步会话 UI，不修改连续／逐步调度、API schema、数据库、
OpenHands 源码、Runtime Provider、Docker 或远端环境。

完成：共享 `AgentSessionWorkbench` 的新会话模型控件改用既有 `canOpenConversation` 能力，而不再误用只代表原
Attempt 会话可写性的 `runtimeWritable`。因此 `write_available=false`、`fork_available=true` 的已完成旧节点仍保持原会话
只读，但 detached 新会话可选择模型、发送首条消息并继续输入；已完成回复继续通过同一 `ConversationSurface` 和原生 Fork
API 创建可写会话。连续／逐步模式没有进入任何会话权限判断。后端回归同时覆盖活跃连续记录的已接受前节点与整个记录
完成后的 fork capability、原会话只读、detached 会话可写及取消态严格只读。

验收：连续旧节点 Node Session 定向 Playwright 通过（1 passed），覆盖只读提示、新建入口、草稿模型、首条消息、Fork
按钮、Fork API、跳转及新会话／Fork 后 composer 可写。Web TypeScript typecheck、受影响 ESLint、production build，
Python Ruff format/check、`py_compile`、`git diff --check` 与 Alembic head 核对均通过。后端定向 pytest 在 fixture 初始化前因
本机 Docker socket 缺失而阻断，未进入断言且未记为通过。普通 Agent 工作台大用例在既有“空响应后暂停按钮”断言处
失败，发生在 Fork 段之前；本次节点会话用例已独立覆盖所需共享功能。


### FR-481 普通 Agent 历史会话可写权限恢复 — DONE

依赖：FR-480。

目标：修复共享 Agent 会话组件启用逐会话 `write_available` 后，普通 Agent Workspace 会话响应缺失该字段、
导致所有历史会话被浏览器误判为只读的问题。普通工作区的详情、旧列表、分页列表及创建／Fork 等会话响应
统一显式返回工作区 Runtime 可写事实；Runtime `ACTIVE` 且工作区 `RUNNING` 时为可写，恢复中或维护态为只读。

范围：仅修改普通 Agent Workspace 会话 DTO 投影，并补定向服务端契约与浏览器回归；不恢复前端全局 Runtime
fallback，不修改 FlowRun 节点源会话只读／detached Fork 可写规则，不修改数据库、迁移、OpenHands、Runtime Provider、
Docker 或远端环境。

完成：普通 Agent Workspace 的详情、旧列表、分页列表及创建／Fork 等复用 `_dict` 的响应现在都显式返回
`write_available`。该字段仅由工作区 Runtime `ACTIVE` 与工作区 `RUNNING` 的共同事实决定；恢复中返回 `false`，
前端继续严格消费逐会话权限，不恢复会误放开 FlowRun 节点源会话的全局 Runtime fallback。定向浏览器回归验证
两个已完成历史会话切换后输入框均可编辑。

验收：Agent 历史会话定向 Playwright（1 passed）；Web TypeScript typecheck、受影响 ESLint、production build；
Python Ruff format/check、`py_compile`；`git diff --check`、Alembic head 与任务状态唯一性均通过。后端定向 pytest
在数据库 fixture 初始化前因本机 Docker socket 缺失而阻断，未进入新增断言且未记为通过。

### FR-486 连续／逐步候选输出 Gate 门禁一致性 — DONE

依赖：FR-467。

目标：连续运行和逐步运行在节点完成后必须使用同一严格的候选输出准入：只有当前
`CandidateOutputSet.status == GATE_PASSED` 时才允许向冻结后继节点写入端口映射。不得因为逐步运行而回退到
未冻结、未经过 Gate 的历史 Artifact。

范围：移除后继输出选择中的逐步专属历史回退，并补充服务层定向回归，覆盖两种运行方式在候选集合缺失或未通过
Gate 时都返回 `ATTEMPT_OUTPUT_NOT_ACCEPTED`。不修改拓扑、端口映射、启动时机、工作台、数据库迁移、OpenHands、
Runtime Provider、Docker 或远端部署。

完成：`_accepted_transition_outputs` 已删除 `allow_legacy_fallback`，现在候选集合缺失或状态不是
`GATE_PASSED` 时统一拒绝；逐步和连续后继入口都直接复用该严格准入。定向回归覆盖两种模式的候选集合缺失、
`GATE_FAILED` 以及通过 Gate 后只使用冻结 Candidate Artifact 的路径。

验收：受影响 Python Ruff format/check、`py_compile`、新增纯服务定向 pytest（5 passed）、Alembic 唯一 head
`0120_agent_conversation_credential_sync`、`git diff --check` 与任务状态唯一性通过。完整目标测试文件在全局
Testcontainers fixture 初始化前因本机 Docker socket 缺失而阻断；未记为通过。未修改数据库、OpenHands、Runtime
Provider、Docker 或远端环境。

### FR-487 逐步／连续记录选择与操作栏一致性 — DONE

依赖：FR-479。

目标：逐步运行记录在左侧栏复用连续运行记录的选中态、Ctrl/Cmd 多选、Shift 范围选择、批量删除确认及
删除后即时隐藏；同时恢复直接启动与连续运行记录的删除操作。画布、右侧详情和三栏布局继续复用既有共享组件，
不改变两种模式的配置范围、启动时机或服务端状态机。

范围：仅修改 FlowRun Web 工作台与定向浏览器回归。逐步记录不新增连续运行专属的拷贝或导出入口；历史父
FlowRun 兼容记录保持可读且不可删除。不得修改 API、数据库、迁移、OpenHands、Runtime Provider、Docker
或远端环境。

完成：逐步记录栏现在复用连续运行的选中卡片、`Ctrl/Cmd` 多选、`Shift` 范围选择与批量删除工具栏；来自
会话返回的记录同样会恢复选中态。接受删除请求后，记录会立即从本地投影隐藏，批量请求仅恢复失败项；历史父
FlowRun 兼容记录继续保持可读但不可删除。直接启动与连续运行记录也恢复相同的删除确认、后台取消与乐观隐藏
交互。画布、右侧详情和三栏尺寸继续沿用既有共享组件，逐步与连续的配置、启动和服务端状态机未改变。

### FR-488 嵌套 Markdown 源码围栏约束 — DONE

依赖：无。

目标：当 Agent 需要在会话中展示 Markdown 源码，且该源码本身包含 fenced code block 时，必须让最外层
`markdown`／`md` 围栏使用比内部围栏更长的分隔符，或使用波浪线分隔符。不得复用同一个三个反引号围栏，
以免内层的闭合围栏提前结束外层源码块，导致其后的 Markdown 被错误渲染为正式会话内容。

范围：仅向 Agent Workspace 和 FlowRun 节点会话共用的原生 OpenHands 系统消息后缀添加 Markdown 围栏生成
约束，并以运行规格构造测试锁定该后缀。不得改写既有消息、让前端 Markdown 渲染器猜测或修复模型原文，
不得修改 OpenHands、数据库、Runtime Provider、Docker 或远端环境。

完成：系统后缀明确要求外层围栏长于任一内层围栏，例如外层使用四个反引号，或改用波浪线；并禁止外层
Markdown 源码块和内部代码块同用三个反引号。新回复因此会在生成时维持完整源码块，历史消息继续按原文的
CommonMark 语义展示。

### FR-489 既有会话认证同步可用性与会话配置层级 — DONE

依赖：`FR-485`。

目标：

- 认证同步相关迁移尚未应用时，普通 Agent Workspace 和 FlowRun 节点会话的认证读取／同步接口必须返回
  不包含内部 SQL 的稳定、可行动错误，不能让前端收到未分类的 500。
- 既有会话的配置弹窗标题改为“会话配置”，以“能力／认证”为顶层导航；能力类别筛选继续作为能力页的
  二级导航。删除标题下的说明，避免两层导航和冗长说明挤占可用空间。
- 不改变 `FR-485` 冻结的同步语义：既有会话仍只在用户手动操作时同步，新会话继续默认注入当前认证。

验收：受影响 Python Ruff format/check、`py_compile`、认证同步 schema guard 定向 pytest、Web TypeScript
typecheck、定向 ESLint、Alembic 唯一 head、`git diff --check` 与任务状态唯一性；无 OpenHands 源码、Docker、
迁移实跑、远端或业务 E2E 操作。

完成：认证读取和手动同步入口会先检查认证同步所需的新增字段与表。缺少该 schema 时，仅将 PostgreSQL
`42703`／`42P01` 或 SQLite 的明确缺列／缺表错误转换为不含内部 SQL 的
`AGENT_CREDENTIAL_SYNC_SCHEMA_OUTDATED`（503）；其他数据库错误仍原样抛出。会话弹窗标题改为“会话配置”，
能力／认证改为顶层标签，能力类别保留为能力页的二级标签，移除标题下说明以释放内容空间。既有会话继续只在
用户手动同步时追加／覆盖认证，新建会话继续默认注入当时全部认证。

### FR-490 逐步／连续工作台选中与初始配置复制一致性 — DONE

依赖：FR-479、FR-487。

目标：逐步运行记录的创建、点击和复制必须与连续运行复用同一记录选择、画布聚焦和右侧详情交互。空记录立即选择
冻结流程的默认起始节点并展示共享配置面板；已有节点记录立即选择当前节点并展示共享 Attempt 详情。逐步记录还应
提供与连续记录同位置、同样式的拷贝入口，但仅复制首节点创建时的人工配置和输入，复制结果仍保持逐步配置／显式
启动语义。

范围：收口 FlowRun Web 工作台的逐步记录选择与操作栏，新增受控的逐步记录拷贝 API 和定向服务／浏览器回归。
不得复制 OpenHands 会话、执行结果、候选输出、门禁评估或上游端口映射产物；不得改变连续的全图配置、逐步的单节点
配置时机、启动门禁、数据库迁移、OpenHands、Runtime Provider、Docker 或远端环境。

完成：逐步记录创建、点击和拷贝后的本地投影均会选择已激活的当前节点；空记录则选择冻结快照的默认入口节点，右栏复用
共享节点配置或 Attempt 详情。逐步运行工具栏采用连续运行记录相同的拷贝、删除、新增顺序与样式；拷贝仅克隆首节点的
提示词配置、人工输入、门禁、上下文和 Agent 预设，并保留显式启动确认，不带入会话、输出、执行结果或端口映射产物。

### FR-494 逐步运行创建起始节点与 Runtime 所有权对齐 — DONE

依赖：FR-490。

目标：逐步记录创建必须与连续记录使用一致的记录操作栏、选中画布和右侧详情交互，并要求用户冻结一个有效的起始节点。
创建不得因嵌套记录错误拥有父 FlowRun 的 Runtime allocation/session 而返回 `RUNTIME_SESSION_OWNER_INVALID`。复制必须只从
源记录冻结的起始节点读取初始人工配置，不能因其他节点恰好先有配置而复制错误节点。

范围：在逐步记录创建 API、运行时初始化、Web 创建弹窗、记录投影和定向服务／浏览器回归内收口。嵌套记录保留自身的
快照、审计、节点图和逻辑工作目录，但物理 Runtime allocation 与 session 由父 FlowRun 复用；不得改变连续全图配置、
逐步显式启动、数据库迁移、OpenHands、Runtime Provider、Docker 或远端 Compose。

完成：创建请求现在必须传递经冻结快照校验的 `start_node_key`，并将其持久化到记录计划和详情投影。新增记录、重新选择
记录及复制记录会优先聚焦该节点并展示共享侧栏；无节点时创建按钮不可用。逐步工具栏取消双列覆写，复用连续记录的同排
拷贝、删除、新增布局。嵌套逐步记录创建改为解析父 FlowRun 的 Runtime owner，并只在顶层 owner 上配置 allocation、
session 和 provision 任务，消除记录 id 与 allocation 所有者不一致。复制只接受名称，并精确查找源记录持久化起始节点
的初始 Attempt；起始节点未配置时返回 `RUN_STATE_INVALID`。

### FR-495 工作区文件树固定目录工具栏层叠修复 — DONE

依赖：FR-338。

目标：工作区文件树滚动时，固定目录行不得遮挡或截获顶部操作栏的指针事件。用户通过“全部展开目录”展开懒加载目录后，
必须仍可点击“全部收起目录”，并让嵌套文件恢复隐藏。

范围：仅调整 Agent Workspace 文件树工具栏和固定目录行的层叠关系，并补充既有产品流的浏览器回归。不得改动文件树
数据、展开状态逻辑、API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

完成：文件树粘性工具栏层级已高于固定目录行的最高层级，因此展开后的固定目录不会覆盖操作栏或截获收起按钮点击。
产品流回归先展开目录并等待懒加载文件可见，再确认收起按钮位于命中点顶层，点击后验证嵌套文件隐藏。

### FR-492 工作区 Markdown Mermaid 预览 — DONE

依赖：FR-406、FR-408、FR-409、FR-411、FR-478。

目标：工作区 Markdown 文件预览中的 Mermaid fenced code block 必须默认渲染为图表，并复用会话中已验证的
图片／文本切换、源码复制、全屏查看、自适应缩放、滚轮缩放、拖动平移、复位及 Esc／遮罩关闭交互。普通代码块、
本地 Markdown 链接、选区添加到会话和大文件轻量文本预览必须保持原有行为。

范围：提取会话与工作区共用的 Mermaid 渲染组件及其样式，在 Agent 工作台 Markdown `pre` 渲染边界分流 Mermaid，
并补充工作区文件预览的定向浏览器回归。不得修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

完成：会话与工作区 Markdown 预览现在共用 Mermaid 图表和代码块组件；工作区的 Mermaid fenced block 默认渲染
为 SVG，并保留图片／文本切换、原始源码复制、全屏自适应缩放、滚轮缩放、左键拖动平移、复位和 Esc／遮罩关闭。
普通代码块、Markdown 相对链接、选区添加到会话和大文件轻量文本预览不改变。

### FR-496 会话侧栏置顶、活动聚合与命中定位 — DONE

依赖：FR-460、FR-491。

目标：会话右键菜单支持置顶，置顶会话显示在侧栏顶部的独立展示区，但继续归属原根工作区或工作区记录；置顶区右键
仅提供取消置顶，取消后立即回到原分组。侧栏还应提供活动入口，按更新时间倒序聚合正在运行和未读的会话；从活动项
返回普通列表时必须展开并定位对应记录。搜索命中会话时既要进入该会话，也要定位其命中事件。

范围：仅修改 Agent 工作台的浏览器本地展示状态、侧栏交互、搜索命中定位与定向浏览器回归。置顶状态以宿主和 Agent
Workspace 为边界保存在 `localStorage`，不写入 API、数据库或 OpenHands，不变更会话的 `work_directory_id`、服务端排序
或 Runtime 归属；不得修改 Runtime Provider、Docker 或远端环境。

完成：普通会话右键可置顶，置顶区只显示置顶会话并在右键提供取消置顶；普通工作区列表仅隐藏该局部展示副本，取消后会话
根据原 `work_directory_id` 回到根工作区或原工作区分组。活动列表仅包含运行中或未读会话，按 `updated_at` 倒序排列；
选择后恢复普通列表、展开需要的分组、滚动并短暂高亮目标记录。搜索继续传入命中 `event_id`，进入会话后滚动并高亮对应
原生事件。

### FR-498 会话直接发送、暂停续答与队列原地编辑 — DONE

依赖：FR-429、FR-435、FR-440。

目标：已创建会话的普通发送无论当前原生会话处于运行、空闲还是暂停，均应同步投影为用户消息并异步提交给 OpenHands；
运行中消息明确标注为正在追加，暂停消息直接以新的 `run=true` 用户输入继续会话，不得要求用户先点击继续或将其误导为
排队。浏览器本地投递意图仍须在正式 HTTP cursor 返回前持久保留，但 WebSocket 到达的同文本文字不得作为确认或删除
依据。用户还应能在队列中原地修改尚未提交的消息，保留同一投递 ID、顺序及全部附件、引用和注释元数据。

范围：仅调整 Agent 工作台的浏览器本地投递投影、队列编辑交互与顶层 Agent 产品流回归。OpenHands 正式 cursor 仍是
成功确认的唯一事实；不修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

完成：所有直接发送先在本地以用户消息投影，随后异步提交；运行中保留“正在追加到当前回复”状态，HTTP 返回正式 cursor
后才移除浏览器本地投递意图。WebSocket 的同文本事件只作为正式历史投影，不能凭文本删除本地意图。暂停会话的新消息同样
直接进入投递路径，借由既有 `run=true` 服务端调用继续原生会话。只有运行中且历史会话未声明 `streaming_callback_ready`
时保留本地队列降级。队列编辑改为原位置 textarea，保存时仅替换内容并保留投递 ID、顺序、附件、引用和注释元数据。

### FR-499 Composer 本地草稿隔离与会话渲染边界 — DONE

依赖：FR-498。

目标：在长会话中输入文字不得让工作台根组件按字符更新并重新协调整段已挂载会话历史。Composer 应自行维护本地文本，
只向上层暴露稳定的内容快照、空／非空边沿和防抖持久化；会话展示应有明确的 memo 边界。

范围：仅调整 Agent 工作台 Composer 的本地草稿状态、会话／草稿恢复与持久化接线，以及 `ConversationSurface` 的渲染
边界。不得在本切片改变历史事件获取策略、历史 DOM 窗口化、定位条数据或定位条的 hover／drag 行为；它们分别留给后续
切片。不得修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

完成：Composer 文本状态收敛在本地组件；工作台根只保留 ref 快照、空／非空状态和操作性替换。草稿按 400ms 防抖持久化，
并在会话切换或卸载时先 flush 旧 scope，避免丢失或错写草稿。`ConversationSurface` 建立 memo 边界，空任务控制数组也
保持稳定引用；未改变历史事件获取、历史 DOM 窗口化或定位条交互。

### FR-500 会话投递契约兼容与工作台连续定位交互 — DONE

依赖：FR-493、FR-497、FR-499。

目标：已冻结 Runtime 若未提供 OpenHands 当前 View `/context` 读取端点，仍须允许会话启动与消息投递；
当前 View Token 继续明确投影为未知，不能将一个用于可选观测的端点变成写入路径的阻断条件。Skill 组合弹出菜单在用户点击
弹窗内其他区域时应关闭，而不要求再次点击触发图标。用户消息定位条应根据指针在整条标尺中的连续位置，以每帧合并的波纹式
刻度反馈显示邻近项，不能再只在单个 tick 的进入／离开时跳变。

范围：仅修改 FlowWeave Runtime 契约兼容校验、Agent Workspace 会话配置菜单与 `ConversationSurface`
定位条的浏览器交互，并补充对应的纯逻辑／前端回归。`/context` 读取仍只服务于用量观测；不得修改消息请求、OpenHands
事件、数据库、Runtime Provider、Docker 或远端环境。

完成：Runtime 合同将 `/context` 明确为可选观测端点；新冻结合同不再要求它，历史合同即使仍列出该路径也会在缺失时继续允许会话启动和消息投递。Skill 组合菜单通过捕获阶段的外部 pointerdown 关闭。消息定位条改为由导航容器统一接收指针位置、按动画帧合并处理，以连续小数刻度计算附近波纹；每帧只测量首两个刻度并更新至多四个相邻刻度，避免长会话按全部消息数执行布局读写。键盘聚焦与点击定位保持原行为。

### FR-501 首次会话认证同步迁移恢复 — DONE

依赖：FR-497。

目标：新 Agent Workspace 或 FlowRun 节点会话首次创建时，认证同步记录必须具有 ORM 与租户隔离要求的
`owner_user_id`。已执行错误 `0120` 迁移的数据库必须以追加迁移修复，且在修复部署前，所有会创建原生
Conversation 的入口都应在创建 Runtime 状态之前返回稳定、可行动的 schema 503，而不能先创建会话后因
缺列返回原始 SQL 500。

范围：新增一条仅修复 `agent_conversation_credential_syncs.owner_user_id` 的 Alembic 迁移，从关联的
Conversation binding 回填现有记录并建立索引；扩展认证同步 schema guard，并在 Agent Workspace 与
FlowRun 两个原生会话创建路径前置调用。补充纯逻辑回归。不得修改 OpenHands、Runtime Provider、
Docker 或远端环境。

完成：`0121_credential_sync_owner` 以追加方式补齐 `owner_user_id`，按 `binding_id` 回填绑定的
所有者后收紧为非空并建立索引。schema guard 同时确认 credential sync 表的 binding 和 owner 列；缺失时
回滚当前事务并返回 `AGENT_CREDENTIAL_SYNC_SCHEMA_OUTDATED`（503）。Agent Workspace、直接 FlowRun
创建与节点 bootstrap 创建均在任何原生 Runtime 创建前执行该检查，因此旧库不会留下已创建但未完成认证同步
的会话。

### FR-502 会话实时投影、草稿隔离与导航稳定性 — DONE

依赖：FR-499、FR-500。

目标：运行中会话在 WebSocket 投影短暂缺帧或静默断开时，必须继续从 OpenHands 正式事件读取恢复更新；
当前用户轮次的有效任务快照不能因某次有界事件投影缺少 `TaskTrackerObservation` 而反复消失。Composer 的防抖和
卸载持久化必须按明确会话 scope 写入，快速切换会话时不得将未发送文本写入另一个会话。用户消息导航条应将整个
历史范围归一化映射到固定轨道，末条消息始终可达；普通点击和双击的空选区不得触发长消息选区序列化。

范围：仅调整 Agent 工作台会话事件／就绪兜底读取、Composer 草稿持久化边界、会话任务摘要、用户消息导航条、
选区引用的浏览器交互，以及对应 Web E2E 回归。不得修改 API、数据库、OpenHands、Runtime Provider、Docker
或远端环境。

验收：Web TypeScript typecheck、受影响文件 ESLint、`git diff --check` 与任务状态唯一性；在本机产品栈可用时
尝试限定 Playwright 回归。不得将测试环境无法提供的服务视为通过。

完成：运行中会话现在会在 WebSocket 投影缺帧或静默断开时，通过事件与 input-readiness 的权威 REST 读取恢复；
当前用户轮次的任务快照按会话和正式 user turn 隔离并保留，不再因有界事件投影暂时缺少
`TaskTrackerObservation` 而反复消失。Composer 草稿、附件和引用按会话 scope 独立持久化，快速切换会话时先写回旧
scope；首条消息 bootstrap 成功后会清理已发送内容，避免发送文本重新出现在输入框。用户消息导航条改为固定轨道，
历史末条用户消息可以定位到视口顶部附近；普通点击和双击的空选区会快速退出，选区引用解析合并到单个动画帧。

验收结果：`pnpm --dir apps/web typecheck`、受影响文件 ESLint、`git diff --check`、任务状态唯一性检查通过；
`e2e/product-flow.spec.ts -g "selected conversation text"`、`e2e/agent-session-cache.spec.ts -g "Agent composer retains"`
均通过。顶层 Agent workspace 长用例已通过本切片涉及的会话创建、发送后 Composer 清理、草稿恢复和消息导航阶段，
后续在既有 `getByLabel('Git')` 断言处因严格匹配命中 3 个元素（其中 1 个隐藏）失败；该失败是测试选择器歧义，
不是本切片会话状态修复失败。
### FR-503 逐步运行导入、拷贝与连续运行前端交互对齐 — DONE

依赖：FR-490、FR-494。

目标：逐步运行在新增、点击记录、起始节点聚焦、右侧栏展示、操作栏以及配置导入／导出／复制上，必须与连续运行保持同一套工作台交互语义；逐步模式只保留逐节点显式启动这一业务差异。逐步记录的配置拷贝应以当时创建首节点的初始配置为事实来源，不复制会话、执行状态、输出或历史 artifact。

范围：补齐逐步运行配置文档的导入和导出 API、URL 输入与 Gate 配置校验、配置拷贝的前端入口和共享下载／剪贴板交互，并补充服务端与工作台回归。不得改变连续运行的执行语义、数据库迁移、OpenHands、Runtime Provider、Docker 或远端环境。

完成：逐步新增弹窗保留与连续运行一致的起始节点选择和导入入口；导入后立即选中首条记录、聚焦其起始节点并打开共享右侧栏；点击逐步记录时按当前节点或冻结起始节点恢复相同选中状态。逐步记录的操作栏提供与连续运行同位置、同样式的拷贝、下载、复制和删除能力。配置导出仅携带首节点启动提示词、Agent 预设、Gate 配置和直接 URL 输入；导入重新校验目标节点字段、生成新的 URL artifact 与 Gate ID，并创建 `WAITING_START_CONFIRMATION` Attempt，不自动调度。记录拷贝复用同一首节点配置投影，保留逐步显式启动语义并排除 Conversation、运行状态、输出、文件 artifact 和旧 artifact ID。

验证：Web `tsc -b`、受影响页面与 API 的 ESLint、受影响 Python `py_compile`、`git diff --check` 通过；服务端定向 pytest 已执行但当前环境缺少 Docker socket，在 fixture 初始化阶段因 `docker.errors.DockerException` 退出，未进入业务断言；新增定向 Playwright 覆盖逐步配置导入后记录、起始节点和右侧栏选中状态。
### FR-505 会话认证增量勾选收敛 — DONE

依赖：FR-489、FR-497。

目标：既有会话的认证配置仅支持增量同步。已选择认证不得在页面中取消勾选；用户只能将此前未选择的认证勾选后同步。移除与该交互不一致的撤销说明。

范围：仅修改 Agent Workspace 会话配置的认证页前端状态与可访问性提示；不改变认证同步 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

完成：认证页删除“取消选择／删除／切换不会撤销变量”的错误提示。已选择认证显示为锁定的禁用项，并在状态更新函数中保持单向选择不变量；未选择认证仍可勾选，勾选后即锁定，最终同步请求只会保留并追加认证 ID。

验收：Web TypeScript typecheck、受影响文件 ESLint、`git diff --check` 与任务状态唯一性检查通过；无迁移、无 OpenHands 或远端操作。

### FR-506 会话后台刷新滚动稳定性 — DONE

依赖：FR-502。

目标：运行中 Agent 会话按固定间隔从 OpenHands 正式事件读取进行恢复对账时，未改变可见会话内容的后台响应不得重复重置 transcript 到底部，避免“正在思考”状态行及浏览器滚动条在刷新瞬间可见晃动；新增工作过程、正式消息或流式文本仍须保持最新内容锚点。

范围：仅修改 Web `ConversationSurface` 的自动对齐触发条件，并补充既有 Agent 会话滚动 E2E 回归。不得修改事件读取间隔、API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

完成：自动对齐不再依赖定时对账产生的新事件数组引用，而使用过滤后可见事件的稳定 identity 序列；新事件仍会立即对齐，原地增长的原生行继续由 `ResizeObserver` 对齐。定向浏览器回归让同一事件在每次对账携带仅后端可见的变更字段，并拦截 transcript `scrollTop` 写入，确认该刷新不产生新的滚动写入，同时保留工作过程追加、正式回复与历史分页的原有锚点验证。

验收：Web TypeScript typecheck、受影响文件 ESLint、`e2e/agent-session-cache.spec.ts` 中“Agent transcript keeps scroll ownership through streamed output and historical paging”定向 Playwright（1 passed）、`git diff --check` 与任务状态唯一性检查通过；无迁移、无 OpenHands 或远端操作。

### FR-507 会话前台恢复终态即时同步 — DONE

依赖：FR-482、FR-506。

目标：用户发送消息后离开浏览器，若 OpenHands 在页面后台期间完成该轮，重新切回页面必须自动显示正式最终结果并解除“正在同步上一轮结束状态”，不得要求手动刷新。

范围：仅修改共享 Agent 会话工作台的浏览器前台恢复逻辑并补充定向 E2E；不修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。

完成：监听 `visibilitychange` 与窗口 `focus`，在页面可见时通过 animation frame 合并同一轮连续恢复信号；立即从无 cursor 的最新 OpenHands 事件窗口对账，并刷新会话列表、input readiness 与 confirmation 投影。恢复信号只消费一次，不会因当前 binding 或依赖对象更新而重复触发，也不会把旧会话回调写入新会话。

验收：Web TypeScript typecheck、受影响文件 ESLint、`git diff --check` 与任务状态唯一性通过。新增 Playwright 回归覆盖后台期间完成、返回前台后 1.5 秒内显示正式结果并恢复发送；当前执行环境缺少 Chrome，已有 Chromium 又缺少 `libglib-2.0.so.0`，浏览器进程未启动，故不将该 E2E 记为通过。

### FR-504 OpenHands 当前 View 事件数精确投影 — DONE

依赖：FR-493、FR-500。

目标：会话底栏的事件进度必须来自 OpenHands 当前活动 View 的正式事件数，而不是 FlowWeave 已加载的完整
EventLog 历史。原生压缩完成后，事件数应与压缩后的 `state.view.events` 一致，不得继续出现
“事件 1,502 / 1,000”这类把可回读历史误认为当前压缩窗口的展示。

范围：在用户授权的 OpenHands `1.47.0` fork 中，将
`GET /api/conversations/{conversation_id}/context` 扩展为从同一次 state 锁快照返回
`total_tokens + event_count`；固定 fork commit
`5efe25b00698d39bc615b9dbe759c793e0617a13`、不可变源码归档和 provenance。FlowWeave Runtime
新增 `view_event_count` 投影，Web 底栏只使用该字段。既有 generation 若只有旧
`total_tokens` 字段，Token 继续精确展示，事件数显示“待 Runtime 更新”；不得回退
`displayedEvents.length`。不升级四个 OpenHands 包版本，不新增数据库迁移，不部署或操作远端环境。

完成：OpenHands Event Service 在一次 `with state` 临界区内复制当前 `state.view.events` 并取得 Agent
LLM，随后基于同一快照计算 Token 和事件数量；路由返回非负 `event_count`。FlowWeave 对新字段执行严格
非负整数校验，缺失字段仅作为旧 Runtime 兼容未知态；工作台移除完整已加载历史数量，正式值、读取中、
暂不可用、待 Runtime 更新和待会话创建分别呈现。源码锁、构建身份和归档 SHA-256 已统一更新，四包版本
保持 `1.47.0`。

### FR-497 会话配置组合收拢与认证同步异常兼容 — DONE

依赖：FR-489。

目标：Skill 组合不能继续占用能力配置弹窗中的独立横向区域；它应在能力工具栏中以紧凑的可访问菜单提供同样的整组选择，
并在切换能力类别时自动收起。既有会话的认证读取／同步仍须将数据库驱动包装的 PostgreSQL 缺列／缺表错误稳定映射为
`AGENT_CREDENTIAL_SYNC_SCHEMA_OUTDATED`，而不是返回通用“请求处理失败”。侧栏入口继续统一命名为“会话配置”。

范围：仅调整 Agent Workspace 会话配置弹窗、侧栏文案和认证同步 schema guard，并补充其纯逻辑回归。不得修改迁移、
OpenHands、Runtime Provider、Docker 或远端环境；既有会话仍仅在用户点击“同步认证”时追加或覆盖认证，新会话继续默认
注入当前认证。

完成：Skill 组合已收拢到能力工具栏的图标菜单，列表保留组合名称、有效能力数量和整组选择状态，不再压缩能力类别和搜索
区域。既有会话配置弹窗依据是否显示“能力／认证”顶层标签使用六行网格；新会话保持五行网格，列表和底部操作栏不会错位。
认证 schema guard 现在处理 `DBAPIError`，读取原始驱动异常的 `sqlstate`／`pgcode` 及明确的缺失对象信息；只将 `42703`、
`42P01` 与 SQLite/PostgreSQL 的明确缺列／缺表文本转换为稳定 503，其他数据库错误继续原样抛出。新增回归覆盖被
`InternalError` 包装的 PostgreSQL `42P01`。

### FR-491 终态补读超时的误导提示移除 — DONE

依赖：FR-482。

目标：终态补读窗口只是浏览器本地的有界同步保护，不得把“尚未从当前投影读到正式终态”展示成会话没有正式结果的
页面级错误；否则正式回复已到达或稍后到达时，横幅会与用户可见内容矛盾。

范围：仅修改共享 `AgentSessionWorkbench` 的超时投影和两个既有浏览器回归。超时后继续解除同步锁、恢复输入、
停止补读，并将未发出的队列项标记为结果不确定；不改写 OpenHands 事件，不自动发送队列项，不修改 API、数据库、
Runtime Provider、Docker 或远端环境。

完成：补读窗口到期后不再写入 `operationError`，因此不会显示“OpenHands 已结束，本轮未返回正式结果”的页面横幅。
未发出的队列项继续保持 `ambiguous`，其说明只陈述未自动发送与需要用户刷新确认，不再对当前轮次作缺少正式结果的
推断。

### FR-493 OpenHands 当前 View Token 精确投影 — DONE

依赖：FR-450。

目标：会话用量中的当前 View Token 必须来自 OpenHands 按当前活动 View 和 Agent LLM 使用 condenser 同一
计数函数计算的正式值，不得继续把最后一次 LLM 请求的 `per_turn_token` 当成当前 View 总量，也不得在
FlowWeave 本地累加后猜测压缩边界。

范围：固定用户授权的 OpenHands `1.47.0` fork commit
`0eee8da762ce1319521b285102094b8b7b47c9de`、不可变源码归档及 provenance；将
`GET /api/conversations/{conversation_id}/context` 纳入当前 Runtime 合同并把响应
`total_tokens` 投影为既有 `used_tokens`。历史无此端点的 Runtime 只返回当前用量未知，不回退
`per_turn_token`。不升级 OpenHands 包版本，不新增数据库迁移或前端字段，不部署或操作远端环境。

完成：FlowWeave Runtime 合同、源码锁、provenance、动态 Environment Runtime 构建身份和兼容性投影统一固定
到 fork commit；会话上下文单独读取 OpenHands 当前 View 的精确 `total_tokens`，仅在历史 Runtime 缺少端点时
返回未知。State batch 不再把最后一次请求的 `per_turn_token` 伪装成当前 View，用量端点的非法类型、负数或缺失
字段均以 `RUNTIME_USAGE_PROTOCOL_DRIFT` 拒绝。

### FR-482 终态事件缺失的会话同步有界收敛 — DONE

依赖：FR-456、FR-481。

目标：OpenHands readiness 已确认 `idle`、`completed`、`stopped`、`finished`、`error` 或 `stuck`，但正式事件树仍只包含未完成 user turn 时，工作台允许短暂补读，不得无界保持“正在同步会话结束”并禁用输入。每个 `[conversation_id, user_event_id]` 在本页只允许一个有界窗口；真正的 assistant、ERROR 或 Finish 事件、新一轮或切换会话必须取消该窗口。

范围：仅修改共享 `AgentSessionWorkbench` 的前端投影和浏览器回归。超时后不构造 assistant／ERROR／Finish 事件，不修改 OpenHands、数据库、API、Runtime Provider、Docker 或 FlowRun 调度；同会话尚未提交的队列项必须显式标记为结果不确定，绝不自动发送。

完成：工作台以 `[binding_id, unfinished_user_event_id]` 唯一标识 8 秒补读窗口。窗口存在时所有运行标识、输入和主按钮保持同一同步锁；真正正式终态、新一轮或切换会话会清理窗口。窗口到期后只解除本地 UI 桥接、停止持续补读，不伪造事件；FR-491 进一步禁止将该本地兜底判断显示为页面错误。该会话尚未提交的队列项转为 `ambiguous`，自动分发还必须先完成当前正式事件页读取，避免刷新时在同步状态建立前抢先投递。

### FR-506 会话上下文 512k 默认压缩阈值 — DONE

依赖：FR-446、FR-450、FR-473、FR-493、FR-504。

目标：将新建 Agent Workspace、FlowNode 会话及新 Fork 冻结给 OpenHands `LLMSummarizingCondenser` 的默认 Token 压缩阈值从 `256,000` 提高到 `512,000`，减少长编码会话过早压缩。工作台在 Runtime 未返回正式冻结值时使用相同默认值；已有会话继续以其持久化的 `condenser_max_tokens` 为准，不在线改写。

范围：仅修改 FlowWeave 的共享 Runtime condenser 默认值、Web 缺省展示值及对应回归；事件阈值继续为 `1,000`，模型物理窗口继续由供应商目录提供，OpenHands 源码、数据库、Runtime Provider 与既有 Conversation 状态不变。

完成：共享 Runtime 默认 `max_tokens`、Agent Workspace 异常恢复 Fork／普通 Fork、FlowNode Fork 与 Web 缺省展示统一为 `512,000`。FlowNode 发送前边界回归覆盖 `511,999` 不触发、`512,000` 触发；Runtime Agent spec 与普通 Fork 回归锁定新值。已有会话仍读取 OpenHands 持久化的正式 `condenser_max_tokens`，因此不会被在线改写；事件阈值和模型物理窗口未变。

验收：受影响 Python `py_compile`、Ruff check／format、隔离后的 Web TypeScript typecheck、`git diff --check` 与任务状态唯一性通过。数据库型定向 pytest 已收集 5 项，但 session 级 Testcontainers PostgreSQL fixture 因本机 Docker socket 缺失在断言前阻断，未记为通过。当前同一 Web 文件另有并行中的会话事件隔离修改且尚未完成，全工作树 TypeScript build 被其遗留的 `setLiveEvents` 引用阻断；以 HEAD 加本切片单行阈值改动的隔离副本 typecheck 已通过。未修改 OpenHands、数据库、Runtime Provider 或远端环境。

### FR-509 Agent 会话标题上游退避与有界重试 — DONE

依赖：无（生产供应商 429／超时恢复的最小用户可见切片）。

目标：标题元数据不得与新会话的首个 Agent 请求争抢紧张的供应商预算。API-key 与 OAuth 标题路径的 429、5xx、传输错误和超时必须由既有 durable task 进行有界重试；若供应商返回 `Retry-After`，优先遵守该值但限制在安全上限。重试期间会话保持可用且标题维持 `PENDING`；只有任务重试耗尽后才保留本地首句 fallback。不得为标题静默切换供应商／模型，不记录消息、凭据或端点，也不得修改 OpenHands。

完成：新标题任务延后五秒，避免与首个 Agent turn 同时抢占同一供应商请求额度。标题 handler 将 429、5xx、超时和传输错误转为脱敏的 retry 信号；Worker 将该信号携带的 `Retry-After` 秒数限制在 1–300 秒后重排既有 task，其他任务仍使用原有指数退避。第三次失败后才以 CAS 写入 `FALLBACK`，手动重命名和会话删除均不会被迟到任务覆盖；无论成功、不可恢复失败还是重试耗尽，首条消息临时载荷都会被清除。未引入迁移、远端发布、OpenHands、Runtime Provider 或供应商配置改写。

验收：受影响 Python Ruff format/check 与 `py_compile` 通过；无容器 Retry-After／429 纯逻辑断言通过；`test_agent_workspaces.py` 的四项数据库型标题回归已收集，但 session 级 Testcontainers PostgreSQL fixture 因本机 Docker socket 缺失在断言前阻断，未记为通过。`git diff --check` 与任务状态唯一性通过。

### FR-510 会话首屏 Runtime hydration 读取收敛 — DONE

依赖：FR-456、FR-507。

目标：首次选择既有 Agent Workspace 或 FlowNode 会话时，浏览器应优先使用已有的正式 hydration 接口，一次取得 OpenHands 事件、上下文和输入 readiness，避免首屏并发的三条 Runtime 读取耗尽受限读取槽。hydration 失败后必须恢复既有独立读取；运行中的事件增量同步、历史分页、前台恢复和确认读取语义保持不变。

范围：仅修改共享 `AgentSessionWorkbench` 前端查询投影和浏览器回归。不修改 OpenHands、数据库、API、Runtime Provider、Docker、供应商配置或远端环境。

完成：首次选择会话先调用正式 hydration，并在该请求成功时把同一快照的 events、context 和 readiness 写入既有 React Query 缓存；三个独立查询在 hydration 未完成时保持禁用，因此不会与 hydration 并发占用 Runtime 读取槽。hydration 返回后，这些缓存以短暂 freshness 供首屏使用，运行中 readiness 轮询、事件协调器、前台补读和历史分页仍走原有路径。hydration 不可用或失败并耗尽重试时，独立 events／readiness／context 查询会恢复；confirmation 不属于 hydration，改为在 hydration 已结算后才读取，避免首屏再并发抢占读取槽。

验收：Web TypeScript typecheck、受影响文件 ESLint、两条定向 Playwright 回归（2 passed）、`git diff --check` 与任务状态唯一性通过。浏览器回归分别验证正常首屏只读取 hydration、没有任何独立 Runtime snapshot 请求，以及 hydration 返回 404 时安全恢复三条既有独立读取。未修改 OpenHands、数据库、API、Runtime Provider、Docker、供应商配置或远端环境。

### FR-511 控制面数据库连接预算与读取容量 — DONE

依赖：FR-456、FR-510。

目标：为 API、stream-api、Worker 和不持有数据库连接的 Runtime Provider 明确 PostgreSQL 稳态连接预算。编排必须保留固定零 overflow，并使 API 的交互 Runtime 读取容量从生产现有的每进程 2 条受控提高至 3 条，而总连接上限必须为迁移和数据库保留足够余量；不得仅单独调大 `BLOCKING_POOL_SIZE`。

范围：仅修改本地 Compose 的控制面容量配置及其静态预算校验。不连接数据库、不修改远端 Compose／环境、不开启生产发布或重启，也不修改 OpenHands、Runtime Provider 的业务实现或供应商配置。

完成：Compose 将 API／stream-api／Worker 的池尺寸改为显式环境变量，默认稳态预算为 API `4 × (4 async + 3 interactive + 1 history + 1 control) = 36`、stream-api `4 × (2 + 1 + 1 + 1) = 20`、Worker `4 + 4 + 1 + 1 = 10`，总计 66 条。`POSTGRES_CONNECTION_LIMIT=100` 与 `DATABASE_CONNECTION_RESERVE=20` 作为同一渲染配置的硬性预算；API 交互读取容量为每进程 3 条、总计 12 条。新增静态校验，拒绝 overflow、超过预算、预算不一致和向 Runtime Provider 注入 `DATABASE_URL`。

验收：受影响 Python Ruff format/check、`py_compile`、无容器容量断言、由 `.env.example` 渲染的 Compose JSON 容量校验、`git diff --check` 与任务状态唯一性通过。pytest 目标文件仍在 session 级 Testcontainers PostgreSQL fixture 初始化时被本机 Docker socket 缺失阻断，未计为通过。未连接数据库、未修改远端 Compose／环境、未发布或重启任何服务。
### FR-513 模型服务连接测试可行动错误 — DONE

依赖：无（模型服务配置的最小用户可见诊断切片）。

目标：模型服务“测试连接”不得将上游可识别的订阅到期、余额／额度耗尽、认证拒绝、限流、地址错误、连接超时和上游暂不可用统一显示为“执行服务暂时不可用”。不得向浏览器回显上游错误正文、账号、端点或密钥。

完成：模型列表探测按 HTTP 状态和有限的本地语义标记分类为稳定错误码；订阅／计划到期与余额或额度耗尽统一提示用户续费或更换仍有额度的 API Key。错误正文仅在服务端内存中用于分类，响应和页面均使用固定中文说明；其它模型调用路径与 Runtime 不变。

验收：模型列表探测的无容器 MockTransport 回归覆盖订阅到期、认证拒绝和连接超时，确认上游账号文本不会进入错误消息；受影响 Python `py_compile`、Ruff check／format、Web TypeScript typecheck、受影响 ESLint、`git diff --check` 与任务状态唯一性通过。无迁移、OpenHands、Runtime Provider 或远端部署变更。

### FR-526 512k 上下文窗口与 80% 原生压缩阈值 — DONE

依赖：FR-518、FR-524。

目标：发送框 Token 指标必须显示产品定义的 `512,000` 上下文窗口，不能再把给 OpenHands 留摘要余量的原生压缩触发值显示为窗口上限。新建 Agent Workspace／FlowNode 会话及其 Fork 必须在窗口使用量达到 `80%`，即 `409,600` Token 时触发既有 OpenHands 原生压缩；不得通过浏览器累计 Token 或事件伪造该决策。

完成：共享 Runtime 配置将产品窗口与压缩比例显式定义为 `512,000 × 0.8`，新建和 Fork 复用现有 spec 路径冻结 `LLMSummarizingCondenser.max_tokens=409,600`。发送框固定显示 `512,000`，悬停说明区分当前正式 View 用量、产品窗口以及 `80%（409,600 Token）` 的自动压缩触发点；模型供应商的物理窗口及 Runtime 返回的原生触发值不再被误作界面上限。既有 Conversation 保持已冻结的原生压缩配置，不在线改写。

验收：受影响 Python `py_compile`、Ruff check（排除同文件未改动的既有 E501 文案）与 Web TypeScript typecheck／ESLint 通过，`git diff --check` 通过。三条定向 Python 回归在断言前被本机缺失 Docker socket 的全局 Testcontainers PostgreSQL fixture 阻断；产品流 Playwright 已启动本地 Web，但在本切片 Token 断言前被既有“模型服务暂时不可用”断言阻断，未记为通过。无迁移、OpenHands 源码、Runtime Provider 或远端部署变更。

### FR-528 Runtime 基线 Chromium 与 OpenHands 浏览器工具 — DONE

依赖：无（用户要求 Agent Workspace 与新发布 FlowRun Environment 默认具备浏览器能力）。

目标：固定 `flowweave-openhands-runtime` 必须安装 Chromium，并以 OpenHands 正式 `browser_tool_set` 作为所有新建 Agent 会话的固定工具；终端环境发布 UI、API 省略字段和应用服务默认均选择受治理的 `browser` Runtime capability，显式空数组仍可请求最小镜像。不可修改已发布 Environment Version，不得直接进入 Runtime 容器安装软件，也不得将浏览器控制改为平台私有协议。

完成：固定 Runtime Dockerfile 已安装 Chromium、设置 OpenHands/Playwright 的标准可执行文件环境变量，并在镜像构建期检查 Chromium 与 `BrowserToolSet` 可发现性。FlowWeave 固定工具集合已加入 `browser_tool_set`；终端环境发布表单与服务端省略值默认选择 `browser`，新增版本仍通过 OpenHands 正式 `INSTALL_CAPABILITIES=browser` 构建，用户可显式取消为 minimal。新增 schema 与 Web 回归覆盖默认选择。已从提交 `661941939fa6890b6f6b6ed5164f14a4ab381bff` 在已授权受管服务器构建 linux/amd64 固定 Runtime、平台与 Web 镜像；Chromium、OpenHands contract 和 `browser_tool_set` 探针通过，迁移完成后受影响控制面服务已受控 recreate 并通过 health/ready 与 Agent 前台路由检查。

验收：Python `py_compile`、Ruff format/check、Web TypeScript typecheck、受影响 Web ESLint 与 `git diff --check` 通过；`test_runtime_capabilities.py` 11 passed。`test_fixed_runtime_tools.py` 在断言前被本机 Docker/Testcontainers 初始化阻断，未记为通过；远端提交绑定镜像构建、linux/amd64 inspect、Runtime contract、Chromium／`BrowserToolSet` probe、migration、Runtime Provider/API/Worker/stream-api/Web recreate 与 health/ready、`/flowweave/`、`/flowweave/agent` 验证通过。已发布 Environment Version 与既有 FlowRun Snapshot 保持不可变；新建或正式 replacement 的 Agent Workspace、以及从新 browser-capable Environment Version 创建的 FlowRun 才会使用新基线。


## 7. 恢复工作检查表

每次开始新切片必须依次检查：

1. 完整读取 `docs/flowrun-openhands-runtime-design.md` 和本文。
2. 检查 `git status --short --branch`、未提交 diff 和当前 Alembic heads。
3. 检查本文是否只有一个 `CURRENT`，以及其依赖是否全部 `DONE`。
4. 读取当前切片涉及的 FlowWeave 源码、迁移和测试。
5. 只在该切片需要时，读取固定 OpenHands commit 源码或运行最小镜像探针。
6. 完成实现、基础语法检查、`git diff --check` 和本文状态更新。
7. 复核并提交当前切片的代码和文档；确认提交成功后停止，不自动开始下一切片。

## 8. 验证日志

| 日期 | 切片 | 验证 | 结果 |
| 2026-09-24 | FIX-02 | Python 编译、Ruff check/format、Web TypeScript typecheck、受影响 ESLint、静态不变量与 `git diff --check`；后端定向 pytest 与浏览器回归尝试 | PASS（静态）：列表 API 继续只读数据库；独立活动接口经 history Runtime-read lane 单次查询原生 running IDs，失败或慢响应不阻塞列表首屏，前端按 4 秒独立刷新并在短暂失败时保留最近可信快照。后端 pytest 被本机 Docker socket 缺失阻断；Playwright 被本机 Chromium 缺少 `libglib-2.0.so.0` 阻断，均未进入断言。 |
| 2026-09-25 | FIX-03 | 受影响 Python Ruff format/check、`py_compile`；Web TypeScript typecheck、受影响 ESLint、`git diff --check`；目标后端 pytest 与 Agent 工作台 Playwright 尝试 | PASS（静态）：活动快照通过正式 OpenHands `search?status=` 与运行中会话的正式事件窗口只读投影红色异常标记；未读继续是 binding 服务端字段，红色终态仅覆盖其视觉点，运行中异常仍可同时显示蓝点。后端 pytest 在 fixture 创建前被本机缺失 Docker socket 阻断；浏览器回归因本机 Vite 测试服务未启动而在 `page.goto` 前失败，均未记为通过。未修改 OpenHands Conversation、Runtime Provider、数据库、Docker 或远端环境。 |
| 2026-09-25 | FIX-04 | Web TypeScript typecheck、受影响 ESLint、`git diff --check` 与侧栏 E2E 断言更新 | PASS（静态）：运行中的“无可确认进展”红色感叹号具有心跳效果；`error`／`stuck` 的终态感叹号始终静态，减少动画偏好会停用心跳。未改变监测阈值、读取、未读投影或会话控制。 |
| 2026-09-25 | FIX-05 | Web TypeScript typecheck、受影响 ESLint、侧栏定向 Playwright（1 passed）、`git diff --check` 与任务状态唯一性 | PASS：红色异常提示现在只在 binding 为未读时出现，并与蓝色未读点同位互斥；运行中异常为心跳样式，终态异常为静态。浏览器回归确认进入运行中与终态异常会话都复用既有 `markConversationRead` 写回并消除红色标记；未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-25 | FIX-06 | Python Ruff format/check、`py_compile`、Alembic 单头、Web TypeScript typecheck、受影响 ESLint、定向侧栏 Playwright（1 passed）、`git diff --check`；两类后端数据库回归尝试 | PASS（静态／浏览器）：`MANUAL` 未读始终显示蓝点，显式手动动作会覆盖既有 `SYSTEM` 异常来源；`SYSTEM` 未读异常仍显示同位红标，悬停删除按钮时红标隐藏。两类宿主 DTO/API 和迁移均已覆盖；定向后端 pytest 在 fixture 创建前被本机 Docker socket 缺失阻断，未进入断言。未改变 OpenHands、Runtime、会话控制或异常投影的只读性质。 |
| 2026-09-25 | FIX-07 | Web TypeScript typecheck、受影响 ESLint、`git diff --check`、定向 Agent 工作台 Playwright 运行至后续既有终态等待 | PASS（静态／目标断言）：会话内 `possibly_stuck` 状态行显示红色心跳感叹号；随后的空响应恢复状态不显示该图标。定向大场景在新断言之后、既有的“模型服务暂时不可用”终态等待处超时，未将此无关失败记为通过。未改变 OpenHands、Runtime、未读或会话控制。 |
| 2026-09-24 | FR-524 | 两类应用服务无数据库直接回归、OpenHands condense adapter pytest（1 passed）、Web TypeScript typecheck、受影响 ESLint、OpenAPI 新路由合同、Python Ruff/格式/编译、`git diff --check`；定向 Agent 工作台 Playwright 尝试 | PASS（静态／定向）：两类会话宿主恢复手动原生压缩控制路由；浏览器 `/condense` 选择不进入消息发送/队列或产生乐观用户气泡，正式压缩事件沿现有活动样式显示。完整 pytest 被全局 Testcontainers 的 Docker socket 缺失阻断；Playwright 因配置要求的系统 Chrome 不存在而未启动，项目内 Chromium 下载受环境限制未完成，均未伪记为通过。 |
| 2026-09-24 | FR-527 | FlowWeave `baseline` 两个源码提交的受影响 OpenHands Router/EventService 定向 pytest（211 passed）、Ruff format/check、`py_compile`；FlowWeave 当前 View context adapter 定向 pytest（16 passed）、Ruff/`py_compile`；不可变归档 SHA-256、source lock/provenance 及解包后路由／模型／EventService 契约核对、`git diff --check` 与任务状态唯一性 | PASS（源码／定向）：`baseline` 的 `7c432d8188ffe026ed15598683aba05bd72881f3` 基于 upstream anchor `e21d77673b738f056676044600c4ad81c5a575c8`，并正式提供当前活动 View 的 `total_tokens` 与 `event_count`。FlowWeave 归档 SHA-256 为 `8a1ad5a755bd8589861e02f763cb5642bac2693b5219adabaf7eb7e351bd7455`；source lock、镜像 Build Git identity、domain identity 与 contract probe 一致。完整 FlowWeave architecture pytest 仍在全局 Testcontainers fixture 初始化时因本机 Docker socket 缺失阻断；实际镜像 contract probe 与部署后 generation 切换尚未执行，未记为通过。 |
| 2026-09-24 | FR-525 | 受影响 Python `py_compile`、Ruff format/check、`git diff --check`；Agent Workspace replacement 数据库回归已加入并尝试 | PASS（静态／受限数据库）：新增端点仅经 Agent Workspace 控制面 fence 活跃 generation，复用既有 `PROVISION_AGENT_WORKSPACE_RUNTIME` 任务与 Provider 生命周期，不调用 OpenHands 私有 reprovision 或 Docker。目标 pytest 在 collection 前被本机缺失 Docker socket 的全局 Testcontainers fixture 阻断，未进入断言；远端部署后必须以用户授权的目标 Workspace 读取 replacement 状态并重新读取 `/context`。 |
| 2026-09-24 | FR-523 | 受影响 Python Ruff/`py_compile`、read lane 配置等待定向回归、Compose PostgreSQL 容量校验、`git diff --check` 与任务状态唯一性 | PASS（本地静态／纯并发）：新回归证明配置的 0.4 秒读取预算不会被旧的 250ms 硬上限截断；容量脚本确认默认稳态占用 70/100，保留 20 条 PostgreSQL 连接余量。完整 pytest 被全局 Testcontainers fixture 的本机 Docker socket 缺失阻断，未进入断言；部署后还须确认多个会话 hydration 不再出现 `RUNTIME_READ_SATURATED`。 |
| 2026-09-24 | FR-521 | 新 upstream baseline、四包 metadata、不可变 archive SHA-256、source lock/provenance、`uv lock --check`；本地 1.49.5 source install 的 `contract_check.py`；受影响 Python Ruff/`py_compile`、Fork adapter 定向 pytest、`git diff --check` 与任务状态唯一性 | PASS（本地来源／静态）：baseline 为 `e21d77673b738f056676044600c4ad81c5a575c8`，archive SHA-256 为 `994adb7195aa6a6e4aaa50a2593e973a91877a970a544630fb993896d117292b`，四包均为 `1.49.5`。移除了不属于上游 API 的 Fork `condenser` 字段和 source overlay，Fork 由最新 OpenHands 原生复制 source Conversation 配置；已验证正式 runtime route、OAuth、Plugin containment、event stream、Secret 和 capability contract。Docker 镜像构建及远端最终门禁尚待已提交源码的部署切片执行。 |
| 2026-09-24 | FR-520 | 隔离 baseline ACP adapter `py_compile`、Ruff 与 whitespace；新不可变归档 SHA-256／布局、source lock/provenance 身份与 1.47.0 元数据核对；受影响 FlowWeave `py_compile`、Ruff format/check、Runtime contract pytest（11 passed）、`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：`f427c83545c78321219f45a355b34343cf6d8218` 在 merged baseline 上仅移除 1.47 固定 ACP schema 不提供的 `AcpMcpServer` 类型分支；HTTP、SSE 与 stdio ACP MCP transport 不变。归档 SHA-256 为 `af018ee81c38f2eafe44bc6c3a025ae0b2bdda32fd4ee3a2990c2e93a9097c9b`，四包仍均为 `1.47.0`，lockfile 和基础 image tag 未变。架构 pytest 被本机 Docker socket 缺失的全局 Testcontainers fixture 阻断，未进入断言且未记为通过；真实 image contract probe 留待远端 commit-bound build。无 `CURRENT`。 |
| 2026-09-24 | FR-519 | 受影响 Python `py_compile`、Ruff format/check、共享常量直接断言、OpenHands 原生压缩投影定向 pytest（5 passed）、`git diff --check` 与任务状态唯一性；Agent／FlowNode 创建与 Fork 数据库回归保留为定向目标 | PASS（静态／定向）：移除 Agent Workspace 私有 `10,000` 事件阈值，所有新建、Fork 和恢复 spec 都从共享 `CONDENSER_MAX_EVENTS=500` 读取；新值只在创建时冻结，既有 Conversation 不被在线改写。数据库回归仍需 Docker/Testcontainers，当前主机无 Docker socket，未在本切片启动。未修改 OpenHands、数据库、Runtime Provider、Docker 或远端环境。 |
| 2026-09-24 | FR-518 | 固定 OpenHands 1.47 condenser 行为取证；受影响 Python `py_compile`、Ruff format/check；原生错误投影定向 pytest（5 passed）；Web TypeScript typecheck、受影响 ESLint、`git diff --check` 与任务状态唯一性；Agent／FlowNode 数据库回归尝试 | PASS（静态／定向）：新建会话和新 Fork 的原生 `max_tokens` 冻结为 384,000，保留既有会话已持久化阈值；正式 `NoCondensationAvailableException` 仅投影 `no_eligible_events`、`insufficient_progress`、`summary_model_failed` 或 `unknown`，且不回传原始摘要器详情、私有 URL 或凭据。会话工作过程以可展开“上下文压缩未完成，本轮已停止”显示该终态，不伪装为模型重连。数据库回归在 fixture 初始化时因本机 Docker socket 不可用而阻断，未进入断言且未记为通过。未修改 OpenHands、数据库、Runtime Provider、Docker 或远端环境。 |
| 2026-09-24 | FR-517 | baseline 源码路由／capability 静态取证；受影响 Python `py_compile`、Ruff format/check；Conversation Runtime 合同定向 pytest（11 passed）；OpenHands adapter 定向 pytest（10 passed）；`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：合同要求 `conversation_runtime_routes_v1` 及两条正式 Conversation Runtime HTTP 路由；缺失 capability 会在启动合同校验中失败。适配器按 generation-specific ServerInfo 发现能力，正式状态非 `available` 时只锁定写入，既有事件／历史读取不改；`available` 继续读取原生 execution state。源码取证确认 baseline 提供 GET runtime、POST reprovision 与 capability。未构建镜像、未运行 image contract probe、未生成新 image digest、未部署；未调用上游 reprovision，未引入 per-conversation Docker 生命周期。无 `CURRENT`，等待下一独立切片定义。 |
| 2026-09-24 | FIX-01 | 受影响 Python `py_compile`、Ruff format/check、列表 Runtime 调用静态断言、`git diff --check` 与任务状态唯一性；两组数据库定向 pytest 尝试；定向 Pyright | PASS（静态／隔离）：Agent Workspace 与 FlowRun 节点会话列表不再调用 `get_runtime`，列表状态明确为 `unknown`，当前选中会话仍走既有隔离读取路径。分页、排序、未读和写入权限的现有数据库回归已纳入目标；pytest 在 collection 前因本机 Docker socket 缺失、Testcontainers PostgreSQL 无法创建而阻断，未记为通过。Pyright 报告的 48 项均位于本切片未修改的既有未知类型与可能未绑定变量位置，未新增本切片诊断；Ruff 与编译通过。未修改 OpenHands、数据库、Runtime Provider、Docker 或远端环境。 |
| 2026-09-24 | FR-516 | `baseline` merge parent/版本元数据核对；本地不可变归档 SHA-256、source lock/provenance 一致性与包清单核对；受影响 Python `py_compile`、Ruff format/check；无数据库 fixture 的来源架构断言；`git diff --check` | PASS（静态／来源冻结）：固定 FlowWeave 输入为 `a5ae33a9477f657d7d32cb348190c77a326f25e7`，其 direct upstream merge parent 为 `5b36cacccc2bbe6f8fbce9e1d3ff4b0a3dcddadb`，归档 SHA-256 为 `fb98f3e408236817df3b20dc7a012101ebc7cd3b0813554de4c5a57fb6ed2d8b`；归档内四个受治理包均声明 `1.47.0`。Docker Runtime 构建输入、provenance、contract expected identity、共享身份与静态架构断言一致。目标 pytest 被全局 Testcontainers PostgreSQL fixture 在本机 Docker socket 缺失时阻断、未进入断言且未记为通过；未构建镜像、未运行 image contract probe、未生成新 image digest、未部署。无 `CURRENT`，FR-517 为下一切片。 |
| 2026-09-21 | FR-504 | 受影响 Python Ruff format/check、`py_compile`；OpenHands 会话上下文定向 pytest（16 passed）与完整文件尝试；源码身份架构断言无容器直接执行；Web TypeScript typecheck 与受影响文件 ESLint；产品流定向 Playwright 尝试；source lock/provenance JSON、不可变归档 SHA-256、四包版本、远端 baseline ref、Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：OpenHands fork commit 为 `5efe25b00698d39bc615b9dbe759c793e0617a13`，上游基线仍为 `30cf5832e42c71c24daa82a1a4fd5d25eb70d1b9`，四包版本保持 `1.47.0`，归档 SHA-256 为 `ac664389c402a5f6334798164b6a16ede8542cdc4012b9db9cc2470a24f5dd9d`；远端 `baseline` 与功能分支均指向该 commit。FlowWeave 只投影正式当前 View `event_count`，旧 Runtime 缺字段保持未知且不影响精确 Token。完整 `test_openhands.py` 有 179 项通过，随后仅在与本切片无关的既有 `secret_hint` fixture 失败。架构 pytest 被全局 Testcontainers fixture 在本机无 Docker socket 时提前阻断，相同源码身份断言无容器直接执行通过。产品流 Playwright 在本次新增事件断言前，于既有“暂停当前 Agent”断言（`product-flow.spec.ts:957`）超时，未记为浏览器回归通过。唯一 Alembic head 为 `0121_credential_sync_owner`；无迁移、无远端部署。 |
| 2026-09-21 | FR-501 | 受影响 Python Ruff format/check、`py_compile`；认证同步 schema guard 纯逻辑回归（4 passed）；Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／纯逻辑）：追加迁移从 Conversation binding 回填 credential sync 的 owner，随后收紧为非空并建立索引；三条原生会话创建路径均在 Runtime 创建前检查完整 schema。纯逻辑断言覆盖 PostgreSQL 缺列／缺表、非 schema 数据库异常及本次仅缺 credential sync `owner_user_id` 的情形。定向 pytest 在全局 Testcontainers fixture 初始化时因本机 Docker socket 缺失受阻，未进入断言且未记为通过。唯一 Alembic head 为 `0121_credential_sync_owner`；未修改 OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-21 | FR-503 | Web `tsc -b`、受影响页面与 API 的 ESLint、受影响 Python `py_compile`、Alembic head、`git diff --check`；逐步配置导入工作台回归 | PASS（静态／浏览器）：逐步新增、导入、记录选中、起始节点聚焦、右侧栏展示及配置下载／复制／拷贝均与连续运行复用同一交互投影；服务端定向 pytest 在全局 Docker fixture 初始化阶段因本机 Docker socket 缺失受阻，未进入业务断言；新增 Playwright 覆盖导入后记录、起始节点和右侧栏选中状态。唯一 Alembic head 为 `0120_agent_credential_sync`；未修改 OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-21 | FR-500 | Runtime 合同 Ruff format/check、`py_compile`、定向 pytest（9 passed）；Web TypeScript typecheck、受影响文件定向 ESLint；产品流会话工作台定向 Playwright 尝试；Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／纯逻辑）：缺少可选 `/context` 不再使历史冻结 Runtime 在消息投递前判为不兼容，历史合同仍列出该路由时同样兼容；Skill 组合在菜单外 pointerdown 时关闭；定位条由每个 tick 的离散 hover 改为容器级 requestAnimationFrame 连续波纹，并把每帧布局与样式更新限制在相邻刻度。定向 Playwright 在本切片断言前，于既有“暂停当前 Agent”断言（`product-flow.spec.ts:957`）超时，未记为浏览器回归通过。唯一 Alembic head 为 `0120_agent_credential_sync`；未修改消息请求、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-21 | FR-499 | Web TypeScript typecheck、受影响文件定向 ESLint、Agent composer 草稿恢复定向 Playwright（1 passed）、Alembic head、`git diff --check` 与任务状态唯一性 | PASS：Composer 的按字符输入不再更新工作台根组件状态；会话切换与卸载按旧 scope flush，400ms 防抖持久化仍保留。`ConversationSurface` 通过 memo 与稳定的空任务控制引用隔离不相关的 Composer 更新。唯一 Alembic head 为 `0120_agent_credential_sync`；未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-21 | FR-498 | Web TypeScript typecheck、受影响文件定向 ESLint、顶层 Agent 工作区产品流定向 Playwright 尝试、Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态）：直接发送立即投影用户消息并异步提交，运行中仅在正式 HTTP cursor 返回前显示追加状态；暂停输入走同一直接投递路径；未提交队列项可原地编辑而不重建其投递记录。定向 Playwright 已启动本地 Vite 服务，但在本切片新增断言前的既有空响应恢复“暂停当前 Agent”断言（第 953 行）超时，未记为浏览器回归通过。唯一 Alembic head 为 `0120_agent_credential_sync`；未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-21 | FR-497 | 受影响 Python Ruff format/check、`py_compile`；认证同步 schema guard 三条纯逻辑回归；Web TypeScript typecheck、定向 ESLint；Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／纯逻辑）：Skill 组合收拢为能力工具栏中的可访问图标菜单，既有会话的六行配置网格与新会话的五行网格分别保持列表和底部操作栏布局；侧栏入口统一为“会话配置”。认证同步 schema guard 识别被 `InternalError` 包装、原始异常携带 `42P01` 的 PostgreSQL 缺表情形，并只将已知缺失 schema 转为稳定 503。完整 `tests/test_conversations.py -k credential_sync_schema_guard` 在全局 Testcontainers fixture 初始化时因本机 Docker daemon 不可用而阻断，未进入断言且未记为通过。唯一 Alembic head 为 `0120_agent_credential_sync`；未修改迁移、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-21 | FR-495 | Web TypeScript typecheck、`product-flow.spec.ts` 定向 ESLint、文件树层叠静态核对、`git diff --check` 与任务状态唯一性；顶层 Agent 工作区产品流定向 Playwright 尝试 | PASS（静态）：工具栏 `z-index` 为 30，高于固定目录行的最高 20；回归覆盖展开懒加载目录、收起按钮命中点和收起后的嵌套文件隐藏。定向 Playwright 在新增文件树断言前，于既有“暂停当前 Agent”断言（第 947 行）超时，因此未计为通过。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-21 | FR-494 | 受影响 Python `py_compile`、Ruff check；Web TypeScript typecheck、定向 ESLint；逐步创建、复制和记录选中定向 Playwright（3 passed）；Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／浏览器）：起始节点选择会随创建请求持久化，创建／复制后选中对应画布节点并展开共享侧栏；逐步工具栏三枚操作按钮同排。服务回归覆盖父 Runtime owner、无效起始节点、起始节点配置复制和错误节点拒绝。完整后端 pytest 受本机 Docker socket 缺失的全局 Testcontainers fixture 阻断，未进入断言且未记为通过；全量工作台 E2E 的自动会话场景曾超时，逐步目标用例单独重跑通过。未修改数据库迁移、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-21 | FR-496 | Web TypeScript typecheck、定向 ESLint、侧栏置顶／活动／搜索定位定向 Playwright（1 passed）、production build、Alembic head、`git diff --check` 与任务状态唯一性 | PASS：置顶仅持久化浏览器本地展示状态，刷新后仍可见；取消置顶立即按原工作区归属回显。活动列表按更新时间倒序显示运行中或未读会话，选择后普通列表展开、滚动并高亮目标。搜索命中进入对应会话并高亮原生事件。唯一 Alembic head 为 `0120_agent_credential_sync`；production build 仅报告既有大 chunk 提示；未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-20 | FR-493 | 受影响 Python Ruff format/check 与 `py_compile`；OpenHands 当前 View Token、state batch、日志和 Runtime contract 定向 pytest（13 passed）；源码身份无容器直接检查（2 passed）；不可变归档 SHA-256、provenance 和四包版本核验；Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：FlowWeave 使用 OpenHands fork commit `0eee8da762ce1319521b285102094b8b7b47c9de`，上游基线仍为 `30cf5832e42c71c24daa82a1a4fd5d25eb70d1b9`，四包版本保持 `1.47.0`，归档 SHA-256 为 `68a00aa2b9c259b85df424afc4466edc4f7c1a3d95eee0e5d235b2463dd3c511`。精确 `/context.total_tokens` 覆盖误导性 `per_turn_token`；历史端点缺失返回未知，非法协议值 fail closed。唯一 Alembic head 为 `0120_agent_credential_sync`。大范围 pytest 已有 190 项通过，随后因本机 Docker socket 缺失而被 Testcontainers PostgreSQL 阻断；另有一个与本切片无关的既有 fixture `secret_hint` 缺失失败。无迁移、无前端字段、无远端部署。 |
| 2026-09-20 | FR-492 | Web TypeScript typecheck、定向 ESLint、工作区 Markdown 链接定向 Playwright（1 passed）、production build、`git diff --check` 与任务状态唯一性 | PASS：工作区 Mermaid fenced block 默认渲染为 SVG；浏览器回归覆盖图片／文本切换、全屏打开与 Esc 关闭，并继续验证同一预览中的本地 Markdown 链接与越界保护。production build 仅报告既有大 chunk 提示；未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-20 | FR-491 | Web TypeScript typecheck、定向 ESLint、顶层 Agent 与 FlowRun 节点会话定向 Playwright（2 passed）、`git diff --check` 与任务状态唯一性 | PASS：终态补读窗口到期后，发送入口恢复且未提交队列项继续显示“结果不确定”，但不会再出现把本地投影超时认定为“本轮未返回正式结果”的页面横幅。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-20 | FR-490 | Web TypeScript typecheck、定向 ESLint、Playwright 逐步配置／选中／拷贝回归（3 passed）；受影响 Python Ruff format/check、`py_compile`、`git diff --check` 与任务状态唯一性 | PASS（静态／浏览器）：逐步记录新增、点击和拷贝均聚焦当前或入口节点，展示共享右栏；工具栏拷贝入口与连续记录对齐，拷贝保留首节点初始配置和人工输入且不带入会话或输出。后端 stepwise 定向 pytest 在进入断言前因本机 Docker socket 缺失而被全局 Testcontainers fixture 阻断，未记为通过；未修改数据库迁移、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-20 | FR-489 | 受影响 Python Ruff format/check、`py_compile`；认证同步 schema guard 定向 pytest 尝试及无 fixture 直接执行（2 passed）；Web TypeScript typecheck、定向 ESLint；Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／纯逻辑）：普通 Agent Workspace 和 FlowRun 节点会话的认证读取／同步都会在 ORM 读取新增字段前确认 schema；已知缺失迁移返回可行动、无内部 SQL 的 503，其他数据库错误保持原样。弹窗采用“会话配置”标题、能力／认证顶层导航和能力二级类别导航，标题说明已移除。定向 pytest 在断言前因本机 Docker socket 缺失而被全局 Testcontainers fixture 阻断；相同两条纯逻辑测试直接执行通过。唯一 Alembic head 为 `0120_agent_conversation_credential_sync`；未修改数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-19 | FR-488 | 无容器 Runtime Agent spec 构造冒烟；Runtime Agent spec 定向 pytest 尝试；受影响 Python Ruff format/check、`py_compile`；`git diff --check` 与任务状态唯一性 | PASS（静态）：共用 OpenHands 系统后缀新增嵌套 Markdown 源码围栏规则；无容器规格构造确认更长外层／波浪线替代方案和禁止共用三个反引号的约束均会进入新会话，回归测试也锁定这些文案。定向 pytest 在进入断言前因本机 Docker socket 缺失而阻断，未记为通过。未修改前端渲染器、既有消息、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-19 | FR-487 | FlowRun 工作台定向 Playwright（5 passed）；Web TypeScript typecheck、ESLint、production build；Alembic head；`git diff --check` 与任务状态唯一性 | PASS：逐步记录复用连续运行的选中卡片、Cmd/Ctrl 多选、Shift 范围选择、批量删除确认及删除后即时隐藏；从节点会话返回的逐步记录也恢复选中态。直接启动、连续运行和逐步运行的删除都使用同一确认和乐观隐藏语义，历史父 FlowRun 兼容记录保持只读且不可删除。定向浏览器回归覆盖运行中及等待输入的直接启动删除、未启动会话删除、逐步与连续批量删除即时隐藏及共享详情／画布尺寸。唯一 Alembic head 为 `0120_agent_conversation_credential_sync`；production build 仅报告既有大 chunk 提示。未修改 API、数据库、迁移、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-19 | FR-486 | 受影响 Python Ruff format/check、`py_compile`；纯服务定向 pytest；完整目标测试文件尝试；Alembic head；`git diff --check` 与任务状态唯一性 | PASS（静态／纯服务）：逐步与连续后继入口都只接受 `GATE_PASSED` 的当前 CandidateOutputSet。新增纯服务回归 5 passed，覆盖候选集合缺失、`GATE_FAILED` 与通过 Gate 的冻结产物选择。完整目标测试文件在全局 Testcontainers fixture 初始化前因本机 Docker socket 缺失而阻断，未进入断言且未记为通过；唯一 Alembic head 为 `0120_agent_conversation_credential_sync`。未修改数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-19 | FR-482 | 顶层 Agent 与 FlowRun 节点会话各 1 条定向 Playwright；Web TypeScript typecheck、受影响 ESLint、production build；Alembic head；`git diff --check` 与任务状态唯一性 | PASS：两条浏览器回归都模拟 readiness 永久 `idle`、正式事件页仅有未完成 user turn、WebSocket 无终态和刷新后再次加载；8 秒窗口后输入与发送按钮恢复、运行标识消失，排队项显示“结果不确定”，消息 POST 次数保持 0。Web typecheck、ESLint 和 production build 通过；构建仅有既有大 chunk 警告。未修改数据库、OpenHands、API、Runtime Provider、Docker 或远端环境。 |
| 2026-09-17 | FR-481 | Agent 历史会话定向 Playwright（1 passed）；Web TypeScript typecheck、受影响 ESLint、production build；Python Ruff format/check、`py_compile`；后端定向 pytest 尝试；`git diff --check`、Alembic head 与任务状态唯一性 | PASS（浏览器／静态）：普通 Agent Workspace 会话详情、旧列表、分页列表及创建／Fork 响应显式投影 Runtime 可写状态；ACTIVE 历史会话 composer 可编辑，恢复中保持只读。后端 pytest 因本机 Docker socket 缺失在数据库 fixture 前阻断，未记为通过。唯一 Alembic head 为 `0117_agent_conversation_search`；无 `CURRENT`、`READY` 或下一切片。未修改数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-17 | FR-480 | 连续旧节点 Node Session Playwright（1 passed）；Web TypeScript typecheck、受影响 ESLint、production build；Python Ruff format/check、`py_compile`；后端定向 pytest 尝试；`git diff --check`、Alembic head 与任务状态唯一性 | PASS（前端 E2E／静态）：连续和逐步继续共用 `FlowNodeSessionPage`、Gateway 与 `AgentSessionWorkbench`；已完成原会话只读，但 detached 新会话模型与首条发送可用，已完成回复可原生 Fork，两个新会话均可继续输入。后端测试补齐活跃记录已接受前节点与整个记录完成场景；pytest 因本机 Docker socket 缺失在数据库 fixture 前阻断，未记为通过。普通 Agent 大用例在既有空响应暂停断言处失败，未到本次 Fork 段。唯一 Alembic head 为 `0117_agent_conversation_search`；无 `CURRENT`、`READY` 或下一切片。未修改 API schema、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-17 | FR-479 | Web TypeScript typecheck、受影响 ESLint、production build、定向 FlowRun 工作台 Playwright（5 passed）；`git diff --check`、Alembic head 与任务状态唯一性 | PASS：逐步记录选择立即按本记录当前节点渲染右栏，详情请求未返回时也不落入空态；显式 N2 选择不再显示旧 N1 Attempt。待配置节点复用连续配置面板组件与 `automatic-record-editor` 样式，已有 Attempt 继续复用 `AttemptPanel`，冻结端口映射输入自动带入。连续运行分支未修改，最终节点详情基准通过。唯一 Alembic head 为 `0117_agent_conversation_search`；无 `CURRENT`、`READY` 或下一切片。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-17 | FR-478 | Web TypeScript typecheck、受影响 ESLint、production build、定向 Agent 工作台 Playwright（1 passed）；`git diff --check`、Alembic head 与任务状态唯一性 | PASS：Markdown 文件预览仅在用户点击本地链接时，以当前 Markdown 文件父目录解析目标并复用文件工具打开；不会依据页面 URL 自动展开，也不会改变 FlowRun／Agent 会话 URL。定向浏览器回归覆盖 `filtered_business_exception_reports/hq-admin.md` 正确跳转及越界路径拒绝。唯一 Alembic head 为 `0117_agent_conversation_search`；无 `CURRENT`、`READY` 或下一切片。未修改 API、数据库、OpenHands、Runtime Provider、FlowRun 路由或远端环境。 |
| 2026-09-17 | FR-477 | Web TypeScript typecheck、受影响 ESLint、production build、定向 FlowRun 工作台 Playwright（5 passed）；`git diff --check`、Alembic head 与任务状态唯一性 | PASS：连续／逐步记录统一当前节点解析和右侧详情渲染；再次点击当前记录均取消选择，重新选择已启动记录均恢复当前节点侧栏；相同流程定义与状态下两种模式的节点宽高一致。连续自动后继调度与逐步显式启动差异保持不变。唯一 Alembic head 为 `0117_agent_conversation_search`；无 `CURRENT`、`READY` 或下一切片。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-17 | FR-476 | OpenHands conversation context 定向 pytest（4 passed）；受影响 Python Ruff format/check；Web 受影响 ESLint、TypeScript typecheck、production build；`git diff --check`、Alembic head 与任务状态唯一性 | PASS：真实空 metrics 继续投影零 Token；旧会话只有一个非 Task／非 Condenser、同模型 usage bucket 时可恢复当前 View 用量；非空但多个候选保持未知。工作台对未知态显示“Token待模型更新”，不再将缺失数据展示为 0。受管 Pyright 对 adapter 仍为提交前相同的 3 项既有错误；未运行完整 Playwright，未修改数据库、OpenHands 源码、Runtime Provider、Docker 或远端环境。 |
| 2026-09-17 | FR-475 | Web TypeScript typecheck、受影响 ESLint、production build、定向产品流 Playwright 尝试、`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：右侧既有“会话用量”的累计 Token 优先显示正式 `/context.cumulative_tokens`，同步后刷新；缺失或零值时回退既有持久化 usage summary，未新增字段、样式或底栏内容。定向 Playwright 在新增断言后、既有“暂停当前 Agent”状态断言超时，未记为完整用例通过；新增右侧累计 Token 断言在该前置阶段已通过。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-17 | FR-473 | 定向 Runtime Agent spec pytest 尝试；受影响 Python Ruff／编译、`git diff --check`、Alembic head 与任务状态唯一性 | PASS（静态）：新建会话冻结 `LLMSummarizingCondenser.max_size=1,000` 与原有 `max_tokens=256,000`；第 1,001 个 OpenHands view 事件将触发原生事件型压缩，既有会话不被在线重配。定向 pytest 在 Testcontainers PostgreSQL fixture 初始化前因本机 Docker Unix socket 缺失而阻断，未进入断言且未记为通过。未修改 OpenHands、数据库、Runtime Provider、Docker 或远端环境。 |
| 2026-09-16 | FR-472 | Web TypeScript typecheck、全量 ESLint、production build、隔离 Playwright 回归、`git diff --check`、Alembic head 与任务状态唯一性 | PASS：运行中的压缩会话刷新后立即按 native `history_cursor` 请求并回填较早事件；隔离浏览器回归模拟 Condensation、持续 `running` readiness 和刷新，确认压缩前消息可见。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-16 | FR-470 | Web TypeScript typecheck、全量 ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：纠正并实际提交 FR-469 的可换行紧凑标签样式；附件、会话引用、工作区引用和注释不再逐项占用整行，原有预览／定位交互保持不变。未修改 API、数据库、OpenHands、Runtime Provider 或远端环境。 |
| 2026-09-16 | FR-469 | Web TypeScript typecheck、全量 ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：已发送消息下方的附件、会话引用、工作区引用和注释由纵向大卡片改为可换行的紧凑标签组；标题与类型／大小同排显示，长文本保持省略和完整 title，原有点击预览／定位与键盘操作不变。未修改 API、数据库、OpenHands、Runtime Provider 或远端环境。 |
| 2026-09-16 | FR-468 | Web TypeScript typecheck、ESLint、连续／逐步工作台定向 Playwright（2 passed）、`git diff --check` 与任务状态唯一性 | PASS：已启动的连续／逐步记录通过同一执行记录上下文驱动流程图、节点详情和节点会话返回；逐步运行在后继待配置项停留，连续运行不出现手动启动入口并继续调度。未修改 API、数据库迁移、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-16 | FR-467 | 后继准备服务的 Ruff check、Python 编译、`git diff --check`、映射来源静态核对、连续运行定向 pytest 尝试 | PASS（静态）：连续／逐步路径共享冻结输出、后继拓扑、端口映射与既有后继工作项补齐；连续模式在准备后才额外调度 readiness，逐步模式保持待配置／显式启动。Ruff 与 Python 编译、whitespace 检查均通过；新后继准备路径不再写入 `AUTOMATIC_PORT_MAPPING`。两条连续运行集成回归已启动，但 Testcontainers PostgreSQL fixture 因本机 Docker Unix socket 缺失在断言前阻断，未记为通过。未修改迁移、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-16 | FR-466 | 逐步运行工作台 Playwright（3 passed）；Web TypeScript typecheck、受影响 ESLint；平台 Ruff format/check、`py_compile`；`git diff --check`、任务状态唯一性；节点会话定向 pytest 尝试 | PASS（浏览器／静态）：浏览器覆盖已完成节点可回看、完成后聚焦后继待配置节点、历史逐步记录输入映射与“已完成”节点文案。TypeScript、ESLint、Ruff、Python 编译和 whitespace 检查通过。`test_completed_flow_run_keeps_node_source_read_only_but_allows_native_fork` 已启动，但 Testcontainers PostgreSQL fixture 因本机 Docker Unix socket 不存在而在断言前阻断，未记为通过。未运行迁移、Docker、远端环境或部署。 |
| 2026-09-16 | FR-465 | 逐步运行工作台定向 Playwright（3 passed）；Web 受影响 ESLint；平台 Ruff 与 `py_compile`；`git diff --check`；逐步记录定向 pytest 尝试 | PASS（浏览器／静态）：浏览器覆盖“创建命名逐步记录 → 保存 N1 → 显式启动”、“已验收 N1 可回看 → N2 使用映射产物配置 → 保存后显式启动”及历史记录兼容路径。ESLint、Ruff、Python 编译和 whitespace 检查通过。新增 API pytest 已启动，但 Testcontainers 在 fixture setup 时因本机 Docker Unix socket 不存在而阻断，未进入断言且未记为通过。完整 Web typecheck 仍由本切片外 `AgentSessionWorkbench.tsx` 与近期文件预览 API 签名不一致的两项既有错误阻断；本切片涉及的 Workbench、会话返回、App、store、types 和 client 未出现 typecheck 报错。未部署。 |
| 2026-09-16 | FR-464 | Agent 会话定向 Playwright（1 passed）；Web TypeScript typecheck、ESLint、production build；`git diff --check` 与任务状态唯一性 | PASS：创建 API 的最小 Conversation 投影会在 URL 导航前同步进入详情缓存和已加载列表。浏览器回归刻意阻塞新 URL 的详情请求，仍确认新会话标题连续可见且不会渲染空状态；详情请求释放后继续走常规权威读取。Web typecheck、全量 ESLint 与 production build 通过；构建仅提示既有超大 chunk。未修改 API、数据库、OpenHands、Runtime Provider 或部署配置。 |
| 2026-09-16 | FR-463 | 生产记录只读 Runtime Artifact 下载核验；逐步运行输出投影无 Docker 直接探针；受影响 Python Ruff format/check、`py_compile`；Web TypeScript typecheck 与 ESLint；`git diff --check`、任务状态唯一性；数据库定向 pytest 尝试 | PASS（生产取证／直接／静态）：正式 Runtime 下载确认一份声明 Markdown 输出为 26,608,720 B，超过 25 MiB 上限 394,320 B，完成事件与候选输出解析均未丢失。逐步运行耗尽的生命周期任务现在按当前阶段收敛为可见阻塞态；已完成的输出固化错误不再无界重试。无 Docker 直接探针确认 `ARTIFACT_FILE_TOO_LARGE` 将手工 Attempt 由 `EXECUTING/RUNNING` 收敛为 `END_BLOCKED/FAILED`，并写入审计；成功验收仍复用端口映射创建下游 `WAITING_INPUT` 工作项，不自动启动下游。Ruff、`py_compile`、Web typecheck/lint、whitespace 和状态唯一性通过。数据库定向 pytest 因本机 Docker Unix socket 缺失，在 Testcontainers fixture 初始化前受阻，未记为通过。未修改 OpenHands、数据库迁移、Runtime Provider 或远端持久数据。 |
| 2026-09-16 | FR-461 | 固定 OpenHands 1.47 事件搜索契约取证；OpenHands 适配器定向 pytest（2 passed）；受影响 Python `py_compile`、Ruff format/check；Web TypeScript typecheck、ESLint、production build；Alembic 唯一 head、`git diff --check` 与任务状态唯一性 | PASS（静态／定向／构建）：OpenHands 原生 `events/search?body` 逐页检索仅投影用户/助手 MessageEvent，测试覆盖 body、分页和非消息事件过滤。后台任务只持久化查询、状态及正式事件定位，结果展示时重新读取 OpenHands，不创建平台消息副本。搜索弹窗关闭后任务继续运行；顶栏按钮显示运行/完成状态，工作区标题行的 `+` 创建会话入口保持不变。Web typecheck、全量 ESLint 和 production build 通过；Python 编译、Ruff 与唯一 Alembic head `0117_agent_conversation_search` 通过。 |
| 2026-09-16 | FR-462 | Python `py_compile`、Ruff format/check、无 Docker 的过程引用直接探针；Web TypeScript typecheck、受影响 Web ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS（静态／构建／直接探针）：已持久化 `THOUGHT` 与 `TOOL_CALL.payload.thought` 可按 event ID 解析为引用内容；`TOOL_RESULT` 即使含文本也被拒绝。过程解释文本获得选区锚点；命令、工具详情与结果不获得锚点。Web 构建仅报告既有大 chunk 提示。定向 pytest 已启动但 Testcontainers PostgreSQL 依赖本机 Docker socket，不可用时在 fixture setup 阻断，未将其记为通过。未修改 OpenHands、数据库、迁移、Runtime Provider 或远端环境。 |
| 2026-09-15 | FR-460 | Web TypeScript typecheck、受影响 Web ESLint、production build、`git diff --check` 与任务状态唯一性；定向 Agent composer Playwright 尝试 | PASS（静态／构建）：TypeScript、受影响 ESLint、production build 和 whitespace 检查均通过。新增 Playwright 已实际启动并完成附件上传，但本机浏览器上下文被已有真实 Agent 工作台认证／路由状态接管，mock 未接管预期请求，故在超时前终止且未记为浏览器回归通过；测试源保留供干净上下文执行。未修改 API、数据库、Runtime Provider、OpenHands 或远端环境。 |
| 2026-09-15 | FR-458 | Web TypeScript typecheck、全量 ESLint、production build、定向 Agent 工作台 Playwright、Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／构建／关键浏览器断言）：corrective nudge 是当前最新事件且原生状态为 running 时，仅动态状态行显示自动重试；后续正式 Thought 到达后提示立即消失而运行标记／停止按钮保持，ERROR 终态后提示仍不出现。readiness 先于终态事件变 idle 时，左侧、Surface 和 Composer 统一保持“正在同步会话结束”。定向长产品流已通过本切片全部新增断言，随后在无关的既有“终端”入口按 button 定位处超时，故未记为完整用例通过。唯一 Alembic head 为 `0116_agent_manual_order`；未修改 API、数据库、Runtime Provider、OpenHands 或远端环境。 |
| 2026-09-15 | FR-457 | 固定 OpenHands 1.47.0 `response_dispatch` 源码取证；Web TypeScript typecheck、全量 ESLint、production build、定向 Agent 工作台 Playwright、Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／构建／关键浏览器断言）：真实空 Agent Message → `source=environment` corrective nudge → `execution_status=running` 序列下，英文框架消息不再作为回复显示，页面呈现中文自动重试状态，底部“暂停当前 Agent”和左侧运行标记同时保持。定向长产品流已通过本切片新增断言，随后在无关的既有 `root-owned.ts` 文件变更展示断言失败，故未记为完整用例通过。唯一 Alembic head 为 `0116_agent_manual_order`；未修改 API、数据库、Runtime Provider、OpenHands 或远端环境。 |
| 2026-09-15 | FR-456 | Web TypeScript typecheck、受影响 Web ESLint、production build、定向 Agent 工作台 Playwright、`git diff --check` 与任务状态唯一性 | PASS（静态／构建／关键浏览器断言）：运行中的历史分页不会与首个输出竞争；在 WebSocket 假活且 `next_cursor` 暂缺时，当前会话的有界正式事件回读无需暂停／继续即可投影新的子 Agent TaskAction；完成帧、断流重连及暂停／继续仅协调当前会话事件/readiness/确认，不再全量刷新 Runtime、列表或上下文。定向产品流已执行上述新增断言，并随后在既有终端入口仍按 `button` 定位、当前 UI 实为菜单项处超时，未记为完整用例通过。唯一 Alembic head 未涉及；未修改 API、数据库、Runtime Provider、OpenHands 或远端环境。 |
| 2026-09-15 | FR-455 | Web TypeScript typecheck、受影响 Web ESLint、production build、定向产品流 Playwright、`git diff --check` 与任务状态唯一性 | PASS（静态／构建／关键浏览器断言）：`.properties` 文件在 Agent 工作区中触发既有受限文本预览请求，未回退至“此文件不提供浏览器预览”提示；TypeScript、lint、production build 与差异检查通过。定向产品流已越过新增断言，随后因既有终端入口仍按 `button` 查找而当前 UI 为菜单项超时，未记为完整用例通过。未修改 API、数据库、Runtime Provider 或 OpenHands。 |
| 2026-09-15 | FR-454 | 受影响 Python `py_compile`、Ruff format/check、定向平台 API 回归尝试、`git diff --check` 与任务状态唯一性 | PASS（静态）：中性画布再次保存同一节点现在创建独立 `HUMAN_START` NodeRun，其首个 Attempt 为 `#1`；只复用 `FLOW_TRANSITION` 创建且仍处于 `WAITING_INPUT` 的下游占位，独立手动记录不会被流转路径误当作占位。新增 API 回归覆盖两条待启动同节点记录可同时创建且保持不同记录 ID。定向 pytest 在断言前被 Testcontainers PostgreSQL fixture 阻断：本机 Docker Unix socket 不存在；未伪记为通过。未修改数据库、迁移、OpenHands、Runtime Provider 或远端环境。 |
| 2026-09-15 | FR-453 | 生产 API 脱敏模型绑定诊断；远端固定 Runtime 镜像四包版本与无网络 LLM／Agent null 序列化探针；固定 OpenHands 1.47 `ConversationState`、LLM options 与 `switch_llm` 源码取证；Chat／Responses 默认与显式思考强度回归；完整无 Docker `test_openhands.py`（161 passed）；Python Ruff format/check、`py_compile`、Alembic head、`git diff --check` 与任务状态唯一性 | PASS：线上所有失败均为供应商、模型、base URL、协议匹配而 `expected_reasoning=None/actual_reasoning=high`；固定四包均为 1.47.0，LLM 内存可保留 null，但 ConversationState 持久化以 `exclude_none=True` 删除它，重载后按上游正式默认恢复 high。平台空值继续表示“默认”，Runtime 边界统一解析为 high；不支持 reasoning 的模型仍由上游正式 options 层过滤该请求参数。唯一 Alembic head 为 `0116_agent_manual_order`；未修改 OpenHands 源码、数据库、迁移、前端、Runtime Provider 或会话历史。 |
| 2026-09-15 | FR-452 | 生产浏览器 `RUNTIME_LLM_BINDING_DRIFT` 响应取证；固定 OpenHands 1.47 `switch_llm`／LLM registry／`ConversationInfo` 源码取证；配置级 usage_id、生产同形响应及既有漂移定向回归（6 passed）；完整无 Docker `test_openhands.py`（160 passed）；Python Ruff format/check、`py_compile`、Alembic head、`git diff --check` 与任务状态唯一性 | PASS：线上回读的供应商、模型、base URL 与 Responses 模式均已匹配，唯一剩余失败字段为 reasoning；固定源码证明相同 provider 级 usage_id 会 first-write-wins 复用首次 LLM。主模型切换现在以私有 Runtime 会话密钥对含模型、协议、地址、思考强度、凭据和 headers 的有效配置做 HMAC，配置不变稳定复用，任一关键项变化使用新 registry slot，usage_id 不暴露 Secret。Runtime 回读仍严格校验全部字段。唯一 Alembic head 为 `0116_agent_manual_order`；未修改 OpenHands 源码、数据库、迁移、前端、Runtime Provider 或会话历史。远端私有部署配置缺失，未执行 SSH、部署或服务重建。 |
| 2026-09-15 | FR-450 | Web TypeScript typecheck、受影响文件 ESLint、production build、定向产品流 Playwright、构建产物文字检查、`git diff --check` 与任务状态唯一性 | PASS（静态／构建／关键浏览器断言）：Runtime 同时返回 `window_tokens=922000` 和 `condenser_max_tokens=256000` 时，工作台实际渲染 `Token 0 / 256,000`；生产 bundle 含“自动压缩阈值”文案。定向完整产品流随后在本切片断言之后、既有终端入口仍以 button 角色定位而当前 UI 为“新终端”时超时，未记为完整用例通过。未部署、未修改 API、数据库、OpenHands、Runtime Provider 或压缩策略。 |
| 2026-09-15 | FR-451 | 固定 OpenHands 1.47 LLM 对象序列化探针；受影响 OpenHands 适配器定向 pytest；Python Ruff format/check、`py_compile`；完整无 Docker `test_openhands.py`；`git diff --check` 与任务状态唯一性 | PASS：Chat Completions 新建与 Responses→Chat 切换 payload 显式使用 `api_mode=chat`，并准确传递 `reasoning_effort=None/high`；切换后若 Runtime 保留旧思考档位则以 `RUNTIME_LLM_BINDING_DRIFT` 拒绝。未修改 OpenHands 源码、数据库、迁移、会话事件或用户工作区。 |
| 2026-09-15 | FR-446 | 受影响 Python Ruff check／format、`py_compile`、绝对边界与 OpenHands payload 直接探针；Web TypeScript typecheck、受影响 ESLint、production build；定向 pytest 尝试、`git diff --check` 与任务状态唯一性 | PASS（静态／直接／构建）：255,999 不压缩、256,000 触发；OpenHands payload 精确包含 `max_tokens=256000` 且不含比例。Web 构建通过，仅报告既有 bundle 大小建议。定向 Agent Workspace／FlowNode pytest 被会话级 Testcontainers PostgreSQL fixture 在本机 Docker socket 不存在时阻断，未进入断言且未记为通过。922k 模型目录值保持不变；未部署、未修改数据库、迁移、OpenHands 源码、Runtime Provider、供应商或会话历史。 |
| 2026-09-14 | FR-444 | 受影响 Python `py_compile`、`git diff --check`、任务状态唯一性；定向 pytest 尝试 | PASS（静态）：重思考附件校验改用会话项目根，同时仍严格匹配当前 binding owner；回归覆盖首条图片附件在冻结子目录后暂停／重思考的再次发送。当前 `.venv` 缺少 `ruff`／`pytest`／`alembic`，且 Docker Unix socket 不可用，定向 pytest/Testcontainers 未能启动，未记为通过。 |
| 2026-09-14 | FR-443 | Web TypeScript typecheck、受影响组件 ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：Git 统一 Diff 的专用 10px `font` 简写已被更高优先级的共享 13px／1.6 基线覆盖，因此其字号与并排模式一致。构建仅报告既有 bundle 大小建议；未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-14 | FR-442 | Web TypeScript typecheck、受影响组件与产品流 ESLint、production build、定向 Agent 工作台 Playwright、`git diff --check` 与任务状态唯一性 | PASS（静态／关键浏览器断言）：回复下的文件变更不再由线性活动呈现顺序决定，而是从正式 `parent_id` 回溯到对应 user turn；文件工具事件即使在后续对话事件之后才被投影，仍显示在原轮 assistant 回复下。定向 Playwright 已执行新增断言，随后在既有“终端”菜单项被错误按 button 查询处超时，未记为完整用例通过。production build 仅报告既有 bundle 大小建议；未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-14 | FR-441 | Web TypeScript typecheck、受影响组件 ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：工作区源码预览、会话审查和 Git 提交 Diff 的等宽正文统一为 13px，文件树名称同步增大；审查／Git 的统一与并排 Diff 现在按文件路径复用既有 Highlight.js 语言映射。构建仅报告既有 bundle 大小建议；未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-14 | FR-439 | 受影响 Python Ruff check／format、`py_compile`、完整无 Docker `test_openhands.py`、三项 Conversation 投递定向 pytest 尝试、`git diff --check` 与任务状态唯一性 | PASS（直接／静态）：Agent Workspace／FlowNode running 与 idle 投递、OpenHands user event append、原生 Fork 和 Responses 不完整终态现在记录可关联的脱敏决策与状态；日志只包含摘要、枚举、计数、context 与策略标志，固定 OpenHands 未暴露 incomplete reason 时明确为 `not_exposed`。`test_openhands.py` 为 `154 passed`；Conversation 三项测试因本机 Docker socket 缺失，在 Testcontainers PostgreSQL fixture 初始化失败且未进入断言，未记为通过。未改变发送、Fork、模型、压缩、重试、事件树或持久状态。 |
| 2026-09-14 | FR-438 | 受影响 Python Ruff check／format、`py_compile`、`test_openhands.py` 四项无 Docker fixture 定向 pytest、`git diff --check` 与任务状态唯一性 | PASS（直接／静态）：创建、模型切换、原生 Fork 继承和错误终态现在记录脱敏 LLM 绑定证据；成功与漂移分别输出逐字段 match，Fork 同时比较父 native LLM 与 FlowWeave 保存的目标配置，错误终态附加 active model/API mode/reasoning 和 token 摘要。回归确认模型名可安全识别，同时 endpoint、provider 原值、密钥、原始事件身份及假 Bearer token 不进入日志；定向 pytest 为 `4 passed, 142 deselected`。未改变模型、Fork、重试、事件树或会话历史，未修改数据库、OpenHands 源码、Runtime Provider、Docker 或持久数据。 |
| 2026-09-14 | FR-437 | 受影响 Python Ruff check／format、`py_compile`、`test_openhands.py` 两项无 Docker fixture 定向 pytest、`git diff --check` 与任务状态唯一性 | PASS（直接／静态）：正式 native error 读取现在写入一次脱敏关联诊断，分别标注 REST event page 或 active branch、opaque conversation/event/parent/runtime/response/state-leaf 关联值、白名单错误／classification、native execution status 与 Responses 安全终态 signature。回归使用含假 Bearer token 的不完整 Responses 终态，确认重复读取仅记录一次且不泄露任何原始 ID、detail 或 token；定向 pytest 为 `2 passed, 144 deselected`。未修改数据库、OpenHands 源码、Runtime Provider、Docker 或持久数据。 |
| 2026-09-14 | FR-436 | 受影响 Python `py_compile`、Ruff F/E 静态检查与格式检查；Web TypeScript typecheck、全量 ESLint、production build、定向 Agent 工作台 Playwright、`git diff --check` 与任务状态唯一性 | PASS（静态／关键浏览器断言）：列表状态改由每个有界页项目的精确 OpenHands readiness 读取，正式 `error` 不再被 stale `search?status=running` 重新投影为转圈；最近正式 user turn 的 ERROR／assistant／Finish 在 readiness 延迟窗口也会收束浏览器运行桥接。产品流已执行列表仍 `running`、exact readiness `error` 的停止按钮／Composer／左侧转圈消失和后续直接发送断言；随后在既有工作区工具 `menuitem` 被错误按 `button` 查找处超时，未记为完整 Playwright 通过。定向 pytest 受本机 Docker socket 缺失阻断于 Testcontainers fixture，未进入断言。production build 仅报告既有大 bundle 建议。 |
| 2026-09-14 | FR-433 | Web TypeScript typecheck、受影响 Web ESLint、production build、Agent 工作台定向 Playwright、Alembic head、任务状态唯一性与 `git diff --check` | PASS（静态／构建）：OpenHands 正式 `ready=true, execution_status=error/stuck` 现在收束为工作台 idle，保留错误事件但移除会话运行标记、Composer “正在处理”与停止按钮；不会以浏览器 ERROR 事件自行结束仍未完成的 native run。定向 Playwright 已执行新的 error 收束断言，随后在既有“终端”按钮不可见处超时（第 920 行），未记为完整浏览器通过。production build 仅报告既有大 bundle 建议。唯一 Alembic head 为 `0115_agent_annotations`。 |
| 2026-09-14 | FR-432 | Web TypeScript typecheck、ESLint、production build、Agent 工作台定向 Playwright、任务状态唯一性与 `git diff --check` | PASS（静态／构建）：浏览器继续接收实时 OpenHands 正式事件、过程活动和完成通知，但不再累积或渲染 WebSocket `delta` 为临时最终回复；最终 Markdown 仅由正式 assistant／完成事件一次呈现。定向 Playwright 的新 delta 非呈现断言已执行，完整用例随后在既有“终端”按钮不可见处超时，未记为完整浏览器通过。production build 仅报告既有大 bundle 建议。 |
| 2026-09-14 | FR-431 | Web ESLint、TypeScript typecheck、production build、定向 Agent 工作台 Playwright、任务状态唯一性与 `git diff --check` | PASS：当 formal user turn 尚未终态而 readiness 暂态或持续返回 idle 时，浏览器继续使用同一正式 OpenHands cursor 补读；迟到的 `TaskAction` 无需暂停／继续即可显示为子智能体调用。补读只读取原生事件，不改变 readiness、暂停或平台持久化语义。production build 仅报告既有大 bundle 建议。 |
| 2026-09-14 | FR-430 | Web ESLint、TypeScript typecheck、production build、定向 Agent 工作台 Playwright、任务状态唯一性与 `git diff --check` | PASS：产品流在测试范围内显式 mock 已认证用户，并适配当前会话分页响应和标题语义；FR-429 的“歧义投递持久化、刷新后可见且绝不自动重发”断言已完整执行。production build 仅报告既有大 bundle 建议；未修改生产认证或投递逻辑。 |
| 2026-09-14 | FR-429 | Web TypeScript typecheck、受影响 Web ESLint、production build、定向 Agent 工作台 Playwright、Alembic head、任务状态唯一性与 `git diff --check` | PASS（静态／构建）：浏览器队列以 host/workspace/binding 隔离的 sessionStorage 保留有限投递意图，状态为 queued、dispatching、ambiguous 或 rejected；正式 OpenHands cursor 才可移除。歧义投递和刷新恢复绝不自动重发，明确拒绝必须由用户编辑成新消息。新增 Playwright 回归在本机登录前置处超时，未到达新增断言，未记为通过。production build 仅报告既有大 bundle 建议；唯一 head 为 `0115_agent_annotations`。 |
| 2026-09-14 | FR-428 | 受影响 Python `py_compile`；`uv run ruff format --check`／`uv run ruff check`；运行中与 idle Runtime-only dispatch、模型配置错误边界的直接回归；Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／直接）：FlowNode 的 idle 直接发送现在同样在无数据库 Runtime 段完成正式引用校验、冻结模型重绑和 native event append，finalize 只短暂投影结果；`queued_during_turn` 由正式 readiness 返回。冻结模型错误只会在 idle rebind 时拒绝，运行中原生追加保持连续。定向 pytest 被全局 Testcontainers PostgreSQL fixture 的 Docker socket 缺失阻断，未进入测试体；同一回归已直接执行通过。唯一 head 为 `0115_agent_annotations`；未修改数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-14 | FR-427 | 受影响 Python `py_compile`；`uv run ruff format --check`／`uv run ruff check`；不依赖 Testcontainers 的 Runtime dispatch 回归；Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／直接）：FlowNode 运行中追加完成短事务 prepare、无数据库 Runtime dispatch、短事务 finalize；正式引用只按 native event ID 解析，Runtime 错误只返回 ambiguous、不猜测重发。定向 pytest 因全局 Testcontainers PostgreSQL fixture 在 Docker socket 不可用时初始化失败、未进入测试体；同一回归已直接执行通过。唯一 head 为 `0115_agent_annotations`；未修改数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-14 | FR-426 | Web TypeScript typecheck、受影响 Web ESLint、production build、定向 Agent 工作台 Playwright、`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：运行过程只在正式 reply/error 与 native 终态共同确认后收起；单次 idle 后恢复 running 保留展开详情，暂停不再隐式关闭。定向 Playwright 已启动 Vite，但在本切片断言前停在既有登录页、找不到“Agent 会话”入口，未记为通过。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-14 | FR-424 | 受影响 Python `py_compile`；`uv run ruff format --check`／`uv run ruff check`；`git diff --check` 与任务状态唯一性 | PASS（静态）：Agent Workspace 运行中追加现在以短事务 prepare、无数据库访问的 OpenHands dispatch 和短事务 finalize 执行；引用仍以正式 event ID 解析，finalize 检查 conversation identity。Testcontainers PostgreSQL 因本机 Docker socket 不可用未运行。未修改 OpenHands、数据库、Runtime Provider、Docker 或远端环境。 |
| 2026-09-14 | FR-423 | 受影响 Python `py_compile`；`uv run ruff format --check`／`uv run ruff check`；`git diff --check` 与任务状态唯一性；3 条 Agent Workspace／FlowNode 定向 pytest | PASS（静态）：普通与运行中原生 OpenHands 消息投递均不再以 `FOR UPDATE` 锁定 binding 后等待 Runtime；读取会话不再写入 `last_connected_at`，避免 WebSocket／读取为连接审计竞争同一行。三条 pytest 在 Testcontainers 启动 PostgreSQL 前因本机 Docker socket 不可用而阻断，未进入断言，未记为通过。未修改数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-14 | FR-421 | Web TypeScript typecheck、受影响文件 ESLint、production build、定向 Playwright、Alembic head、`git diff --check` 与任务状态唯一性 | PASS：FlowRun 列表终端按钮仅打开当前页面的以 FlowRun 名称命名的子弹窗；它复用 Runtime Terminal 的受权 WebSocket、拖拽选择、复制／输入和 tmux 操作，不创建浏览器 popup。定向 Playwright 在本地 Vite 服务上 1 passed。唯一 Alembic head 为 `0115_agent_annotations`；未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-14 | FR-422 | Web TypeScript typecheck、受影响文件 ESLint、production build、`git diff --check` 与任务状态唯一性；Agent 工作台定向 Playwright | PASS（静态／构建）：REST 最新页与流式投影按正式 event ID 合并，且最新页不会清除同一活动分支中已显示的 ToolAction；同 ID REST 字段继续覆盖已持久字段。新增回归场景模拟工具卡显示后收到不完整 REST 投影，断言其说明与运行命令不闪退。定向 Playwright 未完成：本机在断言前发生 Playwright `apiRequestContext` 测试产物流字节数异常并超时，页面回到登录页，未记为通过。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-14 | FR-420 | Web TypeScript typecheck、受影响文件 ESLint、production build、`git diff --check`、任务状态唯一性；Agent 工作台定向 Playwright | PASS（静态／构建）：正式父轮 ERROR 仅以事件树身份关联无结果 Task，UI 显示“主会话异常结束，结果未返回”、停止墙钟计时并移出运行中汇总，不伪造子任务自身失败。全量 ESLint 复跑受未纳入本切片的 `AgentRuntimeSidebar.tsx` 本地未使用变量阻断；受影响文件 lint 通过。定向 Playwright 因本机未启动 Vite 测试服务（`127.0.0.1:5173` `ERR_CONNECTION_REFUSED`）在 `page.goto` 前置阶段受阻，未进入本切片断言，未记为通过。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-14 | FR-419 | 受影响 Python Ruff format/check、`py_compile`、认证上下文定向 pytest（2 passed）、Alembic head、`git diff --check` 与任务状态唯一性 | PASS：系统提示词后缀以固定认证协议加动态 JSON 凭据目录明确提供目标主机、匹配范围、认证类型和源变量映射；测试覆盖用户名密码与 Token 条目，且确认凭据明文不进入提示词。OpenHands 原生 Secret 注入、数据库、Docker 与远端环境未修改。 |
| 2026-09-14 | FR-413 | 受影响 Python Ruff format/check、`py_compile`、认证提示词定向 pytest、`git diff --check` 与任务状态唯一性 | PASS：认证提示词不再含任何特定 Skill/脚本变量示例，只说明域名匹配后的源变量和命令级映射边界。未修改注入协议、数据库、OpenHands、Docker 或远端环境。 |
| 2026-09-14 | FR-414 | FlowRun 终端目录预创建直接断言；受影响 Python Ruff format/check、`py_compile`、`git diff --check` 与任务状态唯一性 | PASS（直接／静态）：终端连接前只由服务端创建并验证该 FlowRun 的规范 `project/<record-id>`；返回路径与创建路径一致，Provider 继续拒绝未限定的 project 根。`test_runtime_operations.py` 需要 Testcontainers PostgreSQL，但本机 Docker socket 缺失，fixture 在断言前失败，未记为通过。未修改数据库、OpenHands、Docker 或远端环境。 |
| 2026-09-14 | FR-412 | 受影响 Python Ruff format/check、`py_compile`、认证提示词定向 pytest、`git diff --check` 与任务状态唯一性 | PASS：平台仍按目标主机与子域规则说明可用源凭据变量；提示词允许在同一条访问匹配主机的命令中以命令级环境变量赋值适配 Skill/脚本的变量名，明确禁止全局 `export`、跨主机／条目映射、猜测变量和凭据泄露。未修改注入协议、数据库、OpenHands、Docker 或远端环境。 |
| 2026-09-14 | FR-410 | Web TypeScript typecheck、定向 ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：回复注释链接不再保存详情展开状态或渲染详情卡片；点击仅复用既有会话／文件原文定位。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-13 | FR-404 | Web TypeScript typecheck、Web ESLint；受影响 Python `py_compile`／Ruff check；`git diff --check` 与任务状态唯一性 | PASS（静态）：FlowRun 列表不再显示重复的进入箭头，Runtime 就绪行可打开以 FlowRun 名称命名的独立终端子窗口；服务端只从 FlowRun 解析 active generation 和规范记录目录，浏览器不持有物理 endpoint。既有会话／Attempt 终端不变。未修改数据库、OpenHands、Docker 或远端环境。 |
| 2026-09-13 | FR-405 | Attempt owner／gate-sidecar isolation 定向 pytest、`test_openhands.py`；受影响 Python `py_compile`、Ruff check/format；Web TypeScript typecheck、ESLint；Alembic head、`git diff --check` 与任务状态唯一性 | PASS（直接／静态）：自动 FILE Artifact 仅以 Attempt ID 和同一 `project/<record-id>` 根通过校验；相同记录根中的 gate-sidecar binding 仍被私有附件校验拒绝；sidecar request 保持无 input attachment。`test_agent_workspaces.py`／`test_gates.py` 的数据库 fixture 在断言前因本机 Docker socket 缺失而阻断，未记为通过。未修改数据库、OpenHands 源码、Runtime Provider、Docker 或持久数据。 |
| 2026-09-13 | FR-394 | Web TypeScript typecheck、定向 ESLint、production build；受影响 Python Ruff／`py_compile`；`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：已发送的会话／文件注释直接从 OpenHands 消息元数据回显为可定位 chip；任何 Composer 内容都优先呈现并走发送操作，清空后才恢复暂停／继续；文件 chip 与会话引用同尺寸并省略超长文本。系统提示词要求按原 ID 分别回应相关注释，回复中的 marker 显示为可点击链接；未新增服务端 marker 校验或注释存储。定向 pytest 在 Testcontainers 创建数据库前因本机 Docker socket 不可用而阻断，未记为通过。未修改数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-13 | FR-393 | Web TypeScript typecheck、定向 ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：注释气泡为固定 flex 布局并高于“跳到最新”；文件引用卡片紧凑显示文件名和坐标，选区滚动至预览上三分之一后以连续蓝色短暂反馈；会话注释使用与原生消息同封套的紧凑文本偏移精准定位，历史会话引用也仅选中原文而不高亮整条消息。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-13 | FR-392 | Web TypeScript typecheck、定向 ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：固定注释浮层不再滚动，超长引用截断；ESC／外部点击关闭与直接评论生效；文件定位逐级展开树并以持久精确 Range 高亮。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-13 | FR-391 | Web TypeScript typecheck、定向 ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：文件注释卡片显示缩略文件名和精确起止行列；定位同一锚点时仍重新打开文件并保留 Range 高亮层。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-13 | FR-386 | Python 编译、Ruff、注释封套往返断言、Web TypeScript typecheck／ESLint／生产构建、Alembic head 与 `git diff --check` | PASS（静态／直接断言）：注释只随原生用户消息持久化，历史回显可恢复锚点／评论／ID；首条消息草稿刷新后保留注释；无注释 CRUD、无模型回复校验或服务端关联。数据库 pytest 在 Testcontainers 建库前因本机 Docker socket 缺失阻断，未记为通过。 |
| 2026-09-13 | FR-385 | Web TypeScript typecheck、定向 ESLint、当前源码 Vite 的会话引用 Playwright（1 passed）、Alembic head、`git diff --check` 与任务状态唯一性 | PASS：会话选区弹出评论输入，保存后立即显示引用 chip；chip 可展开原文和评论并定位高亮。会话／文件选区均为产品化按钮，且不再暴露无注释创建能力的静默引用降级。未修改 OpenHands、迁移、Runtime Provider、Docker 或远端环境。 |
| 2026-09-13 | FR-384 | Web TypeScript typecheck、定向 ESLint、Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态）：会话／文件选区只保留“添加到会话”，它会创建带评论的持久锚点；发送区用与既有引用一致的会话／文件引用 chip 展示、定位和编辑评论。未增加模型回复校验或服务端关联；未修改 OpenHands、Runtime Provider、Docker、迁移或远端环境。 |
| 2026-09-13 | FR-383 | Python Ruff format/check、`py_compile`、直接注释评论更新断言；Web TypeScript typecheck、定向 ESLint；Alembic head、`git diff --check` | PASS（静态／直接断言）：发送区可展开、定位会话／文件注释并行内编辑评论；回复卡片调用同一定位逻辑。评论 PATCH 只更新用户协作注释，未读取或校验模型回复。未修改 OpenHands、Runtime Provider、Docker、迁移或远端环境。 |
| 2026-09-13 | FR-382 | Python Ruff format/check、`py_compile`、直接运行时断言；Web TypeScript typecheck、定向 ESLint；Alembic head、`git diff --check` | PASS（静态／直接断言）：系统提示词定义协作注释 ID 锚点协议，用户消息携带序号、ID、锚点、选中文本和评论；前端只按已知 ID 宽松渲染，不引入模型回复校验。定向 pytest 因本机 Docker socket 缺失，Testcontainers PostgreSQL fixture 在业务断言前阻断，未记为通过。未修改 OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-13 | FR-380 | Web TypeScript typecheck、ESLint、production build、Playwright 定向产品流、`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：会话首屏和点击“跳到最新”改为按真实总高度即时定位，跳转后同一事件循环即断言位于末行；移除了会话轮次的虚拟高度估算，避免长历史第一次仅跳至中段。定向 Playwright 已收集，但本机 Web 服务未启动，访问 `127.0.0.1:5173` 被拒绝，未进入浏览器断言，未记为浏览器通过。未修改 API、数据库、Runtime Provider 或 OpenHands。 |
| 2026-09-13 | FR-379 | Web TypeScript typecheck、ESLint、production build、Playwright 定向产品流、`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：运行中会话在首屏最新窗口绘制后仍会请求更早历史，加载提示仅覆盖在途请求且完成后清除；产品流加入运行中历史分页和无波纹跳转按钮断言。定向 Playwright 已收集，但本机 Web 服务未启动，访问 `127.0.0.1:5173` 被拒绝，未进入浏览器断言，未记为浏览器通过。未修改 API、数据库、Runtime Provider 或 OpenHands。 |
| 2026-09-13 | FR-378 | Web TypeScript typecheck、ESLint、production build、Playwright 定向产品流、`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：流式渲染、内容尺寸观察和压缩状态改用可取消的即时贴底，不再启动会与上划竞争的自动平滑滚动；滚轮／触控捕获阶段立即中止残余动画并锁定历史视口。产品流改为真实鼠标滚轮路径后断言流式增量不夺回位置；完整执行仍在产品工作台前因本机 API／认证服务未启动而停留登录页，未执行该断言，未记为浏览器通过。未修改 API、数据库、Runtime Provider 或 OpenHands。 |
| 2026-09-13 | FR-377 | Web TypeScript typecheck、ESLint、production build、Playwright 定向产品流、`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：历史分页不再吞掉用户滚动；阅读锁仅在用户主动回到末行或点击浮层后才恢复自动跟随。生成中的浮层提升层级和对比度，保留脉冲与三点动画；顶部显示历史分页加载状态。产品流新增“流式输出期间上划阅读并跳回最新”的断言；完整执行在产品工作台前因本机 API／认证服务未启动而停留登录页，未执行该断言，未记为浏览器通过。未修改 API、数据库、Runtime Provider 或 OpenHands。 |
| 2026-09-13 | FR-376 | Web TypeScript typecheck、ESLint、production build、Playwright 用例收集、`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：工作区路径现在位于实时任务标签之前，标签高度收紧为 20px，不再作为右下角独立块贴近会话底线。悬停／键盘聚焦仍显示同一 OpenHands 任务快照，浮层改由左上方展开并提升到 composer 上方。产品流断言覆盖 DOM 顺序、20px 高度和悬停详情；本机 API／认证服务未运行，未执行完整浏览器场景。未修改 API、数据库、Runtime Provider 或 OpenHands。 |
| 2026-09-13 | FR-375 | Web TypeScript typecheck、ESLint、production build、Playwright 用例收集／定向执行、`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：实时任务摘要收紧为 24px 行内标签，与工作区路径共用输入区下方安全行；不再采用会压住底线的绝对定位。鼠标悬停或键盘聚焦摘要时，显示同一 OpenHands 任务快照的标题、状态和说明。已收集对应产品流用例；定向执行因本机 API 未运行、登录后等待“Agent 会话”导航入口装配超时，未进入任务预览断言，未记为通过。未修改 API、数据库、Runtime Provider 或 OpenHands。 |
| 2026-09-13 | FR-374 | Web TypeScript typecheck、ESLint、production build、Playwright 用例收集、`git diff --check` 与任务状态唯一性 | PASS（静态／构建）：完成回复上方的工作过程默认收起，摘要仍显示耗时与项目数；点击摘要可展开既有工具和活动详情。执行中过程仍默认展开，完成状态切换在布局阶段收起，避免视觉闪动。已收集对应产品流用例；本机 Web/API 服务未运行，未执行需完整产品栈的 Playwright 断言。未修改 API、数据库、Runtime Provider 或 OpenHands。 |
| 2026-09-13 | FR-372 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：提交审查标签与代码审查标签均显示仅含改动文件及其父目录的可折叠文件树。提交树叶子在当前标签按需读取相应 Git Diff，代码审查树叶子在当前标签切换既有 FileEditor Diff；未把未改动工作区文件混入树中。typecheck、lint、build 与空白检查通过；production build 仅报告既有 bundle 大小建议。 |
| 2026-09-13 | FR-371 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：已选 Git 提交由临时侧栏组件状态提升为工作区范围状态，并按仓库路径绑定。打开提交文件 Diff 后再次切回文件页签，重新挂载的侧栏恢复同一条提交详情与文件树；关闭 Diff 只清除局部文件选择。typecheck、lint、build 与空白检查通过；production build 仅报告既有 bundle 大小建议。 |
| 2026-09-12 | FR-365 | 受影响 Python Ruff check/format、`py_compile`、Pyright；Web TypeScript typecheck、ESLint、production build；`git diff --check` 与任务状态唯一性；完成态节点 Fork 定向 pytest | PASS（静态／构建）：完成态节点源会话仍无发送、改名、模型、控制或删除权限；每个 native Fork 清空节点绑定并按自身 locator 授予普通会话写入能力，且不会回写节点 Attempt。`CANCELLED` FlowRun／Attempt 继续拒绝 Fork。定向 pytest 已收集，但业务断言前因本机 Docker Unix socket 缺失、Testcontainers PostgreSQL 无法初始化而阻断，未伪记为通过。 |
| 2026-09-12 | FR-364 | OpenHands MessageEvent／FinishAction、协作认证定向 pytest（4 passed）；无 Docker fixture 的完成补登 pytest（1 passed）；受影响 Python Ruff check、`py_compile`；Web TypeScript typecheck、ESLint、production build；Alembic head、任务状态唯一性与 `git diff --check` | PASS（定向、静态与构建）：当前 active branch 的 agent MessageEvent 仅在 OpenHands 原生 `finished` 状态下作为 `ASSISTANT_MESSAGE` 正式完成身份投影，保留自身事件 ID，未使用 cursor 或文本猜测；FinishAction 路径保持。协作会话创建时恢复受控认证 native Secret 和仅变量名元数据，候选输出卡片不再要求 FinishAction 才渲染。完整 `test_runtime_wakeup.py` 的其余 5 项在 Testcontainers PostgreSQL fixture 初始化前因本机 Docker Unix socket 缺失阻断，未伪记为通过。 |
| 2026-09-12 | FR-363 | 连续记录详情／摘要删除过滤纯逻辑回归；受影响 Python Ruff format/check、`py_compile`、`git diff --check` 与任务状态唯一性 | PASS：两条列表入口均使用 `RunEvent.cursor` 构造已删除记录排除子查询，不再在摘要请求时引用不存在的 `RunEvent.id` 并返回 500；未迁移、删除或修改任何持久记录。 |
| 2026-09-12 | FR-354 | `test_runtime_contract.py`、`test_runtime_capabilities.py`；受影响 Python Ruff format/check、`py_compile`、`git diff --check`；结构化比较审计 | PASS（静态）：Server 版本、四包版本、commit/ref 变化不再阻断节点或会话；缺少必需 OpenAPI 路由、创建字段或工具仍明确拒绝。`rg` 与 ast-grep 未发现 FlowWeave 运行时代码中 OpenHands 版本／commit／ref 的相等性准入比较。完整数据库 pytest 因本机 Docker socket 缺失、Testcontainers fixture 初始化失败而未执行断言；Pyright 仅保留 `environments/application/service.py` 中 3 条未触及既有诊断。 |
| 2026-09-12 | FR-351 | Web TypeScript typecheck、ESLint、production build、`git diff --check`；本地 Vite 上 FlowRun 侧栏定向 Playwright | PASS：运行摘要、模式切换和操作栏不再随记录滚动；记录内容在独立滚动区展示，三种模式共用每页 5 条的分页。定向浏览器回归确认第 6 条记录仅在“下一页”后渲染，固定区域在内容滚动后位置不变。三条操作说明均已移除。生产构建仅报告既有的大 chunk 提示。 |
| 2026-09-12 | FR-342 | Web TypeScript typecheck、ESLint、production build、`git diff --check` | PASS（静态／构建）：根工作区仓库不再被前端的容器路径过滤排除；工作目录根及其子文件按最深包含仓库挂载 Git 历史。后端仓库发现与 `git_log` 已允许仓库根等于授权工作目录，故未改动 API 或授权边界。typecheck、lint、build 与空白检查通过；生产构建仅有既有的大 chunk 提示。 |
| 2026-09-12 | FR-341 | Web TypeScript typecheck、ESLint、production build、`git diff --check` | PASS（静态／构建）：代码／纯文本预览具备与内容行高同步的行号 gutter；Diff 导航通过当前可视边界计算最小滚动位移，目标可见时保持当前位置，不可见时平滑移入，并以 1.6 秒琥珀色行级高亮反馈。Markdown 富文本和选择引用保持原行为。typecheck、lint、build 与空白检查通过；生产构建仅有既有的大 chunk 提示。 |
| 2026-09-12 | FR-339 | Web TypeScript typecheck、ESLint、production build、`git diff --check`；当前源码 Vite 上 `product-flow.spec.ts` 目标 Playwright | PASS（静态／构建）：Diff 源文件导航只在目录分页逐层确认后才选中文件并请求预览，路径由已授权目录接口规范化，错误或已过期祖先会停止且不持续产生 404。typecheck、lint、build 与空白检查通过。目标 Playwright 已启动但在新增断言之前，登录后等待“Agent 会话”导航入口 120 秒超时；页面停留在登录页，未将其记为通过。 |
| 2026-09-12 | OPS-02 | `f37c91b` 远端预检；维护前后 Docker/文件系统、Container image、named volume、Workspace、Compose／`.env` SHA-256 对比；OPS-03 重新 dry-run／apply／post dry-run；Compose 健康、内外网 FlowWeave／Agent／FastGPT 入口 | PASS（生产维护）：预检目标为 `私有生产环境`、范围 `other`；280 个安全候选以 322 个精确 rollback tag 逐个 untag，释放 280 个 image ID，post dry-run 候选为 0。超过 7 天的 BuildKit cache 回收 13.01GB；root 可用空间由 77GB 升至 83GB。操作前后全部 Container image ID、15 个 named volume、Workspace 顶层目录、`deploy/compose.yaml` 与 `.env` 哈希完全一致；没有 `--force`、broad prune 或数据删除。`api`／`runtime-provider`／`stream-api` healthy，`worker`／`web` Up，migration 为 `Exited (0)`；内外网 `/flowweave/` 与 `/flowweave/agent` 为 200，`/login` 为 200，未认证 Flow API 为预期 401。 |
| 2026-09-12 | OPS-03 | Bash 语法、逐 tag 删除路径静态审查、help、确认参数拒绝、修复后生产 dry-run、`git diff --check` 与任务状态唯一性 | PASS（工具／生产只读）：修复后工具不再以 image ID 删除，也不使用 `--force`；每个候选会在变更前重新验证任意运行或已退出 Container 均未引用该 image，且所有当前 tags 仍为 FlowWeave rollback。生产 dry-run 固定 `私有生产环境`，识别 280 个候选、保护 36 个 image ID（30 个 Container 引用、6 个保留 rollback）；尚未删除任何资源，待 OPS-02 的重新预检和已授权执行。 |
| 2026-09-12 | OPS-01 | 维护脚本 Bash 语法、help、缺失确认 token／缺失 `--apply` 拒绝、生产 dry-run、运行及已退出 Container image 交叉核验、`--max-delete=1` fail-closed 演练、`git diff --check` | PASS（工具／生产只读）：`私有生产环境` 容量审计为 images 61.09GB（32.86GB reclaimable）、BuildKit 78.75GB（22.42GB reclaimable）、根分区 77GB 可用。脚本固定 `私有生产环境`，dry-run 识别 279 个纯 FlowWeave rollback、无任一 Container 引用的 image ID；36 个 image ID 受保护，其中 30 个由 Container 引用、6 个为两个仓库最新三份 rollback，当前 `remote-amd64` image 亦受保护。逐一交叉核验候选不含任何 `docker ps -aq` image ID。`--apply` 缺 token 被拒绝；带 token 的 `--max-delete=1` 在任何删除前因 279 > 1 fail-closed。未删除 image/cache/container/volume/network/Workspace；实际回收待 OPS-02 的明确删除授权。 |
| 2026-09-12 | FR-337 | 受影响 Python Ruff format/check、`py_compile`、唯一 Alembic head、任务状态唯一性、`git diff --check`；FlowRun 供应任务耗尽恢复 3 条定向 pytest | PASS（静态）：Ruff、语法、唯一 Alembic head `0114_runtime_sandbox_fk`、任务状态唯一性与空白检查通过。三条回归已收集，但均在业务断言前因本机 Docker Unix socket 缺失、Testcontainers PostgreSQL 无法启动而阻断，未伪记为通过。恢复严格限定为仍存在且可执行的 FlowRun、无 active generation 的唯一 `STARTING` Runtime、唯一 `PROVISIONING` generation 与同代、保持 `RUNNING` 意图且最后错误为 `SANDBOX_BACKEND_UNAVAILABLE` 的 Sandbox；以 `SKIP LOCKED` 逐层锁定，最多一次将原任务由 `DEAD` 恢复为额外 20 次预算的 `RETRY`，不创建资源／generation／Conversation。 |
| 2026-09-12 | FR-336 | 受影响 Python Ruff format/check、`py_compile`、严格 Pyright、唯一 Alembic head、`git diff --check`；FlowRun／Agent Workspace 初次供应的 Provider 503 → 同 generation 成功重试定向 pytest | PASS（静态）：Ruff、语法、Pyright `0 errors`、空白检查和唯一 Alembic head `0114_runtime_sandbox_fk` 通过。两条回归均已收集，但业务断言前因本机 Docker Unix socket 缺失、Testcontainers PostgreSQL 无法启动而阻断，未伪记为通过。FlowRun 现在只对持久 Runtime 的 `SANDBOX_BACKEND_UNAVAILABLE` 保留原 Sandbox／`PROVISIONING` generation；Agent Workspace 先持久化同一 Sandbox＋generation 意图，短暂失败保持 `STARTING` 并记录可恢复诊断，确定性 DomainError 仍使该资源／generation 收敛为删除／失败。远端部署必须确认现有 Runtime 不被重建，服务健康且无新的 generation churn。 |
| 2026-09-12 | FR-335 | 受影响 Python Ruff format/check、`py_compile`、唯一 Alembic head、`git diff --check`；两个 reconcile generation-reference 定向 pytest；远端首次 migration 失败后的数据库／服务只读核验 | PASS（静态／失败保护）：Ruff、语法、空白检查和唯一 Alembic head `0114_runtime_sandbox_fk` 通过。两个回归已收集，但均在业务断言前因本机 Docker Unix socket 缺失、Testcontainers PostgreSQL 无法启动而阻断，未伪记为通过。首次远端 migration 在 Alembic 写入 34 字符 revision ID 时被生产 `alembic_version.version_num VARCHAR(32)` 拒绝；PostgreSQL 事务型 DDL 已完整回滚，版本仍为 `0113_task_retention`、目标 FK 尚未建立，既有 API/Provider/Worker/Stream API 未替换且保持健康。修复将 revision 缩至 23 字符；后续部署必须确认 migration 后两个 generation ledger 的悬空引用均为 0，且两个命名 FK 均为 `ON DELETE SET NULL`。 |
| 2026-09-12 | FR-334 | 受影响 Python Ruff format/check、`py_compile`、唯一 Alembic head、`git diff --check`；replacement crash-takeover／duplicate-delivery／terminal-failure-isolation 定向 pytest | PASS（静态）：Ruff、语法、空白检查和唯一 Alembic head `0113_task_retention` 通过。新回归精确覆盖同一 task 的旧 durable lease 接管、不同 task 的 live lease no-op 与 terminal failure 不撤销另一 task lease。三条 pytest 已收集，但均在业务断言前因本机 Docker Unix socket 缺失、Testcontainers PostgreSQL 无法启动而阻断，未伪记为通过；远端发布不触发真实 Runtime replacement，以服务健康、无 replacement backlog 和现有 generation 账本保持收敛为验收。 |
| 2026-09-12 | FR-333 | 受影响 Python Ruff format/check、`py_compile`、唯一 Alembic head、`git diff --check`；PostgreSQL 并发 `enqueue` 定向 pytest | PASS（静态）：Ruff、语法、空白检查与唯一 Alembic head `0113_task_retention` 通过。实现以 PostgreSQL 原子 `ON CONFLICT DO NOTHING` 取代 read-then-insert，随后读取权威记录，不会改写既有 terminal/lease/error 状态。新增双 Session 并发回归已被收集，但在业务断言前因本机 Docker Unix socket 缺失、Testcontainers PostgreSQL 无法启动而阻断，未伪记为通过；远端发布只验证服务健康与既有 task ledger，不向生产投递人为构造的 worker task。 |
| 2026-09-12 | FR-332 | 受影响 Python Ruff format/check、`py_compile`、唯一 Alembic head、`git diff --check`；已停止 Runtime error-clear 定向 pytest | PASS（静态）：Ruff、语法、空白检查与唯一 Alembic head `0113_task_retention` 通过。新增回归精确覆盖 confirmed `STOPPED` observation 必须清除遗留 Provider 错误。两条定向 pytest 在 Testcontainers PostgreSQL fixture 初始化前因本机 Docker Unix socket 缺失阻断，未伪记为通过；远端部署需确认两个 `STOPPED` Runtime 的过时 `SANDBOX_BACKEND_UNAVAILABLE` 清除，且其容器、network、allocation 仍保留。 |
| 2026-09-12 | FR-331 | 受影响 Python Ruff format/check、`py_compile`、唯一 Alembic head、`git diff --check`；活跃／终态 network recovery 定向 pytest；`私有生产环境` Docker CLI state 输出探针 | PASS（静态／生产构造）：Ruff、语法、空白检查与唯一 Alembic head `0113_task_retention` 通过。生产只读探针确认活跃 Runtime 返回完整 `container-id|running`，终态 Runtime 返回 `container-id|exited`，与附着 container ID 的 prefix 校验匹配。三条定向 pytest 在 Testcontainers PostgreSQL fixture 初始化前因本机 Docker Unix socket 缺失阻断，未伪记为通过；远端部署须确认 6 个终态 network 的 platform client attachment 被收敛、两个活跃 Runtime network 保持三类 trusted client。 |
| 2026-09-12 | FR-330 | 受影响 Python Ruff format/check、`py_compile`、唯一 Alembic head、`git diff --check`；历史 existing/new/concurrent-create admission 定向 pytest | PASS（静态／构造）：Ruff、语法、空白检查与唯一 Alembic head `0113_task_retention` 通过。回归精确证明既有 Runtime 继续 owner/spec/网络/隔离校验而不重验当前基线，新 generation 与确定性名称竞争获得的 generation 均强制 strict admission。三条定向 pytest 在 Testcontainers PostgreSQL fixture 初始化前因本机 Docker Unix socket 缺失阻断，未伪记为通过；远端部署需确认活跃 `1.44.0` FlowRun Runtime 保持运行且账本收敛为 `RUNNING`、错误清除。 |
| 2026-09-12 | FR-329 | 受影响 Python Ruff format/check、`py_compile`、唯一 Alembic head、`git diff --check`；session advisory lock 泄漏回归 pytest | PASS（静态）：Ruff、语法、空白检查与唯一 Alembic head `0113_task_retention` 通过。新增回归以单槽连接池模拟 reentrant session lock，验证 reconcile 收尾不会把锁带回连接池。两条定向 pytest 在 Testcontainers PostgreSQL fixture 初始化前因本机 Docker Unix socket 缺失而阻断，未伪记为通过；远端部署须确认 advisory lock 清除，正常周期重新观察活跃 Runtime 并清除临时 Provider 错误。 |
| 2026-09-12 | FR-328 | 受影响 Python Ruff format/check、`py_compile`、唯一 Alembic head、`git diff --check`；历史终态 Runtime stop recovery 定向 pytest | PASS（静态）：Ruff、语法、空白检查与唯一 Alembic head `0113_task_retention` 通过。恢复只从终态 Run 与未停止 Runtime Session 的持久事实回补唯一 Runtime lane task，`SKIP LOCKED` 防止并发 Worker 重复投递；启动和 maintenance 复用同一恢复入口。定向 pytest 已启动，但在 Testcontainers PostgreSQL fixture 初始化前因本机 Docker Unix socket 缺失而阻断，未伪记为通过；远端部署需验证仅停止 6 个历史终态 Runtime、保留其外置状态，且不触及仍 ACTIVE 的 Run。 |
| 2026-09-12 | FR-327 | 受影响 Python Ruff format/check、`py_compile`、唯一 Alembic head、`git diff --check`；满 batch backlog cadence 定向 pytest | PASS（静态）：Ruff、语法、空白检查与唯一 Alembic head `0113_task_retention` 通过。满批时 cleanup 会在 60 秒后继续，非满批恢复每天一次；不改变终态过滤或 lease 安全边界。两条任务定向 pytest 在 Testcontainers PostgreSQL fixture 初始化前因本机 Docker Unix socket 缺失而阻断，未伪记为通过；远端验证确认当前过期 terminal count 为 0，故不会删除现有诊断记录。 |
| 2026-09-12 | FR-326 | 固定 OpenHands `30cf5832e` persistence path 源码取证；受影响 Python Ruff format/check、`py_compile`、唯一 Alembic head、`git diff --check`；persistence mount / HOME preparation 定向 pytest | PASS（静态／构造）：固定源码确认 `OH_PERSISTENCE_DIR` 替代 `~/.openhands` 根。Ruff、语法、空白检查与唯一 Alembic head `0113_task_retention` 通过；持久 Runtime mount 构造测试 3 条通过，证明只有 `/runtime/state/persistence` 是持久根，旧 HOME `.openhands` 由受限 tmpfs 覆盖。HOME preparation 1 条 pytest 在 Testcontainers PostgreSQL fixture 初始化前因本机 Docker Unix socket 缺失而阻断，未伪记为通过；远端部署验证需检查实际容器 mount/env 与 profile/provider 恢复。 |
| 2026-09-12 | FR-325 | 受影响 Python Ruff format/check、`py_compile`、唯一 Alembic head、`git diff --check`；终态 task retention 定向 pytest | PASS（静态）：Ruff、语法、空白检查与唯一 Alembic head `0113_task_retention` 通过。清理按 terminal state + cutoff + batch 选择，且 `SKIP LOCKED` 不与其他 Worker 维护事务争抢。定向 pytest 在 Testcontainers PostgreSQL fixture 初始化前因本机 Docker Unix socket 缺失而阻断，未伪记为通过；远端部署验证需覆盖过期终态 task 批次收敛与 active lease 未受影响。 |
| 2026-09-12 | FR-324 | 受影响 Python Ruff format/check、`py_compile`、唯一 Alembic head、`git diff --check`；Provider 临时不可达与恢复 observation 定向 pytest | PASS（静态）：Ruff、语法、唯一 Alembic head `0112_agent_fallback` 与空白检查通过。临时 `SANDBOX_BACKEND_UNAVAILABLE` 保留最后可信状态且不累积 cleanup backoff，确认运行的下一次 observation 清除错误。两条定向 pytest 在 Testcontainers PostgreSQL fixture 初始化前因本机 Docker Unix socket 缺失而阻断，未伪记为通过；远端真实 Docker Provider 部署验证需覆盖 503 后 ledger 收敛、无替换及 Conversation/state 保留。 |
| 2026-09-12 | FR-323 | 受影响 Python Ruff format/check、`py_compile`、`git diff --check`；取消 Run → cancel task → terminal Runtime stop Worker 定向 pytest | PASS（静态）：Ruff、语法与空白检查通过，终态停止 task 处于 Runtime lane 且不与 cancel 并发。定向 pytest 在 Testcontainers PostgreSQL fixture 初始化前因本机 Docker Unix socket 缺失而阻断，未伪记为通过；远端部署将在真实 Docker Provider 上验证停止容器、保留 allocation/state 与重复 task 幂等。 |
| 2026-09-12 | FR-322 | 受影响 Python Ruff format/check、py_compile、Alembic unique head、git diff --check；Sandbox/Provider 网络重接定向 pytest | PASS（静态）：Ruff 与语法检查通过，唯一 Alembic head 为 0112_agent_fallback，空白检查通过。恢复循环会从 Docker network inspect 的成员表跳过已附着 client，只连接缺失 container ID，避免每 10 秒重复 Docker 调用和日志。三条定向 Sandbox pytest 在业务断言前因本机 Docker Unix socket 缺失、Testcontainers PostgreSQL fixture 无法启动而阻断，未伪记为通过；远端部署后以实际旧 Runtime 私网连接和会话读取验证。 |
| 2026-09-12 | FR-321 | 远端预检（私有本地配置）；不可变源码 archive SHA 校验；所有受影响 `linux/amd64` 镜像构建与 image inspect；实际 Runtime `contract_check.py`；实际 PostgreSQL migration `0110_candidate_output_set_owner → 0111_env_runtime_caps → 0112_agent_fallback`；同一平台镜像强制重建 `runtime-provider/api/worker/stream-api` 与 Web；Compose 健康、两个服务内 `/health`、内外网带前缀 FlowWeave / Agent 路由、未认证 Flow API 与 FastGPT `/login` 请求 | PASS：固定 Runtime image `a2c3f865…` 和平台 image `9d9d40d9…` 均为 `linux/amd64`；镜像内固定 source commit、四包 `1.47.0` 与全部 1.47 增强契约通过。Migration 退出码 0，`api`、`runtime-provider` healthy，`worker`、`stream-api`、`web` Up；`/flowweave/`、`/flowweave/agent` 和 `/login` 返回 200，内外网 `/flowweave/api/v1/flows` 返回预期 401。未创建真实用户模型调用或有状态 FlowRun，因此外部额度耗尽 fallback 与真实 conversation replacement 未伪记为生产调用通过。无 CURRENT、READY 或后续切片。 |
| 2026-09-12 | FR-320 | 固定 `30cf5832e` 的 `FallbackStrategy`、hard-quota retry exclusion 与 profile router 源码取证；扩展镜像 `contract_check.py`；新增冻结策略 schema、binding tamper fail-closed、provider resolution 与 Runtime profile payload pytest；`test_model_fallback_policy.py` + `test_openhands.py`（135 passed）、Web TypeScript typecheck 与 ESLint、受影响 Python Ruff/check、`py_compile`、`uv lock --check`、Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：仅 FlowRun 自动启动的显式冻结策略可使用上游 profile-based fallback；未配置时不静默换模，损坏冻结策略与失效 provider/model 均拒绝继续执行。上游 hard quota 直接越过 retry backoff 并按有序 profile 尝试；Runtime profile 名按 fallback 身份稳定复用，避免按 Attempt 耗尽上游 profile 上限。唯一 Alembic head 为 `0112_agent_fallback`，无 CURRENT，FR-321 为唯一 READY。Docker daemon 不可用，故镜像内 `contract_check.py`、真实 hard-quota fallback、动态 Runtime、迁移实跑、Testcontainers provider/automatic-run 集成与 E2E 未执行且未记为通过。 |
| 2026-09-12 | FR-319 | 固定 `30cf5832e` 的 Dockerfile／`BuildOptions.install_capabilities` 源码取证；扩展镜像 `contract_check.py`；新增 capability canonicalization、官方构建输入、manifest drift 与冻结版本不一致 pytest；`test_runtime_capabilities.py`（9 passed）、Web TypeScript typecheck 与 ESLint、受影响 Python Ruff/check、`py_compile`、`uv lock --check`、Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：Environment Version 在发布起点冻结可选 `browser`／`vscode`／`docker` 集合，空集合为最小 Runtime；只有规范化集合生成的 OpenHands `INSTALL_CAPABILITIES` 与 `source`/`source-minimal` target 能进入正式构建，结果以 label/manifest 和版本字段互相校验。当前源码归档 SHA gate 已与 1.47 lock 一致。唯一 Alembic head 为 `0111_env_runtime_caps`，无 CURRENT，FR-320 为唯一 READY。Docker daemon 不可用，故镜像内 `contract_check.py`、真实 dynamic image build／target 内容、Runtime Provider publish、迁移实跑、Testcontainers Environment pytest 及 E2E 未执行且未记为通过。 |
| 2026-09-12 | FR-318 | 固定 `30cf5832e` 的 nested-repository ancestry 与 local-source repo_path containment 源码取证；扩展镜像 `contract_check.py`；新增 direct Git source/commit/repo_path frozen-coordinate pytest；`test_plugin_resolver.py`（16 passed）、受影响 Python Ruff format/check、`py_compile`、`uv lock --check`、Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：上游 local source 子路径会正确组合，`..` 或符号链接逃逸均拒绝；FlowWeave 继续不将本地 source 暴露为治理输入。直接 Git resolver 不能改写 source、完整 commit 或 repo_path，Marketplace 仍可按其已冻结 catalog 解析到独立且 allowlisted 的 immutable Plugin Source。唯一 Alembic head 为 `0110_candidate_output_set_owner`，无 CURRENT，FR-319 为唯一 READY。Docker daemon 不可用，故镜像内 `contract_check.py`、真实 isolated resolver／local symlink probe、Testcontainers architecture pytest 和 E2E 未执行且未记为通过。 |
| 2026-09-12 | FR-317 | 固定 `30cf5832e` 的 FastMCP OAuth refresh 与 subscription pre-flight 源码取证；扩展镜像 `contract_check.py`；新增 Provider Runtime credential predicate pytest；`test_provider_preflight.py` + `test_openhands.py`（132 passed）、受影响 Python Ruff format/check、`py_compile`、`uv lock --check`、Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：镜像锁定 FastMCP `3.4.5` 并拒绝回退至 `3.2` 以下；subscription pre-flight 恢复路径受固定源码合同保护。FlowWeave 不实现并行 token refresh，仅维持 encrypted Secret Reference/CAS/read-at-use 边界；Provider 仅在已连接、拥有可刷新 Runtime credentials 与启用默认模型时可被选择，直接 Runtime request 同样 fail closed。唯一 Alembic head 为 `0110_candidate_output_set_owner`，无 CURRENT，FR-318 为唯一 READY。Docker daemon 不可用，故镜像内 `contract_check.py`、真实 OAuth expiry refresh、subscription Runtime pre-flight、Provider docker exec、Testcontainers architecture pytest 与 E2E 未执行且未记为通过；架构 pytest 收集的 29 项均因 Docker socket 缺失而在 Testcontainers PostgreSQL fixture setup 失败。 |
| 2026-09-12 | FR-316 | 固定 `30cf5832e` 的 ConversationService stored preference stamp 与 `LocalConversation` project-memory loader 源码取证；扩展镜像 `contract_check.py`；新增冻结 policy 的 Snapshot hold/resolve/materialize 与 scope gate adapter pytest；`test_openhands.py` + `test_runtime_persistence.py`（130 passed）、受影响 Python Ruff format/check、`py_compile`、`uv lock --check`、Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：FlowRun Attempt 与 Conversation 只在 frozen policy 的对应 scope 启用正式 `load_memory`，且只在 source ref 被当前 Snapshot hold、digest 校验并只读物化到实际 working directory 后才启用。协作会话 reload 后若原生会话丢失会用同一 bundle 重建；native fork 继承相同 working directory/config。Agent Workspace 即使上游 stored preference 覆盖显式关闭，也由 readonly empty persistence-memory 与 project-memory mounts 同时阻断 ambient 和 project 的非冻结 Memory。唯一 Alembic head 为 `0110_candidate_output_set_owner`，无 CURRENT，FR-317 为唯一 READY。Docker daemon 不可用，故镜像内 `contract_check.py`、真实 `load_memory` create/reload/fork、Provider docker exec、Testcontainers 集成与 E2E 未执行且未记为通过。 |
| 2026-09-12 | FR-315 | 固定 `30cf5832e` 的 async-step user-message rescan 和 stream idle heartbeat 源码取证；扩展镜像 `contract_check.py`；运行中消息 gate、正式 user append timeout pytest；`test_openhands.py`（125 passed）、受影响 Python Ruff format/check、`py_compile`、`uv lock --check`、Alembic head、固定源码断言、`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：运行中只有 `running/executing` 可向 OpenHands 正式追加 user event，当前原生 turn 不会被平台 interrupt、重绑或复制；确认/停止/暂停态仍拒绝。仅 streaming delta 时由上游 Event Service 维持其 idle clock，FlowRun Runtime 本身仍没有控制面 idle 回收。唯一 Alembic head 为 `0110_candidate_output_set_owner`，无 CURRENT，FR-316 为唯一 READY。Docker daemon 不可用，故镜像内 `contract_check.py`、真实 async LLM/tool step 消费、长流 idle eviction、Provider docker exec、Testcontainers 会话集成和 E2E 验证未执行且未记为通过。 |
| 2026-09-12 | FR-314 | 固定 `30cf5832e` 的 `EventLog` marker/append 和 session-socket replay 源码取证；扩展镜像 contract_check marker 断言；新增长会话 active cursor 与 legacy fork 分支页数预算 pytest；`test_openhands.py`（120 passed）、受影响 Python Ruff format/check、`py_compile`、`uv lock --check`、Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：普通上游 append 通过 marker 避免按长度目录扫描；FlowWeave 只在请求内按正式 id 回溯，最多读取 8 × 100 个原生 Event，超限 fail closed 并不持久化 sequence/cursor。显式历史分页、授权 durable replay 及 Provider fan-out 的既有上限保持不变。唯一 Alembic head 为 `0110_candidate_output_set_owner`，无 CURRENT，FR-315 为唯一 READY。Docker daemon 不可用，故固定镜像内 contract_check、真实长会话 append/replay/backpressure、Provider docker exec、Testcontainers 和端到端压力验证未执行且未记为通过。 |
| 2026-09-12 | FR-313 | 固定 `30cf5832e` session socket、Event Service 与 StreamContext 源码取证；新增 remote/directed session-socket durable replay、cursor、exclusive `after_seq`、派生认证与 Provider 请求 nonce 测试；`test_openhands.py`（118 passed）、受影响 Python Ruff format/check、`py_compile`、Web TypeScript typecheck、ESLint、`uv lock --check`、Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：浏览器只在活跃订阅 closure 保留 sequence，并通过 FlowWeave 授权 Relay 请求 durable suffix；Runtime endpoint、session key、原始 envelope/reasoning 和游标均不暴露或持久化。session replay Relay 不共享，避免后来订阅者错过已发送历史；live Relay 保持有界 fan-out，慢消费者继续被断开并可凭正式 `after_seq` 恢复。唯一 Alembic head 为 `0110_candidate_output_set_owner`，无 CURRENT，FR-314 为唯一 READY。Docker daemon 不可用，故真实 Runtime socket 的 replay/backpressure、Provider `docker exec` relay、镜像内 `contract_check.py`、Testcontainers 与端到端浏览器断连重连未执行且未记为通过。 |
| 2026-09-12 | FR-312 | 固定 `30cf5832e` 的 `StreamContext`、Event Service、legacy/session socket 源码取证；新增 attempt/order/abort/durable-id/Relay-end 测试；`test_openhands.py`（116 passed）、Python Ruff format/check、`py_compile`、Web TypeScript typecheck、ESLint、Alembic head、`uv lock --check`、`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：短暂流 slot 仅接受正式 stream identity，重试不会拼接旧文本，隐藏 reasoning 不能越过安全投影，abort、durable event 与 Relay 正常结束均清除浏览器短暂 slot；状态没有进入平台持久层。唯一 Alembic head 为 `0110_candidate_output_set_owner`，无 CURRENT，FR-313 为唯一 READY。Docker daemon 不可用，故真实 Runtime Relay、socket 断连/重试、镜像内 contract_check、session-socket backpressure/replay 及 Testcontainers 集成验证未执行且未记为通过。 |
| 2026-09-12 | FR-311 | 固定 `30cf5832e` 的 `EventLog.append`、Event Service 及 session socket 源码取证；新增 EventLog durable-sequence 合同探针、活动 HEAD cursor 对账的 detached-branch、跨页和 missing-anchor pytest；`test_openhands.py`（114 passed）、Ruff format/check、`py_compile`、Alembic head、`uv lock --check`、`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：正式 event id/parent id 仍是唯一 Conversation 身份；FlowWeave 只在请求内用锚点投影当前 OpenHands HEAD 的 descendants，孤立/过期 FinishAction 不能跨支对账。上游 EventLog 的正式 index 只为 durable replay 契约，不被平台持久化；`/sockets/session` 留待 FR-313 的授权 Relay。唯一 Alembic head 为 `0110_candidate_output_set_owner`，无 CURRENT，FR-312 为唯一 READY。Docker daemon 不可用，镜像内 `contract_check.py`、真实断连／session-socket replay、replacement 与 Testcontainers 集成验证未执行且未记为通过。 |
| 2026-09-11 | FR-310 | 固定 `30cf5832e` 的 `sanitized_env`／SDK literal redaction 探针；新增 secret projection/log filter pytest；完整无 Docker OpenHands adapter、Runtime contract/persistence 定向 pytest（123 passed）；Ruff format/check、`py_compile`、Alembic head、`uv lock --check`、直接架构源码 smoke、`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：子进程环境只保留普通变量与 `AI_AGENT`，不会取得 Runtime 持久化或会话密钥；模型文本、Tool Observation、嵌套环境、`sk-oh-*` 与 Provider 日志均经第二层脱敏。唯一 Alembic head 为 `0110_candidate_output_set_owner`，无 CURRENT，FR-311 为唯一 READY。Docker daemon 不可用，镜像内 `contract_check.py`、真实 Agent 子进程／tmux 日志、Relay/Provider 运行态及 Testcontainers 架构 pytest 未执行且未记为通过。 |
| 2026-09-11 | FR-309 | 固定 `30cf5832e` 源码确认 `OH_PERSISTENCE_DIR` 全根契约；无 Docker 的 1.47 SDK `LLMProfileStore` 路径探针；`test_runtime_contract.py` 与新增 `test_runtime_persistence.py`（8 passed）；受影响 Ruff format/check、`py_compile`、Alembic head、`uv lock --check`、`git diff --check` 与任务状态唯一性 | PASS（静态／定向）：Runtime 命令仅挂载 `state/persistence → /runtime/state/persistence`，不再挂载 HOME `.openhands` child；默认 Profile 与 Provider Connection 都落到该唯一 root。唯一 Alembic head 为 `0110_candidate_output_set_owner`，无 CURRENT，FR-310 为唯一 READY。Docker daemon 不可用，故镜像内 `contract_check.py`、真实 smoke／generation replacement 和依赖 Testcontainers 的既有 sandbox pytest 都未执行且未记为通过。 |
| 2026-09-11 | FR-308 | 固定 commit/describe；codeload archive SHA-256、四包版本、`uv lock --check`、source fetch/provenance 与 fork condenser overlay；`test_runtime_contract.py`；受影响 `py_compile`／Ruff；Alembic head；任务状态唯一性与 `git diff --check` | PASS（无 Docker lane）：上游精确点为 `v1.47.0-4-g30cf5832e`，source/provenance 与四包 `1.47.0` 一致，overlay 成功应用；契约测试 7 passed。唯一 Alembic head 为 `0110_candidate_output_set_owner`，FR-309 为下一 READY、无 CURRENT。Docker daemon 不可用，故 linux/amd64 Runtime image build、镜像内 `contract_check.py` 与 Testcontainers 相关 architecture/Environment/Hook/Plugin pytest（126 个 setup error）均未执行且未记为通过；定向 Pyright 亦因当前解析环境无法解析已安装的 SQLAlchemy 等依赖而产生既有大量 unknown/import diagnostics，未据此归因于本升级。 |
| 2026-09-11 | FR-307 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：工作区标签位于发送框下方，composer/标签悬浮而不参与主面板 Grid 排版；会话内容延伸至发送框边界，不再在其上方预留空白。运行中的会话有成功正式工具结果产生文件修改时，发送框上方显示可点击的增删行摘要并直接进入改动审查，停止、完成或暂停后隐藏；相对路径复制、成功反馈与普通箭头光标保持不变；无 `CURRENT`。production build 仅报告既有大 chunk 提示。 |
| 2026-09-11 | FR-306 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：工作区标签仍可点击复制相对路径，悬停不再显示带绿色加号的复制光标；无 `CURRENT`。production build 仅报告既有大 chunk 提示。 |
| 2026-09-11 | FR-305 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：点击当前工作区标签仅复制相对根工作区路径，复制成功提供短暂可见与无障碍反馈；无 `CURRENT`。production build 仅报告既有大 chunk 提示。 |
| 2026-09-11 | FR-304 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：工作区标签整体向右移动 24px 至指定区域；无 `CURRENT`。production build 仅报告既有大 chunk 提示。 |
| 2026-09-11 | FR-303 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：详情恢复短 Hash 并移除重复的提交者／提交时间；提交树默认完整展开，长路径不再截断而是在明确可见的横向滚动条中查看；无 `CURRENT`。production build 仅报告既有大 chunk 提示。 |
| 2026-09-11 | FR-302 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：输入区上方工作区标签内缩至 composer 直线内容区，不再对齐圆角外沿；无 `CURRENT`。production build 仅报告既有大 chunk 提示。 |
| 2026-09-11 | FR-301 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：右侧概览不再显示当前工作区／运行环境；输入框上方只显示当前工作区名称，悬停提示相对根工作区路径；无 `CURRENT`。production build 仅报告既有大 chunk 提示。 |
| 2026-09-11 | FR-300 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：Git 提交树仅初始展开首层，目录整行／箭头均可开合，深层文件不再因全量展开被挤出面板；详情仅显示短 Hash，返回为带无障碍标签的图标按钮；无 `CURRENT`。production build 仅报告既有大 chunk 提示。 |
| 2026-09-11 | FR-299 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：Git Diff 的统一／并排控制按审查页签样式横向呈现，不会堆叠为纵向按钮；无 `CURRENT`。 |
| 2026-09-11 | FR-298 | Web ESLint、TypeScript typecheck、production build、`git diff --check` 与任务状态唯一性 | PASS：持久化恢复的空“改动审查”页签不再解引用缺失变更的 `id`；会话刷新保持既有安全空态和后续事件加载行为。production build 仅报告既有大 chunk 提示；无 `CURRENT`。 |
| 2026-09-11 | FR-297 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：Git 详情返回与统一／并排控制使用同一紧凑描边、圆角、绿色情境反馈；无 `CURRENT`。 |
| 2026-09-11 | FR-296 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：提交详情返回按钮位于标题左侧，保留返回历史行为与无障碍标签；无 `CURRENT`。 |
| 2026-09-11 | FR-295 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：关闭中间 Git Diff 页签会清除侧栏文件选中及已打开缓存；再次点击同一提交文件可重新打开 Diff。无 `CURRENT`。 |
| 2026-09-11 | FR-294 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：Git 侧栏只随最后直接点击的单一路径显示，已排除根／工作目录容器仓库；`repos`、`repositories.md` 等普通路径不再显示，独立子仓库及其内部文件仍可显示。生产构建仅报告既有大 chunk 提示；无 `CURRENT`。 |
| 2026-09-11 | FR-293 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：Git 侧栏可见时，文件树／分隔条／预览只占三列，预览区直接铺至右栏左边，不再存在重复的第四列空白。生产构建仅报告既有大 chunk 提示；无 `CURRENT`。 |
| 2026-09-11 | FR-292 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：Git 侧栏只在当前文件树选中的路径位于最深匹配 Git 仓库时出现，其他路径的中间工作区不再保留右栏空白。点击提交文件后，中间页签以带行号、增删高亮且可切换统一／并排的结构化 Diff 展示补丁；无 `CURRENT`。生产构建仅报告既有大 chunk 提示。 |
| 2026-09-11 | FR-291 | Web TypeScript typecheck、ESLint、production build、`git diff --check` 与任务状态唯一性 | PASS：提交详情不再占用中间展示区；右侧详情层承载目录树和完整元数据，点击其中一个文件才在中间打开该文件的 Git Diff。当前选中目录的仓库范围保持不变；无 `CURRENT`。 |
| 2026-09-11 | FR-290 | Web TypeScript typecheck、ESLint、`git diff --check` 与任务状态唯一性 | PASS：Git 历史只由当前文件树选中路径的最深层所属仓库决定；没有匹配时不请求历史并引导选择目录。无 `CURRENT`。 |
| 2026-09-11 | FR-289 | Web ESLint、TypeScript typecheck、production build；受影响 Python Ruff/check、`py_compile`；三提交（含多行 message、目录文件）直接 smoke、Alembic head、任务状态唯一性与 `git diff --check` | PASS：中间 Git 审查不再请求或显示原始 Diff；上部以可展开目录树呈现文件，下部显示完整提交信息，两区可上下拖拽。详情接口返回完整 message、作者／提交者邮箱及 ISO 时间；三提交直接 smoke 覆盖这些字段。定向 pytest 已收集，但全局 Testcontainers fixture 在本机 Docker daemon 不可用时于断言前阻断，未伪记为通过。唯一 Alembic head 为 `0110_candidate_output_set_owner`，无 `CURRENT`。 |
| 2026-09-11 | FR-288 | Web ESLint、TypeScript typecheck、production build；受影响 Python Ruff/check、`py_compile`；三提交历史与详情／Diff 直接 smoke、Alembic head、任务状态唯一性与 `git diff --check` | PASS：当前授权工作区内的仓库可切换，选择提交后在中间“提交审查”页签浏览文件与 Diff。Git 历史使用 NUL 记录边界，连续三条提交均可回读详情与首个文件 Diff；不依赖数据库的直接 smoke 通过。定向 pytest 已收集，但全局 Testcontainers fixture 在本机 Docker daemon 不可用时于断言前阻断，未伪记为通过。唯一 Alembic head 为 `0110_candidate_output_set_owner`，无 `CURRENT`。 |
| 2026-09-11 | FR-287 | Web TypeScript typecheck；受影响 Web ESLint；production build；受影响 Python 静态检查；`git diff --check` 与任务状态唯一性 | PASS：右键产品菜单不再显示快捷键；关闭当前窗格改为后端受管 `kill-pane`，不会将 `Ctrl B`、`:` 或 `y` 注入 PTY。tmux 原生菜单不再与 Chrome 菜单或 MouseMove 协议竞争。定向 Playwright 因既有工作区初始化长时间无响应而中止，未将其记为通过。 |
| 2026-09-11 | FR-286 | Web ESLint、TypeScript typecheck、production build、`git diff --check` 与任务状态唯一性 | PASS：仅在同轮过程块与最终回复之间显示低对比度横线，过程／最终回复边界清晰且不干扰无过程和进行中的会话。 |
| 2026-09-11 | FR-285 | Web ESLint、TypeScript typecheck、`git diff --check` 与任务状态唯一性 | PASS：实际生效的工作台壳层中栏标题轨道与左侧操作区、右侧环境信息区均为 64px，三栏底部分隔线对齐。 |
| 2026-09-11 | FR-284 | Web ESLint、TypeScript typecheck、production build、`git diff --check` 与任务状态唯一性 | PASS：Agent 工作台内会话内容列与底部 composer 使用同一 860px 居中宽度，会话区保留 16px 两侧空白；通用会话页面与只读弹窗不受影响。 |
| 2026-09-11 | FR-283 | Web TypeScript typecheck；受影响 Web ESLint；production build；`git diff --check` 与任务状态唯一性 | PASS：浏览器菜单抑制改至 document 捕获阶段，覆盖 xterm canvas 的内部事件处理顺序；仅限当前终端 DOM 子树且不停止传播。 |
| 2026-09-11 | FR-282 | Web TypeScript typecheck；受影响 Web ESLint；production build；`git diff --check` 与任务状态唯一性 | PASS：过程文本与最终回复同级呈现，工具调用收敛为低对比度辅助信息，工具和文件变更路径按当前绑定工作目录相对显示。Agent 工作区终端新增浏览器右键默认行为回归断言；同一保护覆盖 FlowRun Runtime 和环境配置终端，且不阻断 xterm/tmux 右键事件。Web typecheck、受影响 ESLint、production build 和 whitespace 检查通过。定向 Playwright 因本机既有页面状态阻塞未完成，未伪记为通过。 |
| 2026-09-11 | FR-281 | Web ESLint、TypeScript typecheck、production build、`git diff --check` 与任务状态唯一性 | PASS：共享会话 Surface 的工作过程与最终回复使用相同 14px 正文字号，折叠状态保留；删除活动列表左侧竖线和缩进。长 Shell 命令、文件路径和普通过程标题均在会话列内单行省略，不会撑入右侧工作区；工具摘要额外采用可收缩标题／固定状态网格，展开后仍可完整查看命令／结果。未修改 OpenHands 事件、会话传输、Runtime、迁移或后端合同。 |
| 2026-09-11 | FR-280 | Web ESLint、TypeScript typecheck、production build、`git diff --check` 与任务状态唯一性 | PASS：带部署前缀的活动 `/agent/conversations/:bindingId` 在入口脚本变更、30 秒部署探测或窗口重新获得焦点时不再触发全页 `window.location.reload()`；实时过程保留在浏览器内存直至 OpenHands 写入正式事件。其它路由继续按既有版本探测刷新。Web lint/typecheck/build 与 whitespace 检查通过；未新增迁移。 |
| 2026-09-11 | FR-279 | 受影响 Python Ruff/格式、`py_compile`；Web ESLint、TypeScript typecheck、production build；`git diff --check`；终态节点会话定向 pytest | PASS（静态与构建）：终态节点入口保留只读会话，服务端继续拒绝会话写入；终端和受限工作区文件新建/删除使用独立授权路径。Ruff、格式、语法、Web lint/typecheck/build 与 whitespace 通过。4 条定向 pytest 已收集，但均在业务断言前因本机 Docker Unix socket 缺失、Testcontainers PostgreSQL 无法创建而阻断，未伪记为通过。无迁移、无 `CURRENT`。 |
| 2026-09-11 | FR-278 | OpenHands 适配器定向 pytest；受影响 Python Ruff/格式、`py_compile`、Alembic head；Web ESLint、TypeScript typecheck、production build、`git diff --check` | PASS（本地）：OpenHands/LiteLLM 原生请求统一使用 120 秒超时、3 次重试和既有退避；FlowWeave 不再以计时器控制会话。上游 `BadGatewayError`/502 HTML 仅以“模型服务暂时不可用”呈现，用户界面不显示 LiteLLM、网关 HTML 或错误码。远端发布与验证按绑定 commit 单独执行。 |
| 2026-09-10 | FR-277 | 门禁问答与调整会话定向 Playwright（1 passed）；首次创建、连续修订与幂等命令结果直接回归（3 passed）；Web TypeScript typecheck、受影响 ESLint、production build；受影响 Python Ruff format/check、`py_compile`；Alembic head、任务状态唯一性与 `git diff --check` | PASS：确认弹窗明确说明成功后自动进入新会话；请求期间按钮禁用并显示创建／进入状态及阶段提示；成功后使用服务端返回的安全 binding ID 直接进入新调整会话。命令首次创建和同幂等键重放均返回同一 binding，不暴露 OpenHands locator；历史动作缺失 binding 时可按当前 Attempt 作用域恢复。唯一 Alembic head 为 `0110_candidate_output_set_owner`，无 `CURRENT`。 |
| 2026-09-10 | FR-276 | 门禁问答摘要定向 Playwright（1 passed）；共享 DTO 分叉与连续修订直接回归（2 passed）；Web TypeScript typecheck、受影响 ESLint、production build；受影响 Python Ruff format/check、`py_compile`；Alembic head、任务状态唯一性与 `git diff --check` | PASS：门禁详情固定呈现两条可点击问答摘要，提问使用安全展示内容、回复使用最终 Agent 消息，工具过程不嵌入详情，全文按记录独立打开。调整分叉从共享 DTO 的 binding ID 在服务端作用域解析 OpenHands 会话 ID，不向 Web 暴露内部 locator。常规定向 pytest 已启动但在业务断言前受本机 Docker socket 缺失、Testcontainers PostgreSQL 无法创建而阻断；两条不依赖数据库的目标回归通过直接执行验证。唯一 Alembic head 为 `0110_candidate_output_set_owner`，无 `CURRENT`。 |
| 2026-09-10 | FR-275 | OpenHands 适配器 pytest（111 passed）；受影响 Python Ruff/format、`py_compile`、Alembic head 与 `git diff --check`；Web ESLint、TypeScript typecheck、production build | PASS（静态、适配器与构建）：OpenHands LLM payload 保持 `num_retries=3` 和原退避，但 `timeout=null`；FlowWeave 在用户事件后登记 120 秒持久 watchdog，只有该正式 event 仍为 native active leaf 且会话仍为 `running/executing` 时才调用原生 interrupt，确认 `paused` 后投影为可继续状态。会话只提示“模型响应超时，已暂停。OpenHands 会话连接正常。你可以点击‘继续’重试。”，不显示“多少秒未收到事件”，不自动继续或重放消息；FlowRun 节点同步 CAS 投影为 `PAUSED`。新增 watchdog 定向 pytest 受本机 Docker daemon 不可用阻塞：Testcontainers PostgreSQL fixture 在断言前失败，未伪记为通过。 |
| 2026-09-10 | FR-274 | Web ESLint、TypeScript typecheck、production build、`git diff --check`；Agent Workspace 定向 Playwright | 静态与构建 PASS：异常终止仅在 OpenHands 连续明确返回 `ready + idle/completed/stopped` 且本轮未见正式终止事件时收敛浏览器临时运行态，四秒保护窗口避免刚接受消息时的启动竞态。定向 Playwright 未进入新增断言：本地 Vite 服务显示登录页，既有长用例在等待“Agent 会话”导航按钮时达到 120 秒上限；该环境认证前置条件与本切片无关，未伪记为通过。 |
| 2026-09-10 | FR-272 | Agent Workspace resume 定向 pytest；受影响 Python Ruff format/check、`py_compile`、Alembic head、任务状态唯一性与 `git diff --check` | 静态检查 PASS：Ruff、格式、Python 编译、唯一 Alembic head `0110_candidate_output_set_owner` 与 whitespace 检查通过。`tests/test_agent_workspaces.py` 已实际启动，但全部 68 项均在 Testcontainers PostgreSQL fixture 初始化阶段因本机 Docker Unix socket 缺失失败，新增 resume 回归尚未进入断言，未记为测试通过。 |
| 2026-09-10 | FR-273 | 受影响 Python `py_compile`、Ruff format/check、历史／交互 lane 直接隔离 smoke；受影响 Web ESLint、TypeScript typecheck、production build；Compose 渲染、Alembic head、任务状态唯一性与 `git diff --check` | PASS（静态、构建与直接冒烟）：节点与独立 Agent 会话的旧 `history_cursor` 页进入独立单并发数据库／线程 lane，交互事件、`input-readiness` 与确认读取不会再被历史预取耗尽。首屏在最新窗口有未完成正式用户事件时维持“正在处理”，仅在 OpenHands 明确返回 `paused` 后显示继续；旧页只在原生运行态确认空闲后异步预取。Python 编译、Ruff、受影响 Web ESLint、Web typecheck/build、Compose 渲染、唯一 Alembic head、任务状态与 whitespace 检查通过；直接 lane smoke 证明被阻塞的历史读取不阻塞交互读取。`tests/test_http.py` 定向 pytest 在断言前因本机 Docker Unix socket 缺失、Testcontainers PostgreSQL 无法启动而阻断，未伪记为通过。 |
| 2026-09-10 | FR-269 | OpenHands 完成身份定向 pytest；无需 Docker fixture 的 Runtime 投影／重复完成／人工对账定向 pytest；受影响 Python Ruff format/check、`py_compile`；Web typecheck、受影响 Web ESLint、production build；Alembic head、任务状态唯一性与 `git diff --check` | PASS：OpenHands 适配器将 FinishAction ID 与 finish observation leaf cursor 分离；缺失历史 FlowWeave 投影标记不再阻断新的正式 FinishAction，重复同一 ID 仍不重放。对账命令仅接受受阻 Attempt 的当前活跃正式完成，写入原因/FinishAction ID 审计并复用 Artifact/Candidate/END Gate 投影；没有人工路径、事件 ID 或文件路径旁路。`test_openhands.py` 为 111 passed，独立 Runtime 定向为 3 passed；完整 Runtime pytest collection 的 21 个数据库 fixture 在断言前受本机 Docker socket 缺失阻断，未伪记为功能失败。唯一 Alembic head 为 `0109_hook_capabilities`；Web 全局 lint 仍因 `AgentSessionWorkbench.tsx` 两条既有 Hook dependency warning 在 `--max-warnings=0` 下失败，受影响文件 ESLint/typecheck/build 均通过。 |
| 2026-09-10 | FR-267 | CLI Node 测试、语法检查、npm pack 清单、12 个仓库 FlowWeave Skill frontmatter 检查、Alembic head、`git diff --check` 与任务状态唯一性 | PASS：`@flowweave-ai/cli@0.4.0` 的 12 项 Node 测试均通过；`event-trigger` 的读取、创建、追加版本，以及受控 Hook 元数据映射覆盖 dry-run URL／请求体与缺参拒绝。打包仅含 README、CLI 入口和 package metadata；唯一 Alembic head 为 `0109_hook_capabilities`，无 `CURRENT` 或 whitespace 错误。 |
| 2026-09-10 | FR-266 | Web typecheck／production build、受影响 `CapabilitiesPage.tsx` ESLint、`git diff --check` 与任务状态唯一性 | PASS：Hook 专属选择器在既有 Modal/能力编辑器规则后锁定六项事件单排、两列主体和完整标题留白。 |
| 2026-09-10 | FR-265 | Web typecheck／production build、受影响 `CapabilitiesPage.tsx` ESLint、`git diff --check` 与任务状态唯一性 | PASS：浏览器缩放后的中等桌面宽度固定保持六项事件同排与双列主体，标题上沿留白不被通用紧凑规则覆盖。 |
| 2026-09-10 | FR-264 | Web typecheck／production build、受影响 `CapabilitiesPage.tsx` ESLint、`git diff --check` 与任务状态唯一性 | PASS：标题顶部留白在紧凑视口规则后仍保持常规 30px、较矮视口 24px，且不影响 FR-263 的一次可见主配置流。 |
| 2026-09-10 | FR-263 | Web typecheck／production build、受影响 `CapabilitiesPage.tsx` ESLint、`git diff --check` 与任务状态唯一性 | PASS：Hook 主要桌面配置流压缩为一次可见布局，六个回调事件横向同排，Matcher／执行方式和文件上传／运行语义分别横排；回退布局仍保证窄/矮窗口可访问所有控件。 |
| 2026-09-10 | FR-262 | Web typecheck／production build、受影响 `CapabilitiesPage.tsx` ESLint、`git diff --check` 与任务状态唯一性 | PASS：Hook 标题区在常规和较矮视口均保留明确顶部留白；表单独立滚动及底部发布操作栏保持不变。 |
| 2026-09-10 | FR-260 | Web typecheck／production build、受影响 `CapabilitiesPage.tsx` ESLint、`git diff --check` 与任务状态唯一性 | PASS：Hook 编辑器的标题和底部操作栏不再随表单整体滚动；中段字段独立滚动，低高度视口收紧间距而不隐藏事件、Matcher、执行方式、上传或发布操作。 |
| 2026-09-10 | FR-259 | 受影响 Python Ruff／format／`py_compile`、Alembic head、Hook 编译／脚本物化／会话冻结直接 smoke；Web typecheck／production build、`git diff --check` 与任务状态唯一性 | PASS（静态、构建与直接冒烟）：能力仓库新增 Hook 模块与无原生 select 的表单；工具事件保留精确、`*` 与正则 Matcher，并显示常用示例；提示词和 `.sh` 脚本只能上传其一。后端固定生成 OpenHands 1.44.0 原生 `hook_config`，脚本的摘要在物化前验证且结果只读；动态会话能力接口拒绝 Hook，创建会话时才冻结并注册。Ruff、格式、Python 编译、Web typecheck、production build、唯一 Alembic head `0109_hook_capabilities`、whitespace 检查与直接 smoke 均通过。定向 pytest 在收集前因 Docker Unix socket 缺失，Testcontainers PostgreSQL 无法启动，未伪记为通过。 |
| 2026-09-10 | FR-258 | Web typecheck／受影响文件 ESLint／production build、Agent 会话失败分类 Playwright、Alembic head、任务状态唯一性与 `git diff --check` | PASS（静态与构建）：会话失败仅按 OpenHands 安全投影的 `error_code` 与 `content` 分类；`ResponseIncompleteEvent` 明确呈现为“模型返回不完整响应”，模型服务不可用、网关连接失败、超时、额度/限流、凭据、上下文、协议、安全策略与未知错误均有独立标题和操作说明，未知错误保留错误码。Web typecheck、受影响文件 ESLint、production build、唯一 Alembic head `0108_model_provider_api_protocol` 与 whitespace 检查均通过。定向 Playwright 使用隔离 Vite 服务时被已有实际 Agent 会话页面接管，路由 mock 未生效并持续等待旧部署文案；已终止该无结果运行，未伪记浏览器回归为通过。 |
| 2026-09-10 | FR-257 | Web typecheck／受影响文件 ESLint／production build、Alembic head、任务状态唯一性与 `git diff --check`；会话引用定位 Playwright | PASS（静态与构建）：引用预览依据正式 `event_id` 关闭后平滑定位对应用户或助手消息，并在滚动结束后短暂添加浅绿色描边高亮；重复定位和组件卸载均清理前次计时器，减少动态效果偏好保留静态强调。Web typecheck、受影响文件 ESLint、production build、唯一 Alembic head `0108_model_provider_api_protocol`、任务状态唯一性与 whitespace 检查均通过。定向 Playwright 在本机临时 Vite 环境中因既有用例未请求 `events`（会话详情／列表 mock 已响应但未产生事件读取）而无法走到引用交互断言；已保留该断言，未伪记为通过。 |
| 2026-09-10 | FR-256 | 受影响 Python `py_compile`、Ruff、资源端点定向 pytest、Web typecheck／受影响文件 ESLint／production build、Alembic head、任务状态唯一性与 `git diff --check` | PASS（静态与构建）：`GET /flow-runs` 继续只读取数据库生命周期投影；Docker usage 只从独立的 `/flow-runs/{run_id}/runtime/resource` 读取，且仅对当前 `ACTIVE` Runtime 的 `READY`、`RUNNING` generation 执行。页面先显示记录和“正在读取容器资源”，资源单元格以 10 秒周期独立刷新。Python 编译、Ruff、Web typecheck、定向 ESLint、production build、唯一 Alembic head `0108_model_provider_api_protocol` 与 whitespace 检查通过。资源端点定向 API pytest 在所有断言之前因本机 Docker Unix socket 缺失、Testcontainers PostgreSQL 无法启动而阻断，未伪记为通过。 |
| 2026-09-10 | FR-255 | 受影响 Python `py_compile`、Ruff、运行列表 API 定向 pytest、Web typecheck／受影响文件 ESLint／production build、Alembic head、任务状态唯一性与 `git diff --check` | PASS（静态与构建）：`runtime_readiness_by_flow_run()` 仅查询 FlowRun Runtime 生命周期，`GET /flow-runs` 不再读取 ManagedSandbox 或调用 Docker Runtime Provider usage；列表 DTO 和页面均不再含 `runtime_resource` 或“运行资源”列。Python 编译、Ruff、Web typecheck、定向 ESLint、production build、唯一 Alembic head `0108_model_provider_api_protocol` 与 whitespace 检查通过。定向 API pytest 在所有断言之前因本机 Docker Unix socket 缺失、Testcontainers PostgreSQL 无法启动而阻断，未伪记为通过。 |
| 2026-09-10 | FR-254 | Responses API Key Runtime 定向 pytest（2 passed）；受影响 Python Ruff format/check、`py_compile`、定向 Pyright；Web typecheck、受影响文件 ESLint、production build；Alembic head、任务状态唯一性与 `git diff --check` | PASS（静态与定向）：删除模型服务不会阻塞，既有会话不会静默迁移；自动计划只在有已连接默认模型时稳定重配，否则要求显式配置。API Key 可选择 Chat Completions 或 Responses，Codex OAuth 固定 Responses。Pyright 仅剩 `openhands.py:3542-3543` 两个既有 unknown-type 诊断；本改动模块无新增诊断。三条 API 集成测试在 Testcontainers 初始化时受本机 Docker Unix socket 缺失阻断，未伪记为通过。 |
| 2026-09-10 | FR-253 | 受影响 Python Ruff、`py_compile`、定向 Pyright；Alembic 迁移链解析、设置直接 smoke、`git diff --check` | PASS（静态）：Worker 维护循环会按持久化 due-time 对活跃 Agent／节点会话的正式 OpenHands 累计 usage 做有界、事务外对账；高水位写入幂等且按 binding owner 投影。定向 pytest 受本机 Docker daemon 不可用、Testcontainers PostgreSQL fixture 初始化失败阻断，未伪记为通过。`0107_usage_reconcile` 独立衔接 `0105_conversation_token_usage`，避免并行未提交的模型服务迁移进入本次发布。 |
| 2026-09-10 | FR-251 | 受影响 Python Ruff、`py_compile`；Web production build；Alembic head、`git diff --check` 与任务状态唯一性 | PASS：资源区仅显示 CPU、内存和当前受管项目的宿主机挂载路径；相对分配路径必须匹配固定 FlowRun allocation 格式且宿主机根必须为绝对路径，否则安全降级为不可用。唯一 Alembic head 为 `0105_conversation_token_usage`，无迁移。定向 pytest 因本机 Docker daemon 不可用、Testcontainers PostgreSQL 无法初始化而未运行；Web production build 通过。 |
| 2026-09-10 | FR-252 | Web typecheck、受影响文件 ESLint、production build、已完成连续记录输入／输出按需加载定向 Playwright、Alembic head、`git diff --check` 与任务状态唯一性 | PASS：连续运行轻量详情保持不含运行级和 Attempt 级 Artifact 数组；已完成 Attempt 通过精确冻结输入绑定和候选输出 Artifact ID 按需读取元数据，概览与输出页均能显示历史值。未新增迁移或写路径；唯一 Alembic head 为 `0105_conversation_token_usage`。 |
| 2026-09-09 | FR-250 | 受影响 Python `py_compile`、Ruff；Web TypeScript typecheck、受影响文件 ESLint、production build、Alembic head、`git diff --check` 与任务状态唯一性 | PASS：运行资源使用当前 Docker `stats` 的 CPU 实时百分比和内存已用量，以及 `inspect --size` 的容器可写层已用量；仅经 scope、资源 ID 和所有权校验的当前 `RUNNING` Runtime 返回。存储上限读取实际 Docker `StorageOpt`，无配额时明确显示“无硬上限”。当前 Alembic head 为 `0105_conversation_token_usage`，本切片无迁移。定向 pytest 因本机 Docker daemon 不可用、Testcontainers PostgreSQL 无法初始化而未运行；受影响静态检查通过。 |
| 2026-09-09 | FR-249 | 受影响 Python `py_compile`、Ruff；Web TypeScript typecheck、受影响文件 ESLint、production build、唯一 Alembic head、`git diff --check` 与任务状态唯一性 | PASS：FlowRun 列表只显示当前可用容器的截短 ID、generation、镜像引用、创建时间及 CPU／内存／容器可写层存储上限；摘要只关联 `ACTIVE` Runtime 的当前 `READY` generation，且仅在 Docker 观察为 `RUNNING` 后返回，因此替换或恢复期间不会显示旧容器，激活新 generation 后自动更新。唯一 Alembic head 为 `0104_candidate_output_sets`，无迁移。两条定向 pytest 因本机 Docker daemon 不可用、Testcontainers PostgreSQL 无法初始化而未运行；受影响静态检查通过。 |
| 2026-09-09 | FR-248 | 受影响 Python `py_compile`、Ruff；Web TypeScript typecheck、受影响文件 ESLint、production build、唯一 Alembic head、`git diff --check` 与任务状态唯一性 | PASS：FlowRun 列表不再从最后一条 NodeRun 推断“当前节点”；摘要按全部记录返回真实活动、终态与人工处理计数，页面改为运行状态与执行概览。唯一 Alembic head 为 `0104_candidate_output_sets`，无迁移。定向 API 回归因本机 Docker daemon 不可用、Testcontainers PostgreSQL 无法启动而未运行；全量 Web ESLint 仍被既有 warning 门禁阻断，受影响文件 lint 通过。 |
| 2026-09-09 | FR-247 | 受影响 Python `py_compile`、Ruff、候选输出集单元测试收集、迁移脚本解析、`git diff --check` 与任务状态唯一性 | PASS：新增候选输出集模型及迁移；完成事件按正式身份幂等并冻结 Artifact ID，END 门禁和详情接口只读取当前集，Fork 自动替代旧集，下游映射拒绝未验收集并按冻结 ID 确定性流转。集成测试因本机 Docker daemon 不可用而未运行。 |
| 2026-09-09 | FR-246 | Worker 确定性输出缺失分类直接断言、Python `py_compile`、受影响 Python Ruff；Web TypeScript typecheck、受影响 Web ESLint、production build、连续记录摘要滞后 Playwright、Alembic head、任务状态唯一性与 `git diff --check` | PASS：`RUNTIME_OUTPUT_MISSING` 仅在 `POLL_RUNTIME` 首次读取时终态化，不影响事件唤醒或新会话回合订阅；选中记录的 Rail 状态以详情为准。唯一 Alembic head 为 `0103_runtime_artifact_proj_idem`，无迁移、无 `CURRENT`。完整平台 pytest 因本机 Docker daemon 不可用、Testcontainers PostgreSQL 无法创建而未执行；全量 Web ESLint 仍被既有未改动的 `AgentSessionWorkbench.tsx:1836` Hook dependency warning 阻断，受影响文件 lint 通过。 |
| 2026-09-09 | FR-240 | Web TypeScript typecheck、production build、`git diff --check`、Alembic head 与任务状态唯一性 | PASS：自定义 Gate 先展示可查看的提示词、可选 Python 脚本和模型配置三项冻结定义；每个 Gate 的所有 `PASS`／`FAIL`／`ERROR` 审查均按创建时间倒序独立列出并按 5 条分页，记录详情继续包含单次审计证据和原生审查过程。平台确定性输出合同与定义缺失的历史 Gate 也不再折叠结果。唯一 Alembic head 为 `0103_runtime_artifact_proj_idem`，无迁移。 |
| 2026-09-09 | FR-239 | Gate sidecar 原生事件保留、JSON 纠正与安全审查投影定向 pytest（9 passed）；Attempt Runtime Gate 路由定向 pytest（1 passed）；受影响 Python `py_compile`、Ruff 未定义名称检查、Web TypeScript typecheck／production build、Alembic head、`git diff --check` 与任务状态唯一性 | PASS：自定义 Gate 详情可显示冻结标准和安全证据，新执行通过 OpenHands 正式事件提供完整审查过程；旧 stateless `ask_agent` 评估如实标为无可恢复过程。唯一 Alembic head 为 `0103_runtime_artifact_proj_idem`，无迁移。 |
| 2026-09-09 | FR-238 | Gate sidecar 围栏 JSON、损坏 JSON 纠正与不支持 `INSUFFICIENT_EVIDENCE` 决策纠正定向 pytest（3 passed）；受影响 Python `py_compile`、未定义名称 Ruff 检查、Alembic head、`git diff --check` 与任务状态唯一性 | PASS：无效枚举不再直接形成 `GATE_RESULT_INVALID` 技术错误；相同隔离会话只纠正一次并要求模型返回严格三值，证据不足收敛为 `FAIL`。无迁移。 |
| 2026-09-09 | FR-237 | 连续记录最终失败节点定向 Playwright（1 passed）；Web TypeScript typecheck／production build；Alembic head、`git diff --check` 与任务状态唯一性 | PASS：打开连续运行记录后，最终失败节点成为默认选中和当前流转节点；查看已完成的历史节点不会移除最终节点的流转标识。唯一 Alembic head 为 `0103_runtime_artifact_proj_idem`。全量 Web ESLint 仍被既有 `AgentSessionWorkbench.tsx:1836` 的 Hook dependency warning 阻断，未伪记为通过。 |
| 2026-09-09 | FR-236 | 受影响 Python `py_compile`；Web 定向 ESLint、TypeScript typecheck／production build；`git diff --check` 与任务状态核对 | PASS（静态）：详情页面投影每次门禁的冻结 Agent 配置，并只对当前阻断阶段的用户自定义技术错误显示“切换供应商后重试”；平台门禁没有该入口。`uv run pytest -k retry_gate_with_provider` 在 fixture 初始化时因本机 Docker daemon 未运行而无法启动 Testcontainers PostgreSQL，未伪记为通过。全量 Web lint 被既有 `AgentSessionWorkbench.tsx:1836` 的 React Hook dependency warning 阻断；本切片关联文件的定向 ESLint、typecheck 和 production build 均通过。 |
| 2026-09-08 | FR-234 | `test_openhands.py` 运行会话搜索定向测试；受影响 Python `py_compile`、Ruff、`git diff --check` 与任务状态唯一性；远端平台部署与入口验证 | PASS（静态与远端）：`py_compile`、`git diff --check`、任务状态核对通过；本机未安装 `pytest`/`ruff` 可执行文件，定向测试与 Ruff 未能启动。远端 `ad8dd98` 平台镜像为 `linux/amd64`，Migration `Exited (0)`，API、Runtime Provider、stream-api healthy，Worker Up；公网/本地前缀页面和 Agent 深链返回 200，未认证 API 返回预期 401，近期日志无 ERROR/CRITICAL/Traceback。 |
| 2026-09-08 | FR-232 | 历史 Gate ID 复制／阻断／受控恢复定向 pytest；受影响 Python Ruff format/check、`py_compile`；Web TypeScript typecheck、ESLint；`git diff --check`、Alembic head 与任务状态唯一性 | PASS（静态）：旧计划复制会补齐 Gate ID；仅历史缺失 ID、冻结、零 NodeRun 的 `WAITING_HUMAN` 记录可经版本化命令重新投递启动；详情和工作台显示 FlowRun 级原因与节点／门禁位置。定向 pytest 因本机 Docker daemon 未运行、Testcontainers PostgreSQL fixture 无法启动而未执行断言，未伪记为通过。唯一 Alembic head 为 `0103_runtime_artifact_proj_idem`。 |
| 2026-09-08 | FR-233 | Web TypeScript typecheck、ESLint、production build；`git diff --check` 与任务状态唯一性 | PASS：运行圆环和完成未读蓝点均在会话行右侧渲染，悬停时隐藏并显示同位置删除按钮；运行中会话不渲染删除按钮。Web typecheck、ESLint、production build 和 whitespace 检查通过。 |
| 2026-09-08 | FR-231 | Web TypeScript typecheck、ESLint；受影响 Python Ruff check、`py_compile` 与 `git diff --check`；会话列表创建时间顺序定向 pytest | PASS（静态）：新消息更新 `updated_at` 后仍不改变会话列表与分页次序；运行态和完成未读态在同一左侧状态位互斥显示。定向 pytest 因本机 Docker daemon 未运行、Testcontainers PostgreSQL fixture 无法启动而未执行断言，未伪记为通过。 |
| 2026-09-08 | FR-230 | 历史 Runtime Artifact 候选只读审计与受确认清理计划定向回归；受影响 Python Ruff format/check、`py_compile`、无 Docker fixture pytest；Alembic head、任务状态唯一性与 `git diff --check` | PASS：新增嵌套 `artifact-audit` 分页读取端点，仅投影候选 Artifact 元数据、Attempt 输入绑定、冻结计划引用和工作区计数；不读取内容或存储键、不触发 Runtime、任务、取消或删除。相同正式 completion identity 仅作为重放审计证据，仍输出 `CONFIRMATION_REQUIRED` 与 `NO_ACTION_IN_THIS_RELEASE`，内容哈希相同但 completion identity 不同／缺失时仅标为历史核验线索。跨 FlowRun Attempt 关联受限并 fail closed。`test_runtime_wakeup.py` 无 Docker fixture 模式 `18 passed`；唯一 Alembic head 为 `0103_runtime_artifact_proj_idem`。 |
| 2026-09-08 | FR-226 | 自动 Gate `PASS`／`FAIL`／`ERROR`、终态恢复、完成身份幂等、摘要／轻量详情读取定向回归；受影响 Python Ruff format/check、`py_compile`；Web ESLint/TypeScript typecheck；Alembic head、任务状态唯一性与 `git diff --check` | PASS：`test_runtime_wakeup.py` 无 Docker fixture 模式 `17 passed`。Gate `PASS` 仅跨越持久 advance worker 边界；`FAIL` 仍只在三轮修订后转人工；`ERROR` 不伪装为输出失败或触发修订。旧终态不会重放输出或新增 Artifact，新正式事件才会恢复投影。连续记录 Rail 仍只读取摘要，详情及 Artifact 元数据均按需读取；本切片未调用 Artifact、工作区或自动记录删除路径。唯一 Alembic head 为 `0103_runtime_artifact_proj_idem`。 |
| 2026-09-08 | FR-225 | 自动运行轻量详情／Artifact 分页静态回归；受影响 Python Ruff format/check、`py_compile`、无 Docker fixture pytest、Web ESLint/TypeScript typecheck；Alembic heads、任务状态唯一性与 `git diff --check` | PASS：连续运行 Rail 仅轮询摘要，选中后才请求受父 FlowRun 约束的详情；详情不再返回运行级或 Attempt 级完整 Artifact 数组。新增受父运行、Attempt 和可选精确 Artifact ID 作用域验证的分页元数据端点，元数据不返回 `storage_key`/`inline_content`，内容仍仅按单 Artifact 显式读取。自动运行输出页按当前 Attempt 分页，草稿编辑仅按已绑定 ID 读取输入元数据。`test_runtime_wakeup.py` 无 Docker 模式 15 passed，Web ESLint/typecheck 通过；唯一 Alembic head 为 `0103_runtime_artifact_proj_idem`。 |
| 2026-09-08 | FR-229 | Web TypeScript typecheck/ESLint；OpenHands 运行列表分页定向 pytest；Ruff format/check；`git diff --check` 与任务状态唯一性 | PASS：每条已加载会话均由原生 `execution_status` 驱动旋转圆环，悬停不再隐藏；运行时不显示删除按钮。运行列表继续通过单个 OpenHands `status=running` 分页快照标记全部 ID，不恢复逐会话轮询。Web typecheck/ESLint 通过，`test_openhands.py` 为 `108 passed`。 |
| 2026-09-08 | FR-224 | 连续运行摘要 DTO 定向回归；受影响 Python Ruff format/check、`py_compile`、无 Docker fixture pytest、Web ESLint、Alembic head、任务状态唯一性与 `git diff --check` | PASS：新增 `/flow-runs/{parent_run_id}/automatic-runs/summaries`，仅返回运行标识、状态、定时信息、计划/就绪计数和 NodeRun 进度计数；聚合查询不加载 Artifact、Snapshot、NodeRun 详情、Attempt 或 Gate 记录，原文 `automation_plan` 不进入摘要。`test_runtime_wakeup.py` 无 Docker 模式 `15 passed`，Web ESLint 通过。Web TypeScript typecheck 仍被既有 `AgentSessionWorkbench.tsx:2776` 缺少 `running` 属性诊断阻断；唯一 Alembic head 为 `0103_runtime_artifact_proj_idem`。 |
| 2026-09-08 | FR-223 | 自动 Gate `ERROR` 与 `FAIL` 语义、自动返工与工作台操作反馈定向回归；受影响 Python Ruff format/check、`py_compile`、无 Docker fixture pytest、Web TypeScript typecheck/ESLint、Alembic head、任务状态唯一性与 `git diff --check` | PASS：自动 Gate 执行或配置错误保留 `ERROR` 审计，进入 `AUTOMATIC_GATE_EXECUTION_FAILED`、`END_BLOCKED/START_BLOCKED` 与 `WAITING_HUMAN`，不再被误判为输出不符合要求、触发 Fork 或计入三次输出修订。自动 Gate 投递故障与输出修订投递故障也有独立标题和可重试操作；只有真实 `FAIL` 可接受为 Gate 风险或自动修订。`test_runtime_wakeup.py` 在无 Docker fixture 模式下 `14 passed`，Web `typecheck` 与 `lint` 通过；唯一 Alembic head 为 `0103_runtime_artifact_proj_idem`。 |
| 2026-09-08 | FR-222 | Runtime Artifact completion ID 幂等与增长熔断定向回归；受影响 Python／迁移 Ruff format/check、`py_compile`、Alembic head、任务状态唯一性与 `git diff --check` | PASS：迁移 `0103_runtime_artifact_proj_idem`（31 字符，兼容生产 `alembic_version.version_num VARCHAR(32)`）为 Runtime Artifact 新增正式 completion event ID 和 `(producer_attempt_id, field_key, completion_event_id)` 唯一约束；相同 completion ID 只复用既有版本并清理本次预准备文件，内容漂移 fail closed。默认十分钟内每个 Attempt/输出字段最多 4 个 Runtime 版本（初始输出加 3 轮正常自动修订）；达到上限即保留历史、清理本轮预准备文件、进入 `END_BLOCKED/RUNTIME_OUTPUT_VERSION_LIMIT_EXCEEDED` 并记录诊断事件。`test_runtime_wakeup.py` 在无 Docker fixture 模式下 `13 passed`；常规 pytest 仍会受 Testcontainers 前置条件和本机 Docker socket 缺失阻断。唯一 Alembic head 为 `0103_runtime_artifact_proj_idem`。 |
| 2026-09-08 | FR-221 | 自动 Gate 冻结与终态投影定向回归；受影响 Python Ruff format/check、`py_compile`、Alembic head、任务状态唯一性与 `git diff --check` | PASS：自动计划冻结为每条 Gate 写入 UUID policy ID；历史缺失 ID 的冻结计划在分配 Runtime、写入 URL Artifact 或创建 NodeAttempt 前转入 `WAITING_HUMAN` 并记录可诊断事件，已存在的缺失 ID Attempt 也以 `GATE_POLICY_ID_MISSING` 受控失败。每次 Runtime 完成投影记录正式 OpenHands completion event ID；`END_BLOCKED` 再次读到同一 ID 时不恢复 Attempt、不准备输出、不写 Artifact、不派发 Gate，新的完成 ID 只有在已有完成投影审计后才可恢复。`test_runtime_wakeup.py` 在无 Docker fixture 模式下 `11 passed`；常规 pytest 受 Testcontainers 前置条件阻断（本机 Docker socket 不存在），未伪记为业务失败。唯一 Alembic head 为 `0102_event_trigger_observers`。 |
| 2026-09-08 | FR-220 | 用户授权的远端 platform 发布与基础运行验证：commit 绑定源码包 SHA-256、linux/amd64 镜像、migration、服务健康、页面/深链/静态资源、指标与日志扫描 | DONE（以部署基础验证收口）：commit `7f5673f` 已发布到 `私有生产环境`；migration `Exited (0)`，API、stream-api、Runtime Provider healthy，Worker Up，所有共享平台进程运行新镜像 `594f0af…`。FlowWeave 页面、`/flowweave/agent`、静态资源与 FastGPT 登录均返回 200；三个 `/metrics` 端点均为 200，近期平台日志未见 ERROR/CRITICAL/traceback。未认证 API 的 401 为正常鉴权行为。Redis/Valkey、长压、真实 Runtime 故障矩阵与 p95/p99 转为运行中持续观测。 |
| 2026-09-08 | FR-220 | FR-217 HTTP transport 回归：`test_openhands.py`；受影响 Ruff、`py_compile`、`git diff --check`、Alembic head；资源治理定向 pytest 与 Docker 可用性探针 | PARTIAL：修复独立 `OpenHandsRuntime`/`DockerControllerClient` 错误复用进程全局 client、绕过 MockTransport 的回归。`test_openhands.py` 为 `107 passed`，其中包含 Container 注册 pool 复用与流 response 关闭回归。组合资源测试为 `107 passed, 6 errors`；6 个错误均发生在 Testcontainers 创建 PostgreSQL 前，根因是 `unix:///Users/zhengmengen/.docker/run/docker.sock` 不存在，无业务断言失败。Ruff、语法、whitespace 与唯一 Alembic head `0102_event_trigger_observers` 通过。完整 Pyright 仍被既有跨模块/解释器解析诊断阻断，未归因于本切片。Redis/Valkey、Prometheus、固定 OpenHands Runtime、Docker/PostgreSQL、真实部署和 soak/load 未执行；随后按用户决定以远端基础验证收口。 |
| 2026-09-08 | FR-219 | 进程内限流/Prometheus 渲染直接 smoke、Compose/YAML/JSON 解析；受影响 Python `py_compile`、Ruff、定向 Pyright；`uv lock --check`、Alembic head、`git diff --check`、任务状态唯一性 | PASS：API 与 Runtime Provider 暴露低基数资源指标；Redis/Valkey 配置可提供跨进程固定窗口限流，缺失或故障时清晰降级为进程内限制；告警和 Grafana 概览覆盖慢请求、数据库、Relay 与限流。Redis 服务、Prometheus 抓取和跨进程压测留待 FR-220 实测；唯一 Alembic head 为 `0102_event_trigger_observers`，FR-220 已 PENDING；无 CURRENT。 |
| 2026-09-08 | FR-218 | 受影响 Python `py_compile`、Ruff；Compose 资源/环境字段静态核对；Alembic head、`git diff --check`、任务状态唯一性 | PASS：数据库 async、blocking、control 与同步兼容引擎均禁用隐式 overflow 并设置 pool timeout；控制面服务具备 init、CPU、内存、PID 上限，API/stream-api/worker 使用 8/4/8 业务连接预算；SSE/Relay 配额改为可配置。未运行依赖 Docker/PostgreSQL 的业务测试。唯一 Alembic head 为 `0102_event_trigger_observers`，FR-219 已 PENDING；无 CURRENT。 |
| 2026-09-08 | FR-217 | 受影响 Python `py_compile`、Ruff；Alembic head、`git diff --check`、任务状态唯一性 | PASS：新增有界进程级 sync/async HTTP transport，普通与控制/流式池分别复用并由 Container 关闭；OpenHands 与 Docker Controller 高频调用不再每请求创建 client。未运行依赖 Docker/PostgreSQL 的业务测试。唯一 Alembic head 为 `0102_event_trigger_observers`，FR-218 已 PENDING；无 CURRENT。 |
| 2026-09-08 | FR-216 | Worker lane 直接回归（完整 handler 分区、无重叠、`worker_concurrency=1/4` 总槽位）；受影响 Python `py_compile`、Ruff、定向 Pyright；Alembic head、`git diff --check`、任务状态唯一性 | PASS：`worker_concurrency` 现在同时决定 Worker 任务线程池和实际 lane 数，默认 4 分为 2 Runtime、1 投递、1 维护槽；任务领取以 lane 类型过滤，所有 handler 恰好归属一类。同步 task handler 在独立有界 session/executor 执行，失败仍按 lease 条件回写，优雅停机等待已领取任务与 heartbeat 收束。新增 pytest 回归可被收集，但仓库全局 Testcontainers PostgreSQL fixture 在本机 Docker daemon 不可用时会于断言前阻断，未伪记为通过；无 Docker 的直接 lane 回归和静态检查通过。唯一 Alembic head 为 `0102_event_trigger_observers`，FR-217 已 PENDING；无 CURRENT。 |
| 2026-09-08 | FR-215 | tmux TTL 直接单元 smoke（附着保护、绝对 TTL、显式回收、持久账本扫描范围）；受影响 Python `py_compile`、Ruff、定向 Pyright；Compose 解析、`git diff --check`、Alembic head、任务状态唯一性 | PASS：tmux 在自身持久 options 保存创建和最近活动时间；Provider 账本将活跃附件作为回收保护。空闲 30 分钟或绝对 8 小时后，只有当前 scope 的 owned `agent-runtime` 容器内 `flowweave-*` tmux 被关闭；Provider 重启只关闭 PTY 附件，不删除持久 tmux。新增 pytest 回归可被收集，但仓库全局 Testcontainers PostgreSQL fixture 在本机 Docker daemon 不可用时会于断言前阻断，未伪记为通过；不依赖 Docker 的直接 smoke 与静态检查通过。唯一 Alembic head 为 `0102_event_trigger_observers`，FR-216 已 PENDING；无 CURRENT。 |
| 2026-09-08 | FR-214 | 共享 LISTEN fanout 直接异步 smoke（单连接、多 Run 定向投递、慢消费者丢弃、容量拒绝、关闭回收）；受影响 Python `py_compile`、Ruff、定向 Pyright；`git diff --check`、Alembic head、任务状态唯一性 | PASS：每个实际提供 SSE 的进程按需建立一条 PostgreSQL LISTEN 连接，多个 SSE 客户端不再消耗数据库连接；按 Run ID 的本地队列隔离通知，慢客户端只被自身丢弃，使用 `Last-Event-ID` / cursor 自动补齐。默认上限为 256 个订阅者和每订阅者 8 个通知，达到上限返回 503。容器关闭会取消监听任务并关闭独立连接。新增 pytest 回归因仓库全局 Testcontainers PostgreSQL fixture 在断言前受本机 Docker daemon 不可用阻断，未伪记为通过；不依赖 Docker 的直接异步 smoke 通过。唯一 Alembic head 为 `0102_event_trigger_observers`，FR-215 已 PENDING；无 CURRENT。 |
| 2026-09-08 | FR-213 | Provider relay Hub 直接异步 smoke（共享上游、generation 切换、五分钟空闲回收）；受影响 Python `py_compile`、Ruff、定向 Pyright；`git diff --check`、Alembic head、任务状态唯一性 | PASS：Provider 以受所有权校验后的 resource/container generation、Conversation 与 channel 作为 Hub 键；同键浏览器连接共享一条 `docker exec` 上游。每 Hub 最多 8 个订阅者、每订阅者最多 32 个帧、全进程最多 128 个 Hub；慢消费者被关闭并使用正式 cursor 重连，不能阻塞其他订阅者。最后一个订阅者离开后保留 5 分钟，代际 container 改变、应用关闭或上游取消均取消 relay，并沿既有屏蔽式清理终止远程进程；Runtime 内残留进程兜底由每通道最多 1 条收紧。新增 pytest 回归已覆盖共享、慢订阅者和 generation 切换，但仓库全局 Testcontainers PostgreSQL fixture 在断言前因本机 Docker daemon 不可用中断，未伪记为通过；直接异步 smoke 通过。唯一 Alembic head 为 `0102_event_trigger_observers`，FR-214 已 PENDING；无 CURRENT。 |
| 2026-09-08 | FR-212 | Web ESLint、TypeScript typecheck；`git diff --check`、Alembic head、任务状态唯一性 | PASS：删除侧栏逐会话 1.5 秒 readiness 轮询和每个会话的 WebSocket observer，只在当前选中会话处于运行、暂停恢复或五分钟终态/暂停宽限时建立流。输入 readiness 仅为当前运行会话保留可见页的 2–10 秒失败退避兜底；事件、上下文与确认不再固定 REST 轮询。刷新中的运行会话仍由首次正式 readiness 读取恢复流订阅；当前运行会话保持删除禁用，未选中会话继续由服务端拒绝运行中删除。唯一 Alembic head 为 `0102_event_trigger_observers`，FR-213 已 PENDING；无 CURRENT。 |
| 2026-09-08 | FR-211 | 固定 OpenHands `9a24f6c` 事件检索契约取证；`test_openhands.py`；受影响 Python `py_compile`、Ruff、Pyright；Web ESLint/TypeScript typecheck；`git diff --check`、任务状态唯一性 | PASS：适配层不再逐页扫描至事件末尾；当前会话从正式 HEAD 以 `TIMESTAMP_DESC`/`page_id` 读取单个 100 条窗口并只恢复该页可证明的父链，增量读取只取一个正式 cursor 页。缺失父事件以只读 `history_cursor` 供用户显式“加载更早记录”继续读取，未持久化事件或 cursor。固定上游不提供 HEAD 分支反向迭代器，已记录该只读窗口降级。`test_openhands.py` 106 passed，静态检查通过；FR-212 已 READY；无 CURRENT。 |
| 2026-09-08 | FR-210 | 受影响 Python `py_compile`、Ruff check/format、Pyright；Web ESLint/TypeScript typecheck；`git diff --check`、任务状态唯一性 | PASS：Agent Workspace 与节点会话列表均改为 `limit <= 5` 的稳定 cursor 页；列表 DTO 用批量工作目录和能力查询替代逐条 N+1。共享 Workbench 使用按页加载、每组显示 5 条、显式“展开显示 5 个会话”，折叠后重置显示数；深层会话 URL 额外按 ID 读取，不会因其不在首屏而重定向。新增分页顺序/无重复回归。定向 pytest 因本机 Docker daemon 不可用、Testcontainers PostgreSQL fixture 在断言前失败，未伪记为通过。FR-211 已 READY；无 CURRENT。 |
| 2026-09-08 | FR-209 | 完整读取 Runtime 设计与进度；现有会话、SSE、Relay、tmux、Worker、HTTP、Compose 资源边界审计；任务状态唯一性；`git diff --check` | PASS：新增资源治理与会话性能设计，冻结按需 WebSocket 及 5 分钟空闲宽限、5 条 cursor 列表分页、OpenHands 官方 cursor 历史窗口、保持一 FlowRun 一 Runtime 的 Relay Hub、共享 LISTEN fanout、tmux TTL、真实 Worker 并发、HTTP 池、服务资源/数据库预算、指标和分布式限流前置条件。FR-210 已 READY；无 CURRENT。 |
| 2026-09-08 | FR-208 | 只读监控纯函数直接断言；受影响 Python Ruff check/format、`py_compile`；Web TypeScript typecheck；Alembic head；`git diff --check` | PASS：主 Agent 与子 Agent 的最近正式事件、墙钟无事件时长和“可能卡住”提示通过 REST 投影进入工作台；提示不控制 OpenHands。已退役 Task 超时 watchdog 的中断／Runtime replacement／父会话续跑执行入口，Runtime 读取失败不再触发自动恢复。触发器新版本仅接受无会话副作用动作，`0102` 将既有约束同步收紧。pytest 因本机 Docker daemon 不可用、Testcontainers fixture 在断言前失败，未伪记为通过。唯一 Alembic head 为 `0102_event_trigger_observers`，无 `CURRENT`。 |
| 2026-09-08 | FR-207 | Outbox ORM／迁移与事件投影 `py_compile`；受影响 Ruff check/format；定向 Pyright（新增服务 0 errors）；Alembic head；路由/元数据导入；`git diff --check` | PASS：统一编排 `_event` 写入后按启用触发器匹配并生成 `event_trigger_deliveries`，同一触发器版本、动作位置和正式事件身份使用稳定幂等键；载荷只保留关联 ID 和脱敏故障分类，未知来源 fail closed。未发送外部请求、未执行动作或恢复。完整 Pyright 仍包含编排服务既有诊断；新增 Outbox 路径无新增诊断。唯一 Alembic head 为 `0101_event_trigger_deliveries`，无 `CURRENT`。 |
| 2026-09-08 | FR-206 | 触发器请求模型／服务／路由 `py_compile`；受影响 Ruff check/format、定向 Pyright（0 errors）；路由导入与 Pydantic 无数据库直接断言；`git diff --check` 与任务状态唯一性 | PASS：用户可创建首个触发器版本、读取当前版本并按相同 key 追加不可变版本；服务端按租户读取、有序投影动作，拒绝路径 key 不一致。请求限制过滤值与动作数量，递归拒绝 Secret 字段；无更新、删除、Outbox、事件消费或 Runtime 副作用。pytest 收集到 3 条新请求模型回归，但因本机 Docker daemon 不可用被统一 PostgreSQL autouse fixture 阻断，未伪记为通过。唯一 Alembic head 为 `0100_event_trigger_versions`，无 `CURRENT`。 |
| 2026-09-08 | FR-205 | 事件自动化 ORM／迁移 `py_compile`；受影响 Ruff check/format、定向 Pyright（0 errors）；Alembic `heads`；元数据导入；`git diff --check` | PASS：新增 `event_trigger_versions` 与 `event_trigger_actions` 两张用户拥有表，触发器版本按 owner/key/version 唯一，动作按 owner/version/position 有序且受允许类型约束；过滤快照和动作配置独立保存，未引入外键、CRUD、Outbox 或 Runtime 副作用。唯一 Alembic head 为 `0100_event_trigger_versions`，无 `CURRENT`。 |
| 2026-09-07 | FR-204 | 受影响 Python `py_compile`；领域模块 `ruff format --check`、定向 Pyright；无数据库直接断言（匹配、故障分类、未知故障 fail-closed、禁用触发器、动作幂等键）；`git diff --check` 与任务状态唯一性 | PASS：新增平台事件触发器契约保留 OpenHands 正式事件身份及 FlowRun/NodeRun/Attempt 关联；普通观察事件与状态驱动事件分类明确。网络／超时／不可用故障可作为恢复候选，鉴权／额度／策略／上下文／参数及未知故障均不自动恢复；动作仅允许平台治理类型，幂等键由触发器版本、正式事件 ID 和动作位置稳定生成。pytest 收集后因本机 Docker daemon 不可用被统一 PostgreSQL autouse fixture 阻断，未伪记为通过。唯一 Alembic head 为 `0099_remove_ws_default_model`，无 `CURRENT`。 |
| 2026-09-07 | FR-203 | 自动运行自愈／进度／冻结上下文定向 pytest（3 passed）；受影响 Python Ruff format/check、`compileall`；Web ESLint、TypeScript typecheck、production build；工作台定向 Playwright（1 passed）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：自动机器阶段不再被汇总为人工等待，历史 `WAITING_HUMAN + WAITING_START_CONFIRMATION` 会在下一次持久任务处理时按不可变 Snapshot／计划自愈；API 投影七阶段进度、后台重试次数／时间、脱敏错误和未推进提醒。节点上下文同时显示节点自定义内容的本轮应用状态、冻结 Context 文本及 Skill／MCP／Plugin／Agent 等能力身份。唯一 Alembic head 为 `0099_remove_ws_default_model`，无 `CURRENT`。常规空库迁移链仍被既有 `0003_runs` 与 `0092_node_run_names` 重复创建 `node_runs.name` 阻断；本次 3 条行为回归使用隔离远端 PostgreSQL 和仅测试的当前 ORM schema bootstrap，未修改已发布迁移。完整 Pyright 仍有仓库既有诊断，本切片新增路径未发现对应新增诊断。 |
| 2026-09-07 | FR-202 | Web ESLint、TypeScript typecheck；`git diff --check` | PASS：子智能体界面不再提供停止按钮；会话暂停时所有未完成子智能体均不计入运行中，并显示会话级停止提醒。 |
| 2026-09-07 | FR-201 | Web ESLint、TypeScript typecheck；`git diff --check` | PASS：中断关联错误事件显示用户主动停止提醒并隐藏底层异常详情；非中断错误渲染路径保持不变。 |
| 2026-09-07 | FR-200 | Web TypeScript typecheck；`git diff --check` | PASS：中断确认后的子任务不再显示为运行中、不再显示停止按钮或继续累加耗时；未修改 OpenHands。 |
| 2026-09-07 | FR-199 | Agent Task watchdog 定向 pytest（9 passed）；受影响 Python `py_compile`；Web TypeScript typecheck；`git diff --check` | PASS：watchdog 控制阶段通过事件响应投影给 Agent Workspace 与 FlowRun 节点会话，前端可区分观察、超时、确认中断、Runtime 恢复和处理失败；未修改 OpenHands，未声称子 Agent 已被单独取消。 |
| 2026-09-07 | FR-198 | Web ESLint、TypeScript typecheck、production build；新增连续运行自动交接定向 Playwright；`git diff --check` 与任务状态唯一性 | PASS：连续 Attempt 在 `WAITING_START_CONFIRMATION` 显示自动启动提示且不暴露逐步运行人工启动文案／按钮；逐步运行既有保存配置后左侧启动回归通过。整份工作台 Playwright 套件另有 2 条既有断言漂移（请求现含 `force_advance: false`、会话删除按钮使模糊角色选择器不再唯一），与本切片无关，未伪记为通过。 |
| 2026-09-07 | FR-197 | Web ESLint、TypeScript typecheck、production build；受影响 Python `py_compile`；`git diff --check` | PASS：事件批次向 Agent Workspace 与 FlowRun 节点会话返回受治理 Task usage；子智能体面板展示动态耗时、最近正式事件、摘要和 Task usage 指标；未暴露 Prompt/reasoning/原始日志。Ruff、pytest 在本机不可用（命令不存在），未伪记为通过。 |
| 2026-09-07 | FR-196 | watchdog／控制 lane 无 Docker 直接回归（9 passed）；受影响 Python Ruff check、`py_compile`；Docker Runtime `--init` 启动命令契约；Alembic head、任务状态唯一性与 `git diff --check` | PASS（代码与直接回归）：读取 lane 饱和时保留独立控制线程、连接和槽位；事件失响应／读取饱和触发正式 generation replacement；手动暂停对 RECONNECTING 幂等且 fences WATCH／CONFIRM／RESUME，冻结 Conversation identity 后禁止父会话自动续跑；Task interrupt pending 或事件不可用时有界 replacement；受管 Runtime 启动命令包含 `--init`。本机 Docker daemon 不可用，数据库 fixture 与真实容器／公网部署验证留待 commit 绑定远端发布；全量 Pyright 仍仅报告仓库既有诊断。唯一 Alembic head 为 `0099_remove_ws_default_model`。 |
| 2026-09-07 | FR-195 | 定时任务页面全宽浏览器回归（2 passed）；Web ESLint、TypeScript typecheck、production build；Alembic head、任务状态唯一性与 `git diff --check` | PASS：定时任务容器在 1440px 浏览器视口下与视口同宽，不再受独立 1280px 上限压缩；现有新建提示、整行展开和立即运行反馈回归均通过。唯一 Alembic head 为 `0099_remove_ws_default_model`。 |
| 2026-09-07 | FR-194 | 自动修订 Fork／提示词／第三次 Fork／第四次人工接管的无 Docker 直接回归（5 项）；强制输出 schema probe；受影响 Python Ruff／`py_compile`；Web ESLint、TypeScript typecheck、production build；Alembic heads、任务状态唯一性与 `git diff --check` | PASS（静态、构建与直接回归）：修订链严格基于上一次失败会话，第三次仍 Fork，第四次将 NodeRun 置为 `FAILED`、Run 置为 `WAITING_HUMAN`，保留可继续会话和填写输出后的审计化强制流转。唯一 Alembic head 为 `0099_remove_ws_default_model`。同一组 pytest 因本机 Docker daemon 不可用、Testcontainers PostgreSQL fixture 无法启动而在断言前报 5 个 setup errors，未伪记为通过。 |
| 2026-09-07 | FR-193 | 受影响 Python `compileall`、Ruff；Web TypeScript typecheck、ESLint、production build；Alembic heads、任务状态唯一性与 `git diff --check`；自动运行定向 pytest | PASS（静态与构建）：自动流转只按冻结控制边扇出，端口映射由平台绑定，已删除流转 Agent/sidecar 路径；唯一 Alembic head 为 `0099_remove_ws_default_model`。14 项自动运行 pytest 均在断言前因本机 Docker daemon 不可用、Testcontainers PostgreSQL fixture 无法启动而报 setup errors，未伪记为通过。 |
| 2026-09-07 | FR-192 | Python `compileall`、Ruff check；Web ESLint、TypeScript typecheck、production build；Alembic heads、任务状态唯一性与 `git diff --check` | PASS：工作区默认模型 API／ORM／偏好表与运行时 fallback 已删除；节点会话和门禁模型改为显式必选；Web 构建与静态检查通过，唯一 Alembic head 为 `0099_remove_ws_default_model`。Docker daemon 不可用，未运行迁移实跑或依赖 PostgreSQL 的集成测试。 |
| 2026-09-07 | FR-191 | watchdog 身份／竞态／lease fencing 定向 pytest（9 passed）；受影响 Python Ruff format/check、`py_compile`、watchdog 定向 Pyright（0 errors）；Web ESLint、TypeScript typecheck、production build；Alembic head、任务状态唯一性与 `git diff --check` | PASS：消息服务端发送成功后和 bootstrap 路径立即登记 Task deadline，事件读取保留补偿扫描；手动暂停不会误触发已 claim watchdog 或自动恢复父会话；超时在正式错误确认后调度 generation replacement、原 ID reload 和父会话续跑。唯一 Alembic head 为 `0098_schedule_templates_cron`。本机 Docker daemon 不可用，未运行依赖 Testcontainers PostgreSQL 的业务集成测试，未伪记为通过。 |
| 2026-09-07 | FR-190 | 受影响 Python Ruff、`py_compile`；Web ESLint、TypeScript typecheck、production build；定时任务与 FlowRun 工作台定向 Playwright（14 passed）；目标 pytest 收集（6 collected）；Alembic head、任务状态唯一性与 `git diff --check` | PASS（静态、构建与浏览器）：整行展开、立即运行反馈、父 FlowRun 连续记录恢复、派生目录、活跃记录删除、连续 Attempt 取消和错误反馈均通过浏览器回归；唯一 Alembic head 为 `0098_schedule_templates_cron`。6 项数据库定向 pytest 在断言前因本机 Docker daemon 不可用、Testcontainers PostgreSQL fixture 无法启动而报 setup errors，未伪记为通过。受影响的 4 个 Python 文件 Ruff format check 命中提交前已存在的格式基线，本切片未扩大无关格式化。 |
| 2026-09-06 | FR-189 | OpenHands 非严格事件页解码与原生 Task 生命周期定向 pytest（2 passed）；受影响 Python Ruff/Pyright；Web ESLint、TypeScript typecheck、production build；`git diff --check`、Alembic head 与任务状态唯一性 | PASS：含未转义换行的受管 OpenHands 响应可被读取，后续事件结构与正式 identity 校验不变；当前轮会显示具体工具或子代理任务说明。子代理面板仅提供受原生 interrupt 支持的“停止当前 Agent”，不伪造单子代理取消。 |
| 2026-09-06 | FR-188 | OpenHands 嵌套流与 HTTPX response 定向 pytest（3 passed）；WebSocket／普通取消／AnyIO 取消域回收直接单元检查（3 passed）；受影响 Python Ruff、`py_compile`、定向 Pyright；Compose 解析、Alembic head、任务状态唯一性与 `git diff --check` | PASS：消费端断开依次关闭 WebSocket Runtime 流、控制器子流和 HTTPX response；Runtime Provider 在 `StreamingResponse` 取消域已触发后仍完成远端 PID 回收和本地 `docker exec` 退出。数据库型测试入口仍受本机 Docker daemon 不可用阻断，当前回归均不依赖数据库并已直接执行。生产断连和中继活动数将在 commit 绑定定向部署后验证。 |
| 2026-09-06 | FR-187 | 受影响 Python Ruff、`py_compile`、定向 Pyright；并发取消／槽位回收、上下文传播、慢日志脱敏和中继 PID／心跳过滤直接单元检查；Linux 容器内中继控制探针；Compose 解析、Alembic head、任务状态唯一性与 `git diff --check` | PASS（实现与直接探针）：直接单元检查全部通过，Linux `/proc` 中继启动控制记录有效，Compose 解析和受影响文件 Ruff／语法检查通过。正式定向 pytest 9 项可收集，但隔离空库迁移在断言前被既有 `0092_node_run_names` 重复添加 `node_runs.name` 阻断，未伪记为通过；全量 Pyright 仍有仓库既有诊断，本切片新增基础设施文件无新增诊断。`compose_security_check.py` 仍因既有 stream-api 连接 docker-control 的基线规则失败，原始 Compose 语法有效。生产故障会话已在保留 Workspace、OpenHands state 与原 Conversation ID 的前提下清理 26 个孤儿中继并仅重启其 Runtime，events/search 恢复到约 76ms。 |
| 2026-09-06 | FR-185 | Agent Definition 创建范围、Runtime native `agent_definitions` 投影定向 pytest；受影响 Python Ruff/`py_compile`；Web ESLint、TypeScript typecheck、`git diff --check` | PASS（静态）：Ruff 与 `py_compile`、Web ESLint、TypeScript typecheck、`git diff --check` 通过。定向 pytest 在执行断言前因本机 Docker daemon 不可用、Testcontainers PostgreSQL fixture 无法启动而报 2 errors，未伪记为通过；受影响 Python 文件的 Ruff format check 同时报出既有格式差异，未作无关格式化。 |
| 2026-09-06 | FR-184 | Web ESLint、TypeScript typecheck、`git diff --check` | PASS：弹窗高度扣除遮罩层上下留白，且窄视口继续按两列呈现每页 6 项。生产浏览器复核随本切片定向发布执行。 |
| 2026-09-06 | FR-183 | Web ESLint、TypeScript typecheck、`git diff --check` | PASS：Marketplace 使用固定高度无滚动双分区布局；搜索、刷新、分页、解析和发布状态的类型检查通过。 |
| 2026-09-06 | FR-182 | 受影响 Python Ruff/`py_compile`、API Marketplace 回归、`git diff --check` | PASS：Marketplace 路由从 API 请求上下文获得 Plugin Resolver，线程化目录浏览不再抛出“Plugin resolver is not bound”。Docker daemon 在本机不可用，集成 fixture 由远端部署后的已认证请求验证。 |
| 2026-09-06 | FR-181 | Dockerfile 静态回归、受影响 Python Ruff/`py_compile`、`git diff --check` | PASS：platform 镜像显式安装 Git，OpenHands Marketplace 的 HEAD 解析不再因可执行文件缺失返回 503。Docker daemon 在本机不可用，未构建镜像或执行容器 smoke。 |
| 2026-09-06 | FR-180 | CLI Node 测试、语法检查、npm pack 清单、全部 FlowWeave Skill `quick_validate.py`、Alembic head、任务状态唯一性与 `git diff --check` | PASS：CLI 11 项测试通过，新增定时任务母版／occurrence 与 OpenHands Marketplace 映射均覆盖 dry-run URL、请求体和分页边界；`npm pack --dry-run` 仅包含 README、CLI 入口和 package metadata。11 个仓库 FlowWeave Skill 全部通过快速格式与 frontmatter 校验；唯一 Alembic head 为 `0098_schedule_templates_cron`，无 `CURRENT`，无 whitespace 错误。 |
| 2026-09-06 | FR-179 | 受影响 Python Ruff format/check、`py_compile`；Web ESLint、TypeScript typecheck；不依赖 Docker 的 Markdown／Hook／Marketplace 直接单元路径；`git diff --check` | PASS：Hook 新导入返回 410，原有记录未删除；OpenHands Marketplace 将公开仓库 HEAD 固定为完整 SHA 后才进入现有隔离解析；Agent Definition Markdown 正确冻结正文、触发示例及治理默认值。`pytest tests/test_capability_retirement.py` 尝试执行，但本机 Docker daemon 不可用，Testcontainers PostgreSQL fixture 在断言前失败（3 errors），未伪记为通过。 |
| 2026-09-06 | FR-178 | Web ESLint、TypeScript typecheck 与 `git diff --check` | PASS：Agent 会话能力筛选标签统一为 `all`／`plugin`／`MCP`／`skill`／`context`；不改变能力加载或 OpenHands Runtime 行为。 |
| 2026-09-06 | FR-175 | 受影响 Python `py_compile`、Ruff；Web ESLint、TypeScript typecheck、production build；`git diff --check`；取消后会话写入定向 pytest | PASS（静态与构建）：取消 Attempt 后 Runtime DTO 立即转为只读，前端停止订阅可写流并移除控制入口；后端所有关键会话、终端和工作区写路径都以同一 Attempt 围栏 fail closed，继续不再落入泛化 `VERSION_CONFLICT`。定向 pytest 因本机 Docker daemon 未运行、Testcontainers PostgreSQL fixture 无法启动而未执行断言，未伪记为通过。 |
| 2026-09-06 | FR-174 | 受影响 Python `py_compile`、Ruff；OpenHands events 请求定向 pytest；Web ESLint、TypeScript typecheck、production build；Alembic head、任务状态唯一性与 `git diff --check` | PASS（静态与请求契约）：运行中的 Command/Ctrl+Enter 不再调用 interrupt，而是按 FIFO 将消息追加到 OpenHands 正式 events 接口；UI 保留当前流式内容并在先前回合结束后跟随正式的下一未完成 user event，普通 Enter 仍只走本地顺序队列。外层与节点会话在 `running`／`executing` 时均不会模型重绑、分叉恢复或压缩，停止／确认仍拒绝写入。两项数据库定向 pytest 因本机 Docker daemon 未运行、Testcontainers PostgreSQL fixture 无法启动而未执行，未伪记为通过；不依赖数据库的 OpenHands events 请求测试通过。 |
| 2026-09-06 | FR-173 | 受影响 Python `py_compile`、Ruff；Web ESLint、TypeScript typecheck、production build；Alembic head、任务状态唯一性与 `git diff --check` | PASS（静态与构建）：工作区删除改为物理级联删除关联会话及私有附件；用户根附件路径在上传返回、发送和 sandbox 图片投影三处保持同一受限契约；Command/Ctrl+Enter 会等待原生暂停完成后优先发送，普通 Enter 继续排队。受影响 pytest 因本机 Docker daemon 未运行、Testcontainers PostgreSQL fixture 无法启动而未执行；定向 Playwright 因本地 Vite 服务不可达而未执行，均未伪记为通过。定向 Pyright 命中既有 `work_directories.py:395` 构造调用缺少 `working_path` 的 strict 基线诊断，未由本切片引入。 |
| 2026-09-06 | FR-172 | Python `py_compile`、Ruff；后端原生完成事件定向回归（直接运行，不依赖数据库容器）；Web ESLint、TypeScript typecheck、production build；FlowRun 工作台 Playwright（1 passed）；任务状态唯一性与 `git diff --check` | PASS：后续正式 FinishAction 在 `END_BLOCKED` 时回投 Artifact／END gate，而不是因 native status 已完成被丢弃；失败节点在选中和已配置状态下仍显示红色。逐步记录删除的 API 回归新增递归目录断言；完整 pytest 未能运行，因为本机 Docker daemon 不可用，Testcontainers PostgreSQL 在 fixture setup 前失败，未伪记为通过。定向 Pyright 仍命中仓库既有 strict 类型基线（2020 项），本切片新增代码未产生单独诊断。 |
| 2026-09-06 | FR-171 | Web ESLint、TypeScript typecheck、production build；能力仓库 Context Bundle 定向 Playwright（1 passed）；终端环境发布 IME 定向 Playwright（1 passed）；任务状态唯一性与 `git diff --check` | PASS：发送与最终回复分别以正式 OpenHands message timestamp 呈现 `HH:mm`，无有效 timestamp 时不会猜测也不会隐藏复制／编辑操作。成功提示有可访问关闭入口，浮层高度为 0px，不再压缩能力列表分页区域。中文 IME 候选确认不会调用发布接口，独立 Enter 才提交。未修改 OpenHands、Conversation/Event 持久化、Runtime、FlowRun 或能力导入契约。 |
| 2026-09-05 | FR-170 | 受影响 Python Ruff check、`py_compile`、定向 Pyright（0 errors）、Alembic head、任务状态唯一性与 `git diff --check`；Runtime Provider／Sandbox／wakeup 定向 pytest | PASS（静态）：Worker 可订阅 `/v1/runtimes/events`，未授权 bearer 继续拒绝；回归覆盖 Attempt Runtime 的 TTL/hard-expiry 保留、物理丢失不静默重建、永久 FlowRun 删除回收 Attempt Runtime。定向 pytest 未执行断言：本机 Docker daemon 不可用，Testcontainers PostgreSQL fixture 在 collection setup 失败；未伪记为通过。生产将使用已提交源码镜像重建并验证 Worker 订阅、服务日志与现有会话不被删除。 |
| 2026-09-05 | FR-169 | CLI Node 测试（10 passed）、语法检查与 typecheck；npm pack 与隔离安装 smoke；全部 FlowWeave Skill `quick_validate.py`（11 passed）；Alembic head、任务状态唯一性、敏感值扫描与 `git diff --check` | PASS：真实本地测试服务验证登录 Cookie 获取、`0600` 会话文件、HTTP／WebSocket 自动鉴权、跨 base URL 拒绝和退出清理；调度创建、CAS 暂停／恢复、手动触发与删除映射通过。npm 包清单仅含 README、CLI 入口和 package metadata，隔离安装后的 `flowweave --help` 包含 auth／schedule；唯一 Alembic head 为 `0097_record_ws_path`，无 `CURRENT` 或下一切片。 |
| 2026-09-05 | FR-168 | Web ESLint、TypeScript typecheck、production build；Agent 工作台定向 Playwright；本地真实页面 DOM／视觉核对；Alembic head、任务状态唯一性与 `git diff --check` | PASS：工作区分组的新建会话和删除按钮均为 26×26、0px 边框、透明背景和统一绿色；删除按钮不再常驻红色背景，悬停与键盘聚焦反馈保留。定向 Playwright 1 passed，Web 三项检查通过；未改变会话或工作区行为。 |
| 2026-09-05 | FR-166 | 受影响 Python `py_compile`；`git diff --check`；Ruff | PASS（静态）：独立 Agent 根目录改为用户 UUID，Runtime 挂载与 OpenHands Handle 对齐；节点物理 Runtime 丢失进入幂等重建路径并保留原 Session/Conversation。Ruff 因本机未安装未执行；真实 Docker／PostgreSQL／Runtime replacement 验证留待 FR-12。 |
| 2026-09-05 | FR-165 | Web ESLint、TypeScript typecheck、production build；Alembic head、任务状态唯一性与 `git diff --check`；流程编排定向 Playwright | PASS（静态与构建）：目录折叠和顶部导航间距通过 Web 检查，唯一 Alembic head 为 `0097_record_ws_path`，无 `CURRENT`。Playwright 因本地 Web／API 服务未运行未执行目标断言，未伪记为通过。 |
| 2026-09-05 | FR-164 | commit 绑定 Platform／Web linux/amd64 远端构建与定向发布；Migration、Compose 健康态、内外网前缀路由、静态 JS、Agent 深层路由、FastGPT 根入口与登录态浏览器请求 | PASS（发布与基础可用性）：commit `2f23110` 已发布，Migration 为 `Exited (0)`，API／Runtime Provider healthy，Worker／Web 为 Up，页面和带前缀 API 请求正常。BLOCKED（真实暂停）：既有 Agent Workspace Runtime 的 `/runtime/workspace` 只读挂载导致 OpenHands 创建工作目录时报 `Errno 30`、新会话 API 返回 502，未进入暂停按钮阶段，未伪记为通过。 |
| 2026-09-05 | FR-164 | OpenHands 错误投影定向 pytest（2 passed）；Python `py_compile`、Ruff；Web ESLint、TypeScript typecheck/production build；Alembic head、任务状态唯一性与 `git diff --check`；定向 Agent Workspace Playwright | PASS（适配器与静态检查）：暂停产生的合成 `AgentErrorEvent` 保留正式诊断内容但不再渲染任何提示，真实错误展示不变。唯一 Alembic head 为 `0097_record_ws_path`。Playwright 因本地 API 未启动在 Agent 会话导航前超时，目标暂停断言未执行、未伪记为通过。 |
| 2026-09-05 | FR-163 | Web ESLint、TypeScript typecheck/production build；linux/amd64 Web 定向发布；真实逐步运行启动、Conversation binding 与深层会话页面 | PASS：启动请求返回 200，Attempt 进入 EXECUTING，binding 使用记录级 UUID 根目录且新会话正常执行；失败请求已具备可见反馈。 |
| 2026-09-05 | FR-162 | 受影响 Python `py_compile`；`git diff --check`；远端 PostgreSQL 约束与真实 FlowRun Attempt 启动请求 | PASS：新增迁移已应用后，记录级 `/runtime/workspace/<UUID>` binding 可写入；历史路径保持兼容，真实启动请求不再因 `ck_agent_conversation_working_directory` 返回 409。 |
| 2026-09-05 | FR-161 | 受影响 Python `py_compile`、Ruff；Runtime Provider 规格单测；`git diff --check`；Docker Provider 定向 pytest | PASS（静态与纯模型）：历史持久规格可被 Runtime Provider 解析，部分 shared-project 规格仍拒绝；挂载与历史恢复代码通过语法和 whitespace 检查。容器/数据库相关 3 个定向 pytest 因本机 Docker daemon 未运行、Testcontainers PostgreSQL fixture 在 setup 阶段失败而未执行断言，未伪记为通过。 |
| 2026-09-05 | FR-159 | 受影响 Python `py_compile`、Ruff format/check、生产源码定向 Pyright（0 errors）；纯逻辑旧 schema 哈希兼容／空字段稳定／真实漂移拒绝探针；Alembic head、任务状态唯一性与 `git diff --check`；定向平台 pytest | PASS（静态与纯逻辑）：旧 FlowRun、Agent Workspace 及新增 Attempt schema 的既有容器哈希可精确兼容，新哈希不受可选空字段影响，真实 allocation 漂移继续返回 `SANDBOX_RESOURCE_CONFLICT`；Agent Runtime 健康态和镜像 N+1 恢复代码通过静态检查。唯一 Alembic head 为 `0096_shared_business_resources`。9 个定向 pytest 因本机 Docker daemon 未运行、Testcontainers PostgreSQL fixture 在 setup 阶段失败而未执行断言，未伪记为通过。 |
| 2026-09-05 | FR-158 | Web ESLint、TypeScript typecheck/production build；定向 Playwright（1 passed）；`git diff --check` 与任务状态唯一性 | PASS：发送后的会话引用卡片可点击，弹窗显示完整所选文本，“定位原消息”关闭预览并滚回 source event；正文仍不展开引用内容。 |
| 2026-09-05 | FR-156 | Web ESLint、TypeScript typecheck/production build；FlowRun Workbench 定向 Playwright（7 passed，新增逐步配置保存后启动与直接启动独立分类覆盖）；受影响 Python `py_compile`、Ruff；Alembic head、`git diff --check` 与任务状态唯一性；定向平台 pytest；全量 Pyright 基线复核 | PASS（静态与浏览器）：三类记录与统一右侧面板生效，逐步保存不立即执行，记录行启动使用冻结提示词，直接启动独立建档；唯一 Alembic head 为 `0092_node_run_names`。定向平台 pytest 因本机 Docker daemon 未运行，Testcontainers PostgreSQL fixture 在 setup 阶段失败，4 个目标测试未执行断言，未伪记为通过。Pyright 仍报告仓库既有 40 项 Unknown／类型基线错误，本切片新增行无新增诊断。 |
| 2026-09-04 | FR-155 | Web ESLint、TypeScript typecheck/production build；FlowRun Workbench 定向 Playwright（6 passed，新增 Command/Shift 多选删除与最后点击拷贝目标覆盖）；`git diff --check`、任务状态唯一性 | PASS：单节点与自动运行记录均支持 Command/Control 追加和 Shift 连续选择，删除仅发送选中记录的精确 DELETE；单节点运行中记录继续阻止批量删除，拷贝对话框始终使用最后点击的自动记录名称。 |
| 2026-09-04 | FR-157 | Web ESLint、TypeScript typecheck/production build；定向 Playwright（1 passed）；受影响 Python `py_compile`、Ruff、直接投影断言、Alembic head、`git diff --check` | PASS：选中文本可加入编辑器并作为可移除引用 chip 发送；浏览器请求携带 event ID 与文本，发送消息只呈现“会话引用 1”附件卡片、不会展开所选原文；引用和普通附件可共同投影。定向 pytest 因本机 Docker daemon 未运行、Testcontainers PostgreSQL fixture 在收集阶段失败，未伪记为通过。唯一 Alembic head 为 `0092_node_run_names`。 |
| 2026-09-04 | FR-154 | Web ESLint、TypeScript typecheck/production build；FlowRun Workbench 定向 Playwright（5 passed）；受影响 Python `py_compile`、Ruff、Alembic head、`git diff --check` | PASS（静态与浏览器）：两类记录点击“拷贝”后先展示可编辑副本名称，确认时请求体携带名称且列表显示命名副本；取消不提交请求。新增 `0092_node_run_names`，唯一 Alembic head。定向平台 pytest 因本机 Docker daemon 未运行，Testcontainers PostgreSQL fixture 在收集阶段失败；未伪记为通过。Pyright 报告 service.py 中本切片外既有 15 项 Unknown/cast 基线错误，本次新增的拷贝代码未产生诊断。 |
| 2026-09-04 | FR-153 | Web ESLint、TypeScript typecheck/production build；定向 FlowRun Workbench Playwright（5 passed）；受影响 Python `py_compile`、Ruff、`git diff --check`；定向平台 pytest | PASS（静态与浏览器）：两种记录都可从左侧操作区发起拷贝，副本立即插入并选中；单节点副本只保留启动配置和独立输入副本，自动副本仍归属原父 FlowRun 且没有执行历史。定向 pytest 因本机 Docker daemon 未运行，Testcontainers PostgreSQL fixture 在收集阶段失败，未伪记为通过。仓库配置的 Pyright 能解析依赖，但受影响 `service.py` 报告 15 个该切片外既有 Unknown/cast 基线错误；本次新增复制代码未产生诊断。 |
| 2026-09-04 | FR-152 | 受影响 Python `py_compile`、Ruff format/check、生产文件定向 Pyright（0 errors）、`git diff --check`；定向 `test_conversations.py` pytest | PASS：静态检查通过，收敛路径受精确原生 `paused` 与 Attempt CAS 双重限制。pytest 未能执行断言：本机 Docker daemon 未运行，Testcontainers PostgreSQL fixture 在收集时失败；未伪记为通过。测试模块的定向 Pyright 另有既有跨模块兼容导入基线错误，生产文件为 0 errors。 |
| 2026-09-04 | FR-151 | 三类容器启动命令直接 smoke、受影响 Python `py_compile`、Ruff check、`git diff --check` | PASS：Setup、FlowRun 和默认 Agent Workspace 均使用持久 HOME 下的 npm prefix，终端与 Agent Server 保留并扩展镜像 PATH。定向 pytest 因本机 Docker daemon 未运行、全局 Testcontainers PostgreSQL fixture 无法启动而未执行，未伪记为通过。 |
| 2026-09-04 | FR-150 | CLI `npm test`（6 passed）、Node 语法检查、npm pack 清单、三份 Skill `quick_validate.py`、`git diff --check` | PASS：四个新增删除接口均有快捷命令和 dry-run 请求映射；批量命令拒绝缺少精确目标，Skill 与服务端范围、递归和引用保护语义一致。 |
| 2026-09-04 | FR-148 | CLI `npm test`（5 passed）、Node 语法检查、Skill 快速校验、`git diff --check` | PASS：维护快捷命令均以平台 API 和可审计 dry-run 映射实现，Skill 操作说明与服务端保护语义一致。 |
| 2026-09-04 | FR-147 | 受影响 Python `py_compile`、Ruff format/check；Web TypeScript typecheck、ESLint；Alembic heads；`git diff --check` | PASS：唯一迁移 head 为 `0090_env_version_desc`。目录提升、工作区范围校验、批量认证精确 ID 校验和版本说明持久化均已落入平台服务层；未运行容器/数据库行为测试。 |
| 2026-09-04 | FR-149 | Web ESLint、TypeScript typecheck、production build；FlowRun Workbench 定向 Playwright（5 passed）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：运行主区不再渲染重复标题；保留返回入口、快照同步和终态删除。选中节点在画布内显示高对比边框、外圈和“已选中”徽标。唯一 Alembic head 为 `0089_website_credentials`，无 `CURRENT` 或下一切片。 |
| 2026-09-03 | FR-146 | 受影响 Python `py_compile`、Ruff format/check；Web TypeScript typecheck；`git diff --check` | PASS：仅 `AUTOMATIC_RUNTIME_DELIVERY_FAILED` 中明确的 `RUNTIME_OUTPUT_MISSING` 可经版本 CAS 回到运行态并对账；其他失败路径未放宽。生产 FlowRun 将作为本切片的真实状态机验收。 |
| 2026-09-03 | FR-145 | 受影响 Python `py_compile`、Ruff format/check；OpenHands 输出适配器定向 pytest（17 passed）；`git diff --check` | PASS：重启后的正式 FinishAction 继续按冻结合同解析；相对 FILE 路径只落在共享项目根。完整 `test_openhands.py` 另有 1 个 FR-143 后遗断言（仍期待已从 Agent 可见输出合同移除的 `run_name`）失败，和本切片无关，未伪记为通过。 |
| 2026-09-03 | FR-144 | 受影响 Python `py_compile`、Ruff format/check；OpenHands 输出适配器 pytest（7 passed）；`git diff --check`；任务状态唯一性 | PASS：候选 FILE 读取与实际共享项目根对齐，输出解析根保持私有且受限于 `/runtime/workspace/project`；无 wake-up 通知时会投递有界、幂等 REST 协调，不直接改写业务状态。候选预览和 Worker 集成 pytest 均因本机 Docker 守护进程未运行、Testcontainers 无法创建 PostgreSQL 而未执行，未伪记为通过。 |
| 2026-09-03 | FR-143A | Web TypeScript typecheck、ESLint、production build；定向 Playwright（1 passed）；`git diff --check` | PASS：新会话 `/` 菜单同时显示 OpenHands 原生能力分区与命令/MCP 加载空态。`/condense` 在 OpenHands Conversation 尚未由首条消息创建前为禁用项且不可选；已有会话继续走原生压缩路径。未修改 Runtime、OpenHands API 或会话持久化。 |
| 2026-09-03 | FR-143 | OpenHands 输出适配器 pytest（16 passed）；Python `py_compile` 与定向 Ruff；Web TypeScript typecheck、ESLint；`git diff --check` | PASS：执行提示词不再泄露节点持久目录或 `workspace_root`，FILE 只接收相对 POSIX 路径并在服务端解析。节点会话的候选 FILE 预览经冻结字段和 Attempt 工作区重新校验后以 sandboxed inline 响应打开，不暴露实际路径且不登记 Artifact。新增服务层候选预览测试受本机 Docker 守护进程不可用阻塞（testcontainers 无法创建 PostgreSQL），未伪记为通过。 |
| 2026-09-03 | FR-142 | 前缀部署环境下的定向 Playwright（2 passed：空 API 基址时节点目录／资产请求保留 `/flowweave` 前缀并渲染返回资产）；Web ESLint、TypeScript typecheck、production build、`git diff --check` | PASS：FR-139 的前缀静态资源修复曾将 Docker 声明的空 `VITE_API_BASE_URL` 当作有效根 API 基址，令真实浏览器错误请求 FastGPT 的 `/api/v1/node-assets` 并把 404 降级显示为 0 条。远端只读取证确认 PostgreSQL 与受保护 FlowWeave API 中的节点资产完整；API 基址现将空值视作未配置并回退 `/flowweave`。后续非根路径部署必须验证一个真实 API 请求的完整前缀。 |
| 2026-09-02 | FR-140 | FlowRun Workbench 定向 Playwright（3 passed，覆盖节点拖拽、控制／产物流转边和可见端口）；Web ESLint、TypeScript typecheck、production build；Alembic head、任务状态唯一性与 `git diff --check` | PASS：运行快照图复用流程编排的节点、端口和边样式；节点可在当前浏览器视图自由拖拽，运行状态刷新与节点选择均不重置布局，且不写回冻结 Snapshot 或流程定义。唯一 Alembic head 为 `0088_physical_delete_no_fks`；无 `CURRENT`。 |
| 2026-09-03 | FR-141 | Web TypeScript typecheck、ESLint、production build；当前隔离工作树 Vite（4174）上的 `flow-run-workbench-feedback.spec.ts`（3 passed）；`git diff --check`、任务状态唯一性 | PASS：手动节点控制台和自动运行草稿编辑器均通过同一 `NodeConfigurationPanel` 渲染，标题、启动方式、四个配置页签、内容滚动和保存反馈壳统一；手动会话启动仍可用，自动草稿会话启动继续禁用。先前 5173 指向另一工作树的旧 Vite bundle，已改用当前隔离工作树的 4174 服务重新验证。未修改后端、迁移、Runtime 或 OpenHands 契约。 |
| 2026-09-02 | FR-139 | 前缀生产构建 HTML 路径断言；Web ESLint、TypeScript typecheck；linux/amd64 Web 镜像构建、Compose Web 单服务替换；公网 JS/CSS、FlowWeave API、FastGPT 登录页与浏览器应用外壳验证 | PASS：Dockerfile 默认生产基路径为 `/flowweave/`，HTML 只引用 `/flowweave/assets/index-DBMHJl84.js` 和前缀 CSS。远端 Web 镜像为 `sha256:32a80a…ff7d4c`（linux/amd64），仅 Web 容器重建；公网前缀 JS/CSS 均为 200，浏览器可加载“终端环境”入口，API 与 FastGPT 登录页保持成功。 |
| 2026-09-02 | FR-138 | 环境配置终端定向 Playwright（tmux 鼠标上报下普通拖拽复制且不发送 PTY 鼠标序列）；Web ESLint、TypeScript typecheck、production build、`git diff --check`；linux/amd64 Web 镜像构建、Compose 配置与 Web 单服务替换、静态资产 SHA-256、远端服务/公网入口健康检查 | PASS：环境配置终端捕获普通左键拖拽并使用 xterm 公共 selection API 保留选区，复制内容为终端文本，PTY 未收到鼠标序列。Web 构建产物 `index-szfa_8IM.js` SHA-256 为 `9b9cda…4c033e`，远端 `flowweave-web:remote-amd64` 更新为 `sha256:caf3bc…5868d`（linux/amd64）；仅 `web` 容器 force-recreate，API、Runtime Provider、Worker 与数据库未重启。`/flowweave/`、`/flowweave/api/v1/flows` 和 FastGPT 登录页均返回成功。公网匿名浏览器会话不能进入受当前登录入口保护的“终端环境”菜单，未将该项伪记为通过；已通过静态产物一致性和本机精确交互回归验证。 |
| 2026-09-02 | FR-137 | 已保存流程校验定向 API pytest（2 passed）；受影响 Python Ruff、生产源码 Pyright（0 errors）与 `py_compile`；Alembic head、任务状态唯一性与 `git diff --check`；linux/amd64 平台镜像构建、Migration、运行镜像、服务健康、原 500 流程及公网入口实测 | PASS：严格写模型由持久化读取投影显式重建，合法流程返回 200，非法自环仍返回 `FLOW_GRAPH_INVALID` 422。远端 API／Runtime Provider healthy、Worker Up、Migration Exited (0)，三个常驻平台进程统一运行镜像 `sha256:bcb3239fb69dc9c991c4af43e503545dd015d0a483baae88f3a9f105a25a2331`；公网 FlowWeave API、页面、Agent 深层路由及 FastGPT 登录页均为 200。唯一 Alembic head 为 `0088_physical_delete_no_fks`；无 `CURRENT`。 |
| 2026-09-02 | FR-136 | Web ESLint、TypeScript typecheck、production build；当前源码 Vite 定向 Playwright（1 passed，覆盖长说明省略及卡片几何边界）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：节点卡片使用稳定三列两行布局，标题与说明占据可收缩中列，长说明单行省略且不越过卡片右边界或底边；25 张卡片首屏与无分页行为保持。唯一 Alembic head 为 `0088_physical_delete_no_fks`；无 `CURRENT`。 |
| 2026-09-02 | FR-135 | 固定 OpenHands 1.44.0 `BuildOptions.install_acp_providers` 与 Dockerfile 空集合早退取证；Environment pytest（36 passed）；受影响 Ruff、生产源码 Pyright（0 errors）与 `py_compile`；Alembic head、任务状态唯一性和 `git diff --check`；远端 BuildKit、Runtime contract/provenance、数据库、正式 API、Migration 与服务健康实测 | PASS：远端动态 Environment Runtime 显式使用 ACP-free 正式构建输入，`acp-providers` 输出空集合早退且未执行自身 APT，`source-minimal` 由此前 4.3 秒 `NOSPLIT` 失败变为 5 分 38 秒完成。精确 overlay allowlist 与仓库补丁 SHA-256 `19715a…f56a` 对齐。追加式 v3 `987d6124-68a8-4aac-b5a3-0c301706d9e8` 为 READY、Runtime compatible，contract/tool probe PASSED；幂等重试未创建第二次 source-minimal 构建。Migration Exited (0)，Runtime Provider/API healthy、Worker Up，四进程镜像 ID 均为 `4eccd7…cea85`。本机 Docker Desktop 两次 amd64 QEMU `uv sync` 均以 139 失败，远端完整重建又受同一 HTTP Debian `NOSPLIT` 阻断，故在已验收的 linux/amd64 平台镜像上以受控增量层部署当前两个生产文件；无 `CURRENT`。 |
| 2026-09-02 | FR-133 | 平台能力请求模型／领域校验定向 pytest（11 passed）；受影响 Ruff、定向 Pyright（0 errors）；Web ESLint、TypeScript typecheck、production build；源码 Vite 与部署后 5173 定向 Playwright（各 2 passed，覆盖新会话一次选择 31 项及当前会话 30→31）；Alembic head、任务状态唯一性、静态包与 `git diff --check`；本地共享平台和 Web 镜像重建、Migration 与健康检查 | PASS：FlowWeave 的 Skill、MCP、Plugin、Context 和运行预设合计 30 项人为限制已从前端、请求模型和领域校验移除；真实能力冲突、发布／类型、MCP readiness 与 OpenHands 原生加载校验保持。无缓存构建因外部 `uv` wheel 下载长期停滞后中止，随后复用固定依赖缓存成功打包当前源码；Migration `Exited (0)`，API／Runtime Provider healthy，Worker／Web Up，部署后两条 31 项浏览器回归通过，新静态包不含 `/ 30` 计数。唯一 Alembic head 为 `0088_physical_delete_no_fks`；无 `CURRENT`。 |
| 2026-09-02 | FR-132 | Runtime replacement pytest（4 passed）；受影响 Ruff；生产源码 Pyright（0 errors）；Web ESLint、TypeScript typecheck、production build；定向 API/Worker/Web 重建部署；真实 Run generation 2、ACTIVE locator、原 Conversation persistence 与 5173 代理复验；Alembic head、任务状态唯一性与 `git diff --check` | PASS：replacement 只以 ACTIVE Flow 节点 Conversation 做原 ID／事件身份探针，不再选择已删除或未完成预留；事故 Run 从错误 DEGRADED 状态安全恢复为 ACTIVE，原 Workspace、Conversation/Event 和 generation 2 保持不变。动态 API GET 禁止浏览器缓存，运行列表可读取恢复后的状态。唯一 Alembic head 为 `0088_physical_delete_no_fks`；无 `CURRENT`。 |
| 2026-09-02 | FR-131 | 平台完整 pytest（567 passed）；删除／会话／工作目录／架构相关回归（101 passed）与确认批次阻塞定向回归（11 passed）；能力删除及环境 Sandbox 先回收竞态回归；受影响 Ruff、定向 Pyright（0 errors）；OpenAPI 契约；Web ESLint、TypeScript typecheck、production build；PostgreSQL 空库、历史基线 downgrade／upgrade 迁移矩阵；ORM 与数据库零外键门禁；Alembic head、任务状态唯一性与 `git diff --check` | PASS：用户显式删除改为完整记录图物理删除；FlowRun 显式递归清理嵌套自动运行及全部 Attempt 级引用，截图中的确认批次约束冲突已回归覆盖。环境清理在 Provider 先删除 Sandbox 账本时也显式清空 Setup Session locator，不依赖 `ON DELETE SET NULL`。迁移清理历史墓碑并移除全部数据库外键，ORM 元数据保持零外键。唯一 Alembic head 为 `0088_physical_delete_no_fks`；无 `CURRENT`。完整平台 Pyright 仍仅有 `capability_imports.py` 的 10 个既有 Context Bundle 类型错误，本切片新增／受影响路径定向检查为 0 errors。 |
| 2026-09-02 | FR-130 | CHAT 人工产出平台定向 pytest（3 passed，覆盖 URL／FILE、越界路径、合同缺失、CAS 与完成门禁）；受影响 Python Ruff 与定向 Pyright（0 errors）；Web ESLint、TypeScript typecheck、production build；当前源码 Vite Workbench 定向 Playwright（2 passed）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：已启动自动记录投影自身 NodeRun／Attempt，未激活节点置灰，人工处理与可恢复失败显示既有合法入口且不提供无效人工验收／取消。CHAT 会话不解析聊天正文；显式合同提交由服务端复核 URL 或共享项目文件，复制不可变 Artifact 并运行冻结完成门禁，通过后复用人工验收与 FR-120 流转。完整平台 Pyright 仍被未改动 `capability_imports.py` 的 10 个既有 Context 类型错误阻塞，本切片涉及文件定向检查为 0 errors。唯一 Alembic head 为 `0087_nested_automatic_runs`；无 `CURRENT` 或下一切片。 |
|---|---|---|---|
| 2026-09-02 | FR-128 | Context Bundle／Context capability 定向 pytest（43 passed）；受影响 Python Ruff；Web ESLint、TypeScript typecheck、production build；当前源码 Vite 定向 Playwright（3 passed，覆盖 ZIP 解析、目录编辑/确认发布与冻结资料目录预览）；`git diff --check` | PASS：Context 保持唯一能力类型。资料包先由服务端安全解析，再只允许用户调整已验证文档的标题、顺序和入口；服务端复核全量文档、内容身份与唯一固定的“后文覆盖前文”规则。查看接口及前端资料包预览同时显示冻结目录、入口、全量加载事实和编译文本。普通文本拒绝 Bundle Manifest；未修改 Runtime、OpenHands 或数据库契约。FR-128 完成后无 `CURRENT`。 |
| 2026-09-02 | FR-129 | 独立 worktree 当前源码 Vite 定向 Playwright（1 passed，覆盖自动 Tab 中性单节点配置入口、自动记录专属流程、共享配置页签／卡片和保存反馈）；Web ESLint、TypeScript typecheck、production build；Alembic head、任务状态唯一性与 `git diff --check` | PASS：自动记录节点配置复用单节点运行的启动方式、输入与上下文、Agent、门禁和执行记录结构，保存仍写入既有自动节点计划；自动 Tab 未选择记录时恢复可发起普通单节点运行的中性流程，选择记录后才绑定该记录。唯一 Alembic head 为 `0087_nested_automatic_runs`；无 `CURRENT` 或下一切片。 |
| 2026-09-01 | FR-124A | Agent Workspace／OpenHands／FlowRun 会话／架构边界合并 pytest（181 passed）；受影响 Python Ruff、全量 Pyright（0 errors）；Web TypeScript typecheck、ESLint、production build；Alembic head、任务状态唯一性与 `git diff --check` | PASS：一级 Agent Workspace 首发后由一次性 FlowWeave 元数据任务按冻结供应商的 Chat Completions 或 streaming Responses 正式协议生成标题；失败保留首句兜底，generation CAS 防止延迟结果覆盖手动改名，任务完成不伪造发送活动且首条消息种子及时脱敏。固定 OpenHands `1.44.0` 原生 `autotitle` 关闭，源码 overlay 不再修改标题路径。一级工作区和 FlowRun 节点会话在正式发送或重发被 Runtime 接受后更新 binding 活动时间，列表按活动时间及稳定次级键倒序；待生成标题仅在可见 `PENDING` 会话存在时轮询。唯一 Alembic head 为 `0087_nested_automatic_runs`；无 `CURRENT`，下一切片仍为 FR-128。 |
| 2026-09-01 | FR-127 | 当前源码独立 Vite 定向 Playwright（1 passed，覆盖手动／自动记录重复点击、左栏／标题／画布空白退出、自动中性图不可配置、反馈条几何可见性和服务端拒绝反馈）；Web ESLint、TypeScript typecheck、production build；Alembic head、任务状态唯一性与 `git diff --check` | PASS：所有退出入口统一关闭右栏并恢复中性流程图；自动模式无记录时节点不可选，选中草稿后恢复配置；保存反馈位于侧栏标题下方且完整处于侧栏可见区域。唯一 Alembic head 为 `0087_nested_automatic_runs`；FR-127 完成后无 `CURRENT`，下一切片为 FR-128 Context Bundle 表单编辑与资料包预览。 |
| 2026-09-01 | FR-126 | Context Bundle 定向 pytest（7 passed）；完整 `test_capability_imports.py`（42 passed）与 `test_context_capabilities.py`（3 passed）；受影响 Ruff format/check、`py_compile`、Alembic head、任务状态唯一性与 `git diff --check` | PASS：Bundle 仍是单个 `CONTEXT` Version，内部确定性生成 Manifest 并编译全部文档到现有系统后缀兼容文本；ZIP 单顶层目录自动归一化，根 README 被建议为入口，原始 ZIP 以 `application/zip` 不可变保存，查看接口可返回可读编译内容。路径穿越、Windows／POSIX 绝对路径、重复路径、空文件、明文 Secret 与符号链接均被拒绝。唯一 Alembic head 为 `0087_nested_automatic_runs`；FR-126 完成后无 `CURRENT`，下一切片为 FR-127 表单编辑与资料包预览。 |
| 2026-09-01 | FR-125 | Web ESLint、TypeScript typecheck；当前源码 Vite 定向 Playwright（1 passed）；`git diff --check`、Alembic head 与任务状态唯一性 | PASS：节点资产页桌面紧凑网格每页显示 25 张卡片，完整 5×5 首屏不再把第 25 张提前移至第二页；25 个节点时不显示分页控件。唯一 Alembic head 为 `0087_nested_automatic_runs`，FR-125 完成后无 `CURRENT` 或后续切片。 |
| 2026-09-01 | FR-124 | Web ESLint、TypeScript typecheck、production build；当前源码 Vite 定向 Playwright（1 passed）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：未选择运行记录时冻结流程图不再隐式投影“当前激活”或运行次数，显式选择单节点记录后才展示执行事实；自动草稿首次保存会提交当前默认节点计划，并在按钮旁展示保存成功、剩余就绪缺项或服务端拒绝。唯一 Alembic head 为 `0087_nested_automatic_runs`；FR-124 完成后无 `CURRENT` 或后续切片。 |
| 2026-09-01 | FR-123 | 平台完整 pytest（546 passed）；架构／契约／Runtime replacement 合并回归（54 passed）；自动调度与恢复定向 pytest（30 passed）；全量 Pyright（0 errors）、受影响 Ruff、OpenAPI、Web ESLint／TypeScript／production build、Compose 安全与迁移矩阵；源码及部署后双模式 Playwright（部署后 3 passed）；无缓存完整镜像重建与 Compose 部署；真实 OpenHands 手动／自动单节点执行、原生 Conversation/Event、失败投影及 generation 1→2 replacement | PASS：自动启动响应保持零 Runtime／NodeRun 副作用，Worker 接管后完成真实自动链路；手动链路到达 `WAITING_ACCEPTANCE` 并正式验收，两个 FlowRun 最终均完成。每个 FlowRun 只有一个 Runtime Session 和一个 active generation，Conversation 使用独立原生 ID。replacement 后 Runtime Session、Conversation ID 与 8 个原事件 ID 不变，旧 generation 删除。外网 Codex 不可达被安全投影为 `RUNTIME_FAILED`，容器内可达 `kiro-go` 的双模式链路通过。唯一 Alembic head/current 为 `0086_run_modes_auto_drafts`；FR-123 完成后无 `CURRENT` 或后续切片。 |
| 2026-09-01 | FR-122 | 自动调度／安全／恢复定向 pytest（26 passed）；受影响平台回归（72 passed）；OpenAPI 契约（4 passed）；Ruff、Pyright（0 errors）；Web ESLint、TypeScript typecheck、production build；Alembic head、任务状态唯一性与 `git diff --check` | PASS：冻结响应无 Runtime／NodeRun 副作用并原子留下唯一 Worker 投递；自动链路按冻结预设完成两节点端口传递。门禁与流转 Agent 使用独立零能力 Conversation，流转结果经 lease、CAS 和冻结拓扑复核；越权选择不创建下游并进入人工介入。自动阶段丢失投递可恢复，耗尽失败形成可见投影；自动运行拒绝人工完成但允许取消。唯一 Alembic head 为 `0086_run_modes_auto_drafts`；唯一 `CURRENT` 已移至 FR-123。 |
| 2026-09-01 | FR-121 | 自动草稿平台回归（8 passed，含就绪缺项、幂等冻结、误投递 Runtime 任务 fail closed、Artifact 复制归属）；受影响 Ruff 与全量 Pyright；OpenAPI 契约；Web ESLint、TypeScript typecheck、production build；源码 Vite 定向 Playwright（1 passed）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：Workbench 可从任意起始节点创建并逐节点编辑自动草稿，复用 URL／FILE 输入、提示词、Agent、Context、能力和独立门禁配置；映射输入只读展示上游来源，缺失输入形成服务端就绪缺项。启动仅把计划幂等冻结为 `FROZEN`，不创建 Runtime、NodeRun、Attempt 或后台任务，冻结后只能复制为重新归属 Artifact 的新草稿。唯一 Alembic head 为 `0086_run_modes_auto_drafts`；无 `CURRENT`，下一切片为 FR-122。 |
| 2026-09-01 | FR-120 | `test_api.py` 全量（40 passed，含同节点唯一、完成命令幂等重放、真实分支／汇聚、循环定义拒绝、完整运行链路）；受影响 Ruff/`py_compile`；Web TypeScript、ESLint、production build；源码 Vite 定向 Playwright（1 passed）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：手动完成只创建可配置的冻结下游 NodeRun，并绑定映射产物而不启动 Agent；同组节点唯一，修订继续使用 Attempt，重复完成不创建第二条下游记录，未到达节点与循环 fail closed。页面订阅新的完成／流转事件且无重复 NodeRun 操作，已到达节点可在刷新后继续使用完整表单。唯一 Alembic head 为 `0086_run_modes_auto_drafts`；无 `CURRENT`，下一切片为 FR-121。 |
| 2026-09-01 | FR-119 | Web TypeScript typecheck、ESLint、production build；源码 Vite 定向 Playwright（1 passed）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：流程运行统一进入双 Tab Workbench；记录选择、取消、Tab 切换和浏览器刷新均不产生隐式选中。无选择时中性流程图可从任意节点打开新的单节点运行对话框；选中记录后左栏展示全局 NodeRun 历史，节点详情仅保留 Attempt 历史。自动草稿仅显示冻结投影。唯一 Alembic head 为 `0086_run_modes_auto_drafts`；无 `CURRENT`，下一切片为 FR-120。 |
| 2026-09-01 | FR-118 | 自动运行草稿与引用保护定向 pytest（5 passed）；FlowRun／能力删除／模型供应商合并回归（44 passed）；更新后的 API 产品流回归（80 passed）；受影响 Ruff 与全量 Pyright（0 errors）；OpenAPI 契约测试；PostgreSQL 空库、历史基线 downgrade／upgrade 迁移矩阵；Alembic head、任务状态唯一性与 `git diff --check` | PASS：自动草稿冻结快照、任意起点、节点配置和输入引用，不创建 Runtime／NodeRun；手动启动、同步快照和人工完成均 fail closed。冻结 Artifact、能力版本、主 Agent／门禁 Agent 模型供应商不可被删除或禁用。唯一 Alembic head 为 `0086_run_modes_auto_drafts`；未实现 Web 双 Tab、手动流转或自动调度。 |
| 2026-08-31 | FR-117 | Agent Workspace 与 FlowRun 节点 SSH 映射/未配置降级 pytest（3 passed）；受影响 Python Ruff format/check 与 `py_compile`；Web TypeScript、受影响文件 ESLint 与 production build；源码 Vite 的 Runtime 恢复工作区抽屉 Playwright（1 passed）；Compose config、Alembic head、任务状态唯一性与 `git diff --check` | PASS：SSH Remote 仅返回 Docker 宿主机持久 Workspace 的映射路径，未暴露 Runtime 容器连接信息；工作台展示并复制 SSH 与目录。唯一 Alembic head 为 `0084_attempt_context_selection`。另一条既有产品流浏览器用例在本次 SSH 断言前因未加载 `lark-sheets` Skill fixture 失败，未将其记为通过。 |
| 2026-08-31 | FR-116 | `test_api.py` 节点会话/Prompt Context 定向回归（2 passed）；受影响 Python Ruff/`py_compile`；Web TypeScript、受影响文件 ESLint 与 production build；Alembic head、任务状态唯一性与 `git diff --check` | PASS：Prompt 启动允许空或多选 Context，并将选择冻结到 Attempt；自动执行和后续节点会话只应用冻结子集。CHAT 明确不应用节点 Context。唯一 Alembic head 为 `0084_attempt_context_selection`。 |
| 2026-08-31 | FR-115 | `test_api.py` 会话/提示词启动定向回归（3 passed）；受影响 Python Ruff format/check 与 `py_compile`；Web TypeScript、受影响文件 ESLint 与 production build；Alembic head、任务状态唯一性与 `git diff --check` | PASS：仅创建会话启动不再要求节点输入，并服务端忽略误传输入和门禁；不会创建输入绑定、门禁结果、输出目标或 Attempt Runtime 任务。会话直接打开人工导向草稿，输入/门禁/输出/流程映射均不适用；提示词启动路径保持原流程约束。唯一 Alembic head 为 `0083_attempt_gate_policies`。 |
| 2026-08-31 | FR-114 | Web TypeScript typecheck、ESLint、production build；受影响平台 Ruff、`py_compile`、`tests/test_api.py`（37 collected / PASS）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：移除节点图标字段；输入输出类型改为平台分段控件；运行图的冻结数据映射边连接真实输入／输出端口。节点输入只在按定义生成的弹窗中编辑，侧栏按概览／输入／门禁／输出分 Tab 展示且可拖宽。人工 URL/文件 Artifact 被绑定到唯一 `consumer_node_key`，跨节点绑定以 `INPUT_BINDING_INVALID` 拒绝。唯一 Alembic head 为 `0082_node_bound_inputs`。 |
| 2026-08-31 | FR-113 | Web ESLint、TypeScript typecheck、production build；Alembic head；任务状态唯一性与 `git diff --check` | PASS：移除左侧会话栏的“还没有会话”空状态卡片。没有正式会话时，左下角仅保留现有“能力／为新会话选择能力”入口，与新建会话视图一致；未改变草稿、模型、能力、Runtime 或 OpenHands 行为。唯一 Alembic head 为 `0081_system_owned_delete`。 |
| 2026-08-31 | FR-111 | 受影响 Ruff/`py_compile`、Pyright（0 errors）；`test_api.py`、`test_openhands.py`、`test_context_capabilities.py`、`test_capability_imports.py`、`test_agent_workspaces.py`（213 passed）；PostgreSQL 迁移矩阵 upgrade/downgrade/upgrade；Web lint/typecheck/build；源码 Vite Playwright（Context 文本上传、节点自由文本与多选 Context 并存、节点步骤、12 卡片首屏分页，4 passed）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：Context 仅在新会话首条消息创建前冻结，既有会话无法通过 UI 或动态注册追加；系统后缀包含冻结 Context，普通 user prompt 保持正式 user 消息通道。迁移矩阵通过至本地唯一 head `0081_system_owned_delete`；其中 0081 是并行的 FlowRun 工作目录删除切片，作为已存在迁移一并参与验证，Context 功能不依赖其业务行为。完整旧能力仓库/产品流 Playwright 组合另有 11 个既有 API/文案契约失败，未由本切片修复或伪记为通过。 |
| 2026-08-31 | FR-110 | FlowRun 节点工作区定向 pytest（1 passed）与完整 `test_conversations.py`（10 passed）；受影响 Ruff、Pyright（0 errors）、`py_compile`；PostgreSQL 迁移完整 upgrade/downgrade/upgrade；Alembic 唯一 head、任务状态唯一性与 `git diff --check` | PASS：逻辑工作区按 `node_attempt_id` 归属，两个节点仍共享 FlowRun 项目根，但第二节点的列表为空且以第一节点工作区 ID 查询返回 `AGENT_WORK_DIRECTORY_NOT_FOUND`；无可证明 Attempt 来源的旧 FlowRun 级工作区不被自动归属或展示。唯一 Alembic head 为 `0078_node_attempt_work_dirs`；无 `CURRENT` 或下一切片。 |
| 2026-08-31 | FR-109 部署修复 | OpenHands 正式 generation/Workspace 身份回归、文件输入输出闭环与 FlowRun 相关 pytest（222 passed）；受影响 Ruff、`py_compile`；Alembic 唯一 head、任务状态唯一性与 `git diff --check` | PASS：自动运行的 FILE 输入上传不再使用私有 `attempt-inputs:*` 路由或空会话标识，改为绑定 Attempt 已冻结的正式 Conversation UUID，并通过当前活跃 generation 的 `env-exec:<resource_name>` 路由调用 OpenHands Workspace API；Conversation reload 同时接受正式项目根 `/runtime/workspace/project` 与节点持久根 `/runtime/workspace/nodes`，继续拒绝其他 Runtime 路径；缺少正式 Runtime generation 时 fail closed。全量 Pyright 仍只有 FR-109 前已存在的 `flow_node_workspace.py` 4 项 unknown 与 `runtime/workspace.py` 1 项 unused import，共 5 项，未由本修复新增。唯一 Alembic head 仍为 `0077_generalized_node_io`；无 `CURRENT` 或下一切片。 |
| 2026-08-31 | FR-109 | 通用节点 IO、Artifact Store、OpenHands 首发/输出与 FlowRun 相关 pytest（205 passed）；PostgreSQL 对象存储/基线集成 pytest（9 passed）；0077 空库与历史状态 upgrade/downgrade/upgrade；受影响 Ruff/`py_compile`；OpenAPI；Web TypeScript、ESLint、production build；源码 Vite 新增流程编排断言在部署前旧 API 保存边界前通过；Alembic 唯一 head、任务状态唯一性与 `git diff --check` | PASS：节点 IO 正式支持安全 HTTP(S) URL 与 25 MiB 内任意文件/图片附件；运行表单严格来自冻结字段定义，自动启动首条正式用户消息携带字段与来源，图片使用 OpenHands 正式多模态内容，文件使用正式 Workspace API 并投影到共享来源区。节点输出区可打开 URL、预览/下载文件；流程删除飞书根节点约束并默认显示流程走向，同时保留独立控制流与产物映射。唯一 Alembic head 为 `0077_generalized_node_io`；无 `CURRENT` 或下一切片。 |
| 2026-08-30 | FR-108 | 固定工具集、Runtime 契约、会话与 replacement 定向 pytest（20 passed）；环境定向 pytest（35 passed）；受影响 Ruff/格式检查；Web TypeScript、ESLint、production build；Alembic fresh upgrade/head/current、`git diff --check` | PASS：能力仓库与 `/tool-policy-catalog` 已移除，所有新会话共享完整固定 Runtime Tool 集和 `NeverConfirm`。旧 Snapshot 不进行猜测迁移，明确要求重跑；部署迁移删除已废弃能力记录而不重写历史 Snapshot。 |
| 2026-08-30 | FR-107 | FlowRun 节点附件/API、OpenHands 上下文与共享会话定向 pytest（118 passed）；受影响 Ruff/`py_compile`；Web ESLint、TypeScript、production build；Alembic head/current、`git diff --check` 与任务状态唯一性 | PASS：节点会话 gateway 不再保留任何功能禁用；附件与图片粘贴、草稿终端、删除、原生确认、分叉、重思考、暂停/恢复、压缩、模型及能力入口均由同一 OpenHands Runtime 提供。节点文件范围和工作目录严格固定为当前 Attempt；固定 catalog 将 `gpt-5.6-sol` 显示为 922k，活跃 usage bucket 仍提供 token 用量。 |
| 2026-08-30 | FR-106 | FlowRun API 定向 pytest（36 passed）；受影响 Python `py_compile`；Web TypeScript typecheck、ESLint；Alembic head；`git diff --check` 与任务状态唯一性 | PASS：新建 FlowRun 在 Runtime `STARTING` 时返回明确的不可写摘要；运行列表保留创建记录、显示“运行环境初始化中”且禁用进入，只有 Runtime `ACTIVE` 才允许打开。恢复、替换、降级同样不允许进入，未新增 Runtime 或暴露物理容器信息。 |
| 2026-08-30 | FR-105 | OpenHands 上下文定向 pytest（2 passed）；节点会话作用域/API 定向 pytest（2 passed）；OpenHands、节点会话与 API 合并 pytest（118 passed）；受影响 Ruff 与 Python `py_compile`；Web typecheck/ESLint；源码 Vite 上一级 Agent 会话定向 Playwright（1 passed）；固定 Runtime LiteLLM catalog 探针；`git diff --check` 与任务状态唯一性 | PASS：固定 Runtime 明确给出 Codex 模型窗口（`gpt-5.4` 为 1,050,000，`gpt-5.6-*` 为 922,000）；共享 Workbench 显示可信 `0 / window` 与 `0 / 10k` 基线，正式 active usage bucket 在消息后可替换零值。节点会话复用同一 Runtime，首发模型选择与后续模型切换均冻结到 binding，列表和操作不能越过 Attempt。 |
| 2026-08-30 | FR-104 | 节点首发 API 定向 pytest（1 passed）；受影响 Python `py_compile`/Ruff；Web TypeScript typecheck、ESLint、production build；Alembic head；`git diff --check` | PASS：节点根路由保持未持久化草稿，首条消息通过 reload 后的原生 cursor 激活 binding/标题，终端仅在 binding 存在后可打开，首发 optimistic user event 不会与正式 event 重复渲染。定向 Playwright 在创建测试节点资产前被现有 `INVALID_COMMAND`（fixture 仍发送已移除的 executor/capabilities 字段）拦截，未进入本切片断言。 |
| 2026-08-30 | FR-103 | Web TypeScript typecheck、ESLint、production build；源码 Vite 定向 Playwright（2 passed）；`git diff --check` | PASS：关闭环境终端仅以 `display:none` 隐藏视图，保留 xterm 与已有 WebSocket；重新点击“继续配置”不会产生第二次 terminal attachment。发布中的会话继续只显示进度，不建立 terminal WebSocket。 |
| 2026-08-30 | FR-102 | Skill 组合定向 pytest（4 passed）；Web TypeScript typecheck、ESLint、production build；受影响 Python `py_compile` 与 `git diff --check` | PASS：三页局部滚动布局通过编译；Skill 删除不再被逻辑组合引用阻塞，自动解除组合成员并清理空组合，真实受保护引用仍保留。 |
| 2026-08-30 | FR-101 | 环境服务定向 pytest（35 passed）；Web ESLint/typecheck；发布中视图定向 Playwright（1 passed）；Alembic head/current；任务状态唯一性与 `git diff --check` | PASS：服务端先持久化 Setup Session 的 `PUBLISHING` 状态后再执行容器冻结、正式 Runtime 打包和契约探针；发布期间禁止 WebSocket 终端附着、二次创建及停止丢弃，发布失败回到 `RUNNING` 并保留失败 Version 诊断。页面关闭并重新进入时展示可关闭的后台发布视图，不会创建终端 WebSocket。唯一 Alembic head/current 均为 `0075_shared_agent_runtime_config`；无 `CURRENT` 或下一切片。 |
| 2026-08-30 | FR-100 | 受影响 Python `py_compile` 与 schema import；Web TypeScript typecheck、ESLint 和 `git diff --check` | PASS：MCP 编辑、局部滚动、紧凑 Skill 组合和草稿级能力冻结均通过静态检查。Agent Workspace/bootstrap 定向 pytest 因本机 Docker daemon 未运行而无法创建 testcontainers PostgreSQL，未将该环境前置条件失败视为代码失败。 |
| 2026-08-29 | FR-98 | FlowRun locator/节点宿主与 Runtime replacement 定向 pytest（10 passed）；PostgreSQL 空库、回退重升及历史快照迁移矩阵；受影响 Ruff/py_compile、Alembic `0072_flow_node_locator` head 与 `git diff --check` | PASS：FlowRun 的新建、读取、路由、确认、replacement 与删除均使用共享 `agent_conversation_bindings` 的 `FLOW_NODE` 行；旧 locator/无可证明节点 scope 的历史审批被显式淘汰，未保留第二套活跃会话映射。 |
| 2026-08-29 | FR-93 | FlowRun locator 与节点宿主定向 pytest（7 passed）；共享会话兼容导入与跨模块 public facade 架构 pytest（2 passed）；受影响 Ruff/py_compile；Alembic `0070_agent_caps` head 与 `git diff --check` | PASS：节点会话入口仅通过共享 `agent_sessions` 的 FlowRun/node 宿主解析器验证 Run、Snapshot、节点、Attempt、启动门禁、Runtime 和冻结工作目录；未新建第二套会话页面、binding 或服务。 |
| 2026-08-29 | FR-97 | Agent Workspace 宿主/标题定向 pytest（6 passed）与 bootstrap、目录、能力、标题定向 pytest（4 passed）；共享 Workbench/facade、宿主合同与跨模块公开 facade 架构 pytest（4 passed）；受影响 Ruff/py_compile；Alembic `0070_agent_caps` head 与 `git diff --check` | PASS：共享会话内核只经默认宿主的 public facade 获取 Workspace 事实，所有跨模块依赖门禁通过；惰性公开导出消除了宿主与核心的导入循环，`/agent` 的会话、目录、能力、标题、附件、文件与终端行为保持已有定向回归。 |
| 2026-08-29 | FR-96 | 共享/兼容 ORM identity 与唯一业务 facade 架构 pytest（8 passed）；Agent Workspace 首发、Runtime、标题、附件、模型、能力与分叉定向 pytest（21 passed）；受影响 Ruff/py_compile；Alembic `0070_agent_caps` head 与 `git diff --check` | PASS：共享会话 binding、能力、附件和命令映射只在 `agent_sessions` 声明；旧 Agent Workspace 导入仍是同一 Python class/同一 SQL table，未产生迁移或 `/agent` 行为变化。 |
| 2026-08-29 | FR-95 | 共享 host/gateway 静态边界 pytest（3 passed）；默认 Workspace adapter 与不可变 host context pytest（2 passed）；受影响 Ruff/py_compile；Web ESLint、TypeScript、production build；顶层 Agent 会话首发/URL 恢复 Playwright（1 passed）；Alembic `0070_agent_caps` head、任务状态唯一性与 `git diff --check` | PASS：共享工作台只接受显式中性 transport 与宿主命名空间，默认 Agent Workspace 是唯一已实现的宿主适配器；`/agent` 功能、路由、API 和渲染不变，未接入 FlowRun/节点。 |
| 2026-08-29 | FR-94 | 新增共享页面/后端 facade 静态边界 pytest（2 passed）；Agent Workspace 核心 runtime、bootstrap、附件/模型、确认、文件/终端与 replacement 定向 pytest（8 passed）；Agent 工作台首发/URL 恢复 Playwright（1 passed）；Web ESLint、TypeScript、production build；受影响 Ruff/py_compile；`git diff --check` | PASS：`/agent` 只通过薄路由宿主装配唯一 `AgentSessionWorkbench`，历史 Agent Workspace conversations 导入路径与 `agent_sessions` 指向同一模块对象。旧 `AgentChatPage` 仍只作为未迁移 FlowRun 页面遗留入口，不参与 `/agent` 路由；本切片未改动 FlowRun/节点代码或 Runtime 拓扑。 |
| 2026-08-29 | FR-92 | Web ESLint、typecheck、production build；定向 Playwright：顶层 Agent 会话首发/URL 恢复、Runtime 恢复时工作区抽屉；共享组件专有 gateway 方法扫描与 `git diff --check` | PASS：共享 Workbench 只使用中性 host 传输协议；默认 gateway 保持对既有 Agent Workspace API 的逐项映射，浏览器回归 2 passed。无 `CURRENT` 或下一切片。 |
| 2026-08-29 | FR-91 | Web ESLint、typecheck、production build；定向 Playwright：顶层 Agent 会话首发/URL 恢复、Runtime 恢复时工作区抽屉；共享组件路由依赖扫描与 `git diff --check` | PASS：共享 Workbench 的绑定 URL、根回退和首发恢复均由注入 host 决定；默认 Agent Workspace 仍使用原 `/agent` 路由和恢复键，浏览器回归 2 passed。无 `CURRENT` 或下一切片。 |
| 2026-08-29 | FR-90 | 当前 Agent Workspace 共享页面/facade/gateway、旧 FlowRun 页面/API/service 与固定 FlowRun Runtime 设计交叉审计；设计文档引用、任务状态唯一性与 `git diff --check` | PASS：设计明确了唯一会话页面和内核、FlowRun 仅为宿主、节点 N 对 N 会话和工作目录隔离、首发提示词与单 Run 单 Runtime；旧平行聊天页和服务不属于最终状态。无 `CURRENT` 或下一切片。 |
| 2026-08-29 | FR-89 | Web ESLint、typecheck、production build；定向 Playwright：顶层 Agent 会话首发/URL 恢复、Runtime 恢复时工作区抽屉；共享传输依赖扫描；Alembic head 与 `git diff --check` | PASS：`/agent` 仍通过默认 Agent Workspace 网关运行完整唯一工作台；共享页面的 API、文件 URL、终端 URL 和事件订阅均可由宿主注入，未复制会话状态或渲染逻辑。唯一 Alembic head 为 `0070_agent_caps`；无 `CURRENT` 或下一切片。 |
| 2026-08-29 | FR-88 | Agent Workspace 定向 pytest（会话创建、标题、事件流、能力、bootstrap、文件/终端共 26 passed）；受影响 Python `py_compile`、Ruff；全量 Pyright（0 errors）；共享/宿主导入边界扫描；Alembic head 与 `git diff --check` | PASS：会话与标题业务只有 `agent_sessions` 一份实现；旧 Agent Workspace 导入路径为同模块别名，历史 monkeypatch 与公开路由均继续指向共享实现。唯一 Alembic head 为 `0070_agent_caps`；无 `CURRENT` 或下一切片。 |
| 2026-08-29 | FR-87 | Web ESLint/typecheck/production build；定向 Playwright：顶层 Agent 会话首发与 URL 恢复、Runtime 恢复时工作区抽屉；共享模块依赖扫描；Alembic head 与 `git diff --check` | PASS：`/agent` 已只渲染唯一 `AgentSessionWorkbench`，首发 bootstrap/稳定 URL/刷新恢复和 Runtime 恢复抽屉均通过；共享模块只依赖 Agent API、共享渲染器、类型及样式，未引用 FlowRun、Node 或旧节点会话。唯一 Alembic head 为 `0070_agent_caps`；无 `CURRENT` 或下一切片。 |
| 2026-08-29 | FR-86 | 固定 OpenHands 1.44.0 Finish Tool、事件父链、原生 fork/HEAD 与 send_message 源码取证；OpenHands/Agent Workspace 合并 pytest（124 passed）；Ruff；全量 Pyright（0 errors）；Web ESLint/typecheck/production build；Agent 工作台定向 Playwright（1 passed）；Alembic head、正式事件关联扫描与 `git diff --check` | PASS：最终回复分叉统一落在完整执行边界，创建后强制验证可写；即时 Observation 落盘竞态可正常 fork；既有异常分叉保持 binding/URL 无损幂等恢复并只发送一次，正常分叉不误修复。`FinishObservation` 保留正式关联身份但不重复回复正文。唯一 Alembic head 为 `0070_agent_caps`；无 `CURRENT` 或下一切片。 |
| 2026-08-29 | FR-85 | 固定 OpenHands 1.44.0 `stop_after_attempt`、网络异常映射与正式错误事件取证；OpenHands 适配器定向 pytest（6 passed）；Ruff、Pyright；Web ESLint/typecheck/production build；当前源码 Vite 上 Agent 工作台定向 Playwright（1 passed）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：主模型创建、原生模型切换与 condenser 均使用总计最多 5 次、1–4 秒退避和 20 秒单次超时；正式 `LLMServiceUnavailableError` 结束失败轮并移除“正在思考”，页面显示安全网络提示且不泄露原始连接错误。唯一 Alembic head 为 `0070_agent_caps`；无 `CURRENT` 或下一切片。 |
| 2026-08-29 | FR-84 | Agent Workspace/OpenHands 压缩定向 pytest；Runtime 终结任务恢复 pytest；受影响 Python Ruff/Pyright；Web ESLint/typecheck/production build；Agent 工作台定向 Playwright；`git diff --check`；无缓存 `make rebuild-deploy`；固定 OpenHands 1.44.0 contract check；Compose、HTTP、Alembic head/current；真实历史 Conversation `/context` 与 Runtime 恢复 | PASS：新会话使用 90% token 原生压缩、正式请求/完成父链验收、关键用户事件保护和失败回滚；旧 240 策略会话服务端与页面均只读。完整栈无缓存重建成功。部署发现并修复已成功幂等 provision 任务无法在镜像替换后重新领取的问题；健康 writer 存在时不重置，缺失时安全进入 RETRY 并恢复新 generation。最终 API/Postgres/Runtime Provider 健康、Web 200、Alembic `0070_agent_caps` head/current；原会话返回 `proactive_compaction_ratio=0.9`、阈值 `829800`、`compaction_policy_current=false`。 |
| 2026-08-29 | FR-82 | Web ESLint/typecheck/production build；源码 Vite 上 Agent Workspace 定向 Playwright（纯耗时、无等待卡、唯一动态状态、工具过程与正式终态）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：运行中工作过程标题只显示耗时，大块等待模型响应提示已删除；当前状态仅在轮末显示一次，工具和终态切换保持正确。 |
| 2026-08-29 | FR-81 | Web ESLint/typecheck/production build；源码 Vite 上 Agent Workspace 定向 Playwright（未完成命令、工具结果后继续思考、正式终态）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：当前轮末尾持续显示灰色动态运行提示；未完成命令显示“正在后台执行命令”，正式 Observation 到达后切换为“正在思考”，FinishAction 到达后提示消失。 |
| 2026-08-29 | FR-80 | Web ESLint/typecheck/production build；源码 Vite 上 Agent Workspace 定向 Playwright（启用 xterm 鼠标上报后的普通拖拽选区、copy 事件内容、无新增 PTY 鼠标序列）；`git diff --check`、任务状态唯一性 | PASS：会话终端普通拖拽可保留并复制 xterm 选区；tmux 鼠标上报不会再清空选区或接收该拖拽手势。 |
| 2026-08-29 | FR-79 | Web ESLint/typecheck/production build；源码 Vite 上定向 Playwright（用户 URL、图片来源、类型标记、外部回复 URL 不混入来源）；`git diff --check`、任务状态唯一性 | PASS：右侧环境摘要统一展示用户提供的链接、图片和文件来源；链接可安全打开，图片/文件复用工作区预览，不引入消息或来源持久化。 |
| 2026-08-29 | FR-78 | Web ESLint/typecheck/production build；源码 Vite 与部署后 Web 的定向 Playwright（用户输入与 Agent 回复中的 `https://…`/`www.…` 裸链接、href、`_blank`、`noopener noreferrer`）；`git diff --check`、任务状态唯一性；Web 无缓存镜像构建、强制替换和 HTTP 200 | PASS：已发送输入、Agent 回复及可见过程文本中的裸链接通过 GFM 自动识别并安全打开新标签页；流式 delta 保持纯文本，避免逐 token Markdown 重解析。部署仅替换 Web 服务，API、Worker 和 Agent Runtime 未重启。 |
| 2026-08-29 | FR-77 | 固定 OpenHands 1.44.0 Oracle/Profile 正式契约取证；原生 `ask_oracle`、结构化 Task Outcome、可选 ACP 构建与默认无 Provider 回归；最终合并 pytest 259 passed；受影响 Ruff、全量 Pyright 0 errors；Runtime 镜像 build/provenance/contract check；真实 confirmation、Condenser、Task、Oracle 与四会话原 ID reload smoke；部署后 migration、服务健康、Tool Catalog、Agent Runtime generation 26 与历史会话恢复复验；Alembic head、任务状态唯一性及 `git diff --check` | PASS：Oracle 仅由显式 Tool Policy 启用，并冻结 Runtime 级 Provider/Model 绑定；正式 Profile API 持久化到受治理的 `~/.openhands/profiles` 子目录，凭据保持 read-at-use，同名异模型冲突 fail closed，用量归入独立 `oracle:oracle` bucket。Task Observation 保留安全的结构化 Outcome。ACP Provider 默认不安装，仅显式 allowlist 安装固定版本；历史 Tool Catalog digest `b053075e…` 保持不变。部署后 API、Postgres、Runtime Provider、Worker 与 Web 正常，Agent Runtime 从 generation 25 安全滚动至 26，旧 generation 删除，历史 Conversation/Event 按原 ID 可读。 |
| 2026-08-29 | FR-76 | 固定提交 `9a24f6c8866f353042a57df0514ccc900e3a0691` 的 Profile migration/pre-flight、Provider Connection read-at-use、Secret serializer probe、subscription condenser 与标题源码取证；Runtime 镜像 contract check 行为探针；增强真实 smoke；Runtime/Agent Workspace/架构定向 pytest 142 passed；架构/源码供应 pytest 25 passed；受影响 Ruff、全量 Pyright 0 errors；任务状态唯一性与 `git diff --check` | PASS：删除镜像门禁对 Agent Profile 字段全集和 condenser 默认值表的脆弱镜像，改为实际验证 v1→v2 Profile 迁移、Provider 凭据轮换后重读、嵌套 Secret serializer 识别和 subscription condenser dispatch，并冻结正式预检及 Provider Connection HTTP 方法。FlowWeave 继续保留不可变 Snapshot/供应商引用、权限、独立 condenser 用量和调用边界 Secret Reference。远程标题 Profile 解析、调用上下文与 metadata cache 修复均晚于冻结提交，故保留 `autotitle=false`、独立标题任务、失败投影和手动标题 CAS，并以负向架构门禁防止误删。confirmation、Condenser、Task 与第二容器原 ID reload 继续通过。 |
| 2026-08-29 | FR-75 | 固定上游提交 `e38e02b38` 与 1.44.0 PubSub/WebSocket 源码取证；Runtime 镜像 contract check 行为探针；增强真实 smoke；Runtime/Agent Workspace/架构定向 pytest 141 passed；架构/源码供应 pytest 24 passed；受影响 Ruff、全量 Pyright 0 errors；任务状态唯一性与 `git diff --check` | PASS：OpenHands 仅向显式 opt-in 的 WebSocket 订阅者投递 `StreamingDeltaEvent`，普通内部订阅者不接收；FlowWeave 保留授权 relay 与隐藏推理过滤，不再承担或声明重复广播隔离。删除镜像门禁对进程级 Tool registry/module qualname 精确映射的耦合，改为实际清空 `FinishTool` 注册项后验证带 `response_schema` 的内置 Tool 仍由正式 built-in resolver 解析。平台未发现自建 Tool spec 展平旁路，故保留 Tool Policy、安全投影和正式事件身份关联。真实 confirmation、Condenser、Task 与第二容器原 ID reload 继续通过。 |
| 2026-08-29 | FR-74 | 精确源码 commit/describe 与 codeload SHA-256；四包 1.44.0 lock；Runtime 无缓存构建、镜像 provenance、contract check；增强真实 smoke（confirmation、LLM condenser、Task 子 Agent、正式 pause handoff、第二容器按三个原 ID reload 且事件 ID 序列不变）；定向平台 pytest 255 passed；契约/架构/Compose 安全 36 passed；源码供应链/Plugin resolver/架构 35 passed；Agent Workspace 46 passed；OpenAPI 基线；受影响 Ruff、全量 Pyright 0 errors；Alembic head、任务状态唯一性与 git diff --check | PASS：基线固定为 commit 9a24f6c8866f353042a57df0514ccc900e3a0691、archive SHA-256 94e0bc26a670c552f8bed2dfba048d9a5c6d7bc66778e7844009db6785da6d21 和四包 1.44.0；镜像无 overlay。正式 Tool 数增至 16，ask_oracle 仅登记为上游存在并默认禁用，未提前启用 Oracle/ACP。Plugin/MCP/Skill/Task/Condenser 与事件契约保持可用；外置 Workspace/Conversation 状态经正式 prepare-for-sandbox-pause 后由新容器恢复三个原 conversation ID，正式事件身份不变。附带修复既有跨模块内部仓储引用，改经 Catalog public façade；以纯类型收窄恢复 Pyright，并同步此前遗漏的 FR-69/FR-70 OpenAPI 快照。历史已发布 Environment/Snapshot digest 未改写。 |
| 2026-08-28 | FR-73 | Web ESLint/typecheck/production build；源码 Vite 上定向 Playwright（折叠容器内根会话行固定 38px、根与 `ai-playbook` 折叠/展开、ARIA 与独立新建入口，1 passed）；Alembic head/current、任务状态唯一性与 `git diff --check` | PASS：会话行紧凑样式选择器已随 FR-72 的内容容器迁移，恢复 38px 两行栅格、标题截断和 hover/active 样式；折叠标题与独立“+”入口保持原行为，未改变任何平台或 OpenHands 契约。 |
| 2026-08-28 | FR-72 | Web ESLint/typecheck/production build；源码 Vite 上定向 Playwright（根工作区与 `ai-playbook` 单击折叠/展开、ARIA 与独立新建入口，1 passed）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：分组标题现在是可访问的折叠控件，默认展开；根、活动及归档工作目录均复用同一行为。收起只隐藏对应会话列表，“+”保持独立可用；不写入浏览器或平台状态，也不触及 OpenHands、Runtime、工作区或 FlowRun 契约。 |
| 2026-08-28 | FR-71 | Web ESLint/typecheck/production build；当前源码 Vite 上定向 Playwright（新会话 `/` 空态与“管理”入口，1 passed）；`git diff --check` 与任务状态唯一性 | PASS：新会话草稿输入 `/` 不再静默；已配置 MCP 保持候选可见，未配置时显示明确说明和默认能力管理入口。不会创建 Conversation 或写入 Runtime。 |
| 2026-08-28 | FR-70 | Agent Workspace MCP readiness 与 MCP 初始化失败清理定向 pytest（2 passed）；OpenHands MCP probe/显式 timeout 映射定向 pytest（2 passed）；Web ESLint/typecheck/production build；受影响 Python `py_compile`、Ruff check、`git diff --check`；API/Web 镜像重建、部署后 health/OpenAPI 路由检查 | PASS：MCP readiness 通过当前受管 Agent Runtime 调用固定 OpenHands `POST /api/mcp/test`，不创建 Conversation；已选 MCP 在能力管理中显示检测中、已连接或连接失败，并可重新检测。保存前复检，连接失败则拒绝保存。明确 `MCPTimeoutError` 不再被归为首条消息不确定投递，隐藏预留会被清理并返回安全 MCP 错误；真实网络响应不确定仍复用 FR-69 草稿 UUID 对账。API、Web、Runtime Provider、Worker 和 Postgres 均健康。 |
| 2026-08-28 | FR-69 | Web ESLint/typecheck/production build；源码 Vite 定向 Playwright（首发 504、刷新、同 key 对账后创建会话）；Agent Workspace bootstrap 定向 pytest（3 passed）；`git diff --check` 与任务状态唯一性 | PASS：首条消息的请求体 conversation UUID 与 Idempotency-Key 一致；模拟首次投递不确定后刷新页面，浏览器恢复同一草稿并再次使用同一 key，对账成功后进入正式会话。平台既有三条 bootstrap 语义回归全部通过，未重发 native user event。 |
| 2026-08-28 | FR-67 | Web ESLint/typecheck/production build；源码 Vite 定向 Playwright（历史会话能力入口 1 passed）；`git diff --check` 与任务状态唯一性 | PASS：`$` 有 Skill 候选与 `/` 无匹配候选时均显示管理入口；当前会话已注册 Skill 以禁用状态展示并明确不能取消，新 Skill 仍可选择注册。 |
| 2026-08-28 | FR-68 | Web ESLint/typecheck/production build；源码 Vite 桌面视口布局测量；Alembic head；`git diff --check` 与任务状态唯一性 | PASS：1440×900 下 Agent 路由外壳、文档和三栏高度均受限于视口；左侧会话列表与中间 Conversation Surface 保持独立 `overflow:auto`，左下能力入口仍在 rail 固定行，右侧摘要/工具内容保持自身滚动边界。唯一 Alembic head 为 `0070_agent_caps`。 |
| 2026-08-28 | FR-66 | Web ESLint/typecheck/production build；源码 Vite 定向 Playwright；`git diff --check` 与任务状态唯一性 | PASS：历史会话输入 `$` 和 `/` 均不再静默无候选，而是给出可点击的“管理能力”入口；模拟固定 OpenHands `load_plugin` 对无 `registered_marketplaces` 历史会话的 409 拒绝后，能力弹窗显示原生限制和新建预加载默认能力会话入口。新草稿的 `$` 候选可见，源会话未被改写。 |
| 2026-08-28 | FR-65 | 受影响平台 Ruff；`workspace.py` Pyright（0 errors）；动态 Marketplace 与 Runtime contract 定向 pytest（8 passed）；Web ESLint/typecheck/production build；固定 OpenHands Runtime `contract_check.py`；Compose 配置与 `git diff --check`；Compose 部署后的真实 Agent Workspace 会话 | PASS：新建会话 `ed30f38d-5a12-485a-9c9a-52221939959e` 空闲时追加已发布 Skill `ui-product-skill`，FlowWeave 返回冻结引用；Runtime 日志确认读取会话 Marketplace、加载 wrapper Plugin，并对正式 `POST /api/conversations/a510ef50-c499-4465-8df2-bab3057e7540/load_plugin` 返回 200。随后发送 `$ui-product-skill` 的 OpenHands 正式 user event 含 `activated_skills:["ui-product-skill"]`，Agent 返回预期结果；部署后页面输入 `$` 显示 `$ui-product-skill` 原生 Skill 候选。为隔离旧默认 MCP `remote` 的外部服务超时，验证期间暂时清空新会话默认能力，验证完成后已恢复原默认能力。API、Web 健康，唯一 Alembic head `0070_agent_caps`。 |
| 2026-08-28 | FR-64 | Web ESLint/typecheck/production build；源码 Vite 上 Agent Workspace 定向 Playwright（1 passed：刷新中恢复动态等待、工具过程、终态自动折叠）；`git diff --check` 与任务状态唯一性 | PASS：刷新中的 OpenHands 原生未就绪会话重新显示实时“正在思考”与墙钟耗时；正式工具事件按同一工作过程归组，终态到达后过程自动折叠。 |
| 2026-08-28 | FR-63 | Provider relay、Agent Workspace 空闲 WebSocket 断连与 Docker 控制面暂时不可用定向 pytest（3 passed）；受影响 Python Ruff；两条 WebSocket 路由定向 Pyright（0 errors）；`git diff --check` | PASS：浏览器刷新/断连关闭上游 async generator，Provider 终止其 `docker exec` relay；暂态 `SANDBOX_BACKEND_UNAVAILABLE` 保留 Agent Runtime 的 `RUNNING` 意图与 `ACTIVE` 状态，不删除资源、不进入 `RECONNECTING`。全量 Pyright 未作为本切片通过项：附件功能的既有未提交改动另有类型错误，未纳入本提交。无 `CURRENT` 或下一切片。 |
| 2026-08-28 | FR-62 | Web ESLint/typecheck/production build；源码 Vite 上 Agent Workspace 定向 Playwright（1 passed：标题栏无重复入口、环境信息入口保留）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：标题栏不再包含“打开/关闭工作区工具”按钮；右侧环境信息摘要仍可打开工具区，工具区内关闭入口保持可用。唯一 Alembic head 为 `0068_agent_title_metadata`；无 `CURRENT` 或下一切片。 |
| 2026-08-28 | FR-61 | Web ESLint/typecheck/production build；源码 Vite 上 Agent Workspace 定向 Playwright（1 passed：多条用户消息刻度、摘要、正式 event id 定位和当前态）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：左侧刻度仅从正式 user event `id` 生成，随消息高度和滚动位置更新；悬停显示截断摘要，点击平滑定位至对应用户消息。唯一 Alembic head 为 `0068_agent_title_metadata`；无 `CURRENT` 或下一切片。 |
| 2026-08-28 | FR-60 | Web ESLint/typecheck/production build；源码 Vite 上 Agent Workspace Playwright（3 passed：实时思考/流式完成、局部重思考、终端关闭确认）；平台 Ruff/Pyright；Agent Workspace/OpenHands 定向 pytest（103 passed）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：请求提交即呈现可计时“正在思考”，异步标题生成不再把当前轮重置为 0 秒；delta 以浏览器动画帧合并，正式终态会收束活动状态并将 Thought 标为已完成；编辑最后 user event 时仅隐藏该正式分支后代并保留历史轮次；终端关闭不再调用浏览器原生确认框。平台全量 pytest 仍报告 23 个未改动的 API/Environment/Sandbox 失败，未伪记为通过；唯一 head `0068_agent_title_metadata`。 |
| 2026-08-28 | FR-59 | Web ESLint/typecheck/production build；Agent Workspace 定向 Playwright（3 passed）；Agent Workspace 与 Environment terminal 定向 pytest（71 passed）；平台 Ruff/Pyright；部署后真实历史工作目录会话、终端高度、最大宽度、xterm 边界、tmux 行列同步与单 Runtime 容器检查；Alembic head 与 `git diff --check` | PASS：终端占满工具区可用高度，300px 到 580px 连续拖宽后 screen/viewport 均无横向溢出；tmux `window-size=latest`，client/window 同步为 `66×25`，不再出现 manual 模式的竖线/点阵填充。正式 binding 与未发送工作目录参数互斥，历史工作目录会话工具区恢复可用。唯一 head 为 `0068_agent_title_metadata`，Agent Runtime 数量为 1；无 `CURRENT` 或下一切片。 |
| 2026-08-27 | FR-58 | Ruff format/check；Pyright strict；平台全量 pytest（479 passed）；OpenAPI 基线；PostgreSQL migration-check；Compose security；Web ESLint/typecheck/production build；固定 OpenHands `1.42.0` contract/smoke；源码与部署后 Agent Workspace 定向 Playwright（最终 3 passed）；镜像重建、API/Runtime Provider 健康、唯一 Alembic head 与 `git diff --check` | PASS：发送首条消息前可切换供应商、模型和推理强度，上传附件并使用文件树和多个独立终端；bootstrap 原子绑定工作目录、完整模型配置和附件后才创建 URL/列表项，发送前工具页签迁移到正式 binding。左栏可从项目根合法目录显式新增工作区，会话项固定为 38px 紧凑两行；关闭终端调用服务端销毁且不创建第二个 Agent Runtime。全仓 12 项浏览器套件曾有 7 项通过、5 项失败：FR-58 三项均通过；其余真实 Environment/Tool Catalog 场景因 E2E 遗留 Setup 容器将 API/Runtime Provider 拖入不健康状态而超时，服务重建恢复健康后未将这些无关场景伪记为通过。唯一 head 为 `0068_agent_title_metadata`；无 `CURRENT` 或下一切片。 |
| 2026-08-27 | FR-57（最终验收） | 已完成的迁移、静态检查、Web 构建、OpenAPI/架构、Compose、平台测试及定向 E2E；部署后 Runtime、历史会话和工作区恢复复验；用户验收 | PASS：Runtime 使用当前可用镜像恢复到可写 `ACTIVE` generation，历史会话独立加载，工作区概览和文件读取不再被 Runtime 恢复阻塞，右侧栏可正常打开并在失败时提供错误与重试。用户完成部署后验证并明确确认 FR-57 可以标记 `DONE`；无 `CURRENT` 或下一切片。 |
| 2026-08-27 | FR-57（阻塞记录） | PostgreSQL Testcontainers migration-check；Compose security；Ruff format/check；Pyright strict；Web ESLint/typecheck/production build；OpenAPI 基线与跨模块 public façade 定向门禁；源码 Vite 上 Agent Workspace 定向 Playwright | 部分 PASS：migration-check、Compose security、Ruff、Pyright、Web 静态/构建、OpenAPI/边界门禁和 Agent Workspace E2E 通过。BLOCKED：Docker daemon socket 不存在，导致 407 个需要 Testcontainers 的平台用例在 fixture 初始化失败；同时无法运行固定 OpenHands image contract/smoke、真实 Runtime 与部署后 E2E。Docker 恢复后必须从完整平台 pytest、固定 image 合同/烟雾、真实根/单/多目录会话及部署后完整 E2E 继续；FR-57 不得标记 DONE。 |
| 2026-08-27 | FR-56 | Agent Workspace 与 OpenHands 定向 pytest（98 passed）；受影响 Python Ruff；Web ESLint/typecheck；独立源码 Vite 上 Agent 工作台定向 Playwright（1 passed，覆盖概览、文件预览/下载、终端 Tab、根与草稿范围）；`git diff --check` | PASS：右侧抽屉默认收起，概览显示当前根/冻结工作目录、Git 仓库、待发送附件与不虚构凭据的 IDEA/Gateway 状态；文件树由 OpenHands 正式 archive/download API 提供，只读预览和下载均由服务端按 binding 冻结目录或仍为 ACTIVE 的草稿目录重新校验，拒绝越界、`.git`/`.openhands` 与目录下载。终端仅接收服务端解析的目录 ID，根/草稿/会话分别以有效目录或冻结 working directory 启动；该 `working_dir` 同时贯通本地 Docker 与远程 Controller。标题仅支持双击编辑，标题栏移除编辑与压缩按钮。唯一 head 保持 `0068_agent_title_metadata`；无 `CURRENT`，FR-57 为下一可执行切片。 |
| 2026-08-27 | FR-55 | Web ESLint/typecheck/production build；独立源码 Vite 上 Agent 工作台定向 Playwright（1 passed，覆盖根与工作目录草稿入口、发送前无 bootstrap/list 项、首条消息后导航）；Agent Workspace/OpenHands 定向 pytest（97 passed）；受影响 Python Ruff、平台 Pyright（0 errors）；OpenAPI 基线、Alembic head、任务状态唯一性与 `git diff --check` | PASS：左侧顶层“新建会话”固定打开根工作区草稿并与工作目录平级；根工作区和每个活动工作目录均有新建入口，已激活会话按冻结版本所属目录分组，目录归档后仍在历史分组可见。浏览器草稿不写 binding、不产生会话 URL 或列表项；刷新/离开即丢弃。首条消息才向 bootstrap API 发送所选目录与模型配置；成功后将带 `PENDING` 标题状态的 binding 插入对应分组并导航。前端移除“未命名会话 N”回退，旧/异常空标题仅显示无序号“新会话”。API 列表/ bootstrap 投影正式返回工作目录 ID，按冻结 version 而非路径文本归属。唯一 head 为 `0068_agent_title_metadata`；无 `CURRENT`，FR-56 为下一可执行切片。 |
| 2026-08-27 | FR-54 | `0068` 隔离 PostgreSQL migration-check upgrade/downgrade/upgrade；Agent Workspace 与 OpenHands 定向 pytest（97 passed，含标题独立调用、手动改名 CAS 和失败兜底）；受影响 Python Ruff、平台 Pyright（0 errors）；OpenAPI 基线；Alembic head、任务状态唯一性与 `git diff --check` | PASS：首条正式 user event 接受后，binding 立即显示由首个非空行规范化的标题并标记 `PENDING`，同时以 binding ID + generation 只投递一次标题任务。任务使用独立供应商调用（API Key Chat Completions / Codex OAuth Responses），不调用 OpenHands Runtime、不写 Conversation Event、HEAD 或上下文；临时首条文本种子在任务结束后清除。成功仅 CAS 写入本地 `display_title`/`GENERATED`；供应商失败保留首句并标记 `FALLBACK`。手动改名仍使用既有正式 OpenHands rename，并将本地标题标记 `MANUAL`、递增 generation，使所有延迟标题任务 no-op，绝不覆盖用户输入；不再生成带序号的未命名标题。唯一 head 为 `0068_agent_title_metadata`；无 `CURRENT`，FR-55 为下一可执行切片。 |
| 2026-08-29 | FR-83 | 固定 OpenHands 1.44.0 `/condense` router/service/EventService/LocalConversation 同步语义取证；Agent Workspace/OpenHands pytest 115 passed；Ruff、全量 Pyright 0 errors；Web ESLint/typecheck/production build；独立源码 Vite 与部署后 Web 定向 Playwright 各 3 passed；Alembic head/current 与 `git diff --check`；API/Worker/Web 最终镜像构建、滚动替换和服务健康；真实 Conversation `/context` | PASS：上下文进度继续只取活跃主 LLM 的正式 `per_turn_token/context_window`。新会话原生 summarizing condenser 的事件数兜底提高到 10,000；正式 View 达到 80% 时，消息发送严格按同步原生 `condense → send` 执行，压缩失败不写 user event。`/` 菜单独立展示 OpenHands 原生“压缩上下文”，不与 MCP/插件命令混排；手动压缩后旧 usage 在下一次主模型调用前隐藏并明确提示等待更新，不伪造压缩后 token。最终 API、Worker、Web 已部署，真实历史会话返回当前 View `110,275 / 922,000`、80% 阈值 `737,600` 与 `usage_current=true`；历史 condenser 的 `max_size=240` 保持不改写，新会话使用 10,000。Postgres、Runtime Provider 和现有 Agent Runtime 容器身份保持不变。 |
| 2026-08-27 | FR-53 | 0067 隔离 PostgreSQL upgrade/downgrade/upgrade；Agent Workspace 与 OpenHands 定向 pytest（94 passed，其中 bootstrap 6 项）；受影响 Python Ruff、平台 Pyright（0 errors）；OpenAPI 基线；Alembic head、任务状态唯一性与 `git diff --check` | PASS：浏览器草稿在首条消息前无 API 创建路径、无 binding、无 OpenHands Conversation、无稳定 URL 和列表项。bootstrap 以必填幂等键先保留不可见命令，再冻结根/工作目录版本和 native working directory，使用原 UUID 创建 OpenHands Conversation 并投递唯一正式 user event；收到正式事件 ID 后才激活 binding。创建响应或消息投递结果不确定时，均先用同一 UUID 重载，再以 OpenHands 正式 user `MessageEvent` ID/`parent_id` 对账，绝不按文本/顺序猜测或重发；明确发送失败调用正式 delete 并隐藏失败行。OpenHands 适配器保留所选子目录为 LocalWorkspace working_dir；旧 binding 保持根路径/版本未知而不猜测。唯一 head 为 `0067_agent_bootstrap`；无 `CURRENT`，FR-54 为下一可执行切片。 |
| 2026-08-27 | FR-52 | 0066 隔离 PostgreSQL upgrade/downgrade/upgrade；Agent Workspace 定向 pytest（25 passed，其中工作目录 11 项）；受影响 Python Ruff、平台 Pyright（0 errors）；OpenAPI 基线；Alembic head、任务状态唯一性与 `git diff --check` | PASS：默认根工作区保持 `/runtime/workspace/project` 隐式上下文且不创建默认记录；工作目录可选择一至多个普通子目录，单目录映射该目录，多目录按 OpenHands 1.42.0 单一 working directory 契约回落项目根，仅表达产品分组与导航范围。路径版本不可变，改选追加版本、改名不追加、归档保留历史；公开 CRUD 拒绝绝对路径、`..`、反斜杠、超长路径、重复、父子重叠、缺失、文件和任一层符号链接。未创建 Conversation、调用模型、修改 OpenHands 或 FlowRun。唯一 head 为 `0066_agent_work_directories`；无 `CURRENT`，FR-53 为下一可执行切片。 |
| 2026-08-27 | FR-51 | 平台 OpenHands 投影 Ruff/Pyright/pytest（62 passed）；Web lint/typecheck/production build；源码与部署后 Agent 工作台定向 Playwright（各 1 passed）；API/Web 镜像重建与强制替换；真实历史会话 API 与 Browser 复验；HTTP health、Alembic head、任务状态唯一性与 `git diff --check` | PASS：平台 REST/实时共用的安全投影补齐正式 `action_id`、`tool_call_id`、`tool_name`，真实历史事件证明 Observation 仅按正式身份关联 Action，不误用 `parent_id`。工具折叠标题明确显示运行、读取、编辑或失败动作与对象，整行带箭头且详情默认折叠；展开显示安全投影后的原命令、文件参数、结构化结果、输出和退出码，不再出现笼统“文件操作已完成”。API/Web 已重建并部署，API 健康、Web 返回 200，真实会话 25 条工具详情默认全部关闭。首次及重试的无缓存 API 构建均因 Debian 镜像源持续 502/连接失败而无法下载 `gcc-12`、`binutils-aarch64-linux-gnu`、`libdpkg-perl`；随后复用仓库已验证基础层缓存完成当前 API/Web 源码打包和强制替换，不将无缓存构建误记为成功。唯一 head/current 为 `0065_agent_model_selection`；无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-27 | FR-49 | 固定 OpenHands 1.42.0 `ActionEvent` 源码取证；平台 OpenHands 投影 Ruff/Pyright/pytest（62 passed）；Web lint/typecheck/production build；部署后生产 Web 上 Agent 工作台定向 Playwright（1 passed）；API/Web 无缓存镜像构建与强制重建；HTTP health、Alembic head、任务状态唯一性与 `git diff --check` | PASS：平台从正式事件顶层投影安全可见 `thought/summary`，隐藏 reasoning 字段继续剔除；普通 Tool Action commentary 原子接替流式 delta，工具标题显示正式 summary；同一 `FinishAction` 的 thought 位于工作过程、message 仅生成一份最终回复。长回复完成后定位到回复开头，独立悬浮的跳转控件可真正滚到底并消失。API 健康、Web 返回 200，唯一 head 为 `0065_agent_model_selection`。真实历史会话事件复验未伪造为通过：既有 Agent Runtime 的恢复任务此前因 Docker 后端不可用耗尽 20 次重试并进入 `DEAD`，当前 events/context 接口返回 503；该独立运行时恢复故障不由本切片改写数据库规避。无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-27 | FR-50 | Agent Workspace 定向 pytest（2 passed）；受影响 Python `py_compile`；`git diff --check`；Alembic head 与任务状态唯一性核对 | PASS：Agent Runtime 仅把真实 `READY` 且有后端 ID 的 generation 视为健康；残留 `RUNNING/ERROR` 资源不再阻塞 `DEAD` task 恢复。启动自愈与 Worker 周期维护均扫描最新 `DEAD` provision/recovery task，旧成功 task 不会遮蔽恢复；任务重置为 `RETRY` 后可在后端恢复时重新领取，Conversation/events/context 数据保持原生持久化。未修改数据库迁移、OpenHands 或 FlowRun 协议；无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-27 | FR-47 | Web lint/typecheck/production build；Agent 工作台定向 Playwright（1 passed）；桌面与 390px 窄视口浏览器布局检查；最终合并 Web 镜像构建部署与页面复核；`git diff --check`；Alembic head 与任务状态唯一性 | PASS：输入区模型摘要同时显示当前模型和中文思考程度，桌面与窄视口均保持思考程度可见且不与发送按钮重叠；选择后立即更新并在刷新后恢复。实际部署显示 `gpt-5.6-sol 高`，Web 返回 200、API ready，唯一 head 为 `0065_agent_model_selection`；无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-27 | FR-48 | 持久 tmux 脚本定向 pytest（1 passed）与 Python 语法检查；Agent 工作台定向 Playwright（1 passed，覆盖终端宿主/屏幕底边与 tmux SGR 滚轮报告）；Web lint/typecheck/build；`git diff --check`；Alembic head 与任务状态唯一性 | PASS：持久终端开启 tmux mouse，由 tmux 原生复制模式消费滚轮；前端不再捕获并吞掉 wheel，xterm 在 tmux 开启鼠标协议后把 SGR wheel report 通过现有终端输入通道发送，未生成 shell 上下方向键序列。抽屉标题、终端区域和 xterm 使用边框盒尺寸，终端内边距移至 FitAddon 可感知的 xterm 元素，屏幕底边和宿主底边均保持在抽屉内。唯一 head 为 `0065_agent_model_selection`；无 `CURRENT`，FR-47 为下一可执行切片。 |
| 2026-08-27 | FR-46 | Agent 工作台定向 Playwright（终端抽屉打开、有效尺寸连接、连续输出贴底、滚轮 scrollback 与 WebSocket 输入隔离）；Web lint/typecheck/build；`git diff --check`；Alembic head 与任务状态唯一性 | PASS：Agent Workspace 终端等待抽屉布局稳定并使用 FitAddon 有效尺寸后才连接 PTY，ResizeObserver 按动画帧合并尺寸更新；连接和输出在用户处于底部时保持 scrollback 贴底，用户主动上滚时不被输出拉回。终端元素捕获 wheel 事件并调用 xterm scrollLines，阻止事件进入应用鼠标报告或 shell，回归验证滚轮未产生任何 input 方向键序列。未修改 OpenHands、PTY、Runtime Provider、Workspace 持久化或 FlowRun 语义；唯一 head 为 `0065_agent_model_selection`，无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-27 | FR-45 | 0065 隔离 PostgreSQL upgrade/downgrade/upgrade；Agent Workspace 定向 pytest（13 passed）；Ruff format/check；Pyright（0 errors）；Web lint/typecheck/production build；源码 Vite 上 Agent 工作台定向 Playwright（1 passed）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：Conversation binding 持久化完整的供应商、模型和推理强度；用户选择时通过独立 API 立即应用并保存，刷新从 binding 恢复。消息 body 仅保留正文与附件，每次正式 user event 前重新应用已保存配置；历史非流式 binding 可先保存选择，再由原生流式 fork 继承并应用，普通 fork 同样继承完整配置。模型浮层点击外部区域会关闭且不吞掉原控件点击。唯一 head 为 `0065_agent_model_selection`；无 `CURRENT`，FR-46 为下一可执行切片。 |
| 2026-08-27 | FR-44 | Agent Workspace、Environment terminal 与 Runtime Provider controller 定向 pytest（80 passed）；Ruff format/check；Pyright（0 errors）；实际 Agent Runtime 项目目录可写探针；API 与 Runtime Provider 重建替换及健康检查；Alembic head、任务状态唯一性与 `git diff --check` | PASS：独立 Agent Workspace 的新 Conversation 通过 OpenHands 正式 `agent_context.system_message_suffix` 将 `/runtime/workspace/project` 定义为对用户透明的逻辑项目根。Agent 被要求将应保留的代码、配置、文档和用户产物保存于该目录或其自行创建的需求/功能子目录，不暴露宿主机与 Docker 细节。Agent 工作台终端无论通过 API 本地 Docker 调用还是 Runtime Provider 远程控制器，均在创建时以该目录作为初始工作目录；用户后续自行进入项目子目录的终端行为不受影响。API 和 Runtime Provider 已用新镜像替换并返回健康。未改变 OpenHands、FlowRun、宿主机挂载、HOME/凭据卷或数据库契约。 |
| 2026-08-27 | FR-43 | 固定 OpenHands `1.42.0` Event Service、`switch_llm` 与原生 fork 契约取证；Agent Workspace 定向 pytest（13 passed）与平台全量 pytest（452 passed）；Ruff/Pyright；OpenAPI；PostgreSQL 完整迁移矩阵；Web lint/typecheck/production build；源码与部署后 Agent 工作台定向 Playwright（各 1 passed）；Compose 安全、镜像重建部署、真实 Maven 历史会话迁移与独立执行探针；HTTP、API health、Alembic head、任务状态唯一性与 `git diff --check` | PASS：新增 `streaming_callback_ready` 明确区分历史 Event Service，历史 binding 直接写入 fail-closed；发送前使用当前供应商/目录模型/推理强度执行正式 `switch_llm → fork`，Web 先切换新 binding URL 后只发送一次，失败恢复输入且不向源会话追加 user event。手动 fork 继承源能力标记，新会话直接标记可流式；OpenHands context 的 `openai/<model>` 规范名会映射回同供应商已启用目录项。真实 Maven fork 保留全部 57 个正式事件、HEAD 终态和供应商身份；独立 fork 的流式发送越过原 `Stream must be set to true`，约 7 秒形成供应商正式 `LLMRateLimitError`，两个临时探针均已删除且原 Maven 事件树未改写。完整无缓存重建在未修改的 OpenHands Runtime 阶段被 TUNA Debian 镜像 403 中断；本切片涉及的 migration/API/worker/Web 随后全部无缓存重建并部署，固定 Runtime 镜像保持不变。API、Postgres、Runtime Provider、Worker 与 Web 健康，Web 返回 200，唯一 head/current 为 `0064_agent_streaming_callback`；无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-27 | FR-42 | 固定 OpenHands `1.42.0` Finish、Event Service streaming、`switch_llm` 与 LLM retry 正式契约取证；OpenHands/Agent Workspace 定向 pytest（74 passed）与平台全量 pytest（451 passed）；Ruff/Pyright；Web lint/typecheck/production build；Agent 工作台定向 Playwright（1 passed）；Compose 镜像重建部署、真实原会话恢复与两个临时新会话探针；HTTP、API health、Alembic head、任务状态唯一性与 `git diff --check` | PASS：assistant `MessageEvent` 与 `FinishAction.message` 均成为工作过程下方的唯一最终回复，实时 Finish 正确结束本轮且 `FinishObservation` 不重复；安全可见 `ActionEvent.thought` 进入过程 commentary，TaskTracker 按 `view/plan` 显示具体动作，其他工具显示可识别名称，隐藏 reasoning 字段继续剔除。发送前以正式 `agent.llm.usage_id` 对账 binding，Runtime reload 后供应商漂移会先重绑定，失败则不发送 user event。正式 LLM 配置收紧为 2 次尝试、2–4 秒退避和 60 秒单次超时；额度耗尽探针立即形成 `LLMRateLimitError`，不再按 SDK 默认策略长时间无事件等待。原 Maven binding `0b333d3a-d7bf-4b8e-8831-eac0c48f6bc6` 按原 OpenHands Conversation 恢复，实际供应商与 binding 均为 `1476d1a7-fef5-44b2-9035-653e3eb75cf3`，历史 Finish 回复和最新正式错误终态均可读取。两个临时探针已删除。无缓存平台构建被 Debian 软件源安装错误中止，随后使用相同锁定依赖缓存成功重打包并部署；API、Postgres、Runtime Provider、Worker 与 Web 健康，Web 返回 200，唯一 head 为 `0063_autonomous_defaults`。未修改 OpenHands、数据库迁移、消息持久化或 FlowRun 边界；无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-27 | FR-41 | Web lint/typecheck/production build；独立源码 Vite 上 Agent 工作台定向 Playwright（1 passed，覆盖快速复制、用户消息到后续回复的跨选区复制、助手回复正常复制）；Web Docker 镜像重建与替换；HTTP、API readiness、Alembic head、任务状态唯一性与 `git diff --check` | PASS：用户消息气泡的悬浮操作区增加快速复制按钮并以短暂勾选反馈成功。浏览器原生 copy 如 anchor 位于用户消息正文且 range 跨到后续工作过程或回复，剪贴板被限制为该用户 event 的正文；若 range 完全在用户消息中则保留实际选区，助手回复和其他内容不会被该处理器拦截。未修改 OpenHands event、平台持久化、Runtime 或 FlowRun 边界。Web 已重新构建部署，返回 200，API readiness 通过；唯一 Alembic head 为 `0063_autonomous_defaults`，无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-27 | FR-40 | 固定 OpenHands `1.42.0` Event Service、`switch_llm` 与 SDK streaming fallback 源码取证；OpenHands 适配器定向 pytest（62 passed）及 Ruff；Web lint/typecheck/production build；独立源码 Vite 上 Agent 工作台定向 Playwright（1 passed）；共享平台与 Web 镜像重建部署；Compose、HTTP、Runtime generation、原 Conversation/event identity、Alembic head、任务状态唯一性与 `git diff --check` | PASS：报错由会话从普通供应商切换到强制流式的 Codex OAuth 触发，根因是该历史 Conversation 首个 LLM 为 `stream=false`，Event Service 创建时未绑定 token callback；后续 `switch_llm(stream=true)` 因没有 callback 被 SDK 降级为非流式，Codex 端点因此拒绝请求。所有新顶层 Conversation 从首个供应商开始即使用正式 `stream=true`，后续供应商切换复用已绑定回调；FlowWeave 仍自行托管 OAuth 凭据，未伪装成 OpenHands subscription。Composer 在 IME composition 或 `keyCode=229` 时忽略 Enter，候选确认不再发送，组合结束后的独立 Enter 正常发送。部署后 API/Runtime Provider 健康、Web 返回 200，Agent Runtime 恢复为 generation 10，原会话与正式事件均按原 ID 读回。固定版本的 `switch_llm` 不持久化新 LLM 且不重建 token callback，因此未篡改旧 Conversation 的 OpenHands state；该修复适用于新建 Conversation，既有 `stream=false` 会话切换 Codex 需新建会话。唯一 Alembic head 为 `0063_autonomous_defaults`；无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-27 | FR-39 | OpenHands 适配器定向 pytest（62 passed）；Web lint/typecheck/production build；独立源码 Vite 上 Agent 工作台定向 Playwright（1 passed）；迁移 head、任务状态唯一性、`git diff --check`；Compose 共享平台与 Web 重建部署、健康检查和真实 `/context` API | PASS：Composer 的模型设置改为轻量浮层；无正式当前上下文数据时不渲染占位，数据存在时显示环形图。适配器只从活跃 LLM `usage_id` 的正式 OpenHands bucket 读取 `per_turn_token/context_window`，不会把 condenser 的用量混入当前上下文。真实 `openai/gpt-5.6-luna` 会话恢复后返回 `used_tokens=6380`、`window_tokens=922000`，页面将显示 `6.4k / 922k`；922k 是供应商报告的真实窗口，不会伪造成 256k 或 1m。无缓存构建曾三次被 Debian 临时 502 阻断，随后使用同一锁定依赖的本地构建缓存成功生成新代码镜像并部署；API、Postgres、Runtime Provider、Worker 与 Web 健康，唯一 Alembic head 仍为 `0063_autonomous_defaults`。未修改 OpenHands、数据库迁移、持久化或 FlowRun/Runtime 边界。无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-27 | FR-38 | Web lint/typecheck/production build；Asia/Shanghai 浏览器时区下使用 OpenHands 无时区 timestamp 的 Agent 工作台定向 Playwright（1 passed）；部署后真实故障会话页面、Compose 健康、运行镜像、Alembic head、任务状态唯一性与 `git diff --check` | PASS：OpenHands `1.42.0` 在 UTC Runtime 中生成的无时区 ISO-8601 timestamp 仅在耗时计算边界按 UTC 解释，显式 `Z`/offset 保持原语义；运行中耗时不再叠加浏览器 8 小时时区偏移，等待详情统一显示格式化时长。真实“你是谁”会话恢复为正式 user 到 error 的 `15分钟9秒`，OpenHands 五次重试后因供应商 `kiro-go行情号池` 的模型端点 `私有模型端点` 不可达而终止为 `LLMServiceUnavailableError`，期间没有产生隐藏分析或最终回复。Web 镜像已重建并重新部署，运行镜像为 `sha256:989d28e63a3a90bfd3f261491b394248a9b3f53dee674101eb3a24c4d9778080`；API、Postgres、Runtime Provider、Worker 与 Web 已恢复，健康检查通过。唯一 head 仍为 `0063_autonomous_defaults`；未修改 OpenHands、Runtime、数据库迁移或持久化边界。无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-26 | FR-37 | OpenHands 全量适配器测试（61 passed）与定向时间戳投影回归（4 passed）；Ruff/Pyright；Web lint/typecheck/production build；隔离源码 Agent 工作台 Playwright（1 passed）；Alembic head、任务状态唯一性与 `git diff --check` | PASS：REST 与实时安全投影保留 OpenHands 正式 timestamp；每轮固定按用户消息、工作过程、最终回复或失败结果排列。运行中过程区展开、实时计时并承载可见 delta/Thought/工具/压缩/错误，正式 assistant Message 到达后只在过程区下方显示一次最终回复；完成轮次按正式 user 到 assistant/error 的墙钟时间自动折叠并显示耗时，直接回复不生成空白详情。唯一 head 仍为 `0063_autonomous_defaults`；未修改 OpenHands、数据库迁移、FlowRun 或 Runtime 边界。无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-26 | FR-36 | 平台全量 pytest（449 passed）与定向回归（173 passed）；Ruff/Pyright；Web lint/typecheck/build；OpenAPI 基线；0063 PostgreSQL downgrade/upgrade；部署后 Agent 工作台与节点编辑器 Playwright；Compose 服务健康与真实 Agent Runtime 探针；`git diff --check` | PASS：新建 Agent Conversation 显式使用 OpenHands `NeverConfirm` 和原生 `LLMSummarizingCondenser`；平台统一把新保存节点冻结为免确认，29 个既有可变节点迁移为 `NEVER + LLM_SUMMARIZING`，2 个历史 Attempt 与 2 个 Snapshot 摘要往返不变。发送、暂停、继续及等待确认收口为同一按钮；无首个文本或工具事件时显示可计时等待状态，历史确认批次仍可原生处理。API、Postgres、Runtime Provider、Worker 与 Web 已重新部署，唯一 head 为 `0063_autonomous_defaults`。真实 `pwd` 探针全程 `pending=false`，模型在产生 Tool Action 前因 OpenAI Plus `usage_limit_reached` 终止，因此未执行命令；该外部额度限制与确认策略无关，验收会话已删除。Runtime 白名单、容器、网络、宿主机及 Docker 权限边界未放宽。无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-26 | FR-35 | Agent Workspace 与 Runtime Provider 定向 pytest（46 passed）；Web lint/typecheck/production build；隔离本地源码 Playwright；`git diff --check` 与任务状态核对 | PASS：会话流按正式 `parent_id` 稳定拓扑排序，实时与 REST 合并时 parent 必定先于后代渲染；最后 user 消息的编辑入口为气泡外图标。新建会话显式冻结所选已连接供应商；会话内供应商、模型和思考程度只在下一条原生消息发送边界切换，OpenHands `switch_model` 成功后才更新该会话绑定，不再依赖 Workspace 全局默认模型。选择器不重复展示当前模型或思考程度。常驻 Agent Runtime 终端在本地与 Runtime Provider 远程控制器路径均按 `agent-runtime` kind、owner 和 scope 校验后打开，不再要求 Environment Setup 的 `environment_id`，从而消除 422。 |
| 2026-08-26 | FR-34 | Agent 工作台定向 Playwright（本地源码 Vite）；Web typecheck/lint；`git diff --check` 与任务状态核对 | PASS：运行中输入保留文本、附件、模型和思考选择并在浏览器内排队；若原生接口因短暂状态差异返回 `AGENT_CONVERSATION_BUSY`，输入改入队而非显示错误。队列通过正式 input-readiness 顺序投递，刷新前未投递内容不持久化。当前轮只会在正式事件树中属于该 user event 后代的 assistant/error 终态结束，历史回复或无关联的完成帧不会使新轮提前结束。 |
| 2026-08-26 | FR-33 | OpenHands 实时流定向 pytest（3 passed）；受影响 Python Ruff；Web typecheck/lint；`git diff --check` 与任务状态核对 | PASS：浏览器不再在刚发送消息时依据短暂的 native `ready` 提前结束本轮；只有正式 assistant/error 终止事件或 REST 读回的同轮终态才结束。实时流连续投影安全 delta、Thought、Tool Action/Observation、Condensation、错误和完成事件，仅存在浏览器内存，刷新仍从 REST/OpenHands 读取。Agent 工作台把 Terminal/File Editor/Browser/Skill/MCP/Task 正式事件展示为可读动作、必要命令或工作区路径，不展示 OpenHands 类名或原始 JSON；运行中展开、完成后折叠。无 CURRENT、READY 或下一切片。 |
| 2026-08-26 | FR-32 | Agent Workspace/OpenHands 定向 pytest（5 passed）；受影响 Python Ruff；Web typecheck/lint；`git diff --check` | PASS：`ConversationErrorEvent.code/detail/classification` 由 OpenHands 正式事件安全投影，工作台将 rate limit 呈现为可操作的失败卡片，不再把失败轮次伪装成无回复。模型和思考程度不再有“应用”按钮或即时网络写入；它们随下次 `messages` 请求原生切换并发送。已为固定 Codex `openai/gpt-5.6-sol` 目录声明 922,000-token 窗口，累计 usage 与未知容量的语义分别清晰呈现，不估算当前 View 占用。 |
| 2026-08-26 | FR-31 | Runtime Provider 定向事件流测试；Web typecheck/lint；`git diff --check` | PASS：Provider 保持同一条经所有权校验的 OpenHands WebSocket，连续转发状态、delta 与完成帧，不再在首个状态帧后断开；Agent 工作台仅从正式可见 delta 渲染流式文本。最新回复控件仅在用户离开底部时出现；完成后为向下箭头。模型/思考程度应用动作改用勾选语义，当前窗口上下文提供真实统计浮层；未知窗口上限明确不估算。 |
| 2026-08-21 | FR-00 | 固定 OpenHands 源码取证；`git status`；`alembic heads`；任务状态、引用和 whitespace 检查 | PASS：新架构与独立任务主线已冻结；分支 `feat/refactor`；唯一 head `0051_physical_delete`；无 `CURRENT`，仅 FR-01 为 `READY` |
| 2026-08-21 | 全阶段验证策略 | 文档规则一致性与 `git diff --check` | PASS：FR-01–FR-11 仅做受影响代码语法/解析/编译检查；所有业务、迁移、协议、安全、恢复、容器和 E2E 验证统一推迟到 FR-12 |
| 2026-08-21 | FR-01 | 受影响 Python `py_compile`；受影响 Web 文件定向 TypeScript 编译；Compose YAML 解析；`alembic heads`；任务状态唯一性；`git diff --check` | PASS：Flow 强制绑定用户创建的 READY Environment Version，Run/Snapshot 冻结同一版本；历史空绑定运行与会话入口 fail closed；用户 base image 与最终 Runtime Image 均按 digest 冻结，发布调用固定 OpenHands `docker.build` 并保存 provenance。静态 head 为 `0052_flow_environment`；未运行数据库、镜像构建、业务测试或服务/容器验证，统一留待 FR-12 |
| 2026-08-21 | FR-02 | 受影响 Python `py_compile`；Compose YAML 解析；`alembic heads`；任务状态唯一性；`git diff --check` | PASS：每个新 FlowRun 建立 scope 隔离、服务端推导且受权限/符号链接校验的 `workspace/project`、Conversation、Bash Event、Persistence 与只读 capability 外置目录；稳定 `OH_SECRET_KEY` 仅以加密 Secret Reference 持久化并在 Runtime 创建边界解密注入；FlowRun Runtime 不再把持久 Workspace 放入 tmpfs；创建失败回滚与受引用删除保护已实现。静态 head 为 `0053_runtime_allocation`；未运行数据库迁移、业务测试、Runtime、容器、安全或 E2E 验证，统一留待 FR-12 |
| 2026-08-21 | FR-03 | 受影响 Python `py_compile`；Compose YAML 解析；`alembic heads`；任务状态唯一性；`git diff --check` | PASS：主执行 Runtime owner 收敛为 `FLOW_RUN`，同一 Run 通过 owner 锁复用唯一 active 物理容器；Attempt/Conversation 不再创建、续租或删除自己的容器，旧 owner 只进入回收；验证与 OAuth 使用显式临时 Runtime owner；FlowRun Runtime 生命周期不受单次执行 TTL/取消控制，显式删除 Run 时才清理物理 Runtime 和受保护外置 allocation；特权 Compose 服务及入口已从 Sandbox Controller 更名为 Runtime Provider。静态 head 仍为 `0053_runtime_allocation`；未运行业务测试、服务、容器、安全、恢复或 E2E 验证，统一留待 FR-12 |
| 2026-08-22 | FR-04 | 受影响 Python 与迁移 `py_compile`；ORM metadata 导入；`alembic heads`；任务状态唯一性；`git diff --check` | PASS：每个新 FlowRun 建立 stable Runtime Session，冻结 Environment Version、Runtime Image digest 和外置 allocation；generation 按 Session 单调分配并保留物理实例审计，Session 复合外键是唯一 active-generation 真相；激活、失败和命令校验携带 generation、fence token 与双 row version 并以 CAS fail closed；Attempt/Conversation 清理不能删除 Run 级 Runtime，显式删除 Run 按物理 generation、Session、allocation 顺序解除引用。静态 head 为 `0054_runtime_sessions`；未运行数据库迁移、业务测试、Runtime、容器、安全、恢复或 E2E 验证，统一留待 FR-12 |
| 2026-08-22 | FR-05 | 受影响 Python 与迁移 `py_compile`；ORM metadata 导入；`alembic heads`；任务状态唯一性；`git diff --check` | PASS：新增 `flow_run_conversation_bindings` 最小 locator，以复合外键保证 Conversation 所属 FlowRun 与 Runtime Session 一致；自动、人工和原生 fork 的 OpenHands conversation ID 均绑定到同一 FlowRun Session；创建、消息、轮询、控制、流和终端连接每次从 locator 解析唯一 active Agent Server generation，不再把首次容器名作为路由真相；Attempt 仅保留无 FK 的 OpenHands conversation ID 执行引用。同 Run 多 Conversation 继续复用 FR-04 唯一 active generation。静态 head 为 `0055_conversation_bindings`；未运行数据库迁移、业务测试、Runtime、容器、安全、恢复或 E2E 验证，统一留待 FR-12 |
| 2026-08-22 | FR-06 | 固定 OpenHands commit 的 Config、Conversation catalog/lazy reload、Event route 与正式 Event 字段取证；受影响 Python `py_compile`；`alembic heads`；任务状态唯一性；`git diff --check` | PASS：FlowRun Runtime 继续以正式 `OH_WORKSPACE_PATH`/`OH_CONVERSATIONS_PATH`/`OH_BASH_EVENTS_DIR`/`OH_PERSISTENCE_DIR` 和稳定 `OH_SECRET_KEY` 绑定外置目录；Conversation create 显式禁用 worktree，所有读取校验原 UUID、`LocalWorkspace` 子路径和 OpenHands persistence 路径；新增仅存于内存的 original-ID reload 身份探针，可在 generation 间核对已存在的正式 `id/parent_id/action_id/tool_call_id`，即使 OpenHands 追加 crash-recovery 事件也不会把新 HEAD 当作旧事件的替代；丢失 cursor anchor、缺失/重复/合成事件身份和空会话伪恢复均 fail closed；Runtime contract 升级为 schema 2 并冻结 event-by-id 与 `worktree` 契约。静态 head 为 `0055_conversation_bindings`；未运行业务测试、真实 Runtime/进程重启、容器、恢复或 E2E 验证，统一留待 FR-12 |
| 2026-08-22 | FR-07 | 固定 OpenHands commit 的正式 pause route、Event Service 关闭/租约释放和默认 45 秒 lease 取证；受影响 Python 与迁移 `py_compile`；ORM metadata 导入；`alembic heads`；任务状态唯一性；`git diff --check` | PASS：新增持久 replacement lease 和唯一 N+1 目标，健康异常同事务冻结路由并投递 generation 级幂等任务；N+1 只做 Server health/source/package/capability 预热，旧 generation 先断开数据面、再调用正式 `POST /api/conversations/prepare-for-sandbox-pause`、最后停机并写入单调删除意图；异常停机等待默认 45 秒 lease takeover 窗口，原 conversation ID/正式事件身份 reload 探针通过后才 CAS 激活 N+1；旧 writer 未物理删除、空会话或身份漂移均不激活。Worker 重启复用同一 N+1，已提交激活的过期任务不会创建 N+2。静态 head 为 `0056_runtime_replacement`；未运行业务测试、迁移实跑、真实 Runtime/容器、故障恢复或 E2E 验证，统一留待 FR-12 |
| 2026-08-22 | FR-08 | 受影响 Python `py_compile`；Compose 配置解析；`alembic heads`；任务状态唯一性；`git diff --check` | PASS：删除 Compose 顶层共享 Agent Server、共享 state volume、依赖关系和 `OPENHANDS_BASE_URL` fallback；OpenHands 适配器对缺失 FlowRun generation 路由 fail closed，创建 Conversation 必须携带已发布 Environment Runtime allocation；Runtime Provider 以显式绝对宿主机根目录配对只读校验根目录，不再 inspect source container；旧 Attempt/Conversation owner 无法进入新建 Agent Runtime 路径，临时验证/OAuth Runtime 的短期 OpenHands state 与 FlowRun 外置持久状态明确分离；新增静态架构守卫阻止上述分支回归。静态 head 仍为 `0056_runtime_replacement`；未运行业务测试、迁移实跑、真实 Runtime/容器、安全、恢复或 E2E 验证，统一留待 FR-12 |
| 2026-08-22 | FR-09 | 受影响 Python 与迁移 `py_compile`；受影响模块导入；ORM metadata 导入；`alembic heads`；任务状态唯一性；`git diff --check` | PASS：活跃数据模型只保留 FlowRun Conversation locator 和不含 cursor 的独立 Runtime 审批审计；旧 `AgentConversation`/`AgentMessage`、AUTO/HUMAN_CREATED、平台状态机、消息/事件/cursor 与 Goal/Critic/Task/Condensation 投影整体转为只读归档，旧 Conversation worker task 停止恢复和派发；自动执行和人工提问均直接绑定或操作同一 FlowRun Runtime 中的 OpenHands 原生 conversation ID，Attempt 只保留该 ID 引用，不再持久化物理 Runtime 或 cursor；API 兼容路径读取的是实时 OpenHands 事件且不落库，审计仅保存 actor、digest 和长度等独立事实；新增静态架构守卫。静态 head 为 `0057_flow_run_conversations`；未运行数据库迁移、业务测试、OpenAPI、服务、真实 Runtime/容器、安全、恢复或 E2E 验证，统一留待 FR-12 |
| 2026-08-22 | FR-10 | 固定 OpenHands commit 的 `StartConversationRequest`、Plugin discovery、resolved Plugin persistence 与 Memory loader 取证；`alembic heads`；任务状态唯一性；`git diff --check` | BLOCKED：固定 `1.42.0` 没有正式 ambient Plugin 禁用/allowlist 字段，且会无条件加载不进入 resolved identity 的用户/项目 Plugin；当前 FlowWeave 依赖构建时源码补丁和私有请求字段才能 fail closed，不能在“不修改 OpenHands、只用正式字段”的约束下同时删除旁路并保持 Snapshot 隔离。另确认冻结 Memory 的现有物化目录未挂入 FlowRun generation，也不匹配正式 loader 路径。保留现有安全降级，未运行测试、镜像、Runtime 或 create/smoke；唯一静态 head 为 `0057_flow_run_conversations`，无 `CURRENT`/`READY`，FR-11/FR-12 继续等待。解锁需上游正式契约或另行授权并冻结 OpenHands fork。 |
| 2026-08-22 | FR-10 解锁与完成 | 固定 OpenHands Plugin/Memory loader 契约取证；受影响 Python `py_compile`；`alembic heads`；任务状态唯一性；`git diff --check` | PASS：用户明确允许 OpenHands 1.42.0 原生 HOME/项目 ambient Plugin 扫描，Snapshot 唯一性只约束 FlowWeave 显式绑定能力；删除了 OpenHands 源码补丁、私有 `load_ambient_plugins` 创建字段及 Runtime contract/Environment provenance 依赖，contract schema 升为 3 且新镜像要求无 source overlay。冻结 USER/PROJECT Memory 合并为 FlowRun capability 挂载中 digest-scoped 只读 bundle，每个工作目录仅暴露 OpenHands 正式 `<working_dir>/.openhands/memory/MEMORY.md` 入口，不再维护 Attempt/Conversation 私有 Memory mount 和清理状态机。唯一静态 head 为 `0057_flow_run_conversations`；未运行业务测试、镜像构建、Runtime 或 create/smoke，统一留待 FR-12。无 `CURRENT`/`BLOCKED`，仅 FR-11 为 `READY`。 |
| 2026-08-22 | FR-11 | 受影响 Python `py_compile`；受影响 Web 文件定向 TypeScript 编译；`alembic heads`；旧会话路由、领域角色、cursor 和物理 Runtime 字段静态扫描；任务状态唯一性；`git diff --check` | PASS：公开 Conversation API 收口为 FlowRun/locator 嵌套路由，REST/WebSocket/Terminal 每次经 FlowWeave 校验 locator 并解析 active generation；Web 统一展示会话、提问、回复以及 `RECONNECTING/DEGRADED`，移除 AUTO/HUMAN_CREATED、平台消息/cursor 和物理容器信息。新增脱敏 Runtime 健康、generation 审计、CAS replacement 与保留策略入口；永久删除继续只走 FlowRun 生命周期。缺失新 Runtime Session 的历史 Run 明确只读归档并要求显式重跑，不兼容迁移旧数据。唯一静态 head 仍为 `0057_flow_run_conversations`；未运行业务测试、OpenAPI、完整 Web 构建、真实 Runtime、迁移实跑、安全、恢复或 E2E 验证，统一留待 FR-12。无 `CURRENT`/`BLOCKED`，仅 FR-12 为 `READY`。 |
| 2026-08-24 | FR-12 | Ruff format/lint；Pyright strict；平台全量 pytest、OpenAPI 与架构边界；Web ESLint/typecheck/build 与完整 Playwright；PostgreSQL 迁移矩阵；Compose 安全与平台最终镜像；固定 OpenHands provenance/contract/真实 smoke；Sandbox smoke；replacement、恢复、fencing、故障隔离及路径/Secret/删除保护 | PASS：252 个 Python 文件格式一致，Pyright `0 errors`，平台 `425 passed`，Web 7 个 E2E 场景全部通过；空库、当前库、`0005_execution` 与含历史 Snapshot 的 `0028_condensation_commands` downgrade/upgrade 均到唯一 head `0057_flow_run_conversations`；固定源码 commit `f09e03eac772290feeb51b7d7390ffaefeca1a09`、source archive SHA-256 `a33dfae9a55732cfb6ffe0b7d5cf02b557a041bc82629df5c61459400d35c832`、四包 `1.42.0`、无源码 overlay 的镜像契约通过，真实 confirmation、condenser、Task 子 Agent 以及 Python/JavaScript Sandbox smoke 通过；N→N+1 原 ID/event identity reload、45 秒 lease takeover、Worker 重启复用、旧 writer 拒绝、网络故障与 identity drift 降级及跨 FlowRun 隔离通过；自定义 Environment/digest、只读 capability、稳定 Secret Reference、路径/权限/租户边界与引用删除保护通过。重构状态为 `COMPLETE`，无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-24 | FR-13 | 平台环境定向 pytest 与 OpenAPI 基线；Ruff/Pyright；Web lint/typecheck/build；定向 Playwright；Compose YAML；Alembic head；任务状态和 `git diff --check` | PASS：新建 Environment 仅接收名称和说明，多传 `base_image` 以 422 拒绝；平台 Setup 启动镜像可使用本地建造 tag，但在 Environment 创建时冻结实际内容 digest；公开 Environment 字典和 UI 不再展示该内部字段。31 个定向平台测试、1 个定向 E2E、Web 三项门禁及 Pyright `0 errors` 通过；唯一 Alembic head 仍为 `0057_flow_run_conversations`，无 `CURRENT` 或下一切片。 |
| 2026-08-24 | FR-14 | Runtime Provider 与 Environment 定向 pytest；Ruff format/lint；Pyright strict；Compose YAML；实际镜像重建、Provider 替换和 Environment 创建；Alembic head；任务状态和 `git diff --check` | PASS：`resolve-base-image` 控制接口接受平台配置的本地 Setup 镜像 tag，并继续拒绝非法路径引用；64 个定向测试通过，Pyright `0 errors`；实际 Compose 中 `flowweave-openhands-runtime:1` 成功冻结内容 digest 并创建 Environment `f5f796ab-2f5f-4dd9-87fe-1634d1136141`；Runtime Provider 健康，唯一 Alembic head 仍为 `0057_flow_run_conversations`，无 `CURRENT` 或下一切片。 |
| 2026-08-24 | FR-15 | 迁移 0058 downgrade/upgrade；平台全量与定向 pytest；Ruff/Pyright；OpenAPI/架构/PostgreSQL/Compose 安全契约；Web lint/typecheck/build；真实 Compose Runtime、首会话、节点执行、取消与删除定向 Playwright；Alembic head；任务状态和 `git diff --check` | PASS：Flow Definition 不再绑定环境，每个 Run 强制选择并冻结 READY Environment Version；空 Run 由 Worker 主体预置唯一 Runtime generation，API/Worker 仅按 scope 标签接入 Run 专属网络，API 不获得 Docker Socket 或 Worker 创建权限；首会话自动创建并进入会话页，人工新建、提问、取消、只读和永久删除恢复可用。平台全量 `431 passed`，新增 Controller 定向 `35 passed`，最终契约/集成 `14 passed`，Pyright `0 errors`；两条真实产品 E2E 通过。0058 实际往返成功，唯一 head `0058_run_environment`；重构恢复为 `COMPLETE`，无 `CURRENT` 或下一切片。 |
| 2026-08-25 | FR-16 | 平台全量 pytest；Ruff/Pyright；OpenAPI；Compose 安全；Web lint/typecheck/build；全量无缓存镜像重建与 Compose 部署；真实 Runtime 预置、按节点会话启动及取消只读定向 Playwright；服务健康；Alembic head | PASS：创建 FlowRun 后保持运行详情且 Conversation 列表为 0，Worker 静默预置绑定该 Run 持久 Workspace 的唯一 Runtime，连接状态进入 `READY`；选择节点并创建 Attempt 后，只有显式点击“启动节点会话”才创建 OpenHands Conversation 并进入会话页，不再提供脱离节点上下文的新建入口；取消流程立即展示 `CANCELLED` 并隐藏后续执行入口，服务端继续拒绝终态 Run 的新会话与新问题。平台全量 `432 passed`，Pyright `0 errors`，Web 与契约/安全门禁通过；两条真实产品 E2E 通过。全部平台与固定 OpenHands Runtime 镜像无缓存重建并部署成功，API、Postgres、Runtime Provider 健康，Web 返回 200；唯一 head/current 均为 `0058_run_environment`。重构状态为 `COMPLETE`，无 `CURRENT` 或下一切片。 |
| 2026-08-25 | FR-17 | Web ESLint/typecheck/build；真实部署后的“损坏与历史浏览器状态恢复”和“节点资产编辑与重复流程节点画布”定向 Playwright；Compose 服务健康；Alembic head/current；任务状态和 `git diff --check` | PASS：流程编排加载阶段不再因临时空节点资产数组触发 React Flow 的无限更新；历史/异常流程、端口、门禁和目录数据均在只读渲染边界容错。刷新只保留稳定顶层导航，过期的 Run/节点执行/会话上下文自动回到流程运行列表；全局异常页不再指向浏览器不兼容或提供“重置页面状态”。Web 镜像无缓存重建并替换成功，API 健康、Web 返回 200，唯一 Alembic head/current 均为 `0058_run_environment`；无 `CURRENT` 或下一切片。 |
| 2026-08-25 | FR-18 | 完整读取现有 Runtime 设计/进度；固定 OpenHands `1.42.0` Conversation、Event、persistence 和 pause 契约取证；现有 Agent 页面、Runtime 模型、Provider、Worker 与 Compose 边界审计；任务状态和 `git diff --check` | PASS：冻结独立 Agent Workspace、平台启动预置单 Runtime、外置 Workspace/OpenHands state/Secret、可替换 generation、独立 Conversation API、一级导航、刷新恢复、故障矩阵和真实 E2E；确认 OpenHands 正式 `persistence_dir` 为 `<base>/<conversation_id.hex>`，现有基础目录字符串相等校验是首次 events 409 的根因；本切片只修改技术设计与进度文档，无业务代码、迁移、构建或部署变更。无 `CURRENT`，仅 FR-19 为 `READY`。 |
| 2026-08-25 | FR-19 | Agent Workspace 与 Runtime Provider 定向 pytest（37 passed）；Sandbox 定向 pytest（51 passed）；0059 PostgreSQL downgrade/upgrade 往返；受影响 Python Ruff format/check 与 `py_compile`；Alembic head、任务状态和 `git diff --check` | PASS：新增独立的默认 Agent Workspace、稳定 Secret Reference 与外置 `workspace/state/capabilities` allocation；Worker 恢复阶段幂等创建并投递预置 Runtime，未暴露浏览器触发路径。Runtime Provider/Docker/reconcile 显式支持 `AGENT_WORKSPACE` 持久 owner；物理容器删除后 generation 审计保留，并以同一外置 allocation 启动单调递增的新 generation。迁移实际往返至唯一 head `0059_agent_workspace_runtime`；无 `CURRENT`，FR-20 为下一待实施切片。 |
| 2026-08-25 | FR-20 | 固定 OpenHands `1.42.0` create/rename/delete 契约取证；0059 downgrade/0060 upgrade 往返；Agent Workspace/OpenHands/Runtime contract 定向 pytest（69 passed）；Ruff、Pyright、受影响模块 `py_compile`、Alembic head、任务状态和 `git diff --check` | PASS：新增独立 Workspace 设置、产品化 Runtime 状态、Conversation binding/command/locator 与嵌套 REST/WS API；创建仅使用已测试成功的默认模型配置并以预分配 UUID、外置会话专属 persistence 路径完成幂等校验。消息传输不确定返回 `AGENT_MESSAGE_DELIVERY_AMBIGUOUS` 且不自动重发；rename/delete 走 OpenHands 正式 PATCH/DELETE，terminal 绑定共享 Workspace 的 active Runtime，不关联 FlowRun。适配器将 Agent Workspace 作为独立受管 Runtime 路由，并冻结包含 `conversation_id`、PATCH 与 DELETE 的专属契约，不改变既有 FlowRun Snapshot 合同；唯一 head 为 `0060_agent_conversations`，无 `CURRENT`，FR-21 为下一待实施切片。 |
| 2026-08-25 | FR-21 | Web ESLint/typecheck/build；独立 Vite 开发服务器上的定向 Playwright；任务状态和 `git diff --check` | PASS：新增一级 `Agent 会话` Tab 与 `/agent`、`/agent/conversations/:bindingId` 稳定 URL；刷新从 URL 与服务端 binding 恢复当前会话，不依赖 localStorage 深层 ID。工作台仅使用 Agent Workspace API，提供模型配置引导、会话列表/新建/重命名/删除、OpenHands 事件读取与流连接、消息发送/停止、恢复提示和共享 Workspace 终端抽屉；页面不展示 FlowRun、Node、Attempt、Environment、generation、Runtime Session、容器或重置入口。定向 Playwright 覆盖默认模型设置、直接新建会话和 URL 刷新恢复；无 `CURRENT`，FR-22 为下一待实施切片。 |
| 2026-08-25 | FR-22 | 全量 API Ruff/Pyright/pytest；Web lint/typecheck/build 与 10 个 Playwright 场景；迁移 0060 往返；Compose 安全；固定 OpenHands provenance/contract/smoke；Sandbox smoke；全无缓存 `make rebuild-deploy`；真实 Codex OAuth 会话、Runtime 替换后原会话 reload | PASS：Ruff/ Pyright 通过，迁移 head/current 均为 `0060_agent_conversations`，Web 和 Compose 门禁通过，固定 OpenHands `1.42.0` 契约与 Sandbox smoke 通过。Codex OAuth catalog 仅同步固定 OpenHands 可原生流式执行的模型；`model_canonical_name=openai/codex-auto-review` 保持 Responses 流式请求且避免 Codex 端点不支持的 `max_output_tokens`。无缓存全量重建部署后，默认 Agent Runtime 以新 generation 恢复外置 Workspace 与原 Conversation/Event，真实新会话精确返回 `FR22_FINAL_DEPLOY_OK`。所有服务健康；无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-25 | FR-23 | 独立 Vite 服务上的 Agent 工作台模型切换定向 Playwright；Web ESLint/typecheck/build；`git diff --check`；任务状态核对 | PASS：标题栏常驻“新会话模型配置”，仅显示已连接且有启用默认模型的供应商；用户可显式设置、切换或清空，未再隐式选择 Codex OAuth 或任何 fallback。定向浏览器测试覆盖从首个配置切换至第二个配置，并确认既有会话 URL 保持不变；不新建 Runtime、不重启或换模既有 Conversation。无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-26 | FR-24 | Web ESLint/typecheck/build；独立 Vite 上 Agent 工作台定向 Playwright；`git diff --check`、Alembic head 与任务状态核对 | PASS：新增可复用的会话呈现 Surface，正式 OpenHands 消息、工作过程和工具活动不再渲染为空 `STATE {}`；WebSocket `delta` 只存在于浏览器内存的临时可见回复，`message_complete` 后回读正式事件。模型配置移入左侧会话栏，仍只影响后续新会话。定向浏览器用例覆盖配置切换、工具活动、空状态过滤、回复呈现和 URL 刷新恢复；未修改 Runtime、OpenHands 或 FlowRun 持久化契约。唯一 head 为 `0060_agent_conversations`；无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-26 | FR-25 | Agent Workspace/OpenHands 定向 pytest（68 passed）；Ruff/Pyright；Web lint/typecheck/build；独立 Vite 上 Agent 工作台 Playwright；Alembic head、`git diff --check` 与任务状态核对 | PASS：新建 binding 先进入本地查询缓存再导航，避免旧列表竞态覆盖 URL。运行中的会话支持暂停、继续和浏览器内顺序排队；服务端以 OpenHands 正式 execution status 阻止并发 send。最后一条用户消息始终可编辑；运行时编辑自动暂停，随后使用正式 `navigate(parent_id)` 和新 user event 重新驱动，活动视图按 OpenHands HEAD 分支读取，旧回答不再出现在当前对话。页面收口为无身份标签的问答、右侧用户气泡、折叠工作过程及紧凑 composer；唯一 head 为 `0060_agent_conversations`，无 `CURRENT`、`READY` 或下一切片。 |
| 2026-08-26 | FR-26 | Agent Workspace/OpenHands 定向 pytest（69 passed）；受影响 Python Ruff/Pyright；Web ESLint/typecheck/build；`git diff --check` 与任务状态核对 | PASS：附件经 OpenHands 正式 file upload 写入外置共享工作区，图片同时作为原生 ImageContent 传入，普通文件路径作为消息上下文；会话内模型和思考强度使用正式 switch_llm；上下文只展示原生累计 usage 与已声明窗口，不伪造当前 token 百分比。新会话使用原生 LLM summarizing condenser，Condensation 事件在对话流中呈现；新增定向回归覆盖附件、图片、原生上下文和模型切换。无 CURRENT、READY 或下一切片。 |
| 2026-08-26 | FR-27 | Web ESLint/typecheck/build；独立源码 Vite 服务上的 Agent Workspace 定向 Playwright；`git diff --check` 与任务状态核对 | PASS：会话流在首次进入或新一轮开始时定位最新内容，但流式 delta 不再强制拉回用户；生成中显示动态三点，完成后显示向下箭头，二者均可平滑跳转至最新回复。未改动 OpenHands、会话事件或 FlowRun。无 CURRENT、READY 或下一切片。 |
| 2026-08-26 | FR-28 | Agent Workspace/OpenHands 定向 pytest（70 passed）；Ruff、Pyright；Web ESLint/typecheck/build；Alembic head 与 `git diff --check` | PASS：完成回复可从其正式 event identity 原生 fork 为独立 Conversation，持久化新的最小 locator 与审计命令，重放相同幂等键返回同一 binding；手动压缩只调用原生 condense，完成情况继续由 Condensation 事件渲染。运行中会话拒绝这两项控制操作；新增 0061 migration 允许 FORK 审计类型。无 CURRENT、READY 或下一切片。 |
| 2026-08-26 | FR-29 | Agent Workspace 定向 pytest（10 passed）；受影响 Python Ruff/Pyright；Web ESLint/typecheck/build；本地 Alembic head、`git diff --check` 与任务状态核对 | PASS：新建会话与原生 fork 都冻结 `model_provider_id`；会话内模型切换 API 不再接受供应商参数，并只按 binding 的冻结供应商构造正式 `switch_llm`。前端下拉仅显示该供应商的模型名称。没有可审计供应商身份的历史 binding 不被猜测回填，继续可读写但模型切换被明确拒绝；新增 0062 迁移。无 CURRENT、READY 或下一切片。 |
| 2026-08-26 | FR-30 | OpenHands active-head 定向 pytest（1 passed）；受影响 Python Ruff/Pyright；`git diff --check` 与任务状态核对 | PASS：`parent_id = "__root__"` 被识别为固定 OpenHands 事件树的合法终点，不再作为缺失 event 查找。正式 ERROR 事件可返回至页面；不重发消息、不改写事件树或掩盖上游模型错误。无 CURRENT、READY 或下一切片。 |
| 2026-09-22 | FR-505 | Web TypeScript typecheck、受影响文件 ESLint、`git diff --check` 与任务状态唯一性 | PASS：认证页移除撤销提示；已选择认证显示为锁定且禁用，状态更新函数同样拒绝移除已有 ID；未选择认证仍可新增，新增后立即锁定。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-22 | FR-506 | Web TypeScript typecheck、受影响文件 ESLint、Agent transcript scroll-ownership 定向 Playwright（1 passed）、`git diff --check` 与任务状态唯一性 | PASS：运行中会话的四秒正式事件对账即使更新仅后端可见字段，也不会重复写入 transcript 的底部滚动位置；新增事件、流式／正式输出及历史分页仍保持既有最新内容或阅读锚点。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-22 | FR-507 | Web TypeScript typecheck、受影响文件 ESLint、`git diff --check` 与任务状态唯一性；后台恢复定向 Playwright 尝试 | PASS（静态）：浏览器恢复可见或重新聚焦后立即从最新 OpenHands 事件窗口对账，并刷新会话列表、readiness 与 confirmation；连续 `visibilitychange`／`focus` 合并为一次恢复。新增 E2E 覆盖后台完成后无需刷新显示最终结果；当前环境缺少 Chrome，已有 Chromium 缺少 `libglib-2.0.so.0`，浏览器未启动，未将 E2E 记为通过。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-22 | FR-508 | Web TypeScript typecheck、受影响文件 ESLint、生产构建、`git diff --check`；会话收尾与默认模型定向 Playwright 尝试 | PASS（静态）：带 `item_id` 的 OpenHands 文本 delta 作为浏览器临时回复流式展示，`message_complete` 只触发正式事件补读且不清空已生成文本，同 ID 正式事件无缝接管；Runtime 已终态时事件对账不再占用运行样式或禁用输入，旧排队消息仍受短时后台门控。新会话编辑区移除模型选择器，默认使用首个已连接供应商的默认模型，覆盖设置移入侧栏“会话配置”的“默认模型”页签。类型检查、ESLint、构建和 diff 检查通过；当前环境缺少 Chrome，定向 E2E 未启动。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-23 | FR-510 | Web TypeScript typecheck、受影响文件 ESLint、Agent 首屏 hydration／回退定向 Playwright（2 passed）、`git diff --check` 与任务状态唯一性 | PASS：首次选择会话将正式 hydration 的 events、context、readiness 写入三项既有查询缓存，首屏不再并发请求三个 Runtime snapshot；confirmation 等 hydration 结算后再读取。浏览器回归确认正常路径仅调用 hydration，以及 hydration 404 时立即回退为三个既有独立读取。未修改 OpenHands、数据库、API、Runtime Provider、Docker、供应商配置或远端环境。 |
| 2026-09-23 | FR-511 | 受影响 Python Ruff format/check、`py_compile`、无容器容量断言、由 `.env.example` 渲染的 Compose JSON 容量校验、`git diff --check` 与任务状态唯一性 | PASS（静态）：控制面稳态连接预算固定为 API 36 + stream-api 20 + Worker 10 = 66，并在 100 条上限中保留 20 条；API 每进程交互 Runtime 读取槽设为 3（合计 12）。校验器拒绝 overflow、超预算、预算不一致和 Runtime Provider 数据库凭据。pytest 目标文件因全局 Testcontainers fixture 缺少本机 Docker socket 而在断言前受阻，未计为通过；未连接数据库、未修改远端 Compose／环境、未发布或重启服务。 |
| 2026-09-23 | FR-512 | Web TypeScript typecheck、受影响文件 ESLint、定向 Playwright（1 passed）、`git diff --check` 与任务状态唯一性 | PASS：删除确认后，在 DELETE 响应尚未返回时立即从本地列表投影移除目标；若目标正在展示，则先导航到同一可见列表中的下一项（末项时回退上一项），不再出现“新会话”空页。删除失败会恢复列表缓存、置顶和未读投影；成功后才清理本地草稿。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |
| 2026-09-23 | FR-513 | 受影响 Python Ruff format/check、`py_compile`；无容器 MockTransport 分类回归；Web TypeScript typecheck、受影响 ESLint、production build；Alembic head、`git diff --check` 与任务状态唯一性 | PASS（静态／隔离回归）：模型列表探测将订阅／计划到期、余额或额度耗尽映射为固定 entitlement 错误码；认证拒绝、超时等也各自拥有安全说明。MockTransport 断言上游账号文本不会进入 DomainError。数据库型 `tests/test_api.py` 定向 pytest 在 collection 前因本机 Docker socket 缺失、Testcontainers PostgreSQL 无法创建而阻断，未记为通过；同一新增断言在无容器隔离运行中通过。Web typecheck、ESLint 和 production build 通过（仅既有 chunk-size 警告）。无迁移、OpenHands、Runtime Provider、Docker 或远端部署变更。 |
| 2026-09-23 | FR-514 | OpenHands 定向 Ruff、`py_compile`、LLM retry 单元测试、Agent Server session frame 测试；FlowWeave 平台定向 Ruff／`py_compile`／pytest；Web TypeScript typecheck、受影响 ESLint、production build；本地源码归档 fetch/digest 校验；`git diff --check` 与任务状态唯一性 | PASS（本地隔离）：OpenHands retry listener 与最终 `5/5` frame 测试通过，session retry frame 非持久化测试通过；FlowWeave 只转发合法结构化 retry frame，前端按会话 binding 隔离并将终态错误收敛为可展开状态行。使用仓库内固定源码包，避免未推送 commit 的 codeload 404；未运行 Docker、数据库迁移、真实 Runtime、远端部署或 E2E。 |
| 2026-09-25 | FR-515 | Web TypeScript typecheck、受影响文件 ESLint、源码 Vite 上 Agent Workspace 定向 Playwright（1 passed）、`git diff --check` 与任务状态唯一性 | PASS：Activity 列表中的单击预览现在与工作区列表正式打开一致，会立即清除该 binding 既有的未读投影；因此运行中会话不会因历史未读而在当前用户已查看时继续显示蓝点。定向浏览器回归覆盖手动标未读后进入 Activity 并单击预览，断言未读标记消失且已读状态写回。未修改 API、数据库、OpenHands、Runtime Provider、Docker 或远端环境。 |

### FR-527 Admin Runtime 观测与 Agent Workspace 受控恢复 — DONE

依赖：FR-511、FR-510。

目标：Admin 必须将 `FLOW_RUN` 与 `AGENT_WORKSPACE` Runtime 作为同等的受管 Runtime 展示，提供按需的 generation 生命周期、控制面／容器观测可用性、会话影响范围及管理操作审计；`AGENT_WORKSPACE` 必须能够在管理员明确提交原因和确认后，通过既有持久化恢复生命周期替换当前 generation。不得将容器 `ACTIVE`／`READY` 误称为 Conversation 业务健康；不得暴露 Docker restart、删除容器、清空 Workspace 或清除 Conversation 的管理动作。

范围：仅新增只读 Admin Runtime 详情和人工受控 replacement。详情不读取会话正文、容器日志或凭据，也不触发 Runtime 探针、告警、自动熔断或自动 replacement；后续业务探针、告警与自动化故障收敛另立切片。

完成：Admin Runtime 列表将无错误状态明确显示为“未见控制面错误／未执行业务探针”，新增按需详情以显示 Runtime／generation 生命周期、容器观察可用性、会话生命周期汇总和最近受控操作。管理员 replacement 请求现在携带 Runtime 类型和 owner，审计模型可记录 `FLOW_RUN` 或 `AGENT_WORKSPACE`；FlowRun 保留既有 fenced replacement，Agent Workspace 则以 generation 与 row-version 乐观锁校验后进入既有 `RECONNECTING` 和 `PROVISION_AGENT_WORKSPACE_RUNTIME` 持久化恢复任务，绝不直接 Docker restart 或删除持久数据。迁移 `0127_admin_runtime_scope` 将审计表泛化到两类 Runtime。

验收：Admin Web TypeScript typecheck、ESLint 和 production build 通过；Platform/Admin API Ruff format/check、`py_compile`、修改 Runtime 控制入口 Pyright、Alembic head `0127_admin_runtime_scope`、`git diff --check` 通过。新增的 Admin control 定向 pytest 已启动，但所有 4 条用例均在 Testcontainers session fixture 创建 PostgreSQL 前被本机缺失 Docker socket 阻断，未进入断言、未计为通过。未运行数据库迁移，不修改 OpenHands、Runtime Provider、Docker、远端配置或服务器；未实现告警、自动探针、自动熔断或自动 replacement。

### FR-528 Admin Runtime 业务资源关联投影 — DONE

依赖：FR-527。

目标：Admin 的 Runtime 列表与详情必须用平台可读的业务身份关联底层 Runtime，不得只显示 Owner UUID。`FLOW_RUN` Runtime 应显示流程定义、FlowRun 名称／编号、FlowRun 状态，以及存在时的 NodeRun／Attempt；`AGENT_WORKSPACE` Runtime 应显示工作区名称与 scope。技术 UUID 仍作为次级精确定位信息保留。

范围：仅扩展 Admin API 的 Runtime 只读投影和 Admin Web 渲染／筛选；不新增数据库迁移、后台任务页、Runtime 探针、告警、自动熔断、替换策略或远端部署。

完成：Runtime 列表和按需详情通过只读关系查询关联 `flow_runs`、`flow_definitions`、`node_attempts`、`node_runs` 与 `agent_workspaces`。界面以“流程 / FlowRun 名称 #编号”或 Agent Workspace 名称作为主身份，并在辅助行显示节点／Attempt 或 Workspace scope；Runtime 筛选同时支持 Session、Owner UUID、流程、Run、节点和工作区名称。缺失历史关联时明确显示未关联／未命名，避免伪造业务身份。

验收：Admin API Ruff format/check 与 `py_compile`、Admin Web TypeScript typecheck、ESLint、production build、`git diff --check`、Alembic head 和任务状态唯一性通过。未修改 Platform Runtime、OpenHands、数据库 schema、后台任务或远端环境；不运行数据库型测试，因为本切片无新的 ORM 写行为且本机 Testcontainers PostgreSQL 仍缺 Docker socket。

### FR-529 Admin 后台任务诊断页 — DONE

依赖：FR-528。

目标：Admin 必须将 Background Task 的活跃工作与终态执行账本分开，并可按任务类型、状态和平台资源查看任务；`DEAD`／`SUCCEEDED` 不得被误呈现为当前积压。任务需尽可能关联 FlowRun／流程、Node Attempt 或 Agent Workspace，且只显示安全失败分类，不返回 payload、会话正文或原始错误。

范围：新增只读后台任务 API 与独立 Admin 导航页、终态保留预览及任务类型／状态汇总。不得增加删除、直接改状态、全量重试或手动清理功能；不得修改 Worker 的既有终态保留策略。

完成：Admin API 返回当前状态汇总、超过配置保留期的终态候选数量、按任务类型／状态的聚合及最新 500 条任务。任务行关联 FlowRun／流程、节点 Attempt 或 Agent Workspace，并将 `last_error` 仅归一化为大写稳定错误分类。页面分开展示活跃待处理、最终失败账本、最终成功账本和可由既有 Worker 策略回收的终态数量，提供按任务／资源筛选和类型汇总；不显示 payload、原始错误、凭据或会话内容。

验收：Admin API Ruff format/check、`py_compile` 与 Admin Web TypeScript typecheck、ESLint、production build、`git diff --check` 通过。未修改 Platform Worker、数据库 schema、Runtime、OpenHands、远端配置或服务器；不运行数据库型测试，因为本切片只添加 Admin API 的只读 PostgreSQL 投影，且本机 Testcontainers PostgreSQL 仍缺 Docker socket。

### FR-530 Runtime 业务诊断与人工隔离控制 — DONE

依赖：FR-527、FR-528、FR-529。

目标：Admin 必须能对一个 Runtime 按需执行正式 OpenHands Conversation 业务读取诊断，区分容器/控制面存活与 Conversation state、active event window、输入 readiness 的实际可用性；管理员可将有问题的 Runtime 隔离新写入，并在明确的 generation／row-version 栅栏下恢复路由。不得自动替换、自动熔断、读取会话正文或绕过 OpenHands 正式路由。

范围：新增管理员按需诊断与 `ISOLATE_RUNTIME` / `RESUME_RUNTIME` 审计控制；诊断结果仅暴露阶段、耗时、事件计数、readiness 和稳定错误分类。替换仍沿用既有受控 replacement，不修改 Worker 自动策略。

完成：Admin Runtime 详情可对一个最近活跃绑定执行 OpenHands 正式 `conversation_runtime`、active event window 与 input readiness 读取；持久化的观察结果仅包含阶段、耗时、稳定错误码、事件数量、readiness、Runtime availability 与受影响绑定数，不含正文、payload、凭据、URL 或原始异常。没有活跃会话时也会持久化 `NO_ACTIVE_CONVERSATION` 事实。管理员可在稳定 FlowRun Runtime 或 Agent Workspace Runtime 上将新写入隔离为 `MAINTENANCE`，操作含原因、身份、幂等键、generation 与 row-version 栅栏及追加审计；已有 workspace/conversation/persistence 不会被删除或重启。恢复只在当前 generation 对应的 ManagedSandbox 仍为期望和观察双 `RUNNING` 时发生。FlowRun node-attempt Runtime 不提供该人工路由控制，避免越过其独立生命周期；隔离态不允许通过诊断绕过正式 `ACTIVE` 路由。未实现自动告警、自动熔断、自动诊断或自动 replacement。

验收：Platform/Admin API Ruff format/check、`py_compile`、Runtime control router Pyright、Admin Web TypeScript typecheck、ESLint、production build、Alembic head `0129_runtime_business_obs` 与 `git diff --check` 通过。新增的 3 条隔离/恢复/无活跃会话诊断定向测试及既有 4 条控制测试均已启动，但全部在 Testcontainers session fixture 创建 PostgreSQL 前被本机缺失 Docker socket 阻断，未进入断言、未计为通过。未运行远端迁移；不修改 Worker 自动策略、OpenHands、Runtime Provider、Docker 或远端配置。

### FR-531 Runtime Poll 执行舱壁隔离 — DONE

依赖：FR-530。

目标：一个卡住的正式 OpenHands `POLL_RUNTIME` 读取不得占用 FlowRun／Agent Workspace Runtime 的 provision、replace、resume、cancel 等恢复控制任务的 Worker 执行容量或同步数据库连接容量，避免单个 Runtime 的业务读阻塞传播为平台级恢复饥饿。

范围：仅拆分 Worker 内 `POLL_RUNTIME` 的 task lane、线程 executor 与同步数据库连接池；保持任务账本、lease、正式 OpenHands 读取、retry 与人工恢复语义不变。不得自动替换、自动熔断、删除 Runtime／Workspace／Conversation 或修改 OpenHands。

完成：`POLL_RUNTIME` 已从 Runtime control task 集合拆出。默认四并发 Worker 形成互斥的 `runtime-control`、`runtime-poll`、`delivery`、`maintenance` 四条 lane；poll lane 受 `RUNTIME_POLL_WORKER_CONCURRENCY`（默认 1）严格限制，并使用独立 poll executor 与 PostgreSQL synchronous pool。poll 读取仍在调用正式 Runtime 前释放 SQL 事务，但即使底层 OpenHands 读取长期阻塞，也只会占用 poll lane 的一条线程和一条 poll pool 连接，不会耗尽控制任务使用的 ordinary blocking executor/pool。单/双 Worker 并发保留兼容降级分配，不伪造不存在的容量；生产默认四并发启用完整舱壁。

验收：新增 Worker lane 集合互斥、默认 poll/control lane 分离、POLL 任务专属 executor/pool 断言；受影响 Ruff format/check、`py_compile` 与目标 source Pyright 通过，`git diff --check` 通过。定向 pytest 已启动，但本机 Testcontainers PostgreSQL session fixture 在创建用例前因 Docker socket 缺失失败，未进入断言、未计为通过。未运行数据库迁移，不修改远端配置、OpenHands 或自动恢复策略。

### FR-532 Admin 局部失败与请求关联 — DONE

依赖：FR-529、FR-530。

目标：管理中心并行读取总览、告警、Runtime、会话、后台任务和操作审计时，任一只读投影失败不得将已成功的数据折叠为全页不可用；管理员必须能看到失败的具体数据块、稳定错误码、HTTP 状态和请求关联 ID，以便精确取证。

范围：Admin Web 刷新策略和 Admin API 安全错误关联；不改变 Runtime、后台任务、数据库 schema、告警语义或权限边界。

完成：Admin Web 将全量 `Promise.all` 改为 `Promise.allSettled`，保留最近一次或本轮成功的数据块，仅将失败的数据块显示为局部诊断卡；每次请求生成并传递 `X-Request-ID`，失败卡显示资源名称、稳定错误码、HTTP 状态与截短 request ID。Admin API 对响应回传 request ID，并把未处理异常归一化为不含 SQL／堆栈／凭据的 `ADMIN_INTERNAL_ERROR`，服务端日志按 route、request ID 与异常类型关联。认证／授权／数据不可用错误同样返回 request ID。

验收：Admin API Ruff format/check、`py_compile`、Pyright；Admin Web TypeScript typecheck、ESLint、production build 与 `git diff --check` 通过。未运行数据库型测试；不修改 Platform Runtime、OpenHands、schema、远端配置或自动恢复策略。

### FR-533 Runtime 正式读取按 generation 舱壁 — DONE

依赖：FR-531。

目标：同一 Agent Server generation 承载大量 Conversation 时，正式 Runtime state／active event window／input readiness 读取不得同时涌入并耗尽进程级 HTTP client、API blocking reader 或同一 Agent Server 的工作资源；一个 generation 卡住应快速、可分类地拒绝额外读取，而其他 generation 必须保留读取容量。

范围：在 OpenHands adapter 的正式读入口增加按 generation-scoped Runtime URL 的本地、有界、可重入 bulkhead；为正式读超时提供稳定错误码。不得持久化消息／event 内容，不得自动隔离、替换或重启 Runtime，也不改 OpenHands 协议。

完成：`conversation_runtime`、`read_events`、`read_active_events` 与 `input_readiness` 都在同一 generation-scoped bulkhead 中执行。默认每 generation 最多 2 个并发正式读取，等待槽位最多 250ms；配置为 `RUNTIME_READ_PER_RUNTIME_CONCURRENCY` 和 `RUNTIME_READ_SLOT_TIMEOUT_SECONDS`。同一调用链中的嵌套 availability/readiness 检查可重入而不会自锁。超限快速返回 `RUNTIME_READ_PER_RUNTIME_SATURATED`，不会继续占用共享 HTTP/worker 容量；正式读取的底层 HTTP timeout 返回 `RUNTIME_BUSINESS_READ_TIMEOUT`（非正式操作的 timeout 保持既有 `EXECUTOR_UNAVAILABLE` 语义）。指标只增加低基数 bulkhead 饱和计数，不把 Runtime、会话、用户、URL 或事件 ID 当作指标标签。

验收：新增受控并发断言证明同 generation 的第二个读被稳定拒绝、不同 generation 仍可取得自己的读取槽位；新增正式 HTTP read timeout 稳定错误码断言，两个定向 OpenHands pytest 通过（2 passed）。受影响 Ruff format/check、`py_compile`、Alembic head 和 `git diff --check` 通过。OpenHands adapter 的 Pyright 基线既有 6 条动态 JSON/Optional 错误，修改前后数目和位置等价，未引入新增 Pyright 诊断。未运行数据库迁移，不修改自动 replacement、OpenHands 容器或远端配置。

### FR-534 Agent Workspace hydration 超时、取消与降级恢复 — DONE

依赖：FR-533。

目标：Agent Workspace 与 FlowRun 节点会话的首屏宿主读取和会话 hydration 必须有浏览器端有限超时；切换会话必须取消旧 hydration，不能因旧 Runtime／代理请求悬挂而阻塞最后选择的会话；同一 Runtime generation 的正式读取饱和或业务读超时必须投影为统一、可恢复的会话读取合同。Runtime 暂时不可读时，前端只能有界重试，随后保留会话页面并提供显式重试，不能无限 loading 或放大为多条并行 Runtime 读取。

范围：Web request deadline、AgentSessionWorkbench hydration 单飞/取消/局部错误态、两类 hydration 路由的稳定错误归一化，以及定向浏览器回归。不得修改 OpenHands 协议、Runtime 生命周期、自动 replacement、数据库 schema 或远端配置。

完成：默认宿主和 hydration 关键读取在浏览器端均有 15 秒 deadline，调用方 AbortSignal 与 timeout 信号合并；切换 binding 时取消旧 hydration query，并按 workspace/binding 隔离请求，迟到/取消的旧请求不会启动中间会话读取或污染当前选择。Runtime 暂不可读或客户端超时最多后台重试两次，随后展示局部错误和“重新读取会话”入口，不再无限 loading 或扇出三条独立 Runtime 读取；旧 Runtime 的非容量 hydration 失败仍保留原有独立读取兼容回退。Agent Workspace 与 FlowRun node hydration 对 `RUNTIME_READ_PER_RUNTIME_SATURATED`、`RUNTIME_BUSINESS_READ_TIMEOUT` 等正式读临时失败统一投影为 `AGENT_RUNTIME_UNAVAILABLE`（503）。

验收：Web TypeScript typecheck、ESLint 和 production build 通过；定向 Playwright hydration 切换／兼容回退（2 passed）通过，且第一个 hydration 不释放时最后选择的会话仍可渲染。受影响 Python Ruff format/check 和 `py_compile` 通过；新增两类宿主的错误合同 pytest 已启动，但均在全局 Testcontainers PostgreSQL fixture 创建前因本机 Docker socket 缺失失败，未进入断言、未计为通过。完整 Agent session cache Playwright 24 项中 21 项通过；3 项既有非本切片场景（附件按钮严格定位、历史滚动请求计数、侧栏异常图标）稳定失败，未将其记为通过。未修改数据库 schema、OpenHands、Runtime 生命周期或远端配置。

### FR-535 Agent Workspace hydration 响应体 deadline 收口 — DONE

依赖：FR-534。

目标：Agent Workspace／FlowRun node 的关键浏览器请求 deadline 必须覆盖 HTTP 响应头、错误体和成功 JSON 响应体的完整读取生命周期。若代理或 API 在响应体阶段悬挂，当前会话必须在 deadline 后退出首屏 loading，保留页面并提供显式重试；不得将同一条已超时的浏览器 hydration 自动重试而持续占用 loading。

范围：Web request helper 的完整生命周期 timeout、AgentSessionWorkbench 的客户端 hydration timeout 收口及定向浏览器回归。不得修改 OpenHands 协议、Runtime 生命周期、数据库 schema 或远端配置。

完成：`request()` 的 deadline 现在同时覆盖 fetch、HTTP 错误体和成功 JSON 响应体解析；无论 AbortSignal 是否被底层浏览器／代理正确兑现，Race deadline 都返回稳定 `REQUEST_TIMEOUT`。`AgentSessionWorkbench` 另有 12 秒的独立 loading-gate watchdog：超时时取消当前 hydration query、推进请求代次以拒绝迟到回调、解除全页 loading 并展示“读取会话超时，请重试”及显式重试。浏览器侧 timeout 不再自动重试同一悬挂请求；Runtime 明确返回的 `AGENT_RUNTIME_UNAVAILABLE` 仍保持既有有界重试。

验收：Web TypeScript typecheck、ESLint 与 production build 通过。定向 Playwright 3 passed：快速切换不受旧 hydration 阻塞、旧 Runtime hydration 失败仍兼容回退、hydration 永不 settle 时 12 秒内退出 loading gate 且仅有一次 hydration 请求。未修改后端、数据库 schema、OpenHands、Runtime 生命周期或远端配置。

### FR-536 刷新后的会话上下文可信指标恢复 — DONE

依赖：FR-535。

目标：已展示过可信 OpenHands 当前 View Token／事件指标的会话，在浏览器刷新后 Runtime 暂时无法返回指标时，仍必须在同一用户、宿主、工作区和 binding 的当前标签页内保留最后可信值；不得将未知值伪造成零、跨用户／会话复用，或把消息历史持久化为该恢复机制的一部分。

完成：Agent Session 的 sessionStorage 恢复缓存新增独立、身份隔离的 context 指标快照，只接受正式 Runtime 返回的非负 `used_tokens`／`view_event_count`，且键由用户身份、宿主、工作区和 binding 共同限定。重新 hydration 或后续 context 读取缺少任一指标时不会擦除该指标；Runtime 返回新正式数值后立即覆盖。退出登录和身份切换会和既有会话缓存一并清除。

验收：Web TypeScript typecheck、ESLint、production build 与 `git diff --check` 通过；定向 Playwright 已启动，但在本切片新增刷新断言前，于既有“模型服务暂时不可用”断言超时（`product-flow.spec.ts:1045`），未将其伪记为通过。任务状态唯一性通过。未修改 OpenHands、数据库 schema、Runtime 生命周期或远端配置。

### FR-537 Hydration 当前 View 指标准确投影 — DONE

依赖：FR-536。

目标：会话 hydration 不得将 OpenHands 事件读取附带的基础 state context 误认为精确 current-View 指标。无论会话运行中或终态，刷新后的 hydration 都必须读取正式 `/context` 合同并返回 Token、当前 View 事件数及可信标识。

范围：仅修复 Agent Workspace 与 FlowRun 节点会话 hydration 的 context 聚合及定向回归；不修改 OpenHands 协议、数据库 schema、Runtime 生命周期、自动 replacement 或远端配置。

完成：`read_active_events` 继续提供同次原生 state 的模型、窗口、累计用量和 readiness 投影，但 hydration 不再把这份基础 context 误认为精确 current-View 用量。Agent Workspace 与 FlowRun 节点会话均补读正式 `conversation_context()`，只合并其 `used_tokens`、`view_event_count` 与 `usage_current` 字段，因而终态会话刷新也会返回 OpenHands `/context` 的正式 Token／事件指标。

验收：两条无数据库直接 hydration 回归通过（2 passed），覆盖基础 batch context 的未知指标被正式 current-View Token／事件数覆盖；受影响 Python `py_compile`、Ruff format/check，以及 Web TypeScript typecheck、ESLint、production build 通过；`git diff --check` 与任务状态唯一性通过。标准 pytest 命令已启动，但全局 PostgreSQL Testcontainers fixture 因本机 Docker daemon 缺失而在断言前失败，未伪记为通过。未修改 OpenHands、数据库 schema、Runtime 生命周期或远端配置。

### FR-538 AgentErrorEvent 终态与历史渲染 — DONE

依赖：FR-537。

目标：当 OpenHands 正式事件窗口以 `AgentErrorEvent` 收尾时，Agent Workspace 与 FlowRun 节点会话必须保留可读历史，并将该正式终态的具体错误呈现给授权用户；不得把用户暂停导致的中断伪装为失败，也不得在后续已有正式回复时保留已恢复的旧错误。

范围：仅调整 Web 会话事件渲染与其 Agent Workspace 浏览器回归；不修改 OpenHands 事件、会话存储、hydration API、Runtime 生命周期、数据库 schema 或远端配置。

完成：非暂停的正式 `ERROR`（含 `AgentErrorEvent`）进入会话错误投影；同一 turn 一旦已有正式 Agent 回复或仍处于当前运行态，既有恢复抑制逻辑继续隐藏该错误。没有回复的终态错误以失败卡展示稳定分类与原始正式错误内容。历史页继续由既有 `history_cursor` 分页恢复，回归同时覆盖终态 Agent 错误详情与更早用户消息。

验收：Agent Workspace 定向 Playwright、Web TypeScript typecheck、受影响 ESLint、`git diff --check` 与任务状态唯一性通过。未修改 OpenHands、数据库 schema、Runtime 生命周期或远端配置。

### FR-539 会话搜索范围与 hydration 隔离 — DONE

依赖：FR-533、FR-534。

目标：Agent Workspace 会话全文搜索可由用户多选根工作区和指定工作目录；后台原生 EventLog 扫描及命中内容读取不得占用 hydration 的正式读取舱壁，且在 hydration 活跃时必须让出后续搜索页。

范围：搜索请求/结果的持久范围、Agent Workspace 搜索对话框、OpenHands adapter 的低优先级搜索通道及相应配置。不得复制消息正文、修改 OpenHands 协议、Runtime 生命周期或自动恢复策略。

完成：搜索范围以 `work_directory_ids` 和 `include_root` 固化；`null` 保持既有“全部工作区”语义，显式范围验证目录归属并拒绝空范围。搜索仅扫描根会话与所选目录的冻结版本，且同一 Agent Workspace 同时只允许一个 pending/running 搜索。Web 搜索对话框提供“全部工作区”与根工作区、多个目录的复选范围。OpenHands adapter 为搜索单设 generation-scoped 低优先级舱壁，默认单并发、0.1 秒取槽预算、2 秒单页预算；每页和命中详情读取都会在正式 hydration 读取活跃时让出，不进入正式读取舱壁。

验收：OpenHands 搜索分页短超时与正式读取优先的定向 pytest（2 passed）；受影响 Python Ruff、`py_compile`、Alembic 单一 head、Web TypeScript typecheck、ESLint、production build 与 `git diff --check` 通过。新增数据库型范围/并发测试已启动，但全局 Testcontainers PostgreSQL fixture 在测试断言前因本机 Docker daemon 不可用失败，未计为通过。未运行数据库迁移，不修改远端配置、OpenHands Runtime 或自动恢复策略。

### 并发稳定性待办（2026-09-28）

本轮以已提交 FR-539 为基线，逐项处理会话加载、Runtime 故障传播和平台资源争抢。此前审计将 `RUNTIME_READ_PER_RUNTIME_CONCURRENCY=2` 误解释为全平台统一上限；实际舱壁在每个 API 进程内、按 Runtime generation URL 分配。不得把直接升到 16 当作无条件修复；容量调整须结合单 generation 并发、排队时间、Runtime CPU／内存和错误率取证。

| 切片 | 状态 | 依赖 | 交付边界 |
| --- | --- | --- | --- |
| FR-540 | DONE | FR-539 | FlowRun 节点会话 interrupt 从 ASGI `run_sync` 转入预留控制 executor 和数据库池。 |
| FR-541 | DONE | FR-540 | Agent Workspace 会话创建、详情、发送、附件、模型、Fork、重写、认证与恢复等同步 Runtime 调用移出 API event loop；默认写入最多占普通读取池的一半槽位，中断／恢复使用独立控制舱壁。 |
| FR-541A | DONE | FR-541 | FlowRun 节点会话的恢复、模型、Fork、重写、附件等同步 Runtime 调用移出 API event loop，沿用同一写入容量保护。 |
| FR-541B | DONE | FR-541A | Agent Workspace 文件／Git 与涉及文件校验、级联删除的工作目录入口从 `run_sync` 移至低优先级有界执行通道。 |
| FR-541C | DONE | FR-541B | FlowRun 节点会话的文件／Git、候选输出与涉及文件校验、级联删除的工作目录入口从 `run_sync` 移至低优先级有界执行通道。 |
| FR-541D | DONE | FR-541C | 两类宿主的终端 I/O 使用独立有界 stream/control executor 与会话槽位；WebSocket Runtime stream 已异步消费，剩余兼容入口核对后均为纯数据库事务或已有隔离调用。 |
| FR-542 | DONE | FR-541D | 首屏正式事件和 readiness 与精确 Context 指标解耦；批次状态先行呈现，正式 Context 按同 binding 后台刷新并保留可信指标。 |
| FR-543 | DONE | FR-542 | 固定 OpenHands baseline 将正式交互、搜索/统计和租约续期隔离到有界 executor；新的 source commit、归档与 provenance 已冻结。 |
| FR-544 | DONE | FR-543 | 空闲回收只在短全局生命周期段内摘除会话；单会话 close 在锁外执行，同时保留该会话锁、lease 与持久事件身份。 |
| FR-545A | DONE | FR-544 | 为低优先级原生消息搜索和 Workspace 聚合扫描增加分页、单会话命中、会话数与总命中硬预算；预算耗尽明确失败，不伪造完整结果。 |
| FR-545B1 | DONE | FR-545A | 搜索状态仅在终态按 cursor 分页投影并验证当前页 native hit；运行中轮询仅读取数据库元数据。 |
| FR-545B2 | DONE | FR-545B1 | 状态轮询改为一次正式批量活动投影；不再按运行会话读取 active events，并以原生正式事件活动时间识别可能卡住。 |
| FR-546 | DONE | FR-545B2 | 标题、搜索、依赖构建和插件解析使用独立辅助 executor/数据库池与 worker lane，流程推进和恢复保留容量。 |
| FR-547 | DONE | FR-546 | FlowRun provisioning 在外部 Provider 调用前释放 Worker 事务；heartbeat 有界且无池；按实际 claim 谓词新增部分队列索引。 |
| FR-548 | DONE | FR-547 | Admin 读/诊断进入独立受限 executor/数据库池；Runtime Provider 控制、构建、观测隔离，并合并重复 Docker 采样。 |
| FR-549 | DONE | FR-548 | Web 历史预取设置单轮/总页预算并可取消；Context 失效按会话合并冷却，明确取消不等于后端执行已释放。 |
| FR-550 | DONE | FR-549 | 保持每 generation 正式读舱壁默认容量并发布低基数压力指标；验证同 Runtime、跨 Runtime 与控制 executor 的故障隔离。 |

FR-540 完成：节点 interrupt 原先在 `AsyncSession.run_sync()` 内同步请求 OpenHands，会占用 ASGI 事件循环及普通 async 数据库连接。路由现在与 Agent Workspace interrupt 一样使用 `run_blocking_control()`；控制线程自行取得独立同步 Session，并在实际外部调用结束后释放预留槽。FlowRun／Attempt／binding 校验与原服务事务结果不变。

验收：目标 Python 文件 AST 解析、`git diff --check`、任务状态唯一性和 staged diff 复核通过。按本轮请求未运行数据库、Runtime、构建或 E2E 测试；此切片不改数据库 schema、OpenHands 或远端环境。下一可执行切片为 FR-541。

FR-541 完成：Agent Workspace 会话写入口的同步 OpenHands HTTP／文件调用改由独立同步 Session 的有界执行线程承载，包括首次创建、运行中消息、静止消息 fallback、附件、模型切换、Fork、重写、动态能力与凭据同步、删除和手动改名；会话详情的原生事件读取与 MCP 探针也移出 ASGI event loop。正式恢复使用预留控制 lane。普通写入增加单独准入槽，默认最多占普通 blocking executor／数据库池的一半（池容量为 1 时无法预留读取槽），槽位在后台线程真正结束后释放；浏览器取消不能提前放开已在执行的写入。未增加 PostgreSQL 连接预算，也不占用历史分页或恢复控制容量。原服务内部的事务跨外部调用仍需在 FR-547 拆分。

验收：受影响 Python AST 解析、`git diff --check`、唯一 `CURRENT` 状态及 staged diff 复核通过。按本轮要求未运行数据库、Runtime、完整构建或 E2E；不修改 schema、OpenHands 或远端环境。下一切片为 FR-541A。

FR-541A 完成：本切片覆盖的 FlowRun 节点会话同步 OpenHands 及文件调用已从 API event loop 移至有界执行线程。创建／bootstrap、能力与认证同步、确认、模型切换、消息投递、重写、Fork、附件和删除走 FR-541 的写入准入；会话详情和 MCP 探针走有界读取通道。节点宿主与 Runtime 状态查询可能触发 Attempt Runtime 预置，也使用写入准入，避免占满会话读取槽位。恢复与停止走预留控制通道；附件内容在进入同步执行线程前完成异步读取。纯数据库入口和跨 Runtime 调用的事务边界保持现状，文件／Git 与其他兼容入口留待 FR-541B、事务边界留待 FR-547 核对。

验收：受影响 Python AST 解析、Ruff format、`git diff --check`、唯一 `CURRENT` 状态及 staged diff 复核通过。按本轮要求未运行数据库、Runtime、完整构建或 E2E；不修改 schema、OpenHands 或远端环境。下一切片为 FR-541B。

FR-541C 完成：FlowRun 节点会话的工作区详情／目录、文件预览和下载、Git 仓库发现／历史／diff／同步、文件创建／删除及候选输出读取已从 `AsyncSession.run_sync()` 移至低优先级有界线程。工作目录创建需要同步文件路径校验，删除会级联执行正式 Runtime 会话删除，也进入同一通道。该通道与历史分页复用原有小型 executor 和同步数据库池；默认最多一个后台操作，不新增 PostgreSQL 连接预算。纯数据库工作目录列表虽保留宿主权限校验，仍随同一组入口置入通道以避免未来实现增加文件系统工作时重新占用 hydration 容量。

验收：受影响 Python AST 解析、路由通道映射断言、Ruff format/check、`git diff --check`、唯一 `CURRENT` 状态及 staged diff 复核通过。按本轮要求未运行数据库、Runtime、完整构建或 E2E；不修改 schema、OpenHands 或远端环境。下一切片为 FR-541D。

FR-541D 完成：两类 Agent 宿主的 Runtime 事件 WebSocket 已直接消费异步 Runtime stream；终端打开、读取、写入、resize、关闭与 pane 清理不再占用 asyncio 默认线程池。新增按 API／worker 进程独立的 terminal stream/control executor 与有界 WebSocket 槽位（默认四个），使一个阻塞 PTY／远程终端读取最多耗尽终端自身容量，不会挤占会话 hydration、Runtime mutation／control、文件／Git 或默认 Python 后台工作。终端关闭路径保持先关闭资源再释放槽位；迟到线程异常被回收。剩余 `run_sync` 入口逐项核对为纯数据库读取／投影、原生压缩任务持久化或消息 prepare/finalize，不包含同步 Runtime／文件／Git I/O；跨 Runtime 的事务边界留待 FR-547。

验收：受影响 Python AST 解析、Ruff format/check、`git diff --check`、唯一 `CURRENT` 状态及 staged diff 复核通过。按本轮要求未运行数据库、Runtime、完整构建或 E2E；不修改 schema、OpenHands 或远端环境。下一切片为 FR-542。

FR-542 完成：两类宿主的 hydration 仅读取 OpenHands 最新正式事件窗口及同批 readiness／轻量状态，不再串行调用正式 `/context` 来统计精确 current-View token 或事件指标。浏览器收到 hydration 后立即呈现事件和 readiness；Context query 将批次状态视为立即过期的占位，随后按同一 user／host／workspace／binding 后台读取正式 `/context`。现有 per-binding 可信指标快照与合并逻辑保留已知 token／事件数，首次未知显示待更新，不跨 binding 复用。终态与运行中会话都在首屏后进行一次单飞 Context 回填，避免终态指标永久未知或 hydration 延迟。

验收：受影响 Python AST 解析、Hydration 不调用 `conversation_context` 的静态断言、Ruff check、`git diff --check`、唯一 `CURRENT` 状态及 staged diff 复核通过。按本轮要求未运行数据库、Runtime、完整构建或 E2E；不修改 schema、OpenHands 或远端环境。下一切片为 FR-543。

FR-543 完成：固定 OpenHands `baseline` 新增 commit `6334a2b34afd66d29d8d53099e5f13248dcb46d9`。ConversationService 现在拥有并向每个生产 EventService 注入四条有界 executor lane：既有同步 run、正式交互、低优先级搜索／统计／目录扫描、以及单线程 lease 文件 I/O。EventService 与 ConversationService 的生产路径不再调用 loop 默认 executor：正式 send／pause／确认／插件／模型／关闭走交互 lane，事件搜索、计数、精确 current-View Context、自动标题和目录状态扫描走后台 lane，lease claim／renew／release 走独立 lease lane。单个耗时搜索或统计不再消耗 Agent 控制／交互或 lease 容量。新的不可变源码归档为 `infra/openhands/vendor/openhands-source-6334a2b34afd66d29d8d53099e5f13248dcb46d9.tar.gz`，SHA-256 `0670dd513e481ab982c5a577ec0362fed442b7988ea13a4d05ffc17c8a5f2f98`；source lock、provenance、Docker build identity、contract 预期和平台 Runtime 身份已原子切换。

验收：baseline 受影响 Python `py_compile`、Ruff format/check、默认 executor 调用与 executor 注入的 AST 断言、`git diff --check`；归档 SHA-256 与 source lock/provenance 一致性、临时本地 URL 的 `fetch_source.py` 四包安全解包验证、FlowWeave 受影响 Python 语法/Ruff check 通过。按本轮要求未运行数据库、镜像构建、Runtime、完整构建或 E2E；不修改 schema 或远端环境。下一切片为 FR-544。

FR-544 完成：固定 OpenHands `baseline` 新增 commit `0c00fba533425a55b36abeb56818d22260b6ce63`。空闲回收在短暂 exclusive lifecycle 段内仅筛选并从 live registry 原子摘除候选，同时取得各候选自己的 conversation lock；实际 `EventService.close()`／lease 释放与 Runtime drain 在全局 gate 之外执行。相同会话的重载继续等待其自身锁，避免旧 Runtime 尚未关闭时与新 Runtime／lease 并存；其他会话的加载、关闭和控制不再因单个卡住的 close 被全局阻塞。回收前仍把最新 stored metadata、凭据绑定和持久事件身份保留在 catalog，close 返回后才释放会话锁。新增并发回归模拟一个 close 挂起，并证明另一个 conversation 仍能进入生命周期。新的不可变源码归档为 `infra/openhands/vendor/openhands-source-0c00fba533425a55b36abeb56818d22260b6ce63.tar.gz`，SHA-256 `8d8ede85dcf5b5a8eb7fe4daa68d416ac6c06eabe705cb03c7b91a62591b627f`；source lock、provenance、Docker build identity、contract 预期和平台 Runtime 身份已同步切换。

验收：baseline 受影响 Python `py_compile`、Ruff format/check、定向 idle eviction 并发 pytest（1 passed）、`git diff --check`；归档 SHA-256 与 source lock/provenance 一致性、临时本地 URL 的 `fetch_source.py` 四包安全解包验证、FlowWeave 受影响 Python 语法/Ruff check 通过。按本轮要求未运行数据库、镜像构建、Runtime、完整构建或 E2E；不修改 schema 或远端环境。下一切片为 FR-545。

FR-545A 完成：低优先级原生 EventLog 搜索新增四层硬预算：每 conversation 最多 8 个 native search page、100 个 native match；每 Agent Workspace 搜索最多检查 100 个授权 conversation binding、收集 200 个总 hit。每页仍在正式 hydration 读取活跃时让出，单页沿用 2 秒 timeout；预算超出以稳定 `RUNTIME_BACKGROUND_SEARCH_BUDGET_EXHAUSTED` 或 `AGENT_CONVERSATION_SEARCH_BUDGET_EXHAUSTED` 失败，不持久化部分 hit 或把截断扫描伪装为完整成功。Worker 保持先提交 RUNNING 状态并在扫描期间不保留 SQL row lock／事务。

验收：OpenHands adapter 分页与匹配预算定向 pytest（2 passed）、受影响 Python `py_compile`、Ruff format/check、`git diff --check`、唯一 `CURRENT` 状态及 staged diff 复核通过。按本轮要求未运行数据库、Runtime、完整构建或 E2E；不修改 schema、OpenHands 或远端环境。下一切片为 FR-545B。

FR-545B1 完成：Agent Workspace 搜索状态接口新增稳定 keyset `cursor`／`limit` 分页，默认每页最多 20、最大 50 个 durable hit。Worker 仍仅持久化正式 binding/event identity；运行中浏览器每秒轮询只读取搜索元数据，不逐个调用 Runtime 读取 hit。任务终态后才在当前页对正式 native event 重新授权和投影，页面提供显式“加载更多结果”；下一页由用户动作触发，避免一次 status 刷新耗尽低优先级 history/search lane。

验收：搜索结果 cursor／状态条件／路由分页参数和浏览器加载更多的静态契约、OpenHands adapter 搜索预算 pytest（3 passed）、受影响 Python `py_compile`、Ruff format/check、`git diff --check`、唯一 `CURRENT` 状态及 staged diff 复核通过。Web TypeScript typecheck 未运行：`apps/web` 未安装依赖，`tsc` 不在 PATH；未安装依赖。按本轮要求未运行数据库、Runtime、完整构建或 E2E；不修改 schema、OpenHands 或远端环境。下一切片为 FR-545B2。

FR-545B2 完成：OpenHands baseline 新增只读 `/api/conversations/activity` 目录页，仅投影 native conversation ID、正式 execution status 与由正式非状态事件维护的 `updated_at`；该路径不加载 EventLog、不获取 live Conversation FIFO state lock。FlowWeave Runtime adapter 用有界分页一次读取该目录，统一规范化 UUID，并将 Agent Workspace 与 FlowRun 节点会话活动轮询改为只消费该 snapshot。`possibly_stuck` 依据该 native formal-event activity timestamp 的既有 60 秒阈值判断；`error`/`stuck` 仍写入 SYSTEM unread。活动轮询不再对每个 running binding 调用 `read_active_events()`。新 baseline `3517f8e597d3d75a8da68a43ba7b0cc50257167d` 与归档 SHA-256 `1aa308d7b895de329848336916d50a79a770a8e43e6dc77f82a04eea38c628bc` 已冻结至 source lock、provenance、Dockerfile、契约探针和平台域常量。

验收：OpenHands 新活动目录 service/router 定向 pytest 各 1 passed；受影响 OpenHands 与 FlowWeave Python 文件通过 `py_compile`、Ruff check/format 和 `git diff --check`；源码归档以本地 file URL 通过 `fetch_source.py` digest 与四包结构验证。平台定向 pytest 在收集阶段因本机缺少 `psycopg` 被阻断，未安装依赖；完整 `contract_check.py` 在本地可运行至镜像安装 provenance 断言，但本地 venv 不具备 Runtime 镜像的 `/opt/openhands-source` direct URL metadata，未将其记为镜像契约通过。下一可执行切片为 FR-546。

FR-546 完成：将 `GENERATE_AGENT_CONVERSATION_TITLE`、`SEARCH_AGENT_CONVERSATIONS`、`BUILD_CAPABILITY_DEPENDENCIES` 与 `RESOLVE_PLUGIN_SOURCE` 从流程 delivery task 集合拆入 auxiliary task 集合。Worker 进程为该集合独立分配默认一个线程的 executor、受同一容量约束的 slot 和独立 SQLAlchemy 同步连接池；API 进程不分配该额外数据库预算。worker 并发达到四个槽位时，Runtime control、Runtime poll、流程 delivery 和 auxiliary/maintenance 各保留一个 lane；更高并发下 auxiliary 仍保持独立，避免模型标题、native 搜索、package registry 或 Docker dependency builder 阻塞推进／恢复任务。两槽、三槽部署保留既有兼容分区但仍覆盖全部 task 类型。

验收：受影响 Python `py_compile`、Ruff check/format、`git diff --check` 和不依赖数据库的 worker lane 静态契约通过，契约覆盖所有 handler 的唯一 lane 归属、默认四槽 delivery 与 auxiliary 的互斥及 auxiliary executor/SQL pool 路由。`tests/test_worker_lanes.py` 已尝试运行，但全局 Testcontainers PostgreSQL fixture 因本机 Docker socket 不可用在收集前失败，未将其记为通过；未运行数据库、Runtime、镜像或 E2E 验证。下一可执行切片为 FR-547。

FR-547 完成：FlowRun Runtime provisioning 在生成冻结 Environment/Runtime identity 后、进入 Docker/Provider 控制路径前调用 Worker transaction release；Provider 自身继续使用既有独立控制事务，外部 provisioning 不再占用 delivery handler 的同步数据库连接。Lease heartbeat 不再为每个运行 task 构造包含 async、blocking、history、poll、control 等多个 pool 的完整 `Database` 容器；改为 `NullPool` 的单次独立连接，且 Worker 注入全局有界 heartbeat semaphore（默认 2），只限制一行 lease renewal，不限制实际 Runtime I/O。任务 `claim()` 的实际谓词与排序为 `state IN (PENDING, RETRY) AND available_at <= now ORDER BY available_at, created_at`；据此新增 `ix_background_tasks_claim_ready` 部分索引，仅包含可领取状态且键顺序完全匹配，不对其他假设查询增索引。

验收：受影响 Python `py_compile`、Ruff check/format、`git diff --check`、迁移唯一 head `0131_background_task_claim_index` 与不依赖数据库的 FR-547 静态契约通过；后者验证 provisioning 事务释放先于 Provider 调用、heartbeat 使用 `NullPool` 与共享 slot、索引 DDL 与实际 `claim()` 谓词/排序一致。未运行迁移实跑、数据库、Runtime、镜像或 E2E 验证。下一可执行切片为 FR-548。

FR-548 完成：API Container 增加 admin 专用单线程 executor、slot 和同步数据库池；`/internal/admin-control` 的 Runtime 控制、正式诊断和 alert lifecycle 均从普通 async request UoW 改走 `run_blocking_admin`，不再与会话 hydration、历史分页或 Worker auxiliary pool 争抢。Runtime Provider 新增 control（2）、build（1）、observe（2）三个显式 executor；Sandbox ensure/delete/drain、环境清理、网络恢复走 control，image/dependency/gate/plugin build 走 build，inspect/usage/list、Runtime ownership 验证和 Admin snapshot 走 observe，默认 asyncio executor 只保留终端专用工作及 shutdown。Admin snapshot 以规范化 Docker ID 过滤 Compose 列表中已由 managed runtime 投影覆盖的容器，避免同一 Agent Runtime 重复 `stats`/`inspect` 采样。

验收：受影响 Python `py_compile`、Ruff check/format、`git diff --check`、迁移唯一 head `0131_background_task_claim_index` 和不依赖数据库的 FR-548 静态契约通过；契约覆盖 Admin route 的专用 lane、Provider control/build/observe 分区、Admin snapshot 观测 lane及重复采样过滤。未运行数据库、Runtime、镜像或 E2E 验证。下一可执行切片为 FR-549。

FR-549 完成：`AgentSessionWorkbench` 的后台 native history prefetch 改为每轮最多 2 页、同一 binding/history root cursor 总计最多 8 页，保留首屏 latest window 优先；后续轮次以短延迟继续而不形成单次无界 EventLog 扫描。history 请求通过 gateway/client 传递 `AbortSignal`；切换 binding、宿主卸载或 scope 变化时 abort 浏览器 fetch，并在捕获 abort 后不写失败状态或展示错误。该 abort 只停止浏览器等待／结果合并，不宣称已终止后端已开始的 Runtime 历史读取，后端 lane 仍按真实执行结束释放容量。事件对账不再每次立即 invalidate `/context`；按 workspace/binding 合并 Context refresh，最小间隔 15 秒，且切换／卸载会取消过期 timer。

验收：API client/gateway JavaScript syntax、`git diff --check` 和不依赖前端依赖的 FR-549 源码契约通过，覆盖 history 单轮/总预算、AbortSignal 透传、abort 正常收口、Context refresh 合并/冷却及过期 timer 清理。`npm run typecheck` 与 `npm run lint` 均尝试执行，但 `tsc`、`eslint` 不在 PATH（Web dependencies 未安装）；未安装依赖，未运行 Runtime、镜像或 E2E 验证。下一可执行切片为 FR-550。

FR-550 完成：正式 Runtime read bulkhead 继续按每 API/Worker 进程、每 Runtime generation URL 分配，默认容量保持 2，未将其在缺乏 Runtime CPU／内存、排队延迟和 saturation 数据时任意放大。新增不带 Runtime、会话、用户等高基数 label 的聚合 gauges：活跃正式 read 数、已创建 generation 总容量与 generation 数；原有 saturation counter 保留，用于以实际压力校准配置。并发回归覆盖同一 generation 中会话 A/B 占满 2 个槽后第三个会话被稳定拒绝、另一 generation 不受影响；另有独立 executor 回归证明阻塞 formal read 不阻塞 Runtime control。

验收：OpenHands formal-read 定向 pytest `2 passed`；受影响 Python `py_compile`、Ruff check/format、`git diff --check`、迁移唯一 head `0131_background_task_claim_index` 和 bulkhead 指标静态契约通过。按本轮约束未运行数据库、Runtime、镜像、完整构建或 E2E 验证；全部 FR-540–FR-550 并发稳定性切片已完成。

FR-541B 完成：Agent Workspace 的文件树、文件预览、Git 仓库发现／历史／diff／同步和文件创建／删除已从 `AsyncSession.run_sync()` 移至低优先级有界线程。工作目录创建／修改需要同步文件路径校验，删除会级联执行正式 Runtime 会话删除，也进入同一通道。该通道与历史分页复用原有小型 executor 和同步数据库池；默认最多一个后台操作，不新增 PostgreSQL 连接预算，繁重文件／Git 操作不再占用 ASGI event loop 或交互读取／写入／恢复容量。纯数据库工作目录列表和详情仍留在原入口。

验收：受影响 Python AST 解析、Ruff format/check、`git diff --check`、唯一 `CURRENT` 状态和 staged diff 复核通过。按本轮要求未运行数据库、Runtime、完整构建或 E2E；不修改 schema、OpenHands 或远端环境。下一切片为 FR-541C。

### FR-551 搜索软预算与最新结果优先 — DONE

依赖：FR-545A、FR-545B1、FR-539。

目标：会话搜索达到低优先级安全预算时，不能因保护 hydration 而丢弃已找到的结果并显示“搜索失败”；应在不扩大 Runtime 搜索并发、取槽或单页超时的前提下，返回可获得的最新结果并明确标注未完整扫描。

完成：原生搜索返回有界 `RuntimeMessageSearchResult`，达到每会话页数或命中预算时保留当前按 OpenHands `TIMESTAMP_DESC` 顺序已找到的事件并标记截断，不再抛出预算失败。Workspace 聚合继续最多扫描 100 个最新会话、每会话最多 8 页／100 命中，保留跨会话最新的 200 个命中；达到任一预算后完成搜索、持久化 `is_partial`／摘要及正式事件时间，并以事件时间倒序分页。搜索对话框显示“已返回最近结果”及较早记录未扫描的说明。低优先级单 Runtime 并发 `1`、取槽 `0.1` 秒、单页 `2` 秒与 hydration 活跃时让出机制均未放宽；相应预算已写入环境示例、Compose 与环境参考。

验收：OpenHands 搜索分页、页预算部分完成、命中预算部分完成、终页边界和 hydration 优先定向 pytest `5 passed`；受影响 Python `py_compile`、Ruff format/check、Alembic 唯一 head `0135_agent_search_partial`、Web TypeScript typecheck、production build 与 `git diff --check` 通过。Agent Workspace 数据库型范围／部分结果回归已启动，但 Testcontainers 在断言前因本机 Docker daemon/socket 不可用失败，未记为通过。全量 Web lint 仍被既有 `agent-session-gateway.ts` 未使用 `_signal` 错误及本组件既有 Hook 依赖 warning 阻断；本组件精确 lint 仅报告该既有 warning。未运行迁移实跑、Runtime、远端或部署。

### FR-552 会话搜索完整原生历史 — DONE

依赖：FR-551。

目标：用户选择的工作区范围内，即使历史很长，搜索也必须继续直到 OpenHands 原生分页结束；允许搜索慢，但不得因为会话数、页数或命中数上限而遗漏结果或以“安全上限”失败。

完成：移除会话搜索的每会话页数／命中数及工作区会话数／总命中数上限。搜索按最近更新会话开始，对每个授权会话以 OpenHands `TIMESTAMP_DESC` 完整翻页直至无 continuation，并持久化全部命中后按正式事件时间倒序分页展示。Worker 的独立任务 heartbeat 保持长搜索租约有效。资源保护不变：每 Runtime 仍只有一个低优先级搜索、每页最多 2 秒且在 hydration 活跃时在下一页前让出；搜索可变慢但不再因数量截断。保留已有部分结果 schema 字段仅用于历史兼容，新搜索总是完整完成。

验收：OpenHands 定向 pytest `5 passed`，其中覆盖超过旧上限的 `9` 页及 `101` 个命中均完整返回；Python `py_compile`、Ruff check、Alembic 唯一 head `0135_agent_search_partial`、Web TypeScript typecheck、production build 与 `git diff --check` 通过。未运行数据库型测试：本机 Docker daemon/socket 不可用，Testcontainers 无法初始化；未运行远端前的迁移实跑或 Runtime E2E。

### FR-553 搜索慢页容忍与工作区卡片选择 — DONE

依赖：FR-552。

目标：完整会话搜索不能再因原生 EventLog 单页超过旧的 2 秒预算而立即失败；允许慢搜索，但单次排队或单页等待最多 5 分钟。同时将范围选择改为清晰的工作区区块，默认全选并支持全部选择、全部取消与单独切换。

完成：搜索 HTTP 请求使用独立的后台连接池（不占用 hydration 的正式连接池），后台池最多 4 个连接，连接／读／写／池等待均为 300 秒。每 Runtime 的搜索 bulkhead 继续为默认单并发，但不再在 0.1 秒即拒绝，而是最多排队 300 秒；每个原生搜索页和命中详情读取也最多等待 300 秒。搜索仍会在 hydration 正式读取活跃时在下一页前让出，且不设会话数、页数或命中数限制。范围对话框改为根工作区及各子工作区的独立可点击卡片，打开时默认全选；“全部选择”“全部取消”与单卡切换均明确可见，提交全选时保留既有全部工作区 API 语义。

验收：OpenHands 定向 pytest `6 passed`，覆盖独立后台连接池、300 秒预算、完整多页／多命中搜索与 hydration 优先；受影响 Python Ruff、`py_compile`、Alembic 唯一 head `0135_agent_search_partial`、Web TypeScript typecheck、production build、`git diff --check` 通过。未运行数据库型测试：本机 Docker daemon/socket 不可用，Testcontainers 无法初始化；未运行远端前的 Runtime E2E。

### FR-553 手动上下文压缩运行时失败分类与诊断 — DONE

依赖：FR-84、FR-538。

目标：手动压缩不能将 Runtime HTTP、超时、连接或响应协议失败统一伪装为 OpenHands `NoCondensationAvailableException`；浏览器只显示安全、可行动的失败类别，日志与任务账本可关联诊断，且不记录上游响应、请求正文、地址、模型凭据或 Secret。

完成：手动压缩将 Runtime 的限流、5xx 暂不可用、认证、确定拒绝、无效响应、超时结果未知、连接中断结果未知、其他不可用和未知异常映射到固定 `CONDENSATION_*` 任务错误码。Agent Workspace 与 Flow node 的活动投影仅从这些错误码导出 `failure_reason`，不传递原始 `last_error`。页面优先显示该安全分类，即使 OpenHands 同时持久化一个故意泛化的压缩 `ERROR` 事件。压缩请求开始、被 Runtime 接受及失败都记录绑定级结构化诊断，错误只含稳定错误码。超时与连接中断保持“结果未知”，不自动重试，避免重复请求已被上游接受的压缩；用户先刷新正式事件再决定是否重试。

验收：受影响 Python Ruff format/check、`py_compile`、安全分类 smoke `4` 例、Web TypeScript typecheck、production build 和 `git diff --check` 通过。定向 pytest 已启动，但本机 Docker daemon/socket 不可用，Testcontainers 全局 fixture 在测试断言前失败，未记为通过；未运行数据库、Runtime、远端或部署。

### FR-554 发布范围隔离与 Agent Workspace 启动恢复保护 — DONE

依赖：FR-550。

目标：普通 Platform 发布不得因共享控制面镜像而重建 Runtime Provider、干扰正在运行的 Agent Workspace／FlowRun Runtime；Worker 在启动恢复时不得只因控制面刚重启、持久观测短暂滞后就把仍可能存活的 Agent Workspace writer 再次送入 `ensure_running`。真正的物理丢失仍必须由既有 Sandbox reconciliation 发现后恢复。

完成：远端预检将普通 `platform` 范围收窄为 `migration`、`api`、`stream-api` 与 `worker`，明确排除 `runtime-provider`；只有 `runtime` 范围才验证并重建 Provider，适用于 Provider／Docker Provider／Runtime 协议／固定 OpenHands Runtime 变更。部署说明同步要求普通 Platform 发布保留 Provider，且 runtime 发布需先确认活跃会话的中断影响。Agent Workspace 的终态 provision task 恢复新增 active-writer 保护：当 Runtime 仍是 `ACTIVE`，当前 generation 仍有 `RUNNING` 意图和已登记的物理 resource ID 时，不因短暂的非 RUNNING 观测重新打开任务；Sandbox reconciliation 先确认物理丢失，只有实际非活动 Runtime 才进入既有 recovery／replacement 路径。

验收：受影响 Python Ruff format/check、`py_compile`、Bash `-n`、`git diff --check`、Alembic 唯一 head `0135_agent_search_partial`、及本地受保护远端配置下 `platform`／`runtime` 两种只读预检均通过。新增 Agent Workspace 数据库回归已启动，但 Testcontainers PostgreSQL fixture 在断言前因本机 Docker daemon/socket 不可用失败，未记为通过；未运行迁移实跑、Runtime、镜像构建或远端部署。


### FR-555A Runtime 高频交互与后台执行隔离 — DONE

依赖：FR-543、FR-544、FR-550、FR-554（均 DONE）。

完成：OpenHands baseline 将高频单会话详情、按 ID 读取事件及无过滤的有界事件窗口迁入独立 read executor（2 线程）；发送和普通状态推进保留 interactive executor（max_concurrent_runs）；暂停、拒绝待确认动作及暂停／中断后的正式状态发布进入 control executor（2 线程）。插件加载、换模、凭据更新、压缩、fork 和关闭等同步生命周期调用迁入 lifecycle executor（2 线程）；带过滤条件的搜索、Context 统计、目录扫描、标题等继续使用 background executor（最多 2 线程）。Agent run 与 lease 续期仍各自独立。所有池由 ConversationService 创建和关闭，新建、重载、fork 与纯持久 EventService 共用统一注入入口；纯持久事件读取不再落到 asyncio 默认池。不修改 REST 字段、事件身份或同会话状态锁；有界历史页仍与正式事件窗口共用 Runtime read 池，平台侧优先级／完整 deadline 由 FR-555B 收口。

固定 baseline commit：`b556fd8b0d62af2c8d7d63c63a532b74f8f7e168`；不可变归档 `infra/openhands/vendor/openhands-source-b556fd8b0d62af2c8d7d63c63a532b74f8f7e168.tar.gz`，SHA-256 `d2d172fc7393478d60a3ad42955d097cce01c5136712b59a96c9b5d4b03d835a`。source lock、provenance、Dockerfile、契约预期和平台 Runtime 身份同步冻结。

验收：新增 10 项真实 ConversationService／EventService 入口的故障注入回归覆盖 live／reloaded 会话：阻塞后台搜索与统计、生命周期插件加载或发送池时，分别验证正式窗口／单事件／详情、发送／暂停及纯持久读取的独立容量；修改前固定源码 10 项失败，修改后源码与安全解包后的归档各 10 项通过。夹具关闭自动标题，避免外部模型调用。扩大到事件服务／会话服务／回收／lease／事件路由共 285 项，274 passed、11 failed；全部 11 项失败已在未修改的固定源码复现（10 项既有自动标题 mock 与 1 项 pause/hydration 竞态），本次无新增失败。受影响 OpenHands 文件 Ruff／PEP8／Pyright、平台身份文件 Ruff／格式和 AST、归档 digest／四包布局／身份一致性、唯一 Alembic head `0136_merge_activity_search`、git diff --check 与 staged diff 复核通过。完整 pre-commit 的动态属性全局门禁被既有 `openhands-sdk/build/lib` 生成物阻断，未删除生成物或记为通过；原有 contract_check.py 的 58 条 E402 Ruff 提示与修改前完全一致。本轮未构建 Runtime 镜像、未做线上负载／浏览器 E2E、未部署；线程池隔离不保证同会话锁等待、平台排队或端到端超时已解决。

### FR-555B1 首屏 hydration 保留通道与全链路预算 — DONE

依赖：FR-555A。

完成：截图中约 11.88 秒的取消来自浏览器 `AgentSessionWorkbench` 的 12 秒 hydration watchdog；在约 120ms 的请求启动延迟后，它会中止等待，但不会中止已经运行的 Python 线程或 OpenHands HTTP 调用。此前两类宿主都先 `reload_conversation()` 再读取 active events，且与普通同步交互共用 blocking executor／SQL pool，没有共同端到端 deadline；因此页面已放弃等待时，旧请求仍可继续占用线程和数据库容量，继而挤压新的首屏请求。

B1 初始将既有默认 `BLOCKING_POOL_SIZE=4` 逻辑分为 2 个首屏 hydration 保留线程／SQL 连接和 2 个普通同步交互容量；总 PostgreSQL blocking 预算不增加，两个 SQL pool 都禁止 overflow。后续容量调整已将默认 blocking 预算提升至 8，详见 B2A 的容量调整记录。`stream-api` 保持单一 blocking capacity，worker 不创建 hydration lane。两种宿主的 cache key 查询与正式 hydration load 都走保留通道；`reload_conversation()` 也纳入 OpenHands generation-scoped formal-read bulkhead，并与 active-event read 重入共用同一 generation slot。

首屏请求获得 10 秒共享后端预算，覆盖 cache-key SQL、reload、active-event read 及其 OpenHands HTTP 子请求；HTTP timeout 和 formal-read 入场等待均取剩余预算。API 外层到期即返回标准 Runtime unavailable 响应，给浏览器的 12 秒 watchdog 保留余量。取消或 deadline 不会虚假释放已经提交的线程／HTTP 操作，其线程和数据库槽位只在实际操作结束后释放，避免超过真实容量；这项行为由回归覆盖。该切片不改消息写、慢变更和后台 Context／历史的通道划分。

验收：`tests/test_http.py`、`tests/test_hydration_runtime_unavailable.py`、`tests/test_openhands.py` 的 hydration／reload／取消筛选共 `15 passed, 208 deselected`；覆盖普通 read 阻塞时首屏保留容量、两种宿主的共享预算与超时映射、取消后真实 completion 才释放容量、reload 的 formal-read 限制、递减 HTTP 剩余预算及 SQL pool 总容量不变。受影响 Ruff、`py_compile`、`git diff --check` 和唯一 Alembic head `0136_merge_activity_search` 通过。扩大筛选时一个无关 slow-request 测试在断言前被本机缺失 Docker socket 的全局 Testcontainers fixture 阻断，未记为通过；未运行浏览器 E2E、Runtime 负载或远端部署。

### FR-555B2A 消息派发保留通道 — DONE

依赖：FR-555B1。

完成：审计确认常规消息、首条 bootstrap 消息和消息重发先前都与模型切换、capability／凭据同步、fork、会话删除及附件等慢 mutation 共享 admission slot 和 blocking SQL pool；一个被 OpenHands 或文件 I/O 拖慢的 mutation 可延迟高频用户消息。API 默认既有 4 个 blocking 容量现分为 2 个 hydration、1 个消息派发和 1 个普通同步交互／慢 mutation 容量。消息线程和 SQL pool 都独立且不允许 overflow，普通 blocking pool 相应缩小，因此 PostgreSQL 总 blocking 连接预算仍为 4。单槽 `stream-api` 和 Worker 保留现有单一通道，不创建没有容量余量的 message pool。

Agent Workspace 与 FlowRun node 两种宿主的首条 bootstrap、常规消息、运行中派发和重发入口均改用消息 lane；消息完成前仍保留既有预处理／收口事务、正式 event identity 与同会话 Runtime 约束。其他 mutation 暂留普通 lane，消息 lane 饱和时返回明确 `RUNTIME_MESSAGE_SATURATED`，且被取消的实际线程仍只在完成后归还容量。

验收：`tests/test_http.py` 的 hydration／message／取消筛选 `7 passed, 3 deselected`，覆盖 SQL pool 总容量守恒、慢 mutation 期间消息可立即派发、以及两种宿主三个消息触发点均走 message lane；受影响 Ruff 和 `py_compile` 通过。该切片未运行 Runtime 负载、浏览器 E2E 或远端部署。

容量调整（2026-09-29）：按请求将默认 `API_BLOCKING_POOL_SIZE` 提升至 8。每个 API worker 为 2 hydration、1 message、5 普通同步交互／慢 mutation；四个 API worker 加 stream-api 和 Worker 的稳态连接预算为 88。PostgreSQL 容器现在以 `max_connections=120` 启动，`POSTGRES_CONNECTION_LIMIT=120` 与启动参数由容量检查强制一致，并继续保留 20 条连接余量。此项调整扩大普通 lane，未改变 hydration／message 的保留数量、无 overflow 约束或 `stream-api`／Worker 的默认 blocking 配额。

### FR-555B2B 辅助 Runtime 读取隔离与浏览器请求收敛 — DONE

依赖：FR-555B2A。

完成：生产 503 取证显示并非 API 8 槽或 PostgreSQL 120 连接耗尽：同一长运行 Agent Workspace Runtime 上的正式 `/events/search` 在约 8 秒超时，而浏览器同时重复请求 `context`、`conversation-activity` 与 `pending-confirmation`。这些展示性读取曾与首屏 hydration、事件恢复和消息确认共用同一 generation 的 formal-read bulkhead，浏览器 503 重试又会把读压进一步放大。

OpenHands adapter 现为 context、activity 和 pending-confirmation 增加每 Runtime 单槽、可重入的辅助读取 bulkhead；它与正式事件读取分离，辅助通道拥塞会快速返回 `RUNTIME_AUXILIARY_READ_SATURATED`，而不会积压 OpenHands HTTP 或占用 hydration／事件恢复容量。确认决策内部复用已取得的辅助槽，避免嵌套获取。浏览器端 activity 轮询由 4 秒降为 15 秒并取消 focus 刷新；context 只在可见且 hydration 后读取、最短刷新从 15 秒升至 60 秒且不重试 503；pending-confirmation 仅在正式 readiness 为 `waiting_for_confirmation` 时才读取，且不重试。

运行取证与修复前置：受管服务器根盘曾 100% 使用（约 1.2 GiB 可用），Docker 有约 70 GiB 未使用镜像和约 20 GiB BuildKit cache；在明确授权下仅使用 image/builder prune 回收未被容器引用的对象，未删除 volume、工作区或运行中 Runtime，根盘恢复至约 82 GiB 可用。数据库当时仅 50/120 连接、1 活跃连接；API／Provider 健康，说明磁盘写压与同 Runtime 请求风暴是主要诱因。

验收：OpenHands／HTTP／hydration 定向 pytest `44 passed, 183 deselected`；新增回归证明辅助读取不会占用正式 Runtime 容量，辅助自身同 Runtime 只允许一个请求；Ruff、`py_compile`、Web TypeScript 和 production build、Alembic head、`git diff --check` 通过。Web lint 仍被该文件原有 3 条 React Hook dependency warnings 以 `--max-warnings=0` 拒绝，本切片未新增 lint error。未在本切片运行全量 Runtime 负载或浏览器 E2E。

修正（2026-09-29）：B2B 后发现将自动 cursor 分页整体关闭会使左侧栏只保留首批会话，不能接受。已恢复完整自动分页，但每次只在可见页面后台串行加载一页、间隔 1.5 秒；页面隐藏即暂停。首次会话页仍走交互通道，带 cursor 的后续页走独立 history executor 和 SQL pool，避免其与 hydration、消息派发和正式事件恢复共用资源。


### FR-555B2C 会话运行态底部视觉稳定 — DONE

依赖：FR-555B2B。

完成：运行中 Thought／Tool 正式事件不再通过逐字增加 DOM 节点模拟打字；正文从首次提交即占据最终布局高度，仅保留不改变几何尺寸的淡入视觉。`ConversationSurface` 将正式事件的可见 `content`／`thought` 纳入增长签名，同一 event id 的正式正文补全也会在 layout effect 中于浏览器绘制前贴底；纯轮询字段、耗时计数和 CSS 动画不触发滚动。贴底继续服从用户滚动意图，用户主动向上阅读后，新事件不会抢回底部。

验收：新增独立 Playwright 回归 `conversation-scroll-stability.spec.ts`，覆盖同 ID 的 24 段 Thought 正文扩展、新 Tool 正式事件和用户上滚后的 Tool Result，`1 passed`；Web TypeScript、production build 与 `git diff --check` 通过。Web lint 仍被原有 3 条 React Hook dependency warning 以 `--max-warnings=0` 拒绝，本切片未新增 lint error。既有综合滚动／历史分页场景的滚动阶段通过，随后在未修改的历史预取夹具等待“第一历史页”超时，未将该综合场景记为通过。未修改 Runtime、数据库 schema 或远端环境。下一可执行切片仍为 FR-555C。

### FR-555C 慢生命周期变更与后台任务通道（拆分为 FR-555C1 / FR-555C2）

依赖：FR-555B2B。

目标：继续审计模型／能力／凭据／fork／删除等慢生命周期 mutation 与后台任务的队列、取消和实际 completion 释放语义；在不扩张 PostgreSQL 连接预算的前提下，将低频、无需快速响应的工作放入独立有界通道。依据真实调用链和负载数据决定容量，并继续保护 hydration、消息派发和正式事件恢复。

### FR-555B2D 工作区与历史通道隔离及后台预取退让 — DONE

依赖：FR-555B2A、FR-555B2B、FR-555B2C（均 DONE）。

范围：针对截图 `RUNTIME_AUXILIARY_SATURATED`，隔离工作区文件／Git 与原生历史分页，保持现有 PostgreSQL 总预算、首屏／消息保留容量及真实 completion 释放语义；收敛浏览器历史预取和辅助请求重试。固定 Runtime 源码只读审计，不变更 OpenHands 契约或镜像。不将无线上负载数据的线程扩容作为已验证结论。下一切片仍为 FR-555C。

完成：截图 `RUNTIME_AUXILIARY_SATURATED` 来自 API 的 `run_blocking_auxiliary` 入场超时，而非 OpenHands 服务直接返回；旧代码将文件／Git 和历史事件／侧栏分页放进同一个默认单槽 history executor／SQL pool。通过从 HEAD 提取旧 helper 并阻塞历史操作，已复现同样错误。API blocking 预算充足时，从已有预算预留一个 workspace executor／SQL pool；默认 8 槽现在为 hydration 2、message 1、workspace 1、普通交互 4。工作区与 history 双向故障隔离，不扩大总数据库预算。预算小于 5 或 Worker 不预留新通道，继续共享同一组 history 资源，明确保留小配置限制。取消请求仍在实际线程结束后才释放容量；pool 指标新增 workspace 维度。

固定 source lock 的 `b556fd8b0d62af2c8d7d63c63a532b74f8f7e168` 只读审计确认，无过滤有界事件窗口走 Runtime 两线程 read executor，历史与当前窗口仍共享该执行资源。本切片将 Web 历史页间隔由 250ms 调至 1.5 秒，隐藏页面取消在途浏览器请求并在下一页派发前检查可见性／binding／AbortSignal，恢复可见后续读；工作区详情、目录、引用索引和 Git 查询不自动重试 503。完成的原生入口游标不因五分钟缓存期限或焦点恢复重新扫描；最新窗口指向已加载正式 event id 时沿用旧链，指向尚未加载的正式身份时允许新链，防止旧游标永久覆盖新入口。活动分页每页续期，避免长历史在五分钟内未读完就丢弃已取得页并从头重来。不限制完整历史数量，不改正式消息／事件身份。

验收：HTTP／executor 定向 pytest `20 passed, 1 deselected`（排除需要数据库的 slow-request logging 测试），覆盖 API／Worker 的 1、4、5、8 槽总预算、fallback 共享准入、history／workspace 双向阻塞时首屏与消息保留容量、取消后继续占槽与实际 completion 后恢复；旧 helper 的相同阻塞场景按预期失败。新增 Playwright 路由夹具回归 `1 passed`，覆盖隐藏暂停、恢复完整三页、至少 1.5 秒间隔、workspace 503 无自动重试、六分钟后相同／已加载入口不重扫和未知新入口可加载。受影响 Python Ruff／py_compile、Web 精确 ESLint、TypeScript、production build、唯一 Alembic head `0137_conversation_message_order` 与 git diff --check 通过；构建仍提示现有大 chunk。未运行真实数据库／迁移、Runtime 镜像或线上多用户负载，未部署。进程内通道隔离不能证明跨 API worker 的 Runtime 总并发或服务器 I/O 容量已充分，下一可执行切片仍为 FR-555C。

### FR-555C1 API 慢生命周期变更独立通道 — DONE

依赖：FR-555B2B、FR-555B2D（均 DONE）。

范围：将两类宿主的显式模型／能力／凭据／fork／删除及原生重命名、节点创建／宿主预置从普通同步 mutation 通道移入独立有界 lifecycle executor／SQL pool。预留容量从既有 blocking 预算划分，普通交互至少保留一槽，小配置沿用同一个 mutation 准入。API 同步完成、租户上下文、事务和原生生命周期契约不变；不把写操作响应超时当作写入撤销，不自动重试。验证慢变更与正式事件／确认／消息／首屏／workspace／history／control 隔离、排队取消、执行中取消及失败后的实际资源归还。

完成：两类宿主共 14 个已审计入口改用 `run_blocking_lifecycle`：Agent Workspace 的原生重命名、能力加载、认证同步、删除、换模、streaming migration 和 fork；Flow node 的宿主预置、能力加载、认证同步、创建、删除、换模和 fork。节点普通状态查询及仅本地改名仍走既有通道；确认决策与附件 mutation 不进入 lifecycle，消息、首屏、工作区、历史和控制保留既有隔离。API 从原 blocking 预算再预留一个 lifecycle executor／SQL pool，默认 8 槽变为 hydration 2、message 1、workspace 1、lifecycle 1、普通交互 3。默认总 PostgreSQL 连接预算仍为 88；API 预算小于 6 或 Worker 回退到同一个普通 mutation 准入，不能凭空创建额外并发。新 SQL pool 无 overflow，metrics 可观察 lifecycle pool。

准入沿用 `BLOCKING_POOL_TIMEOUT_SECONDS`，未获得槽位时返回 `RUNTIME_LIFECYCLE_SATURATED`，操作尚未开始；已提交的线程不因 HTTP coroutine 取消而提前归还容量，正式操作、事务及 commit／rollback callback 全部完成后才释放。写 API 仍同步等待正式结果，不自动重试或宣称取消写入。固定 OpenHands `b556fd8b0d62af2c8d7d63c63a532b74f8f7e168` 的 lifecycle executor 与正式调用入口已只读核对，未修改其类型、路由、锁、镜像或源码。进程内保留通道不消除同 binding 的 SQL 行锁／OpenHands 状态锁，也不代表跨进程 Runtime 负载已验证。

验收：`tests/test_http.py -k 'not slow_request'` 为 `34 passed, 1 deselected`。新增／扩展覆盖 API 和 Worker 在 1、2、3、4、5、6、8、16 槽下预算守恒和 fallback 共享；两类真实路由进入线程后阻塞换模时，普通读取／确认准入、首屏、消息、工作区、历史和控制均可执行，request context 不丢失；排队取消不执行、执行中取消不提前释放、失败 rollback 和后续准入恢复；普通 read 全满仍能执行 lifecycle。将该反向阻塞测试改回共享 mutation helper，按预期复现 `RUNTIME_MUTATION_SATURATED`。所有受影响 Python py_compile、除 node router 外的精确 Ruff check/format、唯一 Alembic head `0137_conversation_message_order`、git diff --check 和状态唯一性通过。Node router 的 12 条既有 Ruff E501 诊断已逐条与 HEAD 对照，数量、错误码与说明不变；未将该文件完整 lint 记为通过，未混入附件路由格式化。未运行真实数据库／迁移、Runtime／线上负载或部署；没有 Web 变更。下一可执行切片为 FR-555C2。

### FR-555C2 Worker 取消、租约与退出收尾验证 — DONE

依赖：FR-555C1。

范围：Worker 已有辅助 executor／SQL pool 和 claim lane；进一步验证重复取消、线程实际 completion、租约持续续期与失败收口，复核容器退出时 HTTP transport、executor 和 SQL pool 的释放顺序。不得因 coroutine 取消而允许后台线程与下一次执行重复持有任务。以真实入口故障注入决定是否需要修复；不扩大队列或数据库预算。

完成：通过 `TaskWorker.run_once` 和真实线程 executor 的故障注入，复现首次取消后再次取消可中断等待、使租约续期器在同步事务结束前失去收尾控制；直接取消执行 coroutine 也可能让仍在运行的线程提前释放 lane。现在对执行、失败记录、续期器停止及 Worker lane 排空使用可承受重复取消的 shield 等待，直到实际 completion 才释放槽位并停止租约；取消语义在资源收尾后继续向调用方传播。失败时在租约仍有效的条件下完成正式失败记录，租约已丢失时不使用旧 generation 写失败。`run_until_stopped` 排空 lane 后再退出，`run_worker` 等待容器关闭完成。容器先等待所有 executor 中的在途工作，再关闭 HTTP transport，最后释放 SQL pool，避免线程持有已关闭的 Runtime 连接。

验收：不依赖数据库的 Worker／容器定向故障注入 `7 passed`，覆盖重复及直接取消、失败记录期间再次取消、续期继续与租约丢失、lane 排空和 transport／SQL 释放顺序；修复前重复取消与 transport 顺序两项按预期失败。受影响 Ruff format/check、`py_compile`、唯一 Alembic head `0137_conversation_message_order`、`git diff --check` 通过。定向 Pyright 仅剩 `container.py` 未修改的 `MockRuntime` 与 `RuntimePort` 协议不匹配诊断，未将其记为通过。本切片未运行真实数据库、迁移、Runtime 镜像、线上多用户负载或远端部署；不改队列／数据库容量。当前无已定义的下一切片。

### FR-556 CLI、Skill 与 OpenAPI 契约同步 — DONE

依赖：无（公开控制面契约同步）。

范围：以当前平台应用实际生成的 OpenAPI 为唯一事实源，审计自 `FR-402` 以来公开接口变化；同步发布 CLI 快捷命令和页面 Skill，保持未知或低频原子接口由通用 `api`／`upload`／`ws` 覆盖。不得暴露内部 admin-control 入口、Docker、Runtime Provider、数据库或 OpenHands 私有接口，不得猜测上传 owner、分片、binding、草稿 UUID 或会话 ID。

完成：将 `contracts/openapi-v1.json` 更新至当前 251 条路径的应用生成契约，覆盖新增的可恢复工作区／会话附件上传、草稿附件清理、临时侧栏会话、Agent Runtime replacement 和逐步节点草稿／启动等公共接口。CLI 发布版本升至 `0.6.0`，新增 Agent Runtime replacement、临时侧栏创建／读取／关闭和 FlowRun 逐步草稿保存／启动快捷命令；replacement、侧栏首条消息及草稿启动强制调用方提供 `Idempotency-Key`，草稿保存保持乐观锁请求体且不创建 Attempt。可恢复分片上传继续经通用 JSON／multipart 入口，并在顶层 Skill、Agent Workspace Skill、FlowRun 工作台 Skill 与 CLI README 中明确创建、读取状态、按响应分片上传、完成／明确取消的边界。同步记录了新接口不会授权绕过用户确认、平台返回的身份或 Runtime 生命周期。

验收：CLI `npm test` 为 `14 passed`，`npm run lint`（`node --check`）和 `npm pack --dry-run` 通过；应用工厂生成 OpenAPI 与更新的 `contracts/openapi-v1.json` 完全相同（251 paths）；12 个 FlowWeave Skill frontmatter 校验与 `uv run alembic heads`（唯一 `0138_admin_resource_cleanup_operations`）通过；`git diff --check` 通过。`tests/contract/test_contracts.py` 已尝试但本机没有 Docker socket，Testcontainers PostgreSQL fixture 在测试断言前失败，故未记为通过；用不依赖数据库的应用工厂比较替代验证 OpenAPI 基线。无迁移实跑、Runtime 镜像、远端或生产操作。当前无已定义的下一切片。

### FR-557 Admin 内部通道可解释视图 — DONE

依赖：无（独立 Admin Web 可观测性切片）。

范围：将 Admin 现有服务页平铺的 Prometheus 内部池标签拆分为独立的只读“内部通道”页面；仅消费现有 Admin overview 指标，不新增数据库表、Runtime 调用、采集权限、控制操作或部署配置。服务页保留容器资源快照。不得将缺失指标、跨 API worker 的局部读取容量或 SQLAlchemy 的负 `overflow` 误判为服务异常。

完成：Admin Web 新增“内部通道”Tab，按服务对数据库池聚合 `size`、`checked_out`、`overflow` 为单一卡片，展示已借出／基础容量、利用率、额外连接和明确的通道用途（包括 hydration、message、workspace、lifecycle、history、control 等）。负 overflow 解释为基础池存在空闲连接，额外连接仅显示正值。Runtime 正式读取、Relay／终端及辅助／后台搜索拒绝独立展示；正式读取卡片明确是当前采样 API worker 的本地值，不能误作多 worker 或同一 Runtime generation 的全局并发。原始 Prometheus 标签移入可展开核验区。

验收：`pnpm --dir apps/admin-web typecheck`、`pnpm --dir apps/admin-web lint`、`pnpm --dir apps/admin-web build` 与 `git diff --check` 通过。未运行浏览器 E2E：Admin Web 未安装 Playwright，本机桌面自动化亦因本地 Codex 认证配置不可用而无法访问预览；未修改 Admin API、数据库、Runtime、采集器、Docker 或远端环境。

### FR-558 Admin SPA Shell 缓存收口 — DONE

依赖：FR-557。

范围：修复 Admin-only 发布后浏览器仍可复用旧 `/flowweave/admin/` SPA HTML shell、因而继续加载已打开页面的旧 JavaScript bundle。仅修改 `admin-web` 内部 Nginx 的 `/admin/` SPA fallback 缓存响应头；不改变 Admin API、产品 Web、Runtime、数据库、采集器或代理拓扑。

完成：`/admin/` fallback 现在强制 `Cache-Control: no-store, no-cache, must-revalidate`、`Pragma: no-cache` 和过期时间；content-hashed assets 继续 immutable。这样 Admin-only 镜像替换后，下一次页面导航或刷新会取得新的 HTML shell，不再让旧 shell 引用旧 bundle。

验收：`pnpm --dir apps/admin-web typecheck`、`pnpm --dir apps/admin-web lint`、`pnpm --dir apps/admin-web build` 与 `git diff --check` 通过。已只读核验 FR-557 部署后服务器内部 `web → admin-web` 代理及公网下载的 Admin JS 均包含“内部通道”；缓存头修复尚待本切片提交后替换 `admin-web` 验证。未修改 Admin API、数据库、Runtime、Docker Compose 或远端环境文件。

### FR-559 Hydration Runtime 读取与数据库连接解耦 — DONE

依赖：FR-555B1、FR-557（均 DONE）。

范围：只重构 Agent Workspace 与 Flow Node 的 `/hydration` 读链路。将既有“持有 hydration 数据库 session 后调用 OpenHands”的长工作单元拆为短 DB prepare、无 DB Runtime 正式读取、短 DB projection/fence 三阶段。Runtime executor 槽位和 OpenHands formal-read bulkhead 在外部读取期间必须继续持有；不扩大连接池、线程池或 Runtime 并发，不修改普通 events/history/activity 读取或任何外部写入语义。

完成：两类宿主均以不可变 prepared locator 冻结授权后的 binding、Runtime Session、OpenHands conversation ID、Runtime generation/resource 与 cache identity；随后通过新的 `run_hydration_runtime` 在无 SQLAlchemy session 的 hydration executor 上执行 reload/active-events/readiness，最后重新短借 hydration DB pool 复核 binding Runtime Session、conversation ID 和 generation/resource，并仅在 fence 仍匹配时投影附件、任务控制、监控与诊断。Runtime 阶段保留原 deadline、线程槽和 Runtime bulkhead，不因提前释放 DB 而增加实际 OpenHands 并发。新增低基数 operation 指标 `agent_session.hydration.prepare_db`、`runtime_read`、`project_db`，用于区分 DB 定位、Runtime 读取和控制面投影耗时；不以用户、binding、workspace 或事件 ID 作为标签。

验收：无数据库 fixture 的 hydration／executor 定向 pytest `20 passed, 31 deselected`，覆盖 Workspace/Node prepare → runtime → project 顺序、Runtime-phase saturation 的既有 `AGENT_RUNTIME_UNAVAILABLE` 归一、无 DB session 的 Runtime helper、取消后槽位持续占用到线程退出、generation identity drift fence 与 phase 指标低基数。受影响 Ruff check（Node router 仅运行 import check；其 12 条既有附件路由 E501 未格式化或记为通过）、Ruff format（Node router 除外）、`py_compile`、唯一 Alembic head `0138_admin_resource_cleanup_operations` 与 `git diff --check` 通过。`tests/test_conversations.py -k hydration` 已尝试但本机 Docker socket 不可用，Testcontainers fixture 在断言前失败，未记为通过；未运行数据库迁移、真实 Runtime、线上负载、远端或部署。下一切片应分别审计 current events/history/activity 与写路径的 intent/finalize 解耦，不能与本切片混合。

### FR-560 单用户 Runtime 正式读取容量 — DONE

依赖：FR-555A、FR-559（均 DONE）。

范围：在固定 OpenHands `baseline` 扩展中将正式读取池容量变为受校验的服务配置，默认 8，支持配置文件、环境与 deferred init，并经服务工厂传递到所有 live／reload／persisted reader 共用的读取池。保留后台、控制、生命周期、运行和租约池的既有隔离；平台每 API worker 的正式读取准入仍为 2，不扩大数据库预算。更新不可变源码归档、source lock、provenance 和镜像契约探针，验证配置与实际并发／隔离，不能以包版本或静态线程数替代行为证据。本切片不做远端部署、运行中 Runtime replacement、读取 deadline 或 Web 请求调度变更。

完成：OpenHands `baseline` commit `d3a9a1f99b144d8799df170c1e1ee9ca0bf4b19d` 新增服务配置 `max_concurrent_reads`，默认 8、合法范围 1–32；配置文件与 `OH_MAX_CONCURRENT_READS` 环境覆盖经正式服务工厂进入独立读取池，deferred init 保留启动配置，不新增会话参数或 REST 字段。所有 live／reload／persisted reader 继续使用服务拥有的同一读取池。平台每 worker 的 2 槽准入与数据库预算不变；背景／控制／生命周期／运行／租约容量不变。新增镜像内行为探针在两个后台线程阻塞时确认八个正式读取线程可同时执行，第九个等待实际 completion；同时检查正式事件路由仍使用读取池，避免仅凭四包版本误判扩展已生效。不可变归档 `infra/openhands/vendor/openhands-source-d3a9a1f99b144d8799df170c1e1ee9ca0bf4b19d.tar.gz` SHA-256 为 `7d2acc7d0191a7d69367f081d74f57c8a42a802c39feb19016c622f86e430ea3`，source lock、provenance、Dockerfile、探针预期、平台身份与来源架构断言同步冻结。

验收：配置／deferred init／真实服务并发与隔离 pytest `43 passed`，真实 FastAPI HTTP 单用户回归 `1 passed`；后者同时阻塞 2 个 Context 和 7 个正式事件读取，仍可读取第 8 个事件、会话详情和健康探针。恢复旧两线程实现时，live／reloaded 的八并发回归均按预期失败（2 failed、2 passed）；取消读取不提前释放实际线程的回归通过。安全解包不可变归档后，确认四包源码版本 1.49.5、实际导入归档源码并重跑相同 43 项与 HTTP 回归均通过；镜像行为探针的独立函数在归档源码上通过，未将其记为实际镜像验收。平台 Runtime 合同 pytest `11 passed`；两个不依赖数据库的来源架构函数直接调用通过，lock／provenance／归档 SHA／平台／探针身份一致。受影响 Native Ruff／format／Pyright（0 errors）、FlowWeave Ruff／format／编译、唯一 Alembic head `0138_admin_resource_cleanup_operations`、git diff --check 与 staged diff 复核通过；contract_check.py 的既有 E402 import-layout 诊断未处理，忽略 E402 后其余 lint 通过。未构建实际 Runtime 镜像、未实跑迁移、未做线上负载、远端部署或 replacement；未声称页面已恢复。下一可执行切片为 FR-561。

### FR-561 正式事件读取总预算与占槽取证 — DONE

依赖：FR-560。

范围：正式事件恢复的全链路总预算、准入等待、线程实际 completion 释放及低基数等待／耗时取证；不混入数据库连接解耦或消息写语义。

完成：Workspace／Flow Node 的最新窗口、cursor 增量与 history_cursor 分页统一使用 `runtime_event_read_timeout_seconds`（默认 8 秒）的 API 总预算；hydration 保持默认 10 秒。ContextVar deadline 覆盖 API 准入、执行器排队、Runtime generation 槽位等待和串行 HTTP，嵌套只取较早期限；adapter 独立正式读取也建立 8 秒预算，原默认 30 秒 HTTP 调用按剩余期限裁剪。正式槽位默认等待 1 秒并受剩余预算约束，辅助展示读取拆出独立默认 250 毫秒配置。API 超时／客户端取消继续 shield 同步线程，API slot 只由 worker completion 释放、Runtime slot 只在同步读取退出时释放；已过期排队任务不得开始 DB／Runtime 工作，迟到结果不得正常返回。增加 API admission／executor wait／真实 worker duration、Runtime admission／真实 slot duration 与事件 API response 的低基数 operation histogram；不声称取证 OpenHands 内部锁、磁盘或序列化。历史低优先级 lane、每 worker 的 2 槽与数据库连接预算不变。

验收：受影响 HTTP helper／两类宿主路由／OpenHands adapter 回归 `272 passed, 1 deselected`，新增预算／实际 completion／低基数指标回归包含在内；最终新增过期前不发请求断言与 hydration helper 定向复核 `3 passed`。覆盖嵌套预算不续期、串行默认 HTTP timeout 8→5→2、到期不继续 HTTP、Runtime 槽位等待消耗预算、排队到期不执行、超时响应后实际线程仍占槽且后续请求不能突破容量、取消隔离与两类宿主当前／增量／历史 lane。修正既有 slow-model 路由测试向无 DB hydration helper 传递必选 DB 参数的测试回调错误，两宿主回归均通过。首次模块回归另有依赖 Docker 的 slow-request logging 测试在 Testcontainers 初始化前失败（本机 Docker socket 不可用），随后明确排除，未记为通过。受影响 Ruff check／format、Node router import check、Python 编译、核心 budget／HTTP／settings Pyright（0 errors）、唯一 Alembic head `0138_admin_resource_cleanup_operations`、任务状态及 git diff --check／staged diff 复核通过；adapter／两 router 的 Pyright 仍有 23 条既有诊断，与 HEAD 文件副本按文件／rule／message 对比完全一致、无新增；Node router 既有附件代码格式／长行未纳入本次修复。同步 HTTP 多阶段、持续分块响应或 DB 等待仍可能晚于 API 响应结束，保留槽位到真实 completion，不宣称线程可强制中止。未实跑迁移、镜像构建、真实 Runtime／浏览器负载、远端部署或 replacement，未声称线上页面已恢复。下一可执行切片为 FR-561B。

### FR-561B 普通正式读取与数据库连接解耦 — DONE

依赖：FR-561。

范围：单独审计普通 events/history 读路径，按 prepare／无 DB Runtime read／projection fence 解耦；保持现有授权、缓存身份、generation fence 和连接预算。

完成：Workspace、Flow Node 及兼容 FlowRun REST events 入口统一走 prepare → 无 DB Runtime read → projection。一次请求继续在原 read／history executor 中持有同一个真实 worker 槽位；仅将短数据库 session 分别包住 prepare 与 projection，外部读取期间没有 SQLAlchemy session，不增加线程、数据库连接或 Runtime 并发。prepare DTO 仅携带不可变身份、定位与请求 cursor，不携带 ORM 实体；Workspace 复用 hydration cache identity／fence 并保留原 UUID reload，Node／FlowRun 保留原入口的 Run／Attempt 授权边界。projection 再次授权，并对 Runtime Session、OpenHands Conversation、generation／resource、host kind 和 workspace root 漂移 fail closed 后复用正式事件、附件、Task、monitoring 投影。兼容 FlowRun 入口同时移出 `AsyncSession.run_sync`，防止同步 Runtime HTTP 阻塞 ASGI loop。两段 DB 操作保留独立 commit／rollback 回调，Runtime 失败和期限外迟到结果不再打开 projection session；取消仍 shield 真实线程并保留槽位到 completion。新增低基数 `agent_session.events.prepare_db`／`runtime_read`／`project_db` 指标；保持 8 秒总预算、历史低优先级 lane、公开 API 与 hydration cache epoch／current 指针不变，未改消息写入语义或 Worker 后台读取。

验收：39 项新增三阶段回归与既有 HTTP／hydration／OpenHands adapter 回归合计 `311 passed, 1 deselected`；明确排除依赖不可用 Docker socket 的 slow-request logging 测试，未记为通过。真实 SQLAlchemy 单连接／无 overflow 的 SQLite pool 在 Runtime 阶段 blocked 时 checked-out=0，另一查询可借用同一 pool；同时真实 API 槽位仍占用，超时／重复取消不能让后续请求突破容量。覆盖两个 lane 的成功、超时、取消、Runtime 失败、projection fence 失败、两段 session 的 commit／rollback 回调、期限外不再投影、不可变 locator、不再授权／Session／Conversation／generation／resource／root／host drift 拒绝，以及三个入口的最新／增量／历史参数和正式 event／parent ID、cursor、正文、附件、Task／monitoring 投影保持。SQLite 仅验证连接生命周期，不替代 PostgreSQL RLS 或生产负载验收。OpenAPI 与独立 HEAD 源码快照完全相同且匹配仓库 v1 contract；受影响 Ruff check／format、Node import check、Python 编译、HTTP helper Pyright（0 errors）、唯一 Alembic head `0138_admin_resource_cleanup_operations`、任务状态、git diff --check 与 staged diff 复核通过。六个受影响模块的 Pyright 与完全独立 HEAD 源码按文件／rule／message 对比同为 56 条既有诊断、无新增；Node router Ruff 同为 13 条既有诊断，未混入附件格式修复。未实跑 PostgreSQL 迁移／RLS、实际 Runtime 镜像／浏览器负载、远端发布或 replacement，未声称线上页面已恢复。下一可执行切片为 FR-562。

### FR-562 单用户浏览器读取协调验收 — DONE

依赖：FR-561B。

范围：真实浏览器验证首屏、事件恢复、快速切换、前台恢复及历史预取的单飞／退让；仅修复未满足现有契约的请求放大，不减少完整历史或改变正式事件事实源。

完成：真实 Chromium 复现切换期间取消 A 的 hydration 后、A 受控服务端响应尚未结束就开始 C 的请求放大。hydration observer 改为同宿主稳定的传输 Query，保留在途请求及单飞标志，120 毫秒合并选择后在完成时仅追赶最后 binding；返回正在读取的 binding 消费原完成，不重复 hydration。正式三项快照仍按原 binding 独立写缓存，信号取消后拒绝发布，迟到缺失错误不误删当前 binding。前台恢复信号在 hydration 门禁期间保留而不发起独立 events/readiness，正式快照就绪后再补读；流／定时恢复亦服从该门禁。历史预取每页开始前等待前台事件协调器完成，保留完整分页、隐藏退让与耗尽入口记忆。两宿主 events/history 增加既有 15 秒交互传输期限；补齐 Flow Node 的 AbortSignal 透传，Query signal／宿主 controller 分别取消 Query 和直接恢复读取，取消后不发布结果或递归追赶。12 秒 hydration UI 期限和显式重试不变，浏览器取消不改变服务端 completion 释放槽位的契约。

验收：新增真实 Chromium 专项 `9 passed`，覆盖两宿主首屏前台信号不穿透、visibility/focus 合并、增量期间只排队一个无 cursor 最新窗口、历史等待与恢复、宿主卸载 AbortSignal、快速 A→B→C 仅 A/C 两次 hydration、迟到 404 隔离，以及 A→B→A 不重复读取；既有定向回归 `17 passed, 3 failed`，通过项含首次／刷新 hydration、可信终态／运行态复用、显式超时重试、迟到消息、断流／message_complete、缺失 binding 停止重试、完整三页历史恢复／耗尽记忆与滚动稳定。该 3 条失败（历史页面要求预取后立即可见、原始错误详情默认展开、后台普通未读写入）均在独立未修改 HEAD `ddc6badd` 页面以相同断言复现；扩大回归还遇到 4 条既有失败（终态前台恢复不得新增请求的旧断言、删除按钮旧定位器、附件定位器歧义、文件引用旧定位器），也逐条在同一 HEAD 复现。扩大回归因既有长时间定位器等待中止，不记为完整通过；这 7 条失败未修复、未记为通过，保留 `.tmp/fr562-*` 对照截图／trace。专项取消测试以浏览器 fetch 的真实组合 signal 监听验证，受控路由拦截期间不能用 Playwright requestfailed 事件作为取消证据。Web lint、typecheck、production build（保留既有 chunk-size 提示）、唯一 Alembic head `0138_admin_resource_cleanup_operations`、任务状态及 git diff --check／staged diff 复核通过。本切片无数据库变更；API／WebSocket 使用受控响应，不是真实 OpenHands 负载。未构建 Runtime 镜像、远端发布或 replacement，未声称线上页面已恢复。下一可执行切片为 FR-563。


### FR-563 单用户实际镜像与受控恢复验收 — DONE

依赖：FR-562。

范围：固定镜像契约、单用户运行与读取并发故障注入、来源身份与性能目标；远端发布／既有 Runtime replacement 另按部署预检与活跃会话影响规则执行，不将本地测试伪记为页面恢复。

完成：遵循用户“不要在本地部署”的限制，仅在通过 `040c2a42`／runtime 范围预检的远端构建并运行隔离验收。构建上下文来自已提交版本的最小 `git archive`，没有传输本机私有配置、未提交源码或历史 SDK 归档。实际 linux/amd64 Runtime 镜像 ID 为 `sha256:712050922eaf54c2361338d1b23c89c8ddfc0c385e2c600f3d173ec496702aba`，上下文 SHA-256 为 `d1e75979e78b1e1255423ae428b78e010c6c60e97547085b28141e27223edd40`。镜像内完整契约探针通过，核对 baseline `d3a9a1f99b144d8799df170c1e1ee9ca0bf4b19d`、归档 SHA-256 `7d2acc7d0191a7d69367f081d74f57c8a42a802c39feb19016c622f86e430ea3`、四包 1.49.5 和独立正式读取池的实际容量。新增可复现 `infra/openhands/read_capacity_check.py`，通过 stdin 在实际安装镜像内执行；不修改镜像或 SDK 源码，测试进程内注入阻塞与确定性 LLM 响应。隔离容器禁用外部网络、限制 2 CPU／3 GiB、不发布端口、不挂载生产文件；原生 HTTP 服务与测试持久目录都属于此次临时容器。

验收：真实 TCP HTTP 会话处于 running、两个后台 Context 读取和七个正式事件读取同时阻塞时，第八个正式事件、最新窗口、详情、健康与 interrupt 均满足逐请求两秒目标；原生 interrupt 将会话转为 paused。取消八个原生读取 coroutine 后，后续 HTTP 窗口继续等待、实际读取线程不突破八个，健康／详情仍响应；释放真实工作后窗口恢复。原生 run 至 finished、正式 prepare-for-sandbox-pause／原 ID reload，以及同一测试进程内重建 HTTP 服务与服务 owner 后，完整正式事件、原 conversation ID 和终态均保持。两个独立临时容器执行均通过；最终一次测量 50 个响应，P95 `0.0539s`、最大 `0.1303s`。这只是受控原生 HTTP 样本，不代表真实模型、平台 API／PostgreSQL／浏览器全链路性能；HTTP 服务重建不等于跨容器 generation replacement。原线上底层锁／磁盘／序列化原因未证明，页面恢复未宣称。新增脚本 Ruff check／format、AST 解析、唯一 Alembic head `0138_admin_resource_cleanup_operations`、任务状态唯一性、git diff --check 和 staged diff 复核通过。

发布准备：同一 `040c2a42` 提交的 API／Web 隔离发布镜像也已在远端构建为 linux/amd64，平台镜像 ID `sha256:bc3531810a94ce08b19ef878b8c4041ed98982898d0a748910232b8a713ffe78`，Web 镜像 ID `sha256:c4988f0226363546c12be69ae01eee3e7e54f1a4071056e600be573a56da5080`；最小源码包 SHA-256 `1dbd2151e36617480eb2a34bf1ee69fccb56ed5923d9bbb73c490086cffbb49e`。生产只读核查期间观察到 1–2 个活跃会话；两个旧 Runtime 的 `/activity` 被路由为 UUID 参数并返回 422，经校验正式错误的 `path/conversation_id` 定位后改用原生 `/search`，最终三个 Runtime 全部读成功、当次 running 为 0。此快照不保证发布时仍无活跃会话；数据库仍为 `0137_conversation_message_order`，正式更新必须先迁移。未替换现有镜像标签、未 recreate 正式服务、未执行 Runtime replacement、未更改远端 Compose／env 或持久数据。下一可执行切片为 FR-564；实际发布前须再次核查活跃会话并确认中断影响。

### FR-564 单用户优化远端发布与既有 Runtime 恢复 — DONE

依赖：FR-563。

范围：使用通过预检的唯一远端入口和已提交版本，在核实活跃会话影响后完成 rollback 镜像保留、迁移、api／stream-api／worker／runtime-provider 同版本更新与 Web 发布；通过平台正式生命周期替换默认 Agent Workspace Runtime generation，保留原工作区、Secret Reference、会话和正式事件 ID。复核来源身份、健康、前缀路由和运行中会话的页面恢复；不得将隔离测试结果冒充线上恢复，禁止直接修改数据库 generation 或删除持久数据。

完成：在用户明确授权“开始部署和替换”后，重新读取部署约束，针对已提交 `040c2a42` 分别通过 runtime／web 范围预检，并只读确认三个原生 Runtime 均无 running 会话。复用 FR-563 已按该提交构建、核对 linux/amd64 与 image ID 的三个不可变镜像；保留原 image ID 与时间戳 rollback tags，再仅更新声明的 migration／api／worker／runtime-provider／stream-api／web。API 与 stream-api 使用同一平台 image ID；部署入口、远端 Compose／env 的 SHA-256 始终保持一致。未启动本地服务，也未更新无关 Environment／FlowRun Runtime。

迁移恢复：首次 `0137` → `0138_admin_resource_cleanup_operations` 因 Alembic 默认版本号列 `VARCHAR(32)` 无法保存 38 字符 revision，以 `StringDataRightTruncation`／DataError 失败。保留原始日志和错误状态后恢复旧镜像标签，正式常驻服务尚未切换；确认 schema head 仍为 `0137_conversation_message_order`，新增审计表不存在，失败事务已回滚。仅将 Alembic 元数据 `version_num` 扩为 `VARCHAR(128)`（锁等待上限 5 秒），保留 revision 值和业务表；重跑正式 migration 服务退出码 0，实际 head 达到唯一 `0138_admin_resource_cleanup_operations`。未手工 stamp、未删除表或持久数据；部署说明补记该前提，源码自动兼容收口留给 FR-565。

Runtime 恢复：经正常登录和公共 `POST /api/v1/agent-workspaces/{workspace_id}/runtime/replacements` 提交 Idempotency-Key，服务返回 202；由平台 Worker／Provider 正式生命周期将默认 Agent Workspace generation 从 49 推进到 50，状态 ACTIVE 且 write_available=true。只读确认旧 writer 已停止，新容器使用 FR-563 核验镜像 `sha256:712050922eaf54c2361338d1b23c89c8ddfc0c385e2c600f3d173ec496702aba`；固定 baseline `d3a9a1f99b144d8799df170c1e1ee9ca0bf4b19d`、四包 1.49.5 与正式配置 max_concurrent_reads=8。257 条原会话绑定的 ID、owner、Runtime Session、OpenHands Conversation 和工作目录逐项一致；3 个正式事件按原 ID 读取后的完整内容 digest 一致，6 个持久挂载、allocation 和稳定 OH_SECRET_KEY 的 digest 保持。未直接更新数据库 generation、未创建空会话替代恢复、未泄露或落盘明文密钥。

最终检查：API、stream-api 与 Runtime Provider 为 healthy，Worker／Web 为 running，migration 为 exited/0，实际服务 image ID 与发布计划一致；旧 Runtime writer 停止、远端配置文件 SHA-256 未变。公网浏览器验收通过：已有 Playwright／Chromium 工具以全新登录上下文访问实际远端页面，深层 Agent 路由、静态资源与 hydration 均返回 200，连续 3 次真实页面刷新完成正式 hydration，未出现根路径 `/api/v1/` 请求或页面脚本错误，FastGPT 根入口保持正常。首轮 hydration 约 1.996 秒；同一会话 4 个并发正式 events API 读取全部 200，总耗时约 0.125 秒。远端临时浏览器依赖下载超时的容器已按精确镜像／命令身份停止；随后只在本机运行已有浏览器工具访问远端，没有本地部署或服务启动。未向生产会话发送合成消息或注入阻塞；运行态隔离行为沿用 FR-563 同镜像证据，不将此小样本外推为所有会话／所有负载的性能。部署脚本 AST、浏览器脚本 node --check、唯一 Alembic head、任务状态唯一性、git diff --check 与 staged diff 复核通过。下一可执行切片为 FR-565。

Web 发布恢复：首轮公网浏览器检查发现 FR-563 准备的 Web 镜像错误地将 `/flowweave/api/v1` 作为 VITE_API_BASE_URL，而客户端自身追加 `/api/v1`，导致重复路径和 auth/me 404。立即仅回滚 Web 到已保留的旧镜像；保持 API／Runtime 和会话数据不变。从同一 `040c2a42` 归档重新构建 Web，使用 VITE_BASE_PATH=/flowweave/、空 VITE_API_BASE_URL，修正镜像 ID 为 `sha256:44c94801264cae0eccf153c5939cf0f0770bccdeb195be43724c9f9dfd753f59`；仅重新替换 Web，Compose／env 未改，补记客户端自行追加 API ROOT 的构建约束。

### FR-565 Alembic 长版本号自动兼容 — DONE

依赖：FR-564。

范围：将 FR-564 已实跑的版本号容量前提收口到正式迁移源码，覆盖空 PostgreSQL 初始化和从既有 VARCHAR(32)／0137 升级，确保 0138 的长 revision 可持久化且失败事务与重试保持原子性。不修改业务表、Runtime generation 或已部署会话，不手工 stamp 或改写已记录 revision。

完成：0138 在原有审计表 DDL 前，按 PostgreSQL 实际列类型与容量仅将不足 128 字符的有界 VARCHAR 扩为 VARCHAR(128)；保留更宽／无界 VARCHAR 和 TEXT，不改已记录 revision。扩宽、原有 DDL 与 Alembic 版本更新属于同一迁移事务；扩宽使用 5 秒 lock_timeout，成功后恢复原设置，降级保留容量。没有新增 head，也没有更改迁移 env 的旧 lineage bridge、业务表定义、Runtime 或消息读写。新增可复现 `scripts/migration_version_check.py`，显式要求 TEST_DATABASE_URL，只创建／迁移／删除自己的唯一测试数据库；默认验证完整迁移链，`--metadata-only` 使用无操作 0137 fixture、原样 0138 和正式 env 隔离版本元数据行为，不用 stamp 或私有 Alembic API。

验收：遵守不在本地部署的限制，重新读取部署约束并通过已提交 `7610eee5`／other 范围只读预检。仅在远端内部隔离网络运行 PostgreSQL 16.9 和已核验平台镜像的临时测试副本，通过 tmpfs 加载当前 0138 与脚本，不挂载生产文件、不发布端口、不读取生产数据库／环境文件。容量专项 `8 passed`：空 Alembic 元数据到长 head；降级保留容量；在确认扩宽与建表已执行后、写入 revision 前故障注入，实际回滚到 0137／VARCHAR(32) 且新表不存在；真实 EXCLUSIVE 锁触发约 5 秒的 55P03，并可释放后重试；32 列升级重试成功且原 17 秒 timeout 恢复；已有 VARCHAR(128)、VARCHAR(256)、TEXT 的升级和 current head 重跑均保持。未修改 0138 的同镜像负对照在相同最小迁移链以 22001／DataError 失败。两次隔离执行后均按此次资产身份移除临时容器与网络，测试数据库／文件不持久化。

完整空库限制：首次真实完整链在 0092 以 DuplicateColumn／42701 失败，尚未执行 0138；未修改平台镜像的完整链负对照也在同一位置失败。最小链的 0137 仅是 Alembic 元数据 fixture，不代表真实全部 0137 业务 schema；专项通过不替代完整空库业务链或生产旧库升级验收。该独立历史迁移错误保留为 FR-566，不混入本切片的业务表变更。离线 0137→head SQL 验证事务及扩宽／建表／版本记录顺序，受影响 Ruff check／format、AST 解析、唯一 head `0138_admin_resource_cleanup_operations`、任务状态唯一性、git diff --check 与 staged diff 复核通过。未部署修复、未替换 Runtime、未启动本地服务。下一可执行切片为 FR-566。

### FR-566 空库 0092 重复列迁移修复 — DONE

依赖：FR-565。

范围：取证完整空库链在 0092 重复添加 `node_runs.name` 的来源，以最小正式迁移修复历史 schema 与后续增量迁移的兼容；保持既有数据库业务 schema 和 revision 身份，不手工 stamp 或删除业务数据。重新验证真实空库链通过 0092，并继续到 head 取证；如发现其他独立历史迁移阻塞，另拆切片，不以修改测试 fixture 冒充完整链通过。继续遵守不在本地部署和远端隔离验收约束。

完成：重复列来自 0003 通过 `Base.metadata.tables["node_runs"]` 读取当前 ORM；当前 ORM 的 name 由 0092 引入。以 `f7826e66` 的直接父版本 NodeRun 和当前增量链为证据，将 0003 的这张表固定为引入 name 前的八字段、原有主键、sequence 唯一约束和 flow_run_id 索引；对应 downgrade 仍删除该表。0092、其他表、当前 ORM 与所有 revision 身份不变。既有数据库已经执行 0003 时不会重跑建表。新增可复现 `scripts/migration_node_run_check.py`，复用唯一临时数据库生命周期，显式要求独立 TEST_DATABASE_URL；默认执行真实 0003／0091／0092 链和数据回归，`--probe-head` 另外用独立空库向 head 验证，后续失败保留为非零退出码。没有合成前置 revision、stamp 或测试 schema 补丁。

验收：重新完整读取部署入口说明，并通过已提交 `02255894`／other 范围只读预检；在远端内部隔离网络、PostgreSQL 16.9 与已核验平台镜像的临时副本中，仅通过 tmpfs 加载当前迁移／脚本源码，不挂载生产数据、不发布端口、不改常驻服务。真实专项 `7 passed`：0003 八字段与原约束／索引；0003 降级到 0002 再升级；完整空库链到 0091 不含未来 name；0092 已执行 ADD COLUMN 后、记录版本前注入故障，列及 revision 原子回滚且原记录全字段保留；0091→0092 重试成功，name 为可空 VARCHAR(220)，旧记录 ID／定位／状态／时间戳保持且初始 name 为 NULL；current 0092 重跑保留已写 name；0092 降级再升级保留其余原字段。标准 downgrade 删除 name，其值不承诺在降级后保留。未修改 0003 的同镜像完整链负对照仍在 0092 以 DuplicateColumn／42701 失败。临时容器、网络和测试数据库均已按本次资产身份回收。

后续限制：修复后的完整空库链通过 0092，随后在 0093 因 `flow_runs.schedule_id` 已存在以 DuplicateColumn／42701 失败；未将它吞掉或记为 head 通过，独立处理留给 FR-567。受影响 Ruff check／format、AST 解析、当前分支唯一 head `0138_admin_resource_cleanup_operations`、任务状态唯一性、git diff --check 和 staged diff 复核通过。主工作区在实施中同期合入其他变更并新增迁移到 0143，本切片在基于 `02255894` 的独立工作树与 `codex/fr566-node-run-migration` 分支完成，验证证据仅对应本切片基线；未提交或覆盖同期合并内容。未部署、未替换 Runtime、未启动本地服务。下一可执行切片为 FR-567。

合并与发布补记：用户授权“合并并部署”后，将独立提交 `2764afdf` 合入 `feat/refactor`，合并提交 `8c4b3f26d33b538b039c9e553d5562f2cd6edac7`。主工作区中同一修复的未提交副本和旧 CURRENT 标记先保存在专用 stash，没有混入其他变更；此次合并包含的正式基线 head 为 `0143_user_model_providers`。重新完整读取部署说明，按该已提交版本分别通过 platform／web 预检，从最小 git archive 构建上下文（SHA-256 `e910ed30a4e4c626c3677b08fea184c15e6181cc2a5b6936768982db31a81048`）在远端构建 linux/amd64 平台与 Web 镜像，均以 OCI revision 标签关联同一提交。平台镜像 ID `sha256:c15e967afdc30c76e5b9f3a2453bce11cad1994c8b76906bcceaf93aee26beeb`，Web 镜像 ID `sha256:082d0e7d3042f1cd5c7a3364d62061f411cda1ebd441baa345b696bd2239cc4e`；Web 使用 VITE_BASE_PATH=/flowweave/、空 VITE_API_BASE_URL。

发布验证：只读确认远端数据库在此次发布前已到达 0143，并在服务器内保留受保护的正式数据库备份。将备份恢复到内部隔离网络／tmpfs 的临时 PostgreSQL，使用此次实际平台镜像执行真实 FR-566 七项回归均通过；克隆库重跑 current head 后，98 张表、2,713,826 条原记录的完整行摘要逐表保持，未修改生产数据库。仅在验证通过后保留旧 image ID 和 rollback tags，正式 migration 服务退出码 0，再同步 recreate api、stream-api、worker 和 web；两 API 为 healthy，Worker／Web 为 running，服务 image ID 与 OCI commit 均匹配发布计划。部署前后 271 条原活动 binding 的 ID、owner、Runtime Session、OpenHands Conversation 和工作目录逐项一致，Runtime generation／allocation 与 Provider 容器身份保持；远端 Compose／env 文件摘要不变，未 recreate Provider 或 replacement Runtime。

公网验收：使用本机已有浏览器工具访问实际远端页面，没有启动本地服务。新登录上下文的既有 Agent 深层路由、静态资源和正式 hydration 均 200，连续 3 次刷新通过，无根路径 API 请求或脚本错误；首轮 hydration 约 2.017 秒，4 路并发正式 events API 全部 200，总耗时约 0.174 秒，FastGPT 根入口正常。未向生产会话发送合成消息，不将此样本外推为所有负载性能。隔离测试容器／网络已按此次资产身份回收，备份与回滚镜像保留在服务器；发布脚本 AST、唯一 0143 head、状态唯一性和 git diff --check／staged diff 复核通过。此次发布未修复完整空库链的 0093 独立阻塞，下一可执行切片仍为 FR-567。

### FR-567 空库 0093 调度字段重复迁移修复 — DONE

依赖：FR-566。

范围：取证 0003 的 live FlowRun schema 提前包含 0093 调度字段的来源，固定此表的历史定义并验证真实空库通过 0093、既有升级和数据保留；不改已记录 revision，不删除业务数据，不将其他独立历史迁移错误混入。继续向 head 取证，遇到其他独立阻塞另拆切片，遵守不在本地部署和远端隔离验收约束。

完成：取证初始提交 `bac0516a` 的 FlowRun 表定义，0003 的 live ORM 建表路径会提前带入 0093 的 schedule_id／schedule_occurrence_id 及索引，造成 DuplicateColumn／42701。本切片用显式 DDL 固定 0003 的十个原始字段、主键、flow_definition_id 索引、运行编号唯一键和 RESTRICT 外键；0012／0015／0086／0087／0093 等后续迁移继续按正式顺序引入对应字段。不修改 0003 或 0093 的 revision／down_revision，不让 0093 静默跳过重复字段；已执行 0003 的数据库不会重跑建表。

验收：经过已提交基线 `408002c6` 的 other 范围远端预检，在独立内部网络／tmpfs PostgreSQL 容器执行当前源码，未发布端口、挂载生产目录、连接生产数据库或启动本地服务。未修复 0003 的对照复现 0093 schedule_id 重复；新 `migration_flow_run_check.py` 七项通过，覆盖真实空库 0003 历史结构和降级／升级、真实链到 0092 无调度字段、0093 DDL 已完成但写 revision 前故障的整体事务回滚、重试成功、所有 0093 前字段（含非空 Lark 及 JSON 配置）保持、已到 0093 重跑时运行／调度／occurrence 完整行保持，以及 0093 降级／升级后的原运行保留。FR-566 原 NodeRun 七项回归同样通过。测试只创建／迁移／移除专用唯一数据库，临时容器和网络已按本次标签及身份回收；现有生产服务未重启。

完整链取证：修复后通过 0093，继续向当前 head 时在 0095 因 artifact_versions.owner_user_id 已存在以 DuplicateColumn／42701 失败。该失败未吞掉为完整链通过，另拆 FR-571；本次没有扩展到其他 live ORM 历史表。受影响 Ruff check／format、AST、唯一 Alembic head `0146_shared_flow_runs`、任务状态唯一性和 git diff --check／staged diff 复核通过；本切片独立提交，未构建或发布生产镜像。下一可执行切片为 FR-571。

### FR-568 共享流程入口与用户运行隔离收口 — DONE

依赖：0144 Agent 会话访问授权与 0139 FlowRun 用户隔离已完成并部署；不依赖 FR-567 的独立空库历史迁移修复。

范围：保持流程定义、流程图和启动入口共享，保持 FlowRun、连续／逐步记录、NodeRun、Attempt、Runtime 资源和节点会话按当前用户隔离；将 FlowRun 运行编号唯一性改为用户内唯一，使不同用户可以从同一共享流程各自创建 `Run #1`。独立 Agent 会话授权只保护 Agent Workspace，不影响流程运行菜单、启动共享流程或当前用户自己的 FlowRun 节点会话。Web 在当前用户没有运行记录但存在共享流程时明确展示可启动的共享入口，不再将该状态误报为平台没有流程运行能力。

完成：提交 `366947af724f7ea71d9b5309e51a3788c26c9d4b` 新增迁移 `0145_tenant_flow_run_numbers`，将 `flow_runs` 运行编号唯一键从 `(flow_definition_id, run_no)` 收口为 `(owner_user_id, flow_definition_id, run_no)`，同步 ORM 约束；两个用户可以从同一共享流程分别创建自己的 `Run #1`。共享流程定义、流程图和启动入口继续对所有登录用户可见，FlowRun 顶层／连续／逐步记录及其 NodeRun、Attempt、Runtime 资源和节点会话继续按当前用户隔离。Runs 页面在当前账号没有运行记录时仍显示共享流程、`0 个运行` 和启动入口。独立 Agent Workspace 的授权门禁保持 403，不挂到用户自己的 FlowRun 节点会话。提交 `7c616cb33807edd8562f72dca0bd0f04e8a0987e` 将 platform 镜像的 Debian APT 源恢复为远端可访问的官方 HTTPS 源；未改变产品或 Runtime 契约。

本地验收：Ruff format/check、受影响源码 Pyright、Web ESLint/typecheck/production build、`unit_tests/test_http_user_isolation.py`（9 passed）、共享流程入口定向 Playwright（1 passed）、`git diff --check` 和唯一 Alembic head `0145_tenant_flow_run_numbers` 通过。后端集成用例覆盖两个用户看到同一流程、各自创建 `Run #1`、运行列表与详情互不可见、普通用户 Agent Workspace 返回 403、本人 FlowRun 节点会话返回 200。`tests/test_users.py` 未在本机执行：本机没有 Docker socket，testcontainers 在 fixture setup 阶段无法创建 PostgreSQL；不是业务断言失败，PostgreSQL 迁移与租户验证改在远端生产备份克隆库完成。

发布验收：重新按提交 `7c616cb3` 通过 platform／web 预检，从 commit-bound git archive 构建并校验 linux/amd64 镜像；平台镜像 ID `sha256:2f063c5cbe315ccfcb26ee28e157e9c4d7a81d91a96bc9c5e1f919889f6807cf`，Web 镜像 ID `sha256:c6e65deec3f4d1d212baceb23bc22050df3d87d533ed1b4a80541934b2adeab7`，两者 source commit 标签均为 `7c616cb33807edd8562f72dca0bd0f04e8a0987e`。服务器侧保留迁移前和迁移后的受保护数据库备份及旧镜像 rollback tags；正式切换使用的备份 SHA-256 为 `36793e6c99decb17d7e3d419787f82e4376f12b69d583992d5c12bf82cb13dab`。迁移前备份克隆库真实执行 0144→0145、唯一键列顺序、两个 owner 同一 flow/run_no、临时 `NOBYPASSRLS` 角色的三用户 RLS 投影、应用 ORM 租户投影及 0145→0144→0145 往返，全部通过；临时角色和克隆库均已清理。正式 migration 退出成功，数据库 head 为 `0145_tenant_flow_run_numbers`；api、stream-api 健康，worker、web 运行，公网 `/flowweave/`、实际静态资源、带前缀认证 API、FlowRun 深层路由和 FastGPT 根入口验证通过。生产只读双用户投影确认流程集合相同，顶层及嵌套 FlowRun ID 集合互不相交；未创建或修改生产运行记录。Runtime Provider 容器和镜像在发布前后保持不变，未重启或替换。

### FR-569 共享 FlowRun 控制面与用户执行记录隔离纠偏 — DONE

依赖：FR-568 与生产 head 0145。

范围：纠正 FR-568 对产品边界的误解。顶层 FlowRun、冻结快照、物理 Runtime allocation/session/generation、容器和全局终端属于共享控制面，所有登录用户看到并进入同一 FlowRun；逐步运行、连续运行和直接启动产生的子 FlowRun／NodeRun／Attempt／事件／产物／会话／记录工作目录继续按用户隔离。新顶层 FlowRun 使用稳定共享 owner 和全局运行编号；子记录继续使用用户 owner 与用户内编号，NodeRun 序号和产物版本号也必须在共享 FlowRun 内按用户独立计数。独立 Agent Workspace 授权保持不变。

完成：提交 `90ba545a2c27728a0bb2a8784554ac22754ebd8c` 新增迁移 `0146_shared_flow_runs` 并将顶层 FlowRun、快照和物理 Runtime 控制面迁移到稳定共享 owner；ORM 与 PostgreSQL RLS 允许所有用户读取同一顶层 FlowRun、allocation、session、generation 和 secret reference，子 FlowRun、NodeRun、Attempt、事件、产物及会话仍按用户隔离。顶层 FlowRun 使用全局编号，子记录继续按用户编号；NodeRun 序号与 Artifact 版本唯一键加入 `owner_user_id`，允许不同用户在同一共享 FlowRun 内独立计数。提交 `bae4a2a10ff461eb732ccb3bd7073f3d7ab64890` 进一步要求 `node_attempt_id IS NULL` 的历史 Runtime 必须关联顶层 FlowRun 才能共享，避免旧嵌套记录的 allocation、session、generation 或 secret 被误开放。远端分支新增的五个提交通过合并提交 `ab3545ab` 纳入发布，合并无文本冲突。

本地验收：`unit_tests/test_http_user_isolation.py` 10 passed，覆盖两用户共享顶层 FlowRun／快照／Runtime、共享 FlowRun 内私有 NodeRun 与 Artifact，以及嵌套 FlowRun 上 `node_attempt_id IS NULL` 的历史 Runtime 仍不可跨用户读取；受影响 Ruff format/check 与定向 Pyright 0 errors，Web ESLint、TypeScript typecheck 和 production build 通过。当前源码 Vite 上共享 FlowRun 权限定向 Playwright 1 passed，远端合入的会话暂停／恢复定向 Playwright 1 passed；唯一 Alembic head 为 `0146_shared_flow_runs`，`git diff --check` 和 staged diff 复核通过。

发布验收：提交 `bae4a2a1` 的 platform／web 远端预检通过，commit-bound archive SHA-256 为 `f0c7364e3bcb849781c5d450f5d1f861effcf18525bd848b6a3a7ffa06c03401`。远端构建并校验 linux/amd64 平台镜像 `sha256:e835d472a154211cae4ff76d956d5a6c3898044038665f7311a24faf280146b4` 与 Web 镜像 `sha256:fecd2a6659c3410df2e2df0bedbd85dd1e2603a17091368c0da950983ad3e4ba`，两者 source commit 均为完整提交 `bae4a2a10ff461eb732ccb3bd7073f3d7ab64890`；Web 使用 `/flowweave/` base path 和空 API base URL。发布前创建受保护生产数据库备份，SHA-256 为 `417938ed1dfa393bc4af3c8eda573718d194b4285f80c51d7b5e50fea83a62e5`，并保留旧镜像 rollback tags。

迁移前备份克隆库真实执行 0145→0146，确认两个 partial FlowRun 唯一索引、NodeRun／Artifact 新唯一键、全部受影响表行数保持、临时 `NOBYPASSRLS` 角色下两用户顶层 FlowRun 与顶层 Runtime 集合一致、嵌套记录及嵌套 Runtime 不跨用户可见；0146→0145→0146 往返后 head 与行数仍一致，临时角色和克隆库已清理。正式 migration 退出成功，生产 head 为 `0146_shared_flow_runs`；api、stream-api 健康，worker 与 web 运行，带前缀页面、静态资源、认证 API、FlowRun 深层路由和 FastGPT 根入口通过。生产只读投影确认两个用户看到相同 2 个顶层 FlowRun 和 2 个顶层 Runtime Session，`flowweave` 的 7 条历史嵌套记录仍只归本人，LDAP 用户看到 0 条。Runtime Provider 容器和镜像发布前后不变，未重启或替换；未删除 volume、Workspace 或持久数据。


### FR-570 逐步启动 Runtime 独立事务自阻塞修复 — DONE

依赖：FR-569；独立于 FR-567 的空库历史迁移修复。

范围：修复逐步启动事务先锁定共享父 FlowRun，随后 confirm-start 同步调用独立 Runtime 控制事务再次请求同一行锁，最终 PostgreSQL statement timeout 返回 500 的阻塞。启动命令只在原事务校验并预留逻辑 Runtime Session、Attempt、FlowNode binding 与 START_RUNTIME 任务；物理 generation 在提交后的既有 Worker 生命周期准备。保留交互会话的 active generation 校验、历史 Attempt Runtime 路由、幂等及原子回滚，不提前提交草稿，不增加超时，不修改 schema 或部署配置。

完成：confirm-start 显式使用延迟物理 provisioning 的宿主解析路径，在原 Session 内验证不可变环境／allocation 并取得逻辑 Runtime Session，原子保存 Attempt、PROVISIONING binding 和 START_RUNTIME outbox。保留稳定 binding ID、正式 Conversation 预分配 ID、记录工作目录、历史 Attempt-owned allocation 和交互 active generation fence；既有 Worker 在提交后承担物理 Runtime 准备。没有提前提交草稿、平台自建执行器、数据库迁移、超时放宽或生产部署。

验收：真实 PostgreSQL 16.9 专项 7 passed，覆盖 ACTIVE／STARTING／RECONNECTING 父 Runtime 的启动预留、同一幂等键只生成一个 Attempt／binding／任务、陈旧草稿版本拒绝、配置失败和外层 UoW 整体回滚。行锁用例先由调用方持有父 FlowRun 的 FOR UPDATE，另一独立连接请求同一锁确实触发 57014／statement timeout；保持该锁时，修复后的正式逐步启动函数仍完成并预留会话。专项使用临时独立 PostgreSQL 容器、内部隔离网络和 tmpfs，未发布端口、挂载或读取生产数据；本机仅通过 SSH 转发运行当前源码测试，没有启动本地平台服务。专项夹具仅替换模型选择、事件触发器投递和完整展示投影；禁止物理 Provider／active generation I/O，验证的是启动事务，不替代真实 OpenHands／LLM 或浏览器 E2E。临时数据库容器及网络已按本次标签与名称回收。

既有用户隔离定向回归 10 passed；受影响 Ruff check／format、AST、唯一 Alembic head 0146_shared_flow_runs、任务状态唯一性和 git diff --check 通过。宿主模块 Pyright 0 errors；编排文件定向 Pyright 存在 129 个基线错误，与 HEAD 归档逐项比较后仍为相同 129 个、本次新增 0 个，未宣称整体类型检查通过。代码及进度独立提交；尚未部署或重启生产服务。下一可执行切片为 FR-567。

发布补记：用户授权继续后，从已提交修复 `7d45ff24e0d168efc7fd18a879c7bf355260da9b` 完成 platform 预检；发布前确认平台现用 revision `620b59e52ec6886d69db14a7906c4d5915cd9e3f` 是目标提交的祖先。从最小不可变 git archive 构建 linux/amd64 平台镜像，归档 SHA-256 `3f152d6281c896c0e0c11b2a90372e1c66db6cad2e00ec202a6077d33d33620f`，镜像 ID `sha256:572960555b0934873c1af82ca3bad413cb649303c5da4f0b6cd2e777c2e87a81`，OCI revision 与修复提交一致。服务器侧保留权限受限的数据库备份和旧镜像回滚标签，迁移退出码为 0，数据库仍为唯一 head `0146_shared_flow_runs`；API、stream-api、Worker 同步更新到该镜像，API／stream-api healthy、Worker running。Runtime Provider 的容器和镜像身份不变，远端 Compose／环境文件摘要不变；本次没有更新 Web 或重启既有 Runtime。

发布验收：健康与 readiness 均 200，实际平台源码包含 confirm-start 的延迟物理 provisioning 调用及宿主参数；340 个既有会话的 binding／owner／Runtime Session／正式 Conversation／工作目录身份摘要一致。既有租户 RLS 与会话字段检查通过。公网登录、Agent 深层路由、静态资源、正式 hydration／events、活动目录与根应用均通过；本机已有浏览器在全新登录上下文完成 3 次刷新恢复，API 请求均使用部署前缀，页面脚本错误为 0，4 路并发 events 读取均 200。该样本首轮 hydration 约 1.078 秒，并发读取约 0.273 秒，不外推为所有负载性能。没有启动生产逐步节点或向生产会话发送合成消息；启动行锁／原子预留的行为结论仍以本切片真实 PostgreSQL 专项为依据，实际业务启动由用户重试确认。发布脚本语法、任务状态唯一性、git diff --check 与 staged diff 复核通过。FR-570 已部署；下一可执行切片仍为 FR-567，本轮不开始该切片。


### OPS-06 发布上下文与环境 HOME 缓存容量治理 — DONE

依赖：OPS-03；本次用户明确授权先清理再优化代码和发布流程，不启动独立的 FR-567 空库迁移修复。

清理：完整读取部署说明后以已提交版本、other 范围通过唯一私有目标预检。当前服务器与截图不同：
旧构建 sibling 历史副本仅约 0.27 GiB，现有回滚镜像候选为 0；主要积累来自构建根内几十份独立
上下文、uv 下载缓存及闲置 JetBrains 缓存。只读盘点保护所有容器镜像 revision、最近回滚版本、
挂载／进程 cwd／打开文件引用，以及七天内的发布资产；没有活动包安装、Docker build 或 IDE 进程，
安装目录没有 symlink 依赖 uv 缓存。第一次执行前发现容器身份变化，删除前安全停止；重新盘点确认
76 个候选不变，重新冻结容器与配置摘要后执行。删除 76 个过期构建上下文／源码归档／staging
资产（候选占用 5,090,488,320 bytes），通过原生 uv cache clean 回收三个 HOME 的下载缓存，清理
闲置 IDE 缓存。首次 uv 助手直接挂载缓存根，在内容清空后因挂载点不能删除而返回非零；改为挂载
缓存父目录后再次执行全部成功，未扩大删除范围。实际文件系统可用空间从 97,186,263,040 增至
116,849,328,128 bytes，约释放 18.31 GiB。所有既有容器 ID／image ID、卷清单、Compose／环境文件
摘要一致；api／stream-api／Runtime Provider／PostgreSQL healthy，worker／web running。没有删除
卷、工作区、会话、数据库备份或共享 Docker 存储，也没有重启生产服务。

即时默认值：为三个此前没有自定义 uv 配置的环境 HOME 添加权限受限的 no-cache=true；设置由原生
uv 配置解析器在隔离容器中验证，两个运行中的 HOME 原生 uv cache dir 均返回临时目录。没有改写
已有工具设置、Compose 或环境文件；旧的下载缓存不会因普通 uv 使用继续落回 HOME。

代码：固定 Runtime 镜像构建默认关闭 uv／pip 缓存，平台镜像依赖同步也不保存 uv 下载缓存；
Environment HOME 初始化只排除已知包下载缓存，保留浏览器、已安装工具、既有认证及 HOME 内容。
新建 Setup／Agent Runtime 将 npm cache 放入 1 GiB 上限的临时 tmpfs，并显式注入 uv／pip 无缓存
默认值。已有 Runtime 不因此被 replacement；这些新建容器／固定镜像默认值在后续正式 runtime
发布后生效，本轮未构建或发布平台／Runtime 镜像。

发布流程：新增仓库 dockerignore 和标准 prepare／finish／audit Make 入口。prepare 只从提交取
Dockerfile 所需输入，经 SSH archive 流直接解包，不留下远端 tar 包；同 commit／scope 的上下文
不可覆盖，以受保护 marker 记录源摘要和状态。finish 在相关服务 linux/amd64、同一 OCI revision、
健康及 readiness 校验后才标记成功，保留每个 scope 最近三份成功上下文及当前／容器／回滚／路径
引用版本；未完成上下文至少保留七天，保护集合含无 revision 的旧镜像时继续保护所有未完成目录。
未知旧版目录不自动删除。每次删除前重新读取引用并核对目录身份，单次超过 100 个目录拒绝；随后
使用既有精确 rollback tag 保留工具，未加入共享 BuildKit prune 或数据清理。AGENTS 与部署说明
要求普通发布在路由验收后执行此收尾，Runtime 发布保持独立门禁。

验收：9 项无 DB／Docker 依赖的专项测试通过，覆盖双 scope 保留、引用／迟到引用保护、未知／
符号链接／失败上下文、健康失败前不得标记或删除、最小 Git archive 与路径穿越拒绝、真实 Shell
HOME 复制后的浏览器／工具／既有凭据保留和包缓存排除、Setup／Runtime 临时下载边界。实际 Linux
隔离助手通过 HOME／uv 配置行为探针；服务器原生 Python 3.9.25 成功解包 785,533 bytes 的平台
最小源码流，临时测试目录已回收；Web 源码流为 512,391 bytes。新工具真实只读 audit 成功且候选
为空，未把旧目录自动纳入。Ruff check／format、Python 解析、git diff --check 与任务唯一性通过。
受影响 Docker provider 的 Pyright 为 16 条既有诊断，与独立 HEAD 文件逐项按 rule／message 比较
一致，新增 0，不声称整体类型检查通过。正式源码 Alembic 唯一 head 仍为 0146_shared_flow_runs。
未运行本次无关的数据库迁移、完整构建或业务 E2E；下一可执行重构切片仍为 FR-567。

### FR-571 空库 0095 Artifact 租户字段重复迁移修复 — DONE

依赖：FR-567。

范围：取证早期 live ArtifactVersion schema 提前引入 owner_user_id、导致 0095 重复建列的来源，固定其历史表结构并验证空库通过 0095、失败回滚和既有记录保留。不改已记录 revision，不将后续其他独立历史迁移错误混入；继续向 head 取证，新的独立阻塞另拆切片，沿用远端隔离验收、不在本地部署的约束。

完成：对照初始提交 `bac0516a`，将 0004 的 artifact_versions 与 attempt_input_bindings 两张表固定为原始十五／五字段、唯一键、内容／大小检查、索引和原始 FK；不再通过 live ORM 提前创建 0082 consumer_node_key、0095 owner_user_id、0103 runtime_completion_event_id 或未来用户内唯一键。保留 0082／0095／0103 原正式迁移入口，0088 仍按正式架构移除业务外键。不修改 revision／down_revision、不放宽 0095 的重复字段检查、不处理其他能力表。

验收：以已提交基线 `766a4b33`、other 范围通过远端预检，使用现有平台依赖、当前源码与独立内部网络／tmpfs PostgreSQL 执行新 migration_artifact_check.py，八项通过。覆盖 0004 写 revision 前失败的两表／版本原子回滚、空库原始结构、0004 降级／升级、真实链到 0094 不提前含租户／Runtime 字段、原样 0095 Artifact／Binding _add_owner 的回填／索引／强制 RLS 故障回滚和重试、NOBYPASSRLS 临时角色下本人可读／另一 owner 不可读／控制 bypass 可读，以及已执行 0004 后不会重放建表并保留原产物／绑定全部历史字段、非空 JSON 和 node locator。FR-566 与 FR-567 各七项回归同样通过，总计二十二项。夹具按真实 0094 结构植入样本，未改其他迁移来迁就测试；历史外键断言区分原始 0004 和 0088 的正式移除。临时数据库／角色、容器和网络均已回收，未发布端口、挂载生产目录或连接生产数据库，未启动本地服务／重启现有生产服务。

验收边界：未修复 0004 的对照真实复现 0095 artifact_versions.owner_user_id 重复；修复后真实全链越过 Artifact／Binding，继续在同一 0095 的 capability_imports.owner_user_id 以 DuplicateColumn／42701 失败。因其他表存在独立历史漂移，本切片的 0095 成功验证明确只针对原样正式 _add_owner 的两个表 DDL，未记录／stamp 0095，不能替代完整 revision 或空库 head 验收；原要求的完整链通过条件由后续独立 FR-572 继续处理。本次新脚本 --probe-head 仍真实执行全链并传播失败。Ruff check／format、AST、唯一 Alembic head `0146_shared_flow_runs`、任务状态唯一性、diff 与 staged diff 复核通过。本切片独立提交，未构建／发布生产镜像；下一可执行切片为 FR-572。

### OPS-07 原生 Linux 定时容量维护 — DONE

依赖：OPS-06。本次用户明确要求在服务器安装定时清理；与历史迁移修复独立。

范围：固定提交的服务器本地 systemd 每日清理受管发布上下文和精确 rollback tags，复用现有路径／
版本引用保护及发布锁；不清理 HOME、共享 BuildKit、卷、工作区、会话或备份，不重启生产服务。
完成：固定实现提交 `2759ae4b3561b6d9d2cfb41ca478c059905d898c` 的原生 systemd 服务及每日
Asia/Shanghai 03:30 timer 已安装并 enabled／active；首次和同提交重复安装的真实服务均成功，
apply 报告候选为零。脚本与 unit SHA-256 匹配提交，owner-only 路径配置不含连接凭据。
修复旧引用规则将 cwd `/`／构建根祖先当作全部上下文引用的问题，保留真实文件和挂载保护；
安装入口分隔与原生 systemd 初装 reset-failed 两项兼容问题已修正，失败阶段恢复此次任务并未启用。

验收：18 项定向无 DB／Docker 依赖测试、Ruff check／format、diff 与任务唯一性通过；服务器
原生 Python 3.9 在独立五目录 fixture 中审计出两份并实际仅删除最旧两份、保留最近三份，测试资产
已回收。所有生产容器／镜像身份、卷清单、Compose／env 摘要一致，常驻服务运行／健康，两 API
health／readiness 通过。未发布平台或 Runtime 镜像、未重启生产服务、未删除持久数据或共享缓存。
详细范围及安装复验见 docs/storage-maintenance.md；下一独立重构切片 FR-571，本次不开始。

### FR-572 空库 0095 CapabilityImport 租户字段重复迁移修复 — DONE

依赖：FR-571。

范围：取证 capability_imports 的早期 live ORM 建表提前引入 owner_user_id 的来源，固定该历史结构，验证正式租户回填、失败回滚与既有记录保留；继续探测空库全链，遇到其他独立历史表漂移继续拆分。不得将部分 DDL 成功宣称为完整 0095／head 通过，不改已记录 revision，沿用远端隔离验收且不在本地部署。

完成：对照初始提交 `bac0516a` 的 CapabilityImport，将 0006 从 live ORM metadata 建表改为显式十二字段历史 DDL，保留 state 检查、主键、唯一 token_digest 索引及 content_hash／state／expires_at 索引；0095 仍负责原样添加 owner_user_id、回填固定历史 owner、设置非空／索引和强制 RLS。不修改 revision／down_revision，不让租户迁移静默跳过重复字段，已执行 0006 的数据库不会重放建表。

验收：以已提交基线 `af923c42`、other 范围通过远端预检，在无生产挂载／无发布端口的独立内部网络与 tmpfs PostgreSQL 执行当前源码。新 migration_capability_import_check.py 八项通过：0006 写 revision 前故障的表／版本整体回滚、历史结构、降级／升级、真实链到 0094 保留 VALIDATED／EXPIRED 两类导入全部原字段（非空 JSON、consumed_at、token 和时间戳）、原样 0095 _add_owner 的失败回滚及重试、固定 owner 回填／非空／索引／强制 RLS、NOBYPASSRLS 角色下本人可读／其他 owner 不可读／控制 bypass 可读，以及已执行 0006 后不重放建表。FR-566／FR-567／FR-571 的二十二项回归同样通过，总计三十项。该导入样本不覆盖 COMMITTED 内容重编译，不将其外推为所有能力导入迁移。临时数据库／角色和此次标签的容器／网络均已回收；未连接生产数据库、启动本地服务或重启生产服务。

完整链边界：未修复 0006 的对照真实复现 0095 capability_imports.owner_user_id 重复；修复后同一真实全链越过该表，在 flow_edges.owner_user_id 以 DuplicateColumn／42701 失败，独立登记 FR-574。本专项对 0095 成功的结论仅限原样 _add_owner 的 CapabilityImport DDL，不记录／stamp 0095；--probe-head 仍执行完整真实链并传播失败，不能声称空库到 head 通过。Ruff check／format、AST、唯一 Alembic head `0146_shared_flow_runs`、任务状态唯一性及 diff／staged diff 复核通过。本切片独立提交，未构建或发布生产镜像；下一可执行切片 FR-574。

### FR-573 已有会话续发正式用户身份认领 — DONE

依赖：现有正式 cursor／parent_id 协议；与 FR-572 的历史迁移工作独立。

范围：修复已创建会话将正式用户事件 suppression 后造成的渲染父链断开。保留提交 ID、正式 event.id 和稳定 renderKey，不重复气泡、不按正文猜关联；覆盖正式事件早于 POST 确认与晚于确认，以及 WebSocket／REST 回补和刷新后的同轮过程／最终回复归属。仅 Web，不混入事件回补节奏、服务端或 Runtime 改动。

完成：已创建会话不再把当前页用户气泡设为永久 localOnly，也不 suppression 正式用户事件。POST 返回 cursor 后按提交 ID 与 binding 认领正式 event.id；原 renderKey 同时用于轮次和用户 Fragment，使正式事件补全时保留同一气泡 DOM。正式用户事件早于 POST 确认时，REST 和 WebSocket 同样暂缓展示尚未认领的用户气泡，确认后恢复正式父链，不按重复正文猜关联。提交交接期间，上一轮完成事件不得提前关闭新轮次的运行展示与流订阅。

验收：新增三项真实 Chromium／Playwright 定向回归覆盖 stream-before-ack、rest-before-ack 和 rest-after-ack，包含前后两轮相同正文、单次 POST、用户气泡／轮次 DOM 不重建、同轮 Tool／Result／MESSAGE、丢失最终 WS 帧及 stream_closed 后的 REST 正式回补，以及刷新后相同归属。旧源码先在正式用户身份断言真实失败；修复后新增三项、既有接受确认／跨会话迟到响应／首条消息路由三项均通过（六项累计）。更新旧测试将永久 pending-user 预期改为正式身份认领；提交期间保持暂停入口而非上一轮发送入口。受影响 ESLint、Web TypeScript typecheck、git diff --check、任务状态唯一性及源码 Alembic 唯一 head 0146_shared_flow_runs 通过。API／Runtime 与模型调用由测试路由替身提供，该验收不等于真实 LLM 或线上发布验收；未部署或重启生产服务。回补调度节奏与 TaskTracker 提示分类不纳入本切片。原暂存历史迁移改动保留，本切片独立提交后停止；下一独立历史迁移切片仍为 FR-572。

发布补记（2026-10-13）：用户授权后，以固定源码提交 `f81ea367fc70b84673d46dd9e7d3b98cbb44ba25` 完成 web 预检与受管最小上下文 prepare；归档 SHA-256 为 `c9e0c79a4e712c31fdcbb71894a3de5cfaacc22edf92590b82a0c145da47666f`。构建并核验 linux/amd64 Web 镜像 `sha256:5f38840c93d769bfe05a1e5e4f1d2b90e4d82d8a4627cd0110a6df581a60188d`，OCI revision 与修复提交一致，旧镜像保留回滚标签。首次辅助脚本错误地捕获成功 SystemExit 并触发回滚；公网资源复核发现仍为旧 bundle 后，将异常分支限定为 Exception，重新核验唯一目标、配置和服务身份，再从同一已构建镜像完成切换。脚本退出后的独立服务器检查与公网 HTML 均确认新资源 `index-BGffAp2w.js`，未将第一次脚本的成功输出当作最终发布证据。

公网页面、Agent 深层路由、实际静态资源、认证 API 和根应用均通过；全新 Chrome 验收窗口加载新 bundle，观测到 25 个带部署前缀 API 请求、0 个无前缀请求。API 与 stream-api 的 health／readiness 均为 200。独立测试会话连续两轮真实续发无需刷新即可显示最终回复，第二轮结束后发送入口恢复；首轮按 POST cursor 核验同轮用户气泡／过程组／正式回复各一个、pending-user 为零、页面错误为零。第二轮以实际页面正文与发送控件恢复验收，未外推全部模型／会话场景。API、stream-api、Worker、Runtime Provider 的容器／镜像身份与服务器 Compose／环境摘要保持一致。remote-release-finish 成功，保留每 scope 最近三份成功上下文及引用版本，本次回收候选为空；未进行数据库迁移、Runtime 发布或数据清理。本次仅发布 Web；原暂存历史迁移改动保留。

### FR-574 空库 0095 FlowEdge 租户字段重复迁移修复 — DONE

依赖：FR-572。

范围：取证 0002 的 live FlowEdge schema 提前包含 owner_user_id 的来源，固定 flow_edges 历史结构，验证正式租户回填、失败回滚、原控制边身份与记录保留。继续探测真实空库全链，其他独立历史表漂移另拆切片；部分 DDL 验收不代替完整 0095／head，通过远端隔离数据库验证且不在本地部署。

完成：对照初始提交 `bac0516a`，0002 的 FlowEdge 改用显式五字段历史 DDL，保留 flow_id 索引、flow／source／target／position 唯一键，以及原 Flow Definition／两端 FlowNode 的 CASCADE FK。保留原表创建／删除顺序，其余 0002 表本轮不改变；0088 继续按正式历史移除业务外键，0095 继续原样添加租户字段。不修改 revision／down_revision，不放宽租户重复字段检查，已执行 0002 的数据库不会重放历史建表。

验收：以已提交基线 `27256495`、other 范围通过远端预检，在独立内部网络／tmpfs PostgreSQL 上执行当前源码，无生产目录挂载和发布端口。新 migration_flow_edge_check.py 八项通过：0002 写 revision 前故障的表／版本原子回滚、FlowEdge 五字段／索引／三个 FK 历史结构、降级／升级、真实链到 0094 保留两条控制边全部身份及 position（2、7）、原样 0095 _add_owner 故障整体回滚／重试、固定 owner 非空回填／索引／强制 RLS、NOBYPASSRLS 角色的 owner 隔离与控制 bypass，以及已执行 0002 后不重放建表。既有四组回归三十项通过，总计三十八项。夹具为仍保持 live schema 的 FlowNode 显式提供其既有 owner，不修改该表或跨过正式迁移；早期插入的控制边在完整真实历史迁移到 0094 后逐字段保持。临时数据库／角色和本次标签的容器／网络全部回收，未连接生产数据库、启动本地服务或重启生产服务。

完整链边界：未修复 0002 的对照真实复现 0095 flow_edges.owner_user_id 重复；修复后同一真实全链越过 FlowEdge，继续在 flow_nodes.owner_user_id 以 DuplicateColumn／42701 失败，独立登记 FR-575。专项仅单独调用原样 0095 FlowEdge _add_owner，不记录／stamp 0095，不能代替完整 revision／空库 head 验收；--probe-head 仍执行真实链并传播后续错误。Ruff check／format、AST、唯一 Alembic head `0146_shared_flow_runs`、任务状态唯一性及 diff／staged diff 复核通过。本切片独立提交，未构建或发布生产镜像；下一可执行切片为 FR-575。

### FR-575 空库 0095 FlowNode 租户字段重复迁移修复 — DONE

依赖：FR-574。

范围：取证 0002 的 live FlowNode schema 提前引入 owner_user_id 的来源，固定 flow_nodes 历史结构，验证节点身份／配置／位置保留与正式租户回填、RLS、失败回滚。更新受影响的 FlowEdge 专项夹具适配历史节点结构；继续探测全链，其他独立历史表错误另拆切片。部分 DDL 验收不能替代完整 0095／head，不改已记录 revision，沿用远端隔离验收且不在本地部署。

完成：对照初始提交 `bac0516a`，将 0002 的 FlowNode 改用显式八字段历史 DDL，保留节点实例唯一键、flow_id 索引、Flow Definition CASCADE 和 NodeAsset RESTRICT FK；flow_nodes／flow_edges 仍按原顺序建表和反序降级，剩余 GatePolicy 本轮不改。0095 继续原样添加 owner，0088 继续正式移除业务外键，不修改 revision／down_revision。FlowEdge 夹具不再依赖提前创建的节点 owner，改为先创建真实 NodeAsset，再以原始节点字段和正式 FK 插入两端节点；没有跳过或伪造历史外键。

验收：以已提交基线 `5f82eb89`、other 范围通过远端预检，独立内部网络／tmpfs PostgreSQL 实跑新 migration_flow_node_check.py 八项通过，覆盖 0002 写 revision 前故障的建表与版本回滚、FlowNode 八字段／索引／两个历史 FK、降级／升级、真实链到 0094 保留节点身份／资产引用／alias／坐标（13、-7）／嵌套 JSON、原样 0095 _add_owner 故障回滚／重试、固定 owner 非空回填／索引／强制 RLS、NOBYPASSRLS 角色的用户隔离与控制 bypass，以及既有 0002 不重放建表。更新后的 FlowEdge 八项回归及其余三十项回归通过，总计四十六项。临时数据库／角色和此次标签的容器／网络全部回收，无生产目录挂载／发布端口，未连接生产数据库、启动本地服务或重启生产服务。

完整链边界：未修复 0002 的对照真实复现 0095 flow_nodes.owner_user_id 重复；修复后同一真实全链越过 FlowNode，继续在 flow_port_mappings.owner_user_id 以 DuplicateColumn／42701 失败，独立登记 FR-576。本专项只单独调用原样 0095 FlowNode _add_owner，不记录／stamp 0095，不能替代完整 revision／空库 head 验收；--probe-head 仍真实执行全链并传播失败。Ruff check／format、AST、唯一 Alembic head `0146_shared_flow_runs`、任务状态唯一性及 diff／staged diff 复核通过。本切片独立提交，未构建或发布生产镜像；下一可执行切片为 FR-576。

### FR-576 空库 0095 FlowPortMapping 租户字段重复迁移修复 — DONE

依赖：FR-575。

范围：取证 flow_port_mappings 的历史 live ORM 建表提前引入 owner_user_id 的来源，固定原始端口映射结构，验证映射身份／字段／版本配置保留及正式租户回填、RLS、失败回滚。继续探测真实空库全链，其他独立历史表错误另拆；部分 DDL 不替代完整 0095／head，不改已记录 revision，沿用远端隔离验收且不在本地部署。

完成：对照引入 0010 的提交 `76fa89dc`，FlowPortMapping 改为显式六字段历史 DDL，保留目标输入唯一键、flow_id 索引、Flow Definition／两端 FlowNode 的 CASCADE FK。0010 的其余历史动作和 downgrade 保持，0095 仍原样添加 owner；不修改 revision／down_revision，不静默跳过重复字段，已执行 0010 的数据库不会重放建表。该表历史上没有独立版本配置列，本切片按真实六字段验证映射身份和输入输出字段。

验收：以已提交基线 `f1b72052`、other 范围通过远端预检，在无生产挂载／发布端口的独立内部网络／tmpfs PostgreSQL 执行当前源码。新 migration_flow_port_mapping_check.py 八项通过，覆盖 0010 写 revision 前故障的表／版本原子回滚、六字段／索引／三个历史 FK、降级／升级、真实链至 0094 保留两条映射的 id／flow／两端节点／输出输入字段、原样 0095 _add_owner 回滚／重试、固定 owner 非空回填／索引／强制 RLS、NOBYPASSRLS owner 隔离及控制 bypass、已执行 0010 后不重放建表。既有六组四十六项回归通过，总计五十四项。夹具沿用真实 NodeAsset／FlowNode／FlowEdge 插入映射，临时数据库／角色和此次标签容器／网络全部回收；未连接生产数据库、启动本地服务或重启生产服务。

完整链边界：未修复 0010 的对照真实复现 0095 flow_port_mappings.owner_user_id 重复；修复后同一真实全链越过该表，在 gate_evaluations.owner_user_id 以 DuplicateColumn／42701 失败，独立登记 FR-577。专项对 0095 的成功结论仅限单独调用原样 FlowPortMapping _add_owner，不记录／stamp 0095，不替代完整 revision／空库 head；--probe-head 仍真实执行全链并传播后续错误。Ruff check／format、AST、唯一 Alembic head `0146_shared_flow_runs`、任务状态唯一性和 diff／staged diff 复核通过。本切片独立提交，未构建或发布生产镜像；下一可执行切片 FR-577。

### FR-577 空库 0095 GateEvaluation 租户字段重复迁移修复 — DONE

依赖：FR-576。

范围：取证 0005 的 live GateEvaluation schema 提前引入 owner_user_id 的来源，固定 gate_evaluations 历史结构，验证门禁审计身份／决策／结果保留和正式租户回填、RLS、失败回滚。继续探测全链，其他独立表漂移另拆；部分 DDL 不代替完整 0095／head，不改已记录 revision，沿用远端隔离验收且不在本地部署。

完成：对照初始提交 `bac0516a`，0005 的 GateEvaluation 使用显式十三字段历史 DDL，保留 attempt_id 索引、attempt／policy／stage／evaluation_attempt 唯一键和 NodeAttempt CASCADE FK；0095 owner 与 0104 candidate_output_set_id 不再提前创建。保留其余 BackgroundTask／RunEvent live 建表边界和原表顺序，本轮不改；0088 继续正式移除业务外键，0095／0104 仍按正式迁移引入字段。不修改 revision／down_revision，不跳过重复字段；已执行 0005 的数据库不会重放建表。

验收：以已提交基线 `dee05684`、other 范围通过远端预检，在独立内部网络／tmpfs PostgreSQL 使用当前源码实跑新 migration_gate_evaluation_check.py 八项通过：0005 写 revision 前故障的表／版本原子回滚、十三字段／唯一键／索引／FK 历史结构、降级／升级、真实空链至 0094 不提前含 owner／候选输出字段、原样 0095 _add_owner 的失败回滚／重试、非空固定 owner 回填／索引／强制 RLS、NOBYPASSRLS 角色的 owner 隔离与控制 bypass、既有 0005 不重放建表。审计夹具在正式 0094 schema 植入关联合法 Attempt 的 FAIL／PASS 两条记录，完整比较十三个历史字段，包括决策、嵌套结果 JSON、日志、非空错误码和创建时间；不将此夹具外推为有审计记录的完整早期历史链迁移。既有七组五十四项回归通过，总计六十二项。临时数据库／角色及此次标签容器／网络全部回收，无生产挂载／发布端口，未连接生产数据库、启动本地服务或重启生产服务。

完整链边界：未修复 0005 的对照真实复现 0095 gate_evaluations.owner_user_id 重复；修复后同一真实全链越过该表，在 gate_policies.owner_user_id 以 DuplicateColumn／42701 失败，独立登记 FR-578。专项的 0095 成功结论只限单独调用原样 GateEvaluation _add_owner，不记录／stamp 0095，不替代完整 revision／空库 head；--probe-head 仍执行真实链并传播后续错误。Ruff check／format、AST、唯一 Alembic head `0146_shared_flow_runs`、任务状态唯一性及 diff／staged diff 复核通过。本切片独立提交，未构建或发布生产镜像；下一可执行切片 FR-578。

### FR-578 空库 0095 GatePolicy 租户字段重复迁移修复 — DONE

依赖：FR-577。

范围：取证 0002 的 live GatePolicy schema 提前引入 owner_user_id 的来源，固定 gate_policies 历史结构，验证门禁配置／唯一位置／超时约束保留与正式租户回填、RLS、失败回滚。继续探测真实全链，其他独立历史表漂移另拆；部分 DDL 不代替完整 0095／head，不改已记录 revision，沿用远端隔离验收且不在本地部署。


完成：GatePolicy 固定为初始 `bac0516a` 的九字段、唯一位置、timeout_seconds > 0 检查、FlowNode CASCADE FK 和 flow_node_id 索引；0002 全部表至此均使用历史 DDL，移除其 live ORM 导入。不改 revision／down_revision，0095 仍原样添加 owner。用户本轮要求完成全部切片后停止，后续仍逐项独立提交后继续。

验收：基线 `291a114c` 的 other 预检通过，远端独立内部网络／tmpfs PostgreSQL 九项专项通过：0002 故障回滚、九字段／FK／索引、降级／升级、实际 UPDATE timeout=0 被约束拒绝、真实链至 0094 的两条配置／启用标记／位置／timeout／嵌套 JSON 保留、原样 0095 owner 回填／RLS 的失败回滚和重试、NOBYPASSRLS owner 隔离／bypass、既有 0002 不重放。既有六十二项回归通过，总计七十一项。对照复现 gate_policies.owner_user_id 重复；修复后全链继续在 human_actions.owner_user_id 重复处以 42701 失败，拆 FR-579。专项只执行该表原样 _add_owner，不记录或 stamp 0095，不宣称全链通过。临时库／角色／容器／网络回收，无生产挂载／端口／数据库连接／服务重启。Ruff、AST、唯一 0146 head、状态唯一性及 diff／staged diff 通过；未发布生产镜像。

### FR-579 空库 0095 HumanAction 租户字段与幂等约束历史修复 — DONE

依赖：FR-578。

范围：固定 0003 HumanAction 原始结构、全局幂等唯一键和历史 FK；验证原样 0095 owner 回填及用户内幂等唯一键切换、RLS、失败回滚与审计记录保留。其他独立表漂移另拆，继续探测真实全链，部分 DDL 不代替完整 revision／head；隔离验证且不在本地部署。


完成：HumanAction 固定为初始 `bac0516a` 八字段、三个 CASCADE FK／索引和原始 human_actions_idempotency_key_key，0003 不再导入 live ORM。0095 正式添加 owner 并将全局幂等转换为 uq_human_action_owner_key；不改 revision，不提前带入租户约束。

验收：`8b6b2fb7` 的 other 预检通过，隔离 PostgreSQL 九项专项及既有七十一项回归通过（总计八十项）。覆盖 0003 故障回滚／历史结构／往返、真实空链至 0094、原样 _add_owner 及 _scope_business_uniques 中 HumanAction 元数据子集的回填／唯一键转换／RLS 回滚和重试、审计八字段保持、普通角色 owner 隔离、同 owner 重复幂等键拒绝／另一 owner 同键允许、既有 0003 不重放。样本在 0094 植入；唯一键 helper 仅临时选择该表原样元数据并恢复，不改 migration 或记录／stamp 0095，不等同完整 revision 验收。未修复对照复现 human_actions.owner_user_id 重复，修复后真实全链继续在 run_events.owner_user_id 以 42701 失败，拆 FR-580。测试资产全部回收，无生产连接／挂载／端口或服务重启；Ruff、AST、唯一 0146 head、状态唯一性、diff／staged diff 通过，未部署生产。

### FR-580 空库 0095 RunEvent 租户字段历史修复 — DONE

依赖：FR-579。

范围：固定 0005 RunEvent 原始结构、BIGSERIAL cursor 和索引，验证事件审计记录／cursor 保留、原样 0095 owner 回填／RLS／故障回滚；继续探测真实全链，其他独立表漂移另拆。隔离数据库验证，不改 revision，不用部分 DDL 代替完整 head。


完成：RunEvent 固定为初始 `bac0516a` 七字段、BIGSERIAL cursor、flow CASCADE FK 和原四个查询索引，0095 owner 不再提前创建。其余 BackgroundTask 本轮不改，revision／down_revision 不变。

验收：`70e92695` other 预检通过，隔离 PostgreSQL 九项专项与既有八十项回归通过（八十九项）。验证 0005 回滚／结构／往返／真实空链至 0094、原样 owner 回填／RLS／故障回滚、两条事件七字段／cursor／JSON／时间戳保持、新插入由实际数据库 sequence 生成大于既有 cursor 的值、原迁移不重放。样本在 0094 植入，不记录／stamp 0095、不伪造 cursor。对照复现 run_events owner 重复，修复后真实全链在 background_tasks.owner_user_id 以 42701 失败，拆 FR-581。测试资产已回收，无生产连接／挂载／端口或重启；Ruff、AST、唯一 0146 head、状态与 diff／staged diff 通过，未部署生产。

### FR-581 空库 0095 BackgroundTask 租户字段与队列索引历史修复 — DONE

依赖：FR-580。

范围：固定 0005 BackgroundTask 原字段、幂等唯一键、lease／attempt 检查及原索引，后续 owner／用户内幂等与 0113／0131 队列索引归其正式迁移。验证真实 0094→0095、回滚／重试／任务记录保留和全链至 head；若其他独立阻塞另拆。禁止给全局 Worker 任务账本错误加 RLS，不改 revision，隔离验证且不在本地部署。


完成：BackgroundTask 使用初始 `bac0516a` 十六字段、全局幂等唯一键、非负 lease_generation／attempts 检查及四个索引，0005 完全脱离 live ORM。0095 owner／用户内幂等、0113 terminal_updated_at 和 0131 claim_ready 由原正式迁移创建，不提前带入；全局 Worker 账本不加 RLS。revision 不变。

验收：`0889d2cf` other 预检通过，隔离 PostgreSQL 十二项专项、既有八十九项回归和独立空库 head 共 102 项通过。包括 0005 三表／revision 故障原子回滚、十六字段／索引／约束、往返、实际负计数拒绝、从早期植入 PENDING／RUNNING 任务实跑至 0094 的全字段保持、完整正式 0094→0095 写 revision 前故障回滚（users、owner 回填、唯一键均撤回）、完整重试及 downgrade／upgrade、同 owner 同键拒绝／跨 owner 同键允许、NOBYPASSRLS 角色在不同当前用户下仍全局可读且无 RLS、有任务库到真实 head 后原十六字段保持且两项后期索引按原迁移生成、当前 head 重跑保持。未修复对照复现 background_tasks owner 重复，修复后独立空库真实完整链至 `0146_shared_flow_runs` 成功，无新阻塞。不 stamp、不跳迁移、不捕获独立失败为通过。测试资产全部回收，无生产连接／挂载／端口或重启；Ruff、AST、唯一 head、状态与 diff／staged diff 通过，未部署生产。

### FR-582 历史迁移完整链与跨表审计记录保留最终验收 — DONE

依赖：FR-566、FR-567、FR-571、FR-572、FR-574 至 FR-581 全部 DONE。

范围：将节点／映射／能力导入／产物／人工操作／事件／门禁／任务样本合并到同一隔离 0094 数据库，真实完整 0095 故障回滚／重试／降级升级及到当前 head，逐字段核对全部既有业务与审计记录；独立空库到 head，对账全部剩余切片状态。验证不改产品源码，不使用生产克隆数据，不代替 Runtime／LLM／浏览器 E2E。


完成与验收：以固定基线 `bf113d5c`、other 范围通过预检，远端独立内部网络／tmpfs PostgreSQL 实跑新 migration_chain_check.py 七项通过。单库同时植入 17 张业务／审计表（Flow Definition／Run／Snapshot、NodeRun／Attempt、NodeAsset／FlowNode／Edge／PortMapping／GatePolicy、Artifact／Binding、HumanAction／RunEvent／GateEvaluation、CapabilityImport、BackgroundTask）的非空样本，冻结其真实 0094 全部原字段与行快照。完整正式 0095 写 revision 前注入故障后所有 17 表原列类型／默认值／索引／约束／RLS／策略／行和 revision 恢复，users 表撤回；完整重试后所有原字段逐项一致，NOBYPASSRLS 角色下本人全部可读、其他 owner 均不可读（全局 BackgroundTask 仍可读），控制 bypass 可读。完整 0095 downgrade／upgrade 后原字段继续保持；含混合样本的真实链至 `0146_shared_flow_runs` 后 17 表所有原字段逐项一致，Alembic 容量为 128，当前 head 重跑保持。另一个独立空库经原始完整链到同一 head 成功。未用 helper 子集、stamp、伪 revision 或绕过失败。

首轮最终夹具复用仅供早期 0002 的 FlowEdge seed，因真实 0094 已移除 lark_root_folder_url 而失败；最终脚本改为按正式 0094 schema 植入节点／边，没有修改迁移来迁就夹具，重跑七项全部通过。临时数据库／角色和本次标签的容器／网络已回收，无生产挂载／发布端口／生产数据库连接／服务重启。此前 FR-581 的十二项、八十九项回归及独立空库 head 共 102 项已通过，本轮增加七项跨表最终验收；证据只对应历史迁移与数据库契约，不代替 Runtime／模型／浏览器 E2E，也没有发布生产镜像。

收尾：受影响 Ruff check／format、Python AST、唯一 Alembic head、git diff --check、staged diff 和任务状态清点通过。当前清单 177 个表格状态均 DONE，552 个带状态切片标题均 DONE，无 CURRENT／READY／PENDING／BLOCKED；前部下一切片指针收口为 NONE。用户要求全部切片实现后停止，本轮 FR-578 至 FR-582 分别独立提交，至此无下一可执行切片；不自动部署或开始其他产品工作。

### FR-583 FlowRun Runtime 协议档位静态路由骨架 — DONE

依赖：FR-582。

范围：为 FlowRun Runtime Session 及其每一代 Runtime Generation 增加不可变的、服务端治理的
`protocol_profile`；初始唯一档位为 `OH_FW_V1`。新增由编译代码静态维护的 profile→adapter
注册表，未知档位必须拒绝，禁止数据库配置 URL、请求模板、动态导入或“最新版本”回退。本切片不新增
第二个 OpenHands 适配器，不迁移既有 Conversation 调用点，不改变现有 V1 HTTP 语义，也不部署或构建镜像。
未显式指定 profile 的既有 Session 校验只读取其已持久化的值；因此未来默认档位更新不会让旧 FlowRun
在继续创建 NodeRun 时被重解释为新档位。

完成：`flow_run_runtimes` 和 `runtime_generations` 均以非空、受数据库检查约束的
`protocol_profile` 保存 `OH_FW_V1`，历史行迁移回填为该唯一已发布静态契约。Runtime Session 首次
创建冻结当前默认档位；后续没有显式档位的 ensure 操作只保留 Session 已持久化的档位，因此未来 V2
默认值不会重解释旧 FlowRun。每一代 Runtime Generation 复制并校验父 Session 的档位。编译代码中的
只读注册表目前唯一注册 V1；未知档位以 `RUNTIME_PROTOCOL_PROFILE_UNSUPPORTED` 失败，V1 暂时
原样绑定既有 `RuntimePort`，没有新增动态配置解释或请求开销。

验收：受影响 Python `py_compile`、Ruff format/check、静态 V1 绑定／未知档位失败闭合断言、唯一
Alembic head `0147_flow_run_runtime_protocol_profile`、`git diff --check` 和任务状态唯一性通过。
新增 pytest 与既有 Runtime replacement 回归均受仓库全局 autouse Testcontainers PostgreSQL fixture
阻断：本机 Docker socket 不存在，测试未进入断言，未记为通过。未执行迁移 upgrade/downgrade、未部署、
未构建镜像或运行 Runtime。完整 Runtime 路由调用点迁移、V2 适配器和新 Runtime Release 到 profile 的
显式选择留待后续独立切片。

### FR-584 Environment Version 协议档位冻结 — DONE

依赖：FR-583。

范围：将 FlowRun Runtime protocol profile 冻结到不可变的 Environment Version，并使新建 FlowRun、
自动运行、节点会话预留、Runtime 供应与恢复路径显式从该 Version 传入 profile。历史 Environment
Version 回填为 `OH_FW_V1`。本切片不改变任何 Conversation HTTP 调用点，不新增 V2 adapter，不从
manifest 或全局 source commit 猜测 profile，也不部署或构建镜像。

完成：`EnvironmentVersion.runtime_protocol_profile` 现在是不可变的、受数据库 V1 allow-list 约束的
静态 adapter family 选择；发布新 Environment Version 时显式冻结当前支持的 `OH_FW_V1`，历史 Version
由 `0148_environment_runtime_protocol_profile` 回填为相同值。Environment Version DTO 会投影该字段，
READY Version 引用和重复发布均 fail-closed 校验其支持性。所有新建 FlowRun、自动运行、节点会话预留与
Runtime 供应入口显式从 Environment Version 传入 profile；已有 Runtime Session 的观测／恢复路径继续
使用自身已冻结的 profile，因此旧 FlowRun 后续创建 NodeRun 或替换 Runtime 时不会转向控制面的最新
默认值。Runtime Provider 拒绝没有 profile 的持久 FlowRun／Node Attempt Runtime；临时 Runtime 不受
影响。新增 API 回归断言 Environment Version 与首个 FlowRun Runtime Session 的 profile 一致，并让
既有 Provider retry 回归显式传入冻结的 Runtime identity/profile。

验收：受影响 Python `py_compile`、Ruff format/check、Environment Version → Runtime Session/Provider
静态 profile 传递断言、唯一 Alembic head `0148_environment_runtime_protocol_profile`、`git diff --check`
与任务状态唯一性通过。定向 `pytest`（静态 profile、空 FlowRun 后启动节点、Provider transient retry）
均在仓库全局 autouse Testcontainers PostgreSQL fixture 初始化阶段因本机 Docker socket 不存在而失败，
未进入测试断言，未记为通过；未执行迁移 upgrade/downgrade、未部署、未构建镜像或运行 Runtime。
Conversation HTTP 调用点通过 `runtime_for_flow_run_protocol_profile(session.protocol_profile, runtime)` 的
实际适配、V2 adapter/兼容矩阵，以及数据库迁移实跑和全链 Runtime/E2E 留待后续独立切片。

### OpenHands 1.54 上游基线采用（2026-10-15）

以下切片采用已经合并 upstream `main` 至 `f0206428306db687ac9c8d833ece4fb82b015eba` 的 FlowWeave
`baseline` commit `ae178d86f4e0e268cf31f8f9c5deda892f4ebf12`。既有 `OH_FW_V1`、已发布
Environment Version、Runtime Session 和 Generation 必须继续按其冻结契约运行；所有新行为以附加的
`OH_FW_V2` 及受版本冻结的 Environment Version 显式选择，不能通过“最新 Runtime”或 source commit
猜测。每个切片完成后独立提交，下一切片只在前一切片提交成功后开始。

### FR-585 冻结 OpenHands 1.54 基线来源身份 — DONE

依赖：FR-584。

范围：以 `ae178d86f4e0e268cf31f8f9c5deda892f4ebf12` 生成可复现、单根目录的不可变源码归档，冻结其
SHA-256、upstream parent `f0206428306db687ac9c8d833ece4fb82b015eba` 与四个 `1.54.0` 包版本。原子更新
source lock、provenance、Runtime Docker 构建输入、依赖锁、contract identity、平台共享身份、smoke
版本与来源架构断言；不得改变 V1 适配、Conversation 路由、产品行为或部署。

验收：安全 source fetch 能从锁定 archive 解包并校验四包版本；source lock/provenance/archive、Docker、
domain identity、依赖锁和静态断言互相一致；受影响 Python/JSON/Docker/lock 文件可解析、`git diff
--check` 及唯一切片状态核对通过。实际镜像 contract、数据库迁移、Runtime 或 E2E 留待后续验收切片。

完成：从 FlowWeave `baseline` merge commit `ae178d86f4e0e268cf31f8f9c5deda892f4ebf12` 以固定 prefix
归档得到 `infra/openhands/vendor/openhands-source-ae178d86f4e0e268cf31f8f9c5deda892f4ebf12.tar.gz`，SHA-256
为 `cb6e47a264d2704c0ab56b89277a6665de25050e9d4bc113a0237f8918fc99d3`。source lock、provenance、Docker
build identity、四包 1.54.0 依赖锁、共享 domain identity、smoke、plugin report 与架构断言均改为此固定
身份。contract probe 适配了 1.54 的 Profile schema v3、`LocalConversation._arun()`、Tool registry
`_TOOL_CLASSES` 与 `TaskToolSet.sub_agent_scope`，并额外锁定 run-slot、系统提示词压缩、LLM hard/idle
timeout、tmux socket owner、`MCPToolProvider` 与 `SecurityAnalysisEvent` 的上游可用性；产品 V1/V2 路由未变。

验收：本地 file URL 安全解包与四包版本核验通过；锁定源码树的 `contract_check.py` 通过；source supply
和来源架构定向测试 `5 passed`；受影响 Python `py_compile`、平台 Ruff check/format、基础 infra Ruff
E/F、`uv lock --check`、JSON 解析、`git diff --check` 与切片状态核对通过。平台本地 `uv run ruff` 与
Alembic CLI 均因当前环境未安装相应可执行文件不可用，未记为通过；未构建镜像、未运行迁移、Runtime 或
E2E，亦未部署。

### FR-586 增加 OH_FW_V2 静态适配档位 — DONE

依赖：FR-585。

范围：在编译期注册 `OH_FW_V2`，为 1.54 正式路由和类型建立独立 adapter contract，并让新发布的
Environment Version 可显式冻结 V2；V1 的注册、请求形状和已持久化 Runtime 路由不得改变。禁止使用
动态 URL、数据库请求模板或“最高版本”回退。

完成：静态只读 profile registry 现在分别注册了 `OpenHandsV1FlowRunRuntimeAdapter` 与
`OpenHandsV2FlowRunRuntimeAdapter`，默认仍固定为 V1；V2 只由新的 Environment 发布请求中的受限枚举
显式选择，不能由镜像标签、source commit 或最新档位推断。发布幂等重试和 Worker 任务会复核已冻结的
profile，若请求与既有 PUBLISHING/READY Version 不同则以
`ENVIRONMENT_RUNTIME_PROTOCOL_PROFILE_IMMUTABLE` 拒绝，避免重试改写已发布契约。新 migration
`0149_add_oh_fw_v2_protocol_profile` 仅扩展 Environment Version、FlowRun Runtime Session 与 Runtime
Generation 的检查约束为 V1/V2；降级若任何 V2 记录存在则 fail closed，不会静默篡改已冻结数据。

验收：profile/schema 定向 pytest `4 passed`，受影响 Python `py_compile`、Ruff check/format、Alembic
唯一 head `0149_add_oh_fw_v2_protocol_profile`、`git diff --check` 与 CURRENT 唯一性核对通过。全量
architecture test 在本切片前既有的 ORM FK、Compose digest、旧前端入口、secret projection、SQLite 与
public-facade 边界断言共 8 项失败，均不涉及此次 profile 变更，未作为通过记录也未混入修复。未执行
数据库 upgrade/downgrade、镜像构建、Runtime/E2E 或部署。

### FR-587 run-slot 429 的消息确认与受控重试 — DONE

依赖：FR-586。

范围：将上游 run-slot admission 的 HTTP 429 接入 V2 投递协议。若正式用户事件已经保存而仅 `/run`
被拒绝，FlowWeave 只能保留确认的 event/cursor/renderKey 并重试原生 `/run`，绝不重新 append 相同用户
消息或创建第二个气泡；未确认写入维持现有失败/恢复语义。

完成：FlowRun 的 `RuntimeHandle` 现在从已冻结的 Runtime Session profile 携带协议身份；仅
`OH_FW_V2` 且上游明确 `outcome_unknown=false` 的 event append 429 会读取正式
`last_user_message_id`，随后只调用一次原生 `/run`。并发 `/run` 已获胜的 409 收敛为运行中；
仍然 429 时返回带已持久 event cursor 的 `AGENT_RUN_CAPACITY_EXCEEDED`，前端保留原 renderKey
气泡、刷新正式事件并转为原生“继续”操作，绝不重投消息。V1 和未确认写入保持既有失败语义。

验收：受影响 Python Ruff check/format、`py_compile`、`test_openhands.py` 与
`test_runtime_protocol_profiles.py` 共 `223 passed`、Alembic 唯一 head
`0149_add_oh_fw_v2_protocol_profile`、Web TypeScript typecheck 和 `git diff --check` 通过。
数据库驱动的 generation handle 回归在 Testcontainers 初始化阶段被本机 Docker socket 缺失阻断，
未进入断言且未记为通过；未执行镜像构建、Runtime/E2E 或部署。

### FR-588 MCP OAuth 刷新治理持久化 — DONE

依赖：FR-586。

范围：复用上游 OAuth metadata discovery、刷新与可恢复 MCP 建连行为，但将刷新后的授权状态通过
FlowWeave OAuth 授权记录、Secret Reference、版本/Runtime/MCP server URL 校验及审计工作流持久化。
禁止将上游 webhook 写回或 Runtime 内部存储作为 FlowWeave 授权、Secret 或审计事实源。

完成：固定 Runtime contract 现在显式验证上游在 token refresh 前执行 protected-resource／authorization
server metadata discovery，同时保留上游 webhook 机制仅作为被识别的上游行为；FlowWeave 未配置或暴露
`/mcp-oauth-state` 写回入口。平台继续只消费正式 MCP probe／OAuth job 返回的 state，并在加密写入
Secret Reference 前以 CAS 再校验 capability version、Environment version、冻结 MCP server URL 的
SHA-256 指纹和实际 Runtime resource 指纹。创建、刷新、首次授权和撤销审计均记录这些非敏感目标身份及
OAuth state digest，绝不记录 URL 原文、OAuth state、token 或回调内容。新 migration
`0150_mcp_oauth_persistence_target_audit` 保留历史记录兼容性并追加审计字段。

验收：受影响 Python Ruff check、受影响新增／修改文件 format check、`py_compile`、MCP OAuth target
纯函数校验、`test_mcp_validations.py` 的 `12` 项收集、Alembic 唯一 head
`0150_mcp_oauth_persistence_target_audit` 和 `git diff --check` 通过。完整
`test_mcp_validations.py` 在 Testcontainers 初始化阶段因本机 Docker socket 缺失而 `12` 项均未进入断言，
未记为通过；未执行数据库 upgrade/downgrade、实际 Runtime contract、镜像构建、E2E 或部署。

### FR-589 原生压缩与系统提示词保留契约 — DONE

依赖：FR-586。

范围：在 V2 contract 中验证系统提示词跨普通压缩与 hard reset 保留、摘要指令/事件负载的 system/user
角色分离，以及前端只以正式 `CONDENSATION_REQUESTED` / `CONDENSATION_COMPLETED` 收口。不得以平台消息、
摘要文本或私有事件代替 OpenHands condensation 生命周期。

完成：固定 `baseline` 的 contract probe 现在实际构造带首个 `SystemPromptEvent` 的 View，在
`keep_first=0` 的普通压缩与 hard reset 两条路径分别应用正式 `Condensation`，确认系统消息仍是下一次
模型请求的首条消息，且不在 forgotten event 集合中。probe 同时确认摘要指令和序列化事件负载严格使用
`system`／`user` 两条消息。Agent Workspace 的本地 pending 不再把带 condensation 分类的普通 `ERROR`
事件视为完成；只有新的正式 `CONDENSATION_COMPLETED` 才结束已接受压缩的 UI，持久任务的明确 `DEAD`
结果仍仅作为被拒绝请求的安全失败反馈。产品流回归覆盖此 `ERROR` 不能提前结束、正式完成事件才能释放
composer 队列的边界。

验收：`contract_check.py` 语法编译通过；在 source lock 的固定 `baseline`
`ae178d86f4e0e268cf31f8f9c5deda892f4ebf12` 上，使用临时持久化目录执行新增的压缩系统提示词行为探针通过；
Web TypeScript typecheck、ESLint 与 `git diff --check` 通过。定向 Product Flow 在本地 Vite 上实际启动，
但在新增压缩断言之前即于既有 Git 侧栏“待推送”计数检查失败（预期 `2`、实际 `0`），且本机没有平台 API
供未 mock 请求使用；因此浏览器回归未记为通过。未执行实际 Runtime image contract、数据库迁移、完整
E2E 或部署。

### FR-590 异步 LLM 硬超时与流空闲超时治理 — DONE

依赖：FR-586。

范围：将上游 async hard timeout 与 `stream_idle_timeout` 作为 Runtime Manifest/Agent Spec 的冻结配置，
通过 V2 adapter 和 contract probe 传递并验证停滞流可终止；活动态、watchdog 和恢复投影只读取正式
OpenHands 状态/事件，不能以浏览器计时器伪造终态。

完成：新增不可变 `RuntimeLLMTimeoutPolicy`，将 FlowWeave 的 native hard timeout 固定为 `120s`、
stream idle timeout 固定为 `30s`。FlowRun 只有显式 `OH_FW_V2` 才把该策略传给 primary LLM、
fallback profile、LLM summarizing condenser 与原生 `switch_llm`；V1 继续仅保留其既有 `timeout=120`
请求形状，不发送新增的 `stream_idle_timeout` 字段。Agent Workspace 使用其既有的受管 Agent Spec
默认策略，但不借此重解释任何 FlowRun V1 会话。V2 Handle 在 locator 重建、fork/recovery、确认拒绝后
继续运行时保留策略，防止后续 native switch 丢失 timeout 契约。

Environment 发布的 Runtime Manifest 现在记录 `execution_policy.llm_timeouts`。V2 发布、provision 和
所有基于 Environment identity 的 FlowRun 路径均会精确校验该字段；缺失、字段畸形或偏离 `120s/30s`
都会以 `ENVIRONMENT_RUNTIME_INCOMPATIBLE` fail closed。V1 不要求该字段，保持已发布 Version 的兼容性。
平台没有新增浏览器计时器、watchdog 终态推断或私有事件；运行和恢复投影仍只消费正式 OpenHands
状态与事件。

固定 baseline contract probe 现在直接构造永不返回的 async operation 与首块后停滞的 async stream，
确认上游分别在 hard timeout 与 stream idle timeout 后抛出原生 `LiteLLMTimeout`。适配器测试覆盖
primary、fallback、condenser 与 V2 switch 共享同一策略，以及 V1/V2 Handle 的显式分流。

验收：锁定源码 `baseline` commit
`ae178d86f4e0e268cf31f8f9c5deda892f4ebf12` 上的 native hard/idle timeout 行为探针通过；Manifest
V2 缺失／漂移 fail-closed、适配器 V1/V2 分流、primary/fallback/condenser/switch 的无 Docker 直接
测试均通过。受影响 Python Ruff check/format、`py_compile`、Alembic 唯一 head
`0150_mcp_oauth_persistence_target_audit` 与 `git diff --check` 通过。定向 pytest 在 session 级
PostgreSQL Testcontainers fixture 初始化时因本机 Docker socket 缺失而失败，目标断言未执行，未记为
pytest 通过。未构建实际 Runtime image，未执行数据库迁移、完整 Runtime／安全／恢复验证、E2E 或部署。

### FR-591 tmux 隔离与 Runtime replacement 安全 — DONE

依赖：FR-586。

范围：在 V2 Runtime 验收中覆盖每个 terminal 的独立 tmux socket、跨进程创建锁、owner PID 清理与
generation 交接，防止并发 Agent Server 清理存活 sibling 或旧 terminal 句柄串线。不得改变 FlowWeave
的 Runtime Provider 所有权、持久工作区或 Conversation identity。

完成：固定 Runtime contract 现在分别验证 OpenHands 为每个 terminal 创建
`openhands-<uuid>` 独立 socket、在 socket 创建与 owner PID 发布期间持有跨进程 lock、以及 Agent Server
启动清理仅回收 owner PID 已消失的隔离 socket；legacy socket 仍可清理，非 OpenHands socket 不被接管。
contract 同时锁定 Agent Server 默认的 per-process `TMUX_TMPDIR` 创建路径。FlowWeave 的受管 Runtime
命令继续仅挂载每个容器自身的 `/tmp` tmpfs，且不注入共享 `TMUX_TMPDIR`，因此不会把不同 Runtime
generation 的 tmux socket 放进同一宿主目录。

Runtime replacement 的 source／target Conversation reload Handle 现在显式携带 Runtime Session 已冻结的
protocol profile。V2 交接因此保持 V2 Handle 与其原生 timeout policy，不会在 N→N+1 reload 期间退回
未标记 Handle；replacement 仍只使用原有的 Provider、持久 workspace、正式 Conversation ID、generation
fence 与 identity probe，未改变所有权或创建替代 Conversation。

验收：锁定源码 `baseline` commit
`ae178d86f4e0e268cf31f8f9c5deda892f4ebf12` 的 tmux isolation contract probe 通过；FlowWeave
replacement V2 Handle profile/policy 传播的无 Docker probe 通过。受影响 Python Ruff check/format、
`py_compile` 与 `git diff --check` 通过。上游两项真实 tmux sibling／creation-lock 回归在本机因没有
`tmux` 可执行文件失败；平台定向 replacement 与 sandbox pytest 在 session 级 PostgreSQL Testcontainers
初始化时因本机 Docker socket 缺失而失败，目标断言均未执行，未记为通过。未构建 Runtime image，未执行
数据库迁移、完整 Runtime／安全／恢复验证、E2E 或部署。

### FR-592 子 Agent MCP 继承边界 — DONE

依赖：FR-586。

范围：冻结子 Agent 对父 Conversation MCP servers 的精确继承，并允许上游定义的 conversation-local
工具不触发越权判定；将 FlowWeave Agent Definition/Task 的允许能力集与 V2 实际请求做差异验证，未
冻结 MCP 不得自行进入子 Agent。

完成：新增只读的 `RuntimeSubagentPolicy`，只有显式 `OH_FW_V2` 的 FlowRun Environment 才冻结该策略。
V2 适配器只向 OpenHands 正式 delegation tools（`task_tool_set`、`workflow_tool_set`、`workflow`）传入
`sub_agent_scope={"tools": true}`，限制 child 可使用的 tool set 必须属于 parent；V1 请求形状保持不变。
初始 parent request 的 `mcp_config` 必须与该 Agent Spec 冻结的 MCP servers 精确相等，MCP 名称为空、重复、
请求漂移或 delegation scope 被改写时均 fail closed。FlowWeave 不向 Agent Definition 写入私有 child MCP
字段，也不重算原生 child 配置：固定 OpenHands `TaskManager` 原生以 resolved parent MCP config 和同一
MCP provider 建立／恢复子 Conversation，并明确忽略 child 自带 MCP config；上游声明为
conversation-local 的 `TaskTrackerTool` 因而不会被误判为 parent 外部能力。

验收：固定 `baseline` commit `ae178d86f4e0e268cf31f8f9c5deda892f4ebf12` 的完整
`contract_check.py` 在临时 `OH_PERSISTENCE_DIR` 下通过，实际确认 parent MCP 精确继承和
conversation-local tool exemption；同时将既有 OAuth probe 的端点检查从不再适用的连续字面量修正为
固定 endpoint 名称，兼容上游的 f-string URL 组装。新增 V2 子 Agent adapter pytest `1 passed`，
V1/V2 policy 的无数据库直接 probe 通过；受影响 Python `py_compile`、Ruff check/format、`git diff
--check` 通过。合并的 `test_openhands.py`／`test_runtime_protocol_profiles.py` 运行结果为 `223 passed`，
但 6 个 profile 测试在 session 级 PostgreSQL Testcontainers 因本机 Docker socket 缺失而未进入断言，
未记为通过。未构建 Runtime image，未执行数据库迁移、完整 Runtime／安全／恢复验证、E2E 或部署。

### FR-593 SecurityAnalysisEvent 正式安全投影 — DONE

依赖：FR-586。

范围：将上游正式 `SecurityAnalysisEvent` 以 event id/parent id/action id 关联投影到既有安全审计和
会话过程视图，保留脱敏、用户隔离和 NeverConfirm 行为；不得根据文本、事件顺序或模型输出推断风险，
不得把风险详情或 Secret 写入普通会话内容。

完成：Runtime adapter 将正式 `SecurityAnalysisEvent` 映射为 `SECURITY_ANALYSIS`，沿用原生 event
identity 和 `parent_id`，并且只投影有序的 formal `action_id` 与四级风险结论。`analyzer`、`policy`
仅作为有界 opaque label；风险 map、identity 或 label 漂移均以
`RUNTIME_SECURITY_ANALYSIS_PROTOCOL_DRIFT` fail closed。原生 `details` 从不进入 REST、WebSocket
或普通会话 payload，因此分析理由、provider 数据、endpoint 与 Secret 不会由此泄露。浏览器将其展示为
只读过程行，关联的正式 action ID 可供审计定位；它不会被呈现为模型消息，亦不改变 NeverConfirm 或用户
隔离语义。

验收：新增 adapter 回归覆盖正式 event/parent/action identity、按 action ID 稳定排序和 `details` 中
伪造 endpoint／`sk-` 字面量不泄露；invalid risk、action ID 或 policy 均以协议漂移拒绝（`4 passed`）。
受影响 Python `py_compile`、Ruff F/I 检查、Web TypeScript typecheck、Web ESLint、唯一 Alembic head
`0150_mcp_oauth_persistence_target_audit`、`git diff --check` 均通过。源码 Vite 上 Playwright
`conversation-scroll-stability.spec.ts` 通过（`1 passed`），覆盖实时正式安全事件过程行和底部滚动稳定性。
固定 `baseline` commit `ae178d86f4e0e268cf31f8f9c5deda892f4ebf12`、四包 `1.54.0` 的完整
`contract_check.py` 以绝对临时 `OH_PERSISTENCE_DIR` 通过；未构建 Runtime image，未执行数据库迁移、
完整 Runtime／安全／恢复验收或部署，均留给 FR-594/FR-595。

### FR-594 全量 Runtime 兼容、安全与恢复验收 — DONE

依赖：FR-587、FR-588、FR-589、FR-590、FR-591、FR-592、FR-593。

范围：构建固定 1.54 Runtime image，执行实际 image contract、429、OAuth、condense、timeout、tmux、
sub-agent、安全事件、generation replacement、数据库迁移及浏览器 E2E 验收；记录不可用本地能力的
真实阻断，不以 mock 或静态结论替代。

完成：仅在本机 Docker Desktop `desktop-linux` 的隔离 Compose 环境验收；API 仅绑定
`127.0.0.1:8080`，PostgreSQL 使用 `flowweave_fr594_postgres_data`，Runtime workspace 使用仓库
`.tmp/fr594-runtime-workspaces`，未读取远端配置、未建立 SSH 连接或触及生产。补齐了 Agent Workspace
allocation 的 Provider 前置目录：每个 allocation 都会创建并修复 `workspace/project/users/<FLOWWEAVE_USER_ID>`
普通目录，权限为 `0700`，避免历史 allocation 在 Provider bootstrap 时以
`SANDBOX_WORKSPACE_SOURCE_INVALID` 重试。通过用户面 `POST /agent-workspaces/{workspace_id}/runtime/replacements`
实际替换本地 Runtime：generation `128` 受围栏并停止，`129` 变为 `ACTIVE/READY/RUNNING`；binding、原生
OpenHands Conversation ID、allocation、Secret Reference ID/digest 保持不变，替换后 8 个既有正式 event ID
均可从新 generation 重载。起始 generation `127` 已在请求前由本地恢复流程停止，故不归因于本次 replacement。

验收：固定 Runtime image 的 `make openhands-contract-check` 通过，provenance 为 baseline
`ae178d86f4e0e268cf31f8f9c5deda892f4ebf12`、归档 SHA-256
`cb6e47a264d2704c0ab56b89277a6665de25050e9d4bc113a0237f8918fc99d3`、四包均为 `1.54.0`；实际 probe 覆盖
V2、429、MCP OAuth discovery、system prompt condensation、stream timeouts、tmux isolation、子 Agent MCP
边界和 `SecurityAnalysisEvent`。`make openhands-smoke` 通过，真实 Agent Server、持久文件系统重启、native
condense、Task sub-agent、sandbox pause 与原 Conversation ID reload 均通过。`make migration-check` 以
Testcontainers PostgreSQL 通过 empty→head、head→`0005_execution`→head、
`0028_condensation_commands`→head，唯一 Alembic head 为
`0150_mcp_oauth_persistence_target_audit`；`make compose-check` 和 `make sandbox-smoke` 均通过，后者的
Python/JavaScript sandbox 均 PASS。Agent Workspace allocation/replacement 定向 pytest `3 passed`，`git diff --check`
通过。

浏览器全量 `pnpm --filter @flowweave/web e2e` 实际运行结果为 `102 passed, 29 failed, 1 skipped`（43.7 分钟），
不能记为全绿。会话 hydration、正式 event 认领、断流/前后台恢复、Runtime readiness、FlowRun node-session
等 FR-594 直接路径通过；失败集中在 account-switch、capability/node/model pagination、terminal-environment
product flow 和部分 Agent Workbench UI。多项失败为未认证 API request 或顶栏入口缺失；同时工作树存在用户未提交的
`AgentSessionWorkbench.tsx` 改动，未修改、未暂存或归因于本切片。全量 Web 回归缺口留待独立切片处理；未部署。

### FR-595 受控发布与既有 Runtime 恢复 — DONE

依赖：FR-594。

范围：仅在用户明确确认目标为其受管内部服务器并授权本次发布后，完整读取部署说明、对已提交 commit
执行对应 scope 的远端预检、核对活跃会话影响、按 commit-bound 最小上下文发布并同步更新 stream-api，
最后验证健康、版本、路由及既有 Runtime/Conversation 恢复。未满足远端配置或预检条件时停止，不猜测
目标、SSH、Compose/env 或部署入口。

完成：在用户明确确认的受管内部服务器执行 Runtime scope 受控发布，未改写远端 Compose 或环境文件，未删除
任何卷、工作区或持久数据。部署固定 commit
`de6b1ed44ab3d4f13955616b8a1a7289582c7c97`，其 Git archive SHA-256 为
`fa8af39bb780290cd71e5b35832d272e7d9737f45bbcb8b5ef553c5fb5c872cb`。只读预检、远端 Compose 拓扑和
活跃会话门禁均通过；两台既有受管 Agent Runtime 的 native running Conversation 数为 0。归档在远端复核
SHA-256 后，从该归档构建 Runtime 与 Platform 的 `linux/amd64` 镜像，均带
`org.opencontainers.image.revision` 的固定 commit 标签；替换活动 tag 前已保留精确 rollback tag。

验收：迁移服务以 exit code 0 完成，随后同步 recreate `runtime-provider`、`api`、`stream-api` 与 `worker`；
四项服务健康/运行，运行容器镜像均为发布 commit 的 `linux/amd64` 镜像。Provider 重启前后既有 Runtime 的
资源身份与原生 Conversation ID 集合保持一致，且两个既有 Agent Server 的 `/ready` 均通过。API 与 stream-api
内部 health/readiness 通过；公网 `/flowweave/`、实际静态资源和 Agent 深层路由均返回 200，带前缀的 API
路由正确到达 FlowWeave 认证边界（401），FastGPT 根登录页返回 200。FR-594 的全量浏览器结果仍为
`102 passed, 29 failed, 1 skipped`，本次发布不将其记为全绿。所有本轮切片均已独立提交并完成部署，无
`CURRENT` 或下一待执行切片。


### FR-596 现有工作区改动收口与继续会话隔离 — DONE

依赖：FR-595。

范围：仅收口现有四个未提交文件：继续会话的 readiness／活动列表更新、Admin observer Compose 安全校验和测试、
逐步运行配置导入导出的公共导出。核对已有调用链，补齐继续请求跨 binding 的迟到成功／失败隔离，
执行定向浏览器／后端验证后独立提交；按用户已授权的受管服务器发布流程部署该固定提交。
不改变 OpenHands 源码、Runtime Provider、迁移、服务器 Compose／环境或持久数据。

调查：原始四文件的后端定向验证为 18 passed；现有暂停／继续浏览器用例 2 passed。新增跨 binding
回归在修改前 2 failed，分别复现旧会话继续成功误改新会话未读及旧会话失败污染新会话错误／暂停状态。

完成：继续请求现在以发起时捕获的 `workspaceId + bindingId` 执行；迟到成功只更新原 binding 的未读投影和
活动列表，迟到失败只恢复原 binding 的 readiness，且两者均不能更改已经切换到的新会话的 turn state、错误或
事件投影。新增成功／失败两项 Playwright 跨会话回归。Admin observer 安全检查现在要求两个 observer 服务、
专用强密钥、最小容器权限和无端口暴露，并拒绝 Runtime 控制凭据泄露；逐步运行配置的既有导入／导出函数已从
orchestration 公共入口导出。

验收：隔离 Vite 实例上的 `agent-session-resume.spec.ts` 为 `2 passed`；此前针对 Docker 本地旧镜像的
`5173` 失败未计入本切片。Web TypeScript typecheck、ESLint 和 production build 通过；Compose security
pytest `15 passed`、受影响 Python Ruff check/format、`py_compile`、逐步配置公共导入 probe 以及
`git diff --check` 通过。未修改迁移、OpenHands Runtime Provider、远端 Compose／环境或持久数据；无
`CURRENT` 或下一待执行切片。

### FR-597 CLI、Skill 与 OpenAPI 契约同步 — DONE

依赖：FR-596。

范围：审计 `feat/refactor` 自 FR-556 后新增或变更的公开控制面契约，同步可发布 CLI、仓库页面 Skill 和 OpenAPI 基线。优先覆盖会话管理、置顶、冻结 Skill 下载及临时侧栏/跨会话引用的请求模型；低频或管理型接口继续经通用 `api`／`upload`／`ws` 入口访问。不得暴露 Docker、Runtime Provider、数据库、OpenHands 私有 API 或内部 admin-control 入口。

完成：`@flowweave-ai/cli` 升级至 `0.7.0`。新增 Agent Workspace 会话管理读取/批量删除、置顶列表与 `agent pin|unpin`，以及 FlowRun 节点会话 `run pin|unpin`；批量删除仍要求调用方逐个提供 binding ID。`capability download <capability-id> --output <zip>` 下载服务端冻结的 Skill ZIP，拒绝覆盖既有本地文件。临时侧栏会话请求不再传已移除的模型字段，模型配置继承主会话；页面 Skill 同步为 source binding、可选正式 event 和可选选区的跨会话引用契约。OpenAPI 基线从当前应用工厂重新生成，由 251 条路径更新至 261 条，纳入会话管理、两类置顶、Skill package 下载和现有 LDAP 管理路由。

验收：CLI `npm test` 为 `15 passed`，`npm run lint` 与 `npm pack --dry-run` 通过；12 个仓库 FlowWeave Skill frontmatter、OpenAPI 261 路径/新增 schema 静态断言和 `git diff --check` 通过。平台 `tests/contract/test_contracts.py` 已尝试，但全部 4 项在 Testcontainers PostgreSQL fixture 初始化时因本机 Docker socket 不可用而未进入断言，未记为通过；改以当前应用工厂直接生成的 OpenAPI 与静态路径/schema 断言验证该快照。未运行数据库迁移、Runtime 镜像、E2E 或远端部署；无 `CURRENT` 或下一待执行切片。


### FR-598 会话工作台遗留回归修复 — DONE

依赖：FR-597；基于已合入的 `9e6a1e9a` 和 `8cca7e7f`。

范围：修复用户本轮确认的三项遗留：恢复 `.tmp` 文件读取且保持自动化冻结目录和隐藏路径边界；
任务会话已打开时仍可新建／编辑定时任务；普通悬浮信息卡按响应式宽度预留会话空间。
补齐路径安全与真实 Chromium 交互回归，独立提交；本轮不部署、不改迁移或 Runtime。

完成：路径守卫恢复 `.tmp` 单级名称例外，并保留其他隐藏路径、路径穿越和符号链接拒绝。
已打开任务会话时通过 Portal 展示新建／编辑弹窗，关闭或保存后保持会话路由和输入草稿；
编辑菜单显式选择目标任务，避免将非当前任务的修改写入错误 ID／版本。
普通信息卡使用响应式宽度参与工作台网格，隐藏时释放空间；390px 窄屏改为上下布局并限制工作台宽度，
避免旧侧栏网格和页面最小宽度继续挤压会话；会话内网格轨道允许收缩，输入框也保持在可用宽度内。
全屏仍保持工具页和新标签页完整高度。

验收：新增路径 pytest `12 passed`；更新的定时任务／布局 Chromium E2E `2 passed`，覆盖任务列表和任务会话视图、
任务创建／编辑保存、嵌套配置弹窗 Esc、路由／刷新／草稿保持、1024／1280／1920／2560px 信息卡空间与显隐、
390px 纵向布局，以及工具全屏页签。临时截图视觉复核通过。Web typecheck、ESLint、production build、
新增测试 Ruff、受影响函数范围 Ruff format、git diff --check 和 CURRENT 唯一性核对通过。
整份 workspace.py 的 Ruff 仍有六个与 HEAD 基线完全相同的既有 E501，未纳入本切片；没有新增诊断。
路径测试不依赖数据库；未运行生产数据库／真实 Runtime 或生产 E2E，未推送或部署。
下一可执行切片为 NONE；原有 Skill ZIP 暂存／删除状态保留，不纳入本切片提交。


### FR-599 展开工具侧栏的会话弹性布局 — DONE

依赖：FR-598 DONE。

范围：展开与拖动右侧工具栏时，由实际网格空间挤压会话；消息和发送框随可用宽度收缩、换行，
避免内容被工具栏覆盖。保留工具全屏与信息卡交互；补充真实 Chromium 的长消息、输入草稿和拖动回归。
本轮不改数据库、Runtime 或部署。

完成：会话内部网格统一使用 `minmax(0, 1fr)`，解除消息与 composer 的最小内容宽度撑开；
展开工具栏在桌面与中等窗口宽度参与外层网格，取代固定定位覆盖；窄屏与会话上下排列。
发送框底部指标、模型和发送按钮按实际剩余空间换行，任务计划也限制在会话宽度内。
工具宽度在中等窗口同样受视口上限约束；拖动命中区移入侧栏边界，并按已有 960px 交互门槛恢复显示。
裁剪由工具内部容器负责，保留会话标题区的信息卡显隐按钮可点击，信息卡与工具共同显示时继续预留空间。

验收：新增真实 Chromium 回归先在修改前复现 1280px 下内容越界约 70px；修复后定向 E2E `3 passed`，
覆盖 900／1024／1280／1440／1920px 工具展开、长正式消息／长代码行、上下文计数展示、输入草稿、
拖动收缩及段落增高、信息卡共同显示、390px 上下布局，以及既有任务表单／全屏回归。
临时截图复核通过；Web typecheck、ESLint、production build、git diff --check、唯一 Alembic head
`0157_background_task_aggregate_type_length` 和任务状态唯一性核对通过。
浏览器接口使用受控测试数据；未运行生产 E2E、推送或部署。无 CURRENT 或下一可执行切片；
原有 Skill ZIP 暂存／删除状态保留，不纳入本切片提交。


### FR-600 悬浮卡内容留白与全屏布局修正 — DONE

依赖：FR-599 DONE。

范围：按用户澄清恢复内容高度的悬浮卡；卡片只使用会话正文／发送框自然预留的右侧空间，
显隐不改变正文宽度，顶部标签栏贯通；展开工具栏不增加信息卡独立栏。
全屏工具隐藏保留挂载的主会话，切换全屏会话标签与退出时保持草稿和工具状态。
补充卡片全部内容可见、显隐几何稳定、完整工作台全屏边界的浏览器回归。
用户追加第 5 项：会话左侧留白不足时自动隐藏消息刻度条，空间恢复时重新显示；依据实际会话容器宽度处理。

完成：信息卡恢复绝对定位与内容高度，所有视图共用内部间距与分隔线；取消信息卡独立轨道和展开工具时
追加的卡片宽度。仅会话正文／发送框固定预留卡片空间，显隐不改变其几何，标题栏贯通且背景统一。
沿用紧凑工具视图隐藏信息卡、窄屏上下排列的响应式边界。全屏工具模式仅隐藏主会话 DOM，不卸载会话或
工具；显式全屏网格轨道消除多余行。全屏会话移除重复 header 轨道，正文直接接在 52px 工具标签栏下方。
会话容器采用命名 inline-size container query；当 860px 正文与左侧刻度点击区及间隙不再能同时容纳时，
隐藏刻度与其预览，窗口或工具宽度恢复后自动显示，不添加 ResizeObserver 或滚动写入。

验收：新增回归先复现独立信息卡栏与全屏主会话仍可见；补查全屏会话时再复现 104px 重复标题留白，
均在修复后通过。正式 Chromium E2E `5 passed`，覆盖 1280／1920／2560px 卡片正文留白、完整卡片、
显隐几何稳定和普通／工具卡片样式一致；1024／1440／1920px 全屏完整边界、标签切换与草稿恢复；
900–1920px 侧栏收缩、长消息／代码／发送框及 390px 上下布局；在不改变视口的工具拖宽／缩回中验证
刻度自动隐藏／恢复及正文无覆盖。临时受控消息截图复核通过。Web typecheck、ESLint、production build、
git diff --check、唯一 Alembic head `0157_background_task_aggregate_type_length`、任务状态唯一性通过。
未修改迁移、数据库或 Runtime；未推送或部署。原有 Skill ZIP 暂存／删除状态保留。
当前及下一可执行切片均为 NONE。

### FR-601 拉取版本的浏览器布局与预览回归收口 — DONE

依赖：FR-600 DONE；已快进合入远端 `e1536cd2`。

范围：部署前修复定向浏览器验证发现的地址栏辅助文案占位和悬浮卡可见时消息刻度遮挡；
更新相关回归的登录、正式 hydration 与当前工具页签入口夹具，补验 HTML 预览显式打开隔离页签。
仅涉及 Web；不修改数据库、迁移、Runtime、服务器 Compose／环境或用户原有 Skill ZIP 状态。

完成：浏览器地址输入继续使用正式 aria-label，移除未定义隐藏样式的重复文字，地址栏恢复紧凑高度。
保留右侧全宽滚动条，消息刻度的 CSS container query 在信息卡可见时额外计入响应式预留宽度，
避免覆盖正文和图片；信息卡隐藏时沿用原有正文容器阈值。拖动回归分别验证两种卡片状态。
恢复态工作区测试补齐用户身份、分页会话列表、正式 hydration 和目录分页响应，使用现有页签入口；
Markdown／HTML 回归验证显式打开新标签后图片可见、sandbox 保持空权限且脚本不执行，原路由保持。

验收：本地独立 Vite 的 Chromium 定向 E2E `10 passed`，覆盖远端新增的导航、定时任务、卡片／全屏／
侧栏布局、紧凑浏览器、刻度显隐、Markdown／HTML 预览及 Runtime 恢复态工作区。
Web typecheck、ESLint、production build、git diff --check、唯一 Alembic head
`0157_background_task_aggregate_type_length` 与 CURRENT 唯一性通过。
以上浏览器使用受控接口数据，未声称完整业务／生产 E2E 全绿。随后按用户本次明确授权，
从包含本修复的固定提交执行独立 Web 预检、最小上下文构建、定向发布与验收；原有 Skill ZIP
暂存／删除状态不纳入提交或部署。当前及下一可执行切片均为 NONE。


### 2026-10-21 远程 Web 改动合并与发布准备

从干净的 `feat/refactor` 拉取远端并合并 `16416412`、`29634b3e`、`524dfd04`，保留本地
FR-601 的地址栏与消息刻度修复。HTML 预览测试冲突同时保留两边的地址显示、全屏高度、
沙箱空权限、图片渲染、脚本禁用及原路由断言。远端新增过渡动画后，两项布局测试需等正式
动画结束再采样几何；未放宽既有布局断言。

验收：Chromium 定向 E2E `10 passed`；Web typecheck、定向 ESLint、production build、
`git diff --check`、唯一 Alembic head `0157_background_task_aggregate_type_length` 和
CURRENT 唯一性通过。浏览器回归使用受控接口，不等于生产业务 E2E。本次拉取仅影响 Web，
将按用户明确授权从合并后的固定提交执行 Web 预检、最小上下文构建、定向发布及容量收尾。
当前及下一可执行切片保持 NONE。


### FR-602 信息卡显隐与会话伸缩过渡 — DONE

依赖：FR-601 DONE；基于合并提交 `41652f1c`。

范围：修正悬浮信息卡隐藏时的旧 display／定位规则冲突，统一正文与发送框的过渡节奏，
验证中间帧、快速反向切换及减少动态效果偏好；保留既有会话 DOM、草稿、滚动和响应式布局。
仅涉及 Web，完成定向浏览器、类型和静态检查后独立提交。


完成：移除普通信息卡隐藏时的高优先级 display:none 规则；显隐不再复用会设置 inset:0 的
panel-hidden 类，改由 aria-hidden／inert 立即关闭隐藏内容的交互和辅助技术访问。
卡片保持锚点，以平移和透明度退出；移除文字缩放。正文 padding 与发送框 margin 共用
360ms、零初速度的缓出曲线，连续反向切换由浏览器从当前插值接续；减少动态效果偏好直接使用
最终布局。不新增滚动写入、ResizeObserver 或会话状态，保持原有响应式和正式事件 DOM。

验收：新浏览器测试先在旧源码真实复现隐藏即 display:none；修复后 Chromium 定向 E2E
11 passed，中间帧扩展断言单项再验通过，确认卡片固定纵向锚点、淡出中间透明度、正文和发送框
同步插值、连续反向切换、正式消息 DOM／输入草稿保持，以及减少动态效果无动画。
中间帧与恢复帧截图视觉复核通过。Web typecheck、定向 ESLint、production build、
唯一 Alembic head `0157_background_task_aggregate_type_length`、CURRENT 唯一性与 diff 复核通过。
测试使用受控接口，不替代真实 Runtime 或完整生产业务 E2E。沿用本会话已明确授权的受控服务器
发布流程，从该独立提交执行 Web 预检、最小上下文构建、定向发布及健康／路由验收和容量收尾；
不修改服务器 Compose、环境或持久数据。当前及下一可执行切片均为 NONE。


### FR-603 右侧工具分栏边界拖拽恢复 — DONE

依赖：FR-602 DONE。

范围：修复到达最大工具宽度时拖拽条卸载导致无法拖回的问题；按用户明确要求保留拖到上限松手自动全屏，退出后仍可从最大宽度拖回；
补齐跨 iframe 的指针捕获与取消／卸载清理。保持既有宽度上下限、显式全屏入口、会话草稿和布局。
完成定向 Chromium、Web 类型与静态检查后独立提交并按本会话授权发布 Web。


完成：普通分栏在最大宽度仍保留同一个拖拽条；拖到上限后的正式 pointerup 继续进入工具全屏，
退出全屏后可从该最大宽度向回拖。边界命中区域跨分隔线两侧扩为 10px，使用主指针捕获与逐帧
宽度更新，拖动期间阻止 iframe 抢走鼠标；失焦、取消、捕获丢失、关闭工具栏、切换 scope 或卸载
均解除捕获、监听和待执行帧，并恢复光标与文本选择。取消和失焦不会误触发全屏。

验收：新增 Chromium 回归先在旧源码真实复现最大宽度无 separator；最终定向 E2E 12 passed，
覆盖持久化最大宽度启动、跨 iframe 缩小／拉大、到上限松手自动全屏、退出后从上限拖回、最小
宽度再拉大、失焦与关闭工具栏清理、1024px 视口重新限宽、草稿保持，以及既有布局、刻度、
定时任务、导航、HTML 预览和 FR-602 动画。刻度专项改为准确的目标宽度采样，并保持在自动全屏
阈值以内，避免用模式切换代替分栏几何验证。Web typecheck、定向 ESLint、production build、
唯一 Alembic head `0157_background_task_aggregate_type_length`、CURRENT 唯一性与 diff 复核通过。
测试使用受控接口，不等于真实 Runtime 或完整生产业务 E2E；后续从本独立提交执行 Web 定向发布、
健康／路由验收与容量收尾，保留回滚镜像。当前及下一可执行切片均为 NONE。


### FR-604 工具分栏两端可逆拖拽预览 — DONE

依赖：FR-603 DONE。

范围：拖动超过最大／最小边界时立即预览全屏／隐藏，同一按住手势可反向恢复分栏；
松手才提交最终预览，单击最大／最小边界不改变模式。保留显式全屏入口、跨 iframe 指针捕获、
取消与卸载清理，以及标签内容和主会话草稿。定向验证后独立提交并按本会话授权发布 Web。


完成：拖动在保留原始分栏坐标的同一指针手势内计算边界预览，超过上限／下限 12px 时分别
预览工具全屏／隐藏；返回分栏一侧 8px 后解除预览，避免边界抖动。4px 拖动意图门槛与明确预览
状态共同阻止单击边界误触发。预览只改变展示，不提交 open/fullScreen；原捕获目标保持挂载并
固定在手势起点，跨全屏／隐藏及 iframe 仍可往回拖。pointerup 才提交最终模式，失焦、窗口改变、
取消、捕获丢失与宿主卸载只解除预览和监听，不误提交隐藏／全屏。

验收：新增真实 Chromium 回归先在旧源码复现最大宽度单击即全屏。修复后定向 E2E 13 passed，
覆盖最大／最小边界单击不切换、按住进入全屏后反向恢复、同一手势进入隐藏后反向恢复、松手
固定分栏或隐藏、隐藏后重新打开、隐藏预览失焦取消、跨 iframe 以及 FR-602／FR-603 的既有布局
和显式全屏流程；草稿保持。Web typecheck、定向 ESLint、production build、唯一 Alembic head
`0157_background_task_aggregate_type_length`、CURRENT 唯一性及 diff 复核通过。受控接口回归不等于
真实 Runtime 或完整生产业务 E2E。从本独立提交按本会话授权发布 Web，并完成固定镜像、健康／
公网路由验收和容量收尾；当前及下一可执行切片均为 NONE。

### FR-605 节点启动消息与历史过程显示恢复 — DONE

依赖：FR-604 DONE。

范围：修正前端将附带业务结果合同或上游审计约定的真实节点启动请求误判为整条内部消息的问题。
保留独立内部协议消息过滤；使用受控节点路由验证启动消息、执行过程、最终回复及刷新恢复。
仅修改共享消息分类和新增定向回归；不改 Runtime、数据库或生产资源，不部署。

调查：用户所指会话的公开只读 hydration 与 events 均返回 53 条正式事件，包含启动用户消息、
工具调用／结果和最终回复，历史未丢失。原正则匹配正文任意换行后的内部标记，误隐藏带追加
合同的启动用户消息；过程失去可展示的用户轮次，只剩最终回复。新增 Chromium 两项回归
在修复前均因启动用户消息未渲染而失败，覆盖业务结果合同和上游审计两种追加约定。

完成：内部协议过滤只匹配去除开头空白后以协议标记起始的消息；真实请求正文中的追加合同
不再隐藏整条用户事件。用户祖先解析复用同一分类函数，恢复正式事件所属轮次与执行过程。
保留原消息、正式事件 ID 和父子关联，不修改服务端或持久记录。

验收：最终 Chromium 定向 E2E `2 passed`，两类追加约定均覆盖节点正式路由首次打开、刷新、
启动提问、最终回复、展开工作过程及工具结果可读；独立审计消息（含开头空行）仍隐藏。
在相同完整夹具下恢复旧过滤逻辑，两项均重现仅最终回复可见、启动提问未渲染，修复后再次
全部通过。Web typecheck、定向 ESLint、git diff --check、CURRENT 唯一性及依赖核对通过；
唯一 Alembic head 为 `0157_background_task_aggregate_type_length`。
浏览器使用受控数据，线上仅通过公开接口只读核验；未部署、推送或更改生产数据。
当前及下一可执行切片均为 NONE。

### FR-606 响应式工具宽度与稳定拖拽提交 — DONE

依赖：FR-604 DONE。FR-605 在原工作树独立进行；本切片基于已提交的 7c6e86b0 隔离实施。

范围：以会话／工具共享的真实可用宽度计算两端范围与触发／回拖距离；模式锁定后只有明确反向
拖动才能恢复。手势失焦或捕获结束保持最后显示意图，避免未反向却恢复。验证多种视口、左右
侧栏预算、边界单击、同向超拖、反向恢复与松手结果；独立提交并沿用会话授权部署 Web。


完成：工具最小／最大宽度分别按扣除导航与会话列表后的实际水平可用空间的 25%／75% 计算，
不再固定 300／720px 或受独立 60vw 样式截断。容器与会话栏尺寸变化时重新限宽；只观察布局
宿主和侧栏，不观察事件树、不写滚动位置。浏览器地址输入允许随工具栏收缩。

模式触发需越过边界达可用空间的 4.5%；触发后按最远拖动位置锁定，只有累计 4% 可用宽度的明确
反向拖动才解除预览，并重设分栏拖动坐标，轻微抖动与同向移动不会恢复。拖动起点使用当前可见
宽度，覆盖开栏动画未结束时的手势。松手、失焦或捕获结束均固定最后显示意图；尺寸改变仅取消
旧几何预览。拖动提交隐藏不再自动恢复悬浮信息卡，因此最终界面与隐藏预览一致；显式关闭工具
仍保留既有信息卡入口。

验收：旧源码的响应式边界回归失败；新增最终信息卡断言在修复前真实复现隐藏松手后
aria-hidden=false／卡片重新可见。最终 Chromium 两个文件共 16 passed，覆盖 1024／1440／1920／2560px、
会话列表变宽后边界同步、小幅边界移动与单击无模式切换、同向超拖＋2px 抖动后松手、失焦／捕获
结束的隐藏保持、跨 iframe 明确反向恢复、全屏提交与退出，以及既有定时任务、布局、刻度和文件
查看器。Web typecheck、定向 ESLint、production build、唯一 Alembic head
0157_background_task_aggregate_type_length、CURRENT 唯一性与 diff／staged 范围核对通过。
该回归使用受控接口，不等于真实 Runtime 或完整生产业务 E2E。按会话授权从独立提交发布 Web，
保留回滚镜像并执行健康／公网路由验收和受管容量收尾。当前及下一可执行切片为 NONE。


发布集成：部署前只读核对确认线上 Web 已运行 90da14b2；合并其 FR-605 修复后发布，避免回退线上消息分类。集成节点历史专项另有 2 passed。

### 2026-10-21 远程会话功能合并与 Web／平台发布准备

合并远端 `92a79fbe` 的十三个提交，保留本地 FR-601–FR-606 修复；Git 自动合并无文本冲突。
本次包含会话 Markdown 导出、目录搜索、队列即时气泡、正式 hydration 门控、文件行定位及布局调整，
平台改动仅为内置浏览器目标不可达时的 HTML 说明响应，不涉及迁移或 Runtime Provider。

发布前修正远端引入的控制字符正则 ESLint 错误和 composer 多余 Hook 依赖。
草稿恢复入口现在随输入立即登记，原导航回归改为验证同工作区草稿持续处于活动状态；
显式新建草稿回归先悬停显示操作按钮，能力弹窗按实际上下几何验证而非自动 grid placement 的 CSS 字面值。
新增独立目录搜索回归，覆盖嵌套路径、无匹配结果与清空恢复。

验收：布局／定时任务／文件查看器／节点历史原定向组最终 18 项通过（17 项首跑通过，草稿断言更新后单项通过）；
新增功能与交互另 9 项通过，覆盖导出、队列、空工作区草稿、草稿隔离、普通后台完成、分组收起、目录搜索和能力选择。
较早的综合工作区旧测试依赖实际登录服务，本机缺少该服务，未通过；独立受控目录搜索已补验。
Web typecheck、定向 ESLint、production build 与 Ruff 通过；8 项纯领域测试直接调用通过。
pytest 默认公共夹具需要本机 Docker／测试 PostgreSQL，因 Docker 不可用在 setup 失败，不声称数据库测试通过。
唯一 Alembic head 仍为 `0157_background_task_aggregate_type_length`，没有 CURRENT 或待实施切片。
按用户本次明确授权从本合并固定提交执行 Web 和普通 platform 预检、最小上下文构建、迁移、
api／stream-api／worker 同版本发布以及健康／路由和容量收尾；保留 Runtime Provider 与服务器配置。

### 2026-10-21 第二轮远端会话交互集成与发布准备

从 `a628dfc8` 快进合入远端 `3ea75d33` 的十五个提交；工作树原先干净，无分叉或文本冲突。
范围包括工作区标签与浮卡、会话标题同步、侧边聊天受限元数据、能力筛选、公式展示及复制、
发送快捷键和队列交互。按本次同步远端改动的发布范围沿用远端已提交的队列呈现。
不含迁移、Runtime Provider 或 OpenHands 镜像变化。

发布前补全工作区工具回调的 scope setter Hook 依赖，定时任务定位 effect 直接使用已有查询依赖；
修复两处新增 Python 行长错误。更新旧标题栏、侧边聊天入口及文件预览按钮的测试定位，
并为预览回归提供正式 hydration 夹具；预览请求断言仍要求路径一致，允许合法重复读取。

验收：定时任务／布局／公式等 23 项 Chromium 回归通过，Hook 修复后相关 7 项再次通过；
会话标题／删除／侧边聊天等 6 项和文件预览／发送隔离／队列／创建交接等 5 项最终分组通过。
Web typecheck、受影响 ESLint、production build、Python AST 与 7 项直接调用的纯能力领域检查通过。
受影响 Python 文件剩余九处 E501 均来自既有代码，本次新增两处已消除。
pytest 公共数据库夹具因本机 Docker 不可用而在初始化失败，不记为数据库测试通过。
Alembic 唯一 head 仍为 `0157_background_task_aggregate_type_length`；没有 CURRENT 或待实施切片。
使用本次明确授权的受控目标执行 web／platform 正式预检、commit-bound 最小上下文构建、
迁移、api／stream-api／worker 同版本更新、健康／公网路由验收与受管容量收尾。

### FR-607 分栏与全屏工作区标签三态一致 — DONE

依赖：FR-606 DONE；远端标签交互已集成至 `de4f5b97`。

修正分栏模式将全部工具标签判为 active 的条件，始终仅以当前工具标签 ID 确认选中；
全屏会话视图仍保持会话标签独立选中。分栏标签默认透明、悬停浅底、选中白底，
修正旧高优先级样式覆盖，并同步底轨与选中文字／关闭图标颜色。

新增 Chromium 回归在旧源码实测失败，明确收到两个 active 标签；修复后比较三种状态的
背景、阴影、文字与按钮背景，覆盖分栏→全屏→分栏及标签切换。最终定向 4 passed，
另覆盖双击全屏、全屏返回会话与关闭标签不恢复隐藏浮卡。Web typecheck、定向 ESLint、
production build、git diff --check 与唯一 Alembic head
`0157_background_task_aggregate_type_length` 通过；无 CURRENT，下一可执行切片为 NONE。
回归使用受控浏览器接口；沿用本会话明确授权，仅从独立提交发布 Web，执行正式预检、
最小上下文构建、健康／路由验证和受管容量收尾，不更新平台或 Runtime。

### FR-608 工作区操作按钮尺寸与分栏图标 — DONE

依赖：FR-607 DONE。

分栏工具栏操作按钮从 40×40 调整为与全屏一致的 28×28，圆角从 14 缩至 6，
间距由 8 缩至 2。展开／退出全屏使用无箭头四角图标，关闭工作区使用分栏轮廓图标，
沿用既有可访问名称与行为，图标线宽统一为 1.7。

扩展既有 Chromium 全屏回归，直接比较分栏与全屏操作按钮的真实几何尺寸；旧源码明确
失败为 40×40 对 28×28，修复后定向 4 passed。已检查两种模式截图，另覆盖标签三态、
双击全屏与关闭标签行为。Web typecheck、定向 ESLint、production build、git diff --check
及唯一 Alembic head `0157_background_task_aggregate_type_length` 通过；无 CURRENT，
下一可执行切片为 NONE。沿用本会话部署授权，仅更新 Web 并执行正式预检、受管最小
上下文构建、健康／路由验收与发布收尾；不更新平台或 Runtime。

### FR-609 标签栏新增按钮固定正方形 — DONE

依赖：FR-608 DONE。

标签栏“＋”新增按钮独立限定为 28×28，清除普通标签按钮最小 88px 宽与 padding 的继承影响，
禁止 flex 拉伸，并让图标双向居中；分栏模式同步覆盖旧的 24px 宽度，不改变标签内容宽度。

扩展既有全屏回归，核对分栏与全屏新增按钮的宽高相等、紧凑尺寸与图标居中。旧源码实测
88×28 失败，修复后定向 4 passed，覆盖标签三态、双击全屏及关闭行为。Web typecheck、
定向 ESLint、production build、git diff --check、唯一 Alembic head
`0157_background_task_aggregate_type_length` 与 CURRENT 唯一性核对通过；下一切片为 NONE。
沿用会话部署授权，仅发布 Web，完成正式预检、最小上下文构建、健康／路由验收及受管收尾。

### FR-610 会话列表滚动条悬停几何稳定 — DONE

依赖：FR-609 DONE。

会话列表使用固定 6px 的自定义细滚动条，默认、悬停及按下时保持同一滑块颜色与宽度；
轨道及角落透明、无边框／阴影，不显示原生滚动箭头。仅作用于会话列表，未改变会话正文、
文件树或其他滚动容器；不支持 WebKit 滚动条伪元素的浏览器保留标准 thin／透明轨道回退。

新增 Chromium 回归使用 35 个工作区形成真实列表溢出，验证默认／悬停／拖动时样式与
占用宽度一致、轨道无边框，并确认滚轮仍可滚动。旧源码因没有固定细条宽度而失败；
修复后连同标签三态和全屏布局共 3 passed。Web typecheck、定向 ESLint、production build、
git diff --check、唯一 Alembic head `0157_background_task_aggregate_type_length` 及
CURRENT 唯一性核对通过；下一切片为 NONE。沿用会话部署授权，仅发布 Web 并完成受管收尾。

### FR-611 新标签页标题使用浏览器图标 — DONE

依赖：FR-610 DONE。launcher 与 browser 标签复用既有 Globe2 浏览器图标，右侧新增标签按钮
仍使用 Plus；分栏与全屏复用同一映射。Web typecheck、定向 ESLint、production build、
既有新标签浏览器／双击全屏／三态定向 E2E 共 3 passed，git diff --check 与 CURRENT 唯一性通过。
唯一 Alembic head 仍为 `0157_background_task_aggregate_type_length`；下一切片为 NONE。
沿用会话部署授权，仅发布 Web 并完成正式预检、健康／路由验收与受管收尾。

### FR-612 会话滚动条与侧栏调宽命中隔离 — DONE

依赖：FR-611 DONE。修正 8px 侧栏调宽热区向列表内部覆盖 4px 的布局，将整个热区移至
侧栏外侧，并允许其在宿主边界外命中；列表自身继续独立裁剪和滚动。调宽悬停线位于分栏
边界，滚动条区域不再触发调宽光标或高亮。

扩展 FR-610 回归：滚动条内侧 1／3／5px 均不命中调宽热区；拖动真实滑块并带 6px 横向
抖动时，scrollTop 增加且侧栏宽度不变；在明确的边界热区拖动仍可调宽。旧源码实测命中
重叠而失败。原无头浏览器默认隐藏原生滚动条，现移除该隐藏参数后执行真实滑块拖动，
不使用脚本写入 scrollTop 代替拖动。最终 Chromium 3 passed，另覆盖多视口工具边界和全屏。
Web typecheck、定向 ESLint、production build、git diff --check、唯一 Alembic head
`0157_background_task_aggregate_type_length` 与 CURRENT 唯一性通过；下一切片为 NONE。
沿用会话部署授权，仅发布 Web 并执行正式预检、健康／路由验收与受管收尾。

### FR-613 工具标签关闭按钮按状态显示 — DONE

依赖：FR-612 DONE。工具标签未选中且未悬停时隐藏关闭按钮并禁止鼠标命中，选中或悬停时
显示；键盘聚焦关闭按钮仍显示以保留可访问操作。隐藏时保留原占位，避免标题及标签宽度跳变。
分栏与全屏复用同一规则。扩展既有三态回归核对隐藏／显示、隐藏不可命中及悬停前后宽度不变，
连同关闭和双击全屏回归共 3 passed。Web typecheck、定向 ESLint、production build、
git diff --check、唯一 Alembic head `0157_background_task_aggregate_type_length` 与
CURRENT 唯一性通过；下一切片为 NONE。沿用会话授权仅发布 Web 并完成受管验收与收尾。

### FR-616 新增工作区弹窗压缩辅助区域 — DONE

依赖：FR-615 DONE。创建弹窗移除英文眉题，标题压为单行；名称标签和输入框同排。
目录标题、搜索与已选数量同排，完整根路径移至标题悬停说明；底部缩短的多选提示与
取消／创建按钮同行，去掉面向用户的 Runtime 实现说明。弹窗高度按视口固定且不超过
720px，目录树占据剩余空间并内部滚动；仅影响新增工作区，不修改编辑弹窗。

扩展目录搜索回归，35 个额外目录产生真实溢出，在 1440／800／390px 宽窗口验证目录
列表超过弹窗高度 55%、目录工具栏不超过 44px、名称区域不超过 56px、无横向溢出且
创建按钮可见。检查桌面及窄屏截图；搜索嵌套路径、空结果恢复、目录勾选、自动名称和
计数／提交可用状态均通过。最终 Chromium 1 passed，Web typecheck、定向 ESLint、
production build、git diff --check、唯一 Alembic head
`0157_background_task_aggregate_type_length` 及 CURRENT 唯一性通过；下一切片为 NONE。
沿用会话授权仅发布 Web，执行正式预检、健康／路由验收与受管收尾。

### FR-614 能力批量选择图标反映实际选中状态 — DONE

依赖：FR-613 DONE。“选择筛选结果”按钮在当前可选结果全部选中时显示勾选方框，
否则显示空方框；增加 aria-pressed 同步状态，沿用既有选择／取消行为。扩展能力配置
回归覆盖初始空框、全选勾选框与取消后的空框，1 passed。Web typecheck、定向 ESLint、
production build、git diff --check、唯一 Alembic head
`0157_background_task_aggregate_type_length` 与 CURRENT 唯一性通过；下一切片为 NONE。
沿用会话授权仅发布 Web 并完成正式预检、健康／路由验收与受管收尾。

### FR-615 能力筛选保持弹窗与底部按钮位置 — DONE

依赖：FR-614 DONE。能力页弹窗固定为不超过 680px 且适配动态视口的高度，内容列表在
剩余区域内部滚动，不再随“只看已选”、空结果或搜索而收缩。窄屏保留 20px 总边距，
桌面保留 48px 总边距，列表允许缩小以保持底部按钮可见；认证页现有布局不变。

新增 30 条能力的 Chromium 几何回归：旧代码切换眼睛按钮后从 680px 缩至 403px；修复后
在 1000px 和 600px 高窗口中，切换只看已选、显示全部、搜索无结果及清空时，弹窗 top、
height 与 footer top 保持一致，长列表内部滚动且底部按钮可见。新增回归 1 passed，既有
能力选择与定时会话配置另 2 passed。Web typecheck、定向 ESLint、production build、
git diff --check、唯一 Alembic head `0157_background_task_aggregate_type_length` 与
CURRENT 唯一性通过；下一切片为 NONE。沿用会话授权仅发布 Web 并完成受管验收与收尾。


### FR-617 会话链接分流与浏览器开页请求单次消费 — DONE

依赖：FR-616 DONE。修复浏览器开页 effect 未消费请求导致父组件更新时重复新建、关闭后
再次弹出的缺陷。请求携带所属会话工具 scope，按稳定 key 只处理一次并清除父级待处理
请求，旧 scope 的迟到请求不能进入新会话。外部 HTTP／HTTPS 链接沿用原生安全新标签
导航，不再进入只代理 Runtime 回环端口的内置浏览器；工作区回环服务与同源文件查看页
继续内部打开，工作区 HTML 文件仍先预览后显式开内部标签。私网网站不等同于工作区服务。

新增受控 Chromium 回归，旧 effect 在编辑草稿／焦点对账更新后真实复现 1 个标签变为
4 个；修复后覆盖外部真实 popup 且不发 Runtime 代理请求、两种回环服务、重复更新不
增页、关闭后不重开、显式重开及会话切换隔离。连同 HTML 同源查看／复制地址和启动页
回归共 3 passed。Web typecheck、定向 ESLint、production build、git diff --check、
唯一 Alembic head `0157_background_task_aggregate_type_length` 与任务状态唯一性通过。
当前及下一可执行切片均为 NONE。沿用会话授权仅发布 Web，执行正式预检、健康／路由
验收及受管收尾，不变更平台服务、服务器配置或持久数据。


### FR-618 会话列表滚动条仅滚动时显示 — DONE

依赖：FR-617 DONE。会话列表滚动条默认透明，仅在实际 scroll 事件后显示；每次滚动
重置单个 1000ms 计时器，停止一秒后恢复透明，悬停不会延长或重新显示。保持原 6px
宽度、透明无边框轨道和可拖动命中区，显隐不切换 overflow 或占用宽度。活动列表也
复用该行为，宿主卸载时清理计时器；不改变正文或文件树滚动条。

扩展已有 Chromium 回归验证初始／悬停透明、真实滚轮后显示、真实滑块拖动不误调宽，
以受控浏览器时钟确认后续 scroll 重置计时且第 999ms 仍显示、第 1000ms 隐藏；显隐
前后几何与边框一致，明确边界拖拽仍正常。连同全屏布局、外部链接／单次开页回归共
3 passed。Web typecheck、定向 ESLint、production build、git diff --check、唯一
Alembic head `0157_background_task_aggregate_type_length` 与任务状态唯一性通过。
当前及下一可执行切片均为 NONE。沿用会话授权仅发布 Web，并执行正式预检、健康／
路由验收及受管收尾，不变更平台服务、服务器配置和持久数据。


### FR-619 新增工作区目录逐级浏览与搜索 — DONE

依赖：FR-618 DONE。新增工作区目录选择器默认全部收起，不再请求 full_index 或递归
构建／匹配整棵目录树；改用已有 workspaceDirectory 接口按需读取当前路径各层的直接
子目录，并完整读取该层分页，缓存按宿主、工作区及父路径隔离。无斜杠时只筛选根层
目录名；例如 adjust/aaa 只在 adjust 的直接子目录中筛选 aaa，不读取其他分支或后代。

目录名称／图标成为独立浏览按钮，点击后搜索栏写入对应相对路径和尾斜杠；再次点击
已展开目录或其折叠箭头会退回上级路径，手动折叠不再被搜索状态覆盖。只有输入路径的
祖先链展开，末层结果默认收起。复选框仅改变工作区目录选择，保留既有父子互斥、数量
上限与名称补全；勾选／取消勾选不改变搜索路径。清空输入及关闭后重开都恢复收起。

Chromium 扩展既有目录回归：根层分页、跨分支／后代同名隔离、手输路径、名称及箭头
展开／折叠、复选框与路径独立、空目录返回、重开默认状态均通过；网络断言确认没有
full_index 或无关分支读取。1440／800／390px 的紧凑布局与列表占比、内部滚动、按钮
可见性均通过，并检查默认及逐级浏览截图。连同侧栏滚动条、链接分流回归共 3 passed。
Web typecheck、定向 ESLint、production build、git diff --check、唯一 Alembic head
`0157_background_task_aggregate_type_length` 与任务状态唯一性通过。
当前及下一可执行切片均为 NONE。沿用会话授权仅发布 Web，执行正式预检、健康／路由
验收和受管收尾，不修改平台服务、服务器配置或持久数据。


### FR-620 会话定位完成后尊重工作区手动收起 — DONE

依赖：FR-619 DONE。修复当前路由的会话索引一直传入工作区分组，导致手动收起后被
自动展开 effect 立即反向覆盖的问题。路由进入／刷新只生成一次 binding 定位请求，
按需加载后续分页并扩大可见行数，目标行挂载且可见后完成滚动并消费请求；重复列表
更新不再持续展开、扩大行数或把滚动位置拉回当前会话。手动收起优先取消未完成请求。

分组在目标行 DOM 就绪的 layout 阶段通知宿主完成定位，避免只依赖父级列表更新而漏掉
子组件扩大可见数量后的挂载。明确重新选择当前会话仍可重新请求定位；普通活动侧栏
切换不会恢复已消费的请求。异步列表分页仍沿用原有宿主、scope 和 binding 契约。

新增 root／普通目录两组 Chromium 回归：第六条会话由第二页自动加载并显示；手动收起
后编辑草稿、两次实际列表轮询刷新、活动侧栏往返均保持收起，仍可手动展开／再次收起；
整页刷新重新执行一次分页定位。旧源码实测在首次手动收起断言失败，修复后两项通过，
连同侧栏滚动条与延迟深链恢复共 4 passed。Web typecheck、定向 ESLint、production
build、git diff --check、唯一 Alembic head `0157_background_task_aggregate_type_length`
与任务状态唯一性通过。当前及下一可执行切片均为 NONE。沿用会话授权仅发布 Web，
完成正式预检、健康／路由验收及受管收尾，不修改平台服务、服务器配置或持久数据。


### FR-621 手动滚动到底部自动隐藏跳转按钮 — DONE

依赖：FR-620 DONE。修复跳转最新回复按钮将显隐绑定到 followLatest／滚动输入意图，
导致一次触控板手势的后续 scroll 事件到底时仍保持显示的问题。isAtLatest 始终按真实
剩余滚动距离和既有 16px 容差更新；停止自动跟随时也测量当前位置，避免尚未离开底部
就显示按钮。自动贴底仍服从原有阅读意图，不用布局或程序滚动伪造用户的跟随选择。

新增已完成长回复回归，先实际滚轮上翻／下翻，再以多个原生滚动位置帧模拟同一向下
手势的惯性阶段，确认到底后无需点击即隐藏、向上离开后重新显示、普通滚轮到底也隐藏；
扩展运行中滚动稳定性回归验证运行态按钮同样收口。旧源码实测剩余距离不超过 2px 时
按钮仍显示而失败；修复后连同流式输出／历史前插／跨会话滚动归属回归共 3 passed。
Web typecheck、定向 ESLint、production build、git diff --check、唯一 Alembic head
`0157_background_task_aggregate_type_length` 与任务状态唯一性通过。当前及下一可执行
切片均为 NONE。沿用会话授权仅发布 Web，执行正式预检、健康／路由验收及受管收尾，
不修改平台服务、服务器配置或持久数据。

### FR-622 工作区收起保持标题锚点并在重展时定位选中会话 — DONE

依赖：FR-620、FR-621 DONE。修复工作区收起导致剩余列表变短、浏览器限制 scrollTop，
从而把靠近顶部的工作区标题向下推的问题。手动切换时先完成标题锚点补偿，按需要保留
最小底部滚动余量，并随向上滚动释放；禁用侧栏的原生滚动锚定以避免重复补偿，同步更新
本地滚动位置，避免后续列表刷新恢复旧位置。

手动展开当前正式会话所属工作区会重新发起一次性 binding 定位，复用既有分页、可见数量
扩展和行挂载后的定位机制。定位等待标题锚点处理完成，选中会话超过前三项也会重新显示；
手动收起仍取消定位请求，不因轮询、草稿编辑或活动列表往返自动展开。

新增靠近顶部且收起触及滚动下界的回归：旧源码标题从 128px 跳到 209px；修复后连续帧、
重复收起／展开均保持标题位置，向上滚动后底部余量归零。扩展根工作区及目录工作区回归，
旧源码重展后第六项消失；修复后重新显示并保持选中，跨多次列表轮询仍在可视区。连同
滚动条 1 秒隐去／拖动和手动到底隐藏跳转按钮，共 5 项 E2E 通过。Web typecheck、定向
ESLint、production build、git diff --check、唯一 Alembic head
`0157_background_task_aggregate_type_length` 与任务状态唯一性通过。当前及下一可执行
切片均为 NONE。沿用会话授权仅发布 Web，执行正式预检、健康／版本／路由验收与受管收尾。

### FR-623 Agent 工作区设置与用户目录 Git 身份 — DONE

依赖：FR-622 DONE。在 Agent 左侧导航底部提供设置入口，设置页采用分类／内容双栏，
首项为 Git 作者与邮箱。初次加载、读取失败及尚未应用配置时留空，不以登录资料或缓存
偏好冒充已生效配置；保存以 Runtime 回读结果为准，失败保留输入并允许重试。返回会话
仍保留原路由与草稿。

新增受既有 Agent 授权保护的 GET／PUT 设置接口，只按当前用户派生根目录，不接受用户 ID
或文件路径。通过固定 OpenHands source lock 已确认的原生 Bash API 执行 Git 配置命令，
不创建 Conversation 或用户消息。用户配置文件原子更新，目录条件 include 只作用于该用户
根目录中的仓库；原有全局身份及仓库显式覆盖保留。每用户锁保护作者／邮箱配对，注册锁
避免并发用户争用共享 Git 配置；拒绝符号链接／硬链接，失败恢复原配置。读回时以临时
bare 仓库实跑条件继承及优先级，验证不通过就不展示为已配置。使用持久项目及 HOME，
不重启或改造现有 Runtime。

235 项 adapter 回归、11 项真实 Git／租户边界／校验回归、5 项 Chromium 定向回归通过。
覆盖两个用户隔离、并发注册、新建子目录仓库继承、已有仓库覆盖、配置缺失／断开／被
覆盖时留空、写入失败恢复、注入／链接拒绝、表单失败重试、桌面／窄屏布局和原导航。
Web typecheck、定向 ESLint、production build、定向 Ruff、新模块 Pyright、git diff --check
及唯一 Alembic head `0157_background_task_aggregate_type_length` 通过。全量 Pyright 与 HEAD
隔离源码对比均为既有 489 项，新增诊断为零。当前及下一可执行切片均为 NONE。
沿用会话授权发布同一提交的 platform 与 web，平台同步更新 api／stream-api／worker，
发布期执行隔离 Runtime 原生 Bash 探针、健康／版本／路由验收与受管收尾。


### FR-624 平台账户目录与资料驱动的 Git 默认身份 — DONE

依赖：FR-623 DONE。用户目录合并 LDAP 与数据库非 LDAP 账户，新增一级虚拟“FlowWeave 平台”
目录；本地账户可由超级管理员编辑姓名、邮箱，既有角色、密码和访问权限保持不变，内置
超级管理员显示默认允许且不提供权限开关。目录在 local 认证模式或 LDAP 暂不可用时仍可
管理平台账户；LDAP 目录同步同时更新已开通账户的姓名、邮箱，确保与目录展示一致。

默认 Git 作者严格取当前用户的 display_name，邮箱取 email；资料缺失或非法时不以登录账号
补全。进入 Agent 工作区、创建会话及后续发送／继续前，经既有原生 Bash API 应用用户目录
配置；运行中消息在短事务内捕获用户资料，事务外执行仍保持租户身份。自动配置跟踪资料
变化，手动配置及旧版无来源标记配置保持优先；界面只展示 Runtime 实际确认的生效值。
沿用每用户锁、原子写、目录条件继承与安全回读，不新增 Conversation 或用户消息。

32 项真实 Git／用户资料／HTTP 授权回归及 248 项 Git／OpenHands adapter 回归通过（包含
重复运行的 Git 用例）；覆盖姓名而非账号、资料缺失、资料更新、手动优先、目录继承、真实
提交作者、权限字段拒绝、普通用户拒绝和 LDAP 故障降级。3 项用户目录 Chromium 回归及
工作区 Git 设置定向回归通过；编辑弹窗几何与截图验收通过。固定实际 Runtime 镜像的隔离
原生 Bash 探针验证并发用户、资料更新、真实提交作者和手动优先，不挂载生产目录。
Web typecheck、定向 ESLint／Ruff、production build、git diff --check 与唯一 Alembic head
0157_background_task_aggregate_type_length 通过；全量 Pyright 与 HEAD 基线均为既有 489 项，
新增诊断零。当前及下一可执行切片均为 NONE。沿用会话授权发布同一提交的 platform 与 web，
同步更新 api／stream-api／worker，保留现有 Runtime Provider 与 Agent Runtime，并完成健康、
版本、路由验收和受管发布收尾。

### FR-625 运行记录紧凑创建、Git 身份与视口内分区滚动 — DONE

依赖：FR-624 DONE。连续／逐步运行新建弹窗删除说明和英文眉题，使用紧凑小标题及
右上角独立关闭按钮；新增并排的 Git 用户、邮箱输入，默认读取当前已认证用户数据库
姓名／邮箱，允许本记录覆盖，不以登录账号代替姓名。连续运行起始节点沿用可访问的
自定义菜单，移除该弹窗残留的原生 select。异步资料加载不覆盖用户已编辑字段。

Git 身份作为逻辑运行记录的 automation_plan_json 元数据保存，无新增数据库列或迁移；
后续节点配置保存、拷贝与便携配置导入／导出保留该值。通过服务端记录 ID 解析进入
StartAttemptRequest，在原生 OpenHands Conversation 创建／执行之前对该记录独立根目录
实跑已验证的 Git 配置和读回；多个记录共用物理 Runtime 时不写同一个目录身份。旧记录
没有该字段时保持原执行路径；不修改提示词、OpenHands 源码或持久消息。

已保存身份在中间记录标题旁以单行显示。工作台高度扣除顶部运行标题条，网格列允许
收缩、内容行使用 minmax(0,1fr)；记录栏、节点详情／配置内容各自内部滚动，画布占据剩余
空间。节点详情标题、切换栏和操作区保持固定，草稿及完成态都不再撑高整个页面。

6 项 Chromium 回归通过：紧凑头部几何／关闭位置、资料默认及手动覆盖、提交和重读展示、
连续／逐步两种模式的长草稿及完成态详情滚动、1440×900／1280×640 视口下文档无溢出、
记录分页固定操作、拷贝和配置保存／显式启动流程。同步修正相关旧 fixture 缺少正式模型
选择及分页仍断言五条的问题，当前既有策略为每页十条。截图验收通过。275 项后端定向
回归通过，包含真实 Git 提交作者、资料／租户隔离、记录默认及覆盖持久化、后续保存和
拷贝／导入导出保留、Runtime 请求根目录绑定、原生创建前配置确认与失败拒绝。
Web typecheck、定向 ESLint／Ruff、production build、git diff --check 与唯一 Alembic head
0157_background_task_aggregate_type_length 通过；Pyright 保持既有 489 项，新增诊断零。
当前及下一可执行切片均为 NONE。沿用会话授权发布同一提交的 platform 与 web，同步更新
api／stream-api／worker，执行健康、版本、路由验收和受管收尾，不重建现有 Runtime。

### FR-626 遗留 Git 默认覆盖修复与目录配置查看／编辑分离 — DONE

依赖：FR-625 DONE。只读实机核对确认用户目录的条件 include 已存在，但多个既有仓库
仍以本地 user.name／user.email 的完整 OpenHands 默认组合覆盖目录配置。此前仅以临时
新仓库核对继承，不能证明这些既有仓库的实际提交身份；本次补齐对应回归及修复。

确认目录默认配置后，在写入／自动应用边界执行一次有标记的遗留修复，只移除完整
openhands / openhands@all-hands.dev 默认对，保留其他仓库自定义身份及无关 Git 配置。
路径校验限制元数据在当前用户根内，不跟随外部工作树、目录 symlink 或非普通文件；
使用 Git config.lock 原子替换姓名／邮箱对，锁冲突保留原文件。显式保存根目录时同步
清除根仓库本身的旧覆盖，让该目录提交身份与保存值一致，子仓库其他自定义身份保留。
自动配置增加已应用资料摘要，检测用户外部修改配置后转为手动优先，后续发送不反写。

GET 设置只读 Runtime 文件及 Git 实际回读，不应用账户资料，也不执行遗留修复；根目录
本身有仓库时展示该仓库的有效身份，不再以临时探针结果冒充它。界面默认查看态，未配置
或读取失败留空，标明目录实读／未配置／失败状态并支持重新读取；查看期间定时及焦点
刷新。点击编辑才为无配置／遗留默认身份补入账户姓名邮箱，已有目录自定义值及未保存
用户输入不被覆盖，保存后回到查看并使用 Runtime 确认值。编辑期间后台读取不覆盖草稿。

269 项真实 Git／资料／记录／adapter 回归通过，新增既有根及子仓库默认对修复、真实
提交作者、手动目录配置回读及后续自动应用保留、外部链接隔离和 Git config.lock 冲突。
固定实际 Runtime 镜像的隔离原生 Bash 探针通过遗留仓库修复、真实提交、并发用户与目录
继承。2 项 Chromium 回归通过查看只读、空值、编辑默认资料、保存失败重试、终端改值
重读、取消后自定义草稿保留及窄屏布局。Web typecheck、定向 ESLint／Ruff、production
build、git diff --check、唯一 Alembic head 0157_background_task_aggregate_type_length
通过。当前及下一可执行切片均为 NONE。沿用会话授权发布 platform 与 web，并在已验证
目标对既有受影响仓库应用同一固定修复、核对实际有效身份；不重启现有 Agent Runtime，
不创建用户提交，不改写历史或服务器 Compose／env，完成健康／路由验收与受管收尾。


### FR-627 工作区设置按钮再次点击返回原导航 — DONE

依赖：FR-626 DONE。打开设置时记住此前的主页、定时任务或会话管理视图；再次点击
设置按钮取消选中并恢复该视图。设置切换不改变路由，保留普通／定时会话及其发送框草稿；
设置中主动选择其他导航后，下一次打开设置使用新的来源视图，不复用旧来源。

5 项 Chromium 定向回归通过，覆盖重复切换、三种来源导航、定时会话路由和两种会话草稿
恢复，以及既有 Git 配置查看／编辑行为。Web typecheck、定向 ESLint、production build、
git diff --check 和唯一 Alembic head 0157_background_task_aggregate_type_length 通过。
当前及下一可执行切片均为 NONE。沿用会话授权仅发布 Web，执行正式预检、健康／路由
验收与受管发布收尾，保留其余平台和 Runtime 服务。


### FR-628 侧边工具临时隐藏悬浮卡与全局偏好分离 — DONE

依赖：FR-627 DONE。原先打开工具及关闭最后一个页签会把悬浮卡设为关闭，并通过
持久化 effect 覆盖全局偏好，导致切换会话后也保持关闭。现在分别保存用户手动偏好
与当前 scope 的工具展示覆盖；展开工具仅临时隐藏当前卡片，关闭页签／工具后按全局
偏好恢复。只有用户手动切换按钮才写全局偏好，工具导航与会话切换均不写入。
工具打开期间仍可手动显示／隐藏卡片，显式修改继续作用于其他会话和刷新后状态。

6 项 Chromium 定向回归通过：全局开启／关闭两种状态下关闭末页签、关闭面板、
全屏关闭后的恢复；侧栏展开期间切换其他会话不受污染；手动开关、刷新持久化、
工作区加载门控与既有大屏卡片布局。Web typecheck、定向 ESLint、production build、
git diff --check 和唯一 Alembic head 0157_background_task_aggregate_type_length 通过。
当前及下一可执行切片均为 NONE。沿用会话授权仅发布 Web，完成正式预检、健康／路由
验收和受管收尾，不重启平台 API 或 Agent Runtime。


### FR-629 输入框换行保持首行上边距 — DONE

依赖：FR-628 DONE。修复末尾空行未纳入输入框高度测量造成的光标滚动，
并使单行、多行和自动折行使用一致的首行上边距。仅涉及共享 Web 发送框及定向浏览器回归。

隐藏测量节点追加仅用于测量的零宽占位符，以保留末尾空行；测量宽度按左右内边距
扣除，不再误用上下内边距。移除多行专属 padding 与状态，让所有未溢出的输入使用
相同上边距，并在内容缩回十行内时清除残留内部滚动。真实草稿内容不加入占位符。

新增 Chromium 回归在修改前复现第二行高度仍为 42px，修复后通过；覆盖连续末尾
换行至十行、超过十行滚动、缩回短文本和自动折行的首行位置。连同既有侧栏挤压
重排回归共 2 项通过，截图验收通过。Web typecheck、定向 ESLint、git diff --check
和唯一 Alembic head 0157_background_task_aggregate_type_length 通过。当前及下一
可执行切片均为 NONE；未进行远端发布。


### FR-630 内置浏览器隔离预览的资源代理 — DONE

依赖：FR-629 DONE。修复部署前缀丢失、base 重复改写及 Vite 模块／样式资源绕过
Runtime 代理的问题。HTML、模块 import／export／动态字面量 import、Vite 注入样式、
CSS url／import 和本地重定向统一保留代理范围及原查询参数，二进制响应保持原样。
入口 HTML 由宿主携登录 Cookie 获取，再以 srcDoc 放入 opaque-origin sandbox；
模块与资源使用 15 分钟、绑定用户登录会话／工作区／binding／端口的加密读取授权，
每次请求重新核验原登录会话与工作区权限。授权不能用于平台 API，不能跨端口或工作区，
用户退出登录／禁用／会话撤销后失效。预览内 fetch／XHR 不携带平台凭据，允许受控
GET 预检；不新增 POST 或 WebSocket／HMR 代理。存储不可用时仅提供当前文档生命周期
的独立内存存储，不共享宿主的 localStorage／sessionStorage。主站同源权限不开放。

预览授权不会传给 Runtime；响应禁止缓存及 Referer，应用 Nginx 不记录浏览器代理 URL，
API 访问／异常日志脱敏授权字面量。异步加载按 source（含 binding）隔离，切换／关闭
取消旧请求并忽略迟到响应。同步更新两条浏览器 OpenAPI 契约，不混入既有其他契约漂移。

22 项 Python 单测通过，含真实登录会话撤销、权限范围、过期、篡改、读取限制及
内容转换；4 项 Chromium 定向回归通过，新增真实 Vite／React 服务与正式 Python
代理管线，覆盖部署前缀、模块依赖、动态 import、CSS／图片、带 JSON 请求头与
credentials 的 GET／XHR、opaque origin、父页面及临时存储隔离，并检查截图。
Web typecheck、定向 ESLint、production build、定向 Ruff、新增模块 Pyright、Python
解析、浏览器 OpenAPI 对照、git diff --check、唯一 Alembic head
0157_background_task_aggregate_type_length 与状态唯一性通过。额外尝试的
8 项 tests/test_domain.py 因本机 Docker socket 不可用，在数据库 fixture 初始化阶段
受阻，未记为通过；既有全量 OpenAPI 快照仍有其他历史漂移，本次只核对浏览器路由。
当前及下一可执行切片均为 NONE；未修改 Runtime、数据库或远端环境，未部署。


FR-630 发布补记（2026-10-22）：用户明确授权部署后，以已提交版本
`c39622db69f7f1817e4fc20481208641f06d8263` 分别通过 platform／web 正式预检，
使用受管最小 git archive 上下文构建 linux/amd64 镜像；平台／Web 归档 SHA-256 分别为
`44ef1264b3286d0675b63ba6b2ea55f2d7801e90206966569193a9057a81b14a`、
`86de9b92999bc9c20b1a54fe29b04ad8f0e0adb72ab0cd596a6dad5bc198b4d3`。
保留旧镜像回滚标签，正式 migration 退出码为 0，api／stream-api／worker／web 均以
同一提交的 OCI revision 运行并通过健康检查；Runtime Provider 容器身份保持不变。
公网健康／readiness、前缀静态资源、Agent 深层路由及宿主登录入口均返回 200。

使用正式浏览器代理读取问题会话对应的实际容器服务，并在真实 Chromium 的 opaque
iframe 中加载；页面成功显示 FlowWeave 登录界面，31 项预览响应带 CORS 头，未发生
浏览器脚本异常，模块／样式资源正常。该临时前端自身的认证 GET 接口仍返回 500，
属于后续登录的独立服务问题，没有将其记为认证成功。全新公网浏览器上下文的深层路由
正常显示登录页，API 请求保留 /flowweave 前缀。platform／web 的 remote-release-finish
均完成，只回收工具判定的三份过期成功上下文，保留最近三份和所有引用版本，镜像删除
候选为零；未修改服务器 Compose／env、Runtime、工作区或持久数据。


### FR-631 内置浏览器资源连接复用与完整加载反馈 — DONE

依赖：FR-630 DONE。Runtime Provider 的浏览器资源请求从两个通用控制线程移到独立
四线程读取池，避免静态模块请求排队或占用终端／生命周期控制容量。按经逐请求所有权
校验的不可变容器 ID 复用最多八条短时 stdio HTTP 连接；容器内仍只执行固定的回环
GET 传输脚本，无新监听端口、Runtime 文件、Agent 控制协议或镜像变更。空闲十五秒／
最长两分钟后退出，Provider 回收或关闭时释放连接；读失败、管道断开、进程退出后
移除连接，容器 ID 变化不能复用旧连接。保留查询、二进制响应、重定向不跟随、2 MiB
大小限制和 HTTP 头白名单，禁用环境代理；不缓存权限、generation 或资源内容。

浏览器在获取 HTML 和加载模块两个阶段持续展示覆盖层，经过两帧确认 body 中有文字
或可见媒体后才收起。消息验证当前 WindowProxy、opaque origin 与加载 nonce；切换
source／binding、关闭及重试均取消旧请求并忽略迟到消息。脚本启动失败提供重试，
二十五秒未显示提示加载较慢，迟到渲染仍可正常收口。保留 iframe sandbox 隔离和当前
原生浏览器地址栏／文件查看器行为；检查加载反馈截图。

29 项 Python 回归通过，包括真实子进程／回环 HTTP 的连接复用、四路并发结果隔离、
容器身份切换、进程故障／空闲／寿命回收、关闭、超大响应与非法目标，以及 Provider
逐请求所有权校验和 API／Worker 角色限制。8 项 Chromium 回归通过，包括真实 Vite
配合正式 Python 内容改写和新传输池、延迟模块加载覆盖层、伪造消息拒绝、脚本失败
重试、慢页面恢复及跨 binding 迟到响应隔离。Web typecheck、定向 ESLint、production
build、Ruff、传输模块 Pyright、Python AST、git diff --check、唯一 Alembic head
0157_background_task_aggregate_type_length 与 CURRENT 唯一性通过。Provider 严格
Pyright 的四个未访问路由函数诊断与 HEAD 隔离源码一致，没有新增诊断。

本地同一 FlowWeave Vite 页面与正式 API／内容改写链路的 Chromium 对比，使用本机
Python 子进程代替 Docker exec（未连接生产或 Docker daemon）；旧逐请求启动／双线程
与新四线程池均读取实时资源。预热后连续三次旧页面显示为 1355／1353／1351ms，新为
303／307／313ms，中位数从 1353ms 降到 307ms，约减少 77%。旧方案每次约 36 个
进程，新方案首次四个连接，后续三次零新增进程。该本地结果不含真实 Docker、远端
网络及生产负载，不作为线上耗时承诺。当前及下一可执行切片均为 NONE；未部署，
未更改 Runtime 镜像、OpenHands、数据库或服务器配置。发布涉及 Provider，须按
runtime 范围预检并核对活跃会话门禁，不能作为普通 platform 发布。


FR-631 发布补记（2026-10-22）：用户明确授权部署后，以已提交版本
`b6685822c83c501910c00fa4f24c72bbc3bfcdb3` 通过 runtime／web 正式预检，
分别准备受管 platform／web 最小上下文，其归档 SHA-256 为
`729fb345ae6b4aff29c806a9efefb6a815ecc2ab2c78f0f19601c8e4948da1ae`、
`47d967344033c24a1cb426eec9464cec16206754c1123e80e4ed68a5e0908ee3`。
保留原平台、Provider 与 Web 镜像的精确回滚标签；构建后及迁移后再次通过原生
Conversation 分页目录核对两个受管 Runtime，运行中会话数均为零，再执行服务切换。
正式 migration 退出码为 0，同步更新 runtime-provider／api／stream-api／worker／web，
五项服务运行同一提交的 linux/amd64 镜像并通过健康／revision 核验。两个既有 Agent
Runtime 的容器、镜像及原生 Conversation ID 集合保持一致，原生 ready 通过。
未构建或替换 Agent Runtime 镜像，未修改服务器 Compose／env、工作区或持久数据。

真实 Chromium 通过正式代理加载原问题容器的 5186 页面，登录页可见、opaque origin
保持、34 个资源响应具有 CORS 头，脚本异常为零。全新公网浏览器的 Agent 深层路由
显示登录页，API 请求保留部署前缀；公网健康／readiness、根登录入口及带前缀的未认证
API 边界通过。另读取线上工作台静态模块，核对新的加载握手及资源加载提示已发布；
覆盖层行为沿用该提交的八项定向浏览器回归，不将手工 iframe 探针记为完整工作台操作。

停止并行冒烟后，同一实际容器页面独立测量三次：首次根内容 945／894／962ms，
登录页 DOM 1051／1006／1104ms，可见等待 1327／1309／1310ms；初始 HTML 请求
（含 CLI 开销）250／127／136ms。合并初始请求与可见等待约 1.44–1.58 秒；此前同一
代理页面登录 DOM 约 2.9–3.3 秒，本次约 1 秒。这是本机浏览器访问真实远端服务的
小样本，不代表所有网络或负载。该临时 Vite 前端自身的认证 GET 仍返回 500，未记为
登录成功。platform／web 的 remote-release-finish 完成，仅回收五份工具判定的过期
成功上下文，保留最近三份和引用版本，镜像删除候选为零。唯一 Alembic head 仍为
0157_background_task_aggregate_type_length，当前及下一可执行切片均为 NONE。


### FR-632 会话配置筛选栏与能力列表防遮挡 — DONE

依赖：FR-631 DONE。Skill 组合筛选新增一行后，固定 Grid 行数将统计栏压缩，
列表首项与统计说明重叠。能力页改用纵向 Flex，标题、页签、筛选、统计、错误提示
和底部操作保留自身高度，仅能力列表占用剩余空间并内部滚动；认证页保留原布局。

新增既有会话／新建草稿两项 Chromium 回归，修复前复现统计栏与列表重叠 13px，
修复后连同三项既有回归共 5 项通过。覆盖 1440×1000、1440×600、640×640，
组合筛选出现／消失、首项实际命中与选择、列表滚动及底部操作可见；截图验收通过。
Web typecheck、定向 ESLint、production build、git diff --check、唯一 Alembic head
0157_background_task_aggregate_type_length 与 CURRENT 唯一性通过。
当前及下一可执行切片均为 NONE；沿用当前会话授权仅发布 Web，并执行健康、版本、
路由及受管发布收尾。


### FR-633 侧边聊天引用返回来源会话与原文定位 — DONE

依赖：FR-632 DONE。侧边输入框引用原为没有点击处理的 span，发送后也未将来源
导航传给消息组件。现改为可键盘操作的按钮，输入框／发送后的引用共用宿主导航，
使用正式 source binding／event ID 返回会话并滚动、高亮引用原文。工具全屏时恢复
主会话可见，保留当前侧边聊天页签及未发送内容，不创建额外消息或会话。

定位请求与目标 binding 绑定，等待正式 hydration，按既有历史缓存恢复接口揭示目标
事件；传给主正文的请求再次校验 scope，不影响侧边临时会话。重复点击重新定位；
拖入的整会话引用正文为标题时，仅以显式 event ID 定位该事件，不按标题猜测事件。
沿用原生事件正文及已有短时高亮；结束后只清理本次仍保留的浏览器选区。

修复前 Chromium 复现引用缺少可操作入口。6 项定向回归通过，覆盖首次发送引用、
原文已滚出视口后的输入／消息引用定位、键盘 Enter、工具全屏恢复、侧边草稿保留、
跨 binding 拖入引用及标题回退、侧边会话隔离、附件与控制按钮；截图验收通过。
Web typecheck、定向 ESLint、production build、git diff --check、唯一 Alembic head
0157_background_task_aggregate_type_length 与 CURRENT 唯一性通过。
当前及下一可执行切片均为 NONE；沿用会话授权仅发布 Web，执行健康、版本、路由与
受管发布收尾。

### FR-634 运行中再次发送保留已展示的正式事件分支 — DONE

依赖：FR-633 DONE。核对既有会话反馈及 FR-498 消息投递路径：发送前身份快照只含
REST 缓存，遗漏已由 WebSocket 展示的正式用户事件；新请求等待回执时，已有轮次可能
被误判为本次待认领分支并连同过程事件隐藏。发送与重写现以正式事件 ID 补齐当前
binding 的完整已知身份，包括已显示流事件、待绘制帧及先前回执的正式 cursor；再次
投递既有条目时重新采样。REST 展示与流暂存共用同一待确认分支判定，已认领用户事件
不再被其他发送隐藏；沿正式父关系和工具引用追踪时止于所属用户轮次，回执正序或
反序到达均独立释放已确认轮次，保持新分支门控与稳定气泡认领，不猜正文或时间。

验收：原源码在第二次发送时将先前已显示的 6 项过程全部隐藏；先补身份与已认领保护
后，重叠回执仍会阻塞旧分支，反序回执也能复现跨轮隐藏。最终 5 项新增 Chromium 回归
全部通过，覆盖流领先、回执领先、重叠／反序回执及其他入口产生的流轮次；旧过程项数、
气泡 DOM 身份、独立释放、新分支隔离与无重复投递均通过。连同 3 项消息身份、10 项
读取协调／滚动及 5 项缓存／会话隔离／快捷键回归，共 23 项定向检查通过。

Web typecheck、定向 ESLint、production build、git diff --check、任务状态唯一性与
依赖核对通过；构建仅有既有大 chunk 提示。Alembic 唯一 head 仍为
0157_background_task_aggregate_type_length。仅修改 Web 与协作文档，未部署，未改变
Runtime、API、数据库或正式事件。当前及下一可执行切片均为 NONE。

FR-634 发布补记（2026-10-23）：用户明确授权部署后，以已提交版本
`63f2389bb55da4989dfca1a739e39791945a98ec` 通过 Web 正式预检，使用
remote-release-prepare 的最小上下文，归档 SHA-256 为
`35c089a4d955315df9921941bd4ec828a72fedd392172073649631faad64f0d2`。
保留原 Web 精确回滚镜像后构建并仅重建 Web，新镜像为 linux/amd64，OCI revision
与该提交一致；镜像 ID 为
`sha256:545b4cf8cca1142f5446a0819242caacf5d2b1e425bf64b5a99ae3afd402df63`。
其余运行容器的身份和镜像保持一致，API／stream-api 的 health 与 readiness 通过。

在当前用户实际访问入口的新 Chromium 上验证登录页、Agent 深层路由、带前缀 API
请求及未认证边界；公网工作台模块 SHA-256 与容器内文件一致。5 项竞态回归使用线上
实际静态资源及受控 API／WebSocket 全部通过，未向真实会话发送测试消息；该结果不
冒充真实 Runtime 并发投递验收。根入口 FastGPT 登录页可见。本机部署配置中的历史
访问入口返回 502，故公网验收使用当前 CLI 与用户会话入口，且以资源哈希确认同一版本。

remote-release-finish 完成健康／revision 门禁及受管容量收尾：上下文删除候选为零，
仅移除工具判定的一个过期精确 Web rollback tag，保留当前与最近三个回滚镜像及
引用版本；未修改服务器 Compose／env、Runtime、数据库、卷或工作区。

### FR-635 工作区与置顶区折叠偏好持久化 — DONE

依赖：FR-634 DONE。根工作区、各目录和置顶区的折叠状态改为浏览器本地偏好，
按已认证用户、会话宿主和工作区隔离。授权工作区尚未返回或 scope 变化时不将默认值、
旧 scope 状态写入新 scope；损坏的存储内容安全回退。退出后同账户再次登录恢复自身
偏好，其他账户和工作区保持独立。

刷新或自动选中会话尊重已保存的折叠状态，显式跳转及活动会话双击仍按正式 binding
展开、加载分页并定位。用户展开当前会话所在分组时仍揭示超出前三项的目标，手动
折叠继续保留标题滚动锚点。置顶会话的显式定位也会展开置顶区。

5 项定向 Chromium 回归通过：根／目录的轮询与刷新恢复、深分页目标定位、活动会话
双击、置顶持久化、离开后重进、工作区隔离、账号切换和滚动锚点。同步更新账号测试
中已过期的列表响应和导航预期。Web typecheck、定向 ESLint、production build、
git diff --check、CURRENT 唯一性与依赖检查通过；构建仅有既有大 chunk 提示。
Alembic 唯一 head 为 0157_background_task_aggregate_type_length。当前及下一
可执行切片均为 NONE。用户已授权提交并部署，仅发布 Web，按正式预检、受管最小
上下文、健康／版本／路由验收和 remote-release-finish 完成发布。

### FR-636 顶部标签切换保留在途消息并恢复正式事件 — DONE

依赖：FR-635 DONE。顶部切到节点资产／流程等页面会卸载会话工作台，原先 ref 内的
本地发送气泡及回执认领身份随之丢失；返回时若 hydration 仍是投递前的正式窗口，
页面便只剩上一轮回复。用户、宿主、工作区隔离的临时 Query 内存现保留未确认投递
的气泡身份，旧实例的迟到回执更新同一份投影，新实例订阅后继续按正式 cursor 认领。
不重复投递，不按正文或时间猜身份，不将展示快照写入持久存储或 Runtime。

返回时恢复有界的正式事件确认与补读，避免原空闲 hydration 阻止恢复；请求仍在途时
保留提交提示。每次实际重新选择会话独立触发运行中补读，既有终态热快照继续复用。
正式 REST 已观察到的气泡在卸载时释放，避免后续最新窗口之外的旧轮次被本地投影
重新插入；其余临时投影在无观察者五分钟后回收，退出／换账户清空，迟到回执校验身份。

新增 6 项 Chromium 回归覆盖 Workspace／Flow Node 两种宿主及返回时仍在投递、离开
期间接受、离开前接受三种时序。原源码复现返回后发送气泡消失；修复后验证同一气泡
跨回执／正式事件认领、正式过程与回复恢复、单次投递、跨会话隔离及已确认投影释放。
连同消息身份、运行中再次发送、读取协调、热缓存、前台恢复、账号切换及工作区导航，
共 31 项定向浏览器检查通过。Web typecheck、定向 ESLint、production build、
git diff --check 与 CURRENT 唯一性／依赖核对通过；构建仅有既有大 chunk 提示。
当前源码 Alembic 唯一 head 为 0158_schedule_china_timezone，本切片未修改数据库迁移、
API 或 Runtime。当前及下一可执行切片均为 NONE；未部署。

### FR-637 分屏悬浮卡手动开关与全局偏好隔离 — DONE

依赖：FR-636 DONE。侧边工作区工具打开时，悬浮卡按钮只修改当前 scope 的临时状态，
不写入全局偏好；关闭末页签或工具面板后恢复全局状态。补充全局开启／关闭、分屏
手动切换、跨会话隔离和关闭恢复的定向浏览器验证。本切片仅修改 Web，不部署。

验收：7 项 Chromium 定向回归通过，覆盖全局开启／关闭时分屏反复手动切换、
关闭末页签／面板／工具全屏后的恢复、跨会话与刷新偏好、工作区加载门控及既有卡片
布局。Web typecheck、定向 ESLint、git diff --check 通过；Alembic 唯一 head 仍为
0158_schedule_china_timezone。CURRENT 唯一性与依赖核对通过，当前及下一可执行
切片均为 NONE。未部署。

FR-636／FR-637 发布补记（2026-10-23）：用户明确授权一并发布两项修复后，以
`f39d09782679b8320f32cc8017d6c797c5c1655e`（包含 `6e9679e0`）通过 Web 正式预检，
使用 remote-release-prepare 的受管最小上下文，归档 SHA-256 为
`da2954b88f9f4f64b8e52db6f6cbd86c52ff5b135770f06fc242ff27dcf02844`。
保留原 Web 精确回滚镜像后构建并仅重建 Web；新镜像为 linux/amd64，OCI revision
与目标提交一致，镜像 ID 为
`sha256:4474cfd6a2136935924dd42d77ca27ae7a5db421c559cabc8a5b25bdcbf0c971`。
其余 37 个运行容器的身份、镜像和启动时间保持一致，API／stream-api 健康及 readiness
通过；未修改远端 Compose／env、Runtime、数据库、卷或工作区。

本地 13 项定向 Chromium 回归通过。实际公网入口的新浏览器验证登录页、Agent 深层
路由、带前缀 API、未认证边界和根登录入口，页面脚本错误为零；线上工作台模块
SHA-256 与容器内文件一致。使用线上实际静态资源和受控 API／WebSocket 的 8 项回归
通过，覆盖分屏开关两种全局偏好及 Workspace／Flow Node 顶部切换的三种投递时序；
未向真实会话发送测试消息，不将其记为真实 Runtime 并发验收。

remote-release-finish 完成健康／revision 门禁和受管发布收尾，仅回收一份工具判定的
过期成功 Web 上下文，保留最近三份及所有引用版本；镜像删除候选为零。

### FR-638 自动化详情单屏布局、提示词弹窗与任务独立展开 — DONE

依赖：FR-637 DONE。限制业务提示词预览高度，超出后通过弹窗阅读全文；详情区按
可用高度在独立区块内滚动展示全部运行会话，保留标题、配置摘要和操作按钮，避免长内容撑出页面滚动。
任务列表支持多个任务独立展开与收起，切换运行会话不收起其他任务。
仅修改 Web 和定向浏览器回归，不部署。

验收：7 项定向 Chromium 回归通过，覆盖长提示词／40 条运行记录在三种桌面窗口
尺寸下的单屏布局、列表独立滚动、弹窗全文／Esc／关闭与焦点恢复、短提示词、
多任务独立展开与会话跳转，以及既有任务编辑／路由／会话配置和北京时间展示。
Web typecheck、定向 ESLint、git diff --check 与任务状态唯一性／依赖核对通过。
Alembic 唯一 head 仍为 0158_schedule_china_timezone。本切片仅修改 Web 与协作
文档，当前及下一可执行切片均为 NONE；未部署。


FR-638 发布补记（2026-10-23）：用户授权部署后，以已提交版本
`acf2b86176dee66f11819870c2e32155a5743a35` 通过 Web 正式预检，使用
remote-release-prepare 的最小上下文，归档 SHA-256 为
`c961edad0b2760ca000184ed8ad3a3a2e389026b4d3d5f557571d8d51130e5e5`。
保留原 Web 精确回滚镜像后，仅构建并重建 Web。新镜像 linux/amd64 与 OCI revision
核对通过，镜像 ID 为
`sha256:2ddc7c9d822050113e2fedf3f07e51065e7a173bf253cbf9bab88477239a9c50`。
其余 37 个运行容器的身份、镜像与启动时间保持一致，API／stream-api 的 health 与
readiness 通过；未修改远端 Compose／env、Runtime、数据库、卷或工作区。

实际公网入口的新浏览器验证登录页、Agent 深层路由、API 前缀、未认证边界和根
登录入口，页面脚本错误为零；线上工作台模块 SHA-256 与容器内文件一致。使用线上
实际静态资源及受控 API／WebSocket 的 7 项回归通过，覆盖详情单屏、40 条运行记录
在区块内滚动、提示词弹窗、多任务独立展开及既有编辑／路由／会话配置／时区展示。
未向真实会话发送测试消息，不将其记为真实 Runtime 业务验收。

remote-release-finish 完成健康／revision 门禁与受管发布收尾，仅回收工具判定的
一份过期成功 Web 上下文，保留最近三份及所有引用版本；镜像删除候选为零。

### FR-639 消息刻度预览已缓存但未渲染的历史正文 — DONE

依赖：FR-638 DONE。刻度条读取当前 binding 已预取历史消息的正式内容，沿用正文的
用户可见内容投影与内部协议过滤；保留历史按需渲染、正式事件 ID 定位和会话隔离。
历史与正文刻度按正式事件 ID 去重，预览包含真实提问、display_content 与上下文中的
用户正文，空消息沿用既有提示；缓存消息进入正文后保持相同刻度与内容。

验收：修复前真实 Chromium 在分页重叠时复现 7 个刻度（应为 5 个），缓存预览统一
为占位文本。新增鼠标／键盘两项回归通过，覆盖未渲染消息预览、正文投影与协议过滤、
分页／最新窗口去重、无额外请求或滚动、点击揭示定位和切换会话隔离；连同既有刻度
响应式布局、历史分页滚动及两项节点历史回归，共 6 项通过，预览截图核对通过。
Web typecheck、定向 ESLint、git diff --check、CURRENT 唯一性及依赖核对通过。
Alembic 唯一 head 仍为 0158_schedule_china_timezone。仅修改 Web 与协作文档，
当前及下一可执行切片均为 NONE；未部署。

### FR-640 定时任务详情选择与箭头折叠解耦 — DONE

依赖：FR-639 DONE。点击任务内容只选择并显示详情；只有箭头切换运行会话列表
展开状态，收起不清空详情选择。移除任务行更多操作菜单，沿用详情操作入口，保持
行内统一视觉。保留直接进入运行会话时的初次定位，不让轮询重新展开手动收起任务。
验证 Web typecheck、定向 ESLint、定向 Chromium 回归与 diff／任务状态核对。

验收：8 项定向 Chromium 回归通过，覆盖标题／状态点击、折叠时详情、箭头独立
切换、多任务展开、Enter／Space 键盘操作、活动会话轮询不重新展开、从收起任务
返回详情及详情编辑；同时回归单屏／提示词弹窗、深层运行会话配置、草稿恢复、
设置导航与北京时间展示。截图确认统一行样式和菜单移除。Web typecheck、定向
ESLint、git diff --check、任务状态唯一性与依赖核对通过。Alembic 唯一 head 仍为
0158_schedule_china_timezone；当前及下一可执行切片均为 NONE，未部署。

FR-639／FR-640 联合发布补记（2026-10-23）：用户明确授权两个提交一起部署，
以包含 `51de5e78` 与 `1dfe0a06` 的固定提交
`1dfe0a06cf7554ed3612f59eb86cb05fa6c66d9e` 通过 Web 正式预检，并使用
remote-release-prepare 最小上下文。源归档 SHA-256 为
`bcc86ec6f5a72c5e3299d368f3db9b2dba94eba5599aec5d77e09e5ff30af16d`。
保留原 Web 精确回滚镜像后，仅构建并重建 Web，linux/amd64 与 OCI revision
核对通过。新镜像 ID 为
`sha256:afa2e3b59b253333f03990a9ee3bf3813bfb177a881f616e8428ad79ba681b5b`。
其余 37 个运行容器身份、镜像与启动时间保持一致；API／stream-api health 与
readiness 通过。未修改远端 Compose／env、Runtime、数据库、卷或工作区。

Web typecheck、定向 ESLint 与本地 10 项 Chromium 回归通过。实际公网入口的
全新浏览器验证登录、Agent 深层路由、API 前缀、未认证边界和根登录入口，页面
脚本错误为零；工作台模块 SHA-256 与容器内文件一致。使用线上实际静态资源与
受控 API／WebSocket 的 10 项回归全部通过，覆盖缓存历史刻度的鼠标／键盘预览、
正式 ID 定位、选择与箭头折叠解耦、轮询不重新展开、详情编辑、草稿恢复与既有
单屏／弹窗／会话配置／时区展示。未向真实会话发送测试消息。

remote-release-finish 完成健康／revision 门禁与受管发布收尾，工具回收一份过期
成功 Web 上下文及一个过期精确 rollback tag，保留最近三份成功上下文、回滚版本
和所有引用版本；未清理共享 BuildKit、卷、Workspace 或数据库备份。

### FR-641 顶栏临时标签刷新完整恢复 — DONE

依赖：FR-640 DONE。按登录用户在浏览器会话内保存全部已打开的设置／运行临时标签与
顺序，刷新时恢复未选中标签，保留现有选中路由与关闭行为；退出或换账号清空当前
标签状态，恢复时过滤无权设置和无效数据。只修改 Web 与定向回归，不部署。

验收：14 项定向 Chromium 回归通过，覆盖选中／未选中设置标签及运行标签的顺序恢复、
全部标签未选中时刷新、关闭结果持久化、账号隔离、权限变化、退出清理及标签存储
损坏／不可用降级；节点会话标签刷新后可回到原会话和连续运行记录。修复返回时
懒加载导致记录选择被路由初始化提前清除的问题，并回归两种宿主三种消息投递时序。
仅保存用户隔离的浏览器会话导航信息，不持久化页面内容或任意 history state；迟到
运行详情响应不能跨登录身份更新或重新创建已关闭标签。Web typecheck、定向 ESLint、
git diff --check、CURRENT 唯一性与依赖核对通过。Alembic 源码唯一 head 仍为
0158_schedule_china_timezone。当前及下一可执行切片均为 NONE；未部署。

FR-641 发布补记（2026-10-23）：用户授权部署后，以已提交版本
`1b727db91348bbb5d876a4c29e2d9e3f87c45572` 通过 Web 正式预检，并由
remote-release-prepare 准备最小上下文，源归档 SHA-256 为
`c67ecf7851e21bc4b6e5c3826d58346e0ae01af810d2064dbb7ae27ce926bdd5`。
保留旧 Web 精确回滚镜像后，仅构建和重建 Web；linux/amd64 与 OCI revision
核对通过，新镜像 ID 为
`sha256:8242632991f7d31338f87c73e84984eb0186c0ea0f3a911c531f90c9ebd800e5`。
发布连接在新服务启动后因本机网络中断未返回最终回执，未重复发布；重新通过只读
独立核验确认当前镜像与服务、HTTP、API／stream-api health 和 readiness 均通过，
其余 37 个运行容器启动时间均早于本次发布上下文创建时间。未修改远端 Compose／env、
Runtime、数据库、卷或工作区。

全新公网页面验证登录、Agent 深层路由、API 前缀、未认证边界和根登录入口通过，
页面脚本错误为零；入口脚本和工作台模块 SHA-256 与容器内文件一致。线上实际
静态资源配合受控 API／WebSocket 的 14 项回归全部通过：首次 9 项通过，5 项在
页面导航阶段因本机断网／DNS／网络切换失败，网络恢复后仅补跑该 5 项并全部通过。
覆盖标签完整恢复／关闭／顺序／权限与身份隔离、存储降级、节点运行记录恢复及
两种宿主三种投递时序，未向真实会话发送测试消息。

remote-release-finish 完成版本和健康门禁及受管发布收尾，上下文删除候选为零，
仅回收一个过期精确 rollback tag，保留最近三份成功上下文和所有引用版本；
未清理共享 BuildKit、容器、卷、Workspace 或数据库备份。


### FR-642 文件预览与内置浏览器外链新标签打开 — DONE

依赖：FR-641 DONE。统一 HTML 文件预览的外部 HTTP(S) 链接为原生浏览器新标签，
保留当前文件与本地资源；工作区服务页面内的动态外链和地址栏同样遵守该规则。
保持 HTML 文件脚本禁用和 Runtime 页面隔离，验证独立预览、弹窗与内置页签入口。
仅修改 Web 与定向回归，不部署。

验收：9 项 Chromium 定向回归通过，覆盖独立文件页、中央预览和内置页签内的
外链，覆盖原 `_self`／`_top`／命名 target、协议相对链接、动态外链与地址栏输入。
外部页面可正常执行自身脚本且 opener 为空，原报告／服务和会话路由保持；本地文件、
服务与页内链接不被改为外链，未调用外部网址的 Runtime 代理。回归加载、脚本失败
重试、慢加载恢复、迟到会话响应与既有正文链接处理。Web typecheck、定向 ESLint、
git diff --check、CURRENT 唯一性与依赖核对通过；Alembic 源码唯一 head 仍为
0158_schedule_china_timezone。当前及下一可执行切片均为 NONE；未部署。


FR-642 发布补记（2026-10-23）：用户授权部署后，以已提交版本
`4d311c2b0170ea6b22ca0db4f606cc916cf57c18` 通过 Web 正式预检，并使用
remote-release-prepare 最小上下文；源归档 SHA-256 为
`6f84f1bed0ad8b0f5cec5ea46abb0bf8dd2c64ce85f0042b2ff047586a77fa35`。
保留旧 Web 精确回滚镜像后，仅构建并重建 Web；linux/amd64 与 OCI revision
核对通过，新镜像 ID 为
`sha256:cdde32ac59f4ed98b7eb575e03deacf4903d9cdf563e30de04593e205a0faedb`。
其余 37 个运行容器的身份、镜像与启动时间保持一致，API／stream-api health 与
readiness 通过；未修改远端 Compose／env、Runtime、数据库、卷或工作区。

全新浏览器验证实际入口的登录页、Agent 深层路由、带前缀 API、未认证边界及根
登录入口通过，页面脚本错误为零；入口脚本与工作台模块 SHA-256 均与容器内文件
一致。使用线上实际静态资源及受控 API／WebSocket 的 9 项 Chromium 回归通过，
覆盖独立预览、中央弹窗与内置页签外链新开原生浏览器标签、动态链接与地址栏、
opener 隔离，以及既有服务加载／失败重试／慢加载／会话隔离；未向真实会话发送
测试消息，不将其记为真实 Runtime 业务验收。

remote-release-finish 完成版本、健康门禁与受管发布收尾，仅回收工具判定的一份
过期成功 Web 上下文与一个过期精确 rollback tag，保留最近三份成功上下文、回滚
版本和所有引用版本；未清理共享 BuildKit、容器、卷、Workspace 或数据库备份。


### FR-643 置顶会话独立排序与取消置顶定位 — DONE

依赖：FR-642 DONE。置顶区复用整行原生拖拽，按用户／宿主／工作区保存本机展示顺序，
不改原工作区排序；取消置顶成功后展开原工作区，逐页加载并滚动、高亮目标会话，
不改变正在查看的会话。验证刷新恢复、跨工作区拖动、分页定位及失败回滚。

验收：11 项 Chromium 定向回归通过，覆盖跨工作区置顶排序、刷新／重新进入恢复、
账号隔离、失效／重复 ID 和存储损坏／不可用降级；覆盖根工作区、项目工作区、
当前活动会话取消置顶后的三页定位、保存失败恢复和迟到响应隔离，并核对定位截图。
拖拽引用、普通列表排序／保存失败重试／边缘自动滚动／新会话位置及手动折叠保持
回归通过；既有普通排序测试补充悬停标题以显示其新建入口，不强制点击隐藏按钮。
Web typecheck、定向 ESLint、git diff --check、CURRENT 唯一性与依赖核对通过；
Alembic 唯一 head 仍为 0158_schedule_china_timezone。仅修改 Web 和协作文档，
当前及下一可执行切片均为 NONE；未部署。


### FR-644 用户消息气泡雾绿配色 — DONE

依赖：FR-643 DONE。将共享会话气泡的暖灰背景调整为近白、低饱和雾绿，边框同步采用
淡绿色，使长文本大面积底色与平台绿色视觉协调。仅修改配色，验证短消息、长消息和
既有消息展示；仅修改 Web 与协作文档，不部署。

验收：Web typecheck 和 2 项既有 Chromium 定向回归通过，覆盖消息正文／公式与分屏
换行布局。实际页面截图核对短消息和多段长消息，背景为 #F1F7F3、边框为 #DEE9E1，
保留原文字对比、气泡尺寸与交互。git diff --check、CURRENT 唯一性和依赖核对通过；
Alembic 唯一 head 仍为 0158_schedule_china_timezone。当前及下一可执行切片均为 NONE；
未部署。


FR-643 发布补记（2026-10-23）：用户授权部署后，以已提交版本
`02e1790bd98f3d5ec5f0df5a64d3c2cbf099eb5c` 通过 Web 正式预检，并由
remote-release-prepare 准备最小上下文，源归档 SHA-256 为
`3db3daea194366769116c275c659490660462afa9b4c80fdc12da476ba18d615`。
保留旧 Web 精确回滚镜像后，仅构建并重建 Web；linux/amd64 与 OCI revision
核对通过，新镜像 ID 为
`sha256:ecb2b6d1e6b5a1e7ca5bce2e2554d6bc73ccb0b263c884dc85eefc256f16549c`。
其他 37 个运行容器的身份、镜像与启动时间保持一致，Web HTTP、API／stream-api
health 与 readiness 均通过。未修改远端 Compose／env、Runtime、数据库、卷或工作区。

全新公网页面验证登录、Agent 深层路由、API 前缀、未认证边界和根登录入口通过，
页面脚本错误为零。线上实际静态资源配合受控 API／WebSocket 的 11 项 Chromium
回归全部通过，覆盖置顶独立拖拽排序／恢复／账号隔离／存储降级、跨区域拖拽边界、
取消置顶的多页定位／失败恢复／迟到响应隔离、会话引用与普通排序及手动折叠保持。
浏览器实际加载的 39 个 JavaScript 文件（含工作台模块）SHA-256 与运行镜像一致；
未向真实会话发送测试消息，不将受控接口回归记为真实 Runtime 业务验收。
本次只发布 FR-643 的固定提交，后续 FR-644 配色提交未包含在本次镜像中。

remote-release-finish 完成版本、健康门禁与受管发布收尾，回收一份过期成功 Web
上下文和一个过期精确 rollback tag，保留最近三份成功上下文、回滚版本和所有引用
版本；未清理共享 BuildKit、容器、卷、Workspace 或数据库备份。


### FR-645 用户消息青雾白底色与柔和边界 — DONE

依赖：FR-644 DONE。按用户确认的方向，将共享用户消息气泡背景改为 #EFF5F4 青雾白，
取消可见描边，以底色自然区分消息；保留深墨色文字与原有尺寸、换行和交互。
验证短消息、多段长消息及分屏消息布局，仅修改 Web 与协作文档，不部署。

验收：Web typecheck 与 2 项既有 Chromium 定向回归通过，覆盖消息正文／公式和分屏
换行布局。实际页面截图核对短消息与多段长消息，计算样式为 #EFF5F4 背景、透明
边框，深墨色文字保留；气泡宽高与前版一致。git diff --check、状态唯一性和依赖
核对通过，Alembic 唯一 head 仍为 0158_schedule_china_timezone。当前及下一可执行
切片均为 NONE；未部署。


FR-644／FR-645 发布补记（2026-10-23）：用户授权部署后，以已提交版本
`7394db3b906b3580c044efcfd3ce19e2fa3a59e2` 通过 Web 正式预检，由
remote-release-prepare 准备受管最小上下文，源归档 SHA-256 为
`b2d6465f98de7ac31fe815642ec40c656672065c667a5d956df5424472ffcfc9`。
保留旧 Web 精确回滚镜像后，仅构建并重建 Web；linux/amd64 与 OCI revision
核对通过，新镜像 ID 为
`sha256:95108d230c24b0777b3bc5a9c98a454ee1ea45c4c19dc36f877bd45f75e03868`。
其他 37 个运行容器的身份、镜像与启动时间保持一致；Web HTTP、API／stream-api
health 和 readiness 通过，未修改远端 Compose／env、Runtime、数据库、卷或工作区。

全新浏览器验证实际入口登录页、Agent 深层路由、API 前缀、未认证边界和根登录入口，
页面脚本错误为零。线上实际静态资源配合受控 API／WebSocket 的 2 项 Chromium
回归通过，覆盖消息正文／公式及分屏换行。另用同批线上资源确认短消息和多段长消息
均为 #EFF5F4 青雾白底色、透明边框，并核对页面截图；浏览器加载的 39 个 JavaScript
文件 SHA-256 与运行镜像一致。未向真实会话发送测试消息，不将受控接口检查记为
真实 Runtime 业务验收。

remote-release-finish 完成版本、健康门禁及受管收尾，回收一份过期成功 Web 上下文
和一个过期精确 rollback tag，保留最近三份成功上下文、回滚版本和所有引用版本；
未清理共享 BuildKit、容器、卷、Workspace 或数据库备份。


### FR-646 用户消息气泡四角统一圆角 — DONE

依赖：FR-645 DONE。按用户要求，将共享用户消息气泡四角统一为 18px，保留青雾白
底色、透明边框和原有尺寸。验证短消息、长消息与分屏布局；仅修改 Web 与协作文档。

验收：Web typecheck 和 2 项既有 Chromium 定向回归通过，覆盖消息正文／公式与分屏
换行。实际页面短消息、长消息四角计算样式均为 18px，截图核对通过；背景、文字与
宽高保持原值。git diff --check、CURRENT 唯一性和依赖核对通过；Alembic 唯一 head
仍为 0158_schedule_china_timezone。当前及下一可执行切片均为 NONE；本圆角改动未部署。


FR-646 发布补记（2026-10-23）：用户在部署过程中补充四角统一圆角要求，沿用本次
部署授权，以已提交版本 `763dbaef7b6ec3c3fe1385f3831928d6b13f7e37` 通过 Web
正式预检，使用 remote-release-prepare 的受管最小上下文；归档 SHA-256 为
`4ed7d65878ced81d0bfb0ec79a0c1d22cd741a78a54765e1a83caa145af90bca`。
保留旧 Web 精确回滚镜像后，仅构建并重建 Web，linux/amd64 与 OCI revision
核对通过。新镜像 ID 为
`sha256:74021af531c812e930eea8bb52e9b3a097de4fa13699ccf90b4ca6a7750cd8f0`。
其他 37 个运行容器身份、镜像和启动时间保持一致，Web HTTP、API／stream-api
health 与 readiness 通过，未修改服务器配置、Runtime、数据库、卷或工作区；
共享工作区内其他未提交改动未进入发布包。

全新浏览器检查登录、Agent 深层路由、API 前缀、未认证边界及根登录入口通过，
页面脚本错误为零。线上实际静态资源与受控 API／WebSocket 的 2 项 Chromium
回归通过；短消息、长消息均验证四角为 18px、青雾白背景与透明边框。浏览器加载
的 39 个 JavaScript 文件 SHA-256 与运行镜像一致；未向真实会话发送测试消息。
remote-release-finish 完成健康与版本门禁，并回收一份过期成功 Web 上下文及一个
过期精确 rollback tag，保留最近三份成功上下文、回滚版本与所有引用版本，未清理
共享 BuildKit、容器、卷、Workspace 或数据库备份。


### FR-647 用户消息时间留白与右侧内收 — DONE

依赖：FR-646 DONE。将用户消息时间向下移动 4px、向左内收 8px，保留四角 18px
与青雾白配色；同步增加下方留白，时间栏通过透明内边距维持消息操作的悬停命中连续。
验证短消息、长消息、复制操作和分屏布局，并按用户授权仅部署本次 Web 提交。

验收：Web typecheck 与 2 项既有 Chromium 定向回归通过，覆盖消息正文／公式及分屏
布局。页面实测短消息、长消息时间间距均从约 5px 增至 9px，右侧内收从 1px 增至
9px；四角、配色与气泡尺寸保持，截图核对通过。鼠标连续移动至操作栏并正常复制
正文通过。git diff --check、CURRENT 唯一性和依赖核对通过；Alembic 唯一 head 仍为
0158_schedule_china_timezone。当前及下一可执行切片均为 NONE；待本次授权 Web 发布。


FR-647 发布补记（2026-10-23）：按用户“调整一下并部署”的授权，以固定提交
`c0ff1c3803e8865963b27699395163d2b309996a` 通过 Web 正式预检，并使用
remote-release-prepare 受管最小上下文，归档 SHA-256 为
`70241f453f186b31ec47003315663b8aab1a17983bdb0ac6db4c648cada1d876`。
保留旧 Web 精确回滚镜像后，仅构建并重建 Web；linux/amd64 与 OCI revision
核对通过，新镜像 ID 为
`sha256:6935a3c8fbc9cf740f3e2f5038939caca80a9571bb899a2fc2e015abaa3b9a73`。
其余 37 个运行容器的身份、镜像和启动时间保持一致，Web HTTP、API／stream-api
health 与 readiness 均通过；未修改服务器配置、Runtime、数据库、卷或工作区。

全新浏览器验证实际入口登录、Agent 深层路由、API 前缀、未认证边界与根登录入口，
页面脚本错误为零。线上实际静态资源配合受控 API／WebSocket 的 2 项 Chromium
回归通过；页面确认短消息、长消息的时间间距及右侧内收、四角与配色，并正常悬停
到操作栏复制正文。浏览器加载的 39 个 JavaScript 文件 SHA-256 与运行镜像一致，
未向真实会话发送测试消息。共享工作区其他未提交改动未进入发布包。
remote-release-finish 完成健康、版本门禁与受管收尾，回收一份过期成功 Web 上下文
及一个过期精确 rollback tag，保留最近三份成功上下文、回滚版本和所有引用版本；
未清理共享 BuildKit、容器、卷、Workspace 或数据库备份。


### FR-648 定时任务完整预配置与认证选择统一 — DONE

依赖：FR-646 DONE。本切片在独立工作树处理定时任务创建／编辑的能力预配置，
保留已选不可变旧版本并允许替换，预配置不依赖 MCP 即时连接；认证复用能力选择
样式并支持全选／取消全选，既有会话已同步认证保持锁定。验证定向 Chromium、
Web typecheck、定向 ESLint、diff 与状态唯一性；不部署。

验收：修复 Skill 组合筛选在隐藏后仍错误过滤 MCP／Context／Plugin／Agent／Hook
的问题；组合筛选仅作用于 all／skill。定时任务新建和编辑共用完整预配置语义，
已选旧版本可回显、取消和替换，MCP 连接检查推迟到运行阶段；保存认证页同时保留
能力页编辑。认证条目复用 20px 圆形勾选样式，表头全选仅选择可同步项，已同步
认证保持锁定。9 项独立 Chromium 回归通过（含 3 项新回归），覆盖六类能力、
组合筛选隔离、旧版本替换、保存回显、双页编辑、认证全选／取消与同步锁定；
桌面与 640px 窄屏截图核对通过。Web typecheck、定向 ESLint、git diff --check、
状态唯一性和依赖核对通过，Alembic 唯一 head 为 0158_schedule_china_timezone。
本切片在独立工作树基于 FR-646 已完成代码实施，未混入主工作树 FR-647 的在途
改动；当前及下一可执行切片均为 NONE，未部署。


FR-648 合并及发布补记（2026-10-23）：按用户授权，将独立分支修复提交
`6ec9f3ce` 合入 `feat/refactor`，形成固定提交
`0982f9d3dffa767c7fabae99f3ecc2b5d7b72d9b`；保留并核对原工作区的三项未提交
改动，未将其纳入发布。通过 Web 正式预检，使用 remote-release-prepare 受管
最小上下文，归档 SHA-256 为
`1c0043ba6c1bf0f24ca3a744216462c6b3ad9347d1f5aacdb99bd60708a37e1d`。
保留旧 Web 精确回滚镜像后，仅构建并重建 Web，linux/amd64 与 OCI revision
核对通过，新镜像 ID 为
`sha256:3112d09a3f3f17efe77dc717b31ddf15145dfa10c83589a625123d681994b8f0`。
其余 37 个运行容器身份、镜像与启动时间保持一致，Web HTTP、API／stream-api
health 和 readiness 均通过；未修改服务器配置、Runtime、数据库、卷或工作区。

合并版本 Web typecheck、定向 ESLint 与本地 9 项 Chromium 回归通过；全新公网
浏览器检查登录、深层路由、API 前缀、未认证边界与根登录入口通过，页面脚本错误
为零。线上实际静态资源配合受控 API／WebSocket 的 9 项回归全部通过，覆盖六类
能力预配置、组合筛选隔离、旧版本替换、双页保存、认证全选／取消与同步锁定。
实际加载的 37 个 JavaScript 文件 SHA-256 与运行镜像一致，未向真实会话发送测试消息。
remote-release-finish 完成健康、版本门禁和受管收尾，回收一份过期成功 Web 上下文
及一个过期精确 rollback tag，保留最近三份成功上下文、回滚版本和所有引用版本。
未清理共享 BuildKit、容器、卷、Workspace 或数据库备份。对应独立工作树已归档
并移除 checkout，`codex/schedule-session-config` 分支已删除；原工作区改动完整保留。


### FR-649 会话页面统一拖放入口 — DONE

依赖：FR-645 DONE。将拖放处理和遮罩提升至整个会话主区域，覆盖消息、空白与发送区，
主发送框不再独立处理拖放或显示局部提示；统一添加附件、工作区文件和会话引用。
遮罩使用整面半透明底色，移出区域、拖动结束、窗口失焦或切换草稿 scope 时清除。
保留侧栏会话原生拖拽排序和引用语义，仅修改 Web 与协作文档。

验收：Web typecheck、受影响 TSX／E2E 文件 ESLint 和 5 项 Chromium 定向回归通过。
覆盖 1440px／1024px 完整遮罩边界、消息区向发送框移动、标题区域投放工作区文件、
引用去重、草稿保留、移出／取消／失焦清理、普通文本不触发，以及附件仅创建和完成
一次上传；既有置顶／普通列表排序与拖拽引用回归通过。实际桌面与紧凑桌面截图已核对，
发送区在统一遮罩内，不出现局部提示。git diff --check、CURRENT 唯一性与依赖核对
通过；Alembic 唯一 head 仍为 0158_schedule_china_timezone。当前及下一可执行切片
均为 NONE；未部署。


FR-649 发布补记（2026-10-23）：按用户部署授权，以固定提交
`c7cc535a6586077e512935b3f6db495c15249528` 通过 Web 正式预检，并使用
remote-release-prepare 创建受管最小上下文，归档 SHA-256 为
`e900dc6a0ee51a65abfaa8bc02ed1eb8a63604705afa93823096aba63a40f535`。
保留旧 Web 精确回滚镜像后，仅构建和重建 Web；linux/amd64 与 OCI revision
核对通过，新镜像 ID 为
`sha256:dbb55c43966907bc3ec09e2db3def4ed57e460d84cab0440a49f98bf36b771c9`。
其他 37 个运行容器的身份、镜像和启动时间保持一致；Web HTTP、API／stream-api
health 与 readiness 检查通过。

全新公网浏览器验证登录、Agent 深层路由、API 前缀、未认证边界和根登录入口通过，
页面脚本错误为零。线上实际静态资源配合受控 API／WebSocket 的 5 项 Chromium
回归全部通过，覆盖 1440px／1024px 完整会话遮罩、发送框统一投放、工作区文件
和会话引用、附件仅上传一次，以及置顶／普通列表排序。浏览器加载的 37 个脚本
SHA-256 与运行镜像一致；未向真实会话发送测试消息，不将受控回归记为真实 Runtime
业务验收。

remote-release-finish 完成健康、版本门禁与受管收尾，回收一份过期成功 Web 上下文
和一个过期精确 rollback tag，保留最近三份成功上下文、回滚版本和所有引用版本。
未修改远端 Compose／env、Runtime、数据库、卷或工作区，未清理共享 BuildKit。


### FR-650 能力上传按钮共享样式恢复 — DONE

依赖：FR-649 DONE。追溯到 `a83b5612`（2026-10-22，节点资产编辑器整合）在替换
旧编辑器样式时连带删除共享 `.file-button` 定位与透明输入规则，导致 Skill、Plugin、
Agent Definition 和 MCP 脚本上传显示原生文件控件。恢复原有两条共享规则并独立放置，
验证按钮外观、文件选择与既有能力编辑入口；仅修改 Web 与协作文档，不部署。

验收：Web typecheck、2 项既有 Chromium 定向回归（Context 上传表单与 Skill 短屏
分页／下载）通过。1440px／1024px 下四类上传入口的透明覆盖、按钮边界、真实文件
选择器均通过；Skill 文件选择后进入上传中禁用状态，取消导入后恢复可用。截图确认
恢复原有图标和文字按钮，不再显示原生文件控件；1024px Plugin 工具栏沿用原有换行。
git diff --check、CURRENT 唯一性与依赖核对通过，Alembic 唯一 head 仍为
0158_schedule_china_timezone。当前及下一可执行切片均为 NONE；未部署。


FR-650 发布补记（2026-10-23）：按用户部署授权，以固定提交
`8123d3855d30ae5a63c2de444991a3f748ee6c1e` 通过 Web 正式预检，使用
remote-release-prepare 受管最小上下文，源归档 SHA-256 为
`90f1a0d9daf4f61e55e075a8bacb4082afbbb1d1d35295dea375061da5ad6016`。
保留旧 Web 精确回滚镜像后，仅构建并重建 Web；linux/amd64 与 OCI revision
核对通过，新镜像 ID 为
`sha256:6c0d4720d49b7fb57bb110d86254ace46860021c436228f5ed1d03c0d94eb09e`。
其余 37 个运行容器的身份、镜像和启动时间保持一致，Web HTTP、API／stream-api
health 与 readiness 均通过；未修改服务器配置、Runtime、数据库、卷或工作区。

全新公网浏览器检查登录、Agent 深层路由、API 前缀、未认证边界及根登录入口通过，
页面脚本错误为零。线上实际静态资源配合受控 API 的 2 项既有 Chromium 回归通过；
1440px／1024px 下 Skill、Plugin、Agent Definition、MCP 脚本入口均恢复透明覆盖，
文件选择器可正常打开，Skill 上传中禁用及取消恢复通过，截图核对原生文件控件已隐藏。
浏览器加载的 24 个 JavaScript／CSS 文件 SHA-256 与运行镜像一致；未向真实能力仓库
提交测试上传，不将受控接口检查记为真实上传业务验收。

remote-release-finish 完成版本、健康门禁与受管收尾，回收一份过期成功 Web 上下文
及一个过期精确 rollback tag，保留最近三份成功上下文、回滚版本和所有引用版本；
未清理共享 BuildKit、容器、卷、Workspace 或数据库备份。当前及下一可执行切片均为 NONE。


### FR-651 悬浮卡子智能体宽度约束与禁止滚动 — DONE

依赖：FR-650 DONE。修复大量子智能体头像通过网格最小内容宽度撑出悬浮卡的问题，
将摘要、数量及详情入口限制在卡片内，多余头像裁切，悬浮卡及概览不允许横向或纵向
滚动。验证大量正式 Task 事件下的桌面／紧凑／窄屏、分屏与全屏会话布局及详情入口，
运行 Web typecheck、定向 ESLint／Chromium 回归与 diff／状态检查；仅修改 Web 与
协作文档，不部署。

验收：新增 37 个正式 Task 的 Chromium 回归先在旧样式复现内容越界约 582px；修复后
1920／1440／1024／390px、分屏及全屏会话均验证头像裁切、数量和箭头不越界、卡片
与概览横纵向均为不可滚动的 clip，程序滚动位置保持零，详情仍显示全部 37 个任务。
桌面、紧凑、窄屏卡片及全屏截图核对通过。修正既有工作区加载夹具漏拦 binding_id
查询参数的问题；连同显隐、偏好隔离及加载门控共 8 项定向 Chromium 回归通过。
Web typecheck、受影响 E2E ESLint、git diff --check、CURRENT 唯一性和依赖核对通过；
Alembic 唯一 head 仍为 0158_schedule_china_timezone。仅修改 Web 与协作文档，当前及
下一可执行切片均为 NONE，未部署。


FR-651 发布补记（2026-10-23）：按用户部署授权，以固定提交
`87b8c5215a2d078b8cefecae1e6990e5bdf9fc9f` 通过 Web 正式预检，并使用
remote-release-prepare 受管最小上下文，源归档 SHA-256 为
`b8d068a2c46c18bc3e5251611c7071d8f2d811d25df93b2feb1bff69675c9da2`。
保留旧 Web 精确回滚镜像后，仅构建并重建 Web；linux/amd64 与 OCI revision 核对
通过，新镜像 ID 为
`sha256:20148c8c1a7afda3928f3c84699cc8cd8b6f523a5e63402dd6d20516c06892f9`。
其他 37 个运行容器身份、镜像与启动时间保持一致，Web HTTP、API／stream-api
health 与 readiness 均通过；未修改服务器配置、Runtime、数据库、卷或工作区。

全新公网浏览器检查登录、Agent 深层路由、API 前缀、未认证边界和根登录入口通过，
页面脚本错误为零。线上实际静态资源配合受控 API／WebSocket 的 8 项 Chromium
回归全部通过，覆盖 37 个子智能体在桌面／紧凑／窄屏、分屏及全屏会话中的宽度限制、
卡片与概览不可滚动、完整详情，以及显隐、偏好隔离和加载门控；截图核对通过。
浏览器加载的 43 个 JavaScript／CSS 文件 SHA-256 与运行镜像一致；未向真实会话
发送测试消息，不将受控接口验证记为真实 Runtime 业务验收。

remote-release-finish 完成健康、版本门禁和受管收尾，回收一份过期成功 Web 上下文
及一个过期精确 rollback tag，保留最近三份成功上下文、回滚版本与所有引用版本；
未清理共享 BuildKit、容器、卷、Workspace 或数据库备份。当前及下一可执行切片均为 NONE。


### FR-652 会话配置说明精简与认证无边框列表 — DONE

依赖：FR-651 DONE。删除认证页顶部说明卡，认证条目复用能力列表的默认无边框与
选中样式；删除能力概览、已注册／已装配条目的重复限制说明，保留真实能力描述、
状态与原有禁用行为。运行 Web typecheck 和对应配置入口的定向 Chromium 回归，
核对桌面／紧凑布局；仅修改 Web 与必要协作文档，不部署。

验收：Web typecheck、7 项既有 Chromium 定向回归通过，覆盖定时任务新建／编辑的
能力与认证保存、认证全选／同步排除已同步项、能力筛选与内部滚动、组合筛选在
桌面／短屏／窄屏的布局，以及已注册 Skill 与冻结 Context 的禁用行为。截图核对
已同步认证的默认无边框列表、已注册 MCP 的真实描述与连接状态，以及桌面／窄屏
认证入口通过。product-flow.spec.ts 的 ESLint 仍仅有原有第 490 行 prefer-const
报错；以 HEAD 原始源码输入同一 ESLint 命令复现，新增诊断为零。git diff --check、
CURRENT 唯一性及依赖核对通过；Alembic 唯一 head 仍为 0158_schedule_china_timezone。
仅修改 Web 与协作文档，当前及下一可执行切片均为 NONE，未部署。


### FR-653 定时 Agent 会话复用、文件入口与列表状态统一 — DONE

依赖：FR-652 DONE。修复继续模式复用已有运行会话、同 binding 运行会话去重，
会话配置标题外置并与表单控件等高；工作区文件链接统一经当前会话授权预览和下载，
定时会话保留任务树布局并复用主页选中、运行、未读和异常状态。验证服务端定向测试、
Web typecheck、定向 Chromium、diff 和状态唯一性；不部署。

验收：7 项 PostgreSQL 定向测试通过，覆盖新建／持续模式、切换后原 binding 复用、
手动／定时连续投递、已完成投递重试不重复发送、未读投影及真实工作区文件下载隔离。
补齐原定时测试缺失的 settings／tenant 上下文及能力参数、首条提示词的稳定断言。
7 项 Chromium 定向回归通过，覆盖同 binding 去重、选中／运行／普通未读／系统异常、
任务展开与详情独立、额外会话展开、编辑弹窗／草稿保留和绝对 API 文件链接预览下载。
会话列表复用主页行组件与活动投影，异常仅在 SYSTEM 未读时显示，乐观未读写回同步
更新定时会话缓存；保留任务树布局，移除重复“打开”标签。新建／编辑配置标题外置，
1440／1024／640px 下控件均为 56px，桌面同行顶边对齐，截图核对通过。

Web typecheck、受影响 TSX／E2E ESLint、Python Ruff 通过。定向 Pyright 仅报告
原有的两项私有能力校验引用诊断，以 HEAD 原始源码复现相同诊断，新增诊断为零。
git diff --check、CURRENT 唯一性和依赖核对通过；Alembic 唯一 head 仍为
0158_schedule_china_timezone，无迁移。当前及下一可执行切片均为 NONE，未部署。
浏览器下载使用受控 API，服务端下载使用隔离测试工作区，未读取线上文件或发送真实消息。


FR-653 发布补记（2026-10-23）：按用户部署授权，以固定提交
`ba9a4979e300fd5cc711bf2cbc9cce3fdf543b2b` 分别通过 platform／web 正式预检，
使用 remote-release-prepare 的受管最小上下文。Platform 归档 SHA-256 为
`6e5b57a59e2ca38be5b2a990b6621eb59c0ac29dc6d3b363d9488245c265ec6c`，
Web 归档 SHA-256 为
`ac13520def2d619b70c977b8d216a3183fb9ce2bef42c93ac4bdebb2f2785fe2`。
保留旧镜像的精确 rollback tags 后，构建并核对 linux/amd64 与 OCI revision，
迁移成功后同步重建 api／stream-api／worker，随后更新 Web。平台新镜像 ID 为
`sha256:37a9a6b92ee5aeee6732361d562a577ad8511b9712fcf49e10cb8146a976e251`，
Web 新镜像 ID 为
`sha256:05fc664c34a28ee4bdfc9a4e0094d14acb5a62c060836cfad636a550351ccdbc`。
四个服务版本与健康检查通过，三个平台服务的调度源码哈希与固定提交一致，
Alembic head 仍为 0158_schedule_china_timezone；34 个其他运行容器的身份、镜像
与启动时间保持一致。未修改服务器 Compose／env、Runtime Provider、运行中的
Runtime、卷或工作区。

全新公网浏览器验证登录入口、Agent 深层路由、API 前缀、401 未认证边界和根登录入口，
页面脚本错误为零。线上实际静态资源配合受控 API／WebSocket 的 7 项 Chromium
回归全部通过，覆盖持续会话去重、选中和状态标识、任务详情与展开、配置布局、
草稿与编辑弹窗，以及定时会话文件预览下载。浏览器加载的 39 个 JavaScript 文件
SHA-256 与新 Web 镜像一致；未读取线上私有文件或向真实会话发送测试消息，不将
受控接口检查记为真实 Runtime 业务验收。

platform／web 的 remote-release-finish 均通过健康、版本门禁并完成收尾，
回收三份过期受管成功上下文及两个过期精确 rollback tags，保留每个 scope 最近
三份成功上下文和所有引用版本，未清理共享 BuildKit、容器、卷、Workspace 或备份。
发布包仅来自上述固定提交，发布过程中出现的其他在途改动完整保留且未纳入发布。


### FR-654 中文工作区文件链接完整投影 — DONE

依赖：FR-653 DONE。修复 sandbox 文件链接投影在中文文件名处截断、污染 binding_id，
进而丢失文本预览后缀的问题；Agent Workspace 与 FlowRun 节点会话共用完整目标解析。
保留文件接口的宿主授权与路径隔离，验证中文文本、图片、编码路径及既有图片投影，
运行定向 Python／浏览器回归、静态检查和任务状态核对；不部署。

验收：旧代码下新增中文与编码路径的 12 项回归全部复现路径截断与 binding_id 污染。
修复后 24 项 PostgreSQL 定向测试通过，覆盖两个宿主的中文目录／文件名、emoji、
括号、URL 编码、既有图片投影，以及定时任务真实隔离工作区的预览、完整下载和
跨工作目录访问拒绝。两个宿主使用共享 sandbox 文件链接投影，完整编码 path 与
binding_id；原生事件不变，不通过消息标签猜测文件身份。

2 项 Chromium 定向回归通过，覆盖既有 Excel 下载和中文文本预览、中文下载文件名、
下载字节内容与当前会话 binding。截图核对中文 .txt 标题与正文正常显示；浏览器
使用受控 API，服务端使用隔离测试文件，未读取线上文件或发送真实消息。
Web typecheck、受影响 E2E ESLint、Python Ruff 和新增共享模块 Pyright 通过；
git diff --check、CURRENT 唯一性与依赖核对通过，Alembic 唯一 head 仍为
0158_schedule_china_timezone，无迁移。当前及下一可执行切片均为 NONE，未部署。


### FR-655 发送受理回执使用正式事件身份差集 — DONE

依赖：FR-654 DONE。普通消息发送不再用可能滞后的 Conversation 快照或旧 handle cursor
认领本地消息。原生追加前后读取有界正式 user MessageEvent ID 集合，仅在差集唯一时返回
该正式 ID；原生响应直接提供事件 ID 时仍使用该正式契约。并发或身份缺失时保留投递不确定
语义，不按正文、时间相似度或事件顺序猜测，也不重发。覆盖停留会话和切换后的消息保留，
运行定向 Python／Chromium、静态检查与发布验证。

验收：锁定 SDK `ae178d86f4e0e268cf31f8f9c5deda892f4ebf12` 的本地隔离探针
证实运行步骤临时释放状态锁时，新 user MessageEvent 已写入 EventLog，而
base_state.json 的 last_user_message_id 仍为旧值，直到外层状态上下文退出。
Chromium 实验复现旧 assistant cursor 使本地新消息无提示消失；旧实现下三项
旧快照／缺失 anchor 回归全部失败。修复只比较有界正式 user MessageEvent ID
集合，不比较文本、时间或候选位置；原生 Success() 不再回退到 state／handle。
原生已保存但 run capacity 拒绝时也复用相同正式身份，仅重试 /run 一次。

242 项 OpenHands adapter 测试通过，覆盖缺失／陈旧快照、唯一身份、并发身份
不确定、前后身份读取失败不重发、capacity 与 resume；27 项 Chromium 回归
通过，覆盖两种宿主停留／切换、顶部标签、正式消息 DOM 身份、连续发送和读取
协调。浏览器使用受控 API／WebSocket，未向真实会话发送测试消息。
Web typecheck、定向 E2E ESLint、Python Ruff 和 git diff --check 通过。
定向 Pyright 仅有原有的第 237 行可空字典 key 诊断，HEAD 源码复现相同诊断；
当前改动无新增诊断。Alembic 唯一 head 仍为 0158_schedule_china_timezone，
无迁移、Runtime 源码／镜像变更。当前及下一执行切片均为 NONE，待按既有授权
发布 platform；不重启 Runtime Provider 或已运行的 Runtime。

FR-655 发布补记（2026-10-23）：依既有部署授权，以固定提交
`14838e27df4250cd6f76d4b828aa0b68c1375635` 通过 platform 正式预检，
remote-release-prepare 归档 SHA-256 为
`87e9e90076c05aa321464801a49350352ca3dc4bb2d7a73b5e542383046f7bbb`。
保留旧镜像精确 rollback tags 后，从受管最小上下文构建 linux/amd64 镜像
`sha256:04a26acf2487f47c52a9dc2ba250a7d4bf50e8157629b9bb0402cc193713fcd4`，
核对 OCI revision，迁移成功后同步 recreate api／stream-api／worker。
三者均健康，消息适配器源码 SHA-256 与固定提交一致；Alembic head 仍为
0158_schedule_china_timezone。其他 35 个容器（包括 Web 与现有 Runtime）
镜像和启动时间未变；服务器 Compose／env 的 SHA-256 保持一致。

全新 Chromium 上下文验证线上登录入口和 Agent 深层路由 HTTP 200，API 前缀
正确、未认证边界 401、根登录入口正常，页面脚本错误为零。消息行为验收使用
上述锁定 SDK 本地探针、适配器及受控浏览器回归；未向生产会话发送测试消息。
platform remote-release-finish 已通过版本／健康门禁并完成收尾，本次没有
过期受管上下文或精确 rollback tag 候选需要删除。未修改 Runtime 源码、镜像、
Provider、运行中 Runtime、卷或工作区，未扩大清理范围。


### FR-656 定时认证默认全选与既有会话认证上下文同步 — DONE

依赖：FR-653 DONE。在独立工作树处理本切片，避开主工作树 FR-654 在途修复。
新建定时任务默认选择全部当前用户认证，能力保持手选；保存与编辑保留显式取消。
既有会话通过原生 StaticSecret.description 同步安全认证元数据，固定 OpenHands baseline
在后续模型请求与压缩输入中刷新动态上下文，保留历史事件不变，并更新不可变源码锁。
验证定向 SDK／平台／Chromium 回归、静态检查与状态唯一性；不部署。


验收：6 项定向 Chromium 回归通过，覆盖新建默认全选、只保存能力时保留认证、
显式取消全部、编辑回显及既有同步锁定；Web typecheck、受影响 TSX／E2E ESLint
通过。35 项平台定向回归通过，包含 0159 迁移至唯一 head、认证说明传输与旧账本
重同步、同步失败不写账本、定时投递及源码供应链校验。受影响 Python Ruff 通过；
Pyright 与 HEAD 基线均为 31 项既有诊断，新增为零。扩展检查中的三个既有节点
Fork／宿主命名空间测试失败在独立 HEAD 源码副本复现；一个 Fork 日志测试在
组合运行失败、单独运行通过，本切片未改动其逻辑，未宣称全套测试通过。

OpenHands baseline 独立提交 `73e3cd8e4d74ff30c9ed794baf72d977800509d7`，
64 项 SDK／服务信息／真实 HTTP 回归通过，覆盖同步与异步后续请求、说明轮换、
密钥加密恢复和历史事件不变；SDK Ruff／定向 Pyright 通过。源码锁、Dockerfile、
provenance 与正式归档同步更新，SHA-256 为
`5fcd3fc5e628572a7e223c954e8fd792b78d768f1d8eba9419a4d88d6490308a`。
新增认证动态上下文契约探针在固定 SDK 环境执行通过；未构建实际 Runtime 镜像，
不将本地 SDK／HTTP 检查记为镜像或线上验收。旧 Runtime 缺少
`conversation_dynamic_context_v1` 时拒绝目录同步并保留账本；旧值同步记录默认
context_version=0，允许用户显式补同步。历史会话不自动注入或修改。

当前与下一可执行切片均为 NONE，git diff --check 与状态唯一性通过。
本切片在独立工作树完成；现按用户授权合入 feat/refactor，未部署。正式生效
需要平台迁移、Web 和固定 Runtime 版本发布，并按生命周期更新需要修复的 Runtime。


FR-656 合并补记（2026-10-23）：按用户授权将 `925cec56` 合入 `feat/refactor`。
目标分支已使用 FR-655 记录消息身份修复，因此本认证切片顺延为 FR-656，保留
两边的文档与测试新增内容。合并后 244 项 OpenHands adapter 测试、56 项平台
定向回归与 8 项 Chromium 回归通过；Web typecheck、受影响 E2E／TSX ESLint、
diff 和任务编号唯一性检查通过，Alembic 唯一 head 为
0159_credential_context_version。修正既有文件下载测试夹具写死本地端口的问题，
改为读取测试配置 origin；产品行为未因该夹具调整变化。本次仅合并与清理对应
独立工作树／临时分支，未部署或推送。


### FR-657 整会话拖拽引用的拼接长度预算 — DONE

依赖：FR-645 DONE。整会话引用提取最近正文后将消息间换行纳入最终 10,000 字符预算，
保留最新内容、正式来源身份与既有授权、选区及总量校验。仅修改平台代码、定向回归
和协作文档；在独立工作树实施，不混入其他页面改动，不部署。

验收：修复前 12 项定向回归中 4 项复现 AGENT_CONVERSATION_REFERENCE_INVALID；
修复后全部 12 项通过，覆盖多消息长度边界、单条超长、众多短消息、最新正文保留、
发送载荷与历史投影往返、工具结果排除、隐藏上下文过滤、空会话、精确事件选区及
原有单项／总量限制。测试使用受控正式事件，不连接真实 Runtime 或数据库，不代表
线上业务验收。Python AST 解析、新增测试 Ruff／format、git diff --check 与任务状态／
依赖核对通过；Alembic 唯一 head 仍为 0158_schedule_china_timezone，未修改迁移。
当前及下一可执行切片均为 NONE；修复留在独立分支，不包含其他工作区改动，未部署。


FR-657 合并补记（2026-10-23）：按用户授权保留原分支的独立修复与回归，合入 feat/refactor。
任务编号由分支原 FR-647 调整为 FR-657，避免覆盖主分支同号记录；12 项引用预算回归与
diff 检查通过，未部署。


### FR-658 平台只读会话历史查询 API 与 CLI — DONE

依赖：FR-649 DONE。为后续按需引用能力提供单窗口、正式 cursor 分页的只读历史入口，
沿用用户／宿主／binding 授权和 generation 复核；只返回可见用户／助手正文，排除
工具输出和隐藏引用传输内容。CLI 复用现有用户认证，提供页内关键词过滤及显式正文截断。
本切片不切换引用协议、不自动给 Runtime 注入凭据、不修改 OpenHands 或部署。

验收：新增历史查询与既有分阶段读取共 51 项 pytest 通过；CLI 17 项回归通过。
覆盖正文／隐藏背景过滤、工具和系统消息排除、页内检索、原生游标／空页、显式截断、
参数边界、读取前拒绝和投影复核拒绝、宿主／根目录漂移，以及既有 DB 生命周期契约。
测试采用受控事件与授权回调，不替代真实用户认证／Runtime 端到端验收；不接数据库。
新增模块 Pyright、新增代码 Ruff／format、受影响 Python AST、CLI 语法、diff／任务状态
核对通过；Alembic 唯一 head 为 0158_schedule_china_timezone，未修改迁移。未部署，
引用发送行为尚未改变；下一可执行切片 FR-659，须完成受限能力接入后才切换元数据。

### FR-659 平台受限历史授权与只读 MCP 服务 — DONE

依赖：FR-658 DONE。将原计划拆为可独立验收的服务与接入两片。本片提供限定用户、目标
binding、来源 binding、正式 Conversation／Runtime Session 身份的短期可撤销只读授权；
数据库仅保存凭据哈希，查询前后复核授权与用户访问权。服务实现标准 stateless Streamable
HTTP MCP，仅暴露单来源历史分页工具，不开放通用平台 API；支持同用户限流、无缓存响应。
授权由现有登录接口发起／撤销，删除任一来源／目标时清理授权；不自动注入 Runtime、
不修改引用发送、不部署、不修改 OpenHands 源码或 source lock。

验收：历史授权、只读查询与既有读取生命周期共 77 项 pytest 通过，覆盖哈希持久化、
伪造／错用户／错授权、过期、撤销、用户停用／访问权收回、正式身份漂移、投影前撤销、凭据字面量脱敏、
输入拒绝、同用户限流、普通平台 API 不接受受限 Bearer，以及 PostgreSQL 离线迁移
upgrade／downgrade SQL。官方 MCP Python 客户端通过真实本地 TCP 服务完成 initialize、
list_tools、call_tool；数据与授权为受控替身，客户端来自旧 1.49.5 环境，不记为固定
1.54.0 Runtime 业务验收。新增模块 Pyright、受影响文件 Ruff／AST、diff／状态及依赖
核对通过；Alembic 唯一 head 为 0159_agent_history_grants。未实跑 PostgreSQL 迁移：
本机无可用 PostgreSQL 服务／工具，部署前仍须补齐真实迁移验收。未改 OpenHands、
未自动加载 Runtime 能力、未切换引用或部署；当前 NONE，下一可执行切片 FR-660。

### FR-660 正式事件长正文读取与固定 SDK 原生能力契约 — DONE

依赖：FR-659 DONE。原接入计划同时涉及读取协议、原生加载取证、凭据生命周期和
产品切换，按可独立验收边界拆分；本片补齐按正式 event ID／Unicode 位置分段读取
可见正文，并验证锁定 SDK 的受治理插件加载、实际 MCP 调用、加密持久化和恢复。
不修改 OpenHands 源码、source lock 或镜像；不自动接入会话或切换引用发送。

验收：长正文、受限 MCP、历史 API、既有分阶段读取与脱敏共 97 项 pytest 通过。
覆盖 Unicode／emoji 分段无损还原、隐藏背景和非消息排除、参数歧义拒绝、按正式 ID
读取且不扫描历史、事件身份错配、投影前撤销和 generation 复核。原生探针使用固定
commit `ae178d86f4e0e268cf31f8f9c5deda892f4ebf12` 的 SDK 1.54.0 与 frozen 依赖，
校验归档 SHA-256、安装版本和全部 SDK Python 源码一致；通过正式能力物化、已初始化
会话 load_plugin、原生 MCP executor 的实际 TCP 调用、Cipher 持久化无明文扫描、
原 conversation／event 身份和 Secret Registry 恢复，以及恢复后再次 MCP 调用。
不执行模型；服务端数据和授权为受控替身，不替代完整 Runtime 镜像／真实数据库验收。
受影响 Ruff check／format、应用模块 Pyright（零错误）、diff／状态与依赖核对通过；
Alembic 唯一 head 仍为 0159_agent_history_grants。未实跑 PostgreSQL 迁移，未部署。
当前 NONE，下一可执行切片 FR-661；整会话引用发送仍沿用旧行为。

### FR-661 会话级历史凭据租约与多来源授权 — DONE

依赖：FR-660 DONE。将原接入计划按授权服务与产品接入边界拆分。本片实现单目标
会话稳定受限凭据的加密保存、登录用户显式续租和撤销，以及逐来源白名单、正式身份
复核与单来源撤销；MCP 接受白名单内来源 ID，旧单来源凭据保持兼容。续租不更换
客户端认证头，也不重新加载原生工具。未授权来源、已撤销授权不得被查询自动恢复。
仅完成服务与测试，不自动注册能力或切换消息发送。

验收：历史／MCP／分阶段读取／脱敏主套件 132 passed，补充凭据边界 7 passed（其中
新增 1 项，共 133 个不同用例）。覆盖加密持久化与哈希鉴权、同令牌续租、多来源独立
过期／撤销、不可由查询续租、伪造路由身份、用户停用／权限收回、宿主与正式身份漂移、
密文损坏／跨目标密文替换、删除清理、投影前撤销、旧单来源兼容和两类受限 Bearer
均不能登录平台。真实 HTTP 用例使用 SQLite 权限记录及受控 Runtime 读取；固定
SDK 1.54.0 探针以实际本地 TCP、平台正式能力物化和原生 executor 查询两个显式来源，
期间验证加密保存／恢复与同一凭据可用；无模型调用，未修改 OpenHands 或 source lock。
新增 0160 两表迁移的 PostgreSQL 离线 upgrade／downgrade SQL、用户隔离注册、唯一
约束、强制 RLS 策略与删除顺序核对通过。行锁并发、真实 PostgreSQL RLS／迁移和完整
Runtime 镜像仍由 FR-664 验收，不能用 SQLite 或 SDK 探针代替。受影响 Ruff／AST、
新增模块及探针／测试 format、授权与 MCP 模块 Pyright（零错误）、diff／任务状态和
依赖检查通过；Alembic 唯一 head 为 0160_agent_history_sessions。未部署，拖拽引用
发送尚未切换；当前 NONE，下一可执行切片 FR-662。

### FR-662 受治理 MCP 自动接入与整会话元数据引用 — DONE

依赖：FR-661 DONE。冻结 MCP version／digest 与 Manifest，将会话租约和来源授权
接入新建／既有会话，随后切换整会话元数据引用；保留片段引用、旧消息投影、可点击
来源与能力不可用时的明确失败。处理并发发送／重试／恢复，不能只靠提示词替代工具。

实现：整会话引用由服务端生成标题、来源 binding／正式 Conversation ID 和查询工具名，
不再在发送前展开完整历史；片段仍按正式 event ID 读取正文，旧 V2–V5 投影保留。
通过显式固定 MCP version 与可信 endpoint 配置校验 catalog digest、blob SHA-256 和
Secret Registry 占位符；新建会话先提交受限授权再使用正式 MCP／secrets 创建字段，
既有会话首次安装仅在空闲边界调用原生 load_plugin。正式 MCP test 验证连接／工具目录，
正式 Conversation state 仅用于配置确认与不确定加载的对账；不将配置确认伪装成实际
工具执行。续租复用凭据，不重复加载；首次运行中安装明确拒绝。0161 迁移新增版本、
digest、manifest 和注册确认字段；manifest 不包含明文 Secret。失败 bootstrap 清理
已提交的历史授权；浏览器恢复完整草稿快照，迟到回调按 binding 隔离，已继续编辑时
保留需手动重试的队列项，前台／后台自动队列均不能重发此项。

验收：历史／授权／MCP／集成主套件 156 passed；补充 bootstrap 清理后的集成套件
23 passed（22 项已含主套件，共 157 个不同用例）；既有 Runtime contract／MCP／Plugin
回归 20 passed。固定 source-lock SDK 1.54.0 的原生初始 MCP、既有会话 load_plugin、
Secret 展开、加密保存／恢复及恢复后实际 TCP 调用均通过，不执行 LLM、不修改 OpenHands。
Web typecheck、受影响 ESLint、6 项 Chromium 定向回归通过，覆盖元数据写入、来源卡、
能力失败保留草稿、跨会话迟到失败、1440／1024 遮罩与既有置顶拖拽排序；浏览器使用
当前独立工作树的 Vite 与受控 API，不记为真实 Runtime 业务 E2E。新增迁移仅通过
PostgreSQL 离线 upgrade／downgrade SQL；授权集成模块 Pyright 零错误，受影响 Ruff／
AST、定向 format、diff、任务状态与依赖检查通过，唯一 head 为 0161_agent_history_capability。

边界：默认未配置自动接入能力，需在已治理 catalog 发布固定版本并配置可信地址后使用；
未发布、未配置生产入口、未实跑 PostgreSQL 迁移或完整 Runtime 镜像。租约按每次显式
引用发送续至一小时；超时运行、独立 resume、fork 继承与正式身份漂移不自动重新授权，
FR-664 必须覆盖到期／撤销／分叉恢复及并发实证。当前 NONE，下一可执行切片 FR-664。

### FR-664 历史查询真实数据库与固定 Runtime 验收 — DONE

依赖：FR-662 DONE、FR-663 DONE。完成真实 PostgreSQL 授权迁移 upgrade／downgrade、RLS、租约
与并发验收，以及固定 Runtime 镜像上的新建／既有会话、撤销与恢复验证后再考虑发布。

FR-664 验收补记（2026-10-23）：使用独立唯一 PostgreSQL 临时库，实跑当前完整迁移
链、回退至 0158 和重升；真实双用户 binding／租约／来源记录、四线程同目标续租、
过期／续租／撤销、非特权角色的强制 RLS SELECT／WITH CHECK 验证全部通过。
仅移除本次创建的临时库及角色，不操作业务数据。固定源码 73e3cd8e 构建的实际
linux/amd64 Runtime 镜像通过完整 contract_check（含认证动态上下文扩展），
并在镜像内通过真实 TCP MCP 完成新建初始配置、既有会话原生 load_plugin、两个
显式来源查询、加密持久化／恢复与原正式事件身份复核；不执行 LLM。该镜像探针的
历史服务与数据为受控夹具，不记为真实业务会话或生产消息验收。实际平台授权和
数据库隔离由上述真实 PostgreSQL 用例独立覆盖。


### FR-663 默认历史 MCP 配置展示与显式用户隔离 — DONE

依赖：FR-662 DONE。按用户追加需求，在 Agent Workspace 新建、既有会话和定时预设
配置中展示默认勾选且不可取消的历史 MCP，名称旁仅增加独立“内置”标签；沿用引用时
自动接入，不伪造原生已连接状态。
平台默认项不进入用户可选版本载荷，通用能力入口禁止替换该保留 MCP。历史两端 binding
查询增加显式用户／宿主条件，并用持久化双用户记录验证跨用户引用、授权和查询拒绝。
本片完成定向服务测试、Web typecheck 和配置 E2E；真实 PostgreSQL／完整 Runtime
验收继续留在 FR-664，不修改 OpenHands、不部署。


验收：历史／授权／MCP／集成主套件 158 passed、4 skipped；补充真实 binding 双用户
读取前后拒绝后，用户隔离套件 6 passed（4 项已包含主套件，共 160 个不同用例通过）。
两名 SUPER_ADMIN 在同一 Workspace、相同原生定位下仍不能跨用户签发、续租、引用
或选择历史来源；SQL 显式 owner 过滤在受信 tenant bypass 中仍有效。未引用时不产生
租约，通用注册入口拒绝手动替换内置 MCP。测试使用 SQLite 持久化用户／binding／
租约／白名单，未替代 PostgreSQL RLS／行锁或真实 Runtime 验收。

Web typecheck、受影响 ESLint、7 项 Chromium 定向回归通过；覆盖新建／既有／定时
预设的默认锁定、独立内置标签、同名版本去重、批量取消、搜索、只看已选、保存不注册
以及现有六类能力／认证预设与筛选布局。实际截图已核对。Ruff、定向 format、diff／
任务状态及依赖检查通过；conversations.py 的 Pyright 与 HEAD 基线诊断一致（既存
46 项错误，本片零新增）。Alembic 唯一 head 仍为 0161_agent_history_capability。
未修改 OpenHands、source lock、迁移或部署；当前 NONE，下一可执行切片 FR-664。

### FR-665 会话引用分支集成与发布验收 — DONE

依赖：FR-656 DONE、FR-657 DONE、FR-663 DONE。按用户授权合并两个会话分支，
保留主分支今天下午修复，重编号历史查询切片以避免记录冲突，并用追加式 Alembic merge
恢复唯一 head。完成合并回归、真实数据库历史授权验证和固定 Runtime 检查后发布
platform／web／Runtime 所需内容，清理对应工作树和分支；不删除持久数据。

FR-665 合并阶段：416 项后端回归通过，包含旧引用预算用例按元数据协议升级，
原显式正文预算拒绝仍保留；新建／既有／定时配置、消息来源与主分支新增功能一并验证。
Alembic 新增 0162_merge_history_credential，仅连接两个独立 revision 分支，不修改已
发布迁移。固定 Runtime source lock 沿用主分支 73e3cd8e，无额外 OpenHands 改动。

FR-665 发布前补齐：真实 PostgreSQL 独立库完成当前 head 全量 upgrade、回退至 0158
及重升，双用户实际 binding／授权、并发续租、过期撤销与非特权角色强制 RLS 读写均通过。
能力导入只允许内置 MCP 精确 Authorization Secret Registry 占位符；其余明文、
变形引用、其他服务与非 MCP 类型仍拒绝，补充 7 项导入安全回归。


FR-665 发布与清理补记（2026-10-23）：按用户授权，将原引用预算分支和本会话历史查询
分支依次合入 feat/refactor；合并提交为 5d0cf729、a9c6cc90，发布前补齐能力导入占位符
契约后，最终代码版本为 `58d1028e85ca3a891bcaccb853e55ceafca8fc3b`。
原分支提交 9b919274 与 53d034b9 均已成为目标分支祖先；两个临时分支已删除，唯一
对应独立工作树在确认干净且代码已合并后移除。保留主工作树与其他历史工作树，未推送。

合并后的定向平台／OpenHands adapter 套件 423 passed、4 skipped，CLI 17 passed，
Web typecheck、受影响 ESLint／Ruff、diff 与新增任务编号唯一性检查通过。18 项本地
Chromium 回归通过；另用线上实际静态资源和受控 API／WebSocket 完成相同 18 个不同
用例，包括内置锁定／独立标签、能力和认证预设、中文文件、连续运行列表及元数据引用
成功与失败恢复。43 个实际加载 JS／CSS 文件 SHA-256 与 Web 运行镜像一致。
本机公网出口代理返回 502，因此线上静态资源经 SSH 转发读取；真实公网登录、Agent
深层路由和根登录入口另在服务器侧实际 Chromium 验证通过，未将转发当作本机直连。
服务端公网 API 401 边界、MCP 无凭据／伪造凭据 401 边界，以及固定能力的版本、配置
摘要和 blob SHA-256 校验通过。未向业务会话发送测试消息或读取私有历史／文件。

使用正式预检和 commit-bound 最小上下文发布 platform／web，归档 SHA-256 分别为
`4898cb4d5aa1480c29bb08fa3d338d1208768df3a15317e0ad4f06455750b177`、
`462034f94cc9a8fe7127a69bbc00b4c304bb34bcf3662a7ec41f76612bcf1d50`。
Runtime 独立上下文归档 SHA-256 为
`06a5f6cf177249ce5fa6e979adc0606b0540ad2941933aa5ac726f768a170f79`，
沿用主分支固定源码 73e3cd8e，未额外修改 OpenHands。最终 linux/amd64 平台、Web、
Runtime 镜像分别为
`sha256:a07462295818bf2ab29850da24d95b7f3e1113105323c0d1cec323f04b268cfc`、
`sha256:e4abc291f9b8199085dfeb2bc8945efa70c1ccd05963e3ed22ad3fba9c093091`、
`sha256:280d92c5711e442eb77a65002ffb5e52571089f907e74a5678134e975125ca80`。
均校验 OCI revision；Runtime 镜像完成正式 contract_check 和 FR-664 实际原生加载／
恢复探针。生产迁移成功，唯一 Alembic head 为 0162_merge_history_credential；正式
迁移后又以最终镜像重新完成独立 PostgreSQL 验收。

请求人在本会话明确确认受管内部服务器并授权配置变更后，先在服务器侧保留原 Compose
与环境文件的时间戳、等权限备份，再仅为 api／stream-api／worker 添加固定 MCP 版本
和查询地址。通过平台正式能力校验／发布接口创建无明文密钥的能力版本；查询地址包含
实际部署前缀，未猜测地址或使用默认 Host。Compose config 校验、配置最小补丁复核及
配置生效后能力／公网认证检查通过；未添加、回显或轮换密钥，服务器私有配置未复制进 Git。

保留精确 rollback 镜像后，两次正式活动目录门禁确认两个 Runtime 的 612 个原生会话
均无运行项，才同步更新 Runtime Provider、api、stream-api、worker 和 Web。五个服务
运行同一代码 revision，health／readiness 与 Web HTTP 正常；其余 33 个容器的镜像及
启动时间未变，既有 Runtime generation 未替换。新固定 Runtime 镜像供后续正式创建／
replacement 使用，既有环境和会话仍遵循其冻结镜像及能力边界。

platform／web remote-release-finish 均通过版本、健康与路由门禁，回收五份过期受管
成功上下文，保留每个 scope 最近三份成功上下文、回滚和引用版本，并完成精确 rollback
镜像保留流程。未清理共享 BuildKit，未执行容器全局清理或删除卷、Workspace、数据库
备份。当前与下一可执行切片均为 NONE。


### FR-677 远程运行与工作区改动合并发布 — DONE

依赖：FR-676 DONE。按用户明确授权拉取远程 feat/refactor 并部署受管服务器。
远程新增七个提交，目标为 `13562c593c7ea729837e395844d32a4250f7c0f4`；保留本地
十三个提交，原本地 HEAD 为 `39f7fd14752675a408ee817a6ba8080a675cb1cd`。
Git 自动合并无文本冲突，合并／发布版本为
`0771943c17958d101e695942032b55d0efac1118`，两个原 HEAD 均为其祖先。
场景空间、节点中心、会话定位、浮卡来源与定时行样式、运行端口和可取消重跑编辑
一并纳入；移除未使用的类型导入，并让既有浏览器测试适配场景名称与会话配置标签。

0171 仅允许退役空的旧 Revision 草稿表：PostgreSQL 事务内先以五秒锁等待取得
ACCESS EXCLUSIVE 锁，再禁止 RLS 隐藏行并核对全表数量；非空或权限不足时失败，
不得丢弃既有草稿。生产只读预检确认该表为零行；正式迁移再次执行上述原子保护。
真实独立 PostgreSQL 验证完整空库到当前 head，以及非空拒绝、原记录保留和空表退役。
补充运行端口 HTTP 验收，覆盖追加不可变 Snapshot、模板／父记录不变、映射、乐观锁、
未知节点、已启动节点保护和缺失重跑编辑拒绝。仅在隔离测试中创建样本，不改业务会话。

验收：本地 OpenHands／历史 MCP／控制通道回归 269 passed、2 skipped；Web typecheck、
受影响 ESLint／Ruff、diff 与任务状态检查通过。本机 Docker 未运行，数据库验收使用
服务器独立 PostgreSQL 临时容器和实际构建的平台镜像，不覆盖镜像内应用源码。
扩展后端套件 101 passed、27 failed；同批测试在发布前旧实际镜像为 100 passed、
27 failed，逐项失败集合完全相同，零新增失败，不能称全套通过。既存失败包括显式
模型缺失、旧 Runtime／后台任务夹具和未认证错误路由预期。随后实际新镜像定向
30 项全部通过，含新增端口与迁移保护；这与扩展套件有重叠，不累加为独立用例总数。
独立数据库及测试容器全部移除，验收前后业务容器镜像与启动时间不变。

本地场景／节点／定时与活动会话／逐步运行定向 Chromium 共 13 项通过；逐步测试
补齐显式模型夹具，并以 exact 匹配新增记录按钮，避免与新增端口按钮冲突。发布后
导出实际 Web 镜像资源，以受控 API 重跑其中九项，全部通过；加载的 46 个 JS／CSS
文件 SHA-256 与运行镜像一致。上述受控浏览器测试不等于真实模型业务执行验收。
服务器实际 Chromium 另验证公网前缀登录、Agent 深层路由和根登录；两项公网 API
认证边界均为 401。没有向真实业务会话发送、暂停、继续或重放消息。

正式 platform／web 预检、commit-bound 最小上下文 prepare 均通过。源码归档 SHA-256：
platform 为 `f2d48a519d0bb22de1686a6c439425529362d09f7e53dee1c328354b1623a57a`，
web 为 `092ebbb219a2b429bbb2744e3dc0f54acfa1ff453f1d0d19e8059a78d23f70ab`。
实际 linux/amd64 镜像：platform 为
`sha256:8ddcfcab973e99fd8328b08e7a22028a3daf20998ec3ae563fc0a2e6ed5f5937`，
web 为 `sha256:ebc9e71145ebd4f3981499d7de68d54eb3c014aa9ac6e5e27c412d4510292ec7`。
均校验 OCI revision；服务器保存原服务日志和精确 rollback tags 后，先执行正式
migration，再同步 recreate api／stream-api／worker／web。四服务为同一代码版本，
health／readiness／Web HTTP 正常，Alembic 唯一 head 为
`0171_remove_flow_run_revision_drafts`。其余 34 个容器的镜像和启动时间不变，
包括 Runtime Provider 与现有 Runtime；服务器 Compose／env 摘要不变，未修改 OpenHands。

platform／web remote-release-finish 均通过版本、健康及容量收尾，回收两份过期
受管上下文，保留各 scope 最近三份成功上下文和引用／回滚版本，并执行精确 rollback
镜像保留流程。未清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后的复核再次
确认四服务健康、版本一致和其他容器不变；当前与下一可执行切片均为 NONE。
本地补充提交仅包含上述回归测试与本验收记录；部署事实仍绑定代码提交 0771943c。


### OPS-09 远程工作目录配置与布局改动合并发布 — DONE

用户在当前会话明确授权拉取远程代码、解决冲突并直接部署受管服务器。
远程 feat/refactor 新增两个提交，目标为 `2367e0fe`；保留本地 `47fe268c`
及其全部祖先。合并处理工作台、会话配置服务与浏览器测试三处冲突：根工作区
认证默认项继续按用户隔离，命名工作区使用自身配置，并显式校验目录 owner。
追加 `0175_merge_workspace_session_defaults` 合并两个 0174 分支，不改写已有
revision。保留本地 hydration、侧栏与草稿修复，并接入远程布局动画。

验证：真实独立 PostgreSQL 的配置／RLS／迁移与 bootstrap 定向七项通过，
包括既有用户配置和目录行升级后的保留、非法跨用户读取／写入拒绝，以及
根／命名目录配置冻结。扩展后端套件 22 项中七项通过、十五项失败；同一选择在
合并前代码为二十项中五项通过、十五项失败，失败名称集合完全相同，零新增
失败，不能记为全套通过。既存失败主要为旧目录路径预期与缺失用户主体夹具。
Web typecheck、受影响 ESLint、服务代码与新增测试 Ruff、diff 检查通过；
工作目录配置、侧栏草稿、目录恢复、文件树、浮卡动画和布局切换共七项不同
Chromium 定向用例通过。额外旧产品长用例遇到过期导航／权限夹具，未作为
本次成功验收证据。浏览器使用受控 API／WebSocket，不代表真实模型执行。

部署范围为 platform 和 web；正式预检已通过，提交后继续使用相同 commit 的
受管最小上下文构建、迁移和同步更新 api／stream-api／worker／web，并完成
健康、版本、路由与容量收尾。实际发布结果另行追加，不提前声称已上线。
当前与下一可执行重构切片均为 NONE。

OPS-09 正式发布补记（2026-10-26）：合并／发布代码版本为
`1f0bc53fe388147c59e89e9f26d881cc15d1c88a`；原本地 `47fe268c` 与远程
`2367e0fe` 均为其祖先，未推送。正式 platform／web 预检与受管最小上下文
prepare 通过，归档 SHA-256 分别为
`2dfd49cecfbe00cea0b477c040934908351fca8a1a01264a8e39afbb9d488a39`、
`4e4280186b6559ada37e65c31c2bc0828d3eeb7c0c9757b0c8766e0c65ccc61b`。
实际 linux/amd64 平台／Web 镜像分别为
`sha256:e048c2577b6d59d82e05e1fbac0f439662036011cf85c5d1dd69655bfb0d2b74`、
`sha256:3b972587d22227acf9eeb361b72dcca376bbb7ae9ece7a13b3a0f692dd2056c9`，
均通过 OCI revision 核对。

保留原日志与精确 rollback tags 后，正式 migration 成功，数据库唯一 head 为
`0175_merge_workspace_session_defaults`。api／stream-api／worker／web 已同步
运行该代码版本，health／readiness／Web HTTP 均通过；配置文件摘要一致，其他
43 个容器的 image 和 StartedAt 未变，包括 Runtime Provider 与既有 Runtime。
线上只读确认新增目录配置列、用户配置表与目录表的强制 RLS 均存在。
公网前缀登录页、Agent 深层路由、根登录页经服务器实际 Chromium 验证通过，
前缀 API 认证边界为 401；全新浏览器网络日志确认请求使用部署前缀，无根路径
API 请求。公网 HTML 与入口 JS／CSS 摘要匹配运行镜像。

导出实际 Web 镜像资源，以受控 API／WebSocket 重跑上述七项不同 Chromium
用例均通过；其中分组布局用例首次在动画期间读取原始坐标后点击，命中位置
随布局移动而失效，改为等待元素稳定的 Locator.click 后复测通过。仅修改
测试时序，没有修改或替换已发布应用资源。实际加载的 45 个 JS／CSS 文件
SHA-256 与运行 Web 镜像一致。这些受控回归不等于真实模型业务执行验收，
没有向业务会话发送、暂停或继续消息。

platform／web remote-release-finish 均通过版本、健康及容量收尾。无过期受管
上下文候选，精确回收两个不再受引用保护的平台／Web 历史镜像版本，保留当前
镜像、各 scope 一个回滚镜像及所有容器引用。未清理共享 BuildKit、卷、Workspace
或数据库备份。收尾后再次确认四服务版本与健康、配置摘要和其他容器不变。
当前与下一可执行重构切片均为 NONE。


### OPS-10 远程临时服务与本地浏览器修复集成发布 — DONE

用户明确授权拉取远程代码并直接部署受管服务器，随后追加纳入已提交的本地改动。
远程四个提交快进至 `1cb6d96a`，无文本冲突；本地 `3cd40831` 的 FR-703
大模块预览传输修复一并纳入。隔离工作树完成集成，保留原工作树的并行修改。
补齐临时服务 Provider 接口的 API／Worker 白名单，保持资源归属与 scope 校验；
修正新增测试缺少的正式 Settings 夹具。工具 grid 根据 drawer 实际宽度收缩，避免
父级读取仅定义在子级的变量而锁为 400px；保留远程过渡动画与浮卡宽度约束。
场景与子智能体测试按当前产品文案／布局更新，预览开发夹具移除显式 any。

发布前验证：新增授权／归属／认证及进程参数六项通过，FR-703 传输／隔离二十二项
通过；真实独立 PostgreSQL 由正式测试 fixture 从空库迁移到唯一
`0176_agent_temporary_services`。扩展后端初跑 146 passed、15 failed，其中两项
为已修正的新测试夹具；其余十三项在拉取前 `4c33f149` 逐项复现，失败集合相同，
不声称全套通过。Web typecheck、受影响 ESLint／Ruff、diff 检查通过；场景创建、
多子智能体浮卡、浏览器入口、Git 启动、工具挤压／边界与隐藏、延迟模块定向回归
八项不同用例通过。临时服务停止 UI 与实际 Vite 大模块代理另两项通过，共十项不同用例。浏览器使用受控
API／WebSocket，不等于真实模型执行业务验收。

正式 Runtime／Web 预检通过，初次原生 activity 门禁核对两个 Runtime 共 654 个
会话，无 running／starting／executing／stopping。发布必须在服务替换前再次门禁，
使用最终已提交版本重新 prepare 最小上下文，构建平台／Web 镜像，先 migration，
再同步更新 Provider／api／stream-api／worker／web；健康、版本、路由和受管容量
收尾结果在实际完成后补记。本片不构建或替换既有 OpenHands Runtime generation。
当前与下一可执行重构切片均为 NONE。


OPS-10 正式发布补记（2026-10-26）：最终发布代码为
`c895060ede2c8da8561b32a2c7aeee33042b2e5b`，包含远程 `1cb6d96a` 与本地
`3cd40831` 的全部祖先。主分支已快进纳入本次集成提交，未推送。
最终 Runtime／platform／Web 预检与 commit-bound 最小上下文 prepare 通过；
平台／Web 源归档 SHA-256 分别为
`7497219f82a942b1f99c6b19a683b1bb642b7bd5b801165915491145c4bb457b`、
`decf18454198ac7cca72f42f704cd95fae83f4a4630ac82e1ed68d87897c2ff5`。
实际 linux/amd64 平台／Web 镜像分别为
`sha256:5cb26b80e0f4c7acae632861cbad3979f4e54d7ad7fdec6fcd9b16c87cb51c2b`、
`sha256:97ed2a60b57e4288ce577c79bc5100684ff79ff4be58427cc607e47d3d596ac1`，
均通过 OCI revision 核对。实际固定 Runtime 隔离容器探针验证监听扫描、错误 PID
身份拒绝和精确进程停止；不挂载业务目录、不调用模型、不触碰业务进程。

切换前再次通过两个 Runtime、654 个正式原生会话的 activity 门禁，无运行项。
正式 migration 成功，唯一数据库 head 为 `0176_agent_temporary_services`；只读
复核新增临时服务表的 FORCE RLS 与 owner USING／WITH CHECK 策略通过。
Provider／api／stream-api／worker／web 同步运行最终 revision，健康、readiness
及 Web HTTP 均通过；服务器 Compose／env 摘要一致，其他 42 个容器的 image
与 StartedAt 一致，包括既有 OpenHands Runtime generation。

公网前缀登录、Agent 深层路由和根登录入口经服务器实际 Chromium 验证通过，
公网 API 认证边界均为 401。全新浏览器 Network 验证认证请求使用部署前缀，
没有根路径 API 请求；公网 HTML 和入口 JS／CSS 摘要匹配运行镜像。
导出实际 Web 镜像资源后，以受控 API／WebSocket 重跑九项不同定向回归全部
通过，覆盖场景新布局、浮卡裁切、工具宽度与拖拽、浏览器入口与延迟模块、临时
服务停止；加载的 45 个 JS／CSS SHA-256 全部与运行镜像一致。另一个真实 Vite
大模块用例在本地正式代理管线通过；这些验收不等于真实模型业务执行。
没有向业务会话发送、暂停、继续或重放消息。

platform／Web remote-release-finish 均通过健康、版本与容量门禁，回收两份
超过 24 小时且未引用的受管上下文，以及三个可回收平台／Web 历史 image ID 的
精确 tags；保留当前、每仓库一个不同版本回滚和所有容器引用。不清理共享
BuildKit、卷、Workspace 或数据库备份。收尾后再次复核五服务版本／健康、
配置与其他容器不变。当前与下一可执行重构切片均为 NONE；本补记提交不改变
实际部署代码身份。


### OPS-11 远程会话搜索与管理员临时服务合并发布 — DONE

用户在本会话明确授权拉取远程、解决冲突并直接部署受管服务器。
集成远程 `6f488934` 与本地 `40ee3a73`；保留远程会话搜索、顶部错误提示和
管理员临时服务管理，解决 Provider 测试冲突并保留已发布的 0176 原始迁移及
退役表的用户隔离注册，不删除表或记录，不改写服务器已执行的迁移历史。
临时服务查询只向管理员观察／控制身份开放，停止只向专用控制身份开放；
普通 API／Worker 权限已移除。窄屏错误提示保留顶部居中并修正绝对定位下
fit-content 的收缩导致的换行。

发布前：Provider／进程所有权与权限矩阵十项通过，管理员请求凭据／scope、
无密钥拒绝和过期清理边界四项通过；这十四项不重复累计。Web 与 Admin Web
typecheck、受影响 ESLint／Ruff、语法与 diff 检查通过。六项不同 Chromium
定向用例通过，覆盖会话搜索（含缓存历史）、错误提示与恢复、浏览器入口和
工具布局；其中窄屏提示首次失败，修正后单独通过。受控 API／WebSocket
验证不等于真实模型业务执行。源码 Alembic 唯一 head 为
`0176_agent_temporary_services`。

正式 Runtime／other 预检通过；首次只读原生活跃门禁检查两个 Runtime 的
658 个会话，无运行项。发布范围包含 Provider、platform、Web、admin-api、
admin-metrics 和 admin-web；仅在已验证服务器内备份后为三个相关服务补充
专用控制密钥与既有 manager scope。后续使用同一已提交代码的最小归档构建，
迁移及再次活跃门禁通过后定向更新，健康／版本／路由与容量结果实际完成后补记。
不构建或替换既有 OpenHands Runtime generation。

OPS-11 构建期补齐：旧运行中的 admin-metrics 在十分钟内已有十八次
Connection.executemany AttributeError；正式 Psycopg 接口只在 Cursor 提供批量
写入。改为 connection.cursor().executemany，并补充真实接口形状的写入／保留期
清理／锁释放回归。此修复随最终代码提交重新冻结所有镜像，不复用旧 revision
标签作为最终版本。扩展 Provider 套件 65 passed、4 failed；拉取前相同套件
61 passed、4 failed，四个既有夹具失败名称完全一致，无新增失败。

OPS-11 线上验收补齐：八服务切换及健康／版本检查通过，真实采集已成功写入
样本；新增过期服务清理遇到已退出的历史 Runtime 容器时返回 Docker 502，
导致当轮清理提前结束。修正资源选择为仅扫描明确 RUNNING 的 Agent Runtime，
不启动、删除或修改历史容器；新增运行／退出／未启动／未知状态过滤回归。
随后以新提交重新冻结镜像并完成最终发布，最终身份以正式补记为准。

OPS-11 正式发布补记（2026-10-27）：最终部署代码为
`717ae8762dae4612f8ed2d776093d2ce4d48d389`，包含拉取前 `40ee3a73` 与
远程 `6f488934` 的全部祖先。集成提交为 `abe75e42`；发布前补齐采集 Cursor
接口和已退出容器过滤，均已独立提交。Provider 定向权限／归属及进程参数
十项、管理员凭据／scope／清理／写入六项通过；这些与扩展套件重叠，
不累加为独立总数。扩展 Provider 套件的四项既有失败已在拉取前基线逐项
复现，没有新增失败，不声称全套通过。Web／Admin Web typecheck、受影响
ESLint／Ruff、语法、diff 与 CURRENT 唯一性检查通过。

Runtime／other 正式预检与 platform／Web commit-bound 最小上下文 prepare
通过。最终 platform／Web 归档 SHA-256 分别为
`ba644e6c6106dbe52c661359b527974b79f393b039b11198ee3e105f90d85eee`、
`c0b051689dd01e44b83a41a7ca2d3ab9391d5c742487d2bfd1643c7642533ace`；
Admin 最小归档为
`8349f29885a948f08e918ed2c09dba35b342f1a05e236ab72dcef20e26cf454f`，
从同一 commit 生成并在服务器核对摘要，置于受管 platform 上下文内。
最终五个 linux/amd64 镜像均核对 OCI revision；image ID 为：
platform `sha256:a78f76bf6967648ab28f510ba7cb642e9579065f724752bc8baa2832dd8e7efc`，
Web `sha256:e93f753908a4242b72813b093ec4ba28561ac82e203b4205be7b7d43159ae4a7`，
admin-api `sha256:c4ae6fa8e7b12c191c84a0f3828a3403f219775908f1c26572409365950d75fd`，
admin-metrics `sha256:ca3d329d2b6788219a52c46cb899fae5fa7df5320fea9cac89d9889d088fb8f0`，
admin-web `sha256:e735e2bebfa272c3d04985975ddf4554f408f878171b2aafff98a43348884cdb`。

最终实际平台镜像在隔离 PostgreSQL 完成完整空库到 0176、重复升级和退役表
强制 RLS 验证；实际采集镜像连接同一隔离库，验证批量写入、过期测试样本
保留期清理与 advisory lock 释放。测试数据库／网络均为本次唯一资源并已移除。
固定 Runtime 隔离进程探针验证监听扫描、age_seconds、错误启动身份拒绝与
精确停止；不挂载业务目录、不调用模型。

原服务器 Compose／env 先保留时间戳备份并核对权限、owner；只为 Provider、
admin-api、admin-metrics 加入专用控制密钥及后两者的既有 manager scope。
密钥仅在服务器安全生成且未回显；完整 Compose 模型复核确认其他配置不变。
后续验收修复未再更改配置，原备份保留于服务器，不复制进仓库或聊天。
每次 Provider 切换前均通过两个 Runtime、658 个正式原生会话的 activity 门禁，
没有 running／starting／executing／stopping 项。先正式 migration，再定向更新
Provider／api／stream-api／worker／Web／admin-api／admin-metrics／admin-web。
八服务最终 revision 一致、health／readiness 和 Web HTTP 正常，生产数据库
唯一 head 仍为 `0176_agent_temporary_services`，原表和 owner FORCE RLS 保留。
其他 39 个容器的 image 与 StartedAt 在最终复核时一致，包括既有 Runtime；
未构建 OpenHands 镜像或替换 Runtime generation。

线上只读检查两个运行 Runtime 的临时服务列表和正式进程年龄／启动身份，
管理员观察／控制查询均成功；观察密钥停止为 403，未认证请求为 401。
未向业务进程发送停止请求。采集已实际写入样本，最终新容器日志没有采集或
临时服务清理错误，已退出历史容器被过滤且原容器保留。

服务器实际 Chromium 验证公网前缀登录、Agent 深层路由和根登录页；管理入口
及 API 认证边界通过。全新浏览器 Network 确认认证请求使用部署前缀，无根路径
API 请求。Web 与管理 HTML／入口 JS／CSS 摘要匹配运行镜像。导出实际构建
资源后，以受控 API／WebSocket 完成六项 Web 与一项 Admin Chromium 回归；
其中搜索用例在构建资源中更早恢复小历史，原“历史尚未进 DOM”断言存在时序
差异，调整受控验收副本后验证搜索计数、上下导航及正式 event id 定位；
不把该运行记作未渲染缓存历史的验收。开发资源的原搜索用例另已通过。
最终实际加载的 Web 45 项、管理 2 项 JS／CSS SHA-256 均匹配最终运行镜像。
这些受控回归不等于真实模型执行业务，没有向业务会话发送、暂停或继续消息。

platform／Web remote-release-finish 均通过健康、版本及容量门禁，回收四份
超过 24 小时且未引用的受管上下文，执行精确平台／Web 历史 tag 保留流程；
保留当前镜像、每仓库一个不同版本回滚和所有容器引用。最终只读审计无过期
受管上下文候选。未清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后
再次确认八服务版本／健康、管理员查询与采集日志，以及其他容器不变。
本地 feat/refactor 将快进纳入本次集成与验收记录，未推送；本补记不改变
实际部署代码身份。当前与下一可执行切片均为 NONE。


### OPS-13 远程工作区默认认证与会话布局集成发布 — DONE

用户明确授权拉取远程、解决冲突并直接部署受管服务器，随后确认 OPS-12 由其他
聊天执行、要求保留其工作。本次在独立工作树集成远程 `0a843819` 与本地
`40dad3e9` 的全部祖先，Git 无文本冲突；并纳入其他聊天已完成的 `60cf3e54`
文档提交，不重复构建或替换其 Runtime generation。

保留已发布的 `0176_agent_temporary_services` 原始迁移，以
`0177_merge_workspace_credentials` 合并远程认证默认项分支。修复远程迁移直接
比较 PostgreSQL JSON 的无效 SQL，补齐 ORM Boolean 导入，修复配置弹窗保存
时忽略当前认证选择而写回旧默认值的问题；更新旧内联触发回归以匹配空格边界。
远程会话搜索位置、来源摘要、菜单定位及默认全选认证行为全部纳入。

发布前独立 PostgreSQL 六项测试通过，包含完整空库迁移、既有 0176 升级、
重复升级、非空配置保留、根／命名工作区隔离与强制 RLS；Web typecheck、受影响
ESLint／Ruff 和 diff 检查通过。浏览器入口、触发与草稿、根／命名工作区配置及
正式事件历史搜索共五项不同 Chromium 定向回归通过，使用受控 API／WebSocket，
不等于真实模型执行业务验收。额外旧产品长用例的结果另行补记。

本次只发布 platform／Web：使用同一已提交 commit 的正式预检与最小上下文，
先迁移，再同步更新 api／stream-api／worker／web。实际健康、版本、路由和
容量收尾完成后补记，不提前声称已上线。当前与下一可执行切片均为 NONE。


OPS-13 正式发布补记（2026-10-27）：发布代码为
`ff84316e6ced34ae338f0c74942f751f78286858`，包含远程 `0a843819`、拉取前
`40dad3e9` 及并行完成的 OPS-12 `60cf3e54` 全部祖先。代码集成为 `35cccb31`，
其后合并 OPS-12 协作文档并冻结发布；没有覆盖其他聊天的工作。

正式 platform／Web 预检和 commit-bound 最小上下文 prepare 均通过。
源归档 SHA-256 分别为
`f09a2ea918243369e454657f47905519e0332435a698862ab07df5407213a015`、
`08a7b5a2e3c0cc2078a391aaa7a72db4ca5e4f0099bc7ac495e35e025a4ce099`。
实际 linux/amd64 镜像 ID：platform 为
`sha256:4bcddebaddfee8214d98cc44aa19d6dc290fd9235de458535621a73200c00ffa`，
Web 为 `sha256:d123a93a412602c25cbc32b7bca16d65a8b7744664e7593cbfbca2817c14842d`。
均核对 OCI revision；先保留旧服务日志及精确 rollback tags，再执行正式
migration，并同步 recreate api／stream-api／worker／web。四服务运行相同
revision，health／readiness／Web HTTP 通过，数据库唯一 head 为
`0177_merge_workspace_credentials`。只读核对新增 credentials_configured 为
非空 Boolean，根／命名配置及原临时服务表 FORCE RLS 保留。Compose／env
文件摘要与其余 43 个容器的 image／StartedAt 一致，包括 OPS-12 已升级的
Runtime generation；本片不重启 Provider、不构建或替换 Runtime。

开发资源另补充来源摘要的一项专项，验证只显示首个来源且“查看全部”可找回
全部文件与链接，通过；与之前五项组成六项不同定向 Chromium 用例。两个旧
product-flow 长用例均停在已不存在的“Agent 会话”导航按钮，未执行到本次改动，
不计为通过，不将其归为本次功能回归。

导出实际运行 Web 镜像资源后，浏览器入口、触发与草稿、根／命名工作区配置、
来源摘要五项原定向回归通过。历史搜索原用例在构建资源下更早把历史放入 DOM，
原“尚未渲染”断言失败；仅在忽略目录创建受控验收副本，保留原应用资源和测试，
验证三个搜索结果、上下导航及正式 event id 定位通过。该验收只证明已有历史搜索，
不作为未渲染缓存历史的成功证据；开发资源的原用例已通过。所加载的 45 个
JS／CSS SHA-256 均匹配实际运行镜像。这些受控 API／WebSocket 回归不等于
真实模型业务执行，没有向业务会话发送、暂停、继续或重放消息。

服务器实际 Chromium 验证公网前缀登录、Agent 深层路由及根登录入口通过；
两项公网 API 认证边界为 401，公网 HTML 和入口 JS／CSS 与运行镜像一致。
全新浏览器网络日志确认认证请求带部署前缀，根 API 请求数为零。

platform／Web remote-release-finish 均通过健康、版本和容量门禁，无过期受管
上下文候选；精确回收两个可回收的历史 image ID 对应 tags，保留当前镜像、
每仓库一个不同版本回滚及所有容器引用。不清理共享 BuildKit、卷、Workspace
或数据库备份。本补记及新增测试不改变实际发布代码身份；当前与下一可执行
重构切片均为 NONE。


### OPS-14 会话搜索归属悬浮信息卡 — DONE

用户要求把会话搜索放到右侧悬浮信息卡上方，作为同一浮动区域内视觉独立的部分，
显隐、响应式宽度、工具面板挤压和全屏行为与卡片保持一致，并直接部署。
搜索由 WorkspaceDrawer 既有 summary 容器承载，不增加独立定位或偏好状态；
搜索和概览为两个圆角面板，间隔 10px。移除发送框区域的搜索节点及额外顶部留白。
搜索结果与上下导航在窄卡片内换行排列，切换 binding 时重置本地搜索状态。

Web typecheck、受影响 ESLint 和 diff 检查通过。定向 Chromium 验证覆盖
1920／1440／1024／390 宽度的对齐、间距、结果导航、无横向溢出、同步显隐，
以及工具拖拽缩放、工具全屏隐藏与会话全屏恢复；另有既有显隐偏好四项、
工作区详情加载门禁一项和正式历史搜索一项通过。全部使用受控 API／WebSocket，
不代表真实模型执行业务。本片只发布 Web，实际版本、路由及收尾结果完成后补记。
当前与下一可执行重构切片均为 NONE。


OPS-14 正式发布补记（2026-10-27）：实际部署代码为
`8474f49d25197992b5b5c6454a6521db956c6d97`。Web 正式预检与最小上下文 prepare
通过，归档 SHA-256 为
`9bf1bb4332145ba58375d95721e3899cf8ba7d192a275a652ae9358f44efdc4f`；
实际 linux/amd64 Web image ID 为
`sha256:00311b4b0263d0984aae6c5c0ca7dc8025dd1db2811623a60a4a4f6ccd728c5c`，
OCI revision 核对通过。服务器保留原 Web 日志和 rollback tag 后仅 recreate Web，
HTTP／健康通过；其余 46 个容器的 image／StartedAt 及 Compose／env 摘要不变，
数据库 head 保持 `0177_merge_workspace_credentials`。未重启任何 API、Worker、
Provider 或 Runtime，也未修改数据库或用户会话。

开发资源共八项不同 Chromium 定向用例通过，含补充的多子智能体无滚动回归。
导出实际线上镜像资源，七项原布局／显隐／宽度／全屏／溢出回归全部通过；
已有历史搜索的受控验收副本另验证结果计数、上下导航与正式 event id 定位。
该副本沿用 OPS-13 对历史预取时序的限定，不声称额外覆盖未渲染缓存历史；
开发资源的原历史搜索用例已通过。受控 API／WebSocket 验收不代表真实模型执行。
实际截图确认搜索与概览为独立圆角面板，并共用相同浮动宽度及 10px 间距。

服务器实际 Chromium 验证前缀登录、Agent 深层路由和根登录入口；认证边界为 401，
公网 HTML／入口 JS／CSS 与运行镜像相同。全新浏览器网络日志确认认证请求带
部署前缀，没有根 API 请求。AGENTS 补充搜索属于悬浮信息卡容器的长期约束。
本补记不改变已部署应用代码身份；当前与下一可执行重构切片均为 NONE。


所加载的 45 个 JS／CSS SHA-256 与线上镜像一致。Web remote-release-finish
通过健康、版本与容量门禁，精确回收一个可回收历史 image ID 的 tags，保留
当前 Web、一个不同版本回滚及所有容器引用；没有过期受管上下文候选。
收尾后再次核对 Web 版本／健康、服务器配置及其他 46 个容器均符合预期。
未清理共享 BuildKit、卷、Workspace 或数据库备份。最终只读 audit 无回收候选。


### OPS-15 来源列表轻量入口与搜索阴影 — DONE

用户要求参考所附 Codex 截图优化来源入口，并一并减轻搜索框、尤其聚焦状态的阴影。
默认显示前两项来源，超过两项时才显示“查看全部”。入口仅保留小图标与常规字重的
灰色文字，去掉分割线、数量及右箭头；仍打开既有完整来源视图。搜索与概览移除
共同 drop-shadow，分别采用轻微阴影；聚焦仅改变搜索边框，阴影不增加，保持 10px
独立间距及既有显隐／宽度／全屏规则。

Web typecheck、受影响 ESLint、diff 检查通过。六项不同 Chromium 定向回归通过，
覆盖 0／1／2／3 个来源的显示边界、完整来源入口、无分割线／常规字重、聚焦不增加
阴影、四种屏宽／拖拽／全屏，以及多子智能体不滚动。使用受控 API／WebSocket，
不代表真实模型执行业务。本片只发布 Web，实际版本、健康和收尾结果完成后补记。
当前与下一可执行重构切片均为 NONE。


OPS-15 正式发布补记（2026-10-27）：发布代码为
`b777f42ec969f7e2e257d4472ad16ce90ac3e4fa`。Web 正式预检与 commit-bound 最小
上下文 prepare 通过，归档 SHA-256 为
`436c798fccaa58a483bc2f8aec4cea698924d238ec78d33201035f5164ac2744`。
实际 linux/amd64 Web image ID 为
`sha256:e6b99729500cc3a5e960c0519199f450a111869f3a389d14e460b14a5a652498`，
OCI revision 核对通过。保留原日志及 rollback tag 后只 recreate Web；Web HTTP
与健康通过，服务器 Compose／env 摘要不变，其余 46 个容器的 image／StartedAt
不变，数据库 head 保持 `0177_merge_workspace_credentials`。没有更新 API、Worker、
Provider 或 Runtime，不修改数据库或用户业务会话。


实际线上镜像资源的六项定向 Chromium 回归全部通过，验证四个来源数量边界、
查看全部入口、聚焦不增加阴影、显隐／宽度／全屏和无滚动；实际聚焦截图确认
两块面板间距清晰且入口无分割线。所加载的 45 个 JS／CSS SHA-256 与运行镜像
一致。公网前缀登录、Agent 深层路由、根登录、认证边界及全新浏览器前缀网络
验证通过；公网 HTML／入口资产与镜像一致。以上受控回归不代表真实模型执行。

Web remote-release-finish 的健康、版本与容量门禁通过；精确回收一个历史 image
ID 的 tags，保留当前、一个不同版本回滚和所有容器引用，无过期受管上下文候选。
收尾后再次复核健康／版本、服务器配置与其他 46 个容器不变，只读 audit 无候选。
未清理共享 BuildKit、卷、Workspace 或数据库备份。本补记不改变实际部署代码
身份，当前与下一可执行重构切片均为 NONE。


### OPS-16 远程定时认证与运行记录管理集成发布 — DONE

用户明确授权拉取远程、解决冲突并直接部署受管服务器。工作树从 `a8d00c6b`
快进到远程 `c881f5fd`，纳入七个提交，没有文本冲突；远程新增定时任务默认
全选认证、悬浮信息卡操作与阴影、工作区手动展开锚点、FlowRun 记录创建／管理
及暂停期间不计时。与已发布的迁移分支产生双 head，追加
`0178_merge_schedule_credentials` 合并，保留全部原 revision 和服务器迁移历史。

补齐远程 Python 导入／行长规范，扩展认证回归覆盖未配置、显式空选和明确选择；
新增独立 PostgreSQL 的已发布 0177 到新 head 升级、重复升级、记录／认证选择
保留与 FORCE RLS 验证。空库完整链由同组 PostgreSQL fixture 执行；最终十二项后端回归全部通过。
Web typecheck、受影响 ESLint／Ruff、diff 和 CURRENT 唯一性检查通过。
八项不同 Chromium 定向回归通过，覆盖工作区 Git 设置两项、展开锚点、
子智能体无滚动、浏览器入口、搜索布局、暂停后计时及运行记录目录；子智能体
用例移除对远程已删除箭头的旧断言，保留所有实际裁切／滚动边界。
额外旧悬浮卡长用例仍断言已不存在的 IDEA / Gateway 文案，未执行到布局断言，
不记为通过。受控 API／WebSocket 回归不等于真实模型业务执行。

本片发布范围为 platform／Web；先冻结同一代码 commit，再正式预检、最小上下文
prepare、迁移并同步更新 api／stream-api／worker／web。实际部署身份、健康、
公网浏览器验收及容量收尾完成后补记。当前与下一可执行重构切片均为 NONE。


OPS-16 正式发布补记（2026-10-27）：实际部署代码为
`3ba9aaf33875c954ae827dc31578655d403e1510`，包含拉取前 `a8d00c6b` 与远程
`c881f5fd` 全部祖先。platform／Web 正式预检及 commit-bound 最小上下文 prepare
均通过；源归档 SHA-256 分别为
`29bf5c0828f2193e37eb3ec92dfbf5983655db70bd0ee3efbe728ae2581d5619`、
`cf4b49d95f9b90de1601b90d9afe95e3fee7c07173a5217aaf37fab671c2ed64`。
实际 linux/amd64 镜像 ID：platform
`sha256:ef2a039e7d7d933df87474bd7f5bca1f2a9b8e8a1bb511b030ff2f409604385f`，
Web `sha256:08614c5f560e6cfcd5454d3b959a709ce5d54057bf2c3393b193d18f78b11591`。
均核对 OCI revision 与架构。实际平台镜像在唯一隔离 PostgreSQL 完成空库完整链
经已发布 0177 到新 head、重复升级、非空 Boolean 与 FORCE RLS 验证，四个关键
源码文件摘要匹配本次提交；测试数据库容器已移除，没有业务挂载或模型调用。

发布前保留旧服务日志、精确 rollback tags 和服务器侧受保护的认证引用快照。
正式 migration 成功后同步 recreate api／stream-api／worker／web；四服务同一
revision，健康／readiness／Web HTTP 均通过。生产唯一 head 为
`0178_merge_schedule_credentials`；原四条定时任务身份、owner、认证引用保留，
新增字段回填符合非空选择语义且 FORCE RLS 保持。服务器 Compose／env 摘要及
其余 43 个容器的 image／StartedAt 不变；没有重启 Provider、构建 OpenHands
镜像或 replacement Runtime generation。发布后四服务日志错误计数均为零。

导出实际运行 Web 镜像资源后，八项原定向 Chromium 回归全部通过；所加载的
53 项 JS／CSS SHA-256 与镜像导出内容一致。服务器实际 Chromium 验证前缀
登录、Agent 深层路由和根登录入口；公网 HTML／入口 JS／CSS 与运行镜像一致，
API 认证边界为 401。全新浏览器网络确认认证请求带部署前缀，根 API 请求为零。
这些受控 API／WebSocket 回归不等于真实模型业务执行，没有发送、暂停、继续
或重放用户业务会话。

platform／Web remote-release-finish 均通过健康、版本与容量门禁，回收两份
超过 24 小时且未引用的受管上下文，以及一个可回收 Web 历史 image ID 的精确
tags。保留当前镜像、每仓库一个不同版本回滚及全部容器引用，不清理共享
BuildKit、卷、Workspace 或数据库备份。Web 收尾无剩余候选；收尾后再次复核
四服务版本／健康、唯一迁移 head、服务器配置与其他容器不变。本补记不改变
实际部署代码身份；本地集成与补记提交未推送，当前与下一可执行切片均为 NONE。


### OPS-17 远程文件引用、Git 摘要与运行记录状态集成发布 — DONE

用户明确授权拉取远程、解决冲突并直接部署受管服务器。本地保留 OPS-16 的两个
提交，以非快进合并纳入远程 `651a2a18` 及其六个新提交；没有文本冲突，原迁移
合并保持，源码唯一 head 仍为 `0178_merge_schedule_credentials`。远程改动包含
本地文件引用附件展示和独立别名、文件树快捷复制与折叠、Git 刷新及暂存／未暂存
分开计数、悬浮信息卡阴影，以及运行记录返回后的目录和工作台选择恢复。

集成时移除远程遗留的未使用类型，并拆分既有超长字符串字面量；AST 对比确认
字符串格式调整不改变运行语义。Web typecheck、受影响 ESLint、Python Ruff、
diff 与 CURRENT 唯一性检查通过。附件／工作区引用后端三项回归通过；十项
Chromium 定向用例通过，覆盖 Git 设置、文件树复制／折叠、拖放文件别名、工作区
展开锚点、子智能体无滚动和搜索卡片布局。运行记录和 Git 摘要综合验收继续执行。
受控 API／WebSocket 回归不代表真实模型业务执行。本片从同一已提交版本发布
platform／Web，实际身份、健康、路由和容量收尾结果在发布后补记。当前与下一
可执行重构切片均为 NONE。


OPS-17 正式发布补记（2026-10-27）：实际部署代码为
`290d4c0007cefb6fcd284429d365cb36c41b394e`，同时保留本地 `206b3718` 与远程
`651a2a18` 的全部祖先。platform／Web 正式预检与 commit-bound 最小上下文
prepare 通过；并行 prepare 的平台请求被发布锁拒绝，串行重试成功，无目录覆盖。
源归档 SHA-256 分别为
`e72a032b9818307164c467a942bf811580c2a8f369c40f21b83158bd71c8b04d`、
`67dbeb65ee1672bfe2a6809389688148e1dec38f0e01e903c88251d460ce6cc8`。
实际 linux/amd64 镜像 ID：platform
`sha256:5a92fc96767259d7681c62301338c4da6ce95d3c10f9a814752856467c7ac943`，
Web `sha256:c4f9ab7aef0b054a5caa8991bdc95f80deaef5ff5fd472fe6fa490f6cba0056d`。
四服务实际镜像 OCI revision 均匹配发布 commit，两个平台变更源码摘要匹配。

保留原日志与精确 rollback tags 后，正式 migration 成功，同步 recreate
api／stream-api／worker／web，health／readiness／Web HTTP 均通过。数据库
唯一 head 保持 `0178_merge_schedule_credentials`；服务器 Compose／env 摘要
及其余 43 个容器的 image／StartedAt 不变。没有修改 Provider、OpenHands 镜像、
Runtime generation 或用户业务会话；四服务发布后日志错误计数均为零。

实际运行 Web 镜像的 14 项不同 Chromium 定向回归通过：十项会话界面、三项运行
记录与一项独立 Git 摘要验收，覆盖同一文件同时暂存和未暂存时独立计数、刷新
期间保留计数及完成后的远端状态。运行记录创建夹具补齐与该文件其他用例一致的
生产前缀归一化后，两种创建模式均通过。旧 product-flow 综合用例仍查找已删除
的“Agent 会话”导航按钮，在进入 Git 断言前超时，不计为通过；独立验收补足
本次 Git 行为。53 项加载的 JS／CSS SHA-256 与运行镜像导出内容一致。
受控 API／WebSocket 回归不等于真实模型业务执行，没有发送或重放业务消息。

服务器实际 Chromium 验证前缀登录、Agent 深层路由和根登录入口；公网 HTML
与入口 JS／CSS 匹配运行镜像，API 认证边界为 401，全新浏览器确认认证请求带
部署前缀、根 API 请求为零。短时远端验收延迟后连接、健康与上述检查均成功。
容量收尾和最终状态在完成后补记；本补记与夹具修正不改变实际部署应用身份。


platform／Web remote-release-finish 均通过健康、版本与容量门禁，没有过期
受管上下文候选。精确回收两个可回收历史 image ID 的 tags，保留当前镜像、
每仓库一个不同版本回滚及所有容器引用；Web 收尾无剩余镜像候选。不清理共享
BuildKit、卷、Workspace 或数据库备份。收尾后再次核对四服务版本／健康、
唯一迁移 head、服务器配置及其他 43 个容器。本地集成与补记提交未推送，
当前与下一可执行重构切片均为 NONE。


### OPS-18 悬浮卡 Git 摘要紧凑布局 — DONE

用户反馈 Git 区域字体、颜色和高度与相邻信息不协调。本片将图标恢复为与其他
概览行相同的独立图标列；标题与右对齐分支组成首行，暂存／未暂存和本地／远端
状态统一为次行的小号常规字重。移除此前叠加的强制布局和继承大字号，零计数
采用次要文字色，分支允许省略，窄卡片有界换行。保留刷新禁用、错误反馈和
正式 Git 详情入口，不改服务端或 Runtime 语义。

Web typecheck、受影响 ESLint、diff 检查、CURRENT 唯一性与唯一 Alembic head
`0178_merge_schedule_credentials` 核对通过。四项既有 Chromium 悬浮卡回归
通过，覆盖加载门禁、全局显隐、搜索布局／全屏和子智能体无滚动；既有发布
验收脚本确认三个屏宽无横向溢出、桌面 Git 行不超过 56px、窄屏不超过 74px，
并验证暂存计数和刷新期间状态保留／完成同步。更新旧综合用例的布局选择器，
其过期导航入口不计为本片通过证据。截图人工检查通过，使用受控 API／WebSocket，
不代表真实模型执行。沿用当前会话直接部署授权，仅发布 Web；实际发布结果
完成后补记。当前与下一可执行重构切片均为 NONE。


OPS-18 正式发布补记（2026-10-27）：实际部署代码为
`a15d39d2924a418652a1f4cd430cde464fa5546b`。Web 正式预检和 commit-bound
最小上下文 prepare 通过，源归档 SHA-256 为
`be36a7035e846b183793f0f31a11a245c360fd2f983056dfd23ca877afa87c7b`。
实际 linux/amd64 Web image ID 为
`sha256:220b651bac029d64ec23f23c623f925029f08f614e1221218aeb1018bc4afe42`，
OCI revision 核对通过。保留旧 Web 日志与 rollback tag 后仅 recreate Web，
HTTP／健康通过；服务器 Compose／env 摘要和其他 47 个容器的 image／StartedAt
保持不变，没有迁移、API／Worker／Provider 重启或 Runtime replacement。

导出实际运行镜像后，五项不同 Chromium 定向回归全部通过；三个屏宽的 Git
紧凑布局、刷新状态和计数保留通过，截图人工检查通过；45 项加载的 JS／CSS
SHA-256 匹配运行镜像。服务器实际 Chromium 验证前缀登录、Agent 深层路由和
根登录入口；公网 HTML／入口资产与镜像一致，认证边界为 401。全新浏览器网络
确认认证请求使用部署前缀，根 API 请求数为零。使用受控 API／WebSocket，
未对用户业务会话发送或重放消息。

Web remote-release-finish 的版本、健康与容量门禁通过，无过期受管上下文；
精确回收一个可回收历史 image ID 的 tags，保留当前 Web、一个不同版本回滚
及所有容器引用，不清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后
再次核对版本／健康、服务器配置及其他 47 个容器保持。补记不改变线上应用
代码身份，本地提交未推送；当前与下一可执行重构切片均为 NONE。


### OPS-19 运行记录单行列表与统一打开交互 — DONE

用户反馈运行记录行占用过高、进入入口不明显且与选中交互割裂。本片将列表改为
约 46px 单行：名称、类型、状态、进度、分钟级时间与明确的“打开”入口。名称
可省略并通过悬停查看完整值；窄屏优先保留名称、类型、状态和打开入口，避免
多行撑高。清理旧行布局及其叠加内外边距。左侧原生复选框专用于批量选择；
记录内容与“打开”为同一个原生按钮，单击任意内容或键盘 Enter 均打开既有
工作台，统一 hover／focus 反馈；选择与导航不再共用正文命中区。

Web typecheck、受影响 ESLint、diff／CURRENT 唯一性与唯一 Alembic head
`0178_merge_schedule_credentials` 核对通过。五项不同 Chromium 既有定向
回归通过，覆盖记录目录／定时分组、两种记录创建、两种启动入口；目录用例
补充复选框只选中不导航、点击名称打开、键盘进入、返回后的目录定位保持，
以及 1920／1440／1024 三个屏宽行高不超过 50px 且无横向溢出。更新受影响
夹具的生产前缀归一化，截图人工检查通过。受控 API 回归不代表真实模型
业务执行。沿用当前会话部署授权仅发布 Web，实际版本和发布验收完成后补记。
当前与下一可执行重构切片均为 NONE。


OPS-19 正式发布补记（2026-10-27）：实际部署代码为
`930b380b903c291f7eac41aa8588b678602fcb7d`，Web 正式预检与 commit-bound
最小上下文 prepare 通过。源归档 SHA-256 为
`d4b26ed79228798b535bdc89e8396ec66d5a37037faaf9a1d7ba9297186c7699`，
实际 linux/amd64 Web image ID 为
`sha256:36bba6905ced3775886c4471268c7019cb5f1f969da488651a22d81cb54f3490`，
OCI revision 一致。保留原日志与 rollback tag 后仅 recreate Web，HTTP／健康
通过；服务器 Compose／env 摘要及其他 47 个容器的 image／StartedAt 不变，
没有迁移、API／Worker／Provider 重启或 Runtime replacement。

服务器实际 Chromium 验证前缀登录、Agent 深层路由和根登录入口；公网 HTML
及入口资产与运行镜像相同，API 认证边界为 401。全新浏览器确认认证请求带
部署前缀，没有根 API 请求。实际镜像资源回归与容量收尾在完成后补记。


实际运行镜像的五项 Chromium 定向回归全部通过，覆盖单行排版与选择／打开
分离、三种屏宽、点击名称和键盘进入、目录返回定位、两种记录创建与两种
启动入口。49 项加载的 JS／CSS SHA-256 与镜像导出内容一致，实际截图人工
检查通过。以上使用受控 API，不代表真实模型业务执行，没有向用户业务会话
发送、暂停、继续或重放消息。

Web remote-release-finish 的健康、版本与容量门禁通过，无过期受管上下文
候选；精确回收一个可回收历史 image ID 的 tags，保留当前镜像、一个不同
版本回滚及所有容器引用，不清理共享 BuildKit、卷、Workspace 或数据库备份。
收尾后再次确认 Web 版本／健康、服务器配置及其他 47 个容器不变。本补记
不改变实际部署应用代码身份，本地提交未推送；当前与下一可执行切片均为 NONE。


### OPS-20 运行记录内容选择与打开入口分离 — DONE

用户明确要求点击记录内容仍只选中，只有单独点击“打开”才进入详情。本片保留
OPS-19 的紧凑单行与原生复选框，将记录内容改为带 aria-pressed 的选择按钮，
“打开”改为同级独立导航按钮；不存在嵌套按钮或正文导航。内容点击／Enter
切换选择，复选框同步；打开不改选择。样式保留常驻文字入口与独立 hover／focus。

Web typecheck、受影响 ESLint、diff 与 CURRENT 唯一性检查通过，唯一 Alembic
head 保持 `0178_merge_schedule_credentials`。既有 Chromium 目录回归通过，
覆盖内容点击与 Enter 只选择且不导航、复选框同步、独立按钮进入、定时分组、
返回定位及三种屏宽单行高度不超过 50px／无横向溢出；补充返回后选择保留
断言将在实际镜像回归中核对。受控 API 验收不代表真实模型执行业务。沿用当前
会话授权仅发布 Web，实际身份与发布结果完成后补记。当前与下一可执行切片
均为 NONE。


OPS-20 正式发布补记（2026-10-27）：实际部署代码为
`4902c56df91d6c08c711366cab4dbcb93bdb4101`。Web 正式预检与 commit-bound
最小上下文 prepare 通过，源归档 SHA-256 为
`f6f5af2678b59136af88a24fe3d9ced4f4ecf96eccbf2595f40b01170c9529cb`，
实际 linux/amd64 Web image ID 为
`sha256:b2f571e1fbd077894c0622a2087a5555b0c43a2b68e8903e0f656b8b837174e7`，
OCI revision 一致。保留日志与 rollback tag 后仅 recreate Web，HTTP／健康
通过；服务器 Compose／env 摘要与其他 47 个容器的 image／StartedAt 不变。
没有迁移、API／Worker／Provider 重启、Runtime replacement 或业务消息操作。

最终本地源码 Chromium 定向回归通过，含新增的返回后选择保留断言；内容点击
与 Enter 不导航、独立按钮进入及三屏宽排版同时通过。镜像静态导出遇到传输
阻塞，重试有界超时，公网完整资源导出遇到 HTTP 502，未将实际镜像行为回归
计为通过。实际镜像身份、线上入口 HTML／JS／CSS 摘要与公网路由核验通过；
服务器 Chromium 验证前缀登录、Agent 深层路由、根登录及 API 401 边界，全新
浏览器请求带部署前缀、根 API 请求数为零。受控源码回归不代表真实模型执行。

Web remote-release-finish 通过健康、版本与容量门禁；没有过期受管上下文，
精确回收一个可回收历史 image ID 的 tags，保留当前镜像、一个不同版本回滚
及所有容器引用，不清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后
版本／健康、服务器配置与其他容器再次通过检查。补记不改变实际部署应用
身份，本地提交未推送；当前与下一可执行切片均为 NONE。


### OPS-21 运行记录单行页头与表格独立滚动 — DONE

用户要求将标题、概要与操作按钮收为一行，类型切换放到表格上，并只允许
表格记录区滚动。页头现单行展示可裁切标题、Run 编号、容器状态、环境与
终端／暂停按钮；完整流程、环境、创建时间、流程版本和快照信息通过原生
details 信息入口展开。移除重复的两层概要块与英文眉题。类型筛选并入同一
表格顶部工具栏，与批量操作保持固定；记录表格独占剩余高度，只有行容器
滚动，主详情与页面不再滚动。保留 OPS-20 内容选择、独立“打开”及目录定位。

Web typecheck、受影响 ESLint、diff／CURRENT 唯一性及唯一 Alembic head
`0178_merge_schedule_credentials` 核对通过。三项 Chromium 定向回归通过，
覆盖既有选择／进入与返回、容器暂停／恢复，以及 40 条记录下的真实滚轮
滚动。1920／1440／1024 屏宽均验证页头不超过 44px、页面无纵向滚动和
横向溢出、记录区可滚动且标题／工具栏位置不变、筛选与空态可用；详情
信息展开和人工截图检查通过。使用受控 API，不代表真实模型执行业务。
沿用当前会话授权仅发布 Web，实际发布结果完成后补记。当前与下一可执行
重构切片均为 NONE。


OPS-21 正式发布补记（2026-10-27）：实际部署代码为
`fc77b05dcdc4f9c08e2cd1189e471c79887889c9`。Web 正式预检与 commit-bound
最小上下文 prepare 通过，源归档 SHA-256 为
`a2fa8474f0355b5a18de1a1d6af563c3a94767168891e7b5f78c81d5e7c714d1`，
实际 linux/amd64 Web image ID 为
`sha256:abf32ea3a46130ba41eb37e9d959d2ecb1df8750d18773ac66b8cc84701060cb`，
OCI revision 一致。保留日志与 rollback tag 后仅 recreate Web，HTTP／健康
通过；服务器 Compose／env 摘要与其他 47 个容器的 image／StartedAt 不变。
没有迁移、API／Worker／Provider 重启或 Runtime replacement。

本地源码的三项定向 Chromium 回归与截图检查通过，涵盖 40 条记录的独立滚轮
与三屏宽固定页头／工具栏。补充尝试将受控 API 用例直接指向公网页面，三项
均在等待“流程运行”导航入口时超时，未到达本次布局断言，不计为实际线上
行为验收。服务器实际 Chromium 验证前缀登录、Agent 深层路由、根登录与
API 401 边界通过；公网 HTML／入口 JS／CSS 与运行镜像相同，新浏览器确认
认证请求带部署前缀，根 API 请求数为零。未操作用户业务会话或真实模型。

Web remote-release-finish 通过健康、版本与容量门禁，精确回收两个超过
24 小时且无引用的受管上下文和一个可回收历史 image ID 的 tags；保留当前
镜像、一个不同版本回滚及全部容器引用，不清理共享 BuildKit、卷、Workspace
或数据库备份。收尾后版本／健康、服务器配置及其他 47 个容器再次核对通过。
本补记不改变实际部署应用身份，本地提交未推送；当前与下一可执行切片均为 NONE。


### OPS-22 统一轻量记录分页与信息浮层外部关闭 — DONE

用户反馈记录先显示连续运行、稍后补齐逐步运行，并要求滚动分页及运行信息
点击外部关闭。取证确认原目录同时请求两个列表，逐步路径还为每条记录调用
run_detail，加载快照、节点、产物等完整执行详情；两个独立 Query 分别提交
结果导致分段显示。本片新增用户隔离的统一 `/flow-runs/{id}/records` 摘要
入口，按 started_at／id 稳定倒序、scope／filter 校验的 keyset cursor 分页，
默认 30 条、上限 100 条；仅投影列表字段和 SQL JSON 子键，节点进度按页聚合，
不加载会话、Attempt、Snapshot、产物、usage 或 Runtime 投影。保持现有删除
排除与历史逐步起点显示语义，旧详情及其他宿主接口保留。

目录改为同一分页 Query，首屏明确加载态，滚动接近底部自动单飞请求下一页，
视口未填满时继续分页；筛选／父运行隔离缓存与 AbortSignal，迟到响应不混入
新筛选。失败保留现有行并提供重试，游标耗尽停止，批量全选只作用于已加载
记录。移除目录原先两个全量请求和五秒完整详情轮询；创建、导入与管理操作
同步失效新目录缓存。运行信息保留原生 details，捕获阶段外部 pointerdown
关闭且不拦截外部点击，内部点击保留；Esc 关闭并尊重已消费事件，切换范围
关闭，卸载清理监听。

Web typecheck／受影响 ESLint、后端 Ruff／新增模块严格 Pyright、diff 与
CURRENT 唯一性通过，唯一 Alembic head 保持 `0178_merge_schedule_credentials`，
没有迁移。真实独立 PostgreSQL 新增三项加既有摘要回归共四项通过，覆盖混合
小响应、同时间稳定顺序、新增记录不造成下一页重复／遗漏、游标作用域、
非法参数、删除排除和用户隔离；查询取证没有加载执行历史表。六项 Chromium
定向回归通过，涵盖 70 条混合记录分三页、首屏原子展示、延迟／单飞、失败
重试、选择保留、耗尽停读、筛选迟到隔离、独立滚动、浮层内部／外部／Esc，
以及原选择与打开、容器操作和两种创建。使用受控 API，不代表真实模型执行。
本片沿用当前会话授权发布 platform／Web，实际身份、健康、查询观测与容量
收尾完成后补记。当前与下一可执行重构切片均为 NONE。


OPS-22 正式发布补记（2026-10-27）：实际部署代码为
`d3f9ff5b669989de7328fd0c661d2f3753cfc39c`。platform／Web 正式预检与
commit-bound 最小上下文 prepare 通过，源归档 SHA-256 分别为
`a76095603f965f73a69cfa0d38d6c097d26dcb52f42f9eeb673337082e44c1d5`、
`aa201a90a96f85a7756b4aae1119c96d2d3e0c39b0aa967c30d5b69761783455`。
实际 linux/amd64 镜像 ID：platform
`sha256:8c7191d103224b78dc4f01a676734387bd673c7ac1419d35d673b9b1a11d222d`，
Web `sha256:8416c72eb7aba46346462d7776e3567a13fe0109b8a8f895abdd54a26ef0163b`，
均与本次 OCI revision 一致。保留旧服务日志和精确 rollback tags 后，正式
migration 成功，唯一 head 仍为 `0178_merge_schedule_credentials`；同步
recreate api／stream-api／worker／web，健康／readiness／HTTP 通过，服务器
Compose／env 摘要及其他 43 个容器的 image／StartedAt 不变。未重启 Provider
或替换 Runtime，四服务发布后日志错误计数为零。

实际 API 镜像在服务器上通过正常用户上下文执行 PostgreSQL 只读事务，核验
新目录服务返回 11 条混合类型记录，响应 3312 bytes；单次服务查询观测为
47.65ms，不含认证、网络、浏览器和连接建立，不作端到端耗时承诺。该页游标
已耗尽；真实生产数据不足 30 条，因此没有声称生产实跑第二页，分页及迟到
隔离由独立 PostgreSQL 和 70 条受控 Chromium 用例验证。没有修改业务数据
或向业务会话发送消息。

服务器 Chromium 验证前缀登录、Agent 深层路由、根登录和 API 401 认证边界
通过；公网 HTML／入口 JS／CSS 匹配运行镜像，新浏览器认证请求带部署前缀，
根 API 请求数为零。容量收尾及最终状态完成后补记。


platform／Web remote-release-finish 均通过健康、版本与容量门禁；精确回收
两个超过 24 小时且无引用的受管上下文及两个可回收历史 image ID 的 tags。
保留当前镜像、每仓库一个不同版本回滚及所有容器引用，不清理共享 BuildKit、
卷、Workspace 或数据库备份。Web 收尾无剩余候选；收尾后再次核对四服务
版本／健康、唯一迁移 head、服务器配置和其他 43 个容器保持。本补记不改变
实际部署应用身份，本地提交未推送；当前与下一可执行重构切片均为 NONE。


### OPS-23 定时调度以执行记录为视觉重心 — DONE

用户要求定时调度参照流程运行页优化，优先展示执行记录。本片统一为紧凑
单行页头：任务名、状态、Cron、信息入口与暂停／恢复、立即运行、删除操作。
去掉占高的四格概览、英文眉题和重复说明，完整 Cron、北京时间、下次／上次
执行及母版信息放入原生 details；内部点击保留、外部点击／Esc 关闭，切换任务
重新挂载关闭。左侧任务目录同步收紧，内容区扩展到可用宽度。

记录改为约 46px 单行，名称为主、编号／触发方式／时间／状态为辅，常驻
“查看节点”入口且保留整行打开节点状态弹窗。无计划触发时间的手动记录可
显示正式运行创建时间，并在 title 明确区分，不猜测触发时间。页头、记录
工具栏和原有十条分页固定，仅记录区滚动；任务目录独立滚动，页面不滚动。
切换任务通过 key 隔离页码和弹窗，翻页复位列表滚动，补充读取失败重试。
保持原有 API、三秒状态刷新、节点跳转和各管理动作，不修改服务端或 Runtime。

Web typecheck、受影响 ESLint、diff／CURRENT 唯一性及唯一 Alembic head
`0178_merge_schedule_credentials` 核对通过。六项 Chromium 定向回归通过，
覆盖创建母版筛选、删除确认、立即运行成功／失败反馈、节点弹窗与分页，
以及 1920／1440／1024 下页头不超过 44px、记录不超过 50px、无页面滚动和
横向溢出、真实滚轮只移动记录、分页／工具栏固定、信息浮层外部／Esc 关闭、
手动记录时间含义和切换任务时迟到旧页不污染。截图人工检查通过；使用受控
API，不代表真实模型执行。沿用当前会话授权仅发布 Web，实际发布结果完成
后补记。当前与下一可执行重构切片均为 NONE。


OPS-23 正式发布补记（2026-10-28）：实际部署代码为
`516e647f6460b2d1c0f29da93f0553e1f113d196`，Web 正式预检及 commit-bound
最小上下文 prepare 通过，源归档 SHA-256 为
`91677197d1b6acd16476f5db1c618327f104745f004566c87cebc0bfec693478`。
实际 linux/amd64 Web image ID 为
`sha256:b1a936b4c55ecbefa2039f79c17ffdfdf5e5a584cdffde80f0c464292ffe74ee`，
OCI revision 核对一致。保留旧日志和 rollback tag 后仅 recreate Web，HTTP／
健康通过；服务器 Compose／env 摘要与其他 47 个容器的 image／StartedAt 不变，
没有迁移、平台服务重启、Provider 变更或 Runtime replacement。

本地开发资源六项 Chromium 定向回归通过，实际截图人工检查通过；不将其
声称为生产认证后的功能回归。服务器 Chromium 验证前缀登录、Agent 深层
路由、根登录和 API 401 边界通过；公网 HTML／入口 JS／CSS 摘要匹配运行
镜像，新浏览器确认认证请求带部署前缀、根 API 请求为零。未对用户业务
任务执行触发／暂停／恢复／删除操作，未调用真实模型。发布收尾结果完成后补记。


Web remote-release-finish 通过健康、版本与容量门禁，无过期受管上下文；精确
回收一个可回收历史 image ID 的 tags，保留当前 Web、一个不同版本回滚及
全部容器引用，不清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后
再次核对 Web 版本／健康、服务器配置及其他 47 个容器保持。本补记不改变
实际部署应用身份，本地提交未推送；当前与下一可执行重构切片均为 NONE。


### OPS-24 流程菜单删除项左对齐 — DONE

用户指出流程编排行菜单的删除项与其他按钮不对齐。根因是删除项命中通用
`.danger` 的 `justify-content:center`，菜单只设置了 `text-align:left`，
不能改变 flex 子项居中。本片只在 `.flow-row-menu button` 明确设置
`justify-content:flex-start`，统一三项图标和文字起点，保留危险色及原操作。

Web typecheck、diff／CURRENT 唯一性与唯一 Alembic head
`0178_merge_schedule_credentials` 核对通过。既有流程列表 Chromium 用例的
临时验收副本通过，在 1440／1024 宽度直接测量三个图标及文字 x 坐标一致、
计算样式为 flex-start，并继续验证复制流程与画布布局。截图人工检查通过；
没有新增产品逻辑或永久测试。受控 API 验收不代表真实业务删除，沿用当前
会话授权仅发布 Web。实际发布结果完成后补记；当前与下一可执行切片均为 NONE。


OPS-24 正式发布补记（2026-10-28）：实际部署代码为
`423615e395b1c91ff6e468cedaeac4b11fc6ef9c`。Web 正式预检及 commit-bound
最小上下文 prepare 通过，源归档 SHA-256 为
`60b0f8d78c03ce4af086b64921ee1d4a3cd702f0bf5d98748df14fd6dbcec23c`，
实际 linux/amd64 Web image ID 为
`sha256:5cc7caf430faab1837984738fc1679d3c875041452d94e098721c510102129c0`，
OCI revision 一致。保留旧日志和 rollback tag 后仅 recreate Web，HTTP／
健康通过；服务器 Compose／env 摘要及其他 47 个容器的 image／StartedAt
不变，没有迁移、API／Worker／Provider 重启或 Runtime replacement。

本地受控 Chromium 菜单坐标检查与既有流程复制／画布用例通过；不冒称真实
业务删除或线上认证后的菜单操作。服务器 Chromium 验证前缀登录、Agent 深层
路由、根登录及 API 401 边界通过；公网 HTML／入口 JS／CSS 摘要匹配运行
镜像，新浏览器认证请求带部署前缀，根 API 请求为零。发布收尾完成后补记。


Web remote-release-finish 通过健康、版本与容量门禁，无过期受管上下文；
精确回收一个可回收历史 image ID 的 tags，保留当前 Web、一个不同版本
回滚及全部容器引用，不清理共享 BuildKit、卷、Workspace 或数据库备份。
收尾后版本／健康、服务器配置和其他 47 个容器再次核对通过。本补记不改变
实际部署应用身份，本地提交未推送；当前与下一可执行重构切片均为 NONE。


### OPS-25 能力仓库左右布局与后台分页排序 — DONE

能力仓库改为左侧六类能力导航、右侧列表，Skill 组合置于 Skill 下方独立子入口。
移除横向大分类卡和组合区占高，紧凑工具栏保留原有上传、Git／Marketplace
Plugin 导入、MCP／Context／Hook 创建、Agent Definition 上传、组合管理及批量
删除；行菜单保留编辑、下载和删除，Context／Agent Definition 名称保留查看入口。
列表展示说明、来源文件、大小、版本、上传时间、历史版本引用合计和依赖状态。
页面固定、表格独立滚动，分页按钮固定底部，每页 20 项，不使用滑动分页。

新增独立目录读取接口，SQL 先按最新已发布版本分组，再筛选、全局排序及分页；
默认上传时间倒序，支持名称、大小、版本升降序和稳定 ID 次序。组合支持名称、
分类、成员数、创建／更新时间排序；成员版本按当前页批量投影，避免逐组合
扫描整个能力仓库。旧能力／组合 API 和写入协议不变。跨页选择保持，全选仍
覆盖当前模块全部匹配项；仅显式全选、删除及组合编辑时按需读取全量版本，
删除前重新解析所选 lineage 的全部已发布版本，引用保护及内置项保护沿用原逻辑。

Web typecheck、受影响 ESLint、Ruff、目录／投影／路由 Pyright、diff 检查通过。
真实 PostgreSQL 目录与组合 13 项通过，覆盖全局排序、分页、稳定同值、完整历史
版本、转义搜索、类型过滤、组合成员排序及非法参数；补充 retired 版本后目录
8 项再验通过。扩大后端回归 62 项通过、4 项失败：三个旧 Hook JSON 夹具缺少新
表单必填 name，以及 Marketplace resolver 旧 mock 缺少响应字段；四项在改版前
`b314f4b5` 源码隔离副本均复现，不是本片新增回归，原导入路径未修改。
11 项 Chromium 回归通过，覆盖六类入口、编辑浮层、Context 文本／资料包发布和
查看、组合编辑／分页、内置保护、六类批量删除、Skill 下载、后台排序请求、跨页
选择／全模块全选、表格滚动与短屏固定分页。截图人工检查通过；浏览器使用受控
API，不代表真实模型执行。唯一 Alembic head 为 `0178_merge_schedule_credentials`，
无 CURRENT。沿用当前会话授权发布 platform 与 web，实际发布结果完成后补记。
当前与下一可执行重构切片均为 NONE。


OPS-25 正式发布补记（2026-10-28）：实际部署代码为
`42b2062793403b41bf815d73fc8fc3d4ff3bf968`。platform／web 正式预检及
commit-bound 最小上下文 prepare 通过，归档 SHA-256 分别为
`aa68eeaeb6c468d1f3e1649850c0b5d1c333359a31f411fa801d75eb6a88c2f4` 与
`f4c852b7b50a369a0d587425bec1425f09cab3dcdf8f1c99f01b0bb7ce094a68`。
实际 linux/amd64 平台／Web image ID 分别为
`sha256:5f12a975515f01075945521418d1aa82e9e0f6b354d0321cbe66f0cbd984eefb` 与
`sha256:abb2879b88343a18ccbea5b792726e801e4a9b3a8790978d809b1eeb189dbe68`，
OCI revision 均一致。保留旧服务日志与 rollback tag 后运行 migration，head 仍为
`0178_merge_schedule_credentials`；同步 recreate api、stream-api、worker、web，
四服务健康和版本核对通过，服务器 Compose／env 摘要及其他 43 个容器的 image／
StartedAt 保持。未修改 Provider、Runtime generation 或业务数据。

正式 API 经临时内存认证后只读验收：57 项 Skill 首屏 20 项，4 项 MCP、7 项
Context、其余三类空列表及 4 个 Skill 组合均正常。默认上传时间倒序；名称全局
排序的前两页与同序较大窗口一致且无交叉，合计与旧能力 API 的 lineage 数一致。
六类列表本次 HTTP 约 51–91ms、组合约 69ms；属于单次抽样，不作为性能承诺。
没有真实上传、发布、编辑、删除或模型调用。生产浏览器验收覆盖前缀／根登录、
Agent 深层路由及部署前缀请求；公开 HTML 和入口资源摘要与运行镜像一致，新增
目录接口的匿名 401 边界通过。认证后列表 UI 的功能回归使用本地受控 API，
不冒称为线上已登录浏览器验收。

platform 与 web remote-release-finish 通过；无过期受管上下文，精确回收两个
可回收旧 image ID 的 tags，保留当前镜像、每仓库一个不同版本回滚和全部容器
引用。未清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后四服务健康、
版本、数据库 head、服务器配置及其他 43 个容器再次核对通过。本补记不改变
实际部署应用身份；本地提交未推送，当前与下一可执行重构切片均为 NONE。


### OPS-26 Case 路径优先的场景空间 — DONE

按产品要求将场景空间改为紧凑左列表与完整右路径：页头只保留名称、状态、阶段
计数与场景信息／Agent 配置／控制记录／启动 Agent／删除入口。基础信息与
会话配置改为按需弹窗，外部点击／Esc 可关闭，键盘焦点限制在当前面板。移除
右侧常驻长表单和重复说明；路径占据主体，路径区域独立滚动、页头固定，场景
列表独立搜索与滚动。保持资料上传、链接、预览、改名、移除、能力和认证选择、
路径添加／拖拽／键盘排序／移除及删除保护。列表更新原位替换，读取／保存不
打乱场景顺序；新建后才显式选择新场景，迟到更新不改变用户当前选择。

用户明确确认名称、工作区创建后固定，说明、目标、资料仍可补充。浏览器只读／
禁用及 API 的 CASE_IDENTITY_FROZEN 双边约束，保留 row_version 乐观锁、文件
引用保护和用户隔离。创建过程因导入文件提前产生 Case 时也冻结名称／工作区，
失败重试继续复用该 Case。修改上下文仍更新正式 case.toml，未改动旧执行记录。

路径卡片展示模式、阶段状态、当前节点、进度、模板和独立执行记录入口；纠正
DRAFT／CANCELLED／MISSING／等待门禁状态误报运行中。手动启动作为辅助动作
保留，首步复制成功而启动失败时重新读取副本，重试沿用已有草稿，不重复复制。
控制记录按正式 control_plans／decision_proposals／tasks 展示动作、状态、原因、
错误和执行记录。只轮询当前有会话或执行副本的非终态 Case，低版本响应不得
回退较新保存；不轮询所有 Case。Agent 首次启动前前后端检查非空且完整的阶段
模板路径，浏览器同次失败重试复用提交键；已有控制会话仍直接打开。新会话
统一绑定专属 Case 工作目录，修复选择已有目录时与控制 Binding 授权目录不一致；
原工作区选择元数据保持，已有会话不迁移。启动任务明确按路径通过平台受控动作
协调独立执行副本，沿用 OpenHands 原生会话、既有白名单与审计，不新增文本
控制协议或执行器，也不将提示词或 UI 状态当作真实动作成功。

Web typecheck、受影响 ESLint、Ruff、diff 检查通过；Case 服务 Pyright 与改动前
基线同为 40 项既有诊断，签名比较无新增，本片不改写无关类型推断。15 项 Case
配置测试通过，覆盖不可变身份、上下文更新、版本冲突、用户隔离、资料路径与
符号链接边界、路径顺序、完整路径启动门禁、专属目录和原会话复用；Runtime
bootstrap 使用受控替身，未运行真实模型。14 项 Chromium 定向回归通过，覆盖
原有完整配置／资料／路径功能、四种尺寸、认证失败重试、删除拒绝、长路径滚动、
只读身份、控制记录、启动门禁／提交键及手动阶段重试；最终面板键盘／状态
调整后 3 项新增用例再验通过。截图人工检查通过。唯一 Alembic head 保持
0178_merge_schedule_credentials，无迁移、无 CURRENT。沿用当前会话授权发布
platform 与 web，实际发布完成后补记；当前与下一可执行重构切片均为 NONE。


OPS-26 正式发布补记（2026-10-28）：实际部署代码为
`3f92634af7e4c8cbe285dcc1cf8225504d660044`。platform／web 正式预检与
commit-bound 最小上下文 prepare 通过；归档 SHA-256 分别为
`a85d765f223d8b2d9638e38bdb820c82a940895b84ba67400f46b00e85912cde` 和
`3712e02147fa949bd05a6752a1e1b763fa133e07d3364eb16c48f408b964a402`。
实际 linux/amd64 平台／Web image ID 分别为
`sha256:0fe5884f41f84835db1473954a7651a870fdf2497fa5b31e9eff994457db08c0` 和
`sha256:1edc37e9e1196238ae6fd096c604d7580117f98a21db8c9b9d143a8d141263a4`，
OCI revision 一致。保留旧日志与回滚镜像后执行 migration，数据库 head 仍为
0178_merge_schedule_credentials；同步 recreate api、stream-api、worker、web，
四服务健康与版本核对通过。服务器 Compose／env 摘要及其他 43 个容器的 image／
StartedAt 保持，未重启 Provider 或 replacement Runtime。

发布前后在只读数据库事务中核对 Case、阶段、控制计划、决策、观察任务及关联
运行的记录摘要完全一致。正式认证后 GET 场景列表与详情通过，现有一个空路径、
无控制会话的 Case 保留；未发送业务写请求、启动场景或调用真实模型。公网 HTML、
入口 JS／CSS 与运行镜像摘要一致，Case 路由和新 CasesPage JS／CSS 可达，模块
包含新场景信息／控制记录／Agent 启动入口。生产 Chromium 验证前缀／根登录、
深层路由、匿名 401 与全新浏览器前缀请求通过。复杂路径、资料编辑和 Agent
失败重试由本地受控 API 回归验证，不冒称为生产真实 Agent 全流程执行验收。

platform 与 web remote-release-finish 通过，无过期受管上下文，精确回收两个
可回收历史 image ID 的 tags，保留当前镜像、每仓库一个不同版本回滚及全部
实际引用；未清理共享 BuildKit、卷、Workspace 或数据库备份。实际部署身份
不因本补记改变；本地提交未推送，当前与下一可执行重构切片均为 NONE。


### OPS-27 流程运行记录详情紧凑布局 — DONE

记录详情合并重复标题与工具栏，单行展示返回、记录名称、模式和状态；起点、
Git 作者、创建时间改为紧凑信息行。流程图说明收进提示，保留流程／产物流转
切换和完整定义 Hash 提示；节点移除重复选中标签和标准端口说明。配置区加宽，
输入／提示词、Agent、门禁及执行记录同时挂载展开，原页签作为区内定位入口；
输入、Agent 模块和开始／结束门禁采用列布局，统一保存配置名称。页面固定，
详情区独立滚动；画布尺寸变化时重新 fitView，不改写节点坐标或运行配置。

执行详情优先显示状态、节点会话入口及人工操作，随后展示本轮冻结模型、推理
程度、启动方式、提示词、输入与上下文。冻结配置只读当前 Attempt 事实，完整
提示词保留全文弹窗，能力以紧凑网格全部展示，完整名称／类型／digest 可查看。
移除普通完成态重复进度与长说明，异常、取消恢复、门禁和危险确认仍保留；
输出与历史审计保持原分页及按需读取。未修改保存载荷、乐观锁或执行协议。

Web typecheck、受影响 ESLint、git diff --check 通过。5 项 Chromium 定向回归
通过，覆盖连续／逐步草稿编辑保存、运行中人工输入与取消确认、已完成记录
自身冻结配置及输出、36 项能力和提示词／Context 全文、门禁／审计读取、
1440×900／1440×650／1024×768 布局与缩放后画布适配。截图人工检查通过。
回归使用受控 API，不代表真实模型执行。旧 feedback spec 的 3 项用例因旧目录
导航选择器在进入详情前失败；本片新增用例经当前正式目录／显式打开入口验收，
不冒称旧套件通过。无后端或迁移变更，唯一 Alembic head 保持
0178_merge_schedule_credentials，无 CURRENT。沿用当前会话授权仅发布 Web，
发布结果完成后补记；当前与下一可执行重构切片均为 NONE。


OPS-27 正式发布补记（2026-10-28）：实际部署代码为
`0329a6c92593f834c21bf5ee047d8613a5f6c75e`。Web 正式预检及 commit-bound
最小上下文 prepare 通过，归档 SHA-256 为
`dabfacf0bdf7571f65838554321174289c52c1779496dfe0632c9e80e476a7bd`，
实际 linux/amd64 Web image ID 为
`sha256:8eda768a8e0359bfabaa8e5b82aa2506133bdf11c2e3274f8b1f74220aa0b619`，
OCI revision 一致。保留原日志与回滚镜像后仅 recreate Web，健康及版本通过；
服务器 Compose／env 摘要与其他 47 个容器的 image／StartedAt 保持。未执行
迁移、业务写入或模型调用，未重启平台／Provider 或 replacement Runtime。

公网 HTML、入口及 WorkbenchPage JS／CSS 摘要与运行镜像一致，记录详情新控件
存在；Chromium 验证前缀／根登录、Agent 与 FlowRun 深层路由及匿名 401 边界
通过，全新浏览器认证 API 使用部署前缀，根 API 请求为零。认证后详情交互由
本地受控 API 回归验证，不冒称生产真实模型或已登录完整操作验收。

Web remote-release-finish 通过健康、版本和容量门禁，无过期受管上下文，精确
回收一个历史 image ID 的 tags，保留当前镜像、一个不同版本回滚和全部实际
容器引用；未清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后健康、
版本、服务器配置及其他 47 个容器再次核对通过。本补记不改变实际部署应用
身份，本地提交未推送；当前与下一可执行重构切片均为 NONE。


### OPS-28 按运行记录隔离临时标签与深层链接 — DONE

复用每条连续／逐步记录既有完整 ID，不新增数据库标识或迁移。记录详情采用
`/flow-runs/<parent>/records/<automatic|stepwise>/<record>` 地址，标签身份由
父 FlowRun、模式及完整记录 ID 共同组成，文字显示 `Run #<run_no>_<ID 前八位>`，
悬浮提示保留完整相对路径。同记录重复打开复用标签，同父不同记录各自保留；
短 ID 只作显示，不参与记录身份或授权。URL 优先于陈旧 history selection，
刷新与新浏览器标签直接读取对应受权记录，不依赖原页面内存。

按记录 key 重新挂载工作台，避免同父记录间沿用另一条的本地模式／配置选择。
目录进入在布局阶段建立完整地址，避免子页面消费一次性提示后只留下父 URL。
兼容旧父级地址及已有 sessionStorage 标签，能从原导航状态恢复的记录转换为
新地址；存储仍只保存受限导航元数据，保持用户隔离、去重、损坏／禁用兜底。
节点会话沿用来源记录的标签身份，浏览器 Back 及显式返回来源均回到准确记录；
显式返回直接使用记录 URL，保留正式 NodeRun／Attempt 选择与原投影刷新。

Web typecheck、受影响 ESLint、git diff --check 通过。11 项 Chromium 定向回归
通过，覆盖原有 5 项详情功能、同父多记录目录进入／切换／关闭／刷新／前进
后退、无 history 的复制链接、相同记录 ID 不同模式隔离、旧标签迁移、URL
覆盖陈旧 history、节点会话归属及存储损坏／不可用。最终导航简化后 3 项记录
用例再次通过，补齐节点工作区 fixture 后节点会话 Back 与显式返回来源再验
通过；截图人工检查通过。使用受控 API，无真实模型或业务写入。Alembic 唯一
head 保持 0178_merge_schedule_credentials，无 CURRENT、无后端改动。沿用当前
会话授权仅发布 Web，正式结果后补；当前与下一可执行重构切片均为 NONE。


OPS-28 正式发布补记（2026-10-28）：实际部署代码为
`2329f7ce4846e6f3079751e1ca4dd673971b9c72`。Web 正式预检与 commit-bound
最小上下文 prepare 通过，源归档 SHA-256 为
`9c0419a047fc7a26cfe0b10784aeef11b69d436cd57d7b1041270c40fb89f690`，
实际 linux/amd64 Web image ID 为
`sha256:639cac0b9d03ef5074e37496d8c3923a7ab93297969cb71a15bbaa6f7b30366c`，
OCI revision 一致。保留旧日志及回滚镜像后只 recreate Web，健康、版本与
配置摘要通过，其他 47 个容器的 image／StartedAt 保持。没有数据库迁移、
业务写入、模型调用、平台／Provider 重启或 Runtime replacement。

公网 HTML、入口 JS／CSS 和 WorkbenchPage 模块摘要与运行镜像一致；新增
运行记录深层地址、Agent 路由、前缀／根登录经 Chromium 验证通过，匿名 API
401 边界和全新浏览器的部署前缀请求通过，根 API 请求为零。记录切换、刷新、
旧标签恢复及节点会话返回使用本地受控 API 验收，不冒称生产已登录完整操作。
Web remote-release-finish 通过健康、版本与容量门禁，无过期受管上下文；精确
回收一个历史 image ID 的 tags，保留当前镜像、一个不同版本回滚及全部容器
引用。未清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后健康、版本、
配置及其他 47 个容器再次核对通过。本补记不改变部署应用身份，本地提交未
推送；当前与下一可执行重构切片均为 NONE。


### OPS-29 流程列表操作菜单外部点击收起 — DONE

流程编排列表的行操作菜单使用当前打开行的 DOM 引用限定内部区域；仅在打开时
监听 document 捕获阶段 pointerdown，点击预览画布、搜索框或其他外部区域即
收起，不阻断原点击操作。菜单本体与触发按钮保持内部点击，按钮仍可再次切换；
另一行操作按钮正常切换菜单，复用既有 Esc 关闭栈。卸载或关闭时移除监听。
进入编排、复制、删除及其确认逻辑保持，无 CSS／API／迁移变更。

Web typecheck、受影响 ESLint 和 git diff --check 通过。2 项既有 Chromium
流程库回归通过，覆盖草稿创建、列表滚动／布局、复制与进入编排；一次性受控
浏览器检查通过画布／搜索框外点、按钮开合、Esc、跨行切换及菜单内进入编排。
未新增永久测试，临时脚本位于忽略目录；未进行生产业务删除或模型调用。
无 CURRENT，沿用当前会话授权仅发布 Web，正式结果后补；当前与下一可执行
重构切片均为 NONE。


OPS-29 正式发布补记（2026-10-28）：实际部署代码为
`aed2da17c785f184306ebe5ebbb99efd5b8cdb44`。Web 正式预检和 commit-bound
最小上下文 prepare 通过，归档 SHA-256 为
`bc9106f03c1bf0c1ffa1fd6bc8842cb972ecb4201cf4bbeb68a713fd7622559c`，
linux/amd64 Web image ID 为
`sha256:40ddcab581bdcbf6e037b5b23aa3b110cdb4b753ef71ee66d6f511b15a131df3`，
OCI revision 一致。保留原日志及回滚镜像后仅 recreate Web，健康／版本通过；
服务器配置摘要及其他 47 个容器的 image／StartedAt 保持。没有迁移、生产
业务写入、模型调用、平台／Provider 重启或 Runtime replacement。

公网 HTML、入口资源及 FlowsPage 模块摘要与运行镜像一致，流程操作控件存在；
Chromium 验证前缀／根登录、Agent／记录深层路由及匿名 401 边界通过，全新
浏览器认证请求带部署前缀，根 API 请求为零。菜单交互采用本地受控 API 验收，
不冒称生产已登录或真实删除验收。remote-release-finish 通过，无过期受管
上下文，精确回收一个历史 image ID 的 tags，保留当前、一个不同版本回滚及
全部容器引用，未清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后
健康、版本、配置及其他 47 个容器再验通过。本补记不改变部署身份，本地提交
未推送；当前与下一可执行重构切片均为 NONE。


### OPS-30 运行记录工具栏全量搜索 — DONE

在记录类型／选择与管理按钮之间加入名称或记录 ID 搜索，250ms 防抖，支持一键
清空和无结果提示。查询词与父 FlowRun／类型共同隔离 Query cache 及分页链，
沿用 AbortSignal 取消旧请求；关键词变更重置表格滚动和选择，避免对旧结果批量
操作。返回同一目录保留当前搜索，切换父运行或流程时清空。宽屏占用工具栏
中部空间，窄屏搜索框独占第二行；仍只滚动记录区，不增加整页滚动。

目录接口新增可选 q，SQL 在稳定时间／ID 排序及 keyset 分页前完成名称／ID
不区分大小写的包含搜索；转义 LIKE 特殊字符，保留用户隔离、父运行范围和
待删除记录排除。搜索游标绑定标准化关键词，不可跨搜索或类型复用；空搜索
继续接受既有四字段游标。游标用 UTF-8 JSON 保持长 Unicode 关键词也在长度
上限内。仍只投影目录字段，不读取执行详情、Runtime 或完整记录集，无迁移。

Web typecheck、受影响 ESLint、Ruff、目录与路由 Pyright、git diff --check
通过。5 项真实 PostgreSQL 测试通过，覆盖原目录语义、跨页全量搜索、名称／ID、
大小写、空白、类型、搜索游标范围、长 Unicode、特殊字符字面量、无结果及用户／
删除隔离。2 项 Chromium 定向回归通过，覆盖原固定页头／表格滚动和新搜索、
防抖后迟到请求、分页参数、清空、选择清除、目录恢复、父运行切换及两种尺寸。
截图人工检查通过；浏览器使用受控 API。Alembic 唯一 head 保持
0178_merge_schedule_credentials，无 CURRENT。沿用当前会话授权发布 platform
与 web，正式结果后补；当前与下一可执行重构切片均为 NONE。


OPS-30 正式发布补记（2026-10-28）：实际部署代码为
`e0eb61d766ab4f7e30ecb333b0dde07d7fe8acfa`。platform／web 正式预检与
commit-bound 最小上下文 prepare 通过，归档 SHA-256 分别为
`993292a6dce2f8d34513ee24504b9a739ffef5f1db59dbcc52e04ed037372690` 和
`c6f02d3b404084b0b6babe2eb83e95fc504c0faac7ae8a12f447d644394d2eed`。
实际 linux/amd64 平台／Web image ID 分别为
`sha256:f464ec7fa37f16cb5125ff08daa9caad9b3f3418b40a093ee56dce45439a6f4d` 和
`sha256:1345735caee37830331e21c5d98e21f6386a24e95780f0714ddd8e31eb4f94ca`，
OCI revision 均一致。保留旧日志与回滚镜像后执行 migration，head 保持
0178_merge_schedule_credentials；同步 recreate api、stream-api、worker、web，
四服务健康与版本通过。服务器配置摘要及其他 43 个容器的 image／StartedAt
保持，没有 Provider 重启、Runtime replacement 或业务数据变更。

正式认证后对 3 个现有父运行目录执行只读 GET 验收，名称／完整 ID 的大小写
搜索、无结果、类型筛选、搜索分页和游标范围拒绝通过；未创建、编辑或删除
业务记录，未调用模型。公网 HTML、入口资源及 RunsPage 模块摘要与运行镜像
一致，搜索控件存在。Chromium 验证前缀／根登录、Agent／记录深层路由、匿名
401 及全新浏览器前缀请求通过，根 API 请求为零。认证后复杂 UI 交互仍由本地
受控 API 验收，不冒称线上已登录完整交互。

platform 与 web remote-release-finish 通过，无过期受管上下文；精确回收两个
历史 image ID 的 tags，保留当前镜像、每仓库一个不同版本回滚及全部容器引用。
未清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后四服务健康、版本、
数据库 head、配置与其他 43 个容器再次核对通过。本补记不改变实际部署身份，
本地提交未推送；当前与下一可执行重构切片均为 NONE。


### OPS-31 Skill 组合编辑器列表优先 — DONE

新建／编辑 Skill 组合去掉英文眉题、长说明提示、分类输入及大段说明框；保留
紧凑标题与关闭，名称和简短说明单行并列，其下直接是 Skill 列表。扩大弹窗
可用宽度，收紧字段、工具栏和底部留白，列表填满剩余高度并独立滚动。Skill
名称／说明截断显示，title 保留完整内容；选择数量、搜索、版本和保存保持。
新建分类为空，编辑保存保留已有分类；说明沿用原长度上限，不截断历史数据。
最新版本映射、选中项与 row_version 写协议不变，无 API／数据库变更。

Web typecheck、受影响 ESLint、git diff --check 通过。2 项既有 Chromium 组合
回归通过；加强原布局用例后，1440×900／1280×640／1024×768 三尺寸验证名称
说明同行、列表占比大于 65%、弹窗无整体滚动、保存入口可见与无横向溢出通过，
截图人工检查通过。一次性受控浏览器检查创建／编辑载荷、历史分类保留、旧
成员映射最新版本、搜索不丢选择及完整说明提示通过，无生产业务写入或模型
调用。无 CURRENT，沿用当前会话授权仅发布 Web；正式结果后补，当前与下一
可执行重构切片均为 NONE。


OPS-31 正式发布补记（2026-10-28）：实际部署代码为
`1205dba9d4e9a530f6a4915042b1928b050f02a3`。Web 正式预检与 commit-bound
最小上下文 prepare 通过，归档 SHA-256 为
`65c896d19503f42d13ff26fbb0ad85e9de5ab7eed3a229b4ef3580f2d53f9373`，
实际 linux/amd64 Web image ID 为
`sha256:f7a6464162e31a3766b7fa30a66d15cec5c5b8c0efc6703fe2ddcec85f579d7b`，
OCI revision 一致。保留旧日志与回滚镜像后仅 recreate Web，健康及版本通过；
服务器配置摘要和其他 47 个容器的 image／StartedAt 保持，无迁移、平台／
Provider 重启、Runtime replacement、生产业务写入或模型调用。

公网 HTML、入口资源及组合编辑器模块摘要匹配运行镜像，新简短说明与 Skill
列表控件存在；Chromium 验证前缀／根登录、Agent／记录深层路由、匿名 401 和
全新浏览器前缀请求通过，根 API 请求为零。组合保存及复杂交互使用本地受控
API 验证，不冒称线上已登录业务操作。remote-release-finish 通过，无过期受管
上下文；精确回收一个历史 image ID 的 tags，保留当前、一个不同版本回滚和
全部容器引用，未清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后
健康、版本、配置和其他 47 个容器再验通过。补记不改变部署应用身份，本地
提交未推送；当前与下一可执行重构切片均为 NONE。


### OPS-32 Agent 定时详情紧凑布局与会话滚动分页 — DONE

Agent 定时详情移除英文眉题和重复说明，标题、状态、会话模式及暂停／恢复、
立即运行、编辑、删除按钮保持同行；Cron、工作区和上下次运行压成紧凑信息行，
提示词单行省略并保留可关闭全文弹窗。详情取消固定最大宽度，运行会话列表填满
主体，显示触发方式和最近运行；标题／列表表头固定，仅列表局部滚动，左任务
选择与箭头展开仍独立，左侧默认三个运行会话及会话配置入口保持。

新增独立 run-conversations 只读目录，在 SQL 按 binding 合并触发记录，并优先
投影已 STARTED 的可读会话，避免新待投递／失败覆盖旧会话。按各 binding 最近
触发时间和完整 ID 稳定排序，返回全量唯一会话数和范围绑定游标，每页默认20，
浏览器在列表底部自动加载；页面范围之外的旧会话可继续读取。bindings 按页批量
投影，无 Runtime／事件历史读取或逐行查询。显示的最近运行和触发类型均来自
最近触发，代表会话读取身份仍来自可读 occurrence。旧 occurrences API 和调度
写入协议不变，无迁移。查询缓存按工作区／任务隔离，AbortSignal 取消迟到读取，
分页失败保留已有行并可重试，只有当前详情发起新分页接口读取。

Web typecheck、受影响 ESLint、Ruff、git diff --check 通过，新分页模块 Pyright
零诊断。触及的原 schedules／workspace router 共14项既有 Pyright 诊断，与 HEAD
隔离文件消息／规则签名完全一致，无新增。15项真实 PostgreSQL 调度测试通过；
补齐最近触发类型后3项新历史用例再验通过，覆盖47条会话跨页及同时间顺序、新增
头记录不挤动分页、持续会话45次重复触发只保留一条可读记录、批量绑定读取、
空列表、游标范围及用户隔离。6项 Chromium 回归通过，覆盖删除保留会话、任务
选择／展开独立、会话返回、轮询不覆盖收起、首20项滚动至40项、长提示词全文、
初始／分页失败重试和迟到分页不污染另一任务。三尺寸截图人工检查通过，含
1440×1000／1440×600／1024×700，页面及详情主区域无溢出。受控 API 与测试库
不代表生产模型执行。Alembic head保持0178_merge_schedule_credentials，无CURRENT。
沿用会话授权发布platform／web，正式结果后补；当前与下一可执行切片均为NONE。


OPS-32 正式发布补记（2026-10-28）：实际部署代码为
`6ab404d593ff715dcf234e5aefc55321ea2092ee`。platform／web 正式预检与
commit-bound 最小上下文 prepare 通过，归档 SHA-256 分别为
`212b5275baddec2508e7ce223ce0e5c3fcd986efaca2805d117485daf4553356` 和
`cde921beca99a00a9330a47b4a5cff1b4af5cf98b09fc20ba98bae4137ae1750`。
实际 linux/amd64 平台／Web image ID 分别为
`sha256:d9383cd7d52a85da56ea24ecd4e7c8d1e380bb462df53d04ad0c85c407ccd0c7` 和
`sha256:a74ed1c0994aee86193d619066f78cd1e568a91dd8596e88a222986b6449e76d`，
OCI revision 一致。保留旧日志和回滚镜像后执行 migration，数据库 head 保持
0178_merge_schedule_credentials；同步 recreate api、stream-api、worker、web，
四服务健康和版本通过。服务器配置摘要及其他43个容器 image／StartedAt 保持，
无 Provider 重启、Runtime replacement 或业务数据变更。

正式认证后对4个现有 Agent 定时任务执行只读历史目录 GET 验收，会话唯一数、
最近触发时间／类型及分页响应结构通过，旧 occurrences 中可见会话数未丢失。
未触发、编辑或删除任务，未调用模型。公网 HTML、入口资源及调度模块 JS／CSS
摘要匹配运行镜像；Chromium 验证定时页面、记录深层路由、前缀／根登录、匿名
401及全新浏览器前缀请求通过，根 API 请求为零。复杂滚动／错误重试由本地
受控 API 验证，不冒称生产已登录完整交互或真实模型执行。

platform 与 web remote-release-finish 通过，无过期受管上下文；精确回收两个
历史 image ID 的 tags，保留当前镜像、每仓库一个不同版本回滚与全部容器引用。
未清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后四服务健康、版本、
数据库 head、配置及其他43个容器再次核对通过。本补记不改变部署应用身份，
本地提交未推送；当前与下一可执行重构切片均为 NONE。


### OPS-33 场景路径与配置进一步紧凑化 — DONE

移除添加流程说明条、Case 路径标题和拖拽排序提示，阶段计数保留在主工具栏，
当前阶段合并到同一行。流程卡片压缩边距、字号和间隔，空路径／追加入口统一为
46px 单行按钮；添加、模板选择、拖拽／键盘排序、执行记录及重试保持。
场景信息和 Agent 配置弹窗随内容收缩，名称／工作区、说明／目标各同行，
资料列表局部滚动；Agent 配置移除重复标题，保存置底，模型和能力选择保持。

名称、工作区、说明、目标创建后固定，前端只读并在资料写入时保留服务端原值，
服务端使用 CASE_IDENTITY_FROZEN 拒绝修改。创建表单不提供资料添加或上传，
创建成功后仍可添加、上传、预览、改名、移除资料；上传失败重试不重复建场景。
控制记录改名为 Agent 操作记录，保留正式操作、观察、决策的状态／原因／错误
与执行记录链接，不改变 Agent 执行协议。AGENTS 同步最新基础信息锁定要求。

Web typecheck、受影响 ESLint、Ruff、git diff --check 通过。17项 Case 配置测试
通过，覆盖四字段不可变、资料编辑、乐观锁、上传边界及迁移兼容。14项 Chromium
Case 回归通过，覆盖创建、资料导入失败重试／取消、预览／改名、排序、配置、
认证、删除保护、启动及手动执行重试，四尺寸1440×900／1440×700／1024×768／
1280×620页面无整体溢出，长资料列表局部滚动；另两尺寸验证短 Agent 弹窗和
下拉菜单。截图人工检查通过。浏览器使用受控 API，不代表生产模型执行。
无新增迁移，Alembic唯一head保持0178_merge_schedule_credentials，无CURRENT。
沿用当前会话直接部署授权发布platform／web，正式结果后补；当前及下一可执行
重构切片均为NONE。


OPS-33 正式发布补记（2026-10-28）：实际部署代码为
`8e6c1a6e2a858bf37e3f22aab22e0e217b18220c`。platform／web 正式预检与
commit-bound 最小上下文 prepare 通过，归档 SHA-256 分别为
`08abebbe60d9fbb6b9383e98855b40fef42614490941eeb0cfb694a28b24ca82` 和
`d19897162c5210224749336b917d3f43e763f28bc9e5968ad58cb7c5458670c0`。
实际 linux/amd64 平台／Web image ID 分别为
`sha256:863446fd495c1bea2c2074083e5808b96b0be2fb4f844713040cb7675a3d65f1` 和
`sha256:70dc45ff97165f571276b34a102bc7ed6cb169f13ea268fe730bb9e8c7ae95a5`，
OCI revision 均一致。保留原日志和回滚镜像后执行正式 migration，数据库 head
保持0178_merge_schedule_credentials；同步 recreate api、stream-api、worker、web，
四服务健康与版本通过，服务器配置摘要及其他43个容器 image／StartedAt保持。
没有 Provider 重启、Runtime replacement 或业务写入。

发布前后以只读数据库快照及正式认证 GET 核对现有 Case 控制面元数据，全部
保持一致。公网 HTML、入口资源及 Case 模块 JS／CSS 摘要匹配运行镜像，新
紧凑面板及 Agent 操作记录控件存在；Chromium 验证场景深层路由、记录深层
路由、前缀／根登录及匿名401边界通过，全新浏览器认证 API 使用部署前缀，
根API请求为零。基础信息锁定与复杂交互由本地服务测试及受控浏览器API验收，
未通过线上业务写入验证，也未调用模型。

platform与web remote-release-finish通过，无过期受管上下文；精确回收两个
历史image ID的tags，保留当前镜像、每仓库一个不同版本回滚及全部容器引用。
未清理共享BuildKit、卷、Workspace或数据库备份。收尾后健康、版本、数据库
head、配置和其他43个容器再次核对通过。本补记不改变部署应用身份，本地
提交未推送；当前及下一可执行重构切片均为NONE。


### OPS-34 运行详情次要配置收纳与目录完整记录 ID — DONE

节点运行概览将执行配置、节点输入、上下文与能力收成三行摘要，仅保留模型／
思考程度、输入配置数量、应用上下文和能力数量。详细冻结启动方式、备用模型、
提示词全文、输入字段／产物链接及完整能力列表移到二级弹窗；Context 原文在
同一弹窗内切换查看并可返回列表，不再叠加第三层。弹窗正文局部滚动，支持
外点、Esc、显式关闭、Tab／Shift+Tab焦点循环和关闭后焦点恢复。

连续／逐步草稿的输入摘要直接打开既有二级输入表单，去掉展开输入卡片及重复
按钮；启动提示词收成单行。资料上传、URL绑定、保存载荷／乐观锁、门禁、输出、
审计及运行控制语义保持。运行记录目录在名称旁显示完整记录ID，长名称省略、
窄屏允许身份区换行，全部／连续／逐步及定时分组共用同一行渲染；原服务端
名称／ID搜索、滚动分页、选择与显式打开行为不变。

Web typecheck、受影响ESLint及git diff --check通过。9项记录详情Chromium回归
通过，覆盖三尺寸概览无滚动、二级配置／输入／36项能力、全文与弹窗交互、
连续／逐步输入文件和URL保存、人工输入／取消、历史快照／输出、独立记录标签
与路由恢复。3项目录回归通过，覆盖固定工具栏、局部滚动、分页失败重试、
搜索全量分页及ID核对；补充完整UUID双尺寸断言后独立标签用例再验通过。
截图人工检查通过。浏览器使用受控API，未写生产业务数据或调用模型。
无后端／迁移改动，Alembic唯一head仍为0178_merge_schedule_credentials，无CURRENT。
沿用当前会话授权仅发布Web，正式结果后补；当前与下一可执行重构切片均为NONE。


OPS-34 正式发布补记（2026-10-28）：实际部署代码为
`12932c0c6a5ef00e30bf3615c43400ec04fd68aa`。Web正式预检与commit-bound
最小上下文prepare通过，源归档SHA-256为
`a7c777879f44491bce000b37f0f0725d6ebc50f3b0b54db0c8a96d912b2f6661`，
实际linux/amd64 Web image ID为
`sha256:da5620bd567c7de5e58ca3a7f27793078e2c00412f04c2ba1c745e284c5219b8`，
OCI revision一致。保留原日志及回滚镜像后仅recreate Web，健康与版本通过；
服务器配置摘要及其他47个容器的image／StartedAt保持。没有迁移、平台／Provider
重启、Runtime replacement、生产业务写入或模型调用。

公网HTML、入口资源及WorkbenchPage／RunsPage模块JS／CSS摘要匹配运行镜像，
二级弹窗和完整记录ID控件存在；Chromium验证Agent／运行记录深层路由、前缀／
根登录及匿名401边界通过，全新浏览器认证API使用部署前缀，根API请求为零。
详情交互和输入保存使用本地受控API回归，不冒称生产已登录完整业务操作。

Web remote-release-finish通过，无过期受管上下文，精确回收一个历史image ID
的tags，保留当前镜像、一个不同版本回滚和全部容器引用；未清理共享BuildKit、
卷、Workspace或数据库备份。收尾后健康、版本、配置和其他47个容器再验通过。
本补记不改变实际部署身份，本地提交未推送；当前及下一可执行重构切片均为NONE。


### OPS-35 场景启动前置校验、路径全宽与次要操作审计 — DONE

核对Case控制会话bootstrap、阶段模板复制／受控计划、逐步前驱接受推进、
FlowRun完成／取消回写和Case观察任务投影。操作记录同时包含平台自动推进、
手动动作与会话请求，不能一概标为Agent操作；将顶部入口移入场景信息底部，
仅有记录时显示“操作记录”及数量，保留全部正式状态、原因、错误及执行链接。
会话消息继续由OpenHands会话展示。当前创建协调会话只发送初始上下文与任务；
受控API、阶段状态回写已存在，但本片未实现或验证默认Agent工具调用、后台任务
回访与跨阶段决策的完整自动闭环，不能把会话创建成功写作整条路径自动执行成功。

路径或已保存Agent模型配置缺失时前端直接禁用启动，悬浮提示缺失项，不再允许
点击后出现红色说明条；终态阻止新建，已有Binding保持直接打开。后端新增启动
前模板存在性／模式／配置就绪校验，要求已保存配置并拒绝陈旧请求，复用保存
配置的正式校验重新确认供应商、模型、推理程度、能力和认证可用性，全部通过
后才写Case文件和bootstrap原生会话；无新执行器或Runtime协议。AGENTS同步约束。

路径卡片和添加入口铺满主体可用宽度，取消960px上限；添加表单去掉重复标题、
步骤编号与独立按钮行，FlowRun／方式／记录与取消／添加同行，记录选项可见
完整ID。选择依赖、运行状态轮询、过期记录拒绝、拖拽／键盘排序仍保留，Esc可
收起添加表单，空状态无额外占位高度，仅路径区局部滚动。

Web typecheck、受影响ESLint、Ruff、git diff --check通过。Case service原40项
Pyright既有诊断与HEAD隔离副本消息／规则签名完全一致，无新增。28项SQLite
Case配置测试通过，覆盖两种模板模式、空／缺失／未就绪模板、未保存／陈旧
配置、模型／能力／推理程度不可用均不触及会话、文件或Runtime，以及原资料、
乐观锁和用户隔离行为。14项Chromium Case回归通过，包括启动禁用／保存后启用、
失败重试幂等、次要审计入口、双尺寸全宽路径及同行选择器、资料管理／排序／
手动阶段重试；四尺寸页面无整体滚动，截图人工检查通过。浏览器使用受控API，
未调用模型或在生产创建会话。无新增迁移，唯一Alembic head仍为
0178_merge_schedule_credentials，无CURRENT。沿用当前会话授权发布platform／web，
正式结果后补；当前与下一可执行重构切片均为NONE。


OPS-35 正式发布补记（2026-10-28）：实际部署代码为
`f71c22632c7fc56797ef33108e9a9346be0c9097`。platform／web正式预检及
commit-bound最小上下文prepare通过，归档SHA-256分别为
`7616586d7a191445bfbf24b51da46c4df48e89b9175130d02f94e7b47995806d`和
`3daa4354c5a5823a0d758b44a653cb860092ddb2b2fdf8f39cd92e8e131470ca`。
实际linux/amd64平台／Web image ID分别为
`sha256:6d5e06d6d0f1688f82885a044c1b64ec7f59af0b51e6bca5cc90e0ed82d6a9ae`和
`sha256:e31beb9916bbdd02904f968b00d51f4215e5309a0266356ee8fde2591ef4fb94`，
OCI revision一致。

构建期间一个非Compose的受管Runtime出现StartedAt变化，首次activate在任何
镜像切换／迁移／服务更新前由保护检查拒绝。只读核对其原image ID保持、容器
运行中、所有目标服务ID与image及服务器配置保持；保护清单原件与变化证据保留
在受限发布上下文，仅对该独立生命周期变化更新观察基线。本次未操作该Runtime。
随后保留旧日志与回滚镜像，正式migration通过，head保持
0178_merge_schedule_credentials，同步recreate api、stream-api、worker、web，
四服务健康与版本通过。后续保护清单43个容器及配置摘要保持，没有Provider
重启、Runtime replacement或业务写入。

正式认证只读GET与发布前数据库快照确认现有Case元数据保持。公网HTML、入口
资源及Case模块JS／CSS摘要匹配运行镜像，新启动限制、次要审计与添加表单控件
存在；Chromium验证场景／记录深层路由、前缀／根登录、匿名401边界通过，全新
浏览器认证API使用部署前缀，根API请求为零。启动拒绝与复杂交互由本地服务
测试和受控浏览器API验收，没有线上创建会话、触发流程或调用模型。

platform与web remote-release-finish通过，无过期受管上下文，精确回收两个
历史image ID的tags；保留当前镜像、每仓库一个不同版本回滚和全部容器引用。
未清理共享BuildKit、卷、Workspace或数据库备份。收尾后健康、版本、数据库
head、配置和更新后的保护清单再验通过。本补记不改变实际部署身份，本地提交
未推送；当前及下一可执行重构切片均为NONE。


### OPS-36 流程预览画布缩放控件恢复交互 — DONE

流程库预览的两段既有布局CSS均将react-flow__controls-button设为
pointer-events:none，屏蔽原生放大、缩小和适应画布按钮点击。删除两处阻断
规则，继续复用React Flow原生Controls及其禁用边界；节点端口的只读行为、
预览拖动和进入编排保持，无API或执行语义变更。

Web typecheck、受影响ESLint与git diff --check通过。2项既有Chromium流程库
回归通过，覆盖空草稿创建、预览节点／边、鼠标点击放大与缩小后的真实viewport
scale变化、适应画布后的节点边界及拖动后重新居中，以及列表滚动、选择、复制、
进入编排和双尺寸布局。截图人工检查通过，使用受控API，未修改生产流程或调用
模型。无后端／迁移改动，唯一Alembic head保持0178_merge_schedule_credentials，
无CURRENT。沿用当前会话授权仅发布Web，正式结果后补；当前及下一可执行
重构切片均为NONE。


OPS-36 正式发布补记（2026-10-28）：实际部署代码为
`5e3db7cd4542fd1c7d856900cfbb130d73f57160`。Web正式预检与commit-bound
最小上下文prepare通过，源归档SHA-256为
`deb2b5e840c019f947b793cfe3f1d4eb868497aabce3ade2d9b00c9692a6e9c0`，
实际linux/amd64 Web image ID为
`sha256:de76fbc6e5fd8189aafc8ec9e5347f602093aa538b0ffefc1e5de7ede6c208d5`，
OCI revision一致。保留旧日志和回滚镜像后仅recreate Web，健康及版本通过；
服务器配置摘要与其他47个容器image／StartedAt保持，没有迁移、平台／Provider
重启、Runtime replacement、生产业务写入或模型调用。

公网HTML、入口资源及流程预览JS／CSS摘要匹配运行镜像，确认公网样式不存在
预览控件pointer-events:none阻断规则；Chromium验证Agent／记录深层路由、
前缀／根登录、匿名401和全新浏览器前缀API请求通过，根API请求为零。真实鼠标
缩放／适应画布交互由本地受控API回归验证，不冒称生产已登录流程操作验收。
Web remote-release-finish通过，无过期受管上下文，精确回收一个历史image ID
的tags；保留当前、一个不同版本回滚及全部容器引用，未清理共享BuildKit、卷、
Workspace或数据库备份。收尾后健康、版本、配置与其他47个容器再验通过。
本补记不改变实际部署身份，本地提交未推送；当前及下一可执行重构切片均为NONE。


### OPS-37 场景空间端到端链路与能力缺口审计 — DONE

按用户要求核对场景配置、路径、协调会话、模板复制、阶段／节点启动、正式产物与
事件回写、计划／决策和后台任务消费，形成 `docs/case-space-lifecycle-review.md`。
文档区分当前行为与目标设计，给出前后端对应能力矩阵、用户启动／运行／暂停／
终止与结果交付路径、原生OpenHands能力和平台控制面的边界，以及九个候选实施
切片及依赖。候选切片尚未实施，不改变当前FR任务状态，不自动开始应用开发。

确认现有会话bootstrap不等于场景执行启动；逐步前驱接受后有局部后继推进，
FlowRun终态有阶段状态回写，但下一阶段仅置ACTIVE，未自动创建／启动执行副本。
OBSERVE／REVIEW投影有记录，未找到Case任务后台消费者与默认工具／回访闭环。
受控动作枚举、写入及分发存在未闭环分支，跨阶段数据映射、业务验收、暂停／
恢复和持久重试需要统一。源码审计基线为
`cce531c6822a4cb43302b2f65a9a8092e7965d86`，OpenHands契约仅对source lock
固定commit的原生ToolDefinition／MCPConfig／Plugin和消息入口做必要取证，
不将接口类型存在视为Case工具已装配或真实模型已验收。

既有Case配置与API定向回归37项通过，1项旧binding范围测试在未完整绑定路径的
夹具上被CASE_PATH_INCOMPLETE提前拒绝，未走到其授权断言，文档保留此验证缺口。
三项临时SQLite诊断复现：完成阶段只激活下一阶段；已有FAILED启动决策可导致
上层START_EXECUTION计划SUCCEEDED而实际启动次数为零；PAUSED场景仍可分发逐步
后继。编排动作用替身，不代表真实Runtime执行，临时文件仅置仓库根.tmp目录。
文档diff检查、源码入口与引用、CURRENT唯一性和唯一Alembic head
`0178_merge_schedule_credentials`核对通过。本片仅文档整理，没有应用代码、
迁移、服务器变更或模型调用，无需发布。当前与下一可执行重构切片均为NONE。


### OPS-38 节点中心内嵌编辑工作台与统一草稿保存 — DONE

按用户确认的方案保留左目录／右编辑，将右侧重排为单行可编辑节点名称、保存
状态和操作，说明默认两行摘要并原地展开编辑，移除重复英文表头与基础信息区。
启动提示词、上下文、输入与输出通过三个标签切换；正文完整编辑，复用既有
Markdown 预览，支持放大编辑，关闭／外部点击／Esc 后仍保留同一节点草稿。
主编辑与放大窗口支持 Cmd／Ctrl+S，标签支持左右／Home／End 键，放大窗口
具有焦点约束和关闭后焦点恢复。目录、正文／预览、字段区独立滚动，页头与
标签固定，四种窗口尺寸下不产生页面滚动或横向溢出。

输入输出改为当前页字段列表，名称、URL／文件类型、说明直接编辑；增删改均
暂存在同一草稿，统一由顶部保存提交，不再提前创建节点或单独保存字段。
历史 field_key 保持，新字段仍由服务端正式生成，浏览器 draftId 不进入载荷。
提交保留 row_version；字段与名称校验失败会定位对应区域，版本冲突保留所有
修改，保存中禁止重复提交、改动或切换节点。节点切换／新建／关闭及相关删除
动作增加未保存提醒；主导航、设置／运行标签、刷新数据与退出复用该门禁，
浏览器刷新使用原生 beforeunload。取消设置跳转不创建临时标签；删除其他节点
保留当前编辑器及草稿。API、服务端模型与 Runtime 执行契约均不变。

Web typecheck、受影响 ESLint、diff 检查与唯一 Alembic head
`0178_merge_schedule_credentials` 核对通过，无 CURRENT。19 项 Chromium 节点
编辑回归通过，覆盖单次统一保存、创建目录绑定、字段增删改及版本标识、提示词
编辑／预览与放大同步、键盘保存、错误反馈与重试、保存中去重和切换门禁、
节点／导航／设置跳转取消、原生刷新取消、删除其他节点／未创建草稿所属目录的保护、四尺寸滚动几何和
大量字段／目录独立滚动。截图人工检查通过。既有设置临时标签用例的临时副本
仅将旧“节点资产”导航名称调整为当前“节点中心”，五项均通过，未改其业务断言。
浏览器使用受控 API，不代表生产业务写入或真实模型执行。沿用当前会话直接
部署授权仅发布 Web，正式发布结果后补；当前与下一可执行重构切片均为 NONE。


### OPS-39 场景 Agent 自主协调目标与事件／资料契约修订 — DONE

按用户四点要求修订 `docs/case-space-lifecycle-review.md`：启动采用类似Agent定时
一次新运行的原生会话bootstrap，继承场景配置并获知目标、完整路径和资料；流程
与节点是否具备启动条件、是否修改配置／重跑／进入下一阶段均由场景Agent判断，
平台负责正式工具、技术校验、执行、事实投递和审计。覆盖OPS-37初稿中启动直接
触发首阶段、条件就绪后由平台直接推进下一阶段的目标建议，保留原现状审计证据。

区分会话启动就绪与流程执行就绪，避免要求用户先填完本轮输入才让Agent介入。
新增目标工具能力矩阵，涵盖输入输出、提示词、上下文、能力／认证／模型预设、
正式验收、重跑、停止和恢复；明确逐步未启动端口／已执行节点新快照／新尝试及
连续运行启动后仅复制为新草稿的边界，不改原模板和历史，不新增逐项人工确认。
节点完成与流程完成先触发Agent复核，不能抢先自动接受、启动后继或完成场景。

补全事件队列、原生会话串行回访、忙时合并、幂等与过期决策拒绝契约；每次明确
新协调轮次新建会话，重试／事件回访／继续保持原轮次，历史与当前可写身份分离。
正式节点输出自动登记为场景资料引用；链接保持业务URL，文件使用平台标准
artifact-version内容URL并补齐binding范围的认证读取。不得把容器路径或
storage_key当URL，不给Runtime分发管理员Cookie／明文密钥。保留版本、候选／
已接受状态、来源、哈希和删除保护；跨容器实际读取列入验收，不假设工作区共享。

源码追加核对Agent定时_bootstrap_run、标准产物内容路由、逐步草稿／运行时端口／
已接受前驱重跑接口，重新组织九个待实施切片与全链路验收。目标能力仍未实现；
本片只更新文档，未重跑初次审计测试，也不将历史37项回归和三项诊断声称为新目标
验收。文档diff、引用、CURRENT唯一性及唯一Alembic head核对通过。工作树中的
节点中心改动属于其他在途工作，本片未修改或提交；无应用／服务器／Runtime发布。
当前与下一可执行重构切片均为NONE。


OPS-38 正式发布补记（2026-10-28）：实际部署代码为
`2c43a1052bad6db0db4a97233b01845572d9e085`。Web 正式预检及 commit-bound
最小上下文 prepare 通过，源归档 SHA-256 为
`18b736845c3810d740383f53ef4c414dd1dcf0672da1870ce49eb6ad6988c65f`，
实际 linux/amd64 Web image ID 为
`sha256:e7d06c52de520500cc4923168266381c4ab3d31eea5194fcc3627bd17410504e`，
OCI revision 一致。保留旧日志和回滚镜像后仅 recreate Web，健康与版本通过；
服务器配置摘要和其他 47 个容器的 image／StartedAt 保持，没有迁移、平台／
Provider 重启、Runtime replacement、生产节点写入或模型调用。

公网 HTML、入口资源及 NodesPage 模块 JS／CSS 摘要匹配实际运行镜像，确认
新标签编辑区、放大编辑、统一草稿保存和未保存状态控件已进入发布模块。
Chromium 验证前缀／根登录、Agent 与记录深层路由、匿名 401 边界和全新浏览器
前缀 API 请求通过，根 API 请求为零。节点编辑与保存行为由本地受控 API 的
19 项回归验证，不冒称生产已登录节点编辑／保存验收。

Web remote-release-finish 通过，无过期受管上下文，精确回收一个历史 image ID
的 tags；保留当前镜像、一个不同版本回滚及全部容器引用，未清理共享 BuildKit、
卷、Workspace 或数据库备份。收尾后健康、版本、配置和其他 47 个容器再验通过。
本补记不改变实际部署身份，本地提交未推送；当前及下一可执行重构切片均为 NONE。


### OPS-40 排队消息跨事件窗口的历史回复渲染修复 — DONE

复现排队消息经“调整方向”投递后，上一轮正式 assistant MESSAGE 仍被留在工作
过程、刷新后才恢复回复正文的竞态。流通道先将 assistant 消息标为非最终回复；
下一轮已经推进时，后续有界 REST 窗口可能不再包含该回复，因此浏览器保留的旧
分类未得到修正。原有单气泡身份回归和普通自动排队通过，补充跨窗口场景后，
未修复页面在上一轮 assistant 正文断言失败；截图及 trace 仅保存在根 .tmp 下。

浏览器在同一 binding 的正式 REST／流事件合并后，沿正式用户事件的 parent_id
查找最近 assistant MESSAGE，复用服务端 terminal_assistant_message_ids 的历史
回复投影规则。只补齐已被后继正式用户事件证明的历史回复，不依赖正文、时间或
到达顺序；遇到缺失父事件、用户边界或循环立即停止。当前轮过程消息仍保持非
最终，未增加消息、执行协议或读取请求，保留本地气泡 renderKey 与正式 event.id。

Web typecheck、受影响 ESLint 与 diff 检查通过。14 项定向回归通过：9 项真实
Chromium 覆盖直接发送、自动排队、排队调整方向与三种正式事件／ACK 到达顺序，
校验单气泡及 DOM 身份、上一轮回复和工作过程收口、下一轮回复与刷新前后正文
一致；2 项投影边界用例覆盖最近祖先、当前过程、缺失链、用户边界及循环；另
3 项既有浏览器回归覆盖队列快捷键、正式最终回复不被旧流降级及定时会话列表。
修复后截图人工检查通过。浏览器使用受控 API／WebSocket，不代表生产会话或
真实模型验收。无后端／迁移／Runtime 改动，唯一 Alembic head 核对为
0178_merge_schedule_credentials；无 CURRENT。其他在途节点编辑与目录服务改动
不属于本片；未部署、未推送。当前与下一可执行重构切片均为 NONE。


OPS-40 正式上线核验补记（2026-10-28）：用户授权部署后，正式 Web 预检
通过；发现后续版本 `851bbb3fcbae0238506b20d0b3be9f6ccb2c9623` 已完成上线，
其祖先包含本片 `8d0950292f6294e154cfda7f7ab5336935490f5a`，且本片两个
修复源文件与实际部署版本完全相同。因此没有将 Web 回退到较早提交，也没有
重复构建、迁移或 recreate 服务。

对实际上线版本重新执行正式预检，核对四服务 OCI revision、linux/amd64、
健康与 readiness。实际 Web image ID 为
`sha256:f1acc8462ae159b5b37845a40cc51f57f2b3ce3de550ceaa24f559cc1c27c885`，
受管 Web 源归档 SHA-256 为
`94351cdf69a30339ca69872cbe2af57cb6ddf3f31c3c7af700c6f4e89133256c`。
公网 HTML、入口 JS／CSS 及包含历史回复投影修复的模块摘要与运行容器一致，
确认修复已进入公开资源。真实 Chromium 验证前缀登录、Agent／记录深层路由、
根登录及匿名 401 边界通过；全新浏览器认证请求使用部署前缀，根 API 请求为零。
排队交互与刷新正文一致性由本片受控 API 的本地回归验证，未在生产发送消息。

两类受管发布 marker 均为 succeeded；本次 Web remote-release-finish 再验
通过，精确回收一处刚符合 24 小时保留条件的受管上下文，无历史 image 候选。
保留最近 24 小时上下文、实际路径引用、当前与回滚镜像；未清理共享 BuildKit、
卷、Workspace 或数据库备份。收尾后四服务健康、版本及公开资源再验通过，
服务器配置和其他 43 个容器 image／StartedAt 保持。本次没有 Runtime／Provider
操作或生产业务写入；本补记不改变实际部署身份，未推送，下一切片为 NONE。


### OPS-41 节点元数据创建后固定与草稿取消 — DONE

按用户最新要求去除节点页头的已保存／未保存状态，将已创建节点的名称和说明
合并为同一行只读展示；长说明在可收缩轨道内省略并保留原生全文 title。名称与
说明仅在新建草稿中填写，首次成功创建后立即锁定。目录服务同时拒绝修改已
创建节点的 name／description，返回 NODE_ASSET_METADATA_IMMUTABLE；校验在
版本号递增和子项替换前执行，不产生部分写入。不改数据库结构和原节点数据。

页头“关闭”替换为“取消”，仅有未保存差异且未保存中时可用。点击取消或在
主编辑区按 Esc 直接恢复最近一次成功保存的完整快照，清除本轮错误，保留所选
节点和标签，不发起写请求。新建草稿取消恢复空表单，保存后再修改则恢复最新
保存版本。放大编辑中的 Esc 同样取消改动后退出放大，显式关闭／完成仍只退出
放大。共享 Esc 处理在输入法组合／229 键码期间让位给输入法，避免选字时丢稿。
原有导航未保存门禁、快捷键保存、字段身份和版本冲突语义保持。

Web typecheck、受影响 ESLint、目录服务 Ruff／Pyright 和 diff 检查通过。
22 项 Chromium 节点回归通过，覆盖创建前可填与创建后只读、名称／说明同一行、
保存状态移除、四尺寸长说明裁切与正文独立滚动、取消提示词／上下文／字段的
全量修改、最新保存基线、空草稿取消、Esc 和中文组合键保护、放大焦点、取消
按钮可用状态、保存失败／保存中门禁、目录／导航和刷新保护。截图人工核对通过。
PostgreSQL 元数据及字段身份 12 项通过：拒绝单字段／双字段元数据修改且原
记录完全保持，正常提示词／字段保存、版本冲突及自动字段标识保持。扩大目录
API 回归 5 项通过，1 项旧 blank-output 运行夹具缺少显式模型配置而被
AGENT_MODEL_CONFIGURATION_REQUIRED 拒绝；在改动前 8d095029 的隔离源码副本
复现相同失败，不是本片新增回归。无 CURRENT，唯一 Alembic head 为
0178_merge_schedule_credentials。浏览器使用受控 API，不声称生产业务写入或
真实模型验收。沿用会话授权发布 platform／web，正式结果后补；当前及下一
可执行重构切片均为 NONE。


OPS-41 正式发布补记（2026-10-28）：实际部署代码为
`851bbb3fcbae0238506b20d0b3be9f6ccb2c9623`。platform／web 正式预检与
commit-bound 最小上下文 prepare 通过，源归档 SHA-256 分别为
`2a5eb494139eb4fe8d0106da5a2dd5f56f85815890493e87e662797aaef13695`、
`94351cdf69a30339ca69872cbe2af57cb6ddf3f31c3c7af700c6f4e89133256c`。
实际 linux/amd64 platform／web image ID 分别为
`sha256:d0c510fead91176ca0ba9cf87a8eb7412b0d8771d0c71bb9148d0d1a96bb98fe`、
`sha256:f1acc8462ae159b5b37845a40cc51f57f2b3ce3de550ceaa24f559cc1c27c885`，
OCI revision 均一致。保留原日志和回滚镜像后，从同一版本同步 recreate api、
stream-api、worker、web；四服务健康与版本通过，迁移成功且唯一数据库 head
保持 `0178_merge_schedule_credentials`。服务器配置摘要、其他 43 个容器的
image／StartedAt 保持，未变更 Runtime／Provider 或服务器配置。

已登录只读 API 核对现有 3 个节点及完整目录摘要与发布前完全一致，正式服务内
包含元数据不可变校验；没有执行生产节点编辑、上传、删除或模型调用。公网 HTML、
入口资源与 NodesPage JS／CSS 摘要匹配实际运行镜像，新页头、取消控件及样式已
进入发布模块。Chromium 验证登录、Agent／记录深层和根路由、匿名 401 边界及
全新浏览器前缀 API 请求通过，根 `/api/v1` 请求为零。编辑、取消与保存行为由
本地受控 API 的 22 项回归验证，不冒称生产已登录编辑验收。

platform／web remote-release-finish 均通过，无过期受管上下文，精确回收两个
可回收历史 image ID 的 tags；保留当前版本、每仓库一个不同回滚版本及所有
容器引用，未清理共享 BuildKit、卷、Workspace 或数据库备份。收尾后四服务
健康、版本、数据库 head、配置和其他 43 个容器再验通过。本补记不改变实际
部署身份，本地提交未推送；当前及下一可执行重构切片均为 NONE。


### OPS-42 节点字段类型切换的选中层次 — DONE

按用户截图调整节点中心输入／输出的 URL／文件切换：浅灰绿色底槽增加内阴影，
选中块使用深绿底、白字、明确边框和外投影，并保留轻微内高光；未选中项保留
底槽色，悬停时轻微提亮。选中态跟随既有 aria-pressed，键盘 focus-visible 使用
独立外轮廓，不改变字段类型、草稿、统一保存和取消行为。仅修改节点编辑器作用域
CSS，不增加接口、迁移或 Runtime 变更。

Web typecheck、diff 检查通过，6 项既有 Chromium 定向回归通过，覆盖输入／输出
字段修改与单次保存、全量取消，以及四种窗口尺寸的独立滚动和固定操作。临时
回归副本只增加截图输出，人工核对 URL 与文件分别选中时的层次与布局通过。
首次运行因本地开发服务器未启动而连接拒绝，启动后同组用例全部通过。无新增
产品测试；浏览器使用受控 API，不代表生产编辑。唯一 Alembic head 为
0178_merge_schedule_credentials。并行 CASE-01 CURRENT 属其他在途工作，
本片不修改其实现或状态。沿用会话授权仅发布 Web，正式结果后补；本片无后续任务。


OPS-42 正式发布补记（2026-10-28）：实际 Web 部署代码为
`8262f5dbcee88b57860825d840252a4305094ba5`。正式预检和 commit-bound 最小
上下文 prepare 通过，源归档 SHA-256 为
`d686e54d36f4a92c56319973b02356b1bb2400020b16fe8bdfe8606c8001df71`，
实际 linux/amd64 Web image ID 为
`sha256:e55a0d1bdcbe7b8bc6daa096509cfb498d7e341df8163db5a8dc5b542669db8a`，
OCI revision 一致。保留原日志和回滚镜像后仅 recreate Web，健康和版本通过，
服务器配置摘要及其他 47 个容器的 image／StartedAt 保持。

公网 HTML、入口资源、NodesPage JS／CSS 摘要匹配实际镜像，并核对字段切换
选中底色与阴影已包含在发布 CSS 中。Chromium 登录／Agent 与记录深层／根路由、
匿名 401 边界与全新浏览器前缀 API 请求通过，根 API 请求为零。切换、保存、
取消和布局由本地受控 API 回归及截图验证，不声称生产已登录编辑操作验收。
Web remote-release-finish 通过，无过期受管上下文；保留当前镜像、每仓库一个
不同回滚版本和容器引用，未清理共享 BuildKit、卷、Workspace 或数据库备份。
收尾后健康、版本、配置与其他 47 个容器再验通过。未发布后端／Runtime，未作
生产业务写入。本补记不改变部署身份，本地提交未推送，本片无后续任务。


## 场景 Agent 自主协调实施跟踪

产品与审计依据：`docs/case-space-lifecycle-review.md`。以下切片按用户“开始实施”
授权顺序推进，一次提交一片；CASE编号独立于历史OPS与FR。

| 切片 | 状态 | 依赖 | 范围 |
| --- | --- | --- | --- |
| CASE-01 | DONE | OPS-37、OPS-39 DONE | 动作结果、失败重试与暂停门禁 |
| CASE-02 | DONE | CASE-01 | 新协调轮次与原生会话bootstrap |
| CASE-03A | DONE | CASE-02 | 原生 MCP 注册、冻结授权与场景范围读取 |
| CASE-03B | DONE | CASE-03A | 流程图／草稿读取与当前执行副本配置、启动工具 |
| CASE-04 | DONE | CASE-03B | 产物登记与跨容器授权读取 |
| CASE-05 | READY | CASE-02、CASE-04 | 持久事件投递与Agent回访 |
| CASE-06 | PENDING | CASE-03B、CASE-05 | 逐步复核、配置修订与重跑 |
| CASE-07 | PENDING | CASE-04、CASE-05、CASE-06 | 连续修订、跨阶段决策与完成 |
| CASE-08 | PENDING | CASE-02–CASE-07 | 前端反馈与接管统一 |
| CASE-09 | PENDING | CASE-01–CASE-08 | 全链路与恢复验收 |

### CASE-01 动作结果、失败重试与暂停门禁 — DONE

本片修正FAILED／未完成阶段启动决策被上层计划当作成功的情况，显式重试创建
新的可追溯决策并保留旧失败；若已有执行事实且无法安全认领，拒绝再次启动，
不通过新idempotency key重复创建执行。暂停禁止复制、启动、继续和重跑，
允许作用于当前执行的停止；后台后继推进必须遵守相同门禁。成功／取消计划
的幂等读取不产生新动作。暂不接入工具、事件回访或跨阶段自主推进。


CASE-01 实施结果（2026-10-28）：统一Case执行动作的暂停／终态检查；暂停阻止
手动／binding计划、建议、复制、启动、继续和重跑，以及后台逐步后继推进，
保留当前执行的停止和无副作用的成功／取消计划重放。FAILED、PROPOSED和
SUPERSEDED阶段启动决策不再使上层计划成功；重复执行原失败计划只返回错误。
显式retry创建关联的新启动决策并保留原失败，重用在途retry计划；真实FlowRun
行锁串行化并发启动并重新检查场景／阶段状态。已有节点或已冻结连续执行而
缺少可信成功决策时返回CASE_START_RECONCILIATION_REQUIRED，不创建重复执行；
这类结果不确定的完整恢复仍属于后续持久事件／恢复切片，本片不伪造成功。

新增CaseActionFailure只标识已登记审计结果的分发失败。Case动作HTTP适配器
先提交该结果，再返回原DomainError状态；普通校验、权限或已失效数据库事务
仍回滚，不改变全局run_sync。阶段、计划与决策的失败记录可跨请求读取，通用
异常返回稳定错误码，不回显内部异常文本。未实现动作明确失败，不再依赖未绑定
result引发异常。旧binding范围测试补齐合法模板与已保存配置，真正执行原授权
断言，没有降低启动校验或安全断言。

验证：修复前新增控制动作回归14项失败、1项通过；修复后Case配置、控制动作、
PostgreSQL／HTTP及既有Case API定向套件66项全通过，含双数据库会话并发启动
只调用一次、连续失败链、旧失败记录兼容、非终态结果拒绝、部分启动拒绝重复、
暂停仍可停止、跨用户拒绝和binding／suggestion暂停保护。编排动作使用受控替身，
不声称真实模型或Runtime执行验收。受影响Ruff、diff检查通过；service Pyright
由基线40项既有诊断降至39项、无新增诊断，router／public为0。唯一Alembic head
保持0178_merge_schedule_credentials，无迁移。其他工作台在途改动未纳入本片。
本片未部署、未推送；当前切片NONE，下一可执行切片CASE-02（新协调轮次与原生
会话bootstrap），其余依赖状态保持PENDING。提交成功后停止，不开始下一片。


### CASE-02 新协调轮次与原生会话 bootstrap — DONE

依赖 CASE-01 DONE。本片把“新建协调轮次”和“打开当前 Agent”分开：显式新启动
预留固定 round／binding UUID，在同一事务冻结场景配置与场景上下文并投递持久任务；
HTTP 不等待模型或 Runtime。相同提交只返回原轮次，失败重试使用原 round、UUID、
配置和首条任务，不创建第二份会话；历史幂等请求不能重新选中旧协调者。新轮次
保留所有原生历史会话和执行记录，当前会话运行时拒绝替换。

新增 case_control_rounds 与 Case.current_control_round_id，0179_case_control_rounds
迁移为旧 current binding 回填 legacy 轮次，不伪造旧配置或初始上下文。新表有
owner ORM 隔离、PostgreSQL 强制 RLS、owner 索引及同 Case 提交键唯一约束。
启动快照包含目标、说明、状态、有序全路径、模板／当前执行身份及资料目录；
配置冻结供应商、模型、思考程度、能力版本与认证引用，无 Secret 明文。仍要求
既有完整可复用模板；本片不新增本轮业务输入校验，也未实现输入补全工具。

Worker 的投递 lane、owner tenant context 和 handler 已接通，调用既有原生
bootstrap_conversation，复用原生能力冻结、目录版本和首条事件提交／不确定结果
对账。轮次的 session advisory lock 跨越原生 bootstrap 的内部 commit，阻止
重复 worker 并发投递。首条任务运行前发布当前 binding 的控制作用域；页面只在
STARTED 后暴露可打开入口。投递前重新校验路径和已冻结配置；已变路径明确失败。
未知异常沿既有任务重试，耗尽后记录稳定失败码；显式重试新建 delivery attempt，
旧任务迟到的终态通知不能污染新 attempt。未新建执行器或解析 Agent 文本动作。

前端新增协调会话历史入口，区分创建中、创建失败、重试、打开和新轮次；创建完成
后可自动进入本轮会话。浏览器重试保留提交键，已登记失败通过 round retry API；
自动打开状态带 Case row_version，忽略上一版 FAILED 快照。历史会话路由可打开，
不再把旧 binding 错判为其他 Case；历史 binding 不能解析为当前 Case 控制作用域。
历史页面不提供删除当前协调者的入口，删除请求也核对 expected binding，防止
误删新一轮。删除与新轮次预留共用Case行锁；外部创建期间的资料编辑和版本号
重新加锁读取后合并。删除 Case 时检查全部保留会话，未完成创建阻止删除。

验证（2026-10-28）：Case 配置／控制动作／PostgreSQL HTTP／协调任务／既有
Case API 定向套件80项全通过，含运行中的当前会话阻止新轮次。包含并发预留仅一轮／一任务、投递锁跨 commit、幂等及冻结配置、失败
重试、正式 Worker 领取与 owner 身份、旧迁移回填、实际非超级用户 RLS 读隔离、
迁移降级，以及原生 bootstrap 适配到 Case binding 的范围检查。使用 PostgreSQL
与受控 Runtime／编排替身，没有调用真实模型或固定镜像跨容器验收。迁移在测试
数据库实跑，唯一 head 为0179_case_control_rounds。

Case Chromium 15项全通过，含异步启动、不确定提交重试、后台失败重试、自动打开、
新轮次与历史路由，以及既有资料／配置／路径／删除交互。最后调整历史删除入口后，
协调轮次定向用例再次通过。Web TypeScript、受影响 ESLint、后端 Ruff、diff检查通过；
新增 coordination／router Pyright为0，service保持基线39项既有诊断，签名无新增。

扩展检查如实保留：原生 Workspace bootstrap套件9通过、3失败，失败均在未进入
Case代码前因旧直接调用夹具缺少用户principal而报错；Worker lanes套件8通过、
2失败，原因是基线注册表未覆盖DELETE_FLOW_RUN_SCHEDULE／
EXPIRE_AGENT_SIDEBAR_CONVERSATION，以及旧单并发夹具与当前Settings门禁不符。
这些代码／夹具不是本片新增，未扩大范围修复，也未把扩展检查记为全通过。

本片未部署、未推送；未接入 CASE-03 原生操作工具、CASE-04 产物授权回流或
CASE-05 事件回访，不能声称自主协调全链路已完成。当前切片NONE，下一可执行
切片CASE-03（Case原生工具及作用域），提交成功后停止。


### OPS-43 会话管理超过单批上限的删除修复 — DONE

用户截图选中115个会话，浏览器将全部binding_ids放入一次请求；正式接口
AgentConversationManagementDeleteWrite最多接收100项，因而在进入删除服务前
返回422。前端现按最多100项顺序提交，保持后端上限、逐会话Runtime运行状态
复核、用户／工作目录隔离和跳过保护。一次确认固定工作区、目录和选中ID快照，
每批使用现有独立幂等键；显示已处理进度，处理中禁用重复确认、返回、目录切换
和刷新，不自动重试破坏性请求。

每批成功后仅移除正式确认删除的列表项，并将已处理的删除／跳过项移出选择；
中途失败立即停止，显示累计删除／跳过与错误，保留未完成选择供用户重新确认。
成功或失败均刷新管理列表及会话投影，对失败请求的可能部分结果重新对账。
删除导致末页失效时收敛到有效页码，目录切换也重置分页。没有替用户实际删除
生产会话，不改服务端删除契约、数据库、Runtime或持久数据。

Web typecheck、受影响ESLint和diff检查通过。4项Chromium管理页回归通过：
既有固定面板与分页；115项按100＋15串行、暂停两批核对进度／禁用与独立幂等键、
运行项跨批汇总；500项第二批失败后停止、保留400项且重试不重复已成功100项；
末页删除后正常显示前页。旧测试的导航名称同步为现有AI工作台与Agent工作区，
首次旧名称定位失败后更新并完整通过，未降低业务断言。浏览器仅使用受控API。
唯一Alembic head保持0178_merge_schedule_credentials；并行CASE-01属于其他
在途工作，不纳入本片提交。沿用会话授权仅发布Web，正式发布结果后补。


### OPS-44 会话内搜索命中文字局部高亮 — DONE

会话内搜索不再复用跨会话搜索的整条消息轮廓动画，改为向ConversationSurface
传递带binding的正式event id与查询值，复用引用定位的Range矩形覆盖与滚动逻辑。
提交后立即定位首条命中，上一项／下一项仍按既有消息结果导航；同一消息内的
每处命中文字分别高亮，保留大小写不敏感与字面量特殊字符处理。高亮不改写
React消息DOM、不选中文字或抢占输入焦点；清除、零命中及会话切换时移除。
历史命中继续使用既有缓存分页展开，布局变化重新计算局部范围。引用和注释
定位仍保留原有短时高亮。仅Web改动，无API、迁移或Runtime变更。

验证：Web typecheck、受影响ESLint和diff检查通过。3项Chromium定向回归
通过：新增搜索回归精确比对加粗、链接与行内代码的文字Range坐标，覆盖多处
命中、大小写、特殊字符、上下导航与循环、窗口缩放、零命中、清除／Esc及
会话切换；既有搜索面板四尺寸布局与显隐／全屏回归、引用定位回归均通过。
截图人工核对通过。初次回归发现回调依赖变化造成更新循环，固定回调身份后
重跑通过。受控API／WebSocket验证不代表生产会话或真实模型运行。唯一
Alembic head保持0178_merge_schedule_credentials；当前无CURRENT，Case的
下一可执行切片CASE-02保持不变，本片无后续任务。其他会话管理在途改动未
纳入本片；未部署、未推送。


OPS-43 正式发布补记（2026-10-28）：实际 Web 部署代码为
`261a9d1b6360ee8f8f42aa881e4fe1057922b7fd`。正式预检与 commit-bound 最小
上下文 prepare 通过，源归档 SHA-256 为
`7e90245cafa20b61c0ec1b7bc47c7e5e67d4776e27da9ff6da67913c253aaca4`，
实际 linux/amd64 Web image ID 为
`sha256:ebee407652a98d7a403897763259a03e97fb470c8c237c464336cab6871de40b`，
OCI revision 一致。保留旧日志及回滚镜像后仅 recreate Web，健康、版本通过；
服务器配置摘要及其他47个容器的image／StartedAt保持。

公网HTML、入口资源和包含分批删除逻辑的正式会话模块摘要匹配运行镜像，确认
进度和部分失败处理已进入线上资源。Chromium登录／Agent与记录深层／根路由、
匿名401边界及全新浏览器前缀API请求通过，根API请求为零。未调用生产删除
接口；115／500项、跳过和部分失败重试仅由本地受控API的4项浏览器回归验证，
不冒称实际生产会话删除验收。

Web remote-release-finish通过，回收一个过期受管发布上下文，保留近期上下文、
实际引用、当前镜像与每仓库一个不同回滚镜像；不清理共享BuildKit、卷、工作区
或数据库备份。收尾后健康、版本、配置与其他47个容器复核通过。后端与Runtime
保持，本片未执行push；本补记不改变实际部署身份，当前请求已闭环。


### OPS-45 节点字段类型滑动与提示词编辑表面 — DONE

URL／文件切换改为常驻选中底板，通过transform在两项间平滑移动200ms，保留
深绿底白字、边框和阴影；标签只过渡字色，不重建选中块。使用独立层叠与明确
box-sizing保持底板位于底槽内，键盘焦点仍可见；prefers-reduced-motion时禁用
动画。启动提示词与上下文的正文、预览和放大编辑统一使用浅绿背景、圆角边框
及内边距，正文由12px增至14px并加深颜色，焦点边框保持尺寸稳定。

输入／输出说明由可拉伸textarea改为单行input，新输入通过maxLength限制120字，
占位提示给出上限，title保留完整说明。历史超长值初始化与未编辑保存不截断，
不因普通提示词保存丢失原内容；不修改后端数据或扩展约束。保持页头／标签固定、
正文独立滚动及统一保存／取消、元数据只读等既有行为。

Web typecheck、受影响ESLint和diff检查通过，23项Chromium节点编辑回归通过，
新增用例验证单行控件、120字输入边界、历史超长说明跨两次保存完整保持。既有
用例覆盖创建／修改／取消／Esc与输入法、统一字段保存、冲突、放大编辑／预览、
目录和导航保护、四尺寸与大量字段滚动。临时视觉探针对滑动位置逐帧采样，确认
从0连续经过中间位置到50px，减少动态效果时过渡为0s；提示词、上下文、放大与
字段截图人工检查通过。最终底板尺寸修正后只重跑受影响视觉探针。浏览器使用
受控API，不代表生产编辑或模型运行。无CURRENT，唯一Alembic head保持
0178_merge_schedule_credentials。沿用会话授权仅发布Web，正式结果后补。


OPS-45 正式发布补记（2026-10-28）：实际 Web 部署代码为
`02f2e7d4ab03f7ff3737f353e32e0c083a9cbd8d`。正式预检与commit-bound最小
上下文prepare通过，源归档SHA-256为
`8670a92912d268dbcc722140451e0559199f0af9235e389bdcfadd01d7951f42`，
实际linux/amd64 Web image ID为
`sha256:4fe55750b31c2f20801b4d6ac74e591ffbe4f8a6f081a5e5987acad00556b461`，
OCI revision一致。保留原日志和回滚镜像后仅recreate Web，健康与版本通过，
服务器配置摘要及其他47个容器的image／StartedAt保持。

公网HTML、入口资源及NodesPage JS／CSS摘要匹配实际镜像；确认滑动底板选择器、
减少动态效果规则、浅绿与深色文字以及单行说明上限已进入线上模块，同时复核
既有会话分批删除模块。Chromium登录、Agent／记录深层与根路由、匿名401边界、
全新浏览器前缀API请求通过，根API请求为零。节点编辑行为、120字边界和滑动
帧采样由本地受控API回归验证，不冒称生产已登录编辑／保存验收，无生产节点
写入或模型调用。

Web remote-release-finish通过，回收4个过期受管发布上下文，保留近期上下文、
实际引用、当前镜像及每仓库一个不同回滚版本；未清理共享BuildKit、卷、工作区
或数据库备份。收尾后健康、版本、配置及其他47个容器再验通过。后端／Runtime
保持，本补记不改变部署身份；本片未执行push，无后续任务。


OPS-44 正式上线核验补记（2026-10-28）：用户授权部署后，正式Web预检通过。
只读检查确认后续版本 `02f2e7d4ab03f7ff3737f353e32e0c083a9cbd8d` 已上线，
其祖先包含本片 `3fadcc27c9ac1b35b199a8bdb2c55384a85842b0`，三个搜索修复
源文件与本片提交完全一致。故未回退到较早版本、重复构建或recreate服务。

对实际上线版本重新执行正式预检，核对受管上下文三个源文件摘要与固定Git
源码一致，源归档SHA-256为
`8670a92912d268dbcc722140451e0559199f0af9235e389bdcfadd01d7951f42`；
实际Web image ID为
`sha256:4fe55750b31c2f20801b4d6ac74e591ffbe4f8a6f081a5e5987acad00556b461`，
OCI revision一致，发布marker为succeeded。公网HTML、入口JS／CSS和包含
conversation-search-highlights的正式会话模块摘要与运行镜像一致，确认本片
局部文字高亮修复已进入线上资源。Chromium前缀登录、Agent／记录深层、根
登录与匿名401边界通过；全新浏览器前缀API请求通过，根API请求为零。局部
高亮与切换交互沿用本片3项受控API浏览器回归，不冒称生产登录会话交互验收。

API及stream-api的health／readiness通过，Web健康与版本、服务器配置摘要
及其他47个容器image／StartedAt复核保持。Web remote-release-finish再验
通过，无过期受管上下文或历史镜像候选；保留近期上下文、实际引用、当前及
回滚镜像，未清理共享BuildKit、卷、工作区或备份。收尾后健康、版本与配置
再验通过。无迁移、Runtime／Provider操作或生产会话写入；本补记不改变实际
部署身份，未推送，本次部署请求已闭环。


### OPS-46 已注册 Skill 的行内新版本同步 — DONE

按用户确认的交互，在旧会话同一条 Skill 记录上提示新版本；点击同步只替换
当前配置草稿，点击保存后通过 OpenHands 原生 load_plugin 重新注册同名 Skill。
成功后只投影当前生效版本，保留不可变旧版本注册引用；失败不覆盖当前投影。
同时覆盖 Agent Workspace 与 Flow Node 宿主，不改写 FlowRun Snapshot，
不扩展为 MCP／完整 Plugin 升级。依赖现有会话动态能力注册与原生同名覆盖。


OPS-46 实施结果（2026-10-28）：已注册 Skill 在会话配置中始终保持同一行，
标记“有新版本”并提供同步按钮；同步仅将新版放入当前草稿，显示待保存，
取消不提交，保存才经正式 Marketplace／load_plugin 注册。同一 Skill 不再
显示成未选中的新增行；组合筛选／只看已选仍可找到旧版，目录缺少旧版元数据
时保留正式会话引用。保存成功后当前投影只显示新版；失败保留旧生效版本与
待保存选择，可重试。轮询不清空待保存选择，切换 binding 隔离异步完成回调。

服务端仅允许同一 Skill lineage 的更高版本，继续拒绝 MCP／完整 Plugin 的
同名版本替换；运行中拒绝注册，已生效版本幂等，拒绝降级。旧引用保持不可变，
以追加注册顺序选择当前版本；详情、分页、绑定配置恢复和临时侧聊继承统一
选当前版本，FlowRun Snapshot 保持不变。两个宿主共用该规则，无新增迁移。

验证：8 项 PostgreSQL 定向回归通过，覆盖两个宿主的成功、失败／重试、运行中
拒绝、幂等、降级、旧引用保留、详情／分页与绑定配置恢复；Node 宿主定位使用
受控替身，不声称真实 FlowRun 执行。10 项 Chromium 定向回归通过，最终回调
隔离调整后重跑3项行内同步用例通过；覆盖单行、取消、失败重试、组合筛选、
只看已选、旧版缺目录与窄屏保存按钮，截图检查通过。Web typecheck、受影响
ESLint、Python Ruff 与 diff 检查通过。两个既有直接调用测试补齐当前要求的
用户 principal；该旧测试文件有5项既有长行诊断，新增改动无该问题。

额外在已通过预检的服务器配置镜像中执行无网络、无业务挂载的隔离原生探针：
source commit 与锁定的73e3cd8e一致，同名 Skill 覆盖、原生 invoke_skill 读取
新版、agent=None 的同会话 ID 恢复后保持新版均通过，无模型调用。早期本地
镜像探针传入旧 agent 会覆盖恢复配置，按正式服务器恢复契约改为agent=None
后通过；本地镜像来源不同，正式结论只采用上述锁定镜像探针。

按用户指示先保留本轮改动并拉取origin，再恢复修改；远程无新增提交，本地
既有8项提交保留。唯一Alembic head为0179_case_control_rounds，当前无CURRENT，
Case下一可执行切片仍为CASE-03，本片无后续开发任务。用户已授权提交后发布
平台及Web；正式发布结果后补，不在此将预检或受控回归描述为线上业务操作。


OPS-46 正式发布补记（2026-10-28）：用户明确授权拉取后修改、提交并部署。
实际平台／Web部署代码为e067daca11a91999863fa91f2773fe26f8ae0161，
正式platform及web预检与commit-bound最小上下文prepare通过，两个源归档
SHA-256分别为19c77f27474fef47b577caa5a65d4069d4800a69052fe960880ee8ac246f29f9
和33fd308654a3a0ade7fb06604a39186bc93b0f44178c396b2ea70814783f7c5a。
平台image ID为sha256:cd86c433585c944439ffb8d83bb3ff54f170d532a5d5d1291b8b70d1a31dde35，
Web image ID为sha256:4b87f2e96c6fdfff0a7bcbc79c61c9d0c75fd690d1d8a4548a053691600f193b，
均为linux/amd64且OCI revision一致。新共享版本包含此前已提交CASE-02；
正式migration从0178_merge_schedule_credentials正常迁移至0179_case_control_rounds，
退出码0，随后同步recreate api、stream-api、worker及web。发布前保留回滚
镜像和原日志；健康／readiness通过，服务器配置摘要和其他43个容器的image／
StartedAt保持。没有重启Runtime Provider或replacement现有Runtime。

三项平台服务中的6个本片源文件逐一与不可变发布上下文摘要匹配；公网HTML、
入口资源及包含行内同步的JS／CSS摘要匹配运行镜像，确认新版提示、待保存
状态与行内更新样式已经进入线上资源。初始静态探针误要求未独立定义的按钮
CSS选择器，改为实际状态容器选择器后通过，产品源码无需修正。Chromium前缀
登录、Agent与记录深层及根登录路由均通过；匿名API保持401，全新浏览器
前缀API请求通过，根API请求为0。未修改生产用户的Skill或会话；交互采用
10项受控API浏览器回归，原生覆盖／调用／恢复采用锁定镜像的隔离探针，
不冒称生产会话升级实操。新helper的Pyright显式使用项目venv后0诊断。

platform与web的remote-release-finish均通过，精确回收3个过期受管上下文
和2个历史平台／Web image ID的受管tags，保留近期上下文、实际引用、当前
镜像及每仓库一个不同回滚版本；未清理共享BuildKit、卷、Workspace或备份。
收尾后四服务健康／版本、数据库head、配置及其他43个容器复核通过。
本验收记录不改变实际部署身份；本次未push，当前无CURRENT，本片无后续
开发任务，Case下一可执行切片仍为CASE-03。


### OPS-47 会话能力与认证列表紧凑布局 — DONE

按用户截图将能力列表压缩为一行名称、一行说明；选择标记统一前置方形，
六种能力采用不同图标，MCP连接状态保留在名称行，同步操作保留在行尾。
认证列表及全选标记同样前置方形；保留既有选择、锁定、同步与保存行为。
本片列表改动仅涉及Web，依赖OPS-46 DONE；用户随后明确要求拉取远程并一起部署，
因此同时集成远程归档／Skill版本保留改动并发布平台与Web。


OPS-47 实施结果（2026-10-28）：能力项统一为前置16px方形选择标记、26px
类型图标、名称与说明各一行；六类能力使用不同图标，长名称／说明单行裁切，
普通行48px、已注册Skill行约50px。删除第三行类型文字，MCP连接状态移至
名称行；名称和说明以实际内容展示，悬停可看完整文字，同步状态／按钮固定在
行尾且窄屏保持同一行。认证项与全选标记均前置方形，状态保留在末尾；保留
整行点击／键盘选择、已注册锁定、行内同步后保存、取消和失败重试行为。

用户随后要求拉取远程并一起发布。先暂存本片修改，fetch发现6749ca5b和
6d34fe47两项远程提交；在65ab2d3b合并，保留工作区／会话归档恢复、Skill
当前／上一版保留及原有100项分批删除、失败保留选择和有效分页。管理页冲突
保留双方功能并统一删除中禁用，恢复本片时仅图标import冲突，合并全部图标。
两个0179迁移分支保持原revision，新增无DDL的0180_merge_archives_case_rounds
收敛为唯一head，不改写已部署Case迁移。归档回归显式传archived=False以核对
活动过滤，保留None查询全部的既有接口语义。

验证：17项Chromium定向回归通过，其中13项覆盖能力／认证配置、内置能力
锁定、六类图标、鼠标／键盘选择、长文字裁切、约48px高度、名称说明两行、
桌面／600px窄屏布局与同步保存；4项管理页覆盖115项分批、500项中途失败
后重试、末页收敛与固定面板分页。最终说明内容修正后重跑布局用例通过，
截图人工检查通过。14项PostgreSQL后端定向回归覆盖两个宿主Skill升级、
归档恢复、Skill两版保留／对比／回滚和Case协调；首轮归档断言未显式指定
活动过滤失败，补齐该查询条件后通过。测试初始化真实完整迁移链至唯一
0180 head；不代表生产归档操作或真实模型调用。Web typecheck、受影响
ESLint及diff检查通过。当前无CURRENT，Case下一片仍为CASE-03，本片无后续
开发任务。用户明确授权合并后提交及平台／Web部署，正式结果后补。


OPS-47 正式发布补记（2026-10-28）：实际平台与Web代码为
8647d7b6534e3d8a026ca694e3386ca8b95e348e，包含远程6749ca5b、6d34fe47
及65ab2d3b合并结果。正式platform／web预检和最小上下文prepare通过；
源归档SHA-256分别为63e3a57bb831ea22db33a5f4ec0305a6573a7291425922dad64ae746ad8b5bb3
和d027d0d98477cd37d430a7e33892ec57a7ad3484ce03c96df757b54f9f838505。
平台image ID为sha256:67ab0146677fbff9c7dea56aeccd0be43a67a7b8879c7230bd9868968e851399，
Web image ID为sha256:62b8b1b6483d26f65ec2ecf1b1a99066b361c6db1eaad2be7e01e374f04b7d9a，
linux/amd64与OCI revision均一致。保留旧镜像回滚标签及服务日志后，正式
migration由0179_case_control_rounds到0180_merge_archives_case_rounds成功，
随后同步recreate api、stream-api、worker及web。健康、readiness与版本通过，
配置摘要及其他43个容器image／StartedAt保持；Runtime Provider及现有
Workspace／FlowRun Runtime未重启或replacement。

三项平台服务各8个相关源文件与不可变上下文逐一比对通过；只读数据库检查
确认归档列及索引、Case协调轮次表和唯一0180 head。公网HTML、入口资源及
紧凑会话配置JS／CSS摘要匹配运行镜像，确认前置方形选择标记、两行说明
容器和行内同步样式进入正式资源。Chromium前缀登录、Agent／记录深层及根
登录页、匿名401边界与全新浏览器前缀API请求通过，根API请求为0。列表
实际交互沿用17项受控API浏览器回归，不冒称已登录生产编辑、归档或Skill
版本写入；没有修改生产业务会话、调用模型或执行人工归档／删除。

两个范围的remote-release-finish均通过，精确回收1个过期受管Web上下文
及2个历史平台／Web image ID的受管tags，保留24小时上下文、实际引用、
当前镜像及每仓库一个不同回滚镜像；未清理共享BuildKit、卷、Workspace或
备份。收尾后四服务健康／版本、唯一head、配置和其他43个容器复核通过。
本补记不改变实际部署身份；未push，当前无CURRENT，本片无后续任务。

### OPS-48 Plugin 导入入口与市场可用性 — DONE

依赖 OPS-47 DONE。将仓库工具栏三项操作收敛为“导入 Plugin”，弹窗内切换
插件市场、Git 仓库与上传 ZIP。市场采用名称／说明两行、前置方形选择标记、
分页与完整选中说明，弱化标题、技术状态及说明；单次导入串行复用原生解析、
冻结和受治理发布，不新增 Runtime 执行协议。Git 支持 GitHub 完整 commit／
tree 链接自动识别固定来源与目录，保留手动 SHA／子目录输入，并提供获取链接、
插件清单格式及 Skill 分流说明。支持根 plugin.json、.plugin/plugin.json 和
.claude-plugin/plugin.json（固定 source lock 源码确认）；分支链接明确拒绝。

市场增加首次加载提示、内联失败重试和 Git 入口，浏览请求设置有界超时与
卸载取消，导入过程按弹窗代次隔离；关闭后迟到解析结果不得自动发布，发布
失败可复用 READY 结果重试。样式随导入组件加载，移除旧侧栏市场及全局 Git
样式。后端将原生目录解析器异常转换为可重试 503，不向用户透传内部诊断。

验证（2026-10-28）：已通过正式 platform 只读预检，并在部署 API 使用相同
配置及原生 resolver 只读读取官方目录，获得 76 项、耗时17.6秒；本轮未复现
持续加载失败，不将加载提示修复宣称为已定位所有网络故障。17 项受控 API
Chromium 回归中16项首轮通过；批量删除用例仍断言合并前“全部历史版本”
旧文案，更新为现有冻结快照保留语义后定向重跑通过。6项新交互覆盖加载／
失败重试、搜索／分页、PENDING轮询／发布、固定链接、分支拒绝、发布重试、
关闭迟到结果、ZIP文件选择，以及1440／390px布局；人工检查截图通过。
3项后端回归通过，修正既有路由测试缺少必要响应字段的夹具，并覆盖原生
resolver异常的503与诊断隔离。Web typecheck、受影响 ESLint、Ruff和diff
检查通过；Alembic仍为唯一0180_merge_archives_case_rounds，无迁移或Runtime
升级。本片无后续开发任务，正式发布结果如下。

OPS-48 正式发布补记（2026-10-28）：实际平台／Web代码为
 d2fa28d1f9f18d6b58e63647c6db28804df80912（同时包含已提交OPS-49搜索改动）。
两个范围的正式预检、commit-bound prepare、构建、健康／版本／路由验收及
remote-release-finish均通过。平台／Web源码归档SHA-256依次为
98f5a22f327ef1be81290e746932912dfc1af70031b857ae56f4c288cf2e4650、
7d335354c75b75682df71b5bdadd1a19f756bd362aef1e54c10b1e4cfe09c5c0；
运行image ID依次为
sha256:0360e7e2fa27a7ed4426222c1de98e67ee243ee2c34fb915af5b6258e5cfe23c、
sha256:b5fbe449297aad68ce339521868dfbd3f1dee81097322c7e9d922f02955e95bd。
迁移检查仍为唯一0180 head，同步recreate api、stream-api、worker、web；
保留旧镜像与服务日志，配置及其他43个容器image／StartedAt复核保持。
三项平台服务的本片源文件摘要匹配固定上下文，公网HTML及新导入JS／CSS
摘要匹配运行镜像。实际原生resolver再次读取76项官方目录（21.0秒），响应
通过正式MarketplaceCatalogRead校验；没有导入生产能力、修改业务会话或
调用模型。Chromium前缀登录、Agent／记录深层路由、根登录页及401边界通过，
全新浏览器前缀API请求通过、根API请求为0。两范围收尾后四服务健康、版本、
唯一head、配置及其他43个容器复核通过；保留24小时受管上下文与每仓库一个
不同回滚镜像，不清理共享BuildKit、卷、Workspace或备份。未push，当前无
CURRENT，本片无后续任务。

### OPS-49 会话搜索逐处命中与键盘导航 — DONE

依赖 OPS-44、OPS-47 DONE。按用户补充要求将搜索结果从消息条数改为每处
正文命中计数；所有已渲染正文的命中保持浅色，只有当前选中一处深色高亮。
上下箭头与 Enter／Shift+Enter 在同一消息内及跨消息逐处循环，并滚动定位
当前文字范围，保留输入焦点；中文输入法组合中的 Enter 不触发导航。
搜索使用与正文相同的 Markdown 解析规则匹配可见文本，支持跨行内格式、
大小写不敏感和字面特殊字符，不把链接目标地址计为额外结果；未搜索时不
解析历史。当前定位携带 binding、event id、消息内命中序号和导航代次，
历史仍沿用既有按需展开，异步事件／布局刷新仅更新覆盖层而不重复抢滚动。
搜索覆盖层与引用／注释的短暂定位独立；清空、无结果和切换会话清除搜索。

验证（2026-10-28）：3 项 Chromium 搜索定向回归通过，覆盖同消息多处、跨
消息、深浅高亮、首尾循环、Enter／Shift+Enter、输入法、Markdown 精确范围、
字面特殊字符、链接目标排除、无结果、清空、Esc、会话切换、长回复逐处定位、
390／1024／1440／1920 宽度与浮卡共享显隐／全屏；另 1 项侧边聊天引用
原消息定位回归通过。首轮几何断言在布局完成前读取出现 2px 差异，补齐
既有布局稳定等待后通过，最终 3 项重跑通过。Web typecheck、受影响文件
ESLint 与 diff 检查通过；人工核对截图。Alembic 仍为唯一
0180_merge_archives_case_rounds head，本片无迁移、Runtime 或后端变更。
实现提交时尚未部署，无后续开发任务；不推进 Case 切片。

OPS-49 部署验收补记（2026-10-28）：用户随后明确要求部署。正式 Web
预检及运行镜像核对确认，线上已为
 d2fa28d1f9f18d6b58e63647c6db28804df80912，包含搜索实现
3aeb5fca；8 项搜索源码／样式／构建输入在两个提交间完全一致，因此保留
已上线的新版本，不重复构建或切换服务。固定受管上下文的源码摘要及归档
SHA-256 7d335354c75b75682df71b5bdadd1a19f756bd362aef1e54c10b1e4cfe09c5c0
匹配，状态 succeeded；运行 Web image ID 为
sha256:b5fbe449297aad68ce339521868dfbd3f1dee81097322c7e9d922f02955e95bd。
公网 HTML、入口资源、逐处命中 JS 与当前命中深色 CSS 摘要均匹配运行镜像，
逐处序号／事件定位标记与 Shift+Enter 快捷键已进入正式资源。

服务器侧 Chromium 的前缀登录、Agent／记录深层及根登录页通过，匿名
401 边界、API／stream-api health/readiness 通过；全新浏览器前缀 API 请求
通过，根 API 请求为 0。本机 Chromium 入口返回 502，未作为通过的验收，
其网络入口差异尚未定位；生产搜索交互仍以本片 4 项受控浏览器回归为证据，
不冒称登录生产会话执行过搜索或发送消息。

本次 Web remote-release-finish 通过，精确回收 2 个超过 24 小时的受管旧
上下文，历史镜像候选为 0；保留近期上下文、全部实际引用及每仓库一个
回滚镜像。收尾后版本、源摘要和服务健康复核通过，全部 48 个既有容器
image／StartedAt 及服务器配置摘要与验收前一致；本次没有重启服务、执行
迁移、替换 Runtime、改写生产会话或清理共享 BuildKit／卷／Workspace。

### OPS-50 Skill／Context 包文件浏览与版本 Diff — DONE

依赖 OPS-47、OPS-48 DONE。一个可独立验收的包文件工作台切片：Skill 全包
查看／文本编辑及逐文件版本 Diff；Context 总内容／单文件分区查看、下载与
两版保留／对比／回滚。复用会话 Diff 布局与导航，保留原生冻结包及历史引用。
不升级 Runtime，不推进 Case 后续切片；验证包完整性、隔离、并发和浏览器交互。


实现（2026-10-28）：包文件工作台左侧为可折叠目录／文件选择，右侧为内容或
逐文件 Diff。Skill 支持 UTF-8 文本多文件草稿与一次发布，完整保留未修改的
脚本、配置、二进制资源、ZIP 元信息与执行权限；二进制／大文件提供完整包
下载，受支持图片可预览。Context 默认总内容，支持选择原始文件与冻结包配置，
下载原始 TXT／Markdown／ZIP。两类版本对比均列出新增、删除、修改和未变更
文件，复用会话 Diff 的语法高亮、统一／并排、同步横滚、改动导航与尾部留白。
Context 发布后同 Skill 保留当前／上一版，可回滚；已有冻结引用使更早版本
转为 RETIRED 而非物理删除，旧会话引用保持。文本编辑必须匹配固定 digest，
发布和回滚按 package 加锁，过期编辑拒绝覆盖。无迁移、Runtime／SDK 变更。

验证：能力导入接口 45 项定向回归通过（排除下述 3 项既有 Hook 失败），另
2 项新增资源权限／原生 Skill 目录物化、Context 冻结引用保留回归通过；累计
47 项。浏览器 4 项新包文件用例、10 项相关现有回归通过，随后增强既有 Git
历史用例，确认原会话 Diff 的统一／并排及导航留白通过。类型检查、受影响
ESLint、Ruff、diff 检查通过；人工核对桌面 Diff 与 390px Context 截图。
Alembic 仍唯一 0180_merge_archives_case_rounds head。原 Hook 的规范化、
异步阻断和脚本附件 3 项用例，在修改前 HEAD 的独立源码副本中同样失败；
未扩展本片修改其导入契约。旧 product-flow 综合用例在进入会话前等待已不存在
的“Agent 会话”导航按钮超时，不作为 Diff 验收；实际 Diff 已由增强后的
agent-conversation-schedules 定向用例验证。实现提交时尚未部署，发布验收后补记。
本片无后续开发任务，不推进 Case 切片。

OPS-50 发布验收补记（2026-10-28）：实现提交 ef149e67；先拉取并无冲突合并
远端会话归档修复 801d9c9e，实际固定发布为
 e96c8614368999473bb7844dd28129b321607d7f。合并后 Web typecheck、4 项包文件
交互与增强后的既有 Git Diff 用例共 5 项再次通过。已完成 platform／web 正式
预检、commit-bound 最小上下文构建、linux/amd64 和 OCI revision 核验、回滚
镜像与原日志保留；migration 成功且唯一 head 仍为
0180_merge_archives_case_rounds，同步切换 api、stream-api、worker 与 web。

运行 Platform image ID：
sha256:bbaecde4efa645cbe089f04f34ebafe7c469d66130d8a01785b53972bbaf7228；
Web image ID：
sha256:5917196388e5e9c5adbe6bd4397f68849abf062e6bf05ac47031d987e1865782。
三个平台服务的能力包读取／发布／路由／schema 四项源码摘要均与固定上下文
一致；四服务健康、实际 image 与 revision 通过。公网 HTML、入口静态资源及
包文件工作台 JS／CSS 摘要匹配运行镜像，API 匿名边界通过。首轮资源探针错误
假定 API 客户端字段与包工作台位于同一个 JS chunk，修正为工作台自身标记后
通过，未修改发布代码。服务器侧 Chromium 的前缀登录、Agent／记录深层和根
登录页通过；全新浏览器 API 全部携带部署前缀，根 API 请求为 0。生产验收未
写入能力版本或会话；编辑／发布／回滚交互以受控浏览器及独立测试数据库验证。

platform／web remote-release-finish 均通过；按受管策略保留最近 24 小时上下文、
实际引用和每仓库一个回滚镜像，不扩大清理范围。服务器配置及其他 43 个容器
的 image／StartedAt 保持，Runtime／SDK／既有会话 generation 未替换。未 push，
当前无 CURRENT，本片无后续开发任务。
收尾后再次核对四服务版本、健康、唯一 head、配置与其余容器保护项，均通过。

### CASE-03A 原生工具注册与场景范围读取 — DONE

依赖 CASE-02 DONE。将 CASE-03 按独立授权边界拆为 03A／03B；本片通过正式 MCP
创建字段接入只读场景工具，冻结 version／digest／blob 与 Runtime Manifest，凭据
由服务端绑定当前 round／binding／Runtime／用户并在每次调用重新授权。只读取
目标、阶段路径及资料引用；流程图、草稿和写操作归 CASE-03B，不提前接入事件回访。

实施结果（2026-10-28）：新协调会话经OpenHands正式创建字段接入只读MCP
`flowweave-case-context`／`read_case_context`，按overview、stages和materials读取
当前场景，分页上限50。工具参数不接受用户／场景／轮次／binding／FlowRun身份；
目标、路径和资料引用均由服务端推导，不返回会话配置密钥或平台登录凭据。

新增0181_case_tool_grants，保存当前轮次绑定的凭据摘要、加密凭据和固定version／
digest／blob／hash Manifest，维护用户隔离和强制RLS。每次调用核对有效用户、当前
轮次、Case、binding、原生conversation、Runtime Session及冻结目录版本；旧轮次、
终态、删除与身份漂移失效，暂停仍可读取。binding／round删除由数据库级联回收授权，
保留其他原生历史。已冻结版本不随默认配置变化，凭据仅通过正式Secret Registry注入。
初次配置缺失或包损坏明确失败；新私有配置要求记录在场景设计文档中，不含实际入口。

恢复已有原生会话时重新核对正式MCP配置；缺失时按结果不确定保留原身份供对账。
明确创建失败则删除失败绑定全部能力引用，级联撤销授权；显式重试仍使用原轮次。
现有成功会话和历史执行不被修改，不把文本当成控制协议。本key／入口保持只读，
后续写操作须另行冻结动作能力，不能向旧工具入口静默扩权。

验证：Case配置／动作／协调／HTTP和工具定向回归共122项均通过（跨完整套件与
后补恢复回归）；PostgreSQL升级／降级、非超级用户RLS读写隔离、授权级联回收通过。
用source.lock固定73e3cd8e4d74ff30c9ed794baf72d977800509d7归档在.tmp内建立隔离SDK
环境，验证全部SDK源码、1.54.0包版本、初始MCP发现、真实HTTP工具调用、加密
持久化及原ID／事件恢复后再次调用，未调用LLM。扩展后的共享探针也通过既有历史
MCP与官方客户端两项兼容回归；将原用例硬编码的旧source commit断言改为实际lock。
Ruff、目标Pyright（含public为0）、格式和diff检查通过，唯一Alembic head为0181。

扩展检查另记录1项既有夹具失败：test_resource_deletion_preserves_history_and_hard_deletes_run_dependencies
在直接插入BackgroundTask时未设置owner_user_id，触发NOT NULL，发生在本片逻辑之前；
该用例和归属规则未修改，不据此宣称全仓库通过。初次扩展178项通过、2项外部环境
探针未配置而跳过；随后提供固定SDK环境，两项均实际通过。原CASE-02记录的其他
扩展失败不在本片重复执行或修正。本片未部署、未推送、未升级实际Runtime；下一
可执行切片CASE-03B。提交本片后停止，不自动开始配置与启动工具。

### CASE-03B 流程读取与当前执行副本配置、启动工具 — DONE

依赖CASE-03A DONE。读取授权场景内的流程图、输入输出契约、当前副本与草稿；
通过另行冻结的原生动作能力调用既有服务，仅允许活动阶段当前独立副本的配置、
复制及启动，所有写入使用技术前置条件、乐观版本与持久动作结果。保护源模板和
历史执行，不接入CASE-04资料发布或CASE-05事件回访；业务输入由Agent选择与补充。

CASE-03B实施结果（2026-10-28）：独立冻结`flowweave-case-flows`原生MCP及
`case_flow_tool_grants`授权，不扩权CASE-03A只读key／凭据。新协调bootstrap默认
装配两份冻结能力与独立Secret Registry条目；新授权表强制用户RLS、binding／round
级联撤销，执行时复查当前协调身份。读取工具提供阶段模板／当前副本、冻结图、输入
输出契约、运行时端口扩展、节点状态和草稿；明确白名单投影、50项分页及1MiB上限，
不暴露Runtime清单／物理路径。动作请求限256KiB，仅复制活动模板、配置当前连续
草稿或未启动逐步草稿、启动执行及逐步节点。Case行锁、场景／目标／Run／Snapshot
乐观前置条件和既有编排校验共同保护模板、历史、已启动连续记录及已有NodeRun。
动作入既有CaseControlPlan，保存输入、结果和失败码；同键异载荷拒绝、同载荷重放
原结果，失败显式关联新尝试。配置／复制局部失败以savepoint及对应补偿保留失败
审计，不能误提交部分输入。未接入事件回访、资料授权、复核重跑或跨阶段推进。

验证：Case定向160项全部通过，含37项新增流程工具回归；最后补强新会话同时注入
两份能力／凭据和首次明确失败后的bootstrap重试断言，2项再次通过。真实PostgreSQL
验证复制独立性、配置持久化／回读、并发同键只创建一份、版本冲突持久失败、关联
重试、暂停／终态／身份漂移、源模板与物化节点保护、savepoint补偿、HTTP边界及迁移
升级／降级、非superuser RLS和级联撤销。固定source lock的1.54.0 SDK实际通过四项
探针：只读上下文、流程读取、原生复制、嵌套自动草稿配置；均核对加密持久化、原会话
恢复后的正式调用及写动作幂等，不调用模型。SDK会移除null参数，因此无当前副本
采用可省略字段并在服务端保留严格门禁；未修改OpenHands或推进Runtime基线。

扩展history MCP／连续草稿／逐步端口62项通过、2项失败。两项旧逐步草稿断言只期望
start_node_key，实际还含git_identity:null；在改动前93d079c2隔离副本重跑均复现，
未修改旧断言或声明全仓通过。首轮共享工作树被另一会话尚无迁移的用户模型字段
阻断；最终使用.tmp中的93d079c2加本片精确文件验证副本，未撤销／提交其他工作。
受影响Ruff、format、diff检查通过；新工具／授权／MCP适配／public及savepoint的
Pyright为0，既有service保持39项既有诊断、无新增。独立验证迁移head为0182，
共享工作树另有其他在途0183后继且仍为唯一head；不纳入本片。设计与部署配置要求
见case-space-lifecycle-review.md。未部署、未推送、未发布实际系统能力；下一切片
CASE-04 READY。按仓库规则提交本片后停止。


### CASE-04 产物登记与跨容器授权读取 — DONE

依赖CASE-03B DONE。正式ArtifactVersion登记同事务幂等保存Case＋产物版本引用，
仅接受阶段当前独立执行的producer输出，不以旧OBSERVATION／CASE标签筛选，也不将
模板、普通输入或仅关联运行扩成资料权限。保存阶段／节点／Attempt／正式完成事件来源，
动态投影候选、接受、拒绝、取消、替代状态；新版本与历史执行证据保留，不自动验收。
浏览器新增分页资料API；原生MCP返回含部署前缀的标准产物URL、元数据与安全来源。

新会话另外冻结独立flowweave-case-materials MCP与Secret Registry授权，只读工具
read_case_material提供分页目录及64KiB以内的base64分块。原生凭据也可读取标准
artifact-versions内容GET；逐请求校验用户、Case、当前轮次、binding、目录版本、
Runtime／原生身份和冻结版本，不依赖cookie，不可用于其他平台路由。DB授权后释放
事务再读产物库，核对内容大小／SHA-256，响应no-store；链接保留原URI、不代抓外链。
0185迁移的资料引用／授权表强制RLS，回填当前同用户正式输出；外键RESTRICT及运行
子树删除前置检查保护源文件，删除场景仅释放引用，删除binding级联撤销授权。

验证：105项Case定向测试通过，含六项固定source lock的1.54.0 SDK原生调用及恢复
探针；补充场景启动／配置／暂停／重试兼容性与最终资料回归83项通过，两组有资料用例
重叠。真实PostgreSQL验证去重、分页、状态、版本、越权／撤销、删除保护、内容漂移、
迁移升级／降级、回填、非superuser RLS和级联。现有Dockerfile本地独立测试镜像
内置contract_check通过；另一个不挂载产物目录的Runtime容器通过标准URL与MCP读回
171000字节文件并核对哈希。最初常用镜像源码与锁不符被正确拒绝，使用单独测试标签
构建匹配版本后通过，未覆盖常用镜像或替换会话。新增边界Pyright为0，受影响Ruff／
format／diff检查通过，唯一Alembic head为0185_case_materials。配置契约见场景设计
文档CASE-04节。没有真实模型、生产发布、系统能力发布或Runtime replacement；事件
回访与自主跨阶段闭环仍待后续。当前NONE，下一CASE-05 READY；独立提交后停止。

### OPS-51 流程与能力列表整行单击勾选 — DONE

依赖 OPS-50 DONE。按用户两张截图，流程列表的名称、状态与行空白区域
单击切换复选框，并继续切换画布预览；双击名称仍进入编排，第二次 click
不重复翻转选择。复选框、行菜单与菜单操作沿用各自交互，不冒泡误选。
能力仓库的说明、来源文件、大小、版本、时间、引用、依赖状态及行空白
单击均切换该能力勾选；名称查看／编辑入口、复选框、下载及门户菜单
独立处理，系统内置能力仍不可选择。键盘 Space 继续使用原生复选框。
本片仅 Web 行交互，无样式、迁移、后端或 Runtime 变更。

验证（2026-10-28）：3 项 Chromium 定向回归通过，覆盖流程单击／取消、
预览、双击编排与返回、菜单／进入编排不误选，以及六类能力逐单元格勾选
和取消、原生复选框单次切换／Space、内置能力禁选、菜单隔离、批量删除与
Context 名称打开包查看不误选。Web typecheck、受影响 ESLint、diff 检查
通过。首次借用流程综合用例在原有画布拖动断言失败，尚未到达新增选择
断言；保留原用例，改用独立行交互用例验证本片，不宣称画布拖动已通过。
并行 CASE-03A 已加入未提交 0181_case_tool_grants，工作树 Alembic 唯一
head 为该 revision；未将其纳入本片，也未运行迁移。实现已完成，未部署，
无后续开发任务；保留其他会话的 CURRENT 与工作树修改。


### OPS-52 Diff 行内精确差异叠加高亮 — DONE

依赖 OPS-50 DONE。按用户 IDEA 参考效果，统一和并排 Diff 保留整行浅红／
浅绿底色，再对配对替换行中的实际删除／新增字符叠加深色背景。同一行
多处修改分别标记；数字尾部追加只标新增后缀，空白修改保留真实范围。
能力包版本、Git 提交／工作树、会话文件改动共用字符范围和语法渲染器。
沿用现有替换块配对与 Git hunk 边界，不跨 hunk 配对，不为纯新增／删除
的未配对行额外推断差异。Unicode code point 比较后返回 UTF-16 范围，
避免拆开 emoji；超大替换中段超过 250000 对字符时退化为有界中段高亮，
保留共同前后缀。highlight.js 输出只遍历解码后的文本节点插入安全 span，
保留语法 token、HTML 实体和完整原文，不对着色 HTML 做字符串截断。
未改动既有 Diff 导航、底部定位留白与统一横向滚动机制。

验证（2026-10-28）：7 项定向 Playwright 通过，包括能力包原版本对比、
新增行内样式回归、Git 历史入口、正式 FileEditor 事件的工作区文件审查，
以及三项字符范围／Unicode／超长文本／hunk 隔离测试。能力包与两类会话
Diff 均验证统一／并排效果；覆盖 1123 → 1123123、同一行分散修改、中文、
emoji、缩进／制表符、HTML 特殊符号及嵌套语法颜色，截图人工核对通过。
Web typecheck、受影响 ESLint、git diff --check 通过。仅 Web 变更，无迁移
或 Runtime 修改；并行 CASE-03A 的未提交迁移及其 CURRENT 保持独立。
实现已完成，未部署；无后续开发切片，发布按用户后续指令执行。


### OPS-53 插件市场全高列表与多选导入 — DONE

依赖 OPS-48 DONE。按用户截图移除导入 Plugin 弹窗底部的选中插件详情，
列表使用内容区剩余高度并独立滚动，搜索、分页与操作栏保留可见；每页
由 6 项扩至 10 项，并移除通用 modal footer margin 造成的额外留白。
整行以 checkbox 语义切换选择，点击内容／方框或键盘 Space 均可选中与
取消；跨搜索、分页保留完整选择，页脚和导入按钮显示已选总数。

批量导入复用正式 Marketplace resolution 与 publish API，按当前选择
逐项准备、轮询及发布，每个成功项立即刷新能力列表并移出待导入选择，
本弹窗内标记已导入，避免重复发布。单项失败不阻止后续选中项；失败项
保留勾选，重试复用该项 READY/PENDING resolution，FAILED/EXPIRED
重新准备。Git 固定来源与 ZIP 入口继续保留。异步步骤逐次校验现有
组件请求代次；关闭后不自动发布迟到的准备结果或继续处理剩余队列。

验证（2026-10-28）：plugin-import.spec.ts 全部 9 项通过，覆盖目录加载
与重试、搜索／分页、多选／取消／Space、跨页选择数量、批量发布、部分
失败后仅重试失败项、关闭后停止剩余队列、Git 固定提交与目录、发布
重试复用、ZIP 入口，以及 1440/390px 和低高度布局。截图检查确认详情
已移除、列表占满可用内容区；Web typecheck、受影响 ESLint 和 diff 检查
通过。初次新增关闭队列用例被页面已有成功提示遮住重新打开按钮，按其
正式“关闭成功提示”入口处理后全套通过，未通过强制点击绕过真实交互。
本片只改 Web，无迁移或 Runtime 修改；并行 CASE-03A 的 CURRENT 与
工作树变更保持独立。实现已完成，未部署；无后续开发切片。


### OPS-54 会话管理紧凑布局与记录视觉重心 — DONE

用户要求会话管理参照此前列表简化、突出记录。本片将标题、当前工作区、会话数
和刷新移入右侧约46px单行页头，搜索、未归档／已归档分段、活动时间、包含置顶／
未读和删除收为紧凑工具栏。去掉独立大统计卡、筛选标签行及批量操作横栏，全选
移入表头，选择数量与按钮分页固定底部；原有跨全部匹配结果的选择语义保持。
会话名称加深、日期／状态降为辅助信息，行高约44px，整行点击勾选，原生复选框
及恢复按钮独立处理。保留工作区恢复、会话恢复、截断500项提示和永久删除确认、
100条顺序分批、失败后保留剩余选择及运行会话跳过；读取失败增加重试、恢复失败
明确显示，时间下拉外部点击／Esc关闭。工作区目录与表格独立滚动，表头固定、翻页
复位表格滚动；仅会话管理宿主覆盖工作台640px最小高度，短屏不会裁掉分页。

验证（2026-10-28）：8项Chromium定向回归通过，包含原有4项分页／115条分批删除／
500条中途失败重试／末页删除回退，新增1项紧凑布局与筛选／归档恢复／行勾选、
键盘Space、跨页选择、真实滚轮与固定表头／分页、1024／1440／1920宽度及600px
高度几何验证，以及3项Agent导航、设置返回与草稿恢复。初次短屏检查发现外层
工作台min-height挤出分页，修正限定宿主后通过；表头测试改为检查实际sticky的th，
不检查随内容滚走的thead。截图人工核对通过，使用受控API，没有真实业务删除。
Web typecheck、受影响ESLint与diff检查通过。本片仅Web，无后端／迁移／Runtime变更；
保留并行CASE-03B的CURRENT及其他工作树改动。工作树Alembic唯一head为
0182_case_flow_tools，不把未提交迁移纳入本片。沿用当前会话部署授权，仅发布
本片固定提交Web，结果完成后补记；本片无后续开发切片。

OPS-54 发布验收补记（2026-10-28）：正式部署Web提交
`7e5a1b52bbfa55b485cd4be818def4afe95be204`，预检和commit-bound最小上下文prepare
通过，源归档SHA-256为
`738686676cea973c7193a8916a7e1c6ca88eea54fd264e793640a54b7128578b`。
实际linux/amd64 Web image ID为
`sha256:17140df71cb0c54b90e7f2758b88f1a08e9f35e9e54cf73ecf3372f75cc041db`，
OCI revision一致。保留旧日志与回滚镜像后仅recreate Web；健康、版本和服务器
配置摘要核对通过，其他47个容器的image／StartedAt保持，无迁移或Runtime替换。

公网HTML、入口资源及会话管理JS／CSS两个模块摘要匹配运行镜像；服务器侧
Chromium前缀登录、Agent深层与根登录通过，API匿名401边界及新浏览器前缀请求
验证通过，根API请求为0。生产验收没有恢复／删除业务会话；认证后的列表筛选、
恢复和删除行为由前述8项受控浏览器回归验证，不冒称生产已登录交互验收。
Web remote-release-finish通过，精确回收5个超过24小时的受管旧上下文及1个可
回收历史image ID的tags，保留近期上下文、全部实际引用和每仓库一个不同回滚
镜像；没有清理共享BuildKit、卷、Workspace或数据库备份。收尾后Web版本、健康、
服务器配置及其他47个容器复核通过。并行CASE-03B与能力市场工作树保持独立，
仅从固定提交构建Web；未push，本片无后续开发任务。


### OPS-56 统一市场源与 skills.sh Skill 搜索导入 — DONE

依赖 OPS-53、CASE-03B DONE；0183_user_market_sources 顺接已提交的 0182。
Plugin 与 Skill 在能力仓库和各自导入弹窗共用市场源管理；默认 OpenHands
明确显示 https://github.com/OpenHands/extensions.git，Skill 默认显示
https://skills.sh。内置源身份固定、可停用，自定义源可新增、编辑、删除，
支持 Plugin Git 市场与公开 GitHub Skill 仓库、分支／标签／固定提交及
仓库内目录。当前用户的 users.market_sources_json 保存配置，更新带内容
revision 乐观锁和用户行锁；来源选择只能使用该用户启用且类型匹配的源。

Skill 使用官方 CLI 同样的公开 /api/search；版本化 /api/v1 的 OIDC 不是
此入口的前置条件。不假定可枚举完整 skills.sh：至少两字符搜索，最多50项，
失败明确可重试或切换 Git 源。Git 来源可空词浏览。多选／再次点击取消、
Space、跨搜索选择、部分失败保留选择并仅重试失败项；切换来源清空选择，
关闭／切换后的迟到搜索或校验不继续自动发布。保留 ZIP 与 Plugin Git 入口。

下载在 DB 事务外进行，HTTPS GitHub codeload 限定来源、拒绝重定向和凭据，
Git HEAD／分支／标签解析固定40位提交；ZIP受压缩／展开／条目数量限制且
不落地解压。导入唯一匹配的完整 Skill 目录、参考资料及脚本，选中目录内
符号链接拒绝，不跟随仓库其他位置的链接；确定性 ZIP 复用原有校验、临时
存储、导入凭证和发布流程。CapabilityImport.preview_json.source 持久记录
市场、仓库、固定 commit、目录和 content hash，不污染 Runtime config。

验证（2026-10-28至29）：PostgreSQL真实空库全迁移至0183，市场与既有
Plugin后端26项通过；Plugin/Skill Playwright15项通过，含用户配置、来源
切换、过期搜索、取消勾选、批量部分失败及关闭队列，390px／短屏布局。
真实公开 react 搜索返回48项，vercel-react-best-practices固定至提交
1a2c79d4e6c4a2283dc2c614b6538cbe1ed5ca62，完整76文件94229字节通过
正式Skill包校验；另有用户隔离、乐观锁冲突、不可篡改内置源、禁用源、
恶意URL／路径／所选符号链接拒绝及确定性来源记录测试。Web typecheck、
受影响 ESLint、Ruff、production build、Diff定向回归及 diff检查通过。
工作树并行设置界面变更保持独立，未提交进本片。实现完成；按用户授权继续
从已提交版本执行platform/web部署，不开始后续开发切片。


### OPS-55 终端环境、认证与模型管理统一左右分区 — DONE

三个设置页共用紧凑资源列表／详情布局。左侧名称、摘要与状态支持搜索、每页20项
按钮分页及独立滚动，右侧标题与主要操作固定，详情和数据表独立滚动。移除大面积
资源卡片和重复页头说明；原有风险／匹配说明折叠保留，资源为空或读取失败明确
提示并可重试，删除／筛选导致列表缩小时回到有效分页。

终端环境保留新建、隔离终端、从最新READY版本创建草稿、继续配置、隐藏后原连接
恢复、发布选项及进度、停止、环境删除与引用保护。版本历史改为完整表格，展示
版本说明、能力、摘要、状态、时间、运行引用与受保护删除；工具版本全部可查看。
认证管理保留三类认证、路径／子域匹配、创建／编辑及单项／批量删除；详情只展示
已保存状态和原有脱敏提示，既有Secret与用户名不回填，编辑留空仍保留服务端值。
模型管理保留API Key／Anthropic／Codex OAuth、协议选择、模型发现、启用和默认项、
编辑／删除／全模块批量删除、连接测试、上游用量、设备码登录／检查／断开。模型
表格展示启用及停用项，测试反馈与用量仍按provider隔离。认证全选保留当前页语义，
模型全选保留跨页全部服务语义；左侧复选框与详情选择互相独立。

验证（2026-10-28至29）：8项Chromium设置页回归全部通过，覆盖三个页面的选择、
搜索、空结果、按钮分页、1920／1440／1024与600px高度下固定布局和真实滚轮、
认证Secret留空保存与Token新增、认证跨页批量删除、模型测试与用量隔离、完整模型
列表、协议／发现／默认项、Codex登录／模型刷新／断开、版本引用保护与单版本删除。
另用原product-flow六项终端用例的临时验收副本，适配当前账户菜单入口并注入受控
登录，6项均通过：新建内部镜像边界、发布进度、IME独立Enter提交、终端隐藏后保持
连接、停止配置会话后重试删除、被FlowRun引用时保留配置会话。没有改写既有终端
协议或执行真实业务删除。旧模型十二卡用例改为十二条列表及唯一详情，保留覆盖。
首轮新增用例的控件定位沿用可见文字，实际可访问名称为外层label；按正式名称修正。
OAuth自动发现沿用既有effect生命周期，验收按至少一次及显式刷新增加调用数判断。
Web typecheck、受影响ESLint和diff检查通过，三个页面截图人工核对通过。

本片仅Web，无API／迁移／Runtime变更。并行Case和能力市场修改保持独立，不纳入
本片；工作树Alembic head及任务状态提交前单独核对。沿用本会话的受管服务器部署
授权，仅发布固定提交Web，实际验收结果完成后补记；本片无后续开发任务。


### OPS-56 发布验收 — DONE

2026-10-29按用户授权从fc7f192e5151506b9e65ed45492f0a1eef307423执行
正式platform与web双预检、remote-release-prepare最小上下文、linux/amd64
镜像构建和revision核验。迁移从0180完整执行至0183_user_market_sources，
退出0；同commit同步recreate api、stream-api、worker、web，健康及readiness
通过。服务器配置hash保持，43个受保护容器的image／启动身份保持。
本次Web已包含OPS-51整行勾选、OPS-52行内Diff深色标识、OPS-53全高多选
Plugin导入及此前已提交Web功能；后续并行OPS-55提交不混入本次固定上下文。

实际部署API以正式登录验证市场源GET、两项内置URL和身份、无鉴权401；
skills.sh公开react搜索返回48项，完整76文件的Skill校验通过并保留固定
commit、目录、content hash。仅生成受现有TTL回收的临时校验记录，没有
向实际用户能力库发布测试条目；验收登录通过正式logout关闭。迁移列为
非空JSON，现有用户均完成默认回填。公网前缀首页、Agent深层路由、市场
源API认证边界、入口与市场／Diff模块静态资源SHA验证通过。三个真实
Chromium页面完成登录hydration，fresh context无错误根路径API请求。

platform与web均已执行remote-release-finish并通过健康／版本门禁和受管
保留策略。上线commit为fc7f192e；此收尾提交只补发布记录和同步现有能力
模块E2E对“导入Skill”及统一源管理按钮的断言，不含新产品代码，故不再
发布一次。该定向用例1项通过；本片累计市场/Plugin15项、Diff5项、模块
菜单1项浏览器回归通过，后端26项通过。实现与发布均完成，无待部署项。

OPS-55 发布验收补记（2026-10-29）：正式Web部署提交
`c049c166352fce43093d69ba372327d6342645f5`。预检和commit-bound最小上下文prepare
通过，源归档SHA-256为
`2548275434526a994c7038036260d0c3872d1885b32d9d1e9c264d25ebb9a96e`；
实际linux/amd64 Web image ID为
`sha256:ae5bbc184dbd8138eb5495e4a2d3bdb02a9b5c99e4ccce38fc265c297cbae218`，
OCI revision一致。首轮切换前检测到并行OPS-56已更新Web，旧容器ID门禁拒绝切换；
核对OPS-56提交为本片祖先且API／Web已同为该版本后，保护其他47个容器不变，
保留最新线上Web的日志及回滚镜像并重新建立本次原容器基线。并行收尾同时回收
尚未激活的本片镜像tag，保留诊断后从同一固定上下文通过缓存重建，镜像ID保持
一致，再次通过门禁后仅recreate Web。未将旧版本覆盖到新的服务或配置上。

实际Web版本与健康、服务器Compose／env摘要及其他47个容器image／StartedAt
复核通过。公网HTML、入口资源及三个管理页JS／共享CSS共4个模块摘要与运行镜像
一致。服务器侧Chromium前缀登录、Agent深层与根登录、API匿名401边界及全新
浏览器前缀API请求通过，根API请求为0。生产验收没有创建／编辑／删除环境、认证
或模型，也未登录真实Codex；这些交互以14项受控浏览器回归验证，不冒称生产
已登录管理操作验收。本片无API／Worker重启、迁移或Runtime replacement。

Web remote-release-finish通过，精确回收2个超过24小时的受管旧上下文及1个可
回收历史image ID的tags；保留近期上下文、全部实际引用及每仓库一个不同版本
回滚镜像，不清理共享BuildKit、卷、Workspace或数据库备份。收尾后Web版本、
健康、服务器配置及其他47个容器再验通过；未push，本片无后续开发任务。

### OPS-57 操作菜单按浏览器边界翻转 — DONE

2026-10-29按用户截图修正工作区／会话操作菜单越过视口的问题。新增共享
`ViewportPopover`，首帧按菜单实际尺寸定位：下方不足时整菜单向上展开，
右侧不足时向左展开，并保留8px视口边距。菜单通过body portal避开侧栏／列表
的overflow裁切；短窄视口限制可用宽高并允许菜单内部滚动。resize、捕获阶段
scroll、visualViewport变化和菜单／元素锚点的ResizeObserver均重新定位，
不再使用固定菜单高度估计。空间过小无法容纳一项时使用视口兜底。

复用于工作区操作、会话右键菜单、工作区文件菜单、两种终端菜单、排队消息、
能力／组合行操作、流程行操作、账户设置、自定义启动选项列表和选中文本工具栏。
排队菜单保留优先向上展开；portal后的外部点击、Escape、焦点、键盘选择和
菜单动作同步适配，排队菜单样式解除祖先选择器依赖。原本占据侧栏布局空间的
定时任务筛选保留内联展开，未改成覆盖任务的浮层。

14项定向Chromium回归通过，涵盖工作区右下角翻转、窗口缩放、菜单内容增长
与末项滚动；会话菜单两个角和260×160短窄窗口；账户短窗口；能力表滚动；
流程进入编排；排队菜单点击外部与编辑；目录三项菜单、终端完整命令列表；
原会话配置、组合菜单、自定义选项键盘与侧边提问文本引用。工作区边界截图
人工核对通过。启动选项旧用例在提交后缺少FlowRun详情等正式读取的模拟响应，
本片补齐后完整通过；product-flow排队菜单的定位同步改为portal可访问名称，
并将其旧的不存在的boundingBox.bottom/top断言改为真实y/height。

Web typecheck、受影响源码及E2E的ESLint、production build、git diff检查通过。
Alembic仍为唯一0183_user_market_sources head，任务表无CURRENT。本片仅Web，
无API、迁移、Runtime或服务器配置变更；本次尚未部署，无后续实现切片。

### OPS-58 工作区与会话归档一致性及即时列表更新 — DONE

2026-10-29按用户截图修正归档关系。工作区归档在锁定目录及其所有版本下的正式
会话后，先完整验证未归档会话已停止，再原子写入工作区及会话的归档时间；保留
既有归档时间，重复调用可修复旧目录中漏归档的会话。工作区恢复整批恢复其中
会话；单条会话恢复仅恢复该条及父工作区，其他会话保持归档。临时侧边会话不
参与正式会话的批量归档。新增0184数据迁移，将历史已归档工作区中的正式会话
同步为归档，限定相同workspace及目录版本关联，保留既有会话归档时间；沿用
受治理RLS bypass并恢复原设置。迁移降级不逆转用户归档状态，不接触原生会话、
文件或持久数据。

侧栏成功归档后直接更新所有已加载分页与置顶缓存，排除活动投影中的归档项，
并保留本地成功归档记录防止迟到列表重新插入。归档当前会话或工作区后回到
主页，未归档根会话保持可见。会话管理内恢复通过显式回调解除同一工作台实例
的本地隐藏记录，同步刷新目录、正式会话和活动投影，完整往返无需刷新页面。
工作区归档被运行态拒绝时保留全部列表并显示错误；修复原先使用固定错误scope
导致该错误不可见的问题。会话管理删除缓存同步补全包含归档筛选条件的查询键。

恢复工作区复用产品确认弹窗，说明整批恢复范围，取消不发送写请求。选择已
归档工作区时自动切换已归档筛选。归档状态和最后活动时间均复用自定义
LaunchOptionMenu，支持方向键、Home/End、Enter、Escape、焦点恢复及视口边界
约束；根AGENTS.md明确禁止产品选择器使用原生select/option及浏览器默认下拉。

验证：6项PostgreSQL后端定向测试通过，涵盖跨目录版本归档、运行态批次拒绝且
零部分写入、单条恢复父目录且保留其他归档、整批恢复、重复操作、旧数据迁移
及现有会话管理根/目录隔离与运行态删除跳过。9项Chromium回归通过（会话管理
6项、agent-conversation-schedules归档专项3项），覆盖分页和置顶/活动即时移除、
同一工作台归档恢复往返、单条恢复、确认取消、恢复失败保留数据、键盘筛选及
既有批量删除。截图人工核对通过。Web typecheck、受影响TS/TSX与E2E ESLint、
production build、Python源文件及迁移Ruff、git diff检查通过。后端测试文件既有
5处超长行未改动，其余Ruff规则通过。唯一Alembic head为
0184_cascade_directory_archives；任务表无CURRENT。本片含Web、API与数据迁移，
无Runtime及服务器配置变更；尚未部署，无后续实现切片。

### OPS-59 终端环境历史版本列表与批量管理 — DONE

2026-10-29按用户要求将终端环境右侧改为铺满内容区的历史版本表格，移除重复的
摘要指标和最新版本命令标签。保留左侧环境切换、新建、环境删除、配置终端与
发布生命周期。紧凑表格展示版本说明、状态、发布时间、运行引用与命令数量，
表头固定、表格独立滚动、每页20项按钮分页，并支持版本、说明、状态及能力搜索。

每个READY历史版本均可直接创建配置草稿，向现有服务端正式传入该版本的
base_version_id；存在配置会话时保留继续配置／发布入口并禁用新草稿。
创建成功先写入正式setup缓存再打开终端，避免旧active_sessions快照令终端
立即关闭。版本名称和详情按钮打开独立详情弹窗，按所选版本的不可变manifest
展示命令原始探测结果、来源、镜像摘要、构建平台及Runtime provenance。
认证页明确标注历史发布未记录认证清单，不能据此判断镜像包含哪些认证，
也不将当前平台凭据当作历史镜像内容；未新增认证扫描或伪造认证明细。

行点击选择，详情与草稿按钮独立操作；跨页多选与全选匹配项支持批量删除。
前端跳过被引用、发布中及当前草稿基础版本，服务端继续负责锁定与完整引用
复核。逐项删除继续处理个别失败，成功项立即从缓存移除并校正页码，失败项
保留选择供重试，引用冲突按运行、快照、配置会话、验证和MCP认证分类说明。
详情分类支持方向键、Home/End，弹窗支持Escape及点击遮罩关闭。

验证：Web typecheck、定向ESLint、git diff --check通过；4项新版本管理测试及
7项既有settings-management测试通过，另6项原终端流程定向回归通过，共17项。
覆盖三种宽度、独立滚动与固定分页、历史版本草稿、配置会话互斥、选中版本
命令与未知认证、跨页删除及引用冲突重试；终端回归涵盖新建边界、发布重开、
IME输入、隐藏保留连接、删除重试与运行引用保护。截图人工核对通过。
本片仅Web，无API／迁移／Runtime变更；工作树中的CASE-04属并行既有任务，
保留其CURRENT及唯一0185_case_materials Alembic head，不纳入本片提交或发布。
本次Web发布待完成后补记验收，不自动开始后续功能。

#### OPS-59 Web 发布验收

2026-10-29沿用本会话受控服务器直接发布授权，将
`1a87c62e69f7b7bb8b464edad3329bf6d2cc360d` 的commit-bound最小Web上下文发布。
正式web预检通过；源归档SHA-256为
`dd3ee1d5a243fb11e84cd1a4b20e40914b05cfc903b4d82c14d8153d5052088a`。
linux/amd64镜像ID为
`sha256:1484b8537c5eaa13d13970a97727a3295165cafa0cf8867f4d4a1de3eb3c5070`，
实际运行镜像revision与目标提交一致。切换前保留回滚镜像与Web日志，仅定向
recreate Web；服务器Compose/env哈希及其余47个既有容器镜像和启动时间不变。

公网入口及Agent深层路由HTML与运行镜像逐字一致，两项入口资源和三项匹配
历史版本列表标记的JS/CSS资源SHA-256一致；两个前缀API鉴权边界为401。
远端全新Chromium实际渲染FlowWeave登录、Agent深层路由与根登录页通过，
Network确认只使用部署前缀下的auth/me请求，根路径API请求为0。认证后版本
管理交互使用本地受控模拟数据的17项定向回归验收；未对真实历史版本执行
新建草稿或删除。历史认证清单未记录的限制保持明确展示，不能声称已完成
镜像内认证扫描或明细识别。

remote-release-finish通过，无超过保留期的受管上下文候选；保留最近24小时
上下文、实际引用及每仓库一个回滚镜像。收尾后Web版本、健康、配置及其余
47个容器再验通过。未发布并行CASE-04后端／迁移，未push；本片无后续开发任务。

### OPS-61 环境版本详情滚动修复与运行引用 — DONE

2026-10-29按用户截图修复详情弹窗滚动时内容穿过表头上方的问题。详情外层仅
负责弹窗布局，命令表与运行表各有独立无顶部内边距的滚动区，thead整体吸顶，
说明、分类和底部操作保持固定。40项多行长命令输出的滚动及截图核对通过。

点击版本记录任意内容区直接查看详情（含受引用保护的记录），支持行聚焦后
Enter／Space打开；复选框仅选择，草稿／删除操作独立。删除重复的详情图标按钮，
缩减操作列宽度；移除环境主页面凭据风险说明，并移除认证页的风险提醒段落。
认证清单尚未记录的事实仍保留，未伪造历史镜像内容。

新增按环境版本查询运行引用的分页读取接口，校验环境与版本归属，按创建时间
倒序及ID稳定排序，包含顶层FlowRun及子运行；复用现有共享顶层与用户私有子
运行可见性，列表与总数遵循同一权限，不读取Runtime或完整运行详情。参数约束
page>=1、page_size为1至100。详情增加运行引用分类，按需读取，每页20项按钮
分页，展示运行名称、ID／编号、逐步／连续及子运行类型、状态和创建时间；
请求可取消，失败显示重试入口。仅展示正式FlowRun引用，不将镜像版本引用
误称为所有物理容器当前均在运行。

验证：Web typecheck、定向ESLint、Python Ruff及git diff检查通过。14项Chromium
定向回归通过（版本管理7项、原设置管理7项）；3项PostgreSQL定向回归通过，
覆盖子运行、分页、跨版本排除、私有子运行隔离、共享顶层可见性、版本归属、
参数边界、鉴权与原运行引用删除保护。初次失败为测试数据将其他用户的顶层
共享运行误当私有、跨用户种子未使用测试bypass及StrictMode取消首请求令
一次性失败夹具恢复；修正夹具后通过，未降低生产权限规则。长命令与运行
分页截图人工核对通过。

本片含Web与新增只读API，无迁移或Runtime变更；本地并行CASE-04的唯一
0185_case_materials head及其CURRENT状态保持不变，不纳入本片提交／发布。
发布使用已提交的0184迁移链；继承已提交OPS-60会话归档筛选修复。发布验收
待补记，无后续实现切片。

#### OPS-61 Web／Platform 发布验收

2026-10-29沿用本会话受控服务器直接发布授权，正式web／platform预检通过，
从`ec6f8746e1291d2c013ec0fa0ab9010cc353dd6c`的受管最小上下文发布。
Platform源归档SHA-256为
`33fc7bf186a4c80d4f6f85d31517b4011f9f59df779ab1ff56fd9588ce583224`，
Web源归档SHA-256为
`8b74a857fbdf2cf7a52bb83140db4b063acf4d64215a97bc8c3d8db490dfcf7a`。
linux/amd64的Platform镜像ID为
`sha256:c277594218c8b4b38f9eeecf3d1e8e304c5dbcba9d692dcda2d70b7aa3de84fb`，
Web镜像ID为
`sha256:70130b09a1a59f113b8b8e62540aff05705319a438200a5dd0292698799e6d02`。

首次切换因OPS-60并行Web发布改变容器身份而在任何激活／迁移前停止；只读
确认新线上revision为本片祖先`1868ee8ab3ba3b04ab1cc1f8a769c68eb1982b2c`，
其他服务、43个保护容器和配置哈希不变。保留原盘点，并为最新Web补充回滚
镜像及日志后更新Web盘点。本片已包含OPS-60修复，未覆盖其行为。

正式migration入口退出0，Alembic保持0184_cascade_directory_archives；随后仅
同步recreate api、stream-api、worker、web。四项运行镜像revision、linux/amd64、
健康／readiness与Web HTTP验收通过。服务器Compose/env哈希及其余43个既有
容器镜像和启动时间保持不变。Runtime Provider与运行容器未重建，未发布并行
CASE-04迁移、源码或本机未提交内容。

公网HTML与Agent深层路由匹配运行镜像，两项入口资源及三项匹配版本详情／
运行引用模块的JS/CSS资源SHA-256一致；两个前缀API鉴权边界为401。全新远端
Chromium实际渲染平台登录、深层路由和根登录页通过，Network确认使用前缀
API，根路径API请求为0。实际API镜像内以只读数据库事务调用正式版本引用
读取：3个已有被引用版本、25条首屏运行引用及1次第二页读取通过，核对所有
返回记录确实引用所选版本且分页无重复，正式GET路由已注册。未对线上版本
执行创建草稿、删除或其他业务写入；认证后的UI交互以本地受控数据回归验收。

platform与web的remote-release-finish均通过，精确回收2个超过24小时的受管
旧上下文，保留近期上下文、实际引用及每仓库一个回滚镜像；不清理共享BuildKit、
卷、Workspace或数据库备份。收尾后四项版本、健康、0184数据库head、服务器
配置和43个保护容器再验通过。未push；本片无后续开发任务。

### OPS-62 已暂停容器的终端入口禁用视觉 — DONE

2026-10-29按用户截图修复流程运行目录中终端入口已禁用但外观仍像可点击按钮
的问题。运行目录操作按钮增加局部禁用样式：灰色文字／背景／边框、降低透明度
和禁用鼠标指针。终端入口同时要求正式runtime_status为ACTIVE、write_available
为true且当前运行无暂停／恢复请求；暂停、准备中与操作中保持禁用，并用title
说明恢复或等待就绪。保留既有暂停／恢复容器、确认与正式服务端调用契约。

Web typecheck、受影响源码／E2E ESLint与git diff检查通过。既有暂停／恢复
Chromium用例补充终端入口断言后通过：ACTIVE可用、STOPPED置灰并阻止打开、
STARTING继续禁用、恢复ACTIVE后重新可用。截图人工核对通过。本片仅Web，
不修改API、数据库迁移、Runtime或实际暂停／恢复线上容器。工作树中并行
CASE-04资料及0185迁移不纳入本片；任务状态沿用原记录。发布验收待补记，
无后续开发切片。

#### OPS-62 Web 发布验收

2026-10-29沿用本会话直接发布授权，正式web预检与最小上下文准备通过，部署
`9fc47bbf7e5f572b03c055a4f89390469e2b263d`。源归档SHA-256为
`734ed535aefe310904d3f0b592f3385bfca46fad54c3a023e7e7ffa29595b39b`，
linux/amd64镜像ID为
`sha256:491f61e45170e3662cf1834f9a60d4bba41777d98ae13b256fce4a267749daf6`。
保留切换前Web回滚镜像及日志，仅recreate Web；运行revision与目标提交一致，
健康、服务器配置哈希及其余47个既有容器镜像和启动时间核验通过。

公网入口／Agent深层路由HTML与镜像一致，两项入口资源及含本次禁用提示与
CSS的两项模块资源SHA-256一致。全新远端Chromium实际加载平台登录、深层
路由和根登录页通过，两个API鉴权边界为401，Network确认使用前缀API且根
路径API请求为0。终端暂停／恢复交互及置灰效果以本地受控回归验收，未在
线上操作实际容器暂停／恢复。

remote-release-finish通过，无超过保留期的受管上下文候选；保留最近24小时
上下文、实际引用及每仓库一个回滚镜像。收尾后版本、健康、配置及47个保护
容器再验通过。无API／迁移／Runtime发布，未push，本片无后续开发任务。

### OPS-63 Skill／Plugin 市场与 ZIP 导入分离 — DONE

2026-10-29按用户要求撤下能力列表工具栏的统一市场源管理入口。Skill和Plugin
各自提供独立市场入口；“导入 Skill／Plugin”只选择对应ZIP文件，沿用原有
大小限制、服务端校验、预览确认及正式发布链，并在前端拒绝非ZIP扩展名。
市场弹窗移除ZIP切换项，重命名为SkillMarketDialog／PluginMarketDialog，
保留搜索、多选、分页、部分失败重试、关闭后停止剩余队列及Plugin固定Git
提交／目录导入功能；导入后的不可变能力与现有版本不作改写。

市场源管理仅在各市场中进入，按Skill／Plugin过滤展示与编辑；新增源自动
固定所属类型，不再提供跨类型下拉。内置来源以紧凑列表展示固定名称／地址，
允许自定义开关启停；自定义源可编辑名称、地址、版本、目录或从待保存列表
删除，取消仍保留原服务端配置。编辑区仅展开当前项，内容独立滚动，头尾操作
固定。来源选择复用LaunchOptionMenu／ViewportPopover，支持键盘、Escape、
外部点击和边界定位；管理页使用自定义switch，无原生select／option或复选框。

沿用现有按用户存储和校验的来源接口，避免迁移已有配置。保存前重新读取
最新快照，仅替换本类型来源并保留另一类型的新改动；同类型内容已变化则
显式提示重新加载，不能覆盖；仅另一类型引发的revision竞争允许重读并有界
重试一次。复用原服务端来源合法性与乐观锁，不引入平台私有导入链或更改
OpenHands治理边界。

验证：Web typecheck、受影响TS／TSX与E2E ESLint、git diff检查通过。20项市场
Chromium回归及1项能力模块入口回归通过，共21项，覆盖Plugin Git／目录／
批量导入、Skill搜索／完整技能发布、ZIP专用入口及确认、两类来源列表隔离、
自动类型、跨类型新修改保留与一次冲突重试、同类型竞争拒绝／重新加载、
删除后取消、键盘选择及1440／390宽度。来源管理桌面／窄屏截图人工核对通过。
本片仅Web，无API／迁移／Runtime更新；保留已提交CASE-04源码但不发布平台。
发布验收待补记，无后续实现切片。

#### OPS-63 Web 发布验收

2026-10-29沿用本会话直接发布授权，正式Web预检及受管最小上下文准备通过，
发布`667f61fba5c4c8f4b5369ba23c31708c3f6461c9`。源归档SHA-256为
`87211d7f5c9252c432d44c4ad8b334fe6b20b4eadb3ba2810e325a46915b3d64`，
linux/amd64镜像ID为
`sha256:61d1a8d1e3e2b72e846f9d5595c5f06d632ed5063c847dd1465d8e5c3c9fd60f`。
保留旧Web回滚镜像与日志，仅recreate Web。实际revision与提交一致；服务器
配置哈希及其他47个既有容器镜像和启动时间保持不变。

公网入口／Agent深层路由HTML匹配运行镜像；两项入口资源及三项匹配独立
市场源、ZIP专用入口和新列表样式的JS/CSS资源SHA-256一致。全新远端Chromium
实际加载平台登录、Agent深层路由和根登录页通过；两个API鉴权边界为401，
Network确认只使用前缀API、根路径API请求为0。认证后的市场配置及导入交互
以21项本地受控回归验收，未修改线上用户市场源或实际导入能力。

remote-release-finish通过，精确回收1个超过24小时的受管旧Web上下文，保留
近期上下文、实际引用及每仓库一个回滚镜像。收尾后Web版本、健康、服务器
配置和47个保护容器再验通过。沿用现有来源接口和数据，无API／迁移／Runtime
发布，未push；本片无后续实现切片。

### OPS-64 Skill 热门首屏与 Plugin 后端分页 — DONE

2026-10-29按用户要求为Skill市场增加默认首屏：skills.sh空查询读取其公开
累计安装量排行榜第一页，按原始排行选取前20个可通过既有GitHub治理链导入
的条目；展示真实安装量，搜索特定技能后清空查询可返回热门。自定义Skill Git
来源打开时自动读取原目录，不伪造热度。榜单有五分钟有界缓存，失败可重试，
搜索与导入继续使用原正式校验和发布流程。

定位Plugin旧慢路径：每次打开先解析HEAD，再启动隔离Docker解析器获取仓库
完整目录，前端才过滤与切页。新增只读浏览投影：对允许的公开GitHub仓库，
固定提交后只读取原生目录约定的.plugin或.claude-plugin/marketplace.json，
通过有界类型校验投影名称／说明／版本等目录元数据；不读取插件内容、不执行
代码、不替代导入时OpenHands正式Marketplace解析与不可变内容校验。GitHub
Raw将符号链接返回为相对路径文本，最多跟随4次且限制在同仓库、同提交内；
禁止跳到其他仓库／提交／主机或逃出根目录，HTTP重定向关闭，响应限制2MiB。
其他已允许的Git主机继续使用原正式隔离解析器读取目录。

Plugin浏览接口按q全目录搜索，page/page_size后端分页（默认每页10、上限50），
响应仅含当前页条目与total。HEAD解析缓存120秒，固定目录快照缓存300秒，
最多32个缓存项，同键并发single-flight且失败不缓存。翻页／搜索沿用首屏
commit，缓存过期也继续取同一提交，手工刷新重新选择最新快照。前端只请求
当前页，保留跨页／搜索多选与部分失败重试，250ms合并搜索并取消／忽略旧
响应，补上仅空白变化不应永久进入加载态的边界。

验证：Web typecheck、定向ESLint、Python Ruff、新market_browse模块严格Pyright、
git diff检查通过；既有skill_market整体严格Pyright仍有历史未标注dict／set
类型问题，未将其声称为全量通过。24项PostgreSQL／Python定向回归和22项
Chromium市场回归通过，共46项；最后搜索边界变更后再验2项分页／多选通过。
覆盖真实分页请求／全局搜索、快照commit稳定、迟到结果抑制、热门初始加载／
搜索返回、跨来源隔离、ZIP与Git导入保留、缓存合并／上限／失败重试、响应
大小及符号链接安全。新首屏和分页截图人工核对通过。本机真实公开源只读
探针：Plugin目录共78项，冷首屏约4.1秒、缓存第二页小于1ms；Skill热门20项
约3.2秒。数字只代表当次开发机网络，线上发布后另行只读核验。

本片含Web与市场读取API，无数据库／Runtime变更。工作树中CASE-05A为唯一
CURRENT、唯一Alembic head为0186_case_execution_events，不纳入本片提交。
发布将从线上已部署平台ec6f8746的0184链创建独立、已提交的发布快照，只合入
本片市场API和当前已提交Web，以排除尚未发布CASE-04／CASE-05迁移与源码；
具体SHA、快照验证和发布验收待补记，不自动开始后续开发。

### OPS-65 终端环境的 FlowRun 引用与目录定位 — DONE

2026-10-29按用户要求，终端历史版本列表、概览及引用详情统一展示顶层FlowRun，
不再把共享同一容器的子运行记录重复列为使用者。服务端版本引用分页按顶层
FlowRun过滤，并返回正式flow_definition_id；新增flow_run_reference_count用于
展示，原run_reference_count及完整引用删除保护保持不变，包括只有子记录引用
某版本时仍禁止删除。沿用正式权限、稳定倒序和按钮分页，无数据库迁移。

点击FlowRun行或键盘激活名称后关闭详情，切到流程运行tab，展开所属流程、选中
目标FlowRun、清除旧记录筛选，并在目录挂载后滚动居中、聚焦和短暂高亮。
定位请求为不持久化的瞬态状态，不启动或暂停容器、不进入子运行工作台。

验证：Web typecheck、定向ESLint、Python Ruff及git diff检查通过；17项Chromium
回归及4项PostgreSQL回归通过。覆盖顶层分页、共享父运行与私有子记录边界、
子记录删除保护、详情重试、折叠目录和较远目标定位、键盘与整行跳转、原设置
管理与运行目录暂停／恢复。截图人工核对通过。唯一Alembic head为
0184_cascade_directory_archives，任务表无CURRENT。

本片从已部署OPS-64快照实施，仅含Web及只读平台API，不含并行CASE开发、迁移、
Runtime或服务器配置变更。沿用本会话直接发布授权，发布验收待补记，无后续
实现切片。

#### OPS-65 Web／Platform 发布验收

2026-10-29正式platform及web预检、受管最小上下文准备通过，发布
`a801b635cd50e8a1ef84f05b912e68eacd8bd248`。Platform源归档SHA-256为
`64136562980479420c100a42b33e1db081d8e01a9b3f9d63f71410d4c52c4d0c`，
Web源归档SHA-256为
`5f9bf78508eb3e750c4a1ad4b05887895cbd4eca804ea177c7f7c578bbf653a3`。
linux/amd64的Platform镜像ID为
`sha256:e9c112801143e34f78f95d8de05e1d40377a9c8dc2e3a9d7e4e2b94b2629c9c3`，
Web镜像ID为
`sha256:bb04dcafa13b08afbaabfe22bb77ee1058653057ddfa84c1ee2b78026aa708dc`。

切换前保留回滚镜像及日志，正式migration退出0，Alembic仍为
0184_cascade_directory_archives。仅同步recreate api、stream-api、worker和web，
四项revision、健康／readiness与Web入口核验通过；服务器配置哈希及其他43个
容器镜像和启动时间不变。Runtime Provider和运行容器未重建。

公网HTML、深层路由、两项入口资源及三项匹配FlowRun引用功能的模块资源与
运行镜像一致。全新Chromium验证平台登录、Agent深层路由和根登录页通过，
Network只使用部署前缀API，根路径API请求为0；两项API鉴权边界为401。
实际API镜像内以只读数据库事务读取全部环境版本：4个有引用版本、5个顶层
FlowRun及4页核对通过，确认无子运行混入、无分页重复、flow_definition_id正确，
展示数量与正式查询总数一致且原始引用数量不小于展示数量。未对线上业务
执行新建、删除、启动或暂停；认证后的跳转交互以本地受控Chromium回归验收。

platform与web的remote-release-finish均通过，精确回收9个超过24小时的受管
旧上下文，保留近期上下文、实际引用及每仓库一个回滚镜像。收尾后四项版本、
健康、数据库head、配置与43个保护容器再次核验通过。未push，无后续实现切片。

### OPS-66 会话管理工作区操作与时间筛选精简 — DONE

2026-10-29按用户要求，将归档工作区的恢复按钮从左侧工作区条目移到右侧工具栏，
与删除已选会话共用操作区；仅选中归档工作区时展示，保留整工作区及其会话的
恢复确认、失败重试及成功后的缓存同步。恢复请求期间禁用删除入口。

侧栏移除工作区名称后的已归档文字，以低饱和暖色背景、文字及选中边线区分，
名称保留完整可用宽度，并以无障碍描述表达归档状态。单条会话状态及恢复入口
保持不变。最后活动时间选项改为全部时间、7天前、30天前，沿用已有早于阈值的
筛选语义、自定义下拉、键盘／Escape／外部点击行为。

验证：Web typecheck、定向ESLint、git diff检查通过；7项会话管理与1项嵌入式
工作台归档恢复Chromium回归通过。覆盖右侧按钮同区对齐、根工作区无恢复入口、
恢复确认取消／失败／重试、单条恢复同步父工作区、7天／30天结果及分页归位、
原多选批量删除和滚动布局。截图人工核对通过。修正旧E2E夹具将无archived参数
误当未归档的行为；测试以正式归档状态等待更新，不再依赖被移除的名称后缀。
首次新增筛选断言误期待单页分页器，按现有小于一页时隐藏的规则修正后通过。

本片仅Web，无API、数据库、Runtime或服务器配置变更；唯一Alembic head仍为
0184_cascade_directory_archives，任务表无CURRENT。不含并行CASE开发。沿用
本会话直接发布授权，发布验收待补记，无后续实现切片。

#### OPS-66 Web 发布验收

2026-10-29正式Web预检与受管最小上下文准备通过，发布
`0d02b0992c1c85e5de55cf69ffe06fc29be766d2`。源归档SHA-256为
`7756c0938639ab3b97470c6ba67d1b24531971ce839f70a459383243214c0889`，
linux/amd64镜像ID为
`sha256:a2fee08fe77bc170d378956bd4ae62d01a76cd0b3bc96479c94fb28cb264fa38`。
保留旧Web回滚镜像及日志，仅定向recreate Web。运行revision与提交一致，健康
及HTTP入口通过；服务器配置哈希与其他46个受保护容器镜像和启动时间不变。

公网入口及Agent深层路由HTML、两项入口资源、三项匹配新时间筛选／右侧操作区／
归档配色的JS及CSS资源与运行镜像逐项一致。全新Chromium验证平台登录、深层
路由和根登录页通过，Network只使用部署前缀API，根路径API请求为0，两项API
鉴权边界为401。认证后的工作区恢复和筛选交互以8项本地受控回归验收，未对
线上工作区或会话执行恢复、删除或其他业务写入。

remote-release-finish通过，无过期受管上下文候选；保留近24小时上下文、实际
引用及每仓库一个回滚镜像。收尾后版本、健康、配置及46个保护容器再验通过。
无API、迁移或Runtime发布，未push，无后续实现切片。

### OPS-67 内置 MCP 保护与版本详情／编辑精简 — DONE

2026-10-29按用户要求，会话配置的默认历史查询MCP移到能力列表最后，仅在all和
MCP类型中按查询显示；all启用Skill组合筛选后隐藏，保留默认启用、不可取消、
单一展示及不进入普通MCP探测／注册载荷的约束。

仓库投影根据正式保留类型／身份识别平台内置MCP及默认运行策略，所有版本统一
返回is_builtin。内置行显示内置徽标、灰色内容、禁用选择，不提供编辑或操作
菜单；全选排除内置。服务端单条／批量删除返回BUILTIN_CAPABILITY保护，编辑
拒绝内置，公共重复导入不得替换已安装的内置身份；平台受控初始化与内部发布
通道不变，不改写现有内容、版本或配置引用。

普通MCP名称打开左右布局详情：左侧版本历史，右侧所选版本配置、JSON与脚本
清单，版本标识折叠显示；内容独立滚动，标题／操作固定。任一历史版本可作为
编辑内容来源，提交仍携带打开时的最新版本身份并发布新的不可变版本。服务端
准备及最终确认均复核最新版本，最终确认锁定package后再锁基线，防止迟到编辑
覆盖更新；历史重复内容不能误报为新版本，原版本源与已有冻结引用保持。

编辑器精简标题与说明，连接类型在左、配置在右，表单与JSON共享同一内容，
脚本上传／入口／移除及高级字段保留；改用LaunchOptionMenu处理协议选择，
不使用原生select。未修改禁用发布，保存期间禁用配置和关闭，失败保留输入并在
弹窗内显示错误。支持Escape、外部点击、Tab焦点约束及关闭后恢复焦点。修正
脚本区因网格收缩而裁切，并使成功提示不阻挡后续列表操作。

验证：Web typecheck、定向ESLint、Python Ruff与git diff检查通过；16项Chromium
定向回归与70项后端定向回归通过，2项既有外部探针按环境跳过。覆盖三类会话
配置的内置顺序／类型／组合筛选、仓库不可管理与全选排除、版本切换、历史内容
与脚本编辑、发布失败重试、重复版本／两阶段迟到提交拒绝、自定义协议键盘／
Escape／外部点击、390／760／1440宽度及原其他能力模块；54项历史查询集成／
MCP回归包含在后端计数内。截图人工核对通过。首次失败分别为新增后端测试
缺少Settings／Artifact上下文，以及成功提示遮挡新建按钮，已修正并定向复验。

本片含Web与平台能力治理保护，无数据库迁移、OpenHands／Runtime或服务器
配置变更。唯一Alembic head为0184_cascade_directory_archives，任务表无CURRENT。
仅使用当前发布工作树，不纳入并行CASE开发。沿用直接发布授权，发布验收待
补记，无后续实现切片。

#### OPS-67 Web／Platform 发布验收

2026-10-29正式Web／Platform预检及受管最小上下文准备通过，发布
`8dfc782ae86dd12d6e6fc4526efdda79c5879d36`。Platform源归档SHA-256为
`3168b71a4eed5910b72c6de1c9d190dbdd3343b085dd1905908c7fc3edd1fce9`，
Web源归档SHA-256为
`30bf306fabace17ff96cf0d661cc3cc17bb84fdb95f8586a634d593f6c7c0885`。
linux/amd64的Platform镜像ID为
`sha256:61f7f159dcb4c002d089d5d9353b01333592a96404c428ddbad2a4ac3ec30e9d`，
Web镜像ID为
`sha256:426bbd7b9d4c163882470baa0333c7c2adc32110152bc0ff3968f7a7e04f55ed`。

切换前保留回滚镜像及日志，migration正式入口退出0，Alembic仍为
0184_cascade_directory_archives。同步recreate api、stream-api、worker和web，
四项运行revision、健康／readiness与Web入口验证通过；服务器配置哈希及其他
43个保护容器的镜像与启动时间不变，Runtime Provider和运行容器未重建。

公网HTML、Agent深层路由、两项入口资源及四项匹配MCP版本详情／编辑／内置
样式的模块资源与运行镜像一致。全新Chromium验证平台登录、深层路由和根
登录页通过，Network仅使用部署前缀API，根路径API请求为0，两项鉴权边界为401。
实际API镜像内以只读数据库事务读取5个MCP版本及其源配置；发布前后ID、digest、
content_hash的汇总摘要相同，2个内置版本均返回is_builtin且管理保护判定为403。
正式configured_capability校验当前历史查询MCP的身份、配置、digest及源内容通过。
未对线上MCP执行修改、导入或删除；认证后的详情与编辑交互以本地受控E2E验收。

platform及web的remote-release-finish通过，精确回收1个过期受管上下文；保留
近24小时上下文、实际引用及每仓库一个回滚镜像。收尾后四项版本、健康、数据库
head、服务器配置及43个保护容器再次核验通过。未push，无后续实现切片。

### OPS-68 主页侧栏收起不影响定时会话 — DONE

2026-10-29按用户截图复现：主页收起会话栏后切到定时会话，外层仍带
conversation-rail-collapsed，第二网格列宽度变成0，使定时任务和运行会话侧栏
消失。将折叠样式与主页按钮的折叠投影限定为home视图，定时任务、定时会话、
管理及设置不再继承主页折叠样式；保留既有主页开关和内部返回导航行为。

新增1440／1024两种宽度回归，覆盖主页收起、打开定时运行会话、侧栏宽度及
记录可见性、回到任务详情、返回主页及再次收起／进入定时任务。原实现先在
同一用例复现失败，修复后与主页草稿、设置返回、定时详情和内部导航回归共
6项Chromium通过。Web typecheck、定向ESLint、git diff与任务唯一性检查通过，
截图人工核对通过。唯一Alembic head仍为0184_cascade_directory_archives。

本片仅Web，无API、迁移、Runtime或服务器配置变更，不含并行CASE开发；任务
表无CURRENT。沿用本会话直接发布授权，发布验收待补记，无后续实现切片。

#### OPS-68 Web 发布验收

2026-10-29正式Web预检及受管最小上下文准备通过，发布
`5b58a5b36ff93c836fdc9ff4619e4f1000ac2bbb`。源归档SHA-256为
`d24c3a85a7b6b883402caaf758e9ad92d82b096f8941bdedbf18eecda9d492e6`，
linux/amd64镜像ID为
`sha256:e47e2e4e73c1432e8ae7ac30fb909cd84b0e8915bb5f992d5d97edbd4ce5091a`。
保留旧Web回滚镜像及日志，仅定向recreate Web；实际revision、健康及HTTP入口
通过，服务器配置哈希与其他46个保护容器镜像及启动时间不变。

公网入口／Agent深层路由HTML、两项入口资源及两项匹配工作台折叠样式的模块
资源与运行镜像逐项一致。全新Chromium验证平台登录、深层路由及根登录页通过，
Network仅使用部署前缀API，根路径API请求为0，两项API鉴权边界为401。认证后
主页收起、定时侧栏和会话切换以6项本地受控回归验收，未对线上会话执行业务
写入。remote-release-finish通过，精确回收1个过期受管上下文，保留近24小时
上下文、实际引用及每仓库一个回滚镜像；收尾后版本、健康、配置和46个保护
容器再次核验通过。无API、迁移或Runtime发布，未push，无后续实现切片。

### OPS-69 会话管理跨页批量归档 — DONE

2026-10-29按用户要求，在会话管理右侧操作区增加归档已选会话，复用跨页选择
与全选匹配结果，仅提交未归档选中项。通过产品确认弹窗说明数量及工作区保持
不变，每批最多20条顺序提交、显示处理进度。运行中或范围变化项跳过且保留
选择，失败批次停止后续提交并保留未完成项，重试不重复提交已成功项；全是
归档项时禁用入口。操作期间禁用冲突选择／筛选／恢复／删除，列表仍独立滚动。

新增用户隔离的management/archive接口，限制1至20条，复用正式停止检查及单条
归档元数据逻辑，不发送、暂停或删除OpenHands会话。服务端按所选工作区全部
版本限定直接会话，排除临时侧边会话、其他用户与其他分组；稳定顺序锁定，
逐项savepoint隔离可识别拒绝，意外错误回滚整批。已归档请求重复执行返回原
归档时间，不再重复探测；不修改工作区归档状态、版本或持久文件。

每批成功后取消管理页旧读取并更新各状态缓存，修正页码／选择，同时复用
工作台正式归档对账，立即排除普通分页、置顶及活动列表的已归档项。为后续
恢复登记各条所属目录，不把整工作区加入排除集合。归档当前会话时同步清除
内部返回旧路由；筛选读取未返回时保留选择，防止加载态清空待重试项。

验证：Web typecheck、定向ESLint、Python Ruff、git diff及CURRENT唯一性检查
通过。14项Chromium与7项PostgreSQL定向回归通过，覆盖43条跨页、20／20／2
分批、确认取消、运行中跳过后重试、第二批失败后仅提交剩余项、旧分页／置顶／
活动同步、工作区保留、原单条与工作区归档恢复、筛选／分页／删除；后端覆盖
多目录版本、用户隔离、临时会话排除、根分组、幂等、认证／数量约束及意外错误
整批回滚。截图人工核对通过。首次测试夹具误传tenant_bypass参数，修正后通过；
回归同时发现并修复加载期选择丢失与返回已归档路由问题，非放宽产品断言。

本片含Web及平台API，无数据库迁移、Runtime／OpenHands或服务器配置变更。
唯一Alembic head仍为0184_cascade_directory_archives，任务表无CURRENT，不含
并行CASE开发。沿用本会话直接部署授权，发布验收待补记，无后续实现切片。

#### OPS-69 Web／Platform 发布验收

2026-10-29正式Web／Platform预检与受管最小上下文准备通过，发布
`afb090baf06dfc86cd18bdbf704fe28c9962cf2b`。Platform源归档SHA-256为
`f0ddbf5a87fc350933cad9277aca5d185c74bd03b0aa4b09f9e49977eb4c0085`，
Web源归档SHA-256为
`72dcf7847e3f1b0118a80f132a6d877de99028188f3d71619cce3ad2b2ce224e`。
linux/amd64的Platform镜像ID为
`sha256:3df3d96b63b8d6813ac71f9356035e43b598acf0d0be93c3f9a105a230b327c8`，
Web镜像ID为
`sha256:a1cf000c76a084f63fe1c5cc0efe14887c7cb97fbd929f1f95b35d32585fd1ba`。

切换前保留回滚镜像与日志，正式migration入口退出0，Alembic保持
0184_cascade_directory_archives。仅同步recreate api、stream-api、worker和web，
四项revision、健康／readiness和Web入口核验通过；服务器配置哈希与其余43个
保护容器的镜像和启动时间不变。Runtime Provider和会话运行容器未重建。

公网HTML、Agent深层路由、两项入口资源及三项匹配批量归档按钮／进度／样式
的模块资源与运行镜像一致。全新Chromium验证平台登录、深层路由和根登录页
通过，Network只使用部署前缀API，根路径API请求为0，两项API鉴权边界为401。
实际API镜像内确认新POST路由及1至20条数量约束；在连接级REPEATABLE READ及
只读事务内以空服务输入核验无操作路径，管理列表前后相同，实际归档会话为0。
只读探针首次在RLS初始化后设置事务隔离被数据库拒绝，改为连接级隔离后通过；
该探针未执行任何业务写入。认证后的真实批量选择／归档／恢复交互以本地受控
回归验收，未替用户归档线上记录。

platform与web的remote-release-finish通过，无过期受管上下文候选；保留近24小时
上下文、实际引用及每仓库一个回滚镜像。收尾后四项版本、健康、数据库head、
服务器配置及43个保护容器再验通过。未push，无后续实现切片。

### OPS-70 能力仓库展示实际版本编号 — DONE

2026-10-29按用户截图修正Skill与Context列表版本列：在原有两行空间中明确
展示当前vN及上一版vM，不再仅显示当前版本／可回退文案。编号直接取正式
revision_number，上一版从同一谱系中选择小于当前编号的最大真实版本，不按
保留数量或当前减一推算；仅剩一版时仍展示其真实编号并禁用对比与回退。

包详情／编辑标题和底部显示当前编号，对比底部和两版下载入口显示正式
version_no，保留既有下载可访问名称。后台本来就返回版本编号，本片只修正
Web呈现；不变更保留策略、发布编号或回退删除语义，不重写历史数据。

验证：Web typecheck、定向ESLint、git diff及任务状态唯一性检查通过；19项
Chromium回归通过，覆盖Skill／Context当前v12与上一版v9、仅存v27、包编辑、
对比／下载／回退、模块操作、MCP历史与内置保护、全局排序及按钮分页。
列表截图人工核对通过，未增加行高。唯一Alembic head仍为
0184_cascade_directory_archives，无CURRENT，不含并行CASE改动。

本片仅Web，无API、迁移、Runtime或服务器配置变更。沿用本会话直接部署授权，
发布验收待补记，无后续实现切片。

#### OPS-70 Web 发布验收

2026-10-29正式Web预检和受管最小上下文准备通过，发布
`87cb499fe6d0109ca6a94501252f406d9d79f97d`。源归档SHA-256为
`ce7d656bcb2a4073f1dfdfdf342a9fb6384174dfff69ac78990b91c186bd120a`，
linux/amd64镜像ID为
`sha256:966bc334d3baefcd24e785950c636a194cd0a612907c9cac5cceecf48839241c`。
保留旧Web回滚镜像与日志，仅定向recreate Web，版本、健康及HTTP入口通过；
服务器配置哈希与其余46个保护容器的镜像及启动时间不变。

公网HTML／Agent深层路由、两项入口资源及两项匹配能力版本编号文案的模块
资源与运行镜像一致。全新Chromium核验平台登录、深层路由、根登录页通过，
Network仅使用部署前缀API，根路径API请求为0，两项鉴权边界为401。认证后
能力列表、包详情和版本操作由19项本地受控浏览器回归验收，未修改线上能力。
remote-release-finish通过，无过期受管上下文候选，保留近24小时上下文、实际
引用及每仓库一个回滚镜像；收尾后版本、健康、配置和46个保护容器再次核验
通过。无API、迁移或Runtime发布，未push，无后续实现切片。

### OPS-71 引用发送失败清理与 Mermaid 错误隔离 — DONE

2026-10-29按用户截图排查引用会话发送后的DATA_CONFLICT、重复空态与页面底部
Mermaid错误图。经正式预检后只读保留服务和数据库诊断，确认数据库拒绝删除
agent_conversation_bindings，关联约束为凭据同步记录的binding_id外键。已创建
原生会话且记录凭据版本后，历史能力校验或首条消息投递失败会进入清理路径；
该路径遗漏凭据同步记录，二次数据库错误覆盖真实DomainError，并留下不可见
PROVISIONING记录。补齐本binding的同步投影清理，保留凭据本身；记录原始错误
code/status但不记录正文、凭据或运行入口。初始Runtime失败原因已被旧路径覆盖，
现有日志不能还原，不能据此断言为重名或用户引用错误。

受控浏览器复现同一容器内空态逐次增加：ConversationSurface与错误提示同时
使用相同scope作为兄弟key。分别加transcript/error前缀，恢复正确替换与卸载。
Mermaid默认render在body创建临时SVG，解析失败抛错时未清理错误图；改为固定
定位、不可见且不占布局的专用渲染容器，禁用库内错误图，每次调用独立ID，
Promise finally统一移除容器，卸载取消仅禁止状态写入。错误仅留在原消息图表
块内，长度受限且可切换源文本，正常图表与全屏操作保留。

验证：67项后端回归通过、2项既有可选测试跳过；真实隔离PostgreSQL覆盖凭据
已同步后历史校验拒绝／发送拒绝、完整清理、原始错误保留、凭据不删，以及
原草稿UUID／幂等键重试成功；历史授权、能力加载、失败恢复与用户边界回归
通过。两个新增Chromium场景各重复3次通过，覆盖正常与错误图并存、文本切换、
全屏、渲染期间离开、三次引用发送拒绝、草稿保留、单一空态及整页无滚动；
1440／1024拖放各重复3次通过。首次用例遗漏拖放eventId字段、未等待新会话
标题出现导致误读旧发送框，修正夹具后通过；重复key先真实复现，再修复断言。
截图人工核对通过。

Web typecheck、定向ESLint、Python源码与历史测试Ruff、git diff及任务状态唯一性
检查通过；工作区测试文件5项既有E501与HEAD逐项一致，修改未新增违规。
Alembic唯一head保持0184_cascade_directory_archives。仅Web及平台代码，无迁移、
Runtime、OpenHands或服务器配置改动；不含并行CASE实现，未清理线上会话或
更改历史授权。只读配置检查确认历史能力来源／digest有效；现存授权均已过期，
未为诊断续期或发消息，线上原引用成功发送不能以本地回归代替。

沿用当前会话直接部署授权，发布验收待补记，无后续实现切片。

#### OPS-71 Web／Platform 发布验收

2026-10-29正式Platform／Web预检及受管最小上下文准备通过，发布
`a5ebc3eb10dde1cc619e9dbe9a615a3a236fb8fc`。Platform源归档SHA-256为
`ba091868188fffc840a687ffd11beaebd1aba2959e36844f1e175d7dff233d9d`，
Web源归档SHA-256为
`36b4a0d8a0a12d036a9f394fb7b6996d941e5f10a68b0ae0e803b3985c670b39`。
linux/amd64 Platform镜像ID为
`sha256:734fa1196f03fc6e74477a50cf179c73ecf8bdc13598e69e7f5058d666b4c985`，
Web镜像ID为
`sha256:ce526a49bfac7e7af9e2308075c795567f3c46aa42a1c804b0f688308b4075a1`。

保留旧镜像回滚tag和诊断日志，正式migration入口退出0，数据库保持
0184_cascade_directory_archives。同步recreate api、stream-api、worker和web，
四项revision、健康／readiness与Web入口通过；服务器配置哈希及其他43个保护
容器的镜像和启动时间不变，Runtime Provider与会话运行容器未重建。

公网HTML／Agent深层路由、两项入口资源和五项匹配图表错误隔离／独立key／
错误样式的模块资源与运行镜像一致。全新Chromium核验平台登录、深层路由、
根登录页通过；Network仅使用部署前缀API，根路径API请求为0，两项鉴权边界
为401。运行API镜像内源码SHA-256与本地已提交修复文件一致。认证后引用发送
拒绝、草稿／空态与错误图交互以本地受控回归验收，未对线上会话发送消息、
删除记录或续期历史授权；首条发送的原始失败仍不能从旧日志还原。

Platform及Web的remote-release-finish通过，精确回收1个过期受管上下文；保留
近24小时上下文、实际引用和每仓库一个回滚镜像。收尾后四项版本、健康、
数据库head、配置哈希及43个保护容器再次核验通过。未push，无后续实现切片。


### OPS-72 节点默认预览与标签页状态保留 — DONE

2026-10-29按用户要求，已有节点的启动提示词和上下文默认显示Markdown预览，
保留编辑／预览切换；预览采用中性白底，编辑采用浅绿底、绿色边框及模式标识。
新建节点仍直接编辑；放大窗口与主面板共享预览状态和草稿，保留键盘、焦点、
保存及错误交互。

主导航及临时管理／FlowRun标签使用React Activity保留已访问页面的DOM和本地
状态，离开后断开effects与订阅，返回恢复所选记录、内层tab、筛选、分页、
列表／正文滚动及未保存草稿。只保留已访问且仍开放的标签；关闭临时标签、
显式重新加载或切换账户时释放状态，本次不新增跨浏览器刷新草稿持久化。
流程画布和运行配置的初始化effect按原资源身份去重，避免Activity重新连接时
清空编辑。跨主标签不再触发节点放弃草稿确认；节点内部切换、删除、显式
重载及退出仍保留保护，隐藏节点草稿也参与beforeunload校验。

React／React DOM固定升级至19.2.9以使用正式Activity API，类型同步升级。
会话回归先复现TanStack Query 5.83.0在隐藏后取消MutationObserver订阅、
返回未重新关联导致isPending永久停留的问题；读取固定发布包源码，升级并
锁定5.105.0，其onSubscribe重新关联mutation并更新result。未改会话正式事件、
发送状态判定或使用本地伪终态规避问题。上游问题证据：
https://github.com/TanStack/query/issues/11171 。

最终60项Chromium回归全部通过：节点编辑23项、标签状态4项、运行记录9项、
能力模块13项、账户隔离1项、会话导航／草稿／Mermaid4项，以及普通与FlowNode
会话发送三个时点离开／返回6项。覆盖预览默认态与两态样式、放大编辑、
未保存提示词／字段／画布／运行配置、分页和精确滚动恢复、临时标签关闭释放、
隐藏页面停止轮询、账户切换隔离、正式消息单气泡及发送状态收口。
隐藏DOM的既有定位断言改为可见性断言，保留正式消息身份和数量检查。
旧flow-run-workbench-feedback两项使用过时入口，无法到达目标步骤，未计入
通过数；现代run-record-details对应场景通过。截图人工核对通过。

Web typecheck、受影响源码／测试ESLint、production build、git diff及任务状态
唯一性核对通过。唯一Alembic head仍为0184_cascade_directory_archives，
无CURRENT。本片仅Web及依赖，不含API、迁移、Runtime或并行CASE实现。
沿用本会话直接部署授权，发布验收待补记，无后续实现切片。


#### OPS-72 Web 发布验收

2026-10-29正式Web预检及受管最小上下文准备通过，发布
`e44ddf7808801808c077bb77e36ae899f3aa1a76`。源归档SHA-256为
`15c036b6806d6a3c6591d43629108065a69e58533189fc18dc00d0b8ee7ac791`，
linux/amd64镜像ID为
`sha256:b9ddc9f9f82e749b75eecd74369e35de93070da3789cf9241a2dbbdb53a29f0d`。
保留旧Web回滚镜像与日志，仅定向recreate Web，revision、健康及HTTP入口
通过；服务器配置哈希及其余46个保护容器的镜像和启动时间不变。

公网HTML／Agent深层路由与运行镜像一致，两项入口资源及三项匹配标签保留／
预览样式的模块资源SHA-256一致。全新Chromium核验平台登录、深层路由及根
登录页通过；Network仅使用部署前缀API，根路径API请求为0，两项鉴权边界
为401。首次浏览器命令已输出登录DOM但进程未退出而超时，保留诊断后改为
有界读取渲染结果并显式回收本次临时浏览器；三项页面检查完成，残留临时
浏览器容器为0。认证后节点预览、草稿及标签交互以本地60项受控浏览器回归
验收，未对线上节点、能力或会话执行写入。

remote-release-finish通过，精确回收7个过期受管上下文；保留最近24小时上下文、
所有实际路径引用及每仓库一个回滚镜像。收尾后revision、健康、服务器配置
和46个保护容器再次核验通过。无API、迁移或Runtime发布，未push，
无后续实现切片。


### OPS-73 MCP 连接测试、工具目录与历史查询误判修复 — DONE

2026-10-29按用户截图排查内置历史查询不可用，并补齐能力仓库的MCP批量测试。
正式Platform预检后，校验内置固定版本、digest及blob有效；使用临时零来源授权
从实际Agent Runtime调用OpenHands正式MCP test，握手和工具发现通过，返回
read_referenced_conversation，未读取历史正文，临时授权已删除。

进一步以独立临时会话走首条引用的完整创建／注册路径，在send_message边界
强制拦截，不发送用户消息、不调用模型；真实复现两次probe成功、两次原生配置
确认false、AGENT_HISTORY_CAPABILITY_UNAVAILABLE。原生响应包含正确Server名称、
URL、streamable-http及enabled，但不含Authorization。固定source lock
73e3cd8e的conversation_service._compose_conversation_info先对state作脱敏dump，
再构建ConversationInfo；MCP SecretStr映射校验会丢弃掩码值。平台误把公开响应
缺少认证头当作未配置。适配器改为核对具名Server、精确URL、transport及enabled，
认证仍由正式MCP probe验证，不请求明文凭据，也不跳过真实连接检查。
同一诊断仅替换此判断后到达READY_TO_SEND，随后按预设拦截并正常删除临时
原生会话／Binding。部署后仍需核验实际已提交镜像，无OpenHands源码或Runtime
镜像改动。

能力仓库MCP表格总操作栏新增“测试全部 MCP”；勾选记录时联动为“测试连接(N)”，
保留跨页选择、原删除保护和全局排序。无选择时测试当前搜索匹配的全部MCP，
包括内置项；逐个探测，结果即时显示，单项失败不阻塞后续；关闭／Escape停止
后续检测并取消浏览器在途请求。完成结果按固定version id保留，返回标签不会
重复已完成探测。表格以连接状态及工具数量替换MCP的无关依赖状态，名称／工具
入口可只读查看详情；详情新增“工具能力”页，版本间结果隔离。内置项仍禁止
选择、编辑、删除，可通过测试全部和只读详情检查；会话配置显示内置正式工具名，
已选普通MCP在探测成功后展示工具目录。只展示原生probe返回的名称，不伪造schema，
连接成功不宣称所有工具调用均已验证。

复用当前用户Agent Workspace Runtime的既有mcp-readiness入口，返回安全失败分类、
工具名和检测时间；不启动额外Runtime、不创建会话、不写入工具执行事件。内置
测试使用60秒、加密且绑定用户／固定版本的catalog-only凭据，仅允许握手、ping和
列举工具，工具调用一律拒绝；不创建或续期会话历史来源授权。过期、篡改、用户
失权或配置版本变化均拒绝。正常引用失败提示和日志新增安全原因分类，不包含
凭据、正文或私有URL。

验证：116项后端回归通过，4项既有可选测试跳过；含真实隔离PostgreSQL的能力
验证／OAuth和Workspace挂载13项，以及历史权限、MCP协议、初始注册、过期／
篡改／版本绑定、catalog-only不能调用工具、失败不保留旧工具、临时物化清理等。
既有Workspace直接调用夹具遗漏tenant上下文，补齐后通过，未放宽业务校验。
21项Chromium回归通过，覆盖13项能力模块、5项MCP连接测试及3项会话能力／
历史失败草稿场景；验证多选联动、串行探测、单项超时继续、内置保护、0工具、
取消、标签返回、75工具内部滚动和1024短屏固定操作。截图人工核对通过。
一个既有会话sidebar用例在未触及的引用类型键盘步骤失败，未计入通过数。
Web typecheck、定向ESLint、production build、受影响Python Ruff、git diff及状态
唯一性核对通过；唯一Alembic head仍为0184_cascade_directory_archives，无CURRENT。
本片仅Web／Platform，无迁移、SDK、Runtime或服务器配置变更，不含并行CASE改动。
沿用本会话直接部署授权，发布验收待补记，无后续实现切片。


#### OPS-73 Web／Platform 发布验收

2026-10-29正式Platform／Web预检及受管最小上下文准备通过，发布
`adea43d8fcdcf2769de16485bb01e0d853aa1fa3`。Platform源归档SHA-256为
`3269640f8b17597e43c206d7a1523a084c4d4cc2e931a1276e4783c836dc5d75`，
Web源归档SHA-256为
`76f2a108b6047e38edca14e5ef6fd86efb3a4ea36fe16439ee5b7c3a4d93743f`。
linux/amd64 Platform镜像ID为
`sha256:64df36ddb17215a91d8f7aa4c6e4b06633f6b8331d92d8ac320986f18b04b2e2`，
Web镜像ID为
`sha256:4496abcc24c4ed699eae01ca227b766617ad1164bc1672440b11511e231bf1e9`。
核对两项不可变镜像身份并合并构建台账后发布；保留旧镜像回滚tag和服务日志，
正式migration退出0，数据库保持0184_cascade_directory_archives。同步recreate
api、stream-api、worker及web，四项revision、健康／readiness和Web入口通过；
服务器配置哈希及其他43个保护容器的镜像和启动时间不变，Runtime未重建。

运行API镜像内适配器、catalog-only凭据及MCP路由三项源码SHA-256与本地提交
一致。通过正式Runtime probe实测当前4个MCP全部READY，工具数量分别为
1（内置）、1、9、5；内置返回read_referenced_conversation。实际catalog-only
凭据调用tools/call被401拒绝，不读取历史正文、不创建或续期来源授权。
重新执行临时首条引用注册诊断，这次完全使用已部署适配器：两次probe READY，
公开状态仍无Authorization但配置确认true，流程到达READY_TO_SEND；按诊断
门禁拦截发送并清除临时Binding，不发送业务消息、不调用模型。

公网HTML／Agent深层路由、两项入口资源及三项匹配MCP连接／工具页的模块资源
与运行镜像一致，两项鉴权边界为401。全新Chromium的平台登录、深层路由及根
登录页通过，本次临时浏览器均回收。原Network helper未通过验收，改为
有界读取渲染DOM和完整网络事件，并回收自身进程；4211条完整
网络事件中出现部署前缀鉴权请求，根路径API请求为0。

Platform及Web的remote-release-finish通过，无过期受管上下文候选；保留最近
24小时上下文、实际路径引用和每仓库一个回滚镜像。收尾后四项revision、健康、
数据库head、配置哈希及43个保护容器再次核验通过。未push，无后续实现切片。


### OPS-74 已归档工作区删除与目录／附件清理 — DONE

2026-10-29在会话管理已归档工作区的“恢复工作区”旁新增“删除工作区”，
复用主页侧栏既有DELETE工作目录接口。确认框明确说明所有版本目录文件、
全部会话与上传附件永久删除；删除中冻结操作，失败保留工作区／分页／选择供
重试，成功回到根工作区并同步管理页、侧栏分页、置顶及活动投影，阻止迟到
列表响应重新插入已删除项。1024×650短屏保持操作可见、表格内部滚动。

原接口此前只删除版本元数据和会话；现按全部历史版本的显式路径清理物理
目录，兼容旧单目录版本，缺失多路径版本拒绝猜测。按正式关系纳入临时侧边
会话，复用OpenHands原生readiness和delete；运行中整批拒绝，只有明确原生
会话不存在才允许幂等重试。修复附件匹配遗漏用户隔离根的问题，清理已发送、
待发送UUID owner文件，以及关联草稿／正式会话的附件和工作区文件上传分片。
事项／调度引用、其他工作区历史路径、其他会话目录及共享附件均先校验；
平台保留根、符号链接目标和跨用户访问拒绝，不删除其他用户／工作区文件。
创建、更新与删除使用用户／Workspace级事务锁串行化工作目录路径引用。

文件以不跟随符号链接的目录FD和inode核对暂存到用户私有隔离区，数据库正常
回滚时恢复文件，提交后清理；持久维护任务仅重试固定隔离区且恢复任务owner，
不再解析原路径，避免误删同名新目录。暂存前写入权限受限的恢复映射；API
进程若在暂存后、数据库提交前被强制终止，需据映射人工恢复，未实现该边界
的自动恢复；OpenHands已完成的原生会话删除不能由数据库回滚撤销。

验证：真实隔离PostgreSQL和临时文件21项通过（含4项既有断点上传回归），
覆盖多历史版本／侧边会话／附件及分片、活动和归档共用接口、共享路径及旧
单目录保护、运行中拒绝、普通回滚、原生失败回滚及明确缺失重试、提交清理
失败后的持久重试／同名目录保护、子符号链接不跟随、跨用户隔离和Worker
owner上下文。12项Chromium会话管理回归全部通过，含删除确认／取消、分页、
失败重试和短屏布局，截图人工核对通过。Web typecheck、定向ESLint、production
build、受影响Python Ruff及git diff检查通过；唯一Alembic head仍为
0184_cascade_directory_archives，无迁移／Runtime／SDK／服务器配置变更。
不混入并行CASE开发，沿用本会话直接部署授权；发布验收待补记，无后续实现切片。


#### OPS-74 Web／Platform 发布验收

2026-10-29正式Platform／Web预检与受管最小上下文准备通过，发布
`e12f6778893cc4395a0de825fc0978c61832376c`。Platform源归档SHA-256为
`b070f28181398937bf758cf482718296dc233598be0820d1c180ba36f20b2520`，
Web源归档SHA-256为
`9abbc1fca7cb54b9e2941c8fc9e864cbaaa5c1fea39556a127d81c7ad149ee1f`。
linux/amd64 Platform镜像ID为
`sha256:d78bdf1bfdb51a4acae5b7a11c238bd5a94c384a1e60b3334e5a7cb7f4b10e01`，
Web镜像ID为
`sha256:33779d66616d8421a8ecff339608b96f8e3eda4737e29b24224da54fe4978df7`。
保留旧镜像回滚tag及原服务日志，正式migration退出0，数据库仍为
0184_cascade_directory_archives；同步recreate api、stream-api、worker、web，
四项revision、健康／readiness及Web入口均通过，Runtime未重建。

实际API镜像内工作目录删除、文件暂存清理、附件匹配、原生删除重试、任务
handler与Worker共六个源码文件SHA-256与提交一致。公网HTML／Agent深层路由、
两项入口资源及三个匹配工作区删除文案／操作栏的模块资源与运行镜像一致；
两项鉴权边界均为401。全新Chromium的平台登录、深层路由和根登录页通过，
3875条完整网络事件中部署前缀API请求通过，根路径API请求为0，临时浏览器
均回收。线上只作只读验收，未删除用户实际工作区；删除交互和物理清理分别
由本地12项浏览器及21项隔离PostgreSQL／文件回归验证。

Platform及Web的remote-release-finish均通过，精确回收4个过期受管发布上下文，
保留最近24小时上下文、实际路径引用和每仓库一个回滚镜像。收尾后四项revision、
健康、数据库head、服务器配置哈希及其他43个容器的镜像／启动时间再次核验
通过；服务器配置未改动。未push，无后续实现切片。


### OPS-75 MCP 详情测试与内置项选择 — DONE

2026-10-29在MCP详情的版本信息行新增“测试连接”，测试当前选中的不可变
version，直接切到工具能力页显示检测进度、结果、检测时间及正式返回的工具名。
复用当前用户Agent Workspace的既有mcp-readiness接口，不执行工具、不创建会话。
结果按version id回写原列表缓存；失败替换旧工具目录，支持重试，历史版本结果
相互隔离。测试中禁用重复提交；关闭详情或切换版本取消浏览器在途请求并忽略
迟到结果。取消不声称服务端同步工作已立即终止。

内置MCP支持复选框、行内容选择和模块全选，可单独或与普通MCP一起测试；
任一选择包含内置项时整个批量删除按钮禁用并说明原因，删除handler在确认前
和重新读取版本后再次拒绝内置项，不会静默只删除普通项。取消勾选内置项后
恢复普通项删除。保留内置标识及只读底色，选中态可辨认，名称及工具入口可
查看详情；内置详情标注“系统内置 · 仅供查看与测试”且不提供编辑按钮。
其他类型内置能力的选择／编辑／删除保护保持原有规则，服务端保护没有放宽。

验证：13项能力模块及10项MCP连接Chromium用例共23项通过，含内置单选／
混选／全选及删除禁用、独立名称详情入口、详情内测试及防重复、结果回写、
历史version精确请求、失败清除旧工具及重试、切换和关闭取消／迟到隔离、
1024与390窄屏75工具列表内部滚动。既有分页、全局排序、普通批删和其他内置
保护回归通过，截图人工核对。首轮因上轮本地Vite已停止而连接拒绝，恢复
独立开发服务器后全部重跑通过，未放宽断言。Web typecheck、定向ESLint、
production build、git diff与任务状态唯一性核对通过；Alembic唯一head仍为
0184_cascade_directory_archives。仅Web变更，无迁移、Platform、SDK、Runtime
或服务器配置改动，沿用当前会话直接部署授权，发布验收待补记，无后续实现切片。


#### OPS-75 Web 发布验收

2026-10-29正式Web预检与受管最小上下文准备通过，发布
`47a396aa9009d47916e2907169825c2f3964b041`，源归档SHA-256为
`690b2d64e409a3becf390434c891524b71958077cc341c38eb31f51583161085`。
linux/amd64 Web镜像ID为
`sha256:6c72106e8e66e2ec2ce9a24fa12d0c292dfee62312331eb04493f98af67f1c83`。
保留旧Web回滚镜像和服务日志，仅定向recreate Web，revision与HTTP健康通过；
服务器配置哈希及其余47个容器的镜像和启动时间保持。无Platform、迁移、
SDK或Runtime更新，数据库仍为0184_cascade_directory_archives。

公网HTML／Agent深层路由、两项入口资源及三个包含详情测试、内置删除保护
文案与按钮样式的模块资源SHA-256与运行镜像一致；两项API鉴权边界为401。
全新Chromium的平台登录、深层路由和根登录页通过，3978条完整网络事件中
部署前缀API请求通过，根路径API请求为0，临时浏览器均回收。详情测试及
内置选择交互由本地23项受控Chromium回归验收，未修改或删除线上能力记录。

Web remote-release-finish通过，无过期受管上下文候选；保留最近24小时上下文、
实际路径引用及每仓库一个回滚镜像。收尾后Web版本／健康、数据库head、配置
及47个保护容器再次核验通过。未push，无后续实现切片。


### OPS-76 会话管理持久后台批量删除 — DONE

2026-10-29将截图所示会话管理批量删除从浏览器串行同步请求改为一次提交
最多500项的服务端持久任务。新增用户隔离的deletion-jobs受理／查询入口，
仅做数据库授权和入队、返回202，不读取Runtime。确认后立即关闭弹窗，搜索、
切换工作区及页面导航保持可用；以单行轻提示显示工作区、处理／删除／跳过
计数。刷新或重新打开通过服务端任务恢复进度，不依赖浏览器持续在线执行。
待处理行显示“待删除”，仅限制同项操作与重复批删，其他记录可继续管理。
原同步接口及应用helper保留兼容，工作区删除流程不变。

复用BackgroundTask、Worker维护队列及独立心跳，每次执行恢复任务owner；
该全局任务表的公开查询和Worker处理均显式校验owner、宿主和task_type。
提交只允许当前用户、指定工作区下正式会话，排除临时侧边会话；同一用户／
宿主同时最多一个活动批次，使用已有用户级事务锁及幂等键拒绝重复和冲突。
后台逐项重新校验原scope并复用正式会话删除及OpenHands readiness；运行中
和scope变化项跳过，不强制中断。每一项删除与进度在同一短提交收口，保存点
回滚当前失败项，已提交检查点保留；Runtime失败由原有有界任务重试接管，
Worker重启续跑剩余项。任务行不在Runtime调用期间加锁，进度读取和心跳不会
等待整个批次。提交前后均校验租约，旧generation不可继续执行下一项。
原生删除与数据库提交之间的崩溃仍可能需要以明确缺失进行幂等重试，不声称
跨系统事务原子性。彻底失败保留已完成统计与remaining ids，页面可只重试剩余。

前端复用任务缓存和定向列表／置顶／活动投影同步，删除事实覆盖迟到的列表
快照，完成后停止轮询；所有结果非阻塞展示，移除原生alert。失败的受理请求
保持选择及相同幂等键；刷新不重新提交，手动重试创建独立批次并固定原scope，
不因用户切换工作区而改变目标。任务结果按现有任务保留策略保留，查询最近
10项；界面优先显示活动项及最近未关闭结果。

验证：真实隔离PostgreSQL／临时文件及Worker任务回归41项通过，包含6项新
持久删除测试；另3项既有管理scope／用户隔离回归通过，共44项。覆盖120项
202无Runtime调用、重新建session恢复、逐项检查点及失败续跑、读取／心跳
并发、运行中和scope变化跳过、用户／幂等／活动任务隔离、过期租约拒绝及
外层UoW真实handler收口。扩展任务套件6项旧流程测试因模型配置缺失失败；
用未修改HEAD的独立源码重复运行，相同6项全部复现，未修改其夹具或业务逻辑，
未计入通过数。13项Chromium回归通过，含317项单次后台受理、页面导航与刷新
恢复、500项失败只重试剩余400项、幂等受理重试、最终页收缩及既有归档／删除
保护。截图人工核对、Web typecheck、定向ESLint、production build、受影响Ruff、
git diff及状态唯一性核对通过。Alembic唯一head仍为0184_cascade_directory_archives，
无迁移、SDK、Runtime或服务器配置改动。沿用会话部署授权，发布验收待补记，
无后续实现切片。


#### OPS-76 Web／Platform 发布验收

2026-10-29正式Platform／Web预检和受管最小上下文准备通过，发布
`e62f85aff906e9cffe0293e67d469a2ce2766826`。Platform源归档SHA-256为
`8877446abcda12c7946568f6963d4007ceb89889e5e7701d9801d54b2ca732ee`，
Web源归档SHA-256为
`c9eed75264677fa9c28a94ddf289dcb76796cb2e98e964ec3e9ebeffc24d3cb4`。
linux/amd64 Platform镜像ID为
`sha256:15ce5f9e6097cc4ba43b270b1186e04b2cf8bbc76cbc23050d5a2d1c6bfda052`，
Web镜像ID为
`sha256:09308418271c102501cb9747cfa6c15a710d351f7267f545b1408d102574cdac`。
保留旧镜像回滚tag和服务日志，正式migration退出0，数据库仍为
0184_cascade_directory_archives；同步recreate api、stream-api、worker和web，
四项revision、健康／readiness及HTTP入口通过；Runtime未重建。

运行API镜像内持久删除任务、HTTP受理／查询路由、任务handler和Worker四项
源码SHA-256与提交一致；实际镜像中任务位于维护队列，handler已注册。
公网HTML／Agent深层路由、两项入口资源及三个包含后台进度／重试文案和样式
的模块资源SHA-256与运行镜像一致。包括新任务查询入口在内的三项API鉴权
边界均为401。全新Chromium的平台登录、深层路由及根登录页通过；4052条
完整网络事件中部署前缀API请求通过，根路径API请求为0，临时浏览器均回收。
线上验收仅只读，不创建删除任务或删除实际用户会话；后台执行、受理与刷新
交互由本地44项后端及13项浏览器回归验证，六项基线已有失败保持前述记录。

Platform和Web remote-release-finish均通过，无过期受管上下文候选；保留最近
24小时上下文、实际路径引用及每仓库一个回滚镜像。收尾后四项版本、健康、
数据库head、服务器配置哈希及其他43个容器的镜像／启动时间再次核验通过，
服务器配置不变。未push，无后续实现切片。


### OPS-77 隐藏工具区保留侧边聊天 — DONE

2026-10-29将工作区工具右上角PanelRight按钮明确为“隐藏工作区工具”，
分栏与全屏均仅收起工具区，不删除侧边聊天的原生会话、标签或父级绑定状态。
隐藏后提供独立“显示工作区工具”入口恢复原活动页签；标签自身的×仍显式
关闭并删除对应临时聊天，终端关闭确认保持。未改动临时聊天的一小时TTL、
刷新恢复及服务端生命周期契约。

侧边聊天打开请求增加按scope消费一次的requestKey，防止父级重渲染或隐藏
期间迟到的binding创建回调强行重新展开、聚焦或新增聊天。启动页再次选择
侧边聊天沿用已创建binding；启动页／浏览器显示时工具内容仅隐藏而不卸载，
保留已有聊天组件、事件与未发送草稿，文件和终端也继续保持原实例。仅有
启动页时不额外渲染空工具提示，避免同一网格行形成多余内容。

验证：最终源码12项Chromium回归通过（3项侧边聊天、9项定时会话工具／
全屏），覆盖跨源隔离、隐藏／显示草稿、创建中隐藏与迟到结果、已暂停原生
聊天恢复、启动页返回复用、显式×唯一DELETE及既有附件首消息交互。截图
人工核对；Web typecheck、定向ESLint、production build、git diff与任务状态
唯一性通过；Alembic唯一head为0184_cascade_directory_archives。同步更新
按钮可访问名称断言，既有全屏用例改为核对当前“来源”区域，不再要求已隐藏
的IDE入口。仅Web变更，无Platform、迁移、SDK、Runtime或服务器配置改动。
沿用当前会话直接部署授权，发布验收待补记，无后续实现切片。


#### OPS-77 Web 发布验收

2026-10-29正式Web预检与受管最小上下文准备通过，发布
`1a8a47f1438f7e6d2acd3c520e0ec03d43c5add0`，源归档SHA-256为
`06f0635d2431cbbcd7dd7339e70671d90632ee2cfe1f63f37dba6759c368385f`。
linux/amd64 Web镜像ID为
`sha256:c8efeea50094d6183c24f958a9f750663140f2adf66d14b9288ed4296f049b36`。
保留旧Web回滚镜像和服务日志，仅定向recreate Web，revision与HTTP健康通过；
服务器配置哈希及其余47个容器的镜像和启动时间保持。无Platform、迁移、
SDK或Runtime更新，数据库仍为0184_cascade_directory_archives。

公网HTML／Agent深层路由、两项入口资源及三个包含隐藏／显示工具文案与
工具内容样式的模块资源SHA-256与运行镜像一致；两项API鉴权边界为401。
全新Chromium的平台登录、深层路由和根登录页通过，3859条完整网络事件中
部署前缀API请求通过，根路径API请求为0，临时浏览器均回收。侧边聊天
隐藏、草稿保留、迟到创建和显式关闭由本地12项受控Chromium回归验收，
线上验收未创建或删除实际用户聊天。

Web remote-release-finish通过，无过期受管上下文候选；保留最近24小时上下文、
实际路径引用及每仓库一个回滚镜像。收尾后Web版本／健康、数据库head、配置
及47个保护容器再次核验通过。未push，无后续实现切片。


### OPS-78 提交阶段暂停取消投递并恢复草稿 — DONE

2026-10-30将已有会话提交中的暂停与投递取消联动；共享工作台覆盖独立Agent
Workspace和FlowRun节点宿主。点击后立即显示取消反馈，服务端确认尚未进入
原生投递时移除本次乐观气泡，把文本、附件、会话引用、工作区引用与注释恢复
为原binding的同一草稿快照；保留用户随后输入的内容。迟到成功／失败回调
不能再次清空恢复草稿或污染其他会话；重新发送使用新的提交标识。取消请求
失败显示错误并保留可重试暂停入口，不把网络取消冒充实际撤销。

新增0185_message_submission_cancel及用户隔离AgentMessageSubmission表，只
存提交UUID、binding、投递前围栏和暂停意图，不存消息、正式event或Runtime
状态。两宿主入口先按原宿主授权并提交短事务；取消先到时写墓碑，跨API进程
在真正调用原生send前以条件UPDATE竞争，取消胜出后同步worker即使仍在准备
也不得投递。取消不提前释放真实worker容量；完成的准备失败才清除可重试围栏。
RLS、ORM用户隔离、binding删除级联与窄授权共同约束；正式分派前后使用既有
control连接池的短事务，不扩大连接预算。新API两条契约同步登记，其他契约
基线不随本次无关schema漂移重生成。

OpenHands原生事件投递已开始后无法保证撤销，竞争失败返回cancelled=false并
复用既有interrupt；若原生append仍在途，worker在结束后检查持久暂停意图再
interrupt，避免先暂停后投递重新运行。正式事件保留，不以隐藏已送达消息伪装
撤回，不自动重发结果不确定的消息。首次bootstrap、历史消息重写和侧边聊天
独立控件未改变其既有生命周期。

验证：隔离PostgreSQL完整迁移到0185，17项后端回归通过，含9项新取消、
真实HTTP／阻塞worker取消、墓碑／跨线程分派竞态、失败重试、租户／宿主
隔离、强制RLS、删除级联、新路由契约以及0184↔0185回退重跑保留原binding。
既有消息lane、原生guidance及模糊投递回归在绑定测试principal后通过。
12项不同Chromium回归通过（4项新取消场景、接受确认、侧边聊天及6项定向
定时会话工具／草稿／队列回归）；额外引用菜单用例缺少“选择引用类型”
listbox，在未修改HEAD 9103058的独立Web快照同断言复现，未修改或计入通过。
Web typecheck、定向ESLint、production build、受影响Ruff、git diff与任务状态
唯一性通过；节点router原有13项E501与HEAD逐项对照保持，未记作完整lint
通过。唯一Alembic head为0185_message_submission_cancel。无OpenHands源码、
SDK、Runtime或服务器配置变更；沿用直接部署授权，发布验收待补记，无后续
实现切片。


#### OPS-78 Web／Platform 发布验收

2026-10-30正式Platform／Web预检及受管最小上下文准备通过，发布
`050a74f674ca6e0b4f65fcd5088a8d7060b1552e`。Platform源归档SHA-256为
`456419583a4312b1cb605db27f61a2a47e0b0421d13bbb5ef8f35e32f50b3c7e`，
Web源归档SHA-256为
`d9b700b3cf63aa7e54a7e127fb27857319ccdce7ae96f09100c31320c2a7a462`。
linux/amd64 Platform镜像ID为
`sha256:fbfdedb713d2ff96265f632c6495dffb067e02e245b8e14aa6224e343dc4b0bf`，
Web镜像ID为
`sha256:212d3e46af10bd8ca452614b4db2f177aaab0a6adcb5a1f0005281217660b0d0`。
保留旧镜像回滚tag和服务日志；正式migration退出0，数据库推进到
0185_message_submission_cancel。同步recreate api、stream-api、worker和web，
四项revision、健康／readiness及HTTP入口通过，Runtime未重建，服务器配置不变。

实际API镜像中取消围栏、两宿主HTTP入口和模型映射共四项源码SHA-256
与提交一致；只读核对新增表7列、强制RLS、租户policy和binding级联删除外键
均存在，两个取消接口已注册。公网HTML／Agent深层路由、两项入口资源以及
四个包含取消文案／错误码和发送框样式的模块资源SHA-256与运行镜像一致。
新取消POST在内的API鉴权边界均为401。全新Chromium的平台登录、深层路由
与根登录页通过，4107条完整网络事件中部署前缀API请求通过，根路径API
请求为0，临时浏览器全部回收。线上验收只读，未发送或取消用户实际消息；
提交取消、跨线程竞态及草稿恢复由本地17项后端和12项不同浏览器回归验证，
已有引用菜单基线失败保持前述记录。

Platform和Web remote-release-finish通过，按正式规则回收4项已过期受管
上下文；保留最近24小时上下文、实际路径引用及每仓库一个回滚镜像。收尾后
四项版本／健康、数据库head、服务器配置哈希及其余43个容器镜像／启动时间
再次核验通过。未push，无后续实现切片。


### OPS-79 运行记录节点配置职责分栏 — DONE

2026-10-30将逐步／连续运行记录的节点配置页从四段堆叠、导航仅滚动定位，
改为真正独立的四个Tab。输入与上下文只含节点输入、启动提示词和大模型
专属上下文；Agent配置仅含主模型、额度失败备用模型和能力，以统一整行
摘要和右侧配置操作排列；门禁单独按开始／结束纵向分组；执行记录独立展示
历史。不改变运行、保存、输入上传、不可变冻结或后端接口语义。

四个面板保持挂载，仅隐藏非活动面板，字段仍由原节点草稿状态管理；保留
每个Tab的配置区滚动位置，页面与流程图不随内容变长而滚动。导航使用
正式tablist／tab／tabpanel关联、选中态及roving tabindex，支持左右方向键、
Home和End。原model／gate字段校验移入所属Tab，保存按钮title指向待补齐
位置；专属上下文独立配置，移除弹窗中重复的预览与编辑全文，保留只读
查看和启停状态。各入口与原保存载荷兼容，切换不清空输入、上下文或能力。

验证：运行记录详情完整10项Chromium回归通过，含两种草稿真实Tab互斥、
模型／备用／能力弹窗、输入URL和附件上传、上下文修改／启用、跨顶层Tab
保留及原保存载荷断言；24项门禁内部滚动及跨Tab恢复通过。已完成记录
36项能力、只读详情、运行中人工输入／取消、历史Snapshot、独立记录路由／
刷新／浏览器返回均回归通过；另1项定时会话草稿迟到失败回归通过，共11项。
1440与1024宽度截图人工核对，Web typecheck、定向ESLint、production build、
git diff及任务状态唯一性通过。Alembic唯一head仍为0185_message_submission_cancel，
无Platform、迁移、OpenHands、SDK、Runtime或服务器配置改动。沿用会话直接
部署授权，发布验收待补记，无后续实现切片。


#### OPS-79 Web 发布验收

2026-10-30正式Web预检与受管最小上下文准备通过，发布
`576ad6efecdc460ee1ae5aea4ebd26a68dbd2b83`，源归档SHA-256为
`bb213c61776de361797d9759ac4bf70641437528f43270d764f7dcd0f15a5cb0`。
linux/amd64 Web镜像ID为
`sha256:61f3bdbc63671bd3e21bd241334ae31813cc25803e07810afd12066d78e15886`。
保留旧Web回滚镜像和服务日志，仅定向recreate Web，revision与HTTP健康通过；
服务器配置哈希及其余47个容器的镜像和启动时间保持。无Platform、迁移、
SDK或Runtime更新，数据库仍为0185_message_submission_cancel。

公网HTML／Agent深层路由、两项入口资源及三个包含节点上下文新文案与
配置样式的模块资源SHA-256与运行镜像一致，两项API鉴权边界为401。全新
Chromium的平台登录、深层路由和根登录页通过；4055条完整网络事件中
部署前缀API请求通过，根路径API请求为0，临时浏览器均回收。实际节点
配置与保存交互由本地11项受控Chromium回归及1440／1024截图验收，
线上只读验收未修改实际运行记录。

Web remote-release-finish通过，无过期受管上下文候选；保留最近24小时上下文、
实际路径引用及每仓库一个回滚镜像。收尾后Web版本／健康、数据库head、
服务器配置与47个保护容器再次核验通过。未push，无后续实现切片。


### OPS-80 已执行节点只读会话配置视图 — DONE

2026-10-30将已执行节点概览的“上下文与能力”入口改为会话配置样式的只读
快照视图，保留概览紧凑摘要。复用Agent会话配置的分类顺序、图标、类型名称
与列表样式；将公共展示元数据提取为capabilityPresentation，两处共同消费，
现有可编辑会话的选中、保存、注册和检测逻辑不变。新弹窗标记“会话配置 ·
只读”，all／plugin／MCP／skill／context／agent／hook筛选、名称／类型／
版本搜索、只看已装配和两行列表独立工作；仅列表内部滚动。

数据仅取当前Attempt历史Snapshot的节点上下文、frozen_session_contexts和
frozen_agent_capabilities，按版本ID合并重复Context，保留未应用状态并修正
摘要计数。列表不会读取当前能力仓库、认证目录或MCP readiness，也不补入
快照未记录的内置能力。点击行查看冻结版本ID、digest、来源、装配状态和
已提供的正文；节点自由文本使用配置标识，缺正文明确标注，不伪造内容。
所有类型均无勾选、同步、注册、测试或保存动作；Context可在同一个弹窗
查看冻结原文并返回筛选结果。支持Escape、外部点击关闭、焦点圈定、详情
返回原行及关闭返回入口，390px与1024px布局无横向溢出。

验证：运行记录详情完整13项Chromium通过，含逐步／连续只读分类、全部
能力类型详情、冻结正文、未应用项、搜索／空结果／空快照、36项列表及
焦点恢复，并断言查看全程无写入和实时目录／探针请求；既有编辑草稿、
冻结配置、人工输入／取消、历史Snapshot和独立路由回归通过。另2项Agent
会话列表选择／紧凑样式通过，共15项。扩展会话测试3项内置MCP用例在旧
说明文本的严格断言失败；未修改HEAD f3cf378的独立Web快照同样3项同位置
复现，未修改断言或计入通过。截图人工核对、Web typecheck、定向ESLint、
production build、git diff和任务状态唯一性通过；唯一Alembic head仍为
0185_message_submission_cancel。仅Web变更，无Platform、迁移、OpenHands、
SDK、Runtime或服务器配置改动。沿用直接部署授权，发布验收待补记，无后续
实现切片。


#### OPS-80 Web 发布验收

2026-10-30正式Web预检与受管最小上下文准备通过，发布
`2e5e3b7c90f7be0b23bf8508ae02bee03fec1964`，源归档SHA-256为
`6062b30302dd95a028e44e2bd3107d78e5c753eead50edfa531ff947a3f2efd2`。
linux/amd64 Web镜像ID为
`sha256:0b130c34f937fbfcb7639bd12fbb1eda7673aab445deeee8f13e53aebb36c640`。
保留旧Web回滚镜像和服务日志，仅定向recreate Web，revision与HTTP健康通过；
服务器配置哈希及其余47个容器的镜像和启动时间保持。无Platform、迁移、
SDK或Runtime更新，数据库仍为0185_message_submission_cancel。

公网HTML／Agent深层路由、两项入口资源及三个包含只读会话配置文案与
样式的模块资源SHA-256与运行镜像一致，API鉴权边界通过。全新Chromium
的平台登录、深层路由和根登录页通过；3870条完整网络事件中部署前缀API
请求通过，根路径API请求为0，临时浏览器均回收。线上验收只读，未修改
实际节点、运行记录或能力。交互由本地15项Chromium回归与截图验证；
三项既有内置MCP旧说明文本断言失败已在未修改版本复现，保持前述记录。

Web remote-release-finish通过，无过期受管上下文候选；保留最近24小时上下文、
实际路径引用及每仓库一个回滚镜像。收尾后Web版本／健康、数据库head、
服务器配置与47个保护容器再次核验通过。未push，无后续实现切片。


### OPS-81 MCP 可选用户认证绑定 — DONE

2026-10-30为远程 MCP 增加当前账号可选的无额外认证／Bearer Token 绑定。
新建与版本编辑表单复用 LaunchOptionMenu，匹配认证管理中的 Token 条目；
详情增加独立认证 Tab，切换 Tab 保留未保存选择。保持版本历史与内容左右
布局、内部滚动、紧凑两列表单；支持键盘、Escape、外部点击收起和390px布局。
认证单独修改不发布能力版本；配置发布与认证引用写入同一事务，失败整体
回滚。保留 stdio、内置 MCP、原有 OAuth／Header 配置及历史版本编辑行为。

新增0186_mcp_authentication迁移，为用户认证默认绑定和原生创建使用审计
建立两张强制RLS表。只保存版本、credential引用／row_version、消费者及
服务地址digest，不保存明文Token。共享能力和JSON内容不随用户认证改变；
后端校验当前用户、Token类型、主机／显式端口／目录边界及编码路径，保存
采用乐观锁；装配与测试重新校验已删除或改过范围的认证。

Agent新建、既有会话首次动态装配、FlowRun节点会话和节点执行在正式调用
边界共用认证解析。Token经OpenHands原生Secret Registry注入，MCP使用原生
bearer变量引用；能力物化文件仅保存引用。创建时记录非敏感使用快照，默认
认证后续变更不能静默改写既有消费者。当前固定SDK的同名工具替换有冲突
保护，未新增不可用的原位重连按钮；更新认证后使用新会话，原连接继续保留。

详情／批量连接测试携带当前账号认证，经原生MCP探针获取工具目录；详情
支持用户显式指定只读工具及JSON参数进一步验证，结果只投影调用状态和
数字业务码，不回传文档正文或凭据。内置历史MCP继续仅检测工具目录。
同步补充能力Skill的Bearer绑定、测试及既有连接边界说明。

验证：真实PostgreSQL定向后端共40项不同用例通过，覆盖认证隔离、CAS、
原子发布、URL范围、原生创建／动态装配／探针、冻结引用、实际非超级用户
RLS隔离、正式迁移完整链与0185／0186往返；既有OAuth、Runtime MCP和会话
装配回归通过。浏览器15项不同用例通过，含新建／保存、只读工具验证、
Tab保留、键盘和外部关闭、390／1440截图、历史编辑及原批量／内置检测。
Web typecheck、定向ESLint、production build、受影响Python Ruff、diff检查
通过，唯一Alembic head为0186_mcp_authentication。固定实际镜像探针完成
原生Secret展开、Bearer保护的工具发现及只读调用、公开序列化脱敏；实际
四包1.54.0，provenance源码73e3cd8e4d74ff30c9ed794baf72d977800509d7及归档
5fcd3fc5e628572a7e223c954e8fd792b78d768f1d8eba9419a4d88d6490308a与source lock一致。
无OpenHands、SDK、Runtime基线或服务器配置改动。沿用直接部署授权，
发布验收待补记；未操作实际金山账号或文档，无后续实现切片。


#### OPS-81 Platform／Web 发布验收

2026-10-30正式Platform与Web预检、受管最小上下文准备通过，发布
`aafb2dcf7733321ecf3a88facebae6206ba9f3be`。Platform源归档SHA-256为
`b8cb80696bda8c717e524dbab836b846db565f8a21be847cf02fc62188295925`，
Web为`50d93b4bf57cae3a31b896ab64321200f703f878a2cdbc5a3bf29c09b861fb41`。
linux/amd64平台镜像ID为
`sha256:fc13698215374e45aa984ec40261611c64b04b7e1b67789a7ed04907cfc6e359`，
Web为`sha256:182401d0873d61b201a7d6f2b7692119d06c8576de2c4e97bb375121c49c3bdb`。

保留旧镜像回滚tag及服务日志；正式migration退出0，数据库由0185推进至
0186_mcp_authentication。同步recreate api、stream-api、worker和web，四项
revision、健康／readiness及HTTP入口通过；服务器配置哈希与其余43个容器
镜像／启动时间保持。未重建Runtime Provider、独立Agent Runtime或既有
FlowRun容器，未改变SDK／OpenHands基线。

实际平台镜像中六项认证解析、宿主与配置相关源码SHA-256与提交一致；
GET／PUT认证接口已注册，两张新增表的字段、强制RLS、租户policy、唯一键
与版本删除级联外键经只读核验通过。现有登录身份读取已发布远程MCP的
认证绑定接口通过，响应只含引用和状态；未写入实际用户资源或调用金山工具。

公网HTML／Agent深层路由、两项入口资源及三个包含认证表单、说明和样式
的模块资源SHA-256与运行镜像一致，API鉴权边界通过。全新Chromium的平台
登录、深层路由和根登录页通过；4061条完整网络事件中部署前缀API请求通过，
根路径API请求为0，临时浏览器全部回收。真实Bearer握手和只读调用由本地
固定实际镜像的受控MCP服务验证，金山真实账号与文档未参与验收。

Platform与Web remote-release-finish通过，无过期受管上下文候选；保留最近
24小时上下文、实际路径引用及每仓库一个回滚镜像。收尾后四项版本／健康、
数据库head、服务器配置及43个保护容器再次核验通过。未push，无后续实现切片。


### OPS-82 顶栏固定导航收起与临时标签溢出 — DONE

依赖 OPS-81 DONE。固定导航通过细小边界按钮平滑收起为单页宽度的自定义
下拉入口；临时标签保持宽度，优先显示最新打开／从隐藏区提升的标签，
悬停或键盘打开右侧溢出菜单，选中后移到最左侧，关闭后补入隐藏标签。
仅变更顶栏展示与导航顺序，保留页面挂载、权限及运行／设置标签路由。

固定导航边界使用低对比小箭头，280ms平滑收起为132px自定义菜单，支持
再次展开；偏好按账号隔离。临时标签固定168px，以最新打开或显式提升的
顺序展示，空间不足由右侧双箭头菜单承载；选择隐藏项移至首位，关闭后
依次补位。混合设置／运行标签按实际显示顺序选择右邻、否则左邻；保留
正式运行路由、权限过滤、页面挂载与筛选状态。旧sessionStorage顺序迁移
至v2，刷新不改变提升顺序。菜单支持键盘、Escape、外部关闭与视口边界。

验证：14项定向浏览器用例通过，覆盖动画收起／展开、完整宽度、悬停／
键盘菜单、隐藏项提升／补位／逐项关闭、1024视口、页面状态保留、刷新、
账号权限／存储容错、混合标签关闭、记录深链与历史、节点会话归属。
Web typecheck、定向ESLint、production build及diff检查通过；构建仅有既有
大chunk提示。1024／1180／1440截图检查通过。唯一Alembic head保持
0186_mcp_authentication。仅Web变更，无API、SDK、Runtime或服务器配置
改动；沿用直接部署授权，发布验收待补记，无后续实现切片。


#### OPS-82 Web 发布验收

2026-10-30正式Web预检与commit绑定的受管最小上下文准备通过，发布
`b0ab780347189d24fb9b0232b6ae7241092df4fd`。源码归档SHA-256为
`f08639b77c6c91ce7bd2536cb2db311ee71edf42aaee233eedbda2d29fc9b22b`，
linux/amd64 Web镜像ID为
`sha256:cfe41bdae443a8477c5c5b9997844ef5a1b246db46bab5477e8235ac6012d7ff`。

保留旧Web回滚镜像及服务日志，仅recreate Web；实际revision、健康和HTTP
入口通过。服务器配置哈希及其余47个容器的镜像／启动时间保持，数据库
head仍为0186_mcp_authentication；API／stream-api／worker、Provider与既有
Runtime均未更新。

公网HTML与Agent深层路由一致，两项入口资源和三项顶栏JS／CSS模块资源
SHA-256与运行镜像一致，API鉴权边界通过。全新Chromium的平台登录、
深层路由和根登录页通过；4783条完整网络事件中部署前缀API请求通过，
根路径API请求为0，临时浏览器全部回收。另以隔离账号API夹具加载实际
已发布静态资源，验证固定菜单收起／展开、隐藏标签提升、168px宽度、
Escape及关闭补位；无JavaScript错误或根API请求，未写入实际用户资源。

remote-release-finish成功，回收两项超过保留期限且无引用的受管上下文；
保留最近24小时上下文、实际路径引用及每仓库一个回滚镜像。收尾后再次
核验Web版本／健康、数据库head、服务器配置与47个保护容器通过。未push，
无后续实现切片。


### OPS-83 运行配置校验、节点状态与页面状态保留 — DONE

依赖 OPS-82 DONE。定位必填配置并就地提示、统一保存／启动布局与启动门控，
区分当前流转与可提前编辑节点；保留目录和临时运行页的选择／筛选／滚动，
收窄节点配置侧栏，复用 Agent 会话的能力选择与图标。

逐步草稿与连续计划共用严格可写Agent／Gate投影，移除只读capabilities、
Gate ID与hash等审计字段，保留备用模型；修复已保存配置再次保存被拒绝。
必填／长度／备用模型和门禁校验在提交前定位到所属Tab及模块，设置
aria-invalid与就地提示；服务端字段错误也定位到模块，输入弹窗逐项校验
URL／文件、聚焦首个缺项，普通网络或服务错误仍保留真实反馈。

保存按钮改为“保存”，与启动按钮统一高度和垂直对齐；未满足已保存配置、
必需输入、前驱接受、运行环境及无未保存编辑时，启动保持可见并置灰。
修复undefined ID相等导致所有未执行节点均显示当前标记，流转位置只按
正式NodeRun及已接受前驱解析；其他节点保持灰色且可提前编辑、保存。
节点侧栏固定350px，四个配置Tab完整可见，保留表单独立滚动。

每个临时记录独立保留执行选择，Activity重新连接不重置配置Tab及目录
滚动／信息展开状态；返回目录保留筛选、多选和分组位置。节点能力选择
直接复用Agent CapabilityManager，以能力草稿模式展示相同图标、复选框、
类型／组合筛选与键盘交互；门户渲染避免节点表单样式污染共享弹窗。
取消／关闭保留本节点前端选择，只有外层保存才提交。不新增认证语义或
Runtime执行协议。运行端口选择器同步使用既有自定义组件。

验证：42项不同的定向浏览器用例通过，覆盖字段定位、本地／服务端错误、
严格保存载荷、编辑后禁用启动及保存后正式binding路由、前驱运行期间的
后继编辑、已接受前驱的后继启动、唯一流转标记、1024／1440布局、Tab／
目录完整状态保留，以及Agent／定时会话共享能力、内置MCP、过滤／多选、
顶栏溢出和只读历史回归。截图人工核验通过。Web typecheck、定向ESLint、
production build与diff检查通过；构建仅有既有大chunk提示。唯一Alembic
head保持0186_mcp_authentication，无Platform、SDK或Runtime变更。沿用
直接部署授权，仅发布Web；发布验收待补记，无后续实现切片。


#### OPS-83 Web 发布验收

2026-10-30正式Web预检、最小上下文与发布收尾通过，发布
`11af11f0e9206083376284863ba042608fcbfd49`。源码归档SHA-256为
`f38e4b2bc3cd8e28cd7fab1a097f7146aebbba4b7d40b9cb1d3eb7b4e71fd6ed`，
linux/amd64 Web镜像ID为
`sha256:123921f080581725c7f9fde5a06f3380844483b3c62f6470a37fe54b04f42fa4`。
仅recreate Web，回滚镜像与服务日志保留；版本／健康、数据库head
0186_mcp_authentication及47个保护容器镜像／启动时间通过，服务器配置
哈希保持。公网HTML／Agent深层路由、两项入口资源与三项节点配置模块
SHA-256一致，API鉴权边界及全新Chromium三种登录／深链入口通过。
4097条完整网络事件中根API请求为0；临时浏览器回收通过。

隔离账号API夹具加载实际已发布静态资源，验证350px侧栏、启动禁用、
字段定位、共享能力图标与选择、严格保存载荷、临时Tab状态及返回目录，
无JavaScript错误及根API请求；未写入真实用户资源。受管收尾上下文候选
为10项；保留24小时上下文、实际引用及每仓库一个回滚镜像。收尾后再次
核验Web健康／版本、配置和47个保护容器通过，未push。

### OPS-BL1582 OpenHands baseline 1.58.2 Runtime 同步与 ask_user 发布 — DONE

2026-11-05。代码 commit `c03c724eb2d173af92d8f1cbadf3a4e6e3363a8b`（含 `9b83efa5`），
source commit `536244f6e26617a3932ae9ac49cadc65039effd2`，上游锚点
`ce5716a3c0a955a85bb0cc4dcfaa94d5fefcda50`，四包 1.58.2，归档 SHA-256
`8c32a625ee056641e270b3fc8c641aee61e702f7cf0de3a70db3e1f34aadef76`。

SDK 侧在 `baseline` 追加 `AskUserTool`／`AskUserAction`／`AskUserObservation` 与
`ConversationExecutionStatus.WAITING_FOR_USER_INPUT`（无提问次数上限）；平台新增
`pending-question` 路由和 `WAITING_USER_INPUT`，Case 以 ask_user 取代 `ASK_HUMAN`，
Web 新增问题卡片与侧栏“需要用户输入”标识。

镜像：服务器侧 linux/amd64 构建，Runtime `flowweave-openhands-runtime:1` 现指向
`sha256:ca43f7fbef507032ab967d49f19478b4698302b8cd25b1fe1786d7c3e2b1aa59`（旧镜像
保留为 `rollback-bl1582-pre`，digest `6939d9a0afe5`）；平台
`sha256:b1b29786171cb…`，Web `sha256:e0f455a82e565…`，均带 revision 标签。
`contract_check.py` 在构建中暴露三处针对旧上游的断言并随 1.58 更新：tmux 套接字锁参数化、
清理／tmpdir 实现、Agent Profile schema 3→4；其余契约未改。

门禁：平台投影无运行会话；原生 331 个会话为 finished 302／paused 8／error 16／idle 2／
stuck 3，无 running/starting/executing/stopping。服务器侧先备份 `state/`（2.3GB，权限 600），
再执行 `runtime-replace`（RECOVERING→ACTIVE）。替换后容器 digest、`build_git_sha`、四包
版本、provenance 与 source lock 一致；原生会话 331 个且状态分布不变；`AskUserTool` 可解析；
migration 退出码 0（无新迁移）。Agent 会话容器、终端环境 setup、插件解析和环境构建均引用同一
`:1` 镜像。公网首页、`/agent`、`/agent/schedules` 为 200，`pending-question` 路由对非等待会话返回
`pending=false`。受管收尾已执行，未 push。

未完成项：尚未用真实模型触发一次 ask_user 的端到端问答（未创建测试会话）；
FR 之外既有的 32 项架构／环境测试失败为发布前即存在，未在本次处理。

### OPS-BL1582b ask_user 不再暂停运行与 baseline e934488e5 Runtime 同步 — DONE

2026-11-05。代码 commit `768dce932cb518a5a4bdc5bdc25bce3f45aefc65`（含 `b5c73975`），
source commit `e934488e53a97377f8b35d1b564086a1092a6bfa`，上游锚点不变，四包 1.58.2，归档
SHA-256 `55d2f19690ae2a3e7ec7993db697626a829f71b8ab754358549e75845026e4fd`。

行为：`ask_user` 支持 `questions`（至多 3 个），调用后不改变原生执行状态；模型决定继续工作或
以一条总结收尾。开放问题＝活动分支上最新 ask_user ActionEvent 之后无用户消息。用户回复通过
V5 消息信封的 `answered_question` 携带被回答问题，前端以单行引用展示。

镜像：服务器侧 linux/amd64 构建，Runtime `flowweave-openhands-runtime:1` 现指向
`sha256:545557289c5761bc05dc8feb2b3595bea4aad48ac27453dce0cb2d0bc9afc243`（旧镜像保留为
`rollback-e934488e-pre`，`ca43f7fbef50`）；平台 `sha256:66793ea87a50…`，Web
`sha256:f2a9e0974d50…`。镜像内 `contract_check.py` status ok。

门禁与切换：原生会话 336 个，error 16／finished 307／idle 2／paused 8／stuck 3，无
running/starting/executing/stopping；服务器侧先备份 `state/`（压缩包权限 600，gzip 校验通过；
备份期间仅一个已 finished 的历史会话目录被读到变化）。migration 退出码 0，随后重建
runtime-provider／api／stream-api／worker，再执行 `runtime-replace`（RECOVERING→ACTIVE）。
新 generation 容器 digest、`/server_info.build_git_sha`、四包版本与 source lock 一致，`AskUserTool`
可解析，原生会话数量与状态分布不变。公网首页、`/agent`、`/agent/schedules` 为 200。受管收尾已执行。

未完成项：尚未用真实模型触发一次“ask_user 后继续工作”的端到端问答（未创建测试会话）；
`tests/architecture` 既有 11 项失败与发布前一致。

### OPS-BL1583 ask_user 真实阻塞等待与 baseline b2131e0ef Runtime 同步 — DONE

2026-11-05。代码 commit `d7ee30ead23c266db03a30cc35c5a1bb81e7f624`（含 `2aa3d164`），source commit
`b2131e0ef31a459486f6bd716e150c7e710c8a78`，上游锚点不变，四包 1.58.2，归档 SHA-256
`a7defbd65c78ba5e1fa26b4dd5eca3f7ddc9a546a02fc5a4873f6cb3e3e12f9a`。

行为：`ask_user` 调用后会话进入原生 `WAITING_FOR_USER_INPUT` 并停止（同批含 finish 除外）。跳过不发送任何消息、
保持等待；会话区的提问行提供“回答问题”重新打开卡片。运行中提交为追加消息，等待／暂停时提交为新消息。
下一条用户消息是否构成答复由模型判断（未回答则重新提问）。

镜像：Runtime `flowweave-openhands-runtime:1` 现为 `sha256:d48c26d42c72…`（旧镜像保留为
`rollback-e934488e-pre2`，`545557289c57`）；平台 `sha256:29de7e1786b5…`，Web `sha256:8333c017ba62…`。
门禁：原生会话 355 个，error 16／finished 321／idle 2／paused 13／stuck 3，无运行态；服务器侧先备份 `state/`
（权限 600，gzip 校验通过；仅一个历史 finished 会话目录在备份期间变化）。migration 退出码 0，随后重建
runtime-provider／api／stream-api／worker／web，再执行 `runtime-replace`（RECOVERING→ACTIVE）。新容器 digest、
`build_git_sha`、四包版本与 source lock 一致，会话数量与状态分布不变，`/flowweave/`、`/agent`、`/agent/schedules` 为 200。

未完成项：尚未用真实模型端到端触发一次 ask_user 阻塞问答（未创建测试会话）；`tests/architecture` 既有 11 项失败与发布前一致。

### OPS-BL1584 ask_user 部分回答后仅重问未答问题与 baseline 89dd0d1b0 同步 — DONE

SDK `baseline` 提交 `89dd0d1b0c9bccdee8bbae4eb710500d12115455`：`ask_user` 描述要求模型在用户只回答部分问题时先回应已答内容，再仅对未答问题重新调用 `ask_user`。归档 SHA-256 `63b3aebec0a76e305961040a68452a7e05e99e578b6cbf83c96072b656c32b0f`。Web 端仅发送已答问题（`ec3e5a50`）。2026-11-05 以 commit `5bf11a77d330ecd9ac36697247eb6bca18429ede` 完成 runtime 范围发布：Runtime `flowweave-openhands-runtime:1` 现为 `sha256:848f9d5f5c0a…`（旧镜像保留为 `rollback-b2131e0e-pre`，`d48c26d42c72`）；平台 `sha256:177c6ad06108…`，Web `sha256:37c2d3713bb8…`。门禁：原生会话 357 个，error 16／finished 321／idle 2／paused 15／stuck 3，无运行态；服务器侧先备份 `state/`（权限 600，gzip 校验通过；一个历史会话目录在备份期间变化）。migration 退出码 0，随后重建 runtime-provider／api／stream-api／worker／web，再执行 `runtime-replace`。新容器 digest、`build_git_sha=89dd0d1b0…`、四包 1.58.2 与 source lock 一致，`ask_user.py` 含新描述，公网首页、`/agent`、`/agent/schedules` 为 200。

未完成项：尚未用真实模型端到端验证“只答部分问题后模型回应并重新提问”；`tests/architecture` 既有 11 项失败与发布前一致。

### OPS-BL1585 ask_user 先处理已答问题再重问与 baseline 805bb3fe0 同步 — DONE（已部署 7c1e7604）

SDK `baseline` 提交 `805bb3fe0a57cdc3e383e26019fa216a6892e608`，归档 SHA-256 `eaf4322c182d2ea80202840b43834cb72697371e479eca91aaf03dc458adb208`。线上试验（`89dd0d1b0`）发现模型在用户只答一题后立即重新调用 `ask_user`，没有先做已答问题对应的实际工作；描述改为：先依据已答内容完成实际工作并汇报，再仅对未答问题重问。Web：提问卡片出现导致会话容器变矮时，跟随最新内容的会话保持贴底，不被卡片遮挡。已随合并提交 `7c1e76046f5bc99e36951feb48145b9e2eb72b4b` 发布（含远程 origin 的 `1ee81f3b` 与另一会话的 Git 分支功能）：Runtime 镜像 `flowweave-openhands-runtime:1` = `bl-805bb3fe`（sha256:7ed73c05…），platform/web 镜像带 revision 标签，migration 退出码 0，runtime-provider/api/stream-api healthy，`runtime-replace` 后 `/server_info.build_git_sha=805bb3fe…`，公网 `/flowweave/`、`/agent`、`/agent/schedules` 均 200；发布前备份了 Agent 工作区 state。回退锚点：`rollback-89dd0d1b-pre` 标签。
