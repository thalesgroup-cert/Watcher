# AGENTS.md

This file provides guidance to AI coding agents (Claude Code, Codex, Antigravity, …) when working with code in this repository.

## What is Watcher?

Watcher is an AI-powered cybersecurity threat detection and monitoring platform built by Thales Group CERT, packaged as a single Django project with a React (Vite-built, served by Django) frontend embedded in it. It continuously watches for threats targeting an organisation: trending CVEs and ransomware activity, RSS-fed CERT advisories, look-alike/typosquatted domains (DNS permutation + Certificate Transparency), data leaks across paste sites and code registries, and changes to monitored malicious/legitimate domains — then correlates, scores, and pushes the results into TheHive/MISP, Slack, Citadel, or email.

## Commands

### Deployment (from `deployment/`)

```bash
make init            # First-time setup: certs, network, config dirs
make up               # Start all services (netcheck + TLS refresh, then docker compose up -d)
make dev              # Development: + compose.dev.yaml — watcher built from the local sources and synced by `up --watch` (Gunicorn reload), `frontend` container running `npm run dev`; Ctrl+C then make down
make down             # Stop services (--remove-orphans)
make build            # Build Docker images
make pull             # Pull Docker images
make deploy           # netcheck + TLS refresh, then ./scripts/deploy.sh
make migrate          # Run Django DB migrations (./scripts/migrate.sh)
make back-test             # Django tests in the running watcher container (./scripts/test.sh; one app: make back-test APP=dns_finder); grants the MySQL user the test_ database
make docs             # Build the Zensical site in a python:3.12-slim-bookworm container (./scripts/docs.sh, compose_tools.yaml) -> Watcher/docs/site; make docs-serve on :8000
make front-build      # Frontend tsc + production build in a node:22-bookworm-slim container (./scripts/frontend.sh, compose_tools.yaml); front-lint: eslint
make front-test       # Cypress e2e in cypress/included (package-lock version), in the network of the watcher container; SPEC=, TIMEOUT=
make populate-db      # Seed sample data (./scripts/populate-db.sh)
make superuser        # Create Django admin user (./scripts/create-superuser.sh)
make create-certs     # Generate TLS certificates
make backup           # Backup the database (./scripts/backup-db.sh)
```

### Frontend (from `Watcher/`, or inside the `frontend` container of `make dev`; builds into `Watcher/Watcher/frontend/static/frontend/`)

```bash
npm run dev           # vite build --mode development --watch, served by Django via whitenoise
npm run build          # tsc --noEmit, then vite build (production)
npm run typecheck      # tsc --noEmit
npm run lint           # eslint .
npm run cypress:open   # Cypress e2e, interactive
npm run test:e2e       # Cypress e2e, headless
```

There is no separate frontend dev server — Vite builds one IIFE bundle (`main.js` + `main.css`, entry `src/index.tsx`) that Django serves itself (`frontend` app). After a build, compare the size of the local `main.js` with the one served on `/static/frontend/main.js` before judging a render: the container gets the file through `docker compose watch`.

Behaviour checks are the Cypress specs in `Watcher/cypress/e2e/*.cy.js` (fully mocked).

### Backend (from `Watcher/Watcher/`; with Docker, `make back-test` from `deployment/`)

```bash
python manage.py migrate
python manage.py test               # per-app tests.py (accounts, common, connectors, cyber_watch, data_leak, dns_finder, site_monitoring, threats_watcher, timeline)
python manage.py test <app_label>   # run a single app's tests
python manage.py createsuperuser
```

## Architecture

### Services (Docker Compose, assembled from `deployment/compose_*.yaml` + `deployment/docker-compose.yml`)

