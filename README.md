# Message Radar

English | [简体中文](README.zh-CN.md)

<p align="center">
  <img src="./web/admin/public/brand/logo-mark.png" width="112" alt="Message Radar logo" />
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT" /></a>
  <a href="package.json"><img src="https://img.shields.io/badge/Node.js-%3E%3D20-3C873A" alt="Node.js >= 20" /></a>
  <a href="package.json"><img src="https://img.shields.io/badge/TypeScript-5.x-3178C6" alt="TypeScript 5" /></a>
  <a href="package.json"><img src="https://img.shields.io/badge/Vue-3-42B883" alt="Vue 3" /></a>
  <a href="package.json"><img src="https://img.shields.io/badge/Fastify-5-000000" alt="Fastify 5" /></a>
  <a href="package.json"><img src="https://img.shields.io/badge/Prisma-6-2D3748" alt="Prisma 6" /></a>
  <a href=".github/workflows/ci.yml"><img src="https://img.shields.io/badge/CI-GitHub%20Actions-2088FF" alt="CI: GitHub Actions" /></a>
</p>

Message Radar is a self-hosted monitor for public AI news sources. It polls X accounts, official blogs, RSS/Atom feeds, GitHub Trending, and Hugging Face Daily Papers, stores items in a local SQLite database, and delivers new items to Feishu, WeCom, DingTalk, Bark, generic webhooks, or personal WeChat through a built-in ClawBot bridge. A single service provides the admin console, the user portal, local feeds, exports, backups, and logs.

The project is local-first: SQLite is the only state store, no cloud database or Redis is required, and the dashboard and user portal are served by the same Node.js process. Detailed configuration, source, delivery, and troubleshooting notes are in the [usage guide](docs/usage.md) (Simplified Chinese); server deployment is covered in the [deployment guide](docs/deployment.md) (Simplified Chinese).

## Features

| Area | What it does |
| --- | --- |
| Multi-source monitoring | X accounts, official blogs (Anthropic, AI2, Moonshot, Meta AI, xAI), RSS/Atom, YouTube, Reddit, arXiv, Hacker News, Product Hunt, GitHub Trending/Releases/Activity, and HF Daily Papers |
| Baselines and deduplication | Article feeds anchor the latest item on first poll; ranking feeds import the first snapshot without notifying; stable IDs and dedupe keys keep repeated polls idempotent |
| Subscriptions | Admin-managed source packs, portal selection by pack/source/all, keyword subscription rules with per-channel targeting |
| Multi-channel delivery | Feishu, WeCom, DingTalk (signed), Bark, generic webhook, and WeChat (ClawBot) with retry, dead letters, quiet hours, and quota hints |
| Accounts and access | Session login, admin/user roles, per-user WeChat binding, optional DingTalk QR login |
| Local data | CSV/JSON post export, retention cleanup, SQLite backups/restore, in-memory run logs, RSS 2.0 and JSON Feed output |
| Operations | Single-process scheduler, runtime settings in SQLite, Docker/Compose/Caddy deployment workflow |

## Before you start

- **Node.js 20 or newer** and npm. The local workflow does not require Docker.
- `npm run setup` installs dependencies, generates the Prisma client, applies database migrations, and installs Playwright Chromium for browser-based sources. Network access to npm and the Playwright download source is required.
- Only public pages are accessed. The project does not bypass login, CAPTCHA, or platform risk controls, and does not store X passwords or upload cookies.

## Quick start

```bash
git clone https://github.com/shi-YangYang/Frontier-Signal-Radar.git
cd Frontier-Signal-Radar
npm run setup
npm run local
```

Open <http://127.0.0.1:3000/>. You should see the login page; after signing in as an administrator, the dashboard is available at `/` and the user portal at `/portal`.

`npm run setup` creates `.env` from `.env.example` when missing (never overwriting an existing file), installs dependencies, runs `prisma generate` and `prisma migrate deploy`, and installs Chromium. `npm run local` regenerates the Prisma client, applies migrations, builds the backend and frontend, and starts the server.

On first start the service creates an administrator account. Set `ADMIN_USERNAME` / `ADMIN_PASSWORD` in `.env` to choose the credentials; when `ADMIN_PASSWORD` is omitted, a random password is generated and printed in the startup log.

## Configuration

Runtime settings are stored in SQLite and can be changed in the admin console. Priority is:

```text
Web console (SQLite) > .env defaults > empty
```

Start from `.env.example`; never commit real webhook URLs, tokens, passwords, or browser profiles. The [usage guide](docs/usage.md) documents every common variable, including `SQLITE_PATH`, `HOST`, `PORT`, `X_SOURCE_MODE`, proxies, polling limits, and the optional X API mode.

## Usage and deployment guides

- [Usage guide](docs/usage.md) — configuration, source types, source packs, delivery channels, WeChat binding, subscription rules, data retention, backups, feeds, and troubleshooting (Simplified Chinese).
- [Deployment guide](docs/deployment.md) — server preparation, GitHub Actions CD, Docker Compose, Caddy HTTPS, backups, and rollback (Simplified Chinese).
- [Run logs and operations](docs/usage.md#数据与-feed) — retention, backups, exports, and local feeds.

## Development

```bash
npm run dev          # backend only (tsx watch); the frontend is not rebuilt automatically
npm run build        # backend tsc + frontend Vite build
npm run typecheck    # backend + admin type checks
npm run smoke:e2e    # end-to-end smoke test with local mocks (no real X/Feishu calls)
```

Project layout:

```text
AGENTS.md             Agent workflow and project rules
constitution/         Mission, roadmap, and tech stack
specs/                Spec template, history, and current specs
.ai/                  Decisions, workflows, prompts, and project rules
docs/                 Usage and deployment guides
deploy/               Docker Compose and Caddy configuration
prisma/               SQLite schema and migrations
scripts/              Setup, Prisma wrapper, restore, smoke, and concurrency tests
src/                  Fastify app, modules, and shared libraries
wechat-bridge/        Independent ClawBot bridge subprocess
web/admin/            Vue 3 admin console and user portal
```

The project follows spec-driven development. Read [AGENTS.md](AGENTS.md) for the full workflow, [specs/README.md](specs/README.md) for the spec lifecycle, and [.ai/decisions/decisions.md](.ai/decisions/decisions.md) for recorded decisions. Completed iterations are summarized in [specs/history.md](specs/history.md).

## License

MIT — see [LICENSE](LICENSE).
