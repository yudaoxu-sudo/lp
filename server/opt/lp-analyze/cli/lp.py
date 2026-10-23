#!/usr/bin/env python3
"""统一 LP CLI：analyze / precheck / status / report / open / close。

设计：只做编排，不重复实现已有模块。
- analyze → analyze.core
- precheck → policy/pre-entry-check.py
- status/report → /var/lib/lp-ledger/ledger.db
- open/close → exec/lpexec.mjs（node）
"""
import argparse
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

DB = os.environ.get("LP_LEDGER_DB", "/var/lib/lp-ledger/ledger.db")
NODE = os.environ.get("LP_NODE", "node")
LPEXEC = os.environ.get("LP_LPEXEC") or ("/opt/lp-exec/lpexec.mjs" if os.path.exists("/opt/lp-exec/lpexec.mjs") else os.path.join(ROOT, "exec", "lpexec.mjs"))
CAST = os.environ.get("LP_CAST") or os.path.expanduser("~/.foundry/bin/cast")
ONCHAINOS = os.environ.get("LP_ONCHAINOS") or "/root/.local/bin/onchainos"
RPC = os.environ.get("LP_BSC_RPC") or "https://bsc-dataseed.bnbchain.org"
ADD_EXEC = os.environ.get("LP_ADD_EXEC") or ("/opt/lp-scripts/add_exec.py" if os.path.exists("/opt/lp-scripts/add_exec.py") else os.path.join(ROOT, "exec", "add_exec.py"))
HELPER = os.environ.get("LP_EXIT_HELPER") or "0xcE819afA4bD15E6c9d23A817e91805e00C6fb3A4"
CLAIM = os.environ.get("LP_CLAIM") or ("/opt/lp-exec/claim.py" if os.path.exists("/opt/lp-exec/claim.py") else os.path.join(ROOT, "exec", "claim.py"))
INCREASE = os.environ.get("LP_INCREASE") or ("/opt/lp-exec/increase.py" if os.path.exists("/opt/lp-exec/increase.py") else os.path.join(ROOT, "exec", "increase.py"))


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _db(path=None):
    p = path or DB
    c = sqlite3.connect(p, timeout=20)
    c.row_factory = sqlite3.Row
    return c


def status_rows(db_path=None):
    """返回未关闭仓位的最新快照。"""
    c = _db(db_path)
    try:
        return c.execute("""
            SELECT p.id,p.pair,p.entry_value_usd,p.status AS pstatus,p.closed_at,
                   s.at,s.status,s.value_usd,s.net_pnl_pct,s.out_minutes,s.tvl_usd,s.our_share_pct
            FROM positions p JOIN snapshots s ON s.position_id=p.id
            WHERE s.at=(SELECT MAX(s2.at) FROM snapshots s2 WHERE s2.position_id=p.id)
              AND p.closed_at IS NULL
            ORDER BY p.id
        """).fetchall()
    finally:
        c.close()


def fmt_status(rows):
    if not rows:
        return "没有未关闭的 LP 仓位"
    lines = [f"{'仓位':<14}{'状态':<14}{'净值':>10}{'NetPnL':>9}{'出界m':>7}{'TVL':>11}{'占比%':>8}"]
    for r in rows:
        v = r["value_usd"]
        tvl = r["tvl_usd"]
        val_str = f"${v:.2f}" if v is not None else "-"
        pnl_str = f"{r['net_pnl_pct']:+.1f}%" if r["net_pnl_pct"] is not None else "-"
        om_str = f"{r['out_minutes']:.0f}" if r["out_minutes"] is not None else "-"
        tvl_str = f"${tvl/1000:.1f}K" if tvl else "-"
        share_str = f"{r['our_share_pct']:.2f}" if r["our_share_pct"] is not None else "-"
        lines.append(f"{r['pair'][:12]:<14}{str(r['status'])[:12]:<14}"
                     f"{val_str:>10}"
                     f"{pnl_str:>9}"
                     f"{om_str:>7}"
                     f"{tvl_str:>11}"
                     f"{share_str:>8}")
    return "\n".join(lines)


