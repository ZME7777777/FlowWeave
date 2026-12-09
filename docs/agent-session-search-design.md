# OpenHands 原生跨会话搜索实施契约

本设计对应 SEARCH-01；这是实施契约，不代表接口或索引已提供。部署输入仍以
`infra/openhands/source.lock.json` 为准：当前固定源码为
`7f17d4b2f2955ea0545baffd5187c28803820298`，四包 1.58.2。

## 产品语义与责任

- 保留现有大小写无关的正文包含匹配，不把中文搜索改成英文分词搜索。默认查询规范化为
  `query.strip().casefold()`；正文使用同一文本提取和 casefold 规则，不额外 NFKC 折叠。
- 首版只搜索正式 MessageEvent 中用户与 assistant 可见的文本部分，不搜索 reasoning、工具输出、
  图片编码、认证或会话设置。source 值沿用正式事件定义，不由平台猜测。
- 首版保持现有全 EventLog 范围语义，包括持久化的其他分支事件；不暗示结果必属于当前 HEAD。
  历史分支命中必须能通过正式 event ID 打开；当前事件树无法定位时显示明确状态。
- FlowWeave 决定用户可见的普通 ACTIVE binding 范围，排除子会话、临时聊天及不可见宿主，
  转换为显式原生 conversation ID 集合。Runtime Session 内实现索引、查询和分页。
- 索引是受保护的可重建派生数据；EventLog 是唯一事件事实源。控制面只保存授权、请求、
  原生搜索 locator、最小命中定位和计数，不保存正文、snippet 或索引水位事实。

## 原生契约

新增正式类型及并行 API，保持既有单会话 `/events/search` 不变：

```text
POST /api/conversation-searches
GET  /api/conversation-searches/{search_id}
GET  /api/conversation-searches/{search_id}/results?cursor=...&limit=...
DELETE /api/conversation-searches/{search_id}
```

创建载荷：`conversation_ids`、`query`、`timestamp_gte`、`timestamp_lt`、`limit`。
查询模式首版固定 substring，不暴露尚未实现的 token/phrase。UUID canonical 化、去重；建议初始
上限 1000 个 ID、256 个 Unicode code points 的查询、每页 100 条，均由正式模型约束。
时间范围采用 UTC aware datetime，拒绝无时区或倒置范围。超过输入上限显式报错，不静默截断。
FlowWeave 超过该规模时须明确报告范围限制，不能谎称搜索全部。

任务执行状态与结果完整性分离：

| 字段 | 值 | 语义 |
| --- | --- | --- |
| state | QUEUED / RUNNING / SUCCEEDED / FAILED / CANCELLED / EXPIRED | 任务生命周期 |
| completeness | PENDING / PARTIAL / COMPLETE | 对冻结请求范围的覆盖情况 |
| revision | 非负递增整数 | 一次可分页的冻结结果版本 |
| counts | requested / indexed / pending / unavailable / unreadable_events | 原生诊断计数 |

单会话不可读产生 SUCCEEDED + PARTIAL；零命中仍可 COMPLETE。全部会话失败或索引整体不可用
返回 FAILED，不能展示“没有找到”。跳过坏事件必须降级完整性。请求非法直接返回 4xx。

结果项：`conversation_id`、`event_id`、UTC `timestamp`、正式 `source`、有界 `snippet`、
`match_ranges`。snippet 只包含可见消息文本；偏移统一 Unicode code points，浏览器适配时不能
直接按 UTF-16 code units 切片。Unicode casefold 展开（如 ß）必须映射回原文范围。
正式事件删除、不可读或 hash 不符时跳过并补足页，更新完整性；禁止返回未经校验的索引正文。

按 `(timestamp DESC, conversation_id DESC, event_id DESC)` 全序分页。cursor 绑定 search ID、
授权范围摘要、查询摘要、revision、索引世代和过期时间，并验证完整性。跨请求、篡改或过期
cursor 显式拒绝。后台新增结果产生新 revision；旧 revision 翻页不能插入新命中或改变排序。
前端显式采纳新 revision 后重置分页，不能混合两个版本。

搜索 locator 不授予 Conversation 权限。所有入口沿用正式 Session 认证和已有原生父子授权；
创建、读状态、翻页及取消均校验请求主体。调用方不得凭 search ID 扩大范围。
FlowWeave 每次展示再次检查 binding 权限与 lifecycle，拒绝原生返回范围外 ID。

