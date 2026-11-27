import importlib.util, os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load(n,r):
 s=importlib.util.spec_from_file_location(n,os.path.join(ROOT,r));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
ac=_load('approval_cache','exec/approval_cache.py')

def test_fresh_and_expired():
 c={}
 c=ac.put(c,'bsc','0xOwner','0xToken','0xSpender',1000,now=100)
 assert ac.get(c,'bsc','0xOwner','0xToken','0xSpender',now=200,ttl=300)==(1000,True)
 assert ac.get(c,'bsc','0xOwner','0xToken','0xSpender',now=500,ttl=300)==(1000,False)
 assert ac.get(c,'bsc','0xOther','0xToken','0xSpender',now=200)==(None,False)

def test_case_insensitive():
 c=ac.put({},'BSC','0xAA','0xBB','0xCC',5,now=1)
 assert ac.get(c,'bsc','0xaa','0xbb','0xcc',now=2)==(5,True)

def test_roundtrip(tmp_path):
 p=str(tmp_path/'a.json'); ac.save(p,ac.put({},'bsc','o','t','s',7)); assert ac.load(p)
