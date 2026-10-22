"""Telegram bot 命令测试。"""
import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


bot = _load("lp_bot", "bot/lp_bot.py")


def setup_cfg(monkeypatch):
    monkeypatch.setattr(bot, "cfg", lambda: {"telegram_chat_id": "1"})


def test_unauthorized(monkeypatch):
    setup_cfg(monkeypatch)
    assert bot.handle("/status", "2") is None


def test_help(monkeypatch):
    setup_cfg(monkeypatch)
    txt = bot.handle("/help", "1")
    assert "/status" in txt and "/exit" in txt and "/confirm" in txt


def test_status(monkeypatch):
    setup_cfg(monkeypatch)
    monkeypatch.setattr(bot, "run", lambda cmd, timeout=180: "BTW inside -13%")
    assert "BTW" in bot.handle("/status", "1")


def test_exit_preview_and_confirm(monkeypatch):
    setup_cfg(monkeypatch)
    calls = []
    saved = {}
    monkeypatch.setattr(bot, "run", lambda cmd, timeout=180: calls.append(cmd) or "PREVIEW_OK")
    monkeypatch.setattr(bot, "save_json", lambda p, d: saved.update({"path": p, "data": d}))
    monkeypatch.setattr(bot, "load_json", lambda p, d=None: saved.get("data", d))
    monkeypatch.setattr(bot, "liquidity_of", lambda nft: 123456)

    out = bot.handle("/exit 7698440 0xAAA 0xBBB 0xAAA,0xBBB", "1")
    assert "PREVIEW_OK" in out and "confirm" in out
    assert calls[-1][:3] == [bot.LP, "exit", "--nft"]
    assert "--dry-run" in calls[-1]
    assert saved["data"]["nft"] == "7698440"

    out2 = bot.handle("/confirm 7698440", "1")
    assert "PREVIEW_OK" in out2
    assert "--confirm" in calls[-1] and "7698440" in calls[-1]
    assert saved["data"] == {}
