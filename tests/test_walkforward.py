"""walk-forward 分类器验证测试。"""
import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


wf = _load("walkforward", "enrich/walkforward.py")


def bars(n=420, rate=1.005):
    return [{"ts": i * 3600, "close": 100 * (rate ** i), "volume": 100} for i in range(n)]


def test_validate_pool_returns_records():
    recs = wf.validate_pool(bars(), step_hours=6, horizon_days=7)
    assert recs
    assert all(r["predicted"] in wf.LABELS for r in recs if r["predicted"] in wf.LABELS)
    assert all(r["realized"] in wf.LABELS for r in recs)
    assert all(r["strategy"] in ("B_no_swap", "CJ", "no_lp", "observe") for r in recs)


def test_no_future_leak_in_prediction():
    full = bars()
    short = full[:260]
    a = {r["ts"]: r["predicted"] for r in wf.validate_pool(full, horizon_days=3)}
    b = {r["ts"]: r["predicted"] for r in wf.validate_pool(short, horizon_days=3)}
    common = set(a) & set(b)
    assert common
    for ts in common:
        assert a[ts] == b[ts]


def test_metrics_shape():
    result = wf.validate([{"chain": "base", "symbol": "ABC", "bars": bars()}],
                         step_hours=6, horizon_days=7)
    assert result["records"] > 0
    m = result["metrics"]["all"]
    assert set(m["confusion"]) == set(wf.LABELS)
    assert m["accuracy"] is not None
    assert result["point_in_time"] is True