| Service | Role |
|---|---|
| `watcher` | Django app (served by Gunicorn on 9002, one worker with 16 threads because the in-process scheduler must run once; image `ghcr.io/thalesgroup-cert/watcher`) — runs the web UI/API *and* the in-process APScheduler jobs (see below); published on `127.0.0.1:${WATCHER_PORT}` (9020) only |
| `db_watcher` | MySQL 8.0 (`mysql_native_password` auth plugin required), data bind-mounted in `db_watcher/` at the repo root |
| `searxng` | Privacy-respecting metasearch engine, used by `data_leak` for paste/code-leak searches |
| `screenshotter` | Headless Chromium (Playwright) behind a tiny HTTP server (`screenshotter/`, image `ghcr.io/thalesgroup-cert/watcher-screenshotter`, published by the three Docker workflows), used by `site_monitoring` for the screenshots of the monitored pages. It runs the code of the pages it visits, so it has **its own network shared with `watcher` only** (no database, no other service), a read-only filesystem, no capability, limited memory, and refuses anything that is not a public http(s) address (`screenshotter/guard.py`, and `screenshotter/egress.py`, the proxy the browser leaves through, which checks each connection when it opens it: DNS rebinding, WebSockets). `SCREENSHOT_SERVICE_URL=""` on `watcher` switches the screenshots off; `SCREENSHOT_PROXY` makes the browser leave through a proxy. Part of the root `docker-compose.yml`, of `deployment/` and of the Helm chart (off by default there); built from `screenshotter/`, no published image yet |
| `certstream` | `0rickyy0/certstream-server-go` — Certificate Transparency stream consumed by `dns_finder` for real-time suspicious-domain detection |
| `llm` | Local AI: `ghcr.io/ggml-org/llama.cpp:server`, downloads its GGUF model (`LOCAL_LLM_HF_REPO`, Qwen2.5-0.5B by default, about 500 MB) into the `llm_models` volume at its first start |
| `traefik` (optional, `compose_reverse_proxy.yaml`) | TLS-terminating reverse proxy for the corporate domain |

All services share the external Docker network `${NETWORK_NAME}` (`watcher_net`, `${NETWORK_SUBNET}`, created by `scripts/check-network.sh`) and reach each other **by service name** (`db_watcher`, `searxng`, `certstream`, `screenshotter`, `llm`, `watcher`), which `compose_apps.yaml` already adds to `no_proxy`; `screenshotter` is only on the separate `screenshots` network, with `watcher`. The former root `docker-compose.yml` (fixed `10.10.10.x` IPs, port 9002, database in a named volume) has been removed: `deployment/` is the only Compose setup; `Watcher/README.md` ("Migrating from the root docker-compose.yml") moves an old instance's data with a `mysqldump`.

### Detection → notification flow

Every module follows the same shape: an APScheduler job in that app's `core.py` detects or fetches something (a new CVE/ransomware post, a DGA-matched or newly-certstream'd domain, a leaked credential, an RSS breaking-news item, a content/IP/MX drift on a monitored site, a UDRP status change) → creates/updates a model row → hands off to the `connectors` app for outbound delivery (a TheHive alert, a MISP object, a Slack/Citadel message, an email via the `smtp` connector) based on which connectors are configured and healthy → `timeline`'s middleware/signals log the event to the cross-module activity feed. There is no shared cross-app "Case"/job ledger tying these together — each app's `core.py` talks to `connectors` directly and independently, so a given detection's outbound deliveries are only traceable through that app's own models plus `timeline`, not a unified pipeline object.

### Scheduling model — no Celery

There is **no Celery/Redis** in this project. Each Django app that needs background jobs defines a `core.py` with a module-level `start_scheduler()` that creates an APScheduler `BackgroundScheduler` and registers cron/interval jobs; that function is called once at import time from the app's own `urls.py` (e.g. `common/urls.py` does `from .core import start_scheduler` then `start_scheduler()` at module scope). Because it's wired through URL-conf import, the schedulers start as a side effect of Django loading the URL root — not from `apps.py.ready()` — so don't assume moving scheduler code into `AppConfig.ready()` is a no-op refactor.

