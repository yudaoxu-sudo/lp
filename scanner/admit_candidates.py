#!/usr/bin/env python3
"""把 scanner 的 latest.json 转成候选准入结果（只读，不写 watchlist、不交易）。

扫描阶段只有快照指标；security/coverage/reward/exit_slippage/regime 通常为空。
缺失时不硬判 admit，也不误判 reject，统一给 observe + needs_*。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from policy.candidate_admit import CATEGORIES, assess  # noqa: E402

NEEDS = {
    "category": "缺少 category（meme/alpha/stock/major/incentive）",
    "contract": "缺少 token contract",
    "pool": "缺少完整 pool 地址",
    "security": "缺少安全数据（GoPlus/RugCheck）",
    "coverage_15m": "缺少 15m 覆盖率",
    "exit_slippage_pct": "缺少退出滑点",
    "regime": "缺少行情分类",
    "market_state": "缺少美股开休市状态",
}


def _num(value):
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if out == out and out not in (float("inf"), float("-inf")) else None


def build_candidate(item):
    """scanner item -> candidate + missing list。不伪造缺失字段。"""
    category = (item.get("category_hint") or item.get("category") or "").lower()
    contract = item.get("contract") or ""
    pool = item.get("pool_full") or item.get("pool") or item.get("address") or ""
    missing = []
    if category not in CATEGORIES:
        missing.append("category")
    if not contract:
        missing.append("contract")
    if not pool:
        missing.append("pool")
    if not isinstance(item.get("security"), dict) or not item.get("security"):
        missing.append("security")
    if _num(item.get("coverage_15m")) is None:
        missing.append("coverage_15m")
    if _num(item.get("exit_slippage_pct")) is None:
        missing.append("exit_slippage_pct")
    if (item.get("regime") or "").lower() not in ("pump", "up", "chop", "down", "slow"):
        missing.append("regime")
    market_hours = (item.get("market_hours") or ("us_equity" if category == "stock" else "24_7")).lower()
    market_open = item.get("market_open")
    if market_hours == "us_equity" and market_open is None:
        missing.append("market_state")

    candidate = {
        "chain": item.get("chain"),
        "symbol": item.get("symbol"),
        "contract": contract,
        "pool": pool,
        "category": category,
        "quote_symbol": item.get("quote_symbol"),
        "age_hours": _num(item.get("age_h") if item.get("age_h") is not None else item.get("age_hours")),
        "liquidity_usd": _num(item.get("liq") if item.get("liq") is not None else item.get("liquidity_usd")),
        "volume_24h": _num(item.get("vol24h") if item.get("vol24h") is not None else item.get("volume_24h")),
        "fee": _num(item.get("fee")),
        "fee_source": item.get("fee_source") or ("pool_fee" if _num(item.get("fee")) is not None else None),
        "coverage_15m": _num(item.get("coverage_15m")),
        "pool_verified": bool(pool),
        "exit_slippage_pct": _num(item.get("exit_slippage_pct")),
        "security": item.get("security"),
        "reward": item.get("reward"),
        "regime": (item.get("regime") or "").lower(),
        "state_confirmation": item.get("state_confirmation"),
        "strategy_hint": item.get("strategy_hint"),
        "market_hours": market_hours,
        "market_open": market_open,
    }
    return candidate, missing


def assess_item(item):
    candidate, missing = build_candidate(item)
    base = {
        "chain": item.get("chain"),
        "symbol": item.get("symbol"),
        "pool": item.get("pool_full") or item.get("pool") or item.get("address"),
        "contract": item.get("contract"),
        "score": item.get("score"),
        "turnover": item.get("turnover"),
        "source_status": item.get("status"),
    }
    if missing:
        return {
            **base,
            "decision": "observe",
            "strategy": "observe",
            "reasons": [],
            "warnings": [],
            "needs": [{"code": f"needs_{m}", "msg": NEEDS[m]} for m in missing],
            "position_cap": None,
        }
    result = assess(candidate)
    return {**base, **result, "needs": []}


def run(payload):
    top = payload.get("top") if isinstance(payload, dict) else None
    if not isinstance(top, list):
        raise ValueError("latest.json 必须包含 top 数组")
    items = [assess_item(x) for x in top if isinstance(x, dict)]
    counts = {"admit": 0, "observe": 0, "reject": 0}
    for x in items:
        counts[x["decision"]] = counts.get(x["decision"], 0) + 1
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_scanned_at": payload.get("scanned_at"),
        "counts": counts,
        "items": items,
        "note": "只读准入结果；不写 watchlist、不下单。missing 字段由后续 enrichment 补。",
    }


def atomic_write(path, data):
    path = os.path.abspath(os.path.expanduser(path))
    os.makedirs(os.path.dirname(path), mode=0o750, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".admit.", suffix=".tmp", dir=os.path.dirname(path))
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
    ap = argparse.ArgumentParser(description="scanner latest.json -> 只读准入结果")
    ap.add_argument("--input", default="/var/log/lp-scan/latest.json")
    ap.add_argument("--output", default="/var/log/lp-scan/admitted.json")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    ap.add_argument("--json", action="store_true", help="紧凑 JSON")
    args = ap.parse_args(argv)

    try:
        with open(args.input, encoding="utf-8") as f:
            payload = json.load(f)
        result = run(payload)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2

    if args.dry_run:
        print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))
    else:
        atomic_write(args.output, result)
        print(json.dumps({"ok": True, "output": args.output, "counts": result["counts"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
