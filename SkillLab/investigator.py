"""Evidence budgeting for read-only diagnosis. Uses the promoted Skill; no oracle is passed to the runner."""
from harness import ROOT,parse,tokenizer
from incremental import read_pages, PayloadLimit
from pathlib import Path
from functools import lru_cache
import hashlib,json,re,sqlite3,secrets,zlib
from contextlib import closing
CAP=4096
SKILL=(ROOT/'results/SKILL.md').read_text(encoding='utf8')
PARAMS=parse(SKILL)
VERSION='incident-v1-'+hashlib.sha256(SKILL.encode()).hexdigest()[:16]
MODES=('full','truncate','archive','incremental')
FRAME=re.compile(r'^\s*File "([^"]+)", line (\d+), in (\S+)\s*$')
ENDING=re.compile(r'^([a-zA-Z_][\w.]*):(?: |$)')
BUDGET=5

def pack(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def preview(rows,line,r=4):
    a=max(1,line-r);b=min(len(rows),line+r)
    return [{'n':i,'text':rows[i-1]} for i in range(a,b+1)]
def ident(s):return hashlib.sha256(s.encode()).hexdigest()
def receipt(s,name,detail,payload):
    if s['calls']>=BUDGET:raise ValueError('已达到工具调用上限')
    n=len(tokenizer.encode(payload).ids)
    s['calls']+=1;s['tokens']+=n
    s['steps'].append(dict(name=name,detail=detail+' · '+format(n,',')+' Token',tokens=n))

def event_indices(rows,trace,code):
    return [i for i,line in enumerate(rows,1) if line==f'ERROR trace={trace} code={code}']
def analyze(records,trace):
    prefix='trace='+trace+' '
    started=False;last=None
    for n,row in records:
        if not row.startswith(prefix):continue
        text=row[len(prefix):]
        if text.startswith('Traceback (most recent call last):'):
            started=True;last=None;continue
        if not started:continue
        if f:=FRAME.match(text):
            last=dict(file=f[1],function=f[3],line=int(f[2]),log_line=n)
        elif last and (m:=ENDING.match(text)):
            return {**last,'exception':m[1]}
    return None

def initial(meta,mode,uid):
    if mode not in MODES:raise ValueError('不支持该策略')
    return dict(id=uid,case=meta['id'],mode=mode,status='paused',calls=0,tokens=0,steps=[],result=None,excerpt=[],anchor=1,message='已保存日志快照，可以继续核对。',meta=meta,version=VERSION,seen=[])

def budget(s,rows):
    raw='\n'.join(rows);meta=s['meta'];mode=s['mode']
    s['digest']=ident(raw)
    n=len(rows);s['size']=len(raw)
    if mode in ('archive','incremental') and len(raw)>CAP:
        # The index is built by the producer before replacing its output, not by reading an oracle.
        matches=event_indices(rows,meta['trace'],meta['code'])
        s['hits']=matches[:2]
        synopsis=pack(dict(ref=s['digest'],lines=n,trace=meta['trace'],code=meta['code'],
                           matches=len(matches),locations=matches[:2]))
        receipt(s,'归档与索引',f'{n:,} 行原始日志已归档，摘要保留请求标识和错误行号',synopsis)
        s['archived']=True
    else:
        s['archived']=False
        if mode=='truncate' and len(raw)>CAP:
            half=(CAP-32)//2
            head=raw[:half].split('\n')[:-1];tail=raw[-half:].split('\n')[1:]
            pairs=list(enumerate(head,1))+list(enumerate(tail,n-len(tail)+1))
            body='\n'.join(head)+'\n... omitted ...\n'+'\n'.join(tail)
            receipt(s,'截取首尾',f'单次上限 {CAP} 字符，只保留两端的完整行',body)
        else:
            pairs=enumerate(rows,1);body=raw
            receipt(s,'完整读取',f'一次返回全部 {n:,} 行日志',body)
        # Only the bounded portion is available to the downstream selector.
        pairs=list(pairs)
        hits=[i for i,t in pairs if t==f"ERROR trace={meta['trace']} code={meta['code']}"]
        s['hits']=hits[:2]
        s['inline']=[] if len(hits)!=1 else [(i,t) for i,t in pairs if i>hits[0] and t.startswith('trace='+meta['trace']+' ')]
    s['anchor']=s['hits'][0] if s['hits'] else 1
    s['excerpt']=preview(rows,s['anchor'])

def finish(s,rows,force_once=False):
    if s['status']!='paused':return s
    if s['version']!=VERSION or ident('\n'.join(rows))!=s['digest']:
        raise ValueError('日志或 Skill 版本发生变化，请重新创建任务。')
    hits=s['hits'];meta=s['meta'];trace=meta['trace']
    issue='未找到完整的异常栈。请补充日志片段。'
    if len(hits)!=1:
        issue='可见内容中没有匹配的错误记录。' if not hits else '同一请求存在多个匹配的异常，需补充时间范围。'
    elif not s['archived']:
        s['result']=analyze(s.pop('inline'),trace)
    elif s['mode']=='incremental':
        try:
            pages=read_pages(rows,hits[0],trace,radius=PARAMS['radius'],
                             reads=1 if force_once else BUDGET-s['calls'],cap=CAP)
            for page in pages:
                receipt(s,'增量扩窗',f'新增第 {page.first} 至 {page.last} 行，保留同一请求的 {page.matches} 行',page.payload)
                s['result']=page.answer
        except PayloadLimit:
            issue='单批证据超过回传预算，请按事件进一步拆分。'
    else:
        start=hits[0];w=PARAMS['radius'];last=start
        while s['calls']<BUDGET and last<len(rows):
            stop=min(start+w,len(rows))
            records=[(i,rows[i-1]) for i in range(start+1,stop+1) if rows[i-1].startswith('trace='+trace+' ')]
            data=pack(records)
            if len(data)>CAP:
                issue='目标请求的栈帧过长，需要按事件进一步拆分。';break
            # Non-progress only when both requested range and observed content repeat.
            fingerprint=ident(pack([s['digest'],start,stop,ident(data)]))
            if fingerprint in s['seen']:
                issue='回查范围与结果均未变化，停止重复查询。';break
            s['seen'].append(fingerprint)
            receipt(s,'按行回查',f'核对第 {start+1} 至 {stop} 行，保留同一请求的 {len(records)} 行',data)
            s['result']=analyze(records,trace)
            if s['result'] or force_once:break
            last=stop;w*=2
    if s['result']:
        s.update(status='done',message='已定位到异常栈最内层的 Python 源码位置。')
        s['anchor']=s['result']['log_line']
    else:s.update(status='insufficient',message=issue)
    s['excerpt']=preview(rows,s['anchor'])
    return s

def public(s):
    return {k:s[k] for k in ('id','case','mode','status','calls','tokens','steps','result','excerpt','anchor','message')}
class Store:
    def __init__(self,path):
        self.path=Path(path)
        self.path.parent.mkdir(exist_ok=True,parents=True)
        with closing(self.connect()) as db,db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS artifacts(digest TEXT PRIMARY KEY, content BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, digest TEXT NOT NULL REFERENCES artifacts(digest),state TEXT NOT NULL);
            ''')
    def connect(self):
        db=sqlite3.connect(self.path,timeout=8)
        db.execute('PRAGMA foreign_keys=ON')
        return db
    def start(self,meta,rows,mode='archive',pause=False,force_once=False):
        uid=secrets.token_hex(10)
        s=initial(meta,mode,uid)
        budget(s,rows)
        if not pause:finish(s,rows,force_once)
        with closing(self.connect()) as db,db:
            db.execute('INSERT OR IGNORE INTO artifacts VALUES(?,?)',(s['digest'],zlib.compress('\n'.join(rows).encode())))
            db.execute('INSERT INTO tasks VALUES(?,?,?)',(uid,s['digest'],pack(s)))
        return public(s)
    def _get(self,db,uid):
        found=db.execute('SELECT t.state,a.content FROM tasks t JOIN artifacts a ON a.digest=t.digest WHERE t.id=?',(uid,)).fetchone()
        if not found:raise ValueError('任务不存在。')
        state=json.loads(found[0]);raw=zlib.decompress(found[1]).decode()
        if ident(raw)!=state['digest']:raise ValueError('原始日志校验失败。')
        return state,raw.split('\n')
    def resume(self,uid):
        with closing(self.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            s,rows=self._get(db,uid)
            if s['status']=='paused':
                finish(s,rows)
                db.execute('UPDATE tasks SET state=? WHERE id=?',(pack(s),uid))
            return public(s)
    def evidence(self,uid,n):
        with closing(self.connect()) as db:
            _,rows=self._get(db,uid)
            if not 1<=n<=len(rows):raise ValueError(f'请输入 1 到 {len(rows)} 之间的行号。')
            return dict(excerpt=preview(rows,n,6),anchor=n)
