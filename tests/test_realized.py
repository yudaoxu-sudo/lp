"""realized PnL 报表离线测试。"""
import datetime
import os
import sqlite3
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from analyze import realized


def make_db(rows):
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE positions(
        id TEXT, pair TEXT, entry_value_usd REAL, status TEXT,
        closed_at TEXT, realized_usd REAL, realized_at TEXT)""")
    conn.executemany("INSERT INTO positions VALUES(?,?,?,?,?,?,?)", rows)
    conn.commit(); conn.close()
    return path


def iso(days_ago=1):
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days_ago)).isoformat()


def test_normal_closed():
    p = make_db([("a", "A/USDT", 10.0, "closed", iso(), 12.0, iso())])
    try:
        r = realized.rows(p, 30)
        assert len(r) == 1
        assert r[0]["pnl_usd"] == 2.0
        assert abs(r[0]["pnl_pct"] - 20.0) < 1e-9
        assert r[0]["missing"] is False
    finally:
        os.unlink(p)


def test_missing_realized():
    p = make_db([("a", "A/USDT", 10.0, "closed", iso(), None, None)])
    try:
        r = realized.rows(p, 30)
        assert r[0]["pnl_usd"] is None
        assert r[0]["missing"] is True
    finally:
        os.unlink(p)


def test_null_closed_at_kept():
    p = make_db([("a", "A/USDT", 10.0, "closed", None, 11.0, None)])
    try:
        r = realized.rows(p, 1)
        assert len(r) == 1 and r[0]["missing"] is True
    finally:
        os.unlink(p)


def test_date_filter():
    p = make_db([
        ("old", "OLD/USDT", 10.0, "closed", iso(40), 12.0, iso(40)),
        ("new", "NEW/USDT", 10.0, "closed", iso(1), 11.0, iso(1)),
    ])
    try:
        r = realized.rows(p, 7)
        assert [x["id"] for x in r] == ["new"]
    finally:
        os.unlink(p)


def test_open_ignored_and_empty():
    p = make_db([("a", "A/USDT", 10.0, "inside", None, None, None)])
    try:
        assert realized.rows(p, 30) == []
    finally:
        os.unlink(p)


def test_summary():
    rows = [
        {"entry_usd": 10.0, "realized_usd": 12.0, "pnl_usd": 2.0, "missing": False},
        {"entry_usd": 5.0, "realized_usd": None, "pnl_usd": None, "missing": True},
    ]
    s = realized.summary(rows)
    assert s["count"] == 2 and s["total_entry_usd"] == 15.0
    assert s["total_realized_usd"] == 12.0 and s["total_pnl_usd"] == 2.0
    assert s["missing"] == 1


def test_schema_error():
    fd, p = tempfile.mkstemp(suffix=".db"); os.close(fd)
    conn = sqlite3.connect(p)
    conn.execute("CREATE TABLE positions(id TEXT)")
    conn.commit(); conn.close()
    try:
        try:
            realized.rows(p, 1)
        except realized.SchemaError:
            pass
        else:
            raise AssertionError("expected SchemaError")
    finally:
        os.unlink(p)
