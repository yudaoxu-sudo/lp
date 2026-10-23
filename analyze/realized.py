"""已平仓 PnL 报表（只读 SQLite）。"""
import datetime
import sqlite3


REQUIRED_COLUMNS = {
    "id", "pair", "entry_value_usd", "status", "closed_at",
    "realized_usd", "realized_at",
}


class SchemaError(ValueError):
    pass


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


def _parse(value):
    if not value:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


def _optional_float(value, name):
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 不是数字: {value!r}") from exc


def _check_schema(conn):
    have = {r[1] for r in conn.execute("PRAGMA table_info(positions)")}
    missing = REQUIRED_COLUMNS - have
    if missing:
        raise SchemaError("positions 缺少列: " + ",".join(sorted(missing)))


def rows(db_path, days=365):
    """返回 days 天内已平仓仓位；closed_at 为空时保留并标记 missing。"""
    if isinstance(days, bool) or not isinstance(days, (int, float)) or days < 0:
        raise ValueError("days 必须是非负数字")
    cutoff = _utc_now() - datetime.timedelta(days=float(days))
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        _check_schema(conn)
        result = []
        for r in conn.execute(
            "SELECT id,pair,entry_value_usd,realized_usd,closed_at,realized_at "
            "FROM positions WHERE status='closed'"
        ):
            closed = _parse(r["closed_at"])
            if closed is not None and closed < cutoff:
                continue
            entry = _optional_float(r["entry_value_usd"], "entry_value_usd")
            realized = _optional_float(r["realized_usd"], "realized_usd")
            pnl = realized - entry if (entry is not None and realized is not None) else None
            pct = (realized / entry - 1.0) * 100.0 if (entry and entry > 0 and realized is not None) else None
            result.append({
                "id": r["id"], "pair": r["pair"],
                "entry_usd": entry, "realized_usd": realized,
                "pnl_usd": pnl, "pnl_pct": pct,
                "closed_at": r["closed_at"], "realized_at": r["realized_at"],
                "missing": closed is None or entry is None or realized is None,
            })
        return result
    finally:
        conn.close()


def summary(records):
    records = list(records)
    def total(key):
        vals = [r[key] for r in records if r.get(key) is not None]
        return round(sum(vals), 4) if vals else None
    entry = total("entry_usd")
    realized = total("realized_usd")
    pnl = total("pnl_usd")
    return {
        "count": len(records),
        "total_entry_usd": entry,
        "total_realized_usd": realized,
        "total_pnl_usd": pnl,
        "missing": sum(1 for r in records if r.get("missing")),
    }
