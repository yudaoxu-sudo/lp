"""value-onchain 离线测试。"""
import os
import sys
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import importlib.util
spec = importlib.util.spec_from_file_location(
    "value_onchain", os.path.join(ROOT, "scripts", "value-onchain.py"))
vo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vo)


def test_range_metrics_inside():
    pos, status, out = vo.range_metrics(-49043, -51700, -46450)
    assert status == "in_range" and out == 0.0
    assert 0.0 < pos < 1.0


def test_range_metrics_out_above():
    pos, status, out = vo.range_metrics(100, -51700, -46450)
    assert status == "out_above" and pos > 1 and out > 0


def test_range_metrics_out_below():
    pos, status, out = vo.range_metrics(-60000, -51700, -46450)
    assert status == "out_below" and pos < 0 and out > 0


def test_pool_metrics_parses_dexscreener():
    fake = {"pairs": [{"liquidity": {"usd": 2963720.07},
                       "volume": {"h24": 5592434.21},
                       "priceChange": {"h24": 4.48}}]}
    with patch.object(vo, "_get", return_value=fake):
        m = vo.pool_metrics("0x" + "aa" * 20)
    assert m["tvl_usd"] == 2963720.07
    assert m["vol24"] == 5592434.21
    assert m["chg24"] == 4.48


def test_pool_metrics_missing_is_empty():
    with patch.object(vo, "_get", side_effect=OSError("offline")):
        assert vo.pool_metrics("0x" + "bb" * 20) == {}


def test_amounts_all_token0_below_range():
    a0, a1 = vo.amounts(10**18, 0.5, 1.0, 2.0)
    assert a0 > 0 and a1 == 0


def test_amounts_all_token1_above_range():
    a0, a1 = vo.amounts(10**18, 3.0, 1.0, 2.0)
    assert a0 == 0 and a1 > 0


def test_token_price_quote_uses_division():
    vo.PRICE_CACHE.clear()
    fake = {"pairs": [{
        "baseToken": {"address": "0x" + "aa" * 20},
        "quoteToken": {"address": "0x" + "bb" * 20},
        "priceUsd": "1.78", "priceNative": "1.78",
        "liquidity": {"usd": 100000},
    }]}
    with patch.object(vo, "_get", return_value=fake):
        p = vo.token_price("0x" + "bb" * 20)
    assert abs(p - 1.0) < 1e-9


def test_token_price_base():
    vo.PRICE_CACHE.clear()
    fake = {"pairs": [{
        "baseToken": {"address": "0x" + "aa" * 20},
        "quoteToken": {"address": "0x" + "bb" * 20},
        "priceUsd": "1.78", "priceNative": "1.0",
        "liquidity": {"usd": 100000},
    }]}
    with patch.object(vo, "_get", return_value=fake):
        p = vo.token_price("0x" + "aa" * 20)
    assert p == 1.78
