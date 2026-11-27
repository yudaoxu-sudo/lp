"""资产类别分类：meme / alpha / stock / major / incentive。

优先使用显式字段；没有显式字段才用启发式，并返回 confidence。
不把“看起来像股票”直接当股票，避免同名/假币。
"""

from __future__ import annotations

from enrich.security import core

CATEGORIES = ("meme", "alpha", "stock", "major", "incentive")
STOCK_SYMBOLS = {
    "AAPLX", "TSLAX", "NVDAX", "MSFTX", "AMZNX", "GOOGLX", "METAx".upper(),
    "SPYX", "QQQX", "COINX", "MSTRX", "HOODX", "PLTRX", "CRCLX",
}
STOCK_WORDS = ("stock", "equity", "tokenized stock", "xstock")


def classify_category(candidate):
    """返回 {category, confidence, reasons}。"""
    if not isinstance(candidate, dict):
        return {"category": "alpha", "confidence": 0.0, "reasons": ["not_a_dict"]}
    explicit = str(candidate.get("category") or "").lower()
    if explicit in CATEGORIES:
        return {"category": explicit, "confidence": 1.0, "reasons": ["explicit"]}

    symbol = str(candidate.get("symbol") or "").strip().upper()
    name = str(candidate.get("name") or "").lower()
    chain = core.norm_chain(candidate.get("chain"))
    reasons = []

    if candidate.get("is_stock") or candidate.get("asset_class") == "stock":
        return {"category": "stock", "confidence": 0.95, "reasons": ["is_stock"]}
    if chain in ("x-layer", "xlayer") and (symbol in STOCK_SYMBOLS or any(w in name for w in STOCK_WORDS)):
        return {"category": "stock", "confidence": 0.9, "reasons": ["x_layer_stock_hint"]}

    if symbol in core.STABLES | core.MAJORS:
        return {"category": "major", "confidence": 0.95, "reasons": ["stable_or_major"]}

    if candidate.get("pool_type") == "incentive" or candidate.get("is_incentive"):
        return {"category": "incentive", "confidence": 0.85, "reasons": ["explicit_incentive"]}

    age = candidate.get("age_hours", candidate.get("age_h"))
    try:
        age = float(age) if age is not None else None
    except (TypeError, ValueError):
        age = None
    turnover = candidate.get("turnover")
    try:
        turnover = float(turnover) if turnover is not None else None
    except (TypeError, ValueError):
        turnover = None

    if candidate.get("category_hint") == "meme":
        reasons.append("category_hint_meme")
        return {"category": "meme", "confidence": 0.7, "reasons": reasons}
    if age is not None and age < 30 * 24:
        reasons.append("age_lt_30d")
        return {"category": "meme", "confidence": 0.65, "reasons": reasons}
    if turnover is not None and turnover >= 10:
        reasons.append("turnover_ge_10")
        return {"category": "meme", "confidence": 0.6, "reasons": reasons}

    reasons.append("default_alpha")
    return {"category": "alpha", "confidence": 0.5, "reasons": reasons}
