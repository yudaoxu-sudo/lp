#!/usr/bin/env python3
# exec/intent_executor.py

"""执行已批准且未过期的 add / exit intent。

默认 dry-run；只有 --once 才调用 lp CLI。
不读取私钥，不修改 positions，不自动重试。
未知执行结果也不会自动重新提交。
"""

import argparse
import datetime
import json
import os
import pathlib
import re
import sqlite3
import stat
import subprocess
import sys


DEFAULT_DB = "/var/lib/lp-ledger/ledger.db"
DEFAULT_LP = "/usr/local/bin/lp"
MAX_INTENTS = 10
COMMAND_TIMEOUT_SECONDS = 300
MAX_PARAMS_CHARS = 65536
RESULT_LIMIT = 2000

PREVIEW_ROOTS = ("/var/lib/lp-bot", "/tmp")

ADD_KEYS = frozenset({"preview_path", "signer", "plan_hash"})
EXIT_KEYS = frozenset({"nft", "liquidity", "token_in", "token_out", "path", "tranches", "mins"})

REQUIRED_COLUMNS = frozenset({
    "id", "at", "kind", "params", "reason", "status",
    "expires_at", "confirm_hash", "decided_at", "executed_at",
    "tx_hash", "result",
})

ADDRESS_RE = re.compile(r"0x[0-9a-fA-F]{40}\Z", re.ASCII)
PLAN_HASH_RE = re.compile(r"[0-9a-fA-F]{8}\Z", re.ASCII)
DIGITS_RE = re.compile(r"[0-9]+\Z", re.ASCII)
TX_HASH_RE = re.compile(r"(?<![0-9a-fA-F])0x[0-9a-f]{64}(?![0-9a-fA-F])", re.ASCII)


class IntentError(ValueError):
    pass


class PersistenceError(RuntimeError):
    pass


class JSONArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise IntentError(message)


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


def timestamp():
    return utc_now().isoformat(timespec="microseconds")


def _as_text(value):
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _reject_constant(value):
    raise IntentError("params 不允许 NaN 或 Infinity")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise IntentError("params 包含重复字段：" + key)
        result[key] = value
    return result


def parse_params(raw):
    if not isinstance(raw, str):
        raise IntentError("params 必须是 JSON 字符串")
    if len(raw) > MAX_PARAMS_CHARS:
        raise IntentError("params 超过大小限制")
    try:
        params = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except IntentError:
        raise
    except (ValueError, TypeError, RecursionError) as exc:
        raise IntentError("params 不是有效 JSON") from exc
    if not isinstance(params, dict):
        raise IntentError("params 顶层必须是对象")
    return params


def _check_keys(params, allowed):
    if not isinstance(params, dict):
        raise IntentError("params 必须是对象")
    missing = allowed - params.keys()
    unknown = params.keys() - allowed
    if missing:
        raise IntentError("params 缺少字段：" + ", ".join(sorted(missing)))
    if unknown:
        raise IntentError("params 包含非白名单字段：" + ", ".join(sorted(str(key) for key in unknown)))


def _inside(path, root):
    try:
        return path != root and os.path.commonpath((path, root)) == root
    except ValueError:
        return False


def validate_preview_path(value):
    if not isinstance(value, str) or not value or "\x00" in value or not os.path.isabs(value):
        raise IntentError("preview_path 必须是绝对路径")
    lexical_path = os.path.abspath(value)
    if pathlib.Path(lexical_path).suffix != ".json":
        raise IntentError("preview_path 必须以 .json 结尾")
    matching_roots = [root for root in PREVIEW_ROOTS if _inside(lexical_path, os.path.abspath(root))]
    if not matching_roots:
        raise IntentError("preview_path 只允许位于 /var/lib/lp-bot/ 或 /tmp/")
    real_path = os.path.realpath(lexical_path)
    if not any(_inside(real_path, os.path.realpath(root)) for root in matching_roots):
        raise IntentError("preview_path 的 realpath 逃逸允许目录")
    if pathlib.Path(real_path).suffix != ".json":
        raise IntentError("preview_path 的真实文件必须以 .json 结尾")
    try:
        metadata = os.stat(real_path)
    except OSError as exc:
        raise IntentError("preview_path 不存在或无法访问") from exc
    if not stat.S_ISREG(metadata.st_mode):
        raise IntentError("preview_path 必须是普通文件")
    return real_path


