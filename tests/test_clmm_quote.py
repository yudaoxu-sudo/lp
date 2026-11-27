import importlib.util, os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load(n,r):
 s=importlib.util.spec_from_file_location(n,os.path.join(ROOT,r));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
cq=_load('clmm_quote','exec/clmm_quote.py')

def test_zero_for_one_in_range():
 r=cq.quote_exact_in(1e18,1.0,0.5,2.0,1e15,True,0)
 assert r['ok'] and r['amount_out']>9.9e14 and not r['crossed']
 assert abs(r['sqrt_p_after']-1/(1+1e-3))<1e-12

def test_one_for_zero_in_range():
 r=cq.quote_exact_in(1e18,1.0,0.5,2.0,1e15,False,0)
 assert r['ok'] and r['amount_out']>9.9e14 and r['sqrt_p_after']>1

def test_out_of_range_refused():
 assert not cq.quote_exact_in(1e18,0.4,0.5,2.0,1e15,True)['ok']
 assert not cq.quote_exact_in(1e18,2.1,0.5,2.0,1e15,False)['ok']

def test_cross_lower_caps_output():
 r=cq.quote_exact_in(1e18,0.6,0.5,2.0,1e18,True,0)
 assert r['ok'] and r['crossed'] and r['amount_in_unused']>0

def test_min_out():
 assert cq.min_out_from_quote(1000,100)==990
 assert cq.min_out_from_quote(0,100) is None
