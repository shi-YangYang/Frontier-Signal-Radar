# Spec

## 背景

项目已迭代至 spec-031，但工程实践与新版 `AGENTS.md` 及六份专项规范存在差距：

- 项目仍使用旧版 `AGENTS.md`，`.ai/rules/` 仅有 `web-design.md`，缺少 `project-setup.md`、`spec-workflow.md`、`git-workflow.md`、`readme-writing.md`、`frontend-design.md`、`backend-design.md`。
- `constitution/mission.md`、`tech-stack.md` 未覆盖多源、多渠道、微信桥、登录权限、Docker 部署等当前能力；`roadmap.md` 未记录 spec-031 之后的当前状态。
- README 仅有中文版本，缺少语言切换、仓库内 Banner 与指向事实来源的居中徽章，且详细内容与上手信息混在一起。
- 后端 `admin-controller.ts` 约 3400 行，混合多个业务域的参数解析与业务写入；监听源级联删除/全部删除、清空消息、主题包删除清理、投递通道删除、轮询帖子与投递事件落库等跨表写入未放在同一事务中。
- 前端完全依赖自建组件与样式（`styles.css` 约 4100 行），未使用规范要求的第三方组件库；通用样式与主题令牌分散在多个 CSS 文件。
- 部分常用查询的排序/筛选字段缺少索引。

用户明确要求：基于这七份文档重构项目，每完成一部分提交一次。

## 目标

1. 将新版 `AGENTS.md` 与六份专项规范接入项目 `.ai/rules/`，适配项目真实主分支 `master`，保留既有 `web-design.md` 与既有业务目录。
2. 更新 `constitution/`、`.ai/decisions/`，使项目使命、路线图、技术栈与当前代码事实一致；为本次重构建立可追踪的 Spec 与 Plan。
3. 后端按 `backend-design.md` 重构：
   - 由维护数据的模块判断状态变更并负责写入，控制器只做输入转换与响应；
   - 必须同时生效的跨表写入放入同一事务；
   - 不改变对外 API 路径、请求/响应字段、状态码语义和业务规则；
   - 拆分混合多业务域的大控制器；
   - 按常用查询补充必要索引。
4. 前端按 `frontend-design.md` 重构：
   - 接入兼容 Vue 3 的第三方组件库（Element Plus，因 beui 不兼容 Vue 3）；
   - 统一操作反馈（Message）、弹窗、选择器、分页、空态、状态徽标等组件；
   - 集中设计令牌（颜色、间距、字体、行高、圆角）并在应用入口按全局→组件顺序加载；
   - 清理重复/解释内部实现的界面文案，保持中英文两套文案一致。
5. README 按 `readme-writing.md` 重写：
   - 提供英文 `README.md` 与简体中文 `README.zh-CN.md`，语言互链；
   - 标题下使用仓库内图片作为 Banner、同组居中且链接事实来源的徽章；
   - 简介、快速开始、后续入口、许可证齐全；详细配置/使用说明放到 `docs/usage.md`；
   - 所有命令、路径、链接与实际项目一致。
6. 每完成一部分按 `<type>: <中文说明>` 提交到 `dev` 分支；不推送、不合并 PR。

## 非目标

- 不新增业务功能，不改变权限模型、鉴权流程、投递规则、数据保留语义。
- 不更换语言、框架、包管理器或数据库；不迁移既有业务目录；不删除/重建 lockfile。
- 不重写整个前端页面视觉，不做全站 UI 大改版；仅接入组件库、统一基础组件与令牌、清理问题文案。
- 不修改 CI/CD 触发策略或部署架构（仅保持现有检查通过）。
- 不执行 push、PR、合并、生产部署或破坏性数据库操作。
- 不修复与本次规范重构无关的历史问题。

## 当前行为

- `AGENTS.md` 为旧版流程规范；`constitution/tech-stack.md` 仍称未使用 Docker、未记录微信桥与部署方式。
- `admin-controller.ts` 中 `deleteAdminWatchAccount` 依次删除投递事件、帖子、监听源，三步不在同一事务；`deleteAllAdminWatchAccounts` 循环逐源删除；`clearAdminPostsHistory` 依次清空事件、帖子并重置榜单游标；`deleteAdminSourcePack` 先删包再清理用户选择；`DeliveryTargetRepository.delete` 更新事件与删除通道分两步；`PollingAccountService` 先写帖子再逐个创建投递事件；中断时可能产生半完成状态。
- 前端无第三方组件库，使用自建 `ConfirmModal`、`SelectControl`、`PaginationBar`、`EmptyState`、`ToastNotice`、`StatusBadge` 等组件；样式集中于 `styles.css` / `admin.css` / `public.css`。
- README 仅中文、头部徽章无链接、未提供英文版本。
- 现有 `npm run typecheck`、`npm run build`、`npm run smoke:e2e` 与 `scripts/wechat-bind-concurrency.test.ts` 覆盖主要链路。

