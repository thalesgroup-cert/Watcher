Developed by [Thales Group CERT](https://github.com/thalesgroup-cert).

---

# Install Watcher

## Prerequisites
- [Docker](https://docs.docker.com/install/) with Docker Compose v2 (`docker compose`): version 2.22 or later and Docker Buildx for `make dev`
- Your user in the `docker` group (`sudo usermod -aG docker $USER`, then log in again): run the `make` targets without `sudo`
- About 8 GB of RAM: the stack runs a local AI model, a MySQL database and a headless browser
- `make` (optional: every `make` target below is a thin wrapper around a script of `deployment/scripts/` or a `docker compose` command, see [deployment/Makefile](https://github.com/thalesgroup-cert/Watcher/blob/master/deployment/Makefile))
- `git`, and `openssl`: `make init` generates the secrets and the TLS certificates with it

## Launch watcher

Watcher is deployed with **Docker Compose**, from the `deployment/` directory of the repository. It starts every service Watcher needs: the Watcher application, its MySQL database, SearxNG (Data Leak searches), CertStream (Certificate Transparency), the screenshot service, the local AI (llama.cpp) and Traefik (TLS reverse proxy).

### Install

1. **Get the code**

    ```bash
    git clone https://github.com/thalesgroup-cert/Watcher.git
    cd Watcher/deployment
    ```

2. **Initialize**

    ```bash
    make init
    ```

    It checks Docker, creates the two configuration files from their templates (`deployment/.env` and the root `.env`, see [The two configuration files](#the-two-configuration-files)), generates the secrets and the database passwords, and the TLS certificates. Run it again at will: it never overwrites a value you set.

3. **Configure**: check [Configure](#configure) below. For a use on this machine (http://localhost:9020), `make init` has set everything needed.

4. **Start**

    ```bash
    make pull     # downloads the images, and updates an older "latest" image already on the host
    make up       # creates the network and starts the stack
    ```

5. **On first run**, create the tables of the database, the first administrator, and the sample data:

    ```bash
    make migrate
    make superuser
    make populate-db
    ```

Then **access Watcher on** http://localhost:9020 (`WATCHER_PORT` in `deployment/.env`). This port is only bound to the host's loopback interface: to access Watcher from other machines, go through Traefik (see [Access Watcher remotely](#access-watcher-remotely-within-your-server-instance)).

The local AI container downloads its model (about 500 MB) at its first start: follow it with `docker compose logs -f llm` (from the `deployment/` directory), it is ready at the line `listening on`.

Stop the stack with `make down`.

No `make`? Each step has its Docker Compose command: see [Without make](#without-make).

### Configure

What Watcher needs, and who sets it:

| Variable | File | When | Set by `make init` |
|---|---|---|---|
| `DJANGO_SECRET_KEY` | `.env` | Always | Yes, when empty |
| `CONNECTORS_ENCRYPTION_KEY` | `.env` | Always: keep a copy of it | Yes, when empty and before the database exists |
| `DB_PASSWORD`, `DB_ROOT_PASSWORD` | `deployment/.env` | Always, before the first start | Yes, when still at their example value and before the database exists |
| `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` | `.env` | Remote access only: see [Access Watcher remotely](#access-watcher-remotely-within-your-server-instance) | No |
| `DOMAIN_CORP` | `deployment/.env` | Remote access only: same section | No |
| `TZ` | `deployment/.env` | Optional (`Europe/Paris`) | No |
| `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY` | `deployment/.env` (`.env` without Docker) | Behind a proxy | No |
| `WATCHER_PORT`, `DB_WATCHER_PORT` | `deployment/.env` | Optional: the ports of the host (`9020`, `3306`) | No |

- **The two keys:** left empty, they fall back on keys built into the code, the same for every Watcher. Watcher then starts with no error, but its sessions and the saved credentials of the connectors are protected by a key that anyone can read on GitHub.
- **`CONNECTORS_ENCRYPTION_KEY`** encrypts the credentials of the connectors saved in the database: keep a copy of it, and never change it once credentials are saved (they would have to be entered again). See [Encryption Key of the Connectors](#encryption-key-of-the-connectors).
- **The database passwords** are only applied when the database is created, at its first start. Changed afterwards, the database refuses them: see [The database is unhealthy after a password change](#the-database-is-unhealthy-after-a-password-change).
- **Behind a proxy:** set `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY` in `deployment/.env`. Docker Compose gives them to every container of the stack, to the builds of `make dev`, and to the containers of `make docs` and `make front-*` (`deployment/compose_tools.yaml`). With `make`, the values of `deployment/.env` are used even when your shell exports a proxy (an empty value too: fill it); with `docker compose` run by hand, a variable exported in your shell wins over the file. Keep the services of the stack in `NO_PROXY`, so that they reach each other directly, and add your internal instances (MISP, TheHive...): `localhost,127.0.0.1,watcher,db_watcher,searxng,llm,screenshotter,certstream,traefik`. The builds of `make dev` also fetch their base images through Docker itself: give it the proxy too, in `~/.docker/config.json` (`"proxies": {"default": {"httpProxy": ..., "httpsProxy": ..., "noProxy": ...}}`). The proxy lines of the root `.env` are only used [without Docker](#without-docker-manual-installation).
- **A port already used** on the host (a MySQL of your own on `3306`, for instance): choose another one with `DB_WATCHER_PORT` or `WATCHER_PORT` (see [A port is already in use](#a-port-is-already-in-use)). Inside the stack, the services keep their own ports.

Without `make`, create the two files (see [Without make](#without-make)), then generate each value and paste it after the `=` of its variable, in the file of the table (`DJANGO_SECRET_KEY=...`):

```bash
openssl rand -base64 33                  # DJANGO_SECRET_KEY
openssl rand -base64 32 | tr '+/' '-_'   # CONNECTORS_ENCRYPTION_KEY (a Fernet key)
openssl rand -hex 16                     # DB_PASSWORD, then once more for DB_ROOT_PASSWORD
```

### Without make

Every `make` target is a script of `deployment/scripts/` or a `docker compose` command (see [deployment/Makefile](https://github.com/thalesgroup-cert/Watcher/blob/master/deployment/Makefile)). The containers of `make docs` and `make front-*` are described in `deployment/compose_tools.yaml`, run with `docker compose -f compose_tools.yaml run --rm <service>`: a project of its own, never started by `make up`. From the `deployment/` directory:

<details markdown="1">
<summary>The Docker Compose commands of each <code>make</code> target</summary>

| `make` | Without `make` |
|---|---|
| `make init` | `cp .env.example .env` and `cp ../.env.example ../.env`, fill the secrets (see [Configure](#configure)), then generate the TLS certificates: `./scripts/openssl-certificates-generator.sh default --force && mv certificates/default/{certfile,keyfile,rootcafile}.pem certificates/` |
| `make pull` | `docker compose --env-file .env pull` |
| `make up` | Once, create the network (values of `deployment/.env`): `docker network create --subnet=172.20.0.0/16 --gateway=172.20.0.1 --ip-range=172.20.0.0/24 watcher_net`, then `docker compose --env-file .env up -d` |
| `make down` | `docker compose --env-file .env down --remove-orphans` |
| `make migrate` | `docker compose run --rm watcher python manage.py migrate` (stack stopped), `docker compose exec watcher python manage.py migrate` (stack started) |
| `make superuser` | `docker compose exec watcher python manage.py createsuperuser` |
| `make populate-db` | `docker compose exec watcher python manage.py populate_db` |
| `make backup` | `docker exec db_watcher mysqldump --no-tablespaces --single-transaction -uwatcher -p<DB_PASSWORD> db_watcher > backup.sql` |
| `make dev` | `DEV_UID=$(id -u) DEV_GID=$(id -g) docker compose --env-file .env -f docker-compose.yml -f compose.dev.yaml up --build --watch` |
| `make test` | `docker compose exec watcher python manage.py test --noinput` (the MySQL user must be allowed to create the `test_db_watcher` database: `./scripts/test.sh` does it) |
| `make docs`, `make docs-serve` | `./scripts/docs.sh`, `./scripts/docs.sh serve`, or `docker compose -f compose_tools.yaml run --rm docs` (a `python:3.12-slim-bookworm` container) |
| `make front-build`, `make front-lint` | `./scripts/frontend.sh build`, `./scripts/frontend.sh lint`, or `docker compose -f compose_tools.yaml run --rm node npm run build` (`npm run lint`) (a `node:22-bookworm-slim` container) |
| `make front-test` | `./scripts/frontend.sh test` (the `cypress/included` image, in the network of the `watcher` container: it reads the version of Cypress in `package-lock.json`) |

With a domain name for remote access, also write `DOMAIN_CORP` into the `Host(...)` rule of `traefik/dynamic/tls.yaml` (`./scripts/replace-tls.sh`, run by `make up`).

</details>

### The two configuration files

Watcher is configured by **two** `.env` files, both created from a committed `.env.example` template and never committed themselves. **Each variable belongs to exactly one of them**, except the proxy:

| File | Contains | Examples |
|---|---|---|
| `deployment/.env` | Everything Docker Compose needs (also passed to the Watcher container) | `WATCHER_VERSION`, `WATCHER_PORT`, `DOMAIN_CORP`, network, `TZ`, `DB_USER`, `DB_PASSWORD`, `DB_ROOT_PASSWORD`, `SEARX_*`, `CA_PATH`, `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY`, `LOCAL_LLM_HF_REPO` |
| `.env` (repository root) | Django application settings | `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, SMTP, LDAP, OIDC, MISP, TheHive, Slack, Citadel, LLM providers, CyberWatch feeds, `DATA_LEAK_SEARX_URL` |

> **Warning:** do not define a variable in both files. `deployment/.env` is loaded last and silently overrides the root `.env`. The one exception is the proxy (`HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY`): the root `.env` holds it too, for a [manual installation](#without-docker-manual-installation) only; with Docker, the values of `deployment/.env` are used. See [deployment/README.md](https://github.com/thalesgroup-cert/Watcher/blob/master/deployment/README.md#configuration).

### Migrate
Updates the state of the database in accordance with all current models and migrations.

    # from the deployment/ directory
    make migrate

### Create admin user
You will need to create the first superuser to access the `/admin` page.

    # from the deployment/ directory
    make superuser

### Populate your database
Populate your database with hundred of banned words and RSS sources related to Cyber Security.

    # from the deployment/ directory
    make populate-db

No `make`? See [Without make](#without-make).

### Good to know
The first time you run Watcher, you will not have any new threats on the homepage, this is normal.

You just have to wait for Watcher to crawl the Internet. This will happen every 30 minutes.

## Static configuration
Most of the settings can be modified from the `/admin` page.

There are other settings located in the `.env` file at the repository root (the Django settings) that you can configure. Unless stated otherwise, the variables of this section belong to that file; the ones Docker Compose needs (time zone, database credentials, proxy...) belong to `deployment/.env`, the proxy being also in the root `.env` for a manual installation (see [The two configuration files](#the-two-configuration-files)).

Many of the external-integration settings below (SMTP, Slack, MISP, TheHive, Citadel, CyberWatch feeds, LLM providers) can also be viewed, overridden, and tested live from the [Connectors](#connectors) page, without editing the `.env` file.

### Production Settings [Important]

In production please put DJANGO_DEBUG environment variable to **False** in the `.env` file:

    DJANGO_DEBUG=False
    
Also, the **Django secret key** must be a **large random value** and it must be kept secret. `make init` generates it; without `make`, set it in the `.env` file (see [Configure](#configure)):

    DJANGO_SECRET_KEY=[output of: openssl rand -base64 33]
    
Time Zone settings, in the `deployment/.env` file:

    # Time Zone
    TZ=Europe/Paris

The database credentials, in `deployment/.env`, are generated by `make init` **before the first start** (they are only applied when the database is created). Without `make`, set them yourself before that:

    DB_PASSWORD=[output of: openssl rand -hex 16]
    DB_ROOT_PASSWORD=[another output of: openssl rand -hex 16]

If you have modified some of these parameters, don't forget to restart all containers:

    # from the deployment/ directory
    make down
    make up

### Access Watcher remotely within your server instance
The Watcher port (`WATCHER_PORT`, 9020 by default) only listens on the host's loopback interface. Remote users access Watcher **through Traefik**, in HTTPS on port 443:

1. In `deployment/.env`, set `DOMAIN_CORP` to the FQDN users will type (e.g. `watcher.mycompany.com`), and make it resolve to your server.
2. Put your TLS certificate and key in `deployment/certificates/` as `certfile.pem` and `keyfile.pem` (`make init` generates a self-signed pair by default).
3. In the root `.env` file, fill `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`:

        # Traefik forwards requests to Django with the Host header "watcher": keep it in the list
        ALLOWED_HOSTS=watcher,watcher.mycompany.com
        # Single FQDN, without the https:// scheme
        CSRF_TRUSTED_ORIGINS=watcher.mycompany.com

`ALLOWED_HOSTS` accepts several IP addresses / FQDNs separated by commas. A **"Bad Request" (400) error** when accessing Watcher means the requested host is missing from it.

> **Note:** `make init`, `make up`, `make dev` and `make deploy` write `DOMAIN_CORP` into the `Host(...)` rule of `traefik/dynamic/tls.yaml` (the line marked `To Be Changed`): a new domain is applied at the next start, and the example value `your.corporate.domain` is skipped. To write the rule by hand, remove the `To Be Changed` marker from that line.

Now, you can restart your instance and the parameters will be taken into account:

    # from the deployment/ directory
    make down
    make up
 
### MISP Settings
If you want to use **MISP export**, please fill the **IP** of your MISP instance and an **API key**.

In the `.env` file:

    # MISP Setup
    MISP_URL=
    MISP_VERIFY_SSL=False
    MISP_KEY=
 
Now, you can restart your instance and the parameters will be taken into account:

    # from the deployment/ directory
    make down
    make up
 
### LDAP Settings
You can configure an LDAP authentication within Watcher:

In the `.env` file:

    # LDAP Setup
    AUTH_LDAP_SERVER_URI=
    AUTH_LDAP_BIND_DN=
    AUTH_LDAP_BIND_PASSWORD=
    AUTH_LDAP_BASE_DN=
    AUTH_LDAP_FILTER=(uid=%(user)s)
 
Now, you can restart your instance and the parameters will be taken into account:

    # from the deployment/ directory
    make down
    make up

### SSO / OpenID Connect Settings

Watcher supports federated login via any **OpenID Connect (OIDC)** provider (Keycloak, Azure AD...)

The login page behaviour is controlled by a single variable `LOGIN_MODE`:

| Value | Effect |
|---|---|
| `form_only` | Username / password form only - **default** |
| `sso_only` | SSO button only, the credential form is hidden |
| `both` | SSO button **and** the credential form are both shown |

In the `.env` file:

    # SSO / OIDC Setup
    # Controls the login page: form_only | sso_only | both
    LOGIN_MODE=form_only
    OIDC_COMPANY_NAME=
    # Required when LOGIN_MODE is 'sso_only' or 'both'
    OIDC_RP_CLIENT_ID=
    OIDC_RP_CLIENT_SECRET=
    OIDC_OP_AUTHORIZATION_ENDPOINT=
    OIDC_OP_TOKEN_ENDPOINT=
    OIDC_OP_USER_ENDPOINT=
    OIDC_OP_JWKS_ENDPOINT=
    OIDC_OP_ISSUER=
    # Optional - set to False to only allow SSO login for pre-existing users (default: True)
    OIDC_CREATE_USER=True

Set `LOGIN_MODE=sso_only` (or `both`) and fill in the OIDC credentials to activate the SSO login button and the OIDC routes.

`OIDC_COMPANY_NAME` is optional - when set it is displayed on the SSO button (e.g. `Sign in with Acme Corp`).

`OIDC_CREATE_USER` controls whether a new local account is automatically created the first time someone logs in via SSO. Set it to `False` to require an admin to create the account first - unrecognized SSO users are then redirected back to the login page instead of being auto-provisioned.

The callback URL to register with your identity provider is:

    https://<your-domain>/api/auth/oidc/callback/

Now, you can restart your instance and the parameters will be taken into account:

    # from the deployment/ directory
    make down
    make up

### CyberWatch Settings

Configure the external threat intelligence feed endpoints used by the CyberWatch module. All variables have working defaults and can be left unset.

In the `.env` file:

    # CyberWatch Setup
    CYBER_WATCH_CVE_API_URL=https://cve.circl.lu/api/last
    # Suspicious (phishing analysis, read only): leave the address empty to switch it off
    SUSPICIOUS_URL=
    SUSPICIOUS_API_KEY=
    SUSPICIOUS_VERIFY_SSL=True
    # CISA KEV (vulnerabilities exploited in the wild) and FIRST EPSS (probability of exploitation): two connectors, with their
    # own Test button in Connectors. Leave the address empty to switch one off.
    CYBER_WATCH_KEV_URL=https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json
    CYBER_WATCH_EPSS_API_URL=https://api.first.org/data/v1/epss
    # Days the CVEs and the ransomware victims are kept (0 keeps everything); a nightly job removes the older ones,
    # except the CVEs exploited in the wild and what a watch rule matched
    CYBER_WATCH_CVE_RETENTION_DAYS=365
    CYBER_WATCH_VICTIM_RETENTION_DAYS=365
    CYBER_WATCH_RANSOMWARE_GROUPS_URL=
    CYBER_WATCH_RANSOMWARE_VICTIMS_URL=
    CYBER_WATCH_RANSOMLOOK_GROUPS_URL=
    CYBER_WATCH_RANSOMLOOK_RECENT_URL=
    CYBER_WATCH_RANSOMLOOK_ACTORS_URL=

Now, you can restart your instance and the parameters will be taken into account:

    # from the deployment/ directory
    make down
    make up

### LLM Settings

The AI features (breaking news, keyword summaries and the weekly report) use the LLM selected as **Default AI** on the [Connectors](#connectors) page. API keys, models and base URLs of the supported providers (OpenAI, Anthropic, Gemini, Ollama) can be set there, or in the `.env` file.

The model name must start with the [LiteLLM provider prefix](https://docs.litellm.ai/docs/providers) of the provider it targets: `openai/`, `anthropic/`, `gemini/` or `ollama/` (e.g. `gemini/gemini-2.5-flash`).

To use another endpoint (an internal LLM platform, for instance), fill the **Generic LLM Provider** variables. Prefix its model with the provider that matches the API format of the endpoint: `openai/` for an OpenAI-compatible API, `mistral/` for a Mistral API, and so on. Its base URL must be complete, including the version path when the API requires it (e.g. `https://llm.example.com/v1`).

Leave the base URL of OpenAI, Anthropic and Gemini empty to use the official API URL known by LiteLLM. Set it only to go through a proxy or a custom endpoint.

> **Important:** Once a provider is set up, test it and select it as **Default AI** on the [Connectors](#ai-connectors--default-ai) page. As long as no AI is configured and tested, every summary is written by the local AI (the `llm` container).

The TLS certificates of the LLM endpoints are verified by default: the API keys go to them. Set `LITELLM_VERIFY_SSL=False` only for an endpoint with a self-signed certificate, or point `CA_PATH` to the certificate of its authority.

In the `.env` file:

    # OpenAI (optional)
    OPENAI_API_KEY=
    OPENAI_MODEL=
    OPENAI_BASE_URL=

    # Anthropic (optional)
    ANTHROPIC_API_KEY=
    ANTHROPIC_MODEL=
    ANTHROPIC_BASE_URL=

    # Gemini (optional)
    GEMINI_API_KEY=
    GEMINI_MODEL=
    GEMINI_BASE_URL=

    # Ollama (optional)
    OLLAMA_API_KEY=
    OLLAMA_MODEL=
    OLLAMA_API_URL=

    # Generic LLM Provider (optional)
    GENERIC_LLM_URL=
    GENERIC_LLM_KEY=
    GENERIC_LLM_MODEL=

    # TLS certificate verification for LLM endpoints (default: True)
    LITELLM_VERIFY_SSL=True

Now, you can restart your instance and the parameters will be taken into account:

    # from the deployment/ directory
    make down
    make up

### Local Models and Load

Threats Watcher reads the title of every article with a small entity model (`dslim/bert-base-NER`) every 30 minutes, and the `llm` container (llama.cpp with Qwen2.5-0.5B) writes the summaries when no AI connector answers. The entity model is in the Watcher image. The `llm` container downloads its model (about 500 MB) from Hugging Face at its first start, with nothing to set. Until it is ready, the breaking news and the weekly report use a template, and Watcher writes them again afterwards. In the `.env` file:

    # 1: never reach Hugging Face (an instance without Internet access). Commented: a model that is not in the image is downloaded
    # HF_HUB_OFFLINE=1
    # Computing threads the entity model may use while it reads the titles (0: no limit, every core)
    NER_TORCH_THREADS=2

- A title is given to the model **once**: its entities are kept in memory, so an article that stays in a feed for days is not read again at each run. Only the new ones are.
- The end line of the job says what it did: `titles` (looked at), `titles_analyzed` (given to the model), `titles_cached` (already known), and `ner_unavailable` when the model could not be loaded (the words of the run are then not counted).
- The jobs that run every 15 or 30 minutes start on their own minute (3, 6, 9, 11, 2...) instead of all on the same second, and the model uses at most `NER_TORCH_THREADS` cores: the web interface stays responsive while a run is under way.
- To build a smaller image that downloads the models at their first use: `docker build --build-arg PRELOAD_HF_MODELS=false .`
- **Another model for the local AI**: set `LOCAL_LLM_HF_REPO=<user>/<repository>:<quantisation>` in `deployment/.env`, then `docker compose up -d llm` from the `deployment/` directory. It takes any GGUF model of [Hugging Face](https://huggingface.co/models?pipeline_tag=text-generation&library=gguf&sort=trending); check that the quantisation exists in the **Files** tab of the repository. Qwen2.5-0.5B is used when it is not set. A bigger model needs more memory than the 2 GB of the container: set `LOCAL_LLM_MEMORY=4g` for 1.5 billion parameters. On Kubernetes: `llm.model` and `llm.resources`.

### Configurable Help Button

The header help quick-link is configurable via environment variables:

    # Help button
    WATCHER_HELP_BUTTON_LABEL=API Docs
    WATCHER_HELP_BUTTON_URL=/api/docs/
    WATCHER_DOCS_URL=https://thalesgroup-cert.github.io/Watcher/
    WATCHER_SUPPORT_EMAIL=

### Data Retention

Some tables only grow if nothing removes the oldest rows. A nightly job of each module does it; **0 keeps everything**. In the `.env` file:

    # Cyber Watch (03:30): the CVEs and the ransomware victims older than this go,
    # except the CVEs exploited in the wild and what a watch rule matched
    CYBER_WATCH_CVE_RETENTION_DAYS=365
    CYBER_WATCH_VICTIM_RETENTION_DAYS=365
    # AI summaries (03:50): one is added at each Regenerate. The latest summary of each kind (weekly report,
    # breaking news, each word) is always kept
    SUMMARY_RETENTION_DAYS=90
    # Activity journal (03:50): the lines of the Timeline and of the "History" of each object
    TIMELINE_RETENTION_DAYS=365

To see what a purge would remove before it runs (for example before updating an instance that has never been cleaned), run the command with `--dry-run`; without it, the command does what the night job does:

    # from the deployment/ directory
    docker compose exec watcher python manage.py purge_cyber_watch --dry-run
    docker compose exec watcher python manage.py purge_history --dry-run

### Logs and Web Server

Watcher is served by **Gunicorn** with **one worker and 16 threads, on purpose**: the scheduled jobs run inside the web process, so a second worker would run every job (and send every notification) twice. `GUNICORN_THREADS`, `GUNICORN_TIMEOUT` and `GUNICORN_LOG_LEVEL` tune it; do not raise the number of workers.

Three logs are kept apart:
- **Application log** (what Watcher detects, schedules and sends): console and `logs/<module>.log`. Each scheduled job ends with a `CRON TASK done` line and each notification with a `Notification …: slack=ok, email=no recipients` line. `TRACE_LEVEL` sets the level (`INFO` by default).
- **Access log** (who did what): `logs/access.log`, one line per request with the user, the address, the method, the path, the status and the duration. `ACCESS_LOG_CONSOLE=1` also prints it on the console.
- **Server log**: Gunicorn's own messages, on the console, prefixed `gunicorn:`.

### Encryption Key of the Connectors

The credentials of the connectors saved in the interface are encrypted in the database with the key `CONNECTORS_ENCRYPTION_KEY` (a Fernet key). **When it is empty, a key built into the code is used, which every installation shares: set your own** before saving credentials. `make init` generates it before the database exists; without `make`, generate it with (from any machine with `openssl`):

```bash
openssl rand -base64 32 | tr '+/' '-_'
```

Keep a copy of it. Changing the key later makes the credentials already saved unreadable: they have to be entered again. On an installation whose key is still empty, `make init` does not generate it: set one before saving credentials, or enter them again after.

### Corporate Proxy / Custom CA Certificates

If Watcher runs behind a corporate proxy that intercepts or re-signs HTTPS traffic (SSL/TLS inspection), or must trust an internal Certificate Authority for internal services, drop the CA certificate(s) in `deployment/certificates/` alongside the existing `rootcafile.pem`.

The `watcher` container merges every CA mounted there with the system's public trust store at startup, via the standard `update-ca-certificates` tool, into `/etc/ssl/certs/ca-certificates.crt` — the file `REQUESTS_CA_BUNDLE` points to. This **extends** the trust store instead of replacing it, so public HTTPS endpoints (RSS feeds, CVE APIs, ransomware.live...) keep working alongside your internal ones.

See [deployment/README.md](https://github.com/thalesgroup-cert/Watcher/blob/master/deployment/README.md#corporate-proxy--custom-ca-certificates) for the exact `compose_apps.yaml` volume configuration and how to mount more than one CA file.

## Troubleshooting
### Remove the database

You may want to **reset** your database entirely, in case of troubleshooting or other. **This deletes all your data**: run `make backup` first if you may need it. The database is stored in the `db_watcher/` directory at the repository root:

    # from the deployment/ directory
    make down
    sudo rm -rf ../db_watcher
    make up

The database is created again with the credentials of `deployment/.env`. Don't forget to [migrate](#migrate), [create an admin user](#create-admin-user) and [populate the database](#populate-your-database).

### The database is unhealthy after a password change

`make up` stops with `dependency failed to start: container db_watcher is unhealthy`, and the health check of the database (`docker inspect db_watcher`) shows `Access denied for user 'watcher'`: `DB_USER`, `DB_PASSWORD` or `DB_ROOT_PASSWORD` changed in `deployment/.env` after the database was created, and MySQL keeps the credentials of its first start. Put the former values back in `deployment/.env`, or start from an empty database as described in [Remove the database](#remove-the-database) (**this deletes all your data**).

### A port is already in use
`make up` or `make dev` stops with `failed to bind host port 127.0.0.1:3306/tcp: address already in use` (or `9020`): another program of the host uses that port, often a MySQL installed for the manual setup. Stop it (`sudo service mysql stop`), or give the stack another port in `deployment/.env` (`DB_WATCHER_PORT=3307`, `WATCHER_PORT=9021`), then `make down` and start again: a container that failed to bind its port can stay without its network until it is created again.

### Unknown server host 'db_watcher'
- **With Docker:** the `db_watcher` container is not on the network of the stack (after a failed start, see above). `make down`, then `make up` or `make dev`, creates the containers again.
- **Without Docker:** `settings.py` looks for the database on `db_watcher` by default. Uncomment `DB_HOST=localhost` (and `DB_PASSWORD`) in the last section of the root `.env`, then export its variables again in the terminal that runs Watcher, see [Without Docker](#without-docker-manual-installation).

### Useful commands

From the `deployment/` directory:

    docker compose ps                       # state of the containers
    docker compose logs -f watcher          # follow the logs of Watcher
    docker compose exec watcher bash        # interactive shell in the running Watcher container
    docker compose exec watcher python manage.py shell

# Use Watcher

## User enrollment 

<p align="center">
    <img alt="The administration" src="static/admin-interface.gif" width="90%">
</p>
To create a simple user, staff user or admin user:

Connect to the `/admin` page:

   - Click on **Users**.
   - Click on **ADD USER**.
   - Enter the **Username** and **Password** and Click on **SAVE**.
   - Choose the permissions:
        * **Active** &rarr; Is the default one, site access for users
        * **Staff status** &rarr; Designates whether the user can log into this admin site.
        * **Superuser status** &rarr; Designates that this user has all permissions without explicitly assigning them.
   - You may enter an **Email address** for email notifications.
   - Click on **SAVE**.
 
## Subscribe to notifications

Receive notifications via different channels when subscribing to a topic.

To add a subscriber, follow these steps:

1. Go to the `/admin` page.
2. Click on **Subscribers**.
3. Click on **ADD SUBSCRIBER**.
4. Select the **USER**.
5. Choose your preferred notification channel from the following options:
   - **EMAIL**
   - **THEHIVE**
   - **SLACK**
   - **CITADEL**

Make sure to configure the necessary settings for each channel in your `.env` file.

The weekly report and breaking news have dedicated layouts for each channel: colored attachments in Slack, formatted HTML in Citadel, and a clean HTML version for emails. Summaries regenerated manually from the interface never send notifications. On Slack and Citadel every message stays short: its title is the link to the object in Watcher (a trendy word by its id, an alert, a site, a page), with no date line and no "Open in Watcher" link under it; a defanged domain is never a link, and a CVE of a summary is a link only when Watcher knows it. The e-mail keeps its date and its button.

### Configure your Email notifications

To configure Email, you need the following variables, in the `.env` file:

    # DJANGO EMAIL Configuration
    SMTP_SERVER=
    EMAIL_PORT=25
    EMAIL_USE_TLS=False
    EMAIL_USE_SSL=False
    EMAIL_HOST_USER=
    EMAIL_HOST_PASSWORD=
    EMAIL_FROM=

Follow these steps to get the required information:

1. Choose your email provider (example: Gmail, Outlook...)
2. Go to the email provider’s settings and generate the **SMTP configuration**:
   - For **Gmail**, detailed instructions can be found in [Google's SMTP documentation](https://support.google.com/a/answer/176600?hl=en).
   - For **Outlook**, you can refer to the [Outlook SMTP documentation](https://support.microsoft.com/en-us/office/pop-imap-and-smtp-settings-for-outlook-com-d088b986-291d-42b8-9564-9c414e2aa040) for more information.
3. Follow the instructions to retrieve the SMTP server, email port, and other necessary credentials.
4. Save these values in your `.env` file.
   - `SMTP_SERVER`
   - `EMAIL_PORT`
   - `EMAIL_USE_TLS`
   - `EMAIL_USE_SSL` 
   - `EMAIL_HOST_USER` 
   - `EMAIL_HOST_PASSWORD` 
   - `EMAIL_FROM` 

Now, you can restart your instance and the parameters will be taken into account:

    # from the deployment/ directory
    make down
    make up

### Configure your TheHive notifications

To configure TheHive, you need the following variables, in the `.env` file:

    # THE HIVE Setup
    THE_HIVE_URL=
    THE_HIVE_VERIFY_SSL=False
    THE_HIVE_KEY=
    # Ensure the custom field referenced here is CREATED IN THEHIVE. Otherwise, Alert exports to TheHive will be impacted
    THE_HIVE_CUSTOM_FIELD=watcher-id
    THE_HIVE_EMAIL_SENDER=watcher@watcher.com

Follow these steps to get the required information:

1. Go to your TheHive instance’s API section (typically located at `/account/api`).
2. Copy the API Key from this page and save it as `THE_HIVE_KEY` in your `.env` file.


3. Also, you need to set the URL of your TheHive instance as `THE_HIVE_URL` in your `.env` file.
4. For proper integration, Watcher uses a custom field in TheHive for its ticketing system. By default, this field is named **watcher-id** and should be set as `THE_HIVE_CUSTOM_FIELD` in your .env file.

    # Note: Ensure the custom field referenced here is CREATED IN THEHIVE. Otherwise, Alert exports to TheHive will be impacted

   You can modify the name of this custom field in your .env file to match your specific TheHive instance setup.

5. The **second custom** field is used to track the email sender and is defined as `THE_HIVE_EMAIL_SENDER`. By default, this is set to watcher@watcher.com. You can update this value in your .env file as needed.

Now, you can restart your instance and the parameters will be taken into account:

    # from the deployment/ directory
    make down
    make up

### Configure your Slack notifications

To configure Slack, you need the following variables, in the `.env` file:

    # SLACK Setup
    SLACK_API_TOKEN=
    SLACK_CHANNEL=

Follow these steps to get the required information:

1. Go to the [Slack API page](https://api.slack.com/apps).
2. Click on **Create New App**.
3. Choose **From scratch**.
4. Once your app is created, go to **OAuth & Permissions**.
5. Under **OAuth Scopes**, ensure you add the required permission:
   - `chat:write` (This allows your app to send messages to channels).
6. On **OAuth Tokens**, click on **Install App** to install the app to your workspace.
7. After installation, you will be provided with an **OAuth Access Token**. Copy this token and save it as `SLACK_API_TOKEN` in your `.env` file.
8. Lastly, create the channel in Slack if you haven’t already and save its name as `SLACK_CHANNEL` in the `.env` file.

Now, you can restart your instance and the parameters will be taken into account:

    # from the deployment/ directory
    make down
    make up

### Configure your Citadel notifications

To configure Citadel, you need the following variables, in the `.env` file:

    # CITADEL Setup
    CITADEL_API_TOKEN=
    CITADEL_ROOM_ID=
    CITADEL_URL=

Follow these steps to get the required information:

1. If you don't have an account, go to this link to create one: Citadel Team Documentation.
2. Create a **New Room**.
3. Retrieve the `CITADEL_ROOM_ID` from the room's settings. Copy the room's link, then extract the ID after `/#/room/` and add it to your .env file.
4. Next, visit this link: [Citadel Team Website](https://cds.thalesgroup.com/en/ercom/citadel) to request your `CITADEL_API_TOKEN`. This token will allow you to send automatic notifications.
5. For the `CITADEL_URL` variable, if you're using a public instance, the URL should be: [https://join.citadel.team/](https://join.citadel.team/). Otherwise, enter your customized instance URL.

Now, you can restart your instance and the parameters will be taken into account:

    # from the deployment/ directory
    make down
    make up

## Add your RSS source to Threats Detection

<p align="center">
    <img alt="Threats Watcher" src="static/threats-watcher.gif" width="90%">
</p>
As you know this feature allow the detection of emerging vulnerabilities, malwares using social networks & other RSS sources (www.cert.ssi.gouv.fr, www.cert.europa.eu, www.us-cert.gov, www.cyber.gov.au...)

Watcher currently provides hundreds of RSS cybersecurity sources ([Populate default RSS sources](#populate-your-database)).

However, you can add your RSS Cybersecurity source to your Watcher instance:

- First, make sure you have a URL leading to an RSS file (Atom 1.0, Atom 0.3, RSS 2.0, RSS 2.0 with Namespaces, RSS 1.0).
- Your RSS file must be composed of several articles.
- Please consider the use of https over http.

From the web interface (signed in, with the right to add sources):

- Go to **Threats Watcher** (`/#/threats_watcher`), **Sources** tab.
- Click **Add**, then **RSS sources**.
- Fill the feed URL, its country and its reliability (High 100 %, Medium 50 %, Low 20 %). Switch on **Add several, one per line** to paste a list; **Preview** shows what would be added.
- Click **Add**. The source is read at the next run (every 30 minutes); its last fetch status shows in the list.

You can still do it from the `/admin` page: **Sources** in the **THREATS_WATCHER** part, **ADD SOURCE**.


## Monitored Keywords and Rules

In **Threats Watcher > Monitored keywords**, each entry is either a **single word** or a **rule**. Watcher checks them against every article of the RSS sources it collects (every 30 minutes); nothing is searched anywhere else, so the words of a rule never leave Watcher.

- **A single word** matches inside longer words, ignoring case and accents. Each new article that mentions it counts as a mention, and the entry rises from *warm* to *hot* and *super hot* as the mentions add up (the level applies to every entry).
- **A rule** (tick *Rule: several words in the same article*) asks for **all** the words of "must contain all of" (logical AND), **at least one** of "and at least one of" (optional), and **none** of "never when it contains". Matching ignores case and accents, and can be limited to whole words (`apt` does not match `adapt`).

A rule keeps each article it matched, to review and archive from its drawer, and notifies once per article. A new rule only applies to the articles collected after it was created. Rules can be paused, singly or in bulk.

The notification **Keyword rule match** goes to Slack, Citadel and e-mail (the Threats Watcher subscribers who ticked *E-mail* and *Monitored Keywords*). Like every notification, it is **off until a superuser switches it on** in **Connectors > Notifications**.

## Manage Legitimate Domains

<p align="center">
    <img alt="Legitimate domains" src="static/legitimate-domain.gif" width="90%">
</p>


The **Legitimate Domains** module helps track company-approved domains, monitor expiry dates, and manage domain lifecycle.

### Add a Legitimate Domain

1. Navigate to the `/#/legitimate_domains` page
2. Click **Add domains**
3. Fill in the following fields:
   - **Domain name**: Company-owned domain (e.g., `company.com`); switch on **Add several, one per line** to paste a list
   - **Ticket** and **Contact**: Reference and responsible team/person
   - **Registered on**, **Domain expiry**, **Certificate expiry**: Dates (filled from RDAP / the certificate when left empty)
   - **Repurchased**: Mark if the domain was bought back
   - **Comments**

4. Click **Add**

Click a domain to open its details on the right (expiry, comments, MISP events, history of changes).

### Convert Monitored Site to Legitimate Domain

From the **Website Monitoring** module:
1. Go to `/#/website_monitoring`
2. Click a monitored website, then **Export** > **To Legitimate Domains** (or select several websites and use **Export** in the selection bar)
3. Check the details in the dialog
4. The domain moves to Legitimate Domains and stops being monitored as a malicious website

### RDAP Alerts for Legitimate Domains

Watcher automatically monitors RDAP changes for legitimate domains:
- **Registrar changes**: Alerts when domain ownership transfers
- **Expiry date updates**: one notification per expiry date, when it is 30 days away or less (a date the registry gave lately); a renewal re-arms it
- **Expired domains** (`legitimate_domain_expired`, off by default, on Slack, Citadel, e-mail and TheHive): from the day after the expiry date and for 30 days, each pass of the registry check (every 30 minutes) decides: a new date means no alert; a domain still registered in a grace, redemption or pending-delete status is *Expired, not renewed* (severity 2); a domain the registry no longer knows, twice in a row, is *Domain available, can be registered by anyone* (severity 3); a date passed for 7 days or more with the registry saying only `active` is *Expiry date passed, renewal not confirmed* (severity 1). An unreachable or unsure registry sends nothing and is asked again. Each level goes out once per expiry date (so at most three alerts, in rising order), at most 5 per pass, and a domain expired for more than 30 days is not alerted
- **Status changes**: Tracks available/disabled/registered transitions

Expiring domains and certificates are counted at the top of `/#/legitimate_domains` (a click filters the list) and on the Overview.

### Domains the Registry Does Not Know

A legitimate domain that the registry says does not exist is not yours (any more). After two answers in a row it goes to **Pending actions** ("Domain lost"): approving moves it to Website Monitoring, rejecting keeps it and it is not asked again. A name with a part before its registrable domain (`en.wordpress.com`) is never called lost.

After updating from 3.x, list the domains found before this release, then queue them with `--apply` (from the `deployment/` directory):

    docker compose exec watcher python manage.py queue_lost_domains

To compare a stored expiry date with what the registries say now (nothing is written):

    docker compose exec watcher python manage.py check_expiry_dates <domain>


## Bulk add and bulk actions

- **Add many items at once.** The add windows have a *One item per line* toggle, and accept a `.txt` or `.csv` file. A **Preview** shows what would happen without writing anything, then the summary lists each item as created, skipped or in error. **Undo this import** removes what the import created.
- **Act on several rows.** Tick rows in any table to edit, delete or export them in one go: to Legitimate Domains (the exported sites leave Website Monitoring and appear in the legitimate list), or to MISP.

## API Key Creation & Management

Connect to the `/admin` page:

- Click on **API Keys** in **Accounts** part.
- Click on **ADD API KEY**.
- Select the **expiration** date.
- Click on **SAVE**.

You must pass your API keys via the Authorization header. It should be formatted as follows: **`Authorization: Token <API_KEY>`** where **<API_KEY>** refers to the full generated API key.

### Browser sessions and scripts

The browser never holds the token of its session in a place a script of the page can read: the server keeps it in an `httpOnly` cookie (`knox_token`, `SameSite=Strict`, `Secure` when the page is served in HTTPS) and sets a second cookie, `session_active`, that only tells the page that there is a session. A request of the browser that changes something carries the CSRF token (`X-CSRFToken`, from the `csrftoken` cookie).

A script is not concerned: `POST /api/auth/login` still answers the token, and the `Authorization: Token <token>` header is accepted as before, on every route, as are API keys. `POST /api/auth/logout/` answers 204 as before (and clears the cookies of a browser); `POST /api/auth/logoutall/` ends every session of the user.

### Pagination

**Usage Examples:**

```bash
# Get first page with default size (100 items)
GET /api/data_leak/keyword/

# Get specific page
GET /api/data_leak/keyword/?page=2

# Customize page size (between 1 and 1000)
GET /api/data_leak/keyword/?page=1&page_size=50

# Maximum page size
GET /api/data_leak/keyword/?page=1&page_size=1000
```

**Response Fields:**
- `count`: Total number of items across all pages
- `next`: URL to the next page (null if last page)
- `previous`: URL to the previous page (null if first page)
- `results`: Array containing the actual items for the current page

**Notes:**
- Pagination is implemented across all major API endpoints
- Default page size is 100 items
- Maximum page size is 1000 items
- Every page of the web interface reads its lists through this pagination (with `ordering`, `search` and the filters of each list in the query string).

### Interactive API Documentation

Watcher ships with a fully auto-generated REST API documentation powered by **drf-spectacular**.

- **Swagger UI** - available at `/api/docs/` - interactive interface to browse every endpoint, inspect request/response schemas, and execute authenticated calls directly from the browser.
- **OpenAPI 3 schema** - downloadable at `/api/schema/` (JSON/YAML) for import into Postman, Insomnia, or any API client.

All six modules are fully covered, including the `/statistics/` endpoints and the CyberWatch Watch Rule engine.

Below, you will find our 6 modules with their API functions:

<details>

<summary>Threats Watcher</summary>  <br>

`^api/threats_watcher/trendyword/$`
- **HTTP Method:** GET, POST, PATCH, DELETE
- **Pagination:** No
- **Description:** 
  - **GET:** Returns a paginated list of trending words monitored by the application.
  - **POST:** Adds a new trending word to the monitored list.
  - **PATCH:** Updates an existing trending word in the monitored list.
  - **DELETE:** Removes a trending word from the monitored list.
- **Usage:** Used to get, add, update, or delete currently monitored trending keywords.

`^api/threats_watcher/bannedword/$`
- **HTTP Method:** GET, POST, PATCH, DELETE
- **Pagination:** No
- **Description:** 
  - **GET:** Returns a paginated list of banned words monitored by the application.
  - **POST:** Adds a new banned word to the monitored list.
  - **PATCH:** Updates an existing banned word in the monitored list.
  - **DELETE:** Removes a banned word from the monitored list.
- **Usage:** Used to get, add, update, or delete currently monitored banned keywords.

</details> <br>

<details>

<summary>Data Leak</summary> <br>

`^api/data_leak/keyword/$`
- **HTTP Method:** GET, POST, PATCH, DELETE
- **Pagination:** Yes (100 items per page by default)
- **Description:** 
  - **GET:** Returns a paginated list of keywords monitored for data leaks.
  - **POST:** Adds a new keyword to the monitored list for data leaks.
  - **PATCH:** Updates an existing keyword in the monitored list for data leaks.
  - **DELETE:** Removes a keyword from the monitored list for data leaks.
- **Usage:** Used to get, add, update, or delete keywords monitored for data leaks.

`^api/data_leak/alert/$`
- **HTTP Method:** GET, POST, PATCH, DELETE
- **Pagination:** Yes (100 items per page by default)
- **Description:** 
  - **GET:** Returns a paginated list of alerts related to data leaks.
  - **POST:** Adds a new alert for data leaks.
  - **PATCH:** Updates an existing alert for data leaks.
  - **DELETE:** Removes an alert related to data leaks.
- **Usage:** Used to get, add, update, or delete current alerts regarding data leaks.

</details> <br>

<details>

<summary>Website Monitoring</summary> <br>

`^api/site_monitoring/site/$`
- **HTTP Method:** GET, POST, PATCH, DELETE
- **Pagination:** Yes (100 items per page by default)
- **Description:** 
  - **GET:** Returns a paginated list of sites monitored by the application.
  - **POST:** Adds a new site to the monitored list.
  - **PATCH:** Updates an existing site in the monitored list.
  - **DELETE:** Removes a site from the monitored list.
- **Usage:** Used to get, add, update, or delete currently monitored sites.

`^api/site_monitoring/alert/$`
- **HTTP Method:** GET, POST, PATCH, DELETE
- **Pagination:** Yes (100 items per page by default)
- **Description:** 
  - **GET:** Returns a paginated list of alerts related to site monitoring.
  - **POST:** Adds a new alert related to site monitoring.
  - **PATCH:** Updates an existing alert related to site monitoring.
  - **DELETE:** Removes an alert related to site monitoring.
- **Usage:** Used to get, add, update, or delete current alerts regarding site monitoring.

`^api/site_monitoring/misp/$`
- **HTTP Method:** POST
- **Pagination:** No
- **Description:** 
  - **POST:** Exports a monitored site to MISP threat intelligence platform.
- **Usage:** Used to integrate site monitoring data with MISP.

`^api/site_monitoring/site/statistics/$`
- **HTTP Method:** GET
- **Pagination:** No
- **Description:**
  - **GET:** Returns aggregated statistics for site monitoring (total sites, malicious count, takedown requests, legal team cases).
- **Usage:** Used to display dashboard statistics.

</details> <br>

<details>

<summary>DNS Threats Monitored</summary> <br>

`^api/dns_finder/dns_monitored/$`
- **HTTP Method:** GET, POST, PATCH, DELETE
- **Pagination:** Yes (100 items per page by default)
- **Description:** 
  - **GET:** Returns a paginated list of monitored DNS domains.
  - **POST:** Adds a new DNS domain to the monitored list.
  - **PATCH:** Updates an existing monitored DNS domain.
  - **DELETE:** Removes a DNS domain from the monitored list.
- **Usage:** Used to get, add, update, or delete currently monitored DNS domains.

`^api/dns_finder/keyword_monitored/$`
- **HTTP Method:** GET, POST, PATCH, DELETE
- **Pagination:** Yes (100 items per page by default)
- **Description:** 
  - **GET:** Returns a paginated list of monitored DNS keywords.
  - **POST:** Adds a new keyword to the monitored list.
  - **PATCH:** Updates an existing monitored keyword.
  - **DELETE:** Removes a keyword from the monitored list.
- **Usage:** Used to get, add, update, or delete currently monitored DNS keywords.

`^api/dns_finder/dns_twisted/$`
- **HTTP Method:** GET, POST, PATCH, DELETE
- **Pagination:** Yes (100 items per page by default)
- **Description:** 
  - **GET:** Returns a paginated list of twisted DNS domains (typosquatting).
  - **POST:** Adds a new twisted DNS domain to the monitored list.
  - **PATCH:** Updates an existing twisted DNS domain in the monitored list.
  - **DELETE:** Removes a twisted DNS domain from the monitored list.
- **Usage:** Used to get, add, update, or delete currently monitored twisted DNS domains.

`^api/dns_finder/alert/$`
- **HTTP Method:** GET, POST, PATCH, DELETE
- **Pagination:** Yes (100 items per page by default)
- **Description:** 
  - **GET:** Returns a paginated list of DNS alerts.
  - **POST:** Adds a new DNS alert.
  - **PATCH:** Updates an existing DNS alert.
  - **DELETE:** Removes a DNS alert.
- **Usage:** Used to get, add, update, or delete current DNS alerts.

`^api/dns_finder/misp/$`
- **HTTP Method:** POST
- **Pagination:** No
- **Description:** 
  - **POST:** Exports DNS findings to MISP threat intelligence platform.
- **Usage:** Used to integrate DNS findings with MISP.

</details> <br>

<details>

<summary>Legitimate Domains</summary> <br>

`^api/common/legitimate_domains/$`
- **HTTP Method:** GET, POST, PATCH, DELETE
- **Pagination:** Yes (100 items per page by default)
- **Description:**
  - **GET:** Returns a paginated list of legitimate company-owned domains.
  - **POST:** Export a domain from Website Monitoring to the legitimate domains list. Payload includes: domain_name, ticket_id, contact, expiry, repurchased (bool), comments.
  - **PATCH:** Updates an existing legitimate domain.
  - **DELETE:** Removes a legitimate domain.
- **Usage:** Add a company-approved domain for expiry/contact monitoring and tracking.

`^api/common/legitimate_domains/statistics/$`
- **HTTP Method:** GET
- **Pagination:** No
- **Description:**
  - **GET:** Returns aggregated statistics for legitimate domains (total, repurchased, expired, expiring soon).
- **Usage:** Used to display dashboard statistics.

`^api/common/legitimate_domains/misp/$`
- **HTTP Method:** POST
- **Pagination:** No
- **Description:**
  - **POST:** Exports a legitimate domain to MISP threat intelligence platform.
- **Usage:** Used to integrate legitimate domain data with MISP.

</details> <br>

<details>

<summary>CyberWatch</summary> <br>

`^api/cyber_watch/cves/$`
- **HTTP Method:** GET
- **Pagination:** Yes (100 items per page by default)
- **Description:**
  - **GET:** Returns a paginated list of CVE alerts fetched from cve.circl.lu.
- **Usage:** Used to display CVE monitoring data in the CyberWatch dashboard.

`^api/cyber_watch/cves/statistics/$`
- **HTTP Method:** GET
- **Pagination:** No
- **Description:**
  - **GET:** Returns aggregated CVE statistics (total, critical, high, new today).
- **Usage:** Used to display the CVEStats KPI panel.

`^api/cyber_watch/ransomware/victims/$`
- **HTTP Method:** GET
- **Pagination:** Yes (100 items per page by default)
- **Description:**
  - **GET:** Returns a paginated list of ransomware victims fetched from ransomware.live and ransomlook.io.
- **Usage:** Used to display victim data in the CyberWatch dashboard.

`^api/cyber_watch/ransomware/statistics/$`
- **HTTP Method:** GET
- **Pagination:** No
- **Description:**
  - **GET:** Returns aggregated ransomware statistics (total victims, groups, new this week).
- **Usage:** Used to display the RansomwareStats KPI panel.

`^api/cyber_watch/watch-rules/$`
- **HTTP Method:** GET, POST, PATCH, DELETE
- **Pagination:** Yes (100 items per page by default)
- **Description:**
  - **GET:** Returns all defined watch rules.
  - **POST:** Creates a new keyword-based watch rule scoped to CVEs, ransomware victims, or both.
  - **PATCH:** Updates an existing watch rule.
  - **DELETE:** Removes a watch rule.
- **Usage:** Manage keyword alert rules from the CyberWatch dashboard.

`^api/cyber_watch/watch-rule-hits/$`
- **HTTP Method:** GET
- **Pagination:** Yes (100 items per page by default)
- **Description:**
  - **GET:** Returns all recorded rule hits (deduplicated matches between rules and incoming data).
- **Usage:** Display rule match history in the CyberWatch module.

</details> <br>

<details>

<summary>Threat Intelligence Summaries</summary> <br>

`^api/threats_watcher/summary/?type=weekly_summary`
- **HTTP Method:** GET
- **Pagination:** No
- **Description:**
  - **GET:** Returns the AI-generated weekly summary of threats detected by the watcher.
- **Usage:** Fetch and display the weekly threat intelligence report.

`^api/threats_watcher/summary/?type=breaking_news`
- **HTTP Method:** GET
- **Pagination:** No
- **Description:**
  - **GET:** Returns breaking news / high-priority alerts detected by the watcher.
- **Usage:** Fetch and display breaking news alerts.

`^api/threats_watcher/summary/?type=trendy_word_summary&keyword=<keyword>`
- **HTTP Method:** GET
- **Pagination:** No
- **Description:**
  - **GET:** Returns the existing AI-generated summary for a given trendy word (keyword).
- **Usage:** Retrieve a previously generated summary for a keyword.

`^api/threats_watcher/summary/by-keyword/<keyword>/`
- **HTTP Method:** GET
- **Pagination:** No
- **Description:**
  - **GET:** Trigger generation (or regeneration) of an AI summary for the specified keyword and return the generated result.
- **Usage:** Request backend to generate a new threat intelligence summary.

`^api/threats_watcher/summary/regenerate-weekly/`
- **HTTP Method:** POST
- **Pagination:** No
- **Description:**
  - **POST:** Regenerates the weekly report, subject to the global cooldown. Returns `502` with the most recent report if the generation fails.
- **Usage:** Used by the **Regenerate** button of the weekly report. Manual regenerations never send notifications.

`^api/threats_watcher/summary/by-keyword/<keyword>/regenerate/`
- **HTTP Method:** POST
- **Pagination:** No
- **Description:**
  - **POST:** Regenerates the AI summary of the given keyword, subject to the global cooldown.
- **Usage:** Used by the **Regenerate** button of keyword summaries.

`^api/threats_watcher/summary/by-keyword/<keyword>/regenerate-breaking/`
- **HTTP Method:** POST
- **Pagination:** No
- **Description:**
  - **POST:** Regenerates the breaking news alert of the given keyword, subject to the global cooldown.
- **Usage:** Used by the **Regenerate** button of breaking news.

`^api/threats_watcher/summary/config/`
- **HTTP Method:** GET, POST
- **Pagination:** No
- **Description:**
  - **GET:** Returns the global regeneration cooldown (`regenerate_cooldown_minutes`). Available to any authenticated user.
  - **POST:** Updates the cooldown, between 1 and 1440 minutes. Superusers only.
- **Usage:** Used by the regeneration buttons and the admin setting of the profile page.

</details> <br>

<details>

<summary>Connectors</summary> <br>

`^api/connectors/<connector_id>/set-default-llm/`
- **HTTP Method:** POST
- **Pagination:** No
- **Description:**
  - **POST:** Sets (`{"is_default_llm": true}`) or unsets (`{"is_default_llm": false}`) the connector as the Default AI. The former Default AI takes rank 1 of the AI fallback order when it works. Superusers only.
- **Usage:** Used by the **Use as the default AI** switch and by the arrows of the AI fallback order on the Connectors page.

`^api/connectors/llm-fallback-order/`
- **HTTP Method:** POST
- **Pagination:** No
- **Description:**
  - **POST:** `{"order": ["anthropic", "gemini"]}` puts the AIs already ranked in a new order and returns every connector. An AI joins the order once its test succeeds and leaves it when it is paused, changed or fails a test: adding or removing one here is refused (400). Superusers only.
- **Usage:** Used by the arrows of the AI fallback order on the Connectors page.

</details> <br>

### Specific Details

To obtain detailed information about a specific item, such as an alert, a monitored site, or any other entity in the system, you can access its details by appending `/(?P<pk>[^/.]+)/$` to the end of the corresponding API URL.

For instance, let's say you want to retrieve information about an alert with the ID "1". You would construct the URL as follows: `http://localhost:9020/api/site_monitoring/alert/1`

By making a GET request to this URL using your web browser, CURL, or any HTTP client, you will receive comprehensive details about the alert with the ID "1".

Following this pattern, you can easily navigate and retrieve specific information for any item in the system, ensuring efficient use of the available API endpoints.


## TheHive Export

Watcher provides automatic integration with [TheHive](https://strangebee.com/thehive/) for streamlined case management and incident response across multiple modules:

### Automatic Export from All Modules
- **Threats Watcher**: Automatically exports trending cybersecurity threats and buzzwords.
- **Data Leak**: Automatically creates alerts when data leaks are detected via keywords.
- **Website Monitoring**: Automatically creates alerts in TheHive when site changes are detected.
- **DNS Threats Monitored**: Automatically exports twisted DNS findings and certificate transparency alerts.
- **CyberWatch**: Automatically pushes CVE alerts and ransomware victim matches (rule hits) as tagged observables.

### TheHive Integration Features

Watcher provides comprehensive TheHive integration with intelligent automation and the following capabilities:

- **Automatic Alert Creation**: When threats are detected, Watcher automatically creates alerts in TheHive without manual intervention, ensuring immediate incident response workflow initiation.

- **Smart Case Management**: For existing cases, Watcher intelligently updates alerts by adding new observables and comments rather than creating duplicate alerts, maintaining case consistency and reducing noise.

- **Observable Enrichment**: Watcher automatically populates alerts with relevant observables (domains, IPs, URLs) and contextual tags based on the detection source and type, providing analysts with enriched threat intelligence.

- **Custom Field Integration**: Watcher uses custom fields to maintain proper relationships between alerts and the originating Watcher instance, enabling seamless cross-platform tracking.

- **Ticket ID Correlation**: For website monitoring, Watcher correlates alerts with existing ticket IDs to group related incidents and maintain proper case lineage.

This automated TheHive integration ensures immediate threat visibility and accelerates incident response workflows by eliminating manual alert creation and maintaining proper case relationships.

### Troubleshooting
If the export does not work as expected, this may be related to the configuration of your TheHive instance.

Ensure that your TheHive API configuration is properly set up in the `.env` file and that the custom fields are correctly configured:

- Verify TheHive connectivity and API permissions.
- Check custom field configuration in your TheHive instance.


## MISP Export
You can export monitored domains to [MISP](https://www.misp-project.org/) from two different modules:

### From Website Monitoring
- Go to **/website_monitoring** page.
- Add new domains to monitored list.
- Click on the **cloud button** next to each domain.

### From DNS Threats Monitored
- Go to **/dns_finder** page.
- View detected DNS alerts.
- Click on the **cloud button** next to each DNS finding.

### MISP Export Features

Watcher provides comprehensive MISP integration with intelligent cloud button indicators and the following capabilities:

- **Smart Cloud Button Status**: The cloud button appearance changes based on the domain's MISP status:
  - **Blue cloud button**: Domain is not yet exported to MISP.
  - **Green cloud button**: Domain already exists in MISP and is linked to an event.

- **Automatic Object Creation**: When exporting to MISP for the first time, Watcher automatically creates MISP objects during the export process.

- **Attribute Updates**: For domains already present in MISP, Watcher does not automatically overwrite existing attributes but allows users to manually add new IOC's. The user must manually trigger the update to add new IOC's to MISP, and Watcher only appends them without removing or overwriting current data to maintain data consistency.

- **Manual UUID Support**: During export, you can manually specify an existing MISP Event UUID to link your data to a specific MISP event.

- **UUID Display**: If a domain is already linked to a MISP event, Watcher displays the existing UUID for reference in the export dialog.

This enhanced MISP integration ensures seamless threat intelligence sharing and maintains proper relationships between your monitored assets and MISP events.

### Troubleshooting
If the export do not work as expected, this may be related with 
the version of your MISP instance.

In fact, if you are using an outdated MISP instance, the client API version will not correspond with your MISP instance version:

- Update MISP.

## DNS Threats

<p align="center">
    <img alt="DNS Threats" src="static/suspicious-domain-names-detection.gif" width="90%">
</p>

**DNS Threats** looks for domains that imitate yours, before they are used against you. When the [Suspicious](#suspicious) connector is set, a threat that was already judged **Dangerous** or **Suspicious** in a phishing reported to Suspicious says so in its details.

- Give the **domains** and the **keywords** of your organisation (**Monitored domains** and **Keywords** tabs).
- Watcher tries the look-alikes of each domain (dnstwist permutations, every two hours) and listens to the **Certificate Transparency** stream for new certificates that contain one of your keywords.
- Each look-alike that exists is a **threat**: open it to see why it was found, its DNS records and its history, set its status, and send it to MISP or TheHive.
- A **dangling DNS** check and a **subdomain takeover** check report the names of your domains that point to a service nobody owns anymore. Every name of the CNAME chain is matched against known providers. An alert is **confirmed** when the provider's 'not claimed' page is found, or when the target is gone where it can be claimed, and **suspected** on a weak sign. A probe that cannot tell changes nothing. The alert shows how exploitable the provider is. The re-check runs every 6 hours and can be tuned in `.env`:

```bash
DANGLING_PROBE_PROXY=env              # env, direct or a proxy URL
DANGLING_DNS_RESOLVERS=               # comma separated, empty for the system resolver
DANGLING_PENDING_RECHECK_HOURS=24     # hours before a pending name without CNAME is checked again
DANGLING_RECHECK_MAX_MINUTES=300      # a run stops after this many minutes
```

## Data Leak

<p align="center">
    <img alt="Data Leak" src="static/data-leak-detection.gif" width="90%">
</p>

**Data Leak** searches the paste sites and the code registries (Pastebin, StackOverflow, GitHub, GitLab, Bitbucket, APKMirror, npm...) for the **patterns** you give it: a domain, an internal name, a regular expression.

- Each page that matches becomes an **alert**: open it to read where it was found, take a **screenshot** of it (a leaked page is often deleted afterwards) and archive it once it is handled.
- To use the **Pastebin** scraping API you need a Pastebin pro account, and Watcher's public IP must be whitelisted (see [Pastebin scraping API](https://pastebin.com/doc_scraping_api)).
- The search runs every five minutes through SearxNG; the alerts go to the channels set in [Notifications](#connectors).

## Remove & Add to Blocklist

There is a **blocklist** to prevent a **false positive trendy words** from reappearing again.

To add **1** word:

- Go to **Threats Watcher** (`/#/threats_watcher`) and authenticate.
- Click the word (in the cloud or the list), then **Ban** in its details: it is added to the blocklist and removed from the trends.

To add **several** words:

- **Threats Watcher** > **Banned words** tab > **Add** > **Banned words**, one per line.

Or from the **/admin** page:

- Go to **/admin** page.
- Click on **Trendy words**.
- **Check** words that you want to remove & blocklist.
- Click on **Action** dropdown.
- Select "**Delete & Blocklist selected trendy words**".

## Overview

<p align="center">
    <img alt="The Overview" src="static/watcher-overview.gif" width="90%">
</p>

The home page (`/#/`) gathers the best of every module. **Customise**, in the header, lets you choose the blocks you want to see; the choice follows your account.

- **This week**: a greeting and the new detections of the last 7 days in one figure, with the count of each module (click one to open it).
- **Intelligence brief**: the latest AI summary, the breaking news of the last 24 hours or else the weekly report.
- **Modules**: one card per module with its figures, what is new this week and a red dot when something needs a look. Click a card to open the module. A visitor who is not signed in sees the public modules only.
- **Phishing reported** (signed in, when the [Suspicious](#suspicious) connector is set): the mails reported to Suspicious in the last 7 days, the share judged dangerous and the campaigns going on.
- **Latest detections** (signed in): the newest findings of every module in one list, newest first. The list scrolls.
- **Top vulnerabilities**: the CVEs with the highest score of the last 30 days.
- **Trending now**: the most mentioned words, with a dot for the reliability of their sources.
- The **setup guide** (signed in) lists the first steps to get started. Each person has their own: a step is ticked when you did it yourself, and stays ticked, until you hide the guide.

The trending words as a word cloud or as a **graph of the words linked by their articles**, and the **world map** (ransomware victims by country, or where the RSS sources come from) are on the Threats Watcher page.

Navigation is the sidebar on the left: a rail of icons that opens on hover, and stays open with the pin.

## CyberWatch Module

<p align="center">
    <img alt="Cyber Watch" src="static/cyber-watch.gif" width="90%">
</p>

CyberWatch is a standalone threat intelligence module that continuously fetches, correlates, and surfaces external threat data directly inside Watcher.

### CVE Monitoring

- Fetches CVEs from [cve.circl.lu](https://cve.circl.lu) on a 30-minute schedule.
- Stores CVE ID, severity, CVSS score, full description, and external references.
- **CVEs** tab: filter by severity (several at once, or "not scored yet"), publication date and whether a rule matched; each CVE opens with its description, references (NVD link) and the rules that matched it.
- **Exploited in the wild**: the CISA *Known Exploited Vulnerabilities* catalogue is read every day. A CVE listed there gets a red **Exploited** badge (**Exploited - ransomware** when ransomware groups are known to use it), with the date it was added and the date it should be fixed by, and can be filtered on. A notification tells when a CVE enters the catalogue.
- **EPSS**: the probability, given by [FIRST](https://www.first.org/epss/), that a CVE is exploited in the next 30 days, refreshed every day. It helps to sort what is not exploited yet but may be.
- **Advisories that are not CVEs**: the source also publishes advisories of its own (`OSV-`, `PYSEC-`, `GHSA-`, `DEBIAN-CVE-`). One that is about a CVE is kept under that CVE, so it is not counted twice; the others are kept under their own identifier.
- KEV and EPSS are two connectors (**Threat Intelligence** category), each with its **Test** button; leave their address empty to switch them off.

### Ransomware Intelligence

- Pulls ransomware group and victim data from [ransomware.live](https://ransomware.live) and [ransomlook.io](https://ransomlook.io).
- Stores victim name, ransomware group, country, sector, and attack date.
- **Ransomware** tab: filter by group, country, sector and date; a victim opens with its group (victims posted, latest post, description).

### Watch Rule Engine

Users can define keyword-based rules scoped to CVEs, ransomware victims, or both:

1. Navigate to `/#/cyber_watch`.
2. Click **New watch rule**.
3. Give it a name, choose what it watches (CVEs / ransomware victims / both), enter its keywords (one per line or separated by commas) and, if needed, exceptions. A preview shows what it would match in the data already collected.
4. Keep **Also record the matches in the CVEs and victims already collected** checked to start with them; new CVEs and victims are checked as they come in.
5. Matches land in the **Matches** tab, a triage inbox: open one to see why it matched, then archive it (the next one opens).

Notifications fire across all four channels (Email, Slack, Citadel, TheHive) for each rule hit.

## Monitored Pages

<p align="center">
    <img alt="Website monitoring" src="static/suspicious-domain-names-monitoring.gif" width="90%">
</p>

**Website Monitoring > Pages** follows the text of precise web pages, such as the blog of a researcher that has no RSS feed. It does not replace the monitoring of suspicious domains: it works on its own list.

For each page you give the address, a name, the share of the text that has to change for a notification (5 % by default), how often to look (15 minutes to a week, hourly by default), an optional CSS selector (only that part of the page is compared) and optional regular expressions of text to ignore.

- Watcher extracts the text of the page and leaves out scripts, menus, footers, forms, hidden elements, **dates, hours and counters** ("3 hours ago", "1,204 views"), so that what changes by itself does not count.
- The first check keeps a first version and notifies nothing. Each later check that finds a different text keeps a new **version** (50 by default, the oldest are deleted); a change at least as big as the threshold is notified.
- A page opens in a drawer with its versions and a **diff** between any two of them (added lines in green, removed lines in red). *Check now* runs a check at once.
- The monitoring of suspicious domains (Website Monitoring > Websites) follows the IP addresses, the mail (MX) records and the content of each domain, and spots a change of content with [TLSH](https://github.com/trendmicro/tlsh) fuzzy hashing; a precise page below follows its text instead.
- Only public `http(s)` addresses are visited: private, loopback and link-local addresses are refused, and so is a redirect that leads to one.

The notification **Monitored page change** goes to Slack, Citadel and e-mail (the Website Monitoring subscribers who ticked *E-mail*) and shows a few shortened lines of the change. It is **off until a superuser switches it on** in **Connectors > Notifications**.

## Screenshots

Watcher can keep screenshots of web pages, taken by a headless browser that runs in its own container (`screenshotter`). That browser executes the code of the pages it visits, so it is isolated: its own network, shared with Watcher only (no database, no other service), a read-only filesystem, no capability, limited memory, and it refuses anything that is not a public `http(s)` address, including each image, script and redirect a page asks for.

- **Monitored pages**: a screenshot is kept with every new version, so that a change can be compared **before / after** next to the text diff (*Text / Screenshots* in the drawer). A page can be left out in its form, and *Screenshot* takes one at once.
- **Data leaks** and **legitimate domains**: a *Take a screenshot* button in the drawer (it needs the right to change the object). A leaked page is often deleted afterwards: the screenshot keeps what it looked like. Every capture is written in the application log with who asked for it, because it is a visit from Watcher.
- Up to `SCREENSHOT_KEEP` (10) screenshots are kept per object. Some sites answer a robot with a "confirm you are human" page: Watcher does not try to get around it, and the screenshot then shows that page.

The browser leaves from the address of the server, with an ordinary Chrome user agent. To make it leave through a dedicated proxy, set `SCREENSHOT_PROXY` (`http://user:password@host:port` is accepted; the password is then visible in `docker inspect` and in the Helm manifest). A proxy that inspects TLS, or a page with an expired or self-signed certificate, makes the capture fail with a certificate error: `SCREENSHOT_IGNORE_HTTPS_ERRORS=1` accepts them, at the risk of storing the screenshot of a forged page, so it is off by default. `SCREENSHOT_SERVICE_URL` points Watcher to the service; set it to an empty value to switch the screenshots off. The service is in the `deployment/` stack (with its own network, shared with Watcher only) and in the Helm chart (off by default: build and push the image from `screenshotter/`, then set `screenshotter.enabled`; a network policy only lets Watcher in and keeps the browser away from private addresses).

## UDRP Tracking

Automated UDRP (Uniform Domain-Name Dispute-Resolution Policy) case monitoring integrated into Site Monitoring.

- Two new fields on monitored sites: `udrp_status` (`pending` / `won` / `lost` / `unknown`) and `udrp_last_checked`.
- A scheduled job queries the WIPO UDRP database every 6 hours for every site where `legal_team = True`.
- When a case is **won**, the domain is automatically transferred to Legitimate Domains.
- Notifications fire on all four channels (TheHive, Slack, Citadel, Email) when a decision is detected or changes.

## User Profile Page

<p align="center">
    <img alt="Activity and history" src="static/timeline-history.gif" width="90%">
</p>

A dedicated `/profile` route provides a centralised settings and preferences hub.

### Overview
- Displays user avatar (drawn, or a **photo you upload**: JPEG, PNG or WebP up to 2 MB, cut square and written again as a small JPEG), username, email, role badges (Superuser, Staff, groups), and group permissions.
- **Appearance**: avatar colour, and light or dark mode (also in the sidebar).
- **Change password** in the page header; sign out from the bottom of the sidebar.

### My activity
- Everything you changed in Watcher, with the same filters as the Activity page.

### Interface Preferences
- **Text size** (Appearance > Display): Very small (15 % smaller, for laptop screens), Small, Normal or Large. It is the only size setting; it is saved in your profile and applied on every page.
- The **typewriter effect** and the **waiting time between two regenerations** of an AI summary are set in the Overview of an AI connector (see [AI Connectors & Default AI](#ai-connectors--default-ai)).

## Connectors

<p align="center">
    <img alt="Connectors and notifications" src="static/notifications.gif" width="90%">
</p>

A dedicated `/connectors` page (**superusers**; everyone else only sees their own **Notifications**, see below) centralises configuration and health-check testing for every external integration Watcher can talk to: SMTP, Slack, Citadel, TheHive, MISP, LDAP, SSO/OIDC, CertStream, SearxNG, Suspicious, the CyberWatch feeds (CVE, Ransomware.live, RansomLook), WIPO UDRP, the LLM providers (OpenAI, Anthropic, Gemini, Ollama, Generic LLM Provider), and the primary MySQL database.

### How it works

- **At startup**, a connector's fields are seeded from the corresponding `.env` / `settings.py` variables described in [Static configuration](#static-configuration) the first time they're read - nothing changes for existing deployments, and a connector that's already configured via environment variables needs no action here.
- **Editing a value** from the dashboard (click **Edit** on a connector's card, which opens its **Configuration**) stores an override in the database, which takes effect immediately across the whole app - not just this page's own **Test** button. SMTP, Slack, Citadel, TheHive, MISP, CertStream, SearxNG, and the CyberWatch feeds all read their live configuration through this same override system, so changing a value here changes real app behaviour immediately, with no restart required.
- **Once a field has been saved here - even cleared to empty - it stops following `.env`/`settings.py`, for good.** Clearing a field is a deliberate "leave this blank" action, not a way to fall back to the environment default. Each field shows a **"From .env"** or **"Manually set"** badge so you always know which state it's in, and a **reset button** appears on manually-set fields to drop the override and resume following `.env`/`settings.py` live.
- **The base URL of the OpenAI, Anthropic and Gemini connectors** shows the official API URL known by LiteLLM, with a **"LiteLLM default"** badge, when neither the dashboard nor `.env` sets one. Resetting the field brings back the `.env` value, or this default URL.
- **Sensitive fields** (passwords, tokens, API keys) are encrypted at rest with Fernet and shown masked by default. Click the eye icon to show the value: a value you have just typed is shown as typed, a stored one is decrypted. The crossed-out eye hides it again.
- **Test** runs a real connectivity check (an SMTP handshake, an authenticated API call...) using the values currently saved for that connector, and reports success or failure directly on its card.
- **Two independent statuses** are shown per connector: **Configured** / **Incomplete** / **Disabled** reflects whether the required fields are filled in, while **Healthy** / **Unhealthy** / **Not tested yet** reflects the outcome of the last connectivity test. A connector can be fully configured and still unhealthy if the external service itself is unreachable.
- **A scheduled job tests every connector automatically every Monday at 06:00.** A Pending Action alert is only queued for connectors marked **Configured** that fail - a connector nobody has set up yet is still tested (to keep its health badge current) but doesn't raise noise. Repeated failures for the same connector don't create duplicate alerts - the existing pending one has to be resolved first. Manually clicking **Test** never creates an alert; only the scheduled run does.
- **Watcher watches itself every 10 minutes** (`health_check`, no network call): a job late by more than twice its period (plus 10 minutes) or failing 3 runs in a row, a connector whose last 3 calls failed, an AI that answers nothing, a CertStream listener that received no certificate for 15 minutes (unless the connector is paused), a RDAP job whose every lookup failed 3 runs in a row, no new article for 24 hours, and a Dangling DNS re-check that never catches up with its time budget. Each problem is one Pending Action (the bell), opened once, repeated every 24 hours while it lasts and resolved after 2 green checks. What is new, still open and recovered goes out as one message: Slack and Citadel through the **Watcher health problem** notification (off by default, and never through a paused connector), the e-mail to the superusers who ticked **E-mail me when Watcher itself has a problem** in the Administration card of their Profile (refused by the server to anyone else; a superuser without an e-mail address only sees the problems in the bell). A problem about a connector is never sent through that connector.
- **Health point.** `GET /api/common/health/` answers `200` with `{"status": "ok"}` or `{"status": "degraded", "problems": N}` when a health problem is open, and `503` (`down`) when the database or the jobs of Watcher are gone. The point is public and gives a status and a count only, never the detail of a problem. It can serve as the health check of the `watcher` container.
- Each connector shows its **plugin version** (e.g. `v1.0.0`) next to its category in the **Edit** window - a static, manually-maintained value for the connector definition itself, unrelated to the version of the external service it talks to.
- **MySQL, LDAP, and OIDC/SSO are read-only/informational**: their configuration always comes from `settings.py` and can't be changed from this page. For LDAP and OIDC this isn't a UI limitation - Django builds its authentication backends from `settings.py` once, at process startup, so an override wouldn't take effect without a restart anyway.

### Dashboard

- KPI cards summarise how many connectors are **Configured**, **Incomplete**, or **Disabled**, based on which of their required fields are currently filled.
- Search and filter connectors by name, category, configuration status, or health status.
- Connectors are grouped by category by default (Notifications, Threat Intelligence, Authentication, Database...). Toggle **Group by category** off to display a flat list instead.

### AI Connectors & Default AI

- Each LLM connector (OpenAI, Anthropic, Gemini, Ollama, Generic LLM Provider) has a **Use as the default AI** switch. The selected connector shows a **Default** badge and is used by every AI feature of Watcher.
- Only one connector can be the Default AI at a time: selecting a new one replaces the previous choice, which takes rank 1 of the AI fallback order when it works.
- **Select a Default AI** to choose which provider writes the summaries. Without one, the AI at rank 1 of the fallback order is used (an AI joins the order once its test succeeds); with no AI configured and tested, Watcher uses the **local AI** (the `llm` container).
- If the Default AI fails (service unreachable, invalid key, quota...), the AIs of the **AI fallback order** take over one after the other, then the **Local AI** connector (the `llm` container, downloaded at the first start).
- The **AI fallback order** panel, at the top of the Artificial Intelligence section, shows that order. An AI joins it at the end once its **Test** succeeds, and leaves it when it is paused, when a test fails, or when its settings change (until a new test succeeds); the weekly automatic check never changes it. Move an AI up or down with the arrows: moving rank 1 up makes it the Default AI, and the former Default AI takes rank 1. The down arrow of the Default AI makes the same swap. Each fallback gets `LLM_FALLBACK_TIMEOUT` seconds (60 by default) before the next one is tried. The panel folds with its arrow; folded, it shows the whole chain on one line.
- While no AI is ranked, the fallback of `FALLBACK_LLM_PROVIDER` is used instead, as before.
- The **Overview** of an AI connector shows its **usage** over 7, 30 or 90 days (calls, tokens in and out, and an estimated cost from the LiteLLM price list), and the settings of the AI summaries: the typewriter effect and the waiting time between two regenerations.


### Notifications Tab

The **Notifications** tab lists every notification Watcher can send, by module, with one pill per channel (Slack, Citadel, TheHive, Email).

- A **green pill (On)** sends that notification on that channel for the whole instance; an outlined **Off** pill does not. Click a pill to switch it.
- An **orange pill** is on but cannot deliver: the connector of that channel is not configured or failed its last test (hover it for the reason). The dot in each column header gives the state of the channel: green connected, orange not configured, red last test failed.
- A switch at the top of each column (**All on** / **All off**) sets a channel for every notification, and the counter of a module on a channel (`3/5`) sets that channel for the whole module.
- Each module heading says how many of its notifications are sent somewhere (`3/5 active`) and folds away with a click (**Collapse all** / **Expand all** for the whole list).
- **Search a notification** and **Active only** narrow the list; both are kept in the address.
- Click the name of a notification to choose what its message says and to see a preview.
- Slack and Citadel messages show the time (server time) after the module name, for example `DNS Threats · alert #17 · 27 Nov 16:42`.
- **Send a test to Slack / Citadel** (in the same panel) posts the saved message with fictional data, marked **[TEST]**, and notes it in the Deliveries tab of the connector.
- **Many alerts at once**: when a job run produces **4 or more** alerts of the same notification (suspicious domains, website changes, CVE or victim rule hits, new CVEs or victims), Slack and Citadel get **one message that lists them** (10 lines, then `... and N more`) instead of one each. Set `NOTIFICATION_DIGEST_THRESHOLD` in the `.env` file to change the number (`0` never groups). TheHive and the e-mail are not grouped.

### Notifications for everyone

A user without the administration opens **Notifications** from the menu: for each module, an **E-mail** switch (and the kinds of alert it sends) says what Watcher mails them. Only a module whose e-mail an administrator switched on sends anything.

### Suspicious

The **Suspicious** connector (**Threat Intelligence** category) reads [Suspicious](https://github.com/thalesgroup-cert/suspicious), the phishing analysis platform of the CERT. It is read only: nothing is sent to Suspicious, and only a verdict or a count comes back, never a reporter, a mail or a case.

- **Set it up**: give its address and the API token of an account of Suspicious that may read verdicts and statistics through the API (the CERT, CISO or Admin group), then click **Test**. Leave the address empty to switch it off. In the `.env` file: `SUSPICIOUS_URL`, `SUSPICIOUS_API_KEY`, `SUSPICIOUS_VERIFY_SSL`.
- **DNS Threats**: every ten minutes, the domains detected in the last 30 days are asked (50 at a time) and a domain already judged **Dangerous** or **Suspicious** in a reported phishing says so in the details of its threat. A domain without a verdict is asked again after a day. Nothing is created from what Suspicious knows: **Website Monitoring** keeps only the domains of your organisation.
- **Overview**: the block **Phishing reported** shows the mails reported in the last 7 days, the share judged dangerous and the campaigns going on. It is asked every ten minutes at most, and is not shown while the connector is off or paused.

### Connector Panel and Deliveries

Click a connector to open its panel on the right. Its address (`connector=` and `ctab=`) is kept in the URL.

- **Overview**: what the connector is, what it reads or sends, its status and its health.
- **Configuration**: its fields. A field that still holds the default of the library says so, and shows an example while it is empty.
- **Deliveries** (superusers): the last 100 things the connector did, newest first: a **Test**, the **Weekly check**, a **Notification** (sent or refused, with the reason) or an **AI call** (model, duration, error). Filter by kind. Older lines are dropped as new ones come in. The same list is available at `GET /api/connectors/<id>/deliveries/?kind=`.

### Scheduled Jobs

The **Scheduled jobs** tab (superusers) lists every job of Watcher: when it last ran, how long it took (and the trend of its last passes), what it counted, whether it failed or overran its cycle, whether it runs now and when it runs next. The last 50 passes of each job are kept.

## AI-Powered Threat Intelligence

<p align="center">
    <img alt="Weekly summary and breaking news" src="static/weekly-breaking-summary.gif" width="90%">
</p>

Watcher uses **Large Language Models (LLMs)** to turn trending cybersecurity topics into actionable threat intelligence: breaking news alerts, keyword summaries and a weekly threat report.

### LLM Gateway

All AI features go through a multi-LLM gateway built on [LiteLLM](https://github.com/BerriAI/litellm):

- **Supported providers**: OpenAI, Anthropic, Gemini, Ollama, and any other endpoint supported by LiteLLM (Generic LLM Provider)
- **Default AI**: Choose the provider used by Watcher from the [Connectors](#ai-connectors--default-ai) page
- **Automatic fallback**: If the Default AI does not answer, the AIs of the fallback order take over, then the local AI (the `llm` container). Without any AI, the breaking news and the weekly report use a template and a word has no summary, until the local AI is ready.

See [LLM Settings](#llm-settings) for the configuration. The model used is displayed under each summary, along with its generation date.

### Breaking News Detection

Watcher automatically detects rapidly trending cybersecurity keywords:

1. **Threshold-Based Alerts**: When a keyword appears ≥ `BREAKING_NEWS_THRESHOLD` times (default: 15), a breaking news alert is created
2. **Real-Time Notifications**: Floating messages with a bar that empties while they stay, then auto-dismiss
3. **Structured AI Summary**: Impact level, targeted sectors, threat actors, malware families and CVEs, with an alert score

**Configure in `.env`**:
```bash
BREAKING_NEWS_THRESHOLD=15  # Adjust sensitivity (lower = more alerts)
```

### Keyword Summaries

Clicking a trending word displays an AI summary of the related articles, with:

- **Extracted entities**: CVE identifiers, APT groups, malware families, MITRE ATT&CK techniques, targeted sectors and countries
- **Relevance score**: How relevant the topic is for your organization

### Weekly Threat Intelligence Reports

Automated weekly report of the top trending threats:

1. **Scheduled Generation**: Runs every `WEEKLY_SUMMARY_DAY` at `WEEKLY_SUMMARY_HOUR` (default: Thursday at 09:30)
2. **Threat Clustering**: The week's topics are grouped into at most 5 clusters, most severe first, each with a severity level and its first publication date
3. **Executive Summary**: A short overview of the week's threat landscape
4. **Display**: Clusters are open by default; use **Collapse All** / **Expand All** to toggle them. Your choice is remembered in your browser
5. **Sources**: each cluster ends with the sites it is based on, one link per site. The card of the report shows their icons, stacked, and each one opens an article

> CVEs and threat actors are only shown when they are explicitly cited in the source articles: a week whose news names no CVE identifier shows no CVE.

**Configure in `.env`**:
```bash
WEEKLY_SUMMARY_DAY=Thursday
WEEKLY_SUMMARY_HOUR=09:30
```

### Regenerate a Summary

The weekly report, breaking news and keyword summaries can be regenerated on demand with the **Regenerate** button:

- **Global cooldown**: To avoid repeated requests to the LLM, a cooldown shared by all users applies after each generation (default: 15 minutes). While the button is disabled, its tooltip shows the remaining time
- **Admin setting**: Superusers can adjust the cooldown from their [Overview of an AI connector](#ai-connectors--default-ai), from 1 minute to 24 hours
- **No notifications**: Manual regenerations only update the summary in Watcher and never send notifications
- **Safe failure**: If a regeneration fails, the current summary is kept and an error message is displayed

### Read a Summary

- A breaking news is shown for the **24 hours** that follow its generation, on the **Overview** and in **Threats Watcher**; then only the weekly report is left
- On the **Overview** and in **Threats Watcher**, the weekly report and the breaking news have the same card: the beginning of the text, the badges of the keywords (and **+N** for the others), when it was written and by which model (with the logo of its connector). **Read more** opens the whole text in a panel that scrolls; its address (`?read=weekly` or `?read=breaking`) can be shared.
- A visitor who is not signed in reads the summaries but sees no **Regenerate** button, and the server refuses to write one for them.
- **Writing is shown to everyone and survives a refresh**: while a summary is being written, the arrow of the button turns and its label is **Writing…**, for every user and even after the page is reloaded.
- Each regeneration adds a summary; the old ones are removed after `SUMMARY_RETENTION_DAYS` days (see [Data Retention](#data-retention)), the latest one of each kind never.

### Named Entity Recognition (NER)

Entity extraction is performed by the LLM as part of each summary. When no LLM is available, a local BERT-based model (`dslim/bert-base-NER`) is used as a fallback:

- **Extracted Entities**:
  - Persons (PER)
  - Organizations (ORG)
  - Locations (LOC)
  - Miscellaneous (MISC): Products, malware, tools

## User Interface Customization

<p align="center">
    <img alt="The themes" src="static/themes.gif" width="90%">
</p>

The global search opens with <kbd>Ctrl</kbd>+<kbd>K</kbd>; the filters and the sort of every page are kept in the address, so a link shares a view.

### Themes

Watcher offers **14 themes**, kept on your account and applied on every page. Open **User Profile > Appearance**:

- **Light**: Light, Paper, Sunrise, Clay Light.
- **Dark**: Darkly (the default), Clay, Christmas, Graphite, Midnight, Slate, High contrast, Cyber, The One, Metal.

The picker can be filtered by mode (light or dark) or by kind: standard, glass effects, high contrast, ambience. A badge says what sets a theme apart.Clay, Clay Light and Christmas are glass panels over a backdrop; Christmas adds snow that falls over the page and on the cards, with a cap of snow on each card.; 
**Background effects** sets how much of it is shown (Full, Calm or Off).

### Display

**User Profile > Appearance > Display** sets, whatever the theme: the **row density** (comfortable or compact), the **text size** (see [Interface Preferences](#interface-preferences)), **reduce animations** and **chart colours** that are safe for colour blindness. A button puts the theme, the effects and the display back to the defaults.

### Filters, Sorting and Selection

Every list follows the same rules:

1. **Filters, sort, page and the open object are kept in the address**: copy the link to send exactly what you see.
2. **The sort is done by the server**, on all the pages of the list, not only on the rows shown.
3. A row opens in a **panel on the right**, docked beside the list on a wide screen.
4. **Select** several rows to act on all of them; anything destructive asks for a confirmation first.

## Archived Alerts

Once you have processed an alert, you can archive it.

To archived **1** alert:

- Go to the alert that you want to archived.
- Select the "**disable**" **button**.

To archived **several** alerts:

- Go to **/admin** page.
- Click on **Alerts**.
- **Check** alerts that you want to archived.
- Click on **Action** dropdown.
- Select "**Disable selected alerts**".

# Update Watcher

Read the notes of the release on the [GitHub releases page](https://github.com/thalesgroup-cert/Watcher/releases) first: they list the migrations, the new variables and the breaking changes. Watcher uses the official image from **GitHub Container Registry (GHCR)**: `ghcr.io/thalesgroup-cert/watcher`.

## Update Process

The Compose files changed (new `screenshotter` and `llm` services) and `.env` is no longer part of the repository: keep your own `.env`, never copy `.env.example` over it, and add by hand the variables you miss. Open a terminal in the `deployment/` folder of your Watcher copy and run these commands, in this order:

1. `make backup`: saves the database in `deployment/backups/`.
2. `cp ../.env ../.env.backup`: makes a safety copy of your settings file.
3. `git checkout -- ../.env`, **only if** `git status` lists `.env` (an older version kept it in the repository): drops your changes in it (your copy is safe), so that the next step is not refused.
4. `git pull`: downloads the new version of Watcher, with the new [docker-compose.yml](https://github.com/thalesgroup-cert/Watcher/blob/master/deployment/docker-compose.yml).
5. `cp ../.env.backup ../.env`: puts your settings back.
6. `diff ../.env.example ../.env`: shows the settings that differ: add by hand the ones your `.env` misses (none is required, each has a default).
7. `diff .env.example .env`: same for the deployment settings of `deployment/.env`. If it still defines `DJANGO_SECRET_KEY` or `DATA_LEAK_SEARX_URL`, move the secret key to the root `.env` and delete both lines: `deployment/.env` would override the root `.env`.
8. `make down`: stops Watcher.
9. `make pull`: downloads the new images: Watcher, the screenshot service and the local AI.
10. `make migrate`: updates the database to the new version.
11. `make populate-db`: brings the analyst user groups up to date (and adds the new banned words and RSS sources).
12. `make up`: starts Watcher.
13. `docker compose logs -f llm`: follows the local AI while it downloads its model: it is ready at the line `listening on`.

The local AI container downloads a model of about 500 MB at its first start (a few minutes). Until then the summaries use a template and are written again afterwards. Nothing downloads? Set `HTTPS_PROXY` in `deployment/.env`, then `make up`. Stalled? `docker compose restart llm` resumes it.

No `make`? From the `deployment/` directory, use `docker compose down`, `docker compose pull`, `docker compose run --rm watcher python manage.py migrate`, `docker compose run --rm watcher python manage.py populate_db` and `docker compose up -d`.

Your instance still runs with the `docker-compose.yml` file at the repository root? It has been removed: follow [Migrating from the root docker-compose.yml](#migrating-from-the-root-docker-composeyml-breaking-change) first.

## Migrate & Populate the database (mandatory)

Updates the state of the database in accordance with all current models and migrations. Populate your database with hundred of banned words and RSS sources related to Cyber Security.

    # from the deployment/ directory
    make migrate
    make populate-db

## Migrating from the root docker-compose.yml (breaking change)

Older versions could be started with a `docker-compose.yml` file at the repository root (port 9002, fixed `10.10.10.x` addresses). That file has been removed: Watcher is deployed **only** from `deployment/`. The two setups do not store the database at the same place (a Docker volume for the root file, the `db_watcher/` directory for `deployment/`), so the data is moved with a dump. Follow these steps **in this order**, from the repository root, **before** `git pull`:

1. **Dump the database** with the old setup, still running:

        docker compose exec -T db_watcher sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --no-tablespaces --single-transaction "$MYSQL_DATABASE"' > watcher-db.sql

    Check that `watcher-db.sql` is not empty (`ls -lh watcher-db.sql`).

2. **Stop the old stack**, and keep a copy of your settings:

        docker compose down
        cp .env .env.backup

3. **Update the code**: `git pull` (the root `docker-compose.yml` disappears).

4. **Split your settings** between the two files:

        cd deployment
        make init     # creates deployment/.env from deployment/.env.example

    - Copy into `deployment/.env` the values of `TZ`, `DB_USER`, `DB_PASSWORD`, `DB_ROOT_PASSWORD`, `HTTP_PROXY` and `HTTPS_PROXY` of your root `.env` (keeping the same database credentials is the simplest: Watcher connects with them).
    - Then **remove** from the root `.env` the variables `TZ`, `DB_USER`, `DB_PASSWORD`, `DB_ROOT_PASSWORD`, `DB_HOST`, `DB_NAME`, `CA_PATH`, `SEARX_HOSTNAME`, `SEARX_COMMAND` and `CERTSTREAM_VERSION`. Keep its proxy lines (`HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY`), used without Docker only, and remove the `10.10.10.x` addresses from its `NO_PROXY`: they are no longer used. This command lists the variables still defined in both files, and must print only `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY`:

            comm -12 <(grep -oE '^[A-Za-z_][A-Za-z0-9_]*' ../.env | sort -u) <(grep -oE '^[A-Za-z_][A-Za-z0-9_]*' .env | sort -u)

5. **Start the new stack and restore the data** into its empty database:

        make up
        docker compose exec -T db_watcher sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"' < ../watcher-db.sql
        make migrate

6. **Check** Watcher on http://localhost:9020 (it was on port 9002). For remote access, see [Access Watcher remotely](#access-watcher-remotely-within-your-server-instance): Traefik needs `watcher` in `ALLOWED_HOSTS`.

7. Once everything works, delete the old database volume (`docker volume ls`, then `docker volume rm <project>_db_data <project>_db_log`, where `<project>` is the name of the directory of your Watcher copy) and `watcher-db.sql`.

The local AI downloads its model again in its new volume at its first start (about 500 MB).

## Managing Breaking Changes (optional)

If the release includes breaking changes, additional steps may be required. Here are the general steps to manage breaking changes:

1. **Review release notes or documentation**: Check the release notes or documentation for any information about breaking changes and specific instructions on how to handle them.

2. **Backup data**: Before proceeding with the update, it's advisable to backup any critical data to prevent loss in case of unexpected issues.

3. **Test in a staging environment**: If possible, test the update in a staging environment to identify any potential issues or conflicts with existing configurations or customizations.

4. **Update configurations**: Review and update any configurations or settings that may be affected by the breaking changes.

5. **Modify custom code**: If you have any custom code or scripts that rely on the previous version's functionality, you may need to modify them to work with the new version.

6. **Run additional migration scripts**: If provided, run any additional migration scripts or commands provided by the developers to handle specific breaking changes.

Always refer to the specific instructions provided with the update.

# Developers
To contribute, follow these steps in order: get the code, set up your environment, make and check your changes, then open a Pull Request. The rules of the project (commit messages, branch names, what a Pull Request must hold) are in [CONTRIBUTING.md](https://github.com/thalesgroup-cert/Watcher/blob/master/CONTRIBUTING.md).

## Before you start
For a new feature, open an [issue](https://github.com/thalesgroup-cert/Watcher/issues) first to discuss it. For a bug, check that it is not already reported.

## Get the code
- Install [Git](https://git-scm.com/downloads) if your machine does not have it (`git --version` to check).
- **Fork** the official repository: **Fork** button of [thalesgroup-cert/Watcher](https://github.com/thalesgroup-cert/Watcher), on GitHub.
- **Clone your fork**, and declare the official repository as `upstream` to keep your fork up to date:

    ```bash
    git clone <your_forked_repository.git>
    cd Watcher
    git remote add upstream https://github.com/thalesgroup-cert/Watcher.git
    ```

- **Create your branch from `test`**, the branch the Pull Requests go to (`feature/`, `fix/`, `docs/` or `refactor/`, see [CONTRIBUTING.md](https://github.com/thalesgroup-cert/Watcher/blob/master/CONTRIBUTING.md#branch-naming)):

    ```bash
    git fetch upstream
    git checkout -b feature/<name_of_the_new_feature> upstream/test
    ```

## Setup Watcher environment
Two ways to work on Watcher, pick one:

- **[With Docker (`make dev`)](#with-docker-make-dev)**: nothing to install but Docker; the code and the frontend are reloaded at each change.
- **[Without Docker (manual installation)](#without-docker-manual-installation)**: Python, Node.js and MySQL installed on your machine, Watcher started with `manage.py runserver`.

### With Docker (make dev)
Everything runs in Docker, like the production: you only need [Docker](https://docs.docker.com/install/) with Docker Compose v2, `git` and `make` (optional). Python, Node.js and MySQL are not installed on your machine.

- **Initialize**, from the clone of your fork (see [Get the code](#get-the-code); `make init` creates the two `.env` files and their secrets, see [Configure](#configure)):

    ```bash
    cd deployment
    make init
    ```

- **Start Watcher in development mode:**

    ```bash
    make dev
    ```

    The `watcher` image is built from your local sources (the first build takes a few minutes), then the whole stack starts in the foreground, with the logs:

    - **Python code**: each change under `Watcher/Watcher/` is copied into the `watcher` container and Gunicorn restarts (a few seconds). A change of `requirements.txt` or of the `Dockerfile` rebuilds the image.
    - **Frontend**: the `frontend` container (Node.js 22) installs the npm dependencies, then runs `npm run dev`: Vite rebuilds the bundle at each change of `Watcher/Watcher/frontend/src`, and Watcher serves it at once. Reload the page of your browser.
    - `DJANGO_DEBUG` is `True`.

- **On first run**, in another terminal, from `deployment/`: [migrate](#migrate), [create an admin user](#create-admin-user) and [populate the database](#populate-your-database):

    ```bash
    make migrate
    make superuser
    make populate-db
    ```

- **Open** http://localhost:9020.
- **Stop** with `Ctrl+C`, then `make down`.

Run a Django command in the running container, from `deployment/`:

      docker compose exec watcher python manage.py shell

A command that **writes a file** (`makemigrations`) writes it inside the container: `make dev` copies your sources into it, never back. See [Change a model](#change-a-model-adding-a-field-deleting-a-model) to get the migration file into your sources.

### Without Docker (manual installation)
Use a Linux server, we recommend the use of a Virtual Machine (Ubuntu 20.04 and Ubuntu 21.10 LTS in our case), with the clone of your fork (see [Get the code](#get-the-code)).

Then, follow the steps below:

- **Update and upgrade your machine:**

    ```bash
    sudo apt update && sudo apt upgrade -y
    ```

- **Install Python and Node.js:**

    ```bash
    sudo apt install python3 python3-pip python3-venv nodejs npm -y
    ```

    Watcher is built with **Node.js 22** (the version of the Docker image): install it from NodeSource or nvm if your distribution ships an older one.

- **Install the system dependencies** of `python-ldap`, of `mysqlclient` and of the tokenizers (Rust):

    ```bash
    sudo apt install -y libsasl2-dev python-dev-is-python3 libldap2-dev libssl-dev default-libmysqlclient-dev
    curl https://sh.rustup.rs -sSf | sh -s -- -y && source $HOME/.cargo/env
    ```

- **Move to the `Watcher/` folder** of the clone of your fork (the folder of `requirements.txt` and `package.json`), then **create and activate a Python virtual environment:**

    ```bash
    cd Watcher
    python3 -m venv .venv && source .venv/bin/activate
    ```

- **Install the Python dependencies,** then Torch (CPU version):

    ```bash
    pip install -r requirements.txt
    pip install --extra-index-url https://download.pytorch.org/whl/cpu torch==2.13.0 torchvision==0.28.0 torchaudio==2.11.0
    ```

- **Install the Node.js dependencies and build the frontend** once (Django serves the bundle; see [Modify the frontend](#modify-the-frontend) to rebuild it at each change):

    ```bash
    npm install
    npm run build
    ```

- **Install MySQL:**

    ```bash
    sudo apt install mysql-server -y
    sudo mysql_secure_installation
    ```

    Enter the root password, then answer `Y` to every question: it removes the anonymous users and the test database, disables the remote root logins, and reloads the rules.

- **Create the Watcher database and its user:** open the MySQL console with `sudo mysql`, then run:

    ```sql
    CREATE USER 'watcher'@'localhost' IDENTIFIED BY 'Ee5kZm4fWWAmE9hs!';
    GRANT ALL PRIVILEGES ON *.* TO 'watcher'@'localhost' WITH GRANT OPTION;
    CREATE DATABASE db_watcher;
    exit
    ```

    Check that MySQL runs: `systemctl status mysql.service`.

- **Give Watcher its settings** in the terminal that runs it. Without Docker, no `.env` file is read: `settings.py` only reads the environment variables. From the `Watcher/` folder where you are, create the root `.env`, one level up (`cp ../.env.example ../.env`), then in it:

    - fill the two secret keys (see [Configure](#configure)), and keep them: the saved credentials of the connectors need the same `CONNECTORS_ENCRYPTION_KEY` at each start;
    - uncomment the lines of its last section, **Without Docker only**: `DB_HOST=localhost`, and `DB_PASSWORD` with the password of the MySQL user above;
    - behind a proxy, fill `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY` (add your internal instances reached directly).

    Then export its variables, in each terminal that runs Watcher. `source .env` does not work: some values hold spaces or parentheses.

    ```bash
    openssl rand -base64 33                  # value of DJANGO_SECRET_KEY
    openssl rand -base64 32 | tr '+/' '-_'   # value of CONNECTORS_ENCRYPTION_KEY
    while IFS= read -r l; do case "$l" in ''|'#'*) ;; *) export "$l";; esac; done < ../.env
    ```

- **[Migrate](#migrate) the database,** from the Django project (`Watcher/Watcher/`):

    ```bash
    cd Watcher
    python3 manage.py migrate
    ```

- **Run Watcher:**

    ```bash
    python3 manage.py runserver
    ```

    It answers on http://localhost:8000.

## Architecture and credits

```mermaid
flowchart LR
    subgraph SRC["External sources"]
        RSS["RSS / CERT advisories"]
        CVE["CVE, CISA KEV, EPSS & ransomware feeds"]
        CT["Certificate Transparency"]
        WEB["Paste sites & code registries"]
        RSS ~~~ CVE ~~~ CT ~~~ WEB
    end

    subgraph HOST["Host server (Docker)"]
        TRAEFIK["Traefik<br/>TLS reverse proxy"]
        subgraph WATCHER["Watcher (Django)"]
            UI["React UI / Django admin"]
            API["Django REST API"]
            JOBS["Scheduled jobs (APScheduler)<br/>Threats · CyberWatch · DNS Threats<br/>Data Leak · Website Monitoring"]
            LLM["AI gateway (LiteLLM)"]
            CONN["Connectors"]
        end
        CERTSTREAM["CertStream"]
        SEARX["SearXNG"]
        SHOTS["Screenshotter<br/>isolated headless browser"]
        DB[("MySQL")]
    end

    AI["AI providers<br/>OpenAI · Anthropic · Gemini · Ollama"]

    subgraph OUT["Outputs"]
        HIVE["TheHive"]
        MISP["MISP"]
        CHAT["Slack / Citadel"]
        MAIL["Email (SMTP)"]
    end

    ANALYST(["Analyst"]) --> TRAEFIK --> UI
    UI <--> API
    API <--> DB
    JOBS <--> DB
    RSS & CVE --> JOBS
    CT --> CERTSTREAM --> JOBS
    WEB --> SEARX --> JOBS
    JOBS --> SHOTS
    JOBS --> LLM --> AI
    JOBS --> CONN
    API --> CONN
    CONN --> HIVE & MISP & CHAT & MAIL
```

Everything runs in one Django process, scheduler included: no Celery, no Redis.

Watcher leverages open source tools and libraries:

- [**LiteLLM**](https://github.com/BerriAI/litellm) - Unified gateway to the LLM providers powering threat intelligence summaries and entity extraction
- [**llama.cpp**](https://github.com/ggml-org/llama.cpp) - Runs the small local model (Qwen2.5-0.5B) in its own container, used when no LLM provider answers
- [**dslim/bert-base-NER**](https://huggingface.co/dslim/bert-base-NER) - Local Named Entity Recognition fallback for automatic IOC extraction
- [**certstream**](https://github.com/CaliDog/certstream-python) - Certificate Transparency monitoring
- [**dnstwist**](https://github.com/elceef/dnstwist) - Domain name permutation engine
- [**SearxNG**](https://github.com/searxng/searxng) - Privacy-respecting metasearch engine
- [**PyMISP**](https://github.com/MISP/PyMISP) - MISP threat intelligence platform integration
- [**TLSH**](https://github.com/trendmicro/tlsh) - Fuzzy hashing for content similarity detection
- [**mozilla-django-oidc**](https://github.com/mozilla/mozilla-django-oidc) - OpenID Connect authentication backend
- [**drf-spectacular**](https://github.com/tfranzel/drf-spectacular) - OpenAPI 3 schema generation and Swagger UI
- [**d3-geo**](https://d3js.org/d3-geo) and [**TopoJSON**](https://github.com/topojson/topojson-client) - World map and globe of the ransomware victims and of the sources
- [**MUI (Material UI)**](https://mui.com/) - React component library for KPI cards and charts
- [**DiceBear**](https://www.dicebear.com/) - Avatars of the profile. The "Fun Emoji" style is by [Davis Uche](https://www.instagram.com/davedirect3/), under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
- [**Playwright**](https://playwright.dev/) - Headless browser of the screenshotter, in its own isolated container

## Deploy a simple SMTP server to test the email notifications
If you are working on a test environment and willing to have email alerts, here is a simple way to configure the SMTP settings to make it work.
- Grab the docker-compose file: [here](https://github.com/rnwood/smtp4dev/blob/master/docker-compose.yml).
- Run the command: `docker compose up`
- The mails will be available here by default: `localhost:5000`
- Modify the mail settings in the root `.env` file (without Docker, export its variables again afterwards, see [Without Docker](#without-docker-manual-installation)):
    - `SMTP_SERVER=<address of the machine running smtp4dev>` (reachable from the `watcher` container: not `localhost`, which is the container itself)
    - `EMAIL_FROM=from@from.com`
- Launch Watcher: `make dev` (from `deployment/`), or `python Watcher/Watcher/manage.py runserver` without Docker (then `SMTP_SERVER=localhost` works)

## Unit Testing

Watcher includes comprehensive unit tests to ensure code quality and reliability. **When contributing new features, you must include corresponding unit tests.**

### Test Coverage & Technologies

The test suite covers all 6 main modules of Watcher:

- **Back-End Tests**: Python's standard unittest module
  - `common/tests.py`
  - `watcher/tests.py`
  - Module-specific test files for each component

- **Front-End Tests**:
  - Cypress specs for every page (`cypress/e2e/`), most of them with the API mocked (see [The test account](#the-test-account))

### Automated CI/CD Testing

All tests are **automatically executed** in our CI/CD pipeline using **GitHub Actions**:

- **Triggered on**: Push, Pull Requests, and manual workflow dispatch
- **Execution**: Both back-end and front-end tests run automatically
- **Coverage**: Full test suite validation before code integration

The CI/CD workflow ensures that:
- No broken code reaches the main branch
- All new features are properly tested

You can view the workflow of the Pull Requests at `.github/workflows/pull-request-tests.yml` and monitor test results in the **Actions** tab of the GitHub repository.


### The commands

`make test` runs the back-end tests only; the front-end tests have their own commands, `make front-test` with Docker.

#### Back-end tests (Django)

**With Docker**, Watcher started (`make up` or `make dev`), from the `deployment/` directory:

```bash
make test                     # all the Django unit tests
make test APP=dns_finder      # one module (any argument of manage.py test)
```

The tests run in the `watcher` container, against the MySQL of the stack (Django creates and removes its own `test_` database; `make test` allows the Watcher MySQL user to do it). With `make dev`, they test your local code.

**Without Docker**, from the Django project (`Watcher/Watcher/`), with the settings of [Without Docker](#without-docker-manual-installation) exported (`DB_HOST=localhost`...):

```bash
python manage.py test                     # all the tests
python manage.py test <module_name>       # one module
python manage.py test --verbosity=2       # verbose output
```

#### Front-end tests (Cypress)

The specs are in `Watcher/cypress/e2e/`. Most of them mock the API; three of them (`Connectors`, `Errors`, `Profile`) sign in for real with the test account (see [The test account](#the-test-account)).

**With Docker**, Watcher started (`make dev` tests your local frontend, `make up` the one of the image), from the `deployment/` directory:

```bash
make front-test                                   # all the specs
make front-test SPEC=cypress/e2e/Overview.cy.js   # one spec file (path from Watcher/)
make front-test TIMEOUT=15000                     # a slow machine: wait up to 15 s instead of 4 s
```

Cypress runs in its own image (`cypress/included`, at the version of `package-lock.json`: about 2 GB the first time), in the network of the `watcher` container: nothing to install. The containers come from `deployment/compose_tools.yaml`. The screenshots of the failures are in `Watcher/cypress/screenshots/`.

**Without Docker**, from the `Watcher/` directory (the one of `package.json`), with Node.js 22:

```bash
npm install
npx cypress install           # the Cypress binary (on Linux, it also needs the system libraries listed by Cypress)
npm run test:e2e              # headless, as the CI
npm run cypress:open          # the interactive runner
```

The specs reach Watcher on `baseUrl` of `cypress.config.js`, `http://127.0.0.1:8000` (`manage.py runserver`). Against the Docker stack instead, add `--config baseUrl=http://localhost:9020` (`npm run test:e2e -- --config baseUrl=http://localhost:9020`).

#### The test account

The specs that sign in use `expose.testCredentials` of `cypress.config.js`: the user `Watcher`, password `Watcher`, read with `Cypress.expose()` (`Cypress.env()` is deprecated, and `allowCypressEnv` is `false`). The CI creates it before running Cypress; on your machine, create it as the CI does, **on a development instance only**: it is a superuser whose password is public.

```bash
# With Docker (from deployment/)
docker compose exec watcher python manage.py shell -c "from django.contrib.auth.models import User; User.objects.filter(username='Watcher').exists() or User.objects.create_superuser('Watcher', 'cypress@watcher.com', 'Watcher')"
# Without Docker (from Watcher/Watcher/)
python manage.py shell -c "from django.contrib.auth.models import User; User.objects.filter(username='Watcher').exists() or User.objects.create_superuser('Watcher', 'cypress@watcher.com', 'Watcher')"
```

`make front-test` warns when this account is missing.

#### Build and lint

Before a commit that changes the frontend, check the types and the production build, then the lint: `make front-build` and `make front-lint` with Docker, `npm run build` and `npm run lint` without (see [Modify the frontend](#modify-the-frontend)).

### Development Guidelines

Here is the file structure of the test files in Watcher:
```
Watcher/
├── common/
│   └── tests.py
├── watcher/
│   └── tests.py
├── [module_name]/
│   └── tests.py
└── cypress/
    ├── e2e/
    └── support/
```

- **For new modules**, create a `tests.py` file following Django's testing conventions.
- **For frontend features**, add Cypress tests in the appropriate `cypress/e2e/` directory.

**When developing new features**, ensure your tests cover:
- Happy path scenarios
- Edge cases
- Error handling
- Input validation

<span style="color:red">**[IMPORTANT]** All Pull Requests must include tests for new functionality. PRs without adequate test coverage may be rejected.</span>

## Modify the frontend
If you need to modify the frontend `/Watcher/Watcher/frontend`:

- **With Docker**: start Watcher with `make dev` (see [With Docker (make dev)](#with-docker-make-dev)): its `frontend` container runs `npm run dev` for you.
- **Without Docker**: from `/Watcher/` (the folder of `package.json`), run the command below and let it run in background:

        npm run dev

Now, when modifying the frontend (React 19 + TypeScript + MUI, in `/Watcher/Watcher/frontend/src`), Vite rebuilds it into one file (`/Watcher/Watcher/frontend/static/frontend/main.js`, with `main.css`) that Django serves.

The code is organised by page: `features/<module>/` holds the API calls, the TanStack Query hooks and the components of one page (`features/overview` is the home page), `ui/` the shared building blocks (page header, tables, inspector, world map, charts) and `layouts/AppShell.tsx` the sidebar.

<span style="color:red">**[IMPORTANT]** When **commit** you have to run **1 time** the commands below (type check + production build, then lint):</span>

    npm run build
    npm run lint

With Docker, from `deployment/`: `make front-build` and `make front-lint`, with or without `make dev` running (Node.js runs in a container). During `make dev`, the production bundle that `make front-build` writes is served until your next change of the frontend.

## Migrations: Change the database schema
Migrations are Django’s way of propagating changes you make to your models 
(adding a field, deleting a model, etc.) into your database schema. They’re designed to be mostly automatic, 
but you’ll need to know when to make migrations, when to run them, and the common problems you might run into.

### The commands
There are several commands which you will use to interact with migrations and Django’s handling of database schema:
- `migrate`, which is responsible for applying and unapplying migrations.
- `makemigrations`, which is responsible for creating new migrations based on the changes you have made to your models.
- `sqlmigrate`, which displays the SQL statements for a migration.
- `showmigrations`, which lists a project’s migrations and their status.

### Change a model (adding a field, deleting a model...)
When you are **making a change to a model**, for instance, adding a new field to: **/Watcher/Watcher/data_leak/models.py**
Then, you need to create a new migration based on the changes you have made:
- **Without Docker**: go to **/Watcher/Watcher/** and run this command: `python3 manage.py makemigrations`
- **With Docker** (`make dev` running), from `deployment/`: run it in the container, then copy the new file into your sources (the container keeps it otherwise), here for `data_leak`:

        docker compose exec watcher python manage.py makemigrations
        docker compose cp watcher:/app/Watcher/data_leak/migrations/. ../Watcher/Watcher/data_leak/migrations/

    Then `git status` shows the new migration file, to commit with your change of the model.

<span style="color:red"> **[IMPORTANT]** Run the `makemigrations` command **only once**</span>, when you have made **all the changes**. 
Otherwise, it will create **several unnecessary migration files**.

## Build the documentation

The documentation site is built from this `README.md` (cut into pages), and from the docstrings of the code (the **Code reference**), with [Zensical](https://zensical.org), which reads the MkDocs configuration. Nothing of it is written twice: change the text here, or a docstring in the code, and the site follows.

- To change a page of the guide, edit this file. Keep a **blank line before a list** and **four spaces** to nest one.
- The pages of the code reference and the home page are written by `docs/build_pages.py` (the `MODULES` list holds one line per module). Write docstrings in the `:param x:` / `:return:` style.
- The menu is made by `docs/build_pages.py` from `docs/mkdocs.template.yml`.

To see the site while you write, with Docker, from the `deployment/` directory (nothing to install):

    make docs-serve    # to write and review: http://localhost:8000, rebuilt when a page changes (Ctrl+C to stop)
    make docs          # to check: builds the site once, into Watcher/docs/site/, then gives the hand back

After a change of this `README.md`, run the command again: the pages are cut from it when it starts.

Before a commit that changes the documentation, run `make docs`: it reports the problems of the site (a broken link, a missing page) and ends with `No issues found` when there are none. The `github-pages` workflow builds the site the same way.

Without Docker, from `/Watcher/`:

    pip install -r requirements-docs.txt
    cd docs
    python build_pages.py
    zensical serve

It opens on http://localhost:8000. The site is built and published to GitHub Pages by the `github-pages` workflow at each push on `master` that touches the documentation, the README or the code: there is nothing to commit but the sources.

## Commit, push and open a Pull Request
- **Check your work** first: [the tests](#the-commands) (`make test`, and `make front-test` for the frontend) and, for the frontend, the build and the lint (`make front-build`, `make front-lint`); for the documentation, [`make docs`](#build-the-documentation).
- **Commit** the files you changed, with a [Conventional Commits](https://www.conventionalcommits.org/) message (`feat:`, `fix:`, `docs:`...):

    ```bash
    git status
    git add <the files you changed>
    git commit -m "fix: short title" -m "Description"
    ```

- **Bring your branch up to date** with `test` before you push, if it moved meanwhile:

    ```bash
    git fetch upstream
    git rebase upstream/test
    ```

- **Push** your branch to your fork:

    ```bash
    git push origin feature/<name_of_the_new_feature>
    ```

- **Open the Pull Request** on GitHub, from your fork: **Contribute > Open pull request**, with **`test`** of `thalesgroup-cert/Watcher` as the base branch. Fill the template, and link the issue (`Fixes #123`).
- The CI runs the tests (back end and Cypress) on your Pull Request, then the team reviews it. Once approved, it is merged into `test`, then later into `master`.
