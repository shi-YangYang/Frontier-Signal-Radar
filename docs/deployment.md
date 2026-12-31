# 部署指南

> 本文描述仓库内提供的 Docker Compose 部署方式。本地已通过 `docker compose config`、后端 pytest（241 项，28 个测试模块）、前端 typecheck/build、真实 PDF 渲染与 `scripts/verify.sh`；并已在本机隔离 Compose 项目实际构建 `fsr-web`/`fsr-worker`/`fsr-api` 镜像、在 production 模式下以自签证书实际验证 Nginx TLS（HTTP 301、TLS 1.2/1.3、HSTS、HTTP/2、Secure Cookie、Nginx 双协议健康检查），完成 PostgreSQL 16(pgvector) 迁移/种子、Redis/Celery 真实任务投递、镜像内 Debian 系统 Chromium 真实导出 PDF、真实 `pg_dump`→全新 PostgreSQL→恢复后 API 登录/读取、50 万原文容量测试及三宽度/主题/键盘浏览器回归（证据见 `docs/acceptance-status.md` 第 2 节）。**仍需在目标生产环境验证**：真实企业 IdP/LDAP/渠道凭据与网络、公信证书链、生产备份调度与 RPO/RTO 口径、队列故障注入及目标容量。

## 1. 前置条件

- Docker Engine 24+，Docker Compose v2（建议 2.24+，以支持 `env_file.required: false`；启用 BuildKit，默认已启用）以及仓库根目录统一入口所需的 `make`。`Dockerfile.*.dockerignore` 为 BuildKit 专用忽略文件。
- 域名（生产）、TLS 证书与 HTTPS 终结（云负载均衡/网关，或自行启用 Nginx 443）。
- 宿主机端口：默认 `8080`（HTTP 预览）与 `8443`（预留给 443 映射，可改）；数据库/Redis/API/Web 端口默认不映射到宿主机。
- 资源建议：≥ 4 vCPU / 8 GB 内存 / 40 GB 磁盘（试运行档，容量需按实际负载压测）。

## 2. 快速启动本地栈

在仓库根目录执行：

```bash
make up       # 首次自动从 infra/.env.example 生成 infra/.env 并随机化本地密钥，然后构建并启动
make admin    # 交互输入密码，创建首个管理员（默认 admin@frontier.local）
curl -fsS http://localhost:8080/health
```

- 首次启动说明：`make up` 会把 `infra/.env.example` 复制为 `infra/.env`，并为 `FSR_SECRET_KEY` 与 `POSTGRES_PASSWORD` 生成随机值；`infra/.env` 已被 Git 忽略。如想先修改配置，可执行 `make env`，编辑 `infra/.env` 后再 `make up`；已有 `.env` 仍含占位密钥时脚本会拒绝启动。
- 等价的手工 Compose 命令（不用 `make` 时）：

```bash
cp infra/.env.example infra/.env
# 编辑 infra/.env：至少替换 FSR_SECRET_KEY 与 POSTGRES_PASSWORD；不要提交该文件
docker compose --env-file infra/.env -f infra/docker-compose.yml up -d --build
docker compose --env-file infra/.env -f infra/docker-compose.yml ps
curl -fsS http://localhost:8080/health
```

- 成功标志：`postgres`、`redis`、`api`、`worker`、`beat`、`web`、`nginx` 均为 `running`，且带健康检查的服务为 `healthy`；`/health` 返回 API 健康响应；浏览器打开 <http://localhost:8080> 进入登录页（未登录访问业务页面跳转登录）。
- 容器启动顺序：`postgres`/`redis` 健康 → `api` 执行 `alembic upgrade head` 后启动 Uvicorn → `worker`/`beat`/`web` 等 `api` 健康后启动 → `nginx` 等 `api`/`web` 健康。
- 首次使用无账号：运行 `make admin` 创建管理员（详见第 6 节）；演示数据按第 6 节显式开启（生产默认关闭）。
- 常用运维命令（均在仓库根目录执行）：

