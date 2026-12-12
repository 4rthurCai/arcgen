"""Ordered diagnostics use real browser contexts and one SQLite database per replay."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import acceptance, browser_check, free_scaffold, scenario_checks
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree


class ReloadContractTest(unittest.TestCase):
    def test_replay_continuation_requires_a_complete_exact_first_result(self):
        tree = Tree('R', {'R': Requirement('R', 'Bookmarks', '', None)})
        first = {'passed':0, 'total':1, 'exit':1, 'seconds':0,
                 'tests':{'WRITE':{'passed':False, 'error':'1'}}, 'errors':{'1':'Rejected result missing'}}
        second = {'passed':1, 'total':1, 'exit':0, 'seconds':0, 'tests':{'READ':{'passed':True}}, 'errors':{}}
        cases = [(first, False, 1), (first, True, 2),
                 ({**first, 'runner_error':'interrupted'}, True, 1),
                 ({**first, 'server_error':'exited'}, True, 1),
                 ({**first, 'build_error':'bad build'}, True, 1),
                 ({**first, 'exit':124}, True, 1),
                 ({**first, 'total':2}, True, 1),
                 ({**first, 'tests':{'WRONG':{'passed':False}}}, True, 1)]
        with TemporaryDirectory() as directory, patch.object(acceptance.checks, 'Server') as server, \
                patch.object(acceptance.time, 'monotonic', return_value=0):
            server.return_value.__enter__.return_value.process.poll.return_value = None
            out = Path(directory)
            acceptance.setup(out)
            for result, enabled, count in cases:
                with self.subTest(result=result, enabled=enabled), \
                        patch.object(acceptance, '_report', side_effect=[result.copy(), second]) as report:
                    outcome = acceptance._execute(out, tree, 'probe', None, False, 10,
                        [('WRITE', ('flow.spec.ts', 2)), ('READ', ('flow.spec.ts', 7))],
                        continue_after_failure=enabled)
                    self.assertEqual(len(outcome['runs']), count)
                    self.assertEqual(report.call_count, count)
                    self.assertEqual(outcome['runs'][0]['passed'], 0)
            server.return_value.__enter__.return_value.process.poll.return_value = 7
            with patch.object(acceptance, '_report', side_effect=[first, second]) as report:
                outcome = acceptance._execute(out, tree, 'probe', None, False, 10,
                    [('WRITE', ('flow.spec.ts', 2)), ('READ', ('flow.spec.ts', 7))],
                    continue_after_failure=True)
                self.assertEqual(report.call_count, 1)
                self.assertEqual(outcome['runs'], [first])
                self.assertIn('status 7 before replay position 2', outcome['server_error'])
            with patch.object(acceptance, '_report') as report:
                outcome = acceptance._execute(out, tree, 'probe', None, False, 0,
                    [('WRITE', ('flow.spec.ts', 2)), ('READ', ('flow.spec.ts', 7))],
                    continue_after_failure=True)
                report.assert_not_called()
                self.assertIn('deadline', outcome['runner_error'])

    def test_explicit_browser_reload_only(self):
        for text in ('Reload the page.', 'Save, then reload.', 'Choose a value and reload the current view.'):
            self.assertTrue(scenario_checks.requires_reload([{'When': text}]), text)
        for text in ('Click "Save and reload".', 'Reload the dataset.', 'Save without reloading.',
                     'If prompted, reload.', 'Optionally reload the page.', 'Reload or reopen the page.'):
            self.assertFalse(scenario_checks.requires_reload([{'When': text}]), text)
        self.assertFalse(scenario_checks.requires_reload([{'Then': 'Reload the page.'}]))


SERVER = """const {createServer} = require('node:http');
const {DatabaseSync} = require('node:sqlite');
const db = new DatabaseSync(process.env.DATABASE_URL);
db.exec('CREATE TABLE saved(owner TEXT, item TEXT, UNIQUE(owner,item))');
createServer((req, res) => {
  if (req.url === '/api/health') return res.end('OK');
  const owner = req.url.slice(1);
  if (req.method === 'POST') {
    db.prepare('INSERT OR IGNORE INTO saved VALUES (?,?)').run(owner, 'Field guide');
    res.writeHead(303, {Location: req.url}); return res.end();
  }
  const saved = db.prepare('SELECT item FROM saved WHERE owner=?').all(owner);
  res.setHeader('Content-Type','text/html');
  res.end('<h1>' + owner + '</h1><form method="post"><button>Bookmark</button></form><ul>' +
    saved.map(row => '<li>' + row.item + '</li>').join('') + '</ul>');
}).listen(process.env.PORT, function () { console.log('Application listening at http://localhost:' + this.address().port); });
"""

SPEC = """import {test,expect,expectAcrossReload} from '../harness/acceptance_fixture.cjs';
async function bookmark(page, owner) {
  await page.goto('/' + owner);
  await expect(page.getByRole('heading')).toHaveText(owner);
  await expect(page.getByRole('button', {name:'Bookmark'})).toBeVisible();
  await page.getByRole('button', {name:'Bookmark'}).click();
  await expectAcrossReload(page, 'exactly one saved copy', async () => {
    await expect(page.getByRole('listitem')).toHaveText(['Field guide'], {timeout:700});
  });
}
test('CASE.A2 other account', async ({page}) => { await bookmark(page, 'second'); });
test('CASE.A first account', async ({page}) => { await bookmark(page, 'first'); });
"""


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for Chromium integration')
class FlowReplayTest(unittest.TestCase):
    def test_failed_save_retains_completed_field_edit_without_its_value(self):
        existing = os.getenv('ARC_TEST_HARNESS')
        if not existing:
            self.skipTest('Set ARC_TEST_HARNESS; this test does not install dependencies')
        tree = Tree('R', {'R': Requirement('R', 'Drafts', '', None,
            scenarios=[{'id':'SAVE', 'steps':[{'When':'Enter a title and save.',
                                             'Then':'The saved title is shown.'}]}])})
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            for name in ('node_modules', 'browsers'):
                (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name,
                                                         target_is_directory=True)
            app = out / 'backend/dist/server.js'
            app.parent.mkdir(parents=True)
            app.write_text("""const {createServer} = require('node:http');
