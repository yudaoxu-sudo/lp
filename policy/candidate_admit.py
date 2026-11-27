#!/usr/bin/env python3
"""资产无关的 LP 候选准入（纯函数，不联网、不交易）。

用途：把扫描/人工发现的池，按“安全硬门槛 + 可交易性 + 收益质量 + 行情/策略适配”
输出 admit / observe / reject。支持 meme、alpha、X Layer 美股、主流、激励池。

设计约束：
- 不设仓位上限；仓位由用户决定。
- 奖励 APR 单独建模，points 不折算成 USD。
- 换手率不直接加分/拒绝，只作为需要解释的信号。
- 行情/策略是建议，不是自动下单。
"""

from __future__ import annotations

import math

CATEGORIES = ("meme", "alpha", "stock", "major", "incentive")
CHAINS = ("bsc", "base", "solana", "x-layer", "x_layer", "robinhood", "arc")
# Robinhood / Arc 可以扫，但当前不做正式准入（数据/流动性不足）。
OBSERVE_ONLY_CHAINS = ("robinhood", "arc")
STRATEGY_BY_REGIME = {
    "pump": "B_no_swap",
    "up": "B_no_swap",
    "chop": "CJ",
    "down": "no_lp",
    "slow": "no_lp",
}

DEFAULTS = {
    "min_coverage_15m": 0.50,
    "max_exit_slippage_pct": 5.0,
    "max_tax_pct": 5.0,
    "blacklist_tax_pct": 10.0,
    "min_liquidity_usd": 10_000.0,
    "min_score": 60.0,
    "observe_age_hours": 6.0,
    "mature_age_hours": 14.0 * 24.0,
    "require_state_confirmation": False,
}


def _num(value, default=None):
    if isinstance(value, bool):
        return default
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return out if math.isfinite(out) else default


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _security_failures(sec, policy):
    """返回 (fails, warnings, blacklist)。安全数据缺失时 fail-closed。"""
    fails, warns = [], []
    if not isinstance(sec, dict) or not sec:
        return [{"code": "security_unavailable", "msg": "安全数据缺失"}], [], False

    blacklist = False
    if sec.get("is_honeypot"):
        fails.append({"code": "honeypot", "msg": "蜜罐"})
        blacklist = True
    if sec.get("cannot_sell_all"):
        fails.append({"code": "cannot_sell_all", "msg": "不能全部卖出"})
    buy = _num(sec.get("buy_tax_pct"), 0.0)
    sell = _num(sec.get("sell_tax_pct"), 0.0)
    tax = max(buy, sell)
    if tax > policy["max_tax_pct"]:
        fails.append({"code": "tax", "msg": f"买卖税 {tax:.1f}% > {policy['max_tax_pct']:.0f}%"})
    if tax > policy["blacklist_tax_pct"]:
        blacklist = True
    if sec.get("owner_renounced") is False:
        fails.append({"code": "owner_not_renounced", "msg": "owner 未放弃"})
    for key, msg in (
        ("is_mintable", "可增发"),
        ("can_take_back_ownership", "可收回 owner"),
        ("hidden_owner", "隐藏 owner"),
        ("owner_change_balance", "owner 可改余额"),
        ("slippage_modifiable", "税率可修改"),
        ("transfer_pausable", "可暂停转账"),
    ):
        if sec.get(key):
            fails.append({"code": key, "msg": msg})
    if sec.get("is_blacklisted"):
        fails.append({"code": "blacklist_function", "msg": "合约有黑名单功能"})
    if sec.get("is_open_source") is False:
        fails.append({"code": "not_open_source", "msg": "合约未开源"})
    if sec.get("is_proxy"):
        warns.append({"code": "proxy", "msg": "代理合约，逻辑可升级"})
    if sec.get("lp_locked_pct") is None:
        warns.append({"code": "lp_lock_unknown", "msg": "LP 锁仓无数据"})
    return fails, warns, blacklist


