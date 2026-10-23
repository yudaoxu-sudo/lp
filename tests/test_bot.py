"""Telegram bot 命令与 /exit preflight 测试（全部离线，不碰 RPC）。"""
import importlib.util
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


bot = _load("lp_bot", "bot/lp_bot.py")

BTW = "0x444045B0EE1ee319A660a5E3d604CA0ffA35ACaA"
USDT = "0x55d398326f99059fF775485246999027B3197955"
OTHER = "0x1111111111111111111111111111111111111111"
HELPER_OWNER = "0x30B2dbc73811079D0d3E0dD1f2b2fFFD1A15c866"
OLD_WALLET = "0x9d6c33117Bb7B9E6B6e15ebdE769912680C66A5F"
STRANGER = "0x32C5C30b0e24f0D09941fBC9b114D899401C2266"
PAIR = "0x905f68a94E8f29C27c7Ffc3b40447931A4f5E1b4"
ZERO = "0x0000000000000000000000000000000000000000"


def pos(token0, token1, liquidity, fee=3000, lower=1260, upper=12300):
    return {"token0": token0, "token1": token1, "fee": fee,
            "tick_lower": lower, "tick_upper": upper,
            "liquidity": liquidity, "owed0": 0, "owed1": 0}


class FakeChain:
    def __init__(self, owners=None, positions=None, helper_owner=HELPER_OWNER,
                 paused=False, allowed=True, pairs=None, reserves=None, quotes=None):
        self._owners = {(k[0].lower(), str(k[1])): v for k, v in (owners or {}).items()}
        self._positions = {(k[0].lower(), str(k[1])): v for k, v in (positions or {}).items()}
        self._helper_owner = helper_owner
        self._paused = paused
        self._allowed = allowed
        self.pairs = {(a.lower(), b.lower()): p for (a, b), p in (pairs or {}).items()}
        self.reserves = {k.lower(): v for k, v in (reserves or {}).items()}
        self.quotes = quotes or {}

    def owner_of(self, manager, nft):
        v = self._owners.get((manager.lower(), str(nft)))
        if v is None:
            raise RuntimeError("no such token")
        return v

    def positions(self, manager, nft):
        v = self._positions.get((manager.lower(), str(nft)))
        if v is None:
            raise RuntimeError("no such position")
        return v

    def helper_owner(self):
        return self._helper_owner

    def helper_router(self):
        return bot.PANCAKE_V2_ROUTER

    def helper_paused(self):
        return self._paused

    def router_allowed(self, router):
        return self._allowed

    def v3_pool(self, manager, token0, token1, fee):
        return "0x00000000000000000000000000000000000000p0"

    def slot0_sqrt(self, pool):
        return 110605492820781659537925028628

    def v2_pair(self, a, b):
        return self.pairs.get((a.lower(), b.lower()), ZERO)

    def v2_pair_tokens(self, pair):
        return BTW, USDT

    def v2_reserves(self, pair):
        return self.reserves.get(pair.lower(), (0, 0))

    def v2_quote(self, amount_in, path):
        return self.quotes.get(tuple(p.lower() for p in path), 0)


def setup_cfg(monkeypatch):
    monkeypatch.setattr(bot, "cfg", lambda: {"telegram_chat_id": "1"})


def btw_chain():
    """复刻线上：2846725 同时存在于 Uniswap 和 Pancake，owner 都不是 helper owner。"""
    return FakeChain(
        owners={
            (bot.UNISWAP_NPM, 2846725): OLD_WALLET,
            (bot.PANCAKE_NPM, 2846725): STRANGER,
        },
        positions={
            (bot.UNISWAP_NPM, 2846725): pos(BTW, USDT, 13460401189806360504),
            (bot.PANCAKE_NPM, 2846725): pos(OTHER, USDT, 0, fee=100, lower=-58959, upper=-58949),
        },
    )


def test_unauthorized(monkeypatch):
    setup_cfg(monkeypatch)
    assert bot.handle("/status", "2") is None


def test_help(monkeypatch):
    setup_cfg(monkeypatch)
    txt = bot.handle("/help", "1")
    assert "/status" in txt and "/exit" in txt and "/confirm" in txt
    assert "--manager" in txt


