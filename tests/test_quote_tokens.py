import importlib.util, os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load(n,r):
 s=importlib.util.spec_from_file_location(n,os.path.join(ROOT,r));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
qt=_load('quote_tokens','exec/quote_tokens.py')

def test_defaults():
 assert qt.get('bsc')['symbol']=='USDT'
 assert qt.get('base')['symbol']=='USDC'
 assert qt.get('xlayer')['symbol']=='USDG' and qt.get('xlayer')['token'].startswith('0x4ae4')

def test_override(tmp_path):
 p=tmp_path/'q.json'; p.write_text('{"bsc":{"symbol":"USDC","token":"0x'+'11'*20+'"}}')
 assert qt.get('bsc',str(p))['symbol']=='USDC'
