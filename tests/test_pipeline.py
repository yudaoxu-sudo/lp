"""主进程编排测试。"""
import importlib.util
import os
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pl = _load("pipeline", "pipeline.py")


def item(**kw):
    base = {
        "sample_id": "X1", "chain": "base", "symbol": "ABC",
        "contract": "0x" + "11" * 20, "pool": "0x" + "22" * 20,
        "category": "meme", "regime": "up", "state_confirmation": "confirmed",
        "coverage_15m": 0.95, "fee": 0.003, "liquidity_usd": 500000, "volume_24h": 1000000, "age_hours": 48,
        "data_status": "full", "pool_verified": True, "market_hours": "24_7", "market_open": True,
        "security": {"is_honeypot": False, "cannot_sell_all": False, "buy_tax_pct": 0,
                     "sell_tax_pct": 0, "owner_renounced": True, "is_mintable": False,
                     "can_take_back_ownership": False, "hidden_owner": False,
                     "owner_change_balance": False, "slippage_modifiable": False,
                     "transfer_pausable": False, "is_blacklisted": False,
                     "is_open_source": True, "is_proxy": False, "lp_locked_pct": 0},
    }
    base.update(kw)
    return base


def test_pipeline_trade_card():
    out = pl.run([item()])
    assert out["admit"] == 1
    assert out["cards"][0]["playbook"]["strategy"] == "B_no_swap"
    assert out["cards"][0]["playbook"]["position_cap"] is None
    assert out["staged"] == 1


def test_pipeline_down_no_lp():
    out = pl.run([item(regime="down", state_confirmation="confirmed")])
    assert out["cards"][0]["playbook"]["decision"] == "no_lp"


def test_pipeline_writes_cards():
    import tempfile
    d = tempfile.mkdtemp()
    out = pl.run([item()], out_dir=d)
    assert os.path.exists(os.path.join(d, "cards.json"))
    assert os.path.exists(os.path.join(d, "cards.md"))
    assert out["cards"][0]["symbol"] == "ABC"
