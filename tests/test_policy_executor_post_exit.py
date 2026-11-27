"""policy-executor 撤池后自动卖分支的集成测试（全 mock，不广播）。"""
import hashlib
import importlib.util
import json
import os
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load():
    spec = importlib.util.spec_from_file_location("pe", os.path.join(ROOT, "policy", "policy-executor.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _plan(item):
    plan = {"version": 1, "chain_id": 56, "created_at": 1, "deadline": 2, "block": 3, "items": [item]}
    h = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    plan["plan_hash"] = h
    plan["plan_hash8"] = h[:8]
    return plan


def test_post_exit_swap_branch(monkeypatch, tmp_path):
    pe = _load()
    db_path = str(tmp_path / "ledger.db")
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE positions(id TEXT, nft INTEGER, status TEXT)")
    conn.execute("CREATE TABLE policy_state(position_id TEXT, state TEXT, since TEXT)")
    conn.execute("CREATE TABLE actions(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, position_id TEXT, type TEXT, level TEXT, reason TEXT, tx_hash TEXT, details TEXT)")
    conn.execute("INSERT INTO positions VALUES('p1',7702839,'open')")
    conn.execute("INSERT INTO policy_state VALUES('p1','hard_stop','2026-01-01T00:00:00+00:00')")
    conn.commit(); conn.close()
    pe.DB = db_path
    owner = "0x" + "30" * 20
    t0, t1 = "0x" + "11" * 20, "0x" + "22" * 20
    item = {"position_id": "p1", "nft": 7702839, "name": "TEST", "state": "hard_stop",
            "wallet": "onchainos", "owner": owner, "npm": "0x" + "33" * 20,
            "token0": t0, "token1": t1, "liquidity_before": 100,
            "liquidity_remove": 100, "amount0_min": 0, "amount1_min": 0,
            "tx": {"from": owner, "to": "0x" + "33" * 20, "data": "0x", "value": "0x0"}}
    plan = _plan(item)
    monkeypatch.setattr(pe, "wallet_address", lambda kind: owner)
    monkeypatch.setattr(pe, "position", lambda nft: {"liquidity": 100})
    monkeypatch.setattr(pe, "action_blocks", lambda c, pid, st, since: False)
    monkeypatch.setattr(pe, "send", lambda kind, tx: "0x" + "44" * 32)
    monkeypatch.setattr(pe, "receipt", lambda tx: {"status": "0x1"})
    balances = iter([0, 0, 500, 0])
    monkeypatch.setattr(pe, "erc20_balance", lambda token, who: next(balances))
    monkeypatch.setattr(pe, "post_exit_cfg", lambda: {"enabled": True, "execute": False,
        "quote_token": t1, "quote_symbol": "USDT", "quote_outs": {t0: 500},
        "paths": {t0: [t0, t1]}, "chain": "bsc", "use_approval_cache": False})
    called = {}
    def fake_exec(plan_in, chain, wallet, dry_run=True, **kw):
        called.update({"plan": plan_in, "chain": chain, "wallet": wallet, "dry_run": dry_run})
        return {"executed": False, "count": 1, "ok": 1, "failed": 0, "results": []}
    monkeypatch.setattr(pe, "execute_swap_plan", fake_exec)
    monkeypatch.setattr(pe, "notify", lambda text: None)
    pe.execute(plan, plan["plan_hash8"])
    assert called["wallet"] == owner
    assert called["dry_run"] is True
    conn = sqlite3.connect(db_path)
    details = json.loads(conn.execute("SELECT details FROM actions WHERE type='policy_exit'").fetchone()[0])
    assert details["post_exit_swap"]["swaps"][0]["token_in"] == t0
    assert details["post_exit_swap"]["swaps"][0]["min_out"] > 0


def test_swap_failed_does_not_mark_success(monkeypatch, tmp_path):
    """撤池成功但卖币 failed:action 不能写 success,要保留待对账。"""
    pe = _load()
    db_path = str(tmp_path / "ledger2.db")
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE positions(id TEXT, nft INTEGER, status TEXT)")
    conn.execute("CREATE TABLE policy_state(position_id TEXT, state TEXT, since TEXT)")
    conn.execute("CREATE TABLE actions(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, position_id TEXT, type TEXT, level TEXT, reason TEXT, tx_hash TEXT, details TEXT)")
    conn.execute("INSERT INTO positions VALUES('p2',7702839,'open')")
    conn.execute("INSERT INTO policy_state VALUES('p2','hard_stop','2026-01-01T00:00:00+00:00')")
    conn.commit(); conn.close()
    pe.DB = db_path
    owner = "0x" + "30" * 20
    t0, t1 = "0x" + "11" * 20, "0x" + "22" * 20
    item = {"position_id": "p2", "nft": 7702839, "name": "TEST2", "state": "hard_stop",
            "wallet": "onchainos", "owner": owner, "npm": "0x" + "33" * 20,
            "token0": t0, "token1": t1, "liquidity_before": 100,
            "liquidity_remove": 100, "amount0_min": 0, "amount1_min": 0,
            "tx": {"from": owner, "to": "0x" + "33" * 20, "data": "0x", "value": "0x0"}}
    plan = _plan(item)
    monkeypatch.setattr(pe, "wallet_address", lambda kind: owner)
    monkeypatch.setattr(pe, "position", lambda nft: {"liquidity": 100})
    monkeypatch.setattr(pe, "action_blocks", lambda *a: False)
    monkeypatch.setattr(pe, "send", lambda kind, tx: "0x" + "44" * 32)
    monkeypatch.setattr(pe, "receipt", lambda tx: {"status": "0x1"})
    vals = iter([0, 0, 500, 0])
    monkeypatch.setattr(pe, "erc20_balance", lambda token, who: next(vals))
    monkeypatch.setattr(pe, "post_exit_cfg", lambda: {"enabled": True, "execute": True,
        "quote_token": t1, "quote_symbol": "USDT", "quote_outs": {t0: 500},
        "paths": {t0: [t0, t1]}, "chain": "bsc", "use_approval_cache": False})
    monkeypatch.setattr(pe, "execute_swap_plan", lambda *a, **k: {
        "executed": True, "count": 1, "ok": 0, "failed": 1, "unknown": 1,
        "results": [{"returncode": 0, "stdout": '{"ok":false,"error":"reverted"}'}]})
    monkeypatch.setattr(pe, "notify", lambda text: None)
    pe.execute(plan, plan["plan_hash8"])
    conn = sqlite3.connect(db_path)
    level, details = conn.execute("SELECT level, details FROM actions WHERE type='policy_exit'").fetchone()
    d = json.loads(details)
    assert level != "success"
    assert d.get("swap_status") in ("failed", "needs_reconcile", "unknown")
    assert d.get("post_exit_swap", {}).get("execution", {}).get("failed") == 1
    swap_row = conn.execute("SELECT level, details FROM actions WHERE type='post_exit_swap'").fetchone()
    assert swap_row is not None and swap_row[0] == "needs_reconcile"
    sd = json.loads(swap_row[1])
    assert sd["swap_status"] == "failed"
    assert sd["pending_swaps"]


def test_swap_exception_marks_reconcile(monkeypatch, tmp_path):
    pe = _load()
    db_path = str(tmp_path / "ledger3.db")
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE positions(id TEXT, nft INTEGER, status TEXT)")
    conn.execute("CREATE TABLE policy_state(position_id TEXT, state TEXT, since TEXT)")
    conn.execute("CREATE TABLE actions(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, position_id TEXT, type TEXT, level TEXT, reason TEXT, tx_hash TEXT, details TEXT)")
    conn.execute("INSERT INTO positions VALUES('p3',7702839,'open')")
    conn.execute("INSERT INTO policy_state VALUES('p3','hard_stop','2026-01-01T00:00:00+00:00')")
    conn.commit(); conn.close()
    pe.DB = db_path
    owner = "0x" + "30" * 20
    t0, t1 = "0x" + "11" * 20, "0x" + "22" * 20
    item = {"position_id": "p3", "nft": 7702839, "name": "TEST3", "state": "hard_stop",
            "wallet": "onchainos", "owner": owner, "npm": "0x" + "33" * 20,
            "token0": t0, "token1": t1, "liquidity_before": 100,
            "liquidity_remove": 100, "amount0_min": 0, "amount1_min": 0,
            "tx": {"from": owner, "to": "0x" + "33" * 20, "data": "0x", "value": "0x0"}}
    plan = _plan(item)
    monkeypatch.setattr(pe, "wallet_address", lambda kind: owner)
    monkeypatch.setattr(pe, "position", lambda nft: {"liquidity": 100})
    monkeypatch.setattr(pe, "action_blocks", lambda *a: False)
    monkeypatch.setattr(pe, "send", lambda kind, tx: "0x" + "44" * 32)
    monkeypatch.setattr(pe, "receipt", lambda tx: {"status": "0x1"})
    vals = iter([0, 0, 500, 0])
    monkeypatch.setattr(pe, "erc20_balance", lambda token, who: next(vals))
    monkeypatch.setattr(pe, "post_exit_cfg", lambda: {"enabled": True, "execute": True,
        "quote_token": t1, "quote_symbol": "USDT", "quote_outs": {t0: 500},
        "paths": {t0: [t0, t1]}, "chain": "bsc", "use_approval_cache": False})
    def boom(*a, **k): raise RuntimeError("rpc down")
    monkeypatch.setattr(pe, "execute_swap_plan", boom)
    monkeypatch.setattr(pe, "notify", lambda text: None)
    pe.execute(plan, plan["plan_hash8"])
    conn = sqlite3.connect(db_path)
    row = conn.execute("SELECT level, details FROM actions WHERE type='post_exit_swap'").fetchone()
    assert row is not None
    assert row[0] == "needs_reconcile"
    assert json.loads(row[1])["swap_status"] == "failed"