```bash
make logs                                                  # api worker beat（SERVICES 可覆盖）
make admin                                                 # 创建首个管理员（EMAIL 可覆盖）
make down                                                  # 停止，保留数据卷
docker compose --env-file infra/.env -f infra/docker-compose.yml down -v   # 删除数据卷（危险，仅测试环境）
```

## 3. 生产配置必填项

在 `infra/.env`（仅部署机持有，权限 600）中至少确认：

| 变量 | 生产要求 |
| --- | --- |
| `FSR_ENV` | `production` |
| `FSR_SECRET_KEY` | 随机高熵值（如 `openssl rand -hex 32`），不得沿用模板值；用于 HMAC-SHA256 会话令牌哈希，轮换后现有会话全部失效 |
| `POSTGRES_PASSWORD` | 强口令；同时被 Compose 拼入 `FSR_DATABASE_URL` |
| `FSR_DEMO_DATA` | `0`（演示数据会写入虚构新闻与公开演示口令） |
| `FSR_ALLOW_DEFAULT_ADMIN` | `0`；用 `scripts/create_admin.py` 创建首个管理员。即使为 `1`，缺少显式 `FSR_ADMIN_PASSWORD` 时也不会创建或提升默认管理员 |
| `FSR_ADMIN_EMAIL` / `FSR_ADMIN_PASSWORD` | 默认管理员必须显式提供非空 `FSR_ADMIN_PASSWORD`（不会回退演示口令）；显式密码会创建默认管理员，若默认邮箱已存在则更新其密码/角色/状态（递增 policyVersion）；口令不要写入仓库；也可留空走 `create_admin.py` 交互输入 |
| `FSR_CORS_ORIGINS` | 实际对外来源（如 `https://radar.example.com`）；同源 Nginx 部署下影响较小 |
| `FSR_ALLOWED_OUTBOUND_HOSTS` | 额外出站白名单（模型网关、外部渠道、SMTP 与自定义来源域名，逗号分隔）；目录内来源主机由 `FSR_ALLOW_CATALOG_HOSTS` 管理（OIDC 的 IdP 端点由管理员显式配置） |
| `FSR_ALLOW_CATALOG_HOSTS` | 默认 `true`：仅来源抓取允许目录内来源主机，外部渠道仍须显式白名单；设为 `false` 后所有外网请求都必须经过 `FSR_ALLOWED_OUTBOUND_HOSTS` |
| `FSR_AUTO_IMPORT_CATALOG` | 默认 `true`：API 启动时为默认组织导入 `packages/sources/catalog.json` 的默认精选来源；设为 `false` 后仅管理员手动导入 |
| `FSR_HTTP_PORT` / `FSR_HTTPS_PORT` | 按网关与防火墙调整；不要将 8000/3000/5432/6379 暴露公网 |
| `FSR_AUTH_LOCAL_ENABLED` | 至少保留一种可用登录方式；关闭后 `/api/v1/auth/providers` 返回 `local=false`，`/api/v1/auth/login` 返回 403 `LOCAL_LOGIN_DISABLED`；关闭前必须确认 OIDC 已可用 |
| `FSR_OIDC_*` | 默认关闭；启用需 `FSR_OIDC_ENABLED=true` 且 issuer、client_id、client_secret 齐全；配置 `FSR_OIDC_REDIRECT_URI`（默认按请求来源拼 `/api/v1/auth/oidc/callback`）、允许邮箱域名、管理员角色名与 `email_verified` 策略；**须先在真实 IdP 联调后再启用**，并保留本地管理员兜底 |
| `FSR_DIRECTORY_ENABLED` / `FSR_LDAP_*` | 默认关闭；启用目录同步需配置 LDAP URL、bind DN、`FSR_LDAP_BIND_PASSWORD_REF`（仅 `env:`/`dsh:`/`file:` 引用）、base DN 与用户过滤器；`FSR_LDAP_SCOPE_MAPPINGS` 为组→范围成员/角色映射 JSON（仅 employee/analyst/reviewer/team_lead）；全局 admin 仅由显式 `FSR_LDAP_ADMIN_GROUP` 授予。建议 `ldaps://` 并校验证书；未配置时 `/directory/sync` 返回 503 |
| `FSR_MODEL_*` | 未配置或保持 `FSR_MODEL_ENABLED=false` 时使用离线规则抽取；启用真实 OpenAI 兼容网关须配置 provider、base_url、model、凭据引用（`env:`/`dsh:`/`file:`），并把网关域名加入出站白名单 |
| `FSR_EXTERNAL_DELIVERY_ENABLED` | 默认 `false`；与运行时策略 `outbound.externalDeliveryEnabled` 为 AND 关系，任一项为 false 均不外部发送/测试；发送还要求渠道已审批、已启用、目标在出站白名单且凭据引用可解析。适配器已覆盖飞书/企业微信/钉钉/Bark/通用 Webhook/SMTP 邮件，生产开启前须用测试渠道验证真实凭据与回执 |

