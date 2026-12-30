# 消息源获取调研与可执行来源目录

> 调研/实测日期：2026-12-30。所有候选端点均在本机直接请求验证（不绕过登录、付费墙或验证码）；状态码是当日观测值，接入前仍需复核站点条款、robots 与授权范围。

## 1. 结论摘要

1. **默认首选的 17 个来源已完成实测并写入 `packages/sources/catalog.json`**，覆盖官方实验室博客、论文、开源仓库发布、技术媒体、社区讨论与中文科技媒体；其中 RSS/Atom 与 JSON API 可直接由现有 `rss` / `json_api` 适配器解析。
2. **不能用 RSS 的来源不要硬凑**：Anthropic、Meta AI（其 `/blog/rss/` 实测 400）、Mistral、xAI、机器之心（`/rss` 返回 HTML）、36氪（`/feed` 返回 HTML）均为页面型来源，需确认条款后使用 `web_diff`（默认 `link_only`、默认不导入）；机器之心/36氪实测非有效订阅源。
3. **高摩擦/受限来源走授权接入**：Reddit 未授权 JSON 被 403、RSS 404，需要 OAuth Data API 与批准的 User-Agent；X 只能走官方付费/授权 API 或获批供应商；GitHub Trending 无官方 API，改为 Releases Atom/API + 授权仓库清单，不抓取 Trending 页面；SEC EDGAR 需要声明联系邮箱的 User-Agent，否则 403。
4. **许可与证据边界必须先于采集**：arXiv 元数据 CC0、全文仅个人/研究用途并鼓励链接原文；媒体/社区默认 `link_only` 或 `excerpt`，不得存储/再分发全文或用于未经许可的模型训练/外发；`link_only` 内容不进入摘要、向量、模型输入与导出正文。
5. **调度策略**：官方博客/RSS 15–60 分钟；arXiv 遵守每 3 秒最多 1 次请求、单连接（来源级至少 1 小时更稳妥）；GitHub 发布 15 分钟优先 Atom（无 REST 配额）或鉴权 API；社区/媒体 15–60 分钟；价格/招聘/页面差异每日或按授权变化频率；禁止并发绕过单源限制。

## 2. 实测结果（2026-12-30）

