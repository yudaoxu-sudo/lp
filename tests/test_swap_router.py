import importlib.util, os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load(n,r):
 s=importlib.util.spec_from_file_location(n,os.path.join(ROOT,r));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
sr=_load('swap_router','exec/swap_router.py')
A='0x'+'11'*20; B='0x'+'22'*20

def test_external_quote_parses_router():
 def runner(cmd):
  return {"ok":True,"data":[{"fromTokenAmount":"1000","toTokenAmount":"990","router":f"{A}--0xcc--{B}","priceImpactPercent":"0.1","fromToken":{"isHoneyPot":False,"taxRate":"0"},"toToken":{"isHoneyPot":False,"taxRate":"0"}}]}
 r=sr.quote_external('bsc',A,B,1000,100,runner=runner)
 assert r['ok'] and r['amount_out']==990 and r['min_out']==980
 assert r['path']==[A,'0xcc',B]

def test_local_quote_preferred():
 p={"liquidity":1e18,"sqrt_p":1.0,"sqrt_lower":0.5,"sqrt_upper":2.0,"zero_for_one":True,"fee_bps":0}
 r=sr.quote('bsc',A,B,10**15,100,pool_state=p)
 assert r['ok'] and r['source']=='local_clmm' and r['min_out']>0

def test_external_failure():
 assert not sr.quote_external('bsc',A,B,10,runner=lambda cmd:{"ok":False,"error":"x"})['ok']

def test_quote_multi_best():
 p1={"name":"a","liquidity":1e18,"sqrt_p":1.0,"sqrt_lower":0.5,"sqrt_upper":2.0,"zero_for_one":True,"fee_bps":0}
 p2={"name":"b","liquidity":2e18,"sqrt_p":1.0,"sqrt_lower":0.5,"sqrt_upper":2.0,"zero_for_one":True,"fee_bps":0}
 r=sr.quote_multi('bsc',A,B,10**15,[p1,p2])
 assert r['ok'] and r['source']=='local_clmm_multi' and r['pool']=='b'

def test_quote_accepts_pool_states():
 p=[{"name":"a","liquidity":1e18,"sqrt_p":1.0,"sqrt_lower":0.5,"sqrt_upper":2.0,"zero_for_one":True,"fee_bps":0}]
 r=sr.quote('bsc',A,B,10**15,pool_states=p)
 assert r['ok'] and r['source']=='local_clmm_multi'
