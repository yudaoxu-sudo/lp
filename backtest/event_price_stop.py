#!/usr/bin/env python3
"""事件级价格止损测试（5% 区间，T 入场）。"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import statistics
import sys
from collections import defaultdict
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from backtest.event_fee import load_bars, parse_ts  # noqa: E402

GAS = 0.02
SLIP = 0.003
GAP = 0.005
STOPS = (("none", None, None), ("fixed10", "fixed", .10), ("fixed15", "fixed", .15),
         ("fixed20", "fixed", .20), ("fixed25", "fixed", .25),
         ("trail10", "trail", .10), ("trail20", "trail", .20))


def amts(L, P, a, b):
    if P <= a: return L * (1 / math.sqrt(a) - 1 / math.sqrt(b)), 0.
    if P >= b: return 0., L * (math.sqrt(b) - math.sqrt(a))
    return L * (1 / math.sqrt(P) - 1 / math.sqrt(b)), L * (math.sqrt(P) - math.sqrt(a))


def value(L, P, a, b):
    x, y = amts(L, P, a, b); return x * P + y


def make(C, P, a, b):
    x, y = amts(1., P, a, b); return C / (x * P + y)


def sim(bars, mode, fee, tvl, stop_kind=None, stop_pct=None, w=.05):
    P0 = bars[0]["c"]; a, b = P0 * (1 - w / 2), P0 * (1 + w / 2); L = make(100., P0, a, b)
    active = True; hold = None; amt = 0.; assets = None; val = 100.; fq = 0.; gas = 0.; peak = P0
    peak_val = 100.; mdd = 0.; reb = 0
    for r in bars[1:]:
        P = r["c"]; q = r["q"]; peak = max(peak, P)
        if active:
            val = value(L, P, a, b)
            if r["l"] <= b and r["h"] >= a and tvl > 0 and fee > 0:
                fq += (r["v"] * fee * (val * q / tvl)) / q
            hit = False
            if stop_kind == "fixed" and P <= P0 * (1 - stop_pct): hit = True
            if stop_kind == "trail" and P <= peak * (1 - stop_pct): hit = True
            if hit:
                x, y = amts(L, P, a, b); assets = (x, y); active = False; gas += GAS
        else:
            val = assets[0] * P + assets[1] if assets else (amt * P if hold == "base" else amt)
        up, dn = r["h"] > b, r["l"] < a
        if active and (up or dn):
            if up and dn: up = abs(r["o"] - b) <= abs(r["o"] - a); dn = not up
            ev = value(L, b, a, b) if up else value(L, a, a, b)
            if mode == "B_no_swap" and up:
                val = ev; a2 = max(P / (1 + w), b * 1.0001); b2 = a2 * (1 + w); L = make(val, P, a2, b2); a, b = a2, b2
            elif mode == "B_roll_swap" and up:
                val = ev * (1 - SLIP - fee); a2 = max(P * 1.005, b * 1.0001); b2 = a2 * (1 + w); L = make(val, P, a2, b2); a, b = a2, b2
            elif mode == "CJ":
                val = ev; active = False; hold = "quote" if up else "base"; amt = ev if up else ev / a
            elif mode == "A":
                val = ev * 0.997; a, b = P * (1 - w / 2), P * (1 + w / 2); L = make(val, P, a, b)
            if mode != "static": reb += 1; gas += GAS
        total = val + fq - gas
        peak_val = max(peak_val, total); mdd = max(mdd, (peak_val - total) / peak_val * 100 if peak_val else 0)
    final = (val if active else (assets[0] * bars[-1]["c"] + assets[1] if assets else (amt * bars[-1]["c"] if hold == "base" else amt))) + fq - gas
    return final, mdd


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
        if float(r.get("coverage_15m") or 0) < .5 or r.get("data_status") == "missing": continue
        ts = parse_ts(r["event_time_utc"]); f = fees.get(r["sample_id"])
        if ts is None or not f: continue
        try: fee, tvl = float(f["fee"]), float(f["liquidity_usd"])
        except (TypeError, ValueError): continue
        bars = [b for b in load_bars(os.path.join(args.windows, r["sample_id"] + "_15m.csv")) if b["ts"] >= ts]
        if len(bars) < 3 or (bars[0]["ts"] - ts) / 3600 > 24: continue
        for hname, hs in (("1d", 86400), ("3d", 259200)):
            seg = [b for b in bars if b["ts"] <= bars[0]["ts"] + hs]
            if len(seg) < 3: continue
            for mode in ("B_no_swap", "CJ", "A"):
                for name, kind, pct in STOPS:
                    final, mdd = sim(seg, mode, fee, tvl, kind, pct)
                    out.append({"sample_id": r["sample_id"], "chain": r["chain"], "event_type": r["event_type"],
                                "group": "negative" if r["sample_id"] in {"N21","N22","N23","N24","N25","N26","N27","N28","N29","N30"} else "positive",
                                "horizon": hname, "strategy": mode, "stop": name, "final": final, "mdd": mdd})
            h = 50 * (seg[-1]["c"] / seg[0]["c"]) + 50
            out.append({"sample_id": r["sample_id"], "chain": r["chain"], "event_type": r["event_type"],
                        "group": "negative" if r["sample_id"] in {"N21","N22","N23","N24","N25","N26","N27","N28","N29","N30"} else "positive",
                        "horizon": hname, "strategy": "hold", "stop": "none", "final": h, "mdd": None})
    with open(args.out_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
    lines = ["# 价格止损测试（5%，T 入场）", ""]
    for h in ("1d", "3d"):
        lines += [f"## {h}", "", "| 组 | 策略 | 止损 | n | 中位 | 平均 | p10 |", "|---|---|---|---:|---:|---:|---:|"]
        for group in ("positive", "negative"):
            for mode in ("B_no_swap", "CJ", "A"):
                for name, _, _ in STOPS:
                    xs = [x for x in out if x["horizon"] == h and x["group"] == group and x["strategy"] == mode and x["stop"] == name]
                    if not xs: continue
                    v = [x["final"] for x in xs]
                    lines.append(f"| {group} | {mode} | {name} | {len(v)} | {statistics.median(v):.1f} | {statistics.mean(v):.1f} | {sorted(v)[max(0,int(len(v)*.1)-1)]:.1f} |")
        lines.append("")
    open(args.out_md, "w", encoding="utf-8").write("\n".join(lines))
    print(json.dumps({"ok": True, "rows": len(out)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
