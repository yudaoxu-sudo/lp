#!/usr/bin/env python3
"""staging -> watchlist config 的人工审批流。

- 默认只读；--list 查看
- --approve 需要 --confirm <8位>，确认串 = sha256(chain:pool)[:8]
- 写入 config 前校验 staging 未过期、同链同 pool 不重复
- 不做交易、不签名
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_STAGING = "/var/lib/lp-watch/staging.json"
DEFAULT_CONFIG = os.path.join(ROOT, "watchlist", "config.json")


def confirm_code(chain, pool):
    return hashlib.sha256(f"{str(chain).lower()}:{pool}".encode("utf-8")).hexdigest()[:8]


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (ValueError, OSError) as exc:
        raise ValueError(f"读取失败 {path}: {exc}") from exc


def _atomic(path, data):
    path = os.path.abspath(os.path.expanduser(path))
    os.makedirs(os.path.dirname(path), mode=0o750, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".approve.", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _find(staging, pool):
    for i, item in enumerate(staging.get("items", [])):
        if str(item.get("pool")) == str(pool):
            return i, item
    return None, None


def _expired(item, now):
    raw = item.get("expires_at")
    if not raw:
        return False
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")) <= now
    except ValueError:
        return True


def list_items(staging, now=None):
    now = now or datetime.now(timezone.utc)
    out = []
    for item in staging.get("items", []):
        out.append({
            "chain": item.get("chain"), "symbol": item.get("symbol"), "pool": item.get("pool"),
            "strategy": item.get("strategy"), "expires_at": item.get("expires_at"),
            "expired": _expired(item, now),
            "confirm": confirm_code(item.get("chain"), item.get("pool")),
        })
    return out


def approve(staging, config, pool, confirm, now=None, remove=True):
    now = now or datetime.now(timezone.utc)
    i, item = _find(staging, pool)
    if item is None:
        raise ValueError("staging 里没有这个 pool")
    expected = confirm_code(item.get("chain"), item.get("pool"))
    if str(confirm or "") != expected:
        raise ValueError(f"confirm 不匹配，应为 {expected}")
    if _expired(item, now):
        raise ValueError("staging 已过期，重新扫描/准入")
    for entry in config:
        if str(entry.get("chain")).lower() == str(item.get("chain")).lower() and str(entry.get("pool")) == str(item.get("pool")):
            raise ValueError("watchlist 已存在同链同 pool")
    entry = {
        "chain": str(item.get("chain")).lower(),
        "pair": item.get("pair") or item.get("symbol"),
        "pool": item.get("pool"),
        "fee": item.get("fee"),
        "mint": item.get("mint"),
        "category": item.get("category"),
        "strategy": item.get("strategy"),
        "regime": item.get("regime"),
        "coverage_15m": item.get("coverage_15m"),
        "expires_at": item.get("expires_at"),
        "approved_at": now.isoformat(),
        "approved_by": "manual",
    }
    new_config = list(config) + [entry]
    new_staging = dict(staging)
    if remove:
        new_staging["items"] = [x for x in staging.get("items", []) if str(x.get("pool")) != str(pool)]
    return new_config, new_staging, entry


def reject(staging, pool, confirm, remove=True):
    i, item = _find(staging, pool)
    if item is None:
        raise ValueError("staging 里没有这个 pool")
    expected = confirm_code(item.get("chain"), item.get("pool"))
    if str(confirm or "") != expected:
        raise ValueError(f"confirm 不匹配，应为 {expected}")
    new_staging = dict(staging)
    if remove:
        new_staging["items"] = [x for x in staging.get("items", []) if str(x.get("pool")) != str(pool)]
    return new_staging, item


def main(argv=None):
    ap = argparse.ArgumentParser(description="staging -> watchlist 人工审批")
    ap.add_argument("--staging", default=DEFAULT_STAGING)
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--approve", metavar="POOL")
    ap.add_argument("--reject", metavar="POOL")
    ap.add_argument("--confirm")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    try:
        staging = _load(args.staging, {"items": []})
        config = _load(args.config, [])
        if not isinstance(staging, dict) or not isinstance(config, list):
            raise ValueError("staging/配置格式不对")
        if args.list or (not args.approve and not args.reject):
            print(json.dumps(list_items(staging), ensure_ascii=False, indent=None if args.json else 2))
            return 0
        if args.approve:
            new_config, new_staging, entry = approve(staging, config, args.approve, args.confirm)
            if args.dry_run:
                print(json.dumps({"ok": True, "dry_run": True, "entry": entry}, ensure_ascii=False))
            else:
                _atomic(args.config, new_config)
                _atomic(args.staging, new_staging)
                print(json.dumps({"ok": True, "approved": entry}, ensure_ascii=False))
            return 0
        if args.reject:
            new_staging, item = reject(staging, args.reject, args.confirm)
            if args.dry_run:
                print(json.dumps({"ok": True, "dry_run": True, "rejected": item}, ensure_ascii=False))
            else:
                _atomic(args.staging, new_staging)
                print(json.dumps({"ok": True, "rejected": item}, ensure_ascii=False))
            return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
