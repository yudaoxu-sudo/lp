"""policy-watch 状态机测试：python3 -m pytest tests/ -q"""
import importlib.util
import json
import os
import sqlite3
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


pw = _load("policy_watch", "policy/policy-watch.py")
ledger = _load("ledger_mod", "ledger/ledger.py")

T = 1_800_000_000.0  # 固定“现在”
MIN = 60.0


def snap(**kw):
    base = {"ts": T, "net_pnl_pct": 0.0, "range_pos": 0.5, "price_status": "in_range", "out_pct": 0.0,
            "out_minutes": 0.0, "entry_value_usd": 100.0, "value_usd": 100.0, "tvl_usd": 1_000_000.0,
            "vol24": 2_000_000.0, "chg24": 5.0, "fees_usd": 0.0}
    base.update(kw)
    return base


def series(minutes, **kw):
    """过去 minutes 分钟、每 5 分钟一条的历史快照。"""
    return [snap(ts=T - m * MIN, **kw) for m in range(int(minutes), 0, -5)]


# ---------------- 基础状态 ----------------

@pytest.mark.parametrize("rp,ps,expected", [
    (0.5, "in_range", "in_range"),
    (0.95, "in_range", "take_profit"),   # ≥0.8 首次触发止盈
    (0.05, "in_range", "near_lower"),
    (1.2, "out_above", "out_above"),
    (-0.2, "out_below", "out_below"),
])
def test_basic_states(rp, ps, expected):
    r = pw.evaluate(snap(range_pos=rp, price_status=ps, out_pct=1.0 if ps != "in_range" else 0.0))
    assert r["state"] == expected


def test_near_upper_after_tp_done():
    r = pw.evaluate(snap(range_pos=0.95), history={"tp_done": ["range80"]})
    assert r["state"] == "near_upper" and r["level"] is None


def test_in_range_no_alert():
    r = pw.evaluate(snap())
    assert r["level"] is None and r["events"] == []


# ---------------- 止损 ----------------

def test_soft_stop_threshold():
    assert pw.evaluate(snap(net_pnl_pct=-9.99))["state"] == "in_range"
    r = pw.evaluate(snap(net_pnl_pct=-10))
    assert (r["state"], r["level"], r["reason"]) == ("soft_stop", "P1", "soft_stop")


def test_hard_stop_threshold():
    r = pw.evaluate(snap(net_pnl_pct=-18))
    assert (r["state"], r["level"]) == ("hard_stop", "P0")
    assert pw.evaluate(snap(net_pnl_pct=-17.9))["state"] == "soft_stop"


def test_out_below_buffer_30m_soft_stop():
    hist = {"snaps": series(30, price_status="out_below", out_pct=3.5, range_pos=-0.3)}
    r = pw.evaluate(snap(price_status="out_below", out_pct=3.5, range_pos=-0.3), history=hist)
    assert (r["state"], r["level"], r["reason"]) == ("soft_stop", "P0", "out_below_buffer_30m")
    # 只有 25 分钟 → 还只是 out_below
    hist = {"snaps": series(25, price_status="out_below", out_pct=3.5)}
    assert pw.evaluate(snap(price_status="out_below", out_pct=3.5, range_pos=-0.3), history=hist)["state"] == "out_below"
    # 幅度不到 3% → 不触发软止损，但出界 30 分钟仍提醒
    hist = {"snaps": series(40, price_status="out_below", out_pct=2.0)}
    r = pw.evaluate(snap(price_status="out_below", out_pct=2.0, range_pos=-0.1), history=hist)
    assert (r["state"], r["reason"]) == ("out_below", "out_of_range_30m")


# ---------------- 紧急 ----------------

def test_emergency_drop_24h():
    r = pw.evaluate(snap(chg24=-25))
    assert (r["state"], r["level"], r["reason"]) == ("emergency_exit", "P0", "emergency_drop_24h")
    assert pw.evaluate(snap(chg24=-24.9))["state"] == "in_range"


def test_emergency_tvl_drop():
    hist = {"snaps": [snap(ts=T - 3600 * 5, tvl_usd=2_000_000.0)]}
    r = pw.evaluate(snap(tvl_usd=1_000_000.0), history=hist)
    assert (r["state"], r["reason"]) == ("emergency_exit", "emergency_tvl_drop")
    hist = {"snaps": [snap(ts=T - 3600 * 5, tvl_usd=1_900_000.0)]}
    assert pw.evaluate(snap(tvl_usd=1_000_000.0), history=hist)["state"] == "in_range"


def test_emergency_beats_hard_stop():
    assert pw.evaluate(snap(chg24=-40, net_pnl_pct=-30))["state"] == "emergency_exit"


# ---------------- 止盈 ----------------

