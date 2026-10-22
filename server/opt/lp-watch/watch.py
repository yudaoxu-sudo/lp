#!/usr/bin/env python3
"""Watchlist 监控模块（只读）：
- 纯标准库，无外部依赖，不包含任何交易或签名代码。
- 定时从 DexScreener 获取池子流动性、成交量、24h涨跌幅及价格。
- 自动计算手续费年化收益率 (Fee APR = vol24 * fee * 365 / tvl * 100)。
- 原子写入 /var/lib/lp-watch/latest.json。
- 当波动 > 20%、TVL 跌幅 > 30% 或 APR 跌幅 > 50% 时触发 Telegram 告警。
- 支持 --dry-run 只打印不发告警，支持 --once 单次运行。
"""
import argparse
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
DEFAULT_MONITOR_CONFIG = "/etc/lp-monitor/2846725.json"
DEFAULT_OUTPUT_PATH = "/var/lib/lp-watch/latest.json"
DEXSCREENER_API = "https://api.dexscreener.com/latest/dex/pairs"
ALERT_COOLDOWN = int(os.environ.get("LP_WATCH_COOLDOWN", "3600"))


def parse_fee(fee):
    """把各种格式的费率转换为小数（例如 0.01 或 '1%' 转换为 0.01）。"""
    if fee is None:
        return 0.0
    if isinstance(fee, str):
        clean = fee.strip()
        if clean.endswith("%"):
            return float(clean[:-1].strip()) / 100.0
        val = float(clean)
        return val / 100.0 if val >= 1.0 else val
    val = float(fee)
    if val >= 1.0:
        return val / 100.0
    return val


def calc_fee_apr(vol24, fee, tvl):
    """计算 fee APR = vol24 * fee * 365 / tvl * 100"""
    fee_rate = parse_fee(fee)
    if not tvl or tvl <= 0 or not vol24 or vol24 <= 0:
        return 0.0
    return (vol24 * fee_rate * 365.0 / tvl) * 100.0


def load_json(path, default=None):
    """安全读取 JSON 文件。"""
    if not path or not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def atomic_write_json(file_path, data):
    """原子写 JSON 文件，避免并发读到半写入内容。"""
    dir_path = os.path.dirname(file_path)
    if dir_path:
        os.makedirs(dir_path, exist_ok=True)
    tmp_path = f"{file_path}.tmp.{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, file_path)


def load_monitor_config(path=DEFAULT_MONITOR_CONFIG):
    """读取 monitor 配置（token/chat/pool）。"""
    cfg_path = os.environ.get("LP_MONITOR_CONFIG", path)
    return load_json(cfg_path, {}) or {}


def resolve_pool(pool_entry, monitor_cfg):
    """如果池子地址为空，尝试从 monitor 配置中读取，读不到留空。"""
    pool = (pool_entry.get("pool") or "").strip()
    if pool:
        return pool
    if monitor_cfg:
        m_pool = monitor_cfg.get("pool") or monitor_cfg.get("pool_address")
        if m_pool and isinstance(m_pool, str):
            return m_pool.strip()
    return ""


def fetch_pair_metrics(chain, pool, timeout=10):
    """从 DexScreener /latest/dex/pairs/{chain}/{pool} 查询数据。"""
    if not pool:
        return None
    url = f"{DEXSCREENER_API}/{chain}/{pool}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "lp-watch/1.0", "Accept": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    pairs = data.get("pairs") or []
    if not pairs:
        return None
    p = pairs[0]

    liquidity = p.get("liquidity") or {}
    volume = p.get("volume") or {}
    price_change = p.get("priceChange") or {}

    tvl = float(liquidity.get("usd") or 0.0)
    vol24 = float(volume.get("h24") or 0.0)
    chg24_val = price_change.get("h24")
    chg24 = float(chg24_val) if chg24_val is not None else 0.0
    price_val = p.get("priceUsd") or p.get("priceNative")
    price = float(price_val) if price_val is not None else 0.0

    return {
        "tvl": tvl,
        "vol24": vol24,
        "chg24": chg24,
        "price": price,
        "dex_id": p.get("dexId", ""),
        "base_token": (p.get("baseToken") or {}).get("symbol", ""),
        "quote_token": (p.get("quoteToken") or {}).get("symbol", "")
    }


