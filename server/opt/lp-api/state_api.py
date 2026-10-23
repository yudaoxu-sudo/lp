# api/state_api.py

"""只读 LP State API，Python 3.9+，仅使用标准库。

启动：
    python3 api/state_api.py

环境变量：
    LP_STATE_API_BIND   默认 127.0.0.1
    LP_STATE_API_PORT   默认 8787
    LP_STATE_API_TOKEN  设置后所有 GET 请求均需 Bearer token

没有 token 时，仅信任实际连接来源 127.0.0.1，不信任转发头。
"""

import datetime
import hmac
import json
import math
import os
import pathlib
import socket
import sqlite3
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


if __package__ in (None, ""):
    sys.path.insert(
        0, str(pathlib.Path(__file__).resolve().parents[1])
    )

from analyze import realized


DEFAULT_DB = "/var/lib/lp-ledger/ledger.db"
DEFAULT_CANDIDATES = "/var/log/lp-scan/latest.json"
DEFAULT_BIND = "127.0.0.1"
DEFAULT_PORT = 8787
MAX_CANDIDATES_BYTES = 8 * 1024 * 1024


class APIError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


def encode_json(payload):
    return json.dumps(
        payload,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")


def authorized(client_ip, authorization=None, token=None):
    """只检查真实客户端 IP 和 Authorization，不读取代理转发头。"""
    if not token:
        return client_ip == "127.0.0.1"

    if not isinstance(token, str) or not isinstance(authorization, str):
        return False

    scheme, separator, credential = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer" or not credential:
        return False

    return hmac.compare_digest(
        credential.encode("utf-8"),
        token.encode("utf-8"),
    )


def _connect(db_path):
    uri = pathlib.Path(db_path).expanduser().resolve().as_uri()
    connection = sqlite3.connect(
        uri + "?mode=ro",
        uri=True,
        timeout=5,
    )
    connection.row_factory = sqlite3.Row
    return connection


def _columns(connection, table, required):
    # table 只允许代码内部指定，禁止把请求参数拼入 SQL 标识符。
    if table not in ("positions", "snapshots", "actions"):
        raise APIError(500, "不支持的数据表")

    columns = {
        row[1]
        for row in connection.execute(
            "PRAGMA table_info({})".format(table)
        ).fetchall()
    }

    if not columns:
        raise APIError(500, "缺少数据表：" + table)

    missing = sorted(set(required) - columns)
    if missing:
        raise APIError(
            500,
            "{} 表缺少必要列：{}".format(table, ", ".join(missing)),
        )

    return columns


def _number(value, name, integer=False):
    if value is None:
        return None

    try:
        if isinstance(value, bool):
            raise ValueError
        result = float(value)
        if not math.isfinite(result):
            raise ValueError
        if integer:
            if not result.is_integer():
                raise ValueError
            return int(result)
        return result
    except (TypeError, ValueError, OverflowError) as exc:
        raise APIError(500, "数据字段无效：" + name) from exc


def _window(value, unit):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
    ):
        raise ValueError(unit + " 必须是有限非负数")

    try:
        numeric = float(value)
        if not math.isfinite(numeric) or numeric < 0:
            raise ValueError(unit + " 必须是有限非负数")
        now = _utc_now()
        cutoff = now - datetime.timedelta(**{unit: numeric})
    except (OverflowError, TypeError) as exc:
        raise ValueError(unit + " 超出支持范围") from exc

    return cutoff.isoformat(), now.isoformat()


def positions(db_path):
    """返回未平仓仓位及各自最新 snapshot；缺少可选字段时返回 None。"""
    connection = _connect(db_path)
    try:
        # 让表结构检查和查询共享一致的只读快照。
        connection.execute("BEGIN")

        position_columns = _columns(
            connection, "positions", {"id", "pair", "status"}
        )
        snapshot_columns = _columns(
            connection, "snapshots", {"position_id", "at"}
        )

        def snapshot_field(name):
            if name in snapshot_columns:
                return 's."{}" AS "{}"'.format(name, name)
            return 'NULL AS "{}"'.format(name)

        def position_field(name):
            if name in position_columns:
                return 'p."{}" AS "{}"'.format(name, name)
            return 'NULL AS "{}"'.format(name)

        fields = [
            "p.id AS id",
            "p.pair AS pair",
            "p.status AS status",
            snapshot_field("value_usd"),
            snapshot_field("net_pnl_pct"),
            snapshot_field("tick"),
            position_field("tick_lower"),
            position_field("tick_upper"),
            snapshot_field("tvl_usd"),
            snapshot_field("our_share_pct"),
            "s.at AS at",
        ]

        # 相同时间的快照任选其中一条；不依赖隐含 rowid，
        # 因而也兼容 WITHOUT ROWID 表。
        query = """
            WITH ranked_snapshots AS (
                SELECT
                    snapshots.*,
                    ROW_NUMBER() OVER (
                        PARTITION BY position_id
                        ORDER BY julianday(at) DESC, at DESC
                    ) AS _lp_state_rank
                FROM snapshots
            )
            SELECT {fields}
            FROM positions AS p
            LEFT JOIN ranked_snapshots AS s
              ON s.position_id = p.id
             AND s._lp_state_rank = 1
            WHERE p.status != 'closed'
            ORDER BY p.id ASC
        """.format(fields=", ".join(fields))

        result = []
        for record in connection.execute(query).fetchall():
            item = dict(record)

            for name in (
                "value_usd",
                "net_pnl_pct",
                "tvl_usd",
                "our_share_pct",
            ):
                item[name] = _number(item[name], name)

            for name in ("tick", "tick_lower", "tick_upper"):
                item[name] = _number(item[name], name, integer=True)

            result.append(item)

        return result
    finally:
        connection.close()


