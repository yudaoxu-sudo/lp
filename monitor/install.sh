#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
[[ ${EUID} -eq 0 ]] || { echo 'Run as root' >&2; exit 1; }
if [[ -e /etc/lp-monitor/config.json || -e /var/lib/lp-monitor/state.json ]]; then
  echo 'Existing deployment found; refusing to overwrite configuration or reset 24-hour trial.' >&2
  exit 1
fi
command -v node >/dev/null && command -v npm >/dev/null || {
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends nodejs npm ca-certificates
}
node -e 'if (!global.fetch || !AbortSignal.any) process.exit(1)'
getent passwd lpmon >/dev/null || useradd --system --home-dir /nonexistent --shell /usr/sbin/nologin lpmon
install -d -o root -g root -m 0755 /opt/lp-monitor
install -d -o root -g lpmon -m 0750 /etc/lp-monitor
install -d -o lpmon -g lpmon -m 0750 /var/lib/lp-monitor /var/log/lp-monitor
install -o root -g root -m 0644 monitor.mjs monitor.test.mjs package.json package-lock.json /opt/lp-monitor/
install -o root -g root -m 0755 install.sh /opt/lp-monitor/
install -o root -g lpmon -m 0640 config.json /etc/lp-monitor/config.json
(cd /opt/lp-monitor && npm ci --omit=dev --ignore-scripts && npm audit --omit=dev && node --test monitor.test.mjs)
install -o root -g root -m 0644 lp-monitor.service /etc/systemd/system/lp-monitor.service
systemd-analyze verify /etc/systemd/system/lp-monitor.service
# Probe must achieve quorum before service/24-hour clock is started.
runuser -u lpmon -- env TZ=Asia/Shanghai LP_MONITOR_CONFIG=/etc/lp-monitor/config.json node /opt/lp-monitor/monitor.mjs --probe
systemctl daemon-reload
systemctl enable --now lp-monitor.service
systemctl is-active lp-monitor.service
systemctl is-enabled lp-monitor.service
