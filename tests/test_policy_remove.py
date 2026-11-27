import importlib.util, os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load():
 s=importlib.util.spec_from_file_location('pe',os.path.join(ROOT,'policy','policy-executor.py'));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
pe=_load()

def test_soft_half():
 assert pe.remove_amount(101,'soft_stop')==50
 assert pe.remove_amount(100,'soft_stop')==50

def test_hard_all():
 assert pe.remove_amount(101,'hard_stop')==101
