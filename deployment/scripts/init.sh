#!/usr/bin/env bash
# First setup of Watcher (make init), from deployment/. Run it again at will: it never overwrites a value you set.
#   - checks Docker, creates deployment/.env and the root .env from their .env.example
#   - generates, before the database exists, the secrets left empty (DJANGO_SECRET_KEY, CONNECTORS_ENCRYPTION_KEY in the
#     root .env) and the database passwords still at their example value (deployment/.env)
#   - writes DOMAIN_CORP into the Traefik rule, and generates the TLS certificates if missing
set -euo pipefail

echo "============================================"
echo "      WATCHER – CHECKLIST"
echo "============================================"

# Value of KEY in an env file, without its quotes (empty when the variable is absent or empty)
env_value() {
    sed -n "s/^$2=//p" "$1" | tail -n 1 | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/"
}

# Sets KEY=VALUE in an env file: replaces its line, or appends it (the generated values hold no "|" nor "&").
# The file holds secrets from then on: readable by its owner only.
set_env_value() {
    if grep -q "^$2=" "$1"; then
        sed -i "s|^$2=.*|$2=$3|" "$1"
    else
        printf '%s=%s\n' "$2" "$3" >> "$1"
    fi
    chmod 600 "$1"
}

# -------------------------------------------------
# 1. Required binaries
# -------------------------------------------------
echo "[1/6] Checking required binaries..."

# Check for docker binary
if ! command -v docker >/dev/null 2>&1; then
    echo "ERROR: Missing required binary: docker"
    exit 1
fi

# Check that docker supports the compose subcommand
if ! docker compose version >/dev/null 2>&1; then
    echo "ERROR: Docker Compose is not available (docker compose subcommand required)"
    exit 1
fi

# Check that this user can reach the Docker daemon (daemon started, user in the docker group)
if ! docker info >/dev/null 2>&1; then
    echo "ERROR: Cannot reach the Docker daemon. Start it (sudo systemctl enable --now docker)"
    echo "       and add your user to the docker group (sudo usermod -aG docker \$USER, then log in again)"
    exit 1
fi

# The secrets are generated with openssl, which also makes the certificates
if ! command -v openssl >/dev/null 2>&1; then
    echo "ERROR: Missing required binary: openssl"
    exit 1
fi

echo "→ OK"

# -------------------------------------------------
# 2. The two .env files
# -------------------------------------------------
echo "[2/6] Checking the .env files..."

if [ ! -f ".env" ]; then
    if [ -f ".env.example" ]; then
        cp .env.example .env
        chmod 600 .env
        echo "→ deployment/.env created from deployment/.env.example"
    else
        echo "ERROR: Missing both deployment/.env and deployment/.env.example"
        exit 1
    fi
else
    echo "→ deployment/.env present"
fi

# Load environment variables
set -a
. ./.env
set +a

APP_ENV="${WATCHER_PATH}.env"
if [ ! -f "$APP_ENV" ]; then
    if [ -f "${WATCHER_PATH}.env.example" ]; then
        cp "${WATCHER_PATH}.env.example" "$APP_ENV"
        chmod 600 "$APP_ENV"
        echo "→ root .env created from .env.example"
    else
        echo "ERROR: Missing both the root .env and .env.example"
        exit 1
    fi
else
    echo "→ root .env present"
fi

# -------------------------------------------------
# 3. Secrets
# -------------------------------------------------
echo "[3/6] Checking the secrets..."

# Once the database exists, a generated value could lock you out: the database passwords are only applied when it is
# created, and the saved connector credentials are encrypted with the key in use. Then only a warning is given.
DB_DATA="${ROOT_PATH}db_watcher/data"
DB_EXISTS=false
if [ -d "$DB_DATA" ] && [ -n "$(ls -A "$DB_DATA" 2>/dev/null)" ]; then
    DB_EXISTS=true
fi

# deployment/.env is loaded last by Docker Compose: a DJANGO_SECRET_KEY left in it (older templates had one) replaces
# the key of the root .env
if [ -n "$(env_value .env DJANGO_SECRET_KEY)" ]; then
    echo "→ WARNING: deployment/.env sets DJANGO_SECRET_KEY, which replaces the one of the root .env: remove that line"
fi

