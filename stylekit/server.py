"""Local studio and review-scoped LAN access."""
import hashlib
import ipaddress
import json
import mimetypes
import re
import secrets
import socket
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse,parse_qs
from .workspace import Workspace
from .review import ReviewStore
from .storage import atomic_write_json, read_json
from .review_export import portable_review, review_html

_BLOCKED_TRANSITION_SCHEMES=frozenset({'http','https','file','ftp','ws','wss','javascript','data','vbscript','about','blob'})

def _safe_transition_url(value):
    if not isinstance(value,str):return None
    url=value.strip()
    if not url or len(url)>512 or any(ch.isspace() or ord(ch)<32 for ch in url):return None
    match=re.match(r'^([a-z][a-z0-9+.-]{1,31})://',url,re.IGNORECASE)
    if not match or match.group(1).lower() in _BLOCKED_TRANSITION_SCHEMES:return None
    return url

_LAN_NETWORKS = tuple(map(ipaddress.IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))


def lan_host(value=None):
    if value is None:
        # UDP connect selects the interface without sending a packet.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(('192.0.2.1', 9))
            value = sock.getsockname()[0]
    ip = ipaddress.IPv4Address(value)
    if not any(ip in network for network in _LAN_NETWORKS):
        raise ValueError('LAN reviews require a private IPv4 address')
    return str(ip)


def enable_lan_review(reviews, review_id, host, port):
    path = reviews._folder(review_id) / 'lan.json'
    key = secrets.token_urlsafe(32)
    atomic_write_json(path, {'host': host, 'key_hash': hashlib.sha256(key.encode()).hexdigest(), 'port': port})
    return f'http://{host}:{port}/reviews?review={review_id}&key={key}'


