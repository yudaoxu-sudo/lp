#!/usr/bin/env python3
# exec/claim.py

"""V3 LP collect：默认只读预览，只有正确的 --confirm 才调用签名钱包。

不会调用 decreaseLiquidity、mint、increaseLiquidity、swap 或 burn。

collect 的静态 tuple 实际包含四个 32 字节 word：
tokenId、recipient、amount0Max、amount1Max。
缺少任何一个 word 都不是有效的 collect calldata。

collect 会领取全部可领取金额；如果之前撤出过流动性但没有 collect，
其中也可能包含尚未领取的本金，合约无法将其与手续费分开。
"""

import argparse
import hashlib
import hmac
import json
import re
import subprocess
import sys
import time
import urllib.request


DEFAULT_RPC = "https://bsc-dataseed.ninicoin.io"

PANCAKE_NPM = "0x46a15b0b27311cedf172ab29e4f4766fbe7f4364"
UNISWAP_NPM = "0x7b8a01b39d58278b5de7e48c8449c9f4f5170613"
ALLOWED_NPMS = frozenset({PANCAKE_NPM, UNISWAP_NPM})

OKX_CLI = "/root/.local/bin/onchainos"
BINANCE_CLI = "/usr/local/bin/baw"

CHAIN_ID = 56
COLLECT_SELECTOR = "fc6f7865"
OWNER_OF_SELECTOR = "6352211e"
POSITIONS_SELECTOR = "99fbab88"

MAX_UINT128 = (1 << 128) - 1
MAX_UINT256 = (1 << 256) - 1

RPC_TIMEOUT = 15
COMMAND_TIMEOUT = 180
RECEIPT_TIMEOUT = 180
POLL_INTERVAL = 2
MAX_RPC_RESPONSE_BYTES = 4 * 1024 * 1024

ADDRESS_RE = re.compile(r"0x[0-9a-fA-F]{40}\Z", re.ASCII)
HASH_RE = re.compile(r"0x[0-9a-fA-F]{64}\Z", re.ASCII)
CONFIRM_RE = re.compile(r"[0-9a-fA-F]{8}\Z", re.ASCII)
DIGITS_RE = re.compile(r"[0-9]+\Z", re.ASCII)
HEX_RE = re.compile(r"0x[0-9a-fA-F]*\Z", re.ASCII)
HASH_SEARCH_RE = re.compile(
    r"(?<![0-9a-fA-F])0x[0-9a-fA-F]{64}(?![0-9a-fA-F])",
    re.ASCII,
)


class ClaimError(RuntimeError):
    pass


class RPCError(ClaimError):
    pass


class JSONArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise ClaimError(message)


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
        raise ClaimError(name + " 必须是 0x + 40 位十六进制地址")

    normalized = value.lower()
    if int(normalized[2:], 16) == 0:
        raise ClaimError(name + " 不能是零地址")

    return normalized


def _token_id(value):
    if isinstance(value, bool):
        raise ClaimError("token_id 必须是 uint256 整数或数字字符串")

    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        if len(value) > 78 or not DIGITS_RE.fullmatch(value):
            raise ClaimError("token_id 必须是 ASCII 数字字符串")
        number = int(value, 10)
    else:
        raise ClaimError("token_id 必须是 uint256 整数或数字字符串")

    if not 0 <= number <= MAX_UINT256:
        raise ClaimError("token_id 超出 uint256 范围")

    return number


def _quantity(value, name):
    if isinstance(value, bool):
        raise ClaimError(name + " 格式无效")

    try:
        if isinstance(value, int):
            result = value
        elif isinstance(value, str) and value.startswith("0x"):
            result = int(value[2:], 16)
        elif isinstance(value, str) and DIGITS_RE.fullmatch(value):
            result = int(value, 10)
        else:
            raise ValueError
    except (TypeError, ValueError, OverflowError) as exc:
        raise ClaimError(name + " 格式无效") from exc

    if result < 0:
        raise ClaimError(name + " 不能为负数")

    return result


def _word(value):
    if not 0 <= value <= MAX_UINT256:
        raise ClaimError("ABI 整数超出 uint256 范围")
    return format(value, "064x")