## 目标行为

- `.ai/rules/` 下六份专项规范齐全；`AGENTS.md` 与规范原文一致（`git-workflow.md` 的分支名按项目事实适配为 `master`）。
- 宪法与决策记录准确描述当前能力、技术栈、部署方式与本次重构决策。
- 后端业务写入集中在领域服务/存储层，并通过既有测试；跨表写入原子化；新索引通过 Prisma migration 管理。
- 前端接入 Element Plus 并实际使用其组件；主题令牌集中；全局样式加载顺序为 Element Plus 基础样式 → 项目全局令牌/基础样式 → 组件/页面样式；界面中英文文案无新增不一致。
- README 中英文版本内容一致、链接有效、徽章居中且有事实链接、Banner 使用仓库图片，详细使用说明在 `docs/usage.md`。
- 分阶段提交清晰，最终工作区干净。

## 功能需求

1. **FR-1 Agent 结构**：新增 `.ai/rules/{project-setup,spec-workflow,git-workflow,readme-writing,frontend-design,backend-design}.md`；替换根 `AGENTS.md`；保留 `.ai/rules/web-design.md`、`constitution/`、`specs/`、`.ai/` 结构。
2. **FR-2 项目认知文档**：更新 `constitution/{mission,roadmap,tech-stack}.md`，反映当前产品能力、规范、测试与部署事实。
3. **FR-3 决策与 Spec**：在 `.ai/decisions/decisions.md` 增加本次重构决策；创建 `specs/spec-032-rule-based-refactor/spec.md`、`plan.md`，完成后产出 `acceptance.md` 并更新 `specs/history.md`。
4. **FR-4 后端分层与事务**：
   - `admin-controller.ts` 按业务域拆分（至少：settings/运维、来源与主题包、投递与规则、微信、用户/认证相关保持独立），原文件保留公共导出以兼容路由；
   - 监听源单删/全删返回的 `deletedEvents` / `deletedPosts` / `deletedAccounts` 字段与语义保持不变，且三步写入同一事务；
   - 清空消息历史的 `deletedEvents` / `deletedPosts` / `resetBoardSources` 保持不变并同一事务；
   - 主题包删除与清理投递目标 `packIds` 在同一事务；
   - 投递通道删除：进行中事件置 `dead` 与删除通道同一事务；
   - 轮询新帖落库与对应 `pending` 投递事件创建同一事务，避免“帖子已入库但无事件”；
   - 清理 `registerApiRoutes` 中重复的 auth 初始化。
5. **FR-5 数据与索引**：
   - 数据建模保持实体属性/关联属性与唯一约束语义；
   - 新增 migration，为常用查询增加索引（帖子按 `detected_at` 排序/统计、投递事件按 `created_at` 排序/时间范围、投递事件按 `target_key + status` 查询等），并在 schema 中同步 `@@index`。
6. **FR-6 前端组件库与反馈**：
   - 添加 Element Plus 依赖并更新 lockfile；
   - 应用入口注册组件库并加载其样式；
   - 共用组件（弹窗、选择器、分页、空态、状态徽标）以 Element Plus 组件为基础实现；操作成功/失败反馈统一由 Element Plus `Message`（或基于它的统一封装）展示，替换页面重复 toast 逻辑；
   - 不破坏既有交互流程、鉴权、路由与移动端适配。
7. **FR-7 前端样式与文案**：
   - 集中定义颜色、间距、字体、行高、圆角等令牌；页面/组件样式按需覆盖；
   - 入口样式加载顺序满足全局→组件要求；清理明显重复的样式定义；
   - 清理会暴露内部实现、重复说明或无必要的界面文案，中英文版本同步删减。
8. **FR-8 README 与使用文档**：
   - `README.md`（英文）与 `README.zh-CN.md`（简体中文）标题下互链；
   - 仓库内图片 Banner、同组居中且每枚有 `alt` 与事实链接的徽章（至少许可证）；
   - 简介、快速开始（前置条件、命令、成功标志）、功能概览、文档入口、许可证；
   - 详细配置/来源/渠道/微信/规则/备份/Feed 移入 `docs/usage.md`；
   - 克隆 URL、仓库名、命令与实际一致。
9. **FR-9 Git 提交**：每个完成部分独立 commit，格式 `<type>: <中文说明>`；仅在 `dev` 分支提交，不推送。

