#!/usr/bin/env python3
"""CLI：python3 -m analyze <symbol|address> [--usd 80] [--chain bsc]

stdout 输出 JSON；stderr 输出人类可读摘要（--quiet 关闭）。
退出码：0 成功；2 找不到池子/参数错误；3 网络失败。
"""
import argparse
import json
import sys

from . import core


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m analyze", description="LP 标的分析")
    ap.add_argument("query", help="代币符号或合约地址")
    ap.add_argument("--usd", type=float, default=80.0, help="计划投入 USD（默认 80）")
    ap.add_argument("--chain", default="bsc", help="链（默认 bsc）")
    ap.add_argument("--no-onchain", action="store_true", help="不读链上 V3 fee")
    ap.add_argument("--rpc", action="append", help="自定义 RPC，可多次")
    ap.add_argument("--quiet", action="store_true", help="不输出摘要")
    a = ap.parse_args(argv)
    if a.usd <= 0:
        print("--usd 必须 > 0", file=sys.stderr)
        return 2
    try:
        r = core.analyze(a.query, a.usd, a.chain, onchain_fee=not a.no_onchain, rpcs=a.rpc)
    except core.HttpError as e:
        print(json.dumps({"ok": False, "error": "http_error", "detail": str(e)}, ensure_ascii=False))
        print(f"【分析】网络失败：{e}", file=sys.stderr)
        return 3
    print(json.dumps(r, ensure_ascii=False, indent=2))
    if not a.quiet:
        print(core.summary(r), file=sys.stderr)
    return 0 if r.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
