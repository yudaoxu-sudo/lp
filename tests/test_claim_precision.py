"""同秒 episode 认领:microsecond since 与秒级 at 必须一致。"""
import importlib.util, os, sqlite3
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load():
 s=importlib.util.spec_from_file_location('pe_cp',os.path.join(ROOT,'policy','policy-executor.py'));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m

def _db():
 c=sqlite3.connect(':memory:')
 c.execute("CREATE TABLE actions(id INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT,position_id TEXT,type TEXT,level TEXT,reason TEXT,tx_hash TEXT,details TEXT)")
 return c

def test_action_blocks_same_second_microsecond():
 pe=_load(); c=_db()
 c.execute("INSERT INTO actions(at,position_id,type,level,reason,details) VALUES('2026-10-28T08:10:10+00:00','p','policy_exit','exit_confirmed','soft_stop','{}')")
 c.commit()
 assert pe.action_blocks(c,'p','soft_stop','2026-10-28T08:10:10.123456+00:00') is True

def test_claim_same_second_blocks_second_claim():
 pe=_load(); c=_db()
 since='2026-10-28T08:10:10.123456+00:00'
 item={'nft':7702839,'token0':'0x'+'11'*20,'token1':'0x'+'22'*20,'owner':'0x'+'30'*20}
 a=pe.claim_action(c,'p','soft_stop',since,'2026-10-28T08:10:10+00:00',item)
 b=pe.claim_action(c,'p','soft_stop',since,'2026-10-28T08:10:11+00:00',item)
 assert a and b is None

def test_reserved_is_reconcilable():
 pe=_load(); c=_db()
 c.execute("INSERT INTO actions(at,position_id,type,level,reason,details) VALUES('2026-10-28T08:10:10+00:00','p','policy_exit','pending','soft_stop',?)",
           ('{"phase":"reserved","nft":7702839,"token0":"0x11","token1":"0x22","owner":"0x30"}',))
 c.commit(); rows=pe.reconcile_rows(c)
 assert len(rows)==1 and rows[0]['status']=='claimed_unknown'
 assert rows[0]['exit_tx'] is None
