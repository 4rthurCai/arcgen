"""Interrupted author replies retain complete declarations, not just marker comments."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from arcgen import acceptance, acceptance_drafts, acceptance_prefix, llm, request_window
from arcgen.requirements import Requirement, Tree


HEADER = "import {test, expect} from '../harness/acceptance_fixture.cjs';\n"


def declaration(sid, assertion=None):
    assertion = assertion or "await expect(page.getByRole('heading')).toHaveText('Inventory');"
    return (f"test('{sid} reads inventory', async ({{page}}) => {{\n"
        f"  await test.step('STEP-{sid}', async () => {{ {assertion} }});\n}});\n")


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached TypeScript and Playwright')
class MarkedPrefixTest(unittest.TestCase):
    def setUp(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached application and harness dependencies')
        temp = TemporaryDirectory(prefix='arc-marked-prefix-')
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        acceptance.setup(self.out)
        (self.out / '.arcgen/harness/node_modules').symlink_to(Path(harness).resolve() / 'node_modules')
        self.addCleanup(acceptance.SUITES.pop, str(self.out.resolve()), None)
        self.addCleanup(acceptance.REPORTS.pop, str(self.out.resolve()), None)

    def tree(self, ids=('A', 'B')):
        return Tree('R', {'R': Requirement('R', 'Inventory', '', None, scenarios=[
            {'id': sid, 'steps': [{'id': 'STEP-' + sid, 'Given': 'The inventory is open.',
                'When': 'Read the inventory heading.', 'Then': 'It says Inventory.'}]} for sid in ids])})

    def generate(self, tree):
        return acceptance.generate(tree, self.out, SimpleNamespace(result=lambda: {'ok': True}), workers=1)

    def recover(self, text, ids=('A', 'B')):
        return acceptance.completed_prefix(text, ids, lambda source: acceptance_drafts.split(self.out, source))

    def test_closed_window_keeps_complete_test_despite_repeated_marker(self):
        first = HEADER + '// end-test A\n' + declaration('A') + '// end-test A\n'
        interrupted = first + '// end-test B\n' + "test('B unfinished', async ({page}) => {"
        with patch.object(llm, 'ask_text', side_effect=request_window.Closed(interrupted)) as model:
            result = self.generate(self.tree())
        self.assertEqual((result['listed'], result['unlisted']), (1, ['B']), result)
        self.assertEqual(result['groups']['R']['recovered'], ['A'])
        model.assert_called_once()
        kept, = acceptance.suite(self.out).values()
        self.assertIn(declaration('A').strip(), kept)
        self.assertNotIn('B unfinished', kept)

    def test_duplicate_markers_recover_only_an_actual_trailing_mark(self):
        first = HEADER + '// end-test A\n' + declaration('A') + '// end-test A\n'
        for tail in ('', '// end-test B\n', '// end-test B\ntest(\'B cut', '// end-test B-'):
            with self.subTest(tail=tail):
                self.assertEqual(self.recover(first + tail), (first, ['A']))
        second = first + '// end-test B\n' + declaration('B') + '// end-test B\n'
        self.assertEqual(self.recover(second + "test('C cut"), (second, ['A', 'B']))

    def test_incomplete_or_misattributed_markers_cannot_complete_a_declaration(self):
        before = HEADER + '// end-test A\n'
        good = before + declaration('A') + '// end-test A\n'
        invalid = {
            'leading_only': before + '// end-test A\n' + declaration('A'),
            'inside_callback': before + "test('A cut', async ({page}) => {\n// end-test A\n});\n",
            'template': before + "const text = `\n// end-test A\n`;\n" + declaration('A'),
            'block': before + declaration('A') + '/*\n// end-test A\n*/\n',
            'duplicate_declaration': good + declaration('A') + '// end-test A\n',
            'unknown': good + '// end-test foreign\n',
            'wrong_order': HEADER + '// end-test B\n' + declaration('B') + '// end-test B\n'
                + declaration('A') + '// end-test A\n',
            'missing_first_tail': before + declaration('A') + '// end-test B\n'
                + declaration('B') + '// end-test B\n',
            'crossed_owners': before + declaration('A') + '// end-test B\n'
                + declaration('B') + '// end-test A\n',
        }
        for name, text in invalid.items():
            with self.subTest(name=name):
                self.assertIsNone(self.recover(text))

    def test_mark_looking_literal_is_harmless_when_a_real_tail_exists(self):
        prefix = HEADER + "const help = `\n// end-test A\n`;\n" + declaration('A') + '// end-test A\n'
        self.assertEqual(self.recover(prefix), (prefix, ['A']))
        fake = HEADER + declaration('A') + '/*\n// end-test A\n*/\n'
        self.assertEqual(acceptance_drafts.split(self.out, fake)['marked'], [])

    def test_unicode_crlf_and_normalized_types_preserve_raw_cut_bytes(self):
        header = (HEADER + "import type {Page} from '@playwright/test';\n"
            + "const note = '🍒 注释';\nfunction heading(p: Page) { return p.getByRole('heading'); }\n")
        body = declaration('A', "await expect(heading(page)).toHaveText('Inventory');")
        raw = ('```typescript\n' + header + '// end-test A\n' + body + '// end-test A\n').replace('\n', '\r\n')
        cut = raw + '// end-test B\r\n' + "test('B cut"
        self.assertEqual(self.recover(cut), (raw, ['A']))
        with patch.object(llm, 'ask_text', side_effect=request_window.Closed(cut)):
            result = self.generate(self.tree())
        self.assertEqual((result['listed'], result['unlisted']), (1, ['B']), result)
        kept, = acceptance.suite(self.out).values()
        self.assertIn('ArcgenPlaywrightTypes.Page', kept)
        self.assertIn(note := "const note = '🍒 注释';", kept)
        self.assertIn(note, raw)

    def test_capacity_failure_requests_only_missing_scenarios(self):
        first = HEADER + '// end-test A\n' + declaration('A') + '// end-test A\n'
        calls = []
        def writer(system, user, label, parse, **kwargs):
            calls.append(user)
            if len(calls) == 1:
                raise llm.CapacityError('cut fixture', first + '// end-test B\n')
            return parse(HEADER + declaration('B'))
        with patch.object(llm, 'ask_text', side_effect=writer):
            result = self.generate(self.tree())
        self.assertEqual(result['listed'], 2, result)
        self.assertEqual(result['groups']['R']['recovered'], ['A'])
        self.assertEqual(len(calls), 2)
        self.assertIn("scenario IDs: ['B']", calls[1])
        self.assertEqual(sum(code.count(declaration('A').strip()) for code in acceptance.suite(self.out).values()), 1)

    def test_capped_draft_and_its_capped_repair_keep_completed_original_bodies(self):
        first = HEADER + '// end-test A\n' + declaration('A') + '// end-test A\n' + '// end-test B\n'
        repair = '// end-test B\n' + declaration('B') + '// end-test B\n' + '// end-test C\n'
        responses = [SimpleNamespace(finish_reason='length', message=SimpleNamespace(content=text))
            for text in (first, repair)]
        tree = Tree('R', {'R': Requirement('R', 'Inventory', '', None,
            scenarios=[{'id': sid} for sid in ('A', 'B', 'C')])})
        with patch.object(llm, '_complete', side_effect=responses) as model:
            result = self.generate(tree)
        self.assertEqual((result['listed'], result['unlisted']), (2, ['C']), result)
        self.assertEqual(model.call_count, 2)
        self.assertIn("scenario IDs: ['B', 'C']", str(model.call_args_list[1]))
        kept, = acceptance.suite(self.out).values()
        for sid in ('A', 'B'):
            self.assertIn(declaration(sid).strip(), kept)
        self.assertNotIn("test('C", kept)

    def test_direct_output_cap_keeps_prefix_and_requests_a_standalone_missing_draft(self):
        first = HEADER + '// end-test A\n' + declaration('A') + '// end-test A\n' + '// end-test B\n'
        responses = [SimpleNamespace(finish_reason=finish, message=SimpleNamespace(content=text))
            for finish, text in [('length', first), ('stop', HEADER + declaration('B'))]]
        with patch.object(llm, '_complete', side_effect=responses) as model:
            result = self.generate(self.tree())
        self.assertEqual(result['listed'], 2, result)
        self.assertEqual(result['groups']['R']['recovered'], ['A'])
        self.assertEqual(model.call_count, 2)
        self.assertIn("scenario IDs: ['B']", str(model.call_args_list[1]))

    def test_unchanged_source_assertion_and_standalone_type_gates_still_reject(self):
        invalid = {
            'unchecked': declaration('A', "await page.goto('/');"),
            'tail_helper': declaration('A', "await missingHelper(page); await expect(page).toHaveTitle('Inventory');"),
            'binding': declaration('A', "await expect(page.bySource('unknown')).toBeVisible();"),
        }
        for name, body in invalid.items():
            with self.subTest(name=name):
                partial = HEADER + '// end-test A\n' + body + '// end-test A\n'
                with patch.object(llm, 'ask_text', side_effect=request_window.Closed(partial)) as model:
                    result = self.generate(self.tree())
                self.assertEqual(result['listed'], 0, result)
                self.assertIn('prefix_rejected', result['groups']['R'])
                self.assertFalse(acceptance.suite(self.out))
                model.assert_called_once()

    def test_fallback_work_is_bounded_and_parser_failure_stays_a_refusal(self):
        first = HEADER + '// end-test A\n' + declaration('A') + '// end-test A\n'
        real = lambda text: acceptance_drafts.split(self.out, text)
        inspect = Mock(side_effect=real)
        pending = first + '// end-test B\n' * (acceptance_prefix.LOOKBACK + 1)
        self.assertIsNone(acceptance.completed_prefix(pending, ['A', 'B'], inspect))
        self.assertEqual(inspect.call_count, acceptance_prefix.LOOKBACK)
        for unavailable in (Mock(return_value=None), Mock(side_effect=RuntimeError('parser unavailable'))):
            self.assertIsNone(acceptance.completed_prefix(first, ['A'], unavailable))
            unavailable.assert_called_once()


if __name__ == '__main__':
    unittest.main()