def alerts(db_path, hours=24):
    """返回窗口内的 P0/P1 告警，不包含未来时间的记录。"""
    cutoff, now = _window(hours, "hours")
    connection = _connect(db_path)
    try:
        connection.execute("BEGIN")
        _columns(
            connection,
            "actions",
            {"at", "position_id", "level", "reason", "type"},
        )

        records = connection.execute(
            """
            SELECT at, position_id, level, reason, type
            FROM actions
            WHERE level IN ('P0', 'P1')
              AND julianday(at) >= julianday(?)
              AND julianday(at) <= julianday(?)
            ORDER BY
                julianday(at) DESC,
                at DESC,
                position_id ASC,
                level ASC
            """,
            (cutoff, now),
        ).fetchall()

        return [dict(record) for record in records]
    finally:
        connection.close()


def _reject_json_constant(value):
    raise ValueError("不允许非有限 JSON 数值")


def candidates(path):
    """读取最近一次扫描结果，不修改原文件。"""
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_CANDIDATES_BYTES + 1)
    except FileNotFoundError as exc:
        raise APIError(404, "候选池扫描文件不存在") from exc
    except OSError as exc:
        raise APIError(503, "候选池扫描文件不可读取") from exc

    if len(raw) > MAX_CANDIDATES_BYTES:
        raise APIError(500, "候选池扫描文件超过大小限制")

    try:
        payload = json.loads(
            raw.decode("utf-8"),
            parse_constant=_reject_json_constant,
        )
        if not isinstance(payload, dict):
            raise ValueError

        top = payload.get("top", [])
        if not isinstance(top, list):
            raise ValueError

        result = {
            "scanned_at": payload.get("scanned_at"),
            "qualified": payload.get("qualified", 0),
            "top": top,
        }
        encode_json(result)
        return result
    except (
        UnicodeError,
        ValueError,
        TypeError,
        OverflowError,
        RecursionError,
    ) as exc:
        raise APIError(500, "候选池扫描文件 JSON 格式无效") from exc


def _query_integer(query, name, default):
    if name not in query:
        return default

    values = query[name]
    if len(values) != 1:
        raise APIError(400, name + " 不能重复")

    text = values[0]
    if not text or not text.isascii() or not text.isdecimal():
        raise APIError(400, name + " 必须是非负整数")

    try:
        return int(text)
    except ValueError as exc:
        raise APIError(400, name + " 超出支持范围") from exc


