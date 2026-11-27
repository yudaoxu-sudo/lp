#!/usr/bin/env python3
"""执行结果指标（只读）。"""
from __future__ import annotations


def summarize(plan, execution):
    swaps = plan.get("swaps") or []
    results = (execution or {}).get("results") or []
    impacts = []
    for s in swaps:
        try:
            impacts.append(float(s.get("price_impact_pct")))
        except (TypeError, ValueError):
            pass
    return {
        "swaps": len(swaps),
        "results": len(results),
        "ok": (execution or {}).get("ok", 0),
        "failed": (execution or {}).get("failed", 0),
        "avg_price_impact_pct": (sum(impacts) / len(impacts)) if impacts else None,
        "slippage_bps": [s.get("slippage_bps") for s in swaps],
        "refused": len(plan.get("refused") or []),
    }
