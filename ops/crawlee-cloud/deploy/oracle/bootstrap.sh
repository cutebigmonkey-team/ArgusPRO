#!/usr/bin/env bash
# Bootstrap Crawlee Cloud on an Oracle Always Free Ampere A1 (ARM64) VM.
# Run as root on the VM after Ubuntu 24.04 aarch64 is reachable over SSH.
# Does not purchase resources. Does not enable ARGUS_CLOUD_PROVIDERS.
set -euo pipefail

DOMAIN="${DOMAIN:?Set DOMAIN=api.example.com (DNS A record must point here)}"
ADMIN_EMAIL="${ADMIN_EMAIL:-admin@${DOMAIN}}"
CRAWLEE_REF="${CRAWLEE_REF:-v1.7.0}"
INSTALL_ROOT="${INSTALL_ROOT:-/opt/crawlee-cloud}"
COMPOSE_SRC="${COMPOSE_SRC:-}"

export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y --no-install-recommends ca-certificates curl git jq ufw openssl

if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker

ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable || true

mkdir -p "$INSTALL_ROOT"
if [[ ! -d "$INSTALL_ROOT/.git" ]]; then
  git clone --depth 1 --branch "$CRAWLEE_REF" https://github.com/crawlee-cloud/crawlee-cloud.git "$INSTALL_ROOT" \
    || git clone --depth 1 https://github.com/crawlee-cloud/crawlee-cloud.git "$INSTALL_ROOT"
fi
cd "$INSTALL_ROOT"

if [[ -n "$COMPOSE_SRC" && -f "$COMPOSE_SRC" ]]; then
  cp "$COMPOSE_SRC" "$INSTALL_ROOT/docker-compose.oracle.yml"
elif [[ -f /opt/arguspro/ops/crawlee-cloud/deploy/oracle/docker-compose.oracle.yml ]]; then
  cp /opt/arguspro/ops/crawlee-cloud/deploy/oracle/docker-compose.oracle.yml "$INSTALL_ROOT/docker-compose.oracle.yml"
else
  echo "Copy docker-compose.oracle.yml next to this script or set COMPOSE_SRC" >&2
  exit 2
fi
cp "$(dirname "$0")/Caddyfile" "$INSTALL_ROOT/Caddyfile" 2>/dev/null \
  || cp /opt/arguspro/ops/crawlee-cloud/deploy/oracle/Caddyfile "$INSTALL_ROOT/Caddyfile"

if [[ ! -f .env.prod ]]; then
  DB_PASSWORD="$(openssl rand -hex 24)"
  REDIS_PASSWORD="$(openssl rand -hex 24)"
  S3_SECRET="$(openssl rand -hex 24)"
  API_SECRET="$(openssl rand -hex 32)"
  PROXY_KEY="$(openssl rand -hex 32)"
  ADMIN_PASSWORD="${ADMIN_PASSWORD:-$(openssl rand -hex 12)}"
  cat > .env.prod <<EOF
DOMAIN=${DOMAIN}
DB_USER=crawlee
DB_PASSWORD=${DB_PASSWORD}
DB_NAME=crawlee_cloud
REDIS_PASSWORD=${REDIS_PASSWORD}
S3_ACCESS_KEY=crawlee
S3_SECRET_KEY=${S3_SECRET}
API_SECRET=${API_SECRET}
PROXY_ENCRYPTION_KEY=${PROXY_KEY}
ADMIN_EMAIL=${ADMIN_EMAIL}
ADMIN_PASSWORD=${ADMIN_PASSWORD}
MAX_CONCURRENT_RUNS=2
EOF
  chmod 600 .env.prod
  echo "Wrote $INSTALL_ROOT/.env.prod (admin password also printed once below)"
  echo "ADMIN_PASSWORD=${ADMIN_PASSWORD}"
fi

docker compose -f docker-compose.oracle.yml --env-file .env.prod pull || true
docker compose -f docker-compose.oracle.yml --env-file .env.prod up -d --build

echo "Waiting for API health..."
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:3000/health" >/dev/null 2>&1; then
    break
  fi
  sleep 5
done
curl -fsS "http://127.0.0.1:3000/health" || true
echo
echo "Crawlee Cloud bootstrap complete."
echo "Public API: https://${DOMAIN}/v2"
echo "Dashboard:  https://dashboard.${DOMAIN}"
echo "Create an API token in the dashboard, then set Hostless:"
echo "  ARGUS_CRAWLEE_CLOUD_BASE_URL=https://${DOMAIN}/v2"
echo "  ARGUS_CRAWLEE_CLOUD_TOKEN=<token>"
echo "Keep ARGUS_CLOUD_PROVIDERS=0 until live validation succeeds."
