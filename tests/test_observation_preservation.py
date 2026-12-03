"""Authored observations retain their object and frame through normal test generation."""

import html
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, free_scaffold, llm
from arcgen.requirements import Requirement, Tree


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript and Chromium')
class ObservationPreservationTest(unittest.TestCase):
    def run_draft(self, source, scenarios, draft, pages):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached ARC_TEST_APP_MODULES and ARC_TEST_HARNESS')
        tree = Tree('R', {'R': Requirement('R', 'Saved records', source, None, scenarios=scenarios)})
        draft = "import {test,expect} from '../harness/acceptance_fixture.cjs';\n" + draft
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
                self.assertEqual(generated['listed'], len(scenarios), generated)
                self.assertEqual(author.call_count, 1)
                emitted, = acceptance.suite(out).values()
                fixture = (f'const pages = {json.dumps(pages)};\n'
                    'test.beforeEach(async ({page}, info) => {\n'
                    '  await page.route("http://observation.test/**", route => route.fulfill({\n'
                    '    contentType:"text/html", body:pages[info.title.split(" ")[0]]\n'
                    '  }));\n'
                    '  await page.goto("http://observation.test/");\n});\n')
                with acceptance.on_disk(out, {'observation.spec.ts': emitted + fixture}):
                    result = acceptance._report(out, 'observations', [],
                        SimpleNamespace(log_tail=lambda: ''), {}, time.monotonic() + 60)
                return emitted, result
            finally:
                acceptance.SUITES.pop(str(out.resolve()), None)
                acceptance.REPORTS.pop(str(out.resolve()), None)

    def test_visible_text_count_is_not_replaced_with_record_count(self):
        source = ('"Queue"(role=region). Queue records are listitems named "Ticket <id>".\n'
            'Each record has a visible title and reference, both beginning "Ticket ". '
            'A rejected edit preserves all records and these displayed text elements.')
        scenarios, bodies, pages = [], [], {}
        for sid in ('INTACT', 'LOST_TEXT', 'LOST_RECORD'):
            scenarios.append({'id': sid, 'steps': [{'id': 'STEP-' + sid,
                'Given': 'Queue has two records, each with a title and reference.',
                'When': 'Reject an edit.',
                'Then': 'Queue count remains unchanged. The number of visible text elements beginning '
                    '"Ticket " in Queue remains unchanged.'}]})
            bodies.append(f"""test('{sid} preserves displayed text', async ({{page}}) => {{
  await test.step('STEP-{sid} Then', async () => {{
    const list = page.getByRole('region', {{name:'Queue',exact:true}});
    const before = await countRows(list);
    await page.getByRole('button', {{name:'Reject edit',exact:true}}).click();
    await expect(page.getByRole('status')).toHaveText('Rejected');
    expect(await countRows(list)).toBe(before);
  }});
}});
""")
            change = {'INTACT': '', 'LOST_TEXT': "document.getElementById('reference').remove();",
                'LOST_RECORD': "document.getElementById('record').remove();"}[sid]
            pages[sid] = ('<section aria-label="Queue"><ul>'
                '<li aria-label="Ticket A"><span>Ticket A</span><span id="reference">Ticket ref A</span></li>'
                '<li id="record" aria-label="Ticket B"><span>Ticket B</span><span>Ticket ref B</span></li>'
                '</ul></section><button onclick="' + change +
                "document.getElementById('result').textContent='Rejected'\">Reject edit</button>"
                '<div id="result" role="status"></div>')
        draft = 'async function countRows(scope) { return await scope.getByText(/^Ticket /).count(); }\n' + ''.join(bodies)
        emitted, result = self.run_draft(source, scenarios, draft, pages)
        passed = {name.split()[0] for name, row in result['tests'].items() if row['passed']}
        self.assertEqual(passed, {'INTACT'}, result)
        self.assertEqual(emitted.count('expect(await countRows(list)).toBe(before)'), len(scenarios))
        self.assertNotIn('arcCaptureCount', emitted)

    def test_reload_keeps_the_authored_collection_frame(self):
        source = ('The saved record is in "Saved maps"(role=region). The archive may be embedded in '
            'an iframe titled "Archive" or mounted in the main document, as stated by the scenario. '
            'Reloading retains the record in its original archive.')
        scenarios, bodies, pages = [], [], {}
        archive = ('<section aria-label="Saved maps"><button onclick="'
            "document.getElementById('details').hidden=false\">Map North</button></section>"
            '<h2 id="details" hidden>Map details</h2>')
        for sid in ('EMBEDDED', 'MAIN'):
            scenarios.append({'id': sid, 'steps': [{'id': 'STEP-' + sid,
                'Given': 'Map North is saved in the ' + ('embedded' if sid == 'EMBEDDED' else 'main-document') + ' archive.',
                'When': 'Return Home, reload, open the saved record from Saved maps.',
                'Then': 'Map details are visible in the same archive.'}]})
            target = "page.frameLocator('iframe[title=\"Archive\"]')" if sid == 'EMBEDDED' else 'page'
            bodies.append(f"""test('{sid} reopens the saved map', async ({{page}}) => {{
  await test.step('STEP-{sid} Then', async () => {{
    await page.getByRole('link', {{name:'Home',exact:true}}).click();
    await page.reload();
    const archive = {target};
    await archive.getByRole('region', {{name:'Saved maps',exact:true}})
      .getByRole('button', {{name:'Map North',exact:true}}).click();
    await expect(archive.getByRole('heading', {{name:'Map details',exact:true}})).toBeVisible();
  }});
}});
""")
            pages[sid] = '<a href="/">Home</a>' + (f'<iframe title="Archive" srcdoc="{html.escape(archive, quote=True)}"></iframe>'
                if sid == 'EMBEDDED' else archive)
        emitted, result = self.run_draft(source, scenarios, ''.join(bodies), pages)
        self.assertTrue(all(row['passed'] for row in result['tests'].values()), result)
        self.assertNotIn('.waitFor(', emitted)
