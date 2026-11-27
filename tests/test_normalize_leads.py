"""线索归一化测试。"""
import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


nl = _load("normalize_leads", "scanner/normalize_leads.py")


def row(**kw):
    base = {
        "sample_id": "S1", "category": "volume_leader", "chain": "BSC",
        "symbol": "ABC", "name": "ABC", "contract": "0x" + "11" * 20,
        "pool": "0x" + "22" * 20, "event_type": "volume_leader",
        "event_date_utc": "2026-10-01", "source_url": "https://x.com/a",
        "x_mentions_7d": "100", "confidence": "0.5",
    }
    base.update(kw)
    return base


def test_category_and_event_are_normalized():
    r = nl.normalize_row(row())
    assert r["category"] == "meme"
    assert r["event_type"] == "volume_leader"
    assert r["usable_for_backtest"] is True
    assert r["priority"] == "P0"


def test_alpha_and_stock_mapping():
    assert nl.normalize_row(row(category="Binance Alpha"))["category"] == "alpha"
    assert nl.normalize_row(row(category="X Layer 美股 LP", chain="X Layer", symbol="AAPLx"))["category"] == "stock"


def test_invalid_contract_flagged():
    r = nl.normalize_row(row(contract="0x1234"))
    assert r["contract_valid"] is False
    assert "invalid_contract" in r["known_issues"]
    assert r["contract"] == ""


def test_missing_pool_not_usable():
    r = nl.normalize_row(row(pool=""))
    assert r["pool_valid"] is False
    assert r["usable_for_backtest"] is False
    assert r["priority"] == "P1"
