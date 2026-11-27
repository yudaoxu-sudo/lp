"""watchlist staging 只读测试。"""
import importlib.util
import os
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


st = _load("stage_admitted", "watchlist/stage_admitted.py")
NOW = datetime(2026, 10, 25, tzinfo=timezone.utc)


def admit():
    return {
        "decision": "admit", "chain": "base", "symbol": "ABC",
        "pool": "0x" + "22" * 20, "contract": "0x" + "11" * 20,
        "category": "meme", "strategy": "B_no_swap", "fee": 0.003,
        "regime": "up", "coverage_15m": 0.95, "exit_slippage_pct": 2.0,
        "position_cap": None,
    }


def test_admit_is_staged_and_cap_is_null():
    out = st.run({"items": [admit()]}, now=NOW)
    assert out["count"] == 1
    e = out["items"][0]
    assert e["status"] == "staged"
    assert e["position_cap"] is None
    assert e["expires_at"] > e["staged_at"]


def test_observe_is_skipped():
    x = admit(); x["decision"] = "observe"
    out = st.run({"items": [x]}, now=NOW)
    assert out["count"] == 0
    assert out["skipped"][0]["reason"].startswith("decision=")


def test_duplicate_pool_dedup():
    out = st.run({"items": [admit(), admit()]}, now=NOW)
    assert out["count"] == 1
    assert out["skipped"][0]["reason"] == "duplicate"


def test_bad_address_skipped():
    x = admit(); x["pool"] = "0x1234"
    out = st.run({"items": [x]}, now=NOW)
    assert out["count"] == 0
    assert out["skipped"][0]["reason"] == "invalid_address"
