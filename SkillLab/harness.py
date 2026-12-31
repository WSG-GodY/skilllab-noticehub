"""Bounded read-only agent for a log and a Python project. No shell, writes or network tools."""
import ast, json, re, sys, hashlib, sqlite3
from pathlib import Path
from functools import lru_cache
from collections import Counter, defaultdict
ROOT=Path(__file__).resolve().parent
if not (ROOT/'lora/model/tokenizer.json').is_file():
    raise SystemExit('Run python prepare_model.py to prepare tokenizer.json.')
from tokenizers import Tokenizer
tokenizer=Tokenizer.from_file(str(ROOT/'lora/model/tokenizer.json'))
@lru_cache(4096)
def tokens(s):return len(tokenizer.encode(s).ids)
def digest(s):return hashlib.sha256(s.encode()).hexdigest()
def export(path,data):
    Path(path).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')

class Evidence:
    """Summaries form a two-level index; original lines always retained."""
    def __init__(self,raw):
        self.lines=raw.splitlines()
        self.blocks=[];self.index=defaultdict(set)
        for start in range(0,len(self.lines),64):
            group=self.lines[start:start+64]
            block=len(self.blocks)
            self.blocks.append(dict(start=start+1,end=start+len(group),errors=sum('ERROR' in s for s in group)))
            for word in set(re.findall(r'[\w.-]+',' '.join(group))):
                self.index[word].add(block)
        self.top=[dict(children=list(range(i,min(i+16,len(self.blocks)))),errors=sum(a['errors'] for a in self.blocks[i:i+16])) for i in range(0,len(self.blocks),16)]
    def search(self,key):
        hits=[]
        for b in sorted(self.index.get(key,())):
            part=self.blocks[b]
            for i in range(part['start'],part['end']+1):
                text=self.lines[i-1]
                if key in re.findall(r'[\w.-]+',text):
                    hits.append(dict(line=i,text=text))
        return hits
    def read(self,n,radius):
        if n<1 or n>len(self.lines) or radius>24 or radius<0:raise ValueError('line bounds')
        return [{'line':i,'text':self.lines[i-1]} for i in range(max(1,n-radius),min(n+radius,len(self.lines))+1)]

class Symbols:
    def __init__(self,code):
        lines=code.splitlines();self.items=defaultdict(list)
        for node in ast.walk(ast.parse(code)):
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):
                self.items[node.name].append(dict(symbol=node.name,line=node.lineno,source='\n'.join(lines[node.lineno-1:node.end_lineno]),
                    calls=[k.func.id for k in ast.walk(node) if isinstance(k,ast.Call) and isinstance(k.func,ast.Name)]))
    def lookup(self,symbol):
        matches=self.items.get(symbol,[])
        return matches[0] if len(matches)==1 else {}

class Work:
    def __init__(self,log,code):
        self.log=Evidence(log);self.symbols=Symbols(code);self.fingerprint=digest(log+'\0'+code)
    def call(self,tool,args):
        if tool=='search_log':return self.log.search(**args)
        if tool=='read_lines':return self.log.read(**args)
        if tool=='lookup_symbol':return self.symbols.lookup(**args)
        raise ValueError('Tool not allowed')

SEED=dict(match_trace=True,only_error=False,radius=4,follow=False,compact=False)
def skill(spec):
    directions=['Use the event keyword to retrieve exact candidate lines.',
        'Require the requested trace identifier.' if spec['match_trace'] else 'Trust the first matching trace.',
        'Require ERROR severity.' if spec['only_error'] else 'Allow any severity.',
        'Read a radius of %d lines around the event.'%spec['radius'],
        'Follow local calls to a terminal raise.' if spec['follow'] else 'Stop at the first function.',
        'Return only matching frames, keeping their line references.' if spec['compact'] else 'Return the complete requested window.']
    return '# Trace an incident\n\n' + '\n'.join('- '+s for s in directions)+'\n\n~~~json\n'+json.dumps(spec,sort_keys=True)+'\n~~~\n'