## 索引实现与恢复

建议实现 `openhands.agent_server.session_search`：`models.py`、`text.py`、`index.py`、
`service.py`、`cursor.py`，并新增 `conversation_search_router.py`。正式实现前读取当前固定
commit 的 EventLog append、fork、delete、持久状态目录及服务启动关闭路径；不依赖工作树 HEAD。

SQLite 是首选候选，需要在镜像中实测 FTS5；不能仅凭宿主 sqlite 功能决定上线依赖。
包含匹配采用标准化文本的 trigram 候选检索，再按同一 casefold substring 精确核验。
1–2 字符、中文短词、emoji 和 casefold 展开必须覆盖：短词使用受预算约束的文本列扫描或
专用短 gram 候选；这些路径仍异步执行，不能因为 trigram 无候选返回假阴性。
不把用户字符串直接拼接成 FTS MATCH 表达式，按字面查询构建参数。

数据库至少包含 schema metadata、message document（正式 ID、位置、UTC 时间、source、
标准化正文及 hash）、索引表、per-conversation checkpoint、短期搜索任务及 revision 结果定位。
FTS external-content 模式必须引用真实存在的正文列；不得采用无正文列的错误外部内容表定义。
数据库、WAL、SHM、备份均置于受保护的原生持久状态目录，不能通过工作区文件 API 暴露。

原生 append 成功后只投递轻量 dirty 通知，不阻塞 Agent 执行，不将索引失败传播为消息失败。
通知可能先于落盘，消费者必须从已持久 EventLog 读取并校验，不直接信任回调正文。
checkpoint 仅与对应索引文档在同一 SQLite 事务内推进；漏通知由启动和周期追赶补偿。
使用正式持久位置和 ID，验证 checkpoint 身份；fork、恢复、替换、目录重建发生身份变化时
重新对账，不能按时间或文件名猜测。被跳过坏事件独立记录缺口，不能伪装成完整 checkpoint。

单 writer 队列、有界 reader 连接、SQLite 事务和 busy timeout；是否启用 WAL 以实际持久卷
文件系统支持为门禁。不额外叠加覆盖所有查询的全局 RWLock。重建写新索引世代，完成后原子
切换，现有读者继续读旧世代。索引丢失或损坏时后台重建，保留错误诊断，不删除 EventLog。
删除会话先设查询不可见的 tombstone，再按原生删除生命周期清理文档，避免重建重新导入。

查询、回填、校验共用低优先级受限执行器；采用可协作取消的分块任务和总预算，不能把 coroutine
取消当成底层线程完成。应用关闭停止投递、取消任务并等待实际 worker 收束后关闭连接。
任务结果有有界 TTL 和容量清理；过期返回明确状态。无界消息历史搜索通过后台追赶完成，
资源预算耗尽显示 PARTIAL，不静默截断为 COMPLETE。

日志只包含稳定错误码、随机 search ID、计数和耗时，不记录 query、正文、snippet、路径、URL
或认证。指标使用低基数标签；持久化原生失败码，避免容器日志轮换后只剩通用提示。

## 按依赖实施与提交