同时建议：宿主机防火墙仅开放网关端口；`infra/.env` 不进入版本控制（已在 `.gitignore`）；定期轮换数据库口令与 `FSR_SECRET_KEY`（会话令牌按当前密钥做 HMAC-SHA256 校验，轮换会使现有会话失效，需用户重新登录）。

## 4. Nginx 路由与 HTTPS

- `infra/nginx.conf`（挂载为 `/etc/nginx/conf.d/default.conf`）：
  - `GET /health` → `api:8000/health`（探活，不经过前端）；
  - `/api/` → `api:8000`（保留 Host、`X-Forwarded-For`、`X-Forwarded-Proto`，关闭代理缓冲，读超时 120s）；
  - 其余 `/` → `web:3000`（支持 WebSocket 升级头）。
  - 已配置 `client_max_body_size 10m`、gzip、`X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy`、`Permissions-Policy` 与 `server_tokens off`。
- **HTTPS**：推荐在外部网关/云 LB 终结 TLS 并转发到 Nginx 的 `FSR_HTTP_PORT`；或参考 `infra/nginx-tls.conf.example`，将证书挂载到 `/etc/nginx/certs/{fullchain,privkey}.pem` 并以它替换 `nginx.conf` 的挂载，同时映射 443。示例包含 80→443 跳转、TLS 1.2/1.3、HSTS。
- 开启 HTTPS 后，确保反向代理传入 `X-Forwarded-Proto: https`；API 仅在 `FSR_ENV=production` 且运行时策略 `security.sessionCookieSecureInProduction=true` 时为会话 Cookie/CSRF Cookie 设置 `Secure`（清除 Cookie 使用同一判定；本地/测试环境或关闭该策略时不强制）。
- 启用 Nginx 访问日志时，注意查询串可能含搜索词；建议日志保留期与访问控制遵循组织策略（默认 Compose 日志 `json-file` 10MB × 3 轮转）。

## 5. 数据库迁移

- API 容器入口 `/usr/local/bin/fsr-entrypoint-api.sh` 在启动 Uvicorn 前执行 `alembic upgrade head`（失败重试 10 次，每次 3 秒）。
- 手动执行（容器内）：`docker compose --env-file infra/.env -f infra/docker-compose.yml exec api alembic upgrade head`
- 本地非容器：`.venv/bin/alembic -c apps/api/alembic.ini upgrade head`
- Compose 设置 `FSR_AUTO_CREATE=0`，不依赖 `create_all`；测试环境才使用 `create_all`。迁移脚本位于 `apps/api/alembic/versions/`。

## 6. 管理员初始化与演示数据

**创建首个管理员（推荐）**：数据库为空时执行（密码从环境变量或交互终端读取，不会打印）：

