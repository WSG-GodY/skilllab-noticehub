"""Paired, crossed stress test for the existing frozen tool selector, no parameter updates.
Run with python -B robust_eval.py. --prepare freezes the inputs only.
"""
from collections import Counter, defaultdict
from pathlib import Path
import hashlib
import json
import re
import sys

ROOT = Path(__file__).resolve().parent
TOOLS = ('search_log', 'read_lines', 'lookup_symbol')
DEFER = 'confirm'
# Keep identifiers disjoint from both previously seen examples and the failure that
# motivated this audit. Numbered names have a non-numbered counterfactual twin.
ENTITIES = [('cache_gate', 184, 4129), ('FLUSH_PACKET', 36, 2917), ('emit_state', 529, 6091)]
# All three requests within each template use the SAME entity. In the last three
# templates every tool also sees the same unrelated or relevant line reference.
FAMILIES = {
    'explicit': [
        'Search the service logs for the exact string {s}.',
        'For the {s} incident, read log line {n} in context.',
        'Locate the Python definition of the function {s}.'],
    'question': [
        'How often was {s} printed to the terminal?',
        'What did the job print near row {n} during {s}?',
        'Which source module contains the body of {s}?'],
    'terse': [
        'All console hits for {s}, please.',
        '{s} run, five lines centered on {n}.',
        '{s} declaration in the repo, please.'],
    'distractor': [
        'Line {n} names {s}. Find every other occurrence in the logs.',
        'Line {n} names {s}. Give me the raw lines immediately below it.',
        'Line {n} names {s}. Open the function that implements it.'],
    'negation': [
        'Do not open the function {s} or jump to line {n}. Look for that name across all logs.',
        'Do not search for {s}. I only need the text surrounding log line {n}.',
        'Do not read line {n} of the log. Take me to the implementation of {s}.'],
    'implicit': [
        'The build first mentions {s} at record {n}. I need all mentions across the entire output.',
        'The build mentions {s}. I only need the three entries adjacent to record {n}.',
        'The build mentions {s} at record {n}. Where in the codebase is this routine written?']
}

def raw_json(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2).encode('utf8')+b'\n'

def save(name,data):
    (ROOT/name).write_bytes(raw_json(data))

def sha256(b):
    return hashlib.sha256(b).hexdigest()

def words(text):
    # Count identifier tokens as one, never decompose IDs into training-word cues.
    return set(re.findall(r'[a-z_][a-z0-9_]*',text.lower()))

def training_lexicon(train):
    support=defaultdict(set)
    for r in train:
        for w in words(r['request']):
            support[w].add(r['tool'])
    return {tool:sorted(w for w,labels in support.items() if labels=={tool}) for tool in TOOLS}

def predict_rule(text,lexicon):
    clues={k:sorted(words(text).intersection(v)) for k,v in lexicon.items()}
    hits={k:len(v) for k,v in clues.items()}
    winners=[k for k in TOOLS if hits[k]==max(hits.values())]
    # If no unique winner, ask for confirmation. The hybrid uses LoRA only here.
    return (winners[0] if len(winners)==1 else DEFER),clues

def prepare():
    orig=[json.loads(x) for x in (ROOT/'requests.jsonl').read_text(encoding='utf8').splitlines()]
    train=[r for r in orig if r['split']=='train']
    assert len(train)==90
    seen={r['request'] for r in orig}
    rows=[]
    for j,(ident,suffix,linenum) in enumerate(ENTITIES):
        for family,sentences in FAMILIES.items():
            for label,pattern in zip(TOOLS,sentences):
                for arm,name in [('control',ident),('numbered',ident+'_'+str(suffix))]:
                    question=pattern.format(s=name,n=linenum)
                    rows.append(dict(group=family+'-'+str(j),family=family,arm=arm,
                                     entity=name,request=question,gold=label))
    assert len(rows)==len(set(x['request'] for x in rows))==108
    assert not seen.intersection(r['request'] for r in rows)
    assert not any('WRITE_73' in r['request'] for r in rows)
    for arm in ('numbered','control'):
        assert Counter(r['gold'] for r in rows if r['arm']==arm)=={k:18 for k in TOOLS}
    return dict(rows=rows,rules=training_lexicon(train),train_sha256=sha256(raw_json(train)),
                rubric='Existing prompt. A/B/C restricted choice. Rule counts distinct train-only single-label cues. No unique winner => confirm. Hybrid uses LoRA exactly on confirmation cases. No tuning.')

