"""只读 LP 区间建议；Python 3.9+，仅使用标准库。

价格口径：
- current_price、lower、upper：另一种池内代币 / 输入代币。
- 例如输入 MEME、池子为 MEME/USDT，价格单位就是 USDT/MEME。
- tick 使用 token1 原始单位 / token0 原始单位，包含 decimals 和方向换算。
- 缺少 decimals、tickSpacing 或可信的 V3 排序规则时，tick 返回 None。

输出口径：
- width_pct = (upper - lower) / current_price * 100。
- apr、out_of_range_prob、il_at_boundary 使用小数，不是百分数。
- out_of_range_prob 是持有期末离区概率，不是期间首次离区概率。
- il_at_boundary 是两个边界相对持币策略损失的较大值。
- net_score 严格使用需求中的公式，仅为启发式排序，不是收益预测。
"""

import json
import math
import statistics
import urllib.error
import urllib.parse
import urllib.request


GT_ROOT = "https://api.geckoterminal.com/api/v2"
DEX_ROOT = "https://api.dexscreener.com"

REQUEST_TIMEOUT = 10
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_POOL_PAGES = 3

DEFAULT_SIGMA_DAILY = 0.05
MIN_SIGMA_DAILY = 0.0001
MIN_HOURLY_RETURNS = 24

LOG_TICK = math.log(1.0001)
LOG_10 = math.log(10.0)
MIN_TICK = -887272
MAX_TICK = 887272

MIN_LOG_HALF_WIDTH = 0.0001
MAX_LOG_HALF_WIDTH = 4.0
STABLE_BASE_LOG_CAP = 0.005

NORMAL = statistics.NormalDist()

# risk 控制集中度收益近似的上限，不改变指定的基础宽度公式。
CONCENTRATION_CAPS = {
    "conservative": 3.0,
    "balanced": 8.0,
    "aggressive": 20.0,
}

# 非实时情景假设：一次完整进出的总 gas 美元成本，不是网络报价。
GAS_USD_ASSUMPTIONS = {
    "bsc": 0.50,
    "eth": 10.00,
    "base": 0.20,
    "arbitrum": 0.30,
    "optimism": 0.20,
    "polygon_pos": 0.10,
    "avax": 0.50,
}

# GeckoTerminal network ID、DexScreener chain ID。
CHAIN_IDS = {
    "bsc": ("bsc", "bsc"),
    "eth": ("eth", "ethereum"),
    "ethereum": ("eth", "ethereum"),
    "base": ("base", "base"),
    "arbitrum": ("arbitrum", "arbitrum"),
    "optimism": ("optimism", "optimism"),
    "polygon": ("polygon_pos", "polygon"),
    "polygon_pos": ("polygon_pos", "polygon"),
    "avax": ("avax", "avalanche"),
    "avalanche": ("avax", "avalanche"),
}

# 仅用地址识别，避免仅凭 USDT/USDC 名称将假币识别成稳定币。
# 这是需维护的本地允许名单，不代表发行方、储备或价格保证。
USD_STABLE_ADDRESSES = {
    "bsc": frozenset({
        "0x55d398326f99059ff775485246999027b3197955",
        "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d",
        "0x1af3f329e8be154074d8769d1ffa4ee058b1dbc3",
    }),
    "eth": frozenset({
        "0xdac17f958d2ee523a2206206994597c13d831ec7",
        "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
        "0x6b175474e89094c44da98b954eedeac495271d0f",
    }),
}


class DataUnavailableError(RuntimeError):
    """无法取得足够可信的池子和当前价格数据。"""


def _warn(warnings, message):
    if message not in warnings:
        warnings.append(message)


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _number(value, default=None):
    if isinstance(value, bool):
        return default
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default


def _integer(value, minimum, maximum):
    number = _number(value)
    if (
        number is None
        or not number.is_integer()
        or number < minimum
        or number > maximum
    ):
        return None
    return int(number)


def _address(value):
    if not isinstance(value, str):
        raise ValueError("地址必须是字符串")
    value = value.strip().lower()
    if len(value) != 42 or not value.startswith("0x"):
        raise ValueError("只支持 20 字节 EVM 地址")
    if any(char not in "0123456789abcdef" for char in value[2:]):
        raise ValueError("地址包含非十六进制字符")
    return value


