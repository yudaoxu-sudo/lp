"""撤池 receipt 0x1 后余额查询失败,必须落 needs_reconcile。"""
import hashlib, importlib.util, json, os, sqlite3
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load():
 s=importlib.util.spec_from_file_location('pe_int',os.path.join(ROOT,'policy','policy-executor.py'));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m

def _schema(c):
 c.execute("CREATE TABLE positions(id TEXT,nft INTEGER,status TEXT)")
 c.execute("CREATE TABLE policy_state(position_id TEXT,state TEXT,since TEXT)")
 c.execute("CREATE TABLE actions(id INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT,position_id TEXT,type TEXT,level TEXT,reason TEXT,tx_hash TEXT,details TEXT)")
 c.execute("INSERT INTO positions VALUES('p',7702839,'open')")
 c.execute("INSERT INTO policy_state VALUES('p','hard_stop','2026-01-01T00:00:00+00:00')")
 c.commit()

def _plan(pe,owner,t0,t1):
 item={'position_id':'p','nft':7702839,'name':'INT','state':'hard_stop','wallet':'onchainos','owner':owner,
       'npm':'0x'+'33'*20,'token0':t0,'token1':t1,'liquidity_before':100,'liquidity_remove':100,
       'amount0_min':0,'amount1_min':0,'tx':{'from':owner,'to':'0x'+'33'*20,'data':'0x','value':'0x0'}}
 p={'items':[item]}; h=hashlib.sha256(json.dumps(p,sort_keys=True,separators=(',',':')).encode()).hexdigest(); p.update(plan_hash=h,plan_hash8=h[:8]); return p

def test_after_receipt_balance_failure_persists_reconcile(monkeypatch,tmp_path):
 pe=_load(); db=str(tmp_path/'l.db'); c=sqlite3.connect(db); _schema(c); c.close(); pe.DB=db
 owner='0x'+'30'*20; t0='0x'+'11'*20; t1='0x'+'22'*20; plan=_plan(pe,owner,t0,t1)
 monkeypatch.setattr(pe,'wallet_address',lambda k:owner)
 monkeypatch.setattr(pe,'position',lambda n:{'liquidity':100})
 monkeypatch.setattr(pe,'action_blocks',lambda *a:False)
 monkeypatch.setattr(pe,'send',lambda k,t:'0x'+'44'*32)
 monkeypatch.setattr(pe,'receipt',lambda t:{'status':'0x1'})
 count={'n':0}
 def bal(*a):
  count['n']+=1
  if count['n']<=2: return 0
  raise RuntimeError('rpc timeout')
 monkeypatch.setattr(pe,'erc20_balance',bal)
 monkeypatch.setattr(pe,'post_exit_cfg',lambda:{'enabled':True,'execute':True,'quote_token':t1,'quote_symbol':'USDT','use_approval_cache':False})
 monkeypatch.setattr(pe,'notify',lambda *a:None)
 pe.execute(plan,plan['plan_hash8'])
 c=sqlite3.connect(db); c.row_factory=sqlite3.Row
 ex=c.execute("SELECT level,details FROM actions WHERE type='policy_exit'").fetchone()
 sw=c.execute("SELECT level,details FROM actions WHERE type='post_exit_swap'").fetchone()
 c.close()
 assert ex and ex['level']=='exit_confirmed'
 ed=json.loads(ex['details']); assert ed['exit_tx']=='0x'+'44'*32
 assert sw and sw['level']=='needs_reconcile'
 sd=json.loads(sw['details']); assert sd['exit_tx']=='0x'+'44'*32
 assert sd['amounts_confirmed'] is False and 'rpc timeout' in sd['error']
 rows=pe.reconcile_rows(sqlite3.connect(db)); assert rows and rows[0]['exit_tx']=='0x'+'44'*32
 assert rows[0]['amounts_confirmed'] is False

def test_reconcile_lists_broadcast_unknown(tmp_path):
 pe=_load(); db=str(tmp_path/'b.db'); c=sqlite3.connect(db); _schema(c)
 c.execute("INSERT INTO actions(at,position_id,type,level,reason,tx_hash,details) VALUES('x','p','policy_exit','pending','hard_stop','0x'+'55'*32,?)",
           (json.dumps({'phase':'broadcast','exit_tx':'0x'+'55'*32,'token0':'0x'+'11'*20,'token1':'0x'+'22'*20,'owner':'0x'+'30'*20}),))
 c.commit(); rows=pe.reconcile_rows(c); c.close()
 assert rows and rows[0]['status']=='broadcast_unknown' and rows[0]['exit_tx']=='0x'+'55'*32

def test_planner_exception_after_exit_persists_reconcile(monkeypatch,tmp_path):
    pe=_load(); db=str(tmp_path/'p.db'); c=sqlite3.connect(db); _schema(c); c.close(); pe.DB=db
    owner='0x'+'30'*20; t0='0x'+'11'*20; t1='0x'+'22'*20; plan=_plan(pe,owner,t0,t1)
    monkeypatch.setattr(pe,'wallet_address',lambda k:owner)
    monkeypatch.setattr(pe,'position',lambda n:{'liquidity':100})
    monkeypatch.setattr(pe,'action_blocks',lambda *a:False)
    monkeypatch.setattr(pe,'send',lambda k,t:'0x'+'44'*32)
    monkeypatch.setattr(pe,'receipt',lambda t:{'status':'0x1'})
    vals=iter([0,0,10,10]); monkeypatch.setattr(pe,'erc20_balance',lambda *a:next(vals))
    monkeypatch.setattr(pe,'post_exit_cfg',lambda:{'enabled':True,'execute':True,'quote_token':t1,'quote_symbol':'USDT','use_approval_cache':False})
    def boom(*a,**k): raise RuntimeError('quote rpc timeout')
    monkeypatch.setattr(pe,'build_swap_plan',boom)
    monkeypatch.setattr(pe,'notify',lambda *a:None)
    pe.execute(plan,plan['plan_hash8'])
    c=sqlite3.connect(db); c.row_factory=sqlite3.Row
    sw=c.execute("SELECT level,details FROM actions WHERE type='post_exit_swap'").fetchone(); c.close()
    assert sw and sw['level']=='needs_reconcile'
    d=json.loads(sw['details']); assert d['amounts_confirmed'] is False and 'quote rpc timeout' in d['error']
