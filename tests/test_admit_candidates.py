"""scanner -> 准入管线的只读测试。"""
import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ac = _load("admit_candidates", "scanner/admit_candidates.py")


def sec():
    return {
        "is_honeypot": False, "cannot_sell_all": False, "buy_tax_pct": 0, "sell_tax_pct": 0,
        "owner_renounced": True, "is_mintable": False, "can_take_back_ownership": False,
        "hidden_owner": False, "owner_change_balance": False, "slippage_modifiable": False,
        "transfer_pausable": False, "is_blacklisted": False, "is_open_source": True,
        "is_proxy": False, "lp_locked_pct": 0,
    }


def raw():
    return {
        "chain": "base", "symbol": "ABC", "address": "0x" + "22" * 20,
        "pool_full": "0x" + "22" * 20, "contract": "0x" + "11" * 20,
        "quote_symbol": "USDC", "liq": 500000, "vol24h": 1000000,
        "fee": 0.003, "age_h": 48, "turnover": 2, "score": 65, "status": "eligible",
    }


def enriched():
    x = raw()
    x.update({
        "category_hint": "meme", "security": sec(), "coverage_15m": 0.95,
        "exit_slippage_pct": 2.0, "regime": "up",
    })
    return x


def test_raw_scanner_item_is_observe_not_reject():
    out = ac.run({"scanned_at": "x", "top": [raw()]})
    assert out["counts"] == {"admit": 0, "observe": 1, "reject": 0}
    item = out["items"][0]
    assert item["decision"] == "observe"
    assert {n["code"] for n in item["needs"]} >= {"needs_category", "needs_security", "needs_coverage_15m"}
    assert item["position_cap"] is None


def test_enriched_item_can_admit():
    out = ac.run({"top": [enriched()]})
    item = out["items"][0]
    assert item["decision"] == "admit"
    assert item["strategy"] == "B_no_swap"
    assert item["position_cap"] is None


def test_missing_top_raises():
    try:
        ac.run({})
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")


def test_stock_without_market_state_observe():
    x = enriched()
    x.update({"category_hint": "stock", "chain": "x-layer"})
    out = ac.run({"top": [x]})
    item = out["items"][0]
    assert item["decision"] == "observe"
    assert any(n["code"] == "needs_market_state" for n in item["needs"])
