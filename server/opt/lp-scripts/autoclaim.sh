#!/usr/bin/env bash
# 自动领手续费：只 claim，不撤池/不加池；每天最多一次；收益低于阈值或 gas 占比过高则跳过
set -u
source /etc/lp-exec/autoclaim.env
STATE=/var/lib/lp-exec/autoclaim.state
TODAY=$(date +%F)
LOG=/var/log/lp-exec/autoclaim.log
mkdir -p /var/lib/lp-exec /var/log/lp-exec
log(){ echo "$(date '+%F %T') $*" >> "$LOG"; }

[ -f "$STATE" ] && [ "$(cat "$STATE" 2>/dev/null)" = "$TODAY" ] && { log "already claimed today"; exit 0; }

POS=$(/usr/local/bin/baw defi position --binanceChainId 56 --refresh --json 2>/dev/null)
[ -z "$POS" ] && { log "position query failed"; exit 1; }

read -r REW GAS_EST < <(echo "$POS" | python3 -c "
import sys,json
d=json.load(sys.stdin); r=0.0
for pr in d.get('data',{}).get('deFiProtocolVOList',[]):
  for pool in pr.get('poolList',[]):
    for pc in pool.get('positionCollectionList',[]):
      for po in pc.get('positionList',[]):
        for t in po.get('tokenList',{}).get('reward',[]):
          r += float(t.get('tokenAmount') or 0)*float(t.get('tokenPrice') or 0)
print(f'{r:.6f} 0')
" 2>/dev/null)
REW=${REW:-0}
log "rewards_usd=$REW threshold=$MIN_USD"
awk -v r="$REW" -v m="$MIN_USD" 'BEGIN{exit !(r>=m)}' || { log "below threshold"; exit 0; }

PREVIEW=$(/usr/bin/node /opt/lp-exec/lpexec.mjs preview claim --nft "$NFT_ID" --investment "$INVESTMENT_ID" 2>&1)
HASH=$(echo "$PREVIEW" | python3 -c "import sys,json;print(json.load(sys.stdin).get('hash',''))" 2>/dev/null)
INTENT=$(echo "$PREVIEW" | python3 -c "import sys,json;print(json.load(sys.stdin).get('intent',''))" 2>/dev/null)
GAS=$(echo "$PREVIEW" | python3 -c "import sys,json;d=json.load(sys.stdin);print(d.get('preview',{}).get('feeAndContract',{}).get('estimatedNetworkFee',{}).get('valueUsd') or 0)" 2>/dev/null)
[ -z "$HASH" ] || [ -z "$INTENT" ] && { log "preview failed: $(echo "$PREVIEW" | head -c 200)"; exit 1; }
log "preview hash=$HASH gas_usd=$GAS"
awk -v g="$GAS" -v r="$REW" -v m="$MAX_GAS_RATIO" 'BEGIN{exit !(g <= r*m)}' || { log "gas too high"; exit 0; }

if [ "${DRY_RUN:-0}" = "1" ]; then log "DRY_RUN skip execute"; exit 0; fi

RESULT=$(/usr/bin/node /opt/lp-exec/lpexec.mjs execute --intent "$INTENT" --confirm "${HASH:0:8}" --accept-limit 2>&1)
echo "$RESULT" >> "$LOG"
if echo "$RESULT" | grep -q '"success": true'; then
  echo "$TODAY" > "$STATE"
  TX=$(echo "$RESULT" | python3 -c "import sys,json;print(json.load(sys.stdin).get('result',{}).get('data',{}).get('txHash',''))" 2>/dev/null)
  TOKEN=$(python3 -c "import json;print(json.load(open('/etc/lp-monitor/2846725.json'))['telegram_bot_token'])" 2>/dev/null)
  CHAT=$(python3 -c "import json;print(json.load(open('/etc/lp-monitor/2846725.json'))['telegram_chat_id'])" 2>/dev/null)
  if [ -n "$TOKEN" ] && [ -n "$CHAT" ]; then
    curl -s -m 8 -X POST "https://api.telegram.org/bot$TOKEN/sendMessage" -d "chat_id=$CHAT" -d "text=【自动领费】已领 \$$REW，tx $TX" >/dev/null 2>&1 || true
  fi
  log "claimed ok tx=$TX"
else
  log "claim failed"
  exit 1
fi
