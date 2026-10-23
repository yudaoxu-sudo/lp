"""range_advisor 离线测试：不访问网络。"""
import json
import sys
import os
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from analyze import range_advisor as ra

USDT = "0x55d398326f99059ff775485246999027b3197955"
MEME = "0x" + "11" * 20
POOL = "0x" + "aa" * 20


def make_pool(**over):
    pool = {
        "address": POOL,
        "chain": "bsc",
        "source": "test",
        "dex": "uniswap-bsc",
        "tvl_usd": 100_000.0,
        "volume_24h_usd": 50_000.0,
        "volume_tvl_ratio": 0.5,
        "fee": 0.0025,
        "fee_assumed": False,
        "tick_spacing": 50,
        "token0": {"address": USDT, "symbol": "USDT", "decimals": 18},
        "token1": {"address": MEME, "symbol": "MEME", "decimals": 18},
        "target_token": MEME,
        "price_quote_token": USDT,
        "price_unit": "USDT/MEME",
        "current_price_usd": 1.0,
        "stable_pair": False,
        "_price": 1.0,
        "_family": "uniswap",
        "_target_is_token0": False,
        "_warnings": [],
    }
    pool.update(over)
    return pool


def run(pool, sigma=0.05, **kw):
    with patch.object(ra, "_gt_pools", return_value=[pool]), \
         patch.object(ra, "_sigma_daily", return_value=sigma):
        return ra.advise_range(MEME, 100.0, chain="bsc", **kw)


def test_tick_alignment_and_inside_price():
    out = run(make_pool())
    rec = out["recommended"]
    assert rec["tick_lower"] is not None
    assert rec["tick_upper"] is not None
    assert rec["tick_lower"] % 50 == 0
    assert rec["tick_upper"] % 50 == 0
    assert rec["lower"] < out["current_price"] < rec["upper"]


def test_recommended_meets_target_prob_when_possible():
    out = run(make_pool(), sigma=0.05, target_prob=0.75)
    assert out["recommended"]["out_of_range_prob"] <= 0.25 + 1e-9
    assert len(out["alternatives"]) == 2


def test_higher_volatility_gives_wider_ranges():
    low = run(make_pool(), sigma=0.05)
    high = run(make_pool(), sigma=0.50)
    assert high["recommended"]["width_pct"] > low["recommended"]["width_pct"]
    assert high["recommended"]["out_of_range_prob"] <= 0.25 + 1e-9


def test_stable_pair_stays_narrow_and_warns():
    stable = make_pool(
        stable_pair=True,
        fee=0.0001,
        tick_spacing=1,
        token1={"address": "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d", "symbol": "USDC", "decimals": 18},
        target_token="0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d",
        price_unit="USDT/USDC",
        _price=1.0,
    )
    out = run(stable, sigma=0.20)
    assert out["recommended"]["width_pct"] < 5.0
    assert any("稳定币" in w for w in out["warnings"])


def test_sigma_fallback_without_ohlcv():
    warnings = []
    pool = make_pool()
    with patch.object(ra, "_get_json", side_effect=OSError("offline")):
        sigma = ra._sigma_daily(pool, warnings)
    assert sigma == ra.DEFAULT_SIGMA_DAILY
    assert any("兜底" in w for w in warnings)


def test_output_is_json_serializable():
    out = run(make_pool())
    text = json.dumps(out, ensure_ascii=False)
    assert "recommended" in text
    assert "fee_income_fraction" in text


def test_assumed_fee_has_no_ticks():
    out = run(make_pool(fee_assumed=True, tick_spacing=None))
    assert out["recommended"]["tick_lower"] is None
    assert any("tick" in w for w in out["warnings"])
