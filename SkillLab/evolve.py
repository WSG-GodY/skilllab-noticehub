"""Offline GEPA adapter. No LLM or network for mutations. Test labels never enter optimize()."""
from harness import ROOT,Harness,Work,SEED,parse,skill,export,Counter,json,sqlite3,Path
import gepa
import random,io,contextlib
out=ROOT/'results'
out.mkdir(exist_ok=True)
def fixtures(split,n,seed):
    rng=random.Random(seed)
    rows=[]
    for i in range(n):
        name=split+'_'+str(i).zfill(2)
        tag='t'+str(rng.randint(1000,9999))
        key=rng.choice(['QUEUE','SYNC','WRITE','FETCH'])+'_'+str(20+seed%100+i)
        terminal='check_'+name
        depth=rng.choice([0,0,1,2,3])
        distance=rng.choice([1,1,2,4,7,10])
        # Held-out scenarios include two shifts: a more distant frame and a dynamic call.
        if split=='test' and i==0:distance=19
        dynamic=split=='test' and i==1
        if dynamic:depth=1
        size=20000 if split=='test' and i==2 else rng.randint(250,600)
        pos=10001 if size==20000 else rng.randint(95,size-65)
        if size==20000:distance=6;depth=2
        log=['INFO heartbeat worker='+str(j%13) for j in range(size)]
        if i%4 in [1,3]:
            log[pos-70]='ERROR trace=another code='+key
            log[pos-69]='DEBUG trace=another frame=other'
        if i%4 in [2,3]:
            log[pos-39]='WARN trace='+tag+' code='+key
            log[pos-38]='DEBUG trace='+tag+' frame=other'
        log[pos-1]='ERROR trace='+tag+' code='+key
        log[pos+distance-1]='DEBUG trace='+tag+' frame='+(('stage0_'+name) if depth else terminal)
        funcs=['def other():\n    return False\n']
        for d in range(depth):
            nxt='stage'+str(d+1)+'_'+name if d+1<depth else terminal
            call='callbacks[0]()' if dynamic else nxt+'()'
            funcs.append('def stage'+str(d)+'_'+name+'():\n    return '+call+'\n')
        src='\n'.join(funcs)+'\n'
        truth=dict(event=pos,frame=pos+distance,symbol=terminal,source_line=src.count('\n')+1)
        src+='def '+terminal+'():\n    raise ValueError("'+key+'")\n'
        if dynamic:src+='\ncallbacks = ['+terminal+']\n'
        text='\n'.join(log)
        if size==20000:
            (out/'sample.log').write_text(text,encoding='utf8')
            (out/'sample_source.py').write_text(src,encoding='utf8')
        rows.append(dict(id=name,work=Work(text,src),req=dict(key=key,trace=tag),truth=truth))
    return rows

def trial(row,doc):
    h=Harness(row['work'])
    s=h.run(row['req'],doc)
    ok=s['answer']==row['truth']
    first=s['history'][0]['result']
    picked=next((a for a in first if a['line']==s.get('event')),None)
    if picked and 'trace='+row['req']['trace'] not in picked['text'].split():issue='wrong_trace'
    elif picked and 'ERROR' not in picked['text'].split():issue='wrong_level'
    elif s['issue']:issue=s['issue']
    elif not ok:issue='wrong_symbol'
    else:issue='ok'
    return dict(id=row['id'],ok=int(ok),calls=len(s['history']),errors=int(bool(s['issue'])),tokens=s['cost'],issue=issue,answer=s['answer'])

def metrics(records):
    return dict(n=len(records),**{k:sum(x[k] for x in records) for k in ('ok','calls','errors','tokens')},reasons=dict(Counter(x['issue'] for x in records)))
