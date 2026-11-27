"""第二版审查复现:完整 stdout、到账核验失败、reconcile 字段。"""
import importlib.util, json, os, sqlite3
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load(name, rel):
    s = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
ps = _load("pes2", "policy/post_exit_swap.py")
A = "0x" + "11" * 20; Q = "0x" + "22" * 20; W = "0x" + "30" * 20

def plan(**kw):
    p = {"swaps": [{"token_in": A, "token_out": Q, "amount_in": 100,
                    "min_out": 90, "path": [A, Q], "slippage_bps": 100}]}
    p.update(kw); return p

def test_long_stdout_parses_full_before_truncate(monkeypatch):
    _bals = iter([0, 100])
    body = json.dumps({"ok": True, "data": {"txHash": "0x" + "44" * 32,
                                             "detail": "x" * 2500}})
    class Proc:
        returncode = 0; stdout = body; stderr = ""
    monkeypatch.setattr(ps.subprocess, "run", lambda *a, **k: Proc())
    r = ps.execute_plan(plan(), "bsc", W, dry_run=False,
                        receipt_fn=lambda tx: {"status": "0x1"},
                        balance_fn=lambda *a: next(_bals))
    assert r["ok"] == 1 and r["unknown"] == 0
    assert len(r["results"][0]["stdout"]) <= 2000

def test_balance_before_error_is_not_success():
    calls = {"n": 0}
    def bal(*a):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("rpc balance down")
        return 100
    r = ps.execute_plan(plan(), "bsc", W, dry_run=False,
                        runner=lambda cmd: {"ok": True, "txHash": "0x" + "44" * 32},
                        receipt_fn=lambda tx: {"status": "0x1"}, balance_fn=bal)
    assert r["ok"] == 0 and r["unknown"] == 1

def test_reconcile_separates_exit_and_swap_tx():
    pe = _load("pe2", "policy/policy-executor.py")
    c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE actions(id INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT,position_id TEXT,type TEXT,level TEXT,reason TEXT,tx_hash TEXT,details TEXT)")
    c.execute("INSERT INTO actions(at,position_id,type,level,reason,tx_hash,details) VALUES('x','p','post_exit_swap','needs_reconcile','hard_stop','SWAP_TX',?)",
              (json.dumps({"exit_tx": "WITHDRAW_TX", "swap_status": "failed", "pending_swaps": []}),))
    rows = pe.reconcile_rows(c); c.close()
    assert rows[0]["exit_tx"] == "WITHDRAW_TX"
    assert rows[0]["swap_tx_hash"] == "SWAP_TX"

def test_mixed_swaps_refused_not_complete():
    p = plan()
    p["refused"] = [{"code": "missing_path", "token": "0x" + "55" * 20,
                     "amount_in": 77}]
    # first swap success, no second; refused leg must prevent overall complete
    r = ps.execute_plan(p, "bsc", W, dry_run=False,
                        runner=lambda cmd: {"ok": True, "txHash": "0x" + "44" * 32})
    assert r.get("refused") == 1
    assert r.get("complete") is False
