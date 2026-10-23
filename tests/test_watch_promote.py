"""watchlist.promote 离线测试。"""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from watchlist import promote as wp

POOL = "0x" + "aa" * 20


def temp_json(data):
    fd, p = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    return p


def candidates():
    return [{
        "chain": "bsc", "address": "0x" + "11" * 20,
        "name": "ABC", "symbol": "ABC", "pool": POOL,
        "liq": 100000, "vol24h": 50000,
    }]


def test_load_and_find():
    p = temp_json({"top": candidates()})
    try:
        c = wp.load_candidates(p)
        assert wp.find_candidate(c, pool=POOL)["symbol"] == "ABC"
        assert wp.find_candidate(c, symbol="abc")["symbol"] == "ABC"
    finally:
        os.unlink(p)


def test_promote_appends_and_is_atomic():
    cpath = tempfile.mktemp(suffix=".json")
    try:
        out = wp.promote(cpath, candidates()[0])
        assert len(out) == 1 and out[0]["pool"] == POOL
        data = json.load(open(cpath))
        assert data[0]["chain"] == "bsc"
        assert data[0]["fee"] == 0.0
    finally:
        if os.path.exists(cpath): os.unlink(cpath)


def test_duplicate_rejected():
    cpath = temp_json([])
    try:
        wp.promote(cpath, candidates()[0])
        try:
            wp.promote(cpath, candidates()[0])
        except ValueError as e:
            assert "已存在" in str(e)
        else:
            raise AssertionError("expected duplicate error")
    finally:
        os.unlink(cpath)


def test_invalid_candidate_rejected():
    for bad in (
        {"chain": "bsc", "pool": "bad", "symbol": "A", "liq": 1, "vol24h": 1},
        {"chain": "bsc", "pool": POOL, "symbol": "A", "liq": 0, "vol24h": 1},
        {"chain": "bsc", "pool": POOL, "symbol": "A", "liq": 1, "vol24h": 0},
    ):
        try:
            wp.promote(tempfile.mktemp(suffix=".json"), bad)
        except ValueError:
            pass
        else:
            raise AssertionError("expected ValueError")


def test_find_requires_exactly_one_selector():
    try:
        wp.find_candidate(candidates())
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")