def _reward(reward, policy):
    """返回 (effective_apr_pct, warnings, failures)。points 不折算 USD。"""
    warns, fails = [], []
    if not reward:
        return 0.0, warns, fails
    apr = _num(reward.get("apr_pct"), 0.0)
    if apr <= 0:
        return 0.0, warns, fails
    rtype = _text(reward.get("type")).lower() or "points"
    if rtype == "points":
        warns.append({"code": "reward_points", "msg": "奖励为积分，不计入 USD APR"})
        return 0.0, warns, fails
    haircut = 1.0 if rtype == "usd" else 0.5
    if rtype not in ("usd", "token"):
        warns.append({"code": "reward_type_unknown", "msg": f"未知奖励类型 {rtype}"})
        return 0.0, warns, fails
    expiry = _num(reward.get("expiry_days"))
    if expiry is not None and expiry <= 0:
        fails.append({"code": "reward_expired", "msg": "奖励已过期"})
        return 0.0, warns, fails
    if expiry is not None and expiry < 7:
        haircut *= 0.5
        warns.append({"code": "reward_short_expiry", "msg": f"奖励仅剩 {expiry:.0f} 天"})
    lock = _num(reward.get("lock_days"), 0.0) or 0.0
    if lock > 30:
        haircut *= 0.5
        warns.append({"code": "reward_locked", "msg": f"奖励锁仓 {lock:.0f} 天"})
    if rtype == "token" and not _text(reward.get("token")):
        warns.append({"code": "reward_token_missing", "msg": "奖励 token 未填"})
    return max(0.0, apr * haircut), warns, fails


def _turnover_band(turnover):
    if turnover is None:
        return "unknown", []
    if turnover < 1:
        return "low", ["turnover_low"]
    if turnover <= 10:
        return "normal", []
    if turnover <= 50:
        return "active", []
    if turnover <= 200:
        return "high", ["turnover_high"]
    return "extreme", ["turnover_extreme"]


