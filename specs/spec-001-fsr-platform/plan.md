# Plan: FSR 平台重建

## 涉及模块与工作包

| 阶段 | 产出 | 对应工作包 |
| --- | --- | --- |
| 0 文档基线 | 产品理解、站点结构、数据关系、服务边界、追踪表、宪法/决策/Spec | 全部 |
| 1 工程清理与骨架 | 删除旧消息雷达业务代码；建立 `apps/web`、`apps/api`、`workers`、`packages/contracts`、`infra`、`tests`、`docs`、`scripts`；README | A |
| 2 后端核心 | SQLAlchemy 模型/迁移、配置、数据库、安全/策略、审计、幂等/错误契约 | A |
| 3 后端领域 API | 来源/采集、事件/证据/纠错、工作台/检索/个人、实体/专题/竞品/趋势、画像/问答、规则/通知、协作/任务、报告/导出、治理/运营 | B–I |
| 4 异步与基础设施 | Celery 任务、Compose（Postgres/pgvector、Redis、API、worker、beat、web、Nginx）、Dockerfile、环境模板 | A/B/G/H/I |
| 5 前端 | Next.js + React + Tailwind + beui（源码组件）+ ECharts；登录/引导/今日/动态/详情/搜索/关注/团队/专题/竞品/实体/趋势/问答/通知/规则/任务/报告/提交/个人/管理页 | A–I |
| 6 测试与验收 | pytest 验收场景、前端 typecheck/build、Compose config、验收状态表、独立验收 | I |
| 7 文档收尾 | README 双语 Banner/徽章、部署/运维/第三方归属/验收状态、history 归档 | I |

## 修改顺序

1. 文档基线（本提交）。
2. 清理旧工程 + 新骨架 + 配置/依赖/README 最小可运行。
3. 后端核心与模型（auth/policy/audit/db）。
4. 后端领域 API（按 B→C→D/E→F→G/H→I 顺序）。
5. Workers + infra + 契约文件。
6. 前端脚手架与 beui 组件（官方 registry 源码，保留归属），页面与 API 集成。
7. 测试与修复（pytest、typecheck、build、迁移、Compose config）。
8. 文档/验收状态/README 收尾 + 独立验收。

## 数据流

`采集适配器 → 去重/版本 → 事件归并/评分 → 权限过滤（scope/classification/role）→ 今日/动态/搜索/趋势/问答 → 规则评估 → 投递账本/站内通知 → 报告/导出/审计`。所有派生对象记录输入版本；权限在查询、计数、排序、缓存、检索与导出前应用。

## 接口变化

- 新 API 前缀 `/api/v1`，统一 `{data, meta:{traceId, asOf, nextCursor}}` 与 `{error:{code,message,fieldErrors,traceId,retryable}}`。
- 关键路由按任务书 4.4 实现：auth/me/scopes、sources/preview/backfills、packs、home/posts/events/evidence/corrections、reviews、reading/collections/views/preferences、search、entities/topics/watches/compare、trends、profiles/impacts、answers/jobs、rules/preview、inbox/deliveries、comments/tasks、reports/schedules/exports、monitors/diffs、submissions、admin policies/channels/models、ops/audit/usage/backups。
- SQLite 测试与 PostgreSQL 生产使用同一套 SQLAlchemy 模型；Alembic 初始迁移包含全部核心表与索引。

## 测试计划

- 后端：pytest + TestClient（临时 SQLite），覆盖认证/CSRF、停用失效、跨团队隔离/404、试取不写库、历史首采抑制、归并公式/来源族、冲突与纠错、趋势口径、权限过滤搜索/趋势/问答、无证据拒答/注入、规则预演/静默/限额/去重、任务并发冲突/结论必填、报告自审拦截/更正、导出防注入/再鉴权、审计脱敏、预算/小团队隐藏、备份/恢复演练记录。
- 前端：`npm run typecheck`、`npm run build`；页面/API 连接冒烟（可启动 API + Next build 静态检查）。
- 迁移：空 SQLite 执行 Alembic upgrade head；Compose `config` 校验。
- 独立验收：新 Agent 复核 Spec 清单与验收状态，输出 PASS/FAIL。

## 风险

| 风险 | 应对 |
| --- | --- |
| 任务书范围极大，单轮无法逐项达到生产级 | 交付完整可运行基线 + 自动化覆盖关键验收；验收状态逐项标「本地已验证/需环境联调/尚未完成」，不虚报 |
| SQLite 与 PostgreSQL 差异 | 跨方言模型 + JSON 字段；生产向量/全文为可选，测试走全文与 Python 过滤；Compose 提供 Postgres pgvector |
| beui 组件源码依赖多 | 通过官方 registry JSON 原样拷贝并统一 `lib/`，版本锁定；若个别组件与服务端渲染冲突则加 `use client`/适配，不删除来源归属 |
| 权限泄漏 | 所有查询统一经 policy helper 过滤，测试覆盖跨范围/密级/停用/管理员受限场景；派生对象发布前复核受众 |
| 前端页面多 | 共享布局/组件/API 客户端，以真实接口驱动；未完全实现的深度交互在验收状态标明 |
| 无外部模型/Redis | 接口可插拔 + 离线规则回退/同步任务；明确标注降级而非伪造结果 |

## 迁移策略

- 重建为破坏性产品替换：旧业务代码删除，不在旧库上迁移；旧历史通过 Git 追溯。
- 新项目初始 Alembic 迁移；后续变更按 revision 递增。
- 备份/恢复演练接口与文档先落地，真实生产备份由部署环境配置。

## 预计涉及文件

`apps/api/app/{main,config,db,models,schemas,security,policy,seed,contracts}.py`、`apps/api/app/routers/*.py`、`apps/api/app/services/*.py`、`apps/api/alembic/*`、`workers/*`、`apps/web/{app,components,lib}/**`、`packages/contracts/*`、`infra/*`、`tests/api/*`、`docs/*`、`README*.md`、`scripts/*`。
