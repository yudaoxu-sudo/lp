import importlib.util, os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load(n,r):
 s=importlib.util.spec_from_file_location(n,os.path.join(ROOT,r));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
gg=_load('gas_guard','monitor/gas_guard.py')

def test_low(monkeypatch):
 monkeypatch.setattr(gg,'_rpc',lambda *a: hex(100000000000000))
 r=gg.check('0x'+'11'*20,0.0002); assert not r['ok'] and r['reason']=='gas_low'

def test_ok(monkeypatch):
 monkeypatch.setattr(gg,'_rpc',lambda *a: hex(10**18))
 r=gg.check('0x'+'11'*20,0.0002); assert r['ok'] and r['bnb']==1.0

def test_rpc_error(monkeypatch):
 def bad(*a): raise RuntimeError('x')
 monkeypatch.setattr(gg,'_rpc',bad)
 assert not gg.check('0x'+'11'*20)['ok']
