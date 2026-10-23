"""range_to_add 离线测试。"""
import json
import os
import sys
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from analyze import range_to_add as rta

TOKEN = "0x" + "11" * 20
POOL = "0x" + "22" * 20
WALLET = "0x" + "33" * 20


def advice(tick_lower=-100, tick_upper=100, warnings=None):
    return {
        "pool": {"address": POOL, "dex": "pancake"},
        "recommended": {
            "tick_lower": tick_lower,
            "tick_upper": tick_upper,
            "width_pct": 40.0,
            "apr": 1.2,
            "out_of_range_prob": 0.2,
            "il_at_boundary": 0.05,
        },
        "warnings": warnings or [],
    }


def preview(ok=True, note=None):
    return {"ok": ok, "note": note, "amount0_raw": 1, "amount1_raw": 2}


def test_normal_path():
    with patch.object(rta.range_advisor, "advise_range", return_value=advice()), \
         patch.object(rta.add_preview, "preview", return_value=preview(note="test")):
        out = rta.plan_add(TOKEN, 20, WALLET)
    assert out["ok"] is True
    assert out["range"]["pool"] == POOL
    assert out["range"]["tick_lower"] == -100
    assert out["preview"]["ok"] is True
    assert "test" in out["warnings"]


def test_none_tick_raises():
    with patch.object(rta.range_advisor, "advise_range", return_value=advice(None, None)):
        try:
            rta.plan_add(TOKEN, 20, WALLET)
        except ValueError as e:
            assert "tick" in str(e)
        else:
            raise AssertionError("expected ValueError")


def test_nonpositive_amount_rejected():
    try:
        rta.plan_add(TOKEN, 0, WALLET)
    except ValueError as e:
        assert "amount" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_preview_false_raises():
    with patch.object(rta.range_advisor, "advise_range", return_value=advice()), \
         patch.object(rta.add_preview, "preview", return_value=preview(ok=False)):
        try:
            rta.plan_add(TOKEN, 20, WALLET)
        except ValueError as e:
            assert "预览" in str(e)
        else:
            raise AssertionError("expected ValueError")


def test_json_serializable():
    with patch.object(rta.range_advisor, "advise_range", return_value=advice()), \
         patch.object(rta.add_preview, "preview", return_value=preview()):
        out = rta.plan_add(TOKEN, 20, WALLET)
    json.dumps(out, allow_nan=False)
