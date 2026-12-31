# Frontier Signal Radar

[English](README.md) | **简体中文**

<p align="center">
  <img src="docs/assets/banner.svg" alt="Frontier Signal Radar——可自托管的 AI 前沿情报平台" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-087354.svg" alt="许可证：MIT"></a>
  <a href="apps/api/requirements.txt"><img src="https://img.shields.io/badge/API-FastAPI%20%7C%20SQLAlchemy%20%7C%20Celery-0958C7.svg" alt="后端技术栈：FastAPI、SQLAlchemy、Celery（见 apps/api/requirements.txt）"></a>
  <a href="apps/web/package.json"><img src="https://img.shields.io/badge/Web-Next.js%20%7C%20React-142338.svg" alt="前端技术栈：Next.js、React（见 apps/web/package.json）"></a>
  <a href=".github/workflows/ci.yml"><img src="https://img.shields.io/badge/CI-GitHub%20Actions-444444.svg" alt="持续集成：GitHub Actions 工作流"></a>
</p>

Frontier Signal Radar（FSR）是一个可自托管的 AI 前沿情报平台。它把 RSS/API、公开页面和人工提交的信号整理为带版本化证据的事件，帮助团队快速回答：**今天发生了什么、依据是什么、对业务有什么影响、谁在跟进？**

平台面向希望掌控部署与数据的团队和研究者，前端使用 Next.js + React + beui，后端使用 FastAPI + SQLAlchemy，生产栈由 PostgreSQL 16、Redis 7、Celery worker/beat 与 Nginx 组成。外部模型、通知渠道和企业 SSO 都是可选集成；未配置时界面会明确说明不可用，本地工作流仍可使用。

延伸阅读：[产品理解](docs/product-understanding.md) · [系统架构](docs/architecture.md) · [消息源调研](docs/source-research.md) · [部署指南](docs/deployment.md) · [验收状态](docs/acceptance-status.md)。

## 快速开始

前置条件：Docker Engine 24+、Docker Compose v2 与 `make`；默认使用宿主机 `8080` 端口。

```bash
make up       # 首次生成 infra/.env（随机化本地密钥），构建并启动完整栈
make admin    # 交互输入密码，创建首个管理员；默认 admin@frontier.local
```

打开 <http://localhost:8080>，用刚创建的管理员登录。`make ps` 可查看服务状态；`curl -fsS http://localhost:8080/health` 应返回健康响应。正常状态为 `postgres`、`redis`、`api`、`worker`、`beat`、`web`、`nginx` 运行中，带健康检查的服务为 `healthy`。API 容器启动时自动执行数据库迁移。

`make up` 首次运行会把 `infra/.env.example` 复制为 `infra/.env`，并为 `FSR_SECRET_KEY` 与 `POSTGRES_PASSWORD` 生成随机值；该文件已被忽略，不会入库。如果已有 `.env` 仍含占位密钥，`make up` 会停止并提示先编辑。生产部署还须按[部署指南](docs/deployment.md)设置 `FSR_ENV=production`、真实密钥、CORS 与出站白名单，并保持 `FSR_DEMO_DATA=0`。

不用 `make` 时，可先 `cp infra/.env.example infra/.env` 并编辑密钥，再运行 `docker compose --env-file infra/.env -f infra/docker-compose.yml up -d --build`。

### 演示数据

首次启动后，可在本地或演示环境显式启用虚构的“白桦云/云舟”场景：

```bash
make demo
```

这会创建 7 个虚构账号：`admin`、`auditor`、`employee`、`analyst`、`reviewer`、`lead`、`eng`（`@frontier.local`，口令 `demo1234!`）。角色与演示路径见[演示指南](docs/demo.md)。生产环境请勿执行。

### 常用命令

