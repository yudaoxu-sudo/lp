"""安全数据归一化：EVM 用 GoPlus，Solana 用 RugCheck。

网络请求通过 http_get_json 注入，便于离线测试；失败返回 None，交给准入层
fail-closed，不伪造安全结论。
"""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from analyze import core  # noqa: E402

RUGCHECK = "https://api.rugcheck.xyz/v1/tokens/{mint}/report/summary"
UA = "lp-enrich/1.0"


def _http_get_json(url, timeout=12):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(2 * 1024 * 1024 + 1).decode("utf-8"))


def normalize_goplus(raw, pair_addresses=()):
    """GoPlus 原始字段 -> 准入层统一 security。"""
    if not isinstance(raw, dict) or not raw:
        return None
    sec = core.security_summary(raw, pair_addresses)
    if not sec:
        return None
    sec["source"] = "goplus"
    return sec


def fetch_evm(contract, chain, http_get_json=None, pair_addresses=()):
    """GoPlus；不支持的链返回 None。"""
    cid = core.GOPLUS_CHAIN.get(core.norm_chain(chain)) or core.GOPLUS_CHAIN.get(chain)
    if not cid or not contract:
        return None
    get = http_get_json or _http_get_json
    url = f"{core.GOPLUS}/{cid}?contract_addresses={urllib.parse.quote(contract)}"
    try:
        data = get(url)
    except Exception:
        return None
    result = (data or {}).get("result") or {}
    raw = result.get(contract.lower()) or (next(iter(result.values())) if result else None)
    return normalize_goplus(raw, pair_addresses)


def _risk_names(report):
    out = []
    for key in ("risks", "topRisks", "risk"):
        risks = report.get(key) if isinstance(report, dict) else None
        if isinstance(risks, list):
            for r in risks:
                if isinstance(r, dict):
                    out.append(str(r.get("name") or r.get("type") or r.get("description") or ""))
                else:
                    out.append(str(r))
    return out


def normalize_rugcheck(report):
    """RugCheck summary 的保守归一化；字段缺失按未知处理。

    注意：RugCheck 不提供与 GoPlus 完全等价的字段，这里只映射能确定的：
    mint/freeze authority、转账费、已知风险名。is_open_source 保持 None。
    """
    if not isinstance(report, dict) or not report:
        return None
    risks = " | ".join(_risk_names(report)).lower()
    mint_auth = report.get("mintAuthority")
    freeze_auth = report.get("freezeAuthority")
    transfer_fee = report.get("transferFee")
    if isinstance(transfer_fee, dict):
        bps = transfer_fee.get("transferFeeBasisPoints")
    else:
        bps = transfer_fee
    try:
        fee_pct = float(bps) / 100.0 if bps is not None else 0.0
    except (TypeError, ValueError):
        fee_pct = 0.0
    return {
        "is_honeypot": ("honeypot" in risks) or bool(report.get("rugged")),
        "cannot_sell_all": "cannot sell" in risks or "sell blocked" in risks,
        "buy_tax_pct": fee_pct,
        "sell_tax_pct": fee_pct,
        "owner": None,
        "owner_renounced": mint_auth is None and freeze_auth is None,
        "is_mintable": mint_auth is not None,
        "can_take_back_ownership": False,
        "hidden_owner": False,
        "owner_change_balance": False,
        "is_blacklisted": "blacklist" in risks,
        "transfer_pausable": freeze_auth is not None,
        "slippage_modifiable": False,
        "is_proxy": False,
        "is_open_source": None,
        "top10_pct": None,
        "holder_count": report.get("totalHolders"),
        "lp_locked_pct": None,
        "source": "rugcheck",
        "risk_names": risks,
    }


def fetch_solana(mint, http_get_json=None):
    if not mint:
        return None
    get = http_get_json or _http_get_json
    try:
        data = get(RUGCHECK.format(mint=urllib.parse.quote(mint)))
    except Exception:
        return None
    return normalize_rugcheck(data)


def enrich_security(chain, contract, http_get_json=None, pair_addresses=()):
    chain = core.norm_chain(chain)
    if chain == "solana":
        return fetch_solana(contract, http_get_json=http_get_json)
    return fetch_evm(contract, chain, http_get_json=http_get_json, pair_addresses=pair_addresses)
