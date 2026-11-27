"""Point-in-time 行情分类：只用当前及以前 bar，不读取未来窗口。

输入 1h bars（升序），按最近 7 天收益 + 波动 + 方向性效率分类。
标签是“当前状态”，不是未来收益；用于策略路由，不宣称预测准确率。

注意：本地 67 池 walk-forward 验证里，这个简单分类器准确率低于多数类基线，
不要单独用它自动切换策略；见 enrich/walkforward.py。
"""

from __future__ import annotations

import math
import statistics

LABELS = ("pump", "up", "chop", "down", "slow")


def _returns(closes):
    return [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes)) if closes[i - 1] > 0 and closes[i] > 0]


def classify(bars, min_bars=168):
    """bars: [{ts, close, volume}] 或 [(ts, close, volume)] 升序。

    返回 {regime, confidence, features, point_in_time: True}；数据不足返回 unknown。
    """
    rows = []
    for b in bars or []:
        try:
            if isinstance(b, dict):
                rows.append((int(b["ts"]), float(b["close"]), float(b.get("volume") or 0)))
            else:
                rows.append((int(b[0]), float(b[1]), float(b[2] if len(b) > 2 else 0)))
        except (KeyError, TypeError, ValueError, IndexError):
            continue
    rows.sort(key=lambda x: x[0])
    if len(rows) < min_bars + 1:
        return {"regime": "unknown", "confidence": 0.0, "point_in_time": True,
                "features": {"bars": len(rows), "min_bars": min_bars}}

    closes = [r[1] for r in rows]
    vols = [r[2] for r in rows]
    rets = _returns(closes[-min_bars - 1:])
    if len(rets) < 2:
        return {"regime": "unknown", "confidence": 0.0, "point_in_time": True,
                "features": {"bars": len(rows)}}

    ret7 = closes[-1] / closes[-min_bars - 1] - 1.0
    ret30 = closes[-1] / closes[-min(721, len(closes))] - 1.0
    vol = statistics.pstdev(rets) * math.sqrt(min_bars)
    path = sum(abs(x) for x in rets)
    eff = abs(sum(rets)) / path if path > 0 else 0.0
    recent_vol = sum(vols[-24:]) / max(1, len(vols[-24:]))
    base_vol = sum(vols[-min_bars:]) / max(1, len(vols[-min_bars:]))
    vol_trend = recent_vol / base_vol if base_vol > 0 else 1.0

    if ret7 >= 0.20:
        label = "pump"
    elif ret7 >= 0.05:
        label = "up"
    elif ret7 > -0.05:
        label = "chop"
    elif ret7 > -0.20:
        label = "down"
    else:
        label = "slow"

    # 置信度：方向幅度 + 方向效率；不把高波动本身当高置信。
    conf = min(1.0, abs(ret7) / 0.20) * (0.5 + 0.5 * eff)
    return {
        "regime": label,
        "confidence": round(conf, 3),
        "point_in_time": True,
        "features": {
            "bars": len(rows),
            "ret_7d": round(ret7, 4),
            "ret_30d": round(ret30, 4),
            "realized_vol_7d": round(vol, 4),
            "directional_efficiency": round(eff, 3),
            "volume_trend_24h_vs_7d": round(vol_trend, 3),
        },
    }
