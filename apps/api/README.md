# FSR API（Frontier Signal Radar 后端）

FastAPI + SQLAlchemy 2 + Alembic 后端，生产使用 PostgreSQL 16 + Redis/Celery，测试与轻量本地运行使用 SQLite。所有接口前缀 `/api/v1`，OpenAPI 位于 `/api/v1/openapi.json`，Swagger 位于 `/api/v1/docs`。

## 启动

在仓库根目录执行：

```bash
python3 -m venv .venv
.venv/bin/pip install -r apps/api/requirements.txt
.venv/bin/alembic -c apps/api/alembic.ini upgrade head
FSR_DEMO_DATA=1 .venv/bin/python scripts/seed_demo.py
FSR_DEMO_DATA=1 .venv/bin/uvicorn app.main:app --app-dir apps/api --port 8000 --reload
```

也可以进入 `apps/api` 后使用 `alembic upgrade head` 与 `uvicorn app.main:app`。首次体验可加 `FSR_AUTO_CREATE=1`，让启动时自动建表；生产环境应使用 Alembic 迁移。

演示开关 `FSR_DEMO_DATA=1` 会创建虚构场景“白桦云/云舟”，账号密码统一为 `demo1234!`（仅限本地演示）：

| 账号 | 范围与角色 |
| --- | --- |
| `admin@frontier.local` | 全局 admin，仅 company 成员（不自动读取受限项目） |
| `auditor@frontier.local` | 全局 auditor |
| `employee@frontier.local` | team-product employee |
| `analyst@frontier.local` | team-product analyst |
| `reviewer@frontier.local` | team-product reviewer |
| `lead@frontier.local` | team-product team_lead |
| `eng@frontier.local` | team-engineering employee + project-eng-secret 成员（可读受限事件） |

生产默认不创建虚构数据。默认管理员必须显式提供 `FSR_ADMIN_PASSWORD`；`FSR_ALLOW_DEFAULT_ADMIN=1` 但未提供密码时不会创建或更新账号（默认邮箱可通过 `FSR_ADMIN_EMAIL` 修改）。同时显式开启且提供密码时，若默认邮箱账号已存在，会更新为提供的密码并确保具备 `admin` 角色且处于 `active` 状态。演示数据可通过 `FSR_DEMO_DATA=1` 或运行中心 `features.demoData` 策略启用，后者在下次启动/种子时生效。

## 配置

环境变量以 `FSR_` 为前缀，常用项：