def create_http_server(root,port=8767, *, host='127.0.0.1', lan_review=None):
    workspace=Workspace(root);workspace.init();reviews=ReviewStore(root);web=Path(__file__).parent/'web'
    transition_log=workspace.data/'reviews'/'latest_ui_transition.json'
    transition_state={'baseline':None}
    transition_stop=threading.Event()
    transition_delivered=threading.Event()
    def _transition_stamp():
        try:
            st=transition_log.stat()
            return (st.st_mtime_ns,transition_log.read_bytes())
        except OSError:return (0,b'')
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def send(self,status,value,mime='application/json; charset=utf-8',cache='no-store',download=None):
            raw=value if isinstance(value,bytes) else json.dumps(value,ensure_ascii=False).encode()
            self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(raw)))
            self.send_header('Cache-Control',cache);self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Referrer-Policy','no-referrer')
            if download:self.send_header('Content-Disposition',f'attachment; filename="{download}"')
            self.end_headers();self.wfile.write(raw)
        def dispatch(self,post=False):
            authority=self.headers.get('Host','')
            expected={f'{host}:{self.server.server_port}'}
            if lan_review is None:expected.add(f'localhost:{self.server.server_port}')
            if authority not in expected:self.send(403,{'error':'Invalid host'});return
            try:
                url=urlparse(self.path);parts=url.path.strip('/').split('/');query=parse_qs(url.query);payload={}
                static={'/':'studio.html','/reviews':'index.html','/app.js':'app.js','/style.css':'style.css','/review.css':'review.css','/studio.js':'studio.js'}
                if lan_review is not None:
                    review_id, key_hash = lan_review
                    static={path:static[path] for path in ('/reviews','/app.js','/style.css','/review.css')}
                    if post or url.path not in ('/app.js','/style.css','/review.css'):
                        presented=query.get('key', [''])[0]
                        routes = ([['api','review',review_id,'draft'], ['api','review',review_id,'submit']] if post else
                                  [['reviews'], ['image'], ['api','review',review_id], ['api','review',review_id,'export']])
                        if (not secrets.compare_digest(hashlib.sha256(presented.encode()).hexdigest(), key_hash) or parts not in routes
                                or (parts in (['reviews'], ['image']) and query.get('review') != [review_id])):
                            self.send(403,{'error':'このレビューの専用リンクを開いてください。'});return
                if post:
                    if self.headers.get('Origin') not in (None,'http://'+authority):raise ValueError('Invalid origin')
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=1_000_000 or self.headers.get_content_type()!='application/json':raise ValueError('Expected JSON (maximum 1 MB)')
                    payload=json.loads(self.rfile.read(length))
                    if not isinstance(payload,dict):raise ValueError('Expected a JSON object')
                if lan_review is None and url.path=='/' and 'review' in query:static['/']='index.html'
                if not post and url.path in static:
                    path=web/static[url.path];self.send(200,path.read_bytes(),(mimetypes.guess_type(path.name)[0] or 'application/octet-stream')+'; charset=utf-8');return
                if not post and parts==['api','info']:
                    from . import __version__
                    result={'workspace':str(workspace.root),'version':__version__}
                    transition_url=_safe_transition_url(workspace.config().get('review_submit_url'))
                    if transition_url:result['review_submit_url']=transition_url
                elif not post and parts==['api','transition-status']:
                    base=transition_state['baseline']
                    try:wait_sec=max(0.0,min(25.0,float(query.get('wait',['0'])[0])))
                    except (ValueError,TypeError,IndexError):wait_sec=0.0
                    completed=base is not None and _transition_stamp()!=base
                    if not completed and wait_sec>0 and base is not None:
                        deadline=time.monotonic()+wait_sec
                        while not transition_stop.is_set() and time.monotonic()<deadline:
                            if transition_state['baseline'] is not base:break
                            if _transition_stamp()!=base:
                                completed=True;break
                            transition_stop.wait(min(0.03,max(0.0,deadline-time.monotonic())))
                    result={'completed':completed}
                elif not post and parts==['api','styles']:result=workspace.styles()
                elif not post and parts==['api','sessions']:result=workspace.sessions()
                elif not post and parts[:2]==['api','session'] and len(parts)==3:result=workspace.session(parts[2])
                elif post and parts==['api','session']:
                    result=workspace.create_session(payload['style_id'],title=payload.get('title',''))
                elif post and parts[:2]==['api','session'] and len(parts)==4 and parts[3]=='update':result=workspace.update_session(parts[2],payload)
                elif post and parts[:2]==['api','session'] and len(parts)==4 and parts[3]=='fork':
                    result=workspace.fork_session(parts[2],style_id=payload['style_id'],name=payload['name'],description=payload.get('description',''),
                                                  save_intent=payload['save_intent'],run_id=payload.get('run_id'))
                elif post and parts==['api','style']:
                    result=workspace.save_style(style_id=payload['style_id'],name=payload['name'],recipe=payload['recipe'],description=payload.get('description',''))
                elif post and parts==['api','turn']:result=workspace.create_turn(payload['session_id'],title=payload.get('title','images'),theme=payload.get('theme'))
                elif post and parts==['api','review']:
                    result=reviews.create(title=payload.get('title','画像レビュー'),batch_id=payload.get('turn_id'),experiments=payload.get('experiments'),references=payload.get('references'),labels=payload.get('labels'))
                elif not post and parts==['api','reviews']:result=reviews.list_reviews()
                elif not post and parts==['api','turns']:result=workspace.turns()
                elif not post and parts==['api','catalog']:result=reviews.catalog()
                elif not post and parts==['api','runs']:
                    result=[read_json(p) for p in sorted((workspace.data/'runs').glob('*.json'),reverse=True)]
                elif not post and parts[:2]==['api','review'] and len(parts)==3:result=reviews.get(parts[2])
                elif not post and parts[:2]==['api','review'] and len(parts)==4 and parts[3]=='export':
                    self.send(200,review_html(reviews,parts[2]),'text/html; charset=utf-8',download=f'{parts[2]}.html');return
                elif post and parts[:2]==['api','review'] and len(parts)==4:
                    if parts[3]=='add':result=reviews.add(parts[2],payload['experiment_id'],payload['revision'])
                    elif parts[3] in ('draft','submit'):
                        is_submit=parts[3]=='submit'
                        if is_submit:
                            transition_delivered.clear()
                            pre=_transition_stamp()
                        else:pre=None
                        result=reviews.save(parts[2],payload,submit=is_submit)
                        if is_submit:transition_state['baseline']=pre
                    else:raise FileNotFoundError()
                elif not post and parts==['image']:
                    path=reviews.image(query['review'][0],int(query['number'][0]))
                    self.send(200,path.read_bytes(),mimetypes.guess_type(path.name)[0],
                              'no-store' if lan_review else 'private, max-age=86400, immutable');return
                elif not post and parts==['catalog-image']:
                    path=reviews.catalog_image(query['experiment'][0],int(query['index'][0]))
                    self.send(200,path.read_bytes(),mimetypes.guess_type(path.name)[0],'private, max-age=86400, immutable');return
                else:raise FileNotFoundError()
                self.send(200,portable_review(result) if lan_review else result)
                if not post and parts==['api','transition-status'] and result.get('completed'):
                    transition_delivered.set()
            except FileNotFoundError:self.send(404,{'error':'Not found'})
            except (ValueError,KeyError,TypeError,FileExistsError,TimeoutError) as exc:self.send(400,{'error':str(exc)})
            except Exception as exc:self.send(500,{'error':type(exc).__name__+': '+str(exc)})
        def do_GET(self):self.dispatch()
        def do_POST(self):self.dispatch(True)
    server=ThreadingHTTPServer((host,port),Handler)
    server.daemon_threads=True
    server.transition_stop=transition_stop
    server.transition_delivered=transition_delivered
    return server

def serve(root,port=8767):
    workspace=Workspace(root);workspace.init()
    try:
        server=create_http_server(root,port)
    except OSError:
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/info',timeout=2) as r:
                info=json.load(r)
            if Path(info.get('workspace','')).resolve()==workspace.root:
                print(f'StyleFork: http://127.0.0.1:{port} (already running)',flush=True)
                try:
                    while True:time.sleep(3600)
                except KeyboardInterrupt:return
        except Exception:pass
        raise
    print(f'StyleFork: http://127.0.0.1:{server.server_port}',flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:
        server.transition_stop.set()
        server.server_close()
