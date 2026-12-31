# Decisions

本文件记录重建后项目的重要决策。重建前「消息雷达」产品的决策已由 `spec-001-fsr-platform` 取代，原始内容保留在 Git 历史中。

## 1. 从空白工程重建 Frontier-Signal-Radar（2026-12-30）

### Context

用户提供《Frontier-Signal-Radar｜企业内部 AI 前沿情报平台 完整产品设计与开发任务书》（712 行），并明确：
- 前端改为 React 并基于 beui 开发；
- 项目内容做大的重构与调整，按任务书重新做；
- 不是对旧「消息雷达」做适配，而是从空白工程重新创建；
- 产品不一定面向企业内网，后续会部署，不强制对标企业内用户；
- 每完成一部分提交一次（沿用本任务已授权的 commit 边界，不 push）。

旧项目（Fastify/Prisma/SQLite + Vue 3/Element Plus + 微信桥/消息雷达）与任务书的产品目标、角色模型、数据模型、页面结构和技术栈均不同。

### Decision

- **产品重建**：删除旧业务代码与配置，按任务书从空白工程创建 Frontier-Signal-Radar；交付范围 F01–F15，验收用例 AC-01–AC-57 初始待执行。
- **部署定位调整**：可自托管部署的团队/组织情报平台，默认单组织多团队/项目；本地账号为一等登录方式，OIDC/LDAP、企业渠道与外部模型网关作为配置接口；不强制企业内网与在职员工限制；公网部署需启用认证与权限控制。
- **前端**：Next.js（App Router）+ React 19 + TypeScript + Tailwind CSS v4 + **beui**（beui.dev 官方 MIT 源码组件，基于 Motion）+ Apache ECharts；从 beui shadcn registry 按组件引入并保留来源注释；主题采用任务书色板（浅色 `#F4F6F8/#142338/#0958C7`，深色 `#101926/#ECF2FA/#8CBDFF`）。
- **后端**：Python FastAPI + Pydantic v2 + SQLAlchemy 2 + Alembic；生产 Compose 使用 PostgreSQL 16（pgvector 镜像）与 Redis 7 + Celery worker/beat；自动化测试与本地轻量运行支持 SQLite 兼容（跨方言类型，向量不可用时全文降级）。
- **架构**：前后端分离的模块化单体，目录为 `apps/web`、`apps/api`、`workers`、`packages/contracts`、`infra`、`tests`、`docs`；Nginx 将 `/api/v1` 路由到 API，其余到 Web。
- **权限模型**：保留 `company/team/project/personal` 范围、`internal/restricted` 密级、角色（employee/analyst/reviewer/team_lead/admin/auditor）、显式拒绝与 policyVersion；管理员不自动读取受限内容；默认无匿名访问/公开注册。
- **演示数据**：`FSR_DEMO_DATA=1` 显式启用虚构样例（白桦云/云舟），生产默认不预置虚构新闻。
- **文档与流程**：重建后 Spec 编号从 `spec-001-fsr-platform` 重新开始；旧 Spec/决策归档在 Git 历史；Agent 结构 `/AGENTS.md`、`constitution/`、`specs/`、`.ai/` 与 `master`/`dev` 分支约定保留。

### Reason

- 任务书要求“从空白工程创建”，产品行为/数据模型/页面/技术栈与旧产品不兼容，适配会保留错误抽象与无关依赖。
- 用户明确要求 React + beui，且 beui 官方为 React/Tailwind/Motion 生态；旧 Vue/Element Plus 选型作废。
- 任务书建议 Next.js + FastAPI + PostgreSQL/Redis，并允许技术选择与验收解耦；SQLite 兼容仅用于本地测试与无依赖启动，生产仍以 Compose 的 PostgreSQL/Redis 为准。
- 用户补充允许多种部署形态，本地账号与可配置 SSO 更符合“后续会部署”的定位。

### Alternatives

- 在旧消息雷达上叠加功能：会保留旧模型、旧 UI 与无关的微信桥/定时推送逻辑，违反用户“重新做”的意图。
- 直接采用 beui Pro/仅复制视觉：beui 免费 MIT 组件已覆盖基础交互，Pro 需授权且非必要；组件源码引入可保留来源与可维护性。
- 只支持企业 SSO：在没有企业环境的部署中无法登录；本地账号 + 可选 OIDC/LDAP 更可落地。

### Consequences

- 旧前端（Vue/Element Plus）、旧后端（Fastify/Prisma/SQLite/微信桥）、旧迁移与脚本全部移除；旧历史仅通过 Git 追溯。
- 新栈需要 Python 3.9+ 虚拟环境与 Node 依赖；生产由 Compose 提供 PostgreSQL/Redis/worker/beat/nginx。
- 任务书 F01–F15 范围很大；交付需逐项标明「本地已验证 / 需环境联调 / 尚未完成」，不得把未执行验收写成通过。
- 默认关闭真实外发与生产部署；模型/渠道/OIDC 未配置时界面与服务必须明确降级而不是伪造成功。

## 2. 工程契约与测试边界

- API 统一前缀 `/api/v1`；响应 `{data, meta}`，错误 `{error:{code,message,fieldErrors,traceId,retryable}}`；写操作支持 `Idempotency-Key`，更新支持 `expectedVersion`（冲突 409）。
- 后端模型仅用跨方言类型（String/Text/Integer/Float/Boolean/DateTime/JSON），时间统一 UTC；SQLite 用于测试与轻量本地演示，PostgreSQL + pgvector 用于生产完整能力。
- 数据迁移使用 Alembic；初始迁移在 `apps/api/alembic/versions`；测试自动建表与迁移校验并重。
- 模型网关、采集适配器、通知渠道、对象存储均以服务接口 + 配置开关实现；测试使用隔离 Mock/离线回退，不发起真实外网请求。
- `packages/contracts` 保存 `analysis.schema.json` 与 `scenario.json`，服务端校验模型输出与证据引用，不信任模型自评分。
