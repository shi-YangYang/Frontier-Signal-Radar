# 服务边界、依赖选择与处理合同

## 1. 总体架构

采用**前后端分离的模块化单体**：同一代码库可独立部署 API、Web、Worker 与调度器；采集、模型处理、报告与通知通过异步任务解耦，任务账本保存在数据库（不用 Redis 作为唯一事实来源）。业务验收与框架解耦。

| 层 | 选型 | 说明 |
| --- | --- | --- |
| Web | Next.js（App Router）、React 19、TypeScript、Tailwind CSS v4、**beui**（MIT，shadcn registry 源码拷贝，基于 Motion）+ Apache ECharts | 响应式用户端与管理端、深浅主题、键盘导航、可读数据表、错误边界、beui 动效组件 |
| API | Python 3.9+、FastAPI、Pydantic v2、SQLAlchemy 2、Alembic | 服务端授权、输入输出校验、OpenAPI、数据库版本管理、pytest |
| 数据 | PostgreSQL 16 + pgvector（生产 Compose）；SQLite（本地/测试兼容） | 事务状态、可重建搜索索引、证据定位；向量不可用时全文降级 |
| 异步 | Redis 7 + Celery（worker + beat） | 采集、分析、通知、导出分队列；任务账本/outbox 在数据库 |
| 文件 | 私有挂载卷/对象存储接口 | 备份、导出、快照；下载经授权处理器，不暴露永久直链 |
| 网关与部署 | Nginx、Docker Compose | 同源 `/api/v1` → API，其余 → Web；TLS 由部署网关终结；健康/就绪检查 |
| 测试 | pytest + httpx、TypeScript typecheck、Next build | API 集成测试使用隔离 SQLite + 冻结时钟 + Mock 模型/渠道；演示数据开关显式启用 |

**beui 使用说明**：beui（`beui.dev`，上游 `github.com/starc007/ui-components`，MIT）以源码方式引入（`beui.dev/r/{slug}.json`），本项目使用其 Card、Alert、Button Base、Input、Select、Switch、Tabs、Animated Badge、Theme Toggle、Animated Toast Stack、Drawer、Morphing Modal、Timeline 等组件，并在 `apps/web/components/motion/` 保留来源注释与 `docs/third-party.md` 归属说明。

## 2. 目录与模块边界

```text
apps/web/                  Next.js 前端（用户端 + 管理端）
apps/api/app/              FastAPI 应用：auth/policy、routers、services、models、schemas、seed
workers/                   Celery 应用与任务（采集/分析/通知/报告/运营）
packages/contracts/        analysis.schema.json、scenario.json、契约样例
infra/                     Docker Compose、Nginx、Dockerfile、.env.example
tests/api/                 API 集成/验收测试
docs/                      产品、站点、数据、服务、部署、运维、验收、第三方归属
scripts/                   初始化、演示数据、验证脚本
```

模块职责与对外提供：

| 模块 | 持有的决策 | 对外提供 |
| --- | --- | --- |
| auth / oidc / policy | 成员、角色、范围、密级、目标可达性、会话与 CSRF、OIDC 登录 | 查询过滤、动作校验、policyVersion、撤权失效、SSO 登录闭环 |
| polling / storage | 适配器、基线、原始资讯与版本、采集计划、outbox | 原始资讯修订、证据读取、失败/健康状态 |
| intelligence | 实体、归并、事实、评分、纠错与依赖、竞品观察 | 事件快照、证据关系、影响输入版本 |
| research | 专题、画像、检索、趋势、模型网关、问答 | 受限检索、分析、可追溯回答、趋势快照 |
| collaboration | 评论、任务、报告、模板、计划、审阅、导出 | 协作对象、变更历史、发布/更正事件、HTML/PDF 导出 |
| delivery / scheduler / channel_adapters | 规则、抑制、静默、汇总、外部发送、投递账本、回执 | 预演与投递解释、重试/重放控制、站内通知与外部渠道投递 |
| maintenance / ops | 审计、清理、备份恢复、运行指标、Prometheus 导出、治理 | 健康状态、演练报告、变更追踪、成本统计、脱敏投递运维列表 |

