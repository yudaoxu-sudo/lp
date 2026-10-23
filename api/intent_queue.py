"""Intent Queue: agent 提交提案，人工批准/拒绝；不执行交易。"""
import datetime
import hashlib
import json
import sqlite3

ALLOWED_KINDS = {"add", "exit", "deleverage", "claim"}
MAX_PARAMS_BYTES = 32 * 1024
MAX_REASON = 500


class IntentError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(dt):
    return dt.isoformat()


def _connect(path):
    c = sqlite3.connect(path, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS intents(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at TEXT NOT NULL,
        kind TEXT NOT NULL,
        params TEXT NOT NULL,
        reason TEXT,
        status TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        confirm_hash TEXT NOT NULL,
        decided_at TEXT,
        executed_at TEXT,
        tx_hash TEXT,
        result TEXT
    )""")
    c.commit()
    return c


def _row(r):
    d = dict(r)
    try:
        d["params"] = json.loads(d["params"])
    except Exception:
        pass
    return d


def create_intent(db_path, kind, params, reason="", ttl_seconds=3600):
    if kind not in ALLOWED_KINDS:
        raise IntentError(400, "kind 不支持")
    if not isinstance(params, dict):
        raise IntentError(400, "params 必须是对象")
    raw = json.dumps(params, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if len(raw.encode("utf-8")) > MAX_PARAMS_BYTES:
        raise IntentError(400, "params 过大")
    if not isinstance(reason, str) or len(reason) > MAX_REASON:
        raise IntentError(400, "reason 过长")
    now = _now()
    expires = now + datetime.timedelta(seconds=int(ttl_seconds))
    h = hashlib.sha256((kind + raw + _iso(now)).encode()).hexdigest()[:8]
    c = _connect(db_path)
    try:
        cur = c.execute(
            "INSERT INTO intents(at,kind,params,reason,status,expires_at,confirm_hash) "
            "VALUES(?,?,?,?,?,?,?)",
            (_iso(now), kind, raw, reason, "pending", _iso(expires), h),
        )
        c.commit()
        return _row(c.execute("SELECT * FROM intents WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        c.close()


def list_intents(db_path, status=None):
    c = _connect(db_path)
    try:
        if status:
            rows = c.execute("SELECT * FROM intents WHERE status=? ORDER BY id DESC", (status,)).fetchall()
        else:
            rows = c.execute("SELECT * FROM intents ORDER BY id DESC").fetchall()
        return [_row(r) for r in rows]
    finally:
        c.close()


def get_intent(db_path, intent_id):
    c = _connect(db_path)
    try:
        r = c.execute("SELECT * FROM intents WHERE id=?", (intent_id,)).fetchone()
        return _row(r) if r else None
    finally:
        c.close()


def decide_intent(db_path, intent_id, action):
    if action not in ("approve", "reject"):
        raise IntentError(400, "action 必须是 approve/reject")
    c = _connect(db_path)
    try:
        r = c.execute("SELECT * FROM intents WHERE id=?", (intent_id,)).fetchone()
        if not r:
            raise IntentError(404, "intent 不存在")
        if r["status"] != "pending":
            raise IntentError(409, "intent 不是 pending")
        if _now() > datetime.datetime.fromisoformat(r["expires_at"]):
            c.execute("UPDATE intents SET status='expired' WHERE id=?", (intent_id,))
            c.commit()
            raise IntentError(409, "intent 已过期")
        status = "approved" if action == "approve" else "rejected"
        c.execute("UPDATE intents SET status=?, decided_at=? WHERE id=?",
                  (status, _iso(_now()), intent_id))
        c.commit()
        return _row(c.execute("SELECT * FROM intents WHERE id=?", (intent_id,)).fetchone())
    finally:
        c.close()