def report_rows(days=7, db_path=None):
    """每个仓位：入场、当前、NetPnL、出界、操作次数。"""
    c = _db(db_path)
    try:
        since = f"-{int(days)} days"
        rows = c.execute("""
            SELECT p.id,p.pair,p.entry_value_usd,p.closed_at,
                   s.at,s.status,s.value_usd,s.net_pnl_pct,s.out_minutes,
                   (SELECT COUNT(*) FROM actions a WHERE a.position_id=p.id AND a.at >= datetime('now', ?)) AS actions
            FROM positions p JOIN snapshots s ON s.position_id=p.id
            WHERE s.at=(SELECT MAX(s2.at) FROM snapshots s2 WHERE s2.position_id=p.id)
              AND COALESCE(p.status,'') != 'closed'
            ORDER BY p.id
        """, (since,)).fetchall()
        return rows
    finally:
        c.close()


def fmt_report(rows):
    if not rows:
        return "账本为空"
    lines = [f"{'仓位':<14}{'入场':>10}{'当前':>10}{'NetPnL':>9}{'出界m':>7}{'操作':>6}"]
    for r in rows:
        e = r["entry_value_usd"] or 0
        v = r["value_usd"]
        val_str = f"${v:.2f}" if v is not None else "-"
        pnl_str = f"{r['net_pnl_pct']:+.1f}%" if r["net_pnl_pct"] is not None else "-"
        om_str = f"{r['out_minutes']:.0f}" if r["out_minutes"] is not None else "-"
        lines.append(f"{r['pair'][:12]:<14}{f'${e:.2f}':>10}"
                     f"{val_str:>10}"
                     f"{pnl_str:>9}"
                     f"{om_str:>7}"
                     f"{r['actions']:>6}")
    return "\n".join(lines)


def cmd_analyze(a):
    from analyze import core
    r = core.analyze(a.token, a.usd, a.chain)
    print(core.summary(r))
    return 0 if r.get("ok") else 1


def cmd_precheck(a):
    mod = _load(os.path.join(ROOT, "policy", "pre-entry-check.py"), "lp_precheck")
    out = mod.run(a.chain, a.token, a.usd, onchain_fee=not a.no_onchain)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("pass") else 1


def _run(cmd):
    p = subprocess.run(cmd, text=True)
    return p.returncode


def cmd_increase(a):
    cmd = [sys.executable, INCREASE,
           "--nft", a.nft, "--wallet", a.wallet, "--signer", a.signer,
           "--amount0", a.amount0, "--amount1", a.amount1]
    if a.npm:
        cmd += ["--npm", a.npm]
    if a.rpc:
        cmd += ["--rpc", a.rpc]
    if a.slippage_bps is not None:
        cmd += ["--slippage-bps", str(a.slippage_bps)]
    if a.confirm:
        cmd += ["--confirm", a.confirm]
    elif a.dry_run:
        cmd.append("--dry-run")
    return _run(cmd)


def cmd_claim(a):
    cmd = [sys.executable, CLAIM,
           "--nft", a.nft, "--wallet", a.wallet, "--signer", a.signer]
    if a.npm:
        cmd += ["--npm", a.npm]
    if a.rpc:
        cmd += ["--rpc", a.rpc]
    if a.confirm:
        cmd += ["--confirm", a.confirm]
    elif a.dry_run:
        cmd.append("--dry-run")
    return _run(cmd)


def cmd_watch_add(a):
    try:
        from watchlist.promote import load_candidates, find_candidate, promote
    except Exception as e:
        print(f"watchlist import failed: {e}", file=sys.stderr)
        return 2
    try:
        cands = load_candidates(a.candidates)
        candidate = find_candidate(cands, pool=a.pool, symbol=a.symbol)
        config = promote(a.config, candidate, fee=a.fee)
    except Exception as e:
        print(f"watch-add failed: {e}", file=sys.stderr)
        return 2
    print(json.dumps({"ok": True, "promoted": config[-1], "count": len(config)}, ensure_ascii=False))
    return 0


