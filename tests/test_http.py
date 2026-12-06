import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit
from stylekit.review import ReviewStore
from stylekit.server import create_http_server, enable_lan_review
from stylekit.workspace import Workspace
from test_workflow import recipe

class HttpTests(unittest.TestCase):
    def test_loopback_ui_and_style_fork_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace=Workspace(directory);workspace.save_style(style_id='base',name='Base',recipe=recipe())
            original=(workspace.styles_dir/'base.json').read_bytes()
            process=subprocess.Popen([sys.executable,'-u','-m','stylekit','--workspace',directory,'serve','--port','0'],
                                     cwd=Path(__file__).resolve().parents[1],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            try:
                line=process.stdout.readline().decode('utf-8').strip();self.assertTrue(line.startswith('StyleFork: '),line)
                base=line.split(' ',1)[1]
                def request(path,payload=None,headers=None):
                    extra={'Content-Type':'application/json','Origin':base};extra.update(headers or {})
                    req=urllib.request.Request(base+path,data=json.dumps(payload).encode() if payload is not None else None,headers=extra)
                    return urllib.request.urlopen(req,timeout=5)
                self.assertIn(b'StyleFork',request('/').read())
                self.assertIn(b'focus-view',request('/reviews').read())
                self.assertIn(b'.review-submit',request('/review.css').read())
                session=json.load(request('/api/session',{'style_id':'base'}))
                sid=session['session_id'];session=json.load(request('/api/session/'+sid+'/update',{'revision':0,'requirements':'holding coffee cup','adjustments':{'positive_add':['matte shading']}}))
                turn=json.load(request('/api/turn',{'session_id':sid,'title':'朝のパン屋'}))
                turns=json.load(request('/api/turns'))
                self.assertEqual(len(turns),1)
                self.assertEqual(turns[0]['title'],'朝のパン屋')
                sample_img=Path(directory)/'0.png';sample_img.write_bytes(b'png-bytes')
                run=workspace.record_run(session_id=sid,turn_id=turn['turn_id'],images=[sample_img])
                self.assertEqual(run['outputs'][0]['label'],'朝のパン屋')
                cat=json.load(request('/api/catalog'))
                self.assertEqual(cat[0]['label'],'朝のパン屋')
                self.assertEqual(cat[0]['turn_title'],'朝のパン屋')
                self.assertEqual(cat[0]['style_name'],'Base')
                rev=json.load(request('/api/review',{'turn_id':turn['turn_id'],'title':'パン屋レビュー'}))
                img_resp=request('/image?review='+rev['review_id']+'&number=1')
                self.assertEqual(img_resp.read(),b'png-bytes')
                self.assertIn('immutable',img_resp.headers.get('Cache-Control',''))
                cat_img_resp=request('/catalog-image?experiment='+run['run_id']+'&index=0')
                self.assertEqual(cat_img_resp.read(),b'png-bytes')
                self.assertIn('immutable',cat_img_resp.headers.get('Cache-Control',''))
                revs=json.load(request('/api/reviews'))
                self.assertEqual(revs[0]['batch_id'],turn['turn_id'])
                self.assertEqual(revs[0]['item_count'],1)
                self.assertFalse(revs[0]['submitted'])
                child=json.load(request('/api/session/'+sid+'/fork',{'style_id':'child','name':'Child','save_intent':'Explicit test save'}))
                self.assertNotIn('coffee',json.dumps(child['recipe']))
                self.assertEqual(child['parent_style_id'],'base')
                self.assertEqual((workspace.styles_dir/'base.json').read_bytes(),original)
                with self.assertRaises(urllib.error.HTTPError) as error:request('/api/styles',headers={'Host':'example.com'})
                self.assertEqual(error.exception.code,403)
                with self.assertRaises(urllib.error.HTTPError):request('/api/session',{'style_id':'base'},headers={'Origin':'https://example.com'})
                with self.assertRaises(urllib.error.HTTPError):request('/api/session/'+sid+'/update',{'revision':0,'requirements':'stale'})
                info=json.load(request('/api/info'))
                self.assertNotIn('review_submit_url',info)
                cfg=workspace.config()
                cfg['review_submit_url']='stylefork-focus://activate'
                (workspace.data/'config.json').write_text(json.dumps(cfg),encoding='utf-8')
                self.assertEqual(json.load(request('/api/info'))['review_submit_url'],'stylefork-focus://activate')
                for unsafe in ['javascript:alert(1)','https://example.com','file:///C:/Windows/calc.exe','stylefork-focus://bad url']:
                    cfg['review_submit_url']=unsafe
                    (workspace.data/'config.json').write_text(json.dumps(cfg),encoding='utf-8')
                    self.assertNotIn('review_submit_url',json.load(request('/api/info')))
                self.assertFalse(json.load(request('/api/transition-status'))['completed'])
                json.load(request('/api/review/'+rev['review_id']+'/submit',{'revision':0,'ratings':{'1':{'verdict':'good','note':'Nice'}},'overall_note':''}))
                self.assertFalse(json.load(request('/api/transition-status'))['completed'])
                tlog=workspace.data/'reviews'/'latest_ui_transition.json'
                tlog.write_text('{"focused": true, "n": 1}\n',encoding='utf-8')
                self.assertTrue(json.load(request('/api/transition-status'))['completed'])
                json.load(request('/api/review/'+rev['review_id']+'/submit',{'revision':1,'ratings':{'1':{'verdict':'good','note':'Nice2'}},'overall_note':''}))
                self.assertFalse(json.load(request('/api/transition-status'))['completed'])
                tlog.write_text('{"focused": true, "n": 2}\n',encoding='utf-8')
                self.assertTrue(json.load(request('/api/transition-status'))['completed'])
                json.load(request('/api/review/'+rev['review_id']+'/submit',{'revision':2,'ratings':{'1':{'verdict':'good','note':'Nice3'}},'overall_note':''}))
                def write_transition_later():
                    time.sleep(0.15)
                    tlog.write_text('{"focused": true, "n": 3}\n',encoding='utf-8')
                t=threading.Thread(target=write_transition_later,daemon=True)
                t.start()
                self.assertTrue(json.load(request('/api/transition-status?wait=3'))['completed'])
                t.join(timeout=2)
            finally:
                process.terminate();process.communicate(timeout=10)

    def test_lan_link_only_serves_and_updates_its_review(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Workspace(directory)
            workspace.save_style(style_id='base', name='Base', recipe=recipe())
            sid = workspace.create_session('base')['session_id']
            turn = workspace.create_turn(sid, title='Review')
            image = Path(directory) / 'sample.png'
            image.write_bytes(b'sample image')
            workspace.record_run(sid, turn['turn_id'], [image])
            reviews = ReviewStore(directory)
            rid, other = [reviews.create(title=title, batch_id=turn['turn_id'])['review_id']
                          for title in ('Shared', 'Private')]
            query = urlsplit(enable_lan_review(reviews, rid, '192.168.1.2', 8767)).query
            key_hash = json.loads((reviews.directory / rid / 'lan.json').read_text())['key_hash']
            with create_http_server(directory, 0, lan_review=(rid, key_hash)) as server:
                worker = threading.Thread(target=server.serve_forever, daemon=True)
                worker.start()
                base = f'http://127.0.0.1:{server.server_port}'
                key = query.split('&')[1]

                def request(path, payload=None, **headers):
                    headers.setdefault('Origin', base)
                    headers['Content-Type'] = 'application/json'
                    req = urllib.request.Request(base + path,
                                                 data=json.dumps(payload).encode() if payload is not None else None,
                                                 headers=headers)
                    return urllib.request.urlopen(req, timeout=3)

                try:
                    self.assertIn(b'focus-view', request('/reviews?' + query).read())
                    self.assertIn(b'submitFeedback', request('/app.js').read())
                    result = json.load(request(f'/api/review/{rid}?{key}'))
                    self.assertEqual(result['review_id'], rid)
                    self.assertNotIn('path', result['items'][0])
                    self.assertEqual(request(f'/image?{query}&number=1').read(), b'sample image')
                    exported = request(f'/api/review/{rid}/export?{key}')
                    self.assertIn('.html', exported.headers['Content-Disposition'])
                    self.assertIn(b'data:image/png;base64,', exported.read())
                    for path in (f'/reviews?review={rid}', f'/api/review/{rid}?key=wrong',
                                 f'/api/review/{other}?{key}', f'/image?review={other}&number=1&{key}',
                                 f'/api/catalog?{key}', f'/api/info?{key}', f'/?{key}',
                                 f'/api/review/{other}/export?{key}'):
                        with self.subTest(path=path), self.assertRaises(urllib.error.HTTPError) as error:
                            request(path)
                        self.assertEqual(error.exception.code, 403)
                    action = f'/api/review/{rid}/submit?{key}'
                    payload = {'revision': 0, 'overall_note': 'Submitted on LAN'}
                    with self.assertRaises(urllib.error.HTTPError):
                        request(action, payload, Origin='https://example.org')
                    with self.assertRaises(urllib.error.HTTPError):
                        request(action, payload, Host='example.org:8767')
                    with self.assertRaises(urllib.error.HTTPError):
                        request(f'/api/review/{rid}/add?{key}', payload)
                    json.load(request(action, payload))
                    self.assertEqual(reviews.get(rid)['submitted']['overall_note'], payload['overall_note'])
                    self.assertIsNone(reviews.get(other)['submitted'])
                finally:
                    server.shutdown()
                    worker.join(timeout=3)

if __name__=='__main__':unittest.main()
