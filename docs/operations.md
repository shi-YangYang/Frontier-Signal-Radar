# 运维手册

> 适用对象：部署方运维/值班人员。当前仓库的 Compose 栈与运行中心接口提供基础可观测性与降级路径；完整监控告警需接入组织既有平台（Prometheus/日志平台/值班系统），本地不预置外部监控服务。

## 1. 监控指标与告警阈值

| 领域 | 指标 | 来源/查询建议 | 告警阈值 | 处置 |
| --- | --- | --- | --- | --- |
| API | 5xx 比例、P95 延迟、进程健康 | Nginx 日志、`/health`、uvicorn 日志 | 5xx > 1%（5 分钟）；`/health` 连续 3 次失败 | 查 `api` 日志与数据库连接；必要时重启/回滚 |
| 队列 | 队列积压、最老待处理任务年龄 | Celery/Redis 队列长度；`deliveries` 中 `state=pending/scheduled/retry_wait` 的最早 `created_at`/`next_attempt_at` | 最老任务 > 10 分钟（beat 调度间隔见 `workers/celery_app.py`） | 检查 `worker`/`beat` 是否存活、Redis 连通；恢复后由 beat 重新驱动 |
| 采集 | 来源连续失败次数、最后成功时间 | `sources.consecutive_failures`、`state=error`、`last_ok_at`；审计 `source.poll` | 连续 **3** 次失败（`health_threshold` 默认）或所有来源 24h 无成功 | 核对白名单/网络/解析；修复后 `force` 重试或等待指数退避 |
| 投递 | `failed`/`dead`/`unknown` 数量、回执缺失 | `deliveries.state`、`delivery_receipts`；审计 | 任意 `unknown` 需人工核对；`dead` > 0 或失败率 > 5% | 禁止盲重发 `unknown`；核对渠道配置与账号权限 |
| 模型 | 每日用量占比、成本 | `analysis_runs.cost_usd` 汇总 / `FSR_MODEL_DAILY_BUDGET_USD`；运行中心 | **80% 警告，100% 暂停非必要分析** | 80% 通知负责人；100% 确认分析任务进入 skipped，搜索与人工报告仍可用 |
| 备份 | 备份年龄、最近演练状态 | 备份文件/记录、`restore_drills` | 备份年龄 > 24h（试运行建议 RPO）或最近演练失败 | 立即补备份；月度恢复演练失败按第 4 节处理 |
| 报告 | 定时计划延迟、未审批草稿积压 | `report_schedules.next_run_at/last_run_at`、`reports.status` | 到期 > 30 分钟未生成或连续 2 个周期失败 | 查 `beat`/`worker` 与基础报告是否存在 |
| Web | 页面可用性、静态资源失败 | Nginx 访问日志、浏览器监控 | 首页 5xx 或登录不可用 > 2 分钟 | 查 `web` 日志与 `FSR_API_BASE_URL` |

> 内置只读运维接口（仅 `admin`/`auditor`）：`GET /api/v1/ops/metrics`（JSON 摘要）、`GET /api/v1/ops/metrics/prometheus`（Prometheus 文本，含 `fsr_events_total`、`fsr_deliveries`、`fsr_jobs`、`fsr_model_tokens_today`、`fsr_budget_paused`、`fsr_queue_degraded`、`fsr_sources_error` 等指标）与 `GET /api/v1/ops/deliveries?state=failed,dead,unknown&limit=50`（脱敏后的失败/待重试投递列表，默认过滤 `failed/retry_wait/dead/unknown`）。运行中心页面已展示指标摘要与投递重试面板；外部监控平台可按上述端点抓取，不在本基线自动创建监控资源。

## 2. 日志与 traceId

- API 响应 `meta.traceId` / 错误 `error.traceId` 用于关联请求；审计日志 `audit_logs.trace_id` 记录同一链路。工单/告警请附 traceId、发生时间（UTC）、用户/对象 ID（勿附正文或凭据）。
- 组件日志：`docker compose --env-file infra/.env -f infra/docker-compose.yml logs --since 30m api worker beat web nginx postgres redis`；Compose 默认 `json-file`，单文件 10MB、保留 3 个。
- 禁止写入日志的内容：密码/哈希、会话令牌、Cookie、完整 Webhook/渠道地址、模型与渠道密钥、用户提问与私有笔记、受限正文。`audit.sanitize` 会脱敏常见敏感键；worker 审计只记计数与状态。
- 审计查询：管理员/审计员在运行中心查看；重点动作 `source.poll`、`event.analyze`、`maintenance.retention`、`report.scheduled_draft`、`ops.restore_drill` 及 API 写入的治理动作。