## 3. 核心处理合同

### 3.1 采集与标准化（F02/F03）

- 适配器统一接口 `fetch/parse/normalize/validate`；支持 RSS/Atom、授权 JSON API、获准页面差异、人工提交；按源限并发与租约，超时中止并阻止过期回写。
- 首次接入默认最近 7 天、单源≤100 条、标记历史且 `suppress_delivery=true`；仅最新快照的榜单只记首个观测点；空响应不建立虚假水位。
- 原始资讯字段：来源、稳定外部 ID、规范链接、语言、原始时间/时区、首次观察、更新时间、标题、内容许可等级（`link_only` / `excerpt` / `licensed_full`）、内容指纹、来源链。许可等级同样限制检索、向量、模型输入与导出。
- 入库质量门槛在写入前执行：占位/过短/乱码标题、促销优惠券/通稿垃圾、点击诱饵标点、批次内重复 URL 直接拒绝；来源可配置 `contentFilter.includeAny/excludeAny`；拒绝计数进入轮询与回补结果，不产生原文/证据；通过项保留来源频道/子类/质量层级分类。
- 写原始资讯 + 游标 + outbox 在同一事务；失败可恢复，不越过未处理区间。白名单只去追踪参数。

### 3.2 事件归并、纠错与评分（F04）

- 同源同 ID 同指纹为重放；实质变化写新 `PostRevision`；跨来源链接保留两条报道，按来源族去重计独立出处。
- 归并按实体/动作/对象/72h 窗口/标题 Jaccard（见数据关系文档公式）；无硬冲突且同一公告 ID 明确或 M≥0.90 自动归并，0.70–0.90 待审，其余新事件；同名实体/不同单位地区不自动合并。
- 冲突事实保留双侧证据并将状态置 `disputed`，暂停确认与重大通知；一手公告可确认“发布方声明”但不能确认性能实测。
- 合并/拆分写可逆映射和操作者，手工排除优先；来源撤稿/授权失效触发依赖查找：冻结旧派生分发、标记报告、清缓存、重开受影响的已完成任务（保留原结论）、向仍有读权原收件人发送一次更正。

### 3.3 模型网关与问答（F09/F10）

- 真实模型网关已实现 OpenAI 兼容 `POST /chat/completions` 适配（`apps/api/app/services/model_gateway.py`）：支持 `openai-compatible`、`opencode-go`（自动附加 `x-opencode-session` 会话头）等提供方；部署开关 `FSR_MODEL_ENABLED` 为安全门，运行中心默认模型在其开启时覆盖 provider/model/base URL/凭据引用。凭据只接受引用（`env:` / `dsh:` 本地 / `file:`），在调用时解析，不写入日志、审计、API 响应或仓库；未配置、凭据不可用、超时/失败或输出校验不通过时明确降级为离线规则摘要（`degraded=true`、给出原因），不伪造成功。
- 问答输出经服务端二次校验：仅允许当前身份可读且非 `link_only` 的证据；`basis`/`citations` 至少各一条；`evidenceId` 必须来自本次候选集；引文片段必须逐字出现在对应证据；金额/日期等关键数字必须见于被引证据；非法 JSON/未知证据/数字不符时最多一次修复重试，仍失败则降级为离线摘要。记录模型、token、估算/上游成本、耗时与校验结果，受每日预算 80%/100% 门控；AC-53 固定评测集（6 样本）、`strict-v1`/`strict-v2` 模板对比、阈值+零安全失败门禁、激活/回滚已实现（`model_eval.py` 与 admin API/CLI），未达标不全量切换。
- 抽取/影响模板严格按 `packages/contracts/analysis.schema.json`；服务端校验证据 ID 存在可读、片段支持、事实/推断分离、数值/单位/币种一致；无支持事实返回空 facts + 非空 unresolved；校验失败有限重试（结构修复仅 1 次）后降级。
- 模型化事件增强（`ai_enrichment`）：`POST /events/{id}/analysis` 生成摘要/事实/影响/未决提案，`POST /events/{id}/impacts/generate` 按画像生成条件化影响；仅使用可读且非 `link_only` 证据，校验字段非空、证据属于候选集、关键数字/日期一致，最多一次修复，失败降级离线规则并记录 `AnalysisRun`；结果不自动修改事件或发布。画像过期返回 409，预算暂停返回 503，无权限统一 404 且不将受限证据发送给模型。
- 问答：解析时间/范围/实体并回显；按当前身份过滤后全文与可选向量各取 30，RRF `Σ1/(60+rank)`，按事件/出处去重，最多 8 个授权片段；无向量仅全文。输出短答、依据、分歧与缺口、截至时间，逐条引文到证据版本与定位；无证据拒答，不改用未授权互联网；追问重新检索授权；历史私有；调用/输出做预算与用量记录（80% 警告、100% 暂停非必要分析）；来源文本只当资料，不执行其中指令。