| 候选来源 | 端点 | 实测结果 | 采用方式 | 默认 |
| --- | --- | --- | --- | --- |
| OpenAI News | `https://openai.com/news/rss.xml` | 200 `text/xml` RSS，1492 条 | `rss`，excerpt | 是 |
| Google DeepMind Blog | `https://deepmind.google/blog/rss.xml` | 200 `application/xml` | `rss`，excerpt | 是 |
| Google AI Blog | `https://blog.google/technology/ai/rss/` | 200 RSS（约 31KB） | `rss`，excerpt | 是 |
| NVIDIA Blog | `https://blogs.nvidia.com/feed/` | 200 RSS | `rss`，excerpt | 是 |
| Hugging Face Blog | `https://huggingface.co/blog/feed.xml` | 200 RSS（约 31KB） | `rss`，excerpt | 是 |
| arXiv cs.AI | `https://export.arxiv.org/api/query?search_query=cat:cs.AI&sortBy=submittedDate&sortOrder=descending&max_results=30` | 200 Atom，3 条样例可解析 | `rss`（Atom 解析），excerpt | 是 |
| HF Daily Papers | `https://huggingface.co/api/daily_papers?limit=50` | 200 JSON（`paper` 包装） | `json_api`（已适配嵌套字段），excerpt | 是 |
| GitHub Releases（vLLM） | `https://github.com/vllm-project/vllm/releases.atom` | 200 Atom，可解析标题/链接 | `rss`（Atom，无 API 配额），excerpt | 是 |
| GitHub Releases（transformers） | `https://github.com/huggingface/transformers/releases.atom` | 200 Atom | 同上 | 是 |
| Hacker News（Algolia） | `https://hn.algolia.com/api/v1/search_by_date?tags=story&query=AI&hitsPerPage=30` | 200 JSON `hits` | `json_api`（已适配 `hits/objectID/created_at_i`），link_only | 是 |
| TechCrunch AI | `https://techcrunch.com/category/artificial-intelligence/feed/` | 200 RSS | `rss`，excerpt | 是 |
| The Verge AI | `https://www.theverge.com/rss/ai-artificial-intelligence/index.xml` | 200 Atom/RSS | `rss`，excerpt | 是 |
| MIT Technology Review AI | `https://www.technologyreview.com/topic/artificial-intelligence/feed/` | 200 RSS | `rss`，excerpt | 是 |
| Google News（AI 搜索） | `https://news.google.com/rss/search?q=artificial%20intelligence&hl=en-US&gl=US&ceid=US:en` | 200 RSS | `rss`，link_only（仅作发现线索） | 是 |
| 量子位 | `https://www.qbitai.com/feed` | 200 RSS（浏览器 UA 下 10 条） | `rss`，excerpt | 是 |
| IT之家 | `https://www.ithome.com/rss/` | 200 RSS（约 358KB） | `rss`，excerpt | 是 |
| Product Hunt | `https://www.producthunt.com/feed` | 200 Atom | `rss`，link_only | 是 |
| Anthropic News | `https://www.anthropic.com/news` | 200 HTML，无官方 RSS | `web_diff`，link_only，需条款确认 | 否（需授权） |
| Anthropic Engineering | `https://www.anthropic.com/engineering` | 200 HTML | 同上 | 否 |
| Meta AI Blog | `https://ai.meta.com/blog/` | 200 HTML；`/blog/rss/` 返回 400 | `web_diff`，link_only | 否 |
| Mistral News | `https://mistral.ai/news` | 200 HTML | `web_diff`，link_only | 否 |
| xAI News | `https://x.ai/news` | 200 HTML | `web_diff`，link_only | 否 |
| 机器之心 | `https://www.jiqizhixin.com/` | 200 HTML；`/rss` 也返回 HTML | 不得按 RSS 接入；`web_diff`/官方合作 API | 否 |
| 36氪 | `https://36kr.com/` | 200 HTML；`/feed` 返回 HTML | 同上 | 否 |
| Reddit（r/MachineLearning） | `.json` / `.rss` | `.json` 403 Blocked，`.rss` 404 | 需 OAuth Data API + 批准的 User-Agent | 否 |
| Microsoft AI Blog | `https://blogs.microsoft.com/ai/feed/` | 403 | 需官方授权/换官方源后再评估 | 否 |
| Semantic Scholar API | `https://api.semanticscholar.org/graph/v1/paper/search` | 429（限流） | 需 API Key 与降频，非默认 | 否 |
| OpenAlex API | `https://api.openalex.org/works?search=...` | 200 JSON | 可作补充研究元数据（需专用解析适配） | 否 |
| SEC EDGAR Atom | `https://www.sec.gov/cgi-bin/browse-edgar?...` | 403 | 需声明联系方式 User-Agent 与公平访问控制，后评估 | 否 |

> 说明：Google DeepMind 的 200 响应为 XML；实测通过浏览器 UA/摘要解析。Google AI RSS 在 httpx 下可能发生重定向，采集器已实现“仅允许白名单主机内最多 3 次重定向”的安全重定向逻辑。量子位需浏览器样式 UA，采集器已发送通用兼容 UA；接入方仍需遵守站点条款并低频采集。

## 3. 各类来源的接入建议

### 3.1 官方实验室/公司工程博客（高价值、首选）

