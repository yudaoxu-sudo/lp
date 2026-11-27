import importlib.util, os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _load():
 s=importlib.util.spec_from_file_location('pe_m',os.path.join(ROOT,'policy','policy-executor.py'));m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
pe=_load()

def test_pending_only_failed_and_refused_success_kept_as_evidence():
    info={"swaps":[
        {"token_in":"A","token_out":"Q","amount_in":100,"min_out":90},
        {"token_in":"B","token_out":"Q","amount_in":200,"min_out":180}],
        "refused":[{"code":"missing_path","token":"C","amount_in":50}],
        "execution":{"results":[
            {"status":"success","tx_hash":"0xok","received":95},
            {"status":"failed","tx_hash":"0xbad","received":0}]}}
    pending,evidence=pe.swap_evidence_and_pending(info)
    assert [x["token_in"] for x in pending]==["B","C"]
    assert pending[0]["amount_in"]==200 and pending[0]["tx_hash"]=="0xbad"
    assert pending[1]["amount_in"]==50 and pending[1]["status"]=="refused"
    assert evidence[0]["status"]=="success" and evidence[0]["tx_hash"]=="0xok" and evidence[0]["received"]==95
