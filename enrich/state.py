"""多信号行情状态确认。

不是预测器，是“当前状态是否足够一致”的确认层：
- regime：7d 收益方向
- efficiency：路径是否单边
- volume_trend：量能是否配合
- 30d 位置：是否在中期趋势一侧

输出 confirmed / weak / conflict；只有 confirmed 才允许策略提示。
"""

from __future__ import annotations

from enrich.regime import classify

STRATEGY = {"pump": "B_no_swap", "up": "B_no_swap", "chop": "CJ",
            "down": "no_lp", "slow": "no_lp"}


def confirm(bars):
    reg = classify(bars)
    if reg.get("regime") == "unknown":
        return {"state": "unknown", "confirmation": "unknown", "strategy_hint": "observe",
                "regime": reg, "reasons": ["insufficient_bars"], "can_route": False}

    f = reg.get("features") or {}
    ret7 = f.get("ret_7d")
    eff = f.get("directional_efficiency")
    vol_trend = f.get("volume_trend_24h_vs_7d")
    state = reg.get("regime")
    reasons = []
    confirmation = "weak"

    if ret7 is None or eff is None:
        confirmation = "weak"
        reasons.append("missing_features")
    elif state in ("pump", "up"):
        if eff >= 0.25 and (vol_trend is None or vol_trend >= 0.8):
            confirmation = "confirmed"
            reasons.append("trend_and_volume_align")
        elif eff < 0.10 or (vol_trend is not None and vol_trend < 0.5):
            confirmation = "conflict"
            reasons.append("price_up_but_path_or_volume_weak")
        else:
            confirmation = "weak"
            reasons.append("trend_not_confirmed")
    elif state == "chop":
        if eff < 0.25 and abs(ret7) < 0.05:
            confirmation = "confirmed"
            reasons.append("low_directionality")
        else:
            confirmation = "weak"
            reasons.append("chop_not_clean")
    elif state in ("down", "slow"):
        if eff >= 0.20 and (vol_trend is None or vol_trend >= 0.8):
            confirmation = "confirmed"
            reasons.append("down_trend_align")
        elif eff < 0.10:
            confirmation = "conflict"
            reasons.append("price_down_but_path_choppy")
        else:
            confirmation = "weak"
            reasons.append("down_not_confirmed")
    else:
        confirmation = "weak"
        reasons.append("unknown_state")

    strategy = STRATEGY.get(state, "observe") if confirmation == "confirmed" else "observe"
    return {
        "state": state,
        "confirmation": confirmation,
        "strategy_hint": strategy,
        "can_route": confirmation == "confirmed" and strategy != "observe",
        "regime": reg,
        "reasons": reasons,
        "note": "状态提示，不是收益预测；未 confirmed 不自动路由。",
    }
