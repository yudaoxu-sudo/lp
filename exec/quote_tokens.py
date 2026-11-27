#!/usr/bin/env python3
"""按链解析 quote token（本地配置，不猜地址）。"""
from __future__ import annotations

import json
import os

DEFAULT = {
    "bsc": {"symbol": "USDT", "token": "0x55d398326f99059ff775485246999027b3197955"},
    "base": {"symbol": "USDC", "token": "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"},
    "xlayer": {"symbol": "USDG", "token": "0x4ae46a509f6b1d9056937ba4500cb143933d2dc8"},
}
PATH = os.environ.get("LP_QUOTE_TOKENS", "/etc/lp-policy/quote-tokens.json")


def load(path=None):
    out = dict(DEFAULT)
    p = path or PATH
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            for k, v in d.items():
                if isinstance(v, dict) and v.get("token"):
                    out[str(k).lower()] = {"symbol": v.get("symbol") or "USDT", "token": v["token"]}
    except (OSError, ValueError):
        pass
    return out


def get(chain, path=None):
    return load(path).get(str(chain).lower())
