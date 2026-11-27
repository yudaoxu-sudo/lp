#!/usr/bin/env python3
"""Evaluate LP policy on latest ledger snapshots and send Telegram P0/P1 alerts.

状态机（docs/POLICY.md）：in_range / near_upper / near_lower / out_above / out_below /
soft_stop / hard_stop / emergency_exit / take_profit / chase。
只告警、不自动执行；告警写 SQLite actions，状态/事件写 policy_state / policy_events / blacklist。
evaluate() 是纯函数，tests/test_policy.py 覆盖。
"""
import sqlite3, json, os, sys, math, datetime, urllib.request, urllib.parse

DB = os.environ.get("LP_LEDGER_DB", "/var/lib/lp-ledger/ledger.db")
STATE = os.environ.get("LP_POLICY_STATE", "/var/lib/lp-policy/state.json")
POLICY = os.environ.get("LP_POLICY_FILE", "/etc/lp-policy/policy.json")

# 默认参数；/etc/lp-policy/policy.json 同名键覆盖
DEFAULTS = {
    "soft_stop_pct": -10, "hard_stop_pct": -18,
    "out_confirm_min": 30, "out_buffer_pct": 3,
    "near_frac": 0.1,                       # 距边界 10% 视为 near
    "tp_range_pos": 0.8, "tp_partial_pct": 40, "tp_fee_ratio": 0.2, "tp_fee_withdraw_pct": 30,
    "emergency_drop_24h": -25, "emergency_tvl_drop_pct": -50,
    "chase_max_24h": 2, "chase_cooldown_h": 6, "chase_pullback_pct": 1.0, "chase_min_chg24": -10,
    "fee_apr_min": 15, "default_fee_rate": 0.0025,
    "stop_blacklist_count": 2, "blacklist_days": 7,
    "max_pool_share_pct": 2,
}
STOP_STATES = ("soft_stop", "hard_stop", "emergency_exit")
STATE_ZH = {"in_range": "区间内", "near_upper": "接近上界", "near_lower": "接近下界", "out_above": "已涨破上界（出区间）",
            "out_below": "已跌破下界（出区间）", "soft_stop": "软止损", "hard_stop": "硬止损", "emergency_exit": "紧急退出",
            "take_profit": "止盈", "chase": "可追涨"}

POLICY_SCHEMA = """
CREATE TABLE IF NOT EXISTS policy_state(position_id TEXT PRIMARY KEY, state TEXT, since TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS policy_events(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, ts REAL,
  position_id TEXT, token TEXT, kind TEXT, details TEXT);
CREATE TABLE IF NOT EXISTS blacklist(token TEXT PRIMARY KEY, until_ts REAL, reason TEXT, at TEXT);
"""

def load(p, d=None):
    try:
        with open(p) as f: return json.load(f)
    except Exception: return d

def save(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w") as f: json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, p)

def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def ts_of(at):
    try: return datetime.datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()
    except Exception: return None

def tg(token, chat, text):
    body = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode()).get("result", {}).get("message_id")

def range_metrics(tick, lo, hi, inverted=False):
    """与 ledger.range_metrics 一致：老快照没写 range_pos 时现算。"""
    if tick is None or lo is None or hi is None or hi <= lo:
        return None, None, None
    pos = (tick - lo) / (hi - lo)
    if inverted: pos = 1.0 - pos
    if pos > 1:
        return pos, "out_above", (1.0001 ** abs((tick - hi) if not inverted else (lo - tick)) - 1) * 100
    if pos < 0:
        return pos, "out_below", (1 - 1.0001 ** (-abs((lo - tick) if not inverted else (tick - hi)))) * 100
    return pos, "in_range", 0.0

# ---------------- 纯函数 ----------------

def _streak_minutes(seq, pred, t_now):
    """seq 按时间升序（含当前）；返回末尾连续满足 pred 的持续分钟数。"""
    first = None
    for s in reversed(seq):
        if pred(s): first = s
        else: break
    if not first or first.get("ts") is None: return 0.0
    return max(0.0, (t_now - first["ts"]) / 60.0)