## 边界条件

- 保留现有 REST 路径与响应信封 `{ ok: true, data }` / `{ ok: false, error: { code, message } }`；新增事务不改变返回值。
- 删除监听源时仅删除该源对应作者 `xUserId` 的消息与投递事件，不影响其他来源；无 `xUserId` 的源保持原行为（仅删源与包关联）。
- 轮询中已存在帖子（按 `xPostId` 或 `dedupeKey` 命中）不得重复创建事件。
- 数据库迁移必须可在已有 SQLite 数据库上增量执行；smoke 测试在临时库上执行全部迁移。
- 前端不依赖外网运行（Element Plus 随包构建）；不引入远程字体/图标 CDN。
- 中英文 README 的用户可见命令与关键信息一致；所有相对链接指向仓库内存在的文件或目录。
- 现有账号、角色、会话、登录跳转行为不变。
- 不将真实的 Webhook、Token、密码、Cookie 写入文档或代码。

## 技术约束

- 语言/框架/数据库：TypeScript、Node.js >= 20、Fastify 5、Prisma 6.19.3 + SQLite、Vue 3 + vue-router + Vite 8。
- 包管理器：npm；添加依赖必须同步更新 `package.json` 与 `package-lock.json`，不重建 lockfile、不升级无关依赖。
- 前端组件库：`beui` 不兼容 Vue 3（React/Next 生态），选择 Element Plus（记录于决策）。
- 业务目录保持 `src/`、`web/admin/`、`wechat-bridge/`、`prisma/`、`scripts/`、`deploy/`、`docs/`；Agent 结构保持 `AGENTS.md`、`constitution/`、`specs/`、`.ai/`。
- 文档与代码中的主分支为 `master`，开发分支 `dev`。
- 验证按风险：文档 S0/S1；后端跨表事务与 migration 属 S3，执行类型检查、构建、smoke、并发测试（可运行部分）；前端属 S3/S2，执行类型检查、构建、必要的页面/接口 smoke。

## 兼容性要求

- 现有管理端/用户端路由、API 请求与响应字段全部兼容。
- 现有 SQLite 数据在新增索引迁移后可直接使用，不需要数据重写。
- 现有环境变量、`.env.example` 与部署配置不变；新增前端依赖随 `npm ci` 安装。
- 现有 Node 版本要求保持 `>=20`；CI 使用 Node 22。

## 验收标准

- [ ] `.ai/rules/` 包含六份专项规范，`AGENTS.md` 与给定原文一致；`web-design.md` 保留；`git-workflow.md` 分支名与项目一致。
- [ ] `constitution/mission.md`、`roadmap.md`、`tech-stack.md` 内容与代码事实一致，无过时断言（如“不使用 Docker”）。
- [ ] `.ai/decisions/decisions.md` 记录规范接入、主分支适配、后端事务/分层、前端组件库选择与 README 重写。
- [ ] `specs/spec-032-rule-based-refactor/` 包含 `spec.md`、`plan.md`，完成后包含独立验收 `acceptance.md`；`specs/history.md` 更新。
- [ ] `admin-controller.ts` 已按业务域拆分，单文件职责清晰且路由导出兼容；`registerApiRoutes` 无重复 auth 初始化。
- [ ] 监听源单删/全删、清空消息、主题包删除清理、投递通道删除、轮询帖子+事件均在事务中完成，返回字段不变。
- [ ] 新增索引 migration 可在空库和已有库执行，`prisma/schema.prisma` 与迁移一致。
- [ ] `package.json` 与 lockfile 含 Element Plus；入口加载组件库样式；共用弹窗/选择/分页/空态/徽标/反馈使用 Element Plus。
- [ ] 设计令牌集中定义且入口按全局→组件顺序加载；文案清理中英文一致。
- [ ] `README.md` 与 `README.zh-CN.md` 具备语言互链、仓库 Banner、居中且带事实链接的徽章、简介、可复制命令、成功标志、许可证链接；链接有效。
- [ ] `docs/usage.md` 承接详细配置/使用说明，与实现一致。
- [ ] 风险相称验证通过：至少 `npm run typecheck`、`npm run build`、`npm run smoke:e2e`；其余可运行测试如实记录。
- [ ] 各阶段独立 commit，提交信息符合 `<type>: <中文说明>`；当前分支为 `dev`，未 push。
- [ ] 独立验收 Agent 复核并给出 PASS（或如实记录剩余问题）。

## 待确认问题

无。用户已明确要求基于给定文档重构项目并每部分提交；分支按既有项目事实使用 `master` / `dev`，组件库按规范兼容性选型并留痕。