Representative jobs (see each app's `core.py` for the authoritative list):

| App | Jobs |
|---|---|
| `threats_watcher` | `main_watch` (RSS ingestion, every 30 min at :11 and :41; each title goes through the entity model once, kept in memory, with `NER_TORCH_THREADS` cores at most), `cleanup` (daily 08:00), `generate_weekly_summary` (AI weekly digest) |
| `dns_finder` | `main_dns_twist` (dnstwist permutation scan, every 2h), `main_certificate_transparency` (certstream consumer, every 1h) |
| `data_leak` | `main_data_leak` (SearxNG-driven leak search, every 5 min, one run at a time: a run longer than the cycle makes the next slots skipped and is reported in the log), `cleanup` (every 2h) |
| `site_monitoring` | `monitoring_check` (content/IP/MX diff via TLSH, every 15 min), `update_site_monitoring_rdap_data` (RDAP registrar and dates, every 15 min), `check_monitored_pages` (pages that are due, every 15 min) |
| `cyber_watch` | `fetch_latest_cves`, `fetch_ransomware_data`, `fetch_ransomlook_data` (all every 30 min), `fetch_kev` and `fetch_epss` (CISA exploited catalogue and FIRST EPSS scores, daily), `cleanup_old_data` (03:30: removes the CVEs and ransomware victims older than `CYBER_WATCH_*_RETENTION_DAYS`, never the exploited ones nor those a watch rule matched) |
| `common` | `cleanup_history` (03:50: removes the AI summaries older than `SUMMARY_RETENTION_DAYS`, but the latest of each kind, and the activity journal older than `TIMELINE_RETENTION_DAYS`), `update_legitimate_domains_rdap_data` (RDAP, every 30 min), `update_all_ssl_certificates` (6h), `check_udrp_statuses` (6h), `run_weekly_health_checks` (connector health, Monday 06:00) |

### Web server and logs

The image serves Watcher with **Gunicorn** (`gunicorn.conf.py`, started as `gunicorn watcher.wsgi:application`). It runs **one worker with 16 threads, on purpose**: the APScheduler jobs start inside the web process, so a second worker would run every job (and send every notification) twice; do not raise `workers` and do not use `--preload` (a fork drops the scheduler threads). `make dev` (`deployment/compose.dev.yaml`) sets `GUNICORN_RELOAD=1` and `WHITENOISE_AUTOREFRESH=1` so that `docker compose watch` reloads the code and serves a rebuilt bundle; `python manage.py runserver` remains fine for a run outside Docker.

Three kinds of log, kept apart:
- **Application log** — the `watcher.*` loggers (what Watcher detects, schedules and sends): console and `logs/<module>.log`. Each scheduled job ends with one `CRON TASK done: <job> - <counts> (<s>s)` line, and each notification with one `Notification <module> #<id> (<subject>): slack=ok, citadel=failed (…), thehive=ok, email=no recipients` line (WARNING when a channel failed). What happens to each domain or keyword is DEBUG.
- **Access log** — `logs/access.log`, written by `common/access_log.py`: `user ip METHOD /path status duration`. INFO for actions that change something and successful logins, WARNING for refused actions, failed logins, 401/403, ERROR for 5xx, DEBUG for reads of the API; `/static/` and the Docker health check are not logged. `ACCESS_LOG_CONSOLE=1` also prints it on the console.
- **Server log** — Gunicorn's own messages (start, stop, a worker that dies), on the console, prefixed `gunicorn:`. Its access log is off.

### Django Apps (`Watcher/Watcher/`)

| App | Responsibility |
|---|---|
| `watcher` | Project settings, root `urls.py`, WSGI entrypoint |
| `accounts` | Auth: local, LDAP (`django-auth-ldap`), OIDC/SSO (`mozilla-django-oidc`, PKCE, Knox token issuance) |
| `common` | Cross-cutting: legitimate domain registry, MISP export (`misp.py`), mail templates, RDAP/SSL/UDRP scheduled checks, connector health checks |
| `connectors` | Connector framework: registry/dispatch (`core.py`), encrypted credential storage, per-connector health checks; `contrib/` holds one module per integration — `thehive`, `misp`, `slack`, `citadel`, `smtp`, `searxng`, `certstream`, `ldap`, `oidc`, `mysql`, `cyberwatch_cve`, `cisa_kev`, `first_epss`, `ransomlook`, `ransomware_live`, `wipo_udrp`, and the AI connectors `openai`, `anthropic`, `gemini`, `ollama`, `generic_llm_provider` (shared health check in `contrib/common_llm.py`; one of them can be the default AI, `ConnectorOverride.is_default_llm`, and the others a ranked fallback, `ConnectorOverride.llm_fallback_order`) |
| `cyber_watch` | CVE (cve.circl.lu, flagged when exploited in the wild by the CISA catalogue and scored by FIRST EPSS) and ransomware (ransomware.live, ransomlook.io) intelligence fetch/correlation, keyword-based Watch Rules |
| `data_leak` | Leak detection across Pastebin, StackOverflow, GitHub/GitLab/Bitbucket, APKMirror, npm, etc., via SearxNG |
| `dns_finder` | Suspicious/typosquatted domain detection: dnstwist permutations + certstream-driven Certificate Transparency monitoring; `certstream_client.py` is the websocket consumer for the internal `certstream` service |
| `site_monitoring` | Malicious-domain surveillance (IP/MX/content-hash via TLSH, RDAP expiry) and UDRP case tracking (`udrp.py`); precise web pages (`MonitoredPage`/`PageVersion`, `check_monitored_pages` in `core.py`): extracted text, noise filtered, versions kept, diff, notified above a per-page threshold, and a screenshot kept with each version (`PageScreenshot`) |
| `threats_watcher` | RSS-fed threat news (CERT-FR, CERT-EU, US-CERT, ACSC, …), AI summarization/NER pipeline (`model_manager.py`, `summary_manager.py`) for weekly digests and breaking-news alerts; monitored keywords, each a single word or a rule of several words (AND / one of / exceptions, `match_rule` in `core.py`) matched against the collected articles |
| `llm_gateway` | The AI gateway: `LLMRouter` (`router.py`) calls the configured AI connectors through LiteLLM for the summaries: the default one first, then the ones ranked in the "AI fallback order" of the Connectors page (an AI joins it once its test succeeds and leaves it when it is paused, changed or fails a test; `FALLBACK_LLM_PROVIDER` only while none is ranked), then the local AI |
| `timeline` | Cross-module audit/activity timeline (`middleware.py` + `signals.py` capture events from the other apps) |
| `frontend` | Serves the built React/Vite bundle (`frontend/static/frontend/`) and its Django template/view |

### Frontend (`Watcher/Watcher/frontend/src`)

TypeScript, React 19 + react-router 8 (`HashRouter`, routes in `components/App.tsx`) + MUI v9 (`@mui/material`, `@mui/x-charts`) + TanStack Query (server data) + Zustand (session, bulk-action feedback, docked inspector), bundled by Vite straight into Django's static files — no separate frontend server or API proxy to configure. No Redux, no Bootstrap. Visualisations: `@visx/wordcloud` (word cloud), `react-force-graph-2d` + `d3-force` (graph of words linked by their articles). The world map and the globe (`ui/WorldMap.tsx`) are drawn with `d3-geo` + `topojson-client` over `world-atlas` (the 110 m outlines are in the bundle, the 50 m ones are a file fetched on zoom). Layout:

- `features/<module>/` — one folder per page (`types.ts`, `api.ts`, `hooks.ts`, `catalog.ts`, `<Module>Page.tsx`, `components/`): `overview` (home `/`: the week in one figure and the latest AI summary, a card per module, the latest detections, top vulnerabilities and trending words; the person chooses the blocks, kept in `profile.preferences.home.hidden`), `threatsWatcher` (`/threats_watcher`), `cyberWatch`, `dataLeak`, `dnsFinder`, `siteMonitoring`, `legitimateDomains`, `connectors`, plus `auth`, `timeline` (activity feed + object history), `bulk`, `exports`, `misp`, `pendingActions`, `config`.
- `ui/` — shared building blocks: `Page`/`PageHeader`, `DataTable`, `KpiCard`, `SideDrawer` (the object inspector: docked beside the list on wide screens, no backdrop), `SelectionBar`, `ConfirmDialog`, `EmptyState`, `Toast` (the floating messages, with a bar that empties while they stay), `charts` (validated palette, `ChartCard`, `RankedBars`).
- `layouts/AppShell.tsx` — the sidebar (icon rail that opens on hover, pin to keep it open, drawer on mobile); `/login` is a full page outside it.
- `lib/useUrlParams` — page state (tab, filters, sort, page, open object, dialog) lives in the URL; each tab of a page prefixes its own parameters.

Every page follows the same conventions: a `PageHeader` with tabs, a server-sorted `DataTable` whose rows open a docked `SideDrawer`, filters and the open object kept in the URL (each tab prefixes its own parameters), bulk actions through `SelectionBar`, and a `ConfirmDialog` before anything destructive.

### AI / ML

- **LLM gateway** (`llm_gateway`, LiteLLM): the weekly report, the breaking news and the summaries of a word are written by the AI connectors (OpenAI, Anthropic, Gemini, Ollama, any OpenAI-compatible service) as **HTML** (clusters by severity). Slack, Citadel and the e-mail parse that exact markup (`html_to_slack_attachments`, `html_to_citadel_html`, `clean_html_for_email` in `common/core.py`), so do not change it without them; the page shows it through `ui/SafeHtml.tsx`, which rebuilds it from a whitelist and never injects it. The local models below are the fallback.
- **Local AI** (`llm` container, llama.cpp, Qwen2.5-0.5B by default, or the GGUF model of `LOCAL_LLM_HF_REPO`, downloaded by itself at the first start): last connector of the `LLMRouter` chain (`local_llm`); `llm_gateway/local_ai.py` follows it and has the summaries written without AI written again.
- **`dslim/bert-base-NER`** — Named Entity Recognition for automatic CVE/threat-actor/IOC extraction from ingested RSS content (`threats_watcher/core.py:extract_entities_and_threats`).
- **TLSH** (`python-tlsh`) — fuzzy hashing to detect content drift on monitored sites, not a neural model but part of the same detection pipeline.

## Key Configuration Files

| File | Purpose |
|---|---|
| `deployment/.env` (from `deployment/.env.example`) | Everything Compose also needs: ports, image versions, network, `TZ`, `DB_*`, `SEARX_*`, `CA_PATH` (host certs dir), proxy settings, `LOCAL_LLM_*` |
| `.env` (repo root, from `.env.example`) | Django-only settings: `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `ALLOWED_HOSTS`, connectors, LDAP/OIDC, `DATA_LEAK_SEARX_URL`... Watcher has **no `settings.json`** — all runtime config is environment variables consumed directly in `watcher/settings.py` |
| `certstream-config.yaml` | Config for the bundled certstream-server-go instance |
| `Searx/searx/` | SearxNG instance config, mounted read-write into the `searxng` container |
| `deployment/Makefile` | All operational tasks (see Commands above) |
| `deployment/scripts/` | `init.sh`, `deploy.sh`, `migrate.sh`, `test.sh`, `docs.sh`, `frontend.sh`, `populate-db.sh`, `create-superuser.sh`, `backup-db.sh`, `check-network.sh`, `replace-tls.sh` |

The root `.env` is **not versioned** (it is gitignored): copy `.env.example` to `.env` and fill it in locally. `.env.example` lists every Django variable the code reads, with empty or dummy values; keep it in sync when a variable is added, and put Compose-only variables in `deployment/.env.example` instead (never in both).

## Full Local Dev Deployment — `/deploy-full-e2e`

Trigger phrase for this section: "deploy full e2e", "stand up the full stack", "redo the local deploy", `/deploy-full-e2e`. **Verified end-to-end on this machine** (Windows + Git Bash + Docker Desktop, no `make` installed — every command below run directly, no Makefile) — all 5 services came up healthy, migrations applied cleanly, a superuser and sample data were created, and the real React UI was confirmed served. Every gotcha below was actually hit, not inferred.

Assumes: Docker + Compose v2 (this machine: client 29.7.2 / compose plugin 5.5.1), commands run from `deployment/` unless noted. **On Windows/Git Bash, `make` is typically absent** — run the underlying commands shown under each step directly instead of via `make <target>`.

### 1. Two separate `.env` files — one owner per variable

Watcher reads config from **two different `.env` files at once**. `compose_apps.yaml`'s `watcher` service loads `env_file: [${WATCHER_PATH}/.env, ./.env]` — both merged into the container's environment, with the *second* file's values overriding the first on any shared key:

- **`Watcher/.env`** (repo root, sibling to this file) — the actual Django-level config read in `watcher/settings.py` and each app's `core.py`: `DJANGO_SECRET_KEY`, LDAP/OIDC, SMTP, Slack/Citadel/TheHive/MISP keys, CyberWatch feed URLs, etc. Its template is `.env.example` at the repo root.
- **`deployment/.env`** (from `deployment/.env.example`) — everything Compose also needs: ports, image versions, network, container names, `TZ`, `DB_*`, `SEARX_HOSTNAME`, `SEARX_COMMAND`, `CA_PATH` (host certs dir; `compose_apps.yaml` gives the container the CA bundle path instead), `HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY`. Never a Django setting.
- **The root `.env` also serves the quick trial and the manual install.** The quick trial is the `docker-compose.yml` of the repository root (published images, port 9002 on every interface, fixed `10.10.10.x` addresses, database in a named volume, no Traefik): it reads the root `.env` only, so that file also holds `TZ`, `DB_USER`, `DB_PASSWORD`, `DB_ROOT_PASSWORD`, `SEARX_HOSTNAME` and `HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY` (`DB_HOST` stays commented: `db_watcher` by default, `localhost` for a manual install, which exports the file by hand). With `deployment/`, `deployment/.env` overrides all of them.

Because `deployment/.env` loads *last*, it silently wins on any key defined in both — no error, no warning. An older `deployment/.env` may still contain `DJANGO_SECRET_KEY` and an empty `DATA_LEAK_SEARX_URL` (which used to switch Data Leak off; an empty value now falls back to `http://searxng:8080/`): move the key to the root `.env` and remove both. Check for overlaps with `comm -12 <(grep -oE '^[A-Za-z_][A-Za-z0-9_]*' ../.env | sort -u) <(grep -oE '^[A-Za-z_][A-Za-z0-9_]*' .env | sort -u)`. It prints the variables the root `.env` keeps for the quick trial (`TZ`, `DB_USER`, `DB_PASSWORD`, `DB_ROOT_PASSWORD`, `SEARX_HOSTNAME`, `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY`), expected: anything else is a mistake.

### 2. `init.sh` (`make init`)

```bash
cd deployment
bash ./scripts/init.sh
```
Creates `deployment/.env` from `.env.example` if missing (does **not** touch the root `.env` — it only checks `${WATCHER_PATH}/.env` exists), checks the `db_watcher`/`Searx/searx`/`certificates` directories, rewrites `${DOMAIN_CORP}` into `traefik/dynamic/tls.yaml`, and generates TLS certs if missing.

**Gotcha (Windows/Git Bash only) — MSYS path conversion breaks the OpenSSL `-subj` argument.** The first `init.sh` run failed with `req: subject name is expected to be in the format /type0=value0/... This name is not in that format: 'C:/Program Files/Git/C=FR/ST=...'` — Git Bash's MSYS runtime rewrites any argument that looks like a leading-`/` POSIX path into a Windows path, mangling `openssl-certificates-generator.sh`'s `-subj "/C=FR/ST=..."`. Fix: prefix every script invocation with `MSYS_NO_PATHCONV=1`, e.g. `MSYS_NO_PATHCONV=1 bash ./scripts/init.sh`. Applies to every script here, not just `init.sh`.

**Gotcha (Windows/Git Bash only) — `.env` is created with CRLF line endings, which breaks the scripts' hand-rolled env parser.** `cp .env.example .env` (inside `init.sh`) preserves the CRLF endings `deployment/.env.example` was checked out with (git's `core.autocrlf` on Windows). `check-network.sh` and `replace-tls.sh` both parse `.env` with a manual `while IFS='=' read -r key value` loop that doesn't strip `\r` — this reads blank lines as a lone `\r` character (not caught by the `-z "$key"` empty check), producing `export: `=': not a valid identifier` spam, and worse, embeds a trailing `\r` into every real value it exports. Fix once, after `init.sh` creates the file: `sed -i 's/\r$//' deployment/.env`. (The root `.env` also has CRLF but is git-tracked — don't rewrite it in place without checking `git diff` first.)

**Gotcha — the domain gets baked into `tls.yaml` exactly once.** `init.sh`/`replace-tls.sh` both run a literal `sed 's/Host(\`watcher\`)/.../''` against `traefik/dynamic/tls.yaml`, whose shipped placeholder is `` Host(`watcher`) # <-- To Be Changed ``. After the first run that literal string is gone. Change `DOMAIN_CORP` later and re-run — nothing happens, the pattern no longer matches. Changing the domain again means hand-editing `traefik/dynamic/tls.yaml` (or restoring it from git) yourself.