- `FSR_DATABASE_URL`：默认 `sqlite:///./data/fsr.sqlite3`，生产为 PostgreSQL URL。
- `FSR_REDIS_URL`：未配置时仅使用数据库任务账本，`/ready` 与 `/ops/health` 明确标注降级。
- `FSR_DEMO_DATA`、`FSR_AUTO_CREATE`、`FSR_ALLOW_DEFAULT_ADMIN`、`FSR_ADMIN_EMAIL`、`FSR_ADMIN_PASSWORD`。`FSR_ADMIN_PASSWORD` 必须显式提供；仅 `FSR_ALLOW_DEFAULT_ADMIN=1` 不会创建管理员。
- `FSR_OIDC_ENABLED/FSR_OIDC_ISSUER/FSR_OIDC_CLIENT_ID/FSR_OIDC_CLIENT_SECRET`：真实 OIDC 授权码 + PKCE 登录；未配置时 `/auth/oidc/start` 返回 503 `OIDC_DISABLED`，启用但缺少必要配置返回 `OIDC_NOT_CONFIGURED`。可选 `FSR_OIDC_SCOPES`、`FSR_OIDC_REDIRECT_URI`、`FSR_OIDC_ALLOWED_DOMAINS`、`FSR_OIDC_AUTO_PROVISION`、`FSR_OIDC_ADMIN_ROLE`、`FSR_OIDC_REQUIRE_EMAIL_VERIFIED`、`FSR_OIDC_HTTP_TIMEOUT_SECONDS` 及显式 `FSR_OIDC_*_ENDPOINT/FSR_OIDC_JWKS_URI` 覆盖；真实 IdP 仍需环境联调。
- `FSR_DIRECTORY_ENABLED` 与 `FSR_LDAP_*`：真实 LDAP 企业目录同步；需配置 `FSR_LDAP_SERVER_URL`、`FSR_LDAP_BIND_DN`、`FSR_LDAP_BIND_PASSWORD_REF`（仅 `env:`/`dsh:`/`file:` 引用）、`FSR_LDAP_BASE_DN`、`FSR_LDAP_USER_FILTER`、`FSR_LDAP_SCOPE_MAPPINGS`（JSON 数组，组 DN→scope/role）、可选 `FSR_LDAP_ADMIN_GROUP`、`FSR_LDAP_ALLOWED_DOMAINS`、`FSR_LDAP_AUTO_PROVISION`、`FSR_LDAP_DISABLE_MISSING`、`FSR_LDAP_MAX_USERS`、`FSR_LDAP_TIMEOUT_SECONDS`；未配置时 `/directory/sync` 返回 503。仅 admin 可同步，支持 `dryRun`/`disableMissing`，写脱敏审计 `directory.sync`。
- `FSR_MODEL_PROVIDER/FSR_MODEL_BASE_URL/FSR_MODEL_NAME/FSR_MODEL_ENABLED/FSR_MODEL_API_KEY_REF`：真实 OpenAI 兼容网关（支持 `opencode-go` 与 `openai-compatible`）；凭据用 `env:NAME`/`dsh:NAME`（本地）/`file:/path` 引用，禁止明文；未启用、失败或引文/数字校验失败时明确降级 `offline-rules` 并标 `degraded`。`scripts/check_model.py --live` 可验证连通性，详见 `docs/model-integration.md`。消息源目录与实测见 `docs/source-research.md`。
- `FSR_EXTERNAL_DELIVERY_ENABLED`、`FSR_ALLOWED_OUTBOUND_HOSTS`、`FSR_STORAGE_DIR`：外部渠道支持飞书/企业微信/钉钉（加签）/Bark/通用 Webhook/SMTP 邮件，需渠道审批+启用、环境变量与运行时策略同时开启、目标在白名单内，配置地址与密钥使用 `env:`/`dsh:`/`file:` 引用。未配置时明确失败并写回执，不伪造发送成功；`unknown` 状态不会自动重试。
- PDF 导出：`POST /exports` 支持 `markdown/csv/html/pdf`；本地可执行 `.venv/bin/python -m playwright install chromium`，API Docker 镜像默认通过 Debian apt 安装系统 Chromium 与中文字体（无需 Playwright CDN），`_render_pdf` 优先使用 `FSR_CHROMIUM_EXECUTABLE` 或 `/usr/bin/chromium`。不需要 PDF 时可用构建参数 `INSTALL_PDF_BROWSER=0` 跳过（PDF 接口返回 503 `PDF_RENDERER_UNAVAILABLE`，其他导出格式不受影响）。

审计日志不会写入密码、会话令牌、CSV 内容、报告正文或完整 Webhook；`GET /audit` 读取时再次脱敏。

## 测试与校验

在仓库根目录执行：

```bash
.venv/bin/python -m pytest tests/api -q
.venv/bin/python -m compileall apps/api/app
rm -f /tmp/fsr-migration.sqlite3
FSR_DATABASE_URL=sqlite:////tmp/fsr-migration.sqlite3 .venv/bin/alembic -c apps/api/alembic.ini upgrade head
```

