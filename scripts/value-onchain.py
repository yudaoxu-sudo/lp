#!/usr/bin/env python3
"""On-chain position value updater for non-Binance wallets.

Reads /etc/lp-monitor/*.json configs with value_source=onchain, takes the
monitor's last_sample, computes token amounts from liquidity, prices tokens
via DexScreener, writes value.json and appends a ledger snapshot.
"""
import glob
import json
import math
import os
import sqlite3
import sys
import urllib.request
from datetime import datetime, timezone

Q96 = 1 << 96
DB = os.environ.get("LP_LEDGER_DB", "/var/lib/lp-ledger/ledger.db")
PRICE_CACHE = {}


def _get(url):
    req = urllib.request.Request(url, headers={"user-agent": "lp-value/1.0"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())


def token_price(token):
    token = token.lower()
    if token in PRICE_CACHE:
        return PRICE_CACHE[token]
    try:
        d = _get(f"https://api.dexscreener.com/latest/dex/tokens/{token}")
        pairs = [p for p in (d.get("pairs") or []) if p.get("priceUsd")]
        best = None
        best_liq = -1.0
        for pair in pairs:
            base = str((pair.get("baseToken") or {}).get("address", "")).lower()
            quote = str((pair.get("quoteToken") or {}).get("address", "")).lower()
            try:
                if base == token:
                    candidate = float(pair["priceUsd"])
                elif quote == token:
                    native = float(pair.get("priceNative") or 0)
                    if native <= 0:
                        continue
                    candidate = float(pair["priceUsd"]) / native
                else:
                    continue
            except (TypeError, ValueError, ZeroDivisionError):
                continue
            liq = float((pair.get("liquidity") or {}).get("usd") or 0)
            if liq > best_liq:
                best, best_liq = candidate, liq
        price = best
    except Exception:
        price = None
    PRICE_CACHE[token] = price
    return price


def pool_metrics(pool):
    """DexScreener pair metrics: tvl / 24h volume / 24h change."""
    if not pool:
        return {}
    pool = str(pool).lower()
    cache_key = "pool:" + pool
    if cache_key in PRICE_CACHE:
        return PRICE_CACHE[cache_key]
    try:
        d = _get(f"https://api.dexscreener.com/latest/dex/pairs/bsc/{pool}")
        p = (d.get("pairs") or [{}])[0]
        tvl = float((p.get("liquidity") or {}).get("usd") or 0) or None
        vol = float((p.get("volume") or {}).get("h24") or 0) or None
        chg = (p.get("priceChange") or {}).get("h24")
        out = {"tvl_usd": tvl, "vol24": vol,
               "chg24": float(chg) if chg is not None else None}
    except Exception:
        out = {}
    PRICE_CACHE[cache_key] = out
    return out


def range_metrics(tick, lower, upper):
    """Position range position and out-of-range status from ticks."""
    if tick is None or lower is None or upper is None or upper <= lower:
        return None, None, None
    pos = (tick - lower) / (upper - lower)
    if pos > 1:
        return pos, "out_above", (1.0001 ** (tick - upper) - 1) * 100
    if pos < 0:
        return pos, "out_below", (1 - 1.0001 ** (-(lower - tick))) * 100
    return pos, "in_range", 0.0


def amounts(liquidity, sqrt_p, tick_lower, tick_upper):
    a = 1.0001 ** (tick_lower / 2.0)
    b = 1.0001 ** (tick_upper / 2.0)
    if sqrt_p <= a:
        return liquidity * (b - a) / (a * b), 0.0
    if sqrt_p >= b:
        return 0.0, liquidity * (b - a)
    return (liquidity * (b - sqrt_p) / (sqrt_p * b),
            liquidity * (sqrt_p - a))


def compute(cfg):
    state_path = os.path.join(cfg.get("state_dir", ""), "state.json")
    with open(state_path) as f:
        sample = (json.load(f) or {}).get("last_sample") or {}
    if not sample:
        raise RuntimeError("no last_sample")
    d0 = int(sample.get("decimals0") or 18)
    d1 = int(sample.get("decimals1") or 18)
    liquidity = float(sample["liquidity"])
    sqrt_p = int(sample["sqrt_price_x96"]) / Q96
    a0, a1 = amounts(liquidity, sqrt_p, int(sample["tick_lower"]), int(sample["tick_upper"]))
    a0 /= 10 ** d0
    a1 /= 10 ** d1
    p0 = token_price(sample["token0"])
    p1 = token_price(sample["token1"])
    if p0 is None or p1 is None:
        raise RuntimeError(f"missing price token0={p0} token1={p1}")
    value = a0 * p0 + a1 * p1
    metrics = pool_metrics(sample.get("pool"))
    rpos, pstatus, outp = range_metrics(
        sample.get("tick"), sample.get("tick_lower"), sample.get("tick_upper"))
    return {
        "at": datetime.now(timezone.utc).isoformat(),
        "total_value_usd": round(value, 4),
        "rewards_usd": 0.0,
        "token0": round(a0, 8), "token1": round(a1, 8),
        "price0": p0, "price1": p1,
        "tick": sample.get("tick"),
        "status": sample.get("status"),
        "pool_liquidity": liquidity,
        "range_pos": rpos,
        "price_status": pstatus,
        "out_pct": outp,
        "tvl_usd": metrics.get("tvl_usd"),
        "vol24": metrics.get("vol24"),
        "chg24": metrics.get("chg24"),
    }


def write_value(cfg, out):
    path = cfg.get("value_file") or os.path.join(cfg["state_dir"], "value.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(out, f)
    os.replace(tmp, path)
    try:
        import pwd
        uid = pwd.getpwnam("lpmon").pw_uid
        os.chown(path, uid, uid)
        os.chmod(path, 0o640)
    except Exception:
        pass


def ledger_snapshot(cfg, out):
    conn = sqlite3.connect(DB, timeout=30)
    pid = f"bsc:{cfg['token_id']}"
    entry = float(cfg.get("entry_value_usd") or 0) or None
    net = (out["total_value_usd"] / entry - 1) * 100 if entry else None
    tvl = out.get("tvl_usd")
    share = (out["total_value_usd"] / tvl * 100) if tvl else None
    conn.execute(
        """INSERT OR REPLACE INTO snapshots(at,position_id,status,tick,price,token0,token1,
           value_usd,net_pnl_pct,out_minutes,pool_liquidity,our_share_pct,tvl_usd,
           range_pos,price_status,out_pct,fees_usd,vol24,chg24)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (out["at"], pid, out.get("status"), out.get("tick"), None,
         out["token0"], out["token1"], out["total_value_usd"], net, 0,
         out.get("pool_liquidity"), share, tvl,
         out.get("range_pos"), out.get("price_status"), out.get("out_pct"),
         None, out.get("vol24"), out.get("chg24")),
    )
    conn.commit()
    conn.close()


def main():
    updated = 0
    for path in sorted(glob.glob("/etc/lp-monitor/*.json")):
        if path.endswith(".bak"):
            continue
        try:
            cfg = json.load(open(path))
        except Exception:
            continue
        if cfg.get("value_source") != "onchain":
            continue
        if cfg.get("closed"):
            continue
        try:
            out = compute(cfg)
            write_value(cfg, out)
            ledger_snapshot(cfg, out)
            updated += 1
            print(f"{cfg.get('token_id')} {out['total_value_usd']} USD")
        except Exception as e:
            print(f"{path}: {e}", file=sys.stderr)
    return 0 if updated else 1


if __name__ == "__main__":
    sys.exit(main())
