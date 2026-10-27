#!/usr/bin/env python3
"""授权缓存（只读辅助）。

目的：减少每次撤池/卖币都查本地+RPC 授权。
缓存条目带 TTL；过期/不存在才需要重新查。
"""
from __future__ import annotations

import json
import os
import tempfile
import time


def _key(chain, owner, token, spender):
    return "|".join(str(x).lower() for x in (chain, owner, token, spender))


def get(cache, chain, owner, token, spender, now=None, ttl=300):
    """返回 (allowance, fresh)。"""
    now = time.time() if now is None else float(now)
    e = (cache or {}).get(_key(chain, owner, token, spender))
    if not isinstance(e, dict):
        return None, False
    try:
        ts = float(e.get("at", 0))
        amount = int(e.get("allowance", 0))
    except (TypeError, ValueError):
        return None, False
    return amount, (now - ts) <= float(ttl)


def put(cache, chain, owner, token, spender, allowance, now=None):
    now = time.time() if now is None else float(now)
    cache = dict(cache or {})
    cache[_key(chain, owner, token, spender)] = {"allowance": int(allowance), "at": float(now)}
    return cache


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save(path, cache):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".approval.", suffix=".tmp", dir=os.path.dirname(os.path.abspath(path)) or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
