"""Real exact-role controls for proactive same-scope and header/page ambiguity checks."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest

from arcgen import acceptance


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached Chromium')
class NameHazardsTest(unittest.TestCase):
    def test_exact_names_visibility_and_declared_scopes(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        if not harness:
            self.skipTest('provide ARC_TEST_HARNESS')
        script = Path(__file__).with_name('name_hazards.cjs')
        run = subprocess.run(['node', str(script)], capture_output=True, text=True, timeout=60,
            env={**os.environ, 'PLAYWRIGHT_BROWSERS_PATH': str(Path(harness) / 'browsers')})
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(len(json.loads(run.stdout)), 47)

    def test_fixture_rejects_only_confirmed_current_or_earlier_collisions(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        if not harness:
            self.skipTest('provide ARC_TEST_HARNESS')
        cases = {
            'distinct': ('<section><span id="a">Account</span><span id="b">Record</span>'
                '<a href="#" aria-labelledby="a">Open</a><button aria-labelledby="b">Open</button></section>', 'Record'),
            'overridden': ('<section><a href="#" role="menuitem">Open</a><button>Open</button></section>', 'Open'),
            'hidden': ('<section><a href="#" style="visibility:hidden">Open</a><button>Open</button></section>', 'Open'),
            'collision': ('<section><a href="#">Open</a><button>Open</button></section>', 'Open'),
            'earlier-collision': ('<section><a href="#">Open</a>'
                '<button onclick="this.parentElement.remove()">Open</button></section>', 'Open'),
            'earlier-distinct': ('<section><span id="a">Account</span><span id="b">Record</span>'
                '<a href="#" aria-labelledby="a">Open</a><button aria-labelledby="b" '
                'onclick="this.parentElement.remove()">Open</button></section>', 'Record'),
            'area-case': ('<section aria-label="Us">First</section><section aria-label="US">Second</section>'
                '<button>Continue</button>', 'Continue'),
            'area-reference': ('<span id="a">North</span><span id="b">South</span>'
                '<section aria-label="Unit" aria-labelledby="a">First</section>'
                '<section aria-label="Unit" aria-labelledby="b">Second</section><button>Continue</button>', 'Continue'),
            'area-hidden': ('<section aria-label="Unit">First</section><div aria-hidden="true">'
                '<section aria-label="Unit">Second</section></div><button>Continue</button>', 'Continue'),
            'area-collision': ('<section aria-label="Unit">First</section><section aria-label="Unit">Second</section>'
                '<button>Continue</button>', 'Continue'),
            'area-earlier-collision': ('<div id="old"><section aria-label="Unit">First</section>'
                '<section aria-label="Unit">Second</section></div>'
                '<button onclick="document.getElementById(\'old\').remove()">Continue</button>', 'Continue'),
        }
        with TemporaryDirectory(prefix='arc-name-fixture-') as directory:
            out = Path(directory)
            acceptance.setup(out)
            for name in ('node_modules', 'browsers'):
                (out / '.arcgen/harness' / name).symlink_to(Path(harness).resolve() / name, target_is_directory=True)
            draft = ["import {test,expect} from '../harness/acceptance_fixture.cjs';"]
            for case, (html, action) in cases.items():
                draft.append(f"""test('{case}', async ({{page}}) => {{
                    await page.setContent({json.dumps('<h1>Ready</h1>' + html)});
                    await page.getByRole('button', {{name:{json.dumps(action)},exact:true}}).click();
                    await expect(page.getByRole('heading', {{name:'Ready',exact:true}})).toBeVisible();
                }});""")
            with acceptance.on_disk(out, {'names.spec.ts': '\n'.join(draft)}):
                report = acceptance._report(out, 'names', [], SimpleNamespace(log_tail=lambda: ''), {}, time.monotonic() + 60)
            self.assertTrue(acceptance.completed_report(report), report)
            self.assertEqual((report['passed'], report['total']), (7, 11), report)
            failed = {name for name, row in report['tests'].items() if not row['passed']}
            self.assertEqual(failed, {'collision', 'earlier-collision', 'area-collision', 'area-earlier-collision'})
            for name in failed:
                target = 'Unit (twice in one container)' if name.startswith('area-') else 'Open'
                self.assertIn('Strict-mode hazard. Names: ' + target, report['errors'][report['tests'][name]['error']])


if __name__ == '__main__':
    unittest.main()
