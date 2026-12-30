# 使用指南

本文档补充 README 中的配置、来源、投递与运维细节。部署到服务器见[部署文档](deployment.md)。

## 首次登录与账号

首次启动会自动创建管理员账号：

- 配置了 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 时按其创建；
- 未配置 `ADMIN_PASSWORD` 时生成随机密码，并打印在启动日志中；
- 仅在用户表为空时创建，不会覆盖已有账号。

所有页面都需要登录：

| 入口 | 说明 |
| --- | --- |
| `/login` | 登录页；管理员登录后进入管理台，普通用户进入 `/portal` |
| `/portal` | 普通用户端：浏览消息、搜索、平台分类筛选、分页、微信绑定与推送设置 |
| `/settings` → 用户 | 管理员创建/删除用户、重置密码；首个管理员由环境变量种子创建 |
| `/settings` → 登录配置 | 配置钉钉扫码登录（AppKey / AppSecret / 可选 CorpId） |

### 钉钉扫码登录

- 在 `/settings` → 登录配置填写钉钉企业内部应用的 AppKey / AppSecret，保存后只回显 AppSecret 末 4 位。
- 钉钉后台需登记重定向 URL `<站点地址>/auth/dingtalk/callback`，并开通「通讯录个人信息读权限」。
- 未配置或未启用时，登录页不显示钉钉入口，`/auth/dingtalk/*` 一律拒绝。
- 首次扫码登录自动创建普通用户，按 unionId 映射；配置 CorpId 后走企业专属登录，仅本企业成员可扫码。

## 配置

运行时配置来自 `.env`（模板 `.env.example`）与 Web 控制台。`npm run setup` 会在 `.env` 不存在时自动创建，不会覆盖已有文件。

配置优先级：

```text
Web 控制台 SQLite 配置 > .env 默认值 > 空值
```

### 常用环境变量

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `SQLITE_PATH` | `.data/ai-news-monitor.sqlite` | SQLite 文件路径 |
| `HOST` | `0.0.0.0` | 服务监听地址 |
| `PORT` | `3000` | 服务端口 |
| `REDIS_URL` | `redis://127.0.0.1:1` | 仅用于 `/ready` 就绪检查，核心功能不强依赖 |
| `FEISHU_WEBHOOK_URL` | 空 | 可选的飞书启动种子，推荐在管理台配置 |
| `ADMIN_USERNAME` | `admin` | 首个管理员用户名，仅在用户表为空时生效 |
| `ADMIN_PASSWORD` | 随机生成 | 首个管理员密码，未配置时打印在启动日志 |
| `POLL_INTERVAL_SECONDS` | `300` | 轮询间隔（秒）；管理台按分钟配置 |
| `FETCH_LIMIT_PER_ACCOUNT` | `5` | 每个来源单次抓取数量 |
| `EXCLUDE_REPLIES` | `true` | 默认排除回复 |
| `EXCLUDE_REPOSTS` | `true` | 默认排除转发 |
| `X_SOURCE_MODE` | `browser` | `browser`（默认）或 `api` |
| `X_BROWSER_PROXY_URL` | 空 | 浏览器抓取代理，支持 `http://`、`https://`、`socks5://` |
| `RSS_PROXY_URL` | 空 | RSS 抓取代理，仅支持 `http://`、`https://` |
| `WATCH_ACCOUNTS_SOURCE` | `database` | 启动种子来源；监听源以 SQLite 为准 |

真实的 Webhook、代理认证信息、Token、Cookie 和浏览器 profile 不应提交到 Git，也不会写入日志。

### X 数据源

默认使用浏览器模式，通过 Playwright 访问公开页面。`X_SOURCE_MODE=browser|api` 只能通过 `.env` 配置，修改后需重启服务生效；管理台只读展示当前模式，不提供切换入口。

```dotenv
# 浏览器模式（默认）
X_SOURCE_MODE=browser
X_BROWSER_PROXY_URL=http://127.0.0.1:7890

# API 模式
X_SOURCE_MODE=api
X_API_BASE_URL=https://api.x.com
X_API_BEARER_TOKEN=replace-with-real-token
```

`/settings` → `X 数据源` 显示当前模式、浏览器入口、浏览器档案目录与代理预览/来源等只读运行摘要，提供浏览器代理配置/清除与匿名抓取测试。浏览器代理保存到 SQLite 后覆盖 `.env` 默认值，清空后回退 `.env`；匿名抓取测试仅在浏览器模式下可用，使用临时 profile 访问指定公开账号，不使用账号密码。

浏览器模式使用相关 profile 目录（默认 `.x-browser-public-profile/`，可通过 `X_BROWSER_USER_DATA_DIR` 覆盖）持久化运行数据，请勿提交该目录。

### RSS 代理

RSS 抓取支持 `http://` 与 `https://` 代理，不支持 `socks5://`。可在 `/settings` → `RSS 源` 保存，或通过 `.env` 配置：

```dotenv
RSS_PROXY_URL=http://127.0.0.1:7890
```

### 建议配置顺序

