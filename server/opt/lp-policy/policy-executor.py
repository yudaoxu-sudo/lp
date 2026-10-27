#!/usr/bin/env python3
"""LP policy executor (Python 3.9+, stdlib only).

Reads policy_state from SQLite, builds a dry-run plan, and on explicit
--once --confirm <hash8> sends decreaseLiquidity + collect via the wallet CLI.

One execution per soft/hard episode: an action at/after policy_state.since
blocks repeats; a return to in_range starts a new since.
"""
import argparse
import hashlib
import os
import json
import math
import sqlite3
import subprocess
import sys
import time
import urllib.request
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

try:
    from post_exit_swap import build_plan as build_swap_plan, execute_plan as execute_swap_plan
    from exec.swap_router import quote as swap_quote
    from exec.quote_tokens import get as quote_token_for
    from exec.approval_cache import load as approval_load, save as approval_save
    from exec.exec_metrics import summarize as exec_summarize
    from exec.quote_tokens import get as quote_token_for
    from exec.approval_cache import load as approval_load, save as approval_save
    from exec.exec_metrics import summarize as exec_summarize
except Exception:  # direct script execution
    from policy.post_exit_swap import build_plan as build_swap_plan, execute_plan as execute_swap_plan
    from exec.swap_router import quote as swap_quote
    from exec.quote_tokens import get as quote_token_for

DB = os.environ.get("LP_LEDGER_DB", "/var/lib/lp-ledger/ledger.db")
PLAN = os.environ.get("LP_EXECUTOR_PLAN", "/var/lib/lp-policy/executor-plan.json")
POLICY = os.environ.get("LP_POLICY_FILE", "/etc/lp-policy/policy.json")
POST_EXIT_SWAP = os.environ.get("LP_POST_EXIT_SWAP", "/etc/lp-policy/post-exit-swap.json")
RPC_URL = os.environ.get("LP_RPC_URL", "https://bsc-dataseed.ninicoin.io")
Q96 = 1 << 96
MAX128 = (1 << 128) - 1
SLIP = 100  # 1%
OWNER_OF = "0x6352211e"
POSITIONS = "0x99fbab88"
DECREASE = "0x0c49ccbe"
COLLECT = "0xfc6f7865"
MULTICALL = "0xac9650d8"

BINDINGS = {
    2846725: {"name": "BTW/USDT", "npm": "0x7b8a01b39d58278b5de7e48c8449c9f4f5170613",
              "owner": "0x9d6c33117bb7b9e6b6e15ebde769912680c66a5f", "wallet": "baw"},
    7702839: {"name": "BNCB/WBNB", "npm": "0x46a15b0b27311cedf172ab29e4f4766fbe7f4364",
              "owner": "0x30b2dbc73811079d0d3e0dd1f2b2fffd1a15c866", "wallet": "onchainos"},
}


class Refused(RuntimeError):
    pass


class Uncertain(RuntimeError):
    pass


def word(v):
    return format(int(v) & ((1 << 256) - 1), "064x")


def words(data, n):
    raw = (data or "0x")[2:]
    if len(raw) < n * 64:
        raise Refused("short RPC result")
    return [int(raw[i:i + 64], 16) for i in range(0, n * 64, 64)]


def addr(v):
    return "0x" + format(v, "040x").lower()


