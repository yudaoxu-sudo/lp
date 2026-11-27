#!/usr/bin/env python3
"""Swap 报价：本地 CLMM 优先，外部 onchainos 兜底。

只读；不签名、不广播。
"""
from __future__ import annotations

import json
import math
import subprocess

from exec.clmm_quote import quote_exact_in


def _run_quote(chain, token_in, token_out, amount, runner=None):
    cmd = ["onchainos", "swap", "quote", "--chain", chain,
           "--from", token_in, "--to", token_out, "--amount", str(int(amount))]
    if runner is not None:
        return runner(cmd)
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        return {"ok": False, "error": (p.stderr or p.stdout or "quote failed")[:500]}
    try:
        return json.loads(p.stdout)
    except ValueError:
        return {"ok": False, "error": (p.stdout or "")[:500]}


def quote_external(chain, token_in, token_out, amount, slippage_bps=100, runner=None):
    raw = _run_quote(chain, token_in, token_out, amount, runner=runner)
    if not raw.get("ok"):
        return {"ok": False, "reason": "quote_failed", "error": raw.get("error")}
    data = raw.get("data") or []
    if not data:
        return {"ok": False, "reason": "empty_quote"}
    d = data[0]
    try:
        out = int(d.get("toTokenAmount") or 0)
        amount_in = int(d.get("fromTokenAmount") or amount)
    except (TypeError, ValueError):
        return {"ok": False, "reason": "bad_amount"}
    if out <= 0:
        return {"ok": False, "reason": "zero_out"}
    router = str(d.get("router") or "")
    path = [x for x in router.split("--") if x]
    if not path or path[0].lower() != token_in.lower() or path[-1].lower() != token_out.lower():
        path = [token_in, token_out]
    min_out = int(math.floor(out * (10000 - int(slippage_bps)) / 10000))
    return {
        "ok": True, "source": "external", "amount_in": amount_in, "amount_out": out,
        "min_out": min_out, "path": path,
        "price_impact_pct": d.get("priceImpactPercent"),
        "from_honeypot": bool((d.get("fromToken") or {}).get("isHoneyPot")),
        "to_honeypot": bool((d.get("toToken") or {}).get("isHoneyPot")),
        "from_tax": (d.get("fromToken") or {}).get("taxRate"),
        "to_tax": (d.get("toToken") or {}).get("taxRate"),
    }


def quote(chain, token_in, token_out, amount, slippage_bps=100, pool_state=None, runner=None, pool_states=None):
    """本地优先；pool_state/pool_states 缺/越界时外部报价。"""
    if pool_states:
        return quote_multi(chain, token_in, token_out, amount, pool_states, slippage_bps, runner=runner)
    if pool_state:
        q = quote_exact_in(pool_state["liquidity"], pool_state["sqrt_p"],
                           pool_state["sqrt_lower"], pool_state["sqrt_upper"],
                           amount, pool_state.get("zero_for_one", True),
                           pool_state.get("fee_bps", 0))
        if q.get("ok") and not q.get("crossed"):
            out = q["amount_out"]
            min_out = int(math.floor(out * (10000 - int(slippage_bps)) / 10000))
            return {"ok": True, "source": "local_clmm", "amount_in": amount,
                    "amount_out": out, "min_out": min_out,
                    "path": [token_in, token_out], "quote": q}
    return quote_external(chain, token_in, token_out, amount, slippage_bps, runner=runner)


def quote_multi(chain, token_in, token_out, amount, pool_states=None, slippage_bps=100, runner=None):
    """多池本地报价，取最优；都不行则外部报价。"""
    best = None
    for p in pool_states or []:
        try:
            q = quote_exact_in(p["liquidity"], p["sqrt_p"], p["sqrt_lower"], p["sqrt_upper"],
                               amount, p.get("zero_for_one", True), p.get("fee_bps", 0))
        except (KeyError, TypeError, ValueError):
            continue
        if not q.get("ok") or q.get("crossed"):
            continue
        out = q["amount_out"]
        if best is None or out > best["amount_out"]:
            best = {"ok": True, "source": "local_clmm_multi", "amount_in": amount,
                    "amount_out": out, "pool": p.get("name"),
                    "min_out": int(math.floor(out * (10000 - int(slippage_bps)) / 10000)),
                    "path": [token_in, token_out], "quote": q}
    if best:
        return best
    return quote_external(chain, token_in, token_out, amount, slippage_bps, runner=runner)
