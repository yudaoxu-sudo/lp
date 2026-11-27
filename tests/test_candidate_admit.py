"""候选准入纯函数测试：python3 -m pytest tests/test_candidate_admit.py -q"""
import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ca = _load("candidate_admit", "policy/candidate_admit.py")


def sec(**kw):
    base = {
        "is_honeypot": False,
        "cannot_sell_all": False,
        "buy_tax_pct": 0,
        "sell_tax_pct": 0,
        "owner_renounced": True,
        "is_mintable": False,
        "can_take_back_ownership": False,
        "hidden_owner": False,
        "owner_change_balance": False,
        "slippage_modifiable": False,
        "transfer_pausable": False,
        "is_blacklisted": False,
        "is_open_source": True,
        "is_proxy": False,
        "lp_locked_pct": 0,
    }
    base.update(kw)
    return base


def cand(**kw):
    base = {
        "chain": "base",
        "symbol": "ABC",
        "contract": "0x" + "11" * 20,
        "pool": "0x" + "22" * 20,
        "category": "meme",
        "quote_symbol": "USDC",
        "age_hours": 48,
        "liquidity_usd": 500_000,
        "volume_24h": 1_000_000,
        "fee": 0.003,
        "fee_source": "pool_fee",
        "coverage_15m": 0.95,
        "pool_verified": True,
        "exit_slippage_pct": 2.0,
        "security": sec(),
        "regime": "up",
        "market_hours": "24_7",
    }
    base.update(kw)
    return base


def test_happy_meme_admit():
    r = ca.assess(cand())
    assert r["decision"] == "admit"
    assert r["strategy"] == "B_no_swap"
    assert r["position_cap"] is None
    assert r["fee_apr_pct"] > 0


def test_honeypot_reject():
    r = ca.assess(cand(security=sec(is_honeypot=True)))
    assert r["decision"] == "reject"
    assert r["blacklist"] is True
    assert any(x["code"] == "honeypot" for x in r["reasons"])


def test_high_turnover_not_auto_reject():
    # 换手 100，旧规则会扣 60 分；新规则只标记，不拒绝。
    r = ca.assess(cand(volume_24h=50_000_000))
    assert r["decision"] == "admit"
    assert r["turnover_band"] == "high"
    assert any(x["code"].startswith("turnover_") for x in r["warnings"])


def test_points_reward_not_usd_apr():
    r = ca.assess(cand(
        volume_24h=250_000,
        fee=0.0025,
        reward={"apr_pct": 500, "type": "points"},
    ))
    assert r["reward_apr_effective_pct"] == 0
    assert any(x["code"] == "reward_points" for x in r["warnings"])


def test_x_layer_stock_with_usd_reward_admit():
    r = ca.assess(cand(
        chain="x-layer",
        category="stock",
        symbol="AAPLx",
        market_hours="us_equity",
        market_open=True,
        volume_24h=500_000,
        reward={"apr_pct": 40, "type": "usd", "expiry_days": 30},
    ))
    assert r["decision"] == "admit"
    assert r["category"] == "stock"
    assert r["reward_apr_effective_pct"] == 40


def test_down_regime_no_lp():
    r = ca.assess(cand(regime="down"))
    assert r["decision"] == "reject"
    assert r["strategy"] == "no_lp"
    assert any(x["code"] == "regime_no_lp" for x in r["reasons"])


def test_low_coverage_observe():
    r = ca.assess(cand(coverage_15m=0.30))
    assert r["decision"] == "observe"
    assert any(x["code"] == "coverage_low" for x in r["warnings"])


def test_unknown_security_fail_closed():
    r = ca.assess(cand(security=None))
    assert r["decision"] == "reject"
    assert any(x["code"] == "security_unavailable" for x in r["reasons"])


def test_weak_state_warns_by_default():
    r = ca.assess(cand(state_confirmation="weak"))
    assert any(x["code"] == "state_not_confirmed" for x in r["warnings"])


def test_weak_state_strict_observe():
    r = ca.assess(cand(state_confirmation="weak"), {"require_state_confirmation": True})
    assert r["decision"] == "observe"
    assert any(x["code"] == "state_not_confirmed" for x in r["warnings"])


def test_new_pool_observe():
    r = ca.assess(cand(age_hours=2))
    assert r["decision"] == "observe"
    assert any(x["code"] == "age_lt_6h" for x in r["warnings"])
