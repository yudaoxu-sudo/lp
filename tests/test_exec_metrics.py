import importlib.util, os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load(n,r):
 s=importlib.util.spec_from_file_location(n,os.path.join(ROOT,r));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
em=_load('exec_metrics','exec/exec_metrics.py')

def test_summary():
 p={"swaps":[{"price_impact_pct":"0.2","slippage_bps":100}],"refused":[]}
 e={"ok":1,"failed":0,"results":[{"returncode":0}]}
 s=em.summarize(p,e)
 assert s['swaps']==1 and s['avg_price_impact_pct']==0.2 and s['slippage_bps']==[100]
