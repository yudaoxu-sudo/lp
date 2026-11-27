import importlib.util, json, os, sqlite3
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load():
 s=importlib.util.spec_from_file_location('pe_r',os.path.join(ROOT,'policy','policy-executor.py'));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m

def test_reconcile_lists_pending(tmp_path):
 pe=_load(); db=str(tmp_path/'l.db'); c=sqlite3.connect(db); c.row_factory=sqlite3.Row
 c.execute("CREATE TABLE actions(id INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT,position_id TEXT,type TEXT,level TEXT,reason TEXT,tx_hash TEXT,details TEXT)")
 c.execute("INSERT INTO actions(at,position_id,type,level,reason,tx_hash,details) VALUES('x','p','policy_exit','needs_reconcile','hard_stop','0xabc',?)",
           (json.dumps({"swap_status":"failed","pending_swaps":[{"token_in":"0x1","amount_in":5}]}),))
 c.commit()
 rows=pe.reconcile_rows(c); c.close()
 assert rows and rows[0]['swap_status']=='failed' and rows[0]['pending_swaps'][0]['amount_in']==5
