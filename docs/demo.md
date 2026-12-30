# 演示数据与演示路径

> 演示数据是**显式开关**控制的虚构样例（白桦云 / 云舟 / 青岚智算），用于验证界面与流程，不代表真实情报。**生产环境默认关闭**：`FSR_DEMO_DATA=0` 且运行时策略 `features.demoData=false`，且不要执行种子脚本。

## 1. 启用与停用

```bash
# Docker Compose 栈（首次启动后执行一次；重复执行幂等）
docker compose -f infra/docker-compose.yml exec -e FSR_DEMO_DATA=1 api \
  python scripts/seed_demo.py

# 本地开发
FSR_DEMO_DATA=1 .venv/bin/python scripts/seed_demo.py
# 等价入口（FSR_DEMO_DATA=1 已配置时）：.venv/bin/python -m app.seed
```

- `scripts/seed_demo.py` 调用 `apps/api/app/seed.py` 的 `run_seed()`。当 `FSR_DEMO_DATA` 与数据库策略 `features.demoData` 都未开启时，脚本不写入演示数据，打印 `demoSeeded: False` 的安全摘要并以 **0** 退出；显式开启时打印 `demoSeeded: True`（不输出口令）。
- `run_seed()` 在 `FSR_DEMO_DATA=1/true/yes/on` **或**运行时策略 `features.demoData=true` 时创建演示数据；默认关闭。管理员在「系统设置」保存演示数据策略后不会立即创建或删除数据，需下次执行种子脚本或重启 API 启动流程时生效。
- 也可把 `FSR_DEMO_DATA=1` 写入 `infra/.env` 并重建 API 容器后执行 `python -m app.seed`。种子函数幂等（固定 ID + 存在性检查），不会重复创建。
- 停用：把 `FSR_DEMO_DATA` 改回 `0`、将演示数据策略关闭并重建容器；已经写入的演示数据需由管理员在管理后台或数据库清理（本基线不提供自动清除演示数据脚本）。

## 2. 演示账号（显式演示开关或策略开启后存在）

统一口令：`demo1234!`（仅演示环境；勿在生产使用）。

| 邮箱 | 姓名 | 角色/成员身份 | 用途 |
| --- | --- | --- | --- |
| `admin@frontier.local` | 运维管理员 | 全局 `admin`；`company` 基础成员 | 管理后台、运行中心、审计、备份/演练记录 |
| `auditor@frontier.local` | 审计员 | 全局 `auditor`；`company` 基础成员 | 脱敏审计与治理查看（不读受限正文） |
| `employee@frontier.local` | 产品专员 | `team-product` 员工；未完成引导 | 新手引导、今日/动态/搜索/收藏、受限隔离 |
| `analyst@frontier.local` | 产品分析员 | `team-product` `analyst` | 规则/预演、画像、影响、报告草稿、任务 |
| `reviewer@frontier.local` | 产品审核人 | `team-product` `reviewer` + `company` `reviewer` | 报告审批/发布、规则审批、纠错复核（受限项目仍不可读） |
| `lead@frontier.local` | 产品负责人 | `team-product` `team_lead` + `company` `team_lead` | 团队管理、指派、报告发布/更正（受限项目仍不可读） |
| `eng@frontier.local` | 工程研究员 | `team-engineering` 员工 + `project-eng-secret` 成员 | 受限项目内容可见性对照 |

范围：`company`（前沿信号实验室）→ `team-product`（产品与商业团队）/ `team-engineering`（工程与芯片团队）→ `project-eng-secret`（芯片流片专项·受限）。

## 3. 虚构情景内容

- **9 条原文 / 5 个事件**：
  - `evt-1` 白桦云将云舟推理 API 按量单价下调 20%（中国大陆、同口径；已核实）：3 条同来源族证据（licensed_full 原文、excerpt 转载、link_only 社区讨论），用于演示“多篇报道 = 1 个事件”和许可分级。
  - `evt-2` 白桦云发布云舟 2.0 推理引擎（已核实，两个独立出处）。
  - `evt-3` 白桦云招聘推理基础设施工程师（待核，含缺口说明）。
  - `evt-4` 批处理推理调度研究（已核实，实验条件有限）。
  - `evt-5` 内部芯片流片进度（`project-eng-secret`，`restricted`，仅项目成员 + 显式对象 ACL 可读）。