def _numeric_string(value, name, bits, allow_zero=False):
    if not isinstance(value, str) or not DIGITS_RE.fullmatch(value):
        raise IntentError(name + " 必须是 ASCII 数字字符串")
    max_digits = len(str((1 << bits) - 1))
    if len(value) > max_digits:
        raise IntentError(name + " 超出整数范围")
    number = int(value, 10)
    if number >= 1 << bits:
        raise IntentError(name + " 超出整数范围")
    if number == 0 and not allow_zero:
        raise IntentError(name + " 必须大于零")
    return value


def _triplet(value, name, bits, allow_zero=False):
    if not isinstance(value, str):
        raise IntentError(name + " 必须是三个逗号分隔的数字")
    parts = value.split(",")
    if len(parts) != 3:
        raise IntentError(name + " 必须是三个逗号分隔的数字")
    return [_numeric_string(part, name + "[{}]".format(index), bits, allow_zero=allow_zero)
            for index, part in enumerate(parts)]


def _address(value, name):
    if not isinstance(value, str) or not ADDRESS_RE.fullmatch(value):
        raise IntentError(name + " 必须是有效的 0x 地址")
    if int(value[2:], 16) == 0:
        raise IntentError(name + " 不能是零地址")
    return value


def _lp_path(value):
    if not isinstance(value, str) or not value or "\x00" in value:
        raise IntentError("lp CLI 路径无效")
    return os.path.abspath(os.path.expanduser(value))


def build_command(kind, params, lp_path=DEFAULT_LP):
    executable = _lp_path(lp_path)
    if kind == "add":
        _check_keys(params, ADD_KEYS)
        preview_path = validate_preview_path(params["preview_path"])
        signer = params["signer"]
        plan_hash = params["plan_hash"]
        if not isinstance(signer, str) or signer not in ("okx", "binance"):
            raise IntentError("signer 只能是 okx 或 binance")
        if not isinstance(plan_hash, str) or not PLAN_HASH_RE.fullmatch(plan_hash):
            raise IntentError("plan_hash 必须是 8 位十六进制字符串")
        return [executable, "add", "--preview", preview_path,
                "--signer", signer, "--confirm", plan_hash]
    if kind == "exit":
        _check_keys(params, EXIT_KEYS)
        nft = _numeric_string(params["nft"], "nft", bits=256, allow_zero=True)
        liquidity = _numeric_string(params["liquidity"], "liquidity", bits=128)
        token_in = _address(params["token_in"], "token_in")
        token_out = _address(params["token_out"], "token_out")
        if token_in.lower() == token_out.lower():
            raise IntentError("token_in 与 token_out 不能相同")
        path = params["path"]
        if not isinstance(path, str):
            raise IntentError("path 必须是逗号分隔的地址字符串")
        route = path.split(",")
        if len(route) < 2:
            raise IntentError("path 至少包含两个地址")
        for index, route_address in enumerate(route):
            _address(route_address, "path[{}]".format(index))
        if route[0].lower() != token_in.lower():
            raise IntentError("path 起点必须等于 token_in")
        if route[-1].lower() != token_out.lower():
            raise IntentError("path 终点必须等于 token_out")
        tranches = _triplet(params["tranches"], "tranches", bits=16)
        if sum(int(x) for x in tranches) != 10000:
            raise IntentError("tranches 三批之和必须等于 10000")
        mins = _triplet(params["mins"], "mins", bits=256)
        return [executable, "exit", "--nft", nft, "--liquidity", liquidity,
                "--token-in", token_in, "--token-out", token_out,
                "--path", path, "--tranches", ",".join(tranches),
                "--mins", ",".join(mins), "--confirm", nft]
    raise IntentError("kind 只允许 add 或 exit")
