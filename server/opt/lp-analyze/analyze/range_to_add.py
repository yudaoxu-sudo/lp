# analyze/range_to_add.py

"""连接区间建议与加池预览；不签名、不发送交易。

preview 返回 ok=False 或缺少明确的 ok=True 时抛出 ValueError。
RPC 优先使用对应链的环境变量，其次使用 RPC_URL。
BSC 未配置环境变量时使用默认公共 RPC。
"""

import json
import math
import os

from analyze import add_preview, range_advisor


DEFAULT_BSC_RPC = "https://bsc-dataseed.binance.org/"

CHAIN_ALIASES = {
    "ethereum": "eth",
    "polygon_pos": "polygon",
    "avalanche": "avax",
}

RPC_ENV_NAMES = {
    "bsc": ("BSC_RPC_URL",),
    "eth": ("ETH_RPC_URL", "ETHEREUM_RPC_URL"),
    "base": ("BASE_RPC_URL",),
    "arbitrum": ("ARBITRUM_RPC_URL",),
    "optimism": ("OPTIMISM_RPC_URL",),
    "polygon": ("POLYGON_RPC_URL",),
    "avax": ("AVAX_RPC_URL", "AVALANCHE_RPC_URL"),
}

DEX_ALIASES = {
    "pancake": "pancake",
    "pancakeswap": "pancake",
    "pancake-v3": "pancake",
    "pancakeswap-v3": "pancake",
    "pancakeswap-v3-bsc": "pancake",
    "uniswap": "uniswap",
    "uniswap-v3": "uniswap",
    "uniswap-v3-bsc": "uniswap",
}


def _resolve_rpc(chain):
    if not isinstance(chain, str) or not chain.strip():
        raise ValueError("chain 必须是非空字符串")

    normalized = chain.strip().lower()
    normalized = CHAIN_ALIASES.get(normalized, normalized)

    names = RPC_ENV_NAMES.get(
        normalized,
        (normalized.upper().replace("-", "_") + "_RPC_URL",),
    )

    for name in names + ("RPC_URL",):
        value = os.environ.get(name, "").strip()
        if value:
            return value

    if normalized == "bsc":
        return DEFAULT_BSC_RPC

    raise ValueError("缺少 RPC 配置：请设置 " + names[0])


def _resolve_dex(value):
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower().replace("_", "-")
    return DEX_ALIASES.get(normalized)


def _merge_warnings(*values):
    result = []
    seen = set()

    def append(value):
        if value is None:
            return

        if isinstance(value, (list, tuple)):
            for item in value:
                append(item)
            return

        if isinstance(value, str):
            text = value.strip()
        else:
            text = json.dumps(
                value,
                ensure_ascii=False,
                sort_keys=True,
                allow_nan=False,
            )

        if text and text not in seen:
            seen.add(text)
            result.append(text)

    for value in values:
        append(value)

    return result


def plan_add(
    token,
    amount_usd,
    wallet,
    chain="bsc",
    pool=None,
    holding_days=7,
    target_prob=0.75,
    risk="balanced",
    slippage_bps=50,
):
    """生成区间及完整加池预览；预览失败时抛出 ValueError。"""
    if isinstance(amount_usd, bool):
        raise ValueError("amount_usd 必须是有限正数")

    try:
        amount = float(amount_usd)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("amount_usd 必须是有限正数") from exc

    if not math.isfinite(amount) or amount <= 0:
        raise ValueError("amount_usd 必须是有限正数")

    if (
        isinstance(slippage_bps, bool)
        or not isinstance(slippage_bps, int)
        or not 0 <= slippage_bps < 10000
    ):
        raise ValueError("slippage_bps 必须是 0～9999 的整数")

    advice = range_advisor.advise_range(
        token,
        amount,
        chain=chain,
        pool_address=pool,
        holding_days=holding_days,
        target_prob=target_prob,
        risk=risk,
    )

    if not isinstance(advice, dict):
        raise ValueError("区间建议返回格式无效")

    pool_info = advice.get("pool")
    recommended = advice.get("recommended")
    if not isinstance(pool_info, dict) or not isinstance(recommended, dict):
        raise ValueError("区间建议缺少 pool 或 recommended")

    tick_lower = recommended.get("tick_lower")
    tick_upper = recommended.get("tick_upper")

    if tick_lower is None or tick_upper is None:
        raise ValueError("无法确定 tick：缺少 tickSpacing 或池子不支持")

    if (
        isinstance(tick_lower, bool)
        or isinstance(tick_upper, bool)
        or not isinstance(tick_lower, int)
        or not isinstance(tick_upper, int)
        or not -887272 <= tick_lower < tick_upper <= 887272
    ):
        raise ValueError("tick 必须是有效且递增的 V3 整数区间")

    selected_pool = pool_info.get("address")
    if not isinstance(selected_pool, str) or not selected_pool.strip():
        raise ValueError("区间建议缺少池地址")

    # 在调用预览前检查所需指标，避免拿到不完整的区间结果。
    metrics = (
        "width_pct",
        "apr",
        "out_of_range_prob",
        "il_at_boundary",
    )
    if any(key not in recommended for key in metrics):
        raise ValueError("区间建议缺少必要指标")

    range_result = {
        "pool": selected_pool,
        "tick_lower": tick_lower,
        "tick_upper": tick_upper,
    }
    for key in metrics:
        range_result[key] = recommended[key]

    preview_kwargs = {
        "slippage_bps": slippage_bps,
        "rpc": _resolve_rpc(chain),
    }
    dex = _resolve_dex(pool_info.get("dex"))
    if dex is not None:
        preview_kwargs["dex"] = dex

    preview_result = add_preview.preview(
        selected_pool,
        amount,
        tick_lower,
        tick_upper,
        wallet,
        **preview_kwargs
    )

    if (
        not isinstance(preview_result, dict)
        or preview_result.get("ok") is not True
    ):
        raise ValueError("加池预览失败：preview.ok 不为 True")

    warnings = _merge_warnings(
        advice.get("warnings"),
        preview_result.get("note"),
        preview_result.get("notes"),
        preview_result.get("warning"),
        preview_result.get("warnings"),
    )

    result = {
        "ok": True,
        "range": range_result,
        "preview": preview_result,
        "warnings": warnings,
    }

    try:
        json.dumps(result, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("编排结果无法严格 JSON 序列化") from exc

    return result
