#!/usr/bin/env bash
# 每天 08:00 发一条 Telegram 摘要
set -u
CFG=/etc/lp-monitor/config.json
STATE=/var/lib/lp-monitor/2846725/state.json
SCAN=/var/log/lp-scan/latest.json
ALERTS=/var/log/lp-monitor/alerts.jsonl
TOKEN=$(python3 -c "import json;print(json.load(open('$CFG'))['telegram_bot_token'])")
CHAT=$(python3 -c "import json;print(json.load(open('$CFG'))['telegram_chat_id'])")
LOG=$(ls -t /var/log/lp-monitor/*/samples-*.jsonl 2>/dev/null | head -1)
POS_JSON=$(/usr/local/bin/baw defi position --binanceChainId 56 --json 2>/dev/null || true)
echo "$POS_JSON" > /tmp/lp-pos.json
python3 - "$STATE" "$SCAN" "$ALERTS" "$LOG" /tmp/lp-pos.json /etc/lp-monitor/2846725.json > /tmp/lp-summary.txt <<'PY'
import json,sys,datetime,os
state=json.load(open(sys.argv[1])); scan=json.load(open(sys.argv[2])) if os.path.exists(sys.argv[2]) else {}
alerts=[json.loads(l) for l in open(sys.argv[3])] if os.path.exists(sys.argv[3]) else []
day=(datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(hours=24)).isoformat()
recent=[a for a in alerts if a.get('at','')>=day]
last={}
if len(sys.argv)>4 and os.path.exists(sys.argv[4]):
    try: last=json.loads(open(sys.argv[4]).read().splitlines()[-1])
    except Exception: last={}
lines=[]
lines.append(f"仓位：status={last.get('status','-')}，价格=${last.get('price_token1_per_token0',0):.4f}，tick={last.get('tick','-')}")
pos={}
try: pos=json.load(open(sys.argv[5]))
except Exception: pos={}
try: cfgp=json.load(open(sys.argv[6]))
except Exception: cfgp={}
entry=cfgp.get("entry_usd")
total=float(pos.get("data",{}).get("deFiTotalValue") or 0)
rewards=0.0
for pr in pos.get("data",{}).get("deFiProtocolVOList",[]):
    for pool in pr.get("poolList",[]):
        for pc in pool.get("positionCollectionList",[]):
            for po in pc.get("positionList",[]):
                for t in po.get("tokenList",{}).get("reward",[]):
                    rewards += float(t.get("tokenAmount") or 0) * float(t.get("tokenPrice") or 0)
if entry and total: lines.append(f"净收益：{total+rewards-entry:+.2f} USD（总值 {total:.2f} + 未领 {rewards:.2f} − 入池 {entry:.2f}）")
lines.append(f"24h 告警：{len(recent)} 条" + (f"，最近 {recent[-1].get('reasons')}" if recent else ""))
if scan:
    top=scan.get('top') or []
    lines.append(f"扫链：合格 {scan.get('qualified',0)}，新 {scan.get('fresh',0)}，错误 {len(scan.get('errors') or [])}")
    if top: lines.append("候选：" + "、".join(f"{x['chain']}/{x['symbol']}({x['score']})" for x in top[:3]))
print("\n".join(lines))
PY
MSG="【LP 日报】$(cat /tmp/lp-summary.txt)"
curl -s -m 10 -X POST "https://api.telegram.org/bot$TOKEN/sendMessage" -d "chat_id=$CHAT" -d "text=$MSG" -d "disable_web_page_preview=true" >/dev/null || true