集成测试（`tests/api/`）使用每个用例独立的临时 SQLite 与 `TestClient`，不访问外网；覆盖登录/CSRF、OIDC 授权码 + PKCE 与 JWKS 校验、真实 loopback HTTP IdP/断网回执、本地模型 503 降级、LDAP 企业目录同步（MOCK_SYNC）、AC-53 固定评测集/模板/切换门禁/回滚、跨团队与管理员的受限内容隔离、停用用户、来源试取/补采与目录导入、**来源默认精选/质量分层/入库垃圾过滤/四频道分类与筛选**、证据许可、趋势口径、问答引用与拒答、模型化事件分析与影响生成（含降级/预算/注入防护）、规则预演/去重/静默摘要、规则可用渠道列表、外部渠道审批与真实适配器/worker 投递流、外部失败投递重新入队重试、任务乐观锁、报告模板/计划/审阅/导出（HTML/PDF）、审计脱敏、运维投递与指标接口、备份工件校验与空库迁移等关键路径。当前共 241 个用例（28 个测试模块）。来源目录 v5 共 135 个来源（63 个默认精选），支持 category/channel/subcategory 分类、来源类型过滤与入库质量门槛。

## 响应与约定

- 成功：`{data, meta:{traceId, asOf, nextCursor}}`（健康检查除外）；列表通常为 `data.items` + `data.total`，事件分页游标同时在 `data.nextCursor` 与 `meta.nextCursor`。
- 错误：`{error:{code, message, fieldErrors, traceId, retryable}}`；422 校验错误含字段列表；500 不返回堆栈。
- 每个请求生成或透传 `X-Trace-Id`。写请求（`POST/PUT/PATCH/DELETE`）需要 `X-CSRF-Token` 与 `fsr_csrf` cookie 双提交一致；仅 `/auth/login` 豁免。
- 无读权对象与不存在对象统一返回 404 `NOT_FOUND` 和“内容不可用或无权访问。”；范围过滤覆盖列表、详情、搜索、趋势、问答、导出与收件箱。
- 写操作支持可选 `Idempotency-Key`（同用户+策略空间+操作+键 24 小时内重放；同键异体 409；策略版本/成员与角色状态变化后不再命中旧缓存）。全局中间件在业务处理前原子占用幂等键，并发同键请求只会执行一次，其余等待回填或返回 409 `IDEMPOTENCY_REQUEST_IN_PROGRESS`（`retryable=true`）；4xx/5xx 不缓存。任务/报告/规则支持 `expectedVersion`，冲突返回 409 `VERSION_CONFLICT` 与 `currentVersion`。
- 权限：`company` 内部内容对组织树成员可读，但仅公司成员身份不构成 team/project 成员；`admin`/`auditor` 仅获得运维权限，不自动读取受限正文。`team_lead` 只能管理自己有治理角色的范围，成员接口不能授予全局 admin。
- 范围角色为 `employee/analyst/reviewer/team_lead`；全局角色为 `admin/auditor`。成员新增/改角色/移除（`PUT`/`DELETE /scopes/{scopeId}/members/{userId}`）与用户停用都会递增 `policyVersion`，停用立即撤销会话、取消排队/运行中作业、转交待办并取消待发消息。

## 目录

```text
apps/api/app/
├── main.py            FastAPI 应用、中间件、异常处理、健康/就绪
├── common.py          响应/游标/校验/审计/幂等辅助
├── security.py        scrypt/PBKDF2 密码、会话、CSRF、限流
├── policy.py          can_read/can_action/readable_condition
├── audit.py           审计脱敏与写入
├── domain.py          专题匹配、范围治理角色、受影响任务复开等共享规则
├── serializers.py     API 输出序列化与敏感字段遮蔽
├── seed.py            默认组织/管理员/演示数据
├── models.py          SQLAlchemy 模型
├── routers/           auth/sources/events/search_personal/research/profiles_answers/rules_inbox/collaboration/reports/governance/submissions/ops_extra
└── services/          scoring/rules_engine/search/ai/ai_enrichment/model_eval/collect/delivery/channel_adapters/oidc/directory/accounts/backup/runtime_policy/source_catalog
```

## 已实现的降级与边界

