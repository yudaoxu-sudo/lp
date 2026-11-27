"""playbook 决策表测试。"""
import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pb = _load("lp_playbook", "policy/lp_playbook.py")


def test_trend_confirmed_uses_b_with_stop():
    r = pb.decide("meme", "up", "confirmed", 0.9, "full")
    assert r["decision"] == "trade"
    assert r["strategy"] == "B_no_swap"
    assert r["stop"]["price_stop_pct"] == 10.0
    assert r["position_cap"] is None


def test_trend_weak_observes():
    r = pb.decide("meme", "up", "weak", 0.9, "full")
    assert r["decision"] == "observe"


def test_chop_confirmed_uses_cj():
    r = pb.decide("meme", "chop", "confirmed", 0.9, "full")
    assert r["decision"] == "trade"
    assert r["strategy"] == "CJ"


def test_down_no_lp():
    r = pb.decide("meme", "down", "confirmed", 0.9, "full")
    assert r["decision"] == "no_lp"
    assert r["strategy"] == "hold"


def test_market_closed_observes():
    r = pb.decide("stock", "up", "confirmed", 0.9, "full", market_open=False)
    assert r["decision"] == "observe"


def test_low_coverage_observes():
    r = pb.decide("meme", "up", "confirmed", 0.3, "full")
    assert r["decision"] == "observe"
