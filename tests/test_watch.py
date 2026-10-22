"""Watchlist 模块单测：覆盖 APR 计算、异动检测、BTW/USDT 池子解析、原子写、以及 dry-run 模式。"""
import io
import json
import os
import urllib.request
import pytest

from watchlist.watch import (
    calc_fee_apr,
    parse_fee,
    check_alerts,
    resolve_pool,
    atomic_write_json,
    fetch_pair_metrics,
    run_round,
    send_telegram,
)


# ---------------- 1. APR 计算测试 ----------------

def test_parse_fee():
    assert parse_fee(0.01) == 0.01
    assert parse_fee("0.01") == 0.01
    assert parse_fee("1%") == 0.01
    assert parse_fee(1) == 0.01
    assert parse_fee("0.25%") == 0.0025
    assert parse_fee(None) == 0.0


def test_calc_fee_apr_standard():
    # vol24 = $100,000, fee = 1% (0.01), tvl = $50,000
    # fee APR = 100,000 * 0.01 * 365 / 50,000 * 100 = 730.0%
    apr = calc_fee_apr(100000, 0.01, 50000)
    assert pytest.approx(apr, 0.01) == 730.0


def test_calc_fee_apr_string_fee():
    apr = calc_fee_apr(100000, "1%", 50000)
    assert pytest.approx(apr, 0.01) == 730.0


def test_calc_fee_apr_zero_or_none_tvl():
    assert calc_fee_apr(100000, 0.01, 0) == 0.0
    assert calc_fee_apr(100000, 0.01, None) == 0.0
    assert calc_fee_apr(0, 0.01, 50000) == 0.0
    assert calc_fee_apr(None, 0.01, 50000) == 0.0


# ---------------- 2. 变化/告警检测测试 ----------------

def test_check_alerts_chg24_over_20():
    # 涨跌幅超过 20%
    curr_up = {"pair": "A/B", "chg24": 25.5, "price": 1.25, "tvl": 100000, "fee_apr": 50.0}
    alerts = check_alerts(curr_up)
    assert len(alerts) == 1
    assert "24h价格涨跌幅超过20%" in alerts[0]

    curr_down = {"pair": "A/B", "chg24": -21.0, "price": 0.79, "tvl": 100000, "fee_apr": 50.0}
    alerts_down = check_alerts(curr_down)
    assert len(alerts_down) == 1
    assert "-21.00%" in alerts_down[0]

    curr_normal = {"pair": "A/B", "chg24": 15.0, "price": 1.15, "tvl": 100000, "fee_apr": 50.0}
    assert len(check_alerts(curr_normal)) == 0


def test_check_alerts_price_change_vs_previous():
    prev = {"pair": "A/B", "price": 100.0, "tvl": 100000, "fee_apr": 50.0, "chg24": 5.0}
    # 价格相对上次快照涨 25%
    curr = {"pair": "A/B", "price": 125.0, "tvl": 100000, "fee_apr": 50.0, "chg24": 5.0}
    alerts = check_alerts(curr, prev)
    assert any("较上次快照价格波动超过20%" in a for a in alerts)


def test_check_alerts_tvl_drop_over_30():
    prev = {"pair": "A/B", "price": 1.0, "tvl": 100000, "fee_apr": 100.0, "chg24": 0.0}
    # TVL 跌 35%
    curr_drop = {"pair": "A/B", "price": 1.0, "tvl": 65000, "fee_apr": 100.0, "chg24": 0.0}
    alerts = check_alerts(curr_drop, prev)
    assert any("TVL较前次下跌超30%" in a for a in alerts)

    # TVL 仅跌 20%，未达 30% 阈值
    curr_mild = {"pair": "A/B", "price": 1.0, "tvl": 80000, "fee_apr": 100.0, "chg24": 0.0}
    assert not any("TVL较前次下跌超30%" in a for a in check_alerts(curr_mild, prev))