def execute_intents(
    db_path=DEFAULT_DB,
    lp_path=DEFAULT_LP,
    dry_run=True,
):
    summary = {
        "ok": True,
        "executed": [],
        "failed": [],
        "skipped": [],
    }
    connection = None
    current_id = None
    current_kind = None
    subprocess_started = False

    try:
        executable = _lp_path(lp_path)
        connection = _connect(db_path, dry_run)
        _check_schema(connection)

        for intent in _pending(connection):
            current_id = intent["id"]
            current_kind = intent["kind"]
            subprocess_started = False

            if not _unexpired(intent["expires_at"]):
                summary["skipped"].append({
                    "id": current_id,
                    "kind": current_kind,
                    "reason": "已过期或 expires_at 格式无效",
                })
                continue

            if not dry_run and not _claim(connection, intent):
                summary["skipped"].append({
                    "id": current_id,
                    "kind": current_kind,
                    "reason": "未取得执行权、已过期或 intent 已变化",
                })
                continue

            try:
                if current_kind not in ("add", "exit"):
                    raise IntentError("kind 只允许 add 或 exit")

                params = parse_params(intent["params"])
                command = build_command(current_kind, params, executable)

                if not _unexpired(intent["expires_at"]):
                    raise IntentError("intent 已过期，拒绝执行")

                if dry_run:
                    summary["skipped"].append({
                        "id": current_id,
                        "kind": current_kind,
                        "reason": "dry-run",
                        "command": command,
                    })
                    continue

                if current_kind == "add":
                    rechecked = build_command(current_kind, params, executable)
                    if rechecked != command:
                        raise IntentError("preview_path 的真实路径在执行前发生变化")

                if not _unexpired(intent["expires_at"]):
                    raise IntentError("intent 已过期，拒绝执行")

            except IntentError as exc:
                if not dry_run:
                    _finish(connection, current_id, success=False, stderr=str(exc))
                summary["failed"].append({
                    "id": current_id,
                    "kind": current_kind,
                    "error": str(exc),
                })
                continue

            subprocess_started = True
            outcome = _run_command(command)
            transaction_hash = _finish(
                connection, current_id,
                success=outcome["success"],
                stdout=outcome["stdout"],
                stderr=outcome["stderr"],
            )

            if outcome["success"]:
                summary["executed"].append({
                    "id": current_id,
                    "kind": current_kind,
                    "tx_hash": transaction_hash,
                })
            else:
                summary["failed"].append({
                    "id": current_id,
                    "kind": current_kind,
                    "error": outcome["error"],
                    "returncode": outcome["returncode"],
                })

            if outcome["interrupted"]:
                break

    except Exception as exc:
        if isinstance(exc, IntentError):
            message = str(exc)
        elif isinstance(exc, PersistenceError):
            message = str(exc)
        elif subprocess_started:
            message = "CLI 已启动，但结果处理或数据库写入失败；必须人工核对，禁止自动重新提交"
        elif isinstance(exc, sqlite3.Error):
            message = "数据库读取、执行权申请或结果写入失败"
        else:
            message = "执行器发生异常，已停止处理后续 intent"

        summary["failed"].append({
            "id": current_id,
            "kind": current_kind,
            "error": message,
        })

    finally:
        if connection is not None:
            connection.close()

    summary["ok"] = not summary["failed"]
    return summary


def extract_tx_hash(stdout):
    matches = TX_HASH_RE.findall(_as_text(stdout))
    return matches[-1] if matches else None


def _unexpired(value):
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.timezone.utc)
        return parsed > utc_now()
    except (TypeError, ValueError, OverflowError):
        return False


def _connect(db_path, dry_run):
    uri = pathlib.Path(db_path).expanduser().resolve().as_uri()
    mode = "ro" if dry_run else "rw"
    connection = sqlite3.connect(
        uri + "?mode=" + mode,
        uri=True,
        timeout=10,
        isolation_level=None,
    )
    connection.row_factory = sqlite3.Row
    return connection


def _check_schema(connection):
    columns = {record[1] for record in connection.execute("PRAGMA table_info(intents)").fetchall()}
    if not columns:
        raise IntentError("缺少 intents 表")
    missing = sorted(REQUIRED_COLUMNS - columns)
    if missing:
        raise IntentError("intents 表缺少必要列：" + ", ".join(missing))


