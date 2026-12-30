# 数据关系与领域模型

## 1. 三类对象必须分开

- **来源分组（Source Pack）**：组织从哪里接收来源，只影响采集组织与发现，永远不作为 ACL。
- **专题（Topic）**：组织研究问题与事件集合，决定研究什么；可自动匹配 + 手工收录，手工排除优先。
- **订阅规则（Rule）**：决定哪些变化在何时通知谁；任何订阅都不能赋予内容访问权。

**原始资讯（Post）→ 事件（Event）→ 影响分析（Impact）** 分别具有版本与生命周期：原始资讯记录来源与版本；事件聚合同一主体在同一时间对同一对象的同一动作；影响分析是某个团队/范围针对事件修订的受限判断。不能用文章数量替代事件数量，不能把内部判断写入全员事件摘要。

## 2. 授权、范围与版本

- **Scope**：`company`（组织级）、`team`、`project`、`personal` 四类读者范围；每个业务对象归属一个 scope，可附受控 ACL/Grant。
- **Classification**：`internal` / `restricted`；读取判断顺序：有效会话（未停用）→ 对象范围与密级 → 角色动作 → 显式拒绝 → 出站/下载策略。管理员不因运维身份自动读取受限正文。
- **多材料派生对象**（报告、答案、影响、导出）的可见者必须是全部输入可见者的子集；无法确定交集时禁止发布或移除受限内容后重新生成。
- **权限版本 policyVersion**：成员新增/移除、角色变更、用户停用递增；旧链接每次服务端重新鉴权；停用撤销会话、取消排队生成/发送、私有派生物失效。
- **版本**：可变实体带 `created_at/updated_at/version`；内容对象带 `scope_id/classification/owner_id`；不可变修订以 `(parent_id, rev)` 唯一。事件/报告/答案/规则/画像/任务/评论修订均可追溯到版本和操作者。

## 3. 核心实体关系

| 分组 | 主要实体 | 关键关系与约束 |
| --- | --- | --- |
| 身份与权限 | User, Session, Scope, Membership, Grant | User 状态 active/disabled；Session 存 token 哈希与过期时间；Membership 用户+范围+角色唯一；Grant 用户+范围+动作+效果+到期；范围层级防环；停用递增 policyVersion |
| 来源与采集 | Source, SourcePack, PackSource, PollRun, ImportRow, Post, PostRevision, Origin | Source 按范围+provider+稳定键防重；PackSource 唯一；Post 来源+外部 ID 唯一，dedupeKey 唯一；PostRevision `(post_id, rev)` 唯一；Origin 记录来源族/原始版本/许可等级 |
| 事件与证据 | Entity, EntityAlias, EntityRelation, Event, EventRevision, EventEvidence, Claim, Review, EventMapping | Event 规范主体/动作/对象；EventRevision `(event_id, rev)` 唯一；EventEvidence 多对多到证据+支持/异议；Claim 事实必须支持或异议指针；Review/EventMapping 记录合并/拆分/纠错/撤回的 before/after 与裁决 |
| 研究 | Topic, TopicEvent, Watch, Profile, ProfileRevision, Impact, Monitor, Observation, MonitorDiff | TopicEvent 的 mode(manual/auto) 与 excluded 独立；ProfileRevision 生效前需复核；Impact 唯一于 (event_rev, profile_rev, analysis_version)；MonitorDiff 保留旧/新值、口径与来源版本 |
| 检索与个人 | SearchChunk, SavedView, Reading, Collection, CollectionItem, Submission, Recommendation | Reading 用户+事件唯一，记录 read_rev；CollectionItem 用户+收藏夹+事件唯一；SavedView 固化查询与快照；Submission/Recommendation 受范围与到期约束 |
| 问答与研究分析 | Thread, Answer, AnalysisRun, Citation, TrendSnapshot | Answer 记录问题/过滤器/修订/短答/依据/缺口/截至时间；Citation 回到证据版本与定位；AnalysisRun 缓存键含 task、input revisions、model、prompt revision、scope；TrendSnapshot 存窗口/口径/覆盖/结果可复算 |
| 规则与通知 | Rule, RuleRevision, Channel, Delivery, DeliveryReceipt, InboxItem | Rule 记录 predicate/destinations/quiet/quota/enabled/生效版本；Delivery 按模式使用唯一键（eventRev+recipient+kind，或 postRev+recipient+target）；Receipt 记渠道确认；InboxItem 收件人去重 |
| 协作与行动 | Comment, Task, TaskHistory | Comment 关联对象/事件版本，可回复/提及，删除留占位；Task 关联事件版本与范围，状态机与版本；TaskHistory 记录每次变更 |
| 报告与导出 | Report, ReportEdition, ReportSchedule, ReportTemplate, ReportExport | Report 当前版本 Edition；Edition 发布后不可编辑，含 cutoff/audience/approver/published_at/watermark；Schedule 同周期防重；Export 记录操作者、版本、范围与水印 |
| 治理与运维 | AuditLog, Job, IdempotencyKey, Backup, AppSetting | Audit 记录 actor/trace/action/object/result/脱敏差异，不含正文/密钥；Job 账本与 outbox 状态；IdempotencyKey 用户+操作+键唯一、保存响应哈希/结果/过期；Backup 记录校验值与清单版本 |

