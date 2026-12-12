"""Locator rewrites respect lexical receiver identity and the source's scope."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_drafts, checks, llm, source_locators
from arcgen.requirements import Requirement, Tree


HEADER = "import {test, expect, withFreshSession} from '../harness/acceptance_fixture.cjs';\n"
ENTRIES = {'R:1': {'role': 'dialog', 'name': 'Confirm'},
    'R:2': {'role': 'button', 'name': 'Archive'},
    'R:2@1': {'role': 'button', 'name': 'Archive', 'scope': 'R:1'},
    'R:3': {'role': 'button', 'name': 'ARCHIVE'}}
CALL = "getByRole('button', {name:'Archive',exact:true})"


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for TypeScript/Chromium controls')
class SourceLocatorBindingsTest(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.out = Path(self.directory.name)
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules or not (Path(modules) / 'typescript').is_dir():
            self.skipTest('ARC_TEST_APP_MODULES must point to the cached application dependencies')
        (self.out / 'node_modules').symlink_to(Path(modules).resolve(), target_is_directory=True)

    def compile(self, text, entries=ENTRIES):
        proof = acceptance_drafts.locator_bindings(self.out, text, None)
        return source_locators.compile_test(text, entries, bindings=proof)

    def harness(self):
        cached = os.getenv('ARC_TEST_HARNESS')
        if not cached:
            self.skipTest('ARC_TEST_HARNESS must point to the cached browser harness')
        acceptance.setup(self.out)
        for name in ('node_modules', 'browsers'):
            (self.out / '.arcgen/harness' / name).symlink_to(Path(cached).resolve() / name, target_is_directory=True)

    def test_real_receivers_aliases_hooks_and_typed_helpers(self):
        draft = HEADER + """
type View = ArcgenPlaywrightTypes.Page;
async function open(p: View) { return p.getByRole('button', {name:'Archive',exact:true}); }
test.beforeEach(async ({page: p}) => { await p.getByRole('button', {name:'Archive',exact:true}).count(); });
test('A checks', async ({page: p}) => {
  const browser = p;
  const owner = browser.bySource('R:1');
  await owner.getByRole('button', {name:'Archive',exact:true}).click();
  await browser.getByRole('button', {name:'Archive',exact:true}).count();
  await withFreshSession(browser, async fresh => {
    await fresh.getByRole('button', {name:'Archive',exact:true}).count();
  });
});
"""
        compiled = self.compile(draft)
        self.assertEqual(compiled.count('.describe('), 6)  # Five literal queries plus the explicit owner.
        direct = draft.replace('withFreshSession}', 'withDirectVisit as visit}').replace('withFreshSession(', 'visit(')
        self.assertEqual(self.compile(direct).count('.describe('), 6)
        self.assertIn('async function open(p: View)', compiled)
        # Bare IDs on a held owner never acquire the page-root case-variant scope.
        held = draft.replace("await owner." + CALL, "await owner.bySource('R:2')")
        self.assertIn('owner.getByRole("button"', self.compile(held))

    def test_unknown_and_shadowed_methods_keep_their_authored_semantics(self):
        examples = [
            "const adapter = {getByRole: (_role: string, options: {name: string, exact: boolean}) => options.name};\n"
                + "expect(adapter." + CALL + ").toBe('Archive');",
            'function open(page) { return page.' + CALL + '; }',
            "const record = {page: {getByRole: (_role, options) => options.name}}; record.page." + CALL + ';',
            "test('A checks', async ({page}) => { function local(page) { return page." + CALL + '; } });',
            'function changed(page: ArcgenPlaywrightTypes.Page) { page = replacement; return page.' + CALL + '; }',
            'type Page = {getByRole: Function}; function open(page: Page) { return page.' + CALL + '; }',
        ]
        for body in examples:
            with self.subTest(body=body):
                self.assertEqual(self.compile(HEADER + body), HEADER + body)
        # The spelling "page" does not make a Locator into a Page.
        shadow = HEADER + "test('A checks', async ({page: p}) => { const page = p.bySource('R:1'); page.bySource('R:2'); });"
        compiled = self.compile(shadow)
        self.assertEqual(compiled.count('name: "Confirm"'), 1)
        self.assertIn('page.getByRole("button"', compiled)

    def test_scoped_ids_require_a_page_without_doubling_a_held_owner(self):
        prefix = HEADER + "test('A checks', async ({page: p}) => { const owner = p.bySource('R:1'); "
        for call in ("owner.bySource('R:2@1')", "p.bySource('R:1').bySource('R:2@1')"):
            with self.subTest(call=call), self.assertRaisesRegex(source_locators.SourceBindingError, 'already includes'):
                self.compile(prefix + call + '; });')
        for declaration in ('function open(p)', 'function open(p: ArcgenPlaywrightTypes.Locator)'):
            with self.assertRaisesRegex(source_locators.SourceBindingError, 'confirmed fixture Page'):
                self.compile(HEADER + declaration + " { return p.bySource('R:2@1'); }")
        scoped = self.compile(HEADER + "function open(p: ArcgenPlaywrightTypes.Page) { return p.bySource('R:2@1'); }")
        self.assertEqual(scoped.count('name: "Confirm"'), 1)

    def test_unicode_positions_and_frozen_binding_identity(self):
        draft = HEADER + "test('A 🗂 checks', async ({page}) => { const title = '计划 🗂'; await page." + CALL + '.click(); });'
        proof = acceptance_drafts.locator_bindings(self.out, draft, None)
        compiled = source_locators.compile_test(draft, ENTRIES, bindings=proof)
        self.assertEqual(compiled.count('.describe('), 1)
        self.assertIn("'计划 🗂'", compiled)
        with self.assertRaisesRegex(source_locators.SourceBindingError, 'does not match'):
            source_locators.compile_test(draft.replace('🗂', 'X'), ENTRIES, bindings=proof)

    def test_data_mutations_do_not_taint_browser_receivers_or_rescope_locators(self):
        draft = HEADER + """
