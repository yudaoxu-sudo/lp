#!/usr/bin/env bash
# 本地健康检查 + 自愈：服务停了 / 监控超过 5 分钟无成功快照 / 扫描超过 25 分钟没跑 → Telegram
# 自愈：没有活跃的 lp-monitor@ 实例就拉起；lp-value.timer / lp-scan.timer 停了就 start
# 维护模式：touch /etc/lp-maintenance 后只告警、不自动拉起（避免和手工停服打架）
# 测试开关：LP_HEALTHCHECK_DRY_RUN=1 只打印动作；LP_HEALTHCHECK_NO_SEND=1 不发电报
set -euo pipefail
CFG=/etc/lp-monitor/config.json
SCAN=/var/log/lp-scan/latest.json
MAINT=/etc/lp-maintenance
DRY=${LP_HEALTHCHECK_DRY_RUN:-0}
NO_SEND=${LP_HEALTHCHECK_NO_SEND:-0}
TOKEN=$(python3 -c "import json;print(json.load(open('$CFG'))['telegram_bot_token'])")
CHAT=$(python3 -c "import json;print(json.load(open('$CFG'))['telegram_chat_id'])")
send() {
  if [ "$NO_SEND" = "1" ]; then echo "[no-send] $1"; return 0; fi
  curl -s -m 8 -X POST "https://api.telegram.org/bot$TOKEN/sendMessage" \
    -d "chat_id=$CHAT" -d "text=$1" -d "disable_web_page_preview=true" >/dev/null || true
}
monitor_active() {
  systemctl list-units --type=service --state=active --no-legend "lp-monitor@*" | wc -l | tr -d " "
}

MONITOR_UNIT=$(systemctl list-units --type=service --state=active --no-legend "lp-monitor@*" | awk '{print $1}' | head -1)
if [ -z "$MONITOR_UNIT" ]; then
  MONITOR_UNIT=$(systemctl list-unit-files --type=service --state=enabled "lp-monitor@*" 2>/dev/null | awk '{print $1}' | head -1)
fi
STATE=""
if [ -n "$MONITOR_UNIT" ]; then
  STATE="/var/lib/lp-monitor/${MONITOR_UNIT#lp-monitor@}/state.json"
fi

problems=()
healed=()
healed_monitor=0

active=$(monitor_active)
if [ "$active" -lt 1 ]; then
  if [ -e "$MAINT" ]; then
    problems+=("没有活跃的 lp-monitor@ 实例（维护模式，不自动拉起）")
  elif [ "$DRY" = "1" ]; then
    healed+=("[dry-run] 会启动 $MONITOR_UNIT")
  elif [ -z "$MONITOR_UNIT" ]; then
    problems+=("没有可启动的 lp-monitor@ 实例（无 enabled unit）")
  elif systemctl start "$MONITOR_UNIT" 2>/dev/null; then
    sleep 2
    if [ "$(monitor_active)" -ge 1 ]; then
      healed+=("已自动启动 $MONITOR_UNIT")
      healed_monitor=1
    else
      problems+=("$MONITOR_UNIT 启动后仍无活跃实例")
    fi
  else
    problems+=("$MONITOR_UNIT 自动启动失败")
  fi
fi

failed=$(systemctl list-units --type=service --state=failed --no-legend "lp-monitor@*" | wc -l | tr -d " ")
[ "$failed" -eq 0 ] || problems+=("有 lp-monitor@ 实例处于 failed")

for unit in lp-value-onchain.timer lp-scan.timer; do
  if systemctl is-active --quiet "$unit"; then
    continue
  fi
  if [ -e "$MAINT" ]; then
    problems+=("$unit 未运行（维护模式，不自动拉起）")
    continue
  fi
  if [ "$DRY" = "1" ]; then
    healed+=("[dry-run] 会启动 $unit")
    continue
  fi
  if systemctl start "$unit" 2>/dev/null && systemctl is-active --quiet "$unit"; then
    healed+=("已自动启动 $unit")
  else
    problems+=("$unit 未运行，自动启动失败")
  fi
done

now=$(date +%s)
last=""
if [ -n "$STATE" ]; then
  last=$(python3 -c "import json;print(json.load(open('$STATE')).get('last_success_at') or '')" 2>/dev/null || true)
fi
if [ -n "$last" ]; then
  ts=$(date -d "$last" +%s 2>/dev/null || echo 0)
  if [ $((now-ts)) -gt 300 ] && [ "$healed_monitor" -eq 0 ]; then
    problems+=("仓位监控 $((now-ts))s 无成功快照")
  fi
fi
scanned=$(python3 -c "import json;print(json.load(open('$SCAN')).get('scanned_at') or '')" 2>/dev/null || true)
if [ -n "$scanned" ]; then
  ts=$(date -d "$scanned" +%s 2>/dev/null || echo 0)
  if [ $((now-ts)) -gt 1500 ]; then
    problems+=("扫链 $((now-ts))s 未更新")
  fi
fi


# --- gas / pipeline / executor checks (2026-10-27) ---
if ! systemctl is-active --quiet lp-policy-executor.timer; then
  problems+=("lp-policy-executor.timer 未运行")
fi
PIPE=/var/log/lp-pipeline/latest/cards.json
if [ ! -f "$PIPE" ]; then
  problems+=("pipeline cards 不存在")
else
  pts=$(stat -c %Y "$PIPE" 2>/dev/null || echo 0)
  if [ $((now-pts)) -gt 3600 ]; then
    problems+=("pipeline 超过 $((now-pts))s 未更新")
  fi
fi
GAS=$(python3 - <<PYGAS
import json,urllib.request
addr="0x30b2dbc73811079d0d3e0dd1f2b2fffd1a15c866"
try:
    body=json.dumps({"jsonrpc":"2.0","id":1,"method":"eth_getBalance","params":[addr,"latest"]}).encode()
    req=urllib.request.Request("https://bsc-dataseed.bnbchain.org",data=body,headers={"content-type":"application/json"})
    print(int(json.loads(urllib.request.urlopen(req,timeout=10).read())["result"],16)/1e18)
except Exception:
    print("-1")
PYGAS
)
if [ "$GAS" != "-1" ]; then
  if ! python3 -c "import sys;sys.exit(0 if float(\"$GAS\")>=0.0002 else 1)"; then
    problems+=("BNB gas 低：$GAS BNB")
  fi
fi

if [ ${#problems[@]} -gt 0 ] || [ ${#healed[@]} -gt 0 ]; then
  msg="【LP 健康】"
  if [ ${#problems[@]} -gt 0 ]; then
    msg+="问题：$(IFS='；'; echo "${problems[*]}")"
  fi
  if [ ${#healed[@]} -gt 0 ]; then
    if [ ${#problems[@]} -gt 0 ]; then
      msg+="；"
    fi
    msg+="自愈：$(IFS='；'; echo "${healed[*]}")"
  fi
  send "$msg"
  echo "$msg"
fi
