#!/usr/bin/env python3
"""把外部 AI 的 sample_leads.csv 归一化成可入库的线索表。

只做 schema/地址/缺口，不补 pool、不抓 K 线、不判断策略。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import string
import sys
from collections import Counter

EVM = re.compile(r"0x[0-9a-fA-F]{40}\Z")
BASE58 = set(string.ascii_letters + string.digits) - set("0OIl")
ASSET_CATEGORIES = {"meme", "alpha", "stock", "major", "incentive"}
EVENT_TYPES = {"launch_pump", "post_pump_chop", "dump", "slow_bleed", "garbage",
               "alpha_listing", "volume_leader", "platform_incentive"}
CHAIN_MAP = {"bsc": "bsc", "solana": "solana", "base": "base", "x layer": "x-layer",
             "x-layer": "x-layer", "xlayer": "x-layer", "robinhood": "robinhood",
             "arc": "arc", "multi": "multi"}


def valid_address(value, chain=""):
    s = str(value or "").strip()
    if not s:
        return False
    if EVM.fullmatch(s):
        return True
    if 32 <= len(s) <= 44 and all(c in BASE58 for c in s):
        return True
    return False


def normalize_category(raw_category, chain, symbol):
    c = str(raw_category or "").strip().lower()
    if c in ASSET_CATEGORIES:
        return c
    if c == "binance alpha":
        return "alpha"
    if c == "x layer 美股 lp":
        return "stock"
    if c == "platform_incentive":
        return "incentive"
    if chain in ("x-layer",) or str(symbol or "").lower().endswith("x"):
        return "stock"
    return "meme"


def normalize_event(raw_category, raw_event):
    e = str(raw_event or "").strip().lower()
    if e in EVENT_TYPES:
        return e
    c = str(raw_category or "").strip().lower()
    if c in EVENT_TYPES:
        return c
    return "unknown"


def normalize_row(row):
    source_category = str(row.get("category") or "").strip()
    chain = CHAIN_MAP.get(str(row.get("chain") or "").strip().lower(),
                          str(row.get("chain") or "").strip().lower() or "unknown")
    symbol = str(row.get("symbol") or "").strip()
    contract_raw = str(row.get("contract") or "").strip()
    pool_raw = str(row.get("pool") or "").strip()
    contract_ok = valid_address(contract_raw, chain)
    pool_ok = valid_address(pool_raw, chain)
    issues = []
    if contract_raw and not contract_ok:
        issues.append("invalid_contract")
    if pool_raw and not pool_ok:
        issues.append("invalid_pool")
    if not contract_raw:
        issues.append("missing_contract")
    if not pool_raw:
        issues.append("missing_pool")
    if not str(row.get("source_url") or "").strip():
        issues.append("missing_source")
    if not str(row.get("event_date_utc") or "").strip():
        issues.append("missing_event_date")
    if not str(row.get("x_mentions_7d") or "").strip():
        issues.append("missing_discussion")

    event_type = normalize_event(source_category, row.get("event_type"))
    category = normalize_category(source_category, chain, symbol)
    event_date = str(row.get("event_date_utc") or "").strip()
    ready = bool(pool_ok and event_date)
    if ready:
        priority = "P0"
    elif contract_ok or pool_ok:
        priority = "P1"
    else:
        priority = "P2"

    return {
        "sample_id": row.get("sample_id"),
        "category": category,
        "source_category": source_category,
        "chain": chain,
        "venue": row.get("venue"),
        "symbol": symbol,
        "name": row.get("name"),
        "contract": contract_raw if contract_ok else "",
        "contract_raw": contract_raw,
        "contract_valid": contract_ok,
        "pool": pool_raw if pool_ok else "",
        "pool_raw": pool_raw,
        "pool_valid": pool_ok,
        "quote_symbol": row.get("quote_symbol"),
        "event_type": event_type,
        "event_anchor": row.get("event_anchor"),
        "event_date_utc": event_date,
        "event_time_precision": row.get("event_time_precision"),
        "source_url": row.get("source_url"),
        "why_representative": row.get("why_representative"),
        "confidence": row.get("confidence"),
        "liquidity_usd": row.get("liquidity_usd"),
        "volume_24h_usd": row.get("volume_24h_usd"),
        "turnover": row.get("turnover"),
        "metric_time_utc": row.get("metric_time_utc"),
        "metric_status": row.get("metric_status"),
        "x_mentions_7d": row.get("x_mentions_7d"),
        "x_unique_authors_7d": row.get("x_unique_authors_7d"),
        "x_engagement_7d": row.get("x_engagement_7d"),
        "x_velocity": row.get("x_velocity"),
        "x_kol_count": row.get("x_kol_count"),
        "x_sentiment": row.get("x_sentiment"),
        "x_top_posts": row.get("x_top_posts"),
        "telegram_members": row.get("telegram_members"),
        "reddit_posts": row.get("reddit_posts"),
        "google_trends": row.get("google_trends"),
        "news_count": row.get("news_count"),
        "discussion_score": row.get("discussion_score"),
        "discussion_quality": row.get("discussion_quality"),
        "discussion_metric_time": row.get("discussion_metric_time"),
        "reward_apr": row.get("reward_apr"),
        "reward_type": row.get("reward_type"),
        "reward_token": row.get("reward_token"),
        "reward_deadline": row.get("reward_deadline"),
        "lp_eligible": row.get("lp_eligible"),
        "has_contract": contract_ok,
        "has_pool": pool_ok,
        "has_event_date": bool(event_date),
        "has_discussion": bool(str(row.get("x_mentions_7d") or "").strip()),
        "usable_for_backtest": ready,
        "priority": priority,
        "needs_enrichment": not ready,
        "data_status": "lead",
        "known_issues": ";".join(issues),
    }


def summarize(rows):
    return {
        "rows": len(rows),
        "chains": dict(Counter(r["chain"] for r in rows)),
        "categories": dict(Counter(r["category"] for r in rows)),
        "events": dict(Counter(r["event_type"] for r in rows)),
        "usable_for_backtest": sum(1 for r in rows if r["usable_for_backtest"]),
        "has_contract": sum(1 for r in rows if r["has_contract"]),
        "has_pool": sum(1 for r in rows if r["has_pool"]),
        "has_discussion": sum(1 for r in rows if r["has_discussion"]),
        "invalid_contract": sum(1 for r in rows if "invalid_contract" in r["known_issues"]),
        "invalid_pool": sum(1 for r in rows if "invalid_pool" in r["known_issues"]),
        "negative": sum(1 for r in rows if r["event_type"] in ("dump", "slow_bleed", "garbage")),
        "priority": dict(Counter(r["priority"] for r in rows)),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="归一化 sample_leads.csv")
    ap.add_argument("--input", required=True)
    ap.add_argument("--out-csv", required=True)
    ap.add_argument("--out-report", required=True)
    args = ap.parse_args(argv)
    with open(args.input, encoding="utf-8-sig", newline="") as f:
        rows = [normalize_row(r) for r in csv.DictReader(f)]
    os.makedirs(os.path.dirname(os.path.abspath(args.out_csv)), exist_ok=True)
    with open(args.out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)
    s = summarize(rows)
    lines = ["# 线索归一化报告", "", "```json", json.dumps(s, ensure_ascii=False, indent=2), "```", "",
             "## 不能直接回测的样本", ""]
    for r in rows:
        if not r["usable_for_backtest"]:
            lines.append(f"- {r['sample_id']} {r['chain']} {r['symbol']} {r['event_type']}: {r['known_issues']}")
    with open(args.out_report, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(json.dumps({"ok": True, "report": s}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