def parse(text):
    s=json.loads(text.split('~~~json\n')[1].split('\n~~~')[0])
    if s.keys()!=SEED.keys() or type(s['radius'])!=int or not (1<=s['radius']<=24) or any(type(s[k])!=bool for k in SEED if k!='radius'):
        raise ValueError('Invalid skill')
    return s

class Harness:
    def __init__(self,work,db=None):
        self.work=work
        self.db=db
        if db:self.db.execute('CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, stamp TEXT, state TEXT)')
    def _save(self,sid,stamp,state):
        if self.db:
            with self.db:self.db.execute('INSERT OR REPLACE INTO runs VALUES (?,?,?)',(sid,stamp,json.dumps(state)))
    def run(self,req,doc,sid='transient',pause=0,limit=12):
        spec=parse(doc)
        stamp=digest(json.dumps(req,sort_keys=True)+doc+self.work.fingerprint)
        state=dict(next=['search_log',{'key':req['key']}],history=[],seen=[],cost=tokens(doc),issue='',answer=None)
        if self.db:
            row=self.db.execute('SELECT stamp,state FROM runs WHERE id=?',(sid,)).fetchone()
            if row:
                if stamp!=row[0]:raise ValueError('Workspace, request or Skill has changed')
                state=json.loads(row[1])
        while state['next']:
            tool,args=state['next']
            sig=json.dumps([tool,args],sort_keys=True)
            if sig in state['seen'] or len(state['seen'])>=limit:
                state.update(issue='loop' if sig in state['seen'] else 'budget',next=None)
                self._save(sid,stamp,state);break
            state['seen'].append(sig)
            result=self.work.call(tool,args)
            if tool=='read_lines' and spec['compact']:
                result=[r for r in result if 'frame=' in r['text'] and ('trace='+req['trace']) in r['text'].split()]
            state['history'].append(dict(tool=tool,args=args,result=result))
            state['cost']+=tokens(json.dumps(state['history'][-1],ensure_ascii=False))
            state['next']=None
            if tool=='search_log':
                def legal(hit):
                    parts=hit['text'].split()
                    return (not spec['match_trace'] or 'trace='+req['trace'] in parts) and (not spec['only_error'] or 'ERROR' in parts)
                hit=next((h for h in result if legal(h)),None)
                if not hit:state['issue']='no_hit'
                else:
                    state['event']=hit['line']
                    state['next']=['read_lines',dict(n=hit['line'],radius=spec['radius'])]
            elif tool=='read_lines':
                frames=[r for r in result if 'trace='+req['trace'] in r['text'].split() and 'frame=' in r['text']]
                if frames:
                    state['frame']=frames[0]['line']
                    symbol=frames[0]['text'].split('frame=')[1].split()[0]
                    state['next']=['lookup_symbol',dict(symbol=symbol)]
                else:state['issue']='frame_missing'
            elif not result:state['issue']='unresolved'
            elif spec['follow'] and result['calls'] and 'raise ' not in result['source']:
                state['next']=['lookup_symbol',dict(symbol=result['calls'][0])]
            else:state['answer']=dict(event=state['event'],frame=state['frame'],symbol=result['symbol'],source_line=result['line'])
            self._save(sid,stamp,state)
            if pause and len(state['seen'])==pause:break
        return state

def route_tool(work,request,argument,python,hybrid=False):
    """Request carries natural-language intent; typed argument comes from the caller, never executed."""
    import subprocess
    router='hybrid_route.py' if hybrid else 'route.py'
    raw=subprocess.check_output([python,'-B',str(ROOT/'lora'/router),request],timeout=120)
    tool=json.loads(raw.decode('utf8'))['tool']
    if tool=='read_lines' and (not argument.isascii() or not argument.isdecimal() or not 1<=int(argument)<=len(work.log.lines)):
        return {'tool':tool,'result':None,'error':'incompatible_line_argument','needs_confirmation':True}
    if tool=='read_lines':args={'n':int(argument),'radius':2}
    elif tool=='search_log':args={'key':argument}
    elif tool=='lookup_symbol':args={'symbol':argument}
    else:raise ValueError('Unexpected tool')
    result=work.call(tool,args)
    return {'tool':tool,'result':result,'needs_confirmation':not bool(result)}
