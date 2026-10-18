#!/usr/bin/env bash
# 从零部署到一台新 Ubuntu（22.04/24.04）。
# 用法：
#   export LP_TELEGRAM_TOKEN='...'
#   export LP_TELEGRAM_CHAT='...'
#   sudo -E ./scripts/bootstrap.sh
set -euo pipefail

[[ ${EUID} -eq 0 ]] || { echo 'Run as root' >&2; exit 1; }
: "${LP_TELEGRAM_TOKEN:?LP_TELEGRAM_TOKEN is required}"
: "${LP_TELEGRAM_CHAT:?LP_TELEGRAM_CHAT is required}"

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq curl ca-certificates jq >/dev/null

if ! command -v node >/dev/null || [[ $(node -v | sed 's/v//;s/\..*//') -lt 18 ]]; then
  curl -fsSL https://deb.nodesource.com/setup_22.x | bash - >/dev/null
  apt-get install -y -qq nodejs >/dev/null
fi

install -d -o root -g root -m 0755 /opt/lp-monitor
install -d -o root -g lpmon -m 0750 /etc/lp-monitor 2>/dev/null || true
getent passwd lpmon >/dev/null || useradd --system --home-dir /nonexistent --shell /usr/sbin/nologin lpmon
install -d -o root -g lpmon -m 0750 /etc/lp-monitor
install -d -o lpmon -g lpmon -m 0750 /var/lib/lp-monitor /var/log/lp-monitor

install -o root -g root -m 0644 "$REPO_DIR"/monitor/monitor.mjs "$REPO_DIR"/monitor/monitor.test.mjs \
  "$REPO_DIR"/monitor/package.json "$REPO_DIR"/monitor/package-lock.json /opt/lp-monitor/
install -o root -g root -m 0755 "$REPO_DIR"/monitor/install.sh /opt/lp-monitor/
(cd /opt/lp-monitor && npm ci --omit=dev --ignore-scripts >/dev/null)

# 从模板生成配置，秘密只来自环境变量
jq --arg t "$LP_TELEGRAM_TOKEN" --arg c "$LP_TELEGRAM_CHAT" \
  '.telegram_bot_token=$t | .telegram_chat_id=$c' \
  "$REPO_DIR"/monitor/config.example.json > /etc/lp-monitor/config.json
chown root:lpmon /etc/lp-monitor/config.json
chmod 640 /etc/lp-monitor/config.json

install -o root -g root -m 0644 "$REPO_DIR"/monitor/lp-monitor.service /etc/systemd/system/lp-monitor.service
systemctl daemon-reload
systemctl enable --now lp-monitor.service
systemctl is-active lp-monitor.service