createServer((req, res) => {
  if (req.url === '/api/health') return res.end('OK');
  res.setHeader('Content-Type', 'text/html');
  res.end(`<button>Open</button><label>Title<input></label><button onclick="document.querySelector('input').value=''">Save</button><h1>Old title</h1>`);
}).listen(process.env.PORT, function() { console.log('Application listening at http://localhost:' + this.address().port); });
""")
            acceptance.suite(out)['save.spec.ts'] = """import {test,expect} from '../harness/acceptance_fixture.cjs';
test('SAVE new title', async ({page}) => {
  await page.goto('/');
  await page.getByRole('button', {name:'Open', exact:true}).click();
  await page.getByRole('textbox', {name:'Title', exact:true}).fill('PRIVATE_INPUT_MARKER');
  await page.getByRole('button', {name:'Save', exact:true}).click();
  await expect(page.getByRole('heading')).toHaveText('New title', {timeout:100});
});"""
            report = acceptance.run(out, tree, 'save', rebuild=False)
            self.assertEqual((report['passed'], report['total']), (0, 1), report)
            evidence = report['tests']['SAVE new title']
            prior = evidence['previous_actions']
            self.assertEqual([action['operation'].lower() for action in prior], ['fill', 'click'])
            self.assertIn('Title', prior[0]['target'])
            self.assertIn('Save', prior[1]['target'])
            self.assertNotIn('PRIVATE_INPUT_MARKER', json.dumps(prior))
            state = Tools(out, free_scaffold.spec(tree), tree, report, lambda:100)
            feedback = state.digest(report)
            self.assertIn('Last completed actions', feedback)
            self.assertIn('Fill', feedback)
            self.assertNotIn('PRIVATE_INPUT_MARKER', feedback)

    def test_completed_failure_can_be_followed_without_losing_its_side_effects(self):
        existing = os.getenv('ARC_TEST_HARNESS')
        if not existing:
            self.skipTest('Set ARC_TEST_HARNESS; this test does not install dependencies')
        tree = Tree('R', {'R': Requirement('R', 'Bookmarks',
            'A rejected submission displays Rejected and does not create a bookmark.', None)})
        suite = '''import {test, expect} from '../harness/acceptance_fixture.cjs';
test('WRITE rejected submission', async ({page}) => {
  await page.goto('/first');
  await page.getByRole('button', {name:'Bookmark'}).click();
  await expect(page.getByRole('heading')).toHaveText('Rejected', {timeout:700});
});
test('READ no saved bookmark', async ({page}) => {
  await page.goto('/first');
  await expect(page.getByRole('heading')).toHaveText('first');
  await expect(page.getByRole('listitem')).toHaveCount(0, {timeout:700});
});'''
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            for name in ('node_modules', 'browsers'):
                (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            app = out / 'backend/dist/server.js'
            app.parent.mkdir(parents=True)
            app.write_text(SERVER)
            acceptance.suite(out)['effects.spec.ts'] = suite
            initial = acceptance.run(out, tree, 'initial-effects', rebuild=False)
            self.assertEqual((initial['passed'], initial['total']), (0, 2), initial)
            alone = acceptance.run(out, tree, 'alone-effects', grep='READ ', rebuild=False)
            self.assertEqual(alone['passed'], 1, alone)
            state = Tools(out, free_scaffold.spec(tree), tree, initial, lambda:120)
            baseline = (state.best_score, state.stalled, len(state.history))
            normal = state.replay_tests('WRITE', 'READ')
            self.assertIn('Did not run: READ no saved bookmark', normal)
            self.assertNotIn('Position 2,', normal)
            continued = state.replay_tests('WRITE', 'READ', continue_after_failure=True)
            self.assertIn('Position 1, WRITE rejected submission: passed 0 of 1', continued)
            self.assertIn('Position 2, READ no saved bookmark: passed 0 of 1', continued)
            self.assertIn('does not prove its Given setup', continued)
            self.assertIs(state.latest, initial)
            self.assertEqual((state.best_score, state.stalled, len(state.history)), baseline)
            self.assertTrue(state.needs_full_test())
            self.assertFalse(state.passed())
            with self.assertRaisesRegex(ValueError, 'must be a boolean'):
                state.replay_tests('WRITE', 'READ', continue_after_failure='false')
            app.write_text(SERVER.replace("db.prepare('INSERT OR IGNORE INTO saved VALUES (?,?)').run(owner, 'Field guide');",
                "res.setHeader('Content-Type','text/html'); return res.end('<h1>Rejected</h1>');"))
            fixed = state.replay_tests('WRITE', 'READ', continue_after_failure=True)
            self.assertIn('Position 1, WRITE rejected submission: passed 1 of 1', fixed)
            self.assertIn('Position 2, READ no saved bookmark: passed 1 of 1', fixed)
            self.assertEqual((state.best_score, state.stalled, len(state.history)), baseline)
            app.write_text(SERVER.replace(
                'res.writeHead(303, {Location: req.url}); return res.end();',
                'res.writeHead(303, {Location: req.url}); res.end(); setTimeout(() => process.exit(9), 100); return;'))
            exited = state.replay_tests('WRITE', 'READ', continue_after_failure=True)
            self.assertIn('Position 1, WRITE rejected submission: passed 0 of 1', exited)
            self.assertIn('server exited with status 9 before replay position 2', exited)
            self.assertIn('Did not run: READ', exited)
            self.assertNotIn('Position 2,', exited)
            self.assertFalse(any((out / '.arcgen/e2e').glob('*.spec.ts')))

    def test_fresh_session_keeps_server_state_but_resets_browser_state(self):
        tree = Tree('R', {'R': Requirement('R', 'Bookmarks', 'The shared clock starts at 2026-07-21T00:00:00+08:00.', None)})
        spec = """import {test, expect, withFreshSession, withDirectVisit} from '../harness/acceptance_fixture.cjs';
