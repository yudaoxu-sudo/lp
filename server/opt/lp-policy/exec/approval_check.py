#!/usr/bin/env python3
"""授权查询 + 缓存（只读）。"""
from __future__ import annotations

import json
import subprocess

from exec.approval_cache import get as cache_get, put as cache_put


def _run(cmd, runner=None):
    if runner is not None:
        return runner(cmd)
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if p.returncode != 0:
        return {"ok": False, "error": (p.stderr or p.stdout or "check failed")[:500]}
    try:
        return json.loads(p.stdout)
    except ValueError:
        return {"ok": False, "error": (p.stdout or "")[:500]}


def check(chain, address, token, spender=None, cache=None, ttl=300, now=None, runner=None):
    """返回 {ok, allowance, spender, cached}；失败不伪造。"""
    cached, fresh = cache_get(cache or {}, chain, address, token, spender or "", now=now, ttl=ttl)
    if fresh:
        return {"ok": True, "allowance": cached, "spender": spender, "cached": True}
    cmd = ["onchainos", "swap", "check-approvals", "--chain", chain,
           "--address", address, "--token", token]
    if spender:
        cmd += ["--spender", spender]
    raw = _run(cmd, runner=runner)
    if not raw.get("ok"):
        return {"ok": False, "error": raw.get("error"), "cached": False}
    data = raw.get("data") or []
    if not data:
        return {"ok": False, "error": "empty_approval", "cached": False}
    d = data[0]
    toks = d.get("tokens") or []
    if not toks:
        return {"ok": False, "error": "no_token_allowance", "cached": False}
    try:
        allowance = int(toks[0].get("spendable") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_allowance", "cached": False}
    sp = d.get("spender") or spender or ""
    cache = cache or {}
    cache = cache_put(cache, chain, address, token, sp, allowance, now=now)
    if not spender:
        cache = cache_put(cache, chain, address, token, "", allowance, now=now)
    return {"ok": True, "allowance": allowance, "spender": sp,
            "cached": False, "cache": cache}
