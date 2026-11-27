"""混合腿集成:成功+失败+refused,整体不能 success。"""
import hashlib, importlib.util, json, os, sqlite3
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load():
 s=importlib.util.spec_from_file_location('pe_mix',os.path.join(ROOT,'policy','policy-executor.py'));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m

def _plan(item):
 p={'items':[item]}; h=hashlib.sha256(json.dumps(p,sort_keys=True,separators=(',',':')).encode()).hexdigest(); p.update(plan_hash=h,plan_hash8=h[:8]); return p

def test_mixed_success_failed_refused(monkeypatch,tmp_path):
 pe=_load(); db=str(tmp_path/'l.db'); c=sqlite3.connect(db)
 c.execute("CREATE TABLE positions(id TEXT,nft INTEGER,status TEXT)")
 c.execute("CREATE TABLE policy_state(position_id TEXT,state TEXT,since TEXT)")
 c.execute("CREATE TABLE actions(id INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT,position_id TEXT,type TEXT,level TEXT,reason TEXT,tx_hash TEXT,details TEXT)")
 c.execute("INSERT INTO positions VALUES('p',7702839,'open')")
 c.execute("INSERT INTO policy_state VALUES('p','hard_stop','2026-01-01T00:00:00+00:00')")
 c.commit(); c.close(); pe.DB=db
 owner='0x'+'30'*20; t0='0x'+'11'*20; t1='0x'+'22'*20; r='0x'+'55'*20
 item={'position_id':'p','nft':7702839,'name':'MIX','state':'hard_stop','wallet':'onchainos','owner':owner,
       'npm':'0x'+'33'*20,'token0':t0,'token1':t1,'liquidity_before':100,'liquidity_remove':100,
       'amount0_min':0,'amount1_min':0,'tx':{'from':owner,'to':'0x'+'33'*20,'data':'0x','value':'0x0'}}
 plan=_plan(item)
 monkeypatch.setattr(pe,'wallet_address',lambda k:owner)
 monkeypatch.setattr(pe,'position',lambda n:{"liquidity":100})
 monkeypatch.setattr(pe,'action_blocks',lambda *a:False)
 monkeypatch.setattr(pe,'send',lambda k,t:'0x'+'44'*32)
 monkeypatch.setattr(pe,'receipt',lambda t:{'status':'0x1'})
 vals=iter([0,0,500,0]); monkeypatch.setattr(pe,'erc20_balance',lambda *a:next(vals))
 monkeypatch.setattr(pe,'post_exit_cfg',lambda:{'enabled':True,'execute':True,'quote_token':t1,'quote_symbol':'USDT','use_approval_cache':False})
 mixed={'swaps':[{'token_in':t0,'token_out':t1,'amount_in':500,'min_out':450},
                 {'token_in':t0,'token_out':t1,'amount_in':200,'min_out':180}],
        'refused':[{'code':'missing_path','token':r,'amount_in':77}],
        'execution':{'results':[{'status':'success','tx_hash':'0xok','received':480},
                                {'status':'failed','tx_hash':'0xbad','received':0}],
                     'ok':1,'failed':1,'unknown':0,'count':2}}
 monkeypatch.setattr(pe,'build_swap_plan',lambda *a,**k:mixed)
 monkeypatch.setattr(pe,'execute_swap_plan',lambda *a,**k:mixed['execution'])
 monkeypatch.setattr(pe,'notify',lambda *a:None)
 pe.execute(plan,plan['plan_hash8'])
 c=sqlite3.connect(db); row=c.execute("SELECT level,details FROM actions WHERE type='post_exit_swap'").fetchone(); c.close()
 assert row and row[0]=='needs_reconcile'
 d=json.loads(row[1])
 p=d['pending_swaps']; e=d['swap_evidence']
 assert [x['amount_in'] for x in p]==[200,77]
 assert p[0]['tx_hash']=='0xbad' and p[1]['status']=='refused'
 assert e[0]['status']=='success' and e[0]['tx_hash']=='0xok' and e[0]['received']==480