def _recent(tss, t_now, hours):
    return [t for t in (tss or []) if t is not None and t_now - t <= hours * 3600]

def evaluate(snapshot, policy=None, history=None):
    """纯函数：根据当前快照 + 历史给出状态与告警。

    snapshot：net_pnl_pct / range_pos / price_status / out_pct / out_minutes / fees_usd / entry_value_usd /
              chg24 / tvl_usd / vol24 / ts / fee_rate（可选）
    history：snaps（之前 24h 快照，升序）/ stops / chases（事件时间戳）/ blacklist_until / tp_done / prev_state
    返回：{state, level, action, reason, reasons[], events[]}；events 由调用方持久化（stop/chase/blacklist/tp:*）
    """
    pol = dict(DEFAULTS); pol.update(policy or {})
    h = history or {}
    s = snapshot
    t = s.get("ts") or datetime.datetime.now(datetime.timezone.utc).timestamp()
    seq = list(h.get("snaps") or []) + [s]
    net = s.get("net_pnl_pct"); net = 0.0 if net is None else net
    ps = s.get("price_status") or "in_range"
    rp = s.get("range_pos")
    out_pct = s.get("out_pct") or 0.0
    buf = float(pol["out_buffer_pct"]); confirm = float(pol["out_confirm_min"])
    tp_done = set(h.get("tp_done") or [])
    reasons, events = [], []
    blacklisted = (h.get("blacklist_until") or 0) > t

    # 出界幅度 ≥ buffer 的持续时间
    above_buf_min = _streak_minutes(seq, lambda x: x.get("price_status") == "out_above" and (x.get("out_pct") or 0) >= buf, t)
    below_buf_min = _streak_minutes(seq, lambda x: x.get("price_status") == "out_below" and (x.get("out_pct") or 0) >= buf, t)
    out_min = _streak_minutes(seq, lambda x: x.get("price_status") == ps, t) if ps != "in_range" else 0.0
    out_min = max(out_min, s.get("out_minutes") or 0.0) if ps != "in_range" else 0.0

    # TVL 相对 24h 内最高值的跌幅
    tvls = [x.get("tvl_usd") for x in seq if x.get("tvl_usd")]
    tvl_drop = ((s["tvl_usd"] / max(tvls) - 1) * 100) if s.get("tvl_usd") and tvls else None
    chg = s.get("chg24")

    state = level = action = reason = None

    # 1) 紧急退出：24h 跌 >25% 或 TVL -50%
    if chg is not None and chg <= pol["emergency_drop_24h"]:
        state, level, reason, action = "emergency_exit", "P0", "emergency_drop_24h", f"24h 跌 {chg:.1f}%：紧急退出，全撤"
    elif tvl_drop is not None and tvl_drop <= pol["emergency_tvl_drop_pct"]:
        state, level, reason, action = "emergency_exit", "P0", "emergency_tvl_drop", f"TVL 较 24h 高点 {tvl_drop:.0f}%：紧急退出，全撤"
    # 2) 硬止损
    elif net <= pol["hard_stop_pct"]:
        state, level, reason, action = "hard_stop", "P0", "hard_stop", "硬止损：立即撤池，不等确认"
    # 3) 软止损：NetPnL 或出下界 -3% 持续 30 分钟
    elif ps == "out_below" and below_buf_min >= confirm:
        state, level, reason, action = "soft_stop", "P0", "out_below_buffer_30m", f"出下界 -{out_pct:.1f}% 已 {below_buf_min:.0f} 分钟：软止损撤池"
    elif net <= pol["soft_stop_pct"]:
        state, level, reason, action = "soft_stop", "P1", "soft_stop", "软止损：撤 50%，重新评估"
    # 4) 止盈
    elif ps == "out_above" and above_buf_min >= confirm:
        state, level, reason, action = "take_profit", "P1", "tp_out_above_30m", f"出上界 +{out_pct:.1f}% 已 {above_buf_min:.0f} 分钟：全撤锁 USDT"
    elif s.get("fees_usd") and s.get("entry_value_usd") and s["fees_usd"] >= pol["tp_fee_ratio"] * s["entry_value_usd"] and "fee" not in tp_done:
        state, level, reason = "take_profit", "P1", "tp_fee_ge_20pct"
        action = f"未领手续费 ${s['fees_usd']:.2f} ≥ 本金 {pol['tp_fee_ratio'] * 100:.0f}%：领费 + 撤 {pol['tp_fee_withdraw_pct']:.0f}%"
        events.append("tp:fee")
    elif ps == "in_range" and rp is not None and rp >= pol["tp_range_pos"] and "range80" not in tp_done:
        state, level, reason = "take_profit", "P1", "tp_range_pos_80"
        action = f"区间位置 {rp * 100:.0f}%：撤 30–50%（建议 {pol['tp_partial_pct']:.0f}%）"
        events.append("tp:range80")

    # 5) 追涨：出过上界后回踩到上沿附近 + 条件
    if state is None:
        window = [x for x in seq[:-1] if x.get("ts") is not None and t - x["ts"] <= 24 * 3600]
        peak = max([x.get("out_pct") or 0 for x in window if x.get("price_status") == "out_above"], default=0)
        broke_out = peak > 0
        pulled_back = broke_out and ((ps == "out_above" and out_pct <= pol["chase_pullback_pct"] and peak - out_pct >= 0.5)
                                     or (ps == "in_range" and rp is not None and rp >= 1 - pol["near_frac"]))
        if pulled_back:
            fee_rate = s.get("fee_rate") or pol["default_fee_rate"]
            apr = (s["vol24"] * fee_rate * 365 / s["tvl_usd"] * 100) if s.get("vol24") and s.get("tvl_usd") else None
            chases = _recent(h.get("chases"), t, 24)
            block = []
            if blacklisted: block.append("blacklisted")
            if len(chases) >= pol["chase_max_24h"]: block.append("chase_max_24h")
            if chases and t - max(chases) < pol["chase_cooldown_h"] * 3600: block.append("chase_cooldown")
            if apr is not None and apr < pol["fee_apr_min"]: block.append("fee_apr_low")
            if chg is not None and chg < pol["chase_min_chg24"]: block.append("chg24_weak")
            # 出界 +3% 超 30 分钟（已跑远）的窗口内不追
            ran_away = _streak_minutes([x for x in window], lambda x: x.get("price_status") == "out_above" and (x.get("out_pct") or 0) >= buf,
                                       window[-1]["ts"] if window else t) >= confirm
            if ran_away: block.append("ran_away")
            if not block:
                state, level, reason = "chase", "P2", "chase_pullback"
                action = f"出界后回踩（峰值 +{peak:.1f}%）：可在上沿上方重开区间" + (f"，FeeAPR {apr:.0f}%" if apr is not None else "")
                events.append("chase")
            else:
                reasons.append("chase_blocked:" + ",".join(block))

    # 6) 出界 / 接近 / 区间内
    if state is None:
        if ps in ("out_above", "out_below"):
            state = ps
            if out_min >= confirm:
                level, reason, action = "P1", "out_of_range_30m", "出区间已超 30 分钟：撤池或重开区间"
        elif rp is not None and rp >= 1 - pol["near_frac"]:
            state = "near_upper"
        elif rp is not None and rp <= pol["near_frac"]:
            state = "near_lower"
        else:
            state = "in_range"

    # 拉黑：进入止损态记一次 stop；24h 内达到 2 次 → 拉黑 7 天
    if state in STOP_STATES and h.get("prev_state") not in STOP_STATES:
        events.append("stop")
        if len(_recent(h.get("stops"), t, 24)) + 1 >= pol["stop_blacklist_count"]:
            events.append("blacklist")
            reasons.append(f"24h 内第 {len(_recent(h.get('stops'), t, 24)) + 1} 次止损：拉黑 {pol['blacklist_days']} 天")
    if reason: reasons.insert(0, reason)
    return {"state": state, "level": level, "action": action, "reason": reason, "reasons": reasons, "events": events,
            "manual_required": False,
            "metrics": {"out_minutes": out_min, "above_buf_min": above_buf_min, "below_buf_min": below_buf_min, "tvl_drop_pct": tvl_drop}}

