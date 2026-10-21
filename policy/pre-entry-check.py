#!/usr/bin/env python3
"""入场前检查（docs/POLICY.md「入场前检查」）：输出 pass/fail 与原因。

用法：python3 policy/pre-entry-check.py --chain bsc --token <地址|符号> --usd 80 [--json]
退出码：0 通过；1 不通过；3 网络/数据失败（视为不通过，fail-closed）。
只用标准库；HTTP 复用 analyze 模块。
"""
import argparse
import json
import os
import sys

# 复用仓库根目录下的 analyze 包（部署时与 policy/ 同级）
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from analyze import core  # noqa: E402

POLICY = os.environ.get("LP_POLICY_FILE", "/etc/lp-policy/policy.json")

# 默认阈值；可在 /etc/lp-policy/policy.json 的 "pre_entry" 里覆盖
DEFAULTS = {
    "max_tax_pct": 5.0,          # 买卖税 >5% 拒绝
    "blacklist_tax_pct": 10.0,   # >10% 拉黑
    "warn_top10_pct": 30.0,      # 前 10 持仓 >30% 只做提示（meme 常态）
    "cap_top10_pct": 50.0,       # >50% 时限制仓位
    "tvl_multiple": 50.0,        # TVL ≥ 仓位 50 倍
    "min_turnover": 1.0,         # 24h 成交 ≥ TVL
    "max_sell_slippage_pct": 5.0,
    "warn_lp_locked_pct": 50.0,  # LP 锁仓 <50% 只做提示（V3 NFT 常态）
}


def load_policy(path=POLICY):
    try:
        with open(path) as f:
            d = json.load(f) or {}
    except Exception:
        d = {}
    out = dict(DEFAULTS)
    out.update({k: float(v) for k, v in (d.get("pre_entry") or {}).items() if k in DEFAULTS})
    return out


def check(r, usd, pol=None, strict=False):
    """对 analyze 结果做规则判定。返回 {pass, reasons[], warnings[], blacklist}。纯函数，便于测试。
    strict=True 时 warnings 也视为不通过（保守模式）。"""
    pol = pol or dict(DEFAULTS)
    fails, warns = [], []
    blacklist = False

    def fail(code, msg):
        fails.append({"code": code, "msg": msg})

    def warn(code, msg):
        warns.append({"code": code, "msg": msg})

    if not r.get("ok"):
        fail("no_pool", f"找不到池子：{r.get('error')}")
        return {"pass": False, "reasons": fails, "warnings": warns, "blacklist": False}

    best = (r.get("pools") or [{}])[0]
    tvl = best.get("tvl_usd") or 0
    sec = r.get("security")
    if not sec:
        # 安全数据缺失按不通过处理
        fail("security_unavailable", f"GoPlus 无数据：{r.get('security_error') or 'unsupported/empty'}")
    else:
        if sec["is_honeypot"]:
            fail("honeypot", "GoPlus 标记为蜜罐")
            blacklist = True
        if sec["cannot_sell_all"]:
            fail("cannot_sell_all", "不能全部卖出")
        tax = max(sec["buy_tax_pct"], sec["sell_tax_pct"])
        if tax > pol["max_tax_pct"]:
            fail("tax", f"买/卖税 {sec['buy_tax_pct']:.1f}%/{sec['sell_tax_pct']:.1f}% > {pol['max_tax_pct']:.0f}%")
        if tax > pol["blacklist_tax_pct"]:
            blacklist = True
        if not sec["owner_renounced"]:
            fail("owner_not_renounced", f"owner 未放弃：{sec['owner']}")
        for k, msg in (("is_mintable", "可增发"), ("can_take_back_ownership", "可收回 owner"),
                       ("hidden_owner", "隐藏 owner"), ("owner_change_balance", "owner 可改余额"),
                       ("slippage_modifiable", "税率可修改"), ("transfer_pausable", "可暂停转账")):
            if sec.get(k):
                fail(k, msg)
        if sec["is_blacklisted"]:
            fail("blacklist_function", "合约有黑名单功能")
        top10 = sec["top10_pct"]
        if top10 > pol["warn_top10_pct"]:
            warn("top10", f"前 10 持仓 {top10:.1f}%（meme/山寨常态，仅提示，不拦截）")
        lp = sec.get("lp_locked_pct")
        if lp is None:
            warn("lp_lock_unknown", "LP 锁仓无数据（V3 NFT 常态），仅提示")
        elif lp < pol["warn_lp_locked_pct"]:
            warn("lp_not_locked", f"LP 锁仓/销毁 {lp:.1f}%（V3 NFT 常态，仅提示）")
        if not sec["is_open_source"]:
            fail("not_open_source", "合约未开源")
        if sec["is_proxy"]:
            warn("proxy", "代理合约，逻辑可升级")

    if tvl < usd * pol["tvl_multiple"]:
        fail("tvl", f"最大池 TVL {core.fmt_usd(tvl)} < 仓位 {pol['tvl_multiple']:.0f} 倍（{core.fmt_usd(usd * pol['tvl_multiple'])}）")
    turn = best.get("turnover")
    if turn is None or turn < pol["min_turnover"]:
        fail("turnover", f"24h 成交/TVL = {turn if turn is not None else '-'} < {pol['min_turnover']}")
    slip = r.get("sell_slippage_pct")
    if slip is None or slip > pol["max_sell_slippage_pct"]:
        fail("sell_slippage", f"跌到下沿卖出滑点 {slip}% > {pol['max_sell_slippage_pct']:.0f}%")
    if (r.get("pool_count") or 0) <= 1:
        warn("single_pool", "只有 1 个池子：仓位减半")
    # 仓位上限：高集中度/未锁 LP 不拦，但限仓
    cap = float(usd)
    if sec and (sec.get("top10_pct") or 0) > pol["cap_top10_pct"]:
        cap = min(cap, 50.0)
    cap = min(cap, tvl * 0.02)
    if sec and (sec.get("lp_locked_pct") or 0) < pol["warn_lp_locked_pct"]:
        cap = min(cap, tvl * 0.01)
    rec = {"max_usd": round(cap, 2), "requested_usd": usd,
           "reason": "top10>50% 限 $50" if sec and (sec.get("top10_pct") or 0) > pol["cap_top10_pct"] else "TVL/流动性限制"}
    return {"pass": (not fails) and (not strict or not warns), "reasons": fails, "warnings": warns,
            "blacklist": blacklist, "recommended": rec}


