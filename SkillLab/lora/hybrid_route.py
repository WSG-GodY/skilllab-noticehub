"""Local rule-first selector. Run with --audit to verify actual model use on 54 requests."""
import json
import sys
from pathlib import Path
from robust_eval import TOOLS, DEFER, predict_rule

ROOT = Path(__file__).resolve().parent

def frozen_lora(requests):
    """Only load Torch and the frozen model if the rule cannot choose a unique tool."""
    import numpy as np
    import torch
    import route
    with np.load(str(ROOT/'adapter.npz'),allow_pickle=False) as weights:
        ab={k:(torch.tensor(weights[k+'A']),torch.tensor(weights[k+'B'])) for k in ('q_proj','v_proj')}
    with torch.no_grad():
        x,idx=route.features(requests)
        w=route.layer(29)
        w['norm']=route.load('norm')
        w['labels']=route.load('embed_tokens',route.choices)
        return [TOOLS[i] for i in route.last(x,idx,w,ab).argmax(-1).tolist()]

def select(requests,lexicon):
    routes=[]
    pending=[]
    for request in requests:
        label,hits=predict_rule(request,lexicon)
        if label==DEFER:
            pending.append(len(routes))
        routes.append(dict(request=request,tool=label,via='rule' if label!=DEFER else 'lora',hits=hits))
    if pending:
        answers=frozen_lora([requests[i] for i in pending])
        if len(answers)!=len(pending):
            raise RuntimeError('Router output length mismatch')
        for i,tool in zip(pending,answers):
            routes[i]['tool']=tool
    return routes

def main():
    spec=json.loads((ROOT/'robust_cases.json').read_text(encoding='utf8'))
    if sys.argv[1:]==['--audit']:
        rows=[r for r in spec['rows'] if r['arm']=='numbered']
        routes=select([r['request'] for r in rows],spec['rules'])
        # The previous full comparison is read only after inference for consistency checks.
        earlier=[r for r in json.loads((ROOT/'robust_predictions.json').read_text(encoding='utf8')) if r['arm']=='numbered']
        if [(r['request'],r['tool']) for r in routes]!=[(r['request'],r['hybrid']) for r in earlier]:
            raise RuntimeError('Audit and full comparison disagree')
        summary=dict(n=len(routes),model_requests=sum(r['via']=='lora' for r in routes),
                     rule_requests=sum(r['via']=='rule' for r in routes),
                     correct=sum(r['tool']==d['gold'] for r,d in zip(routes,rows)),
                     batch_mode='Only ambiguous requests were scored in the model batch.')
        (ROOT/'hybrid_audit.json').write_text(json.dumps(dict(summary=summary,decisions=routes),indent=2),encoding='utf8')
        print(summary)
    elif sys.argv[1:]:
        print(json.dumps(select([' '.join(sys.argv[1:])],spec['rules'])[0],indent=2))
    else:
        sys.exit('Usage: python hybrid_route.py "Search logs for WRITE_73." or python hybrid_route.py --audit')
if __name__=='__main__':main()
