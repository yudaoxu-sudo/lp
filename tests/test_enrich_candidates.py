"""scanner enrichment 管线测试（无网络）。"""
import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ec = _load("enrich_candidates", "scanner/enrich_candidates.py")


def item():
    return {
        "chain": "base", "symbol": "ABC", "address": "0x" + "22" * 20,
        "pool_full": "0x" + "22" * 20, "contract": "0x" + "11" * 20,
        "quote_symbol": "USDC", "liq": 500000, "vol24h": 1000000,
        "fee": 0.003, "age_h": 48, "turnover": 2, "score": 65, "status": "eligible",
    }


def test_enrich_item_fills_fields():
    out, errs = ec.enrich_item(
        item(),
        security_fn=lambda: {"is_honeypot": False},
        coverage_fn=lambda: {"coverage": 0.95, "observed_bars": 100},
        bars_fn=lambda: [{"ts": i, "close": 100 + i, "volume": 1} for i in range(200)],
    )
    assert errs == []
    assert out["security"]["is_honeypot"] is False
    assert out["coverage_15m"] == 0.95
    assert out["regime"] == "pump"
    assert out["category"] == "meme"
    assert out["exit_slippage_pct"] is not None
    assert out["regime_detail"]["point_in_time"] is True


def test_enrich_item_errors_leave_fields_empty():
    out, errs = ec.enrich_item(
        item(),
        security_fn=lambda: None,
        coverage_fn=lambda: None,
        bars_fn=lambda: None,
    )
    assert "security_unavailable" in errs
    assert "coverage_unavailable" in errs
    assert "regime_unavailable" in errs
    assert out.get("security") is None
    assert out.get("coverage_15m") is None
    assert out.get("regime") == "unknown"


def test_run_limit_and_item_count():
    payload = {"scanned_at": "x", "top": [item(), item()]}
    out = ec.run(
        payload, limit=1, sleep_s=0,
        security_fn=lambda: None, coverage_fn=lambda: None, bars_fn=lambda: None,
    )
    assert len(out["items"]) == 1
    assert out["errors"]
