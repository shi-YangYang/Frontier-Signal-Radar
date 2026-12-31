# Frontier Signal Radar

**English** | [简体中文](README.zh-CN.md)

<p align="center">
  <img src="docs/assets/banner.svg" alt="Frontier Signal Radar — self-hosted AI frontier intelligence platform" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-087354.svg" alt="License: MIT"></a>
  <a href="apps/api/requirements.txt"><img src="https://img.shields.io/badge/API-FastAPI%20%7C%20SQLAlchemy%20%7C%20Celery-0958C7.svg" alt="API stack: FastAPI, SQLAlchemy, Celery (see apps/api/requirements.txt)"></a>
  <a href="apps/web/package.json"><img src="https://img.shields.io/badge/Web-Next.js%20%7C%20React-142338.svg" alt="Web stack: Next.js, React (see apps/web/package.json)"></a>
  <a href=".github/workflows/ci.yml"><img src="https://img.shields.io/badge/CI-GitHub%20Actions-444444.svg" alt="CI: GitHub Actions workflow"></a>
</p>

Frontier Signal Radar (FSR) is a self-hosted AI frontier intelligence platform. It turns signals from feeds, APIs, public pages and human submissions into events with versioned evidence, helping teams answer four questions quickly: **what changed today, what is the evidence, how does it affect our work, and who is following up?**

It is built for teams and researchers who want control over their deployment and data. The frontend uses Next.js + React + beui, the backend uses FastAPI + SQLAlchemy, and the production stack runs PostgreSQL 16, Redis 7, Celery worker/beat and Nginx. External models, notification channels and enterprise SSO are optional integrations; when they are not configured, the UI says so and the local workflow remains usable.

Further reading: [Product understanding](docs/product-understanding.md) · [Architecture](docs/architecture.md) · [Source research](docs/source-research.md) · [Deployment](docs/deployment.md) · [Acceptance status](docs/acceptance-status.md).

## Quick start

Prerequisites: Docker Engine 24+, Docker Compose v2 and `make`; host port `8080` is used by default.

```bash
make up       # creates infra/.env with random local secrets on first run, builds and starts the full stack
make admin    # prompts for a password and creates the first administrator (default: admin@frontier.local)
```

Open <http://localhost:8080> and sign in with the administrator you just created. Use `make ps` to inspect services; `curl -fsS http://localhost:8080/health` should return the API health response. The healthy state is `postgres`, `redis`, `api`, `worker`, `beat`, `web` and `nginx` running, with services that define health checks reporting `healthy`. The API container runs database migrations on startup.

On first use, `make up` copies `infra/.env.example` to `infra/.env` and generates random values for `FSR_SECRET_KEY` and `POSTGRES_PASSWORD`. The file is ignored by Git. If an existing `.env` still contains placeholder secrets, `make up` stops and asks you to edit it first. For production, also follow the [Deployment guide](docs/deployment.md): set `FSR_ENV=production`, real secrets, CORS origins and the outbound allowlist, and keep `FSR_DEMO_DATA=0`.

Without `make`, create `infra/.env` from `infra/.env.example`, replace the secrets, then run `docker compose --env-file infra/.env -f infra/docker-compose.yml up -d --build`.

### Demo data

After the stack is running, opt in to the fictional 白桦云 / 云舟 scenario on a local or demo environment:

```bash
make demo
```

This creates seven fictional accounts: `admin`, `auditor`, `employee`, `analyst`, `reviewer`, `lead`, `eng` (`@frontier.local`, password `demo1234!`). See the [Demo guide](docs/demo.md) for roles and walkthroughs. Do not run this in production.

### Common commands

