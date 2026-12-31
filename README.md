# Frontier-Signal-Radar

**English** | [简体中文](README.zh-CN.md)

<p align="center">
  <img src="docs/assets/banner.svg" alt="Frontier-Signal-Radar — self-hosted AI frontier intelligence platform" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-087354.svg" alt="License: MIT"></a>
  <a href="apps/api/requirements.txt"><img src="https://img.shields.io/badge/API-FastAPI%20%7C%20SQLAlchemy%20%7C%20Celery-0958C7.svg" alt="API stack: FastAPI, SQLAlchemy, Celery (see apps/api/requirements.txt)"></a>
  <a href="apps/web/package.json"><img src="https://img.shields.io/badge/Web-Next.js%20%7C%20React-142338.svg" alt="Web stack: Next.js, React (see apps/web/package.json)"></a>
  <a href=".github/workflows/ci.yml"><img src="https://img.shields.io/badge/CI-GitHub%20Actions-444444.svg" alt="CI: GitHub Actions workflow"></a>
</p>

Frontier-Signal-Radar (FSR) is a self-hostable AI frontier intelligence platform. It turns public signals from feeds, APIs, pages and human submissions into verifiable events with versioned evidence, then helps a team answer four questions in about three minutes: **what changed today, where is the evidence, how does it affect our work, and who is following up?**

The platform is built for teams and researchers who want to run it on their own infrastructure: Next.js + React + beui on the frontend, FastAPI + SQLAlchemy on the backend, PostgreSQL 16 + Redis 7 + Celery worker/beat in production. External models, notification channels and SSO are optional integrations. When they are not configured, the product says so and keeps the local workflow usable — it never fakes a successful call, delivery or sign-in.

Further reading: [Product understanding](docs/product-understanding.md) · [Detailed product design](docs/product-design.md) · [Architecture](docs/architecture.md) · [Model integration](docs/model-integration.md) · [Source research](docs/source-research.md) · [Deployment](docs/deployment.md) · [Operations](docs/operations.md) · [Acceptance status](docs/acceptance-status.md).

## Features

| ID | Capability | What you get |
| --- | --- | --- |
| F01 | Organization, sign-in, permissions | Local accounts, sessions/CSRF, scopes and classification, explicit deny, audit; optional SSO as a configuration boundary |
| F02 | Sources, source packs, collection | RSS/JSON API/page-diff/manual adapters, dry-run preview, first-run window, health and backoff, manual backfill |
| F03 | Normalization, translation, summaries | Content fingerprints, revisions, license levels (`link_only`/`excerpt`/`licensed_full`), offline extraction and validation |
| F04 | Cross-source events and corrections | Merge/split mappings, evidence stances, disputes, revisions, reproducible importance scoring |
| F05 | Today workspace and feed | Scoped briefing, explainable recommendations, unread/update cues, event and post streams |
| F06 | Search and personal workspace | Query syntax, saved views, collections, reading history, preferences, permission-filtered results |
| F07 | Topics, companies, competitors | Aliases, topic include/exclude, competitor monitors, comparable-value checks, missing data shown as unknown |
| F08 | Trend radar | Recomputable windows, coverage gates, change rates, acceleration signals, chart with data-table fallback |
| F09 | Company/team impact analysis | Versioned profiles scoped to a team; conditional hypotheses that never overwrite global summaries |
| F10 | Cited research Q&A | Scope-limited retrieval, evidence citations, explicit refusal without evidence, private history, budget guards |
| F11 | Rules and notifications | Whitelisted predicates, 7-day side-effect-free preview, quiet hours, quotas, deduplicated delivery ledger, receipts |
| F12 | Collaboration and tasks | Scoped comments, mentions, task state machine with optimistic claims, conclusions and audit history |
| F13 | Briefings and reports | Templates, drafts, review by a different person, immutable published editions, corrections, watermarked exports |
| F14 | Governance and operations | Review queue, sanitized audit, run center, model usage/budget, backup records, restore-drill records, usage stats |
| F15 | Operations and continuity | Docker Compose stack, Nginx, migrations, CI, verification scripts, degraded-mode behavior and recovery runbooks |

## Quick start (Docker Compose)

Prerequisites: Docker Engine 24+ and Docker Compose v2 with BuildKit (recommended 2.24+).

```bash
cp infra/.env.example infra/.env
# Edit infra/.env: replace FSR_SECRET_KEY and POSTGRES_PASSWORD; keep FSR_DEMO_DATA=0.
docker compose -f infra/docker-compose.yml up -d --build
docker compose -f infra/docker-compose.yml ps

# Create the first administrator (you will be prompted for a password; nothing is printed or logged)
docker compose -f infra/docker-compose.yml exec api \
  python scripts/create_admin.py --email admin@frontier.local
```

