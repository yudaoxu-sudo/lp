"""add_preview 离线测试：不访问网络。"""
import sys, os
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from analyze import add_preview as ap

BTW = "0x444045b0ee1ee319a660a5e3d604ca0ffa35acaa"
USDT = "0x55d398326f99059ff775485246999027b3197955"
POOL = "0x" + "aa" * 20
WALLET = "0x" + "99" * 20

POOL_STATE = {
    "pool": POOL, "token0": BTW, "token1": USDT, "fee": 10000,
    "tick_spacing": 200, "sqrt_price_x96": int(1.7 * ap.Q96), "tick": 5293,
    "factory": None, "dex": "uniswap",
    "npm": "0x7b8A01B39D58278b5DE7e48c8449c9f4F5170613",
}
TOKENS = {
    BTW: {"address": BTW, "symbol": "BTW", "decimals": 18},
    USDT: {"address": USDT, "symbol": "USDT", "decimals": 18},
}


def test_liquidity_roundtrip():
    a, b = ap.sqrt_at_tick(-1600), ap.sqrt_at_tick(12600)
    p = 1.0
    for amount in (10**18, 5 * 10**18):
        liq = ap.liquidity_for_amount1(amount, p, a, b)
        _, amount1 = ap.amounts_for_liquidity(liq, p, a, b)
        assert abs(amount1 - amount) / amount < 1e-9


def test_mint_calldata_shape():
    data = ap.mint_calldata(BTW, USDT, 10000, -1600, 12600, 1, 2, 0, 0, WALLET, 123)
    assert data.startswith("0x" + ap.MINT_SELECTOR)
    assert len(data) == 2 + 8 + 11 * 64
    assert data[10:74].endswith(BTW[2:])


def test_preview_offline():
    def fake_rpc(url, method, params):
        return "0x"

    with patch.object(ap, "read_pool", return_value=dict(POOL_STATE)), \
         patch.object(ap, "read_token", side_effect=lambda url, t: dict(TOKENS[t])), \
         patch.object(ap, "_rpc", side_effect=fake_rpc):
        out = ap.preview(POOL, 20, -1600, 12600, WALLET, token_in=USDT)

    assert out["amount1_raw"] == 20 * 10**18
    assert out["amount0_raw"] > 0
    assert out["calldata"].startswith("0x" + ap.MINT_SELECTOR)
    assert out["simulation"]["ok"] is False


def test_tick_alignment_rejected():
    with patch.object(ap, "read_pool", return_value=dict(POOL_STATE)), \
         patch.object(ap, "read_token", side_effect=lambda url, t: dict(TOKENS[t])):
        try:
            ap.preview(POOL, 20, -1599, 12600, WALLET, token_in=USDT)
        except ValueError as e:
            assert "对齐" in str(e)
        else:
            raise AssertionError("expected ValueError")