# ---------------- 持久化与告警 ----------------

def _row(r):
    return {k: r[k] for k in r.keys()}

def build_inputs(c, r, pol):
    """从 ledger 行构造 evaluate 的 snapshot/history。"""
    d = _row(r)
    if d.get("range_pos") is None or d.get("price_status") is None:
        rp, ps, op = range_metrics(d.get("tick"), d.get("tick_lower"), d.get("tick_upper"), d.get("price_inverted"))
        d.setdefault("range_pos", rp); d["range_pos"] = d["range_pos"] if d["range_pos"] is not None else rp
        d["price_status"] = d.get("price_status") or ps; d["out_pct"] = d.get("out_pct") if d.get("out_pct") is not None else op
    d["ts"] = ts_of(d["at"])
    d["fee_rate"] = ((pol.get("positions") or {}).get(d["id"]) or {}).get("fee_rate")
    t = d["ts"] or 0
    snaps = []
    for x in c.execute("SELECT * FROM snapshots WHERE position_id=? AND at<? ORDER BY at", (d["id"], d["at"])).fetchall():
        x = _row(x); x["ts"] = ts_of(x["at"])
        if x["ts"] is None or t - x["ts"] > 24 * 3600: continue
        if x.get("price_status") is None:
            rp, ps, op = range_metrics(x.get("tick"), d.get("tick_lower"), d.get("tick_upper"), d.get("price_inverted"))
            x["range_pos"], x["price_status"], x["out_pct"] = rp, ps, op
        snaps.append(x)
    token = str(d.get("pair") or d["id"]).split("/")[0].upper()
    ev = lambda kind: [e[0] for e in c.execute("SELECT ts FROM policy_events WHERE token=? AND kind=? AND ts>?", (token, kind, t - 24 * 3600))]
    bl = c.execute("SELECT until_ts FROM blacklist WHERE token=?", (token,)).fetchone()
    ps_row = c.execute("SELECT state, data FROM policy_state WHERE position_id=?", (d["id"],)).fetchone()
    mem = json.loads(ps_row[1]) if ps_row and ps_row[1] else {}
    hist = {"snaps": snaps, "stops": ev("stop"), "chases": ev("chase"), "blacklist_until": bl[0] if bl else None,
            "tp_done": mem.get("tp_done", []), "prev_state": ps_row[0] if ps_row else None}
    return d, hist, token, mem

