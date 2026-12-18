#!/usr/bin/env bash
# Writes DOMAIN_CORP (deployment/.env) into the Traefik rule of traefik/dynamic/tls.yaml: the line marked "To Be Changed".
# Run by make init, up, dev and deploy, so a new DOMAIN_CORP is applied at the next start. The example value of
# .env.example is skipped. To write the rule by hand, remove the "To Be Changed" marker from that line.
set -Eeuo pipefail

while IFS='=' read -r key value || [ -n "$key" ]; do
    if [[ -z "$key" ]] || [[ "$key" == \#* ]]; then continue; fi
    value="${value#\"}"; value="${value%\"}"
    value="${value#\'}"; value="${value%\'}"
    export "$key=$value"
done < .env

EXAMPLE_DOMAIN="your.corporate.domain"

update_tls_yaml() {
    local tls_file="${TRAEFIK_PATH}/dynamic/tls.yaml"
    if [ ! -f "$tls_file" ]; then
        echo "→ tls.yaml not present in Traefik dynamic path"
        return 0
    fi
    if [ -z "${DOMAIN_CORP:-}" ] || [ "$DOMAIN_CORP" = "$EXAMPLE_DOMAIN" ]; then
        echo "→ DOMAIN_CORP not set in deployment/.env: tls.yaml unchanged (local access: http://localhost:${WATCHER_PORT:-9020})"
        return 0
    fi
    local tmp_file="${tls_file}.tmp"
    sed "/To Be Changed/s/Host(\`[^\`]*\`)/Host(\`${DOMAIN_CORP}\`)/" "$tls_file" > "$tmp_file"
    mv "$tmp_file" "$tls_file"
    echo "→ tls.yaml: Traefik answers for ${DOMAIN_CORP}"
}

update_tls_yaml
