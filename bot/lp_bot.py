#!/usr/bin/env python3
"""Telegram LP bot: /status /report /exit /confirm /help.

只服务授权 chat；/exit 先 dry-run，必须 /confirm <nft> 才真正调用 ExitHelper。
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

STATE_DIR = os.environ.get("LP_BOT_STATE", "/var/lib/lp-bot")
PENDING = os.path.join(STATE_DIR, "pending.json")
OFFSET = os.path.join(STATE_DIR, "offset")
LP = os.environ.get("LP_BIN", "/usr/local/bin/lp")
CAST = os.environ.get("LP_CAST", "/root/.foundry/bin/cast")
RPC = os.environ.get("LP_BSC_RPC", "https://bsc-dataseed.bnbchain.org")
MGR = "0x46A15B0b27311cedF172AB29E4f4766fbE7F4364"
MONITOR_CFG = "/etc/lp-monitor/2846725.json"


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


def liquidity_of(nft):
    out = run([CAST, "call", MGR,
               "positions(uint256)(uint96,address,address,address,uint24,int24,int24,uint128,uint256,uint256,uint128,uint128)",
               str(nft), "--rpc-url", RPC])
    lines = [x.strip() for x in out.splitlines() if x.strip()]
    if len(lines) < 8:
        raise RuntimeError(out[:300])
    return int(lines[7].split()[0])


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
                "/exit <nft> <tokenIn> <tokenOut> <path> [liquidity] 预览撤池\n"
                "/confirm <nft> 真正执行\n"
                "例：/exit 7698440 0x0E09.. 0x55d3.. 0x0E09..,0xbb4C..,0x55d3..")

    if cmd == "/status":
        return run([LP, "status"])[:4000]

    if cmd == "/report":
        return run([LP, "report", "--days", "7"])[:4000]

    if cmd == "/exit":
        if len(parts) < 5:
            return "用法：/exit <nft> <tokenIn> <tokenOut> <path> [liquidity]"
        nft, token_in, token_out, path = parts[1], parts[2], parts[3], parts[4]
        try:
            liq = parts[5] if len(parts) > 5 else str(liquidity_of(nft))
        except Exception as e:
            return f"读取流动性失败：{e}"
        args = [LP, "exit", "--nft", nft, "--liquidity", liq,
                "--token-in", token_in, "--token-out", token_out,
                "--path", path, "--dry-run"]
        out = run(args)
        save_json(PENDING, {"nft": nft, "liquidity": liq, "token_in": token_in,
                            "token_out": token_out, "path": path,
                            "at": int(time.time())})
        return (out[:3000] + f"\n\n已保存待确认。回复 /confirm {nft} 真正执行。")

    if cmd == "/confirm":
        if len(parts) < 2:
            return "用法：/confirm <nft>"
        nft = parts[1]
        p = load_json(PENDING, {}) or {}
        if not p or str(p.get("nft")) != str(nft):
            return "没有匹配的待确认撤池；先 /exit ..."
        if int(time.time()) - int(p.get("at", 0)) > 1800:
            return "待确认已过期（30 分钟），请重新 /exit。"
        args = [LP, "exit", "--nft", nft, "--liquidity", str(p["liquidity"]),
                "--token-in", p["token_in"], "--token-out", p["token_out"],
                "--path", p["path"], "--confirm", nft]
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