def _address_from_id(value):
    return str(value).rsplit("_", 1)[-1]


def _positive_input(value, name):
    result = _number(value)
    if result is None or result <= 0:
        raise ValueError(name + " 必须是有限正数")
    return result


def _get_json(url):
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "LPRangeAdvisor/1.0",
        },
    )
    with urllib.request.urlopen(
        request, timeout=REQUEST_TIMEOUT
    ) as response:
        body = response.read(MAX_RESPONSE_BYTES + 1)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError("API 响应超过大小限制")
    return json.loads(body.decode("utf-8"))


def _relation_id(record, name):
    relationships = _mapping(record.get("relationships"))
    relationship = _mapping(relationships.get(name))
    return _mapping(relationship.get("data")).get("id", "")


def _fee_from_metadata(attributes, text):
    percentage = _number(attributes.get("fee_percentage"))
    if percentage is not None and 0 < percentage <= 10:
        return percentage / 100.0, False

    for word in str(text).split():
        word = word.strip("(),[]")
        if word.endswith("%"):
            percentage = _number(word[:-1])
            if percentage is not None and 0 < percentage <= 10:
                return percentage / 100.0, False

    return 0.0025, True


def _v3_family(dex, labels):
    description = (str(dex) + " " + " ".join(labels)).lower()
    description = description.replace("_", "-")
    if "v4" in description or "v2" in description:
        return None
    if "pancake" in description:
        return "pancake"
    if "uniswap" in description:
        return "uniswap"
    return None


def _tick_spacing(family, fee, assumed_fee, explicit):
    spacing = _integer(explicit, 1, 32767)
    if spacing is not None:
        return spacing

    mapping = {
        "pancake": {100: 1, 500: 10, 2500: 50, 3000: 60, 10000: 200},
        "uniswap": {100: 1, 500: 10, 2500: 50, 3000: 60, 10000: 200},
    }
    tier = int(round(fee * 1_000_000))
    return mapping.get(family, {}).get(tier)


def _gt_token(token_id, included):
    record = _mapping(included.get(token_id))
    attributes = _mapping(record.get("attributes"))
    address = attributes.get("address") or _address_from_id(token_id)
    return {
        "address": _address(address),
        "symbol": str(attributes.get("symbol") or "?"),
        "decimals": _integer(attributes.get("decimals"), 0, 255),
    }


def _build_pool(
    address,
    chain,
    source,
    dex,
    labels,
    base,
    quote,
    target,
    tvl,
    volume,
    base_in_quote,
    base_usd,
    quote_usd,
    fee,
    assumed_fee,
    explicit_spacing,
):
    address = _address(address)
    tvl = _number(tvl)
    volume = _number(volume, 0.0)
    ratio = _number(base_in_quote)

    if target not in (base["address"], quote["address"]):
        return None
    if tvl is None or tvl <= 0 or volume < 0:
        return None
    if not math.isfinite(volume / tvl):
        return None

    description = (dex + " " + " ".join(labels)).lower()
    if "v2" in description and "v3" not in description:
        return None

    if ratio is None or ratio <= 0:
        if base_usd and quote_usd:
            ratio = base_usd / quote_usd
        else:
            return None
    if not math.isfinite(ratio) or ratio <= 0:
        return None

    base_is_target = target == base["address"]
    price = ratio if base_is_target else 1.0 / ratio
    if not math.isfinite(price) or not 1e-100 <= price <= 1e100:
        return None

    family = _v3_family(dex, labels)
    spacing = _tick_spacing(
        family, fee, assumed_fee, explicit_spacing
    )
    token0, token1 = sorted(
        (base, quote), key=lambda token: int(token["address"], 16)
    )
    other = quote if base_is_target else base
    target_token = base if base_is_target else quote
    warnings = []
    for token in (token0, token1):
        if token.get("decimals") is None:
            token["decimals"] = 18
            _warn(
                warnings,
                "DexScreener 未提供 {} decimals，按 18 推断；tick 需链上复核。".format(
                    token.get("symbol") or token.get("address")
                ),
            )

    if assumed_fee:
        _warn(warnings, "fee 未知：按 0.25% 估算，需核实真实费率。")
    if assumed_fee and spacing is not None:
        _warn(warnings, "tickSpacing 按费率和 DEX 规则推断，未链上验证。")

    _warn(
        warnings,
        "池子顺序及 tickSpacing 来自公开元数据/费率规则，未做链上验证。",
    )

    known_stables = USD_STABLE_ADDRESSES.get(chain, frozenset())
    stable_addresses = (
        base["address"] in known_stables
        and quote["address"] in known_stables
    )
    stable = False
    if stable_addresses:
        if (
            base_usd is not None
            and quote_usd is not None
            and 0.98 <= base_usd <= 1.02
            and 0.98 <= quote_usd <= 1.02
        ):
            stable = True
        else:
            _warn(
                warnings,
                "稳定币价格缺失或疑似脱锚：不启用强制窄区间。",
            )

    return {
        "address": address,
        "chain": chain,
        "source": source,
        "dex": dex,
        "tvl_usd": tvl,
        "volume_24h_usd": volume,
        "volume_tvl_ratio": volume / tvl,
        "fee": fee,
        "fee_assumed": assumed_fee,
        "tick_spacing": spacing,
        "token0": token0,
        "token1": token1,
        "target_token": target,
        "price_quote_token": other["address"],
        "price_unit": other["symbol"] + "/" + target_token["symbol"],
        "current_price_usd": base_usd if base_is_target else quote_usd,
        "stable_pair": stable,
        "_price": price,
        "_family": family,
        "_target_is_token0": target == token0["address"],
        "_warnings": warnings,
    }