```bash
make admin
# 或指定邮箱：
make admin EMAIL=admin@frontier.local
# 不使用 make 时：
docker compose --env-file infra/.env -f infra/docker-compose.yml exec api \
  python scripts/create_admin.py --email admin@frontier.local
# 或：docker compose ... exec -e FSR_ADMIN_PASSWORD='<强口令>' api python scripts/create_admin.py --email ...
```

脚本在已存在任何用户时拒绝执行；现有管理员应通过管理后台授权新管理员。管理员默认加入默认组织的基础成员身份，但**不会**自动获得受限正文的读权。

**演示数据（仅测试/演示环境）**：`FSR_DEMO_DATA=1` 或运行中心策略 `features.demoData=true`（数据库策略，下次启动/种子时生效）才会写入虚构的白桦云/云舟情景与 7 个演示账号：

```bash
make demo
# 不使用 make 时：
docker compose --env-file infra/.env -f infra/docker-compose.yml exec -e FSR_DEMO_DATA=1 api \
  python scripts/seed_demo.py
```

`run_seed()` 在 `FSR_DEMO_DATA` 为真或数据库策略 `features.demoData=true` 时创建演示数据；否则 `scripts/seed_demo.py` 不写演示数据，打印 `demoSeeded: False` 的安全摘要并以 0 退出。演示口令与账号清单见 [`docs/demo.md`](demo.md)。生产环境保持 `FSR_DEMO_DATA=0` 且关闭该策略，不要执行上述命令。

**默认管理员开关**：仅当显式设置非空 `FSR_ADMIN_PASSWORD` 时，`python -m app.seed` 才会创建/提升默认管理员；若默认邮箱账号已存在，显式密码会更新其密码哈希、补齐 admin 角色并置为 active（递增 policyVersion）；未提供密码时即使 `FSR_ALLOW_DEFAULT_ADMIN=1` 也会跳过并记录非敏感警告（不会使用 `demo1234!` 等公开演示口令）。生产建议保持关闭并使用上面的显式脚本。

**运行时策略（管理后台「系统设置」）**：数据库 `app_settings` 中的策略由 API、worker 与登录流程统一读取，页面显示每项策略的当前有效状态：

| 策略 | 有效值规则与生效时机 |
| --- | --- |
| `retention.postDays/auditDays/exportDays` | 数据库策略优先；未配置字段回退 `FSR_RETENTION_POST_DAYS`/`FSR_RETENTION_AUDIT_DAYS`/`FSR_RETENTION_EXPORT_DAYS`，再回退 `FSR_RETENTION_DAYS` 与默认值。下一次 `maintenance` 生效；仅清理未被证据链、报告引用、任务/影响结论、答案引文或监控观测引用的过期原文，以及过期审计与导出记录；`retention.hold` 仍可整体暂停。 |
| `model_budget.dailyBudgetUsd` | 数据库策略优先；未配置时回退 `FSR_MODEL_DAILY_BUDGET_USD`。下一次预算检查生效，80% 警告/100% 暂停非必要分析行为不变。 |
| `outbound.externalDeliveryEnabled` | 与 `FSR_EXTERNAL_DELIVERY_ENABLED` 为 AND 门；仅当两者均开启且渠道已启用、已审批、有读权、目标在白名单且凭据引用可解析时才允许外部测试/投递。真实适配器支持飞书/企微/钉钉/Bark/通用 Webhook/SMTP；未配置或凭据缺失明确失败并写回执，不伪造成功；渠道测试与 worker 下一次执行生效。 |
| `security.sessionCookieSecureInProduction` | 仅当 `FSR_ENV=production` 且策略为 true 时生效；下一次登录及清除 Cookie 时使用。 |
| `features.demoData` | 与 `FSR_DEMO_DATA` 为 OR 关系；下一次执行种子或 API 启动时生效，不会在保存策略时立即创建或删除演示数据。 |

本产品不提供公开注册；管理端/API 已移除 `features.allowPublicRegistration`，提交该字段会返回 422。

## 7. 企业集成接入边界（未配置时明确不可用）

