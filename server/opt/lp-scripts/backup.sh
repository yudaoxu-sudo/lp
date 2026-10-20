#!/usr/bin/env bash
# 备份配置、状态和最近日志。
# 用法：sudo ./scripts/backup.sh [/var/backups/lp]
set -euo pipefail
DEST="${1:-/var/backups/lp}"
mkdir -p "$DEST"; chmod 700 "$DEST"
STAMP=$(date +%F-%H%M)
OUT="$DEST/lp-backup-$STAMP.tgz"
tar czf "$OUT" \
  /etc/lp-monitor \
  /var/lib/lp-monitor \
  /var/log/lp-monitor \
  /var/log/lp-scan \
  /var/log/lp-exec 2>/dev/null || true
chmod 600 "$OUT"
echo "$OUT"
# 只保留最近 14 份
ls -1t "$DEST"/lp-backup-*.tgz 2>/dev/null | tail -n +15 | xargs -r rm -f
