#!/usr/bin/env python3
"""LP 策略 playbook：把回测结论变成只读决策表。

不自动下单，不设仓位上限。输出 trade/observe/no_lp + 策略 + 止损参数。
"""

from __future__ import annotations

CATEGORIES = ("meme", "alpha", "stock", "major", "incentive")
TREND_REGIMES = ("pump", "up")
DOWN_REGIMES = ("down", "slow")


def decide(category="meme", regime="unknown", state_confirmation="unknown",
           coverage_15m=None, data_status="lead", market_open=True,
           reward_apr=None):
    """返回 playbook 决策。

    规则：
    - down/slow：不做 LP
    - pump/up：只在状态 confirmed 时用 B_no_swap，带 10% 价格止损
    - chop：CJ，出界退出
    - unknown/weak/conflict：observe
    - stock 休市：observe
    - 数据不足：observe
    """
    warnings = []
    if category not in CATEGORIES:
        warnings.append("unknown_category")
    if not market_open:
        return _out("observe", None, "market_closed", warnings + ["stock_market_closed"])
    if coverage_15m is not None and float(coverage_15m) < 0.5:
        return _out("observe", None, "coverage_below_50pct", warnings)
    if data_status in ("missing", "lead"):
        warnings.append("data_not_ready")
    if regime in DOWN_REGIMES:
        return _out("no_lp", "hold", "down_or_slow_no_lp", warnings)
    if regime in TREND_REGIMES:
        if state_confirmation != "confirmed":
            warnings.append("state_not_confirmed")
            return _out("observe", None, "trend_not_confirmed", warnings)
        return _out("trade", "B_no_swap", "trend_confirmed", warnings,
                    stop={"price_stop_pct": 10.0, "trailing_stop_pct": 10.0,
                          "out_of_range": True})
    if regime == "chop":
        if state_confirmation == "confirmed":
            return _out("trade", "CJ", "chop_confirmed", warnings,
                        stop={"out_of_range": True, "price_stop_pct": None})
        warnings.append("chop_not_confirmed")
        return _out("observe", None, "chop_not_confirmed", warnings)
    warnings.append("unknown_regime")
    return _out("observe", None, "unknown_regime", warnings)


def _out(decision, strategy, reason, warnings, stop=None):
    return {
        "decision": decision,
        "strategy": strategy,
        "reason": reason,
        "warnings": warnings,
        "width_pct": 5.0,
        "stop": stop or {},
        "position_cap": None,
        "auto_execute": False,
        "note": "只读决策；仓位由用户决定；执行需人工确认。",
    }
