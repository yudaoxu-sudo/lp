#!/usr/bin/env python3
"""OKX wallet PancakeSwap V3 LP monitor: range/price alerts via Telegram."""
import json, math, os, sys, time, urllib.request, datetime

CFG = os.environ.get("OKX_MONITOR_CONFIG", "/etc/lp-okx-monitor/config.json")
cfg = json.load(open(CFG))
STATE = cfg.get("state_file", "/var/lib/lp-okx-monitor/state.json")
LOG = cfg.get("log_file", "/var/log/lp-okx-monitor/samples.jsonl")
RPCS = cfg["rpc_urls"]
NFT_MANAGER = cfg["nft_manager"]
POOL = cfg["pool"]
NFT_ID = int(cfg["nft_id"])
INTERVAL = int(cfg.get("interval_seconds", 60))
MOVE = float(cfg.get("price_alert_percent", 5))

def rpc(url, method, params):
    req = urllib.request.Request(url, data=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params}).encode(), headers={"content-type":"application/json"})
    with urllib.request.urlopen(req, timeout=8) as r:
        j = json.load(r)
        if "error" in j: raise RuntimeError(j["error"])
        return j["result"]

def call(url, to, data):
    return rpc(url, "eth_call", [{"to": to, "data": data}, "latest"])

def word(hexstr, i):
    return hexstr[2+i*64:2+(i+1)*64]

def get_state():
    try: return json.load(open(STATE))
    except Exception: return {}

def save_state(s):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump(s, open(STATE, "w"), indent=2)

def tg(text):
    tok = cfg.get("telegram_bot_token"); chat = cfg.get("telegram_chat_id")
    if not tok or not chat: return
    try:
        req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage",
            data=json.dumps({"chat_id": chat, "text": text, "disable_web_page_preview": True}).encode(),
            headers={"content-type": "application/json"})
        body = json.load(urllib.request.urlopen(req, timeout=8))
        if not body.get("ok"): print("telegram_api_error", body, file=sys.stderr)
        else: print("telegram_sent", body.get("result", {}).get("message_id"), file=sys.stderr)
    except Exception as e:
        print("telegram_error", e, file=sys.stderr)

def once(force=False):
    ticks = []
    for u in RPCS:
        try:
            slot = call(u, POOL, "0x3850c7bd")
            t = int(word(slot, 1), 16)
            if t >= 2**23: t -= 2**24
            ticks.append(t)
        except Exception:
            pass
    if len(ticks) < 2:
        st = get_state(); st["failures"] = int(st.get("failures", 0)) + 1
        save_state(st)
        if st["failures"] >= 3 and not st.get("failure_alerted"):
            tg(f"【OKX LP 监控】连续 {st['failures']} 次读取失败，无法确认仓位状态")
            st["failure_alerted"] = True; save_state(st)
        return 1
    tick = sorted(ticks)[len(ticks)//2]
    pos = None
    for u in RPCS:
        try:
            pos = call(u, NFT_MANAGER, "0x99fbab88" + hex(NFT_ID)[2:].rjust(64, "0"))
            break
        except Exception:
            pass
    if not pos: return 1
    lo = int(word(pos, 5), 16); hi = int(word(pos, 6), 16)
    if lo >= 2**23: lo -= 2**24
    if hi >= 2**23: hi -= 2**24
    L = int(word(pos, 7), 16)
    sp = 1.0001 ** (tick / 2.0); sl = 1.0001 ** (lo / 2.0); sh = 1.0001 ** (hi / 2.0)
    if tick < lo:
        a0 = L * (sh - sl) / (sl * sh); a1 = 0.0; status = "below"
    elif tick >= hi:
        a0 = 0.0; a1 = L * (sh - sl); status = "above"
    else:
        a0 = L * (sh - sp) / (sp * sh); a1 = L * (sp - sl); status = "inside"
    a0 /= 1e18; a1 /= 1e18
    price = 1.0 / (sp * sp)  # USDT per GSTOCK
    value = a0 + a1 * price
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    rec = {"at": now, "nft": NFT_ID, "tick": tick, "tick_lower": lo, "tick_upper": hi, "status": status,
           "price_usdt": round(price, 8), "token0_usdt": round(a0, 6), "token1_gstock": round(a1, 6), "value_usd": round(value, 4), "quorum": len(ticks)}
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a") as f: f.write(json.dumps(rec) + "\n")
    st = get_state(); prev = st.get("status"); last_price = st.get("last_alert_price")
    changed = prev != status
    moved = last_price is not None and abs(price - last_price) / last_price * 100 >= MOVE
    near = status == "inside" and (tick - lo < (hi - lo) * 0.1 or hi - tick < (hi - lo) * 0.1)
    if changed or moved or near or force or st.get("failures", 0) >= 3:
        why = []
        if changed: why.append(f"状态 {prev or '-'} → {status}")
        if moved: why.append(f"价格 {last_price:.6f} → {price:.6f}")
        if near: why.append("接近区间边界")
        if st.get("failures", 0) >= 3: why.append("读取恢复")
        if force and not why: why.append("当前状态")
        pair = cfg.get("pair", "LP")
        entry = float(cfg.get("entry_price", 0) or 0)
        pnl = (price / entry - 1) * 100 if entry > 0 else 0.0
        pnl_txt = f"（入场 ${entry:.6f}，{pnl:+.1f}%）" if entry > 0 else ""
        p_lo = 1.0001 ** (-lo); p_hi = 1.0001 ** (-hi)
        lines = [f"【LP 监控】{pair} · " + "；".join(why)]
        lines.append(f"价格 ${price:.6f}{pnl_txt}（tick {tick}）")
        lines.append(f"区间 ${min(p_lo, p_hi):.6f} – ${max(p_lo, p_hi):.6f}")
        vline = f"仓位 {a0:.4f} USDT + {a1:.2f} GSTOCK = ${value:.2f}"
        ev = float(cfg.get("entry_value_usd", 0) or 0)
        if ev > 0: vline += f"（入场 ${ev:.2f}，{(value/ev-1)*100:+.1f}%）"
        lines.append(vline)
        zh = {"inside": "区间内", "below": "已涨破上界（出区间）", "above": "已跌破下界（出区间）"}
        lines.append(f"状态 {zh.get(status, status)}")
        lines.append(f"时间 {now}")
        tg("\n".join(lines))
        st["last_alert_price"] = price
    st.update({"status": status, "tick": tick, "last_success": now, "failures": 0, "failure_alerted": False})
    save_state(st)
    print(json.dumps(rec))
    return 0

if "--test" in sys.argv:
    p = cfg.get("pair", "LP"); e = float(cfg.get("entry_price", 0) or 0)
    tg(f"【LP 监控】{p} · 通道测试\n状态 inside\n时间 {datetime.datetime.now(datetime.timezone.utc).isoformat()}")
    sys.exit(0)
if "--notify-status" in sys.argv:
    sys.exit(once(force=True))
if "--once" in sys.argv:
    sys.exit(once())
while True:
    try: once()
    except Exception as e: print("error", e, file=sys.stderr)
    time.sleep(INTERVAL)