| 切片 | 依赖 | 代码边界与验收 |
| --- | --- | --- |
| SEARCH-01 | 无 | 本契约与跟踪；文档检查、迁移 head 核对 |
| SEARCH-02 | 01 | SDK baseline 原生模型、统一文本提取、Unicode 匹配范围；模型与语义测试；不提前声明 capability |
| SEARCH-03 | 02 | SQLite 索引、短词兼容、事务 checkpoint、损坏恢复；真实文件索引测试 |
| SEARCH-04A | 03 | 单线程索引 owner、有界通知合并、批次续跑、关闭等待真实线程 |
| SEARCH-04B1 | 04A | 持久 EventLog 分块 processor、checkpoint 身份核验与续写 |
| SEARCH-04B2 | 04B1 | append/fork/delete/startup/shutdown 接线、定期对账与预算 |
| SEARCH-04C1 | 04B2 | 索引跨进程独占 owner 与失败/关闭释放 |
| SEARCH-04C2A | 04C1 | 独占 owner 下启动重建与异常进程退出后的接管 |
| SEARCH-04C2B1 | 04C2A | 持久删除围栏与单 writer 损坏恢复路径 |
| SEARCH-04C2B2 | 04C2B1 | 实际事务退出恢复、全 catalog 回填与协作批次预算；并发读者世代随 05 验收 |
| SEARCH-05A | 04C2B2 | 内部候选全序键集分页 |
| SEARCH-05B | 05A | 授权查询快照、revision/cursor、正式事件复验与完整性 |
| SEARCH-05C | 05B | 原生 HTTP API、typed client、OpenAPI 与初步真实 TCP 验证 |
| SEARCH-05D | 05C | pending 追赶、完整性/全查询预算、正向 CLI 配方与 capability 门禁收口 |
| SEARCH-06 | 05D | 固定 SDK commit/archive/source lock、实际 arm64/amd64 镜像与 contract probe；不把本地验证声称为已同步线上 |
| SEARCH-07 | 06 | FlowWeave runtime/base.py、openhands.py、mock.py：正式批量搜索与 capability 校验；范围外结果拒绝 |
| SEARCH-08 | 07 | application/search.py、模型/迁移/RLS：按 Session 调用、短 DB 事务、持久 locator、部分失败与批量读取；隔离 PostgreSQL 验证 |
| SEARCH-09 | 08 | Web gateway/client/types/Workbench：进度、部分结果、revision、错误、迟到回调隔离；类型检查与定向 E2E |
| SEARCH-10 | 09 | 固定镜像全链路与规模验收；形成可发布版本，线上 replacement 作为单独运维动作 |

每片独立 commit，更新唯一进度文档，提交后停止。SDK 的既有未提交改动不得纳入本功能；
实施时从经核对的 baseline 提交选择隔离工作树并保持 baseline 治理，不能修改 main。
新基线必须重新验证已有扩展。不得直接推进当前 source lock 到未经审计的浮动 HEAD。

SEARCH-08 优先复用现有 `is_partial` / `partial_summary` 与状态约束，避免新增重复 PARTIAL 状态。
每个 Runtime 一次创建、按页读取，不逐 binding 发起搜索；结果事件按正式 batch API 校验，避免
从扫描的 N+1 转移到展示的 N+1。旧 Runtime 保留明确不支持提示；切换启用前维持原功能，
不在半完成阶段删除旧接口。历史搜索记录保持可读，原生新 locator 按 generation 隔离。

## 最终验收

### 搜索结果分页交互修正（2026-12-09）

- 请求下一页前记录扣除拉动区域的阅读位置，追加结果时恢复该位置；加载阶段与回弹贴底逻辑互斥，不能跳到新增结果末尾。键盘与手势共用同一分页入口。
- 触摸和鼠标拖动直接跟随输入；仅释放回弹及滚轮使用短时缓动，保留松手触发、反向撤销和速度阻尼。
- 参考 [BetterScroll pull-up 实现](https://github.com/ustbhuangyi/better-scroll/blob/master/packages/pull-up/src/index.ts) 的触发、锁定与完成后重新监听的阶段隔离原则；未引入整页模拟滚动依赖，也未照搬其到阈值即触发的行为。
- 回归以追加 12 条不同结果验证阅读位置保持不变、视口不位于新页末尾；Web typecheck、原生搜索定向 E2E、搜索浮动卡布局 E2E 均通过。ESLint 无错误，仅保留既有 `bootstrap` 依赖警告。尚未部署，真实设备手感仍需体验验收。

- 中英文包含匹配、短词、大小写、Unicode 展开、emoji、多文本段与引用文本的语义一致；
  索引结果与正式扫描 oracle 对比，包含零命中和所有分页。
- 相同时间戳、搜索期间追加、fork、删除、索引重建、cursor 篡改/过期和 revision 切换无串页。
- 576 个 Conversation 的固定数据集：冷启动、回填中、暖索引、首次与后续页各测耗时、磁盘、
  RSS、线程和请求数；报告硬件与数据规模，不预先承诺毫秒级。暖索引不扫描全部 EventLog。
- 单坏事件、单不可读会话、索引损坏、kill/restart 均有明确完整性与恢复；不阻断正常发送、
  hydration、readiness 和 interrupt，资源实际释放后才归还配额。
- PostgreSQL 用户隔离、普通/子/临时会话边界、原生认证、范围注入、会话删除后命中不可见。
- 全链路以真实镜像与正式事件验收；线上另按部署文档完成预检、活跃会话门禁、replacement、
  实际 digest/四包/build SHA/provenance 核对及原会话恢复。既有 FlowRun Environment Version 不变。
