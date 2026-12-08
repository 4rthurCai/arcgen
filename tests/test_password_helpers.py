"""Validate the compiler's stored password protocol using synthetic values only."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import free_scaffold


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for Node controls')
class PasswordHelpersTest(unittest.TestCase):
    def probe(self, body):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        with TemporaryDirectory(prefix='arc-password-helpers-') as directory:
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
const exportsForProbe = {};
require('node:vm').runInNewContext(code, {exports:exportsForProbe, require, Buffer});
const {hashPassword, verifyPassword} = exportsForProbe;
''' + body, encoding='utf-8')
            result = subprocess.run(['node', str(script)], cwd=root, capture_output=True,
                                    text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_valid_hashes_accept_only_the_original_password(self):
        self.probe(r'''
for (const password of ['Sample passphrase', '', 'Unicode \u03bb\u96ea']) {
  const first = hashPassword(password), second = hashPassword(password);
  assert.match(first, /^scrypt\$[0-9a-f]{32}\$[0-9a-f]{128}$/);
  assert.notEqual(first, second);
  assert.equal(verifyPassword(password, first), true);
  assert.equal(verifyPassword(password + 'different', first), false);
  const [scheme, salt, digest] = first.split('$');
  assert.equal(verifyPassword(password, `${scheme}$${salt}$${digest.toUpperCase()}`), true);
}
''')

    def test_malformed_or_truncated_encodings_fail_closed(self):
        self.probe(r'''
const password = 'Local synthetic passphrase';
const stored = hashPassword(password);
const [scheme, salt, digest] = stored.split('$');
const invalid = [null, undefined, '', 'plain text',
  `${scheme}$${salt}$zz`, `${scheme}$${salt}$${digest.slice(0, 2)}`,
  `${scheme}$${salt}$${digest.slice(0, -1)}`, `${scheme}$${salt}$${digest}z`,
  stored + '\n', stored + '\r', stored + '\r\n',
  `${scheme}$${salt}$${digest}$extra`, `${scheme}$${salt}$${digest}$`,
  `${scheme}$$${digest}`, `${scheme}$${salt}$`, `other$${salt}$${digest}`,
  `${scheme}$short$${require('node:crypto').scryptSync(password, 'short', 64).toString('hex')}`];
for (const encoding of invalid) {
  assert.equal(verifyPassword(password, encoding), false, 'reject malformed stored encoding');
  assert.equal(verifyPassword('different', encoding), false, 'reject before accepting any password');
}
''')


if __name__ == '__main__':
    unittest.main()
