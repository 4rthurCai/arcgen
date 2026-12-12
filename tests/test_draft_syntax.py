"""Harmless TypeScript syntax must not hide real awaited fixture assertions."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_drafts, llm
from arcgen.requirements import Requirement, Tree


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached TypeScript')
class DraftSyntaxTest(unittest.TestCase):
    def setUp(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide ARC_TEST_APP_MODULES; no dependency installation')
        self.folder = TemporaryDirectory(prefix='arc-draft-syntax-')
        self.addCleanup(self.folder.cleanup)
        self.out = Path(self.folder.name)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        self.header = "import {test, expect} from '../harness/acceptance_fixture.cjs';\n"
        self.assertion = "await expect(page.getByRole('heading', {name:'Receipt', exact:true})).toBeVisible();"

    def parts(self, text):
        parts = acceptance_drafts.split(self.out, text)
        self.assertIsNotNone(parts, text)
        return parts

    def test_type_query_does_not_prevent_fixture_import_repair(self):
        body = "test('FLOW receipt', async ({page}) => { await test.step('VIEW Then', async () => { " + self.assertion + " }); });\n"
        for annotation in (
                '', 'type Fixture = typeof test;\n',
                'function unused(page: Parameters<typeof test>[1] extends never ? never : any) {}\n'):
            with self.subTest(annotation=annotation):
                original = self.header.replace('import {test, expect}', 'import test, {expect}') + annotation + body
                result = acceptance_drafts.fixture_test_import(self.out, original, None)
                self.assertEqual(result, original.replace('import test, {expect}', 'import { test, expect}'))
                self.assertEqual(acceptance._weak_drafts(result, {'FLOW':'VIEW'}, self.parts(result)), [])
        for use in ('const value = typeof test;', 'const value = test;', 'consume(test);'):
            with self.subTest(runtime_use=use):
                original = self.header.replace('import {test, expect}', 'import test, {expect}') + use + '\n' + body
                self.assertEqual(acceptance_drafts.fixture_test_import(self.out, original, None), original)
        only_type = "import test from '../harness/acceptance_fixture.cjs'; type Fixture = typeof test;"
        self.assertEqual(acceptance_drafts.fixture_test_import(self.out, only_type, None), only_type)

    def test_parenthesized_callbacks_retain_only_reachable_evidence(self):
        inline = 'async () => { ' + self.assertion + ' }'
        cases = {
            'plain': (f"await test.step('VIEW Then', {inline});", True),
            'wrapped': (f"await test.step('VIEW Then', (({inline})));", True),
            'local': (f"const check = (({inline})); await test.step('VIEW Then', (check));", True),
            'fresh': ("await test.step('VIEW Then', async () => { await withFreshSession(page, ((async fresh => { "
                + self.assertion.replace('page.', 'fresh.') + " }))); });", True),
            'direct': ("await test.step('VIEW Then', async () => { await visit(page, async next => { "
                + self.assertion.replace('page.', 'next.') + " }); });", True),
            'empty visit': ("await test.step('VIEW Then', async () => { await visit(page, async next => {}); });", False),
            'shadow visit': ("const visit = async () => {}; await test.step('VIEW Then', async () => { "
                "await visit(page, async next => { " + self.assertion.replace('page.', 'next.') + " }); });", False),
            'uncalled': (f"const check = (({inline})); await test.step('VIEW Then', async () => {{}});", False),
            'unawaited': (f"test.step('VIEW Then', (({inline})));", False),
            'empty': ("await test.step('VIEW Then', ((async () => {})));", False),
            'shadowed': ("const expect = () => ({toBeVisible: async () => {}}); "
                + f"await test.step('VIEW Then', (({inline})));", False),
            'constant': ("await test.step('VIEW Then', ((async () => { await expect(true).toBe(true); })));", False),
            'unreachable': ("await test.step('VIEW Then', ((async () => { return; " + self.assertion + " })));", False),
        }
        header = self.header.replace('expect}', 'expect, withFreshSession, withDirectVisit as visit}')
        for name, (body, checked) in cases.items():
            with self.subTest(name=name):
                text = header + "test('FLOW receipt', async ({page}) => { " + body + ' });'
                parts = self.parts(text)
                self.assertEqual(acceptance._weak_drafts(text, {'FLOW':'VIEW'}, parts), [] if checked else ['FLOW'])

    def test_normal_writer_lists_the_valid_draft_without_model_retry(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        if not harness:
            self.skipTest('provide ARC_TEST_HARNESS; no dependency installation')
        acceptance.setup(self.out)
        (self.out / '.arcgen/harness/node_modules').symlink_to(Path(harness).resolve() / 'node_modules')
        self.addCleanup(acceptance.SUITES.pop, str(self.out.resolve()), None)
        self.addCleanup(acceptance.REPORTS.pop, str(self.out.resolve()), None)
        step = {'id':'VIEW', 'Given':'The receipt page is available.',
                'When':'The user opens the home page.', 'Then':'The Receipt heading is visible.'}
        tree = Tree('R', {'R':Requirement('R', 'Receipt', '', None,
            scenarios=[{'id':'FLOW', 'steps':[step]}])})
        draft = (self.header.replace('import {test, expect}', 'import test, {expect}')
            + 'type Fixture = typeof test;\n'
            + "test('FLOW receipt', async ({page}) => { await test.step('VIEW Then', ((async () => { "
            + "await page.goto('/'); " + self.assertion + " }))); });\n// end-test FLOW\n")
        response = SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=draft))
        with patch.object(llm, '_complete', return_value=response) as model:
            report = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda:{'ok':True}), workers=1)
        self.assertEqual(report['listed'], 1, report)
        model.assert_called_once()
        adopted = next(iter(acceptance.suite(self.out).values()))
        self.assertIn('type Fixture = typeof test;', adopted)
        self.assertIn(self.assertion, adopted)


if __name__ == '__main__':
    unittest.main()
