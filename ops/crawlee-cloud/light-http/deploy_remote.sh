#!/usr/bin/env bash
# Deploy ARGUS light HTTP collectors on Oracle E2.1.Micro (x86_64, ~1 GiB).
# No Docker, no Chromium, no full Crawlee Cloud stack.
set -euo pipefail

DOMAIN="${DOMAIN:-crawlee.92.6.180.244.sslip.io}"
INSTALL_ROOT=/opt/argus-light
SRC_DIR="$(cd "$(dirname "$0")" && pwd)"

export DEBIAN_FRONTEND=noninteractive

echo "==> Security updates (safe unattended path)"
apt-get update -y
# Install unattended-upgrades if missing; enable security-only automatic updates.
apt-get install -y --no-install-recommends unattended-upgrades apt-listchanges ca-certificates curl
cat >/etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::Download-Upgradeable-Packages "1";
APT::Periodic::AutocleanInterval "7";
EOF
# Restrict to -security pocket where possible (Ubuntu 20.04).
if [[ -f /etc/apt/apt.conf.d/50unattended-upgrades ]]; then
  sed -i 's|^//\s*"\${distro_id}:\${distro_codename}-security";|"${distro_id}:${distro_codename}-security";|' \
    /etc/apt/apt.conf.d/50unattended-upgrades || true
fi
# Apply currently available security updates without a full dist-upgrade.
apt-get -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold \
  upgrade --with-new-pkgs \
  -o APT::Get::Always-Include-Phased-Updates=false \
  $(apt-get -s dist-upgrade | awk '/^Inst.*security/ {print $2}') || \
  apt-get -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold upgrade

echo "==> Install Caddy (HTTPS) — no Docker"
if ! command -v caddy >/dev/null 2>&1; then
  apt-get install -y --no-install-recommends debian-keyring debian-archive-keyring apt-transport-https
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | tee /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -y
  apt-get install -y caddy
fi

echo "==> Install light collector"
mkdir -p "$INSTALL_ROOT" /var/log/caddy
install -m 0755 "$SRC_DIR/server.py" "$INSTALL_ROOT/server.py"
chown -R ubuntu:ubuntu "$INSTALL_ROOT"

if [[ ! -f "$INSTALL_ROOT/.token" ]]; then
  python3 - <<'PY'
import secrets, pathlib
p=pathlib.Path('/opt/argus-light/.token')
p.write_text(secrets.token_urlsafe(32))
p.chmod(0o600)
PY
  chown ubuntu:ubuntu "$INSTALL_ROOT/.token"
fi

install -m 0644 "$SRC_DIR/argus-light.service" /etc/systemd/system/argus-light.service
DOMAIN="$DOMAIN" envsubst '${DOMAIN}' < "$SRC_DIR/Caddyfile" >/etc/caddy/Caddyfile
# envsubst may be missing — fallback
if ! command -v envsubst >/dev/null 2>&1; then
  sed "s/{\$DOMAIN:crawlee.92.6.180.244.sslip.io}/${DOMAIN}/" "$SRC_DIR/Caddyfile" >/etc/caddy/Caddyfile
fi
# Always write explicit domain site block
cat >/etc/caddy/Caddyfile <<EOF
${DOMAIN} {
	encode gzip
	reverse_proxy 127.0.0.1:8080
	header {
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
		X-Content-Type-Options nosniff
		Referrer-Policy no-referrer
		-Server
	}
}
EOF

echo "==> Firewall"
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable || true

echo "==> Enable services"
systemctl daemon-reload
systemctl enable --now argus-light.service
systemctl enable --now caddy
systemctl restart argus-light.service
systemctl reload caddy || systemctl restart caddy

echo "==> Health"
sleep 2
curl -fsS http://127.0.0.1:8080/health
echo
TOKEN="$(cat "$INSTALL_ROOT/.token")"
echo "TOKEN=${TOKEN}"
echo "PUBLIC=https://${DOMAIN}/v2"
echo "Done."
