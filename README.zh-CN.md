# Frontier-Signal-Radar

[English](README.md) | **简体中文**

<p align="center">
  <img src="docs/assets/banner.svg" alt="Frontier-Signal-Radar——可自托管的 AI 前沿情报平台" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-087354.svg" alt="许可证：MIT"></a>
  <a href="apps/api/requirements.txt"><img src="https://img.shields.io/badge/API-FastAPI%20%7C%20SQLAlchemy%20%7C%20Celery-0958C7.svg" alt="后端技术栈：FastAPI、SQLAlchemy、Celery（见 apps/api/requirements.txt）"></a>
  <a href="apps/web/package.json"><img src="https://img.shields.io/badge/Web-Next.js%20%7C%20React-142338.svg" alt="前端技术栈：Next.js、React（见 apps/web/package.json）"></a>
  <a href=".github/workflows/ci.yml"><img src="https://img.shields.io/badge/CI-GitHub%20Actions-444444.svg" alt="持续集成：GitHub Actions 工作流"></a>
</p>

Frontier-Signal-Radar（FSR，前沿雷达）是一个可自托管的 AI 前沿情报平台。它把来自订阅源、API、页面与人工提交的公开信号整理为可核查的事件与版本化证据，帮助团队在三分钟内回答四个问题：**今天有什么变化、依据在哪里、和我的工作有什么关系、谁在跟进？**

平台面向希望自行掌控部署与数据的团队与研究者：前端使用 Next.js + React + beui，后端使用 FastAPI + SQLAlchemy，生产环境由 PostgreSQL 16、Redis 7、Celery worker/beat 与 Nginx 组成。外部模型、通知渠道与 SSO 都是可选集成；未配置时界面与服务会明确说明不可用，并保留本地工作流——不会伪造调用、投递或登录成功。

延伸阅读：[产品理解](docs/product-understanding.md) · [产品详细设计](docs/product-design.md) · [系统架构](docs/architecture.md) · [模型接入](docs/model-integration.md) · [消息源调研](docs/source-research.md) · [部署指南](docs/deployment.md) · [运维手册](docs/operations.md) · [验收状态](docs/acceptance-status.md)。

## 功能概览

| 编号 | 能力 | 可观察结果 |
| --- | --- | --- |
| F01 | 组织、登录与权限 | 本地账号、会话/CSRF、范围与密级、显式拒绝、审计；SSO 作为可配置边界 |
| F02 | 信息源、来源分组与采集 | RSS/JSON API/页面差异/人工适配、试取预览、首采窗口、健康与退避、人工回补 |
| F03 | 标准化、翻译、摘要 | 内容指纹与修订、许可分级（`link_only`/`excerpt`/`licensed_full`）、离线抽取与校验 |
| F04 | 跨源事件与纠错 | 合并/拆分映射、证据立场、分歧、修订、可复算的重要性评分 |
| F05 | 今日工作台与消息流 | 分范围简报、可解释推荐、未读/更新提示、事件与原文双流 |
| F06 | 检索与个人工作区 | 查询语法、保存视图、收藏夹、浏览历史、偏好与权限过滤 |
| F07 | 专题、企业与竞品 | 别名消歧、专题纳入/排除、竞品监控、同口径对比、缺失值显示为未知 |
| F08 | 趋势雷达 | 可复算窗口、覆盖率门槛、变化率、加速信号、图表与数据表替代 |
| F09 | 公司/团队影响分析 | 版本化团队画像；仅在本范围生成条件化假设，不覆盖全局摘要 |
| F10 | 有引用的研究问答 | 限域检索、证据引文、无证据明确拒答、私有历史、预算保护 |
| F11 | 规则与通知 | 字段白名单条件、7 天无副作用预演、静默时段、限额、去重投递账本、回执 |
| F12 | 协作与行动 | 限域评论与提及、乐观锁任务状态机、结论与历史记录 |
| F13 | 简报与报告 | 模板、草稿、作者≠审批人、已发布版本不可变、更正、带水印导出 |
| F14 | 治理与运营 | 待审队列、脱敏审计、运行中心、模型用量/预算、备份与恢复演练记录、使用统计 |
| F15 | 运维与连续性 | Docker Compose、Nginx、迁移、CI、验证脚本、降级行为与恢复手册 |

## 快速开始（Docker Compose）

前置条件：Docker Engine 24+，Docker Compose v2 且启用 BuildKit（建议 2.24+）。

```bash
cp infra/.env.example infra/.env
# 编辑 infra/.env：替换 FSR_SECRET_KEY 与 POSTGRES_PASSWORD；保持 FSR_DEMO_DATA=0
docker compose -f infra/docker-compose.yml up -d --build
docker compose -f infra/docker-compose.yml ps

# 创建首个管理员（交互输入密码，不打印、不写日志）
docker compose -f infra/docker-compose.yml exec api \
  python scripts/create_admin.py --email admin@frontier.local
```

