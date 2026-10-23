"""increaseLiquidity 离线测试。"""
import importlib.util
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("increase", os.path.join(ROOT, "exec", "increase.py"))
inc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inc)


def test_build_data():
    data = inc.build_increase_data(2864636, 0, 10**18, 0, 995 * 10**15, 1700000000)
    assert data.startswith("0x219f5d17")
    assert len(data) == 2 + 8 + 6 * 64
    words = [int(data[10 + i * 64: 10 + (i + 1) * 64], 16) for i in range(6)]
    assert words[0] == 2864636
    assert words[2] == 10**18


def test_sqrt_tick_zero():
    assert inc._sqrt_ratio_at_tick(0) == 1 << 96


def test_sqrt_tick_monotonic():
    assert inc._sqrt_ratio_at_tick(100) > inc._sqrt_ratio_at_tick(99)
    assert inc._sqrt_ratio_at_tick(-100) < inc._sqrt_ratio_at_tick(-99)


def test_quote_above_range_all_token1():
    sp = inc._sqrt_ratio_at_tick(6000)
    liq, u0, u1 = inc._quote_increase(sp, 4800, 5400, 0, 10**18)
    assert liq > 0 and u0 == 0 and u1 == 10**18


def test_quote_below_range_all_token0():
    sp = inc._sqrt_ratio_at_tick(4000)
    liq, u0, u1 = inc._quote_increase(sp, 4800, 5400, 10**18, 0)
    assert liq > 0 and u1 == 0 and u0 == 10**18


def test_quote_in_range():
    sp = inc._sqrt_ratio_at_tick(5000)
    liq, u0, u1 = inc._quote_increase(sp, 4800, 5400, 10**18, 10**18)
    assert liq > 0
    assert 0 <= u0 <= 10**18 and 0 <= u1 <= 10**18


def test_approvals_zero_then_amount():
    t0, t1 = "0x" + "11" * 20, "0x" + "22" * 20
    npm = inc.PANCAKE_NPM
    out = inc._approvals(t0, t1, 50, 0, [10, 100], npm)
    assert [x["amount"] for x in out] == ["0", "50"]
    assert out[0]["calldata"].startswith("0x095ea7b3")


def test_binding_rejects_unknown_npm():
    try:
        inc._binding("1", "0x" + "11" * 20, "okx", 1, 0, "0x" + "33" * 20, 50)
    except inc.IncreaseError as e:
        assert "npm" in str(e)
    else:
        raise AssertionError("expected IncreaseError")