class Adapter:
    def __init__(self):self.proposed=[]
    def evaluate(self,batch,candidate,capture_traces=False):
        rr=[trial(d,candidate['SKILL.md']) for d in batch]
        objectives=[dict(success=r['ok'],calls=-r['calls'],errors=-r['errors'],tokens=-r['tokens']) for r in rr]
        credit={'wrong_trace':0, 'wrong_level':.05,'frame_missing':.2,'wrong_symbol':.5,'ok':1}
        scores=[credit.get(r['issue'],0)-r['calls']*.002-r['tokens']*.00001-r['errors']*.005 for r in rr]
        return gepa.EvaluationBatch(outputs=rr,scores=scores,trajectories=rr if capture_traces else None,objective_scores=objectives)
    def make_reflective_dataset(self,candidate,eval_batch,components_to_update):
        return {'SKILL.md':eval_batch.trajectories}
    def propose_new_texts(self,candidate,reflective_dataset,components_to_update):
        cfg=parse(candidate['SKILL.md'])
        causes=Counter(x['issue'] for x in reflective_dataset['SKILL.md'])
        moves={'wrong_trace':('match_trace',True),'wrong_level':('only_error',True),'frame_missing':('radius',min(24,cfg['radius']*2)),'wrong_symbol':('follow',True)}
        edits=[(cause,moves[cause]) for cause,count in causes.most_common() if cause in moves and cfg[moves[cause][0]]!=moves[cause][1]]
        if not cfg['compact']:edits.append(('reduce_window',('compact',True)))
        # Choose an unexplored single edit, using trace frequency for order.
        for cause,(var,setting) in edits:
            proposed={**cfg,var:setting}
            if any(e['to']==proposed for e in self.proposed):continue
            self.proposed.append(dict(reason=cause,from_spec=cfg,to=proposed,feedback=dict(causes)))
            return {'SKILL.md':skill(proposed)}
        return candidate.copy()
def front(records):
    def score(r):return (-r['ok'],r['calls'],r['errors'],r['tokens'])
    def dominates(a,b):return all(x<=y for x,y in zip(a,b)) and a!=b
    return [i for i,v in enumerate(records) if not any(dominates(score(p),score(v)) for p in records)]
def run():
    train=fixtures('train',24,527)
    val=fixtures('validation',12,710)
    engine=Adapter()
    logs=io.StringIO()
    with contextlib.redirect_stdout(logs):
        res=gepa.optimize(seed_candidate={'SKILL.md':skill(SEED)},trainset=train,valset=val,adapter=engine,seed=14,
            frontier_type='objective',candidate_selection_strategy='pareto',reflection_minibatch_size=24,
            max_metric_calls=4000,skip_perfect_score=False,raise_on_exception=True)
    (out/'gepa.log').write_text(logs.getvalue(),encoding='utf8')
    candidates=[a['SKILL.md'] for a in res.candidates]
    def assess(data,c):return metrics([trial(d,c) for d in data])
    valrows=[assess(val,c) for c in candidates]
    ids=front(valrows)
    # Priority: don't lose any passed validation case; cap cost. Success takes precedence within the Pareto set.
    passed={r['id'] for r in (trial(d,candidates[0]) for d in val) if r['ok']}
    viable=[i for i in ids if valrows[i]['tokens']<=len(val)*1600 and valrows[i]['calls']<=len(val)*7 and passed.issubset({f['id'] for f in (trial(d,candidates[i]) for d in val) if f['ok']})]
    if not viable:viable=[0]
    best=min(viable,key=lambda i:(-valrows[i]['ok'],valrows[i]['errors'],valrows[i]['tokens'],valrows[i]['calls']))
    chosen=candidates[best]
    for fname,doc in [('SKILL.md',chosen),('seed.md',candidates[0])]:
        (out/fname).write_text(doc,encoding='utf8')
    export(out/'validation.json',dict(edits=engine.proposed,candidates=[dict(id=i,spec=parse(doc),parents=res.parents[i],result=valrows[i]) for i,doc in enumerate(candidates)],pareto=ids,selected=best))
    test=fixtures('test',30,93751)
    paired=[dict(id=r['id'],request=r['req'],expected=r['truth'],seed=trial(r,candidates[0]),evolved=trial(r,chosen)) for r in test]
    export(out/'test.json',paired)
    summary=dict(scope='synthetic Python log + source incidents, rule-based GEPA proposals, held out after selection',
                 train=len(train),validation=len(val),test=len(test),candidates=len(candidates),proposals=len(engine.proposed),selected=best,pareto=ids,
                 metric_calls=res.total_metric_calls,seed=assess(test,candidates[0]),evolved=assess(test,chosen))
    ablations={}
    for k,v in SEED.items():
        ablations[k]=assess(test,skill({**parse(chosen),k:v}))
    summary['ablation']=ablations
    export(out/'summary.json',summary)
    for k in ('candidates','selected','seed','evolved'):print(k,summary[k])
    print(parse(chosen))
    example=test[2]
    with sqlite3.connect(':memory:') as db:
        h=Harness(example['work'],db)
        h.run(example['req'],chosen,pause=2)
        state=h.run(example['req'],chosen)
        export(out/'example.json',dict(request=example['req'],expected=example['truth'],run=state))
if __name__=='__main__':run()