def _words(data, count):
    if (
        not isinstance(data, str)
        or not HEX_RE.fullmatch(data)
        or len(data) != 2 + count * 64
    ):
        raise ClaimError("RPC 返回的 ABI 数据格式或长度无效")

    return [
        int(data[index:index + 64], 16)
        for index in range(2, len(data), 64)
    ]


def _hash(value):
    if not isinstance(value, str) or not HASH_RE.fullmatch(value):
        raise ClaimError("交易哈希格式无效")
    return value.lower()


def build_collect_data(token_id, recipient):
    token_id = _token_id(token_id)
    recipient = _address(recipient, "recipient")

    # 此 tuple 全部为静态类型，直接编码四个 word，无需动态偏移。
    return "0x" + COLLECT_SELECTOR + "".join(
        _word(value)
        for value in (
            token_id,
            int(recipient, 16),
            MAX_UINT128,
            MAX_UINT128,
        )
    )


class RPC:
    def __init__(self, url):
        if (
            not isinstance(url, str)
            or not url.startswith(("https://", "http://"))
        ):
            raise ClaimError("RPC URL 必须使用 http 或 https")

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
            with urllib.request.urlopen(
                request, timeout=RPC_TIMEOUT
            ) as response:
                raw = response.read(MAX_RPC_RESPONSE_BYTES + 1)

            if len(raw) > MAX_RPC_RESPONSE_BYTES:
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
    chain_id = _quantity(rpc.call("eth_chainId", []), "chain_id")
    if chain_id != CHAIN_ID:
        raise ClaimError("RPC 必须连接 BSC 主网，chainId=56")


def _check_position(rpc, nft, npm, wallet, block="latest"):
    owner_result = rpc.call(
        "eth_call",
        [{
            "to": npm,
            "data": "0x" + OWNER_OF_SELECTOR + _word(nft),
        }, block],
    )
    owner_word = _words(owner_result, 1)[0]
    if owner_word >= 1 << 160:
        raise ClaimError("ownerOf 返回地址无效")

    owner = _address(
        "0x" + format(owner_word, "040x"),
        "owner",
    )
    if owner != wallet:
        raise ClaimError("NPM.ownerOf(nft) 与 wallet 不匹配")

    positions_result = rpc.call(
        "eth_call",
        [{
            "to": npm,
            "data": "0x" + POSITIONS_SELECTOR + _word(nft),
        }, block],
    )
    fields = _words(positions_result, 12)
    liquidity = fields[7]

    if not 0 < liquidity <= MAX_UINT128:
        raise ClaimError("仓位 liquidity 必须大于零且符合 uint128")

    if fields[2] >= 1 << 160 or fields[3] >= 1 << 160:
        raise ClaimError("positions 返回的 token 地址无效")

    token0 = _address("0x" + format(fields[2], "040x"), "token0")
    token1 = _address("0x" + format(fields[3], "040x"), "token1")
    owed0 = fields[10]
    owed1 = fields[11]

    if not 0 <= owed0 <= MAX_UINT128:
        raise ClaimError("owed0 超出 uint128 范围")
    if not 0 <= owed1 <= MAX_UINT128:
        raise ClaimError("owed1 超出 uint128 范围")

    return {
        "owner": owner,
        "token0": token0,
        "token1": token1,
        "liquidity": liquidity,
        "owed0": owed0,
        "owed1": owed1,
    }


def plan(nft, npm, recipient, wallet, signer, rpc_url):
    nft = _token_id(nft)
    npm = _address(npm, "npm")
    recipient = _address(recipient, "recipient")
    wallet = _address(wallet, "wallet")

    if npm not in ALLOWED_NPMS:
        raise ClaimError("npm 只允许指定的 Pancake 或 Uniswap BSC NPM")

    if signer not in ("okx", "binance"):
        raise ClaimError("signer 只能是 okx 或 binance")

    rpc = RPC(rpc_url)
    _check_chain(rpc)

    block = rpc.call("eth_blockNumber", [])
    _quantity(block, "block_number")
    position = _check_position(rpc, nft, npm, wallet, block)

    result = {
        "chain": "bsc",
        "npm": npm,
        "nft": str(nft),
        "owner": position["owner"],
        "recipient": recipient,
        "wallet": wallet,
        "signer": signer,
        "calldata": build_collect_data(nft, recipient),
        "token0": position["token0"],
        "token1": position["token1"],
        "owed0": str(position["owed0"]),
        "owed1": str(position["owed1"]),
    }
    result["plan_hash"] = hashlib.sha256(
        canonical(result).encode("utf-8")
    ).hexdigest()[:8]

    return result


