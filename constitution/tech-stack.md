# Tech Stack

本文件记录项目已确认的技术与工程约束。除非有明确决策变更，后续设计与实现以本文件为准。

## 语言与运行时

| 项 | 值 |
| --- | --- |
| 前端 | TypeScript、React 19、Next.js（App Router） |
| 后端 | Python 3.9+、FastAPI、Pydantic v2、SQLAlchemy 2、Alembic |
| 异步 | Celery + Redis（worker/beat）；生产 Compose 独立进程 |
| 包管理 | npm（`apps/web/package-lock.json`）；pip requirements（`apps/api/requirements.txt`） |

## 技术栈

| 层 | 选型 |
| --- | --- |
| Web 框架 | Next.js App Router + React + TypeScript |
| UI 与样式 | Tailwind CSS v4 + **beui**（MIT，beui.dev/shadcn registry 源码组件，基于 Motion） |
| 图表 | Apache ECharts（带可读数据表替代） |
| API | FastAPI + SQLAlchemy 2 + Alembic + Pydantic v2 |
| 数据库 | 生产 PostgreSQL 16（pgvector 镜像）；本地/自动化测试支持 SQLite 兼容 |
| 缓存/队列 | Redis 7 + Celery（任务账本与 Outbox 保存在数据库，Redis 故障可恢复） |
| 网关/部署 | Nginx + Docker Compose；私有文件卷；可选 HTTPS 由网关终结 |
| 测试 | pytest + httpx（API 集成/验收）；TypeScript 类型检查 + Next build；隔离演示数据开关 |

## 业务代码目录

| 目录 | 职责 |
| --- | --- |
| `apps/web/` | Next.js 前端：用户端与管理端页面、beui 组件、API 客户端、主题 |
| `apps/api/app/` | FastAPI 应用：models、schemas、auth/policy、routers、services、seed、workers 入口 |
| `workers/` | Celery 应用与异步任务（采集/分析/通知/报告/运营） |
| `packages/contracts/` | `analysis.schema.json`、`scenario.json`、契约样例 |
| `infra/` | Docker Compose、Nginx、Dockerfile、环境变量模板 |
| `tests/api/` | 后端集成与验收测试 |
| `scripts/` | 初始化、演示数据、验证脚本 |
| `docs/` | 产品、站点、数据、服务、部署、运维、验收、第三方归属 |
| `specs/`、`constitution/`、`.ai/` | Agent 规格、宪法、规则与决策 |

## 常用命令

| 命令 | 用途 |
| --- | --- |
| `npm --prefix apps/web install` | 安装前端依赖 |
| `npm --prefix apps/web run dev` | 启动 Next.js 开发服务 |
| `npm --prefix apps/web run build` | 构建前端生产产物 |
| `npm --prefix apps/web run typecheck` | TypeScript 类型检查 |
| `python3 -m venv .venv && .venv/bin/pip install -r apps/api/requirements.txt` | 安装后端依赖 |
| `.venv/bin/uvicorn app.main:app --app-dir apps/api --reload` | 启动 API 开发服务 |
| `.venv/bin/pytest tests/api -q` | 运行后端测试 |
| `.venv/bin/alembic -c apps/api/alembic.ini upgrade head` | 执行数据库迁移 |
| `FSR_DEMO_DATA=1 ...` | 显式启用演示数据（生产默认关闭） |
| `bash scripts/verify.sh` | 运行本地类型检查、构建与 API 测试 |
| `docker compose -f infra/docker-compose.yml up -d --build` | 启动完整本地栈（Postgres/Redis/API/Worker/Beat/Web/Nginx） |

## 测试与质量

| 项 | 现状 |
| --- | --- |
| 后端测试 | pytest + FastAPI TestClient（SQLite 临时库 + 冻结时钟 + Mock 渠道/模型） |
| 前端检查 | `npm run typecheck`、`npm run build`；页面/接口烟雾脚本 |
| 验收追踪 | `docs/traceability.md`（57 项）；执行结果 `docs/acceptance-status.md` |
| CI | `.github/workflows/ci.yml`（前端构建/类型检查 + 后端 pytest，待最终配置） |
| Lint/Format | 前端 ESLint 可选；后端 ruff 可选（未强制） |

## 配置与运行

| 项 | 值 |
| --- | --- |
| 配置模板 | `infra/.env.example` |
| 默认开发端口 | Web 3000（Next dev）/ API 8000；Compose 由 Nginx 80/443 统一入口 |
| 数据库 | Compose 使用 `pgvector/pgvector:pg16`；测试 `sqlite:///:memory:` 或临时文件 |
| 队列 | Redis 7；本地测试可同步执行，不要求 Redis |
| 外部集成 | OIDC/LDAP、模型网关、企业渠道均为配置接口；未配置时明确不可用/降级 |
| 演示数据 | `FSR_DEMO_DATA=1` 显式启用；生产默认不预置虚构新闻 |

## 重要约束

- 所有真实外发、生产部署、导入公司数据与授权动作默认关闭，需部署方配置后启用。
- 不在代码/仓库提交真实密钥、Cookie、Webhook；前端不读取模型凭据。
- 业务代码目录与 Agent 结构（`AGENTS.md`、`constitution/`、`specs/`、`.ai/`）按本文件维护，不擅自替换。
- 中文界面；保留外文原题与术语；所有可分享地址打开时重新鉴权。
- 旧「消息雷达」技术栈（Vue/Element Plus/Fastify/Prisma/SQLite/微信桥）已随产品重建废弃，仅保留 Git 历史。
