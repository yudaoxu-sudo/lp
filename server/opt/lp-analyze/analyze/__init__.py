"""LP 标的分析：DexScreener 池子 + GoPlus 安全 + 卖出滑点/建议仓位。只用标准库。"""
from .core import (HttpError, analyze, fetch_pairs, fetch_security, http_get_json, rpc_call,
                   pool_metrics, security_summary, sell_slippage, max_usd_for_slippage, suggest, summary)

__all__ = ["HttpError", "analyze", "fetch_pairs", "fetch_security", "http_get_json", "rpc_call",
           "pool_metrics", "security_summary", "sell_slippage", "max_usd_for_slippage", "suggest", "summary"]