def estimate_gas(claim_plan, rpc):
    gas = _quantity(
        rpc.call(
            "eth_estimateGas",
            [{
                "from": claim_plan["wallet"],
                "to": claim_plan["npm"],
                "data": claim_plan["calldata"],
                "value": "0x0",
            }],
        ),
        "gas",
    )
    gas_price_wei = _quantity(
        rpc.call("eth_gasPrice", []),
        "gas_price_wei",
    )

    return {
        "gas": gas,
        "gas_price_wei": gas_price_wei,
        "gas_cost_wei": gas * gas_price_wei,
    }


def _json_documents(text):
    try:
        return [json.loads(text)]
    except (ValueError, TypeError):
        pass

    decoder = json.JSONDecoder()
    documents = []
    position = 0

    for _ in range(128):
        match = re.search(r"[\{\[]", text[position:])
        if match is None:
            break

        start = position + match.start()
        try:
            document, end = decoder.raw_decode(text, start)
            documents.append(document)
            position = end
        except ValueError:
            position = start + 1

    return documents


def _field_values(value, keys, depth=0):
    if depth > 32:
        return []

    found = []

    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).replace("_", "").lower()
            if normalized in keys:
                found.append(child)
            if isinstance(child, (dict, list)):
                found.extend(_field_values(child, keys, depth + 1))

    elif isinstance(value, list):
        for child in value:
            found.extend(_field_values(child, keys, depth + 1))

    return found


def _extract_request_id(output):
    values = []

    for document in _json_documents(output):
        values.extend(_field_values(document, {"requestid"}))

    if not values:
        values = re.findall(
            r"""\brequest_?id\b["']?\s*[:=]\s*["']?([A-Za-z0-9_.:-]+)""",
            output,
            flags=re.IGNORECASE,
        )

    valid = set()
    for value in values:
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            value = str(value)
        if (
            isinstance(value, str)
            and 0 < len(value) <= 512
            and value == value.strip()
            and not any(ord(char) < 32 or ord(char) == 127 for char in value)
        ):
            valid.add(value)

    if len(valid) != 1:
        raise ClaimError("无法从 baw preview 输出唯一确定 requestId")

    return next(iter(valid))


def _extract_tx_hash(output):
    hashes = set()

    for document in _json_documents(output):
        for value in _field_values(
            document, {"txhash", "transactionhash", "hash"}
        ):
            if isinstance(value, str) and HASH_RE.fullmatch(value):
                hashes.add(value.lower())

    if not hashes:
        hashes = {
            value.lower()
            for value in HASH_SEARCH_RE.findall(output)
        }

    if len(hashes) != 1:
        raise ClaimError(
            "无法从钱包输出唯一确定交易哈希；"
            "可能已经广播，请人工核对，不要直接重试"
        )

    return next(iter(hashes))


def _run_wallet_command(command, broadcasting=False):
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
            check=False,
            shell=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        if broadcasting:
            raise ClaimError(
                "钱包执行结果未知；可能已经广播，"
                "请人工核对，不要直接重试"
            ) from exc
        raise ClaimError("钱包预览命令执行失败") from exc

    if completed.returncode != 0:
        if broadcasting:
            raise ClaimError(
                "钱包执行命令返回非零退出码；"
                "请核对是否已经广播，不要直接重试"
            )
        raise ClaimError("钱包预览命令返回非零退出码")

    return completed.stdout


def _preflight(claim_plan, rpc):
    _check_chain(rpc)
    _check_position(
        rpc,
        _token_id(claim_plan["nft"]),
        claim_plan["npm"],
        claim_plan["wallet"],
    )

    # 只做只读模拟，不发送交易。
    rpc.call(
        "eth_call",
        [{
            "from": claim_plan["wallet"],
            "to": claim_plan["npm"],
            "data": claim_plan["calldata"],
            "value": "0x0",
        }, "latest"],
    )