test('VISIT direct destination', async ({page}) => {
  await expect(withDirectVisit(page, async () => {})).rejects.toThrow('open application page');
  await page.goto('/origin');
  await page.evaluate(() => {
    history.pushState({draft:true}, '', '/archive?index=2#item');
    document.cookie = 'session=owner';
    sessionStorage.draft = 'unsaved';
  });
  await page.clock.fastForward(60000);
  const now = await page.evaluate(() => Date.now());
  // A stale assertion against the opener would pass on a different destination.
  await withDirectVisit(page, async direct => {
    await expect(page.getByRole('heading')).toHaveText('origin');
  });
  await expect(withDirectVisit(page, async direct => {
    await expect(direct.getByRole('heading')).toHaveText('origin', {timeout:500});
  })).rejects.toThrow('archive?index=2');
  let tab;
  await withDirectVisit(page, async direct => {
    tab = direct;
    expect(direct.url()).toBe(page.url());
    await expect(direct.getByRole('heading')).toHaveText('archive?index=2');
    expect(await direct.evaluate(() => [document.cookie, sessionStorage.length, history.state]))
      .toEqual(['session=owner', 0, null]);
  });
  expect(tab.isClosed()).toBe(true);
  expect(await page.evaluate(() => Date.now())).toBeGreaterThanOrEqual(now);
  await expect(withDirectVisit(page, async direct => { tab = direct; throw new Error('wrong version'); }))
    .rejects.toThrow('wrong version');
  expect(tab.isClosed()).toBe(true);
  await expect(page.getByRole('heading')).toHaveText('origin');
  await page.evaluate(() => history.pushState({}, '', '/local-redirect'));
  await withDirectVisit(page, async direct => {
    await expect(direct.getByRole('heading')).toHaveText('shelf');
  });
  await page.evaluate(() => history.pushState({}, '', '/other-origin'));
  await expect(withDirectVisit(page, async () => {})).rejects.toThrow(/BLOCKED_BY_CLIENT/);
  await page.goto('/exposure');
  await expect(page.getByRole('heading')).toHaveText('0');
});
test('LOAD direct mount fails', async ({page}) => {
  await page.goto('/origin');
  await page.evaluate(() => history.pushState({}, '', '/crash'));
  await withDirectVisit(page, async direct => { await expect(direct).toHaveURL(/crash$/); });
});
test('READ saved bookmark', async ({page}) => {
  await page.goto('/shelf');
  await page.getByRole('button', {name: 'Bookmark'}).click();
  await expect(page.getByRole('listitem')).toHaveText('Field guide');
  await page.evaluate(() => { localStorage.draft = 'unsaved'; document.cookie = 'session=first'; });
  await page.goto('about:blank');
  await page.goto('/shelf');
  expect(await page.evaluate(() => localStorage.draft)).toBe('unsaved');
  let child;
  await withFreshSession(page, async fresh => {
    child = fresh;
    await fresh.goto('/shelf');
    expect(await fresh.evaluate(() => [localStorage.length, document.cookie])).toEqual([0, '']);
    expect(await fresh.evaluate(() => new Date().toISOString().slice(0, 10))).toBe('2026-07-20');
    await expect(fresh.getByRole('listitem')).toHaveText('Field guide');
  });
  expect(child.isClosed()).toBe(true);
  await expect(withFreshSession(page, async fresh => { child = fresh; throw new Error('failed read'); }))
    .rejects.toThrow('failed read');
  expect(child.isClosed()).toBe(true);
  expect(await page.evaluate(() => [localStorage.draft, document.cookie])).toEqual(['unsaved','session=first']);
});
test('NAMES secondary navigation', async ({page}) => {
  await withFreshSession(page, async fresh => {
    await fresh.goto('/duplicate');
    await fresh.getByRole('link', {name:'Inspect'}).click();
    await expect(fresh.getByRole('heading')).toHaveText('shelf');
  });
});
test('CRASH secondary mount', async ({page}) => {
  await withFreshSession(page, async fresh => {
    await fresh.goto('/crash');
    await expect(fresh).toHaveURL(/crash$/);
  });
});"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            app = out / 'backend/dist/server.js'
            app.parent.mkdir(parents=True)
            app.write_text(SERVER.replace("  const owner =", """  if (req.url === '/local-redirect' || req.url === '/other-origin') {
    const other = 'http://localhost:' + req.socket.localPort + '/unexpected';
    res.writeHead(302, {Location:req.url === '/other-origin' ? other : '/shelf'});
    return res.end();
  }
  if (req.url === '/unexpected') global.hits = (global.hits || 0) + 1;
  if (req.url === '/exposure') {
    res.setHeader('Content-Type','text/html');
    return res.end('<h1>' + (global.hits || 0) + '</h1>');
  }
  if (['/duplicate','/crash'].includes(req.url)) {
    res.setHeader('Content-Type','text/html');
    return res.end(req.url === '/duplicate'
      ? '<section><a href="/shelf">Inspect</a><button>Inspect</button></section>'
      : '<div id="root"></div><script>throw new Error("bad mount")</script>');
  }
  const owner ="""))
            acceptance.suite(out)['sessions.spec.ts'] = spec
            report = acceptance.run(out, tree, 'sessions', rebuild=False)
            self.assertEqual((report['passed'], report['total']), (2, 5), report)
            self.assertTrue(report['tests']['VISIT direct destination']['passed'])
            self.assertTrue(report['tests']['READ saved bookmark']['passed'])
            for name, path, evidence in [('NAMES secondary navigation', '/duplicate', 'Strict-mode hazard'),
                                         ('LOAD direct mount fails', '/crash', 'bad mount'),
                                         ('CRASH secondary mount', '/crash', 'bad mount')]:
                row = report['tests'][name]
                self.assertTrue(row['url'].endswith(path), row)
                self.assertIn(evidence, report['errors'][row['error']])

    def test_order_repetitions_reload_and_reported_operation(self):
        ids = ('CASE.A', 'CASE.A2')
        tree = Tree('R', {'R': Requirement('R', 'Bookmarks', 'A private bookmark belongs to its owner.', None,
            scenarios=[{'id': sid, 'steps': [{'When':'Save the bookmark and reload the page.',
                'Then':'Exactly one copy remains in this account.'}]} for sid in ids])})
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            harness = out / '.arcgen/harness'
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (harness / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            app = out / 'backend/dist/server.js'
            app.parent.mkdir(parents=True)
            app.write_text(SERVER)
            acceptance.suite(out)['bookmarks.spec.ts'] = SPEC
            initial = acceptance.run(out, tree, 'initial', rebuild=False)
            self.assertEqual(initial['passed'], 2, initial)
            state = Tools(out, free_scaffold.spec(tree), tree, initial, lambda: 120)
            for test in initial['tests'].values():
                self.assertIn('Source action: browser reload', test['verified_source'])
                self.assertIn('Same state across reload: exactly one saved copy', test['verified_source'])
            self.assertIn('Position 2, CASE.A first account: passed 1 of 1',
                state.replay_tests('CASE.A first account', ids[0]))
            with self.assertRaises(ValueError):
                state.replay_tests(ids[0], 'CASE')
            # Each defect passes on a fresh database and diverges on the second write.
            for index, (constraint, second) in enumerate([('UNIQUE(item)', ids[1]), ('CHECK(length(item)>0)', ids[0])]):
                app.write_text(SERVER.replace('UNIQUE(owner,item)', constraint))
                isolated = acceptance.run(out, tree, f'isolated-{index}', grep=second + ' ', rebuild=False)
                self.assertEqual(isolated['passed'], 1, isolated)
                diagnostic = state.replay_tests(ids[0], second)
                self.assertIn('Position 1, CASE.A first account: passed 1 of 1', diagnostic)
                self.assertIn('passed 0 of 1', diagnostic)
                failed = state.output / state.latest_evidence
                run = json.loads(failed.read_text())
                test = next(iter(run['tests'].values()))
                point = test['failed_operation']
                self.assertEqual(point['operation'], 'toHaveText', point)
                self.assertIn('listitem', point['target'])
                self.assertEqual(point['group'], 'Before reload: exactly one saved copy')
                self.assertEqual(state.best_score, 2)
                self.assertIs(state.latest, initial)
                self.assertTrue(state.needs_full_test())
                self.assertFalse(state.passed())
            # The list looks right immediately after saving, but a second read loses the saved row.
            app.write_text(SERVER.replace("res.setHeader(", "db.prepare('DELETE FROM saved WHERE owner=?').run(owner); res.setHeader("))
            lost = acceptance.run(out, tree, 'lost', grep='CASE.A first account', rebuild=False)
            test = lost['tests']['CASE.A first account']
            self.assertEqual(test['failed_operation']['group'], 'After reload: exactly one saved copy')
            prior = test['previous_actions']
            self.assertIn('Bookmark', prior[-2]['target'])
            self.assertEqual(prior[-1]['operation'].lower(), 'reload')
            self.assertNotIn('Same state across reload: exactly one saved copy', test.get('verified_source', ()))
            app.write_text(SERVER)
            # An extra goto loads a new document, but cannot satisfy an explicit browser reload.
            acceptance.suite(out)['bookmarks.spec.ts'] = SPEC.replace(
                "await expectAcrossReload(page, 'exactly one saved copy', async () => {",
                "await page.goto(page.url()); await test.step('check', async () => {")
            missed = state.replay_tests(*ids)
            self.assertIn('source requires a browser reload', missed)
            self.assertIn('Did not run: CASE.A2', missed)
            self.assertFalse(any((out / '.arcgen/e2e').glob('*.spec.ts')))
            acceptance.suite(out)['bookmarks.spec.ts'] = """import {test} from '../harness/acceptance_fixture.cjs';
test('TIME pending action', async ({page}) => {
  test.setTimeout(1800);
  await page.goto('/first');
  await test.step('Open saved preferences', () => page.getByRole('button',{name:'Preferences'}).click({timeout:0}));
});"""
            timeout = acceptance.run(out, tree, 'timeout', grep='TIME', rebuild=False)
            point = timeout['tests']['TIME pending action']['failed_operation']
            self.assertEqual(point['group'], 'Open saved preferences')
            self.assertIn('click', point['operation'].lower())
            self.assertIn('Preferences', point['target'])
            acceptance.suite(out)['bookmarks.spec.ts'] = """import {test,expect} from '../harness/acceptance_fixture.cjs';
test('ENTRY assertion before goto', async ({page}) => {
  await expect(page.getByRole('button', {name:'Bookmark'})).not.toHaveCount(0);
  expect(new URL(page.url()).pathname).toBe('/');
});
test('ENTRY read before goto', async ({page}) => {
  expect(await page.getByRole('button', {name:'Bookmark'}).count()).toBe(1);
});
test('ENTRY action before goto', async ({page}) => {
  await page.getByRole('button', {name:'Bookmark'}).click();
  await expect(page.getByRole('listitem')).toHaveText('Field guide');
});
test('DEEP explicit navigation', async ({page}) => {
  const visits = [];
  page.on('request', r => { if (r.isNavigationRequest()) visits.push(new URL(r.url()).pathname); });
  await page.goto('/deep');
  await expect(page.getByRole('heading')).toHaveText('deep');
  expect(visits).toEqual(['/deep']);
});
test('ENTRY inline document', async ({page}) => {
  await page.setContent('<button>Example</button>');
  await expect(page.getByRole('button', {name:'Example'})).toBeVisible();
  expect(page.url()).toBe('about:blank');
});"""
            with patch.object(scenario_checks, 'from_tree',
                    return_value={'DEEP':[{'message':'deep', 'exact':True}]}):
                entry = acceptance.run(out, tree, 'entry', rebuild=False)
            self.assertEqual((entry['passed'], entry['total']), (5, 5), entry)

            # On a requirement clock, the browser's real reload must still be
            # distinguishable from a second goto, an SPA edit, or an iframe reload.
            tree.nodes['R'].text += ' The shared clock starts at 2026-07-21T00:00:00+08:00.'
            actions = {
                'BROWSER': 'await page.reload();',
                'APP': """await Promise.all([page.waitForEvent('load'),
                    page.getByRole('button', {name:'Refresh'}).click()]);""",
                'GOTO': 'await page.goto(page.url());',
                'SPA': "await page.getByRole('button', {name:'Filter'}).click();",
                'FRAME': """const child = page.frames().find(f => f !== page.mainFrame());
                    await Promise.all([child.waitForNavigation(), child.evaluate(() => location.reload())]);""",
            }
            tree.nodes['R'].scenarios = [{'id': sid, 'steps': [{'When': 'Reload the page.'}]} for sid in actions]
            app.write_text(SERVER.replace("  const owner =", """  if (req.url === '/clock') {
    res.setHeader('Content-Type','text/html');
    return res.end(`<main>Ready</main><iframe src="/child"></iframe>
      <button onclick="location.reload()">Refresh</button>
      <button onclick="history.pushState({}, '', '/filtered')">Filter</button>`);
  }
  const owner ="""))
            acceptance.suite(out)['bookmarks.spec.ts'] = "import {test,expect} from '../harness/acceptance_fixture.cjs';\n" + '\n'.join(
                f"""test('{sid} clock', async ({{page}}) => {{
                    await page.goto('/clock');
                    expect(await page.evaluate(() => new Date().toISOString().slice(0, 10))).toBe('2026-07-20');
                    {action}
                    await expect(page.getByRole('main')).toHaveText('Ready');
                }});""" for sid, action in actions.items())
            clocked = acceptance.run(out, tree, 'clocked', rebuild=False)
            self.assertEqual(clocked['total'], len(actions), clocked)
            for sid in actions:
                case = clocked['tests'][sid + ' clock']
                self.assertEqual(case['passed'], sid in ('BROWSER', 'APP'), (sid, clocked['errors']))
                if not case['passed']:
                    self.assertIn('source requires a browser reload', clocked['errors'][case['error']])