def _normalise_gt(record, included, chain, target):
    record = _mapping(record)
    attributes = _mapping(record.get("attributes"))

    try:
        base = _gt_token(_relation_id(record, "base_token"), included)
        quote = _gt_token(_relation_id(record, "quote_token"), included)
        dex = str(_relation_id(record, "dex"))
        name = str(attributes.get("name") or "")
        fee, assumed = _fee_from_metadata(attributes, name)

        return _build_pool(
            address=(
                attributes.get("address")
                or _address_from_id(record.get("id", ""))
            ),
            chain=chain,
            source="geckoterminal",
            dex=dex,
            labels=[],
            base=base,
            quote=quote,
            target=target,
            tvl=attributes.get("reserve_in_usd"),
            volume=_mapping(
                attributes.get("volume_usd")
            ).get("h24"),
            base_in_quote=attributes.get(
                "base_token_price_quote_token"
            ),
            base_usd=_number(attributes.get("base_token_price_usd")),
            quote_usd=_number(attributes.get("quote_token_price_usd")),
            fee=fee,
            assumed_fee=assumed,
            explicit_spacing=attributes.get("tick_spacing"),
        )
    except (ValueError, OverflowError):
        return None


def _gt_pools(chain, target, pool_address, warnings):
    pools = []

    for page in range(1, MAX_POOL_PAGES + 1):
        if pool_address:
            path = "/networks/{}/pools/{}".format(chain, pool_address)
        else:
            path = "/networks/{}/tokens/{}/pools".format(chain, target)

        query = {"include": "base_token,quote_token,dex"}
        if not pool_address:
            query["page"] = page

        url = GT_ROOT + path + "?" + urllib.parse.urlencode(query)
        payload = _mapping(_get_json(url))
        data = payload.get("data")

        if isinstance(data, dict):
            records = [data]
        elif isinstance(data, list):
            records = data
        else:
            records = []

        included = {
            item.get("id"): item
            for item in payload.get("included", [])
            if isinstance(item, dict)
        }

        for record in records:
            pool = _normalise_gt(record, included, chain, target)
            if pool and (
                pool_address is None or pool["address"] == pool_address
            ):
                pools.append(pool)

        if pool_address or len(records) < 20:
            break
        if page == MAX_POOL_PAGES:
            _warn(
                warnings,
                "选池仅覆盖 GeckoTerminal 前三页，不保证全市场最大 TVL。",
            )

    return pools


def _dex_token(record):
    record = _mapping(record)
    return {
        "address": _address(record.get("address")),
        "symbol": str(record.get("symbol") or "?"),
        # DexScreener 通常不提供 decimals，不能默认填 18。
        "decimals": _integer(record.get("decimals"), 0, 255),
    }


