"""Run real Java/H2/Quartz tests with a local mock HTTP review endpoint. Python 3.7+."""
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.request import Request,build_opener,ProxyHandler
from urllib.error import HTTPError,URLError
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import os, sys, tempfile, time, json, subprocess, re, threading, socket
ROOT=Path(__file__).resolve().parent
os.chdir(str(ROOT))
if not __debug__:raise RuntimeError("Do not use optimized Python for verification")
(ROOT/"build").mkdir(exist_ok=True)
subprocess.run(["javac","-parameters","--release","17","-encoding","UTF-8","-cp","lib/*","-d","build",
                "src/cn/notice/Hub.java"],check=True)
props=subprocess.check_output(["java","-XshowSettings:properties","-version"],stderr=subprocess.STDOUT)
home=Path(re.search(rb'java\.home = (.*)',props).group(1).strip().decode('mbcs' if os.name=='nt' else 'utf-8'))
jvm=home/"bin"/("java.exe" if os.name=='nt' else "java")

calls=[]
slow=threading.Event()
received3=threading.Event()
class AgentStub(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_POST(self):
        assert self.path=='/api/reviews'
        calls.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
        if len(calls)==3: received3.set()
        if not slow.is_set(): slow.wait(8)
        try:
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.end_headers()
            self.wfile.write(b'{"id":"fixture","program":"seed","status":"eligible"}')
        except OSError: pass

stub=ThreadingHTTPServer(('127.0.0.1',0),AgentStub)
threading.Thread(target=stub.serve_forever,daemon=True).start()
opener=build_opener(ProxyHandler({}))
proc=None
def req(path,data=None):
    req=Request(base+path,data=None if data is None else json.dumps(data).encode(),
                headers={'Content-Type':'application/json'})
    try:
        with opener.open(req,timeout=12) as r:return r.status,json.loads(r.read())
    except HTTPError as e:
        return e.code,json.loads(e.read())
def wait(fn,timeout=20):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if proc.poll() is not None: raise RuntimeError("Java startup failed: inspect verify.log")
        try:
            value=fn()
            if value:return value
        except URLError:pass
        time.sleep(.08)
    raise TimeoutError('expected state was not reached')
def stop():
    if proc and proc.poll() is None:
        proc.kill()
        proc.wait(timeout=12)
def start(db,interval,failures):
    global proc,base
    with socket.socket() as s:
        s.bind(('127.0.0.1',0))
        port=s.getsockname()[1]
    base='http://127.0.0.1:'+str(port)
    args=[str(jvm),'-Dfile.encoding=UTF-8','-cp','build'+os.pathsep+'lib/*','cn.notice.Hub',
         '--server.port='+str(port),'--hub.db='+str(db),'--hub.tick='+str(interval),
         '--hub.fail-first='+str(failures),'--hub.timeout=3200',
         '--hub.review-url=http://127.0.0.1:'+str(stub.server_port)+'/api/reviews']
    proc=subprocess.Popen(args,stdout=log,stderr=log)
    wait(lambda:req('/health')[1]['ok'],timeout=120)

def publish(rev=1,date='2027-03-01'):
    return req('/api/notices',{'program':'seed','version':rev,'deadline':date,'title':'种子项目'})
def sub(user,program='seed'):
    assert req('/api/subscriptions',dict(user=user,program=program))[0]==200
def inbox(user):return req('/api/inbox/'+user)[1]['items']
def drained():return req('/health')[1]['pending']==0

stats={'scope':'Loopback test with real Spring Boot, Quartz and H2, simulated Python HTTP endpoint.'}
with tempfile.TemporaryDirectory(prefix='hub_check_') as tmp, (ROOT/'verify.log').open('wb') as log:
    db=Path(tmp)/'test'
    try:
        start(db,120000,0) # Deliberately delay the first dispatch to force the recovery path.
        for user in ['alice','bob','cathy','alice']:sub(user)
        sub('other','joint')
        with ThreadPoolExecutor(max_workers=12) as clients:
            results=list(clients.map(lambda _:publish(),range(120)))
        counts=Counter(status for status,data in results)
        assert counts=={200:119,201:1}, counts
        assert sum(r['enqueued'] for _,r in results)==3
        sub('late')
        assert not inbox('alice') and req('/health')[1]['pending']==3
        assert publish(1,'2027-03-09')[0]==409
        stats.update(concurrent_clients=12,same_version_requests=120,versions_created=counts[201],duplicates=counts[200],
                     subscriptions_at_publish=3,enqueued=3,same_version_different_content=409)
        stop()
        start(db,150,2) # Inject two exceptions after inbox writes and before commit.
        wait(drained)
        tries={}
        for name in ['alice','bob','cathy']:
            rows=inbox(name)
            assert len(rows)==1 and rows[0]['version']==1
            tries[name]=rows[0]['attempts']
        assert sorted(tries.values())==[1,2,2],tries
        assert not inbox('late') and not inbox('other')
        stats.update(recovered_after_jvm_kill=3,rolled_back_deliveries=2,
                     attempts_by_recipient=tries,late_subscriber_received_history=False,unrelated_notifications=0)
        assert publish(2)==(201,dict(status='unchanged',enqueued=0))
        assert publish(1)[0]==409
        assert publish(3,'2027-03-09')[1]['enqueued']==4
        wait(drained)
        for user in ['alice','bob','cathy','late']:
            rows=inbox(user)
            assert [r['version'] for r in rows]==([3] if user=='late' else [3,1])
            assert rows[0]['previousDeadline']=='2027-03-01' and rows[0]['deadline']=='2027-03-09'
        stats.update(identical_content_new_version_queued=0,stale_version=409,deadline_diff_delivered=4)
        assert not calls
        profile={'program':'seed','profile':{'degree':'硕士','year':2,'hasGrant':False}}
        with ThreadPoolExecutor(max_workers=3) as clients:
            busy=[clients.submit(req,'/api/reviews',profile) for _ in range(3)]
            assert received3.wait(6)
            assert req('/api/reviews',profile)[0]==429
            assert publish(4,'2027-03-11')[1]['enqueued']==4
            wait(drained)
            assert all(not x.done() for x in busy)
            assert inbox('alice')[0]['version']==4
            assert all(x.result()[0]==503 for x in busy)
        slow.set()
        assert req('/api/reviews',profile)==(200,dict(id='fixture',program='seed',status='eligible'))
        assert len(calls)==4 and all(c==profile for c in calls)
        assert not inbox('other')
        stats.update(review_slots=3,review_saturated=429,timeout_http=503,explicit_retry_http=200,
                     notices_delivered_while_reviews_blocked=4)
        # Use a separate series. The first five real inbox writes must all roll back.
        status,key=req('/api/delivery/drill',{'user':'demo'})
        assert status==201 and key['round']==0
        assert req('/api/delivery/drill',{'user':'demo'})[0]==409
        def delivery():
            return next(d for d in req('/api/delivery')[1] if d['user']=='demo')
        def redrive(k):
            return req('/api/delivery/redrive',k)
        def race(k):
            # 12 simultaneous workers, two copies each, all on the same failed generation.
            barrier=threading.Barrier(12)
            def pair(i):
                barrier.wait(timeout=12)
                return [redrive(k)[0] for _ in range(2)]
            with ThreadPoolExecutor(max_workers=12) as clients:
                counts=Counter(code for result in clients.map(pair,range(12)) for code in result)
            assert counts=={202:1,409:23},counts
            return counts
        assert redrive(key)[0]==409
        wait(lambda:delivery()['state']=='DEAD')
        dead=delivery()
        assert not inbox('demo') and dead['attempts']==5 and dead['reason']=='SIMULATED_ROLLBACK',dead
        first=race(key)
        wait(lambda:delivery()['state']=='DONE')
        assert delivery()['round']==1 and delivery()['attempts']==6 and len(inbox('demo'))==1
        assert redrive(key)[0]==409
        stats.update(dead_after_attempts=5,dead_inbox_rows=0,redrive_clients=12,redrive_requests=sum(first.values()),
                     redrive_accepted=first[202],redrive_conflicts=first[409],redrive_inbox_rows=1,
                     total_attempts_after_recovery=delivery()['attempts'])
        # Force a second dead cycle and replay the old request. A check of state alone would admit it.
        stop()
        start(db,150,5)
        status,newkey=req('/api/delivery/drill',{'user':'stale_demo'})
        assert status==201
        def newest():
            return next(d for d in req('/api/delivery')[1] if d['user']=='stale_demo')
        wait(lambda:newest()['state']=='DEAD')
        assert redrive(newkey)[0]==202
        wait(lambda:newest()['state']=='DEAD' and newest()['round']==1)
        assert newest()['attempts']==10 and not inbox('stale_demo')
        assert redrive(newkey)[0]==409 and newest()['state']=='DEAD'
        assert redrive(dict(newkey,round=1))[0]==202
        wait(lambda:newest()['state']=='DONE')
        assert newest()['round']==2 and newest()['attempts']==11
        assert len(inbox('stale_demo'))==1 and len(inbox('demo'))==1
        stats.update(repeated_dead_cycles=2,stale_redrive_http=409,redrive_after_two_failures_inbox_rows=1)
        print(json.dumps(stats,indent=2))
        (ROOT/'test-report.json').write_text(json.dumps(stats,indent=2)+'\n',encoding='utf-8')
    finally:
        slow.set()
        stop()
        stub.shutdown()
        stub.server_close()
