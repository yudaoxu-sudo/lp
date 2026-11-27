"""并发认领:同一仓位同一轮止损只能发一次交易。"""
import hashlib, importlib.util, json, os, sqlite3, threading, time
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load():
 s=importlib.util.spec_from_file_location('pe_cc',os.path.join(ROOT,'policy','policy-executor.py'));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m

def _plan(pe,item):
 p={'items':[item]}; h=hashlib.sha256(json.dumps(p,sort_keys=True,separators=(',',':')).encode()).hexdigest(); p.update(plan_hash=h,plan_hash8=h[:8]); return p

def test_two_executors_send_once(monkeypatch,tmp_path):
 pe=_load(); db=str(tmp_path/'l.db'); c=sqlite3.connect(db)
 c.execute("CREATE TABLE positions(id TEXT,nft INTEGER,status TEXT)")
 c.execute("CREATE TABLE policy_state(position_id TEXT,state TEXT,since TEXT)")
 c.execute("CREATE TABLE actions(id INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT,position_id TEXT,type TEXT,level TEXT,reason TEXT,tx_hash TEXT,details TEXT)")
 c.execute("INSERT INTO positions VALUES('p',7702839,'open')")
 c.execute("INSERT INTO policy_state VALUES('p','hard_stop','2026-01-01T00:00:00+00:00')")
 c.commit(); c.close(); pe.DB=db
 owner='0x'+'30'*20; t0='0x'+'11'*20; t1='0x'+'22'*20
 item={'position_id':'p','nft':7702839,'name':'CC','state':'hard_stop','wallet':'onchainos','owner':owner,
       'npm':'0x'+'33'*20,'token0':t0,'token1':t1,'liquidity_before':100,'liquidity_remove':100,
       'amount0_min':0,'amount1_min':0,'tx':{'from':owner,'to':'0x'+'33'*20,'data':'0x','value':'0x0'}}
 plan=_plan(pe,item)
 monkeypatch.setattr(pe,'wallet_address',lambda k:owner)
 monkeypatch.setattr(pe,'position',lambda n:{'liquidity':100})
 monkeypatch.setattr(pe,'action_blocks',lambda *a:False)
 sent=[]; lock=threading.Lock()
 def send(k,t):
  with lock:
   sent.append(t); time.sleep(.25); return '0x'+'44'*32
 monkeypatch.setattr(pe,'send',send)
 monkeypatch.setattr(pe,'receipt',lambda t:{'status':'0x1'})
 monkeypatch.setattr(pe,'erc20_balance',lambda *a:0)
 monkeypatch.setattr(pe,'post_exit_cfg',lambda:{'enabled':False})
 monkeypatch.setattr(pe,'notify',lambda *a:None)
 errors=[]
 def run():
  try: pe.execute(plan,plan['plan_hash8'])
  except Exception as e: errors.append(e)
 ts=[threading.Thread(target=run) for _ in range(2)]
 [t.start() for t in ts]; [t.join() for t in ts]
 assert len(sent)==1, f"sent {len(sent)} times"
 assert not errors, errors
 c=sqlite3.connect(db); n=c.execute("SELECT COUNT(*) FROM actions WHERE type='policy_exit'").fetchone()[0]; c.close()
 assert n==1
