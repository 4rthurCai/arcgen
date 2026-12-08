"""Catch invalid async locator values before they become application repair feedback."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_drafts, checks, llm
from arcgen.requirements import Requirement, Tree


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached TypeScript and Playwright')
class PromiseDraftTest(unittest.TestCase):
    def setUp(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached ARC_TEST_APP_MODULES and ARC_TEST_HARNESS')
        directory = TemporaryDirectory(prefix='arc-promise-draft-')
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        acceptance.setup(self.out)
        (self.out / '.arcgen/harness/node_modules').symlink_to(Path(harness).resolve() / 'node_modules')
        self.path = self.out / '.arcgen/e2e/probe.spec.ts'
        self.addCleanup(acceptance.SUITES.pop, str(self.out.resolve()), None)
        self.addCleanup(acceptance.REPORTS.pop, str(self.out.resolve()), None)
        self.header = "import {test, expect} from '../harness/acceptance_fixture.cjs';\n"

    def diagnostics(self, source):
        self.path.write_text(source)
        code, result = checks.run(['node', str(Path(acceptance.__file__).with_name('runtime_names.cjs')),
                                  str(self.out), '--test-module', str(self.path)], self.out, timeout=30)
        self.assertEqual(code, 0, result)
        return result

    def test_async_locator_matchers_and_actions_get_scenario_local_errors(self):
        source = self.header.replace('expect}', 'expect as verify}') + '''
async function item(page: any) {return page.getByRole('heading', {name:'Receipt'});}
test('BROKEN receipt', async ({page}) => {
  await verify(item(page)).toHaveText('Receipt');
  const pending = item(page);
  await verify.soft(pending).not.toBeVisible();
  await item(page).click();
});
test('VALID receipt', async ({page}) => {
  await verify(await item(page)).toHaveText('Receipt');
});
'''
        diagnostics = self.diagnostics(source)
        self.assertEqual(diagnostics.count('TS90001'), 2, diagnostics)
        self.assertIn("Property 'click' does not exist on type 'Promise<any>'", diagnostics)
        error = acceptance_drafts.TestTypeError(self.out, self.path, source, diagnostics)
        self.assertEqual(error.affected, {'BROKEN'})

    def test_valid_promises_custom_expect_and_unknown_values_are_not_rejected(self):
        source = self.header + '''
async function item(page: any) {return page.getByRole('heading', {name:'Receipt'});}
const syncItem = (page: any) => page.getByRole('heading', {name:'Receipt'});
function custom(expect: any, page: any) {expect(item(page)).toHaveText('custom contract');}
class Pending {then() {} }
namespace Custom {export class Promise {}}
test('VALID receipt', async ({page}) => {
  await expect(await item(page)).toHaveText('Receipt');
  const actual = await item(page);
  await expect(actual).toBeVisible();
  await expect(syncItem(page)).toHaveText('Receipt');
  await expect(Promise.resolve('Receipt')).resolves.toBe('Receipt');
  await expect(Promise.reject(new Error('pending'))).rejects.toThrow('pending');
  await expect(Promise.resolve(syncItem(page))).resolves.toHaveText('Receipt');
  await expect.poll(async () => 'Receipt').toBe('Receipt');
  expect(item(page)).toBeDefined();
  const unknown: any = item(page);
  await expect(unknown).toHaveText('unknown type');
  const maybe: Promise<any> | {locator: string} = Math.random() ? item(page) : {locator:'unknown'};
  await expect(maybe).toHaveText('uncertain type');
  await expect(new Pending()).toHaveText('custom thenable');
  await expect(new Custom.Promise()).toHaveText('custom class named Promise');
});
'''
        self.assertEqual(self.diagnostics(source), '')

    def test_normal_writer_keeps_valid_scenario_and_retries_bad_receiver(self):
        step = {'id':'VIEW', 'When':'The user opens the receipt.', 'Then':'The Receipt heading is visible.'}
        tree = Tree('R', {'R':Requirement('R', 'Receipt', '', None, scenarios=[
            {'id':'GOOD', 'steps':[step]}, {'id':'BAD', 'steps':[{**step, 'id':'OTHER'}]}])})
        helper = "async function heading(page: any) {return page.getByRole('heading', {name:'Receipt', exact:true});}\n"
        good = "test('GOOD receipt', async ({page}) => {await page.goto('/'); await expect(await heading(page)).toBeVisible();});\n"
        bad = "test('BAD receipt', async ({page}) => {await page.goto('/'); await expect(heading(page)).toBeVisible();});\n"
        fixed = bad.replace('expect(heading(page))', 'expect(await heading(page))')
        draft = self.header + helper + good + bad
        replies = [SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=text))
                   for text in (draft, self.header + fixed)]
        with patch.object(llm, '_complete', side_effect=replies) as model:
            report = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda:{'ok':True}), workers=1)
        self.assertEqual(report['listed'], 2, report)
        self.assertEqual(model.call_count, 2)
        feedback = str(model.call_args_list[1])
        self.assertIn('requires a Locator', feedback)
        self.assertIn('BAD', feedback)
        adopted = '\n'.join(acceptance.suite(self.out).values())
        self.assertIn(good.strip(), adopted)
        self.assertIn(fixed.strip(), adopted)
        self.assertNotIn(bad.strip(), adopted)
