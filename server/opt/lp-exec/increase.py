#!/usr/bin/env python3
# exec/increase.py

"""给已有 V3 NFT 增加流动性，不改区间、不 swap、不 mint 新 NFT。

amount0 / amount1 使用 token0 / token1 的原始整数单位。
默认 dry-run，计划保存在当前用户的私有临时目录。
确认时读取原计划，保留原来的 deadline 和滑点下限。

授权不足时只授权本次 amountDesired；必要时先将旧授权清零。
钱包命令不自动重试。确认计划一旦开始执行，不允许再次执行。
"""

import argparse
import hashlib
import hmac
import json
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request


DEFAULT_RPC = "https://bsc-dataseed.ninicoin.io"

PANCAKE_NPM = "0x46a15b0b27311cedf172ab29e4f4766fbE7F4364".lower()
UNISWAP_NPM = "0x7b8A01B39D58278b5DE7e48c8449c9f4F5170613".lower()
ALLOWED_NPMS = frozenset({PANCAKE_NPM, UNISWAP_NPM})

OKX_CLI = "/root/.local/bin/onchainos"
BINANCE_CLI = "/usr/local/bin/baw"

CHAIN_ID = 56
Q96 = 1 << 96
MAX_UINT128 = (1 << 128) - 1
MAX_UINT256 = (1 << 256) - 1

INCREASE_SELECTOR = "219f5d17"
APPROVE_SELECTOR = "095ea7b3"
OWNER_OF_SELECTOR = "6352211e"
POSITIONS_SELECTOR = "99fbab88"
FACTORY_SELECTOR = "c45a0155"
GET_POOL_SELECTOR = "1698ee82"
SLOT0_SELECTOR = "3850c7bd"
BALANCE_OF_SELECTOR = "70a08231"
ALLOWANCE_SELECTOR = "dd62ed3e"

RPC_TIMEOUT = 15
COMMAND_TIMEOUT = 180
RECEIPT_TIMEOUT = 180
POLL_INTERVAL = 2
PLAN_LIFETIME = 900
MAX_RPC_BYTES = 4 * 1024 * 1024

ADDRESS_RE = re.compile(r"0x[0-9a-fA-F]{40}\Z", re.ASCII)
HASH_RE = re.compile(r"0x[0-9a-fA-F]{64}\Z", re.ASCII)
CONFIRM_RE = re.compile(r"[0-9a-f]{8}\Z", re.ASCII)
DIGITS_RE = re.compile(r"[0-9]+\Z", re.ASCII)
HEX_RE = re.compile(r"0x[0-9a-fA-F]*\Z", re.ASCII)
HASH_SEARCH_RE = re.compile(
    r"(?<![0-9a-fA-F])0x[0-9a-fA-F]{64}(?![0-9a-fA-F])",
    re.ASCII,
)

TICK_FACTORS = (
    0xFFFCB933BD6FAD37AA2D162D1A594001,
    0xFFF97272373D413259A46990580E213A,
    0xFFF2E50F5F656932EF12357CF3C7FDCC,
    0xFFE5CACA7E10E4E61C3624EAA0941CD0,
    0xFFCB9843D60F6159C9DB58835C926644,
    0xFF973B41FA98C081472E6896DFB254C0,
    0xFF2EA16466C96A3843EC78B326B52861,
    0xFE5DEE046A99A2A811C461F1969C3053,
    0xFCBE86C7900A88AEDCFFC83B479AA3A4,
    0xF987A7253AC413176F2B074CF7815E54,
    0xF3392B0822B70005940C7A398E4B70F3,
    0xE7159475A2C29B7443B29C7FA6E889D9,
    0xD097F3BDFD2022B8845AD8F792AA5825,
    0xA9F746462D870FDF8A65DC1F90E061E5,
    0x70D869A156D2A1B890BB3DF62BAF32F7,
    0x31BE135F97D08FD981231505542FCFA6,
    0x9AA508B5B7A84E1C677DE54F3E99BC9,
    0x5D6AF8DEDB81196699C329225EE604,
    0x2216E584F5FA1EA926041BEDFE98,
    0x48A170391F7DC42444E8FA2,
)


