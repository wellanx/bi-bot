#!/usr/bin/env bash
# Idempotent Debian 12 VPS setup for BI-bot on port 8443 (does not touch VLESS on 443 or cert renewal on 80)
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$APP_DIR"

echo "[1/5] Ensuring 2G swapfile exists..."
if [ ! -f /swapfile ] && [ "$(swapon --show | wc -l)" -eq 0 ]; then
    fallocate -l 2G /swapfile
    chmod 600 /swapfile
    mkswap /swapfile
    swapon /swapfile
    grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
    echo "Swap 2G enabled."
else
    echo "Swap already configured."
fi

echo "[2/5] Ensuring Docker and Compose are installed from Debian 12 repositories..."
if ! command -v docker >/dev/null 2>&1; then
    apt-get update -y
    apt-get install -y docker.io docker-compose openssl curl
    systemctl enable --now docker
else
    echo "Docker already installed."
fi

if docker compose version >/dev/null 2>&1; then
    COMPOSE_CMD=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
    COMPOSE_CMD=(docker-compose)
else
    apt-get update -y && apt-get install -y docker-compose
    COMPOSE_CMD=(docker-compose)
fi

echo "[3/5] Preparing Docker Secrets in ./secrets/ ..."
mkdir -p secrets
chmod 700 secrets
[ -f secrets/jwt_secret.txt ] || openssl rand -hex 32 > secrets/jwt_secret.txt
[ -f secrets/aead_key.txt ] || openssl rand -base64 32 > secrets/aead_key.txt
[ -f secrets/webhook_secret.txt ] || openssl rand -hex 24 > secrets/webhook_secret.txt

if [ ! -s secrets/bot_token.txt ]; then
    echo ""
    echo "ACTION REQUIRED: put your BotFather token into $APP_DIR/secrets/bot_token.txt:"
    echo "  printf '%s' 'YOUR_BOT_TOKEN' > $APP_DIR/secrets/bot_token.txt && chmod 600 $APP_DIR/secrets/bot_token.txt"
    echo "And set PUBLIC_BASE_URL in $APP_DIR/.env (e.g. PUBLIC_BASE_URL=https://<VPS_IP>:8443)."
    echo "Then re-run: bash deploy/vps_setup.sh"
    exit 1
fi
chmod 644 secrets/*.txt

if [ ! -f .env ]; then
    echo "ACTION REQUIRED: create $APP_DIR/.env with PUBLIC_BASE_URL=https://<VPS_IP>:8443"
    exit 1
fi

echo "[4/5] Adding daily Caddy reload cron for short-lived Let's Encrypt IP cert..."
CRON_LINE="15 4 * * * docker exec bi_bot_caddy caddy reload --config /etc/caddy/Caddyfile --force >/dev/null 2>&1"
(crontab -l 2>/dev/null | grep -Fv "bi_bot_caddy caddy reload" || true; echo "$CRON_LINE") | crontab -

echo "[5/5] Building and starting BI-bot stack on :8443..."
"${COMPOSE_CMD[@]}" -f docker-compose.vps.yml up -d --build
sleep 3
"${COMPOSE_CMD[@]}" -f docker-compose.vps.yml ps
echo "Deployment complete."
