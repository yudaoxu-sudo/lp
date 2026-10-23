#!/usr/bin/env python3
"""Execute a previously previewed LP mint (approve + mint).

Safety:
- requires --confirm <first8 of plan hash>
- --dry-run prints plan only
- supports OKX wallet (onchainos) and Binance wallet (baw contract-call)
- does not decide amounts/ranges; takes them from add-preview JSON
"""
import argparse
import hashlib
import json
import subprocess
import sys
import time
import urllib.request

RPC = "https://bsc-dataseed.ninicoin.io"
ONCHAINOS = "/root/.local/bin/onchainos"
BAW = "/usr/local/bin/baw"
APPROVE_SELECTOR = "095ea7b3"


def rpc(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(RPC, data=body, headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        out = json.loads(r.read().decode())
    if "error" in out:
        raise RuntimeError(out["error"].get("message", str(out["error"])))
    return out.get("result")


def call(to, data, frm=None):
    obj = {"to": to, "data": data}
    if frm:
        obj["from"] = frm
    return rpc("eth_call", [obj, "latest"])


def word(v):
    return format(int(v) & ((1 << 256) - 1), "064x")


def approve_data(spender, amount):
    return "0x" + APPROVE_SELECTOR + spender[2:].lower().rjust(64, "0") + word(amount)


def plan_hash(p):
    keys = ["pool", "amount0_raw", "amount1_raw", "tick_lower", "tick_upper", "wallet", "calldata"]
    h = hashlib.sha256(json.dumps({k: p.get(k) for k in keys}, sort_keys=True).encode()).hexdigest()
    return h


def balance_of(token, wallet):
    raw = call(token, "0x70a08231" + wallet[2:].lower().rjust(64, "0"))
    return int(raw, 16) if raw and raw != "0x" else 0


def allowance(token, owner, spender):
    raw = call(token, "0xdd62ed3e" + owner[2:].lower().rjust(64, "0") + spender[2:].lower().rjust(64, "0"))
    return int(raw, 16) if raw and raw != "0x" else 0


def wait_receipt(tx, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        try:
            rc = rpc("eth_getTransactionReceipt", [tx])
        except Exception:
            rc = None
        if rc:
            if rc.get("status") != "0x1":
                raise RuntimeError(f"tx reverted: {tx}")
            return rc
        time.sleep(2)
    raise RuntimeError(f"tx not mined in {timeout}s: {tx}")


def run_okx(to, data):
    p = subprocess.run([ONCHAINOS, "wallet", "contract-call", "--chain", "bsc", "--to", to, "--input-data", data],
                       capture_output=True, text=True, timeout=120)
    out = (p.stdout or "") + (p.stderr or "")
    try:
        d = json.loads(p.stdout)
        tx = (d.get("data") or {}).get("txHash")
    except Exception:
        tx = None
    if not tx:
        raise RuntimeError(out[:400])
    return tx


def run_binance(wallet, to, data):
    pre = subprocess.run([BAW, "contract-call", "preview", "--binanceChainId", "56", "--from", wallet,
                          "--to", to, "--inputData", data, "--json"], capture_output=True, text=True, timeout=120)
    try:
        d = json.loads(pre.stdout)
        req = (d.get("data") or {}).get("requestId")
    except Exception:
        req = None
    if not req:
        raise RuntimeError((pre.stdout or pre.stderr)[:400])
    ex = subprocess.run([BAW, "contract-call", "execute", "--requestId", req, "--json"],
                        capture_output=True, text=True, timeout=120)
    try:
        d = json.loads(ex.stdout)
        tx = (d.get("data") or {}).get("txHash")
    except Exception:
        tx = None
    if not tx:
        raise RuntimeError((ex.stdout or ex.stderr)[:400])
    return tx


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", required=True, help="JSON file from lp add-preview --json")
    ap.add_argument("--signer", choices=["okx", "binance"], default="okx")
    ap.add_argument("--confirm", default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    p = json.load(open(a.preview))
    if not p.get("ok"):
        print("preview not ok", file=sys.stderr)
        return 2
    h = plan_hash(p)
    wallet = p["wallet"] if p.get("wallet") else None
    # add-preview doesn't include wallet; use approvals? require explicit
    if not wallet:
        if p.get("wallet") is None:
            print("preview missing wallet; rerun add-preview with wallet", file=sys.stderr)
            return 2
    print(f"plan hash: {h[:8]}  (pass --confirm {h[:8]} to execute)")
    print(f"pool: {p['pool']}  {p['dex']}  tick {p['tick_lower']}..{p['tick_upper']}")
    print(f"amount0: {p['amount0_raw']}  amount1: {p['amount1_raw']}")
    if a.dry_run or a.confirm != h[:8]:
        for x in p["approvals"]:
            print(f"approve {x['token']} -> {x['spender']} {x['amount']}")
        print(f"mint calldata: {p['calldata'][:66]}…")
        print("dry-run / confirm mismatch: not sending")
        return 0

    # balance/allowance checks
    for x in p["approvals"]:
        bal = balance_of(x["token"], wallet)
        alw = allowance(x["token"], wallet, x["spender"])
        print(f"token {x['token']} balance={bal} allowance={alw} need={x['amount']}")
        if bal < x["amount"]:
            print("insufficient balance", file=sys.stderr)
            return 3

    sender = run_okx if a.signer == "okx" else (lambda to, data: run_binance(wallet, to, data))
    for x in p["approvals"]:
        if allowance(x["token"], wallet, x["spender"]) >= x["amount"]:
            print(f"skip approve {x['token']} (already enough)")
            continue
        data = approve_data(x["spender"], x["amount"])
        print(f"approve {x['token']}…")
        tx = sender(x["token"], data)
        print(f"  tx {tx}")
        wait_receipt(tx)

    print("mint…")
    tx = sender(p["npm"], p["calldata"])
    print(f"  tx {tx}")
    rc = wait_receipt(tx)
    print(json.dumps({"ok": True, "tx": tx, "block": int(rc["blockNumber"], 16), "plan_hash": h}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