### 3.4 通知决策与可靠性（F11）

判断顺序：**内容可见且目标获准 → 原始资讯或事件模式 → 来源分组/源范围 → 排除项 → all/any 条件 → 状态与分数 → 去重 → 静默与限额 → 发前再鉴权**。

- 规则字段白名单：`entityId/topicId/sourceId/packId/action/score/verification/lang/keyword`；操作符 `eq/in/gte/lte/contains` 与 `all/any/exclude`；最大嵌套 3 层、每条≤30 条件；拒绝任意脚本/数据库表达式。预演与线上同一决策函数，关闭副作用。
- 合并：多规则同目标同变化合并保留命中原因；新增转载、重算分数、部署、补采不触发；更正独立类型，仅向仍有读权原收件人发送一次。
- 静默：默认 22:00–08:00（用户时区，可跨午夜），静默内容合并为一份，恢复时再次过滤失权项；新事件默认每天 10 条即时提醒，超额入摘要；更正不占普通限额。
- 发送状态：待发/延后/发送中/渠道确认/暂时失败/结果未知/死信/已取消；可重试失败退避 1/5/30 分钟；永久配置错误暂停；结果未知优先查回执/幂等键，无法确认人工决策，禁止盲重发；企业群无法核验成员时仅发站内链接，不发正文/内部标题。
- 外部渠道：`channel_adapters` 支持飞书、企业微信、钉钉（HMAC 加签）、Bark、通用 Webhook、SMTP 邮件。规则评估仅在渠道启用、已审批、`FSR_EXTERNAL_DELIVERY_ENABLED` 与运行时策略同时开启时创建外部 Delivery（即时 `pending`；静默/限额 `scheduled` alert）；worker `deliver_pending` 发前重新鉴权并通过适配器发送，写回执与状态（`delivered`/`retry_wait`/`unknown`/`dead`/`failed`）。所有 HTTP/SMTP 目标经白名单与 SSRF/DNS 校验，凭据引用为 `env:`/`dsh:`/`file:`，响应/回执/审计/日志不泄漏 URL 或密钥。管理员通过 `PATCH /admin/channels/{id}` 审批、启用、停用或撤销审批（撤销即停用，未审批启用 409）。

### 3.5 协作、报告与导出（F12/F13）

- 评论可引用事实、回复、@有权成员、编辑留痕、删除留占位；跨组转发需显示可见性差异且不自动扩权。
- 任务状态机与权限：同时认领仅一人成功（乐观锁/条件更新）；完成必须结论+依据+outcome；更正触发复核，已取消不自动复活。
- 报告发布要求作者≠审批人（当前用户不能批准自己提交的组织报告）、所有引用对受众可读；已发版本不可变，更正生成新版本并保留旧版；导出经授权处理器并写文件头/水印，CSV 防公式注入；下载时重新鉴权（导出记录可追踪，不承诺收回已下载文件）。

### 3.6 组织/权限与安全（F01）

