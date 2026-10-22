"""watchlist 测试：python3 -m pytest tests/test_watch.py -q"""
import importlib.util
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


w = _load("lp_watch", "watchlist/watch.py")


def test_parse_fee():
    assert w.parse_fee(0.01) == 0.01
    assert w.parse_fee("1%") == 0.01
    assert w.parse_fee(1) == 0.01
    assert w.parse_fee(None) == 0.0


def test_calc_fee_apr():
    # 1M volume, 1% fee, 500k TVL -> 1M*0.01*365/500k*100 = 730%
    assert abs(w.calc_fee_apr(1_000_000, 0.01, 500_000) - 730.0) < 1e-6
    assert w.calc_fee_apr(0, 0.01, 500_000) == 0.0
    assert w.calc_fee_apr(1_000_000, 0.01, 0) == 0.0


def test_check_alerts_chg_and_tvl():
    cur = {"chg24": 25.0, "tvl": 600_000, "price": 1.2, "fee_apr": 100}
    prev = {"tvl": 1_000_000, "price": 1.0, "fee_apr": 300}
    alerts = w.check_alerts(cur, prev)
    assert any("24h" in a for a in alerts)
    assert any("TVL" in a for a in alerts)
    assert any("APR" in a for a in alerts)


def test_should_emit_cooldown():
    import time
    now = time.time()
    assert w.should_emit(None, ["x"], now) is True
    prev = {"until": now + 600, "reasons": ["x"]}
    assert w.should_emit(prev, ["x"], now) is False
    assert w.should_emit(prev, ["y"], now) is True
    assert w.should_emit({"until": now - 1, "reasons": ["x"]}, ["x"], now) is True


def test_atomic_write(tmp_path):
    p = tmp_path / "a.json"
    w.atomic_write_json(str(p), {"ok": True})
    assert json.loads(p.read_text())["ok"] is True