def _dex_pools(chain, dex_chain, target, pool_address):
    if pool_address:
        url = "{}/latest/dex/pairs/{}/{}".format(
            DEX_ROOT, dex_chain, pool_address
        )
        payload = _get_json(url)
        records = _mapping(payload).get("pairs") or []
    else:
        url = "{}/token-pairs/v1/{}/{}".format(
            DEX_ROOT, dex_chain, target
        )
        records = _get_json(url)

    if not isinstance(records, list):
        return []

    pools = []
    for record in records:
        if not isinstance(record, dict):
            continue
        if record.get("chainId", dex_chain) != dex_chain:
            continue

        try:
            base = _dex_token(record.get("baseToken"))
            quote = _dex_token(record.get("quoteToken"))
            labels = record.get("labels") or []
            labels = [str(label) for label in labels]
            fee, assumed = _fee_from_metadata(
                record, " ".join(labels)
            )
            ratio = _number(record.get("priceNative"))
            base_usd = _number(record.get("priceUsd"))
            quote_usd = (
                base_usd / ratio
                if base_usd and ratio and ratio > 0
                else None
            )
            pool = _build_pool(
                address=record.get("pairAddress"),
                chain=chain,
                source="dexscreener",
                dex=str(record.get("dexId") or ""),
                labels=labels,
                base=base,
                quote=quote,
                target=target,
                tvl=_mapping(record.get("liquidity")).get("usd"),
                volume=_mapping(record.get("volume")).get("h24"),
                base_in_quote=ratio,
                base_usd=base_usd,
                quote_usd=quote_usd,
                fee=fee,
                assumed_fee=assumed,
                explicit_spacing=record.get("tickSpacing"),
            )
            if pool and (
                pool_address is None or pool["address"] == pool_address
            ):
                pools.append(pool)
        except (ValueError, OverflowError):
            continue

    return pools


def _preferred_fee(pool):
    return (
        math.isclose(pool["fee"], 0.0025, abs_tol=1e-10)
        or math.isclose(pool["fee"], 0.01, abs_tol=1e-10)
    )


def _select_pool(pools, warnings):
    # 先排除明显异常的换手率；无合格池时保留分析，但明确警告。
    reasonable = [
        pool for pool in pools
        if 0.01 <= pool["volume_tvl_ratio"] <= 10.0
    ]
    candidates = reasonable or pools

    if not reasonable:
        _warn(
            warnings,
            "所有候选池 volume/TVL 均超出 0.01–10 的启发式范围；"
            "可能缺乏交易、存在刷量或数据异常。",
        )

    largest_tvl = max(pool["tvl_usd"] for pool in candidates)

    # TVL 优先：只在最大 TVL 的 80% 以上候选中优先 0.25% / 1%。
    similar_depth = [
        pool for pool in candidates
        if pool["tvl_usd"] >= largest_tvl * 0.8
    ]
    preferred = [pool for pool in similar_depth if _preferred_fee(pool)]

    return max(
        preferred or candidates,
        key=lambda pool: (pool["tvl_usd"], pool["address"]),
    )


