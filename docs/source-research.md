# 消息源获取调研与可执行来源目录

> 调研/实测日期：2026-12-30（端点实测）；2026-12-31 完成来源质量审计、质量分层与默认启用清单收紧。v5：恢复 63 个精选默认来源，非默认来源必须显式启用；入库增加 HTML/页面噪声过滤。

## 1. 结论摘要

1. **四类内容频道共 135 个来源，默认启用 63 个精选来源**：`ai_dev` 59/默认 30、`hardtech` 43/默认 22、`product_business` 23/默认 8、`industry` 10/默认 3。质量分层：官方一手 primary 36、精选合集 curated 3、垂直专业 specialist 66、聚合/社区 aggregator 11、宽泛全量 broad_feed 14、招聘 jobs 4、通稿 press_release 1；默认启用只从 primary/curated/specialist 中挑选聚焦明确且无需页面差异授权的 63 个，其余 72 个（含全部低信号 tier 与需授权的 web_diff）默认关闭、需管理员显式启用。来源类型（category）统一为 11 类：官方实验室/机构（lab）、专业媒体（media）、中文媒体（china）、Newsletter/分析（newsletter）、研究论文（research）、开源/工具（opensource）、社区/聚合（community）、政策/标准（policy）、产品/发布（product）、招聘/职位（jobs）、通稿/新闻稿（press_release）；旧源的频道名或粗分类已全部归一到同一套类型，不再把 `channel` 当来源类型；主题子类在原有基础上新增 AI 安全/对齐、深度分析、太空/航天、物理、材料/光子、医药/临床、地球与气候、创投。默认清单只保留官方公告/发布说明、HF Daily Papers、聚焦 AI/硬科技/商业的垂直媒体、经过核实的 AI Newsletter 与政策机构；Google News 泛搜索、Product Hunt、HN、GitHub Search、宽泛科技/科学 feed、未筛选 arXiv 全量 feed、招聘板与 PR Newswire 默认不进站。**（2026-12-31 质量审计与联网调研修订：先由 69 收紧到 36，再按 Awesome AI News Sources、The Morning Science、Zapier/Exploding Topics AI Newsletter 榜单等补充 57 个逐条实测可抓取的高质量来源，得到 135/63；原 69 个默认清单中的泛搜索/宽泛 feed 仍全部默认关闭。）**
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
| arXiv cs.AI | `https://export.arxiv.org/api/query?search_query=cat:cs.AI&sortBy=submittedDate&sortOrder=descending&max_results=30` | 200 Atom，3 条样例可解析 | `rss`（Atom 解析），excerpt | 否（全量未筛选，需显式启用） |
| HF Daily Papers | `https://huggingface.co/api/daily_papers?limit=50` | 200 JSON（`paper` 包装） | `json_api`（已适配嵌套字段），excerpt | 是 |
| GitHub Releases（vLLM） | `https://github.com/vllm-project/vllm/releases.atom` | 200 Atom，可解析标题/链接 | `rss`（Atom，无 API 配额），excerpt | 是 |
| GitHub Releases（transformers） | `https://github.com/huggingface/transformers/releases.atom` | 200 Atom | 同上 | 是 |
| Hacker News（Algolia） | `https://hn.algolia.com/api/v1/search_by_date?tags=story&query=AI&hitsPerPage=30` | 200 JSON `hits` | `json_api`（已适配 `hits/objectID/created_at_i`），link_only | 否（聚合/社区噪声，需显式启用） |
| TechCrunch AI | `https://techcrunch.com/category/artificial-intelligence/feed/` | 200 RSS | `rss`，excerpt | 是 |
| The Verge AI | `https://www.theverge.com/rss/ai-artificial-intelligence/index.xml` | 200 Atom/RSS | `rss`，excerpt | 是 |
| MIT Technology Review AI | `https://www.technologyreview.com/topic/artificial-intelligence/feed/` | 200 RSS | `rss`，excerpt | 是 |
| Google News（AI 搜索） | `https://news.google.com/rss/search?q=artificial%20intelligence&hl=en-US&gl=US&ceid=US:en` | 200 RSS | `rss`，link_only（仅作发现线索） | 否（泛搜索聚合，需显式启用） |
| 量子位 | `https://www.qbitai.com/feed` | 200 RSS（浏览器 UA 下 10 条） | `rss`，excerpt | 是 |
| IT之家 | `https://www.ithome.com/rss/` | 200 RSS（约 358KB） | `rss`，excerpt | 否（宽泛消费科技，需显式启用） |
| Product Hunt | `https://www.producthunt.com/feed` | 200 Atom | `rss`，link_only | 否（产品发布聚合噪声，需显式启用） |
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

