"""LP 加池只读预览：读池子/代币，算数量，生成 NPM mint calldata，模拟 eth_call。
不签名、不广播、不授权。"""
import json
import math
import time
import urllib.request

RPC_DEFAULT = "https://bsc-dataseed.bnbchain.org"
ZERO = "0x0000000000000000000000000000000000000000"
Q96 = 1 << 96
LOG_TICK = math.log(1.0001)

USDT = "0x55d398326f99059ff775485246999027b3197955"

FACTORIES = {
    "0x0bfbcf9fa4f9c56b0f40a671ad40e0805a091865": ("pancake", "0x46A15B0b27311cedF172AB29E4f4766fbE7F4364"),
    "0xdb1d10011ad0ff90774d0c6bb92e5c5c8b4461f7": ("uniswap", "0x7b8A01B39D58278b5DE7e48c8449c9f4F5170613"),
}
DEX_NPM = {
    "pancake": ("0x46A15B0b27311cedF172AB29E4f4766fbE7F4364", "0x0BFbCF9fa4f9C56B0F40a671Ad40E0805A091865"),
    "uniswap": ("0x7b8A01B39D58278b5DE7e48c8449c9f4F5170613", "0xdB1d10011AD0Ff90774D0C6Bb92e5C5c8b4461F7"),
}
FEE_SPACING = {100: 1, 500: 10, 2500: 50, 3000: 60, 10000: 200}
MINT_SELECTOR = "88316456"  # mint((address,address,uint24,int24,int24,uint256,uint256,uint256,uint256,address,uint256))


