"""action_blocks 只能看执行动作，不能把 alert 当执行。"""
import importlib.util, os, sqlite3
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load():
 s=importlib.util.spec_from_file_location('pe_ab',os.path.join(ROOT,'policy','policy-executor.py'));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m

def _db(tmp):
 c=sqlite3.connect(str(tmp/'l.db'))
 c.execute("CREATE TABLE actions(id INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT,position_id TEXT,type TEXT,level TEXT,reason TEXT,tx_hash TEXT,details TEXT)")
 c.execute("INSERT INTO actions(at,position_id,type,level,reason,details) VALUES('2026-10-27','p','alert','P0','hard_stop','{}')")
 c.commit(); return c

def test_alert_does_not_block(tmp_path):
 pe=_load(); c=_db(tmp_path)
 assert pe.action_blocks(c,'p','hard_stop','2026-01-01') is False
 c.close()

def test_policy_exit_blocks(tmp_path):
 pe=_load(); c=_db(tmp_path)
 c.execute("INSERT INTO actions(at,position_id,type,level,reason,details) VALUES('2026-10-27','p','policy_exit','exit_confirmed','hard_stop','{}')")
 c.commit()
 assert pe.action_blocks(c,'p','hard_stop','2026-01-01') is True
 c.close()