**Gotcha — the generated CA private key ends up on disk outside `certificates/`.** `openssl-certificates-generator.sh` writes a full local PKI (`ca.key.pem`, `ca.cert.srl`, `client.crt.pem`/`.key.pem`, `server.csr.pem`, plus the three files `init.sh` actually wants) into `certificates/default/`; only `certfile.pem`/`keyfile.pem`/`rootcafile.pem` get moved up into `certificates/`. The root CA's own private key (`certificates/default/ca.key.pem`) is left behind there — harmless for a throwaway local CA, but don't reuse this output as a real internal CA.

### 3. Network + up

```bash
MSYS_NO_PATHCONV=1 bash ./scripts/check-network.sh
MSYS_NO_PATHCONV=1 bash ./scripts/replace-tls.sh
MSYS_NO_PATHCONV=1 docker compose --env-file .env up -d
```
`check-network.sh` creates the external `${NETWORK_NAME}` bridge network (`watcher_net` by default, with `${NETWORK_SUBNET}`/`${NETWORK_GATEWAY}`/`${NETWORK_IP_RANGE}`) if it doesn't already exist — idempotent, safe to re-run. `docker compose up -d` then pulled all 5 images (`watcher`, `db_watcher`, `searxng`, `certstream`, `traefik`) and brought every container up; `db_watcher` reports healthy first, then `watcher` starts (its `depends_on: condition: service_healthy` on the DB), reaching `healthy` itself roughly a minute later — Django's `runserver` takes a while to import (torch/transformers among the heavier ones) across all 9 apps' `core.py`.

