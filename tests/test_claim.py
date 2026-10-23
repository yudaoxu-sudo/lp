"""claim 模块离线测试。"""
import importlib.util
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("claim", os.path.join(ROOT, "exec", "claim.py"))
claim = importlib.util.module_from_spec(spec)
spec.loader.exec_module(claim)

WALLET = "0x" + "11" * 20
NPM = claim.PANCAKE_NPM
NFT = 7702839


def word(value):
    return format(value, "064x")


class FakeRPC:
    def __init__(self, url):
        pass

    def call(self, method, params):
        if method == "eth_chainId":
            return "0x38"
        if method == "eth_blockNumber":
            return "0x1"
        if method == "eth_call":
            data = params[0]["data"]
            if data.startswith("0x6352211e"):
                return "0x" + word(int(WALLET, 16))
            if data.startswith("0x99fbab88"):
                words = [0] * 12
                words[2] = int("0x" + "22" * 20, 16)
                words[3] = int("0x" + "33" * 20, 16)
                words[7] = 100
                words[10] = 7
                words[11] = 8
                return "0x" + "".join(word(x) for x in words)
        if method == "eth_estimateGas":
            return "0x2bf20"
        if method == "eth_gasPrice":
            return "0x2faf080"
        raise AssertionError(method)


def test_build_collect_data():
    data = claim.build_collect_data(NFT, WALLET)
    assert data.startswith("0xfc6f7865")
    assert len(data) == 2 + 8 + 4 * 64
    assert data[10:74] == word(NFT)
    assert data[74:138] == word(int(WALLET, 16))
    assert data[138:202] == word(claim.MAX_UINT128)
    assert data[202:266] == word(claim.MAX_UINT128)


def test_plan(monkeypatch):
    monkeypatch.setattr(claim, "RPC", FakeRPC)
    p = claim.plan(NFT, NPM, WALLET, WALLET, "okx", "http://x")
    assert p["owner"] == WALLET
    assert p["nft"] == str(NFT)
    assert len(p["plan_hash"]) == 8
    assert p["calldata"] == claim.build_collect_data(NFT, WALLET)
    assert p["owed0"] == "7" and p["owed1"] == "8"
    assert p["token0"] == "0x" + "22" * 20


def test_plan_hash_is_recomputable(monkeypatch):
    monkeypatch.setattr(claim, "RPC", FakeRPC)
    p = claim.plan(NFT, NPM, WALLET, WALLET, "okx", "http://x")
    body = {k: v for k, v in p.items() if k != "plan_hash"}
    import hashlib
    assert p["plan_hash"] == hashlib.sha256(claim.canonical(body).encode()).hexdigest()[:8]


def test_submit_rejects_recipient_mismatch(monkeypatch):
    monkeypatch.setattr(claim, "RPC", FakeRPC)
    p = claim.plan(NFT, NPM, WALLET, WALLET, "okx", "http://x")
    p["recipient"] = "0x" + "22" * 20
    import hashlib
    body = {k: v for k, v in p.items() if k != "plan_hash"}
    p["plan_hash"] = hashlib.sha256(claim.canonical(body).encode()).hexdigest()[:8]
    try:
        claim.submit(p, p["plan_hash"], "http://x")
    except claim.ClaimError as e:
        assert "recipient" in str(e)
    else:
        raise AssertionError("expected ClaimError")


def test_estimate_gas(monkeypatch):
    monkeypatch.setattr(claim, "RPC", FakeRPC)
    p = claim.plan(NFT, NPM, WALLET, WALLET, "okx", "http://x")
    g = claim.estimate_gas(p, FakeRPC("http://x"))
    assert g["gas"] == 180000
    assert g["gas_price_wei"] == 50000000
    assert g["gas_cost_wei"] == 9000000000000


def test_submit_rejects_bad_confirm():
    p = {"plan_hash": "deadbeef", "chain": "bsc", "npm": NPM,
         "wallet": WALLET, "owner": WALLET, "recipient": WALLET,
         "nft": str(NFT), "signer": "okx", "calldata": "0x"}
    try:
        claim.submit(p, "00000000", "http://x")
    except claim.ClaimError as e:
        assert "--confirm" in str(e)
    else:
        raise AssertionError("expected ClaimError")


def test_invalid_npm_rejected():
    try:
        claim.plan(NFT, "0x" + "22" * 20, WALLET, WALLET, "okx", "http://x")
    except claim.ClaimError as e:
        assert "npm" in str(e)
    else:
        raise AssertionError("expected ClaimError")


def test_extract_request_id():
    out = '{"data":{"requestId":"abc-123"}}'
    assert claim._extract_request_id(out) == "abc-123"


def test_extract_tx_hash_single():
    tx = "0x" + "ab" * 32
    assert claim._extract_tx_hash('{"txHash":"%s"}' % tx) == tx
    try:
        claim._extract_tx_hash('{"a":"%s","b":"%s"}' % (tx, "0x" + "cd" * 32))
    except claim.ClaimError:
        pass
    else:
        raise AssertionError("expected ClaimError")


def test_binance_uses_inputData(monkeypatch):
    monkeypatch.setattr(claim, "RPC", FakeRPC)
    p = claim.plan(NFT, NPM, WALLET, WALLET, "binance", "http://x")
    calls = []

    def fake_run(cmd, broadcasting=False):
        calls.append(cmd)
        if "preview" in cmd:
            return '{"data":{"requestId":"req1"}}'
        return '{"data":{"txHash":"0x' + "ab" * 32 + '"}}'

    monkeypatch.setattr(claim, "_run_wallet_command", fake_run)
    monkeypatch.setattr(claim, "_preflight", lambda plan, rpc: None)
    tx = claim.submit(p, p["plan_hash"], "http://x")
    assert tx == "0x" + "ab" * 32
    assert calls[0][0] == claim.BINANCE_CLI and "--inputData" in calls[0]
    assert "--input-data" not in calls[0]
