"""Authored observations retain their object and frame through normal test generation."""

import html
import json
import math
import os
from pathlib import Path
import re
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
    def run_draft(self, source, scenarios, draft, pages, extra_fixture=''):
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
                with acceptance.on_disk(out, {'observation.spec.ts': emitted + fixture + extra_fixture}):
                    result = acceptance._report(out, 'observations', [],
                        SimpleNamespace(log_tail=lambda: ''), {}, time.monotonic() + 60)
                raw = json.loads(acceptance.REPORTS[str(out.resolve())]['acceptance-observations.json'])
                result['controls'] = {spec['title'].split()[0]: json.loads(note['description'])
                    for spec in acceptance.specs(raw) for note in spec['tests'][0].get('annotations', [])
                    if note.get('type') == 'control-observation'}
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

    def test_async_order_requires_fresh_observations_without_changing_the_target(self):
        source = ('The priority queue shows Cedar above Maple. Both records stay visible. '
            'Reorder starts an asynchronous request. Before the response, the initial order stays. '
            'Once that operation completes, Maple is displayed above Cedar.')
        cases = ('SNAPSHOT', 'FRESH', 'BROKEN', 'CAPTURED', 'IMMEDIATE')
        scenarios, bodies, pages = [], [], {}
        html = '''<button onclick="fetch('/reorder').then(r=>r.json()).then(() => {
          CHANGE
          document.getElementById('status').textContent='Done';
        })">Reorder</button><ul>
        <li id="cedar" style="height:40px">Cedar</li><li id="maple" style="height:40px">Maple</li>
        </ul><div role="status" id="status"></div>'''
        for sid in cases:
            first, second = ('Cedar', 'Maple') if sid == 'IMMEDIATE' else ('Maple', 'Cedar')
            scenarios.append({'id': sid, 'steps': [{'id': 'STEP-' + sid,
                'Given': 'Cedar and Maple are visible in that order.', 'When': 'Activate Reorder.',
                'Then': ('Before the response, Cedar is still above Maple.' if sid == 'IMMEDIATE' else
                    'After the operation completes, Maple is above Cedar. Both stay visible.')}]})
            observations = '''const firstBox = await first.boundingBox();
    const secondBox = await second.boundingBox();
    expect(firstBox).not.toBeNull();
    expect(secondBox).not.toBeNull();'''
            if sid in ('FRESH', 'BROKEN'):
                check = 'await expect.poll(async () => {\n' + observations + '\n' + (
                    'return firstBox!.y < secondBox!.y;\n    }).toBe(true);')
            elif sid == 'CAPTURED':
                check = observations + '\nawait expect.poll(() => firstBox!.y < secondBox!.y).toBe(true);'
            else:
                check = observations + '\nexpect(firstBox!.y).toBeLessThan(secondBox!.y);'
            bodies.append(f"""test('{sid} observes source order', async ({{page}}) => {{
  await test.step('STEP-{sid} Then', async () => {{
    await page.getByRole('button', {{name:'Reorder',exact:true}}).click();
    const first = page.getByText('{first}', {{exact:true}});
    const second = page.getByText('{second}', {{exact:true}});
    await expect(first).toBeVisible();
    await expect(second).toBeVisible();
    {check}
  }});
}});
""")
            change = '' if sid == 'BROKEN' else "document.querySelector('ul').prepend(document.getElementById('maple'));"
            pages[sid] = html.replace('CHANGE', change)
        # The fixture releases the real response only after both first readings
        # finish. No assertion depends on a guessed wall-clock delay.
        fixture = '''
let control;
test.beforeEach(async ({page}) => {
  let enter, unlock;
  const entered = new Promise(resolve => { enter = resolve; });
  const gate = new Promise(resolve => { unlock = resolve; });
  const state = {started:false, released:false, completed:false, reads:0, initial:[]};
  const release = () => {
    if (!state.released) { state.readsAtRelease = state.reads; state.released = true; unlock(); }
  };
  await page.route('http://observation.test/reorder', async route => {
    state.started = true; enter(); await gate;
    await route.fulfill({json:{ok:true}});
  });
  const proto = Object.getPrototypeOf(page.getByText('Maple'));
  const original = proto.boundingBox;
  proto.boundingBox = async function (...args) {
    if (this.page() !== page) return original.apply(this, args);
    await entered;
    const box = await original.apply(this, args);
    state.reads++;
    if (state.reads <= 2) state.initial.push({y:box?.y, pending:!state.released});
    if (state.reads === 2) release();
    return box;
  };
  control = {state, release, restore:() => { proto.boundingBox = original; }};
});
test.afterEach(async ({page}, info) => {
  const {state, release, restore} = control;
  release();
  try {
    await expect(page.getByRole('status')).toHaveText('Done');
    state.completed = true;
    state.order = await page.getByRole('listitem').allTextContents();
  } finally {
    restore();
    info.annotations.push({type:'control-observation', description:JSON.stringify(state)});
  }
});
'''
        emitted, result = self.run_draft(source, scenarios, ''.join(bodies), pages, fixture)
        passed = {name.split()[0] for name, row in result['tests'].items() if row['passed']}
        self.assertEqual(passed, {'FRESH', 'IMMEDIATE'}, result)
        self.assertEqual(set(result['controls']), set(cases))
        for sid, facts in result['controls'].items():
            self.assertTrue(facts['started'] and facts['completed'], facts)
            self.assertEqual(facts['readsAtRelease'], 2, facts)
            self.assertTrue(all(sample['pending'] for sample in facts['initial']), facts)
            self.assertEqual(len(facts['initial']), 2)
            coordinates = [sample.get('y') for sample in facts['initial']]
            self.assertTrue(all(isinstance(y, (int, float)) and math.isfinite(y) for y in coordinates), facts)
            if sid == 'IMMEDIATE':
                self.assertLess(*coordinates)
            else:
                self.assertGreater(*coordinates)
            self.assertEqual(facts['order'], ['Cedar', 'Maple'] if sid == 'BROKEN' else ['Maple', 'Cedar'])
        for title, row in result['tests'].items():
            sid = title.split()[0]
            if sid in ('SNAPSHOT', 'CAPTURED', 'BROKEN'):
                matcher = 'toBeLessThan' if sid == 'SNAPSHOT' else 'toBe'
                self.assertEqual(row['failed_operation']['operation'], matcher, row)
                message = re.sub(r'\x1b\[[0-9;]*m', '', result['errors'][row['error']])
                if sid != 'SNAPSHOT':
                    self.assertRegex(message, r'Expected:\s+true\s+Received:\s+false')
        self.assertEqual(emitted.count('await expect.poll('), 3)
        self.assertEqual(emitted.count('expect(firstBox!.y).toBeLessThan(secondBox!.y)'), 2)