| Command | Purpose |
| --- | --- |
| `make up` | Create/validate `infra/.env`, build and start the Compose stack |
| `make admin EMAIL=you@example.com` | Create the first administrator; omit `EMAIL` to use the configured default |
| `make demo` | Seed fictional demo data |
| `make ps` / `make logs` / `make down` | Show status / follow logs / stop while keeping volumes |
| `make dev` | Host development mode: run API and Web without Docker |
| `make dev-docker` | Docker development mode: hot-reload API/Web on port 8080 |
| `make env` | Create and validate `infra/.env` without starting containers |
| `make help` | List all commands |

`make logs` follows `api worker beat` by default; use `make logs SERVICES="api web nginx"` for other services. For direct Compose control, use `docker compose --env-file infra/.env -f infra/docker-compose.yml <subcommand>`.

### Local development

Two mutually exclusive modes — run only one at a time.

**Option A — host processes (no Docker)**

Prerequisites: Python 3.9+, Node.js 20+ (CI uses 22), npm and `make`.

```bash
make install   # create .venv, install API dependencies and run npm ci
make dev       # migrate SQLite and start API :8000, Web :3000 and the local poller
```

Open <http://127.0.0.1:3000>. Local defaults use SQLite, the offline rules analyzer and a local poller; `make dev` starts API, Web and `scripts/dev_poller.py`, which polls due sources and prints fetch results (one batch every 30 seconds, up to 3 sources; set `FSR_DEV_POLL=0` to disable). If an FSR Docker stack is running, `make dev` stops it first and does not start Docker.

Create a local administrator or explicitly opt in to local demo data:

```bash
.venv/bin/python scripts/create_admin.py --email admin@frontier.local
FSR_DEMO_DATA=1 .venv/bin/python scripts/seed_demo.py
```

