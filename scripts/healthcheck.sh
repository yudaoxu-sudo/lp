#!/usr/bin/env bash
# 本地健康检查：服务停了 / 监控超过 5 分钟无成功快照 / 扫描超过 25 分钟没跑 → Telegram
set -euo pipefail
CFG=/etc/lp-monitor/config.json
STATE=/var/lib/lp-monitor/state.json
SCAN=/var/log/lp-scan/latest.json
TOKEN=$(python3 -c "import json;print(json.load(open('$CFG'))['telegram_bot_token'])")
CHAT=$(python3 -c "import json;print(json.load(open('$CFG'))['telegram_chat_id'])")
send() { curl -s -m 8 -X POST "https://api.telegram.org/bot$TOKEN/sendMessage" \
  -d "chat_id=$CHAT" -d "text=$1" -d "disable_web_page_preview=true" >/dev/null || true; }
problems=()
systemctl is-active --quiet lp-monitor || problems+=("lp-monitor 未运行")
systemctl is-active --quiet lp-scan.timer || problems+=("lp-scan.timer 未运行")
now=$(date +%s)
last=$(python3 -c "import json;print(json.load(open('$STATE')).get('last_success_at') or '')" 2>/dev/null || true)
if [ -n "$last" ]; then
  ts=$(date -d "$last" +%s 2>/dev/null || echo 0)
  [ $((now-ts)) -gt 300 ] && problems+=("仓位监控 $((now-ts))s 无成功快照")
fi
scanned=$(python3 -c "import json;print(json.load(open('$SCAN')).get('scanned_at') or '')" 2>/dev/null || true)
if [ -n "$scanned" ]; then
  ts=$(date -d "$scanned" +%s 2>/dev/null || echo 0)
  [ $((now-ts)) -gt 1500 ] && problems+=("扫链 $((now-ts))s 未更新")
fi
if [ ${#problems[@]} -gt 0 ]; then
  msg="【LP 健康】$(IFS='；'; echo "${problems[*]}")"
  send "$msg"
  echo "$msg"
fi