| 能力 | 当前基线 | 接入要求 |
| --- | --- | --- |
| OIDC / SSO | 已实现授权码 + PKCE 登录闭环：discovery/端点覆盖、state/nonce 防重放、JWKS 验签（RS256/ES256）、iss/aud/sub/email_verified 校验、邮箱域名限制、自动开通/已验证邮箱绑定、角色映射与禁用用户拒绝，审计脱敏；已用**真实本地 HTTP IdP**（discovery/authorize/token/jwks、PKCE、真实 RS256 验签）覆盖成功登录、绑定、重放、停用用户、错误 iss/aud/nonce/域名与 token/discovery 故障。未配置时登录页不显示入口且接口明确返回不可用 | 需按企业 IdP 配置 issuer/client/回调地址并验证租户、MFA、离职成员与时钟偏差（AC-05）；**生产 IdP 配置待环境联调** |
| LDAP / 企业目录同步 | 已实现 `POST /directory/sync`：绑定密码引用解析、分页搜索、用户创建/邮箱绑定/冲突跳过、组→scope 成员与角色 reconcile、显式 admin 组、AD 禁用位、离职用户完整停用（会话/任务/投递）与空目录保护、dryRun、max_users 限制、单事务与脱敏审计；27 项 MOCK_SYNC 测试通过 | 需按企业 LDAP/AD 配置 `ldaps://`、属性名、分页、`memberOf`/嵌套组策略与 CA 信任；**真实目录联调待环境** |
| 外部模型网关 | 默认关闭；已实现 OpenAI 兼容网关（`opencode-go`/`openai-compatible`）、凭据引用、预算控制、失败降级 `offline-rules`，并用凭据引用实测问答、事件分析与影响生成；AC-53 固定评测集、`strict-v1`/`strict-v2` 模板对比、阈值与零安全失败门禁、激活与回滚已实现（API + `scripts/evaluate_models.py`） | 生产启用前按实际提供方验证连通性、预算口径与候选模型/模板；评测结果与门禁已支持真实模型运行 |
| 外部通知渠道（飞书/企业微信/钉钉/Bark/通用 Webhook/SMTP 邮件） | 已实现真实适配器与重试/unknown 状态机；真实 loopback HTTP/Socket 演练覆盖 503→retry_wait→恢复、服务端接收后断连→unknown 不重试、请求内容与 httpx 日志脱敏；必须同时满足渠道审批、启用、外部投递总开关与运行时策略、出站白名单；地址与密钥用引用，响应/回执/审计不泄漏秘密，不伪造成功 | 需用真实第三方渠道凭据与生产网络验证签发回执与幂等查询；**第三方账号配置待环境联调**（AC-42 本地真实传输已验证） |
| 真实采集源 | 仅 `FSR_ALLOWED_OUTBOUND_HOSTS` 白名单内的公网地址可抓取；默认空=全部失败并累计健康失败 | 部署方按许可与授权配置来源与白名单 |

## 8. 备份与恢复

> 当前仓库的 `POST /backups` 生成应用级逻辑备份清单（JSON：schema 版本、表计数等元数据，不含业务数据）并记录 SHA-256；`POST /restore-drills` 与 worker `run_restore_drill` 会以非破坏性方式校验该清单文件的存在、大小、SHA-256、JSON、schema 与 `backupId`，**不执行恢复或覆盖数据，也不自动执行 pg_dump/文件归档**；生产完整数据库备份需由部署方定时任务执行，并定期做隔离恢复演练。下表“备份/恢复”的实测在本地隔离栈执行：`pg_dump -Fc` 0.288 秒、207,768 字节、SHA-256 `2688194a…`；恢复到全新 PostgreSQL 16(pgvector) 1.74 秒，alembic 版本与 users/posts/events/evidence/reports/audit_logs 计数逐项一致；恢复后的 API 5.62 秒就绪，登录与事件/报告读取 200（隔离项目已清理）。

