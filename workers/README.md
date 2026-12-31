# Workers（Celery 异步任务）

采集、分析、规则投递、定时报告与运维清理在独立进程中执行；**业务账本（PollRun、Job、Delivery、ReportSchedule 等）保存在数据库**，Redis 只传递消息。Redis 重启或消息丢失后，beat 与数据库中的待处理状态会再次驱动任务。

## 模块

| 文件 | 职责 |
| --- | --- |
| `workers/celery_app.py` | Celery 应用、队列/路由、beat 计划；broker 与 result backend 取 `FSR_REDIS_URL`，默认 `redis://redis:6379/0` |
| `workers/jobs.py` | 同步任务实现（可直接在 pytest / 脚本中调用，无需 Redis） |
| `workers/tasks.py` | `@celery_app.task` 壳，只把参数转交给 `workers.jobs`；同时导出 `*_sync` 别名 |
| `workers/__init__.py` | 本地从仓库根导入时把 `apps/api` 加入 `sys.path` |

容器内镜像把 `apps/api/` 平铺到 `/app`，`PYTHONPATH=/app`，因此 `from app...` 与 `-A workers.celery_app` 均可解析；本地开发/测试只需 `from workers.jobs import ...`（`workers/__init__.py` 会补路径，进程环境仍需先设置 `FSR_DATABASE_URL` 等配置）。

## 队列与任务

Worker 消费：`-Q default,polling,analysis,delivery,reports`。

| 队列 | 任务 | 说明 |
| --- | --- | --- |
| `polling` | `workers.tasks.dispatch_polling`、`workers.tasks.poll_source(source_id)` | 挑选到期来源入队；单源抓取写入 |
| `analysis` | `workers.tasks.analyze_event(event_id)` | 离线抽取事件事实 → 待核修订 / Claim / AnalysisRun |
| `delivery` | `workers.tasks.evaluate_rules(now?)`、`workers.tasks.deliver_pending(limit=50)` | 规则评估入账、站内投递与重试 |
| `reports` | `workers.tasks.generate_reports(now?)` | 定时计划生成当期草稿 |
| `default` | `workers.tasks.maintenance()`、`workers.tasks.run_restore_drill(backup_id?)` | 保留期清理、恢复演练记录 |

Beat 计划（可经 `FSR_POLL_DISPATCH_INTERVAL`、`FSR_RULE_EVAL_INTERVAL`、`FSR_DELIVERY_INTERVAL`、`FSR_REPORT_INTERVAL` 调整秒数）：

- 每 60s：`dispatch_polling`、`evaluate_rules`
- 每 30s：`deliver_pending`
- 每 300s：`generate_reports`
- 每日 03:30：`maintenance`
- 每月 1 日 04:10：`run_restore_drill`

## 关键语义

### 1. 采集（`poll_source`）

