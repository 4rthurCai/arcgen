"""Distinct promised navigation targets need their own observable destination checks."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, free_scaffold, llm
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree


HEADER = "import {test,expect} from '../harness/acceptance_fixture.cjs';\n"
SERVER = """const {createServer} = require('node:http');
createServer((req,res) => {
  const route = new URL(req.url,'http://localhost').pathname;
  if (route === '/api/health') return res.end('OK');
  res.setHeader('Content-Type','text/html');
  const records = '<h1>Catalog</h1><ul><li aria-label="Record Cedar">CODE_ENTRY<a href="/cedar">Cedar</a></li>' +
    '<li aria-label="Record Maple"><a href="/maple">M-81</a><a href="/maple">Maple</a></li></ul>';
  res.end(route === '/cedar' ? '<h1>Cedar</h1><p>Saved cedar details</p><a href="/">Catalog</a>' :
    route === '/maple' ? '<h1>Maple</h1><p>Saved maple details</p><a href="/">Catalog</a>' :
    route === '/panel' ? '<h1>Panel</h1>' : records + PANEL_ENTRY);
}).listen(process.env.PORT, function () { console.log('Application listening at http://localhost:' + this.address().port); });
"""


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript and Chromium')
class NavigationTargetsTest(unittest.TestCase):
    def setUp(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached modules and harness')
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        (self.out/'node_modules').symlink_to(Path(modules).resolve())
        acceptance.setup(self.out)
        for name in ('node_modules', 'browsers'):
            (self.out/'.arcgen/harness'/name).symlink_to(Path(harness).resolve()/name)
        self.server = self.out/'backend/dist/server.js'
        self.server.parent.mkdir(parents=True)
        self.addCleanup(lambda: acceptance.SUITES.pop(str(self.out.resolve()), None))
        self.addCleanup(lambda: acceptance.REPORTS.pop(str(self.out.resolve()), None))

    def generate(self, text, cases):
        scenarios, drafts = [], []
        for sid, when, then, body in cases:
            scenarios.append({'id': sid, 'steps': [{'id': 'STEP-' + sid,
                'Given': 'The visitor starts at / with Cedar and Maple catalog records.', 'When': when, 'Then': then}]})
            drafts.append(f"test('{sid} navigation', async ({{page}}) => {{\n"
                f"await test.step('STEP-{sid}', async () => {{ {body} }});\n}});")
        tree = Tree('R', {'R': Requirement('R', 'Catalog', text, None, scenarios=scenarios)})
        with patch.object(llm, 'ask_text', side_effect=lambda system, task, label, validate, **kw:
                          validate(HEADER + '\n'.join(drafts))):
            report = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda: {'ok': True}), workers=1)
        self.assertEqual(report['listed'], len(cases), report)
        return tree

    def app(self, code='<a href="/cedar">C-24</a>', panel=''):
        self.server.write_text(SERVER.replace('CODE_ENTRY', code).replace('PANEL_ENTRY', json.dumps(panel)))

    def test_net_gain_reports_a_previously_working_link_reaching_the_wrong_record(self):
        cases = []
        for sid, label, record in [('TITLE', 'Cedar', 'Cedar'), ('CODE', 'C-24', 'Cedar'),
                                   ('OTHER', 'Maple', 'Maple')]:
            cases.append((sid, f'Open the "{label}" link.', f'The heading reads "{record}".',
                f"""await page.goto('/');
                    await page.getByRole('link',{{name:'{label}',exact:true}}).click();
                    await expect(page.getByRole('heading')).toHaveText('{record}',{{timeout:1200}});"""))
        tree = self.generate('Each title and code must open its own catalog record.', cases)
        path = 'backend/src/routes/catalog.ts'
        (self.out / path).parent.mkdir(parents=True)
        (self.out / 'package.json').write_text(json.dumps({'scripts': {
            'build': f'cp {path} backend/dist/server.js'}}))
        good = SERVER.replace('CODE_ENTRY', '<a href="/cedar">C-24</a>').replace('PANEL_ENTRY', "''")
        (self.out / path).write_text(good.replace('/cedar">C-', '/maple">C-').replace('/maple">Maple', '/cedar">Maple'))
        initial = acceptance.run(self.out, tree, 'catalog')
        self.assertEqual((initial['passed'], initial['total']), (1, 3), initial)
        state = Tools(self.out, free_scaffold.spec(tree), tree, initial, lambda: 1000)
        state.write_file(path, good.replace('/cedar">Cedar', '/maple">Cedar'))
        note = state.run_tests()
        self.assertIn('passed 2 of 3', note)
        self.assertIn('including TITLE navigation', note)
        key = 'previously_passing_failures'
        self.assertEqual(state.test_evidence()[key], ['TITLE navigation'])
        state.write_file(path, good)
        self.assertIn('passed 3 of 3', state.run_tests())
        self.assertNotIn(key, state.test_evidence())

    def test_second_entry_in_the_changed_state_can_fail_with_a_working_form(self):
        edit = """const edit = page.getByRole('link',{name:'Edit',exact:true});
          await expect(edit).toBeVisible({timeout:1200});
          await edit.click();
          await page.getByLabel('Caption').fill('June');
          await page.getByRole('button',{name:'Edit',exact:true}).click();
          await expect(page.getByRole('heading')).toHaveText('June');"""
        save = """await page.goto('/');
          await page.getByRole('button',{name:'Save',exact:true}).click();
          await expect(page.getByRole('status')).toHaveText('Saved');
          await page.getByRole('link',{name:'Catalog',exact:true}).click();"""
        tree = self.generate('Saving the selection keeps editing available on the catalog page.', [
            ('FRESH', 'Open the catalog page and edit the caption to June.', 'June is displayed.',
             "await page.goto('/catalog');" + edit),
            ('SAVED', 'Click "Save", then open the catalog page, click "Edit", enter June, and click "Edit".',
             'Saved appears after saving. June is displayed after editing.', save + edit)])
        server = """require('node:http').createServer((req,res) => {
          if (req.url === '/api/health') return res.end('OK');
          res.setHeader('Content-Type','text/html');
          if (req.url === '/catalog') return res.end(`<h1>Catalog</h1><a href="/entry">Edit</a>
            <script>if (BROKEN && sessionStorage.saved) document.links[0].remove()</script>`);
          if (req.url === '/entry') return res.end(`<label>Caption<input id="caption"></label><h1></h1>
            <button onclick="document.querySelector('h1').textContent=caption.value">Edit</button>`);
          res.end(`<button onclick="sessionStorage.saved=1;document.querySelector('output').textContent='Saved'">Save</button>
            <output></output><a href="/catalog">Catalog</a>`);
        }).listen(process.env.PORT, function(){console.log('Application listening at http://localhost:'+this.address().port)});"""
        for broken in (True, False):
            self.server.write_text(server.replace('BROKEN', json.dumps(broken)))
            result = acceptance.run(self.out, tree, 'guard-' + str(broken), rebuild=False)
            self.assertEqual((result['passed'], result['total']), (1 if broken else 2, 2), result)
            self.assertTrue(result['tests']['FRESH navigation']['passed'])
            if broken:
                digest = Tools(self.out, free_scaffold.spec(tree), tree, result, lambda: 1000).digest(result)
                self.assertIn('/catalog', digest)
                self.assertIn('Edit', digest)

    def test_each_target_opens_the_same_record_instead_of_accepting_one_working_target(self):
        text = ('The Catalog list has named listitems Record Cedar and Record Maple. Each record displays its code and title. '
            'Clicking either the code or title opens that record. Cedar has code C-24 and saved cedar details; '
            'Maple has code M-81 and saved maple details. Each detail has a Catalog return link. '
            'Viewing the list alone does not require opening a record.')
        one = """await page.goto('/');
          await page.getByRole('listitem',{name:'Record Cedar',exact:true}).getByText('Cedar',{exact:true}).click();
          await expect(page.getByRole('heading')).toHaveText('Cedar');
          await expect(page.getByText('Saved cedar details',{exact:true})).toBeVisible();"""
        both = one + """
          await page.getByRole('link',{name:'Catalog',exact:true}).click();
          await page.getByRole('listitem',{name:'Record Cedar',exact:true}).getByText('C-24',{exact:true}).click();
          await expect(page.getByRole('heading')).toHaveText('Cedar');
          await expect(page.getByText('Saved cedar details',{exact:true})).toBeVisible();"""
        visible = """await page.goto('/');
          const row = page.getByRole('listitem',{name:'Record Cedar',exact:true});
          await expect(row.getByText('Cedar',{exact:true})).toBeVisible();
          await expect(row.getByText('C-24',{exact:true})).toBeVisible();"""
        tree = self.generate(text, [
            ('ONE', 'Open Cedar by both its code and title.', 'Both open Cedar with its saved details.', one),
            ('BOTH', 'Open Cedar by both its code and title.', 'Both open Cedar with its saved details.', both),
            ('VISIBLE', 'Inspect the list.', 'Cedar code and title are visible.', visible)])
        for mode, code, expected in [('correct', '<a href="/cedar">C-24</a>', 3),
                                     ('inert', '<span>C-24</span>', 2),
                                     ('wrong-record', '<a href="/maple">C-24</a>', 2)]:
            with self.subTest(mode=mode):
                self.app(code)
                result = acceptance.run(self.out, tree, mode, rebuild=False)
                self.assertEqual((result['passed'], result['total']), (expected, 3), result)
                self.assertTrue(result['tests']['ONE navigation']['passed'])
                self.assertTrue(result['tests']['VISIBLE navigation']['passed'])
                if mode != 'correct':
                    row = result['tests']['BOTH navigation']
                    failure = row['failed_operation']
                    self.assertEqual(failure['operation'], 'toHaveText')
                    self.assertIn("getByRole('heading')", failure['target'])
                    wrong_heading = 'Catalog' if mode == 'inert' else 'Maple'
                    self.assertIn(f'heading "{wrong_heading}"', row['aria'])

    def test_shared_title_is_insufficient_and_the_repair_sees_the_actual_destination(self):
        text = ('Home lists a Cedar field guide and a Catalog link. The Catalog lists Cedar and Maple. '
                'The guide and catalog detail have the same Cedar heading. Only the catalog detail '
                'displays its stock code C-24 in the status named Kind.')
        journey = """await page.goto('/');
          await page.getByRole('link', {name:'Catalog',exact:true}).click();
          await page.getByRole('link', {name:'Cedar',exact:true}).click();
          await expect(page.getByRole('heading')).toHaveText('Cedar');"""
        identify = journey + """
          await expect(page.getByRole('status',{name:'Kind',exact:true})).toHaveText('C-24');"""
        tree = self.generate(text, [
            ('HEADING', 'Open Catalog and click Cedar.', 'The heading says Cedar.', journey),
            ('RECORD', 'Open Catalog and click Cedar.', 'The heading says Cedar and Kind displays C-24.', identify)])
        for mode, target, passed in [('same-title', 'guide', 1), ('right-record', 'detail', 2)]:
            self.server.write_text("""const {createServer} = require('node:http');
