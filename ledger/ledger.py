#!/usr/bin/env python3
"""LP ledger: normalize monitor samples into SQLite (positions/snapshots/actions)."""
import sqlite3, json, os, glob, datetime, sys

DB = os.environ.get("LP_LEDGER_DB", "/var/lib/lp-ledger/ledger.db")
POLICY_DIR = os.environ.get("LP_POLICY_DIR", "/etc/lp-policy")

SCHEMA = """
CREATE TABLE IF NOT EXISTS positions(
  id TEXT PRIMARY KEY, chain TEXT, dex TEXT, nft TEXT, pair TEXT, category TEXT,
  entry_price REAL, entry_value_usd REAL, tick_lower INTEGER, tick_upper INTEGER,
  opened_at TEXT, status TEXT, closed_at TEXT
);
CREATE TABLE IF NOT EXISTS snapshots(
  at TEXT, position_id TEXT, status TEXT, tick INTEGER, price REAL,
  token0 REAL, token1 REAL, value_usd REAL, net_pnl_pct REAL, out_minutes REAL,
  pool_liquidity REAL, our_share_pct REAL, tvl_usd REAL,
  PRIMARY KEY(at, position_id)
);
CREATE TABLE IF NOT EXISTS actions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, position_id TEXT,
  type TEXT, level TEXT, reason TEXT, tx_hash TEXT, details TEXT
);
"""

def conn():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    c = sqlite3.connect(DB, timeout=30)
    c.executescript(SCHEMA)
    return c

def load_json(p, default=None):
    try:
        with open(p) as f: return json.load(f)
    except Exception:
        return default

def tail_jsonl(path, n=500):
    try:
        with open(path) as f:
            lines = f.readlines()[-n:]
        return [json.loads(x) for x in lines if x.strip()]
    except Exception:
        return []

def out_minutes(rows, at, status):
    if status == "inside": return 0.0
    cur = None
    for r in reversed(rows):
        if r.get("status") == status:
            cur = r
        else:
            break
    if not cur: return 0.0
    try:
        t0 = datetime.datetime.fromisoformat(cur["at"].replace("Z", "+00:00"))
        t1 = datetime.datetime.fromisoformat(at.replace("Z", "+00:00"))
        return max(0.0, (t1 - t0).total_seconds() / 60.0)
    except Exception:
        return 0.0

def upsert(c, p):
    c.execute("""INSERT INTO positions(id,chain,dex,nft,pair,category,entry_price,entry_value_usd,tick_lower,tick_upper,opened_at,status,closed_at)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                 ON CONFLICT(id) DO UPDATE SET pair=excluded.pair, category=excluded.category,
                   entry_price=excluded.entry_price, entry_value_usd=excluded.entry_value_usd,
                   tick_lower=excluded.tick_lower, tick_upper=excluded.tick_upper,
                   status=excluded.status, closed_at=excluded.closed_at""",
              (p["id"],p["chain"],p["dex"],p["nft"],p["pair"],p["category"],p["entry_price"],
               p["entry_value_usd"],p["tick_lower"],p["tick_upper"],p.get("opened_at"),p["status"],p.get("closed_at")))

def snapshot(c, s):
    c.execute("""INSERT OR REPLACE INTO snapshots(at,position_id,status,tick,price,token0,token1,value_usd,net_pnl_pct,out_minutes,pool_liquidity,our_share_pct,tvl_usd)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (s["at"],s["position_id"],s["status"],s.get("tick"),s.get("price"),s.get("token0"),
               s.get("token1"),s.get("value_usd"),s.get("net_pnl_pct"),s.get("out_minutes"),
               s.get("pool_liquidity"),s.get("our_share_pct"),s.get("tvl_usd")))

def collect_binance():
    cfg = load_json("/etc/lp-monitor/2846725.json", {})
    files = sorted(glob.glob("/var/log/lp-monitor/2846725/samples-*.jsonl"))
    if not files: return None, []
    rows = tail_jsonl(files[-1], 1000)
    if not rows: return None, []
    d = rows[-1]
    vf = load_json(cfg.get("value_file", "/var/lib/lp-monitor/2846725/value.json"), {}) or {}
    value = float(vf.get("total_value_usd") or 0) or None
    entry = float(cfg.get("entry_value_usd") or 0) or None
    net = (value/entry - 1)*100 if value and entry else None
    om = out_minutes(rows, d["at"], d.get("status","inside"))
    p = {"id":"bsc:2846725","chain":"bsc","dex":"uniswap-v3","nft":str(cfg.get("token_id","2846725")),
         "pair":cfg.get("pair","BTW/USDT"),"category":"meme","entry_price":cfg.get("entry_price"),
         "entry_value_usd":entry,"tick_lower":d.get("tick_lower"),"tick_upper":d.get("tick_upper"),
         "status":d.get("status","inside")}
    s = {"at":d["at"],"position_id":p["id"],"status":p.get("status"),"tick":d.get("tick"),
         "price":d.get("price_token1_per_token0"),"token0":None,"token1":None,"value_usd":value,
         "net_pnl_pct":net,"out_minutes":om,"pool_liquidity":d.get("liquidity"),
         "our_share_pct":None,"tvl_usd":None}
    return p, [s]

def collect_okx():
    cfg = load_json("/etc/lp-okx-monitor/config.json", {})
    rows = tail_jsonl(cfg.get("log_file", "/var/log/lp-okx-monitor/samples.jsonl"), 1000)
    if not rows: return None, []
    d = rows[-1]
    entry = float(cfg.get("entry_value_usd") or 0) or None
    value = float(d.get("value_usd") or 0) or None
    net = (value/entry - 1)*100 if value and entry else None
    om = out_minutes(rows, d["at"], d.get("status","inside"))
    p = {"id":"bsc:7688824","chain":"bsc","dex":"pancakeswap-v3","nft":str(cfg.get("nft_id","7688824")),
         "pair":cfg.get("pair","GSTOCK/USDT"),"category":"meme","entry_price":cfg.get("entry_price"),
         "entry_value_usd":entry,"tick_lower":d.get("tick_lower"),"tick_upper":d.get("tick_upper"),
         "status":d.get("status","inside")}
    s = {"at":d["at"],"position_id":p["id"],"status":p.get("status"),"tick":d.get("tick"),
         "price":d.get("price_usdt"),"token0":d.get("token0_usdt"),"token1":d.get("token1_gstock"),
         "value_usd":value,"net_pnl_pct":net,"out_minutes":om,"pool_liquidity":None,
         "our_share_pct":None,"tvl_usd":None}
    return p, [s]

def main():
    c = conn()
    closed = load_json(os.path.join(POLICY_DIR, "closed.json"), {}) or {}
    for fn in (collect_binance, collect_okx):
        p, snaps = fn()
        if not p: continue
        if p["id"] in closed:
            p["status"] = "closed"; p["closed_at"] = closed[p["id"]].get("at")
        upsert(c, p)
        for s in snaps: snapshot(c, s)
        if p["id"] in closed:
            if not c.execute("SELECT 1 FROM actions WHERE position_id=? AND type='withdraw'", (p["id"],)).fetchone():
                c.execute("INSERT INTO actions(at,position_id,type,level,reason,tx_hash,details) VALUES(?,?,?,?,?,?,?)",
                          (closed[p["id"]].get("at"), p["id"], "withdraw", "P0", "manual/withdraw", closed[p["id"]].get("tx"), json.dumps(closed[p["id"]], ensure_ascii=False)))
    c.commit()
    n = c.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
    print(json.dumps({"ok":True,"db":DB,"snapshots":n}, ensure_ascii=False))

if __name__ == "__main__": main()