def check_alerts(current, previous=None):
    """检测告警条件：
    1. 变化 > 20%：24h 价格涨跌幅 |chg24| > 20%，或相对前次快照价格变动 > 20%
    2. TVL 24h 跌 > 30%：相对前次快照 TVL 下跌超 30%
    3. APR 跌 > 50%：相对前次快照 APR 下跌超 50%
    """
    alerts = []

    # 1. 24h 价格绝对涨跌幅 > 20%
    chg24 = current.get("chg24")
    if chg24 is not None and abs(chg24) > 20.0:
        alerts.append(f"24h价格涨跌幅超过20%: {chg24:+.2f}%")

    if previous:
        p_prev = previous.get("price")
        p_curr = current.get("price")
        if p_prev and p_curr and p_prev > 0:
            price_chg = (p_curr - p_prev) / p_prev * 100.0
            if abs(price_chg) > 20.0:
                alerts.append(f"较上次快照价格波动超过20%: {price_chg:+.2f}%")

        # 2. TVL 跌幅 > 30%
        tvl_prev = previous.get("tvl")
        tvl_curr = current.get("tvl")
        if tvl_prev and tvl_curr is not None and tvl_prev > 0:
            tvl_drop = (tvl_prev - tvl_curr) / tvl_prev * 100.0
            if tvl_drop > 30.0:
                alerts.append(f"TVL较前次下跌超30%: 下跌{tvl_drop:.1f}% (${tvl_prev:,.0f} -> ${tvl_curr:,.0f})")

        # 3. APR 跌幅 > 50%
        apr_prev = previous.get("fee_apr")
        apr_curr = current.get("fee_apr")
        if apr_prev and apr_curr is not None and apr_prev > 0:
            apr_drop = (apr_prev - apr_curr) / apr_prev * 100.0
            if apr_drop > 50.0:
                alerts.append(f"Fee APR较前次下跌超50%: 下跌{apr_drop:.1f}% ({apr_prev:.1f}% -> {apr_curr:.1f}%)")

    return alerts


def should_emit(prev, alerts, now, cooldown=ALERT_COOLDOWN):
    """同一池子、同样原因在冷却期内不重复告警。"""
    if not prev:
        return True
    if prev.get("until", 0) <= now:
        return True
    return prev.get("reasons") != alerts


def send_telegram(token, chat_id, text):
    """发送 Telegram 告警消息。"""
    if not token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": str(chat_id),
        "text": text,
        "disable_web_page_preview": "true"
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"User-Agent": "lp-watch/1.0"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status == 200


