#!/usr/bin/env python3
"""事件级 price/IL smoke test。

输入 enriched_v2.csv + event_windows/{sample_id}_15m.csv。
没有 fee/TVL，因此 fee=0；只验证价格路径、区间、出场逻辑。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import statistics
from collections import defaultdict
from datetime import datetime, timezone

WIDTHS = (0.02, 0.05, 0.10)
HORIZONS = {"6h": 6 * 3600, "1d": 24 * 3600, "3d": 72 * 3600}
GAS = 0.02
SLIP = 0.003
GAP = 0.005


def parse_ts(value):
    s = str(value or "").strip()
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def load_bars(path):
    out = []
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                p = float(r["pair_close"])
                out.append({"ts": int(float(r["ts"])), "o": p, "h": p, "l": p, "c": p})
            except (KeyError, TypeError, ValueError):
                continue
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


def simulate(bars, w, mode):
    if len(bars) < 3:
        return None
    P0 = bars[0]["c"]
    a, b = P0 * (1 - w / 2), P0 * (1 + w / 2)
    L = make(100.0, P0, a, b)
    active = True
    hold = None
    amt = 0.0
    val = 100.0
    gas = 0.0
    reb = 0
    peak = 100.0
    mdd = 0.0
    path = []
    for r in bars[1:]:
        P = r["c"]
        if active:
            val = value(L, P, a, b)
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
                a2 = max(P / (1 + w), b * 1.0001)
                b2 = a2 * (1 + w)
                L = make(val, P, a2, b2); a, b = a2, b2; active = True
            elif mode == "B_roll_swap" and up:
                val = ev * (1 - SLIP)
                a2 = max(P * (1 + GAP), b * 1.0001)
                b2 = a2 * (1 + w)
                L = make(val, P, a2, b2); a, b = a2, b2; active = True
            elif mode == "A":
                val = ev * (1 - SLIP)
                a, b = P * (1 - w / 2), P * (1 + w / 2)
                L = make(val, P, a, b); active = True
            elif mode == "static":
                pass
            else:
                val = ev
                active = False
                hold = "quote" if up else "base"
                amt = ev if up else ev / a
            if mode != "static":
                reb += 1; gas += GAS
        total = val - gas
        peak = max(peak, total)
        mdd = max(mdd, (peak - total) / peak * 100 if peak else 0)
        path.append(total)
    final = val - gas
    return {"final": final, "gas": gas, "reb": reb, "mdd": mdd, "bars": len(bars)}


def run(rows, windows_dir, out_csv, out_md):
    results = []
    for r in rows:
        if float(r.get("coverage_15m") or 0) < 0.5:
            continue
        if r.get("data_status") == "missing":
            continue
        event_ts = parse_ts(r.get("event_time_utc"))
        if event_ts is None:
            continue
        path = os.path.join(windows_dir, f"{r['sample_id']}_15m.csv")
        if not os.path.exists(path):
            continue
        bars = [b for b in load_bars(path) if b["ts"] >= event_ts]
        if len(bars) < 3:
            continue
        delay_h = (bars[0]["ts"] - event_ts) / 3600
        if delay_h > 24:
            continue
        for hname, hs in HORIZONS.items():
            seg = [b for b in bars if b["ts"] <= bars[0]["ts"] + hs]
            if len(seg) < 3:
                continue
            for w in WIDTHS:
                for mode in ("B_no_swap", "B_roll_swap", "A", "CJ", "static"):
                    m = simulate(seg, w, mode)
                    if m:
                        results.append({**{"sample_id": r["sample_id"], "chain": r.get("chain"),
                                          "category": r.get("category"), "event_type": r.get("event_type"),
                                          "horizon": hname, "width": w, "strategy": mode,
                                          "entry_ts": bars[0]["ts"], "entry_delay_h": round(delay_h, 2)},
                                        **m})
                h = 50 * (seg[-1]["c"] / seg[0]["c"]) + 50
                results.append({"sample_id": r["sample_id"], "chain": r.get("chain"),
                                "category": r.get("category"), "event_type": r.get("event_type"),
                                "horizon": hname, "width": w, "strategy": "hold",
                                "entry_ts": bars[0]["ts"], "entry_delay_h": round(delay_h, 2),
                                "final": h, "gas": 0, "reb": 0, "mdd": None, "bars": len(seg)})
    if not results:
        raise SystemExit("no usable events")
    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(results[0]))
        w.writeheader(); w.writerows(results)
    lines = ["# Event smoke test（fee=0，仅价格/IL）", ""]
    for h in HORIZONS:
        lines += [f"## {h}", "", "| 策略 | n | 中位 | 平均 | 胜率 | p10 | 中位MDD |", "|---|---:|---:|---:|---:|---:|---:|"]
        for mode in ("B_no_swap", "B_roll_swap", "A", "CJ", "static", "hold"):
            xs = [x for x in results if x["horizon"] == h and x["strategy"] == mode and x["width"] == 0.05]
            vals = [x["final"] for x in xs]
            if not vals:
                continue
            mdds = [x["mdd"] for x in xs if x.get("mdd") is not None]
            lines.append(f"| {mode} | {len(vals)} | {statistics.median(vals):.1f} | {statistics.mean(vals):.1f} | "
                         f"{sum(1 for v in vals if v > 100) / len(vals):.0%} | "
                         f"{sorted(vals)[max(0, int(len(vals)*0.1)-1)]:.1f} | "
                         f"{statistics.median(mdds) if mdds else 0:.1f} |")
        lines.append("")
    with open(out_md, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(json.dumps({"ok": True, "rows": len(results), "csv": out_csv, "md": out_md}, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--enriched", required=True)
    ap.add_argument("--windows", required=True)
    ap.add_argument("--out-csv", required=True)
    ap.add_argument("--out-md", required=True)
    args = ap.parse_args()
    with open(args.enriched, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    run(rows, args.windows, args.out_csv, args.out_md)


if __name__ == "__main__":
    main()