| 步骤 | 位置 | 做什么 |
| --- | --- | --- |
| 1 | `/settings` → `投递通道` | 添加飞书 / 企业微信 / 钉钉 / Bark / 通用 Webhook 通道并测试发送 |
| 2 | `/settings` → `X 数据源` | 配置代理或运行匿名抓取测试 |
| 3 | `/accounts` | 添加 X 账号、RSS 源或官方博客；也可以用内置主题包批量导入 |
| 4 | `/` | 手动触发轮询和发送，确认链路可用 |

## 监听源

### 支持类型

在 `/accounts` 页面可以直接添加 X 账号、RSS 源，或按来源类型添加：

| 类型 | 输入 | 生成地址 / 解析方式 |
| --- | --- | --- |
| X 账号 | `@handle` 或用户名 | 按 X 浏览器 / API 模式抓取 |
| RSS / 播客 | feed URL | 原样抓取解析 |
| YouTube 频道 | `@handle`、频道链接或频道 ID | `youtube.com/feeds/videos.xml?channel_id=...`（服务端解析） |
| Reddit 子版块 | 子版块名 + 排序 | `reddit.com/r/<name>/<sort>/.rss` |
| arXiv | 分类（cs.AI / cs.CL / cs.CV / cs.LG / cs.RO / stat.ML） | `export.arxiv.org/rss/<category>` |
| Hacker News | 首页 / 最新 / 按分数 | `hnrss.org/...` |
| Product Hunt | 无需输入 | `producthunt.com/feed` |
| HF Daily Papers | 无需输入 | `huggingface.co/api/daily_papers`（JSON API） |
| Anthropic / AI2 / Moonshot | 无需输入 | 服务端解析官方新闻/博客页面 |
| Meta AI / xAI | 无需输入 | 无头浏览器渲染后解析 |
| GitHub 热门仓库 | 周期 + 可选语言 | `github.com/trending[/<lang>]?since=...`（服务端解析） |
| GitHub 仓库发布 / 用户动态 | `owner/repo` 或用户名 | GitHub 原生 Atom |

YouTube 解析和 GitHub 页面抓取复用「RSS 源」页签的代理配置。

### 基线与去重

- 新添加的文章型来源首轮只锚定最新 1 条，不入库、不推送；之后只收录比基准更新的内容。
- 榜单型来源（GitHub Trending、HF Daily Papers）是例外：首轮全量入库但不推送，之后只有新进入榜单的条目才推送。
- 每个条目生成稳定 ID 和去重键，重复轮询不会重复入库或重复推送。
- 删除监听源会连同其消息与投递记录一并删除；重新添加后按新源重新锚定基准。
- 内置来源清单只作为种子数据，初始化后不会自动添加监听源。

### 主题包

主题包（Source Pack）是「名称 + 描述 + 一组监听源」的管理单元，用来降低来源多、逐个勾选的成本。

- **内置主题包**：首次启动会幂等创建「论文包」「AI 包」「机器人包」「脑机包」「融资包」。旧版本的「AI 消息」包会自动改名为「论文包」，成员和 id 保留。
- **种子行为**：内置包会确保种子源存在，并补挂缺失成员；YouTube 解析失败只跳过该源，下次启动重试，不阻塞服务。管理员从内置包删除的种子成员，重启后会被补回；管理员自建包不受影响。
- **管理入口**：`/accounts` → `主题包`，支持新建/编辑、成员多选、排序、启用/停用与删除；删除时会提示受影响用户数，并清理用户选择中的该包引用。
- **用户端语义**：`/portal` 的接收源支持「全部接收 / 按主题包 / 自定义」。按包订阅会自动纳入包内后续新增的源；停用包保留用户选择但暂停投递；空包置灰；自定义模式保留逐源勾选，取消最后一个源会回到全部接收。
- **投递过滤**：存在 `packIds` 时按启用包成员的并集投递，解析为空则不推送；否则按自定义 `sourceIds`；两者都没有时全部接收。

旧的「监听组合」面板与 API 已由主题包取代，`SOURCE_GROUPS` 仅保留作为首启种子数据。

## 投递通道

在 `/settings` → `投递通道` 添加和测试：

| 渠道 | 说明 | 需要的配置 |
| --- | --- | --- |
| 飞书机器人 | 群自定义机器人 Webhook | Webhook URL |
| 企业微信机器人 | 群机器人 Webhook（markdown） | Webhook URL |
| 钉钉机器人 | 群机器人 Webhook（markdown） | Webhook URL；加签时填密钥 |
| Bark | iOS 推送 | 完整推送地址 `https://api.day.app/<deviceKey>` |
| 通用 Webhook | POST JSON（author / title / url / postedAt / text） | Webhook URL |
| 微信（ClawBot） | 通过内置轻量桥推送到个人微信 | 可选目标会话，默认发到最近登记的会话 |

新消息会按订阅规则投递到所有匹配的启用通道。网络错误和 5xx 可重试，业务码错误不重试。`.env` 中的 `FEISHU_WEBHOOK_URL` 只是启动种子，SQLite 中已有配置时不会被覆盖。删除投递通道会物理删除该通道配置，进行中的投递事件标记为 `dead`，历史投递事件保留。