def _sigma_daily(pool, warnings):
    # token 计价返回 base/quote 的人类可读价格。
    # 查询另一侧代币时 log return 取反，标准差不变。
    query = urllib.parse.urlencode({
        "aggregate": 1,
        "limit": 170,
        "currency": "token",
        "token": "base",
        "include_empty_intervals": "false",
    })
    url = "{}/networks/{}/pools/{}/ohlcv/hour?{}".format(
        GT_ROOT, pool["chain"], pool["address"], query
    )

    try:
        payload = _mapping(_get_json(url))
        attributes = _mapping(_mapping(payload.get("data")).get("attributes"))
        rows = attributes.get("ohlcv_list") or []
        closes = {}

        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) < 5:
                continue
            timestamp = _number(row[0])
            close = _number(row[4])
            if timestamp is None or close is None or timestamp < 0 or close <= 0:
                continue
            closes[int(timestamp)] = close

        # 丢弃最新一根，避免使用尚未收盘的小时线。
        bars = sorted(closes.items())[:-1]
        if bars:
            cutoff = bars[-1][0] - 7 * 24 * 3600
            bars = [bar for bar in bars if bar[0] >= cutoff][-169:]

        returns = []
        for previous, current in zip(bars, bars[1:]):
            if current[0] - previous[0] != 3600:
                continue
            returns.append(math.log(current[1]) - math.log(previous[1]))

        if len(returns) < MIN_HOURLY_RETURNS:
            raise ValueError("有效连续小时收益率不足")

        if len(returns) < 168:
            _warn(
                warnings,
                "OHLCV 不足完整 7 天或存在缺口：使用 {} 个小时收益率。".format(
                    len(returns)
                ),
            )

        sigma = statistics.stdev(returns) * math.sqrt(24.0)
        if not math.isfinite(sigma):
            raise ValueError("波动率不是有限值")
        if sigma < MIN_SIGMA_DAILY:
            sigma = MIN_SIGMA_DAILY
            _warn(warnings, "收益率过于平坦：sigma_daily 使用 0.0001 下限。")
        return sigma

    except (OSError, ValueError, OverflowError):
        _warn(
            warnings,
            "没有可用 OHLCV 或样本不足：sigma_daily 使用 0.05/day 兜底；"
            "不能将其视为新池真实风险。",
        )
        return DEFAULT_SIGMA_DAILY


def _aligned_bounds(pool, price, half_width, warnings):
    lower = price * math.exp(-half_width)
    upper = price * math.exp(half_width)

    spacing = pool["tick_spacing"]
    d0 = pool["token0"]["decimals"]
    d1 = pool["token1"]["decimals"]

    if (
        pool["_family"] is None
        or spacing is None
        or d0 is None
        or d1 is None
    ):
        _warn(
            warnings,
            "缺少可靠的 V3 排序规则、decimals 或 tickSpacing："
            "tick 返回 None；价格区间不能直接作为链上参数。",
        )
        return lower, upper, None, None

    decimal_adjustment = (d1 - d0) * LOG_10

    def log_raw(human_price):
        human_log = math.log(human_price)
        return (
            human_log + decimal_adjustment
            if pool["_target_is_token0"]
            else -human_log + decimal_adjustment
        )

    raw_a = log_raw(lower)
    raw_b = log_raw(upper)

    tick_lower = math.floor(
        min(raw_a, raw_b) / LOG_TICK / spacing
    ) * spacing
    tick_upper = math.ceil(
        max(raw_a, raw_b) / LOG_TICK / spacing
    ) * spacing

    minimum_usable = math.ceil(MIN_TICK / spacing) * spacing
    maximum_usable = math.floor(MAX_TICK / spacing) * spacing

    if tick_lower < minimum_usable or tick_upper > maximum_usable:
        _warn(warnings, "区间触及 V3 tick 极限，已按可用范围截断。")

    tick_lower = max(tick_lower, minimum_usable)
    tick_upper = min(tick_upper, maximum_usable)

    def human_price(tick):
        log_price = tick * LOG_TICK - decimal_adjustment
        if not pool["_target_is_token0"]:
            log_price = -log_price
        return math.exp(log_price)

    try:
        aligned_a = human_price(tick_lower)
        aligned_b = human_price(tick_upper)
        aligned_lower = min(aligned_a, aligned_b)
        aligned_upper = max(aligned_a, aligned_b)
    except OverflowError:
        aligned_lower = aligned_upper = 0.0

    if (
        tick_lower >= tick_upper
        or not 0 < aligned_lower < price < aligned_upper
        or not math.isfinite(aligned_upper)
    ):
        _warn(
            warnings,
            "无法生成包含当前价格的合法 tick 区间：tick 返回 None。",
        )
        return lower, upper, None, None

    return aligned_lower, aligned_upper, tick_lower, tick_upper


def _out_of_range_probability(price, lower, upper, sigma, days):
    # 零 log 漂移，与对称 log 宽度公式一致。
    scale = sigma * math.sqrt(days)
    if scale <= 0:
        return 0.0 if lower <= price <= upper else 1.0

    probability_in = (
        NORMAL.cdf(math.log(upper / price) / scale)
        - NORMAL.cdf(math.log(lower / price) / scale)
    )
    return min(1.0, max(0.0, 1.0 - probability_in))