成功标志：`postgres`、`redis`、`api`、`worker`、`beat`、`web`、`nginx` 均运行中，带健康检查的服务为 `healthy`；打开 <http://localhost:8080> 显示登录页；`curl -fsS http://localhost:8080/health` 返回 API 健康响应。API 容器启动时自动执行 `alembic upgrade head`，Compose 方式无需手动迁移。

**演示数据（显式开启，禁止用于生产）**：默认关闭。可通过 `FSR_DEMO_DATA=1` 或运行中心的 `features.demoData` 数据库策略启用；数据库策略在下次启动/种子时生效。如需查看虚构的白桦云/云舟情景：

```bash
docker compose -f infra/docker-compose.yml exec -e FSR_DEMO_DATA=1 api \
  python scripts/seed_demo.py
```

启用演示数据后，才会创建 7 个虚构演示账号：`admin`、`auditor`、`employee`、`analyst`、`reviewer`、`lead`、`eng` @ `frontier.local`，统一口令 `demo1234!`。角色、情景与演示路径见 [docs/demo.md](docs/demo.md)。生产环境保持演示数据关闭，不要执行种子脚本。

## 本地开发

```bash
python3 -m venv .venv
.venv/bin/pip install -r apps/api/requirements.txt
.venv/bin/alembic -c apps/api/alembic.ini upgrade head
.venv/bin/uvicorn app.main:app --app-dir apps/api --reload          # http://127.0.0.1:8000

npm ci --prefix apps/web
npm --prefix apps/web run dev                                       # http://127.0.0.1:3000
```

- 本地默认使用 SQLite（`./data/fsr.sqlite3`）、离线规则分析、无外网抓取、无外部渠道。用 `.venv/bin/python scripts/create_admin.py --email admin@frontier.local` 创建管理员；用 `FSR_DEMO_DATA=1 .venv/bin/python scripts/seed_demo.py` 或运行中心的 `features.demoData` 策略启用演示数据。
- 也可用 `bash scripts/dev-up.sh` 同时启动 API 与 Web。
- 本地支持 Python 3.9+；容器镜像使用 Python 3.11。若本机 Python 链接 LibreSSL 缺少 `hashlib.scrypt`，后端会回退到 PBKDF2-SHA256。

## 配置提示

全部配置项及中文注释见 [`infra/.env.example`](infra/.env.example)，通过 `FSR_*` 环境变量读取：

- **生产必填/必改**：`FSR_ENV=production`、强随机 `FSR_SECRET_KEY`、强 `POSTGRES_PASSWORD`、`FSR_DEMO_DATA=0`、`FSR_ALLOW_DEFAULT_ADMIN=0`、真实 CORS 来源与明确的出站白名单（`FSR_ALLOWED_OUTBOUND_HOSTS`，为空表示禁止所有外部抓取）。
- **未配置时明确不可用**：外部模型、外部通知渠道、企业 SSO 与 LDAP 默认关闭。真实 OpenAI 兼容模型网关已实现并用凭据引用实测，失败/预算耗尽/校验不通过时明确降级 `offline-rules`；外部通知适配器支持飞书、企业微信、钉钉（加签）、Bark、通用 Webhook 与 SMTP 邮件，须同时满足渠道已审批、已启用、`FSR_EXTERNAL_DELIVERY_ENABLED=true`、运行时 `outbound.externalDeliveryEnabled=true` 与出站白名单，凭据用 `env:`/`dsh:`/`file:` 引用，不伪造发送成功。OIDC 授权码 + PKCE 登录闭环与 LDAP 企业目录同步均已实现（绑定密码引用、组→scope 成员/角色映射、离职停用与空目录保护）；真实企业 IdP/LDAP/渠道凭据需按部署环境联调。AC-53 固定评测集、提示模板对比、切换门禁与回滚已提供 API 与 `scripts/evaluate_models.py`。
- **密钥**：不要提交 `infra/.env`、真实凭据或 Webhook 地址。审计与 worker 日志只记录计数与状态。

Nginx 路由、TLS、迁移、管理员初始化、备份恢复、升级与回滚见 [部署指南](docs/deployment.md)；监控阈值、保留期与降级手册见 [运维手册](docs/operations.md)。

## 文档