## 3. 数据保留建议

| 数据 | 建议保留 | 现行自动清理（`workers.jobs.maintenance`） |
| --- | --- | --- |
| 私有问答、提问与浏览/阅读记录 | **30 天**，用户可主动清除 | 仅自动清理超过 30 天的 `readings`（浏览记录）；私有问答/答案不自动删除，需产品化“清除历史”操作或经审批的数据治理脚本 |
| 运行日志（容器/任务日志） | **30 天** | 由部署方日志系统轮转（Compose 默认 10MB×3，不含长期归档） |
| 审计日志 | **180 天**（或按组织合规要求更长） | 按管理员 `retention.auditDays` 清理（默认 730 天；运行中心策略优先于环境变量） |
| 原文/证据快照 | **90 天**（或按来源许可/合同要求） | 按 `retention.postDays` 清理**无依赖**的过期原文/证据；仍被事件证据链、报告、任务/影响、答案引文或监控观察引用的自动保留 |
| 事件元数据 | **24 个月** | **不自动删除** |
| 过期会话 | 宽限 7 天后清理 | 自动 |
| 过期幂等键 | 宽限 1 天后清理 | 自动 |
| 已读站内通知 | 90 天后清理 | 自动 |
| 已完成 OutboxEvent | 30 天后清理 | 自动 |
| 报告导出记录 | **30 天**（或按组织合规要求） | 按管理员 `retention.exportDays` 清理（默认 30 天） |
| 备份/演练记录 | 按备份策略（至少保留最近 7 份日备 + 4 份周备） | 不自动删除 |

- 自动清理定义：管理员策略 `retention.postDays` / `retention.auditDays` / `retention.exportDays`（运行中心 `/admin/policies` 保存后由 worker 运行时读取，优先于环境变量 `FSR_RETENTION_POST_DAYS` / `FSR_RETENTION_AUDIT_DAYS` / `FSR_RETENTION_EXPORT_DAYS`）；另有 `FSR_RETENTION_READINGS_DAYS`、`FSR_RETENTION_INBOX_DAYS`、`FSR_RETENTION_SESSION_DAYS`、`FSR_RETENTION_IDEMPOTENCY_DAYS`、`FSR_RETENTION_OUTBOX_DAYS`（见 `infra/.env.example`）；每日 03:30 由 beat 调度，写 `maintenance.retention` 审计（仅计数）。
- **监管/法务保留**：设置 `AppSetting`（key=`retention.hold`，value=`{"enabled": true}`）可整体暂停自动清理；解除后恢复。对审计、原文、报告、答案等法定保留数据，不因保留期到期自动删除；删除需经数据治理审批并留痕。
- 事件、报告版本、答案、分析运行与备份不自动删除；原文清理带依赖检查，存在证据链/报告/任务/影响/答案引文/监控引用时保留。清理动作均先检查 `retention.hold` 并写审计。

## 4. 备份、恢复与月度演练

- **备份**：按 `docs/deployment.md` 第 8 节执行数据库 `pg_dump -Fc` 与 `fsrdata` 卷归档，保存校验和、镜像版本/提交 SHA 与 `.env`（离线加密）；建议每日备份、异地/离线保留并定期校验可读性。
- **应用级备份清单**：`POST /api/v1/backups` 生成的 JSON 仅含 schema 版本与表计数等元数据，不代替数据库备份；写入失败会返回 503 `BACKUP_WRITE_FAILED` 并记 `failed`，不伪造完成。`POST /api/v1/restore-drills` 与 worker `run_restore_drill` 会校验清单文件位于受管目录且存在、大小/SHA-256/JSON/schema/backupId 匹配，篡改或缺失时演练失败；只做非破坏性校验，不恢复或覆盖数据。
- **恢复演练（每月）**：在隔离项目/主机上用最近备份恢复，逐项核对：
  1. 备份可解包、校验和匹配、`alembic current` 与代码迁移一致；
  2. 登录与权限：跨团队隔离、受限项目对非成员不可见、停用账号失效、管理员不可自动读受限正文；
  3. 关键数据量对账（事件/原文/报告/任务/规则/审计计数）与最近业务时间点；
  4. 发送侧保持关闭（`FSR_EXTERNAL_DELIVERY_ENABLED=false`），确认无外发；恢复后对仍有读权的原收件人更正仅人工触发；
  5. 记录实测 RPO/RTO、耗时与问题；用 `run_restore_drill` 写入 `RestoreDrill` 应用级清单工件校验记录（不执行恢复、不覆盖数据；真实 `pg_dump` 恢复仍需按本节手工验证）。
