# Spec History

> 新 Frontier-Signal-Radar 产品自 `spec-001` 重新编号。旧「消息雷达」产品的 spec-001～spec-032 记录保留在重建前的 Git 历史中（`spec-032` 收尾提交为 `d31f041`）。

## 已完成

- **spec-001 FSR 平台重建**：按《Frontier-Signal-Radar 完整产品设计与开发任务书》从空白工程重建 React + beui 前端与 FastAPI/SQLAlchemy/Alembic + PostgreSQL/Redis/Celery 架构，覆盖 F01–F15 基线；三次独立验收（FAIL→返工→FAIL→返工→PASS）；本地 71 项 API 测试、前端 typecheck/build、迁移与 Compose 配置通过，外部集成与容量/生产项如实标为需环境联调或尚未完成，详见 `docs/acceptance-status.md`。

## 进行中

- 暂无。
