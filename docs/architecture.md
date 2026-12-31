# 系统架构

## 1. 总体形态

FSR 是**前后端分离的模块化单体**：一个仓库交付 Next.js Web、FastAPI API、Celery Worker/Beat、Nginx 与 PostgreSQL/Redis，由 Docker Compose 编排为可自托管栈。业务事实与任务账本保存在关系数据库，Redis 只做消息传递；外部模型、通知渠道、SSO 均为配置接口，默认关闭并显式降级。

| 层 | 选型 | 说明 |
| --- | --- | --- |
| Web | Next.js（App Router）、React 19、TypeScript、Tailwind CSS v4、beui、Apache ECharts | 用户端与管理端同仓；App Router Route Handler 按请求把 `/api/*` 转发到 `FSR_API_BASE_URL` |
| API | Python 3.11 镜像、FastAPI、Pydantic v2、SQLAlchemy 2、Alembic | 统一 `/api/v1`、`{data, meta}` / `{error}` 契约；Cookie 会话 + CSRF |
| 数据 | PostgreSQL 16（`pgvector/pgvector:pg16`）+ 私有卷；测试用 SQLite | 跨方言模型；检索以 `search_chunks` 分词全文为主 |
| 异步 | Redis 7 + Celery 5 worker/beat | 5 个队列；账本/租约/唯一键在数据库 |
| 入口 | Nginx 1.27 | `/health`、`/api/` → API；其余 → Web；TLS 由外部网关或可选配置终结 |

选型依据见 `constitution/tech-stack.md` 与 `.ai/decisions/decisions.md`（从空白工程重建、React + beui、后续可部署且不强制企业内网）。

## 2. 仓库结构

```text
apps/api/app/          FastAPI 应用：config/db/models/policy/security/audit、routers、services、seed
apps/api/alembic/      Alembic 迁移（alembic.ini 位于 apps/api/）
apps/web/app/          Next.js App Router 页面与 /api/[...path] 运行时转发
apps/web/components/   beui 源码组件（motion/，保留来源注释）与项目 UI 组件
apps/web/lib/          API 客户端、格式化、工具函数
workers/               Celery 应用（celery_app.py）、同步任务实现（jobs.py）、任务壳（tasks.py）
packages/contracts/    analysis.schema.json（模型输出契约）、scenario.json（虚构演示情景）
infra/                 Dockerfile.api/web/worker、docker-compose.yml、nginx.conf、.env.example
scripts/               verify.sh、dev-up.sh、create_admin.py、seed_demo.py
tests/api/             pytest 集成/验收测试
docs/                  产品、站点、数据、服务、部署、运维、验收、第三方归属
```

模块边界与决策归属见 `docs/service-boundaries.md`；核心实体与约束见 `docs/data-relationships.md`。

## 3. 数据流