- [产品理解](docs/product-understanding.md) — 定位、用户、范围与非目标
- [产品详细设计](docs/product-design.md) — 四类内容频道、25 个页面/管理板块、跨模块流程、权限矩阵、规则、API/实现映射与当前差距
- [站点结构](docs/site-structure.md) — 路由、页面行为、视觉与可访问性规范
- [数据关系](docs/data-relationships.md) — 领域模型、权限、计算口径
- [服务边界](docs/service-boundaries.md) — 模块职责与处理合同
- [追踪表](docs/traceability.md) — 工作包、F01–F15 与 AC-01–AC-57 映射
- [系统架构](docs/architecture.md) — 总体设计、模块边界、运行时降级与安全边界
- [模型接入](docs/model-integration.md) — 真实 OpenAI 兼容网关、凭据引用、引文校验与实测结果
- [消息源调研](docs/source-research.md) — 已验证订阅源/API、限流与许可、来源目录与导入流程
- [部署指南](docs/deployment.md) — Compose、Nginx、生产配置、备份、升级与回滚
- [运维手册](docs/operations.md) — 指标、告警阈值、保留期、演练、预算与故障手册
- [验收状态](docs/acceptance-status.md) — 逐项状态与实际验证证据
- [演示指南](docs/demo.md) — 虚构情景、演示账号与演示路径
- [第三方归属](docs/third-party.md) — beui 与依赖许可

## 测试与验收状态

```bash
.venv/bin/python -m pytest tests/api -q
npm --prefix apps/web run typecheck
npm --prefix apps/web run build
.venv/bin/python -m py_compile workers/*.py
docker compose -f infra/docker-compose.yml --env-file infra/.env.example config -q
bash scripts/verify.sh        # 依次运行 API 测试、前端 typecheck/build、worker/shell 语法与 Compose 配置
```

AC-01–AC-57 的逐项状态记录在 [docs/acceptance-status.md](docs/acceptance-status.md)。本地验证已通过：API pytest（238 项，27 个测试模块）、前端 typecheck/build（含 `/portal`）、空库 Alembic 升级、真实 PDF 渲染与 `bash scripts/verify.sh`，以及基线独立的独立验收（`spec-001`，返工后 PASS）。真实 OpenAI 兼容模型网关已使用凭据引用完成实测（见[模型接入](docs/model-integration.md)），密钥不入仓库。本轮已落地并测试：模型化事件分析与影响生成、六类真实外部通知适配器与审批/投递流、报告模板/计划/HTML+PDF 导出、运维投递与指标接口、OIDC 授权码 + PKCE 登录与本地真实 HTTP IdP 闭环、LDAP 企业目录同步、AC-53 固定评测集/模板对比/切换门禁与回滚、前端报告/问答/搜索/事件/运维板块增强。**隔离 Compose 栈已实际构建并启动通过**：PostgreSQL 16(pgvector) 迁移/种子、Redis/Celery 真实任务投递、TLS 1.2/1.3 与 Secure Cookie、镜像内系统 Chromium 真实导出 PDF、渠道审批与规则选择 UI、来源目录与核心页面浏览器冒烟、50 万原文容量与三宽度/主题/键盘回归；真实 `pg_dump` 隔离恢复与 RPO/RTO 演练也已执行（详见验收状态）。真实企业 IdP/LDAP/渠道凭据、AC-55 队列故障注入与生产 RPO/RTO 仍需按部署环境联调。消息源已从“多而杂”收紧为“**135 个来源、默认启用 63 个精选源**”：官方一手来源、精选论文/发布源、垂直专业媒体与政策机构默认开启；Google News 泛搜索、Product Hunt、HN、GitHub Search、宽泛科技/科学 feed、未筛选 arXiv 全量 feed、招聘板与 PR Newswire 等 72 个来源必须管理员显式启用。入库前还有内容质量门槛（占位标题、过短标题、促销/优惠券/通稿垃圾、点击诱饵标点、乱码、批次内重复链接）与按来源的 include/exclude 词过滤；每个来源带统一来源类型（官方实验室/机构、专业媒体、中文媒体、Newsletter/分析、研究论文、开源工具、社区聚合、政策标准、产品、招聘/职位、通稿/新闻稿）、四类内容频道、主题子类与质量层级；每条原文/事件带 `channel`、`subcategory`、`sourceTier` 分类，动态页可按人工智能与开发工具/硬科技与前沿科学/产品与商业/我的行业筛选。旧库重新导入 v3 目录会自动暂停未显式启用的低信号来源，`includeWeb` 只解锁 web_diff 页面源。目录与筛选规则见[消息源调研](docs/source-research.md) 与 `packages/sources/catalog.json`；`scripts/live_crawl.py` 支持带浏览器请求头与域名限速的实时爬取。

## 项目结构

```text
apps/api/              FastAPI 应用、SQLAlchemy 模型、服务、路由、Alembic、种子
apps/web/              Next.js App Router 界面、beui 源码组件、API 转发路由
workers/               Celery 应用、异步任务（可同步测试）、任务壳
packages/contracts/    analysis.schema.json、scenario.json 与契约说明
infra/                 Dockerfile、docker-compose.yml、Nginx 配置、.env.example
scripts/               verify.sh、dev-up.sh、create_admin.py、seed_demo.py
tests/api/             API 集成与验收测试
docs/                  产品、架构、部署、运维、验收、演示、第三方归属
specs/ constitution/ .ai/   Agent 工作流、规格与决策
```

## 许可证

MIT — 见 [LICENSE](LICENSE)。
