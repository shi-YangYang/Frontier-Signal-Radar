# Plan

## 涉及模块

| 模块 | 目录/文件 | 变更 |
| --- | --- | --- |
| Agent 规范 | `AGENTS.md`、`.ai/rules/` | 替换新版规范，引入六份专项规则，保留 `web-design.md`，分支名适配 `master` |
| 项目认知 | `constitution/`、`.ai/decisions/` | 更新使命/路线图/技术栈，记录重构决策 |
| Spec 流程 | `specs/spec-032-rule-based-refactor/`、`specs/history.md` | 新建 Spec/Plan/Acceptance，归档摘要 |
| 项目文档 | `README.md`、`README.zh-CN.md`、`docs/usage.md` | 双语 README 与详细使用文档 |
| 后端控制器 | `src/modules/api/controllers/admin-controller.ts`、新增同目录子模块 | 按业务域拆分；原文件作为兼容重导出 |
| 后端领域/存储 | `src/modules/storage/*`、`src/modules/polling/*`、`src/modules/api/*` | 业务方法归位；跨表写入事务化；去除重复 auth 初始化 |
| 数据库 | `prisma/schema.prisma`、`prisma/migrations/*` | 新增查询索引迁移 |
| 前端 | `web/admin/src/**`、`package.json`、`package-lock.json` | 接入 Element Plus；封装共用组件；统一 Message；令牌与样式整理；文案清理 |

## 修改顺序

1. **阶段 A（已完成）文档/规范**：复制新版规范与规则，更新 constitution、decisions；提交 `docs: 接入新版 Agent 规范并更新项目宪法`。
2. **阶段 B（已完成）Spec**：创建 spec-032 的 `spec.md` 与 `plan.md`；提交 `docs: 新增规范驱动重构的 Spec 与 Plan`。
3. **阶段 C 后端**：
   1. 拆分 `admin-controller.ts`（按 settings/sources/delivery/wechat 等领域），保持原导出不变；提交 `refactor: 拆分管理端控制器职责`。
   2. 将跨表写入收拢事务（监听源级联/全删、消息清空、主题包删除、投递通道删除、轮询帖子+事件），补索引迁移，清理重复 auth 初始化；提交 `refactor: 收拢后端事务边界并补充查询索引`。
4. **阶段 D 前端**：
   1. 安装/注册 Element Plus，统一样式入口与令牌，二次封装共用组件（弹窗/选择/分页/空态/徽标/反馈）；提交 `refactor: 接入 Element Plus 并统一前端基础组件`。
   2. 清理页面重复反馈与冗余文案，同步中英文文案；必要时提交独立 `refactor: 清理界面冗余文案与重复样式`。
5. **阶段 E README**：重写 `README.md`、新增 `README.zh-CN.md`，迁移详细使用说明到 `docs/usage.md`；提交 `docs: 按规范重写中英文 README`。
6. **阶段 F 验收**：独立验收 Agent 复核；修复（如有）后提交；产出 `acceptance.md`，更新 `specs/history.md`、roadmap、tech-stack 最终状态；提交 `docs: 完成 spec-032 重构验收归档`。

## 数据流

- 管理 API（Fastify route）→ 参数解析（controller）→ 领域服务/存储方法 → Prisma（必要处 `$transaction`）→ 统一响应信封。
- 轮询：Provider → PollingAccountService 计算候选与允许目标 → 存储层事务写入帖子 + 投递事件 → Orchestrator 更新轮询状态与游标。
- 前端：页面 → `api/admin-api.ts` → 共用组件（Element Plus 封装）→ 统一 Message 反馈；全局 `theme.css` 令牌驱动 Element Plus CSS 变量与项目样式。

## 接口变化

- 对外 HTTP API 路径、请求/响应字段与错误码不变。
- 新增 Prisma migration（仅索引，不改列/数据）。
- 前端内部组件 props 保持兼容；若封装组件新增 props，均为可选。

## 测试计划

- 后端：`npm run backend:typecheck`、`npm run build`、`npm run smoke:e2e`（覆盖级联删除、清空消息、主题包、投递通道、轮询落库等链路）；运行 `scripts/wechat-bind-concurrency.test.ts`（如环境允许）；新增迁移在 smoke 临时库与现有本地库上验证。
- 前端：`npm run admin:typecheck`、`npm run admin:build`；检查构建产物与样式加载顺序；必要时用浏览器/静态检查关键页面。
- 文档：核对链接/路径/命令、README 双语一致性、徽章链接，`git diff --check`。
- 风险分级：后端事务/索引 S3；前端组件库接入 S3（构建与交互回归）；README S1；Agent 文档 S0。
- 验收由独立 Agent 执行（不修改业务代码），按 Spec 清单与风险级别抽检。

## 风险

| 风险 | 应对 |
| --- | --- |
| 拆分 3400 行控制器导致导入/导出错漏 | 原文件保留重导出，逐步迁移并全量 typecheck/build/smoke |
| 事务改造改变返回计数或锁行为 | 保持返回值结构；事务内按原顺序读写；smoke 断言计数 |
| 索引迁移在已有库失败 | 使用 `CREATE INDEX IF NOT EXISTS` 命名与 Prisma migration 一致；在现有库与临时库验证 |
| Element Plus 样式覆盖既有主题/布局 | 通过 CSS 变量映射主题色、限定类名、Z-index 层级；保留页面业务类；检查桌面/移动端 |
| 替换 Toast/Modal 改变交互/测试选择器 | 保留公开函数/组件接口，检查 smoke 与前端类型；手动/静态核对 emits |
| README 重写丢失必要信息 | 详细说明迁入 `docs/usage.md`；双语逐段对齐链接与命令 |
| 依赖安装/构建环境无外网 | 已确认 npm registry 可用；避免新依赖额外字体/CDN |

## 迁移策略

- 文档与代码提交均在 `dev` 分支，按阶段独立 commit；不 push。
- 索引迁移为增量 `prisma migrate deploy`，无需数据回填；失败可回退到迁移前提交并删除新索引。
- 前端组件切换保留原有业务 API 与页面路由，组件级灰度式替换（先共用组件，再清理页面反馈）。
- 若某项改动导致回归且无法在阶段内解决，保留可运行旧实现并记录剩余问题，不虚报完成。

## 预计涉及文件

- 文档：`AGENTS.md`、`.ai/rules/*.md`、`.ai/decisions/decisions.md`、`constitution/*.md`、`specs/spec-032-rule-based-refactor/*`、`specs/history.md`、`README.md`、`README.zh-CN.md`、`docs/usage.md`
- 后端：`src/modules/api/controllers/admin-controller.ts`、`src/modules/api/controllers/admin/*`、`src/modules/api/routes/index.ts`、`src/modules/storage/*`、`src/modules/polling/services/polling-account-service.ts`、`src/modules/polling/orchestrator/polling-orchestrator.ts`、`src/modules/storage/delivery-event-repository.ts`、`prisma/schema.prisma`、`prisma/migrations/<new>/migration.sql`
- 前端：`package.json`、`package-lock.json`、`web/admin/src/main.ts`、`web/admin/src/styles.css`（及新增主题/组件样式）、`web/admin/src/components/*.vue`、`web/admin/src/pages/*.vue`、`web/admin/src/i18n.ts` 等
- 测试：`scripts/smoke-e2e.ts`（仅必要的断言补充，不削弱现有测试）、`scripts/wechat-bind-concurrency.test.ts`（如需补充最小回归场景）
