"""Shared cookie parsing must not turn unrelated browser state into a session error."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import free_scaffold


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for Node controls')
class CookieHelpersTest(unittest.TestCase):
    def probe(self, body):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        with TemporaryDirectory(prefix='arc-cookie-helpers-') as directory:
            root = Path(directory)
            (root / 'node_modules').symlink_to(Path(modules).resolve())
            shutil.copyfile(free_scaffold.TEMPLATE / 'backend/src/lib/util.ts', root / 'util.ts')
            script = root / 'probe.cjs'
            script.write_text(r'''
const assert = require('node:assert/strict');
const ts = require('typescript');
const code = ts.transpileModule(require('node:fs').readFileSync('util.ts', 'utf8'), {
  compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022}
}).outputText;
const helper = {};
require('node:vm').runInNewContext(code, {exports:helper, require, Buffer});
const {cookies} = helper;
const read = cookie => cookies({headers:{cookie}});
''' + '\n(async () => {\n' + body + '\n})().catch(error => { console.error(error); process.exitCode=1; });\n')
            result = subprocess.run(['node', str(script)], cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_each_value_decodes_once_without_erasing_neighboring_or_literal_values(self):
        self.probe(r'''
const parsed = read('zoom=125%; theme=dark%20blue; broken=%E0%A4%A; token=a=b; theme=night%2Bday; literal=a+b');
assert.equal(parsed.zoom, '125%');
assert.equal(parsed.theme, 'night+day'); // Existing last-name-wins policy.
assert.equal(parsed.broken, '%E0%A4%A');
assert.equal(parsed.token, 'a=b');
assert.equal(parsed.literal, 'a+b');
assert.equal(read('value=%2520').value, '%20');
assert.equal(read('value=%E9%9B%AA').value, '\u96ea');
assert.equal(read('value=%3B%3D').value, ';=');
for (const raw of ['%', '%2', '%GG', '%FF', '%E0%A4', '%20broken%']) {
  const values = read(`before=first%20value; value=${raw}; after=last%20value`);
  assert.equal(values.before, 'first value');
  assert.equal(values.value, raw);
  assert.equal(values.after, 'last value');
}
assert.equal(read(' empty = ; skip; =ignored; valid = yes ').empty, '');
assert.equal(read(' empty = ; skip; =ignored; valid = yes ').valid, 'yes');
assert.equal(Object.keys(read(undefined)).length, 0);
assert.equal(Object.keys(read('')).length, 0);
''')

    def test_bad_preference_does_not_break_valid_session_or_authorize_invalid_session(self):
        self.probe(r'''
const express = require('express');
const {once} = require('node:events');
const app = express();
app.get('/api/identity', (request, response) => {
  const values = cookies(request);
  if (values.ticket !== 'local-session') return response.status(401).json({error:'Signed out'});
  response.json({account:'fixture-account', zoom:values.zoom, view:values.view});
});
app.use((error, _request, response, _next) => response.status(500).json({error:error.name}));
const server = app.listen(0, '127.0.0.1');
await once(server, 'listening');
try {
  const url = `http://127.0.0.1:${server.address().port}/api/identity`;
  for (const header of ['zoom=125%; ticket=local-session; view=list%20view',
                        'ticket=local-session; zoom=125%; view=list%20view']) {
    const response = await fetch(url, {headers:{cookie:header}});
    assert.equal(response.status, 200);
    assert.deepEqual(await response.json(), {account:'fixture-account', zoom:'125%', view:'list view'});
  }
  for (const header of ['zoom=125%', 'zoom=125%; ticket=wrong', 'ticket=local-session%']) {
    const response = await fetch(url, {headers:{cookie:header}});
    assert.equal(response.status, 401);
    assert.deepEqual(await response.json(), {error:'Signed out'});
  }
} finally {
  server.closeAllConnections();
  await new Promise(resolve => server.close(resolve));
}
''')


if __name__ == '__main__':
    unittest.main()
