"""State API 离线测试（不启端口）。"""
import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from api import state_api as sa


def make_db():
    fd, path = tempfile.mkstemp(suffix=".db"); os.close(fd)
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE positions(id TEXT PRIMARY KEY, pair TEXT, status TEXT,
      tick_lower INTEGER, tick_upper INTEGER, entry_value_usd REAL,
      closed_at TEXT, realized_usd REAL, realized_at TEXT);
    CREATE TABLE snapshots(at TEXT, position_id TEXT, value_usd REAL,
      net_pnl_pct REAL, tick INTEGER, tvl_usd REAL, our_share_pct REAL);
    CREATE TABLE actions(at TEXT, position_id TEXT, level TEXT, reason TEXT, type TEXT);
    """)
    c.execute("INSERT INTO positions VALUES('bsc:1','A/USDT','inside',-10,10,10,NULL,NULL,NULL)")
    c.execute("INSERT INTO positions VALUES('bsc:2','B/USDT','closed',-10,10,20,'2026-10-20T00:00:00+00:00',22,'2026-10-20T00:00:00+00:00')")
    c.execute("INSERT INTO snapshots VALUES('2026-10-23T00:00:00+00:00','bsc:1',9,-10,-1,1000,0.9)")
    c.execute("INSERT INTO snapshots VALUES('2026-10-23T01:00:00+00:00','bsc:1',11,10,2,1100,1.0)")
    c.execute("INSERT INTO snapshots VALUES('2026-10-20T00:00:00+00:00','bsc:2',22,10,0,2000,1.1)")
    c.execute("INSERT INTO actions VALUES(?,'bsc:1','P1','soft_stop','alert')", ((datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat(),))
    c.commit(); c.close()
    return path


def test_authorized():
    assert sa.authorized("127.0.0.1") is True
    assert sa.authorized("10.0.0.1") is False
    assert sa.authorized("10.0.0.1", "Bearer abc", "abc") is True
    assert sa.authorized("10.0.0.1", "Bearer xyz", "abc") is False
    assert sa.authorized("10.0.0.1", "Basic abc", "abc") is False


def test_positions_excludes_closed_and_picks_latest():
    db = make_db()
    try:
        rows = sa.positions(db)
        assert [r["id"] for r in rows] == ["bsc:1"]
        assert rows[0]["value_usd"] == 11.0
        assert rows[0]["net_pnl_pct"] == 10.0
        assert rows[0]["tick"] == 2
        assert rows[0]["tick_lower"] == -10
        assert rows[0]["tvl_usd"] == 1100.0
    finally:
        os.unlink(db)


def test_alerts_window():
    db = make_db()
    try:
        rows = sa.alerts(db, hours=24)
        assert len(rows) == 1 and rows[0]["reason"] == "soft_stop"
    finally:
        os.unlink(db)


def test_candidates_file_and_missing():
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump({"scanned_at": "x", "qualified": 1, "top": [{"symbol": "A"}]}, f)
    try:
        out = sa.candidates(path)
        assert out["qualified"] == 1 and out["top"][0]["symbol"] == "A"
    finally:
        os.unlink(path)
    try:
        sa.candidates(path)
    except sa.APIError as e:
        assert e.status == 404
    else:
        raise AssertionError("expected 404")


def test_dispatch_health_positions_and_404():
    db = make_db()
    try:
        s, p = sa.dispatch("GET", "/health", "127.0.0.1", db_path=db)
        assert s == 200 and p["ok"] is True
        s, p = sa.dispatch("GET", "/positions", "127.0.0.1", db_path=db)
        assert s == 200 and len(p["positions"]) == 1
        s, p = sa.dispatch("GET", "/nope", "127.0.0.1", db_path=db)
        assert s == 404 and p["ok"] is False
        s, p = sa.dispatch("POST", "/positions", "127.0.0.1", db_path=db)
        assert s == 405
    finally:
        os.unlink(db)


def test_dispatch_token_required_for_remote():
    db = make_db()
    try:
        s, _ = sa.dispatch("GET", "/health", "10.0.0.1", db_path=db)
        assert s == 403
        s, _ = sa.dispatch("GET", "/health", "10.0.0.1", "Bearer abc", db_path=db, token="abc")
        assert s == 200
        s, _ = sa.dispatch("GET", "/health", "10.0.0.1", "Bearer bad", db_path=db, token="abc")
        assert s == 401
    finally:
        os.unlink(db)


def test_encode_json_keeps_chinese():
    raw = sa.encode_json({"name": "币安币"})
    assert "币安币".encode("utf-8") in raw
    assert b"\\u5e01" not in raw