| 命令 | 作用 |
| --- | --- |
| `make up` | 创建/校验 `infra/.env`，构建并启动 Compose 栈 |
| `make admin EMAIL=you@example.com` | 创建首个管理员；省略 `EMAIL` 时使用配置的默认邮箱 |
| `make demo` | 写入虚构演示数据 |
| `make ps` / `make logs` / `make down` | 查看状态 / 跟随日志 / 停止并保留数据卷 |
| `make dev` | 本机开发模式：启动 API 与 Web，不启动 Docker |
| `make dev-docker` | Docker 开发模式：API/Web 热更新，入口 8080 |
| `make env` | 只创建并校验 `infra/.env`，不启动容器 |
| `make help` | 查看全部命令 |

`make logs` 默认显示 `api worker beat` 日志；查看其他服务可运行 `make logs SERVICES="api web nginx"`。需要完整 Compose 控制时使用 `docker compose --env-file infra/.env -f infra/docker-compose.yml <子命令>`。

### 本地开发

提供两种互斥方式，同一时间只保留一种。

**方式一：本机进程（不启动 Docker）**

前置条件：Python 3.9+、Node.js 20+（CI 使用 22）、npm 与 `make`。

```bash
make install   # 创建 .venv、安装 API 依赖并执行 npm ci
make dev       # 迁移 SQLite，启动 API :8000、Web :3000 与本地轮询器
```

打开 <http://127.0.0.1:3000>。默认使用 SQLite、离线规则分析与本地轮询器；`make dev` 会同时启动 API、Web 和 `scripts/dev_poller.py`，按来源间隔自动轮询并打印抓取结果（每 30 秒一批，最多 3 个来源；`FSR_DEV_POLL=0` 可关闭）。如果 FSR 的 Docker 栈正在运行，`make dev` 会先停止它，不会启动 Docker。

创建本地管理员，或显式启用本地演示数据：

```bash
.venv/bin/python scripts/create_admin.py --email admin@frontier.local
FSR_DEMO_DATA=1 .venv/bin/python scripts/seed_demo.py
```