def run(chain, token, usd, pol=None, onchain_fee=True, strict=False):
    """完整流程：调用 analyze 后判定。网络失败抛 core.HttpError。"""
    r = core.analyze(token, usd, chain, onchain_fee=onchain_fee)
    res = check(r, usd, pol or load_policy(), strict=strict)
    sug = r.get("suggestion") or {}
    return {
        "pass": res["pass"], "chain": r.get("chain", chain), "token": r.get("token") or token,
        "symbol": r.get("symbol"), "usd": usd, "reasons": res["reasons"], "warnings": res["warnings"],
        "recommended": res.get("recommended"),
        "blacklist": res["blacklist"],
        "metrics": {"tvl_usd": ((r.get("pools") or [{}])[0]).get("tvl_usd"), "pool_count": r.get("pool_count"),
                    "our_share_pct": r.get("our_share_pct"), "sell_slippage_pct": r.get("sell_slippage_pct"),
                    "security": r.get("security"), "suggested_usd": sug.get("usd"), "range_pct": sug.get("range_pct")},
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="LP 入场前检查")
    ap.add_argument("--chain", default="bsc")
    ap.add_argument("--token", required=True, help="合约地址或符号")
    ap.add_argument("--usd", type=float, default=80.0)
    ap.add_argument("--no-onchain", action="store_true")
    ap.add_argument("--json", action="store_true", help="只输出 JSON")
    ap.add_argument("--strict", action="store_true", help="warnings 也视为不通过")
    a = ap.parse_args(argv)
    try:
        out = run(a.chain, a.token, a.usd, onchain_fee=not a.no_onchain, strict=a.strict)
    except core.HttpError as e:
        print(json.dumps({"pass": False, "error": "http_error", "detail": str(e)}, ensure_ascii=False))
        return 3
    print(json.dumps(out, ensure_ascii=False, indent=None if a.json else 2))
    if not a.json:
        head = "✅ 通过" if out["pass"] else "❌ 不通过"
        lines = [f"【入场检查】{out['symbol'] or out['token']} @ {out['chain']} ${a.usd:.0f} · {head}"]
        lines += [f"  ✗ {x['msg']}" for x in out["reasons"]]
        lines += [f"  ! {x['msg']}" for x in out["warnings"]]
        rec = out.get("recommended") or {}
        if rec.get("max_usd") and rec["max_usd"] < a.usd:
            lines.append(f"  建议仓位 ${rec['max_usd']:.2f}（请求 ${a.usd:.0f}，{rec.get('reason','')}）")
        if out["blacklist"]:
            lines.append("  ⛔ 建议拉黑")
        print("\n".join(lines), file=sys.stderr)
    return 0 if out["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
