# 验收状态（AC-01–AC-57）

> 更新：2026-12-31（本轮迭代集成验证；新范围尚待独立验收）。本表只记录可核对的证据；**未执行或未完整覆盖的条目标为「自动化套件已通过，待逐项验收 / 尚未完成 / 需环境联调」，不得视为通过**。后端 pytest（241 项，28 个测试模块）、前端 typecheck/build（31 条路由）、真实 PDF 渲染与 `alembic check` 已实际运行通过（见第 2 节）；基线三次独立验收的阻塞问题已修复并通过终验，但本轮新增能力仍需逐 AC 核对与独立验收，逐 AC 的生产级验收（含环境联调与人工回归）仍未全部执行，故本表不把任何 AC 标为已通过。

## 1. 状态口径

- **本地已验证**：在本机隔离环境由自动化测试、构建或脚本实际执行通过，并记录命令与结果。
- **自动化套件已通过，待逐项验收**：实现已具备；`tests/api` 241 项 pytest 与前端 `typecheck` / `build` 已整体通过，但尚未逐条建立完整“测试 → AC”映射、未做新一轮独立验收，不计为逐项通过。三屏宽/深浅主题/键盘自动化冒烟已完成；滚动位置保持、读屏与完整 WCAG 人工复核仍待执行。
- **需企业环境联调**：接口/降级路径存在，但需真实 OIDC/LDAP、供应商/模型网关、企业渠道、完整容器栈或生产容量环境验证。
- **尚未完成 / 待验证**：当前实现未覆盖验收场景或仅覆盖部分步骤，必须如实列出，不能以其他能力替代。

## 2. 本次已执行的验证（含基础设施/异步/文档与复跑的后端/前端）

