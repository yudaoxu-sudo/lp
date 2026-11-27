#!/usr/bin/env python3
"""免费链上历史 TVL：EVM 归档 RPC + 事件区块余额。

只支持 EVM 且 pool 是 42 位地址；V4 poolId(66位)、Solana、未知 RPC 的链跳过并标原因。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import time
import urllib.request
from datetime import datetime, timezone

RPCS = {
    "bsc": "https://bsc-mainnet.public.blastapi.io",
    "x-layer": "https://rpc.xlayer.tech",
    "base": "https://base-mainnet.public.blastapi.io",
}
SEL_TOKEN0 = "0x0dfe1681"
SEL_TOKEN1 = "0xd21220a7"
SEL_DECIMALS = "0x313ce567"
SEL_BALANCE = "0x70a08231"


def _rpc(url, method, params, retries=4):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json",
                                                                  "User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                d = json.loads(r.read())
            if "error" in d:
                last = d
                time.sleep(1 + i)
                continue
            return d.get("result")
        except Exception as exc:
            last = exc
            time.sleep(1 + i)
    raise RuntimeError(str(last))


def parse_ts(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()


def find_block(url, target, cache):
    key = (url, int(target))
    if key in cache:
        return cache[key]
    latest = int(_rpc(url, "eth_blockNumber", []), 16)
    lb = _rpc(url, "eth_getBlockByNumber", [hex(latest), False])
    lts = int(lb["timestamp"], 16)
    oldn = max(0, latest - 500_000)
    ob = _rpc(url, "eth_getBlockByNumber", [hex(oldn), False])
    ots = int(ob["timestamp"], 16)
    bt = (lts - ots) / max(1, latest - oldn)
    if bt <= 0:
        bt = 0.45
    est = int(latest - (lts - target) / bt)
    lo, hi = max(0, est - 800_000), min(latest, est + 800_000)
    for _ in range(32):
        mid = (lo + hi) // 2
        b = _rpc(url, "eth_getBlockByNumber", [hex(mid), False])
        if b is None:
            raise RuntimeError(f"no block {mid}")
        ts = int(b["timestamp"], 16)
        if ts < target:
            lo = mid + 1
        else:
            hi = mid
        if lo >= hi:
            break
    cache[key] = hi
    return hi


def call(url, to, data, block):
    return _rpc(url, "eth_call", [{"to": to, "data": data}, hex(block)])


def amount(raw, decimals):
    if not raw or raw == "0x":
        return 0.0
    return int(raw, 16) / (10 ** decimals)


def run(enriched, windows, out_csv, out_json):
    rows = list(csv.DictReader(open(enriched, encoding="utf-8")))
    out, skipped = [], []
    cache = {}
    for r in rows:
        chain = (r.get("chain") or "").lower()
        pool = (r.get("pool") or "").strip()
        if chain not in RPCS:
            skipped.append({"sample_id": r["sample_id"], "reason": f"no_free_rpc:{chain}"})
            continue
        if len(pool) != 42 or not pool.startswith("0x"):
            skipped.append({"sample_id": r["sample_id"], "reason": "pool_not_evm_42"})
            continue
        try:
            event_ts = parse_ts(r["event_time_utc"])
            block = find_block(RPCS[chain], event_ts, cache)
            t0 = _rpc(RPCS[chain], "eth_call", [{"to": pool, "data": SEL_TOKEN0}, hex(block)])
            t1 = _rpc(RPCS[chain], "eth_call", [{"to": pool, "data": SEL_TOKEN1}, hex(block)])
            if not t0 or not t1:
                raise RuntimeError("token0/token1 empty")
            t0 = "0x" + t0[-40:].lower()
            t1 = "0x" + t1[-40:].lower()
            base = (r.get("contract") or "").lower()
            if base == t0:
                base_is0 = True; quote = t1
            elif base == t1:
                base_is0 = False; quote = t0
            else:
                raise RuntimeError("base not token0/token1")
            dec0 = int(_rpc(RPCS[chain], "eth_call", [{"to": t0, "data": SEL_DECIMALS}, hex(block)]) or "0x12", 16)
            dec1 = int(_rpc(RPCS[chain], "eth_call", [{"to": t1, "data": SEL_DECIMALS}, hex(block)]) or "0x12", 16)
            b0 = amount(call(RPCS[chain], t0, SEL_BALANCE + pool[2:].rjust(64, "0"), block), dec0)
            b1 = amount(call(RPCS[chain], t1, SEL_BALANCE + pool[2:].rjust(64, "0"), block), dec1)
            # event-time price from first bar at/after event
            path = os.path.join(windows, f"{r['sample_id']}_15m.csv")
            bar = None
            for x in csv.DictReader(open(path, encoding="utf-8")):
                try:
                    if int(float(x["ts"])) >= event_ts and x.get("pair_close") and x.get("quote_usd"):
                        bar = x; break
                except (ValueError, TypeError):
                    continue
            if not bar:
                raise RuntimeError("no event bar price")
            quote_usd = float(bar["quote_usd"]); base_usd = float(bar["pair_close"]) * quote_usd
            tvl = b0 * (base_usd if base_is0 else quote_usd) + b1 * (quote_usd if base_is0 else base_usd)
            out.append({"sample_id": r["sample_id"], "chain": chain, "pool": pool, "event_time_utc": r["event_time_utc"],
                        "block": block, "token0": t0, "token1": t1, "base_is_token0": base_is0,
                        "dec0": dec0, "dec1": dec1, "balance0": b0, "balance1": b1,
                        "base_usd": base_usd, "quote_usd": quote_usd,
                        "tvl_usd": round(tvl, 2), "method": "archive_eth_call",
                        "source": RPCS[chain]})
        except Exception as exc:
            skipped.append({"sample_id": r["sample_id"], "reason": str(exc)[:180]})
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        if out:
            w = csv.DictWriter(f, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump({"ok": True, "tvl": out, "skipped": skipped}, f, ensure_ascii=False, indent=2)
    print(json.dumps({"ok": True, "tvl": len(out), "skipped": len(skipped), "out": out_csv}, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--enriched", required=True)
    ap.add_argument("--windows", required=True)
    ap.add_argument("--out-csv", required=True)
    ap.add_argument("--out-json", required=True)
    args = ap.parse_args()
    run(args.enriched, args.windows, args.out_csv, args.out_json)
