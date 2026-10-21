#!/usr/bin/env python3
"""analyze 核心逻辑：只用标准库。

- http_get_json / rpc_call：统一 HTTP 入口（测试里 monkeypatch 这两个函数即可 mock 全部网络）
- fetch_pairs：DexScreener 按地址或符号找池子
- fetch_security：GoPlus 合约安全
- pool_metrics / sell_slippage / suggest：纯计算，便于单测
"""
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request

UA = "lp-analyze/1.0"
DEXSCREENER = "https://api.dexscreener.com"
GOPLUS = "https://api.gopluslabs.io/api/v1/token_security"

# DexScreener chainId → GoPlus chain id
GOPLUS_CHAIN = {"bsc": "56", "ethereum": "1", "eth": "1", "base": "8453", "arbitrum": "42161",
                "polygon": "137", "x-layer": "196", "xlayer": "196", "avalanche": "43114", "optimism": "10"}
# 别名 → DexScreener chainId
CHAIN_ALIAS = {"eth": "ethereum", "xlayer": "x-layer", "arb": "arbitrum"}
DEFAULT_RPC = {"bsc": ["https://bsc-dataseed.bnbchain.org", "https://bsc-dataseed.defibit.io"]}

STABLES = {"USDT", "USDC", "BUSD", "FDUSD", "DAI", "USD1", "TUSD", "USDE", "PYUSD"}
MAJORS = {"BTC", "BTCB", "WBTC", "CBBTC", "ETH", "WETH", "BNB", "WBNB", "SOL", "WSOL"}
DEAD = {"0x0000000000000000000000000000000000000000", "0x000000000000000000000000000000000000dead"}

# 按分类的默认区间半宽（%）与 docs/POLICY.md 一致
RANGE_PCT = {"stable": 1.0, "major": 10.0, "meme": 25.0, "new": 25.0}
# 未知 fee 时的默认费率假设
DEFAULT_FEE = {"v2": 0.0025, "v3": 0.0025}


class HttpError(Exception):
    """网络/HTTP 失败。CLI 捕获后返回非 0。"""


def http_get_json(url, timeout=10, retries=2):
    """GET JSON，429/5xx 简单重试。"""
    last = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"user-agent": UA, "accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            last = f"HTTP_{e.code}"
            if e.code not in (429, 500, 502, 503, 504):
                break
        except Exception as e:  # 超时 / DNS / JSON
            last = str(e)
        time.sleep(1.0 * (i + 1))
    raise HttpError(f"{url}: {last}")


