"""统一 CLI 测试：python3 -m pytest tests/test_lp_cli.py -q"""
import importlib.util
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


lp = _load("lp_cli", "cli/lp.py")


def make_db(tmp_path):
    db = tmp_path / "ledger.db"
    c = sqlite3.connect(db)
    c.executescript("""
    CREATE TABLE positions(id TEXT PRIMARY KEY, pair TEXT, entry_value_usd REAL, status TEXT, closed_at TEXT);
    CREATE TABLE snapshots(at TEXT, position_id TEXT, status TEXT, value_usd REAL, net_pnl_pct REAL,
                           out_minutes REAL, tvl_usd REAL, our_share_pct REAL);
    CREATE TABLE actions(at TEXT, position_id TEXT);
    """)
    c.execute("INSERT INTO positions VALUES('bsc:1','AAA/USDT',100,'inside',NULL)")
    c.execute("INSERT INTO snapshots VALUES('2026-01-01T00:00:00Z','bsc:1','inside',90,-10,0,1000000,0.01)")
    c.execute("INSERT INTO snapshots VALUES('2026-01-01T01:00:00Z','bsc:1','out_below',80,-20,30,900000,0.011)")
    c.execute("INSERT INTO actions VALUES('2026-01-01T00:30:00Z','bsc:1')")
    c.execute("INSERT INTO positions VALUES('bsc:2','BBB/USDT',50,'inside',NULL)")
    c.execute("INSERT INTO snapshots VALUES('2026-01-01T01:00:00Z','bsc:2','inside',55,10,0,500000,0.01)")
    c.commit(); c.close()
    return db


def test_status_prefers_latest(tmp_path):
    rows = lp.status_rows(make_db(tmp_path))
    by = {r["id"]: r for r in rows}
    assert by["bsc:1"]["value_usd"] == 80
    assert by["bsc:1"]["net_pnl_pct"] == -20
    assert by["bsc:1"]["out_minutes"] == 30
    assert by["bsc:2"]["value_usd"] == 55


def test_fmt_status_contains_pair_and_pct(tmp_path):
    txt = lp.fmt_status(lp.status_rows(make_db(tmp_path)))
    assert "AAA/USDT" in txt and "-20.0%" in txt and "BBB/USDT" in txt


def test_report_counts_actions(tmp_path):
    rows = lp.report_rows(3650, make_db(tmp_path))
    by = {r["id"]: r for r in rows}
    assert by["bsc:1"]["actions"] == 1
    assert by["bsc:2"]["actions"] == 0


def test_cmd_open_builds_command(monkeypatch):
    calls = {}
    class R: returncode = 0
    def fake(cmd, **kw):
        calls["cmd"] = cmd; return R()
    monkeypatch.setattr(lp.subprocess, "run", fake)
    class A: intent = "/tmp/i.json"; confirm = "abcd1234"; preview_id = "pid"; approve = True
    assert lp.cmd_open(A()) == 0
    cmd = calls["cmd"]
    assert "execute" in cmd and "--intent" in cmd and "--confirm" in cmd
    assert "--preview-id" in cmd and "--approve" in cmd


def test_cmd_close_builds_preview_command(monkeypatch):
    calls = {}
    class R: returncode = 0
    def fake(cmd, **kw):
        calls["cmd"] = cmd; return R()
    monkeypatch.setattr(lp.subprocess, "run", fake)
    class A: nft = "123"; ratio = 0.5; category = "meme"
    assert lp.cmd_close(A()) == 0
    cmd = calls["cmd"]
    assert "preview" in cmd and "remove" in cmd and "123" in cmd and "0.5" in cmd


def test_cmd_exit_dry_run(monkeypatch, capsys):
    calls = {}
    monkeypatch.setattr(lp, "_cast_calldata", lambda sig, argv: "0xdeadbeef")
    class A:
        nft = "123"; liquidity = "1000"; token_in = "0x" + "11" * 20
        token_out = "0x" + "22" * 20; path = "0x" + "11" * 20 + ",0x" + "22" * 20
        tranches = "5000,3000,2000"; mins = "0,0,0"
        amount0_min = "0"; amount1_min = "0"
        helper = "0x" + "33" * 20; deadline = 123456; dry_run = True
    assert lp.cmd_exit(A()) == 0
    out = capsys.readouterr().out
    assert "cast calldata" in out and "onchainos wallet contract-call" in out


