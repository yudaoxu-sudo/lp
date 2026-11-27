"""staging 审批流测试。"""
import importlib.util
import os
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ap = _load("approve_staged", "watchlist/approve_staged.py")
NOW = datetime(2026, 10, 25, tzinfo=timezone.utc)
POOL = "0x" + "22" * 20
CHAIN = "base"


def staging(expired=False):
    return {"items": [{
        "chain": CHAIN, "symbol": "ABC", "pair": "ABC", "pool": POOL,
        "mint": "0x" + "11" * 20, "fee": 0.003, "category": "meme",
        "strategy": "B_no_swap", "regime": "up", "coverage_15m": 0.95,
        "expires_at": (NOW + (-1 if expired else 1) * timedelta(days=1)).isoformat(),
    }]}


def test_confirm_code_and_approve():
    st = staging()
    code = ap.confirm_code(CHAIN, POOL)
    cfg, new_st, entry = ap.approve(st, [], POOL, code, now=NOW)
    assert cfg[0]["pool"] == POOL
    assert cfg[0]["strategy"] == "B_no_swap"
    assert cfg[0]["approved_by"] == "manual"
    assert new_st["items"] == []
    assert entry["approved_at"]


def test_wrong_confirm_rejected():
    try:
        ap.approve(staging(), [], POOL, "deadbeef", now=NOW)
    except ValueError as e:
        assert "confirm" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_expired_cannot_approve():
    code = ap.confirm_code(CHAIN, POOL)
    try:
        ap.approve(staging(expired=True), [], POOL, code, now=NOW)
    except ValueError as e:
        assert "过期" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_duplicate_config_rejected():
    code = ap.confirm_code(CHAIN, POOL)
    cfg = [{"chain": CHAIN, "pool": POOL}]
    try:
        ap.approve(staging(), cfg, POOL, code, now=NOW)
    except ValueError as e:
        assert "已存在" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_reject_removes():
    code = ap.confirm_code(CHAIN, POOL)
    new_st, item = ap.reject(staging(), POOL, code)
    assert item["pool"] == POOL
    assert new_st["items"] == []


def test_list_shows_confirm_and_expiry():
    rows = ap.list_items(staging(), now=NOW)
    assert rows[0]["confirm"] == ap.confirm_code(CHAIN, POOL)
    assert rows[0]["expired"] is False
