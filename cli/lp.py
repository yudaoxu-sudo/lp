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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

DB = os.environ.get("LP_LEDGER_DB", "/var/lib/lp-ledger/ledger.db")
NODE = os.environ.get("LP_NODE", "node")
LPEXEC = os.environ.get("LP_LPEXEC") or ("/opt/lp-exec/lpexec.mjs" if os.path.exists("/opt/lp-exec/lpexec.mjs") else os.path.join(ROOT, "exec", "lpexec.mjs"))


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


def cmd_open(a):
    cmd = [NODE, LPEXEC, "execute", "--intent", a.intent, "--confirm", a.confirm]
    if a.preview_id:
        cmd += ["--preview-id", a.preview_id]
    if a.approve:
        cmd += ["--approve"]
    return _run(cmd)


def cmd_close(a):
    cmd = [NODE, LPEXEC, "preview", "remove", "--nft", str(a.nft), "--ratio", str(a.ratio),
           "--category", a.category]
    return _run(cmd)


def cmd_status(a):
    print(fmt_status(status_rows(a.db)))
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

    p = sub.add_parser("report", help="周期报表")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--db")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("open", help="执行已预览的 intent")
    p.add_argument("--intent", required=True)
    p.add_argument("--confirm", required=True)
    p.add_argument("--preview-id")
    p.add_argument("--approve", action="store_true")
    p.set_defaults(func=cmd_open)

    p = sub.add_parser("close", help="预览撤池")
    p.add_argument("--nft", required=True)
    p.add_argument("--ratio", type=float, default=0.5)
    p.add_argument("--category", default="meme")
    p.set_defaults(func=cmd_close)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
