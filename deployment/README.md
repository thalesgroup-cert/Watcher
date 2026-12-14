# Deployment Guide

This folder contains the Docker Compose deployment for Watcher.

## Requirements

- Docker
- Docker Compose v2 (`docker compose`)

## Configuration

Watcher is configured by two env files, each created from a committed
`.env.example` template and never committed itself:

| File | Contains |
|---|---|
| `deployment/.env` (from `deployment/.env.example`) | Everything Docker Compose needs: image versions, ports, `DOMAIN_CORP`, network, `TZ`, `DB_*`, `SEARX_*`, `CA_PATH`, `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY` |
| `${WATCHER_PATH}/.env` (from `../.env.example`) | Django application settings: `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `ALLOWED_HOSTS`, connectors, LDAP/OIDC, `DATA_LEAK_SEARX_URL`... |

Initialize them once:

```bash
cp ../.env.example ../.env
make init      # creates deployment/.env from .env.example if missing
```

The `watcher` container loads both files, `deployment/.env` **last**: a
variable defined in both is silently overridden by `deployment/.env`.
**Define each variable in one file only.**

Important secrets:

- `DJANGO_SECRET_KEY`: root `.env`.
- `DB_USER`, `DB_PASSWORD`, `DB_ROOT_PASSWORD`: `deployment/.env`, set them
  **before the first start** (they are only applied when the database is
  created).

Upgrading from an older `deployment/.env`? It may still define
`DJANGO_SECRET_KEY` and an empty `DATA_LEAK_SEARX_URL`. Move your secret key to
the root `.env`, then delete both lines from `deployment/.env`. This command
lists the variables defined in both files, and must print nothing:

```bash
comm -12 <(grep -oE '^[A-Za-z_][A-Za-z0-9_]*' ../.env | sort -u) \
         <(grep -oE '^[A-Za-z_][A-Za-z0-9_]*' .env | sort -u)
