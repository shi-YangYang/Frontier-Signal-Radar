# FSR API（Frontier-Signal-Radar 后端）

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
- `FSR_OIDC_ENABLED/FSR_OIDC_ISSUER/FSR_OIDC_CLIENT_ID`：未配置时 `/auth/oidc/start` 返回 503；配置后当前基线返回 501 接入说明。
- `FSR_DIRECTORY_ENABLED`：未配置时 `/directory/sync` 返回 503，配置后返回 501 接口占位。
- `FSR_MODEL_PROVIDER/FSR_MODEL_BASE_URL/FSR_MODEL_NAME/FSR_MODEL_ENABLED/FSR_MODEL_API_KEY_REF`：真实 OpenAI 兼容网关（支持 `opencode-go` 与 `openai-compatible`）；凭据用 `env:NAME`/`dsh:NAME`（本地）/`file:/path` 引用，禁止明文；未启用、失败或引文/数字校验失败时明确降级 `offline-rules` 并标 `degraded`。`scripts/check_model.py --live` 可验证连通性，详见 `docs/model-integration.md`。消息源目录与实测见 `docs/source-research.md`。
- `FSR_EXTERNAL_DELIVERY_ENABLED`、`FSR_ALLOWED_OUTBOUND_HOSTS`、`FSR_STORAGE_DIR`。

审计日志不会写入密码、会话令牌、CSV 内容、报告正文或完整 Webhook；`GET /audit` 读取时再次脱敏。

## 测试与校验

在仓库根目录执行：

```bash
.venv/bin/python -m pytest tests/api -q
.venv/bin/python -m compileall apps/api/app
rm -f /tmp/fsr-migration.sqlite3
FSR_DATABASE_URL=sqlite:////tmp/fsr-migration.sqlite3 .venv/bin/alembic -c apps/api/alembic.ini upgrade head
```

集成测试（`tests/api/`）使用每个用例独立的临时 SQLite 与 `TestClient`，不访问外网；覆盖登录/CSRF、跨团队与管理员的受限内容隔离、停用用户、来源试取/补采、证据许可、趋势口径、问答引用与拒答、规则预演/去重/静默摘要、任务乐观锁、报告审阅/发布/更正/导出、审计脱敏、运营指标、备份演练与空库迁移等关键路径。当前共 80 个用例。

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
├── routers/           auth/sources/events/search_personal/research/profiles_answers/rules_inbox/collaboration/reports/governance/submissions
└── services/          scoring/rules_engine/search/ai/collect/delivery
```

## 已实现的降级与边界

- OIDC、LDAP/目录同步、真实付费模型网关、真实外部渠道、完整 PostgreSQL `pg_dump`/恢复均未在本基线中联网执行；对应接口返回明确 503/501/403 或离线规则/模拟回执。
- 本地搜索使用服务端分词扫描与过滤，不依赖 pgvector；`/ready` 与趋势响应标注向量/Redis/模型降级。
- 备份创建的是带 checksum 与表计数清单的本地文件；恢复演练只做非破坏性清单/完整性检查，不覆盖生产数据，也不声称实际 RPO/RTO。
- 规则评估与 worker 复用 `app.services.delivery`（`build_event_documents` + `evaluate_rule_for_events`）；本地评估器不发送外部渠道。相同事件修订按收件人/渠道去重，静默与超限合并为摘要并在到期时重新鉴权。
- 本机 Python 3.9 若链接 LibreSSL 不提供 `hashlib.scrypt`，会自动使用带版本前缀的 PBKDF2-SHA256 回退；标准环境优先使用 scrypt。
