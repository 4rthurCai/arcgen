"""A real fixture reproduces runtime-only navigation, composed-name and item-scope failures."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import unittest
from unittest.mock import patch

from arcgen import browser_check, browser_data, checks
from arcgen.requirements import Requirement, Tree


class BrowserPlanningTest(unittest.TestCase):
    def test_unavailable_browser_never_repairs_or_blocks_build(self):
        with TemporaryDirectory() as directory, patch('arcgen.checks.run',return_value=(1,'install failed')):
            self.assertFalse(browser_check.install(Path(directory))['ok'])

    def test_dynamic_item_controls_have_named_region_scope(self):
        tree=Tree('A',{'A':Requirement('A','Notes','Each note is "{title}"(role=region). '
            'Click "Open {title}"(role=button) within that note.',None)})
        value={'tables':[{'name':'notes'}], 'modules':[{'id':'notes','requirements':['A'],
            'pages':[{'component':'NotesPage','route':'/','ui':{'A:1':'notes','A:2':'notes'}}]}]}
        probes=browser_data.manifest(value,tree)['pages'][0]['probes']
        self.assertEqual(probes[1]['table'],'notes')
        self.assertEqual(probes[1]['item_region'],'{title}')

    def test_item_scope_excludes_global_regions_notifications_and_editor(self):
        tree=Tree('A',{'A':Requirement('A','Notes','"Other notes"(role=region) contains '
            '"{title}"(role=region). Click "Open {title}"(role=button), or choose '
            '"Delete"(role=menuitem). Actions are scoped to the note region. '
            'Show "Deleted"(role=status) with "Undo"(role=button). '
            'The editor has "Color"(role=button).',None)})
        value={'tables':[{'name':'notes','columns':[{'name':'title'}]},
                {'name':'note_labels','columns':[{'name':'note_id'},{'name':'label_id'}]}],
            'modules':[{'id':'notes','pages':[{'component':'NotesPage','route':'/',
                'ui':{f'A:{n}':'notes' for n in range(1,8)}}]}]}
        probes={p['name']:p for p in browser_data.manifest(value,tree)['pages'][0]['probes']}
        for name in ['{title}','Open {title}','Delete']:
            self.assertEqual(probes[name]['item_region'],'{title}')
            self.assertEqual(probes[name]['table'],'notes')
            self.assertIsNone(probes[name]['region'])
        for name in ['Other notes','Deleted','Undo','Color']:
            self.assertIsNone(probes[name]['item_region'])

    def test_search_keyword_is_not_a_seeded_title(self):
        tree=Tree('A',{'A':Requirement('A','Search notes','"Highlight {keyword}"(role=region)',None)})
        value={'tables':[{'name':'notes','columns':[{'name':'title'}]}]}
        pair={'name':'Highlight {keyword}','role':'region','requirement':'A'}
        self.assertIsNone(browser_data.data_table(pair,tree,value))


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS')=='1','set ARC_NODE_TESTS=1 for Chromium integration')
class BrowserFixtureTest(unittest.TestCase):
    def test_authenticated_probe_requires_a_change_in_access_to_a_declared_read(self):
        script = r'''
const assert = require('node:assert/strict');
const { fixtures } = require('./arcgen/browser_fixtures.cjs');
async function probe(guestStatus, signInStatus, signedStatus, includeRead = true) {
  const endpoints = [{method:'POST', path:'/api/sign-in'}];
  if (includeRead) endpoints.push({method:'GET', path:'/api/desk', auth:'user'});
  const data = fixtures({spec:{auth:{userTable:'people', loginField:'alias', passwordColumn:'secret'},
    seed:[{table:'people', rows:[{alias:'visitor', secret:'fixture'}]}], modules:[{id:'desk', endpoints}]}});
  const calls = [];
  const response = status => ({ok:() => status >= 200 && status < 300, status:() => status});
  const request = {
    get:async (url, options) => {
      assert.equal(options.maxRedirects, 0);
      calls.push(url);
      return response(calls.length === 1 ? guestStatus : signedStatus);
    },
    post:async (url, options) => {
      assert.equal(options.maxRedirects, 0);
      calls.push(url);
      return response(signInStatus);
    }
  };
  return [await data.authenticate({request}), calls];
}
(async () => {
  for (const [guest, login, signed, read, ok, count] of [
    [403,303,200,true,true,3], [401,200,403,true,false,3], [200,200,200,true,false,1],
    [403,401,200,true,false,2], [401,200,200,false,false,0]]) {
    const [observed, calls] = await probe(guest, login, signed, read);
    assert.equal(observed.ok, ok);
    assert.equal(calls.length, count);
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
        code, output = checks.run(['node', '-e', script], Path(__file__).resolve().parents[1])
        self.assertEqual(code, 0, output)

    def test_api_fixture_has_name_even_when_column_defaults_empty(self):
        script = r'''
const assert = require('node:assert/strict');
const {fixtures} = require('./arcgen/browser_fixtures.cjs');
const input = {rows: {items: []}, spec: {tables: [{name: 'items', columns: [
  {name: 'id', type: 'INTEGER', primaryKey: true},
  {name: 'name', type: 'TEXT', default: "''"}, {name: 'content', type: 'TEXT', default: "''"}]}],
  modules: [{endpoints: [{method: 'POST', path: '/api/items', body: '{name,content}'}]}]}};
const data = fixtures(input);
const context = {request: {post: async (url, {data}) => {
  assert.equal(url, '/api/items'); assert.equal(data.content, 'Browser probe content');
  input.rows.items.push({id: 1, ...data}); return {ok: () => true, status: () => 201};
}}};
(async () => {
  assert.equal(await data.create('items', context), true);
  assert.deepEqual(data.names({table: 'items'}, {}).names, ['Browser probe items']);
  assert.equal(data.resolve('/items/:id').url, '/items/1');
  data.close();
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
        code, output = checks.run(['node', '-e', script], Path(__file__).resolve().parents[1])
        self.assertEqual(code, 0, output)

    def test_real_runtime_contract(self):
        fixed={'value':False}
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))))
                ok=body.get('password')=='FixturePassword'
                self.send_response(200 if ok else 401)
                if ok:self.send_header('Set-Cookie','sid=fixture; Path=/; HttpOnly')
                self.end_headers();self.wfile.write(b'{}')
            def do_GET(self):
                if self.path=='/api/private-items':
                    self.send_response(200 if 'sid=fixture' in self.headers.get('Cookie','') else 401)
                    self.send_header('Content-Type','application/json');self.end_headers()
                    self.wfile.write(json.dumps({'user':{'id':1} if 'sid=fixture' in self.headers.get('Cookie','') else None}).encode());return
                self.send_response(200);self.send_header('Content-Type','text/html');self.end_headers()
                signed='sid=fixture' in self.headers.get('Cookie','')
                nav='<a href="/login">Sign in</a>' if not signed and (fixed['value'] or self.path!='/') else ''
                create='<button>Create Item</button>' if fixed['value'] else '<a href="/new">Create Item</a>'
                item='<button>Entry One</button>' if fixed['value'] else '<button>Entry One extra description</button>'
                action='<button>Open Entry One</button><button>More options</button>'
                card=f'<section aria-label="Entry One"><h2>Entry One</h2>{action if fixed["value"] else ""}</section>'
                user=('<span>Fixture User</span>' if fixed['value'] else
                    '<span><span aria-hidden="true">F</span>Fixture User</span>') if signed else ''
                html=f'<header><nav>{nav}{user}</nav></header><main>{create}{item}{card}{"" if fixed["value"] else action}'
                if not fixed['value'] and self.path=='/other' and not signed:html+='<a href="/login">Sign in</a>'
                html+='</main>'
                html+='<div id="labels"></div><script>const labels=[{name:"Reminders"}]; labels.forEach(l=>{const b=document.createElement("button");b.textContent=l.name;document.querySelector("#labels").append(b)});</script>'
                self.wfile.write(html.encode())
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with TemporaryDirectory(prefix='arc-browser-test-') as directory:
                output=Path(directory)
                if existing := os.getenv('ARC_TEST_HARNESS'):
                    harness = output / '.arcgen/harness'
                    harness.mkdir(parents=True)
                    for name in ('node_modules', 'browsers'):
                        (harness / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
                else:
                    installed = browser_check.install(output)
                    self.assertTrue(installed['ok'], installed)
                spec={'auth':{'userTable':'users','loginField':'email','passwordColumn':'password'},
                    'seed':[{'table':'users','rows':[{'id':1,'email':'fixture@example.test','password':'FixturePassword','name':'Fixture User'}]}],
                    'tables':[{'name':'items','columns':[]},{'name':'users','columns':[]}],
                    'modules':[{'id':'all','layout':True,'endpoints':[{'method':'POST','path':'/api/login'},{'method':'GET','path':'/api/private-items','auth':'user'}]}]}
                def probe(id,name,role='button',**extra):return {'id':id,'name':name,'role':role,'owner':'all',**extra}
                probes=[probe('nav','Sign in','link',layout=True),probe('create','Create Item'),
                    probe('row','{item name}',table='items'),
                    probe('action','Open {title}',table='items',item_region='{title}'),
                    probe('menu','More options',table='items',item_region='{title}'),probe('seed','Reminders')]
                manifest={'spec':spec,'rows':{'items':[{'id':1,'name':'Entry One'}]},'pages':[
                    {'component':'HomePage','route':'/','owner':'all','probes':probes},
                    {'component':'OtherPage','route':'/other','owner':'page','probes':[probes[0]]}]}
                before=browser_check.execute(output,manifest,f'http://127.0.0.1:{server.server_port}',None,'before')
                self.assertTrue(before['auth']['ok'])
                self.assertEqual(before['counts']['missing'],5,before)
                self.assertEqual(before['counts']['present'],1,before)
                self.assertEqual(before['counts']['ambiguous'],1,before)
                self.assertIn('page',before['problems'])
                self.assertEqual(before['merged_names'],['Fixture User'])
                self.assertTrue(any('Fixture User' in m for m in before['problems']['all']))
                fixed['value']=True
                after=browser_check.execute(output,manifest,f'http://127.0.0.1:{server.server_port}',None,'after')
                self.assertEqual(after['counts']['present'],7,after)
                self.assertEqual(after['problems'],{})
        finally:server.shutdown();server.server_close();thread.join()