def _pending(connection):
    records = connection.execute(
        """
        SELECT id, kind, params, expires_at, confirm_hash
        FROM intents
        WHERE status = 'approved'
          AND executed_at IS NULL
          AND expires_at IS NOT NULL
          AND julianday(expires_at) > julianday(?)
        ORDER BY id ASC
        LIMIT ?
        """,
        (timestamp(), MAX_INTENTS),
    ).fetchall()
    return [dict(record) for record in records]


def _claim(connection, intent):
    cursor = connection.execute(
        """
        UPDATE intents
        SET status = 'executing'
        WHERE id = ?
          AND status = 'approved'
          AND executed_at IS NULL
          AND julianday(expires_at) > julianday(?)
          AND kind IS ?
          AND params IS ?
          AND expires_at IS ?
          AND confirm_hash IS ?
        """,
        (
            intent["id"], timestamp(), intent["kind"], intent["params"],
            intent["expires_at"], intent["confirm_hash"],
        ),
    )
    return cursor.rowcount == 1


def _finish(connection, intent_id, *, success, stdout="", stderr=""):
    stdout = _as_text(stdout)
    stderr = _as_text(stderr)
    if success:
        status = "executed"
        executed_at = timestamp()
        transaction_hash = extract_tx_hash(stdout)
        result = stdout[-RESULT_LIMIT:]
    else:
        status = "failed"
        executed_at = None
        transaction_hash = None
        result = (stderr + stdout)[-RESULT_LIMIT:]

    cursor = connection.execute(
        """
        UPDATE intents
        SET status = ?, executed_at = ?, tx_hash = ?, result = ?
        WHERE id = ? AND status = 'executing' AND executed_at IS NULL
        """,
        (status, executed_at, transaction_hash, result, intent_id),
    )
    if cursor.rowcount != 1:
        raise PersistenceError(
            "执行结果未能写入，intent 状态可能已被其他进程修改；禁止自动重新提交"
        )
    return transaction_hash


def _run_command(command):
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=COMMAND_TIMEOUT_SECONDS,
            check=False,
            shell=False,
        )
        return {
            "success": completed.returncode == 0,
            "stdout": _as_text(completed.stdout),
            "stderr": _as_text(completed.stderr),
            "error": None if completed.returncode == 0 else "lp CLI 返回非零退出码",
            "returncode": completed.returncode,
            "interrupted": False,
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "success": False,
            "stdout": _as_text(exc.stdout),
            "stderr": "lp CLI 执行超时；可能已经广播，禁止自动重试。\n" + _as_text(exc.stderr),
            "error": "执行超时，链上状态未知；禁止自动重试",
            "returncode": None,
            "interrupted": False,
        }
    except OSError as exc:
        return {
            "success": False, "stdout": "", "stderr": "lp CLI 启动失败：" + str(exc),
            "error": "lp CLI 启动失败", "returncode": None, "interrupted": False,
        }
    except KeyboardInterrupt:
        return {
            "success": False, "stdout": "",
            "stderr": "执行被中断；可能已经广播，必须人工核对，禁止自动重试。",
            "error": "执行被中断，链上状态未知；禁止自动重试",
            "returncode": None, "interrupted": True,
        }


def main(argv=None):
    parser = JSONArgumentParser(description="只执行已批准、未执行且未过期的 LP intent")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只输出命令，不修改数据库；默认模式")
    mode.add_argument("--once", action="store_true", help="执行一次，最多处理 10 条 intent")
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--lp", default=DEFAULT_LP)

    try:
        args = parser.parse_args(argv)
        summary = execute_intents(db_path=args.db, lp_path=args.lp, dry_run=not args.once)
    except IntentError as exc:
        summary = {"ok": False, "executed": [], "failed": [{"id": None, "error": str(exc)}], "skipped": []}
    except KeyboardInterrupt:
        summary = {"ok": False, "executed": [], "failed": [{"id": None, "error": "执行器被中断；请检查 executing/failed intent，不要未经核对重新批准"}], "skipped": []}

    print(json.dumps(summary, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