def _v3_boundary_il(price, lower, upper):
    # 令初始价格为 1、流动性 L=1，避免绝对价格量级影响精度。
    a = math.sqrt(lower / price)
    b = math.sqrt(upper / price)

    initial_x = 1.0 - 1.0 / b
    initial_y = 1.0 - a

    lower_price = a * a
    upper_price = b * b

    lp_at_lower = (1.0 / a - 1.0 / b) * lower_price
    lp_at_upper = b - a

    hold_at_lower = initial_x * lower_price + initial_y
    hold_at_upper = initial_x * upper_price + initial_y

    lower_loss = 1.0 - lp_at_lower / hold_at_lower
    upper_loss = 1.0 - lp_at_upper / hold_at_upper

    return min(1.0, max(0.0, lower_loss, upper_loss))


def _candidate(pool, sigma, days, half_width, amount, risk, warnings):
    price = pool["_price"]
    lower, upper, tick_lower, tick_upper = _aligned_bounds(
        pool, price, half_width, warnings
    )

    # 使用 expm1，降低窄区间中 1-exp(x) 的相消误差。
    denominator = -math.expm1(
        0.25 * (math.log(lower) - math.log(upper))
    )
    concentration = min(
        CONCENTRATION_CAPS[risk],
        max(1.0, 1.0 / denominator),
    )

    apr = (
        pool["volume_tvl_ratio"]
        * pool["fee"]
        * 365.0
        * concentration
    )
    probability_out = _out_of_range_probability(
        price, lower, upper, sigma, days
    )
    il = _v3_boundary_il(price, lower, upper)
    gas_fraction = GAS_USD_ASSUMPTIONS[pool["chain"]] / amount

    # 手续费按持有期折算，避免年化 APR 直接和持有期 IL 相加。
    fee_income_fraction = apr * (days / 365.0)
    net_score = (
        fee_income_fraction * (1.0 - probability_out)
        - il * probability_out
        - gas_fraction
    )

    result = {
        "lower": lower,
        "upper": upper,
        "tick_lower": tick_lower,
        "tick_upper": tick_upper,
        "width_pct": (upper - lower) / price * 100.0,
        "apr": apr,
        "out_of_range_prob": probability_out,
        "il_at_boundary": il,
        "fee_income_fraction": fee_income_fraction,
        "net_score": net_score,
    }

    if not all(
        math.isfinite(value)
        for value in result.values()
        if isinstance(value, (int, float))
    ):
        raise DataUnavailableError("数据或输入量级导致非有限计算结果")

    return result


