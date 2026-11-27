"""15m/1h OHLCV 覆盖率与行情数据（GeckoTerminal public API）。

网络通过 http_get_json 注入；只做读取和计数，不插值。
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request

GT = "https://api.geckoterminal.com/api/v2"
UA = "lp-enrich/1.0"
NETWORK = {"x-layer": "x-layer", "xlayer": "x-layer", "eth": "eth", "ethereum": "eth"}


def _http_get_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(4 * 1024 * 1024 + 1).decode("utf-8"))


def _network(chain):
    c = (chain or "").lower()
    return NETWORK.get(c, c)


_CACHE = {}


def fetch_ohlcv(pool, chain, aggregate=15, days=14, now=None, http_get_json=None, max_pages=6):
    """拉最近 N 天 OHLCV，返回按 ts 升序的 dict 列表。

    GeckoTerminal 的 ohlcv_list 是 [ts, open, high, low, close, volume]；
    分页用 before_timestamp=当前最老一条。失败返回 None，不返回半截。
    60s 内同参数缓存，避免 coverage + regime 连续触发 429。
    """
    if not pool:
        return None
    cache_key = None if http_get_json is not None else (pool.lower(), str(chain).lower(), int(aggregate), int(days), int(now or 0))
    if cache_key:
        hit = _CACHE.get(cache_key)
        if hit and time.time() - hit[0] < 60:
            return hit[1]
    get = http_get_json or _http_get_json
    end = int(now if now is not None else time.time())
    start = end - int(days * 86400)
    before = end
    rows = {}
    try:
        for _ in range(max_pages):
            q = urllib.parse.urlencode({"aggregate": aggregate, "limit": 1000, "before_timestamp": before})
            url = f"{GT}/networks/{_network(chain)}/pools/{pool}/ohlcv/minute?{q}"
            for attempt in range(3):
                try:
                    data = get(url)
                    break
                except Exception:
                    if attempt == 2:
                        raise
                    time.sleep(2 * (attempt + 1))
            arr = (((data or {}).get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
            if not arr:
                break
            oldest = None
            for item in arr:
                try:
                    ts = int(item[0])
                    o, h, l, c, v = (float(x) for x in item[1:6])
                except (TypeError, ValueError, IndexError):
                    continue
                if start <= ts <= end:
                    rows[ts] = {"ts": ts, "open": o, "high": h, "low": l, "close": c, "volume": v}
                oldest = ts if oldest is None else min(oldest, ts)
            if oldest is None or oldest <= start or len(arr) < 2:
                break
            before = oldest
    except Exception:
        return None
    bars = [rows[k] for k in sorted(rows)]
    if cache_key:
        _CACHE[cache_key] = (time.time(), bars)
    return bars


def coverage(pool, chain, aggregate=15, days=14, now=None, http_get_json=None,
             market_hours="24_7"):
    """返回覆盖率。

    crypto 按 24/7 算；美股 LP 按 6.5h/交易日、5/7 天折算，避免把休市算成缺失。
    这只影响 expected，不改变 observed，也不插值。
    """
    bars = fetch_ohlcv(pool, chain, aggregate=aggregate, days=days, now=now, http_get_json=http_get_json)
    if bars is None:
        return None
    fraction = 1.0
    if str(market_hours).lower() in ("us_equity", "us-equity"):
        fraction = (6.5 / 24.0) * (5.0 / 7.0)
    expected = max(1, int(days * 86400 / (aggregate * 60) * fraction))
    observed = len(bars)
    return {
        "observed_bars": observed,
        "expected_bars": expected,
        "coverage": round(min(1.0, observed / expected), 4) if expected else 0.0,
        "first_ts": bars[0]["ts"] if bars else None,
        "last_ts": bars[-1]["ts"] if bars else None,
        "missing_bars": max(0, expected - observed),
        "aggregate_min": aggregate,
        "days": days,
        "market_hours": market_hours,
        "expected_fraction": round(fraction, 4),
        "source": "geckoterminal",
    }