def _rpc(url, method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, data=body, headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        out = json.loads(r.read().decode())
    if "error" in out:
        raise RuntimeError(out["error"].get("message", str(out["error"])))
    return out.get("result")


def _call(url, to, data):
    return _rpc(url, "eth_call", [{"to": to, "data": data}, "latest"])


def _word(hexdata, i):
    s = hexdata[2:] if hexdata.startswith("0x") else hexdata
    return int(s[i * 64:(i + 1) * 64] or "0", 16)


def _addr_word(hexdata, i):
    return "0x" + hexdata[2:][i * 64 + 24:(i + 1) * 64]


def _signed(word):
    return word - (1 << 256) if word >= (1 << 255) else word


def _symbol(url, token):
    try:
        raw = _call(url, token, "0x95d89b41")
        if raw and raw != "0x":
            n = _word(raw, 0)
            data = bytes.fromhex(raw[2:])
            s = data[64:64 + n].decode("utf-8", "ignore").strip("\x00")
            if s:
                return s
    except Exception:
        pass
    try:
        raw = _call(url, token, "0x95d89b41")
        if raw and raw != "0x":
            b = bytes.fromhex(raw[2:66]).rstrip(b"\x00")
            s = b.decode("utf-8", "ignore")
            if s:
                return s
    except Exception:
        pass
    return "?"


def _decimals(url, token):
    raw = _call(url, token, "0x313ce567")
    return _word(raw, 0)


def read_pool(pool, rpc=RPC_DEFAULT, dex=None):
    pool = pool.lower()
    token0 = _addr_word(_call(rpc, pool, "0x0dfe1681") or "0x", 0)
    token1 = _addr_word(_call(rpc, pool, "0xd21220a7") or "0x", 0)
    fee = _word(_call(rpc, pool, "0xddca3f43") or "0x", 0)
    sqrt_p = _word(_call(rpc, pool, "0x3850c7bd") or "0x", 0)
    tick = _signed(_word(_call(rpc, pool, "0x3850c7bd") or "0x", 1))
    spacing = None
    try:
        spacing = _word(_call(rpc, pool, "0xd0c93a7c") or "0x", 0)
    except Exception:
        spacing = FEE_SPACING.get(fee)
    factory = None
    try:
        factory = _addr_word(_call(rpc, pool, "0xc45a0155") or "0x", 0)
    except Exception:
        pass
    family = dex
    npm = None
    if factory and factory.lower() in FACTORIES:
        family, npm = FACTORIES[factory.lower()]
    if dex and dex in DEX_NPM:
        family = dex
        npm = DEX_NPM[dex][0]
    if not npm:
        raise ValueError("无法识别 DEX；请传 dex=pancake|uniswap")
    if spacing is None:
        spacing = FEE_SPACING.get(fee)
    return {
        "pool": pool, "token0": token0, "token1": token1, "fee": fee,
        "tick_spacing": spacing, "sqrt_price_x96": sqrt_p, "tick": tick,
        "factory": factory, "dex": family, "npm": npm,
    }


def read_token(url, token):
    return {"address": token.lower(), "symbol": _symbol(url, token), "decimals": _decimals(url, token)}


def sqrt_at_tick(tick):
    return math.exp(tick * LOG_TICK / 2.0)


def liquidity_for_amount0(amount0, sqrt_p, sqrt_a, sqrt_b):
    if sqrt_p <= sqrt_a:
        return amount0 * sqrt_a * sqrt_b / (sqrt_b - sqrt_a)
    if sqrt_p >= sqrt_b:
        return 0.0
    return amount0 * sqrt_p * sqrt_b / (sqrt_b - sqrt_p)


def liquidity_for_amount1(amount1, sqrt_p, sqrt_a, sqrt_b):
    if sqrt_p <= sqrt_a:
        return 0.0
    if sqrt_p >= sqrt_b:
        return amount1 / (sqrt_b - sqrt_a)
    return amount1 / (sqrt_p - sqrt_a)


def amounts_for_liquidity(liquidity, sqrt_p, sqrt_a, sqrt_b):
    if sqrt_p <= sqrt_a:
        return liquidity * (sqrt_b - sqrt_a) / (sqrt_a * sqrt_b), 0.0
    if sqrt_p >= sqrt_b:
        return 0.0, liquidity * (sqrt_b - sqrt_a)
    return (liquidity * (sqrt_b - sqrt_p) / (sqrt_p * sqrt_b),
            liquidity * (sqrt_p - sqrt_a))


def _enc_uint(v):
    return format(int(v) & ((1 << 256) - 1), "064x")


def mint_calldata(token0, token1, fee, lower, upper, amount0, amount1, min0, min1, recipient, deadline):
    return "0x" + MINT_SELECTOR + "".join([
        token0[2:].lower().rjust(64, "0"), token1[2:].lower().rjust(64, "0"),
        _enc_uint(fee), _enc_uint(lower), _enc_uint(upper),
        _enc_uint(amount0), _enc_uint(amount1), _enc_uint(min0), _enc_uint(min1),
        recipient[2:].lower().rjust(64, "0"), _enc_uint(deadline),
    ])


def preview(pool, amount, tick_lower, tick_upper, wallet, token_in=None, slippage_bps=50,
            rpc=RPC_DEFAULT, dex=None, deadline=None):
    pool = read_pool(pool, rpc, dex)
    t0 = read_token(rpc, pool["token0"])
    t1 = read_token(rpc, pool["token1"])
    token_in = (token_in or t0["address"]).lower()
    if token_in not in (t0["address"], t1["address"]):
        raise ValueError("token_in 必须是池子 token0/token1")
    if not (isinstance(tick_lower, int) and isinstance(tick_upper, int) and tick_lower < tick_upper):
        raise ValueError("tick_lower/tick_upper 不合法")
    spacing = pool["tick_spacing"]
    if spacing and (tick_lower % spacing or tick_upper % spacing):
        raise ValueError("tick 未按 tickSpacing 对齐")

    sqrt_p = pool["sqrt_price_x96"] / Q96
    sqrt_a = sqrt_at_tick(tick_lower)
    sqrt_b = sqrt_at_tick(tick_upper)
    dec_in = (t0 if token_in == t0["address"] else t1)["decimals"]
    amount_raw = int(round(float(amount) * (10 ** dec_in)))
    if amount_raw <= 0:
        raise ValueError("amount 必须 > 0")

    if token_in == t0["address"]:
        liq = liquidity_for_amount0(amount_raw, sqrt_p, sqrt_a, sqrt_b)
    else:
        liq = liquidity_for_amount1(amount_raw, sqrt_p, sqrt_a, sqrt_b)
    if liq <= 0:
        raise ValueError("当前价格不在区间内，单边数量算不出 liquidity")

    a0, a1 = amounts_for_liquidity(liq, sqrt_p, sqrt_a, sqrt_b)
    amount0 = int(a0)
    amount1 = int(a1)
    if token_in == t0["address"]:
        amount0 = amount_raw
    else:
        amount1 = amount_raw
    min0 = amount0 * (10000 - slippage_bps) // 10000
    min1 = amount1 * (10000 - slippage_bps) // 10000
    dl = int(deadline or time.time() + 1200)
    data = mint_calldata(pool["token0"], pool["token1"], pool["fee"], tick_lower, tick_upper,
                         amount0, amount1, min0, min1, wallet, dl)

    sim = {"ok": False, "error": None, "token_id": None}
    try:
        raw = _rpc(rpc, "eth_call", [{"from": wallet, "to": pool["npm"], "data": data}, "latest"])
        if raw and raw != "0x":
            sim = {"ok": True, "error": None, "token_id": _word(raw, 0)}
    except Exception as e:
        sim = {"ok": False, "error": str(e)[:300], "token_id": None}

    return {
        "ok": True,
        "wallet": wallet.lower(),
        "dex": pool["dex"],
        "pool": pool["pool"],
        "npm": pool["npm"],
        "fee": pool["fee"],
        "tick_spacing": spacing,
        "tick": pool["tick"],
        "tick_lower": tick_lower,
        "tick_upper": tick_upper,
        "current_price_token1_per_token0": (sqrt_p * sqrt_p) * (10 ** (t0["decimals"] - t1["decimals"])),
        "token0": t0,
        "token1": t1,
        "token_in": token_in,
        "amount_in_raw": amount_raw,
        "liquidity": int(liq),
        "amount0_raw": amount0,
        "amount1_raw": amount1,
        "amount0_min_raw": min0,
        "amount1_min_raw": min1,
        "approvals": [
            {"token": pool["token0"], "spender": pool["npm"], "amount": amount0},
            {"token": pool["token1"], "spender": pool["npm"], "amount": amount1},
        ],
        "calldata": data,
        "simulation": sim,
        "note": "只读预览；未授权、未签名、未广播。",
    }