def rpc(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(RPC_URL, data=body, headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        d = json.loads(r.read().decode())
    if d.get("error"):
        raise RuntimeError(d["error"].get("message", "rpc error"))
    return d["result"]


def erc20_balance(token, owner):
    data = "0x70a08231" + word(int(owner, 16))
    return words(eth_call(token, data), 1)[0]


def post_exit_cfg():
    try:
        with open(POST_EXIT_SWAP) as f:
            return json.load(f)
    except Exception:
        return {"enabled": False}


def eth_call(to, data, frm=None):
    tx = {"to": to, "data": data}
    if frm:
        tx["from"] = frm
    return rpc("eth_call", [tx, "latest"])


def position(nft):
    b = BINDINGS[nft]
    owner = addr(words(eth_call(b["npm"], OWNER_OF + word(nft)), 1)[0])
    p = words(eth_call(b["npm"], POSITIONS + word(nft)), 12)
    return {
        "owner": owner, "token0": addr(p[2]), "token1": addr(p[3]), "fee": p[4],
        "tick_lower": p[5] - (1 << 256) if p[5] & (1 << 255) else p[5],
        "tick_upper": p[6] - (1 << 256) if p[6] & (1 << 255) else p[6],
        "liquidity": p[7],
    }


def sqrtp_at_tick(tick):
    return math.sqrt(1.0001 ** tick) * Q96


def amounts(liquidity, tick_lower, tick_upper):
    a = sqrtp_at_tick(tick_lower)
    b = sqrtp_at_tick(tick_upper)
    # The caller only needs minOut; use the pool's current price via slot0 later.
    return a, b


def principal(liquidity, sqrtp, lower, upper):
    a, b = amounts(liquidity, lower, upper)
    if sqrtp <= a:
        return int(liquidity * Q96 * (b - a) / (a * b)), 0
    if sqrtp >= b:
        return 0, int(liquidity * (b - a) / Q96)
    return (int(liquidity * Q96 * (b - sqrtp) / (sqrtp * b)),
            int(liquidity * (sqrtp - a) / Q96))


def encode_bytes_array(calls):
    heads, tails, offset = [], [], 32 * len(calls)
    for c in calls:
        raw = c[2:]
        if len(raw) % 2:
            raise Refused("odd calldata")
        n = len(raw) // 2
        tail = word(n) + raw.ljust(((n + 31) // 32) * 64, "0")
        heads.append(word(offset))
        tails.append(tail)
        offset += len(tail) // 2
    return word(32) + word(len(calls)) + "".join(heads) + "".join(tails)


def exit_data(nft, liquidity, min0, min1, owner, deadline):
    dec = DECREASE + "".join(word(x) for x in (nft, liquidity, min0, min1, deadline))
    col = COLLECT + "".join(word(x) for x in (nft, int(owner, 16), MAX128, MAX128))
    return MULTICALL + encode_bytes_array([dec, col])


def iso(ts=None):
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() if ts is None else ts))


def db():
    c = sqlite3.connect(DB, timeout=20)
    c.row_factory = sqlite3.Row
    return c


def state_rows(c):
    out = {}
    for r in c.execute("SELECT position_id,state,since FROM policy_state"):
        out[r["position_id"]] = (r["state"], r["since"])
    return out


def action_blocks(c, pid, state, since):
    q = c.execute("SELECT 1 FROM actions WHERE position_id=? AND reason=? AND at>=? LIMIT 1",
                  (pid, state, since or "1970-01-01")).fetchone()
    return q is not None


def build_plan(c):
    states = state_rows(c)
    rows = c.execute("SELECT id,nft,status FROM positions").fetchall()
    items = []
    block = int(rpc("eth_blockNumber", []), 16)
    deadline = int(time.time()) + 600
    for r in rows:
        pid = r["id"]
        if str(r["status"]).lower() in ("closed", "exited", "burned", "inactive"):
            continue
        st, since = states.get(pid, ("in_range", None))
        if st not in ("soft_stop", "hard_stop"):
            continue
        if action_blocks(c, pid, st, since):
            continue
        nft = int(r["nft"])
        if nft not in BINDINGS:
            raise Refused(f"NFT {nft} not in allowlist")
        b = BINDINGS[nft]
        pos = position(nft)
        if pos["owner"] != b["owner"]:
            raise Refused(f"NFT {nft} owner mismatch")
        liq = pos["liquidity"]
        if liq <= 0:
            raise Refused(f"NFT {nft} liquidity=0")
        remove = liq // 2 if st == "soft_stop" else liq
        if remove <= 0:
            raise Refused("remove rounds to zero")
        pool = None
        # factory + getPool + slot0
        fac = addr(words(eth_call(b["npm"], "0xc45a0155"), 1)[0])
        pool = addr(words(eth_call(fac, "0x1698ee82" + word(int(pos["token0"], 16))
                                   + word(int(pos["token1"], 16)) + word(pos["fee"])), 1)[0])
        sqrtp = words(eth_call(pool, "0x3850c7bd"), 7)[0]
        a0, a1 = principal(remove, sqrtp, pos["tick_lower"], pos["tick_upper"])
        min0 = a0 * (10000 - SLIP) // 10000
        min1 = a1 * (10000 - SLIP) // 10000
        if min0 == 0 and min1 == 0:
            raise Refused("both minOut are zero")
        data = exit_data(nft, remove, min0, min1, b["owner"], deadline)
        items.append({
            "position_id": pid, "nft": nft, "name": b["name"], "state": st,
            "token0": pos["token0"], "token1": pos["token1"],
            "wallet": b["wallet"], "owner": b["owner"], "npm": b["npm"],
            "liquidity_before": liq, "liquidity_remove": remove,
            "amount0_min": min0, "amount1_min": min1,
            "tx": {"from": b["owner"], "to": b["npm"], "data": data, "value": "0x0"},
        })
    plan = {"version": 1, "chain_id": 56, "created_at": int(time.time()),
            "deadline": deadline, "block": block, "items": items}
    h = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    plan["plan_hash"] = h
    plan["plan_hash8"] = h[:8]
    return plan


def notify(text):
    try:
        cfg = json.load(open("/etc/lp-monitor/7702839.json"))
    except Exception:
        try:
            cfg = json.load(open("/etc/lp-monitor/2846725.json"))
        except Exception:
            return
    token = cfg.get("telegram_bot_token")
    chat = cfg.get("telegram_chat_id")
    if not token or not chat:
        return
    try:
        data = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
        urllib.request.urlopen("https://api.telegram.org/bot%s/sendMessage" % token, data=data, timeout=10).read()
    except Exception:
        pass


def run_json(argv):
    p = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    try:
        d = json.loads(p.stdout)
    except Exception:
        raise Refused((p.stdout or p.stderr or "wallet error")[:300])
    if not d.get("ok", d.get("success", False)):
        raise Refused(str(d.get("error") or d)[:300])
    return d.get("data") or {}


def wallet_address(kind):
    if kind == "baw":
        d = run_json(["baw", "wallet", "address", "--json"])
        for a in d.get("addresses") or []:
            if str(a.get("binanceChainId")) == "56":
                return a["address"].lower()
        raise Refused("baw BSC address not found")
    d = run_json(["onchainos", "wallet", "addresses", "--chain", "bsc"])
    for a in d.get("evm") or []:
        if a.get("chainName") in ("bsc", "bnb", "bnb-smart-chain") or a.get("chainIndex") == "56":
            return a["address"].lower()
    if d.get("evm"):
        return d["evm"][0]["address"].lower()
    raise Refused("onchainos BSC address not found")


def send(kind, tx):
    if kind == "baw":
        d = run_json(["baw", "contract-call", "preview", "--binanceChainId", "56",
                      "--from", tx["from"], "--to", tx["to"], "--inputData", tx["data"], "--json"])
        req = d.get("requestId")
        if not req:
            raise Refused("baw preview missing requestId")
        d = run_json(["baw", "contract-call", "execute", "--requestId", req, "--json"])
        h = d.get("txHash")
    else:
        d = run_json(["onchainos", "wallet", "contract-call", "--chain", "bsc",
                      "--to", tx["to"], "--input-data", tx["data"]])
        h = d.get("txHash")
    if not h or len(h) != 66:
        raise Uncertain("wallet did not return tx hash")
    return h.lower()


def receipt(tx):
    end = time.time() + 120
    while time.time() < end:
        try:
            r = rpc("eth_getTransactionReceipt", [tx])
        except Exception:
            r = None
        if r:
            if r.get("status") != "0x1":
                raise Refused("tx reverted")
            return r
        time.sleep(2)
    raise Uncertain("receipt timeout")


def execute(plan, confirm):
    h = hashlib.sha256(json.dumps({k: v for k, v in plan.items() if k not in ("plan_hash", "plan_hash8")},
                                   sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if confirm != h[:8] or plan.get("plan_hash") != h:
        raise Refused("confirm hash mismatch")
    c = db()
    states = state_rows(c)
    for item in plan["items"]:
        pid = item["position_id"]
        st, since = states.get(pid, ("in_range", None))
        if st != item["state"]:
            raise Refused("state changed")
        if action_blocks(c, pid, st, since):
            print(f"skip {pid}: already executed")
            continue
        if wallet_address(item["wallet"]) != item["owner"]:
            raise Refused("signing wallet mismatch")
        pos = position(item["nft"])
        if pos["liquidity"] != item["liquidity_before"]:
            raise Refused("liquidity changed")
        c.execute("INSERT INTO actions(at,position_id,type,level,reason,tx_hash,details) VALUES(?,?,?,?,?,?,?)",
                  (iso(), pid, "policy_exit", "pending", st, None,
                   json.dumps({"state": st, "phase": "reserved", "nft": item["nft"]})))
        c.commit()
        try:
            before0 = erc20_balance(item["token0"], item["owner"])
            before1 = erc20_balance(item["token1"], item["owner"])
            tx = send(item["wallet"], item["tx"])
        except Exception as e:
            notify("【LP 自动执行失败】%s %s\n%s" % (item["name"], st, str(e)[:200]))
            raise
        c.execute("UPDATE actions SET tx_hash=?, details=? WHERE id=(SELECT MAX(id) FROM actions WHERE position_id=? AND type='policy_exit')",
                  (tx, json.dumps({"state": st, "phase": "broadcast", "nft": item["nft"]}), pid))
        c.commit()
        receipt(tx)
        after0 = erc20_balance(item["token0"], item["owner"])
        after1 = erc20_balance(item["token1"], item["owner"])
        swap_info = None
        cfg = post_exit_cfg()
        if cfg.get("enabled"):
            delta0, delta1 = max(0, after0 - before0), max(0, after1 - before1)
            qcfg = quote_token_for(cfg.get("chain", "bsc")) or {}
            qtoken = cfg.get("quote_token") or qcfg.get("token")
            qsymbol = cfg.get("quote_symbol") or qcfg.get("symbol")
            qfns = {}
            for tk in (item["token0"], item["token1"]):
                qfns[tk] = (lambda amt, tk=tk: swap_quote(
                    cfg.get("chain", "bsc"), tk, qtoken, amt,
                    slippage_bps=cfg.get("slippage_bps", 100)))
            swap_info = build_swap_plan(
                item["token0"], item["token1"], delta0, delta1,
                qtoken, qsymbol,
                cfg.get("paths"), cfg.get("min_outs"),
                cfg.get("slippage_bps", 100), cfg.get("max_slippage_bps", 300),
                cfg.get("quote_outs"), qfns, cfg.get("max_tax_pct", 5.0),
            )
            if swap_info.get("swaps"):
                cache_path = cfg.get("approval_cache_file", "/var/lib/lp-policy/approvals.json")
                approvals = approval_load(cache_path) if cfg.get("use_approval_cache", True) else None
                swap_info["execution"] = execute_swap_plan(
                    swap_info, cfg.get("chain", "bsc"), item["owner"],
                    dry_run=not bool(cfg.get("execute", False)), approvals=approvals)
                if approvals is not None:
                    try:
                        approval_save(cache_path, approvals)
                    except Exception:
                        pass
                try:
                    swap_info["metrics"] = exec_summarize(swap_info, swap_info.get("execution"))
                except Exception:
                    pass
        c.execute("UPDATE actions SET level='success', details=? WHERE tx_hash=?", 
                  (json.dumps({"state": st, "phase": "confirmed", "nft": item["nft"], "post_exit_swap": swap_info}), tx))
        c.commit()
        notify("【LP 自动执行】%s %s\n撤出 liquidity %s\ntx %s%s" % (
            item["name"], st, item["liquidity_remove"], tx,
            ("\n后撤池卖币: " + json.dumps(swap_info, ensure_ascii=False)[:500]) if swap_info else ""))
        print(f"confirmed {pid} {tx}")
    c.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--confirm")
    a = ap.parse_args()
    c = db()
    plan = build_plan(c)
    c.close()
    with open(PLAN, "w") as f:
        json.dump(plan, f, indent=2)
    print(json.dumps({"plan": PLAN, "confirm": plan["plan_hash8"], "items": plan["items"]}, indent=2))
    if a.auto:
        execute(plan, plan["plan_hash8"])
    elif a.once and a.confirm:
        execute(plan, a.confirm)
    elif a.once:
        raise SystemExit("pass --confirm <hash8> with --once")


if __name__ == "__main__":
    main()