- 计算 `run_key = poll:<sourceId>:<时间桶>`（桶宽为 `schedule_seconds`，最小 60s）；同一键已有 `PollRun` 且状态为 `succeeded`，或 `running` 且租约未过期时跳过（`status=skipped`）。`force=True` 用于人工重试，生成新键。
- 租约 15 分钟：领取时写入 `PollRun.status=running/lease_until`；写入前再次校验租约，过期被重领的旧任务不会回写（`lease_lost`）。
- 抓取在数据库事务外执行。使用 `collect.fetch_text`（协议/主机白名单/私网与元数据地址拦截）与 `parse_rss/parse_json_api/parse_web_diff`、`normalize_item`；首次接入（无 `lastRunAt/lastBackfillAt/liveSince`）调用 `collect.apply_history_window(now, days=7, limit=100)`，以 `historical=True` 写入；`ingest_items` 始终 `suppress_delivery=True`（轮询本身不直接产生通知）。
- 写入前经过 `content_quality` 入库质量门槛：占位/过短/乱码标题、促销优惠券/通稿垃圾、点击诱饵标点、批次内重复 URL 与来源级 `includeAny/excludeAny` 词过滤会被拒绝；拒绝数与原因写入 `PollRun.counts.rejectedByQuality/qualityRejections` 和 `source.poll` 审计，不生成 Post/Evidence。通过的原文在 `Post.raw` 保留 `channel/subcategory/qualityTier/catalogId`，供 `/posts`、`/feed`、`/events` 按四频道筛选。
- **水位语义**：`collect.ingest_items(historical=True)` 只写 `lastBackfillAt/lastBackfillCount`，不推进主轮询水位；worker 在首次成功后写入 `cursor.liveSince=now`，后续只把 `publishedAt >= liveSince` 的条目作为实时新增写入（更早的未入库条目留给显式回补），首次非历史写入后游标同时保留 `lastRunAt` 与 `liveSince`。已有 `lastRunAt` 但无 `liveSince` 的来源按普通实时轮询处理（去重键兜底）。
- 成功（含首次历史窗口）后 worker 恢复 `Source.state=active`（仅从 `error` 恢复，不改变 `paused`）、`last_ok_at` 归零失败计数由写入/worker 更新；`poll_source` 不写 OutboxEvent（当前无消费者，投递账本即事实来源）。
- 白名单（`FSR_ALLOWED_OUTBOUND_HOSTS`）为空、无外网、解析或写入失败：`record_source_failure` 递增 `consecutive_failures`，达到 `health_threshold`（默认 3）将 `Source.state` 置为 `error`；成功写入后清零并恢复 `active`。失败与成功各写一条审计（仅计数与状态，不含正文/URL 凭据）。
- 游标、原文、修订、证据与搜索块同事务提交；`web_diff` 的上一版快照保存在 `Source.config.lastSnapshot`（截断 500k 字符）。
- `dispatch_polling` 只处理 `active/error` 且非 `manual` 的来源；连续失败按 `2^min(failures,4)` 退避（上限 24h）。它通过 `send_task` 入队，broker 不可用时返回 `failed` 计数而不抛出。

### 2. 分析（`analyze_event`）

- 调用 `ai.offline_analyze_event`，再用 `ai.validate_analysis` 做契约校验（证据存在且 active、`link_only` 不入事实、数字须在引文中出现）。离线路径不发起任何外部模型请求，`AnalysisRun.model="offline-rules"`。
- 仅当当前 `EventRevision`（`event.current_rev`）不存在时写入新修订（`created_by=None`、`status="pending"`、`verification="pending"`）、Claim 与（若有）Impact；**不修改 Event 的标题、摘要、分数、核实状态**。
- 已有人工修订（`created_by` 非空）或已核实/分歧/撤回的修订：返回 `skipped/human_revision_protected`，不覆盖。
- 同一缓存键（事件、当前修订、证据摘要）已有成功的 `AnalysisRun` 时返回 `cached`。
- 预算耗尽（`ai.budget_status().paused`）：记录 `status="skipped"` 的 AnalysisRun 并返回 `paused`；`force=True` 可跳过预算保护（仅供显式运维）。

### 3. 规则评估（`evaluate_rules`）

- 复用 `app.services.delivery`（与 API 的规则预演/立即评估、投递账本共用同一实现）：`build_event_documents(db, owner, events)` 生成文档，`evaluate_rule_for_events(db, rule, documents, now=..., commit=False)` 做判断与入账；成功后写 `rule.evaluate` 审计（仅计数）并提交。
- 输入：`Rule.enabled=True`、`status != "archived"`、规则所有者存在且 active；事件为规则所有者可读（`readable_condition`）且位于规则范围及上下级范围、`status=active`、未合并、未撤回、在回看窗口内（`FSR_RULE_LOOKBACK_DAYS`，默认 30 天，最多 500 条/规则）。无效 predicate 计入 `invalidRules`。
- 服务内部行为（摘要回执）：
  - 即时站内命中 → 生成 `delivered` 的 `alert` Delivery、回执与 InboxItem（`delivery:<id>:<recipient>` 幂等），按 `delivery_key` 合并多规则 `ruleIds/reasons`；
  - 静默时段（`in_quiet_window`）与每日限额超额 → 合并为 `scheduled` 的 `digest` Delivery（每规则/收件人/渠道/本地日一条，含 `payload.items`），到点后在下一次规则评估开头由 `_deliver_due_digests` 再次鉴权、剔除失权项并生成单条摘要 InboxItem；
  - 收件人逐个 `can_read`；`in_app` 无 `userId` 时按渠道范围可见成员展开（无成员回退规则所有者）；外部目标和显式收件人按规则所有者/指定用户校验可读性。
  - 外部目标仅在渠道已启用、已审批、且环境开关与运行时 `outbound.externalDeliveryEnabled` 同时开启时生成 `pending` 的 `alert` Delivery（静默时段/每日限额时生成 `scheduled` alert，到点由 `deliver_pending` 发送），并计入 `externalScheduled`；不满足条件的目标计入 `externalSkipped`，不伪造成功。评估器自身不发起网络请求。
