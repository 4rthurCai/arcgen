"""Keep verified tests when the background model request window expires."""

import ast
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from arcgen import acceptance, browser_check, checks, free_scaffold, llm
from arcgen.requirements import Requirement, Tree


HEADER = "import {test, expect} from '../harness/acceptance_fixture.cjs';\n"


def declaration(sid):
    return (f"test('{sid} shows status', async ({{page}}) => {{\n"
        "  await expect(page.getByText('Ready', {exact:true})).toBeVisible();\n"
        f"}});\n// end-test {sid}\n")


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for real test listing')
class AcceptanceWindowTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        shutil.copytree(free_scaffold.TEMPLATE, self.out, dirs_exist_ok=True)
        if modules := os.getenv('ARC_TEST_APP_MODULES'):
            (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        else:
            code, message = checks.npm_install(self.out, waits=())
            self.assertEqual(code, 0, message)
        acceptance.setup(self.out)
        if harness := os.getenv('ARC_TEST_HARNESS'):
            (self.out / '.arcgen/harness/node_modules').symlink_to(Path(harness).resolve() / 'node_modules')
        else:
            self.assertTrue(browser_check.install(self.out)['ok'])
        self.addCleanup(lambda: acceptance.SUITES.pop(str(self.out.resolve()), None))
        self.left = 100
        self.create = Mock()
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=self.create)))
        gate = Mock()
        gate.recovered.return_value = False
        for target in (patch.object(llm, 'client', return_value=client), patch.object(llm, 'RATE'),
                patch.object(llm, 'network', gate), patch.object(llm, 'USAGE', llm.Usage()),
                patch.object(llm, '_reasoning', {}), patch.object(llm, '_json_mode', {}),
                patch.object(llm, '_stream', {}), patch.object(llm, 'provider_wait'),
                patch.object(llm.log, 'record')):
            target.start()
            self.addCleanup(target.stop)

    def completed(self, text, finish='stop'):
        self.left = 0  # An admitted response may arrive after the window closes.
        return SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason=finish,
            message=SimpleNamespace(content=text))])

    def generate(self, tree):
        return acceptance.generate(tree, self.out, SimpleNamespace(result=lambda: {'ok': True}),
            workers=1, remaining=lambda: self.left)

    def test_completed_unit_survives_and_queued_unit_is_not_requested(self):
        nodes = {'R': Requirement('R', 'Workspace', '', None, children=['A', 'B'])}
        for rid in ('A', 'B'):
            nodes[rid] = Requirement(rid, rid, '', 'R', scenarios=[{'id': rid + '-flow'}])
        self.create.side_effect = lambda **kwargs: self.completed(HEADER + declaration('A-flow'))
        with patch.object(acceptance, 'units', return_value=[('A', ['A']), ('B', ['B'])]):
            result = self.generate(Tree('R', nodes))
        self.create.assert_called_once()
        self.assertEqual((result['listed'], result['scenarios'], result['unlisted']), (1, 2, ['B-flow']))
        self.assertEqual(result['groups']['A']['listed'], 1)
        self.assertTrue(result['groups']['B']['request_window_closed'])
        self.assertEqual(len(acceptance.suite(self.out)), 1)
        self.assertFalse(list((self.out / '.arcgen/e2e').glob('*.spec.ts')))

    def test_scoped_repair_keeps_compiled_and_listed_declaration(self):
        tree = Tree('R', {'R': Requirement('R', 'Workspace', '', None,
            scenarios=[{'id': 'A-flow'}, {'id': 'B-flow'}])})
        self.create.side_effect = lambda **kwargs: self.completed(HEADER + declaration('A-flow'))
        result = self.generate(tree)
        self.create.assert_called_once()
        self.assertEqual((result['listed'], result['unlisted']), (1, ['B-flow']))
        self.assertTrue(result['groups']['R']['request_window_closed'])
        self.assertEqual(result['groups']['R']['reused'], ['A-flow'])
        self.assertIn('A-flow', next(iter(acceptance.suite(self.out).values())))

    def test_interrupted_prefix_is_validated_without_starting_a_split_request(self):
        tree = Tree('R', {'R': Requirement('R', 'Workspace', '', None,
            scenarios=[{'id': 'A-flow'}, {'id': 'B-flow'}])})
        partial = HEADER + declaration('A-flow') + "test('B-flow cut', async ({page}) => {"
        def cut(**kwargs):
            self.left = 0
            raise llm.StreamInterrupted('interrupted fixture', partial)
        self.create.side_effect = cut
        result = self.generate(tree)
        self.create.assert_called_once()
        self.assertEqual((result['listed'], result['unlisted']), (1, ['B-flow']))
        self.assertEqual(result['groups']['R']['recovered'], ['A-flow'])
        self.assertTrue(result['groups']['R']['request_window_closed'])
        self.assertNotIn('B-flow cut', next(iter(acceptance.suite(self.out).values())))

    def test_expired_callback_retry_stays_unverified(self):
        step = {'id': 'S', 'Given': 'The workspace is open.',
            'When': 'Open the status view.', 'Then': 'Ready is visible.'}
        tree = Tree('R', {'R': Requirement('R', 'Workspace', '', None,
            scenarios=[{'id': 'A-flow', 'steps': [step]}])})
        self.create.side_effect = lambda **kwargs: self.completed(HEADER + '// end-test A-flow\n')
        result = self.generate(tree)
        self.create.assert_called_once()
        self.assertEqual((result['listed'], result['unlisted']), (0, ['A-flow']))
        self.assertEqual(result['groups']['R']['callback_retry'], 'A-flow')
        self.assertTrue(result['groups']['R']['request_window_closed'])
        self.assertEqual(acceptance.suite(self.out), {})

    def test_interrupted_scoped_repair_keeps_only_independently_validated_prefix(self):
        tree = Tree('R', {'R': Requirement('R', 'Workspace', '', None,
            scenarios=[{'id': 'A-flow'}, {'id': 'B-flow'}])})
        for valid in (True, False):
            with self.subTest(valid=valid):
                self.left = 100
                self.create.reset_mock()
                partial = declaration('B-flow')
                if not valid:
                    partial = partial.replace("page.getByText('Ready', {exact:true})", 'missingHelper(page)')
                def answer(**kwargs):
                    if self.create.call_count == 1:
                        return SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason='stop',
                            message=SimpleNamespace(content=HEADER + declaration('A-flow')))])
                    self.left = 0
                    raise llm.StreamInterrupted('scoped reply cut off', partial)
                self.create.side_effect = answer
                result = self.generate(tree)
                self.assertEqual(self.create.call_count, 2)
                self.assertEqual(result['listed'], 2 if valid else 1)
                self.assertEqual(result.get('unlisted', []), [] if valid else ['B-flow'])
                details = result['groups']['R']
                self.assertTrue(details['request_window_closed'])
                if valid:
                    self.assertEqual(details['recovered'], ['B-flow'])
                else:
                    self.assertIn('prefix_rejected', details)
                    self.assertNotIn('missingHelper', next(iter(acceptance.suite(self.out).values())))

    def test_capacity_shrinks_to_singletons_and_respects_the_request_window(self):
        ids = ['A-flow', 'B-flow', 'C-flow', 'D-flow']
        tree = Tree('R', {'R': Requirement('R', 'Workspace', '', None,
            scenarios=[{'id': sid} for sid in ids])})
        for outcome in ('recovered', 'exhausted', 'expired'):
            with self.subTest(outcome=outcome):
                self.left = 100
                self.create.reset_mock()
                requests, attempts = [], {}
                def answer(**kwargs):
                    assigned = ast.literal_eval(kwargs['messages'][1]['content'].split(
                        'scenario IDs: ', 1)[1].splitlines()[0])
                    thinking = kwargs.get('extra_body', {}).get('thinking', {}).get('type')
                    requests.append((assigned, thinking))
                    scope = tuple(assigned)
                    attempts[scope] = attempts.get(scope, 0) + 1
                    if len(assigned) > 1:
                        partial = HEADER + declaration(ids[0]) if assigned == ids else ''
                        raise llm.StreamInterrupted('large request cut off', partial)
                    if attempts[scope] == 1 or (outcome == 'exhausted' and assigned == ['C-flow']):
                        if outcome == 'expired':
                            self.left = 0
                        raise llm.StreamInterrupted('single request cut off')
                    return SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason='stop',
                        message=SimpleNamespace(content=HEADER + declaration(assigned[0])))])
                self.create.side_effect = answer
                with patch.object(llm, 'QUICK_FAILURE_SECONDS', 0), patch.object(llm, 'MAX_RETRIES', 0):
                    result = self.generate(tree)
                expected = ids if outcome == 'recovered' else ['A-flow', 'B-flow', 'D-flow'] if outcome == 'exhausted' else ['A-flow']
                files = acceptance.suite(self.out)
                listed = [sid for name in sorted(files) for sid in acceptance.TEST.findall(files[name])]
                self.assertEqual(listed, expected)
                self.assertEqual(result['listed'], len(expected))
                self.assertEqual(result.get('unlisted', []), [sid for sid in ids if sid not in expected])
                self.assertEqual(self.create.call_count, 3 if outcome == 'expired' else 8)
                self.assertEqual([scope for scope, _ in requests[:3]], [ids, ids[1:3], ['B-flow']])
                if outcome != 'expired':
                    self.assertEqual([mode for _, mode in requests],
                        ['enabled', 'enabled', 'enabled', 'disabled', 'enabled', 'disabled', 'enabled', 'disabled'])
                self.assertFalse(list((self.out / '.arcgen/e2e').glob('*.spec.ts')))

    def test_split_validation_feedback_is_shared_across_descendants(self):
        ids = list('ABCD')
        step = {'id': 'VIEW', 'Given': 'At home', 'When': 'Read status', 'Then': 'Ready is visible'}
        tree = Tree('R', {'R': Requirement('R', 'Workspace', '', None,
            scenarios=[{'id': sid, 'steps': [step]} for sid in ids])})
        def body(sid):
            return declaration(sid).replace("  await expect", "  await test.step('VIEW', async () => { await expect").replace(
                '.toBeVisible();', '.toBeVisible(); });')
        for invalid in ('evaluate', 'title', 'nested'):
            with self.subTest(invalid=invalid):
                self.left = 100
                self.create.reset_mock()
                requests = []
                def answer(**kwargs):
                    messages = kwargs['messages']
                    assigned = ast.literal_eval(messages[1]['content'].split('scenario IDs: ', 1)[1].splitlines()[0])
                    requests.append(assigned)
                    if assigned == ids or invalid == 'nested' and assigned == ids[:2]:
                        raise llm.StreamInterrupted('capacity control')
                    if len(messages) == 4:
                        self.assertIn('rejected', messages[-1]['content'])
                        source = HEADER + ''.join(body(sid) for sid in assigned)
                    else:
                        source = HEADER + ''.join(body(sid) for sid in assigned)
                        if invalid == 'title':
                            source = source.replace("test('", "test(String('").replace(" shows status',", " shows status'),")
                        else:
                            source = source.replace('await expect(', 'await page.evaluate(() => 1); await expect(')
                    return SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason='stop',
                        message=SimpleNamespace(content=source))])
                self.create.side_effect = answer
                with patch.object(llm, 'QUICK_FAILURE_SECONDS', 0), patch.object(llm, 'MAX_RETRIES', 0):
                    result = self.generate(tree)
                expected = ['A'] if invalid == 'nested' else ids[:2]
                self.assertEqual(result['listed'], len(expected), result)
                self.assertEqual(result['unlisted'], [sid for sid in ids if sid not in expected])
                self.assertTrue(result['groups']['R']['split_validation_retry_reserved'])
                self.assertEqual(requests, [ids, ids[:2], ['A'], ['A'], ['B'], ids[2:]] if invalid == 'nested'
                    else [ids, ids[:2], ids[:2], ids[2:]])
                self.assertFalse(any('page.evaluate' in source for source in acceptance.suite(self.out).values()))

    def test_split_feedback_preserves_checked_bodies_and_stops_at_window(self):
        ids = list('ABCD')
        tree = Tree('R', {'R': Requirement('R', 'Workspace', '', None,
            scenarios=[{'id': sid} for sid in ids])})
        for expired in (False, True):
            with self.subTest(expired=expired):
                self.left = 100
                self.create.reset_mock()
                requests = []
                def answer(**kwargs):
                    messages = kwargs['messages']
                    assigned = ast.literal_eval(messages[1]['content'].split('scenario IDs: ', 1)[1].splitlines()[0])
                    requests.append(assigned)
                    if assigned == ids:
                        raise llm.StreamInterrupted('capacity control')
                    if assigned == ids[:2]:
                        source = HEADER + declaration('A') + declaration('B').replace(
                            'await expect(', 'await page.evaluate(() => 1); await expect(')
                        if expired:
                            self.left = 0
                    else:
                        self.assertEqual(len(messages), 2)
                        if assigned == ['B']:
                            self.assertIn('already passed compilation and listing', messages[1]['content'])
                            self.assertNotIn("test('A shows status'", messages[1]['content'])
                        source = HEADER + ''.join(declaration(sid) for sid in assigned)
                    return SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason='stop',
                        message=SimpleNamespace(content=source))])
                self.create.side_effect = answer
                with patch.object(llm, 'QUICK_FAILURE_SECONDS', 0), patch.object(llm, 'MAX_RETRIES', 0):
                    result = self.generate(tree)
                self.assertEqual(requests, [ids, ids[:2]] if expired else [ids, ids[:2], ['B'], ids[2:]])
                self.assertEqual(result['listed'], 1 if expired else 4, result)
                self.assertEqual(result.get('unlisted', []), ids[1:] if expired else [])
                compiled = '\n'.join(acceptance.suite(self.out).values())
                self.assertIn(declaration('A').split('// end-test')[0].strip(), compiled)
                self.assertNotIn('page.evaluate', compiled)
                if expired:
                    self.assertNotIn('split_validation_retry_reserved', result['groups']['R'])
                    self.assertTrue(result['groups']['R']['parts']['R.part1']['request_window_closed'])
                else:
                    self.assertEqual(result['groups']['R']['parts']['R.part1']['reused'], ['A'])

    def test_capped_split_retains_prefix_without_spending_validation_feedback(self):
        ids = list('ABCD')
        tree = Tree('R', {'R': Requirement('R', 'Workspace', '', None,
            scenarios=[{'id': sid} for sid in ids])})
        for prefix in ('', declaration('A')):
            with self.subTest(prefix=bool(prefix)):
                self.left = 100
                self.create.reset_mock()
                requests = []
                def answer(**kwargs):
                    messages = kwargs['messages']
                    assigned = ast.literal_eval(messages[1]['content'].split('scenario IDs: ', 1)[1].splitlines()[0])
                    requests.append(assigned)
                    if assigned == ids:
                        raise llm.StreamInterrupted('capacity control')
                    finish = 'stop'
                    if assigned == ids[:2]:
                        source, finish = HEADER + prefix + "test('B cut', async ({page}) => {", 'length'
                    else:
                        source = HEADER + ''.join(declaration(sid) for sid in assigned)
                        if len(messages) == 2:
                            source = source.replace('await expect(', 'await page.evaluate(() => 1); await expect(')
                    return SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason=finish,
                        message=SimpleNamespace(content=source))])
                self.create.side_effect = answer
                with patch.object(llm, 'QUICK_FAILURE_SECONDS', 0), patch.object(llm, 'MAX_RETRIES', 0):
                    result = self.generate(tree)
                self.assertEqual(requests, [ids, ids[:2], ids[2:], ids[2:]])
                self.assertEqual(result['listed'], 3 if prefix else 2, result)
                self.assertEqual(result['unlisted'], ['B'] if prefix else ids[:2])
                if prefix:
                    self.assertIn(prefix.split('// end-test')[0].strip(), '\n'.join(acceptance.suite(self.out).values()))

    def test_split_keeps_grouped_safe_sibling_when_window_closes(self):
        ids = list('ABCD')
        tree = Tree('R', {'R': Requirement('R', 'Workspace', '', None,
            scenarios=[{'id': sid} for sid in ids])})
        source = HEADER + """test.describe('Workspace', () => {
  const label = 'Ready';
  test.beforeEach(async ({page}) => { await page.goto('/'); });
  test.describe('Status', () => {
    test('A read', async ({page}) => { await expect(page.getByText(label)).toBeVisible(); });
    test('B edit', async ({page}) => { await page.evaluate(() => 1); });
  });
});"""
        def answer(**kwargs):
            if self.create.call_count == 1:
                raise llm.StreamInterrupted('capacity control')
            return self.completed(source)
        self.create.side_effect = answer
        with patch.object(llm, 'QUICK_FAILURE_SECONDS', 0), patch.object(llm, 'MAX_RETRIES', 0):
            result = self.generate(tree)
        self.assertEqual(self.create.call_count, 2)
        self.assertEqual(result['listed'], 1, result)
        self.assertEqual(result['unlisted'], ids[1:])
        self.assertNotIn('split_validation_retry_reserved', result['groups']['R'])
        compiled, = acceptance.suite(self.out).values()
        self.assertIn("const label = 'Ready';", compiled)
        self.assertIn("test.beforeEach", compiled)
        self.assertIn("test.describe('Status'", compiled)
        self.assertNotIn('page.evaluate', compiled)


if __name__ == '__main__':
    unittest.main()
