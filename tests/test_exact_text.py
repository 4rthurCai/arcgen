"""Rendered text checks retain exact raw whitespace and non-HTML compatibility."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest

from arcgen import acceptance


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached Chromium')
class ExactTextTest(unittest.TestCase):
    def test_literal_and_rendered_text_are_both_required(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        if not harness:
            self.skipTest('provide ARC_TEST_HARNESS; no dependency installation')
        target = lambda content: '<p data-value>' + content + '</p>'
        cases = {
            'plain': (target('Dock (+12)'), 'Dock (+12)', True),
            'inline': (target('Dock <b>(+12)</b>'), 'Dock (+12)', True),
            'stacked': ('<div data-value><div>Dock</div> <div>(+12)</div></div>', 'Dock (+12)', True),
            'literal_spaces': (target('  Dock   (+12)  '), '  Dock   (+12)  ', True),
            'literal_lines': ('<pre data-value>Dock\n  (+12)\n</pre>', 'Dock\n  (+12)\n', True),
            'nonbreaking_space': (target('Dock\u00a0(+12)'), 'Dock\u00a0(+12)', True),
            'hidden_whitespace': (target('Dock <span hidden> </span>(+12)'), 'Dock  (+12)', True),
            'svg_text': ('<svg><text data-value x="5" y="20">Dock (+12)</text></svg>', 'Dock (+12)', True),
            'hidden_suffix': (target('Dock <span hidden>(+12)</span>'), 'Dock (+12)', False),
            'hidden_prefix': (target('<span hidden>Dock </span>(+12)'), 'Dock (+12)', False),
            'display_none': (target('Dock <span style="display:none">(+12)</span>'), 'Dock (+12)', False),
            'visibility_hidden': (target('Dock <span style="visibility:hidden">(+12)</span>'), 'Dock (+12)', False),
            'rendered_case': ('<p data-value style="text-transform:uppercase">Dock (+12)</p>', 'Dock (+12)', False),
            'wrong_raw_spacing': (target('Dock  (+12)'), 'Dock (+12)', False),
            'wrong_punctuation': (target('Dock +12'), 'Dock (+12)', False),
            'duplicate': (target('Dock (+12)') * 2, 'Dock (+12)', False),
        }
        tests = []
        for name, (html, wanted, _) in cases.items():
            tests.append(f"""test('{name}', async ({{page}}) => {{
  await page.setContent({json.dumps(html)});
  await expectExactText(page.locator('[data-value]'), {json.dumps(wanted)});
}});
""")
        draft = "import {test,expectExactText} from '../harness/acceptance_fixture.cjs';\n" + ''.join(tests)
        with TemporaryDirectory(prefix='arc-exact-text-') as folder:
            out = Path(folder)
            acceptance.setup(out)
            for name in ('node_modules', 'browsers'):
                (out / '.arcgen/harness' / name).symlink_to(Path(harness).resolve() / name)
            try:
                with acceptance.on_disk(out, {'text.spec.ts': draft}):
                    report = acceptance._report(out, 'text', [],
                        SimpleNamespace(log_tail=lambda: ''), {}, time.monotonic() + 90)
                self.assertTrue(acceptance.completed_report(report), report)
                self.assertEqual(report['total'], len(cases), report)
                observed = {name: row['passed'] for name, row in report['tests'].items()}
                self.assertEqual(observed, {name: passed for name, (_, _, passed) in cases.items()})
                for name, row in report['tests'].items():
                    if not cases[name][2]:
                        self.assertIn('expectExactText', report['errors'][row['error']])
            finally:
                acceptance.SUITES.pop(str(out.resolve()), None)
                acceptance.REPORTS.pop(str(out.resolve()), None)


if __name__ == '__main__':
    unittest.main()
