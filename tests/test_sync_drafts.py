"""Resolved browser values can use synchronous assertions without a redundant await."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_drafts, llm
from arcgen.requirements import Requirement, Tree


HEADER = "import {test, expect as verify, expectAcrossReload as recheck} from '../harness/acceptance_fixture.cjs';\n"


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached TypeScript and Playwright')
class SynchronousDraftTest(unittest.TestCase):
    def setUp(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached application and harness dependencies')
        temp = TemporaryDirectory(prefix='arc-sync-draft-')
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        acceptance.setup(self.out)
        for name in ('node_modules', 'browsers'):
            (self.out / '.arcgen/harness' / name).symlink_to(Path(harness).resolve() / name)
        self.addCleanup(acceptance.SUITES.pop, str(self.out.resolve()), None)
        self.addCleanup(acceptance.REPORTS.pop, str(self.out.resolve()), None)

    def draft(self, sid, body):
        return (f"test('{sid} reads', async ({{page}}) => {{\n"
            f"  await test.step('STEP-{sid}', async () => {{ {body} }});\n}});\n")

    def test_only_resolved_browser_values_supply_synchronous_evidence(self):
        valid = {
            'count': "verify(await page.getByRole('row').count()).toBe(1);",
            'held': "const row = page.getByRole('row'); const count = await row.count(); verify(count).toBe(1);",
            'pending_read': "const count = page.getByRole('row').count(); verify(await count).toBe(1);",
            'soft': "verify.soft(await page.getByRole('textbox').inputValue()).not.toBe('');",
            'text': "verify(await page.getByRole('main').allTextContents()).toEqual(['Cedar']);",
            'title': "verify(await page.title()).toBe('Board');",
            'url': "verify(page.url()).toContain('/');",
            'reverse': "verify('Board').toBe(await page.title());",
            'returned': "return verify(await page.getByRole('row').count()).toBe(1);",
            'awaited': "await verify(page.getByRole('main')).toBeVisible();",
        }
        invalid = {
            'promise': "verify(page.getByRole('row').count()).toBeDefined();",
            'poll': "verify.poll(() => page.title()).toBe('Board');",
            'resolves': "verify(page.title()).resolves.toBe('Board');",
            'rejects': "verify(page.title()).rejects.toBe('Board');",
            'locator': "verify(page.getByRole('main')).toBeDefined();",
            'locator_matcher': "verify(page.getByRole('main')).toBeVisible();",
            'custom': "const obj = {count: async () => page.getByRole('main')}; verify(await obj.count()).toBeDefined();",
            'shadow': "const verify = v => ({toBe: () => {}}); verify(await page.getByRole('row').count()).toBe(1);",
            'unused': "const unused = async () => verify(await page.getByRole('row').count()).toBe(1);",
            'detached': "async function check() {verify(await page.getByRole('row').count()).toBe(1)} check();",
            'unreachable': "return; verify(await page.getByRole('row').count()).toBe(1);",
            'false_branch': "if (false) verify(await page.getByRole('row').count()).toBe(1);",
            'short_circuit': "const count = await page.getByRole('row').count(); false && verify(count).toBe(1);",
            'conditional': "const count = await page.getByRole('row').count(); true ? null : verify(count).toBe(1);",
            'while_false': "while (false) verify(await page.getByRole('row').count()).toBe(1);",
            'for_false': "for (;false;) verify(await page.getByRole('row').count()).toBe(1);",
            'literal': "verify(1).toBe(1);",
        }
        source = HEADER + ''.join(self.draft(sid, body) for sid, body in {**valid, **invalid}.items())
        parts = acceptance_drafts.split(self.out, source)
        self.assertEqual(set(parts['checked']), set(valid))
        self.assertEqual(acceptance._weak_drafts(source,
            {sid: 'STEP-' + sid for sid in [*valid, *invalid]}, parts), list(invalid))

    def test_overridden_browser_reads_and_type_only_expect_are_not_proof(self):
        for body in (
            "const row = page.getByRole('row'); row.count = async () => row; verify(await row.count()).toBeDefined();",
            "const row = page.getByRole('row'); row['count'] = async () => row; verify(await row.count()).toBeDefined();",
            "let value = await page.title(); value = page.getByRole('main'); verify(value).toBeDefined();",
        ):
            with self.subTest(body=body):
                self.assertEqual(acceptance_drafts.split(self.out, HEADER + self.draft('A', body))['checked'], [])
        type_only = HEADER.replace('expect as verify', 'type expect as verify')
        self.assertEqual(acceptance_drafts.split(self.out, type_only + self.draft('A',
            "verify(await page.title()).toBe('Board');"))['checked'], [])

    def test_scoped_and_capped_recovery_keep_the_original_synchronous_assertion(self):
        tree = Tree('R', {'R': Requirement('R', 'Inventory', '', None, scenarios=[
            {'id': sid, 'steps': [{'id':'STEP-' + sid, 'Given':'The inventory is open.',
                'When':'Read the inventory.', 'Then':'It contains exactly one record.'}]} for sid in ('A', 'B')])})
        assertion = "verify(await page.getByRole('row').count()).toBe(1);"
        good = self.draft('A', assertion)
        for capped in (False, True):
            with self.subTest(capped=capped):
                first = HEADER + good + ('// end-test A\ntest(\'B unfinished' if capped else
                    self.draft('B', "await recheck(page, 'state', async () => {});"))
                responses = [SimpleNamespace(finish_reason='length' if capped else 'stop',
                    message=SimpleNamespace(content=first)), SimpleNamespace(finish_reason='stop',
                    message=SimpleNamespace(content=HEADER + self.draft('B',
                        "await recheck(page, 'state', async () => {" + assertion + '});')))]
                with patch.object(llm, '_complete', side_effect=responses) as model:
                    result = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda:{'ok':True}), workers=1)
                self.assertEqual(result['listed'], 2, result)
                self.assertEqual(model.call_count, 2)
                self.assertIn("scenario IDs: ['B']", str(model.call_args_list[1]))
                source = '\n'.join(acceptance.suite(self.out).values())
                self.assertIn(good.strip(), source)
                self.assertIn(assertion, source)

    def test_first_validation_waits_for_the_existing_parser_install(self):
        source = HEADER + self.draft('A', "verify(await page.getByRole('row').count()).toBe(1);")
        tree = Tree('R', {'R': Requirement('R', 'Inventory', '', None, scenarios=[{'id':'A', 'steps':[
            {'id':'STEP-A', 'Given':'The inventory is open.', 'When':'Read the inventory.',
             'Then':'It contains exactly one record.'}]}])})
        modules = self.out / 'node_modules'
        target = modules.resolve()
        modules.unlink()
        def ready():
            if not modules.is_symlink():
                modules.symlink_to(target)
            return 0, ''
        install = SimpleNamespace(result=ready)
        reply = SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=source))
        with patch.object(llm, '_complete', return_value=reply) as model:
            result = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda:{'ok':True}),
                app_install=install, workers=1)
        self.assertEqual(result['listed'], 1, result)
        self.assertEqual(model.call_count, 1)

    def test_browser_count_and_content_assertions_still_fail_for_wrong_data(self):
        source = HEADER
        for sid, count, label in [('MATCH', 1, 'Cedar'), ('COUNT', 2, 'Cedar'), ('TEXT', 1, 'Birch')]:
            body = ("await page.setContent('<main><div role=\"row\">Cedar</div></main>'); "
                f"verify(await page.getByRole('row').count()).toBe({count}); "
                f"verify.soft(await page.getByRole('row').textContent()).toBe('{label}');")
            source += self.draft(sid, body)
        self.assertEqual(acceptance_drafts.split(self.out, source)['checked'], ['MATCH', 'COUNT', 'TEXT'])
        with acceptance.on_disk(self.out, {'values.spec.ts': source}):
            result = acceptance._report(self.out, 'values', [], SimpleNamespace(log_tail=lambda:''), {}, time.monotonic()+30)
        self.assertEqual((result['passed'], result['total']), (1, 3), result)
        self.assertTrue(result['tests']['MATCH reads']['passed'])
        for title in ('COUNT reads', 'TEXT reads'):
            self.assertFalse(result['tests'][title]['passed'])
            self.assertIn('Expected', result['errors'][result['tests'][title]['error']])


if __name__ == '__main__':
    unittest.main()
