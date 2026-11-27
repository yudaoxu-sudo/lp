import importlib.util, os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load(n,r):
 s=importlib.util.spec_from_file_location(n,os.path.join(ROOT,r));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
ac=_load('approval_check','exec/approval_check.py')

def test_check_parses_and_caches():
 def runner(cmd):
  return {"ok":True,"data":[{"address":"0xOwner","spender":"0xSpender","tokens":[{"spendable":"123"}]}]}
 r=ac.check('bsc','0xOwner','0xToken',runner=runner)
 assert r['ok'] and r['allowance']==123 and not r['cached']
 c=r['cache']
 r2=ac.check('bsc','0xOwner','0xToken',cache=c,runner=lambda cmd: (_ for _ in ()).throw(Exception('no call')))
 assert r2['ok'] and r2['allowance']==123 and r2['cached']

def test_check_failure():
 assert not ac.check('bsc','o','t',runner=lambda cmd:{"ok":False,"error":"x"})['ok']
