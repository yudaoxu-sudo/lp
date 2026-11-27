"""emergency_exit 必须产生全额撤池计划。"""
import importlib.util, os, sqlite3
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load():
    s = importlib.util.spec_from_file_location("pe_em", os.path.join(ROOT, "policy", "policy-executor.py"))
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m

def test_emergency_exit_full_removal(monkeypatch, tmp_path):
    pe = _load(); db = str(tmp_path / "l.db")
    c = sqlite3.connect(db); c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE positions(id TEXT,nft INTEGER,status TEXT)")
    c.execute("CREATE TABLE policy_state(position_id TEXT,state TEXT,since TEXT)")
    c.execute("CREATE TABLE actions(id INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT,position_id TEXT,type TEXT,level TEXT,reason TEXT,tx_hash TEXT,details TEXT)")
    c.execute("INSERT INTO positions VALUES('p',7702839,'open')")
    c.execute("INSERT INTO policy_state VALUES('p','emergency_exit','2026-01-01T00:00:00+00:00')")
    c.commit()
    pe.DB = db
    A = "0x" + "11" * 20; Q = "0x" + "22" * 20
    monkeypatch.setattr(pe, "rpc", lambda *a: "0x1")
    monkeypatch.setattr(pe, "position", lambda nft: dict(owner=pe.BINDINGS[nft]["owner"], token0=A, token1=Q,
                                                         fee=2500, tick_lower=-100, tick_upper=100, liquidity=10**18))
    monkeypatch.setattr(pe, "eth_call", lambda to, data: ("0x" + pe.word(1 << 96) + pe.word(0) * 6
                                                           if data == "0x3850c7bd" else "0x" + pe.word(int(A, 16))))
    plan = pe.build_plan(c); c.close()
    assert len(plan["items"]) == 1
    assert plan["items"][0]["liquidity_remove"] == 10**18
