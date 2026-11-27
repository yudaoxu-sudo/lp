#!/usr/bin/env python3
"""扫描候选 enrichment：安全、15m 覆盖率、1h point-in-time 行情。

只读：输出 enriched.json，不写 watchlist、不下单。
网络失败时字段留空，由准入层 observe/fail-closed。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from enrich.category import classify_category  # noqa: E402
from enrich.coverage import coverage, fetch_ohlcv  # noqa: E402
from enrich.state import confirm  # noqa: E402
from enrich.rewards import normalize_reward  # noqa: E402
from enrich.security import enrich_security  # noqa: E402
from enrich.slippage import estimate_exit_slippage  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "admit_candidates", os.path.join(ROOT, "scanner", "admit_candidates.py"))
_admit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_admit)

_spec2 = importlib.util.spec_from_file_location(
    "stage_admitted", os.path.join(ROOT, "watchlist", "stage_admitted.py"))
_stage = importlib.util.module_from_spec(_spec2)
_spec2.loader.exec_module(_stage)


def enrich_item(item, get_json=None, now=None, security_fn=None, coverage_fn=None, bars_fn=None):
    """对单个 scanner item 补 security/coverage/regime。返回 (copy, errors)。"""
    if not isinstance(item, dict):
        return None, ["not_a_dict"]
    out = dict(item)
    errors = []
    chain = out.get("chain")
    pool = out.get("pool_full") or out.get("address")
    contract = out.get("contract")

    try:
        sec_fn = security_fn or (lambda: enrich_security(chain, contract, http_get_json=get_json,
                                                         pair_addresses=(pool,)))
        out["security"] = sec_fn()
        if not out["security"]:
            errors.append("security_unavailable")
    except Exception as exc:
        errors.append(f"security:{exc}")

    try:
        cat = classify_category(out)
        out["category"] = cat["category"]
        out["category_hint"] = cat["category"]
        out["category_detail"] = cat
        if cat["category"] == "stock":
            out.setdefault("market_hours", "us_equity")
    except Exception as exc:
        errors.append(f"category:{exc}")

    try:
        cov_fn = coverage_fn or (lambda: coverage(pool, chain, aggregate=15, days=14,
                                                  now=now, http_get_json=get_json,
                                                  market_hours=out.get("market_hours") or "24_7"))
        cov = cov_fn()
        if cov:
            out["coverage_15m"] = cov.get("coverage")
            out["coverage_15m_detail"] = cov
        else:
            errors.append("coverage_unavailable")
    except Exception as exc:
        errors.append(f"coverage:{exc}")

    try:
        bars_fn = bars_fn or (lambda: fetch_ohlcv(pool, chain, aggregate=60, days=30,
                                                  now=now, http_get_json=get_json))
        bars = bars_fn()
        st = confirm(bars) if bars else {
            "state": "unknown", "confirmation": "unknown", "strategy_hint": "observe",
            "regime": {"regime": "unknown", "confidence": 0.0, "point_in_time": True, "features": {}},
            "reasons": ["no_bars"], "can_route": False,
        }
        out["regime"] = st.get("state")
        out["regime_detail"] = st.get("regime")
        out["state_confirmation"] = st.get("confirmation")
        out["state_detail"] = st
        out["strategy_hint"] = st.get("strategy_hint")
        if not bars:
            errors.append("regime_unavailable")
    except Exception as exc:
        errors.append(f"regime:{exc}")

    try:
        slip = estimate_exit_slippage(out.get("liq") if out.get("liq") is not None else out.get("liquidity_usd"))
        if slip:
            out["exit_slippage_pct"] = slip["exit_slippage_pct"]
            out["exit_slippage_detail"] = slip
        else:
            errors.append("slippage_unavailable")
    except Exception as exc:
        errors.append(f"slippage:{exc}")

    try:
        out["reward"] = normalize_reward(out.get("reward"))
    except Exception as exc:
        errors.append(f"reward:{exc}")

    out["enriched_at"] = datetime.now(timezone.utc).isoformat()
    out["enrich_errors"] = errors
    return out, errors


def run(payload, limit=5, get_json=None, now=None, sleep_s=1.0, **fns):
    top = payload.get("top") if isinstance(payload, dict) else None
    if not isinstance(top, list):
        raise ValueError("latest.json 必须包含 top 数组")
    items, errors = [], []
    for i, item in enumerate(top[:max(0, int(limit))]):
        enriched, errs = enrich_item(item, get_json=get_json, now=now, **fns)
        if enriched is not None:
            items.append(enriched)
        if errs:
            errors.append({"index": i, "errors": errs})
        if sleep_s and i < len(top[:limit]) - 1:
            time.sleep(sleep_s)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_scanned_at": payload.get("scanned_at"),
        "items": items,
        "errors": errors,
        "note": "只读 enrichment；不写 watchlist、不下单。",
    }


def atomic_write(path, data):
    path = os.path.abspath(os.path.expanduser(path))
    os.makedirs(os.path.dirname(path), mode=0o750, exist_ok=True)
    tmp = path + f".tmp.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main(argv=None):
    ap = argparse.ArgumentParser(description="scanner latest.json -> enriched.json（只读）")
    ap.add_argument("--input", default="/var/log/lp-scan/latest.json")
    ap.add_argument("--output", default="/var/log/lp-scan/enriched.json")
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--admit", action="store_true", help="同时跑只读准入")
    ap.add_argument("--admit-output", default="/var/log/lp-scan/admitted.json")
    ap.add_argument("--stage", action="store_true", help="admit 后写只读 staging")
    ap.add_argument("--stage-output", default="/var/lib/lp-watch/staging.json")
    args = ap.parse_args(argv)
    try:
        with open(args.input, encoding="utf-8") as f:
            payload = json.load(f)
        result = run(payload, limit=args.limit)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    admitted = None
    staged = None
    if args.admit:
        admitted = _admit.run({"scanned_at": result.get("source_scanned_at"), "top": result["items"]})
    if args.stage and admitted is not None:
        staged = _stage.run(admitted)

    if args.dry_run:
        print(json.dumps(result, ensure_ascii=False, indent=None if args.json else 2))
        if admitted is not None:
            print(json.dumps(admitted, ensure_ascii=False, indent=None if args.json else 2))
        if staged is not None:
            print(json.dumps(staged, ensure_ascii=False, indent=None if args.json else 2))
    else:
        atomic_write(args.output, result)
        out = {"ok": True, "output": args.output, "items": len(result["items"]),
               "errors": len(result["errors"])}
        if admitted is not None:
            atomic_write(args.admit_output, admitted)
            out["admitted_output"] = args.admit_output
            out["admit_counts"] = admitted["counts"]
        if staged is not None:
            atomic_write(args.stage_output, staged)
            out["staging_output"] = args.stage_output
            out["staged"] = staged["count"]
        print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
