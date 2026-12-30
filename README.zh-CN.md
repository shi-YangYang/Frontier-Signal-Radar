# 消息雷达

简体中文 | [English](README.md)

<p align="center">
  <img src="./web/admin/public/brand/logo-mark.png" width="112" alt="消息雷达 logo" />
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="许可证：MIT" /></a>
  <a href="package.json"><img src="https://img.shields.io/badge/Node.js-%3E%3D20-3C873A" alt="Node.js >= 20" /></a>
  <a href="package.json"><img src="https://img.shields.io/badge/TypeScript-5.x-3178C6" alt="TypeScript 5" /></a>
  <a href="package.json"><img src="https://img.shields.io/badge/Vue-3-42B883" alt="Vue 3" /></a>
  <a href="package.json"><img src="https://img.shields.io/badge/Fastify-5-000000" alt="Fastify 5" /></a>
  <a href="package.json"><img src="https://img.shields.io/badge/Prisma-6-2D3748" alt="Prisma 6" /></a>
  <a href=".github/workflows/ci.yml"><img src="https://img.shields.io/badge/CI-GitHub%20Actions-2088FF" alt="CI：GitHub Actions" /></a>
</p>

消息雷达是一个自托管的 AI 公开信息监测平台。它持续采集 X 账号、官方博客、RSS/Atom、GitHub Trending、HF Daily Papers 等公开来源，将内容写入本地 SQLite，并按订阅规则推送到飞书、企业微信、钉钉、Bark、通用 Webhook 或通过内置 ClawBot 桥推送到个人微信。同一个服务提供管理台、用户端、本地 Feed、导出、备份与运行日志。

项目坚持本地优先：SQLite 是唯一状态中心，不需要云数据库或 Redis，管理台和用户端由同一个 Node.js 进程提供。详细配置、来源、投递与排障说明见[使用指南](docs/usage.md)；服务器部署见[部署文档](docs/deployment.md)。

## 功能

| 能力 | 说明 |
| --- | --- |
| 多源监听 | X 账号、官方博客（Anthropic、AI2、Moonshot、Meta AI、xAI）、RSS/Atom、YouTube、Reddit、arXiv、Hacker News、Product Hunt、GitHub Trending/Release/Activity、HF Daily Papers |
| 基线与去重 | 文章型来源首轮只锚定最新内容；榜单型来源首轮全量入库但不推送；稳定 ID 与去重键保证重复轮询幂等 |
| 订阅 | 管理员维护主题包，用户端可按全部/主题包/自定义源接收；关键词订阅规则可按通道生效 |
| 多渠道投递 | 飞书、企业微信、钉钉（支持加签）、Bark、通用 Webhook、微信（ClawBot）；支持重试、死信、夜间静默与额度提示 |
| 账号与权限 | 会话登录、管理员/普通用户角色、用户各自绑定微信；可选钉钉扫码登录 |
| 本地数据 | 帖子 CSV/JSON 导出、数据保留策略、SQLite 备份/恢复、内存运行日志、RSS 2.0 与 JSON Feed |
| 运维 | 单进程调度器、SQLite 运行时配置、Docker/Compose/Caddy 部署流程 |

## 使用前须知

- 需要 **Node.js 20 或更高版本** 与 npm；本地运行不需要 Docker。
- `npm run setup` 会安装依赖、生成 Prisma Client、执行数据库迁移，并安装浏览器类来源使用的 Playwright Chromium；需要能访问 npm 与 Playwright 下载源。
- 项目只访问公开页面，不绕过登录、验证码或平台风控，不保存 X 账号密码，也不上传 Cookie。

## 快速开始

```bash
git clone https://github.com/shi-YangYang/Frontier-Signal-Radar.git
cd Frontier-Signal-Radar
npm run setup
npm run local
```

打开 <http://127.0.0.1:3000/>，应看到登录页；管理员登录后进入 `/` 管理台，普通用户可使用 `/portal`。

`npm run setup` 在缺少 `.env` 时从 `.env.example` 创建（不会覆盖已有文件），然后安装依赖、执行 `prisma generate` 与 `prisma migrate deploy`，并安装 Chromium。`npm run local` 会生成 Prisma Client、执行迁移、构建前后端并启动服务。

首次启动会创建管理员账号：在 `.env` 中配置 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 时按配置创建；未配置 `ADMIN_PASSWORD` 时会生成随机密码并打印在启动日志中。

## 配置

运行时配置保存在 SQLite 中，可在管理台修改。优先级如下：

```text
Web 控制台（SQLite）> .env 默认值 > 空值
```

可从 `.env.example` 开始配置；不要把真实的 Webhook、Token、密码或浏览器 profile 提交到 Git。常用环境变量（`SQLITE_PATH`、`HOST`、`PORT`、`X_SOURCE_MODE`、代理、轮询参数、X API 模式等）见[使用指南](docs/usage.md)。

## 文档

- [使用指南](docs/usage.md)：配置、来源类型、主题包、投递通道、微信绑定、订阅规则、数据保留、备份、Feed 与常见问题。
- [部署文档](docs/deployment.md)：服务器准备、GitHub Actions 手动部署、Docker Compose、Caddy HTTPS、备份与回滚。
- [运行手册章节](docs/usage.md#数据与-feed)：数据保留、备份、导出与本地 Feed。

## 开发

```bash
npm run dev          # 后端开发模式（tsx watch）；不会自动构建前端
npm run build        # 后端 tsc + 前端 Vite 构建
npm run typecheck    # 后端 + 管理端类型检查
npm run smoke:e2e    # 本地 mock 端到端冒烟，不访问真实 X / 飞书
```

项目结构：

```text
AGENTS.md             Agent 工作流与项目规则
constitution/         项目使命、路线图、技术栈
specs/                Spec 模板、历史摘要与当前 Spec
.ai/                  决策、工作流、提示词与项目规则
docs/                 使用与部署文档
deploy/               Docker Compose 与 Caddy 配置
prisma/               SQLite schema 与迁移
scripts/              初始化、Prisma 包装、恢复、冒烟与并发测试
src/                  Fastify 应用、业务模块与共享库
wechat-bridge/        独立 ClawBot 桥子进程
web/admin/            Vue 3 管理台与用户端
```

项目遵循规格驱动开发。完整流程见 [AGENTS.md](AGENTS.md)，Spec 生命周期见 [specs/README.md](specs/README.md)，重要决策见 [.ai/decisions/decisions.md](.ai/decisions/decisions.md)，已完成迭代摘要见 [specs/history.md](specs/history.md)。

## 许可证

MIT，详见 [LICENSE](LICENSE)。