def test_check_alerts_apr_drop_over_50():
    prev = {"pair": "A/B", "price": 1.0, "tvl": 100000, "fee_apr": 200.0, "chg24": 0.0}
    # APR 从 200% 跌到 80%（跌幅 60% > 50%）
    curr_drop = {"pair": "A/B", "price": 1.0, "tvl": 100000, "fee_apr": 80.0, "chg24": 0.0}
    alerts = check_alerts(curr_drop, prev)
    assert any("Fee APR较前次下跌超50%" in a for a in alerts)

    # APR 跌 40%，未达 50% 阈值
    curr_mild = {"pair": "A/B", "price": 1.0, "tvl": 100000, "fee_apr": 120.0, "chg24": 0.0}
    assert not any("Fee APR较前次下跌超50%" in a for a in check_alerts(curr_mild, prev))


# ---------------- 3. 池子地址解析测试 ----------------

def test_resolve_pool_from_entry():
    entry = {"pair": "BNCB/WBNB", "pool": "0x320e8096e5e7a46E43446141A5B15d801FC596f5"}
    assert resolve_pool(entry, {}) == "0x320e8096e5e7a46E43446141A5B15d801FC596f5"


def test_resolve_pool_from_monitor_cfg():
    entry = {"pair": "BTW/USDT", "pool": ""}
    monitor_cfg = {"pool": "0x1234567890abcdef1234567890abcdef12345678"}
    assert resolve_pool(entry, monitor_cfg) == "0x1234567890abcdef1234567890abcdef12345678"


def test_resolve_pool_empty_when_missing():
    entry = {"pair": "BTW/USDT", "pool": ""}
    assert resolve_pool(entry, {}) == ""
    assert resolve_pool(entry, None) == ""


# ---------------- 4. 原子写文件测试 ----------------

def test_atomic_write_json(tmp_path):
    target = tmp_path / "subdir" / "latest.json"
    data = {"hello": "world", "apr": 123.45}
    atomic_write_json(str(target), data)

    assert target.exists()
    with open(target, "r", encoding="utf-8") as f:
        loaded = json.load(f)
    assert loaded == data


# ---------------- 5. DexScreener HTTP 解析与 Mock ----------------

class DummyResponse:
    def __init__(self, data_dict, status=200):
        self.raw = json.dumps(data_dict).encode("utf-8")
        self.status = status

    def read(self):
        return self.raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        pass


def test_fetch_pair_metrics(monkeypatch):
    sample_response = {
        "pairs": [
            {
                "dexId": "pancakeswap",
                "pairAddress": "0x320e8096e5e7a46e43446141a5b15d801fc596f5",
                "baseToken": {"symbol": "BNCB"},
                "quoteToken": {"symbol": "WBNB"},
                "priceUsd": "2.50",
                "liquidity": {"usd": 500000.0},
                "volume": {"h24": 150000.0},
                "priceChange": {"h24": 12.34}
            }
        ]
    }

    def fake_urlopen(req, timeout=10):
        return DummyResponse(sample_response)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    res = fetch_pair_metrics("bsc", "0x320e8096e5e7a46e43446141a5b15d801fc596f5")
    assert res is not None
    assert res["tvl"] == 500000.0
    assert res["vol24"] == 150000.0
    assert res["chg24"] == 12.34
    assert res["price"] == 2.50
    assert res["base_token"] == "BNCB"


# ---------------- 6. dry-run 模式测试 ----------------

