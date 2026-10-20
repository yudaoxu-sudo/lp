#!/usr/bin/env bash
# 越界自动出重开计划：只生成计划 + 通知，不执行链上操作
set -u
source /etc/lp-exec/autoclaim.env
STATE=/var/lib/lp-exec/rebalance.state
LOG=/var/log/lp-exec/rebalance.log
SAMPLE=${SAMPLE_OVERRIDE:-$(ls -t /var/log/lp-monitor/$NFT_ID/samples-*.jsonl 2>/dev/null | head -1)}
[ -z "$SAMPLE" ] && exit 0
read -r STATUS TICK PRICE < <(tail -1 "$SAMPLE" | python3 -c "import sys,json;d=json.load(sys.stdin);print(d.get('status',''),d.get('tick',''),d.get('price_token1_per_token0',''))" 2>/dev/null)
[ "$STATUS" = "out_of_range" ] || exit 0
now=$(date +%s); last=$(cat "$STATE" 2>/dev/null || echo 0)
[ $((now-last)) -lt 21600 ] && exit 0
mkdir -p /var/lib/lp-exec /var/log/lp-exec
PLAN=$(/usr/bin/node /opt/lp-exec/lpexec.mjs plan-rebalance --nft "$NFT_ID" --investment "$INVESTMENT_ID" --price-range 10 --slippage-bps 50 2>&1)
USDT=$(echo "$PLAN" | python3 -c "import sys,json;print(json.load(sys.stdin).get('expected',{}).get('usdt',''))" 2>/dev/null)
BTW=$(echo "$PLAN" | python3 -c "import sys,json;print(json.load(sys.stdin).get('expected',{}).get('btw',''))" 2>/dev/null)
FILE=$(echo "$PLAN" | python3 -c "import sys,json;print(json.load(sys.stdin).get('plan',''))" 2>/dev/null)
[ -z "$FILE" ] && { echo "$(date '+%F %T') plan failed: $(echo "$PLAN" | head -c 200)" >> "$LOG"; exit 1; }
TOKEN=$(python3 -c "import json;print(json.load(open('/etc/lp-monitor/2846725.json'))['telegram_bot_token'])" 2>/dev/null)
CHAT=$(python3 -c "import json;print(json.load(open('/etc/lp-monitor/2846725.json'))['telegram_chat_id'])" 2>/dev/null)
MSG="【越界】NFT $NFT_ID 已出区间（tick $TICK，价格 \$$PRICE）。已生成重开计划：预计回收 ${USDT} USDT + ${BTW} BTW。确认后先执行全撤，再用回收金额加新池。计划：$FILE"
if [ "${DRY_RUN:-0}" = "1" ]; then echo "$MSG"; exit 0; fi
if [ -n "$TOKEN" ] && [ -n "$CHAT" ]; then
  curl -s -m 8 -X POST "https://api.telegram.org/bot$TOKEN/sendMessage" -d "chat_id=$CHAT" -d "text=$MSG" >/dev/null 2>&1 || true
fi
curl -s -m 8 -X POST "https://api.manus.im/api/webhook/triggers/77aa4a99-0fdd-4cea-b576-205dbd7a3d6e" -H "content-type: application/json" -d "{\"type\":\"rebalance_plan\",\"nft\":\"$NFT_ID\",\"status\":\"$STATUS\",\"tick\":\"$TICK\",\"price\":\"$PRICE\",\"expected_usdt\":\"$USDT\",\"expected_btw\":\"$BTW\",\"plan_file\":\"$FILE\"}" >/dev/null 2>&1 || true
echo "$now" > "$STATE"
echo "$(date '+%F %T') out_of_range plan=$FILE usdt=$USDT btw=$BTW" >> "$LOG"