class IncreaseError(RuntimeError):
    pass


class RPCError(IncreaseError):
    pass


class JSONArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise IncreaseError(message)


def canonical(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _address(value, name="address"):
    if not isinstance(value, str) or not ADDRESS_RE.fullmatch(value):
        raise IncreaseError(name + " 必须是 0x + 40 位十六进制地址")
    if int(value[2:], 16) == 0:
        raise IncreaseError(name + " 不能是零地址")
    return value.lower()


def _uint(value, name, bits=256):
    if isinstance(value, bool):
        raise IncreaseError(name + " 必须是非负整数")

    if isinstance(value, int):
        result = value
    elif (
        isinstance(value, str)
        and len(value) <= 78
        and DIGITS_RE.fullmatch(value)
    ):
        result = int(value, 10)
    else:
        raise IncreaseError(name + " 必须是整数或 ASCII 数字字符串")

    if not 0 <= result < 1 << bits:
        raise IncreaseError(name + " 超出 uint{} 范围".format(bits))
    return result


def _quantity(value, name):
    if isinstance(value, str) and value.startswith("0x"):
        if not HEX_RE.fullmatch(value) or len(value) <= 2:
            raise IncreaseError(name + " 格式无效")
        return _uint(int(value[2:], 16), name)
    return _uint(value, name)


def _word(value):
    return format(_uint(value, "ABI word"), "064x")


def _words(data, count):
    if (
        not isinstance(data, str)
        or not HEX_RE.fullmatch(data)
        or len(data) != 2 + count * 64
    ):
        raise IncreaseError("RPC ABI 返回格式或长度无效")

    return [
        int(data[index:index + 64], 16)
        for index in range(2, len(data), 64)
    ]


def _address_word(value, name):
    if not 0 < value < 1 << 160:
        raise IncreaseError(name + " 返回地址无效")
    return _address("0x" + format(value, "040x"), name)


def _signed_word(value):
    return value - (1 << 256) if value & (1 << 255) else value


def _hash(value):
    if not isinstance(value, str) or not HASH_RE.fullmatch(value):
        raise IncreaseError("交易哈希格式无效")
    return value.lower()


def build_increase_data(token_id, amount0, amount1, min0, min1, deadline):
    values = [
        _uint(token_id, "token_id"),
        _uint(amount0, "amount0"),
        _uint(amount1, "amount1"),
        _uint(min0, "min0"),
        _uint(min1, "min1"),
        _uint(deadline, "deadline"),
    ]

    if values[1] == 0 and values[2] == 0:
        raise IncreaseError("amount0 和 amount1 不能同时为零")
    if values[3] > values[1] or values[4] > values[2]:
        raise IncreaseError("amountMin 不能超过 amountDesired")
    if values[5] == 0:
        raise IncreaseError("deadline 必须大于零")

    return "0x" + INCREASE_SELECTOR + "".join(
        _word(value) for value in values
    )


def _approve_data(spender, amount):
    return (
        "0x" + APPROVE_SELECTOR
        + _word(int(_address(spender, "spender"), 16))
        + _word(_uint(amount, "approve amount"))
    )


def _sqrt_ratio_at_tick(tick):
    if (
        isinstance(tick, bool)
        or not isinstance(tick, int)
        or not -887272 <= tick <= 887272
    ):
        raise IncreaseError("tick 超出 V3 范围")

    absolute = abs(tick)
    ratio = 1 << 128

    for bit, factor in enumerate(TICK_FACTORS):
        if absolute & (1 << bit):
            ratio = (ratio * factor) >> 128

    if tick > 0:
        ratio = MAX_UINT256 // ratio

    return (ratio >> 32) + bool(ratio & ((1 << 32) - 1))


def _ceil_div(numerator, denominator):
    return (numerator + denominator - 1) // denominator


def _quote_increase(sqrt_price, tick_lower, tick_upper, amount0, amount1):
    lower = _sqrt_ratio_at_tick(tick_lower)
    upper = _sqrt_ratio_at_tick(tick_upper)

    if lower >= upper:
        raise IncreaseError("仓位 tick 区间无效")
    if not (
        _sqrt_ratio_at_tick(-887272)
        <= sqrt_price
        < _sqrt_ratio_at_tick(887272)
    ):
        raise IncreaseError("池 sqrtPriceX96 无效")

    def liquidity0(a, b):
        intermediate = a * b // Q96
        return amount0 * intermediate // (b - a)

    def liquidity1(a, b):
        return amount1 * Q96 // (b - a)

    if sqrt_price <= lower:
        liquidity = liquidity0(lower, upper)
        a, b = lower, upper
    elif sqrt_price >= upper:
        liquidity = liquidity1(lower, upper)
        a, b = lower, upper
    else:
        liquidity = min(
            liquidity0(sqrt_price, upper),
            liquidity1(lower, sqrt_price),
        )
        a, b = lower, upper

    if not 0 < liquidity <= MAX_UINT128:
        raise IncreaseError(
            "输入金额无法形成有效 uint128 流动性；"
            "请检查 token0/token1 数量及仓位是否在区间内"
        )

    used0 = 0
    used1 = 0

    if sqrt_price < upper:
        start = max(sqrt_price, a)
        used0 = _ceil_div(
            _ceil_div((liquidity << 96) * (b - start), b),
            start,
        )

    if sqrt_price > lower:
        end = min(sqrt_price, b)
        used1 = _ceil_div(liquidity * (end - a), Q96)

    if used0 > amount0 or used1 > amount1:
        raise IncreaseError("预计消耗数量超过 amountDesired")

    return liquidity, used0, used1


class RPC:
    def __init__(self, url):
        if (
            not isinstance(url, str)
            or not url.startswith(("https://", "http://"))
        ):
            raise IncreaseError("RPC URL 必须使用 http 或 https")
        self.url = url
        self.request_id = 0

    def call(self, method, params):
        self.request_id += 1
        request_id = self.request_id
        request = urllib.request.Request(
            self.url,
            data=canonical({
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method,
                "params": params,
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=RPC_TIMEOUT) as response:
                raw = response.read(MAX_RPC_BYTES + 1)
            if len(raw) > MAX_RPC_BYTES:
                raise ValueError("响应过大")

            payload = json.loads(raw.decode("utf-8"))
            if (
                not isinstance(payload, dict)
                or payload.get("id") != request_id
                or payload.get("error") is not None
                or "result" not in payload
            ):
                raise ValueError("RPC 返回错误")
            return payload["result"]
        except (OSError, ValueError, TypeError) as exc:
            raise RPCError("RPC 调用失败：" + method) from exc


def _check_chain(rpc):
    if _quantity(rpc.call("eth_chainId", []), "chain_id") != CHAIN_ID:
        raise IncreaseError("RPC 必须连接 BSC 主网，chainId=56")


def _call(rpc, to, data, block="latest"):
    return rpc.call("eth_call", [{"to": to, "data": data}, block])


def _position(rpc, nft, npm, wallet, block="latest"):
    owner = _address_word(
        _words(
            _call(rpc, npm, "0x" + OWNER_OF_SELECTOR + _word(nft), block),
            1,
        )[0],
        "owner",
    )
    if owner != wallet:
        raise IncreaseError("NPM.ownerOf(nft) 与 wallet 不匹配")

    fields = _words(
        _call(rpc, npm, "0x" + POSITIONS_SELECTOR + _word(nft), block),
        12,
    )
    token0 = _address_word(fields[2], "token0")
    token1 = _address_word(fields[3], "token1")
    lower = _signed_word(fields[5])
    upper = _signed_word(fields[6])

    if int(token0, 16) >= int(token1, 16):
        raise IncreaseError("positions 返回的 token0/token1 顺序无效")
    if not 0 < fields[7] <= MAX_UINT128:
        raise IncreaseError("仓位 liquidity 必须大于零")
    if not -887272 <= lower < upper <= 887272:
        raise IncreaseError("仓位 tick 区间无效")
    if not 0 < fields[4] < 1 << 24:
        raise IncreaseError("仓位 fee 无效")

    return {
        "owner": owner,
        "token0": token0,
        "token1": token1,
        "fee": fields[4],
        "tick_lower": lower,
        "tick_upper": upper,
        "liquidity": str(fields[7]),
    }


def _pool_price(rpc, npm, position, block):
    factory = _address_word(
        _words(_call(rpc, npm, "0x" + FACTORY_SELECTOR, block), 1)[0],
        "factory",
    )
    pool = _address_word(
        _words(
            _call(
                rpc,
                factory,
                "0x" + GET_POOL_SELECTOR
                + _word(int(position["token0"], 16))
                + _word(int(position["token1"], 16))
                + _word(position["fee"]),
                block,
            ),
            1,
        )[0],
        "pool",
    )
    sqrt_price = _words(
        _call(rpc, pool, "0x" + SLOT0_SELECTOR, block), 7
    )[0]
    return pool, sqrt_price


def _balance(rpc, token, wallet, block="latest"):
    return _words(
        _call(
            rpc,
            token,
            "0x" + BALANCE_OF_SELECTOR + _word(int(wallet, 16)),
            block,
        ),
        1,
    )[0]


def _allowance(rpc, token, wallet, spender, block="latest"):
    return _words(
        _call(
            rpc,
            token,
            "0x" + ALLOWANCE_SELECTOR
            + _word(int(wallet, 16))
            + _word(int(spender, 16)),
            block,
        ),
        1,
    )[0]


def _approvals(token0, token1, amount0, amount1, allowances, npm):
    result = []

    for token, desired, current in zip(
        (token0, token1), (amount0, amount1), allowances
    ):
        if desired == 0 or current >= desired:
            continue

        amounts = [0, desired] if current else [desired]
        for amount in amounts:
            result.append({
                "token": token,
                "spender": npm,
                "amount": str(amount),
                "calldata": _approve_data(npm, amount),
            })

    return result


def _binding(nft, wallet, signer, amount0, amount1, npm, slippage_bps):
    nft = _uint(nft, "nft")
    wallet = _address(wallet, "wallet")
    npm = _address(npm, "npm")
    amount0 = _uint(amount0, "amount0")
    amount1 = _uint(amount1, "amount1")
    slippage = _uint(slippage_bps, "slippage_bps")

    if npm not in ALLOWED_NPMS:
        raise IncreaseError("npm 不在允许的 BSC V3 NPM 列表")
    if signer not in ("okx", "binance"):
        raise IncreaseError("signer 只能是 okx 或 binance")
    if amount0 == 0 and amount1 == 0:
        raise IncreaseError("amount0 和 amount1 不能同时为零")
    if slippage >= 10000:
        raise IncreaseError("slippage_bps 必须在 0～9999 之间")

    return {
        "chain": "bsc",
        "nft": str(nft),
        "npm": npm,
        "wallet": wallet,
        "signer": signer,
        "amount0": str(amount0),
        "amount1": str(amount1),
        "slippage_bps": slippage,
    }


def _plan_hash(value):
    body = {key: item for key, item in value.items() if key != "plan_hash"}
    return hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()[:8]


def plan(
    nft,
    wallet,
    signer,
    amount0,
    amount1,
    npm=PANCAKE_NPM,
    rpc_url=DEFAULT_RPC,
    slippage_bps=50,
):
    result = _binding(
        nft, wallet, signer, amount0, amount1, npm, slippage_bps
    )
    nft = int(result["nft"])
    amount0 = int(result["amount0"])
    amount1 = int(result["amount1"])
    wallet = result["wallet"]
    npm = result["npm"]

    rpc = RPC(rpc_url)
    _check_chain(rpc)
    block = rpc.call("eth_blockNumber", [])
    _quantity(block, "block_number")

    position = _position(rpc, nft, npm, wallet, block)
    pool, sqrt_price = _pool_price(rpc, npm, position, block)

    balances = [
        _balance(rpc, token, wallet, block)
        for token in (position["token0"], position["token1"])
    ]
    allowances = [
        _allowance(rpc, token, wallet, npm, block)
        for token in (position["token0"], position["token1"])
    ]

    if balances[0] < amount0 or balances[1] < amount1:
        raise IncreaseError("钱包 token0/token1 余额不足")

    liquidity_delta, expected0, expected1 = _quote_increase(
        sqrt_price,
        position["tick_lower"],
        position["tick_upper"],
        amount0,
        amount1,
    )
    minimum0 = expected0 * (10000 - result["slippage_bps"]) // 10000
    minimum1 = expected1 * (10000 - result["slippage_bps"]) // 10000

    if minimum0 == 0 and minimum1 == 0:
        raise IncreaseError("金额过小或滑点过大，两个 amountMin 均为零")

    deadline = int(time.time()) + PLAN_LIFETIME
    result.update(position)
    result.update({
        "pool": pool,
        "quote_block": block,
        "sqrt_price_x96": str(sqrt_price),
        "balance0": str(balances[0]),
        "balance1": str(balances[1]),
        "allowance0": str(allowances[0]),
        "allowance1": str(allowances[1]),
        "expected_amount0": str(expected0),
        "expected_amount1": str(expected1),
        "expected_liquidity_delta": str(liquidity_delta),
        "min0": str(minimum0),
        "min1": str(minimum1),
        "deadline": deadline,
        "created_at_ns": str(time.time_ns()),
        "approvals": _approvals(
            position["token0"], position["token1"],
            amount0, amount1, allowances, npm,
        ),
        "calldata": build_increase_data(
            nft, amount0, amount1, minimum0, minimum1, deadline
        ),
    })
    result["plan_hash"] = _plan_hash(result)
    return result


def _cache_directory():
    directory = pathlib.Path(tempfile.gettempdir()) / (
        "lp-increase-" + str(os.getuid())
    )
    directory.mkdir(mode=0o700, exist_ok=True)
    metadata = directory.lstat()

    if (
        not stat.S_ISDIR(metadata.st_mode)
        or metadata.st_uid != os.getuid()
        or stat.S_IMODE(metadata.st_mode) & 0o077
    ):
        raise IncreaseError("计划缓存目录必须属于当前用户且权限为 0700")

    return directory


def _save_plan(value):
    directory = _cache_directory()
    destination = directory / (value["plan_hash"] + ".json")
    descriptor, temporary = tempfile.mkstemp(
        prefix=".plan-", suffix=".json", dir=str(directory)
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(canonical(value) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _load_plan(confirmation):
    if not isinstance(confirmation, str) or not CONFIRM_RE.fullmatch(confirmation):
        raise IncreaseError("--confirm 必须是 8 位小写十六进制 hash")

    path = _cache_directory() / (confirmation + ".json")
    try:
        metadata = path.lstat()
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid != os.getuid()
            or stat.S_IMODE(metadata.st_mode) & 0o077
        ):
            raise IncreaseError("缓存计划文件权限无效")

        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except FileNotFoundError as exc:
        raise IncreaseError("找不到确认计划，请先运行 dry-run") from exc

    if (
        not isinstance(value, dict)
        or value.get("plan_hash") != confirmation
        or not hmac.compare_digest(_plan_hash(value), confirmation)
    ):
        raise IncreaseError("缓存计划与确认 hash 不匹配")

    return value


def _reserve_plan(confirmation):
    path = _cache_directory() / (confirmation + ".started")
    try:
        descriptor = os.open(
            str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
        )
    except FileExistsError as exc:
        raise IncreaseError(
            "此计划已经开始执行；请核对链上结果，不得重复提交"
        ) from exc

    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(str(time.time()) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def _documents(text):
    try:
        return [json.loads(text)]
    except (ValueError, TypeError):
        pass

    decoder = json.JSONDecoder()
    found = []
    position = 0

    for _ in range(128):
        match = re.search(r"[\{\[]", text[position:])
        if match is None:
            break
        start = position + match.start()
        try:
            value, end = decoder.raw_decode(text, start)
            found.append(value)
            position = end
        except ValueError:
            position = start + 1

    return found


def _values(value, keys, depth=0):
    if depth > 32:
        return

    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).replace("_", "").lower() in keys:
                yield child
            if isinstance(child, (dict, list)):
                yield from _values(child, keys, depth + 1)
    elif isinstance(value, list):
        for child in value:
            yield from _values(child, keys, depth + 1)


def _request_id(output):
    identifiers = set()
    for document in _documents(output):
        for value in _values(document, {"requestid"}):
            if (
                isinstance(value, str)
                and 0 < len(value) <= 512
                and value == value.strip()
                and not any(ord(char) < 32 or ord(char) == 127 for char in value)
            ):
                identifiers.add(value)

    if len(identifiers) != 1:
        raise IncreaseError("无法唯一解析 baw preview 的 requestId")
    return next(iter(identifiers))


def _transaction_hash(output):
    hashes = set()
    for document in _documents(output):
        for value in _values(document, {"txhash", "transactionhash", "hash"}):
            if isinstance(value, str) and HASH_RE.fullmatch(value):
                hashes.add(value.lower())

    if not hashes:
        hashes = {value.lower() for value in HASH_SEARCH_RE.findall(output)}

    if len(hashes) != 1:
        raise IncreaseError(
            "无法唯一解析交易哈希；可能已广播，请人工核对，不要重试"
        )
    return next(iter(hashes))


def _run(command, broadcasting=False):
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=COMMAND_TIMEOUT,
            shell=False,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise IncreaseError(
            "钱包执行结果未知，可能已广播，禁止自动重试"
            if broadcasting else "钱包预览失败"
        ) from exc

    if completed.returncode != 0:
        raise IncreaseError(
            "钱包执行返回非零退出码，请核对是否已广播，禁止自动重试"
            if broadcasting else "钱包预览返回非零退出码"
        )

    return completed.stdout


def _send(wallet, signer, to, data, before_broadcast):
    if signer == "okx":
        before_broadcast()
        output = _run([
            OKX_CLI,
            "wallet", "contract-call",
            "--chain", "bsc",
            "--to", to,
            "--input-data", data,
        ], broadcasting=True)

    elif signer == "binance":
        preview = _run([
            BINANCE_CLI,
            "contract-call", "preview",
            "--binanceChainId", "56",
            "--from", wallet,
            "--to", to,
            "--inputData", data,
            "--json",
        ])
        request_id = _request_id(preview)
        before_broadcast()
        output = _run([
            BINANCE_CLI,
            "contract-call", "execute",
            "--requestId", request_id,
            "--json",
        ], broadcasting=True)

    else:
        raise IncreaseError("signer 无效")

    return _transaction_hash(output)


def wait_receipt(rpc, transaction_hash, wallet, to, data):
    transaction_hash = _hash(transaction_hash)
    deadline = time.monotonic() + RECEIPT_TIMEOUT

    while time.monotonic() < deadline:
        try:
            _check_chain(rpc)
            receipt = rpc.call(
                "eth_getTransactionReceipt", [transaction_hash]
            )
            if receipt is None:
                time.sleep(POLL_INTERVAL)
                continue
            if not isinstance(receipt, dict):
                raise IncreaseError("receipt 格式无效")
            if _hash(receipt.get("transactionHash")) != transaction_hash:
                raise IncreaseError("receipt 的交易哈希不匹配")

            transaction = rpc.call(
                "eth_getTransactionByHash", [transaction_hash]
            )
            if transaction is None:
                time.sleep(POLL_INTERVAL)
                continue
            if not isinstance(transaction, dict):
                raise IncreaseError("链上交易格式无效")

            actual_data = transaction.get("input", transaction.get("data"))
            if (
                _hash(transaction.get("hash")) != transaction_hash
                or _address(transaction.get("from"), "实际发送者") != wallet
                or _address(transaction.get("to"), "实际接收者") != to
                or not isinstance(actual_data, str)
                or actual_data.lower() != data.lower()
                or _quantity(transaction.get("value"), "value") != 0
            ):
                raise IncreaseError("链上交易与确认计划不一致")

            status = _quantity(receipt.get("status"), "receipt.status")
            if status == 0:
                raise IncreaseError("交易已回滚：" + transaction_hash)
            if status != 1:
                raise IncreaseError("receipt status 无效")

            return receipt

        except RPCError:
            time.sleep(POLL_INTERVAL)

    raise IncreaseError(
        "等待回执超时；交易可能仍在处理中，请核对 txHash，不要重试"
    )


def _validate_plan(value, confirmation):
    if (
        not isinstance(value, dict)
        or not isinstance(confirmation, str)
        or not CONFIRM_RE.fullmatch(confirmation)
        or value.get("plan_hash") != confirmation
        or not hmac.compare_digest(_plan_hash(value), confirmation)
    ):
        raise IncreaseError("confirm 与 plan_hash 不匹配")

    binding = _binding(
        value["nft"], value["wallet"], value["signer"],
        value["amount0"], value["amount1"],
        value["npm"], value["slippage_bps"],
    )
    if any(value.get(key) != item for key, item in binding.items()):
        raise IncreaseError("计划基本参数无效")

    expected_data = build_increase_data(
        value["nft"], value["amount0"], value["amount1"],
        value["min0"], value["min1"], value["deadline"],
    )
    if value["calldata"] != expected_data:
        raise IncreaseError("计划 calldata 与 increase 参数不匹配")

    _, expected0, expected1 = _quote_increase(
        _uint(value["sqrt_price_x96"], "sqrt_price_x96"),
        value["tick_lower"], value["tick_upper"],
        int(binding["amount0"]), int(binding["amount1"]),
    )
    factor = 10000 - binding["slippage_bps"]
    if (
        _uint(value["min0"], "min0") != expected0 * factor // 10000
        or _uint(value["min1"], "min1") != expected1 * factor // 10000
    ):
        raise IncreaseError("计划滑点下限与报价不匹配")
    if int(value["min0"]) == 0 and int(value["min1"]) == 0:
        raise IncreaseError("两个 amountMin 不能同时为零")


def _check_live(value, rpc):
    if time.time() >= _uint(value["deadline"], "deadline") - 15:
        raise IncreaseError("计划已过期或临近过期，请重新 dry-run")

    _check_chain(rpc)
    current = _position(
        rpc, int(value["nft"]), value["npm"], value["wallet"]
    )
    for key in ("owner", "token0", "token1", "fee", "tick_lower", "tick_upper"):
        if current[key] != value[key]:
            raise IncreaseError("链上仓位发生变化：" + key)


def execute_plan(value, confirmation, rpc_url, transactions):
    _validate_plan(value, confirmation)
    rpc = RPC(rpc_url)
    _check_live(value, rpc)

    wallet = value["wallet"]
    npm = value["npm"]
    tokens = (value["token0"], value["token1"])
    amounts = (int(value["amount0"]), int(value["amount1"]))

    for token, amount in zip(tokens, amounts):
        if _balance(rpc, token, wallet) < amount:
            raise IncreaseError("钱包余额不足")

    allowances = [
        _allowance(rpc, token, wallet, npm) for token in tokens
    ]
    approvals = _approvals(
        tokens[0], tokens[1],
        amounts[0], amounts[1],
        allowances, npm,
    )
    if approvals != value["approvals"]:
        raise IncreaseError("授权状态已变化，请重新 dry-run 确认授权列表")

    _reserve_plan(confirmation)

    def submit_and_wait(kind, to, data, before_broadcast):
        transaction_hash = _send(
            wallet, value["signer"], to, data, before_broadcast
        )
        record = {
            "kind": kind,
            "to": to,
            "txHash": transaction_hash,
            "status": "pending",
        }
        transactions.append(record)
        receipt = wait_receipt(rpc, transaction_hash, wallet, to, data)
        record["status"] = _quantity(receipt["status"], "receipt.status")
        return transaction_hash

    for approval in approvals:
        def check_approval():
            _check_live(value, rpc)
            returned = rpc.call(
                "eth_call",
                [{
                    "from": wallet,
                    "to": approval["token"],
                    "data": approval["calldata"],
                    "value": "0x0",
                }, "latest"],
            )
            if returned != "0x" and _words(returned, 1)[0] != 1:
                raise IncreaseError("approve 模拟返回 false")

        check_approval()
        submit_and_wait(
            "approve",
            approval["token"],
            approval["calldata"],
            check_approval,
        )

        actual_allowance = _allowance(
            rpc, approval["token"], wallet, npm
        )
        if actual_allowance != int(approval["amount"]):
            raise IncreaseError("approve 回执成功，但 allowance 与计划不符")

    def check_increase():
        _check_live(value, rpc)

        for token, amount in zip(tokens, amounts):
            if _balance(rpc, token, wallet) < amount:
                raise IncreaseError("增加流动性前钱包余额不足")
            if _allowance(rpc, token, wallet, npm) < amount:
                raise IncreaseError("增加流动性前 allowance 不足")

        rpc.call(
            "eth_call",
            [{
                "from": wallet,
                "to": npm,
                "data": value["calldata"],
                "value": "0x0",
            }, "latest"],
        )

    check_increase()
    return submit_and_wait(
        "increaseLiquidity",
        npm,
        value["calldata"],
        check_increase,
    )


def main(argv=None):
    parser = JSONArgumentParser(
        description="给已有 V3 NFT 增加流动性，金额使用 token 原始单位"
    )
    parser.add_argument("--nft", required=True)
    parser.add_argument("--wallet", required=True)
    parser.add_argument("--signer", required=True, choices=("okx", "binance"))
    parser.add_argument("--amount0", required=True)
    parser.add_argument("--amount1", required=True)
    parser.add_argument("--npm", default=PANCAKE_NPM)
    parser.add_argument("--rpc", default=DEFAULT_RPC)
    parser.add_argument("--slippage-bps", default="50")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--confirm")

    transactions = []
    execution_started = False

    try:
        args = parser.parse_args(argv)
        if args.dry_run and args.confirm is not None:
            raise IncreaseError("--dry-run 不能与 --confirm 同时使用")

        binding = _binding(
            args.nft, args.wallet, args.signer,
            args.amount0, args.amount1,
            args.npm, args.slippage_bps,
        )

        if args.confirm is None:
            value = plan(
                nft=args.nft,
                wallet=args.wallet,
                signer=args.signer,
                amount0=args.amount0,
                amount1=args.amount1,
                npm=args.npm,
                rpc_url=args.rpc,
                slippage_bps=args.slippage_bps,
            )
            _save_plan(value)
            output = {
                "ok": True,
                "dry_run": True,
                "plan": value,
                "plan_hash": value["plan_hash"],
            }
        else:
            value = _load_plan(args.confirm)
            if any(value.get(key) != item for key, item in binding.items()):
                raise IncreaseError("CLI 参数与已确认计划不一致")

            execution_started = True
            transaction_hash = execute_plan(
                value, args.confirm, args.rpc, transactions
            )
            output = {
                "ok": True,
                "dry_run": False,
                "plan_hash": value["plan_hash"],
                "nft": value["nft"],
                "txHash": transaction_hash,
                "status": 1,
                "transactions": transactions,
            }

        exit_code = 0

    except KeyboardInterrupt:
        output = {
            "ok": False,
            "error": "执行被中断，请核对链上状态，不要直接重试",
            "transactions": transactions,
        }
        exit_code = 130

    except Exception as exc:
        output = {
            "ok": False,
            "error": (
                str(exc)
                if isinstance(exc, IncreaseError)
                else "执行失败：" + type(exc).__name__
            ),
            "transactions": transactions,
        }
        if execution_started:
            output["note"] = (
                "授权与 increase 是独立交易；已成功的授权不会回滚。"
                "若钱包已广播但未取得回执，请先核对钱包及链上记录。"
                "本程序不会自动重试。"
            )
        exit_code = 1

    print(json.dumps(
        output,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