def submit(claim_plan, confirmation, rpc_url):
    """必须再次验证确认值；本函数不自动重试钱包命令。"""
    if not isinstance(claim_plan, dict):
        raise ClaimError("plan 格式无效")

    body = {
        key: value
        for key, value in claim_plan.items()
        if key != "plan_hash"
    }
    expected = hashlib.sha256(
        canonical(body).encode("utf-8")
    ).hexdigest()[:8]

    if (
        not isinstance(confirmation, str)
        or not CONFIRM_RE.fullmatch(confirmation)
        or claim_plan.get("plan_hash") != expected
        or not hmac.compare_digest(confirmation, expected)
    ):
        raise ClaimError("--confirm 与 plan_hash 不匹配")

    if claim_plan.get("chain") != "bsc":
        raise ClaimError("plan 必须使用 bsc")

    npm = _address(claim_plan.get("npm"), "npm")
    wallet = _address(claim_plan.get("wallet"), "wallet")
    owner = _address(claim_plan.get("owner"), "owner")

    if npm not in ALLOWED_NPMS or owner != wallet:
        raise ClaimError("plan 的 NPM 或 owner 无效")

    recipient = _address(claim_plan.get("recipient"), "recipient")
    if recipient != wallet:
        raise ClaimError("recipient 必须等于 wallet，禁止把手续费发到其他地址")

    expected_data = build_collect_data(
        claim_plan.get("nft"),
        claim_plan.get("recipient"),
    )
    if claim_plan.get("calldata") != expected_data:
        raise ClaimError("plan calldata 必须是指定参数的 collect")

    rpc = RPC(rpc_url)
    _preflight(claim_plan, rpc)

    if claim_plan["signer"] == "okx":
        command = [
            OKX_CLI,
            "wallet",
            "contract-call",
            "--chain", "bsc",
            "--to", npm,
            "--input-data", expected_data,
        ]
        output = _run_wallet_command(
            command, broadcasting=True
        )

    elif claim_plan["signer"] == "binance":
        preview_command = [
            BINANCE_CLI,
            "contract-call",
            "preview",
            "--binanceChainId", "56",
            "--from", wallet,
            "--to", npm,
            "--input-data", expected_data,
        ]
        preview_output = _run_wallet_command(preview_command)
        request_id = _extract_request_id(preview_output)

        # 钱包预览可能耗时，执行前重新检查链上 owner 和流动性。
        _preflight(claim_plan, rpc)

        execute_command = [
            BINANCE_CLI,
            "contract-call",
            "execute",
            "--requestId", request_id,
            "--json",
        ]
        output = _run_wallet_command(
            execute_command, broadcasting=True
        )

    else:
        raise ClaimError("signer 只能是 okx 或 binance")

    return _extract_tx_hash(output)


def wait_receipt(
    transaction_hash,
    claim_plan,
    rpc_url,
    timeout=RECEIPT_TIMEOUT,
):
    transaction_hash = _hash(transaction_hash)
    rpc = RPC(rpc_url)
    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        try:
            _check_chain(rpc)
            receipt = rpc.call(
                "eth_getTransactionReceipt",
                [transaction_hash],
            )

            if receipt is None:
                time.sleep(POLL_INTERVAL)
                continue

            if not isinstance(receipt, dict):
                raise ClaimError("交易回执格式无效")

            if _hash(receipt.get("transactionHash")) != transaction_hash:
                raise ClaimError("回执交易哈希不匹配")

            status = _quantity(receipt.get("status"), "receipt.status")
            if status == 0:
                raise ClaimError(
                    "交易已回滚，receipt status=0：" + transaction_hash
                )
            if status != 1:
                raise ClaimError("receipt status 不是 0 或 1")

            transaction = rpc.call(
                "eth_getTransactionByHash",
                [transaction_hash],
            )
            if transaction is None:
                time.sleep(POLL_INTERVAL)
                continue
            if not isinstance(transaction, dict):
                raise ClaimError("链上交易数据格式无效")

            actual_data = transaction.get(
                "input", transaction.get("data")
            )

            if (
                _hash(transaction.get("hash")) != transaction_hash
                or _address(transaction.get("from"), "交易发送者")
                != claim_plan["wallet"]
                or _address(transaction.get("to"), "交易接收者")
                != claim_plan["npm"]
                or not isinstance(actual_data, str)
                or actual_data.lower() != claim_plan["calldata"].lower()
                or _quantity(transaction.get("value"), "交易 value") != 0
            ):
                raise ClaimError(
                    "链上交易与确认的 collect 计划不一致，请人工核对"
                )

            return receipt

        except RPCError:
            # 仅重试只读回执查询，绝不重新提交钱包交易。
            time.sleep(POLL_INTERVAL)

    raise ClaimError(
        "等待交易回执超时；交易可能仍在处理中，"
        "请核对 txHash，不要直接重试"
    )


