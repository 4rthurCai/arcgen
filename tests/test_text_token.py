"""An identifier must occur in both the rendered text and its containing DOM text."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest

from arcgen import acceptance


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached Chromium')
class TextTokenTest(unittest.TestCase):
    def test_readable_token_preserves_scope_case_and_raw_boundaries(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        if not harness:
            self.skipTest('provide ARC_TEST_HARNESS; no dependency installation')
        cases = {
            'plain': ('J7 ready', True),
            'inline': ('<span>J</span><b>7</b> ready', True),
            'stacked': ('<div>J7</div> <div>Ready</div>', True),
            'punctuation': ('(J7)', True),
            'visible_with_hidden_decoy': ('<span hidden>Old </span><b>J7</b> ready', True),
            'hidden': ('<span hidden>J7 </span>Ready', False),
            'display_none': ('<span style="display:none">J7 </span>Ready', False),
            'visibility_hidden': ('<span style="visibility:hidden">J7 </span>Ready', False),
            'wrong_record': ('J8 ready', False),
            'raw_joined': ('<div>J7</div><div>Ready</div>', False),
            'rendered_case': ('<span style="text-transform:lowercase">J7</span> ready', False),
        }
        tests = []
        for name, (content, _) in cases.items():
            html = '<table><tbody><tr><td>' + content + '</td></tr></tbody></table><aside>J7</aside>'
            tests.append(f"""test('{name}', async ({{page}}) => {{
  await page.setContent({json.dumps(html)});
  await expectTextToken(page.getByRole('cell'), 'J7');
}});
""")
        draft = "import {test,expectTextToken} from '../harness/acceptance_fixture.cjs';\n" + ''.join(tests)
        with TemporaryDirectory(prefix='arc-text-token-') as folder:
            out = Path(folder)
            acceptance.setup(out)
            for name in ('node_modules', 'browsers'):
                (out / '.arcgen/harness' / name).symlink_to(Path(harness).resolve() / name)
            try:
                with acceptance.on_disk(out, {'tokens.spec.ts': draft}):
                    report = acceptance._report(out, 'tokens', [],
                        SimpleNamespace(log_tail=lambda: ''), {}, time.monotonic() + 90)
                self.assertTrue(acceptance.completed_report(report), report)
                self.assertEqual(report['total'], len(cases), report)
                observed = {name: row['passed'] for name, row in report['tests'].items()}
                self.assertEqual(observed, {name: passed for name, (_, passed) in cases.items()})
                for name, row in report['tests'].items():
                    if not cases[name][1]:
                        self.assertIn('expectTextToken', report['errors'][row['error']])
            finally:
                acceptance.SUITES.pop(str(out.resolve()), None)
                acceptance.REPORTS.pop(str(out.resolve()), None)


if __name__ == '__main__':
    unittest.main()