def test_status(monkeypatch):
    setup_cfg(monkeypatch)
    monkeypatch.setattr(bot, "run", lambda cmd, timeout=180: "BTW inside -13%")
    assert "BTW" in bot.handle("/status", "1")


# ---------------- preflight ----------------

def test_btw_on_uniswap_helper_is_pancake_rejected():
    """BTW 2846725 在 Uniswap，helper 只支持 Pancake -> 必须拒绝。"""
    chain = btw_chain()
    pf = bot.preflight(2846725, BTW, USDT, [BTW, USDT], chain=chain)
    assert pf["ok"] is False
    # 自动识别到 Uniswap，而不是默认 Pancake
    assert pf["manager"] == bot.UNISWAP_NPM
    txt = " ".join(pf["reasons"])
    assert "ExitHelper.owner" in txt and OLD_WALLET in txt


def test_zero_liquidity_rejected():
    chain = FakeChain(
        owners={(bot.PANCAKE_NPM, 1): HELPER_OWNER},
        positions={(bot.PANCAKE_NPM, 1): pos(BTW, USDT, 0)},
    )
    pf = bot.preflight(1, BTW, USDT, [BTW, USDT], chain=chain)
    assert pf["ok"] is False
    assert any("流动性为 0" in r for r in pf["reasons"])


def test_path_mismatch_rejected():
    chain = FakeChain(
        owners={(bot.PANCAKE_NPM, 1): HELPER_OWNER},
        positions={(bot.PANCAKE_NPM, 1): pos(BTW, USDT, 10**18)},
    )
    pf = bot.preflight(1, OTHER, USDT, [OTHER, USDT], chain=chain)
    assert pf["ok"] is False
    assert any("tokenIn/tokenOut" in r for r in pf["reasons"])


def test_path_endpoint_mismatch_rejected():
    chain = FakeChain(
        owners={(bot.PANCAKE_NPM, 1): HELPER_OWNER},
        positions={(bot.PANCAKE_NPM, 1): pos(BTW, USDT, 10**18)},
        pairs={(BTW, USDT): PAIR},
        reserves={PAIR: (10**24, 10**24)},
    )
    pf = bot.preflight(1, BTW, USDT, [BTW, OTHER], chain=chain)
    assert pf["ok"] is False
    assert any("path 最后一个地址" in r for r in pf["reasons"])


def test_unknown_manager_rejected():
    chain = btw_chain()
    pf = bot.preflight(2846725, BTW, USDT, [BTW, USDT],
                       manager="0x2222222222222222222222222222222222222222", chain=chain)
    assert pf["ok"] is False
    assert any("未知 manager" in r for r in pf["reasons"])


def test_v2_pair_missing_rejected():
    chain = FakeChain(
        owners={(bot.PANCAKE_NPM, 1): HELPER_OWNER},
        positions={(bot.PANCAKE_NPM, 1): pos(BTW, USDT, 10**18)},
    )
    pf = bot.preflight(1, BTW, USDT, [BTW, USDT], chain=chain)
    assert pf["ok"] is False
    assert any("没有交易对" in r for r in pf["reasons"])


def test_all_zero_mins_rejected():
    chain = FakeChain(
        owners={(bot.PANCAKE_NPM, 1): HELPER_OWNER},
        positions={(bot.PANCAKE_NPM, 1): pos(BTW, USDT, 10**18)},
        pairs={(BTW, USDT): PAIR},
        reserves={PAIR: (10**24, 10**24)},
        quotes={(BTW.lower(), USDT.lower()): 500},
    )
    pf = bot.preflight(1, BTW, USDT, [BTW, USDT], mins=[0, 0, 0], chain=chain)
    assert pf["ok"] is False
    assert any("不能全为 0" in r for r in pf["reasons"])


def test_shallow_pool_rejected(monkeypatch):
    chain = FakeChain(
        owners={(bot.PANCAKE_NPM, 1): HELPER_OWNER},
        positions={(bot.PANCAKE_NPM, 1): pos(BTW, USDT, 10**18)},
        pairs={(BTW, USDT): PAIR},
        reserves={PAIR: (10**16, 10**16)},
        quotes={(BTW.lower(), USDT.lower()): 1},
    )
    monkeypatch.setattr(bot, "position_amount_in", lambda chain, mgr, pos, tin: 10**18)
    pf = bot.preflight(1, BTW, USDT, [BTW, USDT], chain=chain)
    assert pf["ok"] is False
    assert any("池深度不足" in r for r in pf["reasons"])