- 密码使用 scrypt（不可用时显式版本化 PBKDF2）哈希；会话令牌仅存以 `FSR_SECRET_KEY` 为密钥的 HMAC-SHA256 哈希，轮换密钥使现有会话失效；Cookie `HttpOnly/SameSite=Lax`，`Secure` 在 `FSR_ENV=production` 且运行时策略开启时设置；变更请求校验 CSRF 双提交令牌。登录限流；错误不透露用户是否存在。`FSR_AUTH_LOCAL_ENABLED=false` 时登录接口返回 403 `LOCAL_LOGIN_DISABLED`，providers 同步返回 `local=false`。
- 本地账号首管理员必须显式提供 `FSR_ADMIN_PASSWORD`（或由 `scripts/create_admin.py` 交互读取），日志不打印初始密码；`FSR_ALLOW_DEFAULT_ADMIN=1` 不会回退演示口令，缺少显式密码时跳过并记录非敏感警告。禁止停用/删除最后一个有效管理员；停用用户递增 policyVersion、撤销全部会话、取消排队/运行中生成任务与待发投递、转交待办、写审计，以上在同一数据库事务提交，异常整体回滚。
- LDAP 企业目录同步：`POST /directory/sync` 仅 admin，未配置先返回 503；凭据仅接受 `env:`/`dsh:`/`file:` 引用，分页拉取并先校验 `ldap_max_users`，按 `(issuer, subject=规范化 DN)` 创建/绑定、邮箱冲突跳过、已停用不重启用；组→scope 成员/角色按显式映射 reconcile（仅映射 scope/role，保留其他手工权限），全局 admin 仅由 `ldap_admin_group` 授予；离职用户复用停用服务清理会话/任务/待发投递；空目录保护防止批量停用；`dryRun`、单事务与脱敏审计已实现。
- 查询计数/排序/缓存/检索/分页前统一应用授权过滤；无读权对象用 404 语义，不泄漏标题/所在团队。
- 审核能力按范围绑定：只有目标 scope 或其祖先 scope 的 reviewer/team_lead 成员（或显式 `review:decide` Grant allow）且对 Review 与目标对象本身具有读权时才可列出/读取/裁决；管理员运维身份不自动读取受限项目 Review，auditor 仅通过脱敏审计查看。审核提案创建与裁决均重新解析并鉴权目标报告/版本/画像/事件/证据，拒绝跨范围引用与生效。
- 报告版本（含当前/旧版）逐版本按 audience scope/classification 重新鉴权；旧版入口不返回无权查看的当前版本正文或标识。线程历史逐答案重新鉴权，撤权答案不出现在 `/threads`、`/threads/{id}` 的问题/答案正文中；无可读答案的线程不返回或 404。
- 站外/订阅地址/Webhook 出站做协议、主机、重定向、解析地址、体积、超时限制；采集器禁止访问内网/元数据地址（可配置允许目标）。日志不记录授权头、完整 Webhook、Cookie、提问与内部画像；审计脱敏另存。

## 4. 错误、幂等与异步

