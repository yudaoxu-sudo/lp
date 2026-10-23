#!/usr/bin/env python3
"""执行 approved Intent Queue 提案；只调用 lp CLI，不直接签名。"""
import argparse
import datetime
import json
import os
import re
import sqlite3
import subprocess
import sys

DB_DEFAULT = "/var/lib/lp-ledger/ledger.db"
LP_DEFAULT = "/usr/local/bin/lp"
ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")
HASH8 = re.compile(r"^[0-9a-f]{8}$")
TX = re.compile(r"0x[0-9a-fA-F]{64}")
ALLOWED_PREVIEW_DIRS = ("/var/lib/lp-bot/", "/tmp/")


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def connect(path):
    c = sqlite3.connect(path, timeout=20)
    c.row_factory = sqlite3.Row
    return c


def parse_params(raw):
    try:
        d = json.loads(raw)
    except Exception:
        raise ValueError("params 不是 JSON")
    if not isinstance(d, dict):
        raise ValueError("params 必须是对象")
    return d


def valid_preview(path):
    if not isinstance(path, str) or not path.endswith(".json"):
        raise ValueError("preview_path 必须是 .json")
    real = os.path.realpath(path)
    if not any(real.startswith(os.path.realpath(p)) for p in ALLOWED_PREVIEW_DIRS):
        raise ValueError("preview_path 不在允许目录")
    if not os.path.isfile(real):
        raise ValueError("preview_path 不存在")
    return real


def build_command(kind, p, lp):
    if kind == "add":
        signer = p.get("signer")
        if signer not in ("okx", "binance"):
            raise ValueError("signer 不合法")
        h = p.get("plan_hash")
        if not isinstance(h, str) or not HASH8.match(h):
            raise ValueError("plan_hash 不合法")
        preview = valid_preview(p.get("preview_path"))
        return [lp, "add", "--preview", preview, "--signer", signer, "--confirm", h]
    if kind == "exit":
        nft = str(p.get("nft", ""))
        liq = str(p.get("liquidity", ""))
        if not nft.isdigit() or not liq.isdigit():
            raise ValueError("nft/liquidity 必须是数字")
        token_in, token_out = p.get("token_in"), p.get("token_out")
        if not ADDR.match(str(token_in)) or not ADDR.match(str(token_out)):
            raise ValueError("token 地址不合法")
        path = str(p.get("path", ""))
        if not path or any(not ADDR.match(x.strip()) for x in path.split(",")):
            raise ValueError("path 不合法")
        return [lp, "exit", "--nft", nft, "--liquidity", liq,
                "--token-in", token_in, "--token-out", token_out,
                "--path", path, "--confirm", nft]
    raise ValueError("kind 只允许 add/exit")


def run(args, timeout=300):
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    text = ((p.stdout or "") + (p.stderr or ""))[-2000:]
    m = TX.search((p.stdout or "") + (p.stderr or ""))
    return p.returncode, text, (m.group(0).lower() if m else None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB_DEFAULT)
    ap.add_argument("--lp", default=LP_DEFAULT)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args()

    c = connect(a.db)
    rows = c.execute(
        "SELECT * FROM intents WHERE status='approved' AND executed_at IS NULL "
        "AND julianday(expires_at) > julianday('now') ORDER BY id LIMIT 10"
    ).fetchall()
    summary = {"ok": True, "executed": [], "failed": [], "skipped": []}
    for r in rows:
        try:
            p = parse_params(r["params"])
            cmd = build_command(r["kind"], p, a.lp)
        except Exception as e:
            if a.dry_run:
                summary["failed"].append({"id": r["id"], "error": str(e)})
                continue
            c.execute("UPDATE intents SET status='failed', executed_at=?, result=? WHERE id=? AND status='approved'",
                      (now(), "invalid: " + str(e)[:1800], r["id"]))
            c.commit()
            summary["failed"].append({"id": r["id"], "error": str(e)})
            continue

        if a.dry_run:
            summary["executed"].append({"id": r["id"], "kind": r["kind"], "command": cmd})
            continue

        cur = c.execute("UPDATE intents SET status='executing' WHERE id=? AND status='approved'", (r["id"],))
        c.commit()
        if cur.rowcount != 1:
            summary["skipped"].append({"id": r["id"], "reason": "race"})
            continue
        try:
            code, text, tx = run(cmd)
            if code == 0:
                c.execute("UPDATE intents SET status='executed', executed_at=?, tx_hash=?, result=? WHERE id=?",
                          (now(), tx, text, r["id"]))
                c.commit()
                summary["executed"].append({"id": r["id"], "kind": r["kind"], "tx": tx})
            else:
                c.execute("UPDATE intents SET status='failed', executed_at=?, tx_hash=?, result=? WHERE id=?",
                          (now(), tx, text, r["id"]))
                c.commit()
                summary["failed"].append({"id": r["id"], "error": text[-200:]})
        except Exception as e:
            c.execute("UPDATE intents SET status='failed', executed_at=?, result=? WHERE id=?",
                      (now(), "exception: " + str(e)[:1800], r["id"]))
            c.commit()
            summary["failed"].append({"id": r["id"], "error": str(e)[:200]})
    c.close()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