def persist(c, d, token, mem, res, pol):
    """写状态与事件（只记录，不执行任何交易）。"""
    at = d["at"]; t = d["ts"] or 0
    for e in res["events"]:
        if e.startswith("tp:"):
            mem.setdefault("tp_done", [])
            if e[3:] not in mem["tp_done"]: mem["tp_done"].append(e[3:])
        elif e == "blacklist":
            until = t + float(pol["blacklist_days"]) * 86400
            c.execute("INSERT INTO blacklist(token,until_ts,reason,at) VALUES(?,?,?,?) ON CONFLICT(token) DO UPDATE SET until_ts=excluded.until_ts, reason=excluded.reason, at=excluded.at",
                      (token, until, "2_stops_24h", at))
        if e in ("stop", "chase", "blacklist") or e.startswith("tp:"):
            c.execute("INSERT INTO policy_events(at,ts,position_id,token,kind,details) VALUES(?,?,?,?,?,?)",
                      (at, t, d["id"], token, e, json.dumps({"state": res["state"], "reason": res["reason"]}, ensure_ascii=False)))
    prev = c.execute("SELECT state, since FROM policy_state WHERE position_id=?", (d["id"],)).fetchone()
    since = prev[1] if prev and prev[0] == res["state"] else at
    c.execute("INSERT INTO policy_state(position_id,state,since,data) VALUES(?,?,?,?) ON CONFLICT(position_id) DO UPDATE SET state=excluded.state, since=excluded.since, data=excluded.data",
              (d["id"], res["state"], since, json.dumps(mem, ensure_ascii=False)))
    return prev[0] if prev else None