- 恢复后必须：撤销旧会话、按当前成员重算权限、确认已删除/撤权内容不复活；不要直接覆盖生产做“演练”。
- **本机隔离实测记录（2026-12-31）**：对隔离栈执行 `pg_dump -Fc`（0.288s，207,768 字节，SHA-256 `2688194a…`），恢复到全新 PostgreSQL 16(pgvector)（`pg_restore --no-owner --no-privileges`，1.74s）；`alembic_version=0a943aa6c2ad`、users/posts/events/evidence/reports/audit_logs 计数逐项一致；恢复后 API 容器 5.623s 就绪并完成登录与 events/reports 读取。本机演练 RTO≈7.36s、备份点后 RPO=0；该结果只证明流程可执行，生产 RPO/RTO 取决于备份调度、存储与目标硬件。
- **LDAP 企业目录同步**：先以 `FSR_DIRECTORY_ENABLED=false` 保持关闭；配置 `FSR_LDAP_*` 后先调用 `POST /api/v1/directory/sync` body `{"dryRun":true}` 核对 created/bound/updated/membership 变更，再执行真实同步。空目录（0 个有效用户）不会批量停用；离职停用依赖 `disableMissing`，停用会撤销会话、取消排队任务与待发投递并转交待办。`ldap_admin_group` 未配置时不会授予管理员；建议 `ldaps://` 并验证 CA 与分组属性；真实 AD/LDAP 的嵌套组需在部署侧转换为直接 `memberOf` 或扩展实现。

## 5. 模型预算与降级流程

- 会话与令牌：会话令牌在数据库只存 `HMAC-SHA256(FSR_SECRET_KEY, token)`；轮换 `FSR_SECRET_KEY` 立即使现有会话失效，需同步更新部署环境中的密钥。
- 登录 Cookie：`security.sessionCookieSecureInProduction`（运行中心可配置）与 `FSR_ENV=production` 同时为真时，会话与 CSRF Cookie 带 `Secure`；本地 HTTP 开发环境不强制。
- 外部投递：`FSR_EXTERNAL_DELIVERY_ENABLED=true` 与运行中心 `outbound.externalDeliveryEnabled=true` 为 AND 关系；任一关闭时外部渠道不外发。演示数据开关在运行中心保存后，于下一次启动/执行种子时生效（不会即时创建或删除数据）。
- **模型评测与切换（AC-53）**：在隔离库或生产变更窗口运行 `scripts/evaluate_models.py --model-id <候选ID> --prompt-template strict-v1,strict-v2 --threshold 0.8 --json`；只有确认通过门禁（`score>=threshold` 且 `safetyFailures=0`）才加 `--activate`。评测/回滚端点 `POST /admin/models/evaluate`、`POST /admin/models/rollback`、`GET /admin/models/evaluations` 均为 admin；未达标不会修改默认模型/模板，激活前记录 previous 可回滚，最近 20 次仅保留结构化摘要且审计不含密钥。本机真实模型演练在二次门禁 5/6 时正确拒绝切换，验证了“未达标不全量切”。

| 预算/状态 | 行为 | 值班动作 |
| --- | --- | --- |
| 用量 ≥ 80% | 告警（`ai.budget_status().warning=true`） | 通知负责人，核查调用量与任务必要性；准备暂停非必要分析 |
| 用量 ≥ 100% | `paused=true`：`analyze_event` 记录 `skipped`，不产生新的模型分析；关键词搜索、阅读、人工报告、规则预演继续可用 | 确认费用与预算调整；必要时关闭 `FSR_MODEL_ENABLED` 或维持离线模式；不要删除成本记录来“绕过”预算 |
| 外部模型不可用/未配置 | 自动使用离线规则抽取，`AnalysisRun.validation.externalModelUsed=false`；界面明确提示智能分析不可用/降级，不伪造成功 | 无需处置；恢复后仅人工触发重算，不自动切换提供方 |
| 外部渠道不可用 | 投递 `failed`/`dead` + 回执，站内通知照常；结果不确定记 `unknown` 且不自动重试 | 在运行中心核对 `ops/deliveries` 的脱敏错误与回执，检查渠道是否已审批/启用、外部投递总开关（环境变量与运行时策略 AND）、出站白名单、凭据引用及目标地址；修复后仅对明确失败项人工重试（外部重试只是重新入队 `pending` 并写 `queued` 回执，由 worker 真实发送），`unknown` 必须先核对提供方回执；必要时关闭渠道或外部投递开关止损 |

