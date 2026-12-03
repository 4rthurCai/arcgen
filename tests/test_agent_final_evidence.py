"""Deadline exits preserve app bytes without inventing a final own-test score."""

import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import acceptance, agent, llm, scaffold
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree


def completed(passed=2, total=3):
    return {'exit': 0 if passed == total else 1, 'passed': passed, 'total': total,
            'tests': {f'S{i} record': {'passed': i < passed} for i in range(total)}}


class FinalEvidenceTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.out = Path(temporary.name)
        self.page = self.out / 'frontend/src/pages/Board.tsx'
        self.page.parent.mkdir(parents=True)
        self.page.write_bytes(b'original\r\n')
        self.spec = {**scaffold.EMPTY_SPEC, 'modules': [{'id': 'board',
            'pages': [{'component': 'Board', 'route': '/'}]}]}
        self.tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'Board', '', None,
            scenarios=[{'id': f'S{i}', 'steps': []} for i in range(3)])})
        self.time_left = 1000
        self.initial = completed()
        self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda: self.time_left)
        self.original = copy.deepcopy(self.state.best)

    def edit(self):
        self.state.write_file('frontend/src/pages/Board.tsx', 'changed')
        self.state.write_file('frontend/src/components/board/Extra.tsx', 'new file')

    def run_exit(self, runner):
        with patch.object(agent, 'Tools', return_value=self.state), \
                patch.object(llm, '_complete', side_effect=llm.ToolsUnsupported('end control')), \
                patch.object(acceptance, 'run', side_effect=runner) as run:
            report = agent.run(self.out, self.spec, self.tree, self.initial, {}, lambda: self.time_left)
        return report, run

    def test_expired_dirty_exit_restores_exact_bytes_without_running_tests(self):
        self.edit()
        self.time_left = 0
        report, run = self.run_exit(AssertionError('Expired tests must not start'))
        run.assert_not_called()
        self.assertEqual(self.state.snapshot(), self.original)
        self.assertEqual(self.page.read_bytes(), b'original\r\n')
        self.assertTrue(report['restored'])
        self.assertIsNone(report['after'])
        self.assertIsNone(report['total'])
        evidence = report['self_test']
        self.assertEqual(evidence['final']['status'], 'unverified')
        self.assertEqual(evidence['final']['reason'], 'deadline')
        self.assertEqual((evidence['last_complete']['passed'], evidence['last_complete']['total']), (2, 3))
        self.assertEqual((evidence['best_checkpoint']['passed'], evidence['best_checkpoint']['total']), (2, 3))

    def test_failed_restored_recheck_is_unknown_while_completed_zero_is_a_real_score(self):
        for outcome, expected in (({'passed': 0, 'tests': {}, 'build_error': 'build timed out'}, None),
                                  (completed(0), 0)):
            with self.subTest(expected=expected):
                self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda: self.time_left)
                self.edit()
                first = {'passed': 0, 'tests': {}, 'build_error': 'invalid edit'}
                report, run = self.run_exit([first, outcome])
                self.assertEqual(run.call_count, 2)
                self.assertEqual(self.state.snapshot(), self.original)
                self.assertEqual(report['after'], expected)
                self.assertEqual(report['total'], 3 if expected == 0 else None)
                self.assertEqual(report['self_test']['final']['status'], 'verified' if expected == 0 else 'unverified')
                self.assertEqual(report['self_test']['last_complete']['passed'], 0 if expected == 0 else 2)

    def test_current_completed_revision_remains_verified_without_a_deadline_retest(self):
        self.time_left = 0
        report, run = self.run_exit(AssertionError('No pending edit'))
        run.assert_not_called()
        self.assertFalse(report['restored'])
        self.assertEqual((report['after'], report['total']), (2, 3))
        self.assertEqual(report['self_test']['final']['status'], 'verified')

    def test_selected_run_and_expired_fresh_attempt_do_not_replace_complete_history(self):
        with patch.object(acceptance, 'run', return_value=completed(1, 1)):
            self.state.run_tests('S0')
        evidence = self.state.test_evidence()
        self.assertEqual(evidence['final']['status'], 'unverified')
        self.assertEqual(evidence['last_complete']['total'], 3)
        self.time_left = 0
        with patch.object(acceptance, 'run', side_effect=AssertionError('Expired')) as runner:
            self.state.run_tests(fresh=True)
        runner.assert_not_called()
        self.assertEqual(self.state.test_evidence()['last_complete'], evidence['last_complete'])


if __name__ == '__main__':
    unittest.main()
