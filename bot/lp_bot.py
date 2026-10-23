#!/usr/bin/env python3
"""Telegram LP bot: /status /report /exit /confirm /help.

只服务授权 chat。

/exit 先跑 preflight（只读）+ `lp exit --dry-run`，必须 `/confirm <nft>` 才真正调用 ExitHelper。
preflight 不通过就直接拒绝，不生成待确认：
- 按 NFT 自动识别 manager（Uniswap V3 / Pancake V3），没有默认值；也可用 --manager 强制
- ownerOf(nft) 必须等于 ExitHelper.owner()
- positions(nft).liquidity 必须 > 0，且提交的 liquidity 必须是全额
- path 首尾必须与 tokenIn/tokenOut 一致，两个币必须正好是 token0/token1
- path 每一跳在 Pancake V2 上必须有交易对和储备，报价不能为 0
- 三批 minOut 不能全 0；不传时按报价和滑点自动算
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

STATE_DIR = os.environ.get("LP_BOT_STATE", "/var/lib/lp-bot")
PENDING = os.path.join(STATE_DIR, "pending.json")
PENDING_ADD = os.path.join(STATE_DIR, "pending-add.json")
ADD_PREVIEW = os.path.join(STATE_DIR, "add-preview.json")
ADD_EXEC = "/opt/lp-scripts/add_exec.py"
OKX = "0x30b2dbc73811079d0d3e0dd1f2b2fffd1a15c866"
BINANCE = "0x9d6c33117bb7b9e6b6e15ebde769912680c66a5f"
OFFSET = os.path.join(STATE_DIR, "offset")
LP = os.environ.get("LP_BIN", "/usr/local/bin/lp")
CAST = os.environ.get("LP_CAST", "/root/.foundry/bin/cast")
RPC = os.environ.get("LP_BSC_RPC", "https://bsc-dataseed.bnbchain.org")
MONITOR_CFG = "/etc/lp-monitor/2846725.json"

ZERO = "0x0000000000000000000000000000000000000000"
HELPER = "0xcE819afA4bD15E6c9d23A817e91805e00C6fb3A4"
UNISWAP_NPM = "0x7b8A01B39D58278b5DE7e48c8449c9f4F5170613"
PANCAKE_NPM = "0x46A15B0b27311cedF172AB29E4f4766fbE7F4364"
PANCAKE_V2_ROUTER = "0x10ED43C718714eb63d5aA57B78B54704E256024E"
PANCAKE_V2_FACTORY = "0xcA143Ce32Fe78f1f7019d7d551a6402fC5350c73"

MANAGERS = {
    UNISWAP_NPM: "Uniswap V3",
    PANCAKE_NPM: "Pancake V3",
}

POSITIONS_SIG = (
    "positions(uint256)(uint96,address,address,address,uint24,int24,int24,"
    "uint128,uint256,uint256,uint128,uint128)"
)

DEFAULT_TRANCHES = [5000, 3000, 2000]
DEFAULT_SLIPPAGE_BPS = 200
MAX_PRICE_IMPACT_BPS = 500


class ChainError(RuntimeError):
    pass


class PreflightError(RuntimeError):
    def __init__(self, reasons):
        self.reasons = list(reasons)
        super().__init__("; ".join(self.reasons))


def cfg():
    try:
        with open(MONITOR_CFG) as f:
            return json.load(f)
    except Exception:
        return {}


def run(cmd, timeout=180):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return (p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def load_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def _is_addr(s):
    return isinstance(s, str) and re.fullmatch(r"0x[0-9a-fA-F]{40}", s.strip()) is not None


def _first(out):
    lines = [x.strip() for x in (out or "").splitlines() if x.strip()]
    if not lines:
        raise ChainError("empty response")
    return lines[0].split()[0]


def _array_ints(out):
    s = (out or "").strip()
    if "[" not in s or "]" not in s:
        raise ChainError(f"bad array response: {s[:120]}")
    body = s[s.find("["): s.rfind("]") + 1]
    return [int(x) for x in re.findall(r"\d+", body)]


class Chain:
    """只读链上读取。所有调用都是 cast call（eth_call），不发交易。"""

    def __init__(self, rpc=None, cast=None):
        self.rpc = rpc or RPC
        self.cast = cast or CAST

    def call(self, to, sig, *args):
        cmd = [self.cast, "call", to, sig] + [str(a) for a in args] + ["--rpc-url", self.rpc]
        out = run(cmd)
        low = out.lower()
        if out.lstrip().startswith("Error") or "execution reverted" in low:
            raise ChainError(out.strip()[:300])
        return out

    def owner_of(self, manager, nft):
        return _first(self.call(manager, "ownerOf(uint256)(address)", nft))

    def positions(self, manager, nft):
        out = self.call(manager, POSITIONS_SIG, nft)
        lines = [x.strip() for x in out.splitlines() if x.strip()]
        if len(lines) < 12:
            raise ChainError(f"positions 返回不完整: {out[:200]}")
        v = [x.split()[0] for x in lines[:12]]
        return {
            "token0": v[2],
            "token1": v[3],
            "fee": int(v[4]),
            "tick_lower": int(v[5]),
            "tick_upper": int(v[6]),
            "liquidity": int(v[7]),
            "owed0": int(v[10]),
            "owed1": int(v[11]),
        }

    def helper_owner(self):
        return _first(self.call(HELPER, "owner()(address)"))

    def helper_router(self):
        return _first(self.call(HELPER, "router()(address)"))

    def helper_paused(self):
        return _first(self.call(HELPER, "paused()(bool)")).lower() == "true"

    def router_allowed(self, router):
        return _first(self.call(HELPER, "allowedRouters(address)(bool)", router)).lower() == "true"

    def v3_pool(self, manager, token0, token1, fee):
        factory = _first(self.call(manager, "factory()(address)"))
        return _first(self.call(factory, "getPool(address,address,uint24)(address)",
                                token0, token1, fee))

    def slot0_sqrt(self, pool):
        out = self.call(pool, "slot0()(uint160,int24,uint16,uint16,uint16,uint8,bool)")
        return int(_first(out))

    def v2_pair(self, token_a, token_b):
        return _first(self.call(PANCAKE_V2_FACTORY, "getPair(address,address)(address)",
                                token_a, token_b))

    def v2_pair_tokens(self, pair):
        return (_first(self.call(pair, "token0()(address)")),
                _first(self.call(pair, "token1()(address)")))

    def v2_reserves(self, pair):
        out = self.call(pair, "getReserves()(uint112,uint112,uint32)")
        lines = [x.strip() for x in out.splitlines() if x.strip()]
        if len(lines) < 3:
            raise ChainError(f"getReserves 返回不完整: {out[:200]}")
        return int(lines[0].split()[0]), int(lines[1].split()[0])

    def v2_quote(self, amount_in, path):
        out = self.call(
            PANCAKE_V2_ROUTER,
            "getAmountsOut(uint256,address[])(uint256[])",
            int(amount_in),
            "[" + ",".join(path) + "]",
        )
        amounts = _array_ints(out)
        if len(amounts) < 2:
            raise ChainError(f"getAmountsOut 返回异常: {out[:200]}")
        return amounts[-1]


CHAIN = Chain()


# ---------------- manager / 数学 ----------------

def _canon_manager(addr):
    for mgr in MANAGERS:
        if mgr.lower() == str(addr).lower():
            return mgr
    return None


def detect_manager(chain, nft, forced=None):
    """返回 (manager, owner)。绝不默认 Pancake。"""
    if forced:
        mgr = _canon_manager(forced)
        if not mgr:
            raise PreflightError([f"未知 manager：{forced}"])
        try:
            owner = chain.owner_of(mgr, nft)
        except Exception as e:
            raise PreflightError([f"{MANAGERS[mgr]} 读取 ownerOf 失败：{e}"])
        if not owner or owner.lower() == ZERO:
            raise PreflightError([f"{MANAGERS[mgr]} 上没有 tokenId {nft}"])
        return mgr, owner

    found = []
    for mgr in MANAGERS:
        try:
            owner = chain.owner_of(mgr, nft)
        except Exception:
            continue
        if owner and owner.lower() != ZERO:
            found.append((mgr, owner))

    if not found:
        raise PreflightError([f"链上找不到 tokenId {nft}（Uniswap / Pancake 都没有）"])

    try:
        helper_owner = chain.helper_owner()
    except Exception as e:
        raise PreflightError([f"读取 ExitHelper.owner 失败：{e}"])
    match = [f for f in found if f[1].lower() == helper_owner.lower()]
    if len(match) == 1:
        return match[0]

    with_liq = []
    for mgr, owner in found:
        try:
            if chain.positions(mgr, nft)["liquidity"] > 0:
                with_liq.append((mgr, owner))
        except Exception:
            continue
    if len(with_liq) == 1:
        return with_liq[0]
    if len(found) == 1:
        return found[0]

    labels = "、".join(f"{MANAGERS[m]}({o})" for m, o in found)
    raise PreflightError([f"tokenId 在多个 manager 上存在，无法唯一确定：{labels}；请用 --manager 指定"])


def _sqrt_at_tick(tick):
    try:
        return max(1, int((1.0001 ** (tick / 2.0)) * (1 << 96)))
    except OverflowError:
        return 1 << 255


def amounts_for_liquidity(liquidity, sqrt_p, tick_lower, tick_upper):
    """V3 仓位在当前价格下的 token0/token1 数量（估算，只用于报价）。"""
    q96 = 1 << 96
    sa = _sqrt_at_tick(tick_lower)
    sb = _sqrt_at_tick(tick_upper)
    if sb <= sa or sqrt_p <= 0:
        return 0, 0
    if sqrt_p <= sa:
        return liquidity * q96 * (sb - sa) // (sa * sb), 0
    if sqrt_p >= sb:
        return 0, liquidity * (sb - sa) // q96
    a0 = liquidity * q96 * (sb - sqrt_p) // (sqrt_p * sb)
    a1 = liquidity * (sqrt_p - sa) // q96
    return a0, a1


def position_amount_in(chain, manager, pos, token_in):
    pool = chain.v3_pool(manager, pos["token0"], pos["token1"], pos["fee"])
    if not pool or pool.lower() == ZERO:
        raise ChainError("找不到 V3 pool")
    sqrt_p = chain.slot0_sqrt(pool)
    a0, a1 = amounts_for_liquidity(pos["liquidity"], sqrt_p,
                                   pos["tick_lower"], pos["tick_upper"])
    return a0 if token_in.lower() == pos["token0"].lower() else a1


# ---------------- preflight ----------------

def _result(ok, reasons, **kw):
    r = {"ok": ok, "reasons": reasons}
    r.update(kw)
    return r


def preflight(nft, token_in, token_out, path, liquidity=None, manager=None,
              mins=None, tranches=None, slippage_bps=DEFAULT_SLIPPAGE_BPS, chain=None):
    """只读检查；返回 {ok, reasons, manager, liquidity, mins, ...}。"""
    chain = chain or CHAIN
    tranches = list(tranches or DEFAULT_TRANCHES)
    reasons = []

    if not _is_addr(token_in) or not _is_addr(token_out):
        return _result(False, ["tokenIn / tokenOut 地址格式不对"])
    if not path or any(not _is_addr(a) for a in path):
        return _result(False, ["path 为空或地址格式不对"])
    if len(path) < 2:
        return _result(False, ["path 至少要有 2 个地址"])
    if len({a.lower() for a in path}) != len(path):
        return _result(False, ["path 里有重复地址"])
    if sum(tranches) != 10000 or any(t < 0 for t in tranches):
        return _result(False, [f"tranches 必须合计 10000：{tranches}"])

    try:
        mgr, owner = detect_manager(chain, nft, manager)
    except PreflightError as e:
        return _result(False, e.reasons)

    try:
        helper_owner = chain.helper_owner()
        pos = chain.positions(mgr, nft)
    except Exception as e:
        return _result(False, [f"读取链上数据失败：{e}"])

    if owner.lower() != helper_owner.lower():
        reasons.append(
            f"NFT owner 是 {owner}，ExitHelper.owner 是 {helper_owner}；"
            f"ExitHelper 只能撤自己 owner 名下的仓位"
        )

    try:
        if chain.helper_paused():
            reasons.append("ExitHelper 已暂停")
    except Exception as e:
        reasons.append(f"读取 ExitHelper 状态失败：{e}")

    if pos["liquidity"] <= 0:
        reasons.append("链上流动性为 0，没有可撤的仓位")

    if liquidity is not None:
        try:
            liq = int(liquidity)
        except (TypeError, ValueError):
            reasons.append(f"liquidity 不是整数：{liquidity}")
            liq = None
        if liq is not None and liq != pos["liquidity"]:
            reasons.append(f"liquidity 必须是链上全额 {pos['liquidity']}，收到 {liq}")

    token_in_l = token_in.lower()
    token_out_l = token_out.lower()
    pos_tokens = {pos["token0"].lower(), pos["token1"].lower()}
    if {token_in_l, token_out_l} != pos_tokens:
        reasons.append(
            f"tokenIn/tokenOut 必须正好是仓位的 token0/token1："
            f"{pos['token0']} / {pos['token1']}"
        )
    else:
        if path[0].lower() != token_in_l:
            reasons.append("path 第一个地址必须等于 tokenIn")
        if path[-1].lower() != token_out_l:
            reasons.append("path 最后一个地址必须等于 tokenOut")

    if reasons:
        return _result(False, reasons, manager=mgr, manager_label=MANAGERS[mgr],
                       owner=owner, position=pos, liquidity=pos["liquidity"],
                       tranches=tranches, tokens=[token_in, token_out])

    # 路由 / 储备
    try:
        router = chain.helper_router()
        if not chain.router_allowed(router):
            reasons.append(f"ExitHelper 未允许 router {router}")
    except Exception as e:
        return _result(False, [f"读取 router 失败：{e}"], manager=mgr,
                       manager_label=MANAGERS[mgr], owner=owner, position=pos,
                       liquidity=pos["liquidity"], tranches=tranches)

    reserves = []
    for a, b in zip(path, path[1:]):
        try:
            pair = chain.v2_pair(a, b)
            if not pair or pair.lower() == ZERO:
                reasons.append(f"Pancake V2 没有交易对 {a} -> {b}")
                continue
            t0, _t1 = chain.v2_pair_tokens(pair)
            r0, r1 = chain.v2_reserves(pair)
            if r0 <= 0 or r1 <= 0:
                reasons.append(f"交易对 {a} -> {b} 储备为 0")
                continue
            reserves.append({
                "pair": pair,
                "token0": t0.lower(),
                "reserve0": r0,
                "reserve1": r1,
                "token_in": a.lower(),
            })
        except Exception as e:
            reasons.append(f"读取 V2 交易对 {a} -> {b} 失败：{e}")

    if reasons:
        return _result(False, reasons, manager=mgr, manager_label=MANAGERS[mgr],
                       owner=owner, position=pos, liquidity=pos["liquidity"],
                       tranches=tranches)

    try:
        amount_in = position_amount_in(chain, mgr, pos, token_in)
    except Exception as e:
        return _result(False, [f"无法估算撤池数量：{e}"], manager=mgr,
                       manager_label=MANAGERS[mgr], owner=owner, position=pos,
                       liquidity=pos["liquidity"], tranches=tranches)

    if amount_in <= 0:
        return _result(False, ["撤池数量估算为 0"], manager=mgr,
                       manager_label=MANAGERS[mgr], owner=owner, position=pos,
                       liquidity=pos["liquidity"], tranches=tranches)

    first = reserves[0]
    reserve_in = (first["reserve0"] if first["token_in"] == first["token0"]
                  else first["reserve1"])
    impact_bps = amount_in * 10000 // (reserve_in + amount_in) if reserve_in > 0 else 10000
    if impact_bps > MAX_PRICE_IMPACT_BPS:
        reasons.append(
            f"V2 池深度不足：预计价格冲击 {impact_bps / 100:.1f}%"
            f"（上限 {MAX_PRICE_IMPACT_BPS / 100:.0f}%）"
        )

    try:
        quote = chain.v2_quote(amount_in, path)
    except Exception as e:
        return _result(False, [f"V2 报价失败：{e}"], manager=mgr,
                       manager_label=MANAGERS[mgr], owner=owner, position=pos,
                       liquidity=pos["liquidity"], tranches=tranches)
    if quote <= 0:
        reasons.append("V2 报价为 0")

    mins_out = None
    if mins is not None:
        try:
            mins_out = [int(x) for x in mins]
        except (TypeError, ValueError):
            reasons.append(f"mins 格式不对：{mins}")
            mins_out = None
        if mins_out is not None:
            if len(mins_out) != 3:
                reasons.append("mins 必须是 3 个整数")
            elif all(m == 0 for m in mins_out):
                reasons.append("三批 minOut 不能全为 0（无滑点保护）")
            else:
                for i, m in enumerate(mins_out):
                    share = quote * tranches[i] // 10000
                    if m > share:
                        reasons.append(f"第 {i + 1} 批 minOut {m} 高于当批报价 {share}，会必然 revert")

    if mins_out is None and quote > 0:
        mins_out = [
            quote * tranches[i] // 10000 * (10000 - slippage_bps) // 10000
            for i in range(3)
        ]
        if any(m <= 0 for m in mins_out):
            reasons.append(
                f"自动计算的 minOut 出现 0（滑点 {slippage_bps} bps 太大或报价太小）"
            )

    return _result(
        not reasons, reasons,
        manager=mgr, manager_label=MANAGERS[mgr], owner=owner, position=pos,
        liquidity=pos["liquidity"], amount_in=amount_in, quote=quote,
        mins=mins_out, tranches=tranches, price_impact_bps=impact_bps,
    )


def liquidity_of(nft, manager=None):
    """兼容旧接口：按 NFT 自动识别 manager 后读全额流动性。"""
    mgr, _owner = detect_manager(CHAIN, nft, manager)
    return CHAIN.positions(mgr, nft)["liquidity"]


# ---------------- Telegram 命令 ----------------

def _reject(pf, prefix="拒绝撤池（preflight 未通过）："):
    lines = [prefix]
    lines += [f"- {r}" for r in pf.get("reasons", [])]
    lines.append("未生成待确认，未调用 lp exit。")
    return "\n".join(lines)


def _split_opts(parts):
    positional, opts = [], {}
    i = 0
    while i < len(parts):
        p = parts[i]
        if p.startswith("--"):
            if i + 1 >= len(parts):
                raise ValueError(f"{p} 缺少参数")
            opts[p[2:]] = parts[i + 1]
            i += 2
        else:
            positional.append(p)
            i += 1
    return positional, opts


def _opt_list(opts, key, default=None):
    if key not in opts:
        return default
    return [int(x) for x in opts[key].split(",") if x.strip() != ""]


def handle(text, chat_id):
    c = cfg()
    allowed = str(c.get("telegram_chat_id") or "")
    if allowed and str(chat_id) != allowed:
        return None
    parts = text.strip().split()
    if not parts:
        return None
    cmd = parts[0].split("@")[0].lower()

    if cmd in ("/help", "/start"):
        return ("LP bot 命令：\n"
                "/status 当前仓位\n"
                "/report 7 天报表\n"
                "/range <token> [amount] [days] 区间建议\n"
                "/add <pool> <amount> <lower> <upper> [wallet] 加池预览\n"
                "/planadd <token> <amount> [wallet] 区间+加池一键预览\n"
                "/addconfirm <hash8> 执行加池\n"
                "/exit <nft> <tokenIn> <tokenOut> <path> [liquidity] [--manager 0x…] [--mins a,b,c] 预览撤池\n"
                "/confirm <nft> 真正执行\n"
                "preflight 会检查 owner/manager/全额流动性/path/V2 深度/minOut，不通过直接拒绝。")

    if cmd == "/status":
        return run([LP, "status"])[:4000]

    if cmd == "/report":
        return run([LP, "report", "--days", "7"])[:4000]

    if cmd == "/range":
        if len(parts) < 2:
            return "用法：/range <token> [amount_usd] [days]"
        token = parts[1]
        amount = parts[2] if len(parts) > 2 else "100"
        days = parts[3] if len(parts) > 3 else "7"
        out = run([LP, "range", token, "--amount", amount, "--days", days, "--json"])
        try:
            data = json.loads(out)
        except Exception:
            return out[:4000]
        p = data.get("pool") or {}
        rec = data.get("recommended") or {}
        lines = [
            "LP 区间建议（只读）",
            f"池子：{p.get('dex')} {p.get('address')}",
            f"价格：{data.get('current_price'):.8g} {p.get('price_unit', '')}",
            f"TVL：${p.get('tvl_usd', 0):,.0f}  24h：${p.get('volume_24h_usd', 0):,.0f}  fee：{p.get('fee', 0)*100:.2f}%",
            "",
            f"推荐：{rec.get('lower'):.8g} – {rec.get('upper'):.8g}（宽 {rec.get('width_pct'):.1f}%）",
            f"tick：{rec.get('tick_lower')} – {rec.get('tick_upper')}",
            f"APR：{rec.get('apr', 0)*100:,.1f}%  出界：{rec.get('out_of_range_prob', 0)*100:.1f}%  边界 IL：{rec.get('il_at_boundary', 0)*100:.1f}%",
        ]
        for i, alt in enumerate(data.get("alternatives") or [], 1):
            lines.append(
                f"备选 {i}：{alt['lower']:.8g} – {alt['upper']:.8g}  "
                f"宽 {alt['width_pct']:.1f}%  APR {alt['apr']*100:,.1f}%  "
                f"出界 {alt['out_of_range_prob']*100:.1f}%"
            )
        if data.get("warnings"):
            lines.append("")
            lines += [f"! {w}" for w in data["warnings"][:3]]
        return "\n".join(lines)[:4000]

    if cmd == "/exit":
        try:
            pos_args, opts = _split_opts(parts[1:])
        except ValueError as e:
            return f"参数错误：{e}"
        if len(pos_args) < 4:
            return ("用法：/exit <nft> <tokenIn> <tokenOut> <path> [liquidity] "
                    "[--manager 0x…] [--mins a,b,c]")
        nft, token_in, token_out, path_s = pos_args[:4]
        liq = pos_args[4] if len(pos_args) > 4 else None
        path = [x.strip() for x in path_s.split(",") if x.strip()]
        try:
            pf = preflight(
                nft, token_in, token_out, path,
                liquidity=liq,
                manager=opts.get("manager"),
                mins=_opt_list(opts, "mins"),
                tranches=_opt_list(opts, "tranches"),
                slippage_bps=int(opts.get("slippage-bps", DEFAULT_SLIPPAGE_BPS)),
            )
        except Exception as e:
            return f"preflight 失败：{e}"
        if not pf["ok"]:
            return _reject(pf)

        args = [LP, "exit", "--nft", nft, "--liquidity", str(pf["liquidity"]),
                "--token-in", token_in, "--token-out", token_out,
                "--path", ",".join(path),
                "--tranches", ",".join(str(x) for x in pf["tranches"]),
                "--mins", ",".join(str(x) for x in pf["mins"]),
                "--dry-run"]
        out = run(args)
        save_json(PENDING, {"nft": nft, "liquidity": pf["liquidity"], "token_in": token_in,
                            "token_out": token_out, "path": ",".join(path),
                            "manager": pf["manager"], "tranches": pf["tranches"],
                            "mins": pf["mins"], "at": int(time.time())})
        return (out[:3000] + f"\n\n已保存待确认。回复 /confirm {nft} 真正执行。")

    if cmd == "/planadd":
        pos_args, opts = _split_opts(parts[1:])
        if len(pos_args) < 2:
            return "用法：/planadd <token> <amount> [wallet]"
        token, amount = pos_args[0], pos_args[1]
        wallet = pos_args[2] if len(pos_args) > 2 else opts.get("wallet", OKX)
        out = run([LP, "plan-add", token, "--amount", amount, "--wallet", wallet, "--json"])
        try:
            data = json.loads(out)
        except Exception:
            return out[:4000]
        save_json(ADD_PREVIEW, data["preview"])
        class Plan:
            stdout = ""
        try:
            p = subprocess.run([sys.executable, ADD_EXEC, "--preview", ADD_PREVIEW, "--dry-run"],
                               capture_output=True, text=True, timeout=120)
            line = (p.stdout or "").splitlines()[0]
            plan_hash = line.split("plan hash:")[1].split()[0]
        except Exception as e:
            return f"计划生成失败：{e}"
        save_json(PENDING_ADD, {"preview": ADD_PREVIEW, "plan_hash": plan_hash,
                                "wallet": wallet, "at": int(time.time())})
        r = data["range"]; pv = data["preview"]
        return ("一键加池预览：\n"
                f"池子 {r['pool']}\n"
                f"区间 {r['tick_lower']} → {r['tick_upper']}（宽 {r['width_pct']:.1f}%）\n"
                f"APR {r['apr']*100:,.1f}%  出界 {r['out_of_range_prob']*100:.1f}%\n"
                f"需要 {pv['amount0_raw']} / {pv['amount1_raw']}（raw）\n"
                f"计划 hash：{plan_hash}\n"
                f"回复 /addconfirm {plan_hash} 执行；60 分钟内有效。")

    if cmd == "/add":
        try:
            pos_args, opts = _split_opts(parts[1:])
        except ValueError as e:
            return f"参数错误：{e}"
        if len(pos_args) < 4:
            return "用法：/add <pool> <amount> <tick_lower> <tick_upper> [wallet]"
        pool, amount, lo, hi = pos_args[:4]
        wallet = pos_args[4] if len(pos_args) > 4 else opts.get("wallet", OKX)
        out = run([LP, "add-preview", "--pool", pool, "--amount", amount,
                   "--tick-lower", lo, "--tick-upper", hi, "--wallet", wallet, "--json"])
        try:
            data = json.loads(out)
        except Exception:
            return out[:4000]
        save_json(ADD_PREVIEW, data)
        try:
            p = subprocess.run([sys.executable, ADD_EXEC, "--preview", ADD_PREVIEW, "--dry-run"],
                               capture_output=True, text=True, timeout=120)
            line = (p.stdout or "").splitlines()[0]
            plan_hash = line.split("plan hash:")[1].split()[0]
        except Exception as e:
            return f"计划生成失败：{e}"
        save_json(PENDING_ADD, {"preview": ADD_PREVIEW, "plan_hash": plan_hash,
                                "wallet": wallet, "at": int(time.time())})
        return ("加池预览：\n"
                f"池子 {data.get('dex')} {data.get('pool')}\n"
                f"需要 {data['amount0_raw']} / {data['amount1_raw']}（raw）\n"
                f"NPM {data.get('npm')}\n"
                f"计划 hash：{plan_hash}\n"
                f"回复 /addconfirm {plan_hash} 执行；60 分钟内有效。")

    if cmd == "/addconfirm":
        if len(parts) < 2:
            return "用法：/addconfirm <hash8>"
        h = parts[1]
        p = load_json(PENDING_ADD, {}) or {}
        if not p or p.get("plan_hash") != h:
            return "没有匹配的加池计划；先 /add ..."
        if int(time.time()) - int(p.get("at", 0)) > 3600:
            return "加池计划已过期，请重新 /add。"
        wallet = str(p.get("wallet", "")).lower()
        signer = "okx" if wallet == OKX else ("binance" if wallet == BINANCE else "")
        if not signer:
            return "无法识别签名钱包；用 OKX 或旧币安钱包。"
        out = run([LP, "add", "--preview", p["preview"], "--signer", signer, "--confirm", h])
        save_json(PENDING_ADD, {})
        return out[:4000]

    if cmd == "/confirm":
        if len(parts) < 2:
            return "用法：/confirm <nft>"
        nft = parts[1]
        p = load_json(PENDING, {}) or {}
        if not p or str(p.get("nft")) != str(nft):
            return "没有匹配的待确认撤池；先 /exit ..."
        if int(time.time()) - int(p.get("at", 0)) > 1800:
            return "待确认已过期（30 分钟），请重新 /exit。"
        path = [x.strip() for x in str(p.get("path", "")).split(",") if x.strip()]
        pf = preflight(
            nft, p["token_in"], p["token_out"], path,
            liquidity=p.get("liquidity"),
            manager=p.get("manager"),
            mins=p.get("mins"),
            tranches=p.get("tranches"),
        )
        if not pf["ok"]:
            return _reject(pf, "拒绝执行（preflight 未通过）：").replace(
                "未生成待确认", "待确认保留")
        args = [LP, "exit", "--nft", nft, "--liquidity", str(p["liquidity"]),
                "--token-in", p["token_in"], "--token-out", p["token_out"],
                "--path", ",".join(path),
                "--tranches", ",".join(str(x) for x in pf["tranches"]),
                "--mins", ",".join(str(x) for x in pf["mins"]),
                "--confirm", nft]
        out = run(args)
        save_json(PENDING, {})
        return out[:4000]

    return "未知命令，发 /help"


def tg(token, method, params):
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=data)
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read().decode())


def main():
    c = cfg()
    token = os.environ.get("LP_BOT_TOKEN") or c.get("telegram_bot_token")
    if not token:
        print("missing telegram token", file=sys.stderr)
        return 1
    offset = int(load_json(OFFSET, 0) or 0)
    print("lp bot started", flush=True)
    while True:
        try:
            r = tg(token, "getUpdates", {"offset": offset, "timeout": 30})
            for u in r.get("result", []):
                offset = u["update_id"] + 1
                save_json(OFFSET, offset)
                msg = u.get("message") or {}
                text = msg.get("text") or ""
                chat = (msg.get("chat") or {}).get("id")
                if not text or chat is None:
                    continue
                try:
                    reply = handle(text, chat)
                except Exception as e:
                    reply = f"执行失败：{e}"
                if reply:
                    for i in range(0, len(reply), 4000):
                        try:
                            tg(token, "sendMessage", {"chat_id": chat, "text": reply[i:i+4000],
                                                      "disable_web_page_preview": "true"})
                        except Exception as e:
                            print("send error", e, file=sys.stderr)
        except Exception as e:
            print("poll error", e, file=sys.stderr)
            time.sleep(5)


if __name__ == "__main__":
    sys.exit(main())
