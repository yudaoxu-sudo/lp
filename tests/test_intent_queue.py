"""Intent Queue 离线测试。"""
import os
import sqlite3
import tempfile

import sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from api import intent_queue as iq


def db():
    fd, p = tempfile.mkstemp(suffix=".db"); os.close(fd)
    return p


def test_create_list_get():
    p = db()
    try:
        r = iq.create_intent(p, "add", {"pool": "0xabc", "amount": 10}, "test")
        assert r["status"] == "pending" and len(r["confirm_hash"]) == 8
        assert iq.list_intents(p)[0]["id"] == r["id"]
        assert iq.get_intent(p, r["id"])["params"]["pool"] == "0xabc"
    finally:
        os.unlink(p)


def test_decide_approve_and_reject():
    p = db()
    try:
        a = iq.create_intent(p, "exit", {"nft": 1})
        assert iq.decide_intent(p, a["id"], "approve")["status"] == "approved"
        b = iq.create_intent(p, "claim", {"nft": 2})
        assert iq.decide_intent(p, b["id"], "reject")["status"] == "rejected"
    finally:
        os.unlink(p)


def test_decide_non_pending_conflict():
    p = db()
    try:
        a = iq.create_intent(p, "add", {"x": 1})
        iq.decide_intent(p, a["id"], "approve")
        try:
            iq.decide_intent(p, a["id"], "reject")
        except iq.IntentError as e:
            assert e.status == 409
        else:
            raise AssertionError("expected 409")
    finally:
        os.unlink(p)


def test_invalid_kind_and_params():
    p = db()
    try:
        for kind, params in (("bad", {}), ("add", [])):
            try:
                iq.create_intent(p, kind, params)
            except iq.IntentError as e:
                assert e.status == 400
            else:
                raise AssertionError("expected 400")
    finally:
        os.unlink(p)


def test_expired_cannot_decide():
    p = db()
    try:
        a = iq.create_intent(p, "add", {"x": 1}, ttl_seconds=-1)
        try:
            iq.decide_intent(p, a["id"], "approve")
        except iq.IntentError as e:
            assert e.status == 409
        else:
            raise AssertionError("expected 409")
    finally:
        os.unlink(p)


def test_missing_intent_404():
    p = db()
    try:
        try:
            iq.decide_intent(p, 999, "approve")
        except iq.IntentError as e:
            assert e.status == 404
        else:
            raise AssertionError("expected 404")
    finally:
        os.unlink(p)