def assess(candidate, policy=None):
    """对单个候选做准入判断。

    candidate 关键字段：
      chain, symbol, contract, pool, category, quote_symbol,
      age_hours, liquidity_usd, volume_24h, fee, fee_source,
      coverage_15m, pool_verified, exit_slippage_pct,
      security{...}, reward{apr_pct,type,token,expiry_days,lock_days},
      regime, market_hours, market_open
    """
    pol = dict(DEFAULTS)
    if policy:
        pol.update({k: v for k, v in policy.items() if k in pol})

    reasons, warnings = [], []
    blacklist = False

    def reject(code, msg):
        reasons.append({"code": code, "msg": msg})

    def warn(code, msg):
        warnings.append({"code": code, "msg": msg})

    if not isinstance(candidate, dict):
        return {"decision": "reject", "reasons": [{"code": "bad_candidate", "msg": "不是对象"}],
                "warnings": [], "blacklist": False, "position_cap": None}

    chain = _text(candidate.get("chain")).lower()
    symbol = _text(candidate.get("symbol"))
    category = _text(candidate.get("category")).lower()
    contract = _text(candidate.get("contract"))
    pool = _text(candidate.get("pool"))

    if chain not in CHAINS:
        reject("chain_unsupported", f"不支持的链 {chain or '-'}")
    if category not in CATEGORIES:
        reject("category_invalid", f"未知类别 {category or '-'}")
    if category == "stock" and chain not in ("x-layer", "x_layer"):
        reject("stock_chain", "美股 LP 只支持 X Layer")
    if not symbol:
        reject("symbol_missing", "symbol 为空")
    if not contract:
        reject("contract_missing", "contract 为空")
    if not pool:
        reject("pool_missing", "pool 为空")
    if not candidate.get("pool_verified"):
        reject("pool_unverified", "主池未核实")

    sec_fails, sec_warns, blacklist = _security_failures(candidate.get("security"), pol)
    reasons.extend(sec_fails)
    warnings.extend(sec_warns)

    liquidity = _num(candidate.get("liquidity_usd"), 0.0)
    volume = _num(candidate.get("volume_24h"), 0.0)
    age = _num(candidate.get("age_hours"))
    fee = _num(candidate.get("fee"))
    coverage = _num(candidate.get("coverage_15m"))
    slip = _num(candidate.get("exit_slippage_pct"))

    if liquidity <= 0:
        reject("no_liquidity", "TVL 为 0")
    elif liquidity < pol["min_liquidity_usd"]:
        warn("liquidity_low", f"TVL ${liquidity:,.0f} < ${pol['min_liquidity_usd']:,.0f}")
    if volume <= 0:
        warn("volume_zero", "24h 成交为 0")
    if slip is None:
        warn("slip_unknown", "退出滑点未知")
    elif slip > pol["max_exit_slippage_pct"]:
        reject("exit_slippage", f"退出滑点 {slip:.1f}% > {pol['max_exit_slippage_pct']:.1f}%")
    if fee is None:
        warn("fee_unknown", "费率未知，按 0 计")
        fee = 0.0
    if coverage is None:
        warn("coverage_unknown", "15m 覆盖未知")
    elif coverage < pol["min_coverage_15m"]:
        warn("coverage_low", f"15m 覆盖 {coverage:.0%}，只观察")

    if age is None:
        warn("age_unknown", "池龄未知")
    elif age < 1:
        warn("age_lt_1h", "池龄 <1h，只观察")
    elif age < pol["observe_age_hours"]:
        warn("age_lt_6h", "池龄 <6h，只观察")
    elif age < 7 * 24:
        warn("age_new", "0-7 天新池，小仓/快通道")
    elif age < pol["mature_age_hours"]:
        warn("age_7_14d", "7-14 天独立观察层")

    regime = _text(candidate.get("regime")).lower()
    if regime not in STRATEGY_BY_REGIME:
        warn("regime_unknown", "行情未知，策略先观察")
        strategy = "observe"
    else:
        strategy = STRATEGY_BY_REGIME[regime]

    market_hours = _text(candidate.get("market_hours")).lower() or "24_7"
    market_open = candidate.get("market_open")
    if market_hours == "us_equity" and market_open is False:
        warn("market_closed", "美股休市，等开盘")

    turnover = volume / liquidity if liquidity > 0 else None
    band, band_flags = _turnover_band(turnover)
    warnings.extend({"code": f, "msg": f"换手 {turnover:.1f}（{band}）"} for f in band_flags)

    reward_apr, reward_warns, reward_fails = _reward(candidate.get("reward"), pol)
    warnings.extend(reward_warns)
    reasons.extend(reward_fails)
    fee_apr = fee * turnover * 365.0 * 100.0 if turnover is not None else 0.0
    total_apr = fee_apr + reward_apr

    # 评分只用于排序，不是唯一门槛。
    score = 50.0
    if fee_apr >= 20:
        score += 8
    if fee_apr >= 50:
        score += 7
    if fee_apr >= 100:
        score += 5
    if reward_apr >= 10:
        score += 8
    if reward_apr >= 50:
        score += 5
    if coverage is not None:
        score += 10 if coverage >= 0.8 else (5 if coverage >= 0.5 else -10)
    if slip is not None and slip <= 2:
        score += 5
    if liquidity >= 100_000:
        score += 5
    if category == "meme":
        score -= 10
    elif category in ("alpha", "stock", "incentive"):
        score -= 5
    if band == "extreme":
        score -= 5
    elif band == "low":
        score -= 5
    if age is not None and age < pol["observe_age_hours"]:
        score -= 10

    # 决策：硬拒绝 > 观察 > 准入。
    decision = "admit"
    if reasons:
        decision = "reject"
    elif chain in OBSERVE_ONLY_CHAINS:
        decision = "observe"
        warn("chain_observe_only", f"{chain} 只观察，不做正式准入")
    elif regime in ("down", "slow"):
        decision = "reject"
        reasons.append({"code": "regime_no_lp", "msg": f"{regime} 不做 LP"})
    elif strategy == "observe":
        decision = "observe"
    elif candidate.get("state_confirmation") in ("weak", "conflict", "unknown"):
        warn("state_not_confirmed", f"状态未确认：{candidate.get('state_confirmation')}")
        if pol.get("require_state_confirmation"):
            decision = "observe"
    elif coverage is not None and coverage < pol["min_coverage_15m"]:
        decision = "observe"
    elif age is not None and age < pol["observe_age_hours"]:
        decision = "observe"
    elif market_hours == "us_equity" and market_open is False:
        decision = "observe"
    elif score < pol["min_score"]:
        decision = "observe"
        warn("score_low", f"评分 {score:.0f} < {pol['min_score']:.0f}")

    if decision == "admit" and category == "stock":
        warn("stock_market_risk", "美股 LP：注意休市/开盘跳空/oracle")

    return {
        "decision": decision,
        "score": round(score, 1),
        "strategy": strategy,
        "category": category,
        "chain": chain,
        "symbol": symbol,
        "fee_apr_pct": round(fee_apr, 2),
        "reward_apr_effective_pct": round(reward_apr, 2),
        "total_apr_pct": round(total_apr, 2),
        "turnover": round(turnover, 3) if turnover is not None else None,
        "turnover_band": band,
        "reasons": reasons,
        "warnings": warnings,
        "blacklist": blacklist,
        "position_cap": None,
        "note": "不设仓位上限；仓位由用户决定，止损必选。",
    }


def main(argv=None):
    import argparse
    import json
    import sys

    ap = argparse.ArgumentParser(description="LP 候选准入（只读）")
    ap.add_argument("candidate_json", help="候选 JSON 文件，或 - 读 stdin")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args(argv)
    try:
        raw = sys.stdin.read() if args.candidate_json == "-" else open(args.candidate_json, encoding="utf-8").read()
        candidate = json.loads(raw)
    except Exception as exc:
        print(json.dumps({"decision": "reject", "error": str(exc)}, ensure_ascii=False))
        return 2

    result = assess(candidate)
    print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))
    return 0 if result["decision"] == "admit" else 1


if __name__ == "__main__":
    import sys
    sys.exit(main())