def advise_range(
    token_address,
    amount_usd,
    chain="bsc",
    pool_address=None,
    holding_days=7,
    target_prob=0.75,
    risk="balanced",
):
    """返回可 JSON 序列化的建议；只发起公开 API GET 请求。"""

    target = _address(token_address)
    fixed_pool = _address(pool_address) if pool_address else None
    amount = _positive_input(amount_usd, "amount_usd")
    days = _positive_input(holding_days, "holding_days")
    probability = _number(target_prob)

    if days > 3650:
        raise ValueError("holding_days 不能超过 3650")
    if probability is None or not 0 < probability < 1:
        raise ValueError("target_prob 必须在 0 与 1 之间")
    if risk not in CONCENTRATION_CAPS:
        raise ValueError("risk 必须是 conservative/balanced/aggressive")
    if not isinstance(chain, str) or chain.lower() not in CHAIN_IDS:
        raise ValueError("不支持的 chain")

    gt_chain, dex_chain = CHAIN_IDS[chain.lower()]
    warnings = []

    try:
        pools = _gt_pools(gt_chain, target, fixed_pool, warnings)
    except (OSError, ValueError):
        pools = []
        _warn(warnings, "GeckoTerminal 池数据请求失败。")

    if not pools:
        _warn(warnings, "使用 DexScreener fallback 获取池数据。")
        try:
            pools = _dex_pools(
                gt_chain, dex_chain, target, fixed_pool
            )
        except (OSError, ValueError):
            pools = []

    if not pools:
        raise DataUnavailableError(
            "两个数据源均未提供可用池：请检查网络、地址、TVL 与池类型。"
        )

    pool = _select_pool(pools, warnings)
    for warning in pool["_warnings"]:
        _warn(warnings, warning)

    if amount > pool["tvl_usd"] * 0.01:
        _warn(
            warnings,
            "amount_usd 超过池子 TVL 的 1%；未阻止分析，"
            "但未计入新增资金对份额、价格与 APR 的影响。",
        )

    sigma = _sigma_daily(pool, warnings)

    # 防止浮点加法把极接近 1 的概率舍入成 1。
    quantile_probability = min(
        math.nextafter(1.0, 0.0),
        (1.0 + probability) / 2.0,
    )
    z = NORMAL.inv_cdf(quantile_probability)
    base_width = z * sigma * math.sqrt(days)
    base_width = max(MIN_LOG_HALF_WIDTH, base_width)

    if pool["stable_pair"]:
        base_width = min(base_width, STABLE_BASE_LOG_CAP)
        _warn(
            warnings,
            "稳定币对强制使用窄区间；这可能无法满足 target_prob，"
            "且历史波动率无法覆盖脱锚风险。",
        )

    candidates = []
    for multiplier in (0.5, 1.0, 2.0):
        width = base_width * multiplier
        if width > MAX_LOG_HALF_WIDTH:
            width = MAX_LOG_HALF_WIDTH
            _warn(
                warnings,
                "高波动区间已触及最大 log 半宽 4，"
                "最终覆盖概率可能低于目标。",
            )
        width = max(width, MIN_LOG_HALF_WIDTH)
        candidates.append(
            _candidate(
                pool, sigma, days, width, amount, risk, warnings
            )
        )

    candidates.sort(
        key=lambda item: (
            -item["net_score"],
            item["out_of_range_prob"],
            item["width_pct"],
        )
    )

    # 先在满足 target_prob 的候选里选净收益最高；都不满足时退化为最宽区间。
    eligible = [
        item for item in candidates
        if item["out_of_range_prob"] <= 1.0 - probability + 1e-12
    ]
    if eligible:
        recommended = max(eligible, key=lambda item: item["net_score"])
    else:
        recommended = min(candidates, key=lambda item: item["out_of_range_prob"])
        _warn(
            warnings,
            "没有候选区间能达到 target_prob；推荐已退化为最宽/最低离区概率区间。",
        )
    alternatives = [item for item in candidates if item is not recommended]
    alternatives.sort(
        key=lambda item: (
            -item["net_score"],
            item["out_of_range_prob"],
            item["width_pct"],
        )
    )

    if pool["stable_pair"] and any(
        max(
            math.log(pool["_price"] / item["lower"]),
            math.log(item["upper"] / pool["_price"]),
        ) > 2 * STABLE_BASE_LOG_CAP + 1e-10
        for item in candidates
    ):
        _warn(
            warnings,
            "tickSpacing 限制使最终稳定币区间宽于预设窄区间。",
        )

    if recommended["out_of_range_prob"] > 1.0 - probability + 1e-10:
        _warn(
            warnings,
            "推荐区间未达到 target_prob；请同时比较更宽的 alternatives。",
        )

    _warn(
        warnings,
        "out_of_range_prob 仅为期末离区概率，不是持有期间曾离区概率；"
        "P_in 也不等于实际在区时间比例。",
    )
    _warn(
        warnings,
        "APR 使用单日成交量和受限集中度近似，未计入活跃 tick 流动性、"
        "其他 LP 竞争、成交量变化或激励。",
    )
    _warn(
        warnings,
        "gas 使用非实时情景假设 {:.2f} USD，按 amount_usd 归一化。".format(
            GAS_USD_ASSUMPTIONS[gt_chain]
        ),
    )
    _warn(
        warnings,
        "net_score 使用持有期手续费 − 概率加权边界 IL − gas；"
        "仅用于排序，不是预期净收益。",
    )

    public_pool = {
        key: value
        for key, value in pool.items()
        if not key.startswith("_")
    }

    return {
        "pool": public_pool,
        "current_price": pool["_price"],
        "sigma_daily": sigma,
        "recommended": recommended,
        "alternatives": alternatives,
        "warnings": warnings,
    }