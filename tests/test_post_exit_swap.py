import importlib.util, os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load(n,r):
 s=importlib.util.spec_from_file_location(n,os.path.join(ROOT,r));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
ps=_load('post_exit_swap','policy/post_exit_swap.py')
A='0x'+'11'*20; B='0x'+'22'*20; Q='0x'+'33'*20

def test_sell_non_quote_only():
 r=ps.build_plan(A,B,1000,0,Q,'USDT',{A:[A,Q]},{A:990})
 assert len(r['swaps'])==1 and r['swaps'][0]['token_in']==A
 assert not r['refused']

def test_missing_path_refuses():
 r=ps.build_plan(A,B,1000,0,Q,'USDT',{}, {A:990})
 assert not r['swaps'] and r['refused'][0]['code']=='missing_path'

def test_missing_min_out_refuses():
 r=ps.build_plan(A,B,1000,0,Q,'USDT',{A:[A,Q]}, {})
 assert not r['swaps'] and r['refused'][0]['code']=='missing_min_out'

def test_bad_quote_symbol():
 r=ps.build_plan(A,B,1000,0,Q,'WBNB',{A:[A,Q]},{A:990})
 assert not r['swaps'] and r['refused'][0]['code']=='bad_quote_symbol'

def test_execute_plan_dry_run_and_runner():
 r=ps.build_plan(A,B,1000,0,Q,'USDT',{A:[A,Q]},{A:990})
 d=ps.execute_plan(r,'bsc','0x'+'44'*20)
 assert d['executed'] is False and d['results'][0]['dry_run'] is True
 called=[]
 def runner(cmd): called.append(cmd); return {'ok':True}
 e=ps.execute_plan(r,'bsc','0x'+'44'*20,dry_run=False,runner=runner)
 assert e['executed'] is True and called and called[0][0]=='onchainos'

def test_quote_out_derives_min_out():
 r=ps.build_plan(A,B,1000,0,Q,'USDT',{A:[A,Q]},{},slippage_bps=100,quote_outs={A:1000})
 assert len(r['swaps'])==1 and r['swaps'][0]['min_out']==990

def test_quote_fn_fills_path_and_min_out():
 def qf(amt): return {"ok":True,"source":"external","amount_out":1000,"path":[A,Q],"from_honeypot":False,"from_tax":"0","to_tax":"0"}
 r=ps.build_plan(A,B,1000,0,Q,'USDT',{},{},slippage_bps=100,quote_fns={A:qf})
 assert len(r['swaps'])==1 and r['swaps'][0]['min_out']==990
 assert r['swaps'][0]['quote_source']=='external'

def test_quote_fn_honeypot_refuses():
 def qf(amt): return {"ok":True,"amount_out":1000,"path":[A,Q],"from_honeypot":True}
 r=ps.build_plan(A,B,1000,0,Q,'USDT',{},{},quote_fns={A:qf})
 assert not r['swaps'] and r['refused'][0]['code']=='honeypot'

def test_execute_plan_uses_approval_cache():
 r=ps.build_plan(A,B,1000,0,Q,'USDT',{A:[A,Q]},{A:990})
 def ar(cmd): return {"ok":True,"data":[{"spender":"0xSpender","tokens":[{"spendable":"100000"}]}]}
 out=ps.execute_plan(r,'bsc','0x'+'44'*20,dry_run=True,approvals={},approval_runner=ar)
 assert out['results'][0]['approval']['ok'] is True