- 响应读取返回 `{data, meta:{traceId, asOf, nextCursor}}`；创建返回 201；异步 202 + jobId；游标绑定查询/权限版本/排序值/ID，过期 410；`expectedVersion` 冲突 409；401/403/404/422/429/503 语义按任务书 4.4。
- 错误体 `{error:{code,message,fieldErrors,traceId,retryable, ...}}`，禁止堆栈与密钥。
- 写操作及状态转换支持 `Idempotency-Key`（用户+策略空间+操作+键唯一，至少 24 小时，同键异体 409）；同时兼容前端显式 `expectedVersion` 并发控制。全局幂等中间件覆盖 `/api/v1` 下 POST/PUT/PATCH/DELETE（`/auth/login` 除外）：从 Cookie/Bearer 解析有效会话用户，operation 命名空间包含当前 `policy_version` 与角色/成员/授权/ACL 摘要，成员或角色变更、停用、授权变化后不再命中旧缓存；按 `(user_id, operation, key)` 在进入业务 handler 前用唯一约束原子插入 `response_code=0` 占位（24h），并发同键请求只有一个执行，其余短轮询回填结果或返回 409 `IDEMPOTENCY_REQUEST_IN_PROGRESS`（`retryable=true`）；超过 60s 的陈旧占位可由后续请求接管。命中未过期且请求体哈希相同且已完成时重放缓存状态码/JSON，不同返回 409 `IDEMPOTENCY_KEY_REUSED`；仅回填 2xx JSON 响应（24h），异常、4xx/5xx、文件下载与大响应释放占位且不缓存；CSRF 校验先于幂等处理，中间件故障只返回通用错误不泄漏堆栈。接口内 `idempotent()` 使用独立 operation 命名空间并同样拼接策略空间，二者不冲突。SQLite 连接设置等待超时并对 `database is locked` 做有限重试，保证并发独占不产生 500。
- Job 账本在数据库：租约超时重领，generation 防旧任务回写；Redis 异常时数据库待处理任务保留，恢复后补发；定时计划按 `(schedule_id, local_date, window)` 防重。

## 5. 外部依赖与配置边界

| 能力 | 本地/测试 | 生产配置 |
| --- | --- | --- |
| 身份 | 本地账号 + 测试冻结时钟；OIDC 用单元 mock 与真实 loopback HTTP IdP 测试；LDAP 用 ldap3 MOCK_SYNC 测试 | OIDC 授权码 + PKCE 已实现，配置 issuer/client_id/secret 后启用；LDAP 企业目录同步已实现（绑定密码引用、组→scope 映射、离职停用、空目录保护），未配置明确返回 503 |
| 模型 | 离线规则摘要回退；测试用 mock；真实网关已用凭据引用本地实测 | `FSR_MODEL_*` 指向 OpenAI 兼容企业网关；凭据仅存引用，出站白名单与预算门控 |
| 渠道 | 站内通知 + 适配器 mock/模拟 HTTP/SMTP 测试 | 飞书/企业微信/钉钉/Bark/通用 Webhook/邮件，凭据引用 + 审批/启用 + 外部投递双重开关 + 出站白名单 |
| 采集 | RSS/人工提交 + 测试源；Mock HTTP 服务 | 授权 API/供应商/获准网页差异；出站白名单与 SSRF 防护 |
| 数据库/队列 | SQLite + 内存任务/同步执行（测试）；Compose 可跑完整栈 | PostgreSQL + pgvector + Redis + Celery worker/beat |
| 文件 | 本地私有目录（不公开直链） | 挂载卷或对象存储适配器 |

### 5.1 运行时策略与生效边界

- 管理员系统设置写入 `app_settings`，由 `app.services.runtime_policy` 统一读取并与环境变量默认合并：`retention` 读取 `postDays/auditDays/exportDays`（数据库优先，环境 `FSR_RETENTION_*`/`FSR_RETENTION_DAYS` 兜底），worker `maintenance` 下次运行生效；`model_budget.dailyBudgetUsd` 数据库优先、`FSR_MODEL_DAILY_BUDGET_USD` 兜底；`outbound.externalDeliveryEnabled` 与 `FSR_EXTERNAL_DELIVERY_ENABLED` 为 AND 门，渠道测试与 worker 投递均读取有效值；`security.sessionCookieSecureInProduction` 需生产环境且策略开启，下次登录/清 Cookie 生效；`features.demoData` 与 `FSR_DEMO_DATA` 为 OR 关系，下次种子/启动生效，保存策略不会立即创建或删除数据。
- `features.allowPublicRegistration` 不保留（产品无公开注册），API 拒绝该字段，前端不再展示。策略 GET 返回 `settings` 与 `effective` 有效状态；PATCH 写脱敏审计，不暴露模型凭据等非策略 `app_settings`。

所有外部账号、网关、模型密钥以配置接口抽象；未配置时界面明确标注不可用，不伪造连接成功。真实外发、生产部署、导入公司数据与授权动作需部署方确认后启用。
