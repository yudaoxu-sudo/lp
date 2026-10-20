#!/bin/bash
# 用 Binance 仓位接口取准确美元值，写给监控读取
set -u
export PATH=$PATH:/usr/local/bin
OUT=/var/lib/lp-monitor/2846725/value.json
TMP="$OUT.tmp"
mkdir -p /var/lib/lp-monitor/2846725
baw defi position --binanceChainId 56 --json 2>/dev/null | python3 -c '
import sys, json, datetime
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(1)
data = d.get("data") or {}
total = float(data.get("deFiTotalValue") or 0)
rewards = 0.0
for proto in data.get("deFiProtocolVOList") or []:
    for pool in proto.get("poolList") or []:
        for pc in pool.get("positionCollectionList") or []:
            for pos in pc.get("positionList") or []:
                det = pos.get("positionDetail") or {}
                if str(det.get("positionIndex")) == "2846725":
                    for t in (pos.get("tokenList") or {}).get("reward") or []:
                        rewards += float(t.get("tokenAmount") or 0) * float(t.get("tokenPrice") or 0)
json.dump({"at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "total_value_usd": round(total, 4), "rewards_usd": round(rewards, 4)}, open(sys.argv[1], "w"))
' "$TMP" && mv "$TMP" "$OUT" && chown lpmon:lpmon "$OUT" && chmod 640 "$OUT"
