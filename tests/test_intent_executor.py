"""GPT 版 intent_executor 离线测试。"""
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("iexec", os.path.join(ROOT, "exec", "intent_executor.py"))
iexec = importlib.util.module_from_spec(spec)
spec.loader.exec_module(iexec)


def make_db(kind="add", params=None, status="approved"):
    fd, p = tempfile.mkstemp(suffix=".db"); os.close(fd)
    c = sqlite3.connect(p)
    c.execute("""CREATE TABLE intents(
      id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, kind TEXT, params TEXT,
      reason TEXT, status TEXT, expires_at TEXT, confirm_hash TEXT,
      decided_at TEXT, executed_at TEXT, tx_hash TEXT, result TEXT)""")
    c.execute("INSERT INTO intents(at,kind,params,reason,status,expires_at,confirm_hash) VALUES(?,?,?,?,?,?,?)",
              ("2026-10-23T00:00:00+00:00", kind, json.dumps(params or {}), "", status,
               "2099-01-01T00:00:00+00:00", "abcd1234"))
    c.commit(); c.close()
    return p


def preview_file():
    fd, p = tempfile.mkstemp(suffix=".json", dir="/tmp")
    os.close(fd)
    return p


def test_build_add():
    pf = preview_file()
    try:
        cmd = iexec.build_command("add", {"preview_path": pf, "signer": "okx", "plan_hash": "abcd1234"})
        assert cmd[1:4] == ["add", "--preview", os.path.realpath(pf)]
        assert "--confirm" in cmd and "abcd1234" in cmd
    finally:
        os.unlink(pf)


def test_build_exit():
    cmd = iexec.build_command("exit", {
        "nft": "1", "liquidity": "100",
        "token_in": "0x" + "11" * 20, "token_out": "0x" + "22" * 20,
        "path": "0x" + "11" * 20 + ",0x" + "22" * 20,
        "tranches": "5000,3000,2000", "mins": "100,200,300"})
    assert cmd[1] == "exit" and "--confirm" in cmd and "1" in cmd


def test_reject_unknown_key():
    try:
        iexec.build_command("add", {"preview_path": "/tmp/x.json", "signer": "okx",
                                    "plan_hash": "abcd1234", "extra": 1})
    except iexec.IntentError as e:
        assert "白名单" in str(e)
    else:
        raise AssertionError("expected IntentError")


def test_dry_run_does_not_write(monkeypatch, capsys):
    db = make_db("exit", {"nft": "1", "liquidity": "1",
        "token_in": "0x" + "11" * 20, "token_out": "0x" + "22" * 20,
        "path": "0x" + "11" * 20 + ",0x" + "22" * 20,
        "tranches": "5000,3000,2000", "mins": "100,200,300"})
    try:
        summary = iexec.execute_intents(db_path=db, dry_run=True)
        assert summary["skipped"][0]["reason"] == "dry-run"
        assert "command" in summary["skipped"][0]
        c = sqlite3.connect(db)
        assert c.execute("SELECT status FROM intents").fetchone()[0] == "approved"
        c.close()
    finally:
        os.unlink(db)


def test_execute_success(monkeypatch):
    pf = preview_file()
    db = make_db("add", {"preview_path": pf, "signer": "okx", "plan_hash": "abcd1234"})
    try:
        monkeypatch.setattr(iexec, "_run_command", lambda cmd: {
            "success": True, "stdout": "tx 0x" + "ab" * 32, "stderr": "",
            "error": None, "returncode": 0, "interrupted": False})
        summary = iexec.execute_intents(db_path=db, dry_run=False)
        assert summary["ok"] is True
        c = sqlite3.connect(db)
        status, tx = c.execute("SELECT status, tx_hash FROM intents").fetchone()
        assert status == "executed" and tx == "0x" + "ab" * 32
        c.close()
    finally:
        os.unlink(db); os.unlink(pf)


def test_invalid_marks_failed(monkeypatch):
    db = make_db("add", {"preview_path": "/tmp/x.json", "signer": "okx", "plan_hash": "ZZZ"})
    try:
        summary = iexec.execute_intents(db_path=db, dry_run=False)
        assert summary["ok"] is False
        c = sqlite3.connect(db)
        assert c.execute("SELECT status FROM intents").fetchone()[0] == "failed"
        c.close()
    finally:
        os.unlink(db)


def _exit_params(**extra):
    p = {"nft": "1", "liquidity": "100",
         "token_in": "0x" + "11" * 20, "token_out": "0x" + "22" * 20,
         "path": "0x" + "11" * 20 + ",0x" + "22" * 20}
    p.update(extra)
    return p


def test_old_exit_without_mins_is_rejected():
    try:
        iexec.build_command("exit", _exit_params())
    except iexec.IntentError as e:
        assert "mins" in str(e) or "缺少字段" in str(e)
    else:
        raise AssertionError("old exit without mins must be rejected")


def test_exit_zero_mins_is_rejected():
    try:
        iexec.build_command("exit", _exit_params(tranches="5000,3000,2000", mins="0,100,100"))
    except iexec.IntentError as e:
        assert "mins" in str(e) or "大于零" in str(e)
    else:
        raise AssertionError("zero min tranche must be rejected")


def test_exit_with_mins_and_tranches_builds():
    cmd = iexec.build_command("exit", _exit_params(tranches="5000,3000,2000", mins="100,200,300"))
    assert "--mins" in cmd and "100,200,300" in cmd
    assert "--tranches" in cmd and "5000,3000,2000" in cmd


def test_execute_rejects_old_exit_before_run(monkeypatch):
    db = make_db("exit", _exit_params())
    called = []
    monkeypatch.setattr(iexec, "_run_command", lambda cmd: called.append(cmd))
    try:
        summary = iexec.execute_intents(db_path=db, dry_run=False)
        assert not called
        assert summary["failed"]
        assert "mins" in summary["failed"][0]["error"] or "缺少字段" in summary["failed"][0]["error"]
    finally:
        os.unlink(db)
