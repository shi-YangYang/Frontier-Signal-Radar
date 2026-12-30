# Tech Stack

本文件记录项目已确认的技术与工程约束。除非有明确决策变更，后续设计与实现以本文件为准。

## 语言与运行时

| 项 | 值 |
| --- | --- |
| 语言 | TypeScript 5.x（前端 SFC 使用 Vue 3 + TypeScript） |
| Runtime | Node.js >= 20（开发/CI 使用 Node 22） |
| 包管理器 | npm（根目录与 `wechat-bridge/` 各自维护 `package-lock.json`，不擅自删除或重建） |

## 技术栈

| 层 | 选型 |
| --- | --- |
| 后端框架 | Fastify 5 + @fastify/static |
| 数据库 | SQLite，通过 Prisma 6.19.3 访问（schema：`prisma/schema.prisma`） |
| 浏览器抓取 | Playwright Chromium ^1.59（持久化 profile） |
| 前端 | Vue 3.5 + vue-router 5 + Vite 8 + vue-tsc + Element Plus 2.14.10 |
| 日志 | 项目内 `src/lib/logger` |
| HTTP 客户端 | 项目内 `src/lib/http`；RSS 代理使用 undici |
| RSS/Atom 解析 | fast-xml-parser ^5.11 |
| 队列 | 不使用 BullMQ；Redis 仅用于 `/ready` 就绪检查，核心功能不强依赖 |
| 微信桥 | `wechat-bridge/` 独立 Node 子进程（ESM，复用 ClawBot 协议） |
| 部署 | 本地直接运行；服务器使用 Docker 多阶段镜像 + Docker Compose + Caddy；镜像推送 GHCR |

## 业务代码目录

| 目录 | 职责 |
| --- | --- |
| `src/` | 后端源码（app / config / server / shared / lib / modules） |
| `web/admin/` | Vue 管理台与用户端（管理端 `/`、用户端 `/portal`、登录 `/login`） |
| `wechat-bridge/` | 个人微信 ClawBot 桥（独立依赖与源文件） |
| `prisma/` | SQLite schema 与 migrations |
| `scripts/` | 初始化、Prisma 包装、数据库恢复、冒烟与并发测试脚本 |
| `deploy/` | Docker Compose 与 Caddyfile |
| `docs/` | 配置使用说明与部署文档（`docs/usage.md`、`docs/deployment.md`） |

## 文档与 Agent 结构位置

| 路径 | 职责 |
| --- | --- |
| `README.md` / `README.zh-CN.md` | 面向用户的英文/中文项目说明 |
| `AGENTS.md` | Agent 开发规范与协作流程 |
| `constitution/` | 项目使命、路线图、技术栈 |
| `specs/` | Spec 模板、历史摘要、当前 Spec 目录与验收记录 |
| `.ai/rules/` | 项目专项规则（通用六份规范 + `web-design.md`） |
| `.ai/decisions/decisions.md` | 重要决策汇总 |
| `.ai/workflows/`、`.ai/prompts/` | 工作流与任务交接模板 |

## 常用命令

| 命令 | 用途 |
| --- | --- |
| `npm run setup` | 首次初始化（依赖、Prisma Client、migration、Playwright Chromium） |
| `npm run setup:dry-run` | 预览初始化步骤 |
| `npm run local` | 生成 Prisma Client、迁移、构建并启动本地服务 |
| `npm run dev` | 后端开发模式（tsx watch，不自动构建前端） |
| `npm run build` | 后端 tsc + 前端 Vite 构建 |
| `npm run typecheck` | 后端 + 前端类型检查 |
| `npm run smoke:e2e` | 本地端到端冒烟（不访问真实 X / 飞书） |
| `npx tsx scripts/wechat-bind-concurrency.test.ts` | 微信绑定并发回归测试（当前基线存在失败，与 spec-032 改动无关） |
| `npm run prisma:generate` | 生成 Prisma Client |
| `npm run prisma:migrate:deploy` | 执行数据库迁移 |
| `npm start` | 生产启动（`dist/server/main.js`） |
| `npm run db:restore -- <备份文件>` | 停止服务后恢复 SQLite 备份 |

## 测试与质量

| 项 | 现状 |
| --- | --- |
| 单元/集成测试框架 | 未引入通用测试框架；现有独立脚本式测试 |
| 端到端冒烟 | `scripts/smoke-e2e.ts`（`npm run smoke:e2e`） |
| 微信绑定并发测试 | `scripts/wechat-bind-concurrency.test.ts`（经 tsx 运行；当前基线存在失败，与 spec-032 改动无关） |
| Lint / Format | 未配置，仅做类型检查 |
| CI | `.github/workflows/ci.yml`：PR 到 `master`/`main` 时 `npm ci`、Prisma Client 生成、类型检查、构建、冒烟测试 |
| CD | `.github/workflows/cd.yml`：手动触发，构建/推送 GHCR 镜像并部署到服务器（可选运行检查） |

## 配置与运行

| 项 | 值 |
| --- | --- |
| 配置文件 | `.env`（模板 `.env.example`，不提交真实 `.env`） |
| 默认监听 | `0.0.0.0:3000` |
| 默认数据库 | `.data/ai-news-monitor.sqlite` |
| 配置优先级 | Web 控制台 SQLite 配置 > `.env` 默认值 > 空值 |
| 本地运行 | 单机本地，无需 Docker；`npm run setup && npm run local` |
| 服务器部署 | Docker Compose + Caddy；`docs/deployment.md` |

## 重要约束

- X 数据源支持 `browser` 与 `api` 两种模式，默认 `browser`
- 订阅源支持 `x`、`rss`、`github`、`hf_papers`、`anthropic_news`、`ai2_blog`、`moonshot_blog`、`meta_ai_blog`、`xai_news` 等 `source_type`
- 浏览器代理支持 `http://`、`https://`、`socks5://`；RSS 代理仅支持 `http://`、`https://`
- 密钥、Token、Webhook、浏览器 profile 不写入日志、不提交 Git
- 不引入 Redis 等核心运行强依赖；Redis 仅用于 `/ready`
- 业务代码目录一经确定，不得擅自迁移或重命名
- 前端使用第三方组件库 Element Plus 2.14.10；弹窗、选择、分页、空态、状态徽标与操作反馈基于其二次封装（见决策记录）