**备份（示例，在仓库根目录）**：

```bash
mkdir -p backups
docker compose --env-file infra/.env -f infra/docker-compose.yml exec -T postgres \
  pg_dump -U "${POSTGRES_USER:-fsr}" -d "${POSTGRES_DB:-fsr}" -Fc > "backups/fsr-db-$(date +%Y%m%d%H%M).dump"
docker run --rm -v fsr_fsrdata:/data:ro -v "$PWD/backups":/backup alpine \
  tar czf "/backup/fsr-files-$(date +%Y%m%d%H%M).tgz" -C /data .
```

- 同时备份 `infra/.env`（离线加密保存）与当前镜像版本/提交 SHA；记录校验和（`sha256sum backups/*`）。
- 卷名可通过 `docker volume ls | grep fsr` 确认；Compose 项目名为 `fsr`。

**恢复到隔离环境（先验证，勿直接覆盖生产）**：

1. 准备同版本代码/镜像与空白数据卷，启动 `postgres` 与 `redis` 并使 Postgres 健康。
2. 执行 `docker compose exec -T postgres pg_restore --clean --if-exists -U <user> -d <db> < backups/fsr-db-*.dump`（或对空库直接 `pg_restore`）。
3. 将文件归档解压回 `fsrdata` 卷（`docker run --rm -v fsr_fsrdata:/data -v "$PWD/backups":/backup alpine sh -c 'rm -rf /data/* && tar xzf /backup/fsr-files-*.tgz -C /data'`）。
4. 启动 `api`（入口自动 `alembic upgrade head`）→ `worker/beat/web/nginx`；核对 `/health`、登录、关键页面。
5. **安全核对**：恢复后按当前成员/角色重算可见性；撤销离职人员会话（`sessions.revoked_at` 或递增 `policy_version`）；确认停用账号、撤权对象与已删除内容不会复活；清理缓存/派生搜索块需重建时执行对应维护任务；禁用真实外发后再逐步恢复。
6. 记录备份年龄、校验和、恢复耗时（RPO/RTO）与检查项到运维记录。可用 `docker compose exec worker python -c "from workers.jobs import run_restore_drill; print(run_restore_drill('<backup_id>'))"` 生成 `RestoreDrill` 记录（校验应用级备份清单工件，**不执行恢复**）。

## 9. 健康检查

- API：`GET /health`（存活）与 `GET /ready`（就绪，数据库不可用时 503），同时提供 `/api/v1/health`、`/api/v1/ready`；容器内 `http://127.0.0.1:8000/health`，经 Nginx `http://localhost:8080/health`。
- Compose：`docker compose --env-file infra/.env -f infra/docker-compose.yml ps`；Postgres `pg_isready`、Redis `redis-cli ping`、Web `GET /`、Nginx `GET /health` 均配置了健康检查。
- 运行中心（管理员）：`/admin/ops` 查看轮询、队列、投递、模型用量、备份与审计（依赖后端接口）。
- 指标与告警阈值见 [`docs/operations.md`](operations.md)。

## 10. 升级与回滚

**升级**：

1. 阅读变更与迁移说明；备份数据库、`fsrdata` 卷与 `infra/.env`。
2. 拉取/构建新镜像（建议先打旧镜像 tag 便于回退）：`docker compose --env-file infra/.env -f infra/docker-compose.yml build`。
3. 在维护窗口执行 `docker compose --env-file infra/.env -f infra/docker-compose.yml up -d`；API 入口自动执行迁移，观察健康检查与日志。
4. 验证 `/health`、登录、今日/事件/搜索/规则预演/投递等关键路径；记录版本与验收结果。

**回滚**：

- 应用层：用升级前镜像 tag 重新 `up -d`。
- 数据层：Alembic 迁移默认只向前；若新迁移不向后兼容，停止写入后用升级前备份在隔离环境验证，再按第 8 节恢复。**不要依赖 `alembic downgrade` 作为唯一回滚手段**。
- 失败时先停止 `worker`/`beat` 防止继续投递，再处理 API 与数据。