- `evaluate_rules` 自身只返回汇总计数（`rules/skippedRules/invalidRules/errors/matched/immediate/delivered/inboxCreated/scheduled/deferred/suppressed/deduplicated/externalSkipped/externalScheduled/deliveredDigests/cancelledDigests`）。重复消费由服务唯一键与账本去重，`errors` 表示单规则异常已回滚并继续其他规则。

### 4. 投递（`deliver_pending`）

- 处理**非 digest** 的 `pending/retry_wait`（`next_attempt_at` 为空或已到）与 `scheduled`（`scheduled_for` 已到），按 `created_at, id` 排序，最多 `limit`（上限 500）。`digest` 行由 `evaluate_rules` 复用的 delivery service 到期汇总，本函数不拆条投递（避免破坏静默汇总语义）；`unknown` 永不自动重试。
- **站内**（`channel_id` 为空或渠道 `kind="in_app"`）：发前重新鉴权（用户 active、`can_read`、事件未撤回/未合并）；以 `delivery:<deliveryId>` 为 `InboxItem.dedupe_key` 幂等创建站内条目（标题来自 payload/事件标题，不写正文），Delivery 置 `delivered`，写 `DeliveryReceipt(state="delivered")`。
- **外部渠道**：通过 `app.services.channel_adapters.send_external_channel` 发送，支持飞书、企业微信、钉钉（加签）、Bark、通用 Webhook 与 SMTP 邮件。默认 `FSR_EXTERNAL_DELIVERY_ENABLED=false` 或运行时策略关闭时不发送，Delivery 置 `failed`、`last_error="external_delivery_not_enabled"`；未批准/停用渠道记 `channel_not_approved`/`channel_disabled`；目标需通过出站白名单与 SSRF/DNS 校验，配置/凭据缺失记永久失败 `channel_config_error`。结果按 `delivered`、`retry_wait`、`unknown`、`dead`、`failed` 写回并生成 `DeliveryReceipt`，不伪造成功，响应/回执/日志不包含 Webhook 地址或密钥。
- **重试**：站内与外部可重试失败共用 1/5/30 分钟退避（第 4 次进入 `dead`，`retry_wait` 到期后由下一次 `deliver_pending` 重试）；`unknown`（请求可能已到达提供方但未获明确回执）永不自动重试（查询不包含，入口直接跳过）；永久配置错误直接 `failed` 不重试。每次尝试写回执。
- 撤权/停用/事件撤回或合并（alert）→ `cancelled`，写回执，不创建站内条目。非法/缺失渠道、缺失收件人以 `failed`/`cancelled` 记录，不伪装成功。

### 5. 报告（`generate_reports`）

- 到期计划（`enabled=True` 且 `next_run_at` 为空或已到）按 `(schedule_id, window_key)` 防重：`window_key` 由 `cadence + timezone` 计算（日 `YYYY-MM-DD`、周 ISO `YYYY-Www`、月 `YYYY-MM`）；同时以唯一 `AppSetting.key="schedule_window:<id>:<key>"` 作为并发幂等标记。
- 只创建 `Report(status="draft")` + `ReportEdition(rev=1, status="draft", sections=[])`，继承基础报告的 owner/scope/classification；**不审批、不发布、不创建 Delivery/InboxItem**。作者与审批人分离、未审批不外发由 API/审阅流程保证。
- 基础报告缺失、`owner_id` 为空或范围不一致时跳过；随后按周期推进 `next_run_at`。

### 6. 维护（`maintenance`）

