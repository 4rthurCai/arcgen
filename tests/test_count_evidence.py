"""A collection bound must not relax a separate exact count on its controls."""

import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_drafts, free_scaffold, llm
from arcgen.requirements import Requirement, Tree


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript and Chromium')
class CountEvidenceTest(unittest.TestCase):
    def test_authored_control_count_is_not_a_record_bound(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached ARC_TEST_APP_MODULES and ARC_TEST_HARNESS')
        cases = {'COMMAND_OK': (['North'], ['North', 'South']),
            'COMMAND_EXTRA': (['North', 'South'], ['North', 'South']),
            'RECORD_OK': (['North'], ['North', 'South']),
            'RECORD_OVER': (['North'], ['North', 'South', 'East', 'West'])}
        scenarios, bodies, pages = [], [], {}
        for sid, (commands, records) in cases.items():
            scenarios.append({'id': sid, 'steps': [{'id': 'STEP-' + sid,
                'Given': 'North is selected.', 'When': 'Inspect Activity.',
                'Then': 'Activity shows exactly one record for the selected project and at most 3 records overall.'}]})
            checks = ("const commands = area.getByRole('button');\n"
                "await expect(commands).toHaveCount(1);\n"
                "await expect(area.getByRole('button', {name:'North',exact:true})).toBeVisible();"
                if sid.startswith('COMMAND') else
                "await expect(area.getByRole('listitem', {name:'North',exact:true})).toHaveCount(1);\n"
                "await expect.poll(() => area.getByRole('listitem').count()).toBeLessThanOrEqual(3);")
            bodies.append(f"""test('{sid} keeps the source count', async ({{page}}) => {{
  await test.step('STEP-{sid} Then', async () => {{
    const area = page.getByRole('region', {{name:'Activity',exact:true}});
    {checks}
  }});
}});
""")
            pages[sid] = ('<section aria-label="Activity"><ul>'
                + ''.join(f'<li aria-label="{name}">{name}</li>' for name in records) + '</ul>'
                + ''.join(f'<button>{name}</button>' for name in commands) + '</section>')
        source = ('The "Activity"(role=region) presents records as listitems named for each project. '
            'Exactly one project action button is shown for the selected project; '
            'its name is the selected project name.')
        tree = Tree('R', {'R': Requirement('R', 'Project activity', source, None, scenarios=scenarios)})
        draft = "import {test,expect} from '../harness/acceptance_fixture.cjs';\n" + ''.join(bodies)
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            (out / 'node_modules').symlink_to(Path(modules).resolve())
            acceptance.setup(out)
            for name in ('node_modules', 'browsers'):
                (out / '.arcgen/harness' / name).symlink_to(Path(harness).resolve() / name)
            try:
                with patch.object(llm, 'ask_text', side_effect=lambda system, task, label, validate, **kw:
                        validate(draft)) as author:
                    generated = acceptance.generate(tree, out, SimpleNamespace(result=lambda: {'ok': True}), workers=1)
                self.assertEqual(generated['listed'], len(cases), generated)
                self.assertEqual(author.call_count, 1)
                emitted, = acceptance.suite(out).values()
                split = acceptance_drafts.split(out, emitted)['bodies']
                for sid in ('COMMAND_OK', 'COMMAND_EXTRA'):
                    self.assertIn('await expect(commands).toHaveCount(1);', split[sid])
                fixture = (f'const pages = {json.dumps(pages)};\n'
                    'test.beforeEach(async ({page}, info) => {\n'
                    '  await page.setContent(pages[info.title.split(" ")[0]]);\n});\n')
                with acceptance.on_disk(out, {'counts.spec.ts': emitted + fixture}):
                    result = acceptance._report(out, 'counts', [],
                        SimpleNamespace(log_tail=lambda: ''), {}, time.monotonic() + 60)
                passed = {name.split()[0] for name, row in result['tests'].items() if row['passed']}
                self.assertEqual(passed, {'COMMAND_OK', 'RECORD_OK'}, result)
                for name, row in result['tests'].items():
                    if name.startswith('COMMAND_EXTRA'):
                        self.assertIn('toHaveCount', result['errors'][row['error']])
                    if name.startswith('RECORD_OVER'):
                        self.assertIn('toBeLessThanOrEqual', result['errors'][row['error']])
            finally:
                acceptance.SUITES.pop(str(out.resolve()), None)
                acceptance.REPORTS.pop(str(out.resolve()), None)
