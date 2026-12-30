# packages/contracts

存放与实现无关的**数据契约**。服务端不信任模型输出，以本目录的合同为准做结构校验，再叠加授权与证据校验。

## 文件

| 文件 | 用途 |
| --- | --- |
| `analysis.schema.json` | 事件分析输出契约（JSON Schema draft 2020-12）。顶层仅允许 `eventRevision`、`language`、`headline`、`facts`、`impacts`、`unresolved` 六个字段；`language` 固定 `zh-CN`；`headline` 1–90 字符；`facts` 每项只含 `statement` 与 `evidenceIds`（非空、唯一），`impacts` 每项含 `profileRevision`、`hypothesis`、`condition`、`check`、`evidenceIds`；`unresolved` 为字符串数组。`facts` 为空时必须有非空 `unresolved`（该约束在服务端校验中执行）。 |
| `scenario.json` | 虚构演示/测试情景（白桦云/云舟，**非真实数据**）。包含 3 条同来源族材料（`initialExpected`：1 个事件、3 条报道、1 个独立出处、单价变化 -20%）、产品团队画像、一个符合 `analysis.schema.json` 的授权范围影响分析样例（`authorizedTeamAnalysis`），以及更正情景（生效日改为 8 月 1 日，`laterCorrection`：生成新修订、原引文过期、复核受影响任务、向仍有读权原收件人更正一次）。 |

`scenario.json` 仅用于种子数据、演示与测试夹具，**不得在生产启用演示数据**（`FSR_DEMO_DATA=0`）。`apps/api/app/seed.py` 的演示事件与其口径一致（例如“不推断总成本下降”）。

## 校验说明

1. **语法校验**：

   ```bash
   python3 -m json.tool packages/contracts/analysis.schema.json > /dev/null
   python3 -m json.tool packages/contracts/scenario.json > /dev/null
   ```

2. **Schema 校验（可选）**：`analysis.schema.json` 使用 draft 2020-12。项目运行依赖未包含 `jsonschema`；如需校验可在开发环境用任意兼容 draft 2020-12 的校验器，或直接调用服务端业务校验。
3. **服务端业务校验**（`apps/api/app/services/ai.py` 的 `validate_analysis(payload, evidence_map)`，worker `analyze_event` 使用同一函数）：
   - 必填字段齐全、无额外字段、`language == "zh-CN"`、标题长度 1–90；
   - `facts` 与 `unresolved` 不能同时为空；
   - 每条事实的 `evidenceIds` 非空且不重复，对应证据必须存在、`status == "active"`，且**不得为 `link_only`**（不可进入摘要/事实）；
   - 事实中的数字必须出现在被引用的证据片段（`quote`）中，防止编造数值；
   - `impacts` 的证据 ID 必须有效；API 侧还会以当前用户可读证据集合作为 `evidence_map` 再做一次范围过滤。
   - 校验失败不会写入事实修订（`analyze_event` 仅记录失败 `AnalysisRun`，不覆盖已有修订/人工结论）。
4. **版本与变更**：修改 `analysis.schema.json` 属契约变更，需同步更新服务端校验、契约样例、相关测试与 `.ai/decisions/decisions.md`，并在标题/字段注释中递增版本（当前 `FSR analysis v1`）。不得放宽“证据必须存在/可读、`link_only` 不入事实、数字一致”等底线约束来让模型输出通过。