## 6. 故障降级与恢复

| 故障 | 影响 | 降级/恢复步骤 |
| --- | --- | --- |
| **模型/网关** | 仅智能分析受影响 | 保持离线规则；确认无外部出站；预算与降级提示可见；恢复后按需重跑 `analyze_event` |
| **搜索/向量** | 语义检索不可用 | 自动退化为 `search_chunks` 分词全文检索；核对索引/数据库连通；不承诺向量能力（当前基线未启用向量列） |
| **投递/渠道** | 外部通知无法发送 | 站内 `inbox_items` 继续；外部 Delivery 按结果进入 `failed`/`dead`/`retry_wait`/`unknown`，修好后由管理员针对失败项人工重试（`unknown` 禁止自动重试）；检查审计、回执与 `/api/v1/ops/deliveries`；先在渠道测试接口验证凭据与连通性 |
| **身份/SSO** | OIDC 或目录不可用，或本地账号被误关 | 保留 `FSR_AUTH_LOCAL_ENABLED=true` 和至少一个有效本地管理员；查看认证日志（不含令牌）；**不要**在根因未明时开启默认管理员或关闭权限校验；恢复后撤销异常会话并递增 `policy_version` |
| **数据库** | API/worker 写入失败 | 检查 Postgres 健康与磁盘/连接数；API 就绪失败不切流；必要时进入维护页（由网关返回 503），按第 4 节恢复备份；恢复后检查任务账本与幂等键，避免重复投递 |
| **Redis/队列** | 异步任务暂停，API 同步能力保留 | 重启 Redis/Celery；DB 中 `pending/scheduled/retry_wait` 与 `PollRun` 状态保留，beat 重新驱动；确认无重复投递（唯一键与收件箱去重） |
| **Worker 崩溃/租约过期** | 单任务重投 | `PollRun` 租约 15 分钟可重领；`Delivery` 事务回滚后按 1/5/30 分钟退避，第 4 次进 `dead`；旧租约回写被拒 |
| **采集源不可用** | 该源无新内容 | 连续失败 3 次置 `error` 并指数退避（上限 24h）；其他源不受影响；修复白名单/解析后手动触发重试 |

## 7. 发布、回退与变更

- 发布前：备份数据库与卷、记录当前镜像 tag/提交 SHA；确认 CI（`.github/workflows/ci.yml`）通过；评估迁移是否向后兼容。
- 发布中：按 `docs/deployment.md` 第 10 节滚动更新；观察 `/health`、队列最老任务、投递失败与 5xx；必要时暂停 `worker/beat`。
- 回退：应用用旧 tag 重建；数据如已执行不兼容迁移，按备份在隔离环境验证后恢复，不依赖自动 downgrade。
- 所有生产发布、恢复、删除、权限变更、密钥轮换须有明确授权与审计留痕；发布不自动由 CI 触发（本仓库无 CD 工作流）。
- 值班交接：记录未决告警、`unknown` 投递、备份年龄、最近演练结果与待审批变更。

## 8. 验收与运行记录

- 验收状态以 [`docs/acceptance-status.md`](acceptance-status.md) 为准，未执行项不得标为通过；工作包与用例映射见 [`docs/traceability.md`](traceability.md)。
- 每次生产变更/演练在运维记录中登记：时间（UTC/本地）、操作者、变更内容、迁移版本、验证命令与结果、回退点、遗留问题。
- 安全事件（疑似未授权访问、凭据泄漏、错误外发）：先停止 `worker/beat` 与外部渠道开关，保留日志与审计，轮换相关密钥并撤销会话；按组织流程上报，不在工单中粘贴正文或密钥。
