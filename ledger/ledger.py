#!/usr/bin/env python3
"""LP ledger: normalize monitor samples into SQLite (positions/snapshots/actions)."""
import sqlite3, json, os, glob, datetime, sys, urllib.request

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

# 新增字段（老库用 ALTER TABLE 无损补齐）
EXTRA_COLUMNS = {
    "positions": {"price_inverted": "INTEGER DEFAULT 0",
                  "realized_usd": "REAL",
                  "realized_at": "TEXT"},   # 1 = tick 上升代表 USD 价格下跌（USDT 为 token0）
    "snapshots": {
        "range_pos": "REAL",      # USD 价格在区间内的位置 0..1（<0 / >1 表示出界）
        "price_status": "TEXT",   # 按 USD 价格归一：in_range / out_above / out_below
        "out_pct": "REAL",        # 出界幅度 %（区间内为 0）
        "fees_usd": "REAL",       # 未领手续费 USD（数据源有才写）
        "vol24": "REAL", "chg24": "REAL",
    },
}

def migrate(c):
    for table, cols in EXTRA_COLUMNS.items():
        have = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        for name, typ in cols.items():
            if name not in have:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")

def conn():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    c = sqlite3.connect(DB, timeout=30)
    c.executescript(SCHEMA)
    migrate(c)
    return c

def range_metrics(tick, lo, hi, inverted=False):
    """把 tick 位置归一成 USD 价格视角：返回 (range_pos, price_status, out_pct)。"""
    if tick is None or lo is None or hi is None or hi <= lo:
        return None, None, None
    pos = (tick - lo) / (hi - lo)
    if inverted:
        pos = 1.0 - pos
    if pos > 1:
        beyond = (tick - hi) if not inverted else (lo - tick)
        return pos, "out_above", (1.0001 ** abs(beyond) - 1) * 100
    if pos < 0:
        beyond = (lo - tick) if not inverted else (tick - hi)
        return pos, "out_below", (1 - 1.0001 ** (-abs(beyond))) * 100
    return pos, "in_range", 0.0

def dexscreener(pool):
    if not pool: return {}
    try:
        u = f"https://api.dexscreener.com/latest/dex/pairs/bsc/{pool}"
        with urllib.request.urlopen(urllib.request.Request(u, headers={"user-agent":"lp-ledger/1.0"}), timeout=8) as r:
            d = json.loads(r.read().decode())
        p = (d.get("pairs") or [{}])[0]
        chg = (p.get("priceChange") or {}).get("h24")
        return {"tvl_usd": float((p.get("liquidity") or {}).get("usd") or 0) or None,
                "vol24": float((p.get("volume") or {}).get("h24") or 0) or None,
                "chg24": float(chg) if chg is not None else None}
    except Exception:
        return {}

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
    c.execute("""INSERT INTO positions(id,chain,dex,nft,pair,category,entry_price,entry_value_usd,tick_lower,tick_upper,opened_at,status,closed_at,price_inverted)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                 ON CONFLICT(id) DO UPDATE SET pair=excluded.pair, category=excluded.category,
                   entry_price=excluded.entry_price, entry_value_usd=excluded.entry_value_usd,
                   tick_lower=excluded.tick_lower, tick_upper=excluded.tick_upper,
                   status=excluded.status, closed_at=excluded.closed_at, price_inverted=excluded.price_inverted""",
              (p["id"],p["chain"],p["dex"],p["nft"],p["pair"],p["category"],p["entry_price"],
               p["entry_value_usd"],p["tick_lower"],p["tick_upper"],p.get("opened_at"),p["status"],p.get("closed_at"),
               1 if p.get("price_inverted") else 0))

def enrich(s, p):
    """按 USD 价格视角补齐区间字段。"""
    rp, ps, op = range_metrics(s.get("tick"), p.get("tick_lower"), p.get("tick_upper"), p.get("price_inverted"))
    s.setdefault("range_pos", rp); s.setdefault("price_status", ps); s.setdefault("out_pct", op)
    return s

