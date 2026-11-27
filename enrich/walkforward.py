"""Point-in-time 行情分类器的 walk-forward 验证。

关键：
- 分类只用 <= 当前 bar 的数据；
- forward return 只用于评估，不进入分类；
- 按时间切 train/validation/test，报告样本外表现；
- 不把分类器当收益预测，只衡量它和未来行情的对应关系。
"""

from __future__ import annotations

import csv
import json
import math
import os
import statistics
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from enrich.regime import LABELS, classify  # noqa: E402

STRATEGY = {"pump": "B_no_swap", "up": "B_no_swap", "chop": "CJ",
            "down": "no_lp", "slow": "no_lp"}


def _label(ret):
    if ret is None:
        return None
    if ret >= 0.20:
        return "pump"
    if ret >= 0.05:
        return "up"
    if ret > -0.05:
        return "chop"
    if ret > -0.20:
        return "down"
    return "slow"


def resample(bars, seconds=3600):
    """把更细的 bars 聚合成 N 秒 OHLCV；ts 向下取整。"""
    g = defaultdict(list)
    for b in bars:
        g[int(b["ts"]) // seconds * seconds].append(b)
    out = []
    for ts in sorted(g):
        xs = g[ts]
        out.append({
            "ts": ts,
            "open": xs[0].get("open", xs[0]["close"]),
            "high": max(x.get("high", x["close"]) for x in xs),
            "low": min(x.get("low", x["close"]) for x in xs),
            "close": xs[-1]["close"],
            "volume": sum(x.get("volume", 0) or 0 for x in xs),
        })
    return out


def _forward(bars, i, horizon_s):
    target = bars[i]["ts"] + horizon_s
    for j in range(i + 1, len(bars)):
        if bars[j]["ts"] >= target:
            if bars[i]["close"] <= 0:
                return None
            return bars[j]["close"] / bars[i]["close"] - 1.0
    return None


def period_of(ts, start, end):
    if end <= start:
        return "test"
    x = (ts - start) / (end - start)
    return "train" if x < 0.6 else ("validation" if x < 0.8 else "test")


def evaluate(records):
    """records: [{predicted, realized, fwd, period, chain, symbol}]。"""
    out = {}
    for period in ("all", "train", "validation", "test"):
        xs = records if period == "all" else [r for r in records if r.get("period") == period]
        cm = {a: {b: 0 for b in LABELS} for a in LABELS}
        for r in xs:
            p, y = r.get("predicted"), r.get("realized")
            if p in LABELS and y in LABELS:
                cm[p][y] += 1
        n = sum(sum(row.values()) for row in cm.values())
        correct = sum(cm[a][a] for a in LABELS)
        per = {}
        for a in LABELS:
            tp = cm[a][a]
            pred_n = sum(cm[a].values())
            real_n = sum(cm[b][a] for b in LABELS)
            per[a] = {
                "support": real_n,
                "precision": round(tp / pred_n, 3) if pred_n else None,
                "recall": round(tp / real_n, 3) if real_n else None,
            }
        fwd = [r["fwd"] for r in xs if r.get("fwd") is not None]
        supports = [per[a]["support"] for a in LABELS]
        recalls = [per[a]["recall"] for a in LABELS if per[a]["recall"] is not None]
        out[period] = {
            "n": n,
            "accuracy": round(correct / n, 3) if n else None,
            "majority_baseline": round(max(supports) / n, 3) if n and supports else None,
            "balanced_accuracy": round(sum(recalls) / len(recalls), 3) if recalls else None,
            "confusion": cm,
            "per_class": per,
            "forward_median": round(statistics.median(fwd), 4) if fwd else None,
            "forward_mean": round(statistics.mean(fwd), 4) if fwd else None,
        }
    return out


def validate_pool(bars, step_hours=6, horizon_days=7, min_bars=168):
    """单池 walk-forward；bars 需升序、1h 或更细。"""
    if not bars or len(bars) < min_bars + 2:
        return []
    horizon_s = int(horizon_days * 86400)
    start, end = bars[0]["ts"], bars[-1]["ts"]
    step = int(step_hours * 3600)
    records = []
    for i in range(min_bars, len(bars)):
        if bars[i]["ts"] % step != 0:
            continue
        hist = bars[:i + 1]
        reg = classify(hist)
        fwd = _forward(bars, i, horizon_s)
        if fwd is None:
            continue
        records.append({
            "ts": bars[i]["ts"],
            "predicted": reg.get("regime"),
            "confidence": reg.get("confidence"),
            "realized": _label(fwd),
            "fwd": fwd,
            "period": period_of(bars[i]["ts"], start, end),
            "strategy": STRATEGY.get(reg.get("regime"), "observe"),
        })
    return records


def validate(pools, step_hours=6, horizon_days=7, min_bars=168):
    all_records = []
    by_pool = {}
    for p in pools:
        recs = validate_pool(p.get("bars") or [], step_hours=step_hours,
                             horizon_days=horizon_days, min_bars=min_bars)
        for r in recs:
            r["chain"] = p.get("chain")
            r["symbol"] = p.get("symbol")
        by_pool[f"{p.get('chain')}:{p.get('symbol')}"] = {
            "n": len(recs), "metrics": evaluate(recs).get("all") if recs else None,
        }
        all_records.extend(recs)
    return {"metrics": evaluate(all_records), "by_pool": by_pool,
            "records": len(all_records), "point_in_time": True}


def load_normalized_csv(path, aggregate_seconds=3600):
    bars = []
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                if str(row.get("quote_missing", "")).lower() == "true":
                    continue
                bars.append({
                    "ts": int(row["ts"]),
                    "open": float(row.get("pair_open") or row["open"]),
                    "high": float(row.get("pair_high") or row["high"]),
                    "low": float(row.get("pair_low") or row["low"]),
                    "close": float(row.get("pair_close") or row["close"]),
                    "volume": float(row.get("volume_usd") or 0),
                })
            except (KeyError, TypeError, ValueError):
                continue
    return resample(bars, seconds=aggregate_seconds)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="point-in-time 分类器 walk-forward")
    ap.add_argument("--dir", required=True, help="normalized 15m CSV 目录")
    ap.add_argument("--step-hours", type=int, default=6)
    ap.add_argument("--horizon-days", type=int, default=7)
    ap.add_argument("--min-bars", type=int, default=168)
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)

    pools = []
    for name in sorted(os.listdir(args.dir)):
        if not name.endswith("_15m.csv"):
            continue
        parts = name.split("_")
        if len(parts) < 3:
            continue
        pools.append({"chain": parts[0], "symbol": parts[1],
                      "bars": load_normalized_csv(os.path.join(args.dir, name))})
    result = validate(pools, step_hours=args.step_hours, horizon_days=args.horizon_days,
                      min_bars=args.min_bars)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