createServer((req, res) => {
  res.setHeader('Content-Type', 'text/html');
  if (req.url === '/api/health') return res.end('ok');
  if (req.url === '/') return res.end('<a href="/guide">Cedar</a> <a href="/list">Catalog</a>');
  if (req.url === '/list') return res.end('<a href="/TARGET">Cedar</a> <a href="/maple">Maple</a>');
  if (req.url === '/maple') return res.end('<h1>Maple</h1>');
  res.end('<h1>Cedar</h1><output aria-label="Kind">' + (req.url === '/detail' ? 'C-24' : 'Field guide') + '</output>');
}).listen(process.env.PORT, function () { console.log('Application listening at http://localhost:' + this.address().port); });
""".replace('TARGET', target))
            result = acceptance.run(self.out, tree, mode, rebuild=False)
            self.assertEqual((result['passed'], result['total']), (passed, 2), result)
            self.assertTrue(result['tests']['HEADING navigation']['passed'])
            if mode == 'same-title':
                tools = Tools(self.out, free_scaffold.spec(tree), tree, result, lambda: 1000)
                digest = tools.digest(result)
                self.assertIn('/guide', digest)
                self.assertIn('Field guide', digest)
                self.assertIn('C-24', digest)
                last = next(line for line in digest.splitlines() if line.startswith('Last completed actions'))
                self.assertIn('Catalog', last)
                self.assertIn('Cedar', last)

    def test_single_interchangeable_representation_keeps_strict_or(self):
        tree = self.generate('One control named Open panel may be a link or a button and opens the Panel heading.', [
            ('PANEL', 'Use Open panel.', 'Panel is visible.', """await page.goto('/');
              await page.getByRole('link',{name:'Open panel',exact:true}).or(
                page.getByRole('button',{name:'Open panel',exact:true})).click();
              await expect(page.getByRole('heading')).toHaveText('Panel');""")])
        link = '<a href="/panel">Open panel</a>'
        button = '<form action="/panel"><button>Open panel</button></form>'
        # Put duplicate representations in separate landmarks, leaving the locator itself
        # responsible for the strict failure instead of the fixture's same-section check.
        for mode, html, expected in [('link', link, 1), ('button', button, 1),
            ('duplicate', '<nav>' + link + '</nav><main>' + button + '</main>', 0)]:
            self.app(panel=html)
            result = acceptance.run(self.out, tree, mode, rebuild=False)
            self.assertEqual((result['passed'], result['total']), (expected, 1), result)
            if not expected:
                self.assertIn('strict mode violation', str(result))


if __name__ == '__main__':
    unittest.main()
