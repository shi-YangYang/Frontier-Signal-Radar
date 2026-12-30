# Acceptance

## Result

PASS

## Spec Coverage

- **工程与结构**：通过。旧消息雷达业务代码/依赖/迁移已清理；新 monorepo（`apps/web`、`apps/api`、`workers`、`packages/contracts`、`infra`、`tests/api`、`docs`、`scripts`）与 Agent 结构完整；旧产品历史保留在 Git 中。
- **前端**：通过。Next.js 15 + React 19 + TypeScript + Tailwind CSS v4 + beui 官方 MIT 源码组件 + ECharts；26 个用户端/管理端页面接入真实 API，无静态假统计/空按钮；桌面/移动/暗色/快捷键基础已实现；`typecheck` 与 `build` 通过（27 个静态项）。
- **后端**：通过。FastAPI + SQLAlchemy 2 + Alembic + Pydantic；统一 `{data, meta}`/`{error}` 契约、会话/CSRF、范围/密级/角色授权、审计脱敏、幂等与 `expectedVersion` 并发控制、规则预演/投递账本、画像/问答、报告/审阅/更正/导出、治理/运营/备份演练接口。空库 Alembic `upgrade head` 成功且 `alembic check` 无漂移。
- **权限与安全返工（首轮 FAIL）**：通过。受限项目 Review 列表/详情对 admin、auditor、其他团队均不可读；跨范围审核提案被拒且裁决前重新鉴权；schedule 先校验报告受众；`/threads` 撤权后不泄漏；报告逐版本鉴权；本地登录开关、默认管理员显式密码、会话密钥 HMAC、停用用户单事务、运行时策略（retention/budget/outbound/cookie/demoData）均已修复并由测试/探针验证；公开注册开关已移除。
- **幂等与报告元数据返工（第二轮 FAIL）**：通过。策略令牌包含 `policy_version` 与角色/成员/授权/ObjectACL 摘要，撤权后同键重放不再返回旧答案；全局幂等中间件以唯一约束原子占位，5×5 并发同键仅落库 1 份且全部返回同一资源/无 500，同键异体 409，in-progress 返回 409 + `Retry-After`；报告详情与列表按可读版本派生元数据，旧版入口不泄漏窄受众当前版标题/正文/状态下文；已有默认管理员显式密码更新并令旧演示口令失效。
- **演示与配置**：通过。`FSR_DEMO_DATA=1` 或数据库策略 `features.demoData=true` 显式启用演示虚构情景（7 用户/5 事件/9 原文），默认关闭；生产默认关闭外部模型/渠道/演示数据；Compose/Nginx/Dockerfile/环境模板配置校验通过（实栈构建需环境联调）。
- **文档**：通过。中英文 README 含仓库内 Banner、同组居中且链接事实来源的 4 枚徽章、语言互链、快速开始、成功标志、许可证与全部本地链接；产品理解、站点结构、数据关系、服务边界、F/工作包/AC 追踪表、架构、部署、运维、演示、第三方归属与验收状态齐全；AC-01–57 状态如实（49 自动化待逐项验收 / 7 需环境联调 / 1 尚未完成 AC-53），未把任何 AC 标为已通过。
- **验收闭环**：经三次独立验收：首轮 FAIL（权限/策略/事务等 9 类问题）→ `dbe5a9f` 返工 → 第二轮 FAIL（幂等重放、并发幂等、报告标题泄漏 3 个阻塞项）→ `75d4658` 返工 → 第三次独立验收 **PASS**。

## Validation

- Risk Level: S3（认证授权、跨表事务、幂等并发、迁移、共享前端与文档）。
- Evidence Reviewed / Checks Performed:
  - 第三次独立验收实际运行 `bash scripts/verify.sh`：`ALL CHECKS PASSED`（API **71 passed**、Web typecheck 通过、Next build 通过 27 个静态项、Workers `py_compile`、Shell 语法、Compose config）。
  - Alembic 空 SQLite `upgrade head` → `0a943aa6c2ad (head)`；`alembic check` → `No new upgrade operations detected.`。
  - `git diff --check d31f041..HEAD` 通过；提交均在 `dev`、格式合规；最终验收工作区仅任务交接临时文件（已恢复模板并归档）。
  - 独立探针：B1 撤权后同重新答案/线程隐藏、停用 401；B2 5 轮×5 并发同键 POST /reports 每轮仅 1 份、全部 201、无 500，同键异体 409、in-progress 409 + Retry-After、陈旧占位接管、422/异常/大响应不缓存；B3 旧版详情/列表不含当前秘密标题与正文；N1 显式管理员强密码登录 200、demo 口令 401；正常 review/schedule/threads/reports/顺序幂等/评论/任务回归通过。
  - 文档：README 双语 23 个相对链接与 4 个徽章链接目标存在，双语文案/test count 一致；demo.md 退出码说明与脚本一致；motion 27/27 文件含统一 beui MIT 来源注释；AC 统计 49/7/1 且无任何“已通过”虚标。
  - 未执行（已如实标为需环境联调/尚未完成）：Docker 镜像实际构建与 Compose 整栈启动、PostgreSQL/Redis/Celery 真实联调、OIDC/LDAP、真实模型网关、外部渠道发送、真实备份恢复/RPO/RTO、50 并发容量、三屏宽/键盘/可访问性人工回归、AC-53 模型评测切换流程。
- Result: 基线范围 PASS；外部集成与生产级指标待目标环境联调。

## Issues

- 无阻塞问题。
- 非阻塞建议：`deployment.md` 已同步测试数/演示与管理员说明；流式 JSON 写响应与大响应的内层幂等缓存边界可在后续统一；长期占位接管可增加 owner/generation fencing；`run_seed()` 更新管理员密码后可按需撤销已有会话；PostgreSQL 路径与真实队列行为需在 Compose 实栈验证；搜索暂未使用 `SearchChunk`/pgvector（全文降级明确标注）；AC-53 模型评测与切流尚未实现。

## Regression Risks

- 权限决策分散于 `can_read`/`has_review_role` 与路由；新增按角色放行入口必须传入目标对象与分类并补负向测试。
- 幂等中间件与 handler 内 `run_idempotent()` 使用不同命名空间；大响应/流式响应边界需保持一致，并发修复仅 SQLite 实测。
- 运行时 retention 会清理旧审计/导出/无依赖原文；PostgreSQL 外键与批量性能待验证。
- 前端仅做 typecheck/build、实施阶段浏览器冒烟与第三次独立验收静态/接口检查，未做完整三屏宽/可访问性人工回归。
- 外部模型/渠道/OIDC/LDAP/备份恢复与容量指标未在生产环境验证。

## Required Rework

无。三次独立验收的阻塞项均已修复并通过终验；非阻塞建议记录于上，不阻塞 `spec-001` 基线归档。
