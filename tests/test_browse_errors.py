"""Browser failure excerpts retain the observed difference without unbounded logs."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import acceptance, browse
from arcgen.requirements import Requirement, Tree


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for Node controls')
class BrowseErrorsTest(unittest.TestCase):
    def test_excerpt_bounds_and_late_viewport_evidence(self):
        outside = '  - element is outside of the viewport'
        short = 'Expected: Ready\nReceived: Ready now'
        messages = [short, '\n'.join(f'line {i}' for i in range(24)),
                    '\n'.join(f'line {i}' for i in range(60)), 'x' * 8000,
                    'x' * 8000 + '\n' + outside,
                    '\n'.join(['problem', outside] + ['x'] * 100),
                    '\n'.join(['problem'] + ['x'] * 100 + [outside]),
                    '\n'.join(['problem', outside, outside] + ['x'] * 100),
                    '\U0001f642' * 2000, 'x' + '\U0001f642' * 2000]
        helper = Path(browse.__file__).with_name('browse_errors.cjs')
        command = 'const {excerpt}=require(process.argv[1]); let s=""; process.stdin.on("data",d=>s+=d); ' \
                  'process.stdin.on("end",()=>console.log(JSON.stringify(JSON.parse(s).map(excerpt))));'
        result = subprocess.run(['node', '-e', command, str(helper)], input=json.dumps(messages),
                                text=True, capture_output=True, check=True, timeout=10)
        values = json.loads(result.stdout)
        self.assertEqual(values[:2], messages[:2])
        for source, value in zip(messages[2:], values[2:]):
            self.assertLessEqual(len(value), 2400)
            self.assertLessEqual(len(value.splitlines()), 24)
            self.assertIn('... (error excerpt truncated)', value)
            self.assertEqual(value.count('element is outside of the viewport'), int(outside in source))
            value.encode('utf-8')  # Truncation must not leave half of a surrogate pair.

    def test_browser_text_difference_survives_the_excerpt(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            acceptance.setup(output)
            harness = output / '.arcgen/harness'
            existing = os.getenv('ARC_TEST_HARNESS')
            if not existing:
                self.skipTest('use an existing Chromium harness; do not install dependencies')
            for name in ('node_modules', 'browsers'):
                (harness / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            (output / 'package.json').write_text('{"scripts":{"build":"node --version"}}')
            server = output / 'backend/dist/server.js'
            server.parent.mkdir(parents=True)
            server.write_text('''require('node:http').createServer((req, res) => {
  res.setHeader('Content-Type', 'text/html');
  res.end('<div role="status" aria-label="Summary">  Ready\\n  for review  </div>' +
    '<div role="gridcell" aria-label="State"><div>Ready</div><div>Extra detail</div></div>' +
    '<button>Unreached</button>');
}).listen(process.env.PORT, function () {
  console.log('Application listening at http://localhost:' + this.address().port);
});''')
            tree = Tree('R', {'R': Requirement('R', 'Review queue', '', None)})
            report = browse.run(output, tree, browse.parse('goto /\n'
                'expect-text status Summary = Ready for review\n'
                'expect-text gridcell State = Ready\nclick button Unreached'))
            evidence = report.split('Page:', 1)[0]
            self.assertIn('ok   expect-text status Summary = Ready for review', evidence)
            self.assertIn('FAIL expect-text gridcell State = Ready', evidence)
            self.assertIn('Extra detail', evidence)
            self.assertNotIn('ok   click button Unreached', report)


if __name__ == '__main__':
    unittest.main()
