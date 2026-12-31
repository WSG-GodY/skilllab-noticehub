"""Local, reproducible failure fixtures. The oracle comes from Python exception objects.
No downloaded source is executed and no personal log is collected.
"""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import base64,configparser,ipaddress,zipfile,io,uuid,urllib.parse,calendar,json,re,statistics
import traceback,logging,datetime,decimal,collections,struct,tarfile,gzip,shlex,ast,datetime,os,sys

# Small valid library calls with deliberately invalid data. Baselines, candidate and oracle
# share the same captured output. Timings and other background jobs are synthetic.
RECIPES=[
 ('manifest','配置文件解析失败','JSON',lambda:json.loads('{"version":,}')),
 ('bundle','压缩包目录缺失','ZIP',lambda:zipfile.ZipFile(io.BytesIO(b'abcd'))),
 ('query','URL 端口不合法','PORT',lambda:urllib.parse.urlsplit('https://example.org:wrong').port),
 ('config','配置项缺少分组','INI',lambda:configparser.ConfigParser().read_string('k=v')),
 ('artifact','产物标识格式错误','UUID',lambda:uuid.UUID('invalid-id')),
 ('limit','统计样本为空','MEAN',lambda:statistics.mean([])),
 ('args','启动参数引号未闭合','ARGV',lambda:shlex.split('service --name "worker')),
 ('format','时间格式不匹配','TIME',lambda:datetime.datetime.strptime('notadate','%Y-%m-%d')),
 ('level','日志级别不存在','LEVEL',lambda:logging.Logger('temporary').setLevel('NONSENSE')),
 ('policy','正则配置缺少右括号','REGEX',lambda:re.compile('(unclosed')),
 ('decode','附件数据格式错误','BASE64',lambda:base64.b64decode('AAAAA',validate=True)),
 ('fields','数据列名重复','SCHEMA',lambda:collections.namedtuple('Row','value value')),
 ('rules','规则字面量解析失败','AST',lambda:ast.literal_eval('unknown_symbol')),
 ('compress','缓存文件头损坏','GZIP',lambda:gzip.decompress(b'bad-archive')),
 ('timezone','时区字段缺失','TIMEZONE',lambda:configparser.ConfigParser().get('runtime','timezone')),
 ('labels','字段名含无效字符','FIELD',lambda:collections.namedtuple('Record','first-name')),
]
@dataclass(frozen=True)
class Case:
    id:str
    title:str
    trace:str
    code:str
    rows:tuple
    truth:object
    def meta(self):
        return dict(id=self.id,title=self.title,trace=self.trace,code=self.code,lines=len(self.rows))

def capture(fn):
    try:fn()
    except Exception as exc:
        frames=traceback.extract_tb(exc.__traceback__)
        # Drop the wrapper and invocation frame, never disclose workstation paths.
        body=[f for f in frames if Path(f.filename).name!='incidents.py']
        if not body:raise RuntimeError('No library frame for this runtime') from exc
        logs=['Traceback (most recent call last):']
        for f in body:
            logs.append(f'  File "{Path(f.filename).name}", line {f.lineno}, in {f.name}')
            if f.line:logs.append('    '+f.line.strip()[:150])
        # Exception name and stable message only. Gold is built independently of parsing.
        logs.append(type(exc).__name__+': '+str(exc).splitlines()[0][:110])
        leaf=body[-1]
        return logs,dict(file=Path(leaf.filename).name,line=leaf.lineno,function=leaf.name,exception=type(exc).__name__)
    raise AssertionError('Fixture did not fail')

@lru_cache(None)
def cases():
    out={}
    for i,(key,title,code,fn) in enumerate(RECIPES):
        body,truth=capture(fn)
        trace=f'build-{1760+i}'
        n=[20000,2400,1584,520,1500,128,88,2560,935,830,600,1700,5000,364,80,1800][i]
        pct=[.5,.3,.25,.6,.4,.08,.45,.84,.5,.16,.56,.03,.66,.56,.56,.985][i]
        gap=[18,5,0,3,6,2,0,17,24,1,4,0,37,7,1,0][i]
        event=min(int(pct*n),n-len(body)-gap-2)
        feed=[f'INFO job=build-{500+i} step={j%83} worker={j%5} queued' for j in range(n)]
        feed[1]=f'ERROR trace=build-9908 code={code}'
        feed[3]=f'WARN trace={trace} code={code}'
        feed[event]=f'ERROR trace={trace} code={code}'
        for k,line in enumerate(body):
            feed[event+1+gap+k]=f'trace={trace} '+line
        out[key]=Case(key,title,trace,code,tuple(feed),truth)
    # Negative controls have no trusted single attribution.
    original=out['manifest']
    for kind,title in [('empty','对照 · 只有预警'),('cut','对照 · 异常栈不完整'),('duplicate','对照 · 多处同名异常')]:
        part=list(original.rows[:10180])
        if kind=='empty':part[10000]='INFO skipped'
        if kind=='cut':part=part[:10022]
        if kind=='duplicate':part[450]=part[10000]
        out[kind]=Case(kind,title,original.trace,original.code,tuple(part),None)
    return out
def cursor_demo():
    """A long interleaved traceback for the UI only, outside the original 16 cases."""
    body, truth = capture(lambda:json.loads('{"jobs": [}'))
    trace = 'ci-784'
    event = 290
    feed = [f'INFO worker={j%5} queued job {j}' for j in range(720)]
    feed[event] = f'ERROR trace={trace} code=MANIFEST'
    for i in range(1,96,3):
        feed[event+i] = f'trace={trace}   worker collecting event {i}'
    for i, line in enumerate(body[:-1]):
        feed[event+i+1] = f'trace={trace} '+line
    feed[event+96] = f'trace={trace} '+body[-1]
    return Case('cursor','扩窗对照 · 异常栈跨越多个窗口',trace,'MANIFEST',tuple(feed),truth)

if __name__=='__main__':
    for c in cases().values():print(c.id,c.truth)