## 11. 纯本地开发（不使用 Docker）

```bash
make install      # 创建 .venv、安装 API 依赖并执行 npm ci
make dev          # 迁移 SQLite，同时启动 API :8000 与 Web :3000
```

等价的逐进程命令：

```bash
python3 -m venv .venv
.venv/bin/pip install -r apps/api/requirements.txt
.venv/bin/alembic -c apps/api/alembic.ini upgrade head
.venv/bin/uvicorn app.main:app --app-dir apps/api --reload       # http://127.0.0.1:8000

npm ci --prefix apps/web
npm --prefix apps/web run dev                                    # http://127.0.0.1:3000
# 本地 macOS/Linux 联调 PDF 可用 Playwright 自带浏览器；容器镜像改用 Debian 系统 Chromium。
.venv/bin/python -m playwright install chromium
```

- Compose 的 API 镜像默认通过 Debian 软件源安装 `chromium`、`fonts-noto-cjk`、`fonts-liberation`（不依赖 Playwright CDN），运行时优先使用 `FSR_CHROMIUM_EXECUTABLE` 或 `/usr/bin/chromium`；若不需要 PDF，可设 `INSTALL_PDF_BROWSER=0` 构建（如 `INSTALL_PDF_BROWSER=0 docker compose ... build api`），此时 PDF 导出明确返回 503 `PDF_RENDERER_UNAVAILABLE`，Markdown/CSV/HTML 仍可用。
- 一键启动：`make dev`（调用 `scripts/dev-up.sh`，使用 `.venv`、SQLite 默认 `./data/fsr.sqlite3`，同时启动 API 与 Web；`FSR_API_BASE_URL` 默认指向本地 API）。
- 开发模式不启动 Docker：若 FSR 的 Compose 栈正在运行，`make dev` 会先执行 `docker compose ... down`（保留数据卷），再启动本地进程。

### 11.1 Docker 开发模式（API/Web 热更新）

```bash
make dev-docker   # 构建并启动开发栈；入口 http://localhost:8080
```

- 使用 `infra/docker-compose.yml` + `infra/docker-compose.dev.yml`：API 以 `uvicorn --reload` 运行，Web 以 `next dev` 运行（`Dockerfile.web` 的 `dev` 目标），前后端源码只读挂载进容器实现热更新；PostgreSQL/Redis/Worker/Beat/Nginx 均在容器内。
- worker/beat 复用源码挂载，但 Celery 不自动重载；修改任务代码后重启：`docker compose --env-file infra/.env -f infra/docker-compose.yml -f infra/docker-compose.dev.yml restart worker beat`。
- 与 `make dev` 互斥：有本机开发进程时 `make dev-docker` 会明确提示先停止；`make dev` 启动前会停止 FSR Docker 栈。停止 Docker 栈使用 `make down`（保留数据卷）。
- 复用现有 `infra/.env`、PostgreSQL 与 Redis 数据卷；容器内强制 `FSR_ENV=development`，登录入口仍为 <http://localhost:8080>。

### 11.2 本地开发常见报错