Success signs: `postgres`, `redis`, `api`, `worker`, `beat`, `web` and `nginx` are running, services with health checks are `healthy`, and opening <http://localhost:8080> shows the sign-in page. `curl -fsS http://localhost:8080/health` returns the API health response. The API container runs `alembic upgrade head` on startup; no manual migration step is needed for Compose.

**Demo data (explicit opt-in, never in production).** Demo data is off by default. Enable it either with `FSR_DEMO_DATA=1` or through the runtime center's `features.demoData` database policy; the database policy takes effect on the next startup/seed. To explore the fictional 白桦云 / 云舟 scenario:

```bash
docker compose -f infra/docker-compose.yml exec -e FSR_DEMO_DATA=1 api \
  python scripts/seed_demo.py
```

When demo data is enabled, seven fictional demo accounts are created: `admin`, `auditor`, `employee`, `analyst`, `reviewer`, `lead`, `eng` at `frontier.local`, all with password `demo1234!`. See [docs/demo.md](docs/demo.md) for roles, the scenario and a guided demo path. Keep demo data off and do not run the seed script in production.

## Local development

```bash
python3 -m venv .venv
.venv/bin/pip install -r apps/api/requirements.txt
.venv/bin/alembic -c apps/api/alembic.ini upgrade head
.venv/bin/uvicorn app.main:app --app-dir apps/api --reload          # http://127.0.0.1:8000

npm ci --prefix apps/web
npm --prefix apps/web run dev                                       # http://127.0.0.1:3000
```

- Local defaults use SQLite (`./data/fsr.sqlite3`), the offline rules analyzer, no external fetch and no external channels. Create an administrator with `.venv/bin/python scripts/create_admin.py --email admin@frontier.local`; enable demo data with `FSR_DEMO_DATA=1 .venv/bin/python scripts/seed_demo.py` or the runtime-center `features.demoData` policy.
- Or start both processes with `bash scripts/dev-up.sh`.
- Python 3.9+ is supported locally; the container images use Python 3.11. If a local Python links against LibreSSL and lacks `hashlib.scrypt`, the backend falls back to PBKDF2-SHA256.

## Configuration

All settings live in [`infra/.env.example`](infra/.env.example) (Chinese comments) and are read through `FSR_*` environment variables:

- **Required for production:** `FSR_ENV=production`, a strong random `FSR_SECRET_KEY`, a strong `POSTGRES_PASSWORD`, `FSR_DEMO_DATA=0`, `FSR_ALLOW_DEFAULT_ADMIN=0`, real CORS origins and an explicit outbound allowlist (`FSR_ALLOWED_OUTBOUND_HOSTS`, empty blocks all external fetches).
- **Explicitly unavailable when unconfigured:** external models, external notification channels, enterprise SSO and LDAP are off by default. A real OpenAI-compatible model gateway is implemented and live-verified with credential references; failures, exhausted budgets or failed validation explicitly degrade to `offline-rules`. External notification adapters support Feishu, WeCom, DingTalk (signed), Bark, generic webhook and SMTP email, and require the channel to be approved, enabled, `FSR_EXTERNAL_DELIVERY_ENABLED=true`, runtime `outbound.externalDeliveryEnabled=true` and an allowlisted host. Credentials use `env:`/`dsh:`/`file:` references; delivery success is never faked. OIDC authorization code + PKCE login and LDAP enterprise directory sync are implemented (credential references, group→scope membership/role mapping, leaver disablement and empty-directory protection); real enterprise IdP/LDAP/channel credentials still require deployment-environment validation. AC-53 fixed evaluation cases, prompt-template comparison, activation gates and rollback are available through the admin API and `scripts/evaluate_models.py`.
- **Secrets:** never commit `infra/.env`, real credentials or webhook URLs. Audit and worker logs store counts and statuses only.

See [Deployment](docs/deployment.md) for Nginx routing, TLS, migrations, admin bootstrap, backups/restores, upgrades and rollback, and [Operations](docs/operations.md) for monitoring thresholds, retention and degraded-mode runbooks.

## Documentation

