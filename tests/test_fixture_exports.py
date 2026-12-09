"""Invalid fixture imports belong to the test author, not application repair."""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_drafts, checks, llm
from arcgen.requirements import Requirement, Tree


HEADER = "import {test, expect, expectExactText} from '../harness/acceptance_fixture.cjs';\n"


def scenario(sid, action):
    return (f"test('{sid} receipt', async ({{page}}) => {{\n"
        f"  await test.step('VIEW-{sid}', async () => {{\n"
        f"    await page.goto('/');\n    {action}\n"
        "    await expect(page.getByRole('heading', {name:'Receipt', exact:true})).toBeVisible();\n"
        f"  }});\n}});\n// end-test {sid}\n")


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript and Playwright')
class FixtureExportsTest(unittest.TestCase):
    def setUp(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached application and harness dependencies')
        directory = TemporaryDirectory(prefix='arc-fixture-exports-')
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        acceptance.setup(self.out)
        for name in ('node_modules', 'browsers'):
            (self.out / '.arcgen/harness' / name).symlink_to(Path(harness).resolve() / name)
        self.path = self.out / '.arcgen/e2e/probe.spec.ts'
        self.addCleanup(acceptance.SUITES.pop, str(self.out.resolve()), None)
        self.addCleanup(acceptance.REPORTS.pop, str(self.out.resolve()), None)

    def diagnostics(self, source):
        self.path.write_text(source)
        code, text = checks.run(['node', str(Path(acceptance.__file__).with_name('runtime_names.cjs')),
            str(self.out), '--test-module', str(self.path)], self.out, timeout=30)
        self.assertEqual(code, 0, text)
        return text

    def test_calls_of_missing_exports_include_aliases_and_suggestions(self):
        for imported in ('absentHelper', 'absentHelper as localHelper', 'expectExactTex as localHelper'):
            with self.subTest(imported=imported):
                text = HEADER + f"import {{{imported}}} from '../harness/acceptance_fixture.cjs';\n"
                text += scenario('BROKEN', f'await ({imported.split()[-1]})(page);')
                diagnostic = self.diagnostics(text)
                self.assertRegex(diagnostic, r'TS(?:2305|2724):')
                self.assertIn(imported.split()[0], diagnostic)
                error = acceptance_drafts.TestTypeError(self.out, self.path, text, diagnostic)
                self.assertEqual(error.affected, {'BROKEN'})

    def test_valid_aliases_types_literals_and_other_modules_keep_their_behavior(self):
        (self.path.parent / 'neighbor.cjs').write_text('module.exports = {known: () => 1};\n')
        source = HEADER + '''
import {expectSelectedLabel as selected, chooseOptionByLabel as choose,
  pasteExternalText, expectCopiedText, sharedNames, expectTextToken, expectRecordSet,
  expectNamedRecordSet, expectAcrossReload, withFreshSession, readDownloadBytes}
  from '../harness/acceptance_fixture.cjs';
import type {absentType} from '../harness/acceptance_fixture.cjs';
import {type anotherAbsentType as LocalType} from '../harness/acceptance_fixture.cjs';
import {missingElsewhere} from './neighbor.cjs';
import {unusedHelper, optionalHelper, shadowedHelper} from '../harness/acceptance_fixture.cjs';
// import {absentHelper} from '../harness/acceptance_fixture.cjs';
const example = "import {absentHelper} from '../harness/acceptance_fixture.cjs'";
const absentHelper = () => 'local value';
function local(shadowedHelper: () => void) {shadowedHelper();}
test('VALID receipt', async ({page}) => {
  expect(absentHelper()).toBe('local value');
  optionalHelper?.();
  missingElsewhere();
  await expectExactText(page.getByRole('heading'), 'Receipt');
});
'''
        self.assertEqual(self.diagnostics(source), '')

    def test_unresolved_fixture_does_not_prove_a_missing_export(self):
        fixture = self.out / '.arcgen/harness/acceptance_fixture.cjs'
        fixture.rename(fixture.with_suffix('.saved'))
        self.assertEqual(self.diagnostics(
            "import {absentHelper} from '../harness/acceptance_fixture.cjs';\nabsentHelper();\n"), '')

    def test_scoped_retry_keeps_valid_bodies_and_unused_preamble_bindings(self):
        good = scenario('GOOD', '')
        corrected = scenario('OTHER',
            "await expectExactText(page.getByRole('heading', {name:'Receipt', exact:true}), 'Receipt');")
        bad = HEADER.replace('expectExactText', 'expectExactTex') + good + corrected.replace(
            'expectExactText', 'expectExactTex')
        fixed = "import {expectExactText} from '../harness/acceptance_fixture.cjs';\n" + corrected
        tree = Tree('R', {'R': Requirement('R', 'Receipt', '', None, scenarios=[
            {'id': sid, 'steps': [{'id': 'VIEW-' + sid, 'Given': 'The receipt is available at /.',
                'When': 'Open the receipt.', 'Then': 'The Receipt heading is visible.'}]}
            for sid in ('GOOD', 'OTHER')])})
        replies = [SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=text))
            for text in (bad, fixed)]
        with patch.object(llm, '_complete', side_effect=replies) as model:
            report = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda: {'ok': True}), workers=1)
        self.assertEqual(model.call_count, 2)
        feedback = model.call_args_list[1].args[0][1]['content']
        self.assertIn('exported member', feedback)
        self.assertIn("scenario IDs: ['OTHER']", feedback)
        self.assertEqual(report['listed'], 2, report)
        emitted, = acceptance.suite(self.out).values()
        self.assertIn(good, emitted)
        self.assertIn(corrected, emitted)
        self.assertIn(HEADER.replace('expectExactText', 'expectExactTex'), emitted)
        self.assertNotIn('await expectExactTex(', emitted)
        self.assertEqual(report['groups']['R']['reused'], ['GOOD'])
        self.assertEqual(self.diagnostics(emitted), '')

    def test_shared_helper_calls_remain_shared_author_errors(self):
        source = HEADER + "import {absentHelper as missing} from '../harness/acceptance_fixture.cjs';\n"
        source += 'function read(page: any) {return missing(page);}\n' + scenario('READ', 'await read(page);')
        diagnostic = self.diagnostics(source)
        self.assertIn('exported member', diagnostic)
        self.assertEqual(acceptance_drafts.TestTypeError(self.out, self.path, source, diagnostic).affected, set())

    def test_call_validation_is_static_not_an_execution_or_coverage_claim(self):
        source = HEADER + "import {absentHelper} from '../harness/acceptance_fixture.cjs';\n"
        source += 'function unused() {absentHelper();}\n' + scenario('READ', 'if (false) absentHelper();')
        diagnostic = self.diagnostics(source)
        self.assertEqual(diagnostic.count('TS2305:'), 2)
        self.assertNotIn('executed', diagnostic)

    def test_listing_is_not_execution_and_a_correct_import_runs_against_the_same_app(self):
        good = HEADER + scenario('READ',
            "await expectExactText(page.getByRole('heading', {name:'Receipt', exact:true}), 'Receipt');")
        bad = good.replace('expectExactText', 'expectExactTex')
        class Receipt(BaseHTTPRequestHandler):
            def do_GET(self):
                body = b'<h1>Receipt</h1>'
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *args):
                pass
        with ThreadingHTTPServer(('127.0.0.1', 0), Receipt) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                env = {'ARC_TEST_URL': f'http://127.0.0.1:{server.server_port}'}
                for text, valid in ((bad, False), (good, True)):
                    self.path.write_text(text)
                    listed = self.out / 'listed.json'
                    code, output = acceptance.command(self.out, ['--list'], listed, env=env, timeout=30)
                    self.assertEqual(code, 0, output)
                    self.assertEqual([row['title'] for row in acceptance.specs(json.loads(listed.read_text()))],
                        ['READ receipt'])
                    target = self.out / 'runtime.json'
                    code, output = acceptance.command(self.out, [], target, env=env, timeout=30)
                    self.assertEqual(code, 0 if valid else 1, output)
                    result, = list(acceptance.specs(json.loads(target.read_text())))
                    actual, = result['tests'][0]['results']
                    self.assertEqual(actual['status'], 'passed' if valid else 'failed')
                    if not valid:
                        self.assertIn('is not a function', actual['error']['message'])
                        self.assertIn('expectExactTex', actual['error']['message'])
            finally:
                server.shutdown()
                worker.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