const names = {first: 'Cedar', filter: 'All'};
names.first = 'Juniper'; names.filter = 'Some'; names['last'] = 'Birch';
const rows = ['a']; let index = 0; rows[index] = 'b';
test('A checks', async ({page: p}) => {
  await p.bySource('R:2@1').count();
  const page = p.getByRole('region', {name:'List',exact:true});
  await expect(page.getByRole('region', {name:'Queue',exact:true})).toBeVisible();
  await page.bySource('R:2').click();
});
"""
        proof = acceptance_drafts.locator_bindings(self.out, draft, None)
        outcomes = {'A': [{'actionScope': 'region', 'scopeName': 'Queue', 'control': ['button', 'Archive']}]}
        compiled = source_locators.compile_test(draft, ENTRIES, outcomes=outcomes, bindings=proof)
        self.assertEqual(compiled.count('name: "Confirm"'), 1)
        self.assertIn('await page.getByRole("button"', compiled)
        self.assertNotIn('name: "Queue"', compiled)
        custom = HEADER + "test('A checks', async ({page}) => { page.getByRole = replacement; page." + CALL + '; });'
        self.assertEqual(self.compile(custom), custom)

    def test_browser_scopes_and_custom_method_both_remain_valid(self):
        self.harness()
        draft = HEADER + """
test('A 🗂 uses the declared container', async ({page: browser}) => {
  await browser.setContent('<button>Archive</button><section role="dialog" aria-label="Confirm"><button>Archive</button></section>');
  const owner = browser.bySource('R:1');
  await expect(browser.bySource('R:2@1')).toHaveCount(1);
  await expect(owner.bySource('R:2')).toHaveCount(1);
  const adapter = {getByRole: (_role: string, options: {name: string, exact: boolean}) => options.name};
  expect(adapter.getByRole('button', {name:'Archive',exact:true})).toBe('Archive');
  await expect(owner.getByRole('button', {name:'Archive',exact:true})).toHaveCount(1);
});
"""
        compiled = self.compile(draft)
        with acceptance.on_disk(self.out, {'scope.spec.ts': compiled}):
            target = self.out / 'browser-result.json'
            code, message = acceptance.command(self.out, [], target)
            self.assertEqual(code, 0, message)
            report = json.loads(target.read_text())
            self.assertEqual(report['stats']['expected'], 1)

    def test_browser_observation_keeps_exact_scope_without_inventing_source_ownership(self):
        self.harness()
        entries = {'DIRECTORY:1': {'name':'Search', 'role':'searchbox', 'requirement':'DIRECTORY'}}
        draft = HEADER + """
test('A scoped search', async ({page}) => {
  await page.setContent('<section role="region" aria-label="Directory"><input type="search" aria-label="Search" value="unchanged"></section>' +
    '<section role="region" aria-label="Details"><input type="search" aria-label="Search"></section>');
  const details = page.getByRole('region', {name:'Details',exact:true});
  const field = details.getByRole('searchbox', {name:'Search',exact:true});
  await field.fill('local query');
  await expect(field).toHaveValue('local query');
  await expect(page.getByRole('region', {name:'Directory',exact:true}).getByRole('searchbox', {name:'Search',exact:true})).toHaveValue('unchanged');
});
"""
        compiled = self.compile(draft, entries)
        self.assertNotIn('arc-source ', compiled)
        self.assertNotIn('DIRECTORY:1', compiled)
        with acceptance.on_disk(self.out, {'observed.spec.ts': compiled}):
            result = acceptance._report(self.out, 'observed', [], SimpleNamespace(log_tail=lambda: ''), {},
                time.monotonic() + 30)
        self.assertEqual((result['passed'], result['total']), (1, 1), result)
        observed = result['tests']['A scoped search']['verified_source']
        self.assertTrue(observed)
        self.assertTrue(all(item.startswith('arc-locator ') and item.endswith(' searchbox Search') for item in observed))

    def test_writer_retains_valid_scoped_sibling_after_binding_rejection(self):
        self.harness()
        tree = Tree('R', {'R': Requirement('R', 'Review',
            '"Confirm"(role=dialog) contains "Archive"(role=button).', None,
            scenarios=[{'id': sid} for sid in ('A', 'B')])})
        good = "test('A checks', async ({page}) => { await expect(page.bySource('R:2@1')).toBeVisible(); });\n// end-test A\n"
        bad = "test('B checks', async ({page}) => { const owner = page.bySource('R:1'); await expect(owner.bySource('R:2@1')).toBeVisible(); });\n// end-test B\n"
        corrected = bad.replace("owner.bySource('R:2@1')", "owner.bySource('R:2')")
        installed = SimpleNamespace(result=lambda: {'ok': True})
        responses = iter([HEADER + good + bad, HEADER + corrected])
        def response(*args, **kwargs):
            return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=next(responses)))
        with patch.object(llm, '_complete', side_effect=response) as writer:
            report = acceptance.generate(tree, self.out, installed, workers=1)
        self.assertEqual(report['listed'], 2, report)
        self.assertEqual(writer.call_count, 2)
        adopted = '\n'.join(acceptance.suite(self.out).values())
        self.assertEqual(adopted.count("test('A checks'"), 1)
        self.assertEqual(adopted.count("test('B checks'"), 1)
        self.assertNotIn('owner.getByRole("dialog"', adopted)


if __name__ == '__main__':
    unittest.main()
