"""Business checks for checkpoint replay and evidence fidelity, independent of GEPA scoring."""
import tempfile,sqlite3,json,sys
from harness import Work,Harness,ROOT,export,route_tool
R=ROOT/'results'
def read(fname):return (R/fname).read_text(encoding='utf8')
def verify():
    doc=read('SKILL.md')
    w=Work(read('sample.log'),read('sample_source.py'))
    case=json.loads(read('example.json'))
    h=Harness(w)
    expected=case['expected']
    req=case['request']
    assert len(w.log.lines)==20000 and expected['event']==10001
    assert w.log.search(req['key'])[-1]['line']==10001
    assert 'ERROR' in w.log.read(10001,0)[0]['text']
    complete=h.run(req,doc)
    assert complete['answer']==expected and complete['frame']==10007
    count=len(complete['seen'])
    with tempfile.TemporaryDirectory() as temp:
        p=temp+'/db'
        for pause in range(1,count):
            with sqlite3.connect(p) as conn:
                s=Harness(w,conn).run(req,doc,str(pause),pause=pause)
                assert s['next']
            conn.close()
            with sqlite3.connect(p) as conn:
                calls=[]
                class CountingWork:
                    fingerprint=w.fingerprint
                    def call(self,tool,args):
                        calls.append(tool);return w.call(tool,args)
                hh=Harness(CountingWork(),conn)
                assert hh.run(req,doc,str(pause))==complete
                assert hh.run(req,doc,str(pause))==complete and len(calls)==count-pause
                try:hh.run(dict(req,trace='new'),doc,str(pause))
                except ValueError:pass
                else:raise AssertionError('Did not reject stale replay')
            conn.close()
    assert h.run(req,doc,limit=1)['issue']=='budget'
    cycled=Work('ERROR trace=abc code=retry\nDEBUG trace=abc frame=f','def f():\n    return f()\n')
    assert Harness(cycled).run(dict(trace='abc',key='retry'),doc)['issue']=='loop'
    pairs=json.loads(read('test.json'))
    metrics=json.loads(read('summary.json'))
    for x in ['seed','evolved']:
        assert sum(pair[x]['answer']==pair['expected'] for pair in pairs)==metrics[x]['ok']
    report=dict(log_lines=len(w.log.lines),event=10001,frame=10007,terminal=expected['symbol'],tools=count,
                successful_resumes=count-1,checked=['checkpoint_reopen','no_repeated_tool','version_mismatch','budget','loop','test_recount'])
    export(R/'checks.json',report);print(report)
    if len(sys.argv)>1:
        # Separately verify the first-action router. Arguments are supplied as typed fields.
        routed=[]
        for request,arg in [('Search logs for WRITE_73.',req['key']),('Read lines 10000 to 10004.','10001'),('Find the definition of check_test_02.',expected['symbol'])]:
            obj=route_tool(w,request,arg,sys.argv[1])
            print(request,obj['tool'],bool(obj['result']))
            routed.append(dict(request=request,argument=arg,**obj))
        export(R/'live-routing.json',routed)
        mixed=route_tool(w,'Search logs for WRITE_73.',req['key'],sys.argv[1],hybrid=True)
        assert mixed['tool']=='search_log' and any(a['line']==10001 for a in mixed['result'])
        export(R/'hybrid-replay.json',mixed)
if __name__=='__main__':verify()