def test_tp_range80_once():
    r = pw.evaluate(snap(range_pos=0.8))
    assert (r["state"], r["reason"]) == ("take_profit", "tp_range_pos_80")
    assert "tp:range80" in r["events"] and "30–50%" in r["action"]
    assert pw.evaluate(snap(range_pos=0.79))["state"] == "in_range"


def test_tp_out_above_30m_full_exit():
    hist = {"snaps": series(30, price_status="out_above", out_pct=3.2, range_pos=1.3)}
    r = pw.evaluate(snap(price_status="out_above", out_pct=3.2, range_pos=1.3), history=hist)
    assert (r["state"], r["reason"]) == ("take_profit", "tp_out_above_30m")
    assert "全撤" in r["action"]
    hist = {"snaps": series(20, price_status="out_above", out_pct=3.2)}
    assert pw.evaluate(snap(price_status="out_above", out_pct=3.2, range_pos=1.3), history=hist)["state"] == "out_above"


def test_tp_fee_20pct():
    r = pw.evaluate(snap(fees_usd=20.0))
    assert (r["state"], r["reason"]) == ("take_profit", "tp_fee_ge_20pct") and "撤 30%" in r["action"]
    assert pw.evaluate(snap(fees_usd=19.9))["state"] == "in_range"
    assert pw.evaluate(snap(fees_usd=25.0), history={"tp_done": ["fee"]})["state"] == "in_range"


def test_stop_beats_take_profit():
    assert pw.evaluate(snap(range_pos=0.9, net_pnl_pct=-12))["state"] == "soft_stop"


# ---------------- 追涨 ----------------

def _breakout_hist(**extra):
    h = {"snaps": [snap(ts=T - 20 * MIN, price_status="out_above", out_pct=2.5, range_pos=1.2),
                   snap(ts=T - 10 * MIN, price_status="out_above", out_pct=1.8, range_pos=1.1)]}
    h.update(extra)
    return h


def test_chase_on_pullback():
    r = pw.evaluate(snap(price_status="out_above", out_pct=0.5, range_pos=1.02), history=_breakout_hist())
    assert (r["state"], r["level"], r["reason"]) == ("chase", "P2", "chase_pullback")
    assert "chase" in r["events"]
    # 回踩回区间上沿内也算
    r = pw.evaluate(snap(range_pos=0.95), history=_breakout_hist(tp_done=["range80"]))
    assert r["state"] == "chase"


def test_chase_requires_breakout():
    r = pw.evaluate(snap(price_status="out_above", out_pct=0.5, range_pos=1.02))
    assert r["state"] == "out_above"


def test_chase_max_2_per_24h():
    h = _breakout_hist(chases=[T - 20 * 3600, T - 10 * 3600])
    r = pw.evaluate(snap(price_status="out_above", out_pct=0.5, range_pos=1.02), history=h)
    assert r["state"] == "out_above" and any("chase_max_24h" in x for x in r["reasons"])
    # 一条在 24h 外 → 只算 1 次，且距上次 >6h → 允许
    h = _breakout_hist(chases=[T - 30 * 3600, T - 7 * 3600])
    assert pw.evaluate(snap(price_status="out_above", out_pct=0.5, range_pos=1.02), history=h)["state"] == "chase"


def test_chase_cooldown_6h():
    h = _breakout_hist(chases=[T - 5 * 3600])
    r = pw.evaluate(snap(price_status="out_above", out_pct=0.5, range_pos=1.02), history=h)
    assert r["state"] == "out_above" and any("chase_cooldown" in x for x in r["reasons"])


def test_chase_blocked_by_blacklist_and_low_apr():
    h = _breakout_hist(blacklist_until=T + 3600)
    r = pw.evaluate(snap(price_status="out_above", out_pct=0.5, range_pos=1.02), history=h)
    assert any("blacklisted" in x for x in r["reasons"])
    # FeeAPR = 10000*0.0025*365/1e6*100 ≈ 0.9% < 15%
    r = pw.evaluate(snap(price_status="out_above", out_pct=0.5, range_pos=1.02, vol24=10_000.0), history=_breakout_hist())
    assert any("fee_apr_low" in x for x in r["reasons"])


# ---------------- 拉黑 ----------------

def test_first_stop_records_event_no_blacklist():
    r = pw.evaluate(snap(net_pnl_pct=-11), history={"prev_state": "in_range", "stops": []})
    assert "stop" in r["events"] and "blacklist" not in r["events"]


def test_second_stop_in_24h_blacklists():
    r = pw.evaluate(snap(net_pnl_pct=-11), history={"prev_state": "in_range", "stops": [T - 3 * 3600]})
    assert "blacklist" in r["events"]
    # 上次止损在 24h 外 → 不拉黑
    r = pw.evaluate(snap(net_pnl_pct=-11), history={"prev_state": "in_range", "stops": [T - 25 * 3600]})
    assert "blacklist" not in r["events"]


