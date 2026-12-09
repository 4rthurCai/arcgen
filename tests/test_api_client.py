"""Observe the shared client's change notifications without a model or server."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import free_scaffold


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for Node controls')
class ApiClientTest(unittest.TestCase):
    def test_reserved_response_metadata_keeps_the_payload_and_client_types(self):
        self.probe(r'''
const payload = {status:'draft', ok:'pending', data:{id:'record-a'}, title:'Cedar', error:'business note'};
request = async () => new Response(JSON.stringify(payload), {status:202});
for (const read of [() => api('GET','/records'), () => api('/records')]) {
  const result = await read();
  assert.equal(result.status, 202);
  assert.equal(result.ok, true);
  assert.equal(result.title, 'Cedar');
  assert.equal(result.error, 'business note');
  assert.equal(JSON.stringify(result.data), JSON.stringify(payload));
}
for (const error of [7, {reason:'business condition'}, null]) {
  request = async () => new Response(JSON.stringify({error, value:'Cedar'}));
  const result = await api('/records');
  assert.equal(result.error, undefined);
  assert.equal(result.data.value, 'Cedar');
  assert.equal(JSON.stringify(result.data.error), JSON.stringify(error));
}
request = async () => new Response('null');
assert.equal((await api('/records')).data, null);
''')
        with TemporaryDirectory(prefix='arc-api-types-') as directory:
            root = Path(directory)
            (root / 'node_modules').symlink_to(Path(os.environ['ARC_TEST_APP_MODULES']).resolve())
            shutil.copyfile(free_scaffold.TEMPLATE / 'frontend/src/lib/api.ts', root / 'api.ts')
            (root / 'consumer.ts').write_text('''import {api, type ApiResponse} from './api';
type Payload = {status:'draft'; ok:'pending'; data:{id:string}; title:string; error:string};
declare const response: ApiResponse<Payload>;
response.status.toFixed();
const ok: boolean = response.ok;
const raw: Payload = response.data;
const businessStatus: 'draft' = response.data.status;
const businessOk: 'pending' = response.data.ok;
response.data.data.id.toUpperCase();
response.title.toUpperCase();
const error: string | undefined = response.error;
// @ts-expect-error HTTP metadata is not the business status.
const wrongStatus: 'draft' = response.status;
// @ts-expect-error HTTP metadata is not the business flag.
const wrongOk: 'pending' = response.ok;
// @ts-expect-error The payload wrapper does not expose its nested ID directly.
response.data.id.toUpperCase();

declare const union: ApiResponse<{kind:'card'; status:'draft'; headline:string} | {kind:'note'; status:'saved'; body:string}>;
union.status.toFixed();
if (union.kind === 'card') {
  union.headline.toUpperCase();
  // @ts-expect-error Preserve discriminated non-metadata fields.
  union.body.toUpperCase();
} else union.body.toUpperCase();

declare const values: ApiResponse<readonly string[]>;
values.status.toFixed();
values.data.map(value => value.toUpperCase());
// @ts-expect-error Arrays remain inside data, without flattened array methods.
values.map(value => value);
// @ts-expect-error Preserve a readonly payload.
values.data.push('extra');
declare const text: ApiResponse<string>;
text.data.toUpperCase();
// @ts-expect-error Primitive methods are not flattened.
text.toUpperCase();
declare const unknownValue: ApiResponse<unknown>;
unknownValue.status.toFixed();
// @ts-expect-error Unknown payload fields remain unknown.
unknownValue.title.toUpperCase();
declare const fields: ApiResponse<Record<string,string>>;
fields.status.toFixed();
fields.data['status'].toUpperCase();

declare const numericError: ApiResponse<{error:7; value:string}>;
const errorCode: 7 = numericError.data.error;
numericError.data.value.toUpperCase();
// @ts-expect-error A numeric business error is not the optional string convenience field.
const topErrorCode: 7 = numericError.error;
declare const variants: ApiResponse<{kind:'number'; error:7; value:string} | {kind:'object'; error:{reason:string}; value:string}>;
if (variants.data.kind === 'number') {
  const code: 7 = variants.data.error;
} else variants.data.error.reason.toUpperCase();
declare const optionalError: ApiResponse<{error?:{reason:string}; value:string}>;
optionalError.data.error?.reason.toUpperCase();
declare const noDeclaredError: ApiResponse<{value:string}>;
const fallback: string | undefined = noDeclaredError.data.error;
declare const empty: ApiResponse<null>;
const nullBody: null = empty.data;
const realNull: ApiResponse<null>['data'] = null;
// @ts-expect-error A JSON null payload cannot have fields.
empty.data.value;
declare const nullable: ApiResponse<{value:string} | null>;
if (nullable.data !== null) nullable.data.value.toUpperCase();

api('/records').then(result => result.unpublished());
api<any>('GET','/records').then(result => result.unpublished());
api<Payload>('/records').then(result => result.data.status.toUpperCase());
api<Payload>('GET','/records').then(result => result.status.toFixed());
''')
            result = subprocess.run(['node', 'node_modules/typescript/bin/tsc', '--noEmit',
                '--skipLibCheck', '--strict', '--target', 'ES2022', '--moduleResolution', 'node', 'consumer.ts'],
                cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_interrupted_mutations_refresh_mounted_peers_in_a_real_browser(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached ARC_TEST_APP_MODULES and ARC_TEST_HARNESS')
        with TemporaryDirectory(prefix='arc-api-browser-') as directory:
            root = Path(directory)
            (root / 'node_modules').symlink_to(Path(modules).resolve())
            shutil.copyfile(free_scaffold.TEMPLATE / 'frontend/src/lib/api.ts', root / 'api.ts')
            shutil.copyfile(Path(__file__).parent / 'fixtures/api-client/refresh.cjs', root / 'refresh.cjs')
            result = subprocess.run(['node', str(root / 'refresh.cjs'), str(Path(harness).resolve())],
                cwd=root, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            rows = json.loads(result.stdout)
            self.assertEqual(len(rows), 9)
            self.assertTrue(all(row['writes'] == 1 for row in rows))

    def probe(self, body):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        with TemporaryDirectory(prefix='arc-api-notifications-') as directory:
            root = Path(directory)
            (root / 'node_modules').symlink_to(Path(modules).resolve())
            shutil.copyfile(free_scaffold.TEMPLATE / 'frontend/src/lib/api.ts', root / 'api.ts')
            source = r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');
let subscribe, snapshot, request;
const apiExports = {};
const source = ts.transpileModule(fs.readFileSync('api.ts', 'utf8'), {
  compilerOptions: {module:ts.ModuleKind.CommonJS, target:ts.ScriptTarget.ES2022}
}).outputText;
vm.runInNewContext(source, {
  exports:apiExports, FormData, Blob, URLSearchParams, ArrayBuffer, Headers,
  fetch: (...args) => request(...args),
  require: name => {
    assert.equal(name, 'react');
    return {useSyncExternalStore: (listen, read) => {
      subscribe = listen; snapshot = read; return read();
    }};
  }
});
const {api, useDataVersion} = apiExports;
assert.equal(useDataVersion(), 0);
'''
            script = root / 'probe.cjs'
            script.write_text(source + '\n(async () => {\n' + body +
                              '\n})().catch(error => {console.error(error); process.exitCode=1;});\n')
            result = subprocess.run(['node', str(script)], cwd=root, capture_output=True,
                                    text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_read_only_requests_do_not_invalidate_their_own_subscribers(self):
        self.probe(r'''
for (const method of ['get', 'HEAD', 'options']) {
  for (const fetchStyle of [false, true]) {
    let calls = 0, notifications = 0;
    const reads = [];
    request = async (_path, options) => {
      calls++;
      assert.equal(options.method, method.toUpperCase());
      return new Response(null, {status:204});
    };
    const read = () => fetchStyle ? api('/records', {method}) : api(method, '/records');
    const stop = subscribe(() => {
      notifications++;
      // Bound the faulty implementation's feedback cycle so the control terminates.
      if (calls < 3) reads.push(read());
    });
    const value = await read();
    for (let index = 0; index < reads.length; index++) await reads[index];
    stop();
    assert.equal(value.status, 204);
    assert.equal(value.data, null);
    assert.equal(calls, 1, method + ' must not schedule another read');
    assert.equal(notifications, 0, method + ' is read-only');
    assert.equal(snapshot(), 0);
  }
}
''')

    def test_completed_changes_notify_once_but_failures_and_reads_do_not(self):
        self.probe(r'''
const observed = [];
const stop = subscribe(() => observed.push(snapshot()));
const pending = [];
request = (path, options) => new Promise((resolve, reject) => pending.push({path, options, resolve, reject}));
const read = api('GET', '/records');
const change = api('/records/one', {method:'patch', body:{title:'Cedar'}});
assert.equal(snapshot(), 0, 'starting a request is not a completed change');
pending[1].resolve(new Response('{"title":"Cedar"}'));
assert.equal((await change).data.title, 'Cedar');
assert.equal(snapshot(), 1);
pending[0].resolve(new Response('{"title":"Earlier"}'));
assert.equal((await read).data.title, 'Earlier');
assert.deepEqual(observed, [1], 'a late read does not publish a data change');

request = async () => new Response('{"error":"Denied"}', {status:403});
assert.equal((await api('DELETE', '/records/one')).error, 'Denied');
request = async () => { throw new DOMException('Cancelled', 'AbortError'); };
await assert.rejects(api('POST', '/records'), {name:'AbortError'});
assert.deepEqual(observed, [1]);

request = async () => new Response(null, {status:204});
for (const method of ['POST', 'put', 'PATCH', 'DELETE', 'LINK']) {
  await api(method, '/records');
  await api('/records', {method});
}
assert.deepEqual(observed, Array.from({length:11}, (_, index) => index + 1));
stop();
await api('POST', '/records');
assert.equal(snapshot(), 12);
assert.equal(observed.length, 11, 'an unsubscribed observer is not notified');
''')

    def test_mutation_body_interruption_invalidates_without_changing_the_error(self):
        self.probe(r'''
const observed = [];
const stop = subscribe(() => observed.push(snapshot()));
for (const [method, status, changes] of [
  ['POST', 200, true], ['PATCH', 201, true], ['PUT', 202, true],
  ['POST', 409, false], ['DELETE', 500, false], ['GET', 200, false], ['OPTIONS', 200, false]
]) {
  let controller, requests = 0;
  const body = new ReadableStream({start(stream) { controller = stream; }});
  request = async () => { requests++; return new Response(body, {status}); };
  const before = snapshot();
  const pending = api('/records/one', {method});
  await Promise.resolve();
  assert.equal(snapshot(), before, 'headers alone must not change normal notification timing');
  const failure = new Error('interrupted response body');
  controller.error(failure);
  await assert.rejects(pending, error => error === failure, 'retain the original body-read error');
  assert.equal(snapshot(), before + Number(changes), method + ' ' + status);
  assert.equal(requests, 1, 'never resend the mutation');
}
for (const status of [202, 204, 304]) {
  request = async () => new Response(null, {status});
  const before = snapshot();
  assert.equal((await api('POST', '/records/one')).status, status);
  assert.equal(snapshot(), before + Number(status < 300));
}
assert.deepEqual(observed, [1, 2, 3, 4, 5]);
stop();
''')