def test_run_round_dry_run(monkeypatch, tmp_path, capsys):
    config_file = tmp_path / "config.json"
    output_file = tmp_path / "latest.json"
    mon_file = tmp_path / "monitor.json"

    config_data = [
        {"chain": "bsc", "pair": "TEST/USDT", "pool": "0xtestpool", "fee": 0.01},
        {"chain": "bsc", "pair": "BTW/USDT", "pool": "", "fee": 0.01}
    ]
    with open(config_file, "w") as f:
        json.dump(config_data, f)
    with open(mon_file, "w") as f:
        json.dump({"telegram_bot_token": "TOK", "telegram_chat_id": "CHAT"}, f)

    sample_response = {
        "pairs": [
            {
                "dexId": "uniswap",
                "pairAddress": "0xtestpool",
                "priceUsd": "10.0",
                "liquidity": {"usd": 100000.0},
                "volume": {"h24": 50000.0},
                "priceChange": {"h24": 25.0}  # 触发 >20% 告警
            }
        ]
    }

    def fake_urlopen(req, timeout=10):
        return DummyResponse(sample_response)

    tg_called = []
    def fake_send_telegram(tok, chat, txt):
        tg_called.append((tok, chat, txt))
        return True

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr("watchlist.watch.send_telegram", fake_send_telegram)

    # 运行 dry-run
    payload, alerts = run_round(
        config_path=str(config_file),
        output_path=str(output_file),
        monitor_config_path=str(mon_file),
        dry_run=True
    )

    out = capsys.readouterr().out
    assert "[dry-run]" in out
    assert "TEST/USDT" in out
    assert "BTW/USDT" in out
    # 验证 dry-run 下不写 latest.json，也不调 send_telegram
    assert not output_file.exists()
    assert len(tg_called) == 0
    assert len(alerts) == 1


# ---------------- 7. 完整运行流程测试（写文件与发告警） ----------------

def test_run_round_full_execution(monkeypatch, tmp_path):
    config_file = tmp_path / "config.json"
    output_file = tmp_path / "latest.json"
    mon_file = tmp_path / "monitor.json"

    # 先放一份旧快照（高 TVL，高 APR）
    old_snapshot = {
        "updated_at": "2026-10-22T00:00:00Z",
        "pools": [
            {
                "chain": "bsc",
                "pair": "TEST/USDT",
                "pool": "0xtestpool",
                "fee": 0.01,
                "tvl": 200000.0,
                "vol24": 100000.0,
                "price": 10.0,
                "fee_apr": 182.5
            }
        ]
    }
    with open(output_file, "w") as f:
        json.dump(old_snapshot, f)

    config_data = [
        {"chain": "bsc", "pair": "TEST/USDT", "pool": "0xtestpool", "fee": 0.01}
    ]
    with open(config_file, "w") as f:
        json.dump(config_data, f)
    with open(mon_file, "w") as f:
        json.dump({"telegram_bot_token": "MOCK_TOKEN", "telegram_chat_id": "MOCK_CHAT"}, f)

    # 新数据：TVL 从 200,000 暴跌到 100,000（跌 50% > 30%）
    # 成交量从 100,000 跌到 10,000（新 APR = 10000*0.01*365/100000*100 = 36.5%，跌幅 (182.5-36.5)/182.5 = 80% > 50%）
    sample_response = {
        "pairs": [
            {
                "dexId": "uniswap",
                "pairAddress": "0xtestpool",
                "priceUsd": "10.0",
                "liquidity": {"usd": 100000.0},
                "volume": {"h24": 10000.0},
                "priceChange": {"h24": -5.0}
            }
        ]
    }

    def fake_urlopen(req, timeout=10):
        return DummyResponse(sample_response)

    tg_messages = []
    def fake_send_telegram(tok, chat, txt):
        tg_messages.append((tok, chat, txt))
        return True

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr("watchlist.watch.send_telegram", fake_send_telegram)

    payload, alerts = run_round(
        config_path=str(config_file),
        output_path=str(output_file),
        monitor_config_path=str(mon_file),
        dry_run=False
    )

    # 验证最新结果写入 output_file
    assert output_file.exists()
    with open(output_file, "r") as f:
        saved = json.load(f)
    assert len(saved["pools"]) == 1
    assert saved["pools"][0]["tvl"] == 100000.0
    assert saved["pools"][0]["fee_apr"] == 36.5

    # 验证告警发送
    assert len(tg_messages) == 1
    token, chat, msg = tg_messages[0]
    assert token == "MOCK_TOKEN"
    assert chat == "MOCK_CHAT"
    assert "TVL较前次下跌超30%" in msg
    assert "Fee APR较前次下跌超50%" in msg
