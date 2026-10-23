"""intent_executor 离线测试。"""
import importlib.util
import json
import os
import sqlite3
import subprocess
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
        cmd = iexec.build_command("add", {"preview_path": pf, "signer": "okx", "plan_hash": "abcd1234"}, "/usr/local/bin/lp")
        assert cmd[:4] == ["/usr/local/bin/lp", "add", "--preview", os.path.realpath(pf)]
        assert "--confirm" in cmd and "abcd1234" in cmd
    finally:
        os.unlink(pf)


def test_build_exit():
    cmd = iexec.build_command("exit", {"nft": "1", "liquidity": "100",
        "token_in": "0x" + "11" * 20, "token_out": "0x" + "22" * 20,
        "path": "0x" + "11" * 20 + ",0x" + "22" * 20}, "/usr/local/bin/lp")
    assert cmd[1] == "exit" and "--confirm" in cmd and "1" in cmd


def test_dry_run_no_db_change(monkeypatch, capsys):
    db = make_db("exit", {"nft": "1", "liquidity": "1",
        "token_in": "0x" + "11" * 20, "token_out": "0x" + "22" * 20,
        "path": "0x" + "11" * 20 + ",0x" + "22" * 20})
    try:
        monkeypatch.setattr(sys, "argv", ["x", "--db", db, "--dry-run"])
        assert iexec.main() == 0
        out = json.loads(capsys.readouterr().out)
        assert out["executed"][0]["kind"] == "exit"
        c = sqlite3.connect(db)
        assert c.execute("SELECT status FROM intents").fetchone()[0] == "approved"
        c.close()
    finally:
        os.unlink(db)


def test_add_executes_and_records_tx(monkeypatch, capsys):
    pf = preview_file()
    db = make_db("add", {"preview_path": pf, "signer": "okx", "plan_hash": "abcd1234"})
    try:
        monkeypatch.setattr(sys, "argv", ["x", "--db", db, "--once"])
        monkeypatch.setattr(iexec.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
            a[0], 0, "tx 0x" + "ab" * 32 + "\n", ""))
        assert iexec.main() == 0
        c = sqlite3.connect(db)
        status, tx = c.execute("SELECT status, tx_hash FROM intents").fetchone()
        assert status == "executed" and tx == "0x" + "ab" * 32
        c.close()
    finally:
        os.unlink(db); os.unlink(pf)


def test_invalid_hash_marks_failed(monkeypatch):
    db = make_db("add", {"preview_path": "/tmp/x.json", "signer": "okx", "plan_hash": "ZZZ"})
    try:
        monkeypatch.setattr(sys, "argv", ["x", "--db", db, "--once"])
        assert iexec.main() == 0
        c = sqlite3.connect(db)
        assert c.execute("SELECT status FROM intents").fetchone()[0] == "failed"
        c.close()
    finally:
        os.unlink(db)
