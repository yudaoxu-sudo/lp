"""多信号状态确认测试。"""
import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


st = _load("state_confirm", "enrich/state.py")


def bars(n=200, rate=1.01):
    return [{"ts": i * 3600, "close": 100 * (rate ** i), "volume": 100} for i in range(n)]


def test_trend_confirmed():
    out = st.confirm(bars())
    assert out["state"] in ("pump", "up")
    assert out["confirmation"] == "confirmed"
    assert out["can_route"] is True
    assert out["strategy_hint"] == "B_no_swap"


def test_flat_is_chop():
    flat = [{"ts": i * 3600, "close": 100, "volume": 100} for i in range(200)]
    out = st.confirm(flat)
    assert out["state"] == "chop"
    assert out["confirmation"] == "confirmed"
    assert out["strategy_hint"] == "CJ"


def test_short_is_unknown():
    out = st.confirm(bars(100))
    assert out["state"] == "unknown"
    assert out["confirmation"] == "unknown"
    assert out["can_route"] is False