def test_partial_liquidity_rejected():
    chain = FakeChain(
        owners={(bot.PANCAKE_NPM, 1): HELPER_OWNER},
        positions={(bot.PANCAKE_NPM, 1): pos(BTW, USDT, 10**18)},
    )
    pf = bot.preflight(1, BTW, USDT, [BTW, USDT], liquidity=10**17, chain=chain)
    assert pf["ok"] is False
    assert any("全额" in r for r in pf["reasons"])


def test_happy_path_auto_mins(monkeypatch):
    chain = FakeChain(
        owners={(bot.PANCAKE_NPM, 1): HELPER_OWNER},
        positions={(bot.PANCAKE_NPM, 1): pos(BTW, USDT, 10**18)},
        pairs={(BTW, USDT): PAIR},
        reserves={PAIR: (10**24, 10**24)},
        quotes={(BTW.lower(), USDT.lower()): 500},
    )
    monkeypatch.setattr(bot, "position_amount_in", lambda chain, mgr, pos, tin: 1000)
    pf = bot.preflight(1, BTW, USDT, [BTW, USDT], chain=chain)
    assert pf["ok"] is True
    assert pf["manager"] == bot.PANCAKE_NPM
    assert pf["mins"] == [245, 147, 98]
    assert all(m > 0 for m in pf["mins"])


# ---------------- Telegram 命令 ----------------

def test_exit_rejected_does_not_preview_or_save(monkeypatch):
    setup_cfg(monkeypatch)
    calls, saved = [], {}
    monkeypatch.setattr(bot, "preflight", lambda *a, **k: {"ok": False, "reasons": ["owner 不匹配"]})
    monkeypatch.setattr(bot, "run", lambda cmd, timeout=180: calls.append(cmd) or "SHOULD_NOT_RUN")
    monkeypatch.setattr(bot, "save_json", lambda p, d: saved.update(d))

    out = bot.handle(f"/exit 2846725 {BTW} {USDT} {BTW},{USDT}", "1")
    assert "拒绝撤池" in out and "owner 不匹配" in out
    assert calls == []
    assert saved == {}


def test_exit_preview_and_confirm(monkeypatch):
    setup_cfg(monkeypatch)
    calls = []
    saved = {}
    monkeypatch.setattr(bot, "run", lambda cmd, timeout=180: calls.append(cmd) or "PREVIEW_OK")
    monkeypatch.setattr(bot, "save_json", lambda p, d: saved.update({"path": p, "data": d}))
    monkeypatch.setattr(bot, "load_json", lambda p, d=None: saved.get("data", d))
    monkeypatch.setattr(bot, "preflight", lambda *a, **k: {
        "ok": True, "reasons": [], "liquidity": 123456,
        "mins": [10, 20, 30], "tranches": [5000, 3000, 2000],
        "manager": bot.PANCAKE_NPM,
    })

    out = bot.handle(f"/exit 7698440 {BTW} {USDT} {BTW},{USDT}", "1")
    assert "PREVIEW_OK" in out and "confirm" in out
    assert calls[-1][:3] == [bot.LP, "exit", "--nft"]
    assert "--dry-run" in calls[-1]
    assert "10,20,30" in calls[-1]
    assert saved["data"]["nft"] == "7698440"
    assert saved["data"]["manager"] == bot.PANCAKE_NPM

    out2 = bot.handle("/confirm 7698440", "1")
    assert "PREVIEW_OK" in out2
    assert "--confirm" in calls[-1] and "7698440" in calls[-1]
    assert saved["data"] == {}


