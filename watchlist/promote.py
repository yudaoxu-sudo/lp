# watchlist/promote.py

"""从扫描候选中选择一个池，原子写入 watchlist 配置。"""

import argparse
import json
import math
import os
import re
import sys
import tempfile


DEFAULT_CANDIDATES_PATH = "/var/log/lp-scan/latest.json"
POOL_RE = re.compile(r"0x[0-9a-fA-F]{40}\Z", re.ASCII)


class JSONArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def _reject_constant(value):
    raise ValueError("JSON 不允许 NaN 或 Infinity")


def _read_json(path, label):
    path = os.fspath(path)

    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(
                handle,
                parse_constant=_reject_constant,
            )
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            "{}不存在：{}".format(label, path)
        ) from exc
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError(
            "{} JSON 非法或不是有效 UTF-8：{}".format(label, path)
        ) from exc


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _pool_address(value):
    if not isinstance(value, str) or not POOL_RE.fullmatch(value):
        raise ValueError("pool 必须是 0x + 40 位十六进制地址")
    return value


def _number(value, name, positive):
    if isinstance(value, bool):
        raise ValueError("{} 必须是有效数值".format(name))

    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("{} 必须是有效数值".format(name)) from exc

    if not math.isfinite(result):
        raise ValueError("{} 必须是有限数值".format(name))

    if positive and result <= 0:
        raise ValueError("{} 必须大于零".format(name))

    if not positive and result < 0:
        raise ValueError("{} 不能小于零".format(name))

    return result


def load_candidates(path):
    """读取扫描文件，返回 top 列表。"""
    payload = _read_json(path, "扫描文件")

    if not isinstance(payload, dict):
        raise ValueError("扫描文件顶层必须是 JSON 对象")

    top = payload.get("top")
    if not isinstance(top, list):
        raise ValueError("扫描文件必须包含 top 数组")

    if any(not isinstance(candidate, dict) for candidate in top):
        raise ValueError("扫描文件 top 中的每一项必须是对象")

    return top


def find_candidate(candidates, *, pool=None, symbol=None):
    """按 pool 或 symbol 大小写不敏感地唯一匹配。"""
    if (pool is None) == (symbol is None):
        raise ValueError("必须且只能指定 pool 或 symbol 之一")

    if not isinstance(candidates, list):
        raise ValueError("candidates 必须是列表")

    if any(not isinstance(candidate, dict) for candidate in candidates):
        raise ValueError("candidates 中的每一项必须是对象")

    if pool is not None:
        selector = _pool_address(pool).lower()
        matches = [
            candidate
            for candidate in candidates
            if _text(candidate.get("pool")).lower() == selector
        ]
        field = "pool"
    else:
        selector = _text(symbol)
        if not selector:
            raise ValueError("symbol 必须是非空字符串")

        selector = selector.casefold()
        matches = [
            candidate
            for candidate in candidates
            if _text(candidate.get("symbol")).casefold() == selector
        ]
        field = "symbol"

    if not matches:
        raise ValueError("没有匹配的候选：{}".format(field))

    if len(matches) != 1:
        raise ValueError(
            "{} 匹配到 {} 个候选，无法唯一确定".format(
                field, len(matches)
            )
        )

    return matches[0]


def _load_config(path):
    try:
        config = _read_json(path, "watchlist 配置")
    except FileNotFoundError:
        return []

    if not isinstance(config, list):
        raise ValueError("watchlist 配置必须是 JSON 数组")

    if any(not isinstance(item, dict) for item in config):
        raise ValueError("watchlist 配置必须是 list[dict]")

    return config


def _atomic_write(path, payload):
    path = os.path.abspath(os.path.expanduser(os.fspath(path)))
    parent = os.path.dirname(path)

    # 先完成序列化，避免无效数据触碰目标文件。
    content = json.dumps(
        payload,
        ensure_ascii=False,
        allow_nan=False,
        indent=2,
    ) + "\n"

    os.makedirs(parent, mode=0o750, exist_ok=True)

    descriptor, temporary = tempfile.mkstemp(
        prefix="." + os.path.basename(path) + ".",
        suffix=".tmp",
        dir=parent,
    )

    try:
        try:
            os.fchmod(descriptor, 0o640)
        except OSError:
            # mkstemp 默认权限为 0600，无法调整时保留更严格的权限。
            pass

        handle = os.fdopen(descriptor, "w", encoding="utf-8")
        descriptor = None

        with handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(temporary, path)
        temporary = None

    finally:
        if descriptor is not None:
            os.close(descriptor)

        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


def promote(config_path, candidate, fee=None):
    """校验候选并加入 watchlist，返回写入后的完整列表。"""
    if not isinstance(candidate, dict):
        raise ValueError("candidate 必须是对象")

    chain = _text(candidate.get("chain"))
    if not chain:
        raise ValueError("candidate.chain 必须是非空字符串")
    chain = chain.lower()

    pool = _pool_address(candidate.get("pool"))

    symbol = _text(candidate.get("symbol"))
    name = _text(candidate.get("name"))
    if not symbol and not name:
        raise ValueError("candidate.symbol/name 至少一个必须非空")

    _number(candidate.get("liq"), "candidate.liq", positive=True)
    _number(candidate.get("vol24h"), "candidate.vol24h", positive=True)

    selected_fee = fee
    if selected_fee is None:
        selected_fee = candidate.get("fee")
    if selected_fee is None:
        selected_fee = 0.0

    selected_fee = _number(selected_fee, "fee", positive=False)

    # 不推断报价币。symbol 含 "/" 时原样保留；
    # symbol 缺失时使用已验证非空的 name。
    pair = symbol or name

    # 按规范：symbol 已含 "/" 时原样保留；否则直接用 symbol/name，
    # 不推断报价币。这里 pair 只用于 watchlist 展示。
    config = _load_config(config_path)
    for item in config:
        if (
            _text(item.get("chain")).lower() == chain
            and _text(item.get("pool")).lower() == pool.lower()
        ):
            raise ValueError("该池已在 watchlist 中")

    entry = {
        "chain": chain,
        "pair": pair,
        "pool": pool,
        "fee": selected_fee,
    }
    config.append(entry)
    _atomic_write(config_path, config)
    return config


def main(argv=None):
    parser = JSONArgumentParser(
        description="从扫描候选中提升一个池到 watchlist"
    )
    parser.add_argument("--config", default="/opt/lp-watch/config.json")
    parser.add_argument("--candidates", default=DEFAULT_CANDIDATES_PATH)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--pool")
    group.add_argument("--symbol")
    parser.add_argument("--fee", type=float, default=None)

    try:
        args = parser.parse_args(argv)
        candidates = load_candidates(args.candidates)
        candidate = find_candidate(
            candidates, pool=args.pool, symbol=args.symbol
        )
        config = promote(args.config, candidate, fee=args.fee)
        print(json.dumps({
            "ok": True,
            "promoted": config[-1],
            "count": len(config),
        }, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({
            "ok": False,
            "error": str(exc),
        }, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