| 现象 / 提示 | 处理 |
| --- | --- |
| 未找到 docker / Docker Compose v2 | 安装 Docker Desktop 或 Docker Engine 24+，确认 `docker compose version` 可用 |
| Docker 已安装但守护进程未运行 | 启动 Docker Desktop 或 `dockerd` 后重试 |
| `infra/.env` 中的密钥仍是占位值 | 编辑该文件替换 `FSR_SECRET_KEY` 与 `POSTGRES_PASSWORD`（首次没有文件时会自动生成） |
| Compose 栈启动失败 / 端口被占用 | 默认检查 8080/8443；修改 `infra/.env` 的 `FSR_HTTP_PORT`/`FSR_HTTPS_PORT` 或停止占用进程 |
| 检测到本机开发进程正在运行 | 在 `make dev` 终端按 Ctrl+C；`make dev` 与 `make dev-docker` 不能同时运行 |
| API 端口 8000 或 Web 端口 3000 被占用 | 停止占用进程，或使用 `API_PORT=8001 WEB_PORT=3001 make dev`（`FSR_API_BASE_URL` 自动指向 API_PORT） |
| 未找到虚拟环境解释器 / `apps/web/node_modules` | 先执行 `make install`，或按提示创建 `.venv` 并执行 `npm ci --prefix apps/web` |
| API 或 Web 进程已退出 | 查看终端上方日志；脚本会同步停止另一进程并返回非零退出码 |
| 前端登录页网络错误 / 代理失败 | 确认本地 API 已启动且 `FSR_API_BASE_URL` 指向正确端口（默认 `http://127.0.0.1:8000`） |
- 本地 `.env` 可选（仓库根或进程环境）；不设时使用后端默认值（SQLite、`offline-rules`、无外网、无外部渠道）。
- 校验：`make test`（等价于 `bash scripts/verify.sh`：后端 pytest、前端 typecheck/build、worker 语法、shell 语法、Compose 配置）。
- 注意：本机若为 Python 3.9 + LibreSSL 可能缺少 `hashlib.scrypt`；后端已提供 PBKDF2 回退（可用时仍优先 scrypt），或使用 Docker 的 Python 3.11 镜像。

## 12. 已知未在本地验证 / 待联调项

- 自签证书下的生产模式 TLS 已实际验证（`infra/nginx-tls.conf.example` 挂载、TLS 1.2、HTTP→HTTPS 301、HSTS、HTTP/2、Secure Cookie、Nginx 双协议健康检查）；公信 CA 证书链、外部负载均衡与标准 443 端口重定向未在本机验证。注意 TLS 示例的 301 使用 `$host`（不含端口），仅在标准 443 对外端口直接适用，非标准 HTTPS 端口需调整公开 URL/重定向。
- 镜像内系统 Chromium + 中文字体已构建成功，容器内真实 PDF 导出已验证（直接渲染 40,081 字节、生产模式栈导出 259,817 字节，均为 `%PDF-`）；`INSTALL_PDF_BROWSER=0` 时明确 503。
- 企业 OIDC IdP、LDAP/AD 租户真实数据、真实第三方通知渠道账号与生产网络仍待部署环境联调；本地已用真实 HTTP IdP、真实 loopback 断网 Socket 与 MOCK_SYNC/单元测试覆盖协议与故障路径；真实公网来源采集（受白名单与授权约束）仍需按来源配置。
- 真实模型网关已用当前环境凭据完成本地连通、问答、事件分析与固定评测集运行；AC-53 门禁在真实模型复评未达阈值时正确阻止切换，生产提供方预算口径需按实际账号核对。
- 容量测试已在 500,000 条原文上记录结果（`/feed` 0.27–1.18s、`/search` 1.0–2.2s、50 并发 100 请求 0 错误、最慢批次 p95≈7.6s；本地 Docker 环境，不等同生产容量承诺）；`pg_dump` 隔离恢复演练已实测，生产备份调度、真实 RPO/RTO 与 AC-55 队列故障注入仍需目标环境执行。
- 代理头信任范围：当前 `uvicorn --proxy-headers` 信任所有来源（仅因 API 端口不对外暴露）；若改变网络拓扑需通过 `FSR_FORWARDED_ALLOW_IPS` 限制为实际反向代理地址。生产 HTTPS 下会话 Cookie 按策略带 `Secure`，仍须确认网关传递 `X-Forwarded-Proto`。
- 队列故障恢复/超时重领（AC-55）、生产备份调度与真实 RPO/RTO 承诺；可访问性已通过 390/768/1440 三宽度、深浅主题与键盘冒烟，仍需人工无障碍/读屏复核。
- 详见 [`docs/acceptance-status.md`](acceptance-status.md)。
