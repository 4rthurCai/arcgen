"""Public UI controls distinguish saved effects from statuses and helper assumptions."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, free_scaffold, llm
from arcgen.agent_tools import Tools, _replay_contract_note
from arcgen.requirements import Requirement, Tree


HEADER = "import {test,expect} from '../harness/acceptance_fixture.cjs';\n"
SERVER = """const {createServer} = require('node:http');
const {DatabaseSync} = require('node:sqlite');
const db = new DatabaseSync(process.env.DATABASE_URL);
db.exec("CREATE TABLE state(name TEXT PRIMARY KEY, value TEXT); INSERT INTO state VALUES ('layout','List'),('price','3'),('other','9'),('release','Pending')");
createServer((req,res) => {
  if (req.url === '/api/health') return res.end('OK');
  if (req.method === 'POST') {
    if (req.url === '/editor') db.prepare("UPDATE state SET value='Cards' WHERE name='layout'").run();
    if (req.url === '/publish') {
      APPLY_CONTENT
      db.prepare("UPDATE state SET value='Published R-17' WHERE name='release'").run();
    }
    res.writeHead(303, {Location:req.url}); return res.end();
  }
  const values = Object.fromEntries(db.prepare('SELECT * FROM state').all().map(r=>[r.name,r.value]));
  const viewer = req.url === '/reader';
  let body;
  if (req.url === '/editor' || viewer) {
    const layout = READER_VALUE;
    body = '<h1>Workspace</h1><div role="status" aria-label="Layout">' + layout + '</div>' +
      (viewer ? '' : '<form method="post"><button>Use Cards</button></form>');
  } else if (req.url === '/catalog') {
    body = '<h1>Catalog</h1><ul><li aria-label="Cedar">Cedar price ' + values.price +
      '</li><li aria-label="Maple">Maple price ' + values.other + '</li></ul>';
  } else {
    body = '<h1>Publish</h1><p>Staged Cedar price 7</p><form method="post"><button>Publish prices</button></form>' +
      '<div role="status">' + values.release + '</div><a href="/catalog">Catalog</a>';
  }
  res.setHeader('Content-Type','text/html'); res.end(body);
}).listen(process.env.PORT, function () { console.log('Application listening at http://localhost:' + this.address().port); });
"""


def tree_for(scenarios, source):
    return Tree('R', {'R': Requirement('R', 'Workspace', source, None, scenarios=scenarios)})


def scenario(sid, given, when, then):
    return {'id': sid, 'steps': [{'id': 'STEP-' + sid, 'Given': given, 'When': when, 'Then': then}]}


class ReplayNoteTest(unittest.TestCase):
    def test_note_does_not_classify_unfinished_or_successful_runs(self):
        tree = tree_for([], '')
        order = [('A first', ['test.ts', 1]), ('B second', ['test.ts', 2])]
        def result(title, passed):
            return {'exit': 0 if passed else 1, 'total': 1, 'passed': int(passed), 'tests': {title: {'passed': passed}}}
        good, bad = result('A first', True), result('B second', False)
        for runs in ([], [good], [result('A first', False)], [good, result('B second', True)],
                     [good, {**bad, 'runner_error': 'incomplete'}]):
            self.assertEqual(_replay_contract_note(tree, order, runs), '')

    def test_note_quotes_only_the_matched_step_and_keeps_given_distinct(self):
        scenario = {'id': 'B', 'steps': [
            {'id': 'PREPARE', 'Given': 'The workspace is pristine.', 'When': 'Open it.'},
            {'id': 'CHECK', 'Given': 'The shared setting is saved.', 'Then': 'The reader sees it.'}]}
        tree = tree_for([scenario], '')
        order = [('A first', ['test.ts', 1]), ('B second', ['test.ts', 2])]
        first = {'exit': 0, 'total': 1, 'passed': 1, 'tests': {'A first': {'passed': True}}}
        for group in ('CHECK verify', 'unknown', ''):
            row = {'passed': False, 'failed_operation': {'operation': 'toHaveText', 'group': group}}
            second = {'exit': 1, 'total': 1, 'passed': 0, 'tests': {'B second': row}}
            note = _replay_contract_note(tree, order, [first, second])
            self.assertNotIn('The workspace is pristine.', note)
            if group.startswith('CHECK'):
                self.assertIn('Source Given: The shared setting is saved.', note)
                self.assertIn('Source Then: The reader sees it.', note)
            else:
                self.assertNotIn('Source Given:', note)
                self.assertIn('could not be matched', note)
            self.assertIn('invalidated an explicit Given, diagnose that setup', note)
            self.assertFalse(row['passed'])


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript and Chromium')
class SharedEffectsTest(unittest.TestCase):
    def setUp(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached modules and harness')
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        acceptance.setup(self.out)
        for name in ('node_modules', 'browsers'):
            (self.out / '.arcgen/harness' / name).symlink_to(Path(harness).resolve() / name)
        self.app = self.out / 'backend/dist/server.js'
        self.app.parent.mkdir(parents=True)
        self.addCleanup(lambda: acceptance.SUITES.pop(str(self.out.resolve()), None))
        self.addCleanup(lambda: acceptance.REPORTS.pop(str(self.out.resolve()), None))

    def build_controls(self, tree, draft, *, reader='values.layout', publish=''):
        self.app.write_text(SERVER.replace('READER_VALUE', reader).replace('APPLY_CONTENT', publish))
        with patch.object(llm, 'ask_text', side_effect=lambda system, task, label, validate, **kw: validate(HEADER + draft)):
            report = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda: {'ok': True}), workers=1)
        self.assertEqual(report['listed'], len(tree.nodes['R'].scenarios), report)

    def test_shared_setting_helper_assumption_and_reader_consistency(self):
        scenarios = [scenario('EDIT', 'The shared layout is List.', 'An editor saves Cards.', 'The layout is Cards.'),
            scenario('READ', 'A reader opens the same workspace without a layout override.',
                'Inspect available controls.', 'There is no Use Cards editing control.')]
        source = ('Layout is one shared stored workspace setting, read by all members on an unqualified open. '
            'Editors can change it; readers cannot. The saved value persists across browser sessions. '
            'The editor and reader fixture entries are /editor and /reader.')
        tree = tree_for(scenarios, source)
        draft = """async function openWorkspace(page, expected) {
  await page.goto('/reader');
  await expect(page.getByRole('heading')).toHaveText('Workspace');
  await expect(page.getByRole('status',{name:'Layout',exact:true})).toHaveText(expected);
}
test('EDIT changes shared layout', async ({page}) => {
  await test.step('STEP-EDIT', async () => {
    await page.goto('/editor');
    await page.getByRole('button',{name:'Use Cards',exact:true}).click();
    await expect(page.getByRole('status',{name:'Layout',exact:true})).toHaveText('Cards');
  });
});
test('READ has no editing control', async ({page}) => {
  await test.step('STEP-READ', async () => {
    await openWorkspace(page, 'List');
    await expect(page.getByRole('button',{name:'Use Cards',exact:true})).toHaveCount(0);
  });
});"""
        self.build_controls(tree, draft)
        initial = acceptance.run(self.out, tree, 'shared-full', rebuild=False)
        self.assertEqual((initial['passed'], initial['total']), (1, 2), initial)
        alone = acceptance.run(self.out, tree, 'reader-alone', grep='READ ', rebuild=False)
        self.assertEqual(alone['passed'], 1, alone)
        state = Tools(self.out, free_scaffold.spec(tree), tree, initial, lambda: 120)
        note = state.replay_tests('EDIT', 'READ')
        self.assertIn('Source Given: A reader opens the same workspace without a layout override.', note)
        self.assertIn('toHaveText', note)
        self.assertIn('List', note)
        self.assertIn('Cards', note)
        self.assertIn('does not establish a test error or an app error', note)
        self.assertIn('quoted source contradiction', note)
        self.assertEqual(state.disputed, {})
        self.assertEqual(state.best_score, 1)
        # The permission scenario needs a stable destination, not a mutable default.
        fixed = draft.replace("  await expect(page.getByRole('status',{name:'Layout',exact:true})).toHaveText(expected);", '')
        self.build_controls(tree, fixed)
        correct = acceptance.run(self.out, tree, 'proper-helper', rebuild=False)
        self.assertEqual(correct['passed'], 2, correct)
        # One complete scenario checks the actual cross-session effect independently.
        cross_tree = tree_for([scenario('CROSS', 'An editor can change the shared workspace.',
            'Save Cards, then open the reader entry in a new browser session.',
            'The reader sees Cards and has no Use Cards editing control.')], source)
        readback = """import {withFreshSession} from '../harness/acceptance_fixture.cjs';