> 说明：Google DeepMind 的 200 响应为 XML；实测通过浏览器 UA/摘要解析。Google AI RSS 在 httpx 下可能发生重定向，采集器已实现“仅允许白名单主机内最多 3 次重定向”的安全重定向逻辑。量子位需浏览器样式 UA，采集器已发送通用兼容 UA；接入方仍需遵守站点条款并低频采集。**2026-12-31 起目录默认启用只看信号密度与主题聚焦度，不再把“端点 200”等同于“值得默认进站”。**

## 3. 各类来源的接入建议

### 3.1 官方实验室/公司工程博客（高价值、首选）

- **RSS/Atom 直接接入**：OpenAI News、Google DeepMind、Google AI、NVIDIA、Hugging Face、量子位等；`rights=excerpt`，仅保存标题/摘要/链接，正文外链回原文。IT之家等宽泛消费科技 feed 与大众消费科技媒体不默认启用，避免非前沿内容淹没信息流。
- **无 RSS 的官方页面**：Anthropic、Meta AI、Mistral、xAI 采用 `web_diff`；上线前逐站确认 robots.txt、Terms of Service 是否允许自动差异监测，默认 `link_only`，变更发送人工复核，正文结构突变自动暂停差异推送。
- 官网定价/发布说明/更新日志等可作为“公司画像 + 竞品监控”的页面差异来源，但需单独审批（每个 URL 纳入出站白名单）。
- **扩展路线**：新增实验室时先探测官网 `/feed`、`/rss.xml`、`/news/rss.xml`、`/blog/rss.xml`，不要假设存在；`web_diff` 必须人工确认条款。

### 3.2 论文与研究（arXiv / HF / OpenAlex）