1. **采集**：来源（RSS/JSON API/页面差异/人工）→ `collect.fetch_text/parse_*/normalize_item` → `content_quality.assess_item_quality`（HTML 文档、占位/过短/乱码标题、促销优惠券/通稿垃圾、点击诱饵、批次内重复、来源 include/exclude 过滤）→ `ingest_items` 同事务写入 `posts/post_revisions/evidence/search_chunks`、自动创建待核 `Event`/`EventRevision`/`EventEvidence` 与 `PollRun`；通过项在 `Post.raw` 保存 `channel/subcategory/qualityTier/catalogId`，被拒项计入 `rejectedByQuality` 且不入库。启动时对历史上没有关联事件的原文执行幂等回填。目录内 135 个来源中 63 个默认精选自动导入，72 个可选来源需管理员显式启用；入库前过滤 HTML 文档/页面噪声与低质量标题，目录来源主机默认允许抓取。首次接入只取最近 7 天 ≤100 条（historical），主轮询水位不推进，worker 以 `cursor.liveSince` 作为后续实时起点。
2. **事件**：事件归并/纠错/评分接口（API 服务与测试）产生 `events/event_revisions/event_evidence/claims`；`analyze_event` 仅做离线抽取，写入待核修订与 `analysis_runs`，不覆盖人工结论。
3. **读取**：今日/动态/搜索/趋势/问答/导出全部先应用 `policy.can_read` / `readable_condition`（范围 + 密级 + 角色 + 显式 ACL），无权限一率 404 语义。
4. **规则**：`evaluate_rules` 以规则所有者可见、规则范围及上下级范围内的事件调用共享 `app.services.delivery.build_event_documents` + `evaluate_rule_for_events`（与 API 规则预演/立即评估同一实现）：白名单条件 → 去重 → 撤回/抑制 → 静默/每日限额（站内合并为 `scheduled` 的 `digest`；外部目标生成 `pending` 或 `scheduled` alert）→ 即时站内投递。收件人逐个 `can_read`，唯一键合并多规则命中原因；外部目标仅在渠道启用、已审批且外部投递总开关开启时入队，否则计入 `externalSkipped`，评估器自身不发网络请求。
5. **投递**：共享 service 的即时站内命中直接生成 `delivered` Delivery + 回执 + InboxItem；静默/限额 digest 到点由下一次规则评估再次鉴权后生成单条摘要 InboxItem。`deliver_pending` 负责非 digest 的 `pending/retry_wait/scheduled`（站内/外部/更正等）发前再鉴权；站内写 InboxItem 与回执，外部通过 `channel_adapters`（飞书/企微/钉钉/Bark/Webhook/SMTP）发送并回写状态与回执，配置/凭据不足明确失败，`unknown` 不自动重试。
6. **报告**：`generate_reports` 按 `(schedule_id, window_key)` 只生成当期草稿；模板 CRUD、计划管理、审阅、发布、更正、Markdown/CSV/HTML/PDF 导出与导出历史由 API 完成并保留版本与审批人。
7. **运维**：`maintenance` 清理过期运行性数据并写审计；`run_restore_drill` 校验应用级备份清单工件完整性，不覆盖数据（真实数据库 `pg_dump` 隔离恢复按运维手册演练）；`ops/deliveries` 提供脱敏投递列表，`ops/metrics` 与 `ops/metrics/prometheus` 导出运行指标（admin/auditor）；生产模型/模板切换经 AC-53 固定评测门禁与回滚审计。

## 4. 权限、事务与幂等

- **读权先于动作**：`policy.can_read` 是详情/搜索/问答统一口径；`readable_condition` 用于列表、计数、排序、趋势、导出。`company` 的 `internal` 对组织树成员可读，`restricted` 需显式授权或对象 ACL；`team/project` 以成员身份为边界；管理员与审计员不因全局角色自动读取受限正文。
- **事务**：采集写入 + 游标、事件修订 + 证据关系、投递状态 + 回执/站内条目均同事务提交；外部副作用不放在未提交事务内。
- **幂等**：API 写操作 `Idempotency-Key`（用户 + 操作 + 键唯一，同键异体 409）；更新用 `expectedVersion`（409）；worker 使用 `PollRun.run_key`、`Delivery.delivery_key`、`InboxItem.dedupe_key`、`AppSetting.schedule_window:*`、`AnalysisRun.cache_key` 防重复副作用。
- **租约**：`PollRun.lease_until` 15 分钟，领取与写入前两次校验；Celery `acks_late` + `prefetch_multiplier=1`，worker 崩溃后消息重投，旧租约不能回写。
- **发前鉴权**：站内投递在真正创建 `InboxItem` 前重新检查用户状态、对象可读性、事件撤回/合并；失权则 `cancelled` 并留回执。

## 5. 前端与 beui

- 前端为深/浅主题、1440 桌面 + 抽屉式中屏 + 底部导航窄屏，主题色与排版变量集中在 `apps/web/app/globals.css`。
- **beui**（`https://beui.dev`，上游 `https://github.com/starc007/ui-components`，MIT）以 shadcn registry 源码方式拷贝到 `apps/web/components/motion/`，文件头保留 `beui.dev/components/motion/<slug>` 来源注释；`components/ui/beui.ts` 做统一再导出，页面按需组合。当前使用的组件：`card`、`alert`、`button`（base）、`input`、`select`、`switch`、`tabs`、`animated-badge`、`theme-toggle`、`animated-toast-stack`、`drawer`、`morphing-modal`、`timeline`、`tooltip`、`action-swap`。
- ECharts 图表由 `components/echarts-chart.tsx` 封装并提供数据表替代；不加载外网字体或 CDN。
- 浏览器请求同源 `/api/*`，由 `app/api/[...path]/route.ts` 在运行时读取 `FSR_API_BASE_URL` 转发（默认 `http://127.0.0.1:8000`）；容器内由 Compose 注入 `http://api:8000`，Nginx 亦直接把 `/api/` 代理到 API。

## 6. SQLite 测试与 PostgreSQL 生产差异

