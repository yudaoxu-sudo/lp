#!/usr/bin/env python3
"""事件级 LP 回测（fee 已知，TVL 用 current 快照近似）。

- fee 来自 fee_tvl_enriched.csv
- TVL 是 current snapshot，不是 event_time；结果必须标 approx
- quote_usd 用于把 quote 计价仓位换算成 USD 计费
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import statistics
from collections import defaultdict
from datetime import datetime

WIDTHS = (0.02, 0.05, 0.10)
HORIZONS = {"6h": 6 * 3600, "1d": 24 * 3600, "3d": 72 * 3600}
GAS = 0.02
SLIP = 0.003
GAP = 0.005


def parse_ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def load_bars(path):
    out = []
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                p = float(r["pair_close"]); q = float(r.get("quote_usd") or 1)
            except (KeyError, TypeError, ValueError):
                continue
            if p <= 0 or q <= 0:
                continue
            out.append({"ts": int(float(r["ts"])), "o": p, "h": p, "l": p, "c": p,
                        "q": q, "v": float(r.get("volume_usd") or 0)})
    return sorted(out, key=lambda x: x["ts"])


def amts(L, P, a, b):
    if P <= a:
        return L * (1 / math.sqrt(a) - 1 / math.sqrt(b)), 0.0
    if P >= b:
        return 0.0, L * (math.sqrt(b) - math.sqrt(a))
    return L * (1 / math.sqrt(P) - 1 / math.sqrt(b)), L * (math.sqrt(P) - math.sqrt(a))


def value(L, P, a, b):
    x, y = amts(L, P, a, b)
    return x * P + y


def make(C, P, a, b):
    x, y = amts(1.0, P, a, b)
    return C / (x * P + y)


def simulate(bars, w, mode, fee, tvl):
    P0 = bars[0]["c"]
    a, b = P0 * (1 - w / 2), P0 * (1 + w / 2)
    L = make(100.0, P0, a, b)
    active = True
    hold = None
    amt = 0.0
    val = 100.0
    fee_q = 0.0
    gas = 0.0
    reb = 0
    peak = 100.0
    mdd = 0.0
    for r in bars[1:]:
        P = r["c"]; q = r["q"]
        if active:
            val = value(L, P, a, b)
            if r["l"] <= b and r["h"] >= a and tvl > 0 and fee > 0:
                share = (val * q) / tvl
                fee_q += (r["v"] * fee * share) / q
        else:
            val = amt * P if hold == "base" else amt
        up, dn = r["h"] > b, r["l"] < a
        if active and (up or dn):
            if up and dn:
                up = abs(r["o"] - b) <= abs(r["o"] - a)
                dn = not up
            ev = value(L, b, a, b) if up else value(L, a, a, b)
            if mode == "B_no_swap" and up:
                val = ev
                a2 = max(P / (1 + w), b * 1.0001); b2 = a2 * (1 + w)
                L = make(val, P, a2, b2); a, b = a2, b2
            elif mode == "B_roll_swap" and up:
                val = ev * (1 - SLIP - fee)
                a2 = max(P * (1 + GAP), b * 1.0001); b2 = a2 * (1 + w)
                L = make(val, P, a2, b2); a, b = a2, b2
            elif mode == "A":
                val = ev * (1 - SLIP)
                a, b = P * (1 - w / 2), P * (1 + w / 2)
                L = make(val, P, a, b)
            elif mode == "static":
                pass
            else:
                val = ev
                active = False
                hold = "quote" if up else "base"
                amt = ev if up else ev / a
            if mode != "static":
                reb += 1; gas += GAS
        total = val + fee_q - gas
        peak = max(peak, total)
        mdd = max(mdd, (peak - total) / peak * 100 if peak else 0)
    final = val + fee_q - gas
    return {"final": final, "fee_quote": fee_q, "gas": gas, "reb": reb, "mdd": mdd, "bars": len(bars)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--enriched", required=True)
    ap.add_argument("--fees", required=True)
    ap.add_argument("--windows", required=True)
    ap.add_argument("--out-csv", required=True)
    ap.add_argument("--out-md", required=True)
    args = ap.parse_args()

    fee_map = {r["sample_id"]: r for r in csv.DictReader(open(args.fees, encoding="utf-8"))}
    rows = list(csv.DictReader(open(args.enriched, encoding="utf-8")))
    results = []
    for r in rows:
        if float(r.get("coverage_15m") or 0) < 0.5 or r.get("data_status") == "missing":
            continue
        event_ts = parse_ts(r.get("event_time_utc"))
        if event_ts is None:
            continue
        f = fee_map.get(r["sample_id"])
        if not f:
            continue
        try:
            fee = float(f["fee"]); tvl = float(f["liquidity_usd"])
        except (TypeError, ValueError):
            continue
        if fee <= 0 or tvl <= 0:
            continue
        path = os.path.join(args.windows, f"{r['sample_id']}_15m.csv")
        if not os.path.exists(path):
            continue
        bars = [b for b in load_bars(path) if b["ts"] >= event_ts]
        if len(bars) < 3 or (bars[0]["ts"] - event_ts) / 3600 > 24:
            continue
        for hname, hs in HORIZONS.items():
            seg = [b for b in bars if b["ts"] <= bars[0]["ts"] + hs]
            if len(seg) < 3:
                continue
            for w in WIDTHS:
                for mode in ("B_no_swap", "B_roll_swap", "A", "CJ", "static"):
                    m = simulate(seg, w, mode, fee, tvl)
                    results.append({"sample_id": r["sample_id"], "chain": r.get("chain"),
                                    "category": r.get("category"), "event_type": r.get("event_type"),
                                    "horizon": hname, "width": w, "strategy": mode,
                                    "entry_delay_h": round((bars[0]["ts"] - event_ts) / 3600, 2),
                                    "fee": fee, "tvl": tvl, **m})
                h = 50 * (seg[-1]["c"] / seg[0]["c"]) + 50
                results.append({"sample_id": r["sample_id"], "chain": r.get("chain"),
                                "category": r.get("category"), "event_type": r.get("event_type"),
                                "horizon": hname, "width": w, "strategy": "hold",
                                "entry_delay_h": round((bars[0]["ts"] - event_ts) / 3600, 2),
                                "fee": fee, "tvl": tvl, "final": h, "fee_quote": 0, "gas": 0,
                                "reb": 0, "mdd": None, "bars": len(seg)})
    if not results:
        raise SystemExit("no usable events")
    with open(args.out_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(results[0]))
        w.writeheader(); w.writerows(results)
    lines = ["# Event backtest（fee 已知，TVL=current snapshot 近似）", "",
             "> TVL 不是事件时点值，所有结果标 approx；不能当最终实盘结论。", ""]
    for h in HORIZONS:
        lines += [f"## {h}", "", "| 策略 | n | 中位 | 平均 | 胜率 | p10 | 中位MDD |", "|---|---:|---:|---:|---:|---:|---:|"]
        for mode in ("B_no_swap", "B_roll_swap", "A", "CJ", "static", "hold"):
            xs = [x for x in results if x["horizon"] == h and x["strategy"] == mode and x["width"] == 0.05]
            vals = [x["final"] for x in xs]
            if not vals:
                continue
            mdds = [x["mdd"] for x in xs if x.get("mdd") is not None]
            lines.append(f"| {mode} | {len(vals)} | {statistics.median(vals):.1f} | {statistics.mean(vals):.1f} | "
                         f"{sum(1 for v in vals if v > 100)/len(vals):.0%} | "
                         f"{sorted(vals)[max(0,int(len(vals)*.1)-1)]:.1f} | "
                         f"{statistics.median(mdds) if mdds else 0:.1f} |")
        lines.append("")
    open(args.out_md, "w", encoding="utf-8").write("\n".join(lines))
    print(json.dumps({"ok": True, "rows": len(results), "events": len(set(x["sample_id"] for x in results))}, ensure_ascii=False))


if __name__ == "__main__":
    main()