| 检查 | 命令 | 实际结果 |
| --- | --- | --- |
| Workers 语法 | `.venv/bin/python -m py_compile workers/*.py` | 通过 |
| Workers 同步逻辑（临时 SQLite） | 临时冒烟脚本（未入库）：首采 7 天/100 条与 `historical`/`liveSince`、重复调度跳过、连续 3 次失败置 `error`、分析缓存与人工修订保护、复用共享 delivery service（即时 `delivered` + Inbox + 回执、多规则合并、越权/外部渠道不发送、in_app 渠道成员展开、静默 digest `scheduled` 及到期汇总）、遗留投递发前鉴权/外部 `failed`/`unknown` 不重试、1/5/30 分钟退避与 `dead`、报告同窗口防重与次周新草稿、保留期清理与 `retention.hold`、恢复演练记录、`dispatch_polling` 入队选择 | 全部断言通过（不替代 `tests/api` 验收）；冒烟中发现的共享 digest 去重问题已反馈后端并复测通过 |
| Compose 配置 | `docker compose -f infra/docker-compose.yml --env-file infra/.env.example config` | 退出码 0，服务/变量/健康检查解析正常 |
| Shell 脚本语法 | `bash -n scripts/verify.sh scripts/dev-up.sh scripts/stack.sh infra/docker-entrypoint-api.sh` | 通过 |
| 文档链接 | README 中英文相对链接存在性检查脚本 | 通过（见交付报告） |
| 后端 pytest | `.venv/bin/python -m pytest tests/api -q` | **241 passed in 60.23s**（28 个测试模块；较基线 80 项新增 161 项：模型增强 16、渠道适配 23、OIDC 42、报告/运维 6、外部规则流 6、种子/目录容器兼容 2、备份完整性 2、LDAP 27、模型评测 10、真实传输 18、搜索容量 1、本地模型故障 1、内容质量与频道分类 3、旧目录回收 1、消息轮询与目录默认策略 2、HTML 噪声过滤与目录精选 1；2 条 ldap3/pyasn1 弃用警告） |
| 并发幂等复跑 | `.venv/bin/python -m pytest tests/api/test_rework_idempotency_reports.py::test_concurrent_report_idempotency_creates_one_resource -q` 连续 5 次 | 5/5 通过（每次 1 passed，约 0.7s；5 并发同 key 同 body 只创建 1 份报告，无 500，同键异体 409） |
| 前端 typecheck/build | `npm --prefix apps/web run typecheck` / `build` | 通过（本轮集成：typecheck 退出 0；build 退出 0，31 条路由构建成功，新增 `/portal`、报告模板/计划/导出面板、AI 分析建议卡、运维指标与投递面板） |
| Alembic 空库升级与检查 | `FSR_DATABASE_URL=sqlite:////tmp/fsr_rework3_mig.sqlite3 .venv/bin/alembic -c apps/api/alembic.ini upgrade head` + `alembic check`；隔离 Compose 的 PostgreSQL 16 容器启动时执行 `alembic upgrade head` | 通过；SQLite 初始迁移 `0a943aa6c2ad` 到达 head 且 `alembic check` 无待生成迁移；PostgreSQL 16（pgvector 镜像）迁移成功并完成演示种子与管理员创建 |
| 差异格式检查 | `git diff --check` | 退出码 0，无尾随空格/冲突标记 |
| 全量验证脚本 | `make test`（或 `bash scripts/verify.sh`） | `verify: ALL CHECKS PASSED`（API 241 passed、Web typecheck/build、Workers py_compile、Shell 语法、Compose 与 Compose dev config） |
| 真实模型网关 | `.venv/bin/python scripts/check_model.py --live`；隔离演示库 `POST /api/v1/answers` | 通过：`opencode-go` + `deepseek-v4.1-flash` 使用本机凭据引用（`dsh:OPENCODE_GO_API_KEY`，未写入仓库）真实调用成功；问答返回 `degraded=false`、引用 `evd-1`/`evd-2`，`AnalysisRun` 记录 tokens/cost/耗时；mock 测试覆盖引文校验、修复重试、数字不符与降级。详见 `docs/model-integration.md` |
| 模型化事件分析与影响 | `tests/api/test_ai_enrichment.py`（16 项） | 通过：`POST /events/{id}/analysis` 生成摘要/事实提案，`POST /events/{id}/impacts/generate` 按画像生成条件化影响；证据/数字校验、一次修复重试、失败降级、预算暂停 503、越权 404、`link_only` 不进模型、`AnalysisRun` 记录与提示注入文本不作为指令均已覆盖；不自动修改或发布事件 |
| 真实外部通知渠道适配器 | `tests/api/test_channel_adapters.py`（23 项） | 通过：飞书/企微/钉钉加签/Bark/通用 Webhook/SMTP 的 payload、业务码、重试/unknown/dead 状态机；渠道审批/启停/撤销审批自动停用（409/422/403）、密钥/URL/审计脱敏、SSRF/白名单拦截；worker 真实适配器发送与回执、unknown 不自动重试已覆盖 |
| 报告模板/计划/导出与运维接口 | `tests/api/test_reports_ops_extensions.py`（6 项）；真实 PDF 渲染快测 | 通过：模板 CRUD（被引用删除 409）、报告计划 PATCH/DELETE/立即生成、导出 `markdown/csv/html/pdf` 与导出历史、下载再鉴权、CSV 防注入/HTML 转义/水印、清空本人历史、`ops/deliveries`/`ops/metrics`/`ops/metrics/prometheus` 权限与脱敏；`_render_pdf` 实际返回 `16316` 字节且以 `%PDF-` 开头（Playwright 1.59.0 + 本机 Chromium）；requirements 与 API Dockerfile 已补依赖/浏览器安装 |
| OIDC 授权码 + PKCE 登录 | `tests/api/test_oidc.py`（42 项）；真实 loopback HTTP IdP 另见“真实 HTTP/Socket 传输安全”行 | 通过：模拟 IdP 的 discovery/端点覆盖、state/nonce 防重放、PKCE S256、RS256/ES256 JWKS 验签、拒绝 `none`/HS*、iss/aud/azp/exp/nbf/iat/nonce/sub/email/email_verified 校验、issuer+subject 映射、已验证邮箱绑定、自动开通与 admin 角色映射、域名限制、禁用用户拒绝与审计脱敏；未配置返回 503 `OIDC_DISABLED`，部分配置返回 `OIDC_NOT_CONFIGURED`；真实本地 HTTP IdP 完整流程另已通过，企业实际 IdP 仍待配置联调 |
| 外部渠道规则流集成 | `tests/api/test_external_rule_flow.py`（6 项） | 通过：渠道 PATCH 审批生命周期与审计、员工 403、未审批启用 409、站内渠道审批 422；`GET /channels` 仅返回已审批、已启用且当前用户可读的渠道（不含配置/凭据引用，受限项目渠道仅成员可见）；规则评估→`pending` Delivery→worker 发送→回执/状态 `delivered` 与重复评估去重；外部失败投递人工重试仅重新入队 `pending`（不伪造 mock、不重复累计尝试，由 worker 实际发送并回执，渠道失效时 409）；撤销审批/停用后 `externalSkipped` 且零投递；静默时段 `scheduled` 到次日 08:00、每日限额 1 条时 1 条即时 + 其余 `scheduled` |
| 消息源目录与试取 | `scripts/import_source_catalog.py --dry-run`；`collect.preview_source` 实测；`scripts/live_crawl.py --channel hardtech --limit 12` | 通过：四类频道共 135 个来源（**63 个默认精选 + 72 个需显式启用**；聚合/宽泛全量/招聘/通稿及页面差异来源默认关闭）；覆盖 AI/开发工具、硬科技、产品与商业、行业与政策；试取不写库；来源目录与质量分层见 `docs/source-research.md` |
| 来源目录管理端/API 与容器路径 | `tests/api/test_source_catalog.py`（7 项，含目录契约/默认导入/HTML 噪声过滤/旧库回收/API 与容器路径）；真实 Compose 栈内登录后 `GET /api/v1/sources/catalog`；浏览器打开 `/admin/sources` | 通过：目录 v5 四频道/135 源/**63 默认精选**，72 个可选来源默认关闭；旧版自动导入但未显式启用的非默认来源在重导时暂停并归档其历史消息，显式启用来源保持 active；`includeWeb` 仅解锁 web_diff；`GET /sources/catalog` 展示 qualityTier；容器接口 200（135 源、4 频道，hardtech 43 项）；`POST /sources/catalog/import` 频道/IDs 导入、幂等与审计通过 |
| 信息源质量门槛与内容频道分类 | `tests/api/test_content_quality.py`（3 项）；`tests/api/test_source_catalog.py::test_html_titles_are_cleaned_or_rejected_and_web_diff_documents_are_skipped`；`tests/api/test_feed_capacity.py`、`test_search_personal.py` 回归；前端 `typecheck` 通过 | 通过：整页 HTML/DOCTYPE 标题被拒绝，标题中的行内标签被清洗，HTML 页面差异不产出垃圾条目；占位/过短/乱码/促销垃圾/点击诱饵标点/批次内重复链接被拒绝并计入 `rejectedByQuality`；来源级 `contentFilter.includeAny/excludeAny` 生效；原文 `raw` 持久化 `channel/subcategory/qualityTier/catalogId` 并由 `/posts`、`/feed`、`/events` 暴露；`/posts`、`/feed`、`/events` 支持四频道筛选（无效频道 422），游标分页保持频道过滤；管理端来源目录显示默认精选/需显式启用与质量层级 |
| 消息轮询与来源可见性 | `tests/api/test_polling.py`；真实 `GET /api/v1/polling/overview` 与 `POST /api/v1/polling/run`；本机 `make dev` 轮询器与 Docker `make dev-docker` worker/beat；`tests/api/test_content_quality.py` 断言入库自动创建 Event/EventRevision/EventEvidence | 通过：页面展示当前环境、启用来源、消息总数、最近轮询记录与最近收到的消息；`make dev` 自动启动 `scripts/dev_poller.py`，Docker 开发栈运行 `next dev`/`uvicorn --reload` 与 worker/beat；目录主机默认允许采集，手动轮询实测返回成功；新消息入库自动生成待核事件，启动时幂等回填历史缺失事件，本地实测事件总数由 4 条演示事件增至 396 条并在「事件」视图可见 |
| 联网调研补充来源与分类 | 真实 HTTP 探测候选 RSS/Atom（2026-12-31，记录 200/可解析条数/样例标题）；`tests/api/test_source_catalog.py` 断言总数/默认数、category 过滤、新子类与质量分层 | 通过：参考 Awesome AI News Sources、The Morning Science、Zapier/Exploding Topics AI Newsletter 榜单、Crosswalk funding newsletters，新增 57 个已验证高信噪比来源（135 总计、63 默认精选），新增来源类型 category（统一为 11 类：lab/media/china/newsletter/research/opensource/community/policy/product/jobs/press_release，旧源不再用频道名充当类型）与 `safety/analysis/space/physics/materials/medicine/earth_climate/venture` 子类；各新增源均实测 HTTP 200 且可解析（如 IEEE Spectrum AI 30 条、ESA 15、Science News 10、Nature Medicine 8、TLDR AI 20、The Neuron 20、Sifted 24）；无可用 RSS/需登录/解析失败候选未加入。外部参考链接见 `docs/source-research.md` §9 |
| 种子数据外键顺序 | `tests/api/test_seed_integrity.py::test_seed_demo_respects_foreign_key_order`（SQLite 启用 `PRAGMA foreign_keys=ON`，重复执行两次）；真实 Compose 的 PostgreSQL 启动种子 | 通过：修复 ProfileRevision 与 ReportTemplate 在 Impact/Report 引用前未 flush 的问题；SQLite 外键强制与 PostgreSQL 16 首次启动/重复执行种子均成功，Impact/Report 外键满足 |
| Docker 镜像构建与整套栈启动 | 隔离 Compose 构建 `fsr-web`/`fsr-worker`/`fsr-api`；最终 API 镜像以 `INSTALL_PDF_BROWSER=1`（Debian 系统 Chromium + 中文字体）构建；`up -d`；`docker compose ps`、`/health`、`/ready`、生产模式 + 自签 TLS 验证 | 通过：三种镜像构建成功；API 镜像包含 Chromium 156 并可真实渲染 PDF；7 个容器（api/worker/beat/web/nginx/postgres/redis）在 production 模式与自签 TLS 下全部 healthy/就绪；`/health` 200，`/ready` 显示 PostgreSQL/Redis ok、模型按预期 offline-rules；Nginx 双协议健康检查在自签证书下通过。原先 Playwright CDN 不可达问题已由 Debian 系统 Chromium 方案替代，不再依赖 CDN |
| 真实栈 API / Celery Worker 集成 | 在隔离 Compose 栈以 admin/analyst 登录；请求 `/ops/metrics`、`/ops/metrics/prometheus`、`/ops/deliveries`、`/channels`、`/events/evt-1/analysis`、`/events/evt-2/impacts/generate`、`/exports`；在 worker 容器插入 pending Delivery 并执行 `deliver_pending.delay(50)` 通过 Redis/Celery 消费 | 通过：metrics/prometheus(2,473 字节)/deliveries 均 200；`/channels` 仅返回可读的已审批启用渠道（无配置/凭据）；离线模型分析返回 201、`degraded=true`、2 条事实并写 AnalysisRun；影响生成 201、`model=offline-rules`；HTML 导出 200 带水印；因跳过浏览器安装 PDF 下载按预期返回 503 `PDF_RENDERER_UNAVAILABLE`（HTML/CSV 不受影响）；真实 Celery 任务在 PostgreSQL 上返回 `delivered=1`，Delivery 状态 `delivered`、生成 1 条 InboxItem 与 delivered 回执 |
| 浏览器级 UI 冒烟 | Playwright（Chromium headless）对 `http://127.0.0.1:18080` 真实 Compose 栈执行：登录错误提示→本地管理员登录→`/portal`→遍历页面；新建渠道表单选择 Webhook→创建→审批→启用；规则页选择 Webhook 与已审批渠道 | 通过：`/login?error=oidc_failed` 显示单点登录失败提示；登录后 `/portal` 跳转 `/today`；`/today`、`/feed`、`/search`、`/reports`（模板/计划/导出面板可见）、`/ask`、`/rules`、`/inbox`、`/me`、`/admin/settings`、`/admin/ops`、`/admin/sources`（四类来源目录面板加载）、`/admin/review`、`/events/evt-1` 全部正常渲染且无 pageerror；渠道表单包含 Webhook/Bark 类型，渠道可经 UI 创建→审批→启用，规则页 `GET /channels` 下拉展示该审批渠道并可选中；未开启外部投递时规则页显示明确警告；全程无 console pageerror |
| 备份完整性与写入失败 | `tests/api/test_ops_governance.py::test_restore_drill_verifies_backup_artifact_integrity`、`::test_backup_write_failure_is_not_reported_as_completed`；worker `run_restore_drill` | 通过：完整备份清单 → API/worker 演练 `completed` 且 `artifactOk=true`；篡改文件 → `failed`，校验和/大小检查失败且 `artifactVerified=false`；删除文件 → `failed`；路径穿越文件名被拒绝；写入失败时 `POST /backups` 返回 503 `BACKUP_WRITE_FAILED` 并保留 `failed` 记录/审计，不伪造完成；仍不执行真实恢复或覆盖数据 |
| LDAP 企业目录同步 | `tests/api/test_ldap_directory.py`（27 项，ldap3 MOCK_SYNC）；`tests/api/test_auth_policy.py`、`test_oidc.py`、`test_rework_security_policy.py` 回归 | 通过：`POST /api/v1/directory/sync` 未配置 503、非 admin 403、凭据引用 `env:/dsh:/file:` 强制解析、分页搜索、用户创建/邮箱绑定/冲突跳过、组→scope 成员与角色 reconcile、显式 admin 组与最后管理员保护、AD 禁用位、离职完整停用（会话/任务/投递）、dryRun 零写入、空目录保护、max_users 无部分写、单事务回滚与脱敏审计；`/auth/providers` 增加 directory 状态 |
| 真实 HTTP/Socket 传输安全 | `tests/api/test_real_transport_security.py`（18 项，真实 loopback `ThreadingHTTPServer`/TCP 与真实 `httpx`）；`tests/api/test_channel_adapters.py`、`test_oidc.py` 回归 | 通过：渠道服务端读取完整请求后断连 → `unknown`、回执 uncertain、再次 `deliver_pending` 不重发；真实 503 → `retry_wait`（+1 分钟）→恢复后 `delivered`，webhook/飞书均覆盖；真实请求 path/body/headers 到达且不泄漏。本地标准 OIDC IdP 提供 discovery/authorize/token/jwks 全链路：PKCE S256、RS256 真实验签、state Cookie、自动开通 company employee、已验证邮箱绑定本地账号、code/state 重放拒绝、停用用户拒绝、iss/aud/nonce/email_verified/域名/租户冲突拒绝、token/discovery 故障与超时、响应/审计/日志无 secret/token 泄漏。修复 httpx INFO 请求行记录完整 URL 的日志泄漏（全局 httpx logger 至少 WARNING） |
| 本地模型故障降级 | `tests/api/test_local_model_outage.py`（1 项，真实 loopback OpenAI 兼容端点返回 503） | 通过：`/events/evt-1/analysis` 在真实本地模型故障时返回 201 且 `degraded=true`、保留保守事实与 AnalysisRun、错误原因不泄漏凭据/上游响应；全部请求仅抵达 loopback 模型端点，无外部模型/工具请求 |
| AC-53 固定评测集与模型切换门禁 | `tests/api/test_model_eval.py`（10 项 mock）；真实 `scripts/evaluate_models.py --model-id mdl_live_opencode --prompt-template strict-v1,strict-v2 --threshold 0.8 [--activate] --json`（临时 SQLite，本地 `dsh:OPENCODE_GO_API_KEY` 凭据引用） | 通过：6 个固定脱敏样本覆盖引用/注入、数字日期、无证据拒答、冲突、受限证据、混合语言代码单位；`strict-v1`/`strict-v2` 模板对比、JSON/证据/数字/关键词校验、阈值+零安全失败门禁、激活/回滚、20 条历史、审计脱敏与 CLI 均通过测试。真实模型两次运行 strict-v2 分别为 6/6 与 5/6（strict-v1 5/6 与 4/6）；`--activate` 的二次门禁在复评 5/6 时正确拒绝切换（`defaultPromptTemplate` 保持未变），未将波动模型全量切换；mock 测试验证达标时切换与回滚 |
| 生产模式 TLS 与安全 Cookie | 隔离 Compose 使用自签证书 + `infra/nginx-tls.conf.example` 覆盖 nginx：`curl -I http://127.0.0.1:18080/`、`curl -k https://127.0.0.1:18443/{health,api/v1/ready}`、`openssl s_client` TLS1.2/TLS1.1、登录响应 Set-Cookie、Nginx 健康检查 | 通过：HTTP→HTTPS 301、HTTPS `/health` 与 `/ready` 200、HTTP/2、TLS1.2 握手成功、TLS1.1 被拒、HSTS 与安全响应头存在、production 会话与 CSRF Cookie 带 `Secure; HttpOnly; SameSite=lax`；Nginx 双协议健康检查在自签证书下 `healthy`；7 个容器全部 healthy/就绪。说明：TLS 示例的 301 使用 `$host`，仅标准 443 对外端口直接适用 |
| 镜像内 Chromium 与容器 PDF 导出 | `INSTALL_PDF_BROWSER=1 docker compose ... build api`；容器内 `_render_pdf` 直接渲染；生产模式栈内 analyst 登录后 `POST /exports {format:pdf}` + 下载 | 通过：API 镜像通过 Debian apt 安装系统 Chromium 156.0.8078.159、`fonts-noto-cjk`、`fonts-liberation`（不依赖 Playwright CDN）；容器内 `_render_pdf` 返回 40,081 字节 `%PDF-`；生产模式 TLS 栈内经真实 API 导出的报告 PDF 下载 200、`application/pdf`、259,817 字节且以 `%PDF-` 开头；`INSTALL_PDF_BROWSER=0` 构建时 PDF 明确 503 `PDF_RENDERER_UNAVAILABLE`，HTML/CSV 不受影响 |
| 真实 `pg_dump` 隔离恢复与 RPO/RTO | `docker exec ... pg_dump -Fc` → 新建 `fsrrestore` PostgreSQL 16(pgvector) 容器 → `pg_restore --no-owner --no-privileges` → 恢复后 API 容器连接该库；登录并读取事件/报告 | 通过：dump 0.288s、207,768 字节、SHA-256 `2688194aab56a5caf9a6dd6b22eb54481f6c8fc6520bf963d3bb42d147cc4e80`；恢复 1.74s；`alembic_version=0a943aa6c2ad` 与 users=7、posts=9、events=5、evidence=9、reports=2、audit_logs=22 逐项一致；恢复后 API 5.623s 就绪，登录 200、events 返回 4 条可见事件（第 5 条受限事件按权限隐藏）、reports 200；实测本机演练 RTO≈7.36s（0.288s dump 不计入恢复窗口）、备份点后无新增数据 RPO=0；生产 RPO/RTO 取决于备份调度与硬件，不由本机结果承诺 |
| 500k 原文容量与 SQL 下推 | 在隔离 PostgreSQL 插入 500,000 条合成 posts（总计 500,009）；`/tmp/fsr_capacity_check.py` 以 analyst 测 `/feed`、`/feed?q=`、`/events`、`/home`、`/search`；50 并发两批共 100 请求经 TLS Nginx | 通过：修复前 `/search` 55–77s；下推过滤/计数/相关度排序/分页后 `/search` 1.0–2.2s、`/feed` 0.27–1.18s（含 500k 计数）、关键词 `/feed` 0.42–0.79s、`/events`≈0.14s、`/home`≈0.12s；50 并发两批 0 错误、batch p95≈5.1s/7.6s、最慢≈7.9s（本机 Docker 环境，未作生产容量承诺）。`test_feed_capacity.py` 校验 SQL LIKE 通配符转义、link_only 不参与正文匹配与游标分页 |
| 三宽度、深浅主题、键盘回归 | Playwright 对生产 TLS 栈执行：390/768/1440 三宽度遍历 `/today`、`/feed`、`/search`、`/reports`、`/events/evt-1`、`/admin/settings`、`/admin/ops`（21 页面×宽度组合）；主题切换；`/`、J/K、Esc | 通过：21 个组合无页面级水平溢出；浅色/深色主题切换后 class 与背景色改变并可切回；`/` 聚焦 `#global-search`；J 从 evt-1→evt-2、K 继续切换、Esc 返回上一事件；无 pageerror；已另存移动端浅色/深色截图供人工复核。读屏/完整 WCAG 审计仍需人工或专用工具复核 |

## 3. F01–F15 完成度摘要

| F | 能力 | 当前完成度（截至本表更新） | 状态 |
| --- | --- | --- | --- |
| F01 | 组织、登录与权限 | 本地账号/会话/CSRF、范围与密级策略、审计、管理员初始化脚本、组织角色种子已实现；OIDC 授权码 + PKCE、JWKS 验签、邮箱绑定/自动开通与禁用拒绝已实现并经真实 HTTP 本地 IdP 验证；LDAP 企业目录同步已实现（`directory.py`、绑定凭据引用、组→scope 映射、离职停用、空目录保护、dryRun、27 项 MOCK_SYNC 测试） | 自动化套件与本地协议级验证通过，待逐项验收；企业 IdP/LDAP/AD 实际配置需环境联调 |
| F02 | 信息源、来源分组与采集 | 来源/分组 API、预览、历史回补、worker 轮询与失败健康/退避已实现；默认出站白名单为空 | 自动化套件已通过，待逐项验收；真实来源采集需配置与联调 |
| F03 | 标准化、翻译、摘要 | 标准化/版本/许可/搜索块、离线抽取与契约校验已实现；真实模型事件分析（摘要、事实提案、证据/数字校验、一次修复、降级与 AnalysisRun）已实现并测试；自动翻译未接 | 自动化套件已通过，待逐项验收 |
| F04 | 跨源事件与纠错 | 事件/证据/修订/纠错/归并/评分模型与服务、种子情景已具备 | 自动化套件已通过，待逐项验收 |
| F05 | 今日工作台与消息流 | 今日/动态前端页面已完成（typecheck/build 通过），接口由 tests/api 覆盖 | 前端构建与 tests/api 已通过，待逐项验收 |
| F06 | 检索与个人工作区 | 搜索/个人空间后端与前端页面已完成；搜索工具栏可“转订阅规则”，个人中心可清空浏览历史；`/feed` 与 `/search` 的原文过滤/计数/排序/分页下推到 SQL（500k 原文容量实测通过），tests/api 通过 | 前端构建与 tests/api 已通过，待逐项验收 |
| F07 | 专题、企业与竞品 | 专题/实体/竞品模型、种子、接口与前端页面已具备 | 前端构建与 tests/api 已通过，待逐项验收 |
| F08 | 趋势雷达 | 趋势快照模型、可复算 `compute_trend` 与前端页面已具备 | 前端构建与 tests/api 已通过，待逐项验收 |
| F09 | 公司/团队影响分析 | 画像/影响模型、种子与按范围存储已实现；模型化影响生成已接（画像 active/未过期、可读非 link_only 证据、证据/数字校验、一次修复、失败降级并记录 AnalysisRun）；前端事件页展示分析建议卡与降级信息 | 自动化套件已通过，待逐项验收 |
| F10 | 有引用的研究问答 | 真实 OpenAI 兼容模型网关（opencode-go/阿里云兼容网关）已接入并用当前环境凭据实测：引文校验、数字一致性、一次修复重试、无证据拒答、失败降级、预算控制；答案卡可转报告草稿；AC-53 固定评测集、strict-v1/strict-v2 模板对比、阈值+零安全失败门禁、激活/回滚与 CLI 已实现 | 本地真实模型已实测；pytest 241 项通过，逐项验收待完成 |
| F11 | 规则与通知 | 规则/预演、投递账本、静默/限额 digest 合并、发前鉴权、回执与重试已实现；六类外部渠道真实适配器、审批/启停/撤销审批与规则→pending/scheduled→worker 投递流已实现并测试；真实 loopback Socket 断网→unknown 不重投、503→retry_wait→恢复已实测；多人多条静默/限额计数待逐项核对 | 自动化套件与本地真实传输验证通过，待逐项验收；第三方渠道真实账号配置需环境联调 |
| F12 | 协作与行动 | 评论/任务模型、状态机、接口与前端页面已具备 | 前端构建与 tests/api 已通过，待逐项验收 |
| F13 | 简报与报告 | 报告/版本/审阅、模板 CRUD、计划 PATCH/DELETE/立即生成、Markdown/CSV/HTML/PDF 导出与导出历史、下载再鉴权、定时草稿防重、前端模板/计划/导出面板已实现并测试 | 前端构建与 tests/api 已通过，待逐项验收 |
| F14 | 治理与运营 | 审计脱敏、运行中心、预算状态、备份/演练记录与备份清单工件完整性校验、保留清理已实现；`ops/deliveries`、`ops/metrics` 与 Prometheus 指标接口、前端指标摘要与投递重试面板已实现；AC-53 评测/回滚/列表端点与审计脱敏已实现；真实 `pg_dump` 隔离恢复实测通过 | 自动化套件与本地恢复演练通过，待逐项验收 |
| F15 | 运维与连续性 | Compose/Nginx/Dockerfile/环境模板/文档/CI/验证脚本已补齐；生产模式 TLS（自签证书）、Secure Cookie、HTTP/2、TLS1.2/1.3、Docker 健康检查、镜像内系统 Chromium PDF、真实 Celery 任务、500k 原文容量、三宽度/主题/键盘回归、真实 `pg_dump`→全新 PostgreSQL→恢复后 API 验证均已完成；仅 AC-55 队列故障注入与生产 RPO/RTO 口径待环境 | 本地验证通过，待逐项验收；队列故障注入与生产容量/备份策略待环境 |

## 4. AC-01–AC-57 明细

| 编号 | 功能 | 验收要点（摘要） | 状态 | 证据 / 说明 |
| --- | --- | --- | --- | --- |
| AC-01 | F01 | 未登录访问详情/搜索/Feed/导出/通知 | 自动化套件已通过，待逐项验收 | 后端 401/跳转由 tests/api 验证 |
| AC-02 | F01 | 跨团队隔离覆盖直链/搜索/联想/计数/趋势/推荐/问答 | 自动化套件已通过，待逐项验收 | `evt-5`（project-eng-secret, restricted）仅 `eng` 可读；company internal（`evt-1`）对组织成员可读。返工新增 `test_rework_permissions.py`：受限项目 Review 对 admin/产品 reviewer 列表过滤、详情/裁决 404；隐藏 report/profile/event 不能创建提案；报告旧版入口不返回窄受众当前版；受限项目报告不能创建/运行计划。原有跨团队直链/搜索/趋势/问答用例继续通过；仍待逐项核对与独立验收 |
| AC-03 | F01 | 停用账号：会话失效、排队取消、任务待转交 | 自动化套件已通过，待逐项验收 | worker 站内投递前再次校验 active + `can_read`；返工新增 `test_disable_user_commits_full_cleanup_in_one_transaction` 验证全部会话撤销、queued/running 任务取消、待办转交与 history、pending/scheduled/retry_wait/sending 投递取消、审计与 policyVersion 同事务提交；`test_disable_user_failure_rolls_back_all_state` 模拟中途抛错后全部回滚。原停用接口用例继续通过；待逐项验收 |
| AC-04 | F01 | 管理员无成员身份时不能读项目正文 | 自动化套件已通过，待逐项验收 | `has_review_role` 已改为目标/祖先范围成员（或 `review:decide` Grant allow）且必须 `can_read` 目标对象；`list_reviews/get_review/decide_review` 逐条按 Review scope/classification 过滤，`create_review` 校验全部引用目标读权与 scope 一致，`decide_review` 重新读取鉴权目标报告/版本/画像/事件。返工测试覆盖：admin/产品 reviewer 对受限项目 Review 列表不含、详情/裁决 404 且不泄漏 before/after/reason；跨范围提案 422 且无 Review 落库；提案后目标移入受限范围裁决 404且不生效。完整验收仍待逐项核对与新一轮独立验收 |
| AC-05 | F01 | SSO 其他租户/离职成员拒绝自动加入 | 本地真实 HTTP IdP 已验证，待逐项验收 | 除 42 项 OIDC 单元测试外，`test_real_transport_security.py` 以标准 loopback HTTP IdP 验证 discovery/authorize/token/jwks 真实链路、PKCE S256、RS256 验签、state/nonce/域名/`email_verified`/错误 iss/aud/token 失败与被停用用户拒绝、重放拒绝与自动开通/绑定；`test_ldap_directory.py` 27 项验证 LDAP 用户创建/绑定/离职停用与空目录保护；企业真实 IdP/LDAP/AD 的租户、MFA、证书与属性配置仍需部署环境联调 |
| AC-06 | F02 | 预览 RSS/API/网页差异/人工链接不写库 | 自动化套件已通过，待逐项验收 | `collect.preview_source` 无写入；tests/api 套件已通过，待逐项核对 |
| AC-07 | F02 | 首次接入 150 条：近 7 日 ≤100 条、历史且不外发 | 自动化套件已通过，待逐项验收 | worker 冒烟：105 条→取 100、`historical=True`、`suppress_delivery=True`、水位不推进（`lastBackfillAt` + `liveSince`）；tests/api 241 项已通过，待逐项核对 |
| AC-08 | F02 | 分页中断恢复不跳水位、无重复/重复副作用 | 自动化套件已通过，待逐项验收 | `PollRun.run_key`/租约 + `dedupe_key` 已实现；分页恢复路径由 tests/api 覆盖（套件已通过），待逐项核对 |
| AC-09 | F02 | 单源连续 3 次失败退避，其他源正常 | 自动化套件已通过，待逐项验收 | worker 冒烟：连续失败置 `error`、成功清零、派发按失败次数指数退避；Celery 端到端需栈 |
| AC-10 | F02 | 空分组零命中并提示，不回退全部 | 自动化套件已通过，待逐项验收 | 规则评估对空条件/分组不扩大范围；API 提示由 tests/api 覆盖（套件已通过），待逐项核对 |
| AC-11 | F03 | 英文公告金额/币种/生效日保留并可对照 | 自动化套件已通过，待逐项验收 | 离线模式不翻译，保留原文与数值；tests/api 套件已通过，待逐项核对 |
| AC-12 | F03 | `link_only` 不进摘要/向量/导出 | 自动化套件已通过，待逐项验收 | `validate_analysis` 拒绝 link_only 证据；worker 冒烟跳过 link_only 事实 |
| AC-13 | F03 | 非法模型 JSON/未知证据/金额不符不发布 | 自动化套件已通过，待逐项验收 | 离线校验实现（schema/证据存在/数字一致）；模型化分析与影响生成增加候选证据可读且非 `link_only`、字段非空、关键数字一致性校验、一次修复重试，失败明确降级且不自动改事件/不发布；`tests/api/test_ai_enrichment.py` 16 项通过，待逐项核对 |
| AC-14 | F04 | 同公告 + 两家同族转载 → 1 事件/1 独立出处/一次通知 | 自动化套件已通过，待逐项验收 | 种子含 3 条同族证据；归并/通知合并逻辑由 tests/api 与 worker 去重覆盖，待逐项核对 |
| AC-15 | F04 | 同名产品不同公司不自动归并，进消歧 | 自动化套件已通过，待逐项验收 | 实体/归并阈值由 API 负责，tests/api 套件已通过，待逐项核对 |
| AC-16 | F04 | 金额矛盾保留双方证据并置分歧/暂停重大通知 | 自动化套件已通过，待逐项验收 | 模型有 stance/dispute 与 verification；tests/api 套件已通过，待逐项核对 |
| AC-17 | F04 | 合并再拆分，映射/理由/旧版/未决任务保留 | 自动化套件已通过，待逐项验收 | `EventMapping`/Review 模型具备；tests/api 套件已通过，待逐项核对 |
| AC-18 | F04 | 来源撤稿派生失效、更正一次 | 自动化套件已通过，待逐项验收 | tests/api 套件已通过，待逐项核对（worker 投递前会拦截已撤回/合并事件） |
| AC-19 | F05 | 新用户无画像：公司精选 + 最新，无虚构统计 | 自动化套件已通过，待逐项验收 | 前端页面已构建通过；`/home` 接口与逐项验收待确认 |
| AC-20 | F05 | 第 3 页来新内容后返回保持列表位置 | 自动化套件已通过，待逐项验收 | 前端 typecheck/build 已通过；滚动位置/列表保持需逐项验收 |
| AC-21 | F05 | 快照已读后关键修订标未读 | 自动化套件已通过，待逐项验收 | Reading.read_rev 与修订模型具备；tests/api 套件已通过，待逐项核对 |
| AC-22 | F05 | 最新/个性化切换可复算、理由可解释 | 自动化套件已通过，待逐项验收 | scoring/ranking 由 tests/api 覆盖（套件已通过），待逐项核对 |
| AC-23 | F06 | 中英混合短语/排除/字段/日期/企业筛选 | 自动化套件已通过，待逐项验收 | 查询解析/保存视图由 tests/api 覆盖（套件已通过），待逐项核对 |
| AC-24 | F06 | 收藏项被合并/撤权后指向有效或不可见 | 自动化套件已通过，待逐项验收 | tests/api 套件已通过；报告版本受众隔离另由 `test_report_old_edition_is_readable_without_leaking_narrow_current_edition`、`test_report_old_edition_metadata_hides_current_secret_title` 覆盖（旧版可读、当前版正文/标题/ID 不泄漏、列表与详情元数据按可读版本返回、直接当前版 404），待逐项核对 |
| AC-25 | F06 | 区分零结果与语法错误并保留输入 | 自动化套件已通过，待逐项验收 | 前端构建已通过，待逐项验收 |
| AC-26 | F07 | 同单位价格 10→8 显示 -20%，不称总成本下降 | 自动化套件已通过，待逐项验收 | 监控/差异模型具备；tests/api 套件已通过，待逐项核对 |
| AC-27 | F07 | 美元月费 vs 人民币按次、缺价 → 不可比/未知 | 自动化套件已通过，待逐项验收 | tests/api 套件已通过，待逐项核对 |
| AC-28 | F07 | 专题手工排除优先，移除恢复 | 自动化套件已通过，待逐项验收 | 种子含排除样例；tests/api 套件已通过，待逐项核对 |
| AC-29 | F08 | 8→12、独立出处 3、覆盖 95% → +50% 加速 | 自动化套件已通过，待逐项验收 | `scoring.compute_trend` 实现已核对；tests/api 套件已通过，待逐项核对 |
| AC-30 | F08 | 0/3/8 与覆盖 65% 的边界标签 | 自动化套件已通过，待逐项验收 | `change_rate`/`is_acceleration` 已实现；tests/api 套件已通过，待逐项核对 |
| AC-31 | F08 | 同事件多主题/转载去重计数 | 自动化套件已通过，待逐项验收 | tests/api 套件已通过，待逐项核对 |
| AC-32 | F09 | 仅命中画像范围生成条件假设，不改全局摘要 | 自动化套件已通过，待逐项验收 | 种子 impact 仅在 team-product；worker 影响写入仅同范围 active 画像；模型化影响按画像依赖、可读非 link_only 证据生成条件化假设并保留未决缺口，不修改事件；`tests/api/test_ai_enrichment.py` 16 项通过，待逐项核对 |
| AC-33 | F09 | 画像过期/改版暂停/重算且保留历史版本 | 自动化套件已通过，待逐项验收 | tests/api 套件已通过（含画像过期返回 409、版本与权限校验），待逐项核对 |
| AC-34 | F09 | 禁外资料遇本地模型宕机：无外部请求，明确不可分析 | 本地真实模型故障已验证，待逐项验收 | `test_local_model_outage.py` 以真实 loopback OpenAI 兼容端点返回 503 驱动 `/events/evt-1/analysis`，确认 `degraded=true`、保留离线保守事实、写 AnalysisRun、全部请求仅到 loopback 模型端点、无外部/工具请求且不泄漏凭据或上游错误；模型未启用/异常降级测试继续通过 |
| AC-35 | F10 | 限定专题问答、追问生效日、引文定位 | 自动化套件已通过，待逐项验收 | 真实模型本地实测返回 evd-1/evd-2 引用与事件版本；限定专题/追问路径由 tests/api 与独立验收探针覆盖；mock 测试覆盖引文校验与修复重试，待逐项核对 |
| AC-36 | F10 | 无证据/冲突指标不臆造 | 自动化套件已通过，待逐项验收 | 无证据拒答 `INSUFFICIENT_TEXT`、缺口提示、数字一致性校验与失败降级已由 tests/api 覆盖；真实模型实测输出 gaps 并拒绝不存在的证据 ID；待逐项核对 |
| AC-37 | F10 | 移出团队后历史/缓存不越权 | 自动化套件已通过，待逐项验收 | 每次检索/读取鉴权。`test_threads_hide_revoked_answers_and_missing_detail_returns_404` 覆盖 `/threads` 逐答案鉴权、仅统计可读答案、撤权后不泄漏 question/shortAnswer/basis/citations、全部撤权后 `GET /threads/{id}` 404。本轮新增 `test_answer_idempotency_replay_reauthorizes_after_membership_removed`：成员移除接口递增 `policyVersion`，幂等 operation 同时拼入 `policyVersion` 与当前角色/成员/授权/ACL 摘要，撤权后同 key 同 body 重放不再返回旧答案（重新执行后得到新结果或 404），中间件与 handler 内 `run_idempotent()` 命名空间一致；原有答案撤权 404 用例继续通过。仍待逐项核对与独立验收 |
| AC-38 | F10 | 来源文本提示注入不触发工具/扩权 | 自动化套件已通过，待逐项验收 | 离线问答只读检索，无工具调用；模型化分析与影响生成将证据文本作为资料并校验输出，测试覆盖含注入 payload 的证据不触发外部工具/请求或扩权；tests/api 套件已通过，待逐项核对 |
| AC-39 | F11 | 7 天预演、草稿、实际发送 0 | 自动化套件已通过，待逐项验收 | `rules_engine.preview_rule` 无副作用；tests/api 套件已通过，待逐项核对 |
| AC-40 | F11 | 两规则同修订同目标、重复消费 → 账本唯一、回执含两原因 | 自动化套件已通过，待逐项验收 | worker 冒烟：多规则复用同一 Delivery、`reason.rules` 合并、重复评估不新增；站内投递与回执已冒烟；新增外部规则流测试覆盖重复评估去重与 worker 投递回执；tests/api 241 项已通过，待逐项核对 |
| AC-41 | F11 | 静默 3 条、07:50 撤权 1 条 → 08:00 仅汇总 2 条 | 自动化套件已通过，待逐项验收 | 共享 delivery service 已实现静默 digest 合并（`payload.items`）、到点再鉴权剔除失权项并生成单条摘要 Inbox；worker 冒烟覆盖 digest `scheduled` → 到期单条摘要、08:00 同修订不再建 alert、当夜再评估不新建 digest（后端已修复跨状态去重）；外部目标静默时段生成 `scheduled` alert 且到 08:00 恢复时间已由 `test_external_rule_flow.py` 覆盖；**“3 条→撤权 1 条→汇总 2 条”的多人多条与计数场景由 tests/api 覆盖，待逐项核对** |
| AC-42 | F11 | 渠道接收后断网且无回执 → `unknown` 不盲重投 | 本地真实 Socket 已验证，待逐项验收 | `test_real_transport_security.py`（18 项）以真实 loopback HTTP server 覆盖：接收完整请求后断连→Delivery `unknown`、回执 uncertain、后续 `deliver_pending` 不重发；503→`retry_wait`（+1 分钟）→恢复后 `delivered`；真实请求 path/body/headers 达服务端且日志/响应无 URL/secret（修复 httpx INFO 记录完整 URL 的泄漏）；第三方真实渠道账号、回执查询与生产网络需部署环境联调 |
| AC-43 | F11 | 每日 10 条限额用尽、退订、超额入摘要、抑制原因可查 | 自动化套件已通过，待逐项验收 | 共享 delivery service 将每日限额超额合并为次日 08:00 的 `digest`（`digestReason=daily_limit`）；外部目标限额用尽时生成下日 08:00 的 `scheduled` alert（已验证每日 1 条时 1 条即时 + 其余延后）；退订/取消、限额重算与“抑制原因可查”由 API 侧实现；由 tests/api 覆盖，待逐项核对 |
| AC-44 | F12 | 评论 @ 无权限员工/跨组转发被阻止 | 自动化套件已通过，待逐项验收 | tests/api 套件已通过，待逐项核对 |
| AC-45 | F12 | 两人同时认领仅一人成功；无结论不能完成 | 自动化套件已通过，待逐项验收 | tests/api 套件已通过，待逐项核对 |
| AC-46 | F12 | 已完成任务遇关键生效日变化触发复核并保留原结论 | 自动化套件已通过，待逐项验收 | tests/api 套件已通过，待逐项核对 |
| AC-47 | F13 | 作者自审与窄范围内容阻止发布 | 自动化套件已通过，待逐项验收 | 原有自审/受众引用发布拦截用例通过；逐版本 `_can_read_edition` 受众过滤、旧版入口正文/标题/状态/截止时间/当前版本 ID 不泄漏、提案后目标移入受限范围审批 404 且保持 `in_review`；本轮新增 `test_report_old_edition_metadata_hides_current_secret_title` 覆盖列表与详情；待逐项核对 |
| AC-48 | F13 | 定时重复触发只出一份草稿；未审批不外发 | 自动化套件已通过，待逐项验收 | worker 冒烟：同 `schedule_id/window_key` 防重、只出草稿且不建投递；报告/当前版本受众读权前置校验，受限项目报告与计划对 admin/产品 reviewer/analyst 均 404 且不生成版本；本轮新增幂等并发回归 `test_concurrent_report_idempotency_creates_one_resource`（5 并发同 key 同 body 只落 1 份报告、无 500、同键异体 409）与 `test_idempotency_in_progress_returns_409_retryable`；计划 PATCH/DELETE/立即生成测试通过；tests/api 241 项整体通过，待逐项核对 |
| AC-49 | F13 | 更正保留旧版、原链接显示更正、导出带水印版本 | 自动化套件已通过，待逐项验收 | tests/api 套件已通过；新增 HTML/PDF 导出水印与 HTML 转义、导出历史测试（`test_reports_ops_extensions.py`），待逐项核对 |
| AC-50 | F13 | 导出后撤权，下载地址再鉴权拒绝并留审计 | 自动化套件已通过，待逐项验收 | tests/api 套件已通过；`GET /exports` 列表按权限过滤且下载继续实时鉴权，权限/撤权测试通过，待逐项核对 |
| AC-51 | F14 | 预算 80%/100% 告警与暂停非必要分析 | 自动化套件已通过，待逐项验收 | `ai.budget_status` 已读取运行时策略（数据库 `model_budget.dailyBudgetUsd` 优先、`FSR_MODEL_DAILY_BUDGET_USD` 兜底）；返工测试验证 env 默认、DB 覆盖、80% warning 与 100% paused/非必要分析禁止；原有暂停测试继续通过，待逐项核对 |
| AC-52 | F14 | <5 人隐藏统计；日志无私人提问/密钥/完整通道地址 | 自动化套件已通过，待逐项验收 | `audit.sanitize` 与 worker 审计仅计数；tests/api 套件已通过，待逐项核对 |
| AC-53 | F14 | 固定标注样本切模型/提示模板，未达标不全量切 | 自动化测试与真实模型实测，待逐项验收 | 6 个固定脱敏样本、`strict-v1`/`strict-v2` 模板、JSON/证据/数字/关键词校验、阈值+零安全失败门禁、激活/回滚、20 条历史和审计脱敏已实现，10 项 mock 测试通过；真实 CLI 使用本地 `opencode-go` 模型运行，strict-v2 两次 6/6 与 5/6，strict-v1 5/6 与 4/6，`--activate` 因二次门禁未达阈值正确拒绝切换；mock 验证达标时切换与 rollback |
| AC-54 | F15 | 空白环境按部署说明启动（关模型/外渠道）并走通核心流程 | 本地已验证，待逐项验收 | 隔离 Compose 项目使用全新 PostgreSQL 16(pgvector)+Redis 卷，按镜像构建→`up -d`→容器迁移/种子→登录→核心页面→Celery 投递流程实际跑通；另在 production 模式 + 自签 TLS 下验证 7 容器 healthy、`/health`、`/ready`、HTTP/2、Secure Cookie 与镜像内 Chromium 真实 PDF；模型与外部投递均关闭并按预期降级；生产公信证书/真实企业凭据与独立验收仍待执行 |
| AC-55 | F15 | 队列故障恢复，重领超时任务，无过期回写/重复投递 | 需环境联调 | PollRun 租约、Delivery 幂等/退避/回执已实现并本地冒烟；Redis/Celery 故障注入未执行 |
| AC-56 | F15 | 隔离恢复、校准人员/删除清单，实测 RPO/RTO | 本地隔离恢复已验证，待逐项验收 | 真实 `pg_dump` 0.288s/207,768 字节（SHA-256 `2688194a…`）；恢复到全新 PostgreSQL 16(pgvector) 1.74s；alembic 版本与 users/posts/events/evidence/reports/audit_logs 计数逐项一致；恢复后 API 5.623s 就绪、登录与 events/reports 200（受限事件按权限隐藏 1 条）；本机演练 RTO≈7.36s、备份点后 RPO=0；应用级备份清单校验与写入失败已测试；生产备份调度与 RPO/RTO 口径仍需部署验证 |
| AC-57 | F15 | 50 并发、三屏宽、深浅主题、键盘回归 | 本地已验证，待逐项验收 | 500,009 posts 下 `/feed` 0.27–1.18s、`/search` 经 SQL 下推由 55–77s 降至 1.0–2.2s；50 并发两批 100 请求 0 错误（p95≈5.1–7.6s，本机环境非生产承诺）；Playwright 390/768/1440 三宽度共 21 组合无页面级水平溢出、深浅主题切换、`/` 聚焦、J/K 与 Esc 通过；读屏/完整 WCAG 审计仍需人工或专用工具复核 |

> 统计（更新时）：自动化套件已通过，待逐项验收 49 项；本地真实环境/传输/恢复/容量验证通过，待逐项验收 7 项（AC-05、AC-34、AC-42、AC-53、AC-54、AC-56、AC-57）；需环境联调 1 项（AC-55 队列故障注入与生产重领演练）；尚未完成 0 项。**当前没有任何 AC 被本表标记为「已通过」**：`tests/api` 241 项、前端构建、真实 local 传输/评测与隔离 Compose 栈已通过，但逐 AC 测试映射、企业生产配置与独立验收尚未完成。

## 5. 尚未完成与已知风险

1. **AC-41 / AC-43**：静默/限额 digest 已由共享 `app.services.delivery` 实现，跨状态去重已由后端修复并经 worker 单事件冒烟验证；多条静默合并计数、07:50 撤权剔除、每日限额与退订联动已纳入 tests/api 套件（241 项整体通过），外部目标的静默/限额 `scheduled` 也已覆盖，仍待逐项核对与独立验收。
2. **AC-55**：PollRun 租约、Delivery 幂等/退避/回执与 Job 账本已有实现，但 Redis/Celery 故障注入、超时任务重领与无过期/重复回写仍需目标环境演练；本机仅完成正常队列消费与真实任务投递。
3. **企业集成**：OIDC 授权码 + PKCE 与本地真实 HTTP IdP 闭环、LDAP MOCK_SYNC 同步、通知渠道真实 Socket 断网/503 回退均已本地验证；真实企业 IdP 多租户/MFA/离职成员、LDAP/AD 属性与 CA、第三方渠道凭据/回执查询仍属部署环境配置联调事项，本地结果不冒充真实第三方账号验证。
4. **部署验证**：自签证书生产模式 TLS、Nginx 双协议健康检查、镜像内系统 Chromium PDF、真实 `pg_dump` 隔离恢复、50 万原文容量与三宽度/主题/键盘回归已完成本地验证；公信 CA 证书链、标准 443 外的重定向、生产备份调度/RPO/RTO 口径、目标硬件容量与 AC-55 队列故障注入仍需目标环境执行。
5. **代理头信任范围**：`FSR_ENV=production` 且策略 `security.sessionCookieSecureInProduction=true` 时会话 Cookie 带 `Secure`（默认开启，可通过运行时策略关闭）；API 仍依赖“8000 端口不对外暴露”的前提信任转发头，改变网络拓扑时需设置 `FSR_FORWARDED_ALLOW_IPS`。
6. **逐 AC 映射与独立验收**：`tests/api` 241 项（28 个测试模块）、前端 typecheck/build、Alembic 空库升级、真实 PDF 渲染、TLS、镜像内 Chromium、`pg_dump` 隔离恢复、容量/键盘/三宽度与 `scripts/verify.sh` 已实际通过；真实模型网关已实测问答/事件分析/影响与 AC-53 固定评测集门禁；本地真实 HTTP IdP、真实 Socket 断网回执、LDAP MOCK_SYNC、50 万原文容量与浏览器回归均有记录；但仍需逐 AC 核对、企业生产配置与新一轮独立验收，故不把任何 AC 标为「已通过」。

## 6. 验证命令

```bash
# 后端测试（在仓库根目录；有 .venv 时）
.venv/bin/python -m pytest tests/api -q

# 本轮新增专项
.venv/bin/python -m pytest tests/api/test_ldap_directory.py tests/api/test_model_eval.py \
  tests/api/test_real_transport_security.py tests/api/test_feed_capacity.py tests/api/test_local_model_outage.py -q

# AC-53 真实模型评测（需配置凭据引用；--activate 仅在通过门禁时切换）
.venv/bin/python scripts/evaluate_models.py --model-id MODEL_ID \
  --prompt-template strict-v1,strict-v2 --threshold 0.8 --json

# 前端
npm --prefix apps/web run typecheck
npm --prefix apps/web run build

# Workers 语法与同步冒烟（冒烟脚本不入库）
.venv/bin/python -m py_compile workers/*.py

# 基础设施/脚本
docker compose -f infra/docker-compose.yml --env-file infra/.env.example config -q
bash -n scripts/verify.sh scripts/dev-up.sh scripts/stack.sh infra/docker-entrypoint-api.sh

# 一键（可 SKIP_API=1 / SKIP_WEB=1 / SKIP_COMPOSE=1）
bash scripts/verify.sh
```

## 7. 回填要求

- 每项通过必须附实际执行的命令/测试名与结果（如 `pytest tests/api/test_xxx.py::test_yyy PASSED`）；未运行、仅代码审阅或仅冒烟的不写成「本地已验证」。
- 变更实现后如影响已通过项，需重新核对并说明回归范围。
- 本文件由协调/验收 Agent 在逐项核对与独立验收后更新；实施 Agent 只能更新自己实际执行的验证结果。