To run individual processes manually, see the [local development section of the Deployment guide](docs/deployment.md#11-纯本地开发不使用-docker).

**Option B — Docker dev stack (API/Web hot reload)**

```bash
make dev-docker   # build and start next dev + uvicorn --reload + PostgreSQL/Redis/Worker/Beat/Nginx
```

Open <http://localhost:8080>. Frontend and API source directories are mounted read-only for live reload; `worker` and `beat` poll sources automatically and must be restarted after their code changes. `make down` stops the stack and keeps volumes. This mode is mutually exclusive with `make dev`: if host dev processes are still running, `make dev-docker` tells you to stop them first, and it requires a running Docker daemon. Open the “消息轮询” page to see the current environment, poll history and newly received messages.

## Capabilities

- **Curated sources**: of 135 catalog sources, only **63 curated sources are enabled and polled by default**; the other 72 aggregators, broad feeds, job boards, press releases and browser-only pages require explicit admin opt-in. Sources are organized by 11 source categories, four content channels and topic subcategories. A pre-ingest quality gate rejects whole HTML documents, placeholder/too-short/malformed titles, promotional or press-release spam, clickbait punctuation, duplicate links and source-specific include/exclude terms. Catalog hosts are allowed for source fetching by default; custom sources still require the explicit outbound allowlist.
- **Fewer steps, messages first**: signing in lands on “全部消息”, which directly shows messages aggregated from every source and refreshes automatically every 15 seconds. The sidebar keeps only 聚合 (全部消息 / 搜索 / 来源状态) plus an admin-only 管理 group; research, collaboration and user-submission menus are no longer shown. The “来源状态” page shows the current environment (development/production), active sources, poll history and latest messages, with an optional manual trigger.
- **Events and evidence**: each newly ingested message automatically creates a pending event, initial revision and evidence link (missing events are backfilled at startup); content fingerprints and revisions, license levels (`link_only`/`excerpt`/`licensed_full`), merge/split mappings, evidence stances, disputes and reproducible importance scoring.
- **Research and analysis**: all-messages stream, event view, cited research Q&A, trend radar, topic/company/competitor monitoring and scope-limited impact analysis; insufficient evidence produces an explicit refusal or an unknown value.
- **Rules and delivery**: whitelisted predicates, a 7-day side-effect-free preview, quiet hours and quotas, in-app and external delivery ledgers, report templates/schedules, reviewed publication and watermarked HTML/PDF export.
- **Governance and operations**: organization/scope/classification permissions, sanitized audit, optional OIDC and LDAP, model budgets and usage, backup validation, restore drills, Prometheus metrics and degradation runbooks.

## Configuration

All settings are documented in [`infra/.env.example`](infra/.env.example) and read from `FSR_*` environment variables:

- **Required or changed for production**: `FSR_ENV=production`, a strong random `FSR_SECRET_KEY`, a strong `POSTGRES_PASSWORD`, `FSR_DEMO_DATA=0`, `FSR_ALLOW_DEFAULT_ADMIN=0` and real CORS origins. Catalog source hosts are allowed for fetching by default; custom sources must be added to `FSR_ALLOWED_OUTBOUND_HOSTS`. Set `FSR_ALLOW_CATALOG_HOSTS=false` to disable the catalog host auto-allow. With `FSR_AUTO_IMPORT_CATALOG=true` (default), curated default sources are imported into the default organization at startup; non-default sources need explicit admin opt-in.
- **Optional integrations**: external models, notification channels, OIDC login and LDAP sync are off by default. Credentials use `env:`/`dsh:`/`file:` references and never belong in Git. Real enterprise IdPs, LDAP tenants and notification credentials require deployment-environment validation.
- **Secrets**: never commit `infra/.env`, real credentials or webhook URLs; runtime logs and audit records keep counts and statuses only.

See the [Deployment guide](docs/deployment.md) for Nginx, TLS, migrations, admin bootstrap, backups/restores and upgrades, and the [Operations guide](docs/operations.md) for monitoring thresholds, retention and incident runbooks.

## Documentation

- [Product understanding](docs/product-understanding.md) — positioning, users, scope and non-goals
- [Detailed product design](docs/product-design.md) — pages, flows, permission matrix, rules and implementation mapping
- [Architecture](docs/architecture.md) — system design, module boundaries, degradation and security boundaries
- [Source research](docs/source-research.md) — source catalog, quality tiers, taxonomy and import workflow
- [Model integration](docs/model-integration.md) — OpenAI-compatible gateway, credential references, citation validation and evaluation
- [Deployment](docs/deployment.md) — Compose, Nginx, TLS, backups, upgrades and rollback
- [Operations](docs/operations.md) — metrics, alerts, retention, drills and runbooks
- [Acceptance status](docs/acceptance-status.md) — AC-01–AC-57 status and verification evidence
- [Demo guide](docs/demo.md) — fictional scenario, accounts and walkthrough
- [Third-party notices](docs/third-party.md) — beui and dependency licenses

## Verification and acceptance status

```bash
make test      # equivalent to bash scripts/verify.sh
```

Current local verification: API pytest **241 passed** across 28 test modules; Web typecheck/build, worker compilation, shell syntax and Compose config all pass. The isolated Compose stack was built and started; TLS, real PDF export, isolated `pg_dump` restore, 500k-post capacity and browser regression runs are recorded locally. See [Acceptance status](docs/acceptance-status.md) for per-criterion evidence and the remaining deployment-environment checks.

## Project structure

```text
apps/api/              FastAPI app, SQLAlchemy models, services, routers, Alembic, seed
apps/web/              Next.js App Router UI, beui source components, API proxy route
workers/               Celery app and async jobs (sync-testable)
packages/              contracts and the source catalog
infra/                 Dockerfiles, docker-compose.yml, Nginx config, .env.example
scripts/               stack.sh, dev-up.sh, verify.sh, admin/demo seeds, source and model tools
tests/api/             API integration and acceptance tests
docs/                  Product, architecture, deployment, operations, acceptance, demo and notices
specs/ constitution/ .ai/   Agent workflow, specifications and decisions
Makefile               Unified start, install and verification entry point
```

## License

MIT — see [LICENSE](LICENSE).
