"""Adapted policy executor tests: pure/offline only."""
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "policy"))

import importlib.util
spec = importlib.util.spec_from_file_location("pex", os.path.join(ROOT, "policy", "policy-executor.py"))
pex = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pex)


def test_multicall_contains_decrease_and_collect():
    data = pex.exit_data(2846725, 100, 1, 2, "0x" + "11" * 20, 123)
    assert data.startswith("0xac9650d8")
    assert pex.DECREASE[2:] in data
    assert pex.COLLECT[2:] in data


def test_principal_below_range_all_token0():
    # sqrtp below lower -> only token0
    a0, a1 = pex.principal(10**18, pex.Q96, 2, 4)
    assert a0 > 0 and a1 == 0


def test_principal_above_range_all_token1():
    a0, a1 = pex.principal(10**18, 5 * pex.Q96, 2, 4)
    assert a0 == 0 and a1 > 0


def test_action_blocks_only_after_since():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE actions(at TEXT, position_id TEXT, reason TEXT)")
    c.execute("INSERT INTO actions VALUES('2026-10-23T10:00:00+00:00','bsc:1','soft_stop')")
    assert pex.action_blocks(c, "bsc:1", "soft_stop", "2026-10-23T09:00:00+00:00")
    assert not pex.action_blocks(c, "bsc:1", "soft_stop", "2026-10-23T11:00:00+00:00")
    assert not pex.action_blocks(c, "bsc:1", "hard_stop", "2026-10-23T09:00:00+00:00")