def cmd_plan_add(a):
    """区间建议 + 加池预览一步生成，不签名。"""
    try:
        from analyze.range_to_add import plan_add
    except Exception as e:
        print(f"range_to_add import failed: {e}", file=sys.stderr)
        return 2
    try:
        out = plan_add(
            a.token, a.amount, a.wallet, chain=a.chain, pool=a.pool,
            holding_days=a.days, target_prob=a.prob, risk=a.risk,
            slippage_bps=a.slippage_bps,
        )
    except Exception as e:
        print(f"plan-add failed: {e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    r = out["range"]; p = out["preview"]
    print(f"池子   {r['pool']}")
    print(f"区间   {r['tick_lower']} → {r['tick_upper']}（宽 {r['width_pct']:.1f}%）")
    print(f"APR    {r['apr']*100:,.1f}%   出界 {r['out_of_range_prob']*100:.1f}%   IL {r['il_at_boundary']*100:.1f}%")
    print(f"需要   {p['amount0_raw']} / {p['amount1_raw']}（raw）")
    print(f"NPM    {p['npm']}")
    print(f"模拟   {'ok' if p['simulation']['ok'] else '未通过：' + str(p['simulation']['error'])[:120]}")
    return 0


def cmd_add(a):
    cmd = [sys.executable, ADD_EXEC, "--preview", a.preview, "--signer", a.signer]
    if a.confirm:
        cmd += ["--confirm", a.confirm]
    if a.dry_run:
        cmd.append("--dry-run")
    return _run(cmd)


def cmd_add_preview(a):
    """只读加池预览：算数量、生成 calldata、eth_call 模拟；不签名。"""
    try:
        from analyze.add_preview import preview
    except Exception as e:
        print(f"add_preview import failed: {e}", file=sys.stderr)
        return 2
    try:
        out = preview(
            a.pool, a.amount, a.tick_lower, a.tick_upper, a.wallet,
            token_in=a.token_in, slippage_bps=a.slippage_bps,
            rpc=a.rpc, dex=a.dex,
        )
    except Exception as e:
        print(f"add-preview failed: {e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    t0, t1 = out["token0"], out["token1"]
    print(f"池子   {out['dex']} {out['pool']}  fee {out['fee']/10000:.2f}%  tick {out['tick']}")
    print(f"区间   {out['tick_lower']} → {out['tick_upper']}  (spacing {out['tick_spacing']})")
    print(f"需要   {out['amount0_raw']/10**t0['decimals']:.8g} {t0['symbol']} + "
          f"{out['amount1_raw']/10**t1['decimals']:.8g} {t1['symbol']}")
    print(f"最小   {out['amount0_min_raw']/10**t0['decimals']:.8g} {t0['symbol']} + "
          f"{out['amount1_min_raw']/10**t1['decimals']:.8g} {t1['symbol']}")
    print(f"NPM    {out['npm']}")
    print(f"模拟   {'ok tokenId ' + str(out['simulation']['token_id']) if out['simulation']['ok'] else '未通过：' + str(out['simulation']['error'])[:160]}")
    print("calldata:", out["calldata"][:66] + "…")
    return 0


def cmd_range(a):
    """只读 LP 区间建议；不生成交易。"""
    try:
        from analyze.range_advisor import advise_range
    except Exception as e:
        print(f"range_advisor import failed: {e}", file=sys.stderr)
        return 2
    try:
        out = advise_range(
            a.token, a.amount, chain=a.chain, pool_address=a.pool,
            holding_days=a.days, target_prob=a.prob, risk=a.risk,
        )
    except Exception as e:
        print(f"range failed: {e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    p = out["pool"]
    rec = out["recommended"]
    print(f"池子   {p.get('dex')} {p.get('address')}")
    print(f"价格   {out['current_price']:.8g} {p.get('price_unit', '')}")
    print(f"TVL    ${p.get('tvl_usd', 0):,.0f}   24h ${p.get('volume_24h_usd', 0):,.0f}   fee {p.get('fee', 0)*100:.2f}%")
    print()
    print(f"推荐区间  {rec['lower']:.8g} – {rec['upper']:.8g}  (宽度 {rec['width_pct']:.1f}%)")
    print(f"  tick     {rec['tick_lower']} – {rec['tick_upper']}")
    print(f"  APR      {rec['apr']*100:,.1f}%")
    print(f"  出界概率 {rec['out_of_range_prob']*100:.1f}%")
    print(f"  边界 IL  {rec['il_at_boundary']*100:.1f}%")
    print(f"  net_score {rec['net_score']:.4f}")
    print()
    for i, alt in enumerate(out.get("alternatives", []), 1):
        print(f"备选 {i}   {alt['lower']:.8g} – {alt['upper']:.8g}  "
              f"宽度 {alt['width_pct']:.1f}%  APR {alt['apr']*100:,.1f}%  "
              f"出界 {alt['out_of_range_prob']*100:.1f}%")
    if out.get("warnings"):
        print()
        for w in out["warnings"]:
            print(f"! {w}")
    return 0


def cmd_open(a):
    cmd = [NODE, LPEXEC, "execute", "--intent", a.intent, "--confirm", a.confirm]
    if a.preview_id:
        cmd += ["--preview-id", a.preview_id]
    if a.approve:
        cmd += ["--approve"]
    return _run(cmd)


def _cast_calldata(sig, argv):
    p = subprocess.run([CAST, "calldata", sig] + argv, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip()[:300])
    return p.stdout.strip()


def cmd_exit(a):
    """调用 ExitHelper.exit：撤池 + 3 批 swap + 回款 + 销毁 NFT。"""
    path = "[" + ",".join(a.path.split(",")) + "]"
    tranches = "[" + ",".join(a.tranches.split(",")) + "]"
    mins = "[" + ",".join(a.mins.split(",")) + "]"
    deadline = a.deadline or (int(time.time()) + 1200)
    sig = ("exit(uint256,uint128,uint256,uint256,address,address,address[],"
           "uint16[3],uint256[3],uint256)")
    argv = [str(a.nft), str(a.liquidity), str(a.amount0_min), str(a.amount1_min),
            a.token_in, a.token_out, path, tranches, mins, str(deadline)]
    try:
        data = _cast_calldata(sig, argv)
    except Exception as e:
        print(f"calldata error: {e}", file=sys.stderr)
        return 2
    cmd = [ONCHAINOS, "wallet", "contract-call", "--chain", "bsc",
           "--to", a.helper, "--input-data", data]
    if not a.dry_run and str(a.confirm) != str(a.nft):
        print("refuse: pass --confirm <nft> to execute", file=sys.stderr)
        return 2
    if a.dry_run:
        print("cast calldata " + sig + " " + " ".join(argv))
        print(" ".join(cmd))
        return 0
    return _run(cmd)


def cmd_close(a):
    cmd = [NODE, LPEXEC, "preview", "remove", "--nft", str(a.nft), "--ratio", str(a.ratio),
           "--category", a.category]
    return _run(cmd)


def cmd_status(a):
    print(fmt_status(status_rows(a.db)))
    return 0


def cmd_realized(a):
    from analyze.realized import rows, summary
    r = rows(a.db or DB, a.days)
    if a.json:
        print(json.dumps({"rows": r, "summary": summary(r)}, ensure_ascii=False, indent=2))
        return 0
    if not r:
        print("没有已平仓记录")
        return 0
    print(f"{'仓位':<14}{'入场':>9}{'回款':>9}{'PnL':>9}{'%':>8}{'平仓':>22}")
    for x in r:
        e = f"${x['entry_usd']:.2f}" if x["entry_usd"] is not None else "-"
        v = f"${x['realized_usd']:.2f}" if x["realized_usd"] is not None else "-"
        p = f"${x['pnl_usd']:+.2f}" if x["pnl_usd"] is not None else "-"
        pct = f"{x['pnl_pct']:+.1f}%" if x["pnl_pct"] is not None else "-"
        print(f"{x['pair'][:12]:<14}{e:>9}{v:>9}{p:>9}{pct:>8}{(x['closed_at'] or '-')[:19]:>22}")
    s = summary(r)
    print(f"\n合计 入场 ${s['total_entry_usd'] or 0:.2f}  回款 ${s['total_realized_usd'] or 0:.2f}  PnL ${s['total_pnl_usd'] or 0:+.2f}")
    return 0


def cmd_report(a):
    print(fmt_report(report_rows(a.days, a.db)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="lp", description="LP 统一 CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("analyze", help="分析币种/池子")
    p.add_argument("token")
    p.add_argument("--usd", type=float, default=80.0)
    p.add_argument("--chain", default="bsc")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("precheck", help="入场前安全检查")
    p.add_argument("token")
    p.add_argument("--usd", type=float, default=80.0)
    p.add_argument("--chain", default="bsc")
    p.add_argument("--no-onchain", action="store_true")
    p.set_defaults(func=cmd_precheck)

    p = sub.add_parser("status", help="当前持仓")
    p.add_argument("--db")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("realized", help="已平仓 PnL")
    p.add_argument("--days", type=int, default=365)
    p.add_argument("--db", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_realized)

    p = sub.add_parser("report", help="周期报表")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--db")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("increase", help="增加已有 V3 NFT 流动性（默认 dry-run）")
    p.add_argument("--nft", required=True)
    p.add_argument("--wallet", required=True)
    p.add_argument("--signer", choices=["okx", "binance"], required=True)
    p.add_argument("--amount0", required=True)
    p.add_argument("--amount1", required=True)
    p.add_argument("--npm", default=None)
    p.add_argument("--rpc", default=None)
    p.add_argument("--slippage-bps", type=int, default=50)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--confirm", default=None)
    p.set_defaults(func=cmd_increase)

    p = sub.add_parser("claim", help="领取 V3 LP 手续费（默认 dry-run）")
    p.add_argument("--nft", required=True)
    p.add_argument("--wallet", required=True)
    p.add_argument("--signer", choices=["okx", "binance"], required=True)
    p.add_argument("--npm", default=None)
    p.add_argument("--rpc", default=None)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--confirm", default=None)
    p.set_defaults(func=cmd_claim)

    p = sub.add_parser("watch-add", help="把扫描候选加入 watchlist")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--pool")
    g.add_argument("--symbol")
    p.add_argument("--config", default="/opt/lp-watch/config.json")
    p.add_argument("--candidates", default="/var/log/lp-scan/latest.json")
    p.add_argument("--fee", type=float, default=None)
    p.set_defaults(func=cmd_watch_add)

    p = sub.add_parser("plan-add", help="区间建议+加池预览（只读）")
    p.add_argument("token")
    p.add_argument("--amount", type=float, required=True)
    p.add_argument("--wallet", required=True)
    p.add_argument("--chain", default="bsc")
    p.add_argument("--pool", default=None)
    p.add_argument("--days", type=float, default=7.0)
    p.add_argument("--prob", type=float, default=0.75)
    p.add_argument("--risk", choices=["conservative", "balanced", "aggressive"], default="balanced")
    p.add_argument("--slippage-bps", type=int, default=50)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_plan_add)

    p = sub.add_parser("add", help="执行已预览的加池（授权+mint）")
    p.add_argument("--preview", required=True)
    p.add_argument("--signer", choices=["okx", "binance"], default="okx")
    p.add_argument("--confirm", default="")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("add-preview", help="加池只读预览（不签名）")
    p.add_argument("--pool", required=True)
    p.add_argument("--amount", type=float, required=True)
    p.add_argument("--tick-lower", type=int, required=True)
    p.add_argument("--tick-upper", type=int, required=True)
    p.add_argument("--wallet", required=True)
    p.add_argument("--token-in", default=None)
    p.add_argument("--slippage-bps", type=int, default=50)
    p.add_argument("--dex", choices=["pancake", "uniswap"], default=None)
    p.add_argument("--rpc", default=RPC)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_add_preview)

    p = sub.add_parser("range", help="LP 区间建议（只读）")
    p.add_argument("token")
    p.add_argument("--amount", type=float, default=100.0)
    p.add_argument("--chain", default="bsc")
    p.add_argument("--pool", default=None)
    p.add_argument("--days", type=float, default=7.0)
    p.add_argument("--prob", type=float, default=0.75)
    p.add_argument("--risk", choices=["conservative", "balanced", "aggressive"], default="balanced")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_range)

    p = sub.add_parser("open", help="执行已预览的 intent")
    p.add_argument("--intent", required=True)
    p.add_argument("--confirm", required=True)
    p.add_argument("--preview-id")
    p.add_argument("--approve", action="store_true")
    p.set_defaults(func=cmd_open)

    p = sub.add_parser("exit", help="调用 ExitHelper 撤池+换币+回款")
    p.add_argument("--nft", required=True)
    p.add_argument("--liquidity", required=True)
    p.add_argument("--token-in", required=True)
    p.add_argument("--token-out", required=True)
    p.add_argument("--path", required=True, help="逗号分隔，如 TOKEN,WBNB,USDT")
    p.add_argument("--tranches", default="5000,3000,2000", help="三批 bps，逗号分隔")
    p.add_argument("--mins", default="0,0,0", help="三批最小 out，逗号分隔")
    p.add_argument("--amount0-min", default="0")
    p.add_argument("--amount1-min", default="0")
    p.add_argument("--helper", default=HELPER)
    p.add_argument("--deadline", type=int, default=0)
    p.add_argument("--confirm", default="", help="执行时必须等于 --nft")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_exit)

    p = sub.add_parser("close", help="预览撤池")
    p.add_argument("--nft", required=True)
    p.add_argument("--ratio", type=float, default=0.5)
    p.add_argument("--category", default="meme")
    p.set_defaults(func=cmd_close)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
