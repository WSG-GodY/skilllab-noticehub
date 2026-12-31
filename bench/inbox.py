"""Read benchmark for the local demo. Only a newly launched JVM and private H2 file are used."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, date
from http.client import HTTPConnection
from pathlib import Path
from time import perf_counter_ns as now,monotonic,sleep
import csv,json,os,sys,math,platform,re,socket,subprocess,tempfile,threading
HERE=Path(__file__).resolve().parent
HUB=HERE.parent/'NoticeHub'
if not __debug__:raise RuntimeError('Assertions are required')
HOST='127.0.0.1'
N=16;SECONDS=20;ROUNDS=3;WARMUP=150
TOPICS=['seed','innovation','joint']
USERS={f'bench{t:02d}_{i:02d}':topic for t,topic in enumerate(TOPICS) for i in range(8)}
VERSIONS=50
if sys.argv[1:] not in ([],['--full']): raise SystemExit('Usage: python inbox.py [--full]')
PAGE_SIZE=50 if '--full' in sys.argv else 10
QUERY='' if PAGE_SIZE==VERSIONS else '?limit='+str(PAGE_SIZE)
def notice(topic,v):
    return dict(program=topic,version=v,title='科研项目申报通知 '+topic+' 第'+str(v)+'版',
                deadline=str(date(2027,3,1)+timedelta(days=v)))
def hit(c,path,payload=None,code=200):
    body=json.dumps(payload,ensure_ascii=False).encode('utf8') if payload else None
    t=now()
    c.request('GET' if body is None else 'POST',path,body,{'Content-Type':'application/json'})
    resp=c.getresponse();raw=resp.read()
    elapsed=now()-t
    assert resp.status==code,(path,resp.status,raw[:100])
    return json.loads(raw),elapsed
def connection():return HTTPConnection(HOST,port,timeout=20)
def check_inbox(c,user):
    reply,ns=hit(c,'/api/inbox/'+user+QUERY)
    assert reply['user']==user and reply['items']==expected[USERS[user]][:PAGE_SIZE],user
    if QUERY:
        assert reply['nextCursor'] and int(reply['snapshot'])>0
    return ns
def publish(topic):
    with closing(connection()) as c:
        for v in range(1,VERSIONS+1):
            result,_=hit(c,'/api/notices',notice(topic,v),201)
            assert result=={'status':'published','enqueued':8}
def percentile(seq,q):return sorted(seq)[math.ceil(len(seq)*q)-1]/1e6
def stats(values,seconds):
    return dict(requests=len(values),seconds=round(seconds,6),req_s=round(len(values)/seconds,2),
                p50_ms=round(percentile(values,.50),3),p95_ms=round(percentile(values,.95),3),
                p99_ms=round(percentile(values,.99),3),bad=0)
def trial(count,clients):
    boundary=[]
    gate=threading.Barrier(N,action=lambda:boundary.append(now()),timeout=45)
    names=list(USERS)
    def worker(i):
        result=[]
        gate.wait()
        j=0
        while (j<count if count is not None else now()<boundary[0]+SECONDS*1_000_000_000):
            name=names[(i+N*j)%len(names)]
            result.append((i,j,name,check_inbox(clients[i],name)))
            j+=1
        return result,now()
    with ThreadPoolExecutor(N) as pool:chunks=list(pool.map(worker,range(N)))
    elapsed=(max(t for _,t in chunks)-boundary[0])/1e9
    return [r for a,_ in chunks for r in a],elapsed
def bench(proc):
    global expected
    for _ in range(1100):
        if proc.poll() is not None:raise RuntimeError('Java did not start')
        try:
            with closing(connection()) as c:
                if hit(c,'/health')[0]['ok']:break
        except (OSError,AssertionError):pass
        sleep(.12)
    else:raise TimeoutError('Java startup')
    with closing(connection()) as c:
        for u,p in USERS.items():hit(c,'/api/subscriptions',{'user':u,'program':p})
    print('已在临时库建立 24 位订阅者，准备通过发布接口投递 1,200 条站内信。',flush=True)
    with ThreadPoolExecutor(3) as pool:list(pool.map(publish,TOPICS))
    end=monotonic()+180
    with closing(connection()) as c:
        while monotonic()<end:
            health=hit(c,'/health')[0]
            assert health['dead']==0
            if health['pending']==0:break
            sleep(.18)
        else:raise TimeoutError('outbox did not drain')
    expected={p:[dict(**notice(p,v),previousDeadline=notice(p,v-1)['deadline'] if v>1 else '',attempts=1)
                 for v in range(VERSIONS,0,-1)] for p in TOPICS}
    with closing(connection()) as c:
        for user in USERS:check_inbox(c,user)
    clients=[connection() for _ in range(N)]
    allrows=[];seconds=0;rounds=[]
    try:
        trial(WARMUP,clients)
        for k in range(1,ROUNDS+1):
            rows,s=trial(None,clients);seconds+=s
            rounds.append(stats([r[3] for r in rows],s))
            allrows.extend((k,)+r for r in rows)
            print('第',k,'轮',rounds[-1],flush=True)
    finally:
        for c in clients:c.close()
    assert seconds>=ROUNDS*SECONDS and allrows
    return rounds,allrows,stats([r[-1] for r in allrows],seconds)
def main():
    global port
    where=HERE/('run-'+datetime.now().strftime('%Y%m%d-%H%M%S'));where.mkdir()
    version=subprocess.check_output(['java','-XshowSettings:properties','-version'],stderr=subprocess.STDOUT)
    home=Path(re.search(rb'java\.home = (.*)',version).group(1).strip().decode('mbcs' if os.name=='nt' else 'utf8'))
    exe=home/'bin'/('java.exe' if os.name=='nt' else 'java')
    with tempfile.TemporaryDirectory(prefix='bench_',dir=where) as folder, (where/'service.log').open('wb') as log:
        folder=Path(folder)
        subprocess.run(['javac','-parameters','--release','17','-encoding','UTF-8','-cp','lib/*','-d',str(folder),'src/cn/notice/Hub.java'],cwd=HUB,check=True)
        with socket.socket() as sock:
            sock.bind((HOST,0));port=sock.getsockname()[1]
        proc=subprocess.Popen([str(exe),'-Xmx320m','-Dfile.encoding=UTF-8','-cp',str(folder)+os.pathsep+'lib/*','cn.notice.Hub',
          '--server.port='+str(port),'--hub.db='+str(folder/'bench')],cwd=HUB,stdout=log,stderr=subprocess.STDOUT)
        try:rounds,rows,pooled=bench(proc)
        finally:
            if proc.poll() is None:proc.terminate()
            proc.wait(timeout=20)
    out=dict(measured=datetime.now().astimezone().isoformat(),endpoint='GET /api/inbox/{user}'+QUERY,network='127.0.0.1 HTTP/1.1 keep-alive',
        host=platform.platform(),java=re.search(rb'java\.version = (.*)',version).group(1).strip().decode(),
        client=sys.version.split()[0],db='file-backed H2, WRITE_DELAY=0',concurrency=N,warmup=N*WARMUP,
        subscribers=len(USERS),topic_count=len(TOPICS),notices=VERSIONS*len(TOPICS),deliveries=VERSIONS*len(USERS),
        items_per_response=PAGE_SIZE,rounds=rounds,measured_seconds_per_round=SECONDS,aggregate=pooled,
        method='Sequential requests per connection, 3 rounds. Percentiles nearest rank on all measured client intervals to full response body. Each body validated. req/s includes validation time, excludes warmup and seeding.')
    with (where/'requests.csv').open('w',newline='',encoding='utf8') as f:
        w=csv.writer(f);w.writerow(['round','worker','seq','user','latency_ns']);w.writerows(rows)
    (where/'report.json').write_text(json.dumps(out,indent=2),encoding='utf8')
    print('合并统计',pooled,flush=True);print('输出',where,flush=True)
if __name__=='__main__':main()