- OIDC、外部渠道、模型网关与 LDAP 已实现，并分别通过真实 loopback HTTP IdP/断网 Socket、本地模型 503、ldap3 MOCK_SYNC 与凭据引用实测验证；企业真实 IdP/LDAP/AD、第三方渠道账号和生产网络仍需部署环境联调。未配置时接口返回明确 503/403 或离线规则/模拟回执。
- 真实 PostgreSQL `pg_dump` 隔离恢复已在隔离 Compose 栈实测（dump 0.288s、207KB；恢复至全新 PG16 1.74s；计数与 Alembic 版本一致；恢复后 API 5.62s 就绪并完成登录/读取）；生产备份调度与 RPO/RTO 口径仍需部署环境确认。
- 本地搜索不依赖 pgvector；`/feed` 与 `/search` 的原文过滤、计数、相关度排序与分页已下推到 SQL，避免全量加载（500k 原文容量实测 `/feed` 0.27–1.18s、`/search` 1.0–2.2s）；`/ready` 与趋势响应标注向量/Redis/模型降级。
- 应用级 `POST /backups` 生成带 SHA-256 与表计数清单的本地 JSON（非完整数据库备份）；`restore-drills`/worker 对受管目录清单工件做非破坏性完整性校验，不覆盖生产数据；真实数据库备份恢复由 `pg_dump`/`pg_restore` 流程执行，见部署与运维手册。
- 模型评测/回滚端点：`POST /admin/models/evaluate`、`POST /admin/models/rollback`、`GET /admin/models/evaluations`（admin）；只有通过阈值且 `safetyFailures=0` 才可激活，评测历史/审计不含密钥、完整 prompt 或完整模型输出。
- 规则评估与 worker 复用 `app.services.delivery`（`build_event_documents` + `evaluate_rule_for_events`）；评估器自身不发网络请求：对已审批、启用且外部总开关开启的外部目标创建 `pending`（静默/限额时 `scheduled`）Delivery，由 `workers/jobs.py::deliver_pending` 通过 `channel_adapters` 发送并回写状态；不满足条件的目标计入 `externalSkipped`。相同事件修订按收件人/渠道去重，静默与超限合并为摘要并在到期时重新鉴权。
- 入库质量：`collect.normalize_item` 清洗标题中的 HTML 实体/行内标签并拒绝整页 HTML 文档；`collect.ingest_items` 再执行 `content_quality.assess_item_quality`（HTML 标记、占位/过短/乱码标题、促销优惠券/通稿垃圾、点击诱饵标点、来源级 `includeAny/excludeAny`，以及批次内重复 URL）；被拒条目计入 `rejectedByQuality/qualityRejections` 并进入轮询审计，不写 Post/Evidence。目录 v5 默认启用 63 个精选来源并自动导入默认组织，其余 72 个来源需显式启用；来源带 `category` 类型与 `channel/subcategory`，`Post.raw` 与 `Event` API 暴露 `channel/subcategory/sourceTier`，`/posts`、`/feed`、`/events` 支持 `channel` 过滤。
- `GET /channels`（登录用户）返回已审批、已启用且当前用户可读的渠道简要信息（id/kind/name/scopeId/external）与 `externalDeliveryEnabled`，不返回配置或凭据引用，供规则表单选择目标；`POST /deliveries/{id}/retry` 对外部失败投递只重新入队 `pending` 并写 `queued` 回执，实际发送与回执由 worker 完成。
- 运维只读接口 `/ops/deliveries`、`/ops/metrics`、`/ops/metrics/prometheus` 仅 `admin`/`auditor` 可访问，错误信息递归脱敏；事件分析接口 `POST /events/{id}/analysis` 与 `POST /events/{id}/impacts/generate` 在模型不可用/预算暂停/校验失败时明确降级并记录 `AnalysisRun`，不自动修改或发布事件。
- 本机 Python 3.9 若链接 LibreSSL 不提供 `hashlib.scrypt`，会自动使用带版本前缀的 PBKDF2-SHA256 回退；标准环境优先使用 scrypt。
