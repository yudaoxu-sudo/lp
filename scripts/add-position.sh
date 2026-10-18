#!/usr/bin/env bash
# 新增一个监控仓位（每个 NFT 一个独立进程，互不影响）
# 用法：add-position.sh <nft_id> [label]
set -euo pipefail
NFT="${1:?usage: add-position.sh <nft_id> [label]}"
LABEL="${2:-nft-$NFT}"
CFG="/etc/lp-monitor/$NFT.json"
STATE="/var/lib/lp-monitor/$NFT"
LOG="/var/log/lp-monitor/$NFT"
[[ -f "$CFG" ]] && { echo "config exists: $CFG"; exit 1; }
install -d -o lpmon -g lpmon -m 0750 "$STATE" "$LOG"
python3 - "$NFT" "$STATE" "$LOG" > "$CFG" <<'PY'
import json,sys
nft,state,log=sys.argv[1:4]
cfg={"token_id":nft,"chain_id":56,
 "rpc_urls":["https://bsc-dataseed.bnbchain.org","https://bsc-dataseed.defibit.io","https://bsc-dataseed.ninicoin.io"],
 "interval_ms":60000,"rpc_timeout_ms":7000,"round_timeout_ms":50000,
 "confirmations":3,"max_block_age_seconds":120,"near_boundary_fraction":0.1,
 "price_alert_percent":5,"failure_threshold":3,"trial_hours":8760,
 "webhook_url":"","telegram_bot_token":"","telegram_chat_id":"",
 "state_dir":state,"log_dir":log}
print(json.dumps(cfg,indent=2))
PY
chown root:lpmon "$CFG"; chmod 640 "$CFG"
# 复用现有 Telegram 凭证
python3 - "$CFG" <<'PY'
import json,sys
c=json.load(open('/etc/lp-monitor/2846725.json')); p=sys.argv[1]; d=json.load(open(p))
d['telegram_bot_token']=c['telegram_bot_token']; d['telegram_chat_id']=c['telegram_chat_id']; d['webhook_url']=c.get('webhook_url','')
json.dump(d,open(p,'w'),indent=2)
PY
systemctl enable --now "lp-monitor@$NFT"
echo "started lp-monitor@$NFT  ($LABEL)"
