"""enrichment 纯函数测试：不访问网络。"""
import importlib.util
import os
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sec = _load("enrich_security", "enrich/security.py")
cov = _load("enrich_coverage", "enrich/coverage.py")
reg = _load("enrich_regime", "enrich/regime.py")
cat = _load("enrich_category", "enrich/category.py")
slip = _load("enrich_slippage", "enrich/slippage.py")
rew = _load("enrich_rewards", "enrich/rewards.py")

NOW = 1_800_000_000


def test_goplus_normalize():
    raw = {
        "is_honeypot": "0", "cannot_sell_all": "0", "buy_tax": "0.01", "sell_tax": "0.02",
        "owner_address": "", "is_mintable": "0", "can_take_back_ownership": "0",
        "hidden_owner": "0", "owner_change_balance": "0", "is_blacklisted": "0",
        "transfer_pausable": "0", "slippage_modifiable": "0", "is_proxy": "0",
        "is_open_source": "1", "holders": [], "lp_holders": [],
    }
    out = sec.normalize_goplus(raw)
    assert out["source"] == "goplus"
    assert out["buy_tax_pct"] == 1.0
    assert out["owner_renounced"] is True


def test_rugcheck_normalize_freeze_authority():
    raw = {
        "mintAuthority": None,
        "freezeAuthority": "Freeze111",
        "transferFee": {"transferFeeBasisPoints": 250},
        "risks": [{"name": "Low liquidity"}],
        "totalHolders": 1234,
    }
    out = sec.normalize_rugcheck(raw)
    assert out["source"] == "rugcheck"
    assert out["is_mintable"] is False
    assert out["transfer_pausable"] is True
    assert out["buy_tax_pct"] == 2.5
    assert out["owner_renounced"] is False


def test_fetch_evm_uses_injected_http():
    calls = []

    def fake(url):
        calls.append(url)
        return {"result": {"0x" + "11" * 20: {"is_open_source": "1", "holders": []}}}

    out = sec.fetch_evm("0x" + "11" * 20, "x-layer", http_get_json=fake)
    assert out and out["source"] == "goplus"
    assert calls and "196" in calls[0]


def test_coverage_full_window():
    def fake(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        before = int(q["before_timestamp"][0])
        rows = []
        for ts in range(NOW - 14 * 86400 + 900, NOW + 1, 900):
            if ts <= before:
                rows.append([ts, 1, 1, 1, 1, 100])
        rows = rows[-1000:]
        return {"data": {"attributes": {"ohlcv_list": list(reversed(rows))}}}

    out = cov.coverage("pool", "base", days=14, now=NOW, http_get_json=fake)
    assert out["observed_bars"] == 14 * 96
    assert out["coverage"] == 1.0
    assert out["missing_bars"] == 0


def test_coverage_sparse():
    def fake(url):
        return {"data": {"attributes": {"ohlcv_list": [[NOW - 900, 1, 1, 1, 1, 10]]}}}

    out = cov.coverage("pool", "base", days=14, now=NOW, http_get_json=fake)
    assert out["observed_bars"] == 1
    assert out["coverage"] < 0.5


def test_regime_labels_are_point_in_time():
    up = [{"ts": i * 3600, "close": 100 * (1.01 ** i), "volume": 100} for i in range(200)]
    dn = [{"ts": i * 3600, "close": 100 * (0.99 ** i), "volume": 100} for i in range(200)]
    flat = [{"ts": i * 3600, "close": 100, "volume": 100} for i in range(200)]
    assert reg.classify(up)["regime"] == "pump"
    assert reg.classify(dn)["regime"] == "slow"
    assert reg.classify(flat)["regime"] == "chop"
    assert reg.classify(up[:100])["regime"] == "unknown"
    assert reg.classify(up)["point_in_time"] is True


def test_category_explicit_and_heuristics():
    assert cat.classify_category({"category": "incentive"})["category"] == "incentive"
    assert cat.classify_category({"chain": "x-layer", "symbol": "AAPLx"})["category"] == "stock"
    assert cat.classify_category({"chain": "base", "symbol": "USDC"})["category"] == "major"
    assert cat.classify_category({"chain": "base", "symbol": "ABC", "age_hours": 48})["category"] == "meme"


def test_slippage_increases_with_size():
    small = slip.estimate_exit_slippage(1_000_000, 100)
    big = slip.estimate_exit_slippage(1_000_000, 10_000)
    assert small and big
    assert big["exit_slippage_pct"] > small["exit_slippage_pct"]


def test_reward_normalize_points_and_invalid():
    r = rew.normalize_reward({"apr_pct": 500, "type": "points"})
    assert r["type"] == "points" and r["apr_pct"] == 500
    assert rew.normalize_reward({"apr_pct": -1, "type": "usd"}) is None
    assert rew.normalize_reward({"apr_pct": 10, "type": "unknown"}) is None


def test_stock_coverage_uses_market_hours():
    def fake(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        before = int(q["before_timestamp"][0])
        rows = []
        for ts in range(NOW - 14 * 86400 + 900, NOW + 1, 900):
            if ts <= before:
                rows.append([ts, 1, 1, 1, 1, 100])
        return {"data": {"attributes": {"ohlcv_list": list(reversed(rows[-1000:]))}}}

    out = cov.coverage("pool", "x-layer", days=14, now=NOW, http_get_json=fake,
                       market_hours="us_equity")
    assert out["expected_bars"] < 14 * 96
    assert out["coverage"] == 1.0
    assert out["market_hours"] == "us_equity"
