"""add_exec 纯函数/离线测试。"""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "exec"))

import add_exec


def test_approve_data_shape():
    data = add_exec.approve_data("0x" + "ab" * 20, 123)
    assert data.startswith("0x095ea7b3")
    assert len(data) == 2 + 8 + 64 * 2


def test_plan_hash_stable():
    p = {"pool": "0x" + "aa" * 20, "amount0_raw": 1, "amount1_raw": 2,
         "tick_lower": -10, "tick_upper": 10, "wallet": "0x" + "99" * 20,
         "calldata": "0xdead"}
    assert add_exec.plan_hash(p) == add_exec.plan_hash(dict(p))


def test_dry_run_does_not_send():
    preview = {
        "ok": True, "wallet": "0x" + "99" * 20, "pool": "0x" + "aa" * 20,
        "dex": "pancake", "tick_lower": -10, "tick_upper": 10,
        "amount0_raw": 1, "amount1_raw": 2,
        "approvals": [], "calldata": "0x88316456" + "00" * 352,
        "npm": "0x" + "bb" * 20,
    }
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(preview, f)
        path = f.name
    try:
        r = subprocess.run([sys.executable, os.path.join(ROOT, "exec", "add_exec.py"),
                            "--preview", path, "--dry-run"], capture_output=True, text=True)
        assert r.returncode == 0
        assert "not sending" in r.stdout
    finally:
        os.unlink(path)


def test_run_binance_uses_inputData(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if "preview" in cmd:
            return subprocess.CompletedProcess(cmd, 0, '{"data":{"requestId":"r1"}}', "")
        return subprocess.CompletedProcess(cmd, 0, '{"data":{"txHash":"0x' + "ab" * 32 + '"}}', "")

    monkeypatch.setattr(add_exec.subprocess, "run", fake_run)
    tx = add_exec.run_binance("0x" + "99" * 20, "0x" + "aa" * 20, "0x1234")
    assert tx == "0x" + "ab" * 32
    assert "--inputData" in calls[0] and "--input-data" not in calls[0]
    assert calls[1][:3] == [add_exec.BAW, "contract-call", "execute"]
