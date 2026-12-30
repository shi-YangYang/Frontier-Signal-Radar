# Rework

## 背景

独立验收 Agent 对 spec-032 的首次验收结果为 **FAIL**。代码、事务、迁移、前端接入与双语 README 均通过，失败项集中在规范与文档的事实一致性：

1. `.ai/rules/git-workflow.md` 的 `main → master` 适配不完整，仍有 6 处分支名 `main`（第 17、23、28、54、60、109 行），其中第 60 行同一句混用 `main` 与 `origin/master`，第 109 行同步检查仍检查 `main`。
2. `docs/usage.md` 的 X 数据源章节包含实现中不存在的能力：
   - 管理台不存在切换 `X_SOURCE_MODE` 的入口，API 模式只能通过 `.env` 配置；
   - 管理台 `X 数据源` 仅提供代理配置/清除、匿名抓取测试与只读状态展示，不存在“登录态检查”或“打开 X 登录窗口”的 API/页面控件。

## 返工目标

1. 将 `.ai/rules/git-workflow.md` 中全部残留的 `main` 分支引用改为项目实际的 `master`，确保分支保护、同步检查与项目事实一致。
2. 修订 `docs/usage.md` 的 X 数据源章节：
   - 明确 `X_SOURCE_MODE`（`browser` / `api`）仅通过 `.env` 配置并需重启生效，管理台只读展示；
   - 说明管理台 `X 数据源` 实际提供：浏览器代理配置/清除、匿名抓取测试、只读模式与运行摘要展示；
   - 删除“登录态检查”“打开 X 登录窗口”及 VNC/远程桌面等不存在的引导；
   - 保留浏览器 profile 目录不提交 Git 的提醒（表述为运行时持久化数据即可）。
3. 收尾文档事实同步：
   - `constitution/tech-stack.md`：前端栈加入 Element Plus 2.14.10，删除“当前使用自建组件，spec-032 将接入 Element Plus”；将不存在的 `npm run test:wechat-bind` 改为实际运行命令 `npx tsx scripts/wechat-bind-concurrency.test.ts`，并注明已知基线失败（与本次改动无关）。
   - `constitution/roadmap.md`：将 spec-032 从“当前进行”改为已完成，加入近期迭代表，下一阶段功能方向仍为待确认。
   - `web/admin/src/i18n.ts`：将 `settings.tabs.xSource.description` 的中英文文案从“代理、匿名测试与登录态 / Proxy, anonymous test, and login state”改为“代理与匿名测试 / Proxy and anonymous test”，与实际功能一致。
4. 返工完成后由**新的独立验收 Agent** 重新验收；验收 PASS 后，协调 Agent 再落盘 `acceptance.md`、更新 `specs/history.md` 并完成归档提交。

## 范围边界

- 不改后端业务代码、事务、migration、共享组件、样式与 README 结构。
- 不改此前已通过的验收项；不处理低优先级历史遗留（`PaginationBar` 未触发的 `invalidPage`、`.page-jump` 残留样式、既有轮询分钟/秒后端口径不一致、全量 Element Plus 体积等）。
- 不提交 `.ai/prompts/task-handoff.md`。

## 验证计划

风险级别：S1（文档与中英文 i18n 文案）。检查返工 diff、`git diff --check`、运行 `npm run admin:typecheck` 确认 i18n 改动无类型问题；核对 `docs/usage.md` 与实际管理端 API/页面一致、链接有效。
