"""并发失败/超时:只发送一次,且可对账。"""
import hashlib, importlib.util, json, os, sqlite3
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load():
 s=importlib.util.spec_from_file_location('pe_cf',os.path.join(ROOT,'policy','policy-executor.py'));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m

def setup(pe,tmp):
 db=str(tmp/'l.db'); c=sqlite3.connect(db)
 c.execute("CREATE TABLE positions(id TEXT,nft INTEGER,status TEXT)")
 c.execute("CREATE TABLE policy_state(position_id TEXT,state TEXT,since TEXT)")
 c.execute("CREATE TABLE actions(id INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT,position_id TEXT,type TEXT,level TEXT,reason TEXT,tx_hash TEXT,details TEXT)")
 c.execute("INSERT INTO positions VALUES('p',7702839,'open')")
 c.execute("INSERT INTO policy_state VALUES('p','hard_stop','2026-01-01T00:00:00+00:00')")
 c.commit(); c.close(); pe.DB=db; return db

def make_plan(pe,owner,t0,t1):
 item={'position_id':'p','nft':7702839,'name':'CF','state':'hard_stop','wallet':'onchainos','owner':owner,
       'npm':'0x'+'33'*20,'token0':t0,'token1':t1,'liquidity_before':100,'liquidity_remove':100,
       'amount0_min':0,'amount1_min':0,'tx':{'from':owner,'to':'0x'+'33'*20,'data':'0x','value':'0x0'}}
 p={'items':[item]}; h=hashlib.sha256(json.dumps(p,sort_keys=True,separators=(',',':')).encode()).hexdigest(); p.update(plan_hash=h,plan_hash8=h[:8]); return p

def common(pe,owner,t0,t1):
 pe.wallet_address=lambda k:owner; pe.position=lambda n:{'liquidity':100}
 pe.action_blocks=lambda *a:False; pe.erc20_balance=lambda *a:0; pe.notify=lambda *a:None
 pe.post_exit_cfg=lambda:{'enabled':False}

def test_send_failure_claims_once(monkeypatch,tmp_path):
 pe=_load(); db=setup(pe,tmp_path); owner='0x'+'30'*20; t0='0x'+'11'*20; t1='0x'+'22'*20; plan=make_plan(pe,owner,t0,t1)
 common(pe,owner,t0,t1)
 sent=[]
 def bad(k,t): sent.append(t); raise RuntimeError('wallet timeout')
 pe.send=bad
 for _ in range(2):
  try: pe.execute(plan,plan['plan_hash8'])
  except Exception: pass
 assert len(sent)==1
 rows=pe.reconcile_rows(sqlite3.connect(db)); assert rows and rows[0]['status']=='send_failed'
 assert len([r for r in rows if r['status']=='send_failed'])==1

def test_receipt_timeout_claims_once(monkeypatch,tmp_path):
 pe=_load(); db=setup(pe,tmp_path); owner='0x'+'30'*20; t0='0x'+'11'*20; t1='0x'+'22'*20; plan=make_plan(pe,owner,t0,t1)
 common(pe,owner,t0,t1)
 sent=[]
 def send(k,t): sent.append(t); return '0x'+'44'*32
 pe.send=send
 def bad(t): raise RuntimeError('receipt timeout')
 pe.receipt=bad
 for _ in range(2):
  try: pe.execute(plan,plan['plan_hash8'])
  except Exception: pass
 assert len(sent)==1
 rows=pe.reconcile_rows(sqlite3.connect(db)); assert rows and rows[0]['status']=='broadcast_unknown'