def rpc_call(url, method, params, timeout=8):
    """最小 JSON-RPC 调用（只读，用于 eth_call 读 fee）。"""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, data=body, headers={"content-type": "application/json", "user-agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            j = json.loads(r.read().decode())
    except Exception as e:
        raise HttpError(f"rpc {url}: {e}")
    if "error" in j:
        raise HttpError(f"rpc {url}: {j['error']}")
    return j["result"]


def norm_chain(chain):
    c = (chain or "bsc").lower()
    return CHAIN_ALIAS.get(c, c)


def is_address(s):
    s = str(s or "")
    return s.startswith("0x") and len(s) == 42


def num(v):
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


# ---------------- DexScreener ----------------

def fetch_pairs(query, chain="bsc"):
    """返回 (token_address, token_symbol, pairs)。query 可以是符号或地址。"""
    chain = norm_chain(chain)
    if is_address(query):
        d = http_get_json(f"{DEXSCREENER}/latest/dex/tokens/{query}")
        pairs = [p for p in (d.get("pairs") or []) if p.get("chainId") == chain]
        addr = query.lower()
    else:
        d = http_get_json(f"{DEXSCREENER}/latest/dex/search?q={urllib.parse.quote(query)}")
        sym = query.upper()
        cand = [p for p in (d.get("pairs") or []) if p.get("chainId") == chain
                and (str((p.get("baseToken") or {}).get("symbol", "")).upper() == sym
                     or str((p.get("quoteToken") or {}).get("symbol", "")).upper() == sym)]
        if not cand:
            return None, None, []
        # 同名币可能有多个合约：取总流动性最大的那个地址
        liq = {}
        for p in cand:
            for side in ("baseToken", "quoteToken"):
                t = p.get(side) or {}
                if str(t.get("symbol", "")).upper() == sym:
                    a = str(t.get("address", "")).lower()
                    liq[a] = liq.get(a, 0) + (num((p.get("liquidity") or {}).get("usd")) or 0)
        addr = max(liq, key=liq.get)
        # 再按地址拉全量池子（search 结果可能不全）
        try:
            d2 = http_get_json(f"{DEXSCREENER}/latest/dex/tokens/{addr}")
            pairs = [p for p in (d2.get("pairs") or []) if p.get("chainId") == chain]
        except HttpError:
            pairs = []
        if not pairs:
            pairs = [p for p in cand if addr in (str((p.get("baseToken") or {}).get("address", "")).lower(),
                                                 str((p.get("quoteToken") or {}).get("address", "")).lower())]
    symbol = None
    for p in pairs:
        for side in ("baseToken", "quoteToken"):
            t = p.get(side) or {}
            if str(t.get("address", "")).lower() == addr:
                symbol = t.get("symbol")
                break
        if symbol:
            break
    return addr, symbol, pairs


def read_fee_onchain(pool, chain, rpcs=None):
    """V3 池子 fee()（selector 0xddca3f43），返回费率小数；失败返回 None。"""
    for u in (rpcs or DEFAULT_RPC.get(chain, [])):
        try:
            r = rpc_call(u, "eth_call", [{"to": pool, "data": "0xddca3f43"}, "latest"])
            v = int(r, 16)
            if 0 < v < 1_000_000:
                return v / 1_000_000
        except (HttpError, ValueError, TypeError):
            continue
    return None


def pool_metrics(pair, token_addr, now_ms=None, fee=None):
    """单个池子的标准化指标。"""
    now_ms = now_ms or int(time.time() * 1000)
    base = pair.get("baseToken") or {}
    quote = pair.get("quoteToken") or {}
    token_is_base = str(base.get("address", "")).lower() == token_addr
    other = quote if token_is_base else base
    labels = [str(x).lower() for x in (pair.get("labels") or [])]
    version = "v3" if any("v3" in x or "clmm" in x for x in labels) else ("v4" if any("v4" in x for x in labels) else "v2")
    tvl = num((pair.get("liquidity") or {}).get("usd"))
    vol = num((pair.get("volume") or {}).get("h24"))
    chg = num((pair.get("priceChange") or {}).get("h24"))
    created = num(pair.get("pairCreatedAt"))
    age_h = (now_ms - created) / 3_600_000 if created else None
    fee_assumed = fee is None
    fee_rate = fee if fee is not None else DEFAULT_FEE.get(version, 0.0025)
    apr = (vol * fee_rate * 365 / tvl * 100) if tvl and vol is not None and tvl > 0 else None
    price_usd = num(pair.get("priceUsd"))
    if not token_is_base and price_usd:
        pn = num(pair.get("priceNative"))  # base 以 quote 计价
        price_usd = price_usd / pn if pn else None
    return {
        "dex": pair.get("dexId"), "version": version, "pair": f"{base.get('symbol')}/{quote.get('symbol')}",
        "address": pair.get("pairAddress"), "other_symbol": other.get("symbol"),
        "fee_rate": fee_rate, "fee_assumed": fee_assumed,
        "tvl_usd": tvl, "vol24_usd": vol, "chg24_pct": chg, "age_h": age_h,
        "turnover": (vol / tvl) if tvl and vol is not None else None,
        "fee_apr_pct": apr, "price_usd": price_usd, "url": pair.get("url"),
    }


# ---------------- 计算 ----------------

def classify(symbol, pools, age_h=None):
    """stable / major / meme / new"""
    s = str(symbol or "").upper()
    if s in STABLES and all(str(p.get("other_symbol", "")).upper() in STABLES for p in pools[:1]):
        return "stable"
    if s in MAJORS:
        return "major"
    if age_h is not None and age_h < 72:
        return "new"
    return "meme"


def tokens_at_lower(usd, range_pct):
    """以 usd 在当前价 p=1、区间 [1-w, 1+w] 建 V3 仓位，跌到下沿时全部变成币；
    返回 (币数量（以 p=1 计）, 下沿价格比例)。"""
    w = range_pct / 100.0
    pl, pu, p = 1.0 - w, 1.0 + w, 1.0
    sp, sl, su = math.sqrt(p), math.sqrt(pl), math.sqrt(pu)
    # 单位流动性在 p 处的价值（以 quote 计）
    v_per_l = (1 / sp - 1 / su) * p + (sp - sl)
    L = usd / v_per_l
    amount = L * (1 / sl - 1 / su)
    return amount, pl


def sell_slippage(usd, range_pct, tvl_usd, fee_rate=0.0025):
    """按“跌到下沿的币量”估算卖出滑点（%）。

    近似：池子按 x*y=k，quote 侧储备 = TVL/2；价格跌到下沿后 quote 储备变为 R*sqrt(pl)。
    卖出 Δ 的价格冲击 = v/(R'+v)，再加一次 swap 手续费。V3 实际深度分布不同，结果仅作量级参考。
    """
    if not tvl_usd or tvl_usd <= 0 or usd <= 0:
        return None
    amount, pl = tokens_at_lower(usd, range_pct)
    v = amount * pl  # 下沿时这些币的名义价值
    reserve = (tvl_usd / 2.0) * math.sqrt(pl)
    impact = v / (reserve + v)
    return round((impact + fee_rate) * 100, 4)


def max_usd_for_slippage(range_pct, tvl_usd, limit_pct=5.0, fee_rate=0.0025):
    """反解：卖出滑点 ≤ limit_pct 时的最大仓位 usd。"""
    if not tvl_usd:
        return 0.0
    amount1, pl = tokens_at_lower(1.0, range_pct)
    s = limit_pct / 100.0 - fee_rate
    if s <= 0:
        return 0.0
    reserve = (tvl_usd / 2.0) * math.sqrt(pl)
    v_max = reserve * s / (1 - s)
    return v_max / (amount1 * pl)


def suggest(usd, category, pools, slip_limit=5.0, max_share_pct=2.0, tvl_multiple=50):
    """建议区间与仓位：TVL≥仓位50倍、占比≤2%、卖出滑点≤5%、单池减半。"""
    range_pct = RANGE_PCT.get(category, 25.0)
    usable = [p for p in pools if p.get("tvl_usd")]
    if not usable:
        return {"range_pct": range_pct, "usd": 0.0, "pool": None, "notes": ["no_pool_with_tvl"]}
    best = max(usable, key=lambda p: p["tvl_usd"])
    tvl = best["tvl_usd"]
    caps = {
        "requested": usd,
        "tvl_share": tvl * max_share_pct / 100.0,
        "tvl_multiple": tvl / tvl_multiple,
        "sell_slippage": max_usd_for_slippage(range_pct, tvl, slip_limit, best.get("fee_rate") or 0.0025),
    }
    notes = []
    s_usd = min(caps.values())
    if len(usable) == 1:
        s_usd /= 2.0
        notes.append("only_one_pool_half_size")
    binding = min(caps, key=caps.get)
    if binding != "requested":
        notes.append(f"capped_by_{binding}")
    price = best.get("price_usd")
    rng = None
    if price:
        rng = [price * (1 - range_pct / 100.0), price * (1 + range_pct / 100.0)]
    return {"range_pct": range_pct, "price_range_usd": rng, "usd": round(max(s_usd, 0.0), 2),
            "pool": best.get("address"), "dex": best.get("dex"), "caps": {k: round(v, 2) for k, v in caps.items()},
            "notes": notes}


# ---------------- GoPlus ----------------

def fetch_security(token_addr, chain="bsc"):
    """GoPlus token_security；不支持的链返回 None。"""
    cid = GOPLUS_CHAIN.get(norm_chain(chain)) or GOPLUS_CHAIN.get(chain)
    if not cid:
        return None
    d = http_get_json(f"{GOPLUS}/{cid}?contract_addresses={token_addr}")
    res = d.get("result") or {}
    return res.get(token_addr.lower()) or (next(iter(res.values())) if res else None)


def security_summary(sec, pair_addresses=()):
    """把 GoPlus 原始字段整理成数值/布尔。"""
    if not sec:
        return None
    flag = lambda k: str(sec.get(k, "0")) == "1"
    pairs = {str(a).lower() for a in pair_addresses if a}
    top10 = 0.0
    holders = sec.get("holders") or []
    for h in holders[:10]:
        a = str(h.get("address", "")).lower()
        # 排除黑洞地址、已锁仓地址、池子本身
        if a in DEAD or a in pairs or str(h.get("is_locked", "0")) == "1":
            continue
        top10 += (num(h.get("percent")) or 0) * 100
    lp = sec.get("lp_holders") or []
    lp_locked = sum((num(h.get("percent")) or 0) * 100 for h in lp
                    if str(h.get("is_locked", "0")) == "1" or str(h.get("address", "")).lower() in DEAD)
    owner = str(sec.get("owner_address") or "").lower()
    return {
        "is_honeypot": flag("is_honeypot"), "cannot_sell_all": flag("cannot_sell_all"),
        "buy_tax_pct": (num(sec.get("buy_tax")) or 0) * 100, "sell_tax_pct": (num(sec.get("sell_tax")) or 0) * 100,
        "owner": owner or None, "owner_renounced": (not owner) or owner in DEAD,
        "is_mintable": flag("is_mintable"), "can_take_back_ownership": flag("can_take_back_ownership"),
        "hidden_owner": flag("hidden_owner"), "owner_change_balance": flag("owner_change_balance"),
        "is_blacklisted": flag("is_blacklisted"), "transfer_pausable": flag("transfer_pausable"),
        "slippage_modifiable": flag("slippage_modifiable"), "is_proxy": flag("is_proxy"),
        "is_open_source": str(sec.get("is_open_source", "1")) == "1",
        "top10_pct": round(top10, 2), "holder_count": num(sec.get("holder_count")),
        "lp_locked_pct": round(lp_locked, 2) if lp else None,
    }


# ---------------- 汇总 ----------------

def analyze(query, usd=80.0, chain="bsc", onchain_fee=True, rpcs=None, now_ms=None):
    """主入口：返回结果 dict。找不到池子时 ok=False。HTTP 失败抛 HttpError。"""
    chain = norm_chain(chain)
    addr, symbol, pairs = fetch_pairs(query, chain)
    if not pairs:
        return {"ok": False, "error": "no_pairs_found", "query": query, "chain": chain}
    pools = []
    for p in pairs:
        fee = None
        labels = " ".join(str(x).lower() for x in (p.get("labels") or []))
        if onchain_fee and "v3" in labels and p.get("pairAddress"):
            fee = read_fee_onchain(p["pairAddress"], chain, rpcs)
        pools.append(pool_metrics(p, addr, now_ms, fee))
    pools.sort(key=lambda x: x.get("tvl_usd") or 0, reverse=True)
    total_tvl = sum(p.get("tvl_usd") or 0 for p in pools)
    oldest = max((p["age_h"] for p in pools if p.get("age_h") is not None), default=None)
    category = classify(symbol, pools, oldest)
    sug = suggest(usd, category, pools)
    best = pools[0]
    for p in pools:
        p["our_share_pct"] = round(usd / p["tvl_usd"] * 100, 4) if p.get("tvl_usd") else None
        p["sell_slippage_pct"] = sell_slippage(usd, sug["range_pct"], p.get("tvl_usd"), p.get("fee_rate") or 0.0025)
    sec_raw, sec_err = None, None
    try:
        sec_raw = fetch_security(addr, chain)
    except HttpError as e:
        sec_err = str(e)
    return {
        "ok": True, "query": query, "chain": chain, "token": addr, "symbol": symbol, "usd": usd,
        "category": category, "pool_count": len(pools), "total_tvl_usd": total_tvl,
        "our_share_pct": round(usd / best["tvl_usd"] * 100, 4) if best.get("tvl_usd") else None,
        "our_share_total_pct": round(usd / total_tvl * 100, 4) if total_tvl else None,
        "sell_slippage_pct": best.get("sell_slippage_pct"),
        "sell_slippage_aggregated_pct": sell_slippage(usd, sug["range_pct"], total_tvl),
        "security": security_summary(sec_raw, [p.get("address") for p in pools]),
        "security_error": sec_err, "suggestion": sug, "pools": pools,
    }


def fmt_usd(v):
    if v is None:
        return "-"
    if v >= 1e6:
        return f"${v / 1e6:.2f}M"
    if v >= 1e3:
        return f"${v / 1e3:.1f}K"
    return f"${v:.2f}"


def summary(r):
    """人类可读摘要（中文）。"""
    if not r.get("ok"):
        return f"【分析】{r.get('query')} @ {r.get('chain')}：失败 {r.get('error')}"
    s = r["suggestion"]
    lines = [f"【分析】{r['symbol']} ({r['token']}) @ {r['chain']} · 分类 {r['category']} · {r['pool_count']} 个池子 · 总 TVL {fmt_usd(r['total_tvl_usd'])}"]
    lines.append(f"{'DEX':<16}{'fee':>7}{'TVL':>10}{'24h量':>10}{'涨跌':>8}{'池龄h':>8}{'APR%':>9}{'占比%':>8}{'滑点%':>8}")
    for p in r["pools"][:12]:
        fee = f"{p['fee_rate'] * 100:.2f}{'?' if p['fee_assumed'] else ''}"
        lines.append(f"{str(p['dex'])[:10] + '-' + p['version']:<16}{fee:>7}{fmt_usd(p['tvl_usd']):>10}{fmt_usd(p['vol24_usd']):>10}"
                     f"{(p['chg24_pct'] if p['chg24_pct'] is not None else float('nan')):>8.1f}"
                     f"{(p['age_h'] if p['age_h'] is not None else float('nan')):>8.0f}"
                     f"{(p['fee_apr_pct'] if p['fee_apr_pct'] is not None else float('nan')):>9.0f}"
                     f"{(p['our_share_pct'] if p['our_share_pct'] is not None else float('nan')):>8.2f}"
                     f"{(p['sell_slippage_pct'] if p['sell_slippage_pct'] is not None else float('nan')):>8.2f}")
    sec = r.get("security")
    if sec:
        lines.append(f"安全：蜜罐 {'是' if sec['is_honeypot'] else '否'} · 买/卖税 {sec['buy_tax_pct']:.1f}%/{sec['sell_tax_pct']:.1f}% · "
                     f"owner {'已放弃' if sec['owner_renounced'] else '未放弃'} · mint {'有' if sec['is_mintable'] else '无'} · "
                     f"黑名单 {'有' if sec['is_blacklisted'] else '无'} · 前10 {sec['top10_pct']:.1f}%")
    else:
        lines.append(f"安全：无数据 {r.get('security_error') or ''}".rstrip())
    rng = s.get("price_range_usd")
    rng_txt = f" ${rng[0]:.6g} – ${rng[1]:.6g}" if rng else ""
    lines.append(f"建议：区间 ±{s['range_pct']:.0f}%{rng_txt} · 仓位 ${s['usd']:.2f}（请求 ${r['usd']:.2f}） · 池子 {s.get('dex')} {s.get('pool')}"
                 + (f" · {', '.join(s['notes'])}" if s.get("notes") else ""))
    lines.append(f"卖出滑点（跌到下沿全部卖出）：最大池 {r['sell_slippage_pct']}% · 多池聚合 {r['sell_slippage_aggregated_pct']}%")
    lines.append("注：fee 带 ? 为假设值；滑点按 x*y=k 近似，V3 实际深度需链上核对。")
    return "\n".join(lines)
