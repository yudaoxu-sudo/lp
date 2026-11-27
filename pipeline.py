#!/usr/bin/env python3
"""LP 主进程：候选 → enrichment → admission → playbook → staging → 决策卡。

只读/半自动：不写真实 watchlist（除非显式 --write-staging），不交易。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from policy.candidate_admit import assess  # noqa: E402
from policy.lp_playbook import decide  # noqa: E402
from enrich.slippage import estimate_exit_slippage  # noqa: E402
from scanner.admit_candidates import assess_item  # noqa: E402
from scanner.enrich_candidates import enrich_item  # noqa: E402
from watchlist.stage_admitted import run as stage_run  # noqa: E402


def load_items(path):
    if path.endswith(".csv"):
        with open(path, encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("top"), list):
        return data["top"]
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        return data["items"]
    raise ValueError("输入必须是 CSV、JSON 数组，或含 top/items 的对象")


def normalize_pre_enriched(item):
    """把 enriched CSV/已有字段映射成 admission 需要的 candidate。"""
    if not item.get("exit_slippage_pct"):
        slip = estimate_exit_slippage(item.get("liquidity_usd") or item.get("liq"))
        if slip:
            item = {**item, "exit_slippage_pct": slip["exit_slippage_pct"]}
    return {
        **item,
        "pool_verified": item.get("pool_verified", bool(item.get("pool"))),
        "coverage_15m": item.get("coverage_15m"),
        "liquidity_usd": item.get("liquidity_usd") if item.get("liquidity_usd") is not None else item.get("liq"),
        "volume_24h": item.get("volume_24h") if item.get("volume_24h") is not None else item.get("vol24h"),
        "state_confirmation": item.get("state_confirmation"),
        "regime": item.get("regime"),
        "category": item.get("category") or item.get("category_hint"),
        "market_hours": item.get("market_hours") or ("us_equity" if item.get("category") == "stock" else "24_7"),
        "market_open": item.get("market_open"),
    }


def card(item, admission, play):
    return {
        "sample_id": item.get("sample_id"),
        "chain": item.get("chain"),
        "symbol": item.get("symbol"),
        "pool": item.get("pool") or item.get("pool_full"),
        "category": item.get("category"),
        "coverage_15m": item.get("coverage_15m"),
        "liquidity_usd": item.get("liquidity_usd") if item.get("liquidity_usd") is not None else item.get("liq"),
        "volume_24h": item.get("volume_24h") if item.get("volume_24h") is not None else item.get("vol24h"),
        "fee": item.get("fee"),
        "tvl": item.get("liquidity_usd"),
        "regime": item.get("regime"),
        "confirmation": item.get("state_confirmation"),
        "admission": admission.get("decision"),
        "admission_reasons": admission.get("reasons", []),
        "admission_warnings": admission.get("warnings", []),
        "needs": admission.get("needs", []),
        "playbook": play,
    }


def run(items, out_dir=None, enrich=False, now=None, write_staging=False):
    cards, admitted = [], []
    for item in items:
        if not isinstance(item, dict):
            continue
        # 如果已有 security/coverage，直接用；否则可调用 enrichment
        if enrich and not item.get("security"):
            enriched, errs = enrich_item(item, now=now)
            item = enriched or item
        item = normalize_pre_enriched(item)
        adm = assess_item(item)
        play = decide(
            category=item.get("category") or "meme",
            regime=item.get("regime") or "unknown",
            state_confirmation=item.get("state_confirmation") or "unknown",
            coverage_15m=item.get("coverage_15m"),
            data_status=item.get("data_status") or "lead",
            market_open=item.get("market_open", True),
            reward_apr=(item.get("reward") or {}).get("apr_pct") if isinstance(item.get("reward"), dict) else None,
        )
        c = card(item, adm, play)
        cards.append(c)
        if adm.get("decision") == "admit":
            admitted.append({**item, **adm, "strategy": play.get("strategy"), "playbook": play})

    stages = stage_run({"items": admitted}) if admitted else {"count": 0, "items": [], "skipped": []}
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(cards),
        "admit": sum(1 for c in cards if c["admission"] == "admit"),
        "observe": sum(1 for c in cards if c["admission"] == "observe"),
        "reject": sum(1 for c in cards if c["admission"] == "reject"),
        "staged": stages.get("count", 0),
        "cards": cards,
        "staging": stages,
    }
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "cards.json"), "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        with open(os.path.join(out_dir, "cards.md"), "w", encoding="utf-8") as f:
            f.write("# LP 决策卡\n\n")
            for c in cards:
                f.write(f"## {c['symbol']} ({c['chain']})\n")
                f.write(f"- admission: {c['admission']}\n")
                f.write(f"- category: {c['category']} / regime: {c['regime']} / confirmation: {c['confirmation']}\n")
                f.write(f"- coverage: {c['coverage_15m']} / fee: {c['fee']} / TVL: {c['tvl']}\n")
                f.write(f"- playbook: {c['playbook'].get('decision')} / {c['playbook'].get('strategy')}\n")
                f.write(f"- stop: {c['playbook'].get('stop')}\n")
        if write_staging and admitted:
            with open(os.path.join(out_dir, "staging.json"), "w", encoding="utf-8") as f:
                json.dump(stages, f, ensure_ascii=False, indent=2)
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description="LP 主进程（只读/半自动）")
    ap.add_argument("--input", required=True)
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--enrich", action="store_true", help="缺失 security/coverage 时联网补")
    ap.add_argument("--write-staging", action="store_true")
    args = ap.parse_args(argv)
    items = load_items(args.input)
    if args.limit:
        items = items[:args.limit]
    result = run(items, out_dir=args.out_dir, enrich=args.enrich, write_staging=args.write_staging)
    print(json.dumps({k: result[k] for k in ("count", "admit", "observe", "reject", "staged")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
