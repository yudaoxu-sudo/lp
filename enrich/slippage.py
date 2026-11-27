"""退出滑点估算：按参考仓位算，不设仓位上限。

示例是容量参考，不是建议仓位；准入层只把参考滑点当硬门槛。
"""

from __future__ import annotations

from enrich.security import core

REFERENCE_USD = 100.0
DEFAULT_RANGE_PCT = 5.0


def estimate_exit_slippage(liquidity_usd, reference_usd=REFERENCE_USD,
                           range_pct=DEFAULT_RANGE_PCT, fee_rate=0.003):
    try:
        liq = float(liquidity_usd)
        ref = float(reference_usd)
        rng = float(range_pct)
        fee = float(fee_rate)
    except (TypeError, ValueError):
        return None
    if liq <= 0 or ref <= 0 or rng <= 0 or fee < 0:
        return None
    pct = core.sell_slippage(ref, rng, liq, fee)
    if pct is None:
        return None
    by_size = {}
    for size in (100.0, 1_000.0, 10_000.0):
        p = core.sell_slippage(size, rng, liq, fee)
        if p is not None:
            by_size[str(int(size))] = p
    return {
        "reference_usd": ref,
        "range_pct": rng,
        "exit_slippage_pct": pct,
        "by_size_usd": by_size,
        "source": "constant_product_approx",
        "note": "参考仓位，不是仓位上限；V3 实际深度会有偏差。",
    }