test('CROSS shared readback', async ({page}) => {
  await test.step('STEP-CROSS', async () => {
    await page.goto('/editor');
    await page.getByRole('button',{name:'Use Cards',exact:true}).click();
    await expect(page.getByRole('status',{name:'Layout',exact:true})).toHaveText('Cards');
    await withFreshSession(page, async reader => {
      await reader.goto('/reader');
      await expect(reader.getByRole('status',{name:'Layout',exact:true})).toHaveText('Cards');
      await expect(reader.getByRole('button',{name:'Use Cards',exact:true})).toHaveCount(0);
    });
  });
});"""
        for valid in (True, False):
            self.build_controls(cross_tree, readback, reader='values.layout' if valid else "viewer ? 'List' : values.layout")
            outcome = acceptance.run(self.out, cross_tree, f'role-{valid}', rebuild=False)
            self.assertEqual(outcome['passed'], int(valid), outcome)
            if not valid:
                self.assertEqual(outcome['tests']['CROSS shared readback']['failed_operation']['operation'], 'toHaveText')

    def test_published_status_does_not_substitute_for_destination_data(self):
        given = 'Cedar has price 3, Maple has price 9, and Cedar price 7 is staged.'
        then = ('Published R-17 persists after reload. Reopen Catalog: Cedar price is 7 and Maple remains 9. '
            'Catalog displays prices, not operation identifiers.')
        tree = tree_for([scenario(sid, given, 'Publish prices and reload, then reopen Catalog.', then)
            for sid in ('STATUS', 'READBACK')], 'Publishing changes the named catalog item and preserves other items. Start at /publish.')
        bodies = []
        for sid in ('STATUS', 'READBACK'):
            readback = """await page.getByRole('link',{name:'Catalog',exact:true}).click();
    await expect(page.getByRole('listitem',{name:'Cedar',exact:true})).toHaveText('Cedar price 7');
    await expect(page.getByRole('listitem',{name:'Maple',exact:true})).toHaveText('Maple price 9');""" if sid == 'READBACK' else ''
            bodies.append(f"""test('{sid} publishing', async ({{page}}) => {{
  await test.step('STEP-{sid}', async () => {{
    await page.goto('/publish');
    await page.getByRole('button',{{name:'Publish prices',exact:true}}).click();
    await expect(page.getByRole('status')).toHaveText('Published R-17');
    const result = await page.getByRole('status').innerText();
    await page.reload();
    await expect(page.getByRole('status')).toHaveText(result);
    {readback}
  }});
}});""")
        for mode, update in [('stored', "db.prepare(\"UPDATE state SET value='7' WHERE name='price'\").run();"),
                             ('status-only', ''),
                             ('wrong-item', "db.prepare(\"UPDATE state SET value='7' WHERE name='other'\").run();")]:
            with self.subTest(mode=mode):
                self.build_controls(tree, '\n'.join(bodies), publish=update)
                status = acceptance.run(self.out, tree, mode + '-status', grep='STATUS ', rebuild=False)
                self.assertTrue(status['tests']['STATUS publishing']['passed'], status)
                report = acceptance.run(self.out, tree, mode + '-data', grep='READBACK ', rebuild=False)
                self.assertEqual(report['tests']['READBACK publishing']['passed'], mode == 'stored', report)
                if mode != 'stored':
                    point = report['tests']['READBACK publishing']['failed_operation']
                    self.assertEqual(point['operation'], 'toHaveText')
                    self.assertIn('Cedar', point['target'])


if __name__ == '__main__':
    unittest.main()
