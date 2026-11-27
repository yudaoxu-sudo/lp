#!/usr/bin/env python3
"""对比：always B / always CJ / always hold / oracle playbook / 3d 动量规则。"""
from __future__ import annotations

import csv, os, statistics
from datetime import datetime

NEG = {"N21","N22","N23","N24","N25","N26","N27","N28","N29","N30"}

def ts(s):
    return datetime.fromisoformat(str(s).replace("Z","+00:00")).timestamp()

def pre_return(sid, event_ts, windows):
    path=os.path.join(windows,f"{sid}_15m.csv")
    if not os.path.exists(path): return None
    xs=[]
    for r in csv.DictReader(open(path,encoding="utf-8")):
        try:
            t=int(float(r["ts"])); p=float(r["pair_close"])
        except (TypeError,ValueError): continue
        if t < event_ts and p>0: xs.append((t,p))
    if len(xs)<24: return None
    xs.sort()
    return xs[-1][1]/xs[0][1]-1

def main():
    rows=list(csv.DictReader(open('/tmp/event_mixed_exact.csv')))
    base={}
    for r in rows:
        if r['horizon']!='3d' or r['width']!='0.05' or r['strategy'] not in ('B_no_swap','CJ','hold'): continue
        base.setdefault(r['sample_id'],{})[r['strategy']]=float(r['final'])
    # enriched event times
    ev={r['sample_id']:r for r in csv.DictReader(open('/tmp/enriched_mixed18.csv'))}
    out=[]
    for sid,d in sorted(base.items()):
        group='negative' if sid in NEG else 'positive'
        event_ts=ts(ev[sid]['event_time_utc'])
        pr=pre_return(sid,event_ts,'/tmp/all_windows')
        label='unknown'
        if pr is not None:
            label='up' if pr>0.10 else ('down' if pr<-0.10 else 'chop')
        heur={'up':'B_no_swap','chop':'CJ','down':'hold','unknown':'hold'}[label]
        oracle='hold' if group=='negative' else 'B_no_swap'
        out.append({'sample_id':sid,'group':group,'pre_ret':round(pr,4) if pr is not None else '',
                    'pre_label':label,'oracle':oracle,'heuristic':heur,
                    'B':d.get('B_no_swap'),'CJ':d.get('CJ'),'hold':d.get('hold'),
                    'oracle_final':d.get(oracle),'heuristic_final':d.get(heur)})
    with open('/tmp/playbook_rule.csv','w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(out[0]));w.writeheader();w.writerows(out)
    def stats(key):
        v=[float(r[key]) for r in out if r[key] not in ('',None)]
        return (len(v),round(statistics.median(v),1),round(statistics.mean(v),1),round(sorted(v)[max(0,int(len(v)*.1)-1)],1))
    lines=['# Playbook 对比（15 条，3d，5%）','',
           '| 组合 | n | 中位 | 平均 | p10 |','|---|---:|---:|---:|---:|']
    for name,key in (('always B','B'),('always CJ','CJ'),('always hold','hold'),
                     ('oracle(正=B,负=hold)','oracle_final'),('3d动量规则','heuristic_final')):
        lines.append(f'| {name} | {stats(key)[0]} | {stats(key)[1]} | {stats(key)[2]} | {stats(key)[3]} |')
    lines += ['','## 逐条','', '| sample | group | pre_ret | pre_label | oracle | heuristic | B | CJ | hold |','|---|---|---:|---|---|---|---:|---:|---:|']
    for r in out:
        lines.append(f"| {r['sample_id']} | {r['group']} | {r['pre_ret']} | {r['pre_label']} | {r['oracle']} | {r['heuristic']} | {r['B']:.1f} | {r['CJ']:.1f} | {r['hold']:.1f} |")
    open('/tmp/playbook_rule.md','w',encoding='utf-8').write('\n'.join(lines))
    print('\n'.join(lines[:12]))

if __name__=='__main__': main()