if [ -z "$(env_value "$APP_ENV" DJANGO_SECRET_KEY)" ]; then
    set_env_value "$APP_ENV" DJANGO_SECRET_KEY "$(openssl rand -base64 33)"
    echo "→ DJANGO_SECRET_KEY generated (root .env)"
else
    echo "→ DJANGO_SECRET_KEY already set"
fi

if [ -n "$(env_value "$APP_ENV" CONNECTORS_ENCRYPTION_KEY)" ]; then
    echo "→ CONNECTORS_ENCRYPTION_KEY already set"
elif [ "$DB_EXISTS" = false ]; then
    # A Fernet key: 32 random bytes in URL-safe base64
    set_env_value "$APP_ENV" CONNECTORS_ENCRYPTION_KEY "$(openssl rand -base64 32 | tr '+/' '-_')"
    echo "→ CONNECTORS_ENCRYPTION_KEY generated (root .env): keep a copy of it, the saved credentials need it"
else
    echo "→ WARNING: CONNECTORS_ENCRYPTION_KEY is empty and the database exists: Watcher uses the key built into the code."
    echo "           Not generated, the saved credentials would become unreadable (see Configure in the Install guide)"
fi

if [ "$DB_EXISTS" = true ]; then
    if [ "${DB_PASSWORD:-}" = "password" ] || [ "${DB_ROOT_PASSWORD:-}" = "rootpassword" ]; then
        echo "→ WARNING: the database exists with an example password: change it (see Troubleshooting in the guide)"
    else
        echo "→ Database passwords already set"
    fi
else
    if [ "${DB_PASSWORD:-}" = "password" ]; then
        set_env_value .env DB_PASSWORD "$(openssl rand -hex 16)"
        echo "→ DB_PASSWORD generated (deployment/.env)"
    fi
    if [ "${DB_ROOT_PASSWORD:-}" = "rootpassword" ]; then
        set_env_value .env DB_ROOT_PASSWORD "$(openssl rand -hex 16)"
        echo "→ DB_ROOT_PASSWORD generated (deployment/.env)"
    fi
    echo "→ Database passwords ready (applied when the database is created)"
fi

# -------------------------------------------------
# 4. Directory structure check
# -------------------------------------------------
echo "[4/6] Checking directory structure..."

DIRS=(
    "${ROOT_PATH}db_watcher"
    "${SEARX_PATH}"
    "${CA_PATH}"
)

for dir in "${DIRS[@]}"; do
    if [ -d "$dir" ]; then
        perms=$(stat -c '%a' "$dir" 2>/dev/null || stat -f '%Lp' "$dir")
        echo "→ Directory exists: $dir (permissions: $perms)"
    else
        echo "→ Directory missing: $dir (created at the first start)"
    fi
done

echo "→ Directory structure check complete"

# -------------------------------------------------
# 5. Traefik TLS config
# -------------------------------------------------
echo "[5/6] Checking the Traefik configuration..."
./scripts/replace-tls.sh

# -------------------------------------------------
# 6. Certificates
# -------------------------------------------------
echo "[6/6] Checking certificates..."
CERTFILE="$CA_PATH/certfile.pem"
KEYFILE="$CA_PATH/keyfile.pem"
ROOTCAFILE="$CA_PATH/rootcafile.pem"

if [ ! -f "$CERTFILE" ] || [ ! -f "$KEYFILE" ] || [ ! -f "$ROOTCAFILE" ]; then
    echo "→ Missing certificates, generating..."
    ./scripts/openssl-certificates-generator.sh default --force
    mv ./certificates/default/certfile.pem "$CERTFILE"
    mv ./certificates/default/keyfile.pem "$KEYFILE"
    mv ./certificates/default/rootcafile.pem "$ROOTCAFILE"
    echo "→ Certificates generated in $CA_PATH"
else
    echo "→ Certificates already present"
fi

# -------------------------------------------------
# Completion
# -------------------------------------------------
echo "============================================"
echo "    CHECKLIST COMPLETED"
echo "    Next: make pull, make up, then make migrate, make superuser and make populate-db"
echo "    Still yours to set, if needed (see Configure in the Install guide):"
echo "        - remote access: ALLOWED_HOSTS and CSRF_TRUSTED_ORIGINS in ${APP_ENV},"
echo "          DOMAIN_CORP in deployment/.env"
echo "        - keep a copy of CONNECTORS_ENCRYPTION_KEY (${APP_ENV})"
echo "============================================"
