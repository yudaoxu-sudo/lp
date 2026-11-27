import importlib.util, os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load(n,r):
 s=importlib.util.spec_from_file_location(n,os.path.join(ROOT,r));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
pa=_load('playbook_alerts','monitor/playbook_alerts.py')

def test_b_out_below_exit():
 r=pa.evaluate({'strategy':'B_no_swap','price':0.8,'lower':0.9,'upper':1.1,'entry_value_usd':100,'value_usd':80,'peak_value_usd':100})
 assert any(x['code']=='out_below' for x in r)
 assert any(x['code']=='price_stop' for x in r)

def test_b_out_above_not_exit():
 r=pa.evaluate({'strategy':'B_no_swap','price':1.2,'lower':0.9,'upper':1.1,'entry_value_usd':100,'value_usd':110,'peak_value_usd':110})
 assert not any(x['code']=='out_below' for x in r)
 assert any(x['code']=='out_above_b' for x in r)

def test_cj_out_above_exit():
 r=pa.evaluate({'strategy':'CJ','price':1.2,'lower':0.9,'upper':1.1})
 assert any(x['code']=='out_above' for x in r)

def test_hold_no_action():
 r=pa.evaluate({'strategy':'hold','price':0.8,'lower':0.9,'upper':1.1,'entry_value_usd':100,'value_usd':80,'peak_value_usd':100})
 assert r[0]['code']=='ok'
