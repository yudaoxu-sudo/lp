#!/usr/bin/env python3
"""事件入场时点变体：T / T+1h / T+6h / T+1d / 回撤10% / 回撤20%。"""
from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import sys
from collections import defaultdict
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from backtest.event_fee import load_bars, simulate, parse_ts  # noqa: E402

HORIZONS = {"1d": 86400, "3d": 259200}
MODES = ("B_no_swap", "B_roll_swap", "CJ", "A", "static", "hold")
ENTRIES = ("T", "T+1h", "T+6h", "T+1d", "DD10", "DD20")


def pick_entry(bars, event_ts, kind):
    if not bars:
        return None
    base = next((i for i, b in enumerate(bars) if b["ts"] >= event_ts), None)
    if base is None:
        return None
    if kind == "T":
        return base
    if kind.startswith("T+"):
        h = int(kind[2:-1])
        target = event_ts + h * 3600
        return next((i for i, b in enumerate(bars) if b["ts"] >= target), None)
    if kind.startswith("DD"):
        dd = float(kind[2:]) / 100.0
        p0 = bars[base]["c"]
        return next((i for i in range(base + 1, len(bars)) if bars[i]["c"] <= p0 * (1 - dd)), None)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--enriched", required=True)
    ap.add_argument("--fees", required=True)
    ap.add_argument("--windows", required=True)
    ap.add_argument("--out-csv", required=True)
    ap.add_argument("--out-md", required=True)
    args = ap.parse_args()
    fees = {r["sample_id"]: r for r in csv.DictReader(open(args.fees, encoding="utf-8"))}
    rows = list(csv.DictReader(open(args.enriched, encoding="utf-8")))
    out = []
    for r in rows:
        if float(r.get("coverage_15m") or 0) < 0.5 or r.get("data_status") == "missing":
            continue
        event_ts = parse_ts(r.get("event_time_utc"))
        f = fees.get(r["sample_id"])
        if event_ts is None or not f:
            continue
        try:
            fee, tvl = float(f["fee"]), float(f["liquidity_usd"])
        except (TypeError, ValueError):
            continue
        if fee <= 0 or tvl <= 0:
            continue
        bars = load_bars(os.path.join(args.windows, f"{r['sample_id']}_15m.csv"))
        for kind in ENTRIES:
            idx = pick_entry(bars, event_ts, kind)
            if idx is None:
                continue
            entry = bars[idx]
            for hname, hs in HORIZONS.items():
                seg = [b for b in bars[idx:] if b["ts"] <= entry["ts"] + hs]
                if len(seg) < 3:
                    continue
                for mode in ("B_no_swap", "B_roll_swap", "CJ", "A", "static"):
                    m = simulate(seg, 0.05, mode, fee, tvl)
                    out.append({"sample_id": r["sample_id"], "chain": r["chain"], "category": r["category"],
                                "event_type": r["event_type"], "entry": kind, "horizon": hname,
                                "strategy": mode, "entry_ts": entry["ts"], **m})
                h = 50 * (seg[-1]["c"] / seg[0]["c"]) + 50
                out.append({"sample_id": r["sample_id"], "chain": r["chain"], "category": r["category"],
                            "event_type": r["event_type"], "entry": kind, "horizon": hname,
                            "strategy": "hold", "entry_ts": entry["ts"], "final": h,
                            "fee_quote": 0, "gas": 0, "reb": 0, "mdd": None, "bars": len(seg)})
    if not out:
        raise SystemExit("no data")
    with open(args.out_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
    lines = ["# 入场时点变体（fee 已知，TVL=current 近似，5% 区间）", ""]
    for h in HORIZONS:
        lines += [f"## {h}", "", "| 入场 | 策略 | n | 中位 | 平均 | 胜率 | p10 |", "|---|---|---:|---:|---:|---:|---:|"]
        for e in ENTRIES:
            for m in MODES:
                xs = [x for x in out if x["horizon"] == h and x["entry"] == e and x["strategy"] == m]
                if not xs:
                    continue
                vals = [x["final"] for x in xs]
                lines.append(f"| {e} | {m} | {len(vals)} | {statistics.median(vals):.1f} | {statistics.mean(vals):.1f} | "
                             f"{sum(1 for v in vals if v > 100)/len(vals):.0%} | {sorted(vals)[max(0,int(len(vals)*.1)-1)]:.1f} |")
        lines.append("")
    open(args.out_md, "w", encoding="utf-8").write("\n".join(lines))
    print(json.dumps({"ok": True, "rows": len(out)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