`db_watcher`'s bind mounts (`../db_watcher/data`, `../db_watcher/logs` — i.e. `Watcher/db_watcher/` at the repo root, sibling to `deployment/`) don't exist before the first run; Docker creates them, and the official `mysql` image's own entrypoint (starts as root, drops to the `mysql` user itself) handled ownership fine here — no manual `mkdir`/`chown` needed, unlike a from-scratch app image.

### 4. Migrate, seed, create a superuser

```bash
docker compose exec watcher python manage.py migrate
docker compose exec watcher python manage.py populate_db
docker compose exec \
  -e DJANGO_SUPERUSER_USERNAME=admin \
  -e DJANGO_SUPERUSER_PASSWORD='<a real password>' \
  -e DJANGO_SUPERUSER_EMAIL=admin@watcher.local \
  watcher python manage.py createsuperuser --noinput
```
All 113 migrations applied cleanly (one harmless warning: `threats_watcher.Source.url` — `mysql.W003`, a unique `CharField` over MySQL's 255-byte index limit — pre-existing, not something this deployment caused). `createsuperuser` is interactive by default (`make superuser` just runs it with no flags) — use `--noinput` + the three `DJANGO_SUPERUSER_*` env vars instead when scripting this, same as any Django project.

`populate_db` (`common/management/commands/populate_db.py`) is the **only** custom management command in the project. It **prints nothing to stdout** (it logs via `logging.getLogger('watcher')`, not `print`/`self.stdout.write`) — a silent run is success, not failure; confirm with `manage.py shell -c "from threats_watcher.models import BannedWord, Source; print(BannedWord.objects.count(), Source.objects.count())"` (104 banned words / 217 RSS sources seeded from `threats_watcher/datas/*.csv` on this run), plus two default Groups (`Analysts Group`, `Analysts Read Only Group`).

### 5. Verify

```bash
docker compose --env-file .env ps                                             # all 5 healthy/up
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:${WATCHER_PORT:-9020}/   # -> 200, confirmed
curl -sk -H "Host: ${DOMAIN_CORP}" -o /dev/null -w '%{http_code}\n' https://localhost/  # via Traefik
```
Direct access on `WATCHER_PORT` (9020) worked immediately: HTTP 200, real React `index.html` served. The `watcher` container's own healthcheck curls `http:/localhost:9002/#/login` (single-slash typo in the healthcheck command itself — harmless, curl normalizes it) expecting HTTP 200 — reached `healthy` about a minute after `up`.

**Gotcha — going through Traefik returns Django 400, not 200.** `traefik/dynamic/tls.yaml`'s `set-host` middleware rewrites the request's `Host` header to `watcher:9002` before proxying to the backend, regardless of what `DOMAIN_CORP` is. If the root `.env`'s `ALLOWED_HOSTS` doesn't include `watcher`, Django rejects the rewritten request with `DisallowedHost` → HTTP 400 (a short ~140-byte body, since `DJANGO_DEBUG` is off). Add `watcher` to `ALLOWED_HOSTS` in the root `.env` if you need the Traefik/TLS path working locally; direct port access doesn't need it.

### 6. Edited `.env` after containers are already running?

Same rule as any Compose stack using `env_file:` — a plain `docker compose restart` does **not** reload `env_file:` values, only `up -d` (which recreates a container whose config changed) does. If a config change doesn't seem to take effect: `docker compose --env-file .env up -d --force-recreate watcher`.

## Security

The repository is public: keep it free of anything private.

### Rules for agents

- Never commit a secret or the real `.env` (only `.env.example`); never paste one in an issue, a PR or a log.
- Tests, screenshots and GIFs use fictional data (`*.example` domains), never real domain names or people.
- No call to an internal service: Watcher only reaches the connectors an admin configured.
- A new endpoint is authenticated and permission-checked like its neighbours; a visitor gets a 403 on anything that writes.
- Vulnerabilities go through GitHub Security Advisories (`SECURITY.md`), not public issues.

### What not to break

- **Authentication**: Knox token in an `httpOnly` cookie (`accounts.core.KnoxCookieAuthentication`); a visitor can only read.
- **Connector credentials**: encrypted at rest (`connector_encrypt`), masked in the API.
- **AI summaries**: the HTML is cleaned by an allow-list (`sanitize_summary_html`) before it is stored, notified or shown.
- **TLS**: certificates are verified by default (`LITELLM_VERIFY_SSL`, `CA_PATH`).
- **Downloads of third-party pages** (website monitoring, articles): public addresses only (`_PublicOnlyHTTPSPool`), no internal range.
- **Screenshots**: only through the isolated `screenshotter` service (own network, read-only, no capability).
- **Images and files uploaded by users**: type and size checked, re-encoded, never served as sent.

## Conventions

- Commit messages and PRs follow **Conventional Commits** (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`) — see `CONTRIBUTING.md`.
- Branch naming: `feature/`, `fix/`, `docs/`, `refactor/`.
- PRs merge into `test` first, then later into `master`. Minimum 80% test coverage expected for new code.
- Full user/admin documentation is built with Zensical (MkDocs-compatible) from `Watcher/README.md` (cut into pages by `Watcher/docs/build_pages.py`), and the docstrings (`mkdocstrings`, the Code reference pages that `build_pages.py` writes), then published to https://thalesgroup-cert.github.io/Watcher/ by the `github-pages` workflow. Nothing built is committed. The notes of a release are written on its GitHub release page (same layout as the previous releases). Keep a blank line before a list and four spaces to nest one in the README, and write docstrings with `:param:` / `:return:`.