def test_staying_in_stop_does_not_recount():
    r = pw.evaluate(snap(net_pnl_pct=-11), history={"prev_state": "soft_stop", "stops": [T - 60]})
    assert r["events"] == []


# ---------------- ledger 区间归一 ----------------

def test_range_metrics_normal_and_inverted():
    assert ledger.range_metrics(50, 0, 100)[:2] == (0.5, "in_range")
    pos, ps, op = ledger.range_metrics(110, 0, 100)
    assert ps == "out_above" and op == pytest.approx((1.0001 ** 10 - 1) * 100)
    # USDT 为 token0：tick 上升 = 币价下跌
    assert ledger.range_metrics(110, 0, 100, inverted=True)[1] == "out_below"
    assert ledger.range_metrics(-10, 0, 100, inverted=True)[1] == "out_above"
    assert ledger.range_metrics(80, 0, 100, inverted=True)[0] == pytest.approx(0.2)
    assert pw.range_metrics(110, 0, 100, True) == ledger.range_metrics(110, 0, 100, True)


def test_ledger_migrates_old_db(tmp_path, monkeypatch):
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.executescript(ledger.SCHEMA)  # 旧表结构，无新列
    c.close()
    monkeypatch.setattr(ledger, "DB", str(db))
    c = ledger.conn()
    cols = {r[1] for r in c.execute("PRAGMA table_info(snapshots)")}
    assert {"range_pos", "price_status", "out_pct", "fees_usd", "vol24", "chg24"} <= cols
    assert "price_inverted" in {r[1] for r in c.execute("PRAGMA table_info(positions)")}


# ---------------- main() 集成：SQLite 落 actions，dry-run 不发 Telegram ----------------

def _seed(db, net, status="in_range", rp=0.5):
    c = sqlite3.connect(db)
    c.executescript(ledger.SCHEMA)
    ledger.migrate(c)
    ledger.upsert(c, {"id": "bsc:1", "chain": "bsc", "dex": "uniswap-v3", "nft": "1", "pair": "BTW/USDT", "category": "meme",
                      "entry_price": 1.0, "entry_value_usd": 100.0, "tick_lower": 0, "tick_upper": 100, "status": "inside"})
    ledger.snapshot(c, {"at": "2027-01-15T08:00:00+00:00", "position_id": "bsc:1", "status": "inside", "tick": 50,
                        "value_usd": 100 + net, "net_pnl_pct": net, "out_minutes": 0, "tvl_usd": 1e6, "our_share_pct": 0.01,
                        "range_pos": rp, "price_status": status, "out_pct": 0.0, "vol24": 2e6, "chg24": 1.0})
    c.commit(); c.close()


def test_main_writes_actions_and_state(tmp_path, monkeypatch, capsys):
    db = str(tmp_path / "l.db")
    _seed(db, -12)
    monkeypatch.setattr(pw, "DB", db)
    monkeypatch.setattr(pw, "STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(pw, "POLICY", str(tmp_path / "none.json"))
    sent = []
    monkeypatch.setattr(pw, "tg", lambda *a: sent.append(a) or 1)  # mock Telegram HTTP
    pw.main([])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["states"] == {"bsc:1": "soft_stop"}
    assert out["alerts"][0]["reason"] == "soft_stop"
    c = sqlite3.connect(db)
    assert c.execute("SELECT type, level, reason FROM actions").fetchall() == [("alert", "P1", "soft_stop")]
    assert c.execute("SELECT state FROM policy_state").fetchone()[0] == "soft_stop"
    assert c.execute("SELECT kind FROM policy_events").fetchall() == [("stop",)]
    # 无 Telegram 配置时不发送也不崩溃
    assert sent == []
    # 再跑一次：状态未变 + 冷却内 → 不重复告警
    pw.main([])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["alerts"] == []


def test_main_dry_run_no_writes(tmp_path, monkeypatch, capsys):
    db = str(tmp_path / "l.db")
    _seed(db, -20)
    monkeypatch.setattr(pw, "DB", db)
    monkeypatch.setattr(pw, "STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(pw, "POLICY", str(tmp_path / "none.json"))
    monkeypatch.setattr(pw, "tg", lambda *a: pytest.fail("dry-run 不应发 Telegram"))
    pw.main(["--dry-run"])
    cap = capsys.readouterr()
    assert json.loads(cap.out.strip().splitlines()[-1])["states"] == {"bsc:1": "hard_stop"}
    assert "【LP 风控】P0 · BTW/USDT" in cap.err and "仅告警，未执行" in cap.err
    c = sqlite3.connect(db)
    assert c.execute("SELECT COUNT(*) FROM actions").fetchone()[0] == 0
    assert not os.path.exists(tmp_path / "state.json")