## 微信推送

微信官方为 AI 智能体提供了 ClawBot 插件通道（扫码绑定，不是第三方 hook）。项目内置独立轻量桥 `wechat-bridge/`，复用腾讯官方插件的登录与发送协议，不需要安装 OpenClaw。

### 使用步骤

```bash
npm run wechat:install   # 首次安装桥依赖
npm run local            # 启动雷达，主服务会自动托管微信桥
```

1. 打开 `/settings` → `微信`，点击「扫码登录」，用手机微信扫描二维码；
2. 如果微信提示输入数字，在页面提交；
3. 登录成功后，在微信里给 ClawBot 发一条消息，用于登记会话目标；
4. 点击「测试发送」确认收到消息。绑定完成后该微信号默认接收推送。

### 用户端行为

- `/portal` 顶部有「消息」和「微信推送」两个页签；消息页支持搜索、平台分类筛选和数字分页。
- 微信推送页支持绑定/解绑、夜间静默、按源或主题包过滤、推送额度进度。
- 每个用户只能绑定一个微信号；更换时需要先解绑。
- 多账号场景下，每个微信号分别扫码绑定，可在微信页签查看和删除。

### 会话限制

ClawBot 是被动会话协议，机器人不能主动发起对话：

- 绑定后或长时间未互动时，需要用户给 ClawBot 发送任意消息，推送才能到达；
- 微信侧限制 24 小时未互动会话凭证失效，24 小时内主动推送有额度限制（社区实测约 10 条）；
- 桥会缓存收到消息时的 `context_token` 并用于后续发送；会话失效时发送会明确失败且不重试，需要重新发消息或重新扫码；
- 每条微信推送底部带额度提示，达到上限时提示发送消息重置。

## 订阅规则

在 `/settings` → `订阅规则` 配置关键词规则：

- 帖子始终入库，但只有命中任一启用规则的帖子才创建投递事件；没有启用规则时保持全量推送。
- 包含词支持「任一命中」和「全部命中」；排除词优先。
- 每条规则可以选择生效通道；不勾选表示对所有通道生效，多条规则命中的通道取并集。
- 主题包与自定义来源过滤在订阅规则之外仍然生效。

## 数据与 Feed

### 帖子导出

管理台「消息内容」支持按当前筛选导出 CSV / JSON。CSV 带 UTF-8 BOM，可直接用 Excel 打开。

### 数据保留

`/settings` → `数据与备份` 可设置保留天数（0 表示关闭）。清理随轮询每日执行一次，也可手动「立即清理」。

### 备份与恢复

`/settings` → `数据与备份` 可创建、下载、删除备份，使用 SQLite `VACUUM INTO` 生成一致性快照，默认保留最近 10 份。

恢复前需停止服务：

```bash
npm run db:restore -- .data/backups/backup-20260917-143646.sqlite
```

脚本会校验备份文件、检测服务是否仍在运行，并在替换前把当前数据库另存为快照。加 `--check` 只做校验。

### 运行日志

`/logs` 展示当前进程最近 500 条日志，支持级别筛选和自动刷新；日志只存在内存，重启后清空。

### 本地 Feed

外部阅读工具可直接订阅，无需鉴权：

| 地址 | 格式 |
| --- | --- |
| `/feed.xml` | RSS 2.0 |
| `/feed.json` | JSON Feed 1.1 |

参数：`?limit=50`（默认 50，最大 200）；`?matched=1` 只输出命中启用订阅规则的内容。

## 常见问题

### `npm run setup` 失败

`npm run setup` 会在任一步失败时立即停止。先看原始错误，再检查网络、权限、文件占用或安全软件拦截。国内网络可尝试指定镜像：

```bash
NPM_REGISTRY=https://registry.npmmirror.com/ npm run setup
```

### Playwright Chromium 下载失败

单独重试：

```bash
npm run playwright:install
```

服务器网络较差时，先确保能访问 Playwright 下载源，或配置系统代理后重试。

### `/ready` 返回 Redis 不可用

不影响日常使用。`/health` 和管理台可以正常工作；`/ready` 是依赖就绪检查，默认 Redis 不存在时会返回 `503 DEPENDENCY_UNREADY`。

### 新增 X 账号失败

先到 `/settings` → `X 数据源` 做匿名抓取测试。如果提示网络或代理错误，优先修复代理；如果提示需要登录，说明当前 X 访问策略要求登录态或公开页面不可读。

### 新增 RSS 源失败

按提示区分：源不存在（404/410）、网络请求失败、内容无法解析（不是 RSS/Atom XML）、URL 无效（必须是 http/https 绝对地址）。单个源失败不会影响其它源。

### 没有收到推送

检查 `/settings` → `投递通道` 是否至少有一个启用通道、测试发送是否成功、`/delivery-events` 中的状态和错误；首次接入来源只建立基线，不补发历史。微信推送还需要先给 ClawBot 发消息激活会话。
