"""Real HTTP controls for compiler-owned parsing and error response boundaries."""

import gzip
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
import urllib.error
import urllib.parse
import urllib.request

from arcgen import checks, free_scaffold, scaffold
from arcgen.requirements import Requirement, Tree


JSON_BODY_BYTES = 10 * 1024 * 1024


ROUTES = '''import type {Express} from 'express';
import type Database from 'better-sqlite3';
export function registerRoutes(app: Express, db: Database.Database) {
  let calls = 0;
  db.exec('CREATE TABLE payloads (id INTEGER PRIMARY KEY, body TEXT NOT NULL)');
  app.post('/api/echo', (request, response) => {
    calls++;
    response.json({body: request.body, calls});
  });
  app.post('/api/payload', (request, response) => {
    calls++;
    db.prepare('INSERT OR REPLACE INTO payloads (id, body) VALUES (1, ?)').run(JSON.stringify(request.body));
    response.status(201).json({saved:true});
  });
  app.get('/api/payload', (_request, response) => {
    const row = db.prepare('SELECT body FROM payloads WHERE id = 1').get() as {body:string} | undefined;
    response.json(row ? JSON.parse(row.body) : null);
  });
  app.get('/api/calls', (_request, response) => response.json({calls}));
  app.get('/api/denied', (_request, response) => response.status(422).json({error:'Fixture business condition'}));
  app.get('/api/throw', () => { throw new Error('Fixture runtime failure'); });
  app.get('/api/parser-like', () => {
    throw Object.assign(new Error('Fixture downstream failure'), {status:400, type:'entity.parse.failed'});
  });
  app.get('/api/partial', (_request, response, next) => {
    response.type('application/json').write('{"complete":');
    setTimeout(() => next(new Error('Fixture partial response failure')), 30);
  });
}
'''


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached Node and local HTTP')
class AppErrorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            raise unittest.SkipTest('provide cached ARC_TEST_APP_MODULES')
        directory = TemporaryDirectory(prefix='arc-app-errors-')
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name)
        shutil.copytree(free_scaffold.TEMPLATE, cls.root, dirs_exist_ok=True)
        tree = Tree('R', {'R': Requirement('R', 'Records', '', None)})
        scaffold.write(cls.root, free_scaffold.spec(tree))
        (cls.root / 'node_modules').symlink_to(Path(modules).resolve())
        (cls.root / 'backend/src/api/register.ts').write_text(ROUTES)
        errors = checks.typecheck(cls.root)
        if errors:
            raise AssertionError(errors)
        code, text = checks.build(cls.root)
        if code:
            raise AssertionError(text)
        cls.server = checks.Server(cls.root, 'app-errors')
        cls.addClassCleanup(cls.server.stop)
        if not cls.server.start(15):
            raise AssertionError(cls.server.log_tail())

    def request(self, path, data=None, headers=None, *, chunked=False):
        if chunked:
            connection = http.client.HTTPConnection(urllib.parse.urlsplit(self.server.url).netloc, timeout=5)
            try:
                body = (data[i:i + 16_384] for i in range(0, len(data), 16_384))
                connection.request('POST', path, body=body, headers=headers or {}, encode_chunked=True)
                with connection.getresponse() as response:
                    return response.status, json.loads(response.read())
            finally:
                connection.close()
        request = urllib.request.Request(self.server.url + path, data=data, headers=headers or {})
        try:
            response = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=3)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, json.loads(response.read())

    def test_invalid_parser_input_is_client_error_without_route_execution_or_body_logging(self):
        sentinel = 'SYNTHETIC_INPUT_MUST_NOT_BE_LOGGED'
        before = self.request('/api/calls')[1]['calls']
        invalid = [
            (('{"note":"' + sentinel).encode(), {}, 400, 'Invalid request body'),
            (b'42', {}, 400, 'Invalid request body'),  # Preserve express.json's strict object/array policy.
            (b'{}', {'Content-Type':'application/json; charset=iso-8859-1'}, 415, 'Unsupported request encoding'),
            (b'{}', {'Content-Encoding':'unsupported-fixture'}, 415, 'Unsupported request encoding'),
            (b'not a gzip stream', {'Content-Encoding':'gzip'}, 400, 'Invalid request body'),
        ]
        for body, headers, status, message in invalid:
            with self.subTest(status=status, headers=headers, length=len(body)):
                result = self.request('/api/echo', body, {'Content-Type':'application/json', **headers})
                self.assertEqual(result, (status, {'error':message}))
        self.assertEqual(self.request('/api/calls')[1]['calls'], before)
        self.assertNotIn(sentinel, self.server.log_path.read_text())
        self.assertEqual(self.request('/api/health'), (200, {'status':'ok'}))

    def test_valid_bodies_and_application_errors_keep_their_own_semantics(self):
        value = {'text':'ordinary value', 'items':[1, 2], 'empty':None}
        encoded = json.dumps(value).encode()
        for body, headers in [(encoded, {}), (gzip.compress(encoded), {'Content-Encoding':'gzip'})]:
            with self.subTest(headers=headers):
                status, result = self.request('/api/echo', body, {'Content-Type':'application/json', **headers})
                self.assertEqual((status, result['body']), (200, value))
        status, result = self.request('/api/echo', b'not JSON', {'Content-Type':'text/plain'})
        self.assertEqual(status, 200)
        self.assertNotIn('body', result, 'JSON parsing still skips other content types')
        self.assertEqual(self.request('/api/denied'), (422, {'error':'Fixture business condition'}))
        for path in ('/api/throw', '/api/parser-like'):
            self.assertEqual(self.request(path), (500, {'error':'Internal server error'}))
        log = self.server.log_path.read_text()
        self.assertIn('Fixture runtime failure', log)
        self.assertIn('Fixture downstream failure', log)

    def test_multibyte_document_and_batch_bodies_persist_without_loss(self):
        text = '文档📘\\\"\n' * 30_000
        values = [{'text':text}, [{'index':i, 'text':text[:20_000]} for i in range(10)]]
        for value in values:
            encoded = json.dumps(value, ensure_ascii=False).encode('utf-8')
            self.assertGreater(len(encoded), 102_400)
            for body, headers in [(encoded, {}), (gzip.compress(encoded), {'Content-Encoding':'gzip'})]:
                with self.subTest(array=isinstance(value, list), compressed=bool(headers)):
                    self.assertEqual(self.request('/api/payload', body,
                        {'Content-Type':'application/json', **headers}), (201, {'saved':True}))
                    self.assertEqual(self.request('/api/payload'), (200, value))

    def test_json_limit_counts_complete_decompressed_bytes_for_each_transport(self):
        sentinel = 'SYNTHETIC_LIMIT_INPUT_MUST_NOT_BE_LOGGED'
        prefix, suffix = ('{"text":"' + sentinel).encode(), b'"}'
        exact = prefix + b'x' * (JSON_BODY_BYTES - len(prefix) - len(suffix)) + suffix
        too_large = exact[:-2] + b'x' + suffix
        self.assertEqual(len(exact), JSON_BODY_BYTES)
        self.assertEqual(len(too_large), JSON_BODY_BYTES + 1)
        for compressed in (False, True):
            headers = {'Content-Type':'application/json'}
            if compressed:
                headers['Content-Encoding'] = 'gzip'
            for chunked in (False, True):
                with self.subTest(compressed=compressed, chunked=chunked):
                    before = self.request('/api/calls')[1]['calls']
                    body = gzip.compress(exact) if compressed else exact
                    self.assertEqual(self.request('/api/payload', body, headers, chunked=chunked),
                        (201, {'saved':True}))
                    body = gzip.compress(too_large) if compressed else too_large
                    self.assertEqual(self.request('/api/payload', body, headers, chunked=chunked),
                        (413, {'error':'Request body too large'}))
                    self.assertEqual(self.request('/api/calls')[1]['calls'], before + 1,
                        'over-limit requests must not reach the application')
                    self.assertEqual(self.request('/api/payload'), (200, json.loads(exact)),
                        'rejected input must not replace the prior complete value')
        self.assertNotIn(sentinel, self.server.log_path.read_text())
        self.assertEqual(self.request('/api/health'), (200, {'status':'ok'}))

    def test_error_after_response_headers_terminates_the_partial_body(self):
        script = r'''
const assert = require('node:assert/strict');
const http = require('node:http');
(async () => {
  const outcome = await new Promise((resolve, reject) => {
    let settled = false;
    const finish = value => { if (!settled) { settled = true; clearTimeout(timer); resolve(value); } };
    const request = http.get(process.argv[1] + '/api/partial', response => {
      assert.equal(response.statusCode, 200);
      let body = '';
      response.on('data', chunk => { body += chunk; });
      response.on('aborted', () => finish({kind:'aborted', body}));
      response.on('end', () => finish({kind:'ended', body}));
      response.on('error', () => {}); // The aborted event above is the portable transport outcome.
    });
    const timer = setTimeout(() => { finish({kind:'timeout'}); request.destroy(); }, 2000);
    request.on('error', error => { if (!settled) { clearTimeout(timer); reject(error); } });
  });
  assert.deepEqual(outcome, {kind:'aborted', body:'{"complete":'});
})().catch(error => { console.error(error); process.exitCode = 1; });
'''
        result = subprocess.run(['node', '-e', script, self.server.url], cwd=self.root,
            capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.request('/api/health'), (200, {'status':'ok'}))


if __name__ == '__main__':
    unittest.main()