- **arXiv**：使用 legacy API 的 Atom（`export.arxiv.org/api/query`）或分类 RSS（23 个来源目录中仅 HF Daily Papers 为默认论文入口；arXiv 各分类全量 feed 默认关闭、需显式启用并建议加 `contentFilter.includeAny`）。官方 [API 使用条款](https://info.arxiv.org/help/api/tou.html) 要求：同一机器每 3 秒最多 1 次请求、单连接；不得批量抓取或绕过限制；元数据为 CC0；全文仅个人/研究用途，不得在服务器存储/再分发 PDF 或源文件，鼓励链接到摘要页。默认只保存元数据/摘要（`excerpt`）与原文链接，每个分类/查询串行调度 ≥1 小时；**未筛选的 arXiv 分类全量 feed 默认关闭**，只有在管理员显式导入或配置了关键词过滤/专题查询后才启用，避免每天数百篇无关论文灌入。
- **Hugging Face**：Daily Papers JSON（已适配 `paper` 包装）适合每日论文榜；Blog RSS 覆盖工程实践。HF API 文档见 <https://huggingface.co/docs/hub/api>。默认 excerpt + 原文链接。
- **OpenAlex**：免费开放元数据，建议加联系邮箱进入 polite pool；需扩展现有 `json_api` 对 `results`、`display_name`、`publication_date` 字段的映射，列为 P1。
- **Semantic Scholar**：实测匿名 429，需 API Key 与严格限流，不作为默认源。

### 3.3 开源与代码（GitHub）

- 优先 **Releases Atom**（`https://github.com/{owner}/{repo}/releases.atom`）或仓库 Commits/Tags Atom，无 REST API 配额，适合按仓库监控版本发布；实测 vLLM/transformers 可解析。
- 需要 API 时用 GitHub REST（如 releases、repo search），按 [GitHub REST 限流文档](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)：未认证按 IP 60 次/小时，认证后 5,000 次/小时；使用 ETag/If-None-Match、退避、单源并发 1。
- **GitHub Trending 没有官方 API**，不得依赖非官方抓取；用授权仓库列表 + Releases Atom/GraphQL Search（如按 topic/created/pushed 过滤）替代，并在 UI 标注排序口径。

### 3.4 社区与媒体（发现线索，不作为唯一证据）

- **Hacker News**：官方 API <https://github.com/HackerNews/API>（Firebase）与 Algolia 搜索 API 均可用；`link_only`，讨论热度只作发现线索，须回溯原始公告核实。Algolia 返回 `hits` 已在采集器中适配；因社区标题噪声，**默认关闭**，仅显式启用。
- **Reddit**：按 [Reddit Data API Wiki](https://support.reddithelp.com/hc/en-us/articles/16160319875092-Reddit-Data-API-Wiki) 与 [Data API Terms](https://redditinc.com/policies/data-api-terms) 需 OAuth、批准的 client/User-Agent 与商业用途授权；实测未授权 `.json` 403、`.rss` 404。接入需企业/部署方申请凭据，不爬取网页绕过。
- **X/Twitter**：官方 API 为计费/授权模式，读取配额与价格按 [X API 平台文档](https://docs.x.com/x-api) 最新条款；README 的免费读接口不可假设长期存在。没有授权时只允许人工提交链接（`/submit`），不做非官方抓取或绕过风控。
- **科技媒体**：TechCrunch、The Verge、MIT Technology Review 等用 RSS；默认 `excerpt`/`link_only`，同一事件多篇转载按来源族归并，原创出处优先。
- **Google News RSS**：只作为聚合发现入口，`link_only`；保存聚合链接但展示/证据优先指向原发布者，遵守 Google News 条款。**泛搜索聚合噪声高，默认关闭**，管理员可按行业词表显式启用/复制查询模板。

### 3.5 产品、招聘、投融资与信号

- **Product Hunt**：Atom feed 可用，产品发现线索；`link_only`，**默认关闭**（产品发布噪声高）。
- **招聘变化**：仅使用公开招聘页/官方招聘 API（或获批数据服务）的聚合信号，不抓取个人简历、不绕过登录；采集频率每日或更低，页面结构变化转人工。**职位列表默认关闭**，需要招聘信号时按公司/岗位显式启用。
- **投融资**：优先公司官方公告、监管披露（SEC EDGAR 需声明联系方式 UA、公平访问；国内披露渠道需授权）与获批数据服务（Crunchbase/Dealroom/IT桔子等付费 API）；传闻与公告分开标注。
- **价格/竞品页面**：仅对获批 URL 做 `web_diff`；比较时必须匹配套餐、计量单位、区域、币种、计费周期与含税口径；页面改版/币种变化/疑似折扣转人工，缺失值保持“未知”。

## 4. 落地方式（本仓库已实现）

1. **来源目录**：`packages/sources/catalog.json`（v5：135 个来源，其中 **63 个默认精选** 与 72 个需显式启用；字段含 `category`/`channel`/`subcategory`/`qualityTier`/`defaultEnabled`/provider/url/rights/周期/语言/验证状态/备注；支持 `extraAllowlistHosts`、`maxBytes`、`contentFilter`）。默认启用条件：`tier` 仅 primary/curated/specialist，且来源聚焦明确；aggregator/broad_feed/jobs/press_release 及 9 个 web_diff 需显式勾选或按 ID 导入。
   - **入库质量门槛（`content_quality.py`）**：占位/过短/乱码标题、促销/优惠券/通稿类垃圾词、重复惊叹号/标题党、批次内重复链接直接拒绝；`ingest_items` 返回 `rejectedByQuality/qualityRejections` 并写入轮询审计。`Source.config.contentFilter` 可配置 `includeAny`/`excludeAny` 关键词。通过项在 `Post.raw` 写入 `channel`/`subcategory`/`qualityTier`/`catalogId`，原文与事件 API 暴露频道分类并支持 `/posts`、`/feed`、`/events` 按频道筛选。
2. **导入脚本**（不触发网络抓取，幂等）：
   ```bash
   .venv/bin/python scripts/import_source_catalog.py --list
   .venv/bin/python scripts/import_source_catalog.py --scope-id company --dry-run
   .venv/bin/python scripts/import_source_catalog.py --scope-id company
   .venv/bin/python scripts/import_source_catalog.py --scope-id company --channel hardtech
   .venv/bin/python scripts/import_source_catalog.py --scope-id company --include-web --ids anthropic-news
   ```
   导入后按脚本输出的域名设置 `FSR_ALLOWED_OUTBOUND_HOSTS`（逗号分隔，只列获批主机）；默认空值表示禁止外网采集。
   - **旧库升级与显式启用**：`includeWeb` 只解锁 9 个 web_diff 页面来源，不会带入宽泛 RSS/聚合/招聘/通稿源；这些来源必须按 ID 显式导入。重复导入 v2 目录时，旧版（catalogVersion < 3）属于 aggregator/broad_feed/jobs/press_release、没有 `qualityOptIn` 且仍 active 的来源会被自动置为 `paused`，config 记录 `pausedByQualityPolicy=3`，返回结果与审计包含 `updated/pausedByQuality`；管理员显式导入（按 IDs 或 web_diff `includeWeb`）会写入 `qualityOptIn=true`。
3. **适配器能力**：
   - `rss`：RSS 2.0、RSS 1.0/RDF（Nature 系列）、Atom（arXiv/GitHub/Product Hunt，修复了空 XML 元素布尔判断导致标题丢失的问题）；只允许白名单主机、最多 5 次白名单内重定向、禁内网/元数据地址、响应体上限默认 2MB（可按来源 `maxBytes` 配置，如 Arbeitnow 6MB）；瞬时网络错误 3 次尝试。
   - `json_api`：通用 `items` / `jobs` / `hits`（HN）/ `results` / `data` / 列表；已适配 HF Daily Papers 的 `paper` 包装、HN `objectID/created_at_i`、GitHub Search（`full_name/html_url/stars`）、Greenhouse/Ashby/Remotive 的 `jobs`、Arbeitnow 的 `data` 与整数时间戳；HTML 描述自动去标签。
   - `web_diff`：需显式白名单 + 授权；按行差异仅保留变化行，默认 `link_only`。
   - `manual`：员工提交链接/理由，进入查重与审核。
4. **实时爬取脚本**：`scripts/live_crawl.py`（见第 7 节）支持按频道/ID 并发抓取、浏览器请求头配置与自定义请求头、域名限速、重试与 `--ingest` 入库；仅用于公开/已授权来源，不绕过登录/验证码/付费墙。
5. **未接入（明确不伪造）**：Reddit OAuth、X 官方 API、GitHub 认证 GraphQL、OpenAlex 专用字段映射、企业付费数据源、PDF 全文抓取与向量化——需部署方提供授权/密钥/字段合同后按 Spec 迭代接入。

## 5. 实测采集链路

- `collect.preview_source('rss', 'https://openai.com/news/rss.xml')` → 200，1492 条，样例标题/链接正常；
- `collect.preview_source('rss', 'https://export.arxiv.org/api/query?...cat:cs.AI...')` → 3 条，标题/链接/摘要正常；
- `collect.preview_source('rss', 'https://github.com/vllm-project/vllm/releases.atom')` → 10 条，标题 `v0.36.0`、release 链接正常；
- `collect.preview_source('json_api', 'https://huggingface.co/api/daily_papers?limit=5')` → 5 条，论文标题与 huggingface.co/papers 链接正常；
- `collect.preview_source('json_api', HN Algolia)` → 3 条，标题与外部链接正常；
- `collect.preview_source('rss', 'https://www.qbitai.com/feed')` → 10 条中文标题与链接正常；
- Google AI RSS 在 httpx 下发生重定向；已实现白名单内重定向跟随，需在目标网络复测；Google DeepMind 等其余源按目录导入后再由 worker 首次试取确认。

> 采集默认 `suppress_delivery=true`，首轮/回补不触发通知；首次放入目录后先在运行中心或 `/sources/preview` 试取确认，再设置为 active 并按规则投递。Google AI RSS 在部分网络下出现重定向/TLS 超时，采集器已实现白名单内安全重定向与瞬时失败重试。

## 6. 按任务书四类频道的扩展调研（2026-12-30 第二轮）

### 6.1 人工智能与开发工具（`ai_dev`，59 个来源 / 默认精选 30）

| 子类 | 新增已验证来源 | 接入 | 说明 |
| --- | --- | --- | --- |
| 模型/实验室 | OpenAI News、Google DeepMind、Google AI、NVIDIA、Hugging Face Blog、Anthropic News/Engineering、Meta AI、Mistral、xAI | RSS / web_diff | 官方 RSS 优先；无 RSS 的官方页 `web_diff` 默认关闭，需条款确认 |
| 论文与研究 | arXiv cs.AI / cs.CL / cs.LG / cs.CV、HF Daily Papers | Atom / JSON API | arXiv 元数据 CC0、每 3 秒≤1 请求、单连接；全文不存储/不再分发 |
| 开源与工程 | GitHub Releases Atom（vLLM、Transformers、PyTorch、Ollama、LangChain）、GitHub Search API（LLM / AI Agents topics） | Atom / JSON API | Releases Atom 无 REST 配额；Search API 未认证约 10 次/分钟、REST 60 次/小时，脚本内置域名限速 |
| 评测/定价 | OpenAI Pricing、Anthropic Pricing（`web_diff`，默认关闭） | web_diff | 价格差异需匹配套餐/单位/地区/币种/计费周期；页面改版转人工 |
| 社区/媒体/中文 | Hacker News Algolia、Simon Willison、Latent Space、Import AI、Interconnects、TechCrunch AI、The Verge AI、MIT TR AI、Google News AI、量子位、IT之家、机器之心、36氪 | RSS / JSON API / web_diff | HN/Google News link_only；机器之心/36氪非 RSS；量子位需浏览器 UA（已内置） |

> 评测榜单（LMArena、Artificial Analysis 等）页面多含动态渲染/反爬，暂未纳入默认目录；需要时按 `web_diff` 逐站确认条款后再接入。GitHub Trending 无官方 API，使用 Releases Atom + Search API 替代。**ai_dev 默认 30 个（新增 14 个）**：原 16 个基础上加入 Amazon Science、Apple ML Research、IEEE Spectrum AI、AI Alignment Forum、Understanding AI、The Gradient、One Useful Thing、Ahead of AI、Last Week in AI、TLDR AI、ChinAI、The AI Engineer、知一刻 AI 日报、橘鸦 AI 早报；新增但需显式启用：AWS ML Blog、Microsoft Research、The Neuron、Ben’s Bites、Rundown AI、AlphaSignal、AI Evaluation Digest、Platformer、Exponential View、雷峰网、新智元。arXiv 全量、GitHub Search、HN、Google News AI、IT之家、其余框架 Release 与 web_diff 实验室仍默认关闭。

### 6.2 硬科技与前沿科学（`hardtech`，43 个来源 / 默认精选 22）

| 子类 | 新增已验证来源 | 接入 |
| --- | --- | --- |
| 机器人与具身智能 | IEEE Spectrum Robotics、The Robot Report、arXiv cs.RO | RSS / Atom |
| 芯片与半导体 | Semiconductor Engineering、EE Times、Tom’s Hardware、arXiv cs.AR、NVIDIA Blog | RSS / Atom |
| 量子计算 | Quantum Computing Report、arXiv quant-ph、Quanta Magazine | RSS / Atom |
| 能源与新能源 | CleanTechnica、Electrek | RSS |
| 航天 | NASA News、SpaceNews | RSS |
| 生物科技 | Nature Biotechnology、STAT Biotech、Endpoints News、arXiv q-bio | RSS（Nature 为 RSS 1.0/RDF） |
| 综合科学 | Nature、Phys.org、Quanta Magazine | RSS（Nature 为 RDF） |

**hardtech 默认 22 个（新增 9 个）**：原 13 个基础上加入 ESA Top News、NASASpaceflight、Payload、BioPharma Dive、Science News Desk、Science News、MIT TR Biotech、Carbon Brief、Heatmap；新增但需显式启用：SpacePolicyOnline、Nature Astronomy/Medicine/Physics/Materials/Photonics/Nanotechnology、The Lancet、Science TOC、Physics World、Eos、Canary Media、Inside Climate News、SemiAnalysis。arXiv cs.RO/cs.AR/quant-ph/q-bio、Tom’s Hardware、Phys.org、CleanTechnica 等宽泛/未筛选来源默认关闭。

实测说明：Nature 的 `nature.rss` 与 `nature-biotech` 使用 RSS 1.0 RDF，已修复解析；`nbt.rss` 会 303 跳转到 `idp.nature.com`（设置/读取 cookie 后返回 200），目录通过 `extraAllowlistHosts` 显式允许该主机并输出到 allowlist 提示，部署方可自行决定是否放行。Fierce Biotech 实测 403、Canary Media/NIH/ESA 旧 feed 404 未纳入。

### 6.3 产品与商业（`product_business`，23 个来源 / 默认精选 8）

| 子类 | 新增已验证来源 | 接入 |
| --- | --- | --- |
| 产品发布 | Product Hunt、The Decoder、GeekWire、PR Newswire | RSS / Atom（PR Newswire 为官方公告源，优先作为公告一手证据） |
| 定价 | OpenAI Pricing、Anthropic Pricing（默认关闭）、Product Hunt | web_diff / Atom |
| 融资与并购 | Crunchbase News、TechCrunch Venture、EU-Startups（默认精选）；Semafor（宽泛商业，默认关闭） | RSS |
| 招聘变化 | Remote OK API、Remotive API、Arbeitnow API、Greenhouse Anthropic 公开招聘板 | JSON API（公开岗位；仅聚合招聘信号，不抓简历/不绕登录） |
| 中文商业 | 36氪（web_diff 默认关闭）、TechCrunch/量子位等中文来源 | web_diff / RSS |

**product_business 默认 8 个（新增 4 个）**：Crunchbase News、EU-Startups、TechCrunch Venture、The Decoder、Sifted、Tech.eu、StrictlyVC、Stratechery；新增但需显式启用：Tech in Asia、Upstarts、The Big Deal、AlleyWatch；Product Hunt、GeekWire、Semafor、PR Newswire、三个通用招聘 API、Greenhouse Anthropic、定价页与 36氪均保持显式启用。

说明：Business Wire 返回 403、VentureBeat 返回 429、Lever Figma 404，未纳入默认；Ashby OpenAPI 返回 14MB 大响应，当前默认 2MB 上限下不纳入（可按来源配置 `maxBytes` 后启用）；SEC EDGAR 需要声明联系邮箱的合规 User-Agent（当前 403），建议部署方配置专用 contact UA 后作为公告披露源接入。融资/并购区分“公告一手来源 / 媒体报道 / 传闻”，默认使用 link_only/excerpt 并保留原始币种与公告日。

### 6.4 我的行业与政策模板（`industry`，10 个来源 / 默认精选 3 + 模板）

- 已实测可用：Google News 六个行业查询 RSS（robotics / semiconductor / quantum / energy / aerospace / biotech，`link_only`，100 条/查询）、NSF News、U.S. DOE News、EU Digital Strategy RSS。
- `packages/sources/industry-templates.json` 提供可编辑的渠道树、子类、关键词包（机器人/半导体/量子/能源/航天/生物）与查询模板（Google News、arXiv、GitHub Search、HN Algolia），支持把 `{query}` 替换为“我的行业”关键词/关注公司/产品后生成来源 URL；管理员可在部署后按公司业务维护词表与排除词，不预设公司所属行业。
- 政策/监管：EU Digital Strategy、NSF、DOE 实测 200 且作为 industry 默认 3 个；新增 NIST News（政策/标准，默认按需启用），industry 共 10 个；六个 Google News 行业查询 RSS 默认关闭，管理员可按“我的行业”词表显式启用并加排除词。其他监管站点（如 SEC、国内部委）需按其访问政策/授权接入，不通过伪造登录态绕过。

## 7. 浏览器请求头与实时爬取脚本

- **请求头策略**（`collect.build_request_headers`）：内置 Chrome-macOS / Chrome-Windows / Safari / Firefox 浏览器配置（User-Agent、`Accept`、`Accept-Language`、`Sec-Fetch-*`、`Referer`、条件缓存头），默认按 URL 稳定哈希在 `rotate` 模式选择配置；可传 `profile` 或自定义 `headers`（JSON），但禁止覆盖 `Host` / `Authorization` / `Cookie` / `Content-Length` / `Transfer-Encoding`，避免凭据泄漏与主机欺骗。
- **协议/安全边界**：仅 http/https、仅 `FSR_ALLOWED_OUTBOUND_HOSTS` 白名单、禁止内网/回环/链路本地/元数据地址、最多 5 次白名单内重定向、响应体上限（默认 2MB，可按来源配置）、超时与 429/5xx/网络错误重试（3 次尝试、退避）。
- **实时脚本** `scripts/live_crawl.py`：
  ```bash
  # 实时预览硬科技频道（不写库，自动把目录域名加入本次放行，仅用于公开源验证）
  .venv/bin/python scripts/live_crawl.py --channel hardtech --allow-catalog-hosts
  # 指定来源并按浏览器头抓取
  .venv/bin/python scripts/live_crawl.py --ids openai-news,arxiv-cs-ai,hf-daily-papers,hn-ai-stories --allow-catalog-hosts
  # 自定义请求头（不覆盖敏感头）
  .venv/bin/python scripts/live_crawl.py --ids nature --allow-catalog-hosts \
    --headers '{"Referer":"https://www.nature.com/","Accept-Language":"en-US,en;q=0.9"}'
  # 实时抓取并写入指定 scope（历史导入 suppress_delivery=true，不触发通知）
  FSR_DATABASE_URL=sqlite:///./data/fsr.sqlite3 \
    .venv/bin/python scripts/live_crawl.py --ingest --scope-id company --channel ai_dev --allow-catalog-hosts
  ```
- 脚本内置域名限速：`export.arxiv.org` 3.5s/请求、`api.github.com` 1.2s/请求、`nature.com` 1s/请求、`hn.algolia.com` 0.5s/请求；并发默认 4（可 `--workers` 1–8）。`--ingest` 先导入目录来源，再逐源 `fetch_text` → 解析 → `ingest_items(historical=True, suppress_delivery=True)`，不产生通知/投递。
- **实测结果（2026-12-30）**：
  - 硬科技频道前 12 个实时抓取：9 成功（IEEE Robotics 30 条、Robot Report 15 条、EE Times 10 条、Tom’s Hardware 50 条、Quantum Computing Report 10 条、arXiv quant-ph 30 条、Quanta 5 条、Phys.org 30 条、Nature 75 条），3 个在并发下遇瞬时 TLS EOF（arXiv cs.RO、arXiv cs.AR、SemiEngineering）；采集器已增加 3 次尝试与退避，单源重试实测可成功。
  - 额外实测通过：Nature RSS 1.0（75 条）、GitHub Search（10 条）、Remotive（10 条）、Remote OK（100 条）、Greenhouse Anthropic（735 条）、arXiv cs.RO（5 条）、Arbeitnow（大响应 & 6MB 上限配置）等。
  - 解析器测试覆盖 RSS 1.0/Atom/GitHub Search/Greenhouse/Arbeitnow/浏览器请求头与敏感头过滤。

## 8. 接入建议与注意事项

1. **优先级**：官方公告/研究元数据/Release Notes 作为一手证据；媒体与社区默认 `link_only` 或 `excerpt`，只作发现与补充；AI 生成摘要不得把 `link_only` 或未核实传闻写成事实。
2. **许可**：只保存允许的元数据/摘要/链接；`link_only` 不进入摘要、向量、模型输入与导出正文；全文导出需 `licensed_full` 或明确授权。arXiv 服从其 API 使用条款；期刊/媒体/招聘 API 遵守各自 Terms 与署名/链接要求。
3. **反滥用边界**：不绕过登录、验证码、付费墙、Cloudflare/风控；不伪造登录 Cookie；浏览器请求头仅用于正常公开内容访问；遇到 403/429 应退避、停用或申请授权，而不是不断升级绕过。仓库中的“伪造请求头”仅限常见 User-Agent/Accept/Referer 配置，不含鉴权凭证伪造。
4. **发现到生产**：先 `live_crawl --ids <id> --allow-catalog-hosts` 试取确认，再 `import_source_catalog --channel ...` 写入 DB、配置 `FSR_ALLOWED_OUTBOUND_HOSTS` 白名单；首轮/回补默认抑制通知，交管理员确认后再启用规则。
5. **仍未覆盖**：Reddit OAuth、X 官方 API、GitHub 认证 GraphQL、OpenAlex 专用字段、付费融资/招聘数据源、企业官网价格页批量差异与 PDF 全文/向量化；需后续授权与适配器开发。


## 9. 外部参考与本次抄录范围（2026-12-31）

本次联网检索同类项目/媒体的信息源与分类体系，仅提取来源名称、URL、分类法与筛选原则并逐条复测 RSS/Atom，不复制大段原文：

- [Awesome AI News Sources（中文，biletian，CC0）](https://github.com/biletian/awesome-ai-news-sources-zh)：203 个全球 AI 一手信源，分为官方博客/模型厂商、X 账号、中文媒体、英文媒体、Newsletter、研究/论文、开源/工具、社区聚合、播客/视频、政策监管；据此新增来源类型 `category` 与 Newsletter/中文媒体/研究/政策等来源。其列出的 X 账号、播客/视频、需登录/无 RSS 网站没有硬塞进 RSS 目录。
- [Awesome AI Newsletters（alternbits）](https://github.com/alternbits/awesome-ai-newsletters)：按 General / AI Tools / Prompts / AI Jobs / Professionals / Policy 分类的 Newsletter 清单；用于补充 Newsletter 候选并区分大众工具型（默认关闭）与技术/研究型（精选启用）。
- [The Morning Science — Our Sources](https://themorning.science/sources)：按 Space、Physics、Life、Medicine、Earth & Climate、Mind、Computing、Science & Society 组织 248 个公开 RSS/Atom，并明确来源门槛（面向专业读者、原创报道/官方公告/一手实践、规律更新、无需登录即可阅读；摘要/榜单/社区源降权）；据此新增 `space`、`physics`、`materials`、`medicine`、`earth_climate` 子类并补入 ESA、Science、Science News、Nature 系列、BioPharma Dive、Carbon Brief、Heatmap 等。
- [Zapier — The best AI newsletters](https://zapier.com/blog/best-ai-newsletters/) 与 [Exploding Topics — Top 19 AI Newsletters](https://explodingtopics.com/blog/ai-newsletters)：用于核对 AI Newsletter 知名度与定位（The Rundown、Mindstream、AI Breakfast、Ben’s Bites、TLDR AI、Superhuman、The Neuron、AlphaSignal、Last Week in AI、The Batch 等）；无公开 RSS 或页面解析失败的来源（The Batch、Superhuman、Epoch AI、METR 大体积 feed 等）未强行纳入。
- [Crosswalk — Best startup funding newsletters](https://crosswalk.to/newsletters/best-startup-funding-newsletters)：用于补充创投/融资来源（Sifted、Tech.eu、Tech in Asia、StrictlyVC、Upstarts、The Big Deal、AlleyWatch 等）；Axios Pro Rata/Term Sheet/PitchBook/CB Insights 等无可用 RSS 或需登录的未纳入。
- 每个新增来源均在本机用真实 HTTP 请求验证（2026-12-31），记录 HTTP 200、可解析条目数与样例标题；解析失败、403/404、内容非 RSS 的候选未加入。旧版目录里的 `ai_dev/hardtech/industry/product_business` 等 `category` 取值已统一整理为上述 11 类（例如 arXiv→research、GitHub Releases→opensource、NASA→lab、PR Newswire→press_release、招聘 API→jobs、政策机构→policy），并由测试断言全部来源只能使用合法类型。`qualityPolicy.reviewCriteria` 固化了专业读者、一手来源、规律更新、无需登录与聚合源降权原则。
