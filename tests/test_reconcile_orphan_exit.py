"""exit_confirmed 已落库但 post_exit_swap 行缺失时,reconcile 必须可见。"""
import importlib.util, json, os, sqlite3
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load():
 s=importlib.util.spec_from_file_location('pe_orphan',os.path.join(ROOT,'policy','policy-executor.py'));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m

def _db():
 c=sqlite3.connect(':memory:'); c.row_factory=sqlite3.Row
 c.execute("CREATE TABLE actions(id INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT,position_id TEXT,type TEXT,level TEXT,reason TEXT,tx_hash TEXT,details TEXT)")
 return c

def test_orphan_exit_confirmed_visible():
 pe=_load(); c=_db()
 details={"state":"hard_stop","phase":"exit_confirmed","nft":7702839,
          "exit_tx":"WITHDRAW_TX","token0":"0x11","token1":"0x22","owner":"0x30",
          "before_balances":{"token0":10,"token1":20}}
 c.execute("INSERT INTO actions(at,position_id,type,level,reason,tx_hash,details) VALUES('x','p','policy_exit','exit_confirmed','hard_stop',?,?)",
           ("WITHDRAW_TX",json.dumps(details)))
 c.commit()
 rows=pe.reconcile_rows(c); c.close()
 assert len(rows)==1
 r=rows[0]
 assert r['status']=='exit_confirmed_unknown'
 assert r['exit_tx']=='WITHDRAW_TX'
 assert r['token0']=='0x11' and r['before_balances']['token0']==10

def test_exit_confirmed_with_post_row_not_orphan():
 pe=_load(); c=_db()
 ex={"phase":"exit_confirmed","exit_tx":"WITHDRAW_TX","token0":"0x11","token1":"0x22"}
 post={"phase":"swap","exit_tx":"WITHDRAW_TX","swap_status":"success","pending_swaps":[]}
 c.execute("INSERT INTO actions(at,position_id,type,level,reason,tx_hash,details) VALUES('x','p','policy_exit','exit_confirmed','hard_stop','WITHDRAW_TX',?)",(json.dumps(ex),))
 c.execute("INSERT INTO actions(at,position_id,type,level,reason,tx_hash,details) VALUES('x','p','post_exit_swap','success','hard_stop','SWAP_TX',?)",(json.dumps(post),))
 c.commit()
 rows=pe.reconcile_rows(c); c.close()
 assert rows==[]
