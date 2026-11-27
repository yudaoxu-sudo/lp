"""swap 结果必须解析业务 ok，不能只看 returncode。"""
import importlib.util, os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load():
    s = importlib.util.spec_from_file_location("pes", os.path.join(ROOT, "policy", "post_exit_swap.py"))
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
ps = _load()
A = "0x" + "11" * 20; Q = "0x" + "22" * 20; W = "0x" + "33" * 20


def _plan():
    return {"swaps": [{"token_in": A, "token_out": Q, "amount_in": 100,
                       "min_out": 90, "path": [A, Q], "slippage_bps": 100}]}


def test_runner_ok_false_is_failed():
    r = ps.execute_plan(_plan(), "bsc", W, dry_run=False,
                        runner=lambda cmd: {"ok": False, "error": "reverted"})
    assert r["ok"] == 0
    assert r["failed"] == 1
    assert r.get("unknown", 0) == 0


def test_runner_ok_true_is_success():
    r = ps.execute_plan(_plan(), "bsc", W, dry_run=False,
                        runner=lambda cmd: {"ok": True, "txHash": "0x" + "44" * 32})
    assert r["ok"] == 1 and r["failed"] == 0


def test_stdout_business_failure_not_success():
    r = ps.execute_plan(_plan(), "bsc", W, dry_run=False,
                        runner=lambda cmd: {"returncode": 0, "stdout": '{"ok":false,"error":"reverted"}', "stderr": ""})
    assert r["ok"] == 0
    assert r["failed"] == 1

def test_bare_ok_true_is_unknown_without_tx():
    r = ps.execute_plan(_plan(), "bsc", W, dry_run=False,
                        runner=lambda cmd: {"ok": True})
    assert r["ok"] == 0 and r["unknown"] == 1

def test_receipt_failure_is_not_success():
    r = ps.execute_plan(_plan(), "bsc", W, dry_run=False,
                        runner=lambda cmd: {"ok": True, "txHash": "0x" + "44" * 32},
                        receipt_fn=lambda tx: {"status": "0x0"})
    assert r["ok"] == 0 and r["failed"] == 1

def test_receipt_success_and_balance_min():
    _bals = iter([0, 100])
    r = ps.execute_plan(_plan(), "bsc", W, dry_run=False,
                        runner=lambda cmd: {"ok": True, "txHash": "0x" + "44" * 32},
                        receipt_fn=lambda tx: {"status": "0x1"},
                        balance_fn=lambda *a: next(_bals))
    assert r["ok"] == 1

def test_receipt_requires_tx_hash():
    r = ps.execute_plan(_plan(), "bsc", W, dry_run=False,
                        runner=lambda cmd: {"ok": True, "data": {"foo": "bar"}},
                        receipt_fn=lambda tx: {"status": "0x1"})
    assert r["ok"] == 0 and r["unknown"] == 1
