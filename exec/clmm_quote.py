#!/usr/bin/env python3
"""单池 CLMM exact-in 本地报价（只读）。

只处理价格在区间内的单池;越界/跨区间返回 refused,交给外部路由。
不依赖 RPC 询价,用于估算 min_out 和滑点。
"""
from __future__ import annotations

import math


def quote_exact_in(liquidity, sqrt_p, sqrt_lower, sqrt_upper, amount_in,
                   zero_for_one, fee_bps=0):
    """返回 {ok, amount_out, amount_in_used, amount_in_unused, fee_paid, sqrt_p_after, crossed}。

    liquidity: 原始 L
    sqrt_*: 价格平方根（同一单位，不需要 Q96）
    zero_for_one: True = token0 换 token1
    """
    try:
        L, sp, sa, sb, amt = float(liquidity), float(sqrt_p), float(sqrt_lower), float(sqrt_upper), float(amount_in)
    except (TypeError, ValueError):
        return {"ok": False, "reason": "bad_number"}
    if not (L > 0 and sp > 0 and sa > 0 and sb > sa and amt > 0):
        return {"ok": False, "reason": "bad_params"}
    if not (0 <= float(fee_bps) < 10000):
        return {"ok": False, "reason": "bad_fee"}
    if sp <= sa or sp >= sb:
        return {"ok": False, "reason": "out_of_range", "sp": sp, "lower": sa, "upper": sb}
    after = amt * (1 - float(fee_bps) / 10000.0)
    fee = amt - after
    if zero_for_one:
        inv = 1.0 / sp + after / L
        new_sp = 1.0 / inv
        if new_sp < sa:
            used = L * (1.0 / sa - 1.0 / sp)
            out = L * (sp - sa)
            return {"ok": True, "amount_out": out, "amount_in_used": used,
                    "amount_in_unused": max(0.0, after - used), "fee_paid": fee,
                    "sqrt_p_after": sa, "crossed": True}
        out = L * (sp - new_sp)
        return {"ok": True, "amount_out": out, "amount_in_used": after,
                "amount_in_unused": 0.0, "fee_paid": fee,
                "sqrt_p_after": new_sp, "crossed": False}
    new_sp = sp + after / L
    if new_sp > sb:
        used = L * (sb - sp)
        out = L * (1.0 / sp - 1.0 / sb)
        return {"ok": True, "amount_out": out, "amount_in_used": used,
                "amount_in_unused": max(0.0, after - used), "fee_paid": fee,
                "sqrt_p_after": sb, "crossed": True}
    out = L * (1.0 / sp - 1.0 / new_sp)
    return {"ok": True, "amount_out": out, "amount_in_used": after,
            "amount_in_unused": 0.0, "fee_paid": fee,
            "sqrt_p_after": new_sp, "crossed": False}


def min_out_from_quote(amount_out, slippage_bps=100):
    """按报价算最小到账。"""
    try:
        out = float(amount_out)
        bps = int(slippage_bps)
    except (TypeError, ValueError):
        return None
    if out <= 0 or not (0 < bps <= 3000):
        return None
    return int(math.floor(out * (10000 - bps) / 10000))