def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    dry = "--dry-run" in argv
    pol = dict(DEFAULTS); pol.update(load(POLICY, {}) or {})
    st = load(STATE, {}) or {}
    c = sqlite3.connect(DB, timeout=20)
    c.row_factory = sqlite3.Row
    c.executescript(POLICY_SCHEMA)
    rows = c.execute("""
        SELECT p.*, s.*, s.status AS sstatus
        FROM positions p JOIN snapshots s ON s.position_id=p.id
        WHERE s.at=(SELECT MAX(s2.at) FROM snapshots s2 WHERE s2.position_id=p.id)
    """).fetchall()
    out, states = [], {}
    for r in rows:
        if r["closed_at"] or r["status"] == "closed": continue
        d, hist, token, mem = build_inputs(c, r, pol)
        res = evaluate(d, pol, hist)
        prev_state = persist(c, d, token, mem, res, pol)
        states[d["id"]] = res["state"]
        alerts = []
        if res["level"]: alerts.append((res["level"], res["reason"], res["action"]))
        if (d.get("our_share_pct") or 0) > float(pol["max_pool_share_pct"]):
            alerts.append(("P1", "pool_share_gt_2pct", "仓位占池子 TVL 超过 2%：减仓，防退出滑点"))
        if "blacklist" in res["events"]:
            alerts.append(("P1", "blacklist_7d", f"{token} 24h 内 2 次止损：拉黑 {pol['blacklist_days']} 天，不再追"))
        net = d.get("net_pnl_pct") if d.get("net_pnl_pct") is not None else 0.0
        om = res["metrics"]["out_minutes"]
        for level, reason, action in alerts:
            key = f"{d['id']}:{level}:{reason}"
            cooldown = 3600 if level == "P0" else 21600
            # 状态切换立即告警；同一状态按 P0 1h / 其他 6h 冷却
            if prev_state == res["state"] and datetime.datetime.now().timestamp() - st.get(key, 0) < cooldown: continue
            zh = STATE_ZH.get(res["state"], res["state"])
            v = d.get("value_usd") or 0; e = d.get("entry_value_usd") or 0
            # Telegram 格式与旧版一致；阶段写在“建议”里
            text = (f"【LP 风控】{level} · {d['pair']}\n"
                    f"状态 {zh}\n"
                    f"净值 ${v:.2f}" + (f"（入场 ${e:.2f}，{net:+.1f}%）" if e else "") + "\n"
                    f"出界 {om:.0f} 分钟\n" + (f"池子 TVL ${d['tvl_usd']:.0f}，占比 {d['our_share_pct']:.2f}%\n" if d.get("tvl_usd") and d.get("our_share_pct") is not None else "") +
                    f"建议 {action}（仅告警，未执行）\n"
                    f"时间 {d['at']}")
            mid = None
            if not dry:
                cfg1 = load("/etc/lp-monitor/2846725.json", {}) or {}
                cfg2 = load("/etc/lp-okx-monitor/config.json", {}) or {}
                token_tg = cfg1.get("telegram_bot_token") or cfg2.get("telegram_bot_token")
                chat = cfg1.get("telegram_chat_id") or cfg2.get("telegram_chat_id")
                if token_tg and chat:
                    try: mid = tg(token_tg, chat, text)
                    except Exception as ex: print("telegram_error", ex, file=sys.stderr)
                st[key] = datetime.datetime.now().timestamp()
            else:
                print(text, file=sys.stderr)
            c.execute("INSERT INTO actions(at,position_id,type,level,reason,tx_hash,details) VALUES(?,?,?,?,?,?,?)",
                      (now(), d["id"], "alert", level, reason, None,
                       json.dumps({"message_id": mid, "net": net, "out_minutes": om, "state": res["state"], "reasons": res["reasons"], "dry_run": dry}, ensure_ascii=False)))
            out.append({"id": d["id"], "level": level, "reason": reason, "state": res["state"], "message_id": mid})
    if dry: c.rollback()
    else: c.commit(); save(STATE, st)
    print(json.dumps({"ok": True, "alerts": out, "states": states}, ensure_ascii=False))

if __name__ == "__main__": main()