需要单独启动单个进程时，可参考[部署指南的本地开发章节](docs/deployment.md#11-纯本地开发不使用-docker)。

**方式二：Docker 开发栈（API/Web 热更新）**

```bash
make dev-docker   # 构建并启动开发栈：next dev + uvicorn --reload + PostgreSQL/Redis/Worker/Beat/Nginx
```

打开 <http://localhost:8080>。前端与 API 源码以只读方式挂载进容器并热更新；worker/beat 自动执行来源轮询，修改它们的代码后重启容器生效。`make down` 停止并保留数据卷。此方式与 `make dev` 互斥：如果本机开发进程仍在运行，`make dev-docker` 会提示先停止它们；同时要求 Docker 守护进程已启动。可在「消息轮询」页面查看当前环境、轮询记录与最近收到的消息。

## 能力概览

- **精选信息源**：135 个来源中仅 **63 个精选来源默认开启并进入轮询**，其余 72 个聚合、宽泛全量、招聘、通稿和页面差异来源需管理员显式启用；按 11 类来源类型、4 个内容频道与主题子类组织。入库前过滤 HTML/整页文档、占位/过短/乱码标题、促销通稿、标题党、重复链接与来源级关键词；目录内来源主机默认允许抓取，自定义来源仍需显式出站白名单。
- **少操作、打开即看**：登录后默认进入「全部消息」，直接展示所有来源聚合到的消息并每 15 秒自动刷新；侧边栏只保留「聚合」（全部消息、搜索、来源状态）与管理员可见的「管理」入口，不再展示研究/协作/提交上传等菜单。「来源状态」页面显示当前环境（开发/生产）、启用来源、轮询记录与最新消息，并支持手动触发。
- **事件与证据**：新消息入库自动生成待核事件、初始修订与证据关联（历史缺失事件启动时自动回填）；原文指纹与修订、许可分级（`link_only`/`excerpt`/`licensed_full`）、跨源合并与拆分、证据立场、分歧与可复算的重要性评分。
- **检索与研判**：全量消息流、事件视图、带引用的研究问答、趋势雷达、专题/公司/竞品监控、限域影响分析；证据不足时明确拒答或显示未知。
- **规则与交付**：字段白名单规则、7 天无副作用预演、静默时段与限额、站内提醒与外部通知账本、报告模板/计划、审阅后发布、带水印 HTML/PDF 导出。
- **治理与运维**：组织/范围/密级权限、脱敏审计、可选的 OIDC 与 LDAP 集成、模型预算与用量、备份校验、恢复演练、Prometheus 指标与降级手册。

## 配置

全部配置项及中文注释见 [`infra/.env.example`](infra/.env.example)，运行时通过 `FSR_*` 环境变量读取：

- **生产必填/必改**：`FSR_ENV=production`、强随机 `FSR_SECRET_KEY`、强 `POSTGRES_PASSWORD`、`FSR_DEMO_DATA=0`、`FSR_ALLOW_DEFAULT_ADMIN=0`、真实 CORS 来源。目录内来源主机默认允许采集，自定义来源需写入 `FSR_ALLOWED_OUTBOUND_HOSTS`；设置 `FSR_ALLOW_CATALOG_HOSTS=false` 可关闭目录主机自动放行。`FSR_AUTO_IMPORT_CATALOG=true`（默认）会在启动时导入默认精选来源；非默认来源需管理员显式启用。
- **按需启用**：外部模型、通知渠道、OIDC 登录与 LDAP 目录同步默认关闭；凭据通过 `env:`/`dsh:`/`file:` 引用，不写入仓库。真实企业 IdP、LDAP 租户与通知凭据需要按部署环境联调。
- **密钥安全**：不要提交 `infra/.env`、真实凭据或 Webhook 地址；运行日志与审计只记录计数和状态。

Nginx、TLS、数据库迁移、管理员初始化、备份恢复与升级见[部署指南](docs/deployment.md)；监控阈值、保留期与故障手册见[运维手册](docs/operations.md)。

## 文档

- [产品理解](docs/product-understanding.md) — 定位、用户、范围与非目标
- [产品详细设计](docs/product-design.md) — 页面、流程、权限矩阵、规则与实现映射
- [系统架构](docs/architecture.md) — 总体设计、模块边界、降级与安全边界
- [消息源调研](docs/source-research.md) — 来源目录、质量分层、分类体系与导入流程
- [模型接入](docs/model-integration.md) — OpenAI 兼容网关、凭据引用、引文校验与评测
- [部署指南](docs/deployment.md) — Compose、Nginx、TLS、备份、升级与回滚
- [运维手册](docs/operations.md) — 指标、告警、保留期、演练与应急预案
- [验收状态](docs/acceptance-status.md) — AC-01–AC-57 逐项状态与验证证据
- [演示指南](docs/demo.md) — 虚构情景、演示账号与演示路径
- [第三方归属](docs/third-party.md) — beui 与依赖许可

## 验证与验收状态

```bash
make test      # 等价于 bash scripts/verify.sh
```

当前本地验证：API pytest **241 项通过**（28 个测试模块）、Web typecheck/build、Workers 编译、Shell 语法与 Compose 配置全部通过；隔离 Compose 栈实际构建启动、TLS、真实 PDF 导出、`pg_dump` 隔离恢复、50 万原文容量与浏览器回归均有本地记录。逐项证据与仍需部署环境联调的项目见[验收状态](docs/acceptance-status.md)。

## 项目结构

```text
apps/api/              FastAPI 应用、SQLAlchemy 模型、服务、路由、Alembic、种子
apps/web/              Next.js App Router 界面、beui 源码组件、API 转发路由
workers/               Celery 应用、异步任务（可同步测试）
packages/              contracts 契约与 sources 来源目录
infra/                 Dockerfile、docker-compose.yml、Nginx 配置、.env.example
scripts/               stack.sh、dev-up.sh、verify.sh、管理员/演示种子、来源与模型脚本
tests/api/             API 集成与验收测试
docs/                  产品、架构、部署、运维、验收、演示与第三方归属
specs/ constitution/ .ai/   Agent 工作流、规格与决策
Makefile               统一启动、安装与验证入口
```

## 许可证

MIT — 见 [LICENSE](LICENSE)。