def measure(rows,key):
    matrix=[[0]*4 for _ in range(3)]
    triplets=defaultdict(list)
    labels=TOOLS+(DEFER,)
    for row in rows:
        matrix[TOOLS.index(row['gold'])][labels.index(row[key])]+=1
        triplets[row['group']].append(row[key]==row['gold'])
    n=len(rows)
    predicted=n-sum(r[3] for r in matrix)
    correct=sum(matrix[i][i] for i in range(3))
    f1=[2*matrix[i][i]/max(1,sum(matrix[i])+sum(row[i] for row in matrix)) for i in range(3)]
    return dict(n=n,correct=correct,wrong=predicted-correct,confirm=n-predicted,coverage=round(predicted/n,4),
                accuracy=round(correct/n,4),conditional_accuracy=round(correct/predicted,4) if predicted else None,
                macro_f1=round(sum(f1)/3,4),matrix=matrix,triplets=len(triplets),
                all_three_correct=sum(len(g)==3 and all(g) for g in triplets.values()))

def evaluate(spec):
    import route as model
    import numpy as np
    import torch
    assert tuple(model.tools)==TOOLS
    with np.load(str(ROOT/'adapter.npz'),allow_pickle=False) as d:
        adapter={k:(torch.tensor(d[k+'A']),torch.tensor(d[k+'B'])) for k in ('q_proj','v_proj')}
    weights_sha256=sha256(b''.join(x.contiguous().numpy().tobytes() for pair in adapter.values() for x in pair))
    rows=spec['rows']
    with torch.no_grad():
        w=model.layer(29)
        w['norm']=model.load('norm')
        w['labels']=model.load('embed_tokens',model.choices)
        for start in range(0,len(rows),36):
            chunk=rows[start:start+36]
            x,idx=model.features([r['request'] for r in chunk])
            before=model.last(x,idx,w).argmax(-1).tolist()
            after=model.last(x,idx,w,adapter).argmax(-1).tolist()
            for row,b,a in zip(chunk,before,after):
                guess,clues=predict_rule(row['request'],spec['rules'])
                row.update(base=TOOLS[b],lora=TOOLS[a],rule=guess,clues=clues,
                           hybrid=TOOLS[a] if guess==DEFER else guess)
            del x,idx
    report=dict(rubric=spec['rubric'],scope='Synthetic paired audit only, no real incidents. Separate from initial held-out score.',
                columns=list(TOOLS)+[DEFER],rows=list(TOOLS),adapter_tensor_sha256=weights_sha256,
                script_sha256=sha256(Path(__file__).read_bytes()),
                cases_sha256=sha256((ROOT/'robust_cases.json').read_bytes()),by_arm={},paired_changes={})
    for mode in ('control','numbered'):
        subset=[r for r in rows if r['arm']==mode]
        tables={method:measure(subset,method) for method in ('rule','base','lora','hybrid')}
        tables['hybrid_model_calls']=sum(r['rule']==DEFER for r in subset)
        tables['correct_by_style']={family:{m:sum(r['family']==family and r[m]==r['gold'] for r in subset)
                                           for m in ('rule','base','lora','hybrid')} for family in FAMILIES}
        report['by_arm'][mode]=tables
    for method in ('rule','base','lora','hybrid'):
        pairs=list(zip(rows[::2],rows[1::2]))
        assert all(x['group']==y['group'] and x['gold']==y['gold'] for x,y in pairs)
        report['paired_changes'][method]=dict(
            pairs=len(pairs),flips=sum(x[method]!=y[method] for x,y in pairs),
            lost=sum(x[method]==x['gold'] and y[method]!=y['gold'] for x,y in pairs),
            gained=sum(x[method]!=x['gold'] and y[method]==y['gold'] for x,y in pairs))
    save('robust_predictions.json',rows)
    save('robust_metrics.json',report)
    for arm,res in report['by_arm'].items():
        print(arm)
        for m in ('rule','base','lora','hybrid'):
            print(m,{k:v for k,v in res[m].items() if k not in ('matrix',)},res[m]['matrix'])
    print(report['paired_changes'])

if __name__=='__main__':
    spec=prepare()
    f=ROOT/'robust_cases.json'
    if not f.exists():
        save(f.name,spec)
    if f.read_text(encoding='utf8').encode('utf8')!=raw_json(spec):
        raise RuntimeError('Frozen evaluation set or training lexicon changed. Inspect robust_cases.json before proceeding.')
    print('Cases and rule SHA256:',sha256(f.read_bytes()))
    print('Script SHA256:',sha256(Path(__file__).read_bytes()))
    if '--prepare' not in sys.argv:
        evaluate(spec)