def run_round(config_path=DEFAULT_CONFIG_PATH,
              output_path=DEFAULT_OUTPUT_PATH,
              monitor_config_path=DEFAULT_MONITOR_CONFIG,
              dry_run=False):
    """执行单轮扫描、计算、告警检测与写入。"""
    raw_cfg = load_json(config_path, [])
    pools_cfg = raw_cfg if isinstance(raw_cfg, list) else (raw_cfg.get("pools") or [])
    monitor_cfg = load_monitor_config(monitor_config_path)
    state_path = os.environ.get("LP_WATCH_STATE", os.path.join(os.path.dirname(output_path), "state.json"))
    alert_state = load_json(state_path, {}) or {}

    # 读取旧快照供对比
    prev_map = {}
    old_data = load_json(output_path, {})
    if old_data and isinstance(old_data, dict):
        for item in old_data.get("pools", []):
            key = item.get("pool") or item.get("pair")
            if key:
                prev_map[key] = item

    current_pools = []
    all_alerts = []

    for entry in pools_cfg:
        chain = entry.get("chain", "bsc")
        pair = entry.get("pair", "")
        fee = parse_fee(entry.get("fee", 0.01))
        pool = resolve_pool(entry, monitor_cfg)

        if not pool:
            if dry_run:
                print(f"[dry-run] [{pair}] 池子地址留空，跳过 DexScreener 查询")
            current_pools.append({
                "chain": chain,
                "pair": pair,
                "pool": "",
                "fee": fee,
                "status": "pool_address_empty"
            })
            continue

        try:
            metrics = fetch_pair_metrics(chain, pool)
        except Exception as e:
            if dry_run:
                print(f"[dry-run] [{pair}] DexScreener 请求异常: {e}")
            current_pools.append({
                "chain": chain,
                "pair": pair,
                "pool": pool,
                "fee": fee,
                "status": "fetch_error",
                "error": str(e)
            })
            continue

        if not metrics:
            if dry_run:
                print(f"[dry-run] [{pair}] 未在 DexScreener 找到匹配交易对")
            current_pools.append({
                "chain": chain,
                "pair": pair,
                "pool": pool,
                "fee": fee,
                "status": "not_found"
            })
            continue

        fee_apr = calc_fee_apr(metrics["vol24"], fee, metrics["tvl"])
        snapshot = {
            "chain": chain,
            "pair": pair,
            "pool": pool,
            "fee": fee,
            "tvl": metrics["tvl"],
            "vol24": metrics["vol24"],
            "chg24": metrics["chg24"],
            "price": metrics["price"],
            "fee_apr": round(fee_apr, 2),
            "status": "ok",
            "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat()
        }
        current_pools.append(snapshot)

        # 检查告警
        prev_snap = prev_map.get(pool) or prev_map.get(pair)
        alerts = check_alerts(snapshot, prev_snap)
        if alerts and should_emit(alert_state.get(pool), alerts, time.time()):
            all_alerts.append((snapshot, alerts))
            if not dry_run:
                alert_state[pool] = {"until": time.time() + ALERT_COOLDOWN, "reasons": alerts}

    payload = {
        "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "pools": current_pools
    }

    if dry_run:
        print(f"[dry-run] 扫描完成，共 {len(current_pools)} 个池子：")
        for p in current_pools:
            if p.get("status") == "ok":
                print(
                    f"  - {p['pair']} ({p['pool']}): "
                    f"TVL=${p['tvl']:,.0f}, Vol24=${p['vol24']:,.0f}, "
                    f"24hChg={p['chg24']:+.2f}%, Price=${p['price']}, FeeAPR={p['fee_apr']}%"
                )
            else:
                print(f"  - {p['pair']}: 状态={p.get('status')}")
        if all_alerts:
            print("[dry-run] 检测到告警项（dry-run 模式不发送）：")
            for snap, alist in all_alerts:
                print(f"  * {snap['pair']}: {'; '.join(alist)}")
        else:
            print("[dry-run] 无告警触发。")
    else:
        atomic_write_json(output_path, payload)
        tg_token = monitor_cfg.get("telegram_bot_token")
        tg_chat = monitor_cfg.get("telegram_chat_id")
        for snap, alist in all_alerts:
            msg_text = (
                f"【LP Watchlist 异动告警】\n"
                f"交易对: {snap['pair']} ({snap['chain']})\n"
                f"池子: {snap['pool']}\n"
                f"告警原因:\n" + "\n".join(f"- {a}" for a in alist) + "\n"
                f"当前数据: TVL ${snap['tvl']:,.0f} | 24h交易量 ${snap['vol24']:,.0f} | "
                f"24h涨跌 {snap['chg24']:+.2f}% | 价格 ${snap['price']} | Fee APR {snap['fee_apr']}%"
            )
            try:
                send_telegram(tg_token, tg_chat, msg_text)
            except Exception as e:
                print(f"发送 Telegram 告警失败: {e}", file=sys.stderr)
        atomic_write_json(state_path, alert_state)

    return payload, all_alerts


def main():
    parser = argparse.ArgumentParser(description="LP Watchlist 只读监控服务")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="watchlist 配置文件路径")
    parser.add_argument("--output", default=DEFAULT_OUTPUT_PATH, help="快照输出 latest.json 路径")
    parser.add_argument("--monitor-config", default=DEFAULT_MONITOR_CONFIG, help="monitor 配置文件路径")
    parser.add_argument("--interval", type=int, default=300, help="轮询间隔秒数（默认 300 秒/5 分钟）")
    parser.add_argument("--once", action="store_true", help="仅执行一轮后退出")
    parser.add_argument("--dry-run", action="store_true", help="只打印不写文件、不发 Telegram")
    args = parser.parse_args()

    out_path = os.environ.get("LP_WATCH_OUTPUT", args.output)
    cfg_path = os.environ.get("LP_WATCH_CONFIG", args.config)
    mon_path = os.environ.get("LP_MONITOR_CONFIG", args.monitor_config)

    if args.once or args.dry_run:
        run_round(cfg_path, out_path, mon_path, dry_run=args.dry_run)
        return

    print(f"启动 LP Watchlist 监控服务，轮询间隔 {args.interval} 秒...")
    while True:
        try:
            run_round(cfg_path, out_path, mon_path, dry_run=False)
        except Exception as e:
            print(f"本轮执行异常: {e}", file=sys.stderr)
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
