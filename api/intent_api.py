#!/usr/bin/env python3
"""Intent Queue HTTP API（只入队，不执行）。

环境变量：
  LP_INTENT_BIND / LP_INTENT_PORT   默认 127.0.0.1:8788
  LP_INTENT_DB                     默认 /var/lib/lp-ledger/ledger.db
  LP_INTENT_SUBMIT_TOKEN           agent 提交/读取
  LP_INTENT_APPROVE_TOKEN          人工批准/拒绝
未设置 token 时只允许本机。
"""
import hmac
import json
import os
import pathlib
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

if __package__ in (None, ""):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

try:
    from api import intent_queue as iq
except ImportError:
    import intent_queue as iq

DB = os.environ.get("LP_INTENT_DB", "/var/lib/lp-ledger/ledger.db")
SUBMIT = os.environ.get("LP_INTENT_SUBMIT_TOKEN", "")
APPROVE = os.environ.get("LP_INTENT_APPROVE_TOKEN", "")
MAX_BODY = 64 * 1024


def _auth(header, token):
    if not token:
        return True
    if not header or not header.startswith("Bearer "):
        return False
    return hmac.compare_digest(header[7:].encode(), token.encode())


class Handler(BaseHTTPRequestHandler):
    server_version = "lp-intent/1.0"

    def _send(self, code, payload):
        raw = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise iq.IntentError(413, "body too large")
        raw = self.rfile.read(n) if n else b"{}"
        try:
            d = json.loads(raw.decode())
        except Exception:
            raise iq.IntentError(400, "invalid JSON")
        if not isinstance(d, dict):
            raise iq.IntentError(400, "JSON object required")
        return d

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if not _auth(self.headers.get("Authorization"), SUBMIT):
            return self._send(401, {"ok": False, "error": "unauthorized"})
        if path == "/health":
            return self._send(200, {"ok": True})
        if path == "/intents":
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            status = (q.get("status") or [None])[0]
            return self._send(200, {"ok": True, "intents": iq.list_intents(DB, status)})
        return self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        try:
            if path == "/intents":
                if not _auth(self.headers.get("Authorization"), SUBMIT):
                    return self._send(401, {"ok": False, "error": "unauthorized"})
                b = self._body()
                row = iq.create_intent(DB, b.get("kind"), b.get("params"), b.get("reason", ""),
                                       b.get("ttl_seconds", 3600))
                return self._send(200, {"ok": True, "intent": row})
            parts = path.strip("/").split("/")
            if len(parts) == 3 and parts[0] == "intents" and parts[2] in ("approve", "reject"):
                if not _auth(self.headers.get("Authorization"), APPROVE):
                    return self._send(401, {"ok": False, "error": "approve unauthorized"})
                row = iq.decide_intent(DB, int(parts[1]), parts[2])
                return self._send(200, {"ok": True, "intent": row})
            return self._send(404, {"ok": False, "error": "not found"})
        except iq.IntentError as e:
            return self._send(e.status, {"ok": False, "error": str(e)})
        except Exception:
            return self._send(500, {"ok": False, "error": "internal error"})

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))


def main():
    bind = os.environ.get("LP_INTENT_BIND", "127.0.0.1")
    port = int(os.environ.get("LP_INTENT_PORT", "8788"))
    if not SUBMIT and bind != "127.0.0.1":
        raise SystemExit("LP_INTENT_SUBMIT_TOKEN required when binding non-local")
    srv = ThreadingHTTPServer((bind, port), Handler)
    srv.serve_forever()


if __name__ == "__main__":
    main()
