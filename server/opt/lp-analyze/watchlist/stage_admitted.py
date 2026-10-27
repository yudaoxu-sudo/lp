#!/usr/bin/env python3
"""admitted.json -> watchlist staging（只读，不写 config.json、不下单）。

staging 只是候选池；真正监控/执行仍需人工或后续批准。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import string
import tempfile
from datetime import datetime, timedelta, timezone

BASE58 = set(string.ascii_letters + string.digits) - set("0OIl")
EVM_RE = re.compile(r"0x[0-9a-fA-F]{40}\Z")


def valid_address(value):
    s = str(value or "").strip()
    if EVM_RE.fullmatch(s):
        return True
    if 32 <= len(s) <= 44 and all(c in BASE58 for c in s):
        return True
    return False


def _required(item):
    return all(item.get(k) not in (None, "") for k in
               ("chain", "symbol", "pool", "contract", "category", "strategy", "fee", "regime"))


def build_entry(item, now, ttl_days):
    return {
        "chain": str(item["chain"]).lower(),
        "pair": str(item["symbol"]),
        "symbol": str(item["symbol"]),
        "mint": str(item["contract"]),
        "pool": str(item["pool"]),
        "fee": float(item["fee"]),
        "category": str(item["category"]),
        "strategy": str(item["strategy"]),
        "regime": str(item["regime"]),
        "coverage_15m": item.get("coverage_15m"),
        "exit_slippage_pct": item.get("exit_slippage_pct"),
        "reward": item.get("reward"),
        "position_cap": None,
        "status": "staged",
        "staged_at": now.isoformat(),
        "expires_at": (now + timedelta(days=ttl_days)).isoformat(),
        "source": "admitted.json",
    }


def run(payload, now=None, ttl_days=7):
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise ValueError("admitted.json 必须包含 items 数组")
    now = now or datetime.now(timezone.utc)
    staged, skipped = [], []
    seen = set()
    for item in payload["items"]:
        if not isinstance(item, dict):
            skipped.append({"reason": "not_a_dict"})
            continue
        if item.get("decision") != "admit":
            skipped.append({"symbol": item.get("symbol"), "reason": f"decision={item.get('decision')}"})
            continue
        if not _required(item):
            skipped.append({"symbol": item.get("symbol"), "reason": "missing_fields"})
            continue
        if not valid_address(item.get("pool")) or not valid_address(item.get("contract")):
            skipped.append({"symbol": item.get("symbol"), "reason": "invalid_address"})
            continue
        key = (str(item["chain"]).lower(), str(item["pool"]))
        if key in seen:
            skipped.append({"symbol": item.get("symbol"), "reason": "duplicate"})
            continue
        seen.add(key)
        staged.append(build_entry(item, now, ttl_days))
    return {
        "generated_at": now.isoformat(),
        "ttl_days": ttl_days,
        "count": len(staged),
        "skipped_count": len(skipped),
        "items": staged,
        "skipped": skipped,
        "note": "只读 staging；不写 watchlist config，不下单。position_cap 永远 null。",
    }


def atomic_write(path, data):
    path = os.path.abspath(os.path.expanduser(path))
    os.makedirs(os.path.dirname(path), mode=0o750, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".staging.", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main(argv=None):
    ap = argparse.ArgumentParser(description="admitted.json -> watchlist staging（只读）")
    ap.add_argument("--input", default="/var/log/lp-scan/admitted.json")
    ap.add_argument("--output", default="/var/lib/lp-watch/staging.json")
    ap.add_argument("--ttl-days", type=int, default=7)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        with open(args.input, encoding="utf-8") as f:
            payload = json.load(f)
        result = run(payload, ttl_days=args.ttl_days)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    if args.dry_run:
        print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))
    else:
        atomic_write(args.output, result)
        print(json.dumps({"ok": True, "output": args.output, "staged": result["count"],
                          "skipped": result["skipped_count"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
