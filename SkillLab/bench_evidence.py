"""Paired offline check of three return modes and fixed-window ablation."""
from investigator import *
from incidents import cases
from harness import export
import tempfile,concurrent.futures
def main():
    pairs=[]
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/'test.db'
        service=Store(path)
        for c in cases().values():
            row=dict(case=c.id,title=c.title,lines=len(c.rows),expected=c.truth)
            for mode in ('full','truncate','archive','fixed'):
                s=service.start(c.meta(),c.rows,'archive' if mode=='fixed' else mode,force_once=(mode=='fixed'))
                answer=s['result']
                correct=all(answer[k]==v for k,v in c.truth.items()) if answer and c.truth else False
                row[mode]=dict(correct=correct,prediction=answer,tokens=s['tokens'],calls=s['calls'],status=s['status'])
            pairs.append(row)
        c=cases()['manifest']
        s=service.start(c.meta(),c.rows,pause=True)
        assert s['status']=='paused'
        service=Store(path)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            results=list(pool.map(service.resume,[s['id']]*8))
        assert all(r==results[0] for r in results)
        assert results[0]['status']=='done' and results[0]['calls']==3
        assert service.evidence(s['id'],10001)['excerpt'][6]['text']==c.rows[10000]
        with closing(service.connect()) as db:
            artifacts=db.execute('select count(*) from artifacts').fetchone()[0]
            assert artifacts==len(pairs)
        export(ROOT/'results/incident-demo.json',results[0])
    pos=[r for r in pairs if r['expected']]
    neg=[r for r in pairs if not r['expected']]
    report=dict(scope='Controlled Python exceptions embedded in synthetic build logs; final frame scored against Python traceback, no generator LLM.',n=len(pos),negative=len(neg),chars_per_result=CAP,
        full_frames=['file','function','line','exception'],repeated_resume=8)
    for mode in ('full','truncate','archive','fixed'):
        report[mode]=dict(correct=sum(r[mode]['correct'] for r in pos),calls=sum(r[mode]['calls'] for r in pos),
                        tokens=sum(r[mode]['tokens'] for r in pos),
                        refused=sum(r[mode]['status']=='insufficient' for r in neg),
                        failures=[r['case'] for r in pos if not r[mode]['correct']])
    assert report['archive']['refused']==len(neg)
    export(ROOT/'results/evidence.json',report)
    export(ROOT/'results/evidence-cases.json',pairs)
    print(report)
if __name__=='__main__':main()