- **专题**“推理成本”：自动条件 + 手工排除（evt-2）+ 手工收录（evt-4）+ 置顶结论（不将单价变化说成总成本下降）。
- **画像与影响**：产品团队画像（active，已复核）与 `imp-demo-1` 条件化影响（仅 team-product 范围，不写全局摘要）。
- **4 条启用规则**（价格变动、分数≥75、已核实事件、高影响排除招聘），目标为 `chn-inapp-product`（in_app 渠道成员）；`chn-external-sample` 外部 Webhook 示例保持 `enabled=false / approved=false`。
- **通知与投递**：种子含 3 条站内示例（待办/提及/更新）；外部渠道不发送。
- **任务**：待认领、已分派、已完成（含结论/依据/outcome）各 1 条；带历史记录。
- **报告**：1 份周报草稿（5 章节）、1 份已发布周报（作者 analyst，审批 reviewer）、1 个每周定时计划（3 天后到期）。
- **其他**：收藏夹“推理成本观察”、保存视图“高影响价格信号”、关注实体、阅读记录、审计样例 `seed.demo` 与已完成 `job-demo-seed`。

## 4. 建议演示路径（约 10–15 分钟）

1. **登录**：打开 <http://localhost:8080>（或本地 Web <http://127.0.0.1:3000>），用 `employee@frontier.local` / `demo1234!` 登录；首次进入 `/start` 可跳过引导。
2. **今日 / 动态**：`/today` 查看三分钟摘要与推荐理由；`/feed` 切换关注/全部与未读，核对事件数与原文数的区别。
3. **事件详情与证据**：打开 `evt-1`，点击事实引证查看证据抽屉（发布者、时间、版本、获准片段、原文链接）；`link_only` 社区讨论只保留链接，不显示正文；对比 `evt-2` 的两个独立出处。
4. **受限项目隔离**：用 `analyst@frontier.local` 登录，直接访问 `project-eng-secret` 的 `evt-5` 应显示“内容不可用或无权访问”；换 `eng@frontier.local` 可读；用 `admin@frontier.local` 也不能仅凭管理员身份读取该受限事件（无项目成员身份/ACL）。
5. **搜索与个人空间**：搜索“云舟 价格”或“白桦云 -招聘”，查看查询解释、范围过滤、收藏夹与保存视图；检索结果按当前身份过滤。
6. **趋势 / 竞品**：`/trends` 查看窗口事件数、独立出处、覆盖率与数据表替代；`/competitors`、`/entities/ent-baihuayun` 查看价格变化口径与“不可比不补零”。
7. **规则预演**：用 `analyst@frontier.local` 在 `/rules` 打开“价格变动即时提醒”执行 7 天预演/回放，确认显示命中/静默/抑制样例且“实际发送 0”；用 `reviewer@frontier.local` 查看审批与发布入口。
8. **任务与报告**：`/tasks` 认领/查看已完成任务的结论与依据；`/reports` 打开周报草稿，用 `analyst` 编辑、`reviewer` 审阅/发布（作者不能自审）；查看已发布版本与定时计划（未审批不外发）。
9. **管理后台**：用 `admin@frontier.local` 访问 `/admin/sources`（试取、健康与失败）、`/admin/ops`（轮询/投递/模型用量/备份/审计）、`/admin/review`（待审队列）、`/admin/settings`（策略、渠道、模型；页面显示每项策略当前是否有效及生效时机）；用 `auditor@frontier.local` 核对脱敏审计（无正文/提问/密钥）。

## 5. 演示注意事项

- **没有真实外发**：模型关闭（离线规则）、外部渠道未批准且无发送适配器；规则可入账/站内通知，不会给外部群发消息。
- **演示来源是虚构域名**（`*.example`）且默认出站白名单为空：若同时启用 beat，worker 会按真实失败语义记录轮询失败并在 3 次后把演示来源置为 `error`。这是预期的降级表现，不是种子数据损坏；演示内容不依赖再次联网采集。需要安静演示时可暂停演示来源或仅启动 `api/web/nginx`（不启用 `beat`）。
- **演示口令是公开固定值**：只用于本地/演示环境，禁止用于生产或公网实例。
- **清理演示数据**：生产切换 `FSR_DEMO_DATA=0` 并关闭演示数据策略后，由管理员删除演示账号/事件/报告等（或重建空库）；本基线不自动清理。
- **重置演示环境**：`docker compose -f infra/docker-compose.yml down -v` 后重新 `up -d --build` 并再次执行种子命令（仅限可丢弃的本地环境）。