- 仅清理：过期且超过宽限期的会话（默认 7 天）、过期幂等键（宽限 1 天）、超过 30 天的浏览记录、已读超过 90 天的站内通知、超过 30 天且已完成的 OutboxEvent。
- **不自动删除**审计日志、原文/证据、事件、报告/版本、答案、AnalysisRun、备份与演练记录（这些保留期见 `docs/operations.md`，需经治理审批的操作执行）。
- `AppSetting.key="retention.hold"` 且 `value={"enabled": true}` 时整体暂停清理并写 `skipped` 审计。每次执行写 `maintenance.retention` 审计（仅计数与策略）。

### 7. 恢复演练（`run_restore_drill`）

- 记录 `RestoreDrill`：`mode="artifact_verification"`、`dataOverwritten=False`、`isolatedRestoreExecuted=False`；调用 `app.services.backup.verify_backup_artifact` 校验备份状态、清单文件位于受管目录且存在、大小/SHA-256/JSON/schema/backupId 匹配；篡改或缺失时 `status="failed"` 且 `artifactVerified=False`。**不执行真实恢复、不覆盖任何业务数据**；真实隔离 `pg_dump` 恢复流程见 `docs/operations.md`。

## 降级与运维

| 场景 | 行为 |
| --- | --- |
| Redis/broker 不可用 | 任务不入队，DB 中 `pending/scheduled` 状态保留；恢复后由 beat 再驱动。API 的同步能力（登录、阅读、搜索、规则预演、人工报告）不依赖 Redis |
| 无外网/白名单为空 | 轮询失败并累计健康失败，`Source.state` 转 `error`；不伪造采集结果。来源 `manual` 不参与轮询 |
| 未配置外部模型 | 仅离线规则抽取；`AnalysisRun.validation.externalModelUsed=false` |
| 未批准外部渠道 | 不发送，Delivery `failed` 并留回执；站内投递不受影响 |
| 预算耗尽 | `analyze_event` 记录 `skipped`，不产生新分析；阅读、关键词检索与人工报告继续可用 |
| Worker 崩溃/租约过期 | PollRun 租约到期可重领；Delivery 事务回滚后可安全重试；站内条目由 `delivery:<id>` 幂等 |

## 本地验证

```bash
# 语法检查
python -m py_compile workers/*.py

# 无 broker 直接调用同步实现（需已配置 FSR_DATABASE_URL 且数据库已迁移/建表）
.venv/bin/python -c "from workers.jobs import evaluate_rules, deliver_pending; print(evaluate_rules()); print(deliver_pending(limit=50))"

# 容器内
docker compose -f infra/docker-compose.yml exec worker \
  celery -A workers.celery_app inspect active
```

实现冒烟（临时 SQLite）：首采 7 天/100 条与历史标记、重复调度跳过、连续 3 次失败置 `error`、分析缓存与人工修订保护、规则合并/越权拦截/静默调度、站内 delivered + InboxItem + 回执、外部渠道 failed、unknown 不重试、报告同窗口防重与次周新草稿、保留期清理与 hold、恢复演练记录、1/5/30 分钟退避与 dead。

## 已知边界

- 真实外部渠道适配器已实现并经 monkeypatch 覆盖各提供方 payload/业务码/重试/unknown 路径，但测试不访问真实渠道网络；生产需配置凭据引用、审批/启用渠道、外部总开关、运行时策略与出站白名单后做真实渠道联调。
- 静默/限额摘要（`digest`）与即时投递由 `app.services.delivery.evaluate_rule_for_events` 统一生成；`deliver_pending` 不处理 digest。规则评估依赖 `worker beat` 每 60s 运行（摘要到期也由下一次评估触发），因此摘要最多延迟一个评估周期。
- `evaluate_rules` 以规则所有者作为文档可见性主体（所有者停用/缺失则跳过并计入 `skippedRules`）；收件人逐个 `can_read`。若规则需要以其他身份评估，应在 API 显式触发。
- `evaluate_rules` 依赖事件已由 API/归并流程创建；`poll_source` 只写原文/证据/搜索块与 `PollRun`，不直接建事件，也不写 OutboxEvent。
- 规则 `lang` 字段取事件首个来源语言；混合语言事件以首个来源为准。
- digest 去重（已联调）：后端已修复为扫描规则/收件人/渠道下所有状态的 digest `payload.items`；worker 冒烟验证摘要到期后 08:00 同修订不再生成 alert、当夜再次评估不新建 digest。多人多条静默汇总与 07:50 撤权剔除计数仍以 `tests/api` / 验收为准。
