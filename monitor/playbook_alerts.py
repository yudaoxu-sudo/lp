#!/usr/bin/env python3
"""把 playbook 策略接到持仓监控（纯函数，不发消息、不下单）。"""
from __future__ import annotations

PLAYBOOK = {
    "B_no_swap": {"exit_below": True, "exit_above": False, "price_stop": 10.0, "trailing_stop": 10.0},
    "B_roll_swap": {"exit_below": True, "exit_above": False, "price_stop": 10.0, "trailing_stop": 10.0},
    "CJ": {"exit_below": True, "exit_above": True, "price_stop": None, "trailing_stop": None},
    "hold": {"exit_below": False, "exit_above": False, "price_stop": None, "trailing_stop": None},
}


def evaluate(position):
    """返回 alert 列表；level P0 最高。

    position: strategy, price, lower, upper, entry_value_usd, value_usd, peak_value_usd
    """
    if not isinstance(position, dict):
        return [{"level": "P0", "code": "bad_position", "msg": "仓位数据缺失"}]
    strategy = position.get("strategy") or "hold"
    rule = PLAYBOOK.get(strategy)
    if not rule:
        return [{"level": "P1", "code": "unknown_strategy", "msg": f"未知策略 {strategy}"}]
    out = []
    price = position.get("price")
    lower = position.get("lower")
    upper = position.get("upper")
    if price is not None and lower is not None and upper is not None:
        if price < lower and rule["exit_below"]:
            out.append({"level": "P0", "code": "out_below", "msg": f"跌破下界 {lower}，策略 {strategy} 应退出/止损"})
        if price > upper and rule["exit_above"]:
            out.append({"level": "P1", "code": "out_above", "msg": f"涨破上界 {upper}，策略 {strategy} 应退出"})
        if price > upper and strategy in ("B_no_swap", "B_roll_swap"):
            out.append({"level": "P2", "code": "out_above_b", "msg": "B 已出上界：默认持 quote/等回调，不追"})
    value = position.get("value_usd")
    entry = position.get("entry_value_usd")
    peak = position.get("peak_value_usd")
    if value is not None and entry and rule.get("price_stop"):
        dd = (value / entry - 1) * 100
        if dd <= -rule["price_stop"]:
            out.append({"level": "P0", "code": "price_stop", "msg": f"净值回撤 {dd:.1f}%，触发 -{rule['price_stop']:.0f}% 止损"})
    if value is not None and peak and rule.get("trailing_stop"):
        dd = (value / peak - 1) * 100
        if dd <= -rule["trailing_stop"]:
            out.append({"level": "P1", "code": "trailing_stop", "msg": f"从峰值回撤 {dd:.1f}%，触发移动止损"})
    if not out:
        out.append({"level": "INFO", "code": "ok", "msg": "无动作"})
    return out
