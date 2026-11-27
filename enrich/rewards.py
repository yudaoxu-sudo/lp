"""平台奖励归一化。

奖励可以来自平台活动/交易赛/LP 激励；本模块只做字段校验和类型标准化，
不判断活动真伪。points 不折算成 USD。
"""

from __future__ import annotations

import math

TYPES = ("usd", "token", "points")


def _num(value):
    if isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) and out >= 0 else None


def normalize_reward(raw):
    if not isinstance(raw, dict):
        return None
    rtype = str(raw.get("type") or "").lower()
    if rtype not in TYPES:
        return None
    apr = _num(raw.get("apr_pct"))
    if apr is None:
        return None
    out = {
        "apr_pct": apr,
        "type": rtype,
        "token": (str(raw.get("token") or "").strip() or None),
        "expiry_days": _num(raw.get("expiry_days")),
        "lock_days": _num(raw.get("lock_days")),
        "source_url": (str(raw.get("source_url") or "").strip() or None),
        "label": (str(raw.get("label") or "").strip() or None),
    }
    if rtype == "token" and not out["token"]:
        out["token"] = None
    return out