def test_confirm_rechecks_preflight(monkeypatch):
    setup_cfg(monkeypatch)
    saved = {"data": {"nft": "1", "liquidity": 10, "token_in": BTW, "token_out": USDT,
                      "path": f"{BTW},{USDT}", "at": int(time.time())}}
    monkeypatch.setattr(bot, "load_json", lambda p, d=None: saved["data"])
    monkeypatch.setattr(bot, "save_json", lambda p, d: saved.update(data=d))
    monkeypatch.setattr(bot, "preflight", lambda *a, **k: {"ok": False, "reasons": ["now unsafe"]})
    out = bot.handle("/confirm 1", "1")
    assert "拒绝执行" in out and "now unsafe" in out
    assert saved["data"] != {}


def test_range(monkeypatch):
    import json
    setup_cfg(monkeypatch)
    payload = {
        "pool": {"dex": "uniswap-bsc", "address": "0x" + "aa" * 20,
                 "price_unit": "USDT/MEME", "tvl_usd": 100000,
                 "volume_24h_usd": 50000, "fee": 0.0025},
        "current_price": 1.0,
        "recommended": {"lower": 0.8, "upper": 1.2, "tick_lower": -100,
                        "tick_upper": 100, "width_pct": 40.0, "apr": 1.2,
                        "out_of_range_prob": 0.2, "il_at_boundary": 0.05},
        "alternatives": [],
        "warnings": ["test warning"],
    }
    monkeypatch.setattr(bot, "run", lambda cmd, timeout=180: json.dumps(payload))
    out = bot.handle("/range 0x" + "11" * 20 + " 50", "1")
    assert "LP 区间建议" in out
    assert "推荐" in out and "tick" in out
    assert "test warning" in out


def test_add_preview_and_confirm(monkeypatch):
    import json
    setup_cfg(monkeypatch)
    calls = []
    saved = {}
    payload = {
        "ok": True, "dex": "pancake", "pool": "0x" + "aa" * 20, "npm": "0x" + "bb" * 20,
        "amount0_raw": 1, "amount1_raw": 2, "wallet": "0x" + "99" * 20,
    }
    def fake_run(cmd, timeout=180):
        calls.append(cmd)
        return "TX_OK" if cmd[:2] == [bot.LP, "add"] else json.dumps(payload)
    monkeypatch.setattr(bot, "run", fake_run)
    monkeypatch.setattr(bot, "save_json", lambda p, d: saved.update({"path": p, "data": d}))
    monkeypatch.setattr(bot, "load_json", lambda p, d=None: saved.get("data", d))

    class Plan:
        stdout = "plan hash: deadbeef  (pass --confirm deadbeef to execute)\n"
    monkeypatch.setattr(bot.subprocess, "run", lambda *a, **k: Plan())

    out = bot.handle("/add 0x" + "aa" * 20 + " 0.02 -51700 -46450", "1")
    assert "加池预览" in out and "deadbeef" in out
    assert saved["data"]["plan_hash"] == "deadbeef"

    out2 = bot.handle("/addconfirm deadbeef", "1")
    assert "TX_OK" in out2
    assert calls[-1][:2] == [bot.LP, "add"]
    assert "--confirm" in calls[-1] and "deadbeef" in calls[-1]


def test_planadd_preview(monkeypatch):
    import json
    setup_cfg(monkeypatch)
    saved = {}
    payload = {
        "ok": True,
        "range": {"pool": "0x" + "aa" * 20, "tick_lower": -52150, "tick_upper": -46000,
                  "width_pct": 62.4, "apr": 11.9, "out_of_range_prob": 0.02,
                  "il_at_boundary": 0.08},
        "preview": {"amount0_raw": 1, "amount1_raw": 2, "npm": "0x" + "bb" * 20,
                    "simulation": {"ok": False, "error": "STF"}},
    }
    monkeypatch.setattr(bot, "run", lambda cmd, timeout=180: json.dumps(payload))
    monkeypatch.setattr(bot, "save_json", lambda p, d: saved.update({"path": p, "data": d}))
    class Plan:
        stdout = "plan hash: cafe1234  (pass --confirm cafe1234 to execute)\n"
    monkeypatch.setattr(bot.subprocess, "run", lambda *a, **k: Plan())

    out = bot.handle("/planadd 0x" + "11" * 20 + " 0.02", "1")
    assert "一键加池预览" in out and "cafe1234" in out
    assert "-52150" in out
    assert saved["data"]["plan_hash"] == "cafe1234"
