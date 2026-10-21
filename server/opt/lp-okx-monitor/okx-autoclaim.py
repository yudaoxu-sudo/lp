#!/usr/bin/env python3
"""OKX 钱包 PancakeSwap V3 手续费自动领取：模拟 collect，超过阈值才发交易。"""
import json, os, subprocess, sys, urllib.request, datetime

CFG = os.environ.get("OKX_AUTOCLAIM_CONFIG", "/etc/lp-okx-autoclaim/config.json")
BIN = os.environ.get("ONCHAINOS_BIN", "/root/.local/bin/onchainos")
cfg = json.load(open(CFG))
STATE = cfg.get("state_file", "/var/lib/lp-okx-autoclaim/state.json")
LOG = cfg.get("log_file", "/var/log/lp-okx-autoclaim/claim.log")
RPCS = cfg["rpc_urls"]; MANAGER = cfg["nft_manager"]; POOL = cfg["pool"]
NFT = int(cfg["nft_id"]); INV = cfg["investment_id"]; ADDR = cfg["address"]
THRESHOLD = float(cfg.get("min_usd", 0.20)); MAX_PER_DAY = 1

def rpc(url, method, params):
    req = urllib.request.Request(url, data=json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params}).encode(), headers={"content-type":"application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        j = json.load(r)
        if "error" in j: raise RuntimeError(j["error"])
        return j["result"]

def tg(text):
    tok = cfg.get("telegram_bot_token"); chat = cfg.get("telegram_chat_id")
    if not tok or not chat: return
    try:
        req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage",
            data=json.dumps({"chat_id": chat, "text": text, "disable_web_page_preview": True}).encode(),
            headers={"content-type": "application/json"})
        urllib.request.urlopen(req, timeout=8).read()
    except Exception: pass

def log(msg):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a") as f: f.write(f"{datetime.datetime.now().isoformat()} {msg}\n")

def price_usdt():
    for u in RPCS:
        try:
            s = rpc(u, "eth_call", [{"to": POOL, "data": "0x3850c7bd"}, "latest"])
            t = int(s[2+64:2+128], 16)
            if t >= 2**23: t -= 2**24
            return 1.0 / (1.0001 ** t)
        except Exception: pass
    return 0.0

def claimable():
    mx = "0"*32 + "f"*32
    data = "0xfc6f7865" + hex(NFT)[2:].rjust(64,"0") + ADDR[2:].rjust(64,"0") + mx + mx
    for u in RPCS:
        try:
            out = rpc(u, "eth_call", [{"from": ADDR, "to": MANAGER, "data": data}, "latest"])
            a0 = int(out[2:66], 16); a1 = int(out[66:130], 16)
            return a0/1e18, a1/1e18
        except Exception: pass
    return None

def run(a):
    p = subprocess.run(a, capture_output=True, text=True, timeout=180)
    out = p.stdout.strip() or p.stderr.strip()
    try: return json.loads(out)
    except Exception: return {"raw": out[:500], "code": p.returncode}

def main():
    fees = claimable()
    if fees is None:
        log("simulate failed"); return 1
    a0, a1 = fees
    p = price_usdt(); usd = a0 + a1 * p
    log(f"claimable USDT={a0:.6f} GSTOCK={a1:.4f} usd={usd:.4f} threshold={THRESHOLD}")
    if usd < THRESHOLD:
        return 0
    st = {}
    try: st = json.load(open(STATE))
    except Exception: pass
    today = datetime.date.today().isoformat()
    if st.get("last_claim") == today:
        log("already claimed today"); return 0
    c = run([BIN,"defi","claim","--address",ADDR,"--chain","bsc","--reward-type","V3_FEE","--id",INV,"--token-id",str(NFT)])
    if not c.get("ok"): log("claim calldata failed"); return 1
    call = c["data"]["dataList"][0]
    args = [BIN,"wallet","contract-call","--chain","bsc","--from",ADDR,"--to",call["to"],"--input-data",call["serializedData"]]
    r = run(args)
    if r.get("confirming"): r = run(args + ["--force"])
    if r.get("ok"):
        st["last_claim"] = today; st["last_tx"] = r["data"].get("txHash")
        os.makedirs(os.path.dirname(STATE), exist_ok=True); json.dump(st, open(STATE,"w"))
        log(f"claimed tx={st['last_tx']}")
        tg(f"【OKX 自动领费】已领约 ${usd:.3f}（{a0:.4f} USDT + {a1:.2f} GSTOCK）\ntx {st['last_tx']}")
        return 0
    log(f"claim failed {json.dumps(r)[:300]}")
    return 1

sys.exit(main())