- **RSS/Atom 直接接入**：OpenAI News、Google DeepMind、Google AI、NVIDIA、Hugging Face、量子位、IT之家等；`rights=excerpt`，仅保存标题/摘要/链接，正文外链回原文。
- **无 RSS 的官方页面**：Anthropic、Meta AI、Mistral、xAI 采用 `web_diff`；上线前逐站确认 robots.txt、Terms of Service 是否允许自动差异监测，默认 `link_only`，变更发送人工复核，正文结构突变自动暂停差异推送。
- 官网定价/发布说明/更新日志等可作为“公司画像 + 竞品监控”的页面差异来源，但需单独审批（每个 URL 纳入出站白名单）。
- **扩展路线**：新增实验室时先探测官网 `/feed`、`/rss.xml`、`/news/rss.xml`、`/blog/rss.xml`，不要假设存在；`web_diff` 必须人工确认条款。

### 3.2 论文与研究（arXiv / HF / OpenAlex）

- **arXiv**：使用 legacy API 的 Atom（`export.arxiv.org/api/query`）或分类 RSS。官方 [API 使用条款](https://info.arxiv.org/help/api/tou.html) 要求：同一机器每 3 秒最多 1 次请求、单连接；不得批量抓取或绕过限制；元数据为 CC0；全文仅个人/研究用途，不得在服务器存储/再分发 PDF 或源文件，鼓励链接到摘要页。默认只保存元数据/摘要（`excerpt`）与原文链接，每个分类/查询串行调度 ≥1 小时。
- **Hugging Face**：Daily Papers JSON（已适配 `paper` 包装）适合每日论文榜；Blog RSS 覆盖工程实践。HF API 文档见 <https://huggingface.co/docs/hub/api>。默认 excerpt + 原文链接。
- **OpenAlex**：免费开放元数据，建议加联系邮箱进入 polite pool；需扩展现有 `json_api` 对 `results`、`display_name`、`publication_date` 字段的映射，列为 P1。
- **Semantic Scholar**：实测匿名 429，需 API Key 与严格限流，不作为默认源。

### 3.3 开源与代码（GitHub）

- 优先 **Releases Atom**（`https://github.com/{owner}/{repo}/releases.atom`）或仓库 Commits/Tags Atom，无 REST API 配额，适合按仓库监控版本发布；实测 vLLM/transformers 可解析。
- 需要 API 时用 GitHub REST（如 releases、repo search），按 [GitHub REST 限流文档](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)：未认证按 IP 60 次/小时，认证后 5,000 次/小时；使用 ETag/If-None-Match、退避、单源并发 1。
- **GitHub Trending 没有官方 API**，不得依赖非官方抓取；用授权仓库列表 + Releases Atom/GraphQL Search（如按 topic/created/pushed 过滤）替代，并在 UI 标注排序口径。

### 3.4 社区与媒体（发现线索，不作为唯一证据）

- **Hacker News**：官方 API <https://github.com/HackerNews/API>（Firebase）与 Algolia 搜索 API 均可用；默认 `link_only`，讨论热度只作发现线索，须回溯原始公告核实。Algolia 返回 `hits` 已在采集器中适配。
- **Reddit**：按 [Reddit Data API Wiki](https://support.reddithelp.com/hc/en-us/articles/16160319875092-Reddit-Data-API-Wiki) 与 [Data API Terms](https://redditinc.com/policies/data-api-terms) 需 OAuth、批准的 client/User-Agent 与商业用途授权；实测未授权 `.json` 403、`.rss` 404。接入需企业/部署方申请凭据，不爬取网页绕过。
- **X/Twitter**：官方 API 为计费/授权模式，读取配额与价格按 [X API 平台文档](https://docs.x.com/x-api) 最新条款；README 的免费读接口不可假设长期存在。没有授权时只允许人工提交链接（`/submit`），不做非官方抓取或绕过风控。
- **科技媒体**：TechCrunch、The Verge、MIT Technology Review 等用 RSS；默认 `excerpt`/`link_only`，同一事件多篇转载按来源族归并，原创出处优先。
- **Google News RSS**：只作为聚合发现入口，默认 `link_only`；保存聚合链接但展示/证据优先指向原发布者，遵守 Google News 条款。

### 3.5 产品、招聘、投融资与信号

- **Product Hunt**：Atom feed 可用，产品发现线索；`link_only`。
- **招聘变化**：仅使用公开招聘页/官方招聘 API（或获批数据服务）的聚合信号，不抓取个人简历、不绕过登录；采集频率每日或更低，页面结构变化转人工。
- **投融资**：优先公司官方公告、监管披露（SEC EDGAR 需声明联系方式 UA、公平访问；国内披露渠道需授权）与获批数据服务（Crunchbase/Dealroom/IT桔子等付费 API）；传闻与公告分开标注。
- **价格/竞品页面**：仅对获批 URL 做 `web_diff`；比较时必须匹配套餐、计量单位、区域、币种、计费周期与含税口径；页面改版/币种变化/疑似折扣转人工，缺失值保持“未知”。

## 4. 落地方式（本仓库已实现）

1. **来源目录**：`packages/sources/catalog.json`（24 个来源：17 个默认验证源 + 7 个需授权 web_diff 源；字段含 provider/url/rights/周期/语言/验证状态/备注）。
2. **导入脚本**（不触发网络抓取，幂等）：
   ```bash
   .venv/bin/python scripts/import_source_catalog.py --list
   .venv/bin/python scripts/import_source_catalog.py --scope-id company --dry-run
   .venv/bin/python scripts/import_source_catalog.py --scope-id company
   .venv/bin/python scripts/import_source_catalog.py --scope-id company --include-web --ids anthropic-news
   ```
   导入后按脚本输出的域名设置 `FSR_ALLOWED_OUTBOUND_HOSTS`（逗号分隔，只列获批主机）；默认空值表示禁止外网采集。
3. **适配器能力**：
   - `rss`：RSS 2.0 + Atom（含《feed》嵌套条目、GitHub/arXiv Atom、`link rel=alternate`、日期/内容/作者提取）；只允许白名单主机、最多 3 次白名单内重定向、禁内网/元数据地址、响应体上限 2MB。
   - `json_api`：通用 `items` / 列表、`hits`（HN）、`results`；已适配 HF Daily Papers 的 `paper` 包装与 HN 的 `objectID/created_at_i`。
   - `web_diff`：需显式白名单 + 授权；按行差异仅保留变化行，默认 `link_only`。
   - `manual`：员工提交链接/理由，进入查重与审核。
4. **未接入（明确不伪造）**：Reddit OAuth、X 官方 API、GitHub 认证 GraphQL、OpenAlex 专用字段映射、企业付费数据源、PDF 全文抓取与向量化——需部署方提供授权/密钥/字段合同后按 Spec 迭代接入。

## 5. 实测采集链路

- `collect.preview_source('rss', 'https://openai.com/news/rss.xml')` → 200，1492 条，样例标题/链接正常；
- `collect.preview_source('rss', 'https://export.arxiv.org/api/query?...cat:cs.AI...')` → 3 条，标题/链接/摘要正常；
- `collect.preview_source('rss', 'https://github.com/vllm-project/vllm/releases.atom')` → 10 条，标题 `v0.36.0`、release 链接正常；
- `collect.preview_source('json_api', 'https://huggingface.co/api/daily_papers?limit=5')` → 5 条，论文标题与 huggingface.co/papers 链接正常；
- `collect.preview_source('json_api', HN Algolia)` → 3 条，标题与外部链接正常；
- `collect.preview_source('rss', 'https://www.qbitai.com/feed')` → 10 条中文标题与链接正常；
- Google AI RSS 在 httpx 下发生重定向；已实现白名单内重定向跟随，需在目标网络复测；Google DeepMind 等其余源按目录导入后再由 worker 首次试取确认。

> 采集默认 `suppress_delivery=true`，首轮/回补不触发通知；首次放入目录后先在运行中心或 `/sources/preview` 试取确认，再设置为 active 并按规则投递。