def main(argv=None):
    parser = JSONArgumentParser(
        description="只 collect V3 LP 可领取金额，默认 dry-run"
    )
    parser.add_argument("--nft", required=True)
    parser.add_argument("--wallet", required=True)
    parser.add_argument(
        "--signer",
        required=True,
        choices=("okx", "binance"),
    )
    parser.add_argument("--npm", default=PANCAKE_NPM)
    parser.add_argument("--rpc", default=DEFAULT_RPC)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--confirm")

    transaction_hash = None
    submission_started = False

    try:
        args = parser.parse_args(argv)

        if args.dry_run and args.confirm is not None:
            raise ClaimError("--dry-run 不能与 --confirm 同时使用")

        if (
            args.confirm is not None
            and not CONFIRM_RE.fullmatch(args.confirm)
        ):
            raise ClaimError("--confirm 必须是 8 位十六进制字符串")

        # CLI 固定领取到用户指定的 wallet，不支持其他接收地址参数。
        claim_plan = plan(
            nft=args.nft,
            npm=args.npm,
            recipient=args.wallet,
            wallet=args.wallet,
            signer=args.signer,
            rpc_url=args.rpc,
        )

        if args.confirm is None:
            gas_estimate = estimate_gas(
                claim_plan,
                RPC(args.rpc),
            )
            output = {
                "ok": True,
                "dry_run": True,
                "plan": claim_plan,
                "plan_hash": claim_plan["plan_hash"],
                "gas": gas_estimate,
                "note": (
                    "owed0/owed1 是本次 collect 可领取的原始数量；"
                    "请自行按价格判断是否覆盖 gas"
                ),
            }
        else:
            if not hmac.compare_digest(
                args.confirm, claim_plan["plan_hash"]
            ):
                raise ClaimError("--confirm 与 plan_hash 不匹配")

            gas_estimate = estimate_gas(
                claim_plan,
                RPC(args.rpc),
            )

            submission_started = True
            transaction_hash = submit(
                claim_plan,
                args.confirm,
                args.rpc,
            )
            receipt = wait_receipt(
                transaction_hash,
                claim_plan,
                args.rpc,
            )

            output = {
                "ok": True,
                "dry_run": False,
                "plan_hash": claim_plan["plan_hash"],
                "txHash": transaction_hash,
                "status": _quantity(
                    receipt["status"], "receipt.status"
                ),
                "gas": gas_estimate,
            }

        exit_code = 0

    except KeyboardInterrupt:
        output = {
            "ok": False,
            "error": (
                "执行被中断；若已进入钱包执行阶段，"
                "请人工核对链上状态，不要直接重试"
            ),
        }
        if transaction_hash is not None:
            output["txHash"] = transaction_hash
        exit_code = 130

    except Exception as exc:
        message = (
            str(exc)
            if isinstance(exc, ClaimError)
            else "执行失败：" + type(exc).__name__
        )
        output = {
            "ok": False,
            "error": message,
        }
        if transaction_hash is not None:
            output["txHash"] = transaction_hash
        elif submission_started:
            output["note"] = (
                "如钱包已经提交交易，请先核对钱包交易记录，"
                "不要直接重试。"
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