def dispatch(
    method,
    target,
    client_ip,
    authorization=None,
    *,
    db_path=DEFAULT_DB,
    candidates_path=DEFAULT_CANDIDATES,
    token=None
):
    """无 HTTP 端口依赖的请求分发，返回 (status_code, payload)。"""
    if method != "GET":
        return 405, {"ok": False, "error": "仅支持 GET"}

    if not authorized(client_ip, authorization, token):
        status = 401 if token else 403
        message = "Bearer token 无效或缺失" if token else "仅允许本机访问"
        return status, {"ok": False, "error": message}

    try:
        try:
            parsed = urllib.parse.urlsplit(target)
            query = urllib.parse.parse_qs(
                parsed.query,
                keep_blank_values=True,
                max_num_fields=20,
            )
        except (TypeError, ValueError) as exc:
            raise APIError(400, "请求 URL 或参数无效") from exc

        path = parsed.path

        if path == "/health":
            payload = {
                "ok": True,
                "ts": _utc_now().isoformat(),
            }

        elif path == "/positions":
            payload = {
                "ok": True,
                "positions": positions(db_path),
            }

        elif path == "/realized":
            days = _query_integer(query, "days", 365)
            try:
                _window(days, "days")
            except ValueError as exc:
                raise APIError(400, str(exc)) from exc

            records = realized.rows(db_path, days=days)
            payload = {
                "ok": True,
                "rows": records,
                "summary": realized.summary(records),
            }

        elif path == "/alerts":
            hours = _query_integer(query, "hours", 24)
            try:
                _window(hours, "hours")
            except ValueError as exc:
                raise APIError(400, str(exc)) from exc

            payload = {
                "ok": True,
                "alerts": alerts(db_path, hours=hours),
            }

        elif path == "/candidates":
            payload = {"ok": True}
            payload.update(candidates(candidates_path))

        else:
            raise APIError(404, "端点不存在")

        # 先验证序列化，避免发送 200 后才发现数据无法编码。
        encode_json(payload)
        return 200, payload

    except APIError as exc:
        return exc.status, {"ok": False, "error": str(exc)}
    except sqlite3.OperationalError:
        return 503, {"ok": False, "error": "数据库暂不可读取"}
    except sqlite3.DatabaseError:
        return 500, {"ok": False, "error": "数据库查询失败"}
    except OSError:
        return 503, {"ok": False, "error": "状态数据暂不可读取"}
    except (ValueError, TypeError, OverflowError, RecursionError):
        return 500, {"ok": False, "error": "状态数据格式或表结构无效"}
    except Exception:
        return 500, {"ok": False, "error": "内部错误"}


def make_handler(
    *,
    db_path=DEFAULT_DB,
    candidates_path=DEFAULT_CANDIDATES,
    token=None
):
    class StateHandler(BaseHTTPRequestHandler):
        server_version = "LPStateAPI/1.0"
        sys_version = ""
        protocol_version = "HTTP/1.0"

        def _handle(self):
            credentials = self.headers.get_all("Authorization", [])
            # 拒绝重复 Authorization，避免不同组件解析结果不一致。
            authorization = (
                credentials[0] if len(credentials) == 1 else None
            )

            status, payload = dispatch(
                self.command,
                self.path,
                self.client_address[0],
                authorization,
                db_path=db_path,
                candidates_path=candidates_path,
                token=token,
            )
            self._send_json(status, payload)

        def _send_json(self, status, payload):
            body = encode_json(payload)
            self.send_response(status)
            self.send_header(
                "Content-Type", "application/json; charset=utf-8"
            )
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")

            if status == 405:
                self.send_header("Allow", "GET")
            if status == 401:
                self.send_header(
                    "WWW-Authenticate", 'Bearer realm="lp-state"'
                )

            self.end_headers()
            self.close_connection = True

            # HEAD 不支持，返回 405，但仍遵守 HEAD 不发送响应体的语义。
            if self.command != "HEAD":
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def do_GET(self):
            self._handle()

        def __getattr__(self, name):
            # 包括未知方法在内统一进入分发器，返回 405 而不是 501。
            if name.startswith("do_"):
                return self._handle
            raise AttributeError(name)

        def send_error(self, code, message=None, explain=None):
            # 请求解析错误也保持 JSON 格式，不返回默认 HTML 页面。
            status = code if 400 <= code <= 599 else 500
            self._send_json(
                status,
                {"ok": False, "error": "HTTP 请求无效"},
            )

        def log_message(self, format, *args):
            # 不记录请求头或原始 URL，避免凭据被意外写入日志。
            return

    return StateHandler


def server_settings():
    bind = os.environ.get("LP_STATE_API_BIND", DEFAULT_BIND).strip()
    port_text = os.environ.get("LP_STATE_API_PORT", str(DEFAULT_PORT))

    if not bind:
        raise ValueError("LP_STATE_API_BIND 不能为空")

    try:
        port = int(port_text)
    except (TypeError, ValueError) as exc:
        raise ValueError("LP_STATE_API_PORT 必须是整数") from exc

    if not 1 <= port <= 65535:
        raise ValueError("LP_STATE_API_PORT 必须在 1～65535 之间")

    return {
        "bind": bind,
        "port": port,
        "token": os.environ.get("LP_STATE_API_TOKEN") or None,
    }


def main():
    settings = server_settings()
    handler = make_handler(token=settings["token"])

    class StateServer(ThreadingHTTPServer):
        daemon_threads = True

        def get_request(self):
            connection, client = super().get_request()
            connection.settimeout(15)
            return connection, client

    if ":" in settings["bind"]:
        StateServer.address_family = socket.AF_INET6

    with StateServer(
        (settings["bind"], settings["port"]),
        handler,
    ) as server:
        try:
            server.serve_forever(poll_interval=0.5)
        except KeyboardInterrupt:
            pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

