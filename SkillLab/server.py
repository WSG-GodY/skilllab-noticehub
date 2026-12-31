"""Local demonstration server. Only named fixtures and fixed web files can be served."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json,webbrowser,sys,threading,argparse
from urllib.parse import urlsplit,parse_qs
from incidents import cases, cursor_demo
from investigator import Store,ROOT,pack
UI=ROOT/'ui'
STATIC={'/':('index.html','text/html'),'/app.js':('app.js','text/javascript'),'/style.css':('style.css','text/css')}
class HTTP(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def emit(self,obj,code=200,kind='application/json'):
        raw=obj if isinstance(obj,bytes) else pack(obj).encode('utf8')
        self.send_response(code)
        self.send_header('Content-Type',kind+'; charset=utf-8')
        self.send_header('Content-Length',str(len(raw)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.end_headers()
        self.wfile.write(raw)
    def call(self):
        port=self.server.server_port
        if self.headers.get('Host') not in (f'127.0.0.1:{port}',f'localhost:{port}'):
            return self.emit({'error':'仅限本机访问。'},403)
        url=urlsplit(self.path)
        service=self.server.service
        if self.command=='GET':
            if url.path in STATIC:
                obj,kind=STATIC[url.path]
                return self.emit((UI/obj).read_bytes(),kind=kind)
            if url.path=='/api/cases':
                return self.emit(dict(items=[c.meta() for c in self.server.fixtures.values()],default='manifest'))
            if url.path=='/api/evidence':
                q=parse_qs(url.query)
                return self.emit(service.evidence(q['id'][0],int(q['line'][0])))
        if self.command=='POST':
            if self.headers.get('Origin') not in (None,f'http://127.0.0.1:{port}',f'http://localhost:{port}'):
                return self.emit({'error':'拒绝跨站请求。'},403)
            n=int(self.headers.get('Content-Length',0))
            if not 1<=n<=2048 or self.headers.get_content_type()!='application/json':raise ValueError('请提交 JSON 请求。')
            body=json.loads(self.rfile.read(n))
            if not isinstance(body,dict):raise ValueError('请提供任务参数。')
            if url.path=='/api/run':
                case=self.server.fixtures[body['case']]
                return self.emit(service.start(case.meta(),case.rows,body['mode'],body.get('pause') is True))
            if url.path=='/api/resume':
                if not isinstance(body['id'],str):raise ValueError('任务号无效。')
                return self.emit(service.resume(body['id']))
        return self.emit({'error':'未找到页面。'},404)
    def do_GET(self):
        try:self.call()
        except (ValueError,TypeError,KeyError,IndexError) as e:self.emit({'error':str(e) if isinstance(e,ValueError) else '请检查案例或行号。'},400)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):pass
    do_POST=do_GET
def serve():
    ap=argparse.ArgumentParser()
    ap.add_argument('--port',type=int,default=18769);ap.add_argument('--db',default=str(ROOT/'data/tasks.sqlite'));ap.add_argument('--open',action='store_true')
    opts=ap.parse_args()
    # A separate UI fixture does not affect the original benchmark.
    with ThreadingHTTPServer(('127.0.0.1',opts.port),HTTP) as s:
        s.fixtures = {**cases(), 'cursor': cursor_demo()}
        s.service=Store(opts.db)
        url='http://127.0.0.1:%d/'%s.server_port
        print('SkillLab  '+url+'    Ctrl+C 退出',flush=True)
        if opts.open:threading.Timer(.35,lambda:webbrowser.open(url)).start()
        try:s.serve_forever()
        except KeyboardInterrupt:pass
if __name__=='__main__':serve()
