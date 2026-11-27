#!/usr/bin/env python3
"""Gas 守卫：查 BSC BNB 余额，低于阈值告警。只读。"""
from __future__ import annotations

import argparse
import json
import os
import urllib.request

DEFAULT_RPC = "https://bsc-dataseed.bnbchain.org"


def _rpc(url, method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, data=body, headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())["result"]


def check(address, min_bnb=0.0002, rpc=DEFAULT_RPC):
    try:
        wei = int(_rpc(rpc, "eth_getBalance", [address, "latest"]), 16)
    except Exception as exc:
        return {"ok": False, "reason": "rpc_error", "error": str(exc)[:200]}
    bnb = wei / 1e18
    return {"ok": bnb >= float(min_bnb), "bnb": bnb, "min_bnb": float(min_bnb),
            "address": address, "reason": "ok" if bnb >= float(min_bnb) else "gas_low"}


def main(argv=None):
    ap = argparse.ArgumentParser(description="BSC gas 守卫")
    ap.add_argument("--address", default="0x30b2dbc73811079d0d3e0dd1f2b2fffd1a15c866")
    ap.add_argument("--min-bnb", type=float, default=0.0002)
    ap.add_argument("--rpc", default=os.environ.get("LP_BSC_RPC", DEFAULT_RPC))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    r = check(a.address, a.min_bnb, a.rpc)
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