def snapshot(c, s):
    c.execute("""INSERT OR REPLACE INTO snapshots(at,position_id,status,tick,price,token0,token1,value_usd,net_pnl_pct,out_minutes,pool_liquidity,our_share_pct,tvl_usd,
                   range_pos,price_status,out_pct,fees_usd,vol24,chg24)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (s["at"],s["position_id"],s["status"],s.get("tick"),s.get("price"),s.get("token0"),
               s.get("token1"),s.get("value_usd"),s.get("net_pnl_pct"),s.get("out_minutes"),
               s.get("pool_liquidity"),s.get("our_share_pct"),s.get("tvl_usd"),
               s.get("range_pos"),s.get("price_status"),s.get("out_pct"),s.get("fees_usd"),s.get("vol24"),s.get("chg24")))

def collect_binance():
    cfg = load_json("/etc/lp-monitor/2846725.json", {})
    if cfg.get("closed"):
        return None, []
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
    ds = dexscreener(d.get("pool"))
    p = {"id":"bsc:2846725","chain":"bsc","dex":"uniswap-v3","nft":str(cfg.get("token_id","2846725")),
         "pair":cfg.get("pair","BTW/USDT"),"category":"meme","entry_price":cfg.get("entry_price"),
         "entry_value_usd":entry,"tick_lower":d.get("tick_lower"),"tick_upper":d.get("tick_upper"),
         "status":d.get("status","inside"),"price_inverted":False}  # BTW(0x44..) < USDT(0x55..)，token0=BTW，tick 上升=涨
    s = {"at":d["at"],"position_id":p["id"],"status":p.get("status"),"tick":d.get("tick"),
         "price":d.get("price_token1_per_token0"),"token0":None,"token1":None,"value_usd":value,
         "net_pnl_pct":net,"out_minutes":om,"pool_liquidity":d.get("liquidity"),
         "our_share_pct":(value/ds["tvl_usd"]*100 if value and ds.get("tvl_usd") else None),
         "tvl_usd":ds.get("tvl_usd"),"vol24":ds.get("vol24"),"chg24":ds.get("chg24"),
         "fees_usd":(float(vf["fees_usd"]) if vf.get("fees_usd") is not None else None)}
    return p, [enrich(s, p)]

def collect_okx():
    cfg = load_json("/etc/lp-okx-monitor/config.json", {})
    rows = tail_jsonl(cfg.get("log_file", "/var/log/lp-okx-monitor/samples.jsonl"), 1000)
    if not rows: return None, []
    d = rows[-1]
    entry = float(cfg.get("entry_value_usd") or 0) or None
    value = float(d.get("value_usd") or 0) or None
    net = (value/entry - 1)*100 if value and entry else None
    om = out_minutes(rows, d["at"], d.get("status","inside"))
    ds = dexscreener(cfg.get("pool"))
    p = {"id":"bsc:7688824","chain":"bsc","dex":"pancakeswap-v3","nft":str(cfg.get("nft_id","7688824")),
         "pair":cfg.get("pair","GSTOCK/USDT"),"category":"meme","entry_price":cfg.get("entry_price"),
         "entry_value_usd":entry,"tick_lower":d.get("tick_lower"),"tick_upper":d.get("tick_upper"),
         "status":d.get("status","inside"),"price_inverted":True}  # USDT 是 token0，tick 上升=GSTOCK 跌
    s = {"at":d["at"],"position_id":p["id"],"status":p.get("status"),"tick":d.get("tick"),
         "price":d.get("price_usdt"),"token0":d.get("token0_usdt"),"token1":d.get("token1_gstock"),
         "value_usd":value,"net_pnl_pct":net,"out_minutes":om,"pool_liquidity":None,
         "our_share_pct":(value/ds["tvl_usd"]*100 if value and ds.get("tvl_usd") else None),
         "tvl_usd":ds.get("tvl_usd"),"vol24":ds.get("vol24"),"chg24":ds.get("chg24")}
    return p, [enrich(s, p)]


def collect_onchain():
    """按 /etc/lp-monitor/*.json 自动收集 value_source=onchain 的仓位。"""
    out = []
    for path in sorted(glob.glob("/etc/lp-monitor/*.json")):
        cfg = load_json(path, {})
        if cfg.get("value_source") != "onchain" or cfg.get("closed"):
            continue
        tid = str(cfg.get("token_id") or "")
        if not tid:
            continue
        log_dir = cfg.get("log_dir") or "/var/log/lp-monitor/" + tid
        files = sorted(glob.glob(os.path.join(log_dir, "samples-*.jsonl")))
        if not files:
            continue
        rows = tail_jsonl(files[-1], 1000)
        if not rows:
            continue
        d = rows[-1]
        vf = load_json(cfg.get("value_file", "/var/lib/lp-monitor/" + tid + "/value.json"), {}) or {}
        value = float(vf.get("total_value_usd") or 0) or None
        entry = float(cfg.get("entry_value_usd") or 0) or None
        net = (value / entry - 1) * 100 if value and entry else None
        om = out_minutes(rows, d["at"], d.get("status", "inside"))
        pool = d.get("pool") or cfg.get("pool")
        ds = dexscreener(pool)
        mgr = str(cfg.get("manager", "")).lower()
        dex = "uniswap-v3" if mgr == "0x7b8a01b39d58278b5de7e48c8449c9f4f5170613" else "pancakeswap-v3"
        token0 = str(d.get("token0", "")).lower()
        inverted = token0 == "0x55d398326f99059ff775485246999027b3197955"
        p = {
            "id": "bsc:" + tid, "chain": "bsc", "dex": dex, "nft": tid,
            "pair": cfg.get("pair", "?"), "category": "meme",
            "entry_price": cfg.get("entry_price"), "entry_value_usd": entry,
            "tick_lower": d.get("tick_lower"), "tick_upper": d.get("tick_upper"),
            "status": d.get("status", "inside"), "price_inverted": inverted,
        }
        s = {
            "at": d["at"], "position_id": p["id"], "status": p.get("status"),
            "tick": d.get("tick"), "price": d.get("price_token1_per_token0"),
            "token0": vf.get("token0"), "token1": vf.get("token1"),
            "value_usd": value, "net_pnl_pct": net, "out_minutes": om,
            "pool_liquidity": d.get("liquidity"),
            "our_share_pct": (value / ds["tvl_usd"] * 100 if value and ds.get("tvl_usd") else None),
            "tvl_usd": ds.get("tvl_usd"), "vol24": ds.get("vol24"), "chg24": ds.get("chg24"),
            "fees_usd": (float(vf["fees_usd"]) if vf.get("fees_usd") is not None else None),
        }
        out.append((p, [enrich(s, p)]))
    return out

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
    for p, snaps in collect_onchain():
        if p["id"] in closed:
            p["status"] = "closed"
            p["closed_at"] = closed[p["id"]].get("at")
        upsert(c, p)
        for s in snaps:
            snapshot(c, s)
    c.commit()
    n = c.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
    print(json.dumps({"ok":True,"db":DB,"snapshots":n}, ensure_ascii=False))

if __name__ == "__main__": main()
