"""Keep an author's source-scoped line observations independent of DOM layout."""

import html
import json
import os
from pathlib import Path
import shutil
import time
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_drafts, free_scaffold, llm
from arcgen.requirements import Requirement, Tree


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript and Chromium')
class MultilineEvidenceTest(unittest.TestCase):
    def test_authored_split_and_combined_observations_keep_their_missing_line_failures(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached ARC_TEST_APP_MODULES and ARC_TEST_HARNESS')
        cases = {'SPLIT': ('split', None), 'NO_FIRST': ('split', 0),
            'NO_SECOND': ('split', 1), 'COMBINED': ('combined', None),
            'INCOMPLETE': ('combined', 1)}
        scenarios, bodies, pages, assertions = [], [], {}, {}
        for sid, (layout, missing) in cases.items():
            then = ('The Itinerary region shows both lines in its outbound and return panels.'
                if layout == 'split' else 'The Itinerary region displays both lines as a multiline value.')
            scenarios.append({'id': sid, 'steps': [{'id': 'STEP-' + sid,
                'When': 'Fill Notes with East followed by a newline and West, then save.', 'Then': then}]})
            checks = ("await expect(itinerary.getByText('East', {exact:true})).toBeVisible();\n"
                      "await expect(itinerary.getByText('West', {exact:true})).toBeVisible();"
                if layout == 'split' else
                "await expect(itinerary.getByText('East\\nWest', {exact:true})).toBeVisible();")
            assertions[sid] = checks
            bodies.append(f"""test('{sid} keeps the specified text', async ({{page}}) => {{
  await test.step('STEP-{sid}', async () => {{
    await page.getByLabel('Notes').fill('East\\nWest');
    await page.getByRole('button', {{name:'Save',exact:true}}).click();
    const itinerary = page.getByRole('region', {{name:'Itinerary',exact:true}});
    {checks}
  }});
}});
""")
            handler = "const lines = document.getElementById('notes').value.split('\\n');"
            if missing is not None:
                handler += f"lines[{missing}] = '';"
            if layout == 'split':
                contents = ('<section aria-label="Outbound"><p id="first"></p></section>'
                    '<section aria-label="Return"><p id="second"></p></section>')
                handler += ("document.getElementById('first').textContent = lines[0];"
                    "document.getElementById('second').textContent = lines[1];")
            else:
                contents = '<p id="value" style="white-space:pre-wrap"></p>'
                handler += "document.getElementById('value').textContent = lines.join('\\n');"
            pages[sid] = ('<label>Notes<textarea id="notes"></textarea></label>'
                f'<button onclick="{html.escape(handler, quote=True)}">Save</button>'
                f'<section aria-label="Itinerary">{contents}</section>')
        tree = Tree('R', {'R': Requirement('R', 'Travel notes', '', None, scenarios=scenarios)})
        source = "import {test,expect} from '../harness/acceptance_fixture.cjs';\n" + ''.join(bodies)
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            (out / 'node_modules').symlink_to(Path(modules).resolve())
            acceptance.setup(out)
            for name in ('node_modules', 'browsers'):
                (out / '.arcgen/harness' / name).symlink_to(Path(harness).resolve() / name)
            try:
                # The simulated author supplies only UI actions/assertions. Test fixture pages
                # are installed after normal validation, never supplied to the author.
                with patch.object(llm, 'ask_text', side_effect=lambda system, task, label, validate, **kw:
                        validate(source)) as author:
                    generated = acceptance.generate(tree, out, SimpleNamespace(result=lambda: {'ok': True}), workers=1)
                self.assertEqual(generated['listed'], len(cases), generated)
                self.assertEqual(author.call_count, 1)
                emitted, = acceptance.suite(out).values()
                emitted_bodies = acceptance_drafts.split(out, emitted)['bodies']
                for sid, checks in assertions.items():
                    self.assertIn(checks, emitted_bodies[sid])
                fixture = (f'const pages = {json.dumps(pages)};\n'
                    'test.beforeEach(async ({page}, info) => {\n'
                    '  await page.setContent(pages[info.title.split(" ")[0]]);\n});\n')
                with acceptance.on_disk(out, {'line-observations.spec.ts': emitted + fixture}):
                    result = acceptance._report(out, 'line-observations', [],
                        SimpleNamespace(log_tail=lambda: ''), {}, time.monotonic() + 60)
                passed = {name.split()[0] for name, row in result['tests'].items() if row['passed']}
                self.assertEqual((result['passed'], result['total']), (2, 5), result)
                self.assertEqual(passed, {'SPLIT', 'COMBINED'}, result)
                for name, row in result['tests'].items():
                    if not row['passed']:
                        self.assertIn('toBeVisible', result['errors'][row['error']])
            finally:
                acceptance.SUITES.pop(str(out.resolve()), None)
