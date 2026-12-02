"""Keep verified tests when the background model request window expires."""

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


if __name__ == '__main__':
    unittest.main()
