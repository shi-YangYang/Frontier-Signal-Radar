# 第三方组件与许可归属

> 本文件记录前端 UI 组件、运行时与关键依赖的来源与许可，便于审计与升级时核对。完整许可文本以各依赖发行包内的 `LICENSE` 为准；本文件不构成法律意见。

## 1. beui（主要 UI 组件来源）

- 官网：<https://beui.dev>
- 上游仓库：<https://github.com/starc007/ui-components>
- 许可：**MIT**
- 使用方式：通过 beui 的 shadcn registry 以**源码拷贝**方式引入（registry JSON 形如 `https://beui.dev/r/<slug>.json`），组件落在 `apps/web/components/motion/`。该目录下全部 27 个源文件顶部均带有统一来源声明 `// beui.dev — MIT (github.com/starc007/ui-components)`，并保留原有的上游路径注释（如 `// beui.dev/components/motion/card`）；再由 `apps/web/components/ui/beui.ts` 统一再导出。项目只做了主题 token、路径别名与 `use client` 适配，未移除归属注释。
- **未使用 beui Pro** 或任何付费/闭源组件；仅使用公开 MIT 组件。
- 本仓库实际引入的 beui 组件（截至本次更新）：

| beui 组件（来源注释） | 仓库文件 | 用途 |
| --- | --- | --- |
| `motion/alert` | `apps/web/components/motion/alert.tsx` | 页内提示、降级与权限说明 |
| `motion/animated-badge` | `apps/web/components/motion/animated-badge.tsx` | 状态/变更徽标 |
| `motion/animated-toast-stack` | `apps/web/components/motion/animated-toast-stack.tsx` + `animated-toast-stack/` | 全局操作反馈 |
| `motion/button/base` | `apps/web/components/motion/button/base.tsx` | 按钮基础组件 |
| `motion/card` | `apps/web/components/motion/card.tsx` | 卡片容器、页头/页脚 |
| `motion/drawer` | `apps/web/components/motion/drawer.tsx` | 证据抽屉、移动端面板 |
| `motion/input` | `apps/web/components/motion/input.tsx` | 输入框 |
| `motion/morphing-modal` | `apps/web/components/motion/morphing-modal.tsx` | 弹窗/确认与表单 |
| `motion/select` | `apps/web/components/motion/select.tsx` | 下拉选择 |
| `motion/switch` | `apps/web/components/motion/switch.tsx` | 开关 |
| `motion/tabs` | `apps/web/components/motion/tabs.tsx` | 标签页 |
| `motion/theme-toggle` | `apps/web/components/motion/theme-toggle.tsx` | 深/浅主题切换 |
| `motion/timeline` | `apps/web/components/motion/timeline.tsx` | 事件修订/任务历史时间线 |
| 辅助（tooltip / menu / action-swap 等） | `components/motion/tooltip*.tsx`、`tooltip/`、`menu/menu-item-highlight.tsx`、`action-swap.tsx`、`popover-position.ts` | 浮层定位、菜单高亮、数字/状态切换动效 |

组件基于 [Motion](https://motion.dev/)（MIT）与 Tailwind CSS 构建；主题色板定义在 `apps/web/app/globals.css`（不属于 beui 上游）。

## 2. 其他直接依赖与许可

| 依赖 | 用于 | 许可 | 来源/备注 |
| --- | --- | --- | --- |
| Next.js | Web 框架（App Router） | MIT | `apps/web/package.json`（15.x） |
| React / React DOM | UI 运行时 | MIT | 19.x |
| Tailwind CSS / `@tailwindcss/postcss` | 样式 | MIT | 4.x |
| Motion（`motion`） | beui 动效运行时 | MIT | 12.x |
| Apache ECharts | 趋势/对比图表 | Apache-2.0 | 5.x；提供数据表替代 |
| lucide-react | 图标 | ISC | 0.x |
| next-themes | 主题切换 | MIT | 0.x |
| clsx / tailwind-merge | 类名合并 | MIT | — |
| @floating-ui/dom | 浮层定位 | MIT | — |
| FastAPI | API 框架 | MIT | `apps/api/requirements.txt` |
| Uvicorn | ASGI 服务器 | BSD-3-Clause | — |
| SQLAlchemy | ORM | MIT | 2.0.x |
| Alembic | 数据库迁移 | MIT | 1.14.x |
| Pydantic / pydantic-settings | 模型与配置 | MIT | 2.10.x / 2.x |
| Celery | 异步任务 | BSD-3-Clause | 5.4.x |
| redis-py（`redis`） | Redis 客户端 | MIT | 5.2.x |
| httpx | HTTP 客户端（采集/测试） | BSD-3-Clause | 0.28.x |
| pytest | 测试框架 | MIT | 8.3.x |
| python-email-validator（`email-validator`） | 邮箱校验 | CC0-1.0 | 2.x |
| psycopg（`psycopg[binary]`） | PostgreSQL 驱动（仅镜像内额外安装） | LGPL-3.0 | 见 `infra/Dockerfile.api` / `Dockerfile.worker`，未加入 `apps/api/requirements.txt` |

## 3. 基础设施镜像与许可

| 组件 | 镜像/版本 | 许可 | 说明 |
| --- | --- | --- | --- |
| PostgreSQL | `pgvector/pgvector:pg16` | PostgreSQL License | 数据库 |
| pgvector | 同上镜像内置 | PostgreSQL License | 向量扩展镜像（当前基线未在模型中启用向量列，检索走全文） |
| Redis | `redis:7-alpine`（Compose 默认浮动 7.x） | **随版本变化**：Redis ≤ 7.2 为 BSD-3-Clause；7.4+ 为 RSALv2 / SSPLv1；Redis 8 为 AGPLv3 | 本仓库指定主版本 `7`；生产请固定具体 tag 并核对所选版本的许可与组织政策 |
| Nginx | `nginx:1.27-alpine` | BSD-2-Clause | 反向代理 |
| Python | `python:3.11-slim` / 本地 ≥3.9 | PSF License | API/Worker 运行时 |
| Node.js | `node:22-alpine` | MIT 及第三方组件许可 | Web 构建与运行 |
| Alpine Linux | 上述 alpine 镜像 | MIT 及组件各自许可 | 基础系统 |

## 4. 资产与字体

- `docs/assets/banner.svg`：本项目自绘 SVG Banner（渐变 + 文本），不含外链图片；`apps/web/app/icon.svg` 为项目图标。
- 前端不加载外网字体或 CDN；使用系统无衬线字体栈。ECharts、Motion 等均随 npm 依赖打包/安装。
- README 徽章使用 shields.io 静态 SVG 徽章（仅图片地址，不引入脚本）；如处于无外网环境，徽章可能不显示，不影响文档文字与链接。

## 5. 维护要求

- 新增/升级依赖时同步更新本文件；替换 beui 组件时保留原始来源注释与 MIT 归属。
- 不引入 beui Pro、无许可的来源不明代码或需真实凭据才能构建的组件。
- 如上游仓库迁移或改名，以 `apps/web/components/motion/` 中保留的来源注释与包内许可为准复核。
