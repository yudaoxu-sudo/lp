#!/usr/bin/env bash
# 恢复备份。会覆盖 /etc/lp-monitor/config.json 和 /var/lib/lp-monitor/state.json。
# 用法：sudo ./scripts/restore.sh /var/backups/lp/lp-backup-YYYY-MM-DD-HHMM.tgz
set -euo pipefail
[[ ${EUID} -eq 0 ]] || { echo 'Run as root' >&2; exit 1; }
[[ -f "${1:-}" ]] || { echo "Usage: $0 <backup.tgz>" >&2; exit 1; }
systemctl stop lp-monitor 2>/dev/null || true
tar xzf "$1" -C /
chown root:lpmon /etc/lp-monitor/config.json 2>/dev/null || true
chmod 640 /etc/lp-monitor/config.json 2>/dev/null || true
chown -R lpmon:lpmon /var/lib/lp-monitor /var/log/lp-monitor 2>/dev/null || true
systemctl start lp-monitor
systemctl is-active lp-monitor
