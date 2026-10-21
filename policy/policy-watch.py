#!/usr/bin/env python3
"""Evaluate LP policy on latest ledger snapshots and send Telegram P0/P1 alerts."""
import sqlite3, json, os, datetime, urllib.request, urllib.parse

DB = os.environ.get("LP_LEDGER_DB", "/var/lib/lp-ledger/ledger.db")
STATE = os.environ.get("LP_POLICY_STATE", "/var/lib/lp-policy/state.json")
POLICY = os.environ.get("LP_POLICY_FILE", "/etc/lp-policy/policy.json")

def load(p, d=None):
    try:
        with open(p) as f: return json.load(f)
    except Exception: return d

def save(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w") as f: json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, p)

def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def tg(token, chat, text):
    body = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode()).get("result", {}).get("message_id")

def main():
    pol = load(POLICY, {}) or {}
    st = load(STATE, {}) or {}
    c = sqlite3.connect(DB, timeout=20)
    c.row_factory = sqlite3.Row
    rows = c.execute("""
        SELECT p.id,p.pair,p.category,p.entry_value_usd,p.status,p.closed_at,
               s.at,s.status AS sstatus,s.value_usd,s.net_pnl_pct,s.out_minutes,s.tick,s.tvl_usd,s.our_share_pct
        FROM positions p JOIN snapshots s ON s.position_id=p.id
        WHERE s.at=(SELECT MAX(s2.at) FROM snapshots s2 WHERE s2.position_id=p.id)
    """).fetchall()
    out = []
    for r in rows:
        if r["closed_at"] or r["status"] == "closed": continue
        net = r["net_pnl_pct"] if r["net_pnl_pct"] is not None else 0.0
        om = r["out_minutes"] or 0.0
        status = r["sstatus"] or "inside"
        level = None; reason = None; action = None
        if net <= float(pol.get("hard_stop_pct", -18)):
            level, reason = "P0", "hard_stop"; action = "硬止损：立即撤池，不等确认"
        elif net <= float(pol.get("soft_stop_pct", -10)):
            level, reason = "P1", "soft_stop"; action = "软止损：撤 50%，重新评估"
        elif status != "inside" and om >= float(pol.get("out_confirm_min", 30)):
            level, reason = "P1", "out_of_range_30m"; action = "出区间已超 30 分钟：撤池或重开区间"
        elif (r["our_share_pct"] or 0) > float(pol.get("max_pool_share_pct", 2)):
            level, reason = "P1", "pool_share_gt_2pct"; action = "仓位占池子 TVL 超过 2%：减仓，防退出滑点"
        if not level: continue
        key = f"{r['id']}:{level}:{reason}"
        last = st.get(key, 0)
        cooldown = 3600 if level == "P0" else 21600
        if datetime.datetime.now().timestamp() - last < cooldown: continue
        zh = {"inside":"区间内","near_lower":"接近下界","near_upper":"接近上界",
              "below":"已涨破上界（出区间）" if r["id"].startswith("bsc:7688824") else "已跌破下界（出区间）",
              "above":"已跌破下界（出区间）" if r["id"].startswith("bsc:7688824") else "已涨破上界（出区间）"}.get(status, status)
        v = r["value_usd"] or 0; e = r["entry_value_usd"] or 0
        text = (f"【LP 风控】{level} · {r['pair']}\n"
                f"状态 {zh}\n"
                f"净值 ${v:.2f}" + (f"（入场 ${e:.2f}，{net:+.1f}%）" if e else "") + "\n"
                f"出界 {om:.0f} 分钟\n" + (f"池子 TVL ${r['tvl_usd']:.0f}，占比 {r['our_share_pct']:.2f}%\n" if r["tvl_usd"] and r["our_share_pct"] is not None else "") +
                f"建议 {action}\n"
                f"时间 {r['at']}")
        cfg1 = load("/etc/lp-monitor/2846725.json", {}) or {}
        cfg2 = load("/etc/lp-okx-monitor/config.json", {}) or {}
        token = cfg1.get("telegram_bot_token") or cfg2.get("telegram_bot_token")
        chat = cfg1.get("telegram_chat_id") or cfg2.get("telegram_chat_id")
        mid = tg(token, chat, text)
        st[key] = datetime.datetime.now().timestamp()
        c.execute("INSERT INTO actions(at,position_id,type,level,reason,tx_hash,details) VALUES(?,?,?,?,?,?,?)",
                  (now(), r["id"], "alert", level, reason, None, json.dumps({"message_id": mid, "net": net, "out_minutes": om}, ensure_ascii=False)))
        out.append({"id": r["id"], "level": level, "reason": reason, "message_id": mid})
    c.commit(); save(STATE, st)
    print(json.dumps({"ok": True, "alerts": out}, ensure_ascii=False))

if __name__ == "__main__": main()