- [Product understanding](docs/product-understanding.md) — positioning, users, scope, non-goals
- [Detailed product design](docs/product-design.md) — all four content channels, 25 page/admin modules, flows, permissions, rules, API/implementation mapping and current gaps
- [Site structure](docs/site-structure.md) — routes, page behavior, visual and accessibility rules
- [Data relationships](docs/data-relationships.md) — domain model, permissions, scoring formulas
- [Service boundaries](docs/service-boundaries.md) — module responsibilities and processing contracts
- [Traceability](docs/traceability.md) — work packages, F01–F15 and AC-01–AC-57 mapping
- [Architecture](docs/architecture.md) — system design, module boundaries, runtime degradation, security boundaries
- [Model integration](docs/model-integration.md) — real OpenAI-compatible gateway, credential references, citation validation, live verification
- [Source research](docs/source-research.md) — verified feeds/APIs, rate limits/licensing, catalog and import workflow
- [Deployment](docs/deployment.md) — Compose, Nginx, production configuration, backups, upgrades, rollback
- [Operations](docs/operations.md) — metrics, alert thresholds, retention, drills, budget and incident runbooks
- [Acceptance status](docs/acceptance-status.md) — per-criterion status and actual verification evidence
- [Demo guide](docs/demo.md) — fictional scenario, accounts and demo path
- [Third-party notices](docs/third-party.md) — beui and dependency licenses

## Testing and acceptance status

```bash
.venv/bin/python -m pytest tests/api -q
npm --prefix apps/web run typecheck
npm --prefix apps/web run build
.venv/bin/python -m py_compile workers/*.py
docker compose -f infra/docker-compose.yml --env-file infra/.env.example config -q
bash scripts/verify.sh        # runs API tests, web typecheck/build, worker/shell syntax and compose config
```

Acceptance criteria AC-01–AC-57 are tracked individually in [docs/acceptance-status.md](docs/acceptance-status.md). Local verification passes: API pytest (238 tests across 27 test modules), frontend `typecheck`/`build` (including `/portal`), an empty-database Alembic upgrade, real PDF rendering, `bash scripts/verify.sh`, and the independent acceptance of the baseline (`spec-001`, PASS after rework). The real OpenAI-compatible model gateway has been verified live with a credential reference (see [Model integration](docs/model-integration.md)); secrets are never committed. This iteration delivered model-generated event analysis/impacts, six real external notification adapters with approval and delivery flow, report templates/schedules/HTML+PDF export, operations delivery and metrics APIs, OIDC authorization code + PKCE login with a real local HTTP IdP flow, LDAP enterprise directory sync, AC-53 fixed evaluation cases/template comparison/activation gates/rollback, and the corresponding report/ask/search/event/ops UI modules. **An isolated Compose stack was actually built and started locally**: PostgreSQL 16 (pgvector) migrations/seed, Redis/Celery real task delivery, TLS 1.2/1.3 with Secure cookies, real PDF export using system Chromium inside the image, channel approval and rule channel selection UI, source catalog and core-page browser smoke, 500k-post capacity checks and three-width/theme/keyboard regression all passed; a real `pg_dump` isolated restore and RPO/RTO drill was also executed (see Acceptance status). Real enterprise IdP/LDAP/channel credentials, AC-55 queue fault injection and production RPO/RTO still require deployment-environment validation. The source catalog was tightened from volume to signal: **135 sources with 63 curated defaults**. Primary official sources, curated paper/release sources, focused specialist media and policy institutions are enabled by default; 72 sources — broad Google News queries, Product Hunt, HN, GitHub Search, broad tech/science feeds, unfiltered arXiv feeds, job boards PR Newswire and browser-only pages — require explicit admin opt-in. Ingestion runs a quality gate (placeholder/too-short titles, promotional/coupon/PR spam, clickbait punctuation, malformed encoding, in-batch duplicate links) plus optional per-source include/exclude keyword filters. Every source has a source category (official lab/institution, media, Chinese media, newsletter/analysis, research, open-source/tool, community/aggregator, policy/standards, product, jobs and press-release wire) plus content `channel`, topic `subcategory`, and quality tier; every post/event exposes channel/subcategory/source tier and the feed can be filtered by channel. Re-importing catalog v3 pauses legacy active low-signal sources unless explicitly opted in; `includeWeb` only unlocks web_diff pages. Catalog and policy: [Source research](docs/source-research.md) and `packages/sources/catalog.json`; `scripts/live_crawl.py` supports browser-like headers and per-domain throttling.

## Project structure

```text
apps/api/              FastAPI app, SQLAlchemy models, services, routers, Alembic, seed
apps/web/              Next.js App Router UI, beui source components, API proxy route
workers/               Celery app, async jobs (sync-testable), task wrappers
packages/contracts/    analysis.schema.json, scenario.json, contract notes
infra/                 Dockerfiles, docker-compose.yml, nginx config, .env.example
scripts/               verify.sh, dev-up.sh, create_admin.py, seed_demo.py
tests/api/             API integration and acceptance tests
docs/                  Product, architecture, deployment, operations, acceptance, demo, notices
specs/ constitution/ .ai/   Agent workflow, specifications and decisions
```

## License

MIT — see [LICENSE](LICENSE).