| 项 | SQLite（测试/轻量本地） | PostgreSQL 16（Compose 生产） |
| --- | --- | --- |
| 驱动 | 内置 `sqlite3` | `psycopg[binary]`（Dockerfile 额外安装） |
| 类型 | 跨方言类型（String/Text/Integer/Float/Boolean/DateTime/JSON） | 相同 ORM 模型；`DateTime(timezone=True)` 为 timestamptz |
| 并发 | 单写者，测试顺序执行 | 行级并发；投递/评估以唯一约束兜底竞争 |
| 全文/向量 | 仅 `search_chunks` 分词字段检索 | 同基线；镜像自带 pgvector，但当前模型未启用向量列，语义检索降级为全文 |
| 迁移 | 测试可用 `create_all`；空库需通过 Alembic 升级 | 容器入口 `alembic upgrade head`，启动前重试 |

SQLite 读回时间为 naive，worker 统一以 `_aware()` 按 UTC 处理；所有业务时间存 UTC，展示时区取 `FSR_TIMEZONE` / 用户偏好。

## 7. 异步任务与降级

- 队列：`default`（维护/演练）、`polling`（调度与抓取）、`analysis`（离线抽取）、`delivery`（规则评估/投递）、`reports`（定时草稿）。路由与 beat 计划见 `workers/celery_app.py` 与 `workers/README.md`。
- 任务壳（`workers/tasks.py`）只转交参数；同步实现（`workers/jobs.py`）可脱离 Redis 测试。`PYTHONPATH=/app`，镜像内 `apps/api` 平铺到 `/app`。
- 降级矩阵：

| 不可用项 | 行为 |
| --- | --- |
| Redis/Celery | DB 中 pending/scheduled/delivery 账本保留；beat 恢复后重驱动；API 同步能力（登录、阅读、搜索、预演、人工报告）不依赖 Redis |
| 外网/出站白名单为空 | 来源抓取失败并累计 `consecutive_failures`，达到阈值置 `error`；不伪造内容；`manual` 来源不受影响 |
| 外部模型 | 已实现真实 OpenAI 兼容模型网关（`model_gateway.py`，支持 `opencode-go`/`openai-compatible`，凭据引用 `env:`/`dsh:`/`file:`）；未启用、失败或校验失败时降级为离线规则并标注 `degraded=true`，达到预算上限时暂停非必要分析；详见 `docs/model-integration.md` |
| 外部渠道 | 未批准/未配置不发送，Delivery `failed` + 回执；站内投递不受影响 |
| SQLite/Postgres | SQLite 用于隔离测试与轻量本地；生产以 Compose PostgreSQL 为准 |

## 8. 安全边界

- 默认无匿名访问、无公开注册；本地账号一等；OIDC 授权码 + PKCE 登录闭环已实现（单元测试 + 真实本地 HTTP IdP 覆盖），LDAP 企业目录同步已实现（凭据引用、组→scope 映射、离职停用、空目录保护、MOCK_SYNC 覆盖）；企业真实 IdP/LDAP/AD 需按部署环境配置并联调。
- 采集与外部请求经 `collect.guard_outbound_url`：仅 http/https、主机白名单、DNS 解析后拒绝私网/环回/链路本地/元数据地址、禁止自动重定向、响应体上限与超时。
- 不把模型/Webhook 密钥写入仓库或前端；环境模板仅占位。审计只存脱敏差异（`audit.sanitize`），worker 审计只写计数/状态。
- 导出与报告发布由 API 鉴权、审批与版本控制；链接每次打开重新鉴权。
- 生产部署前置：替换 `FSR_SECRET_KEY`、数据库口令、首个管理员口令；HTTPS 由网关终结；关闭演示数据（`FSR_DEMO_DATA=0` 且 `features.demoData=false`）、`FSR_ALLOW_DEFAULT_ADMIN=0`。本地账号会话 Cookie 仅在 `FSR_ENV=production` 且运行时策略 `security.sessionCookieSecureInProduction` 开启（默认开启，可在运行中心关闭）时带 `Secure` 标志；非生产环境为 false 以便本地 HTTP 调试。生产必须同时启用 HTTPS。

## 9. 第三方与许可

- beui：MIT，`https://beui.dev` / `https://github.com/starc007/ui-components`，未使用 Pro 组件。
- 其余依赖、许可证与版本来源见 [`docs/third-party.md`](third-party.md)；项目自身许可见根目录 [`LICENSE`](../LICENSE)（MIT）。