## 4. 状态模型

- **事件 verification**：`pending`（待核）→ `verified`（已核实）→ `disputed`（存在分歧）→ `withdrawn`（已撤回）；未完成证据校验不得标 verified。
- **Post**：follow-up 派生分析状态与原文状态分离；修订生成新 `PostRevision`，不覆盖旧证据。
- **Review**：`pending` / `approved` / `rejected`；决策记 reviewer、理由、before/after。
- **Profile**：`draft` → `active`（同范围另一人复核）→ `expired`/`archived`。
- **Task**：`open`（待认领）/`in_progress` ↔ `blocked` → `done`；另有 `cancelled`；阻塞原因必填，完成必须结论 + 依据 + outcome(`adopt`/`observe`/`irrelevant`)；已取消不因更正自动复活。
- **Report/Edition**：`draft` → `in_review` → `published` → `corrected`/`withdrawn`；同计划同周期只出一份。
- **Delivery**：`pending`/`scheduled`/`sending`/`delivered`/`retry_wait`/`failed`/`unknown`/`dead`/`cancelled`；结果未知不盲重发。
- **Job**：`queued`/`running`/`succeeded`/`failed`/`cancelled`；租约与 generation 防过期回写。

## 5. 计算口径（须可复算）

- **重要性 I**：`round(100 × (0.35E + 0.30D + 0.20N + 0.15T))`。E 证据质量（一手/两个独立可靠出处 1，单个可追溯二手 0.6，来源不明 0.2，冲突上限 0.4）；D 变化类型（价格/停服/正式发布 1，重大研究/集成 0.7，观点/榜单 0.3）；N（首次关键变化 1，实质补充 0.5，重复转述 0）；T=`2^(-距实质变化小时数/48)`（未来时间按 0）。记录 scoringVersion；推送使用变化提交时冻结分数，不因定时衰减补发。
- **个人排序 P**：`0.6I + 25×关注命中 + 15×有效团队画像命中 − 20×明确减少`，后三项 0/1，限制 0–100；同分按变化时间、ID 倒序；前十条同主体默认最多 3 条，可切「仅按最新」。
- **归并匹配 M**：`0.35×主体一致 + 0.25×动作对象一致 + 0.20×时间接近 + 0.20×标题相似`；前两项 0/1，时间接近 `max(0, 1 − 相差小时/72)`，标题为规范化词集合 Jaccard；缺值不加分；无硬冲突且同一原始公告有明确标识或 M≥0.90 自动归并，0.70≤M<0.90 转复核，其余建新事件；多个候选达标转人工。
- **趋势**：以授权范围去重事件按首个可验证公告日归桶，过滤撤回、未裁决重复与回补噪声；支持 7/30/90 天与自定义；默认完整自然日，进行中当日单列；记录口径版本/时区/来源交集/覆盖率/截止时间。变化率：B≥5 显示 `(A−B)/B`；0 对 0 无变化；B=0 且 A>0 为新增；0<B<5 为样本不足。覆盖率 = 成功完成计划采集次数 / 应执行次数（共同来源口径），任一期低于 80% 或无计划隐藏增幅排名。加速信号：当期≥10、上期≥5、增幅≥50%、当期≥3 独立出处、两期覆盖达标。

## 6. 存储实现约定

- 生产：PostgreSQL 16（`pgvector/pgvector:pg16` 镜像，可选 pgvector）、Redis 7；ORM 为 SQLAlchemy 2 + Alembic。
- 本地/自动化测试：允许 `DATABASE_URL=sqlite:///...`；模型仅使用跨方言兼容类型（String/Text/Integer/Float/Boolean/DateTime/JSON），时间统一 UTC；中文检索使用服务端分词 + 搜索索引表，向量不可用时仅全文检索（降级有明确标注）。
- `packages/contracts` 保存 `analysis.schema.json`、`scenario.json` 与领域契约样例；服务端验证模型输出、证据 ID 可读性/片段支持、数值单位一致性，不信任模型自评分。
- 审计与出站记录只保留脱敏信息；备份清单包含 schema 版本、校验值与恢复演练记录。