```

## Initialization

Run the checklist:

```bash
make init
```

This checks Docker (the binary, the `docker compose` subcommand and the access to the daemon) and stops if one is missing, prepares `.env`, validates directories, updates TLS config, and creates certificates if missing.

First installation, after `make init`:

```bash
make pull        # also updates an older "latest" image already on the host
make up
make migrate
make superuser
make populate-db
```

## Main commands

```bash
make up
make dev       # development: local sources, reloaded at each change (see below)
make down
make build
make pull
make deploy
make migrate
make test      # Django unit tests in the running stack (one app: make test APP=dns_finder)
make docs      # build the documentation site (docs-serve: http://localhost:8000)
make backup
make populate-db
make superuser
make create-certs
```

Equivalent manual start:

```bash
docker compose --env-file .env up -d
```

## Development mode

```bash
make dev
```

Starts the same stack with `compose.dev.yaml` on top of `docker-compose.yml`:

- `watcher` is built from the local sources (`../Watcher`) instead of the published image, with `DJANGO_DEBUG=True`.
  `docker compose watch` copies each change of the Python code into the container, and Gunicorn restarts
  (`GUNICORN_RELOAD`). A change of `requirements.txt` or of the `Dockerfile` rebuilds the image.
- `frontend` (Node.js 22) runs `npm run dev`: Vite rebuilds the React bundle at each change of
  `Watcher/frontend/src`, and `watcher` serves the new bundle at once (`WHITENOISE_AUTOREFRESH`). No Node.js is needed
  on the host. It runs as your user, so the files it writes in the sources (`node_modules`, the bundle) stay yours.

The command stays in the foreground with the logs: stop it with `Ctrl+C`, then `make down`. Without `make`:

```bash
DEV_UID=$(id -u) DEV_GID=$(id -g) docker compose --env-file .env -f docker-compose.yml -f compose.dev.yaml up --build --watch
```

## Update

The Compose files changed (new `screenshotter` and `llm` services) and `.env` is no longer part of the repository: keep your own `.env`, never copy `.env.example` over it, and add by hand the variables you miss. Open a terminal in the `deployment/` folder of your Watcher copy and run these commands, in this order:

1. `make backup`: saves the database in `deployment/backups/`.
2. `cp ../.env ../.env.backup`: makes a safety copy of your settings file.
3. `git checkout -- ../.env`: drops your changes in the old `.env` of the repository (your copy is safe), so that the next step is not refused.
4. `git pull`: downloads the new version of Watcher, with the new [docker-compose.yml](https://github.com/thalesgroup-cert/Watcher/blob/master/deployment/docker-compose.yml).
5. `cp ../.env.backup ../.env`: puts your settings back.
6. `diff ../.env.example ../.env`: shows the settings that differ: add by hand the ones your `.env` misses (none is required, each has a default).
7. `diff .env.example .env`: same for the deployment settings of `deployment/.env`. If it still defines `DJANGO_SECRET_KEY` or `DATA_LEAK_SEARX_URL`, move the secret key to the root `.env` and delete both lines (see [Configuration](#configuration)).
8. `make down`: stops Watcher.
9. `make pull`: downloads the new images: Watcher, the screenshot service and the local AI.
10. `make migrate`: updates the database to the new version.
11. `make populate-db`: brings the analyst user groups up to date (and adds the new banned words and RSS sources).
12. `make up`: starts Watcher.
13. `docker compose logs -f llm`: follows the local AI while it downloads its model: it is ready at the line `listening on`.

The local AI container downloads a model of about 500 MB at its first start (a few minutes). Until then the summaries use a template and are written again afterwards. Nothing downloads? Set `HTTPS_PROXY` in `deployment/.env`, then `make up`. Stalled? `docker compose restart llm` resumes it.

No `make`? Use `docker compose down`, `docker compose pull`, `docker compose run --rm watcher python manage.py migrate`, `docker compose run --rm watcher python manage.py populate_db` and `docker compose up -d`, from this folder.

Your instance still runs with the `docker-compose.yml` file at the repository root? It has been removed, and it stored the database elsewhere (a Docker volume): follow [Migrating from the root docker-compose.yml](https://thalesgroup-cert.github.io/Watcher/guide/update-watcher/migrating-from-the-root-docker-composeyml-breaking-change/) **before** `git pull`.

`make deploy` pulls, builds, stops, migrates and starts in one go, once your files and `.env` are in place.

## Project structure

```
.
├── docker-compose.yml
├── compose.dev.yaml        # make dev: local sources, reloaded at each change
├── compose_apps.yaml
├── compose_databases.yaml
├── compose_reverse_proxy.yaml
├── .env.example
├── scripts/
│   ├── init.sh
│   ├── check-network.sh
│   ├── deploy.sh
│   ├── migrate.sh
│   ├── test.sh
│   ├── docs.sh
│   ├── backup-db.sh
│   ├── populate-db.sh
│   ├── create-superuser.sh
│   ├── replace-tls.sh
│   └── openssl-certificates-generator.sh
└── Makefile
```

## Corporate proxy / custom CA certificates

If Watcher runs behind a corporate proxy that intercepts or re-signs TLS
traffic (or must trust an internal CA for internal services), drop the CA
certificate(s) in `deployment/certificates/` alongside the existing
`rootcafile.pem`.

The `watcher` service mounts each CA file into
`/usr/local/share/ca-certificates/` (as a separate `.crt` file per CA) and
runs `update-ca-certificates` at container startup. This merges every
mounted CA with the system's public trust store into
`/etc/ssl/certs/ca-certificates.crt`, which `REQUESTS_CA_BUNDLE` points to —
it **extends** the trust store instead of replacing it, so public HTTPS
endpoints (RSS feeds, CVE APIs, ransomware.live, etc.) keep working
alongside internal ones.

To add more than one custom CA, add one volume line per file in
`compose_apps.yaml`, each with its own destination name:

```yaml
    volumes:
      - "${CA_PATH}/rootcafile.pem:/usr/local/share/ca-certificates/custom-ca.crt:ro"
      - "${CA_PATH}/another-ca.pem:/usr/local/share/ca-certificates/another-ca.crt:ro"
```

No custom CA to trust? Nothing to do — `make init` always generates a
self-signed `rootcafile.pem`, so the mount above is always valid and
`update-ca-certificates` simply merges it with the public CAs on every
start.

### Proxy settings and the CertStream / SearxNG services

- Set `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY` in `deployment/.env` only: the
  compose files read them from there, and pass them to the containers.
- The `watcher` container always bypasses the proxy for `searxng`, `db_watcher`,
  `certstream`, `screenshotter` and `llm`: there is no need to list them in `NO_PROXY`.
- The `llm` container (local AI) downloads its model from Hugging Face at its first start:
  behind a proxy, `HTTPS_PROXY` must let it through.
- **SearxNG settings.** `SEARX_PATH` must be the directory that directly contains
  `settings.yml` (`../Searx/searx`). If it is not, SearxNG generates its own default
  `settings.yml`, which only allows the HTML format: it answers HTTP 403 to the JSON API
  that Data Leak uses, and no leak is ever found.

See [issue #316](https://github.com/thalesgroup-cert/Watcher/issues/316) for
the original bug report and root cause.

## Security notes

- Never commit `.env`.
- Rotate `DJANGO_SECRET_KEY` (root `.env`) and the DB credentials (`deployment/.env`) for production.
- Prefer secret managers/CI variables for production deployments.
