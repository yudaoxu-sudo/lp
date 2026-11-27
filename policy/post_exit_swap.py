#!/usr/bin/env python3
"""撤池后卖币 planner（纯函数，默认只读）。

设计原则：
- 只卖非计价币到 USDT/USDC/USDG
- 必须有 path + min_out；缺一个就 refuse，不猜
- 不碰 honeypot / 不能卖 / 无路径
- 不自动执行；plan 由 policy-executor 或人工确认后执行
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

EVM = re.compile(r"^0x[0-9a-fA-F]{40}$")
QUOTES = {"USDT", "USDC", "USDG"}


def _addr(x):
    return str(x or "").strip()


def build_plan(token0, token1, amount0, amount1, quote_token, quote_symbol,
               paths=None, min_outs=None, slippage_bps=100, max_slippage_bps=300, quote_outs=None, quote_fns=None, max_tax_pct=5.0):
    """返回 {swaps, refused, note}。

    paths: {token_in: [path addresses]}; min_outs: {token_in: min_out}
    quote_outs: {token_in: expected_out}；缺 min_out 时按报价和滑点自动算
    缺 path/min_out/quote 的腿进 refused，不伪造。
    """
    paths = paths or {}
    min_outs = min_outs or {}
    quote_outs = quote_outs or {}
    quote_fns = quote_fns or {}
    refusals, swaps = [], []
    if not (0 < int(slippage_bps) <= int(max_slippage_bps)):
        return {"swaps": [], "refused": [{"code": "bad_slippage", "msg": "滑点参数非法"}],
                "note": "只读 planner；未执行"}
    q = _addr(quote_token)
    if not EVM.match(q):
        return {"swaps": [], "refused": [{"code": "bad_quote", "msg": "quote_token 非 EVM 地址"}],
                "note": "只读 planner；未执行"}
    if str(quote_symbol or "").upper() not in QUOTES:
        return {"swaps": [], "refused": [{"code": "bad_quote_symbol", "msg": "只允许 USDT/USDC/USDG"}],
                "note": "只读 planner；未执行"}
    legs = []
    for token, amount in ((token0, amount0), (token1, amount1)):
        t = _addr(token)
        try:
            amt = int(amount)
        except (TypeError, ValueError):
            amt = 0
        if not EVM.match(t):
            refusals.append({"code": "bad_token", "token": t, "amount_in": amt, "msg": f"非法 token {token}"})
            continue
        if t.lower() == q.lower() or amt <= 0:
            continue
        legs.append((t, amt))
    if not legs:
        return {"swaps": [], "refused": [{"code": "nothing_to_sell", "msg": "没有非计价币余额"}],
                "note": "只读 planner；未执行"}
    for t, amt in legs:
        path = paths.get(t) or paths.get(t.lower())
        min_out = min_outs.get(t) or min_outs.get(t.lower())
        quote_out = quote_outs.get(t) or quote_outs.get(t.lower())
        qres = None
        if (not path or not quote_out) and quote_fns:
            fn = quote_fns.get(t) or quote_fns.get(t.lower())
            if fn:
                try:
                    qres = fn(amt)
                except Exception:
                    qres = None
                if isinstance(qres, dict) and qres.get("ok"):
                    path = path or qres.get("path")
                    quote_out = quote_out or qres.get("amount_out")
                    if qres.get("from_honeypot"):
                        refusals.append({"code": "honeypot", "token": t, "amount_in": amt, "msg": "报价显示 honeypot"})
                        continue
                    try:
                        tax = max(float(qres.get("from_tax") or 0), float(qres.get("to_tax") or 0))
                    except (TypeError, ValueError):
                        tax = 0.0
                    if tax > float(max_tax_pct):
                        refusals.append({"code": "tax_too_high", "token": t, "amount_in": amt, "msg": f"税 {tax}% > {max_tax_pct}%"})
                        continue
        if not isinstance(min_out, int) or min_out <= 0:
            try:
                min_out = int(float(quote_out) * (10000 - int(slippage_bps)) / 10000)
            except (TypeError, ValueError):
                min_out = 0
        if not path or len(path) < 2 or _addr(path[0]).lower() != t.lower() or _addr(path[-1]).lower() != q.lower():
            refusals.append({"code": "missing_path", "token": t, "amount_in": amt, "msg": "缺少有效 path（tokenIn→quote）"})
            continue
        if not isinstance(min_out, int) or min_out <= 0:
            refusals.append({"code": "missing_min_out", "token": t, "amount_in": amt, "msg": "缺少 min_out，拒绝盲卖"})
            continue
        swaps.append({
            "token_in": t, "token_out": q, "amount_in": amt,
            "min_out": min_out, "path": [_addr(x) for x in path],
            "slippage_bps": int(slippage_bps), "kind": "post_exit_sell",
            "quote_out": quote_out,
            "quote_source": (qres or {}).get("source") if isinstance(qres, dict) else None,
            "price_impact_pct": (qres or {}).get("price_impact_pct") if isinstance(qres, dict) else None,
        })
    return {"swaps": swaps, "refused": refusals,
            "quote_symbol": str(quote_symbol).upper(),
            "note": "只读 planner；未执行；缺 path/min_out 不卖"}


def _payload_success(d):
    """ok=true 还不够，必须有 txHash 或 data，避免空成功。"""
    if not isinstance(d, dict) or d.get("ok") is not True:
        return False
    return bool(d.get("txHash") or d.get("swapTxHash") or d.get("transactionHash")
                or isinstance(d.get("data"), (dict, list)))


def _classify(r):
    """把 runner/CLI 结果归类为 success/failed/unknown，不看裸 returncode。"""
    if not isinstance(r, dict):
        return "unknown"
    if "result" in r:
        res = r.get("result")
        if isinstance(res, dict):
            if "returncode" in res or "stdout" in res:
                return _classify(res)
            if res.get("ok") is True:
                return "success" if _payload_success(res) else "unknown"
            if res.get("ok") is False or res.get("error"):
                return "failed"
        return "unknown"
    if "returncode" in r:
        try:
            if int(r["returncode"]) != 0:
                return "failed"
        except (TypeError, ValueError):
            return "unknown"
        stdout = r.get("stdout") or ""
        if stdout:
            try:
                body = json.loads(stdout)
            except ValueError:
                return "unknown"
            if isinstance(body, dict):
                if body.get("ok") is True:
                    return "success" if _payload_success(body) else "unknown"
                if body.get("ok") is False or body.get("error"):
                    return "failed"
                return "unknown"
        return "unknown"
    if r.get("ok") is True:
        return "success" if _payload_success(r) else "unknown"
    if r.get("ok") is False or r.get("error"):
        return "failed"
    return "unknown"


def _extract_tx(r):
    for key in ("txHash", "swapTxHash", "transactionHash"):
        if isinstance(r, dict) and r.get(key):
            return r[key]
    if isinstance(r, dict):
        res = r.get("result")
        if isinstance(res, dict):
            return _extract_tx(res)
        out = r.get("stdout")
        if out:
            try:
                b = json.loads(out)
                return _extract_tx(b) or _extract_tx(b.get("data") or {})
            except Exception:
                return None
    return None


def execute_plan(plan, chain, wallet, dry_run=True, runner=None, approvals=None,
                 approval_runner=None, receipt_fn=None, balance_fn=None):
    """执行 plan 中的 swaps；默认 dry-run，不签名。"""
    results = []
    cache = approvals
    for s in plan.get("swaps", []):
        ap = None
        if cache is not None:
            try:
                from exec.approval_check import check as approval_check
                ap = approval_check(chain, wallet, s["token_in"], cache=cache, runner=approval_runner)
                cache = ap.get("cache", cache)
            except Exception:
                ap = None
        cmd = ["onchainos", "swap", "execute", "--chain", chain,
               "--from", s["token_in"], "--to", s["token_out"],
               "--amount", str(s["amount_in"]), "--wallet", wallet,
               "--slippage", str(s.get("slippage_bps", 100) / 100.0),
               "--mev-protection"]
        before_out = None
        balance_error = None
        if not dry_run and balance_fn is not None:
            try:
                before_out = balance_fn(s["token_out"], wallet)
            except Exception as exc:
                balance_error = f"before_balance:{str(exc)[:120]}"
        if dry_run:
            results.append({"dry_run": True, "cmd": cmd, "approval": ap})
            continue
        if runner is None:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            raw = p.stdout or ""
            results.append({"dry_run": False, "cmd": cmd, "returncode": p.returncode,
                            "stdout": raw[-2000:], "raw_stdout_len": len(raw),
                            "stderr": (p.stderr or "")[-2000:],
                            "approval": ap,
                            "_business_status": _classify({"returncode": p.returncode, "stdout": raw}),
                            "tx_hash": _extract_tx({"stdout": raw})})
        else:
            rr = runner(cmd)
            results.append({"dry_run": False, "cmd": cmd, "result": rr, "approval": ap,
                            "tx_hash": _extract_tx(rr)})
        r = results[-1]
        tx = r.get("tx_hash")
        if receipt_fn is not None and not tx:
            r["receipt_error"] = "missing_tx_hash"
        if tx and receipt_fn is not None:
            try:
                rc = receipt_fn(tx)
                if rc is False or (isinstance(rc, dict) and rc.get("status") not in (None, "0x1", 1, True)):
                    r["receipt_error"] = "tx_reverted"
                elif rc is None:
                    r["receipt_error"] = "receipt_unknown"
            except Exception as exc:
                r["receipt_error"] = str(exc)[:200]
        if balance_fn is not None and not r.get("receipt_error"):
            if balance_error:
                r["receipt_error"] = balance_error
            elif before_out is None:
                r["receipt_error"] = "before_balance_missing"
            else:
                try:
                    after_out = balance_fn(s["token_out"], wallet)
                    r["received"] = max(0, int(after_out) - int(before_out))
                    if r["received"] < int(s["min_out"]):
                        r["receipt_error"] = "received_below_min_out"
                except Exception as exc:
                    r["receipt_error"] = f"after_balance:{str(exc)[:120]}"
    refused_count = len(plan.get("refused") or [])
    counts = {"success": 0, "failed": 0, "unknown": 0}
    for r in results:
        if r.get("dry_run"):
            continue
        status = r.get("_business_status") or _classify(r)
        if status == "success" and r.get("receipt_error"):
            status = "failed" if r["receipt_error"] == "tx_reverted" else "unknown"
        r["status"] = status
        counts[status] += 1
    complete = (refused_count == 0 and len(results) > 0
                and counts["success"] == len(results)
                and counts["failed"] == 0 and counts["unknown"] == 0)
    return {"executed": not dry_run, "count": len(results),
            "ok": counts["success"], "failed": counts["failed"],
            "unknown": counts["unknown"], "refused": refused_count,
            "complete": complete, "statuses": counts,
            "results": results}


def main(argv=None):
    ap = argparse.ArgumentParser(description="撤池后卖币 planner（只读）")
    ap.add_argument("--input", required=True, help="position JSON")
    ap.add_argument("--out", default="")
    ap.add_argument("--execute", action="store_true", help="执行 swaps（需登录钱包；默认 dry-run）")
    ap.add_argument("--wallet", default="")
    ap.add_argument("--chain", default="bsc")
    ap.add_argument("--auto-quote", action="store_true", help="缺 path/quote 时用 swap_router 自动报价")
    a = ap.parse_args(argv)
    with open(a.input, encoding="utf-8") as f:
        p = json.load(f)
    quote_fns = None
    if a.auto_quote:
        try:
            from exec.swap_router import quote as swap_quote
            quote_fns = {
                p.get("token0"): (lambda amt, t=p.get("token0"): swap_quote(
                    a.chain, t, p.get("quote_token"), amt, slippage_bps=p.get("slippage_bps", 100))),
                p.get("token1"): (lambda amt, t=p.get("token1"): swap_quote(
                    a.chain, t, p.get("quote_token"), amt, slippage_bps=p.get("slippage_bps", 100))),
            }
        except Exception:
            quote_fns = None
    plan = build_plan(p.get("token0"), p.get("token1"), p.get("amount0"), p.get("amount1"),
                      p.get("quote_token"), p.get("quote_symbol"), p.get("paths"),
                      p.get("min_outs"), p.get("slippage_bps", 100), p.get("max_slippage_bps", 300),
                      p.get("quote_outs"), quote_fns)
    text = json.dumps(plan, ensure_ascii=False, indent=2)
    if a.out:
        open(a.out, "w", encoding="utf-8").write(text + "\n")
    print(text)
    if a.execute and plan["swaps"]:
        if not a.wallet:
            print("refuse: --wallet required with --execute", file=sys.stderr)
            return 2
        result = execute_plan(plan, a.chain, a.wallet, dry_run=False)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result.get("failed") or result.get("unknown") or result.get("refused"):
            return 3
    return 0 if not plan["refused"] else 1


if __name__ == "__main__":
    sys.exit(main())
