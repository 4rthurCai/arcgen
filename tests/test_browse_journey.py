"""A longer neutral journey must retain setup, verify saved state and stay bounded."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import acceptance, browse
from arcgen.requirements import Requirement, Tree


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'Requires cached Chromium')
class BrowseJourneyTest(unittest.TestCase):
    def test_long_setup_reload_and_failures_keep_the_same_isolated_state(self):
        existing = os.getenv('ARC_TEST_HARNESS')
        if not existing:
            self.skipTest('Set ARC_TEST_HARNESS; this test never installs dependencies')
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            for name in ('node_modules', 'browsers'):
                (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            (out / 'package.json').write_text('{"scripts":{"build":"node --version"}}')
            server = out / 'backend/dist/server.js'
            server.parent.mkdir(parents=True)
            source = '''const fs = require('node:fs');
const persist = true;
const store = process.env.DATABASE_URL;
let items = fs.existsSync(store) ? JSON.parse(fs.readFileSync(store)) : [];
require('node:http').createServer((req,res) => {
  if (req.url === '/api/health') return res.end('ok');
  if (req.url === '/items' && req.method === 'POST') {
    let text = ''; req.on('data', part => text += part);
    req.on('end', () => { if (persist) items.push(text);
      fs.writeFileSync(store, JSON.stringify(items)); res.end('Saved'); }); return;
  }
  if (req.url === '/items') { res.setHeader('Content-Type','application/json'); return res.end(JSON.stringify(items)); }
  res.setHeader('Content-Type','text/html');
  res.end(`<label>Label<input id="label"></label><button id="add">Add</button>
    <output id="count" aria-label="Count"></output><output id="feedback"></output><ul id="items"></ul>
    <script>
      async function render() {
        const values = await fetch('/items').then(r => r.json());
        document.getElementById('count').textContent = String(values.length);
        const list = document.getElementById('items'); list.replaceChildren();
        for (const value of values) { const row = document.createElement('li'); row.textContent = value; list.append(row); }
      }
      document.getElementById('add').onclick = async () => {
        const response = await fetch('/items', {method:'POST', body:document.getElementById('label').value});
        document.getElementById('feedback').textContent = await response.text(); await render();
      };
      render();
    </script>`);
}).listen(process.env.PORT, '127.0.0.1', function () {
  console.log('Application listening at http://localhost:' + this.address().port);
});'''
            server.write_text(source)
            tree = Tree('R', {'R': Requirement('R', 'Queue', '', None)})
            actions = ['goto /']
            for index in range(1, 12):
                actions += [f'fill Label = Item {index}', 'click button Add', f'expect text Item {index}',
                            f'expect-text status Count = {index}']
            actions += ['reload', 'expect-text status Count = 11']
            journey = '\n'.join(actions)
            self.assertEqual(len(actions), 47)
            with patch.object(browse, 'MAX_STEPS', 40), self.assertRaisesRegex(ValueError, 'Received 47 steps'):
                browse.parse(journey)
            result = browse.run(out, tree, browse.parse(journey))
            self.assertNotIn('FAIL ', result, result)
            self.assertEqual(result.count('ok   '), 47, result)
            self.assertEqual(result.count('ok   expect-text status Count = 11'), 2, result)
            stored = out / '.arcgen/runtime/browse.db'
            self.assertEqual(json.loads(stored.read_text()), [f'Item {i}' for i in range(1, 12)])
            # A second call gets a new store; it cannot accidentally reuse the successful setup.
            reset = browse.run(out, tree, browse.parse('goto /\nexpect-text status Count = 0'))
            self.assertIn('ok   expect-text status Count = 0', reset, reset)
            # A success message without the stored record is still a failed journey, stopped at that check.
            server.write_text(source.replace('const persist = true;', 'const persist = false;'))
            false_success = browse.run(out, tree, browse.parse(journey))
            self.assertIn('ok   click button Add\nFAIL expect text Item 1', false_success, false_success)
            self.assertNotIn('ok   fill Label = Item 2', false_success)
            self.assertEqual(json.loads(stored.read_text()), [])
            self.assertEqual(browse.TIMEOUT, 180)


if __name__ == '__main__':
    unittest.main()