def test_cmd_range_json(monkeypatch, capsys):
    import json
    import analyze.range_advisor as ra
    from types import SimpleNamespace

    monkeypatch.setattr(ra, "advise_range", lambda *a, **k: {
        "pool": {"dex": "uniswap", "address": "0x" + "aa" * 20, "price_unit": "USDT/MEME",
                 "tvl_usd": 100000, "volume_24h_usd": 50000, "fee": 0.0025},
        "current_price": 1.0,
        "sigma_daily": 0.05,
        "recommended": {"lower": 0.8, "upper": 1.2, "tick_lower": -100, "tick_upper": 100,
                        "width_pct": 40.0, "apr": 1.2, "out_of_range_prob": 0.2,
                        "il_at_boundary": 0.05, "net_score": 0.1},
        "alternatives": [],
        "warnings": ["test"],
    })
    a = SimpleNamespace(token="0x" + "11" * 20, amount=100.0, chain="bsc", pool=None,
                        days=7.0, prob=0.75, risk="balanced", json=True)
    assert lp.cmd_range(a) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["recommended"]["tick_lower"] == -100


def test_cmd_add_preview_json(monkeypatch, capsys):
    import json
    from types import SimpleNamespace
    import analyze.add_preview as ap

    monkeypatch.setattr(ap, "preview", lambda *a, **k: {
        "dex": "uniswap", "pool": "0x" + "aa" * 20, "npm": "0x" + "bb" * 20,
        "fee": 10000, "tick_spacing": 200, "tick": 5293,
        "tick_lower": -1600, "tick_upper": 12600,
        "token0": {"symbol": "BTW", "decimals": 18},
        "token1": {"symbol": "USDT", "decimals": 18},
        "amount0_raw": 1, "amount1_raw": 2, "amount0_min_raw": 1, "amount1_min_raw": 2,
        "simulation": {"ok": False, "error": "STF", "token_id": None},
        "calldata": "0x" + "88" * 20,
    })
    a = SimpleNamespace(pool="0x" + "aa" * 20, amount=20.0, tick_lower=-1600,
                        tick_upper=12600, wallet="0x" + "99" * 20,
                        token_in="0x" + "55" * 20, slippage_bps=50,
                        rpc="http://localhost", dex=None, json=True)
    assert lp.cmd_add_preview(a) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["dex"] == "uniswap"


def test_cmd_plan_add_json(monkeypatch, capsys):
    import json
    from types import SimpleNamespace
    import analyze.range_to_add as rta

    monkeypatch.setattr(rta, "plan_add", lambda *a, **k: {
        "ok": True,
        "range": {"pool": "0x" + "aa" * 20, "tick_lower": -100, "tick_upper": 100,
                  "width_pct": 40.0, "apr": 1.2, "out_of_range_prob": 0.2,
                  "il_at_boundary": 0.05},
        "preview": {"amount0_raw": 1, "amount1_raw": 2, "npm": "0x" + "bb" * 20,
                    "simulation": {"ok": False, "error": "STF"}},
        "warnings": [],
    })
    a = SimpleNamespace(token="0x" + "11" * 20, amount=20.0, wallet="0x" + "33" * 20,
                        chain="bsc", pool=None, days=7.0, prob=0.75,
                        risk="balanced", slippage_bps=50, json=True)
    assert lp.cmd_plan_add(a) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["range"]["tick_lower"] == -100


def test_cmd_realized_json(monkeypatch, capsys):
    import json
    from types import SimpleNamespace
    import analyze.realized as r

    monkeypatch.setattr(r, "rows", lambda db, days: [{
        "id": "bsc:1", "pair": "A/USDT", "entry_usd": 10.0,
        "realized_usd": 12.0, "pnl_usd": 2.0, "pnl_pct": 20.0,
        "closed_at": "2026-10-23T00:00:00+00:00",
        "realized_at": "2026-10-23T00:00:00+00:00", "missing": False,
    }])
    a = SimpleNamespace(db=None, days=365, json=True)
    assert lp.cmd_realized(a) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["total_pnl_usd"] == 2.0
