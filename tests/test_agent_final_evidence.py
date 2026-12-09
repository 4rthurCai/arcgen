"""Deadline exits preserve app bytes without inventing a final own-test score."""

import copy
import json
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

    def test_refused_restore_at_deadline_reports_failure_without_deleting_current_files(self):
        self.page.unlink()
        self.page.mkdir()
        unowned = self.page / 'current.txt'
        unowned.write_bytes(b'current source')
        self.state.dirty = True
        self.state.revision += 1
        self.time_left = 0
        report, run = self.run_exit(AssertionError('Expired tests must not start'))
        run.assert_not_called()
        self.assertFalse(report['restored'])
        self.assertTrue(report['restore_error']['current_preserved'])
        self.assertEqual(unowned.read_bytes(), b'current source')
        self.assertIsNone(report['after'])
        self.assertEqual(report['self_test']['final']['status'], 'unverified')

    def test_disputed_failure_can_stop_without_claiming_an_all_pass_result(self):
        self.initial = completed(9, 10)
        self.tree.nodes['ROOT'].scenarios = [{'id':f'S{i}', 'steps':[]} for i in range(10)]
        self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda: self.time_left)
        reason = 'The source allows either presentation; this generated check expects one.'
        self.state.dispute_test('S9 record', reason)
        original = copy.deepcopy(self.initial)
        report, run = self.run_exit(AssertionError('No new work or pending verification'))
        run.assert_not_called()
        self.assertEqual(report['reason'], 'disputes_remaining')
        self.assertEqual(report['steps'], 0)
        self.assertEqual((report['after'], report['total']), (9, 10))
        self.assertEqual(report['self_test']['final']['status'], 'verified')
        self.assertEqual(report['self_test']['best_checkpoint']['passed'], 9)
        self.assertEqual(report['disputes'], {'S9 record':reason})
        self.assertEqual(self.state.latest, original)
        self.assertFalse(self.state.passed())

    def test_disputed_completion_does_not_survive_a_failed_restored_recheck(self):
        self.initial = completed(10, 10)
        self.tree.nodes['ROOT'].scenarios = [{'id':f'S{i}', 'steps':[]} for i in range(10)]
        self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda: self.time_left)
        self.edit()
        with patch.object(acceptance, 'run', return_value=completed(9, 10)):
            self.state.run_tests()
        self.state.dispute_test('S9 record', 'The source allows either presentation; this check expects one.')
        report, run = self.run_exit([{'passed':0, 'tests':{}, 'runner_error':'Restored check interrupted'}])
        self.assertEqual(run.call_count, 1)
        self.assertTrue(report['restored'])
        self.assertEqual(report['reason'], 'verification_failed')
        self.assertIsNone(report['after'])
        self.assertEqual(report['self_test']['final']['status'], 'unverified')
        self.assertEqual(report['self_test']['best_checkpoint']['passed'], 10)
        self.assertEqual(self.page.read_bytes(), b'original\r\n')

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

    def test_unverified_initial_source_never_overwrites_a_repair_after_runner_failure(self):
        incomplete = [
            {'passed': 0, 'total': 0, 'tests': {}},
            {**completed(3), 'exit': 124},
            {**completed(3), 'total': 4},
            {**completed(3), 'exit': None},
            *[{**completed(3), key: 'unverified initial result'}
              for key in ('build_error', 'server_error', 'runner_error')],
        ]
        for initial in incomplete:
            with self.subTest(initial=initial):
                self.page.write_bytes(b'export const value = ;\r\n')
                self.initial = initial
                self.state = Tools(self.out, self.spec, self.tree, initial, lambda: self.time_left)
                self.edit()
                self.state.write_file('frontend/src/pages/Board.tsx', 'export const value = 7;')
                current = self.state.snapshot()
                report, run = self.run_exit([{'passed': 0, 'tests': {}, 'runner_error': 'interrupted runner'}])
                self.assertEqual(run.call_count, 1)
                self.assertEqual(self.state.snapshot(), current)
                self.assertFalse(report['restored'])
                self.assertIsNone(report['after'])
                self.assertEqual(report['self_test']['final']['status'], 'unverified')
                self.assertIsNone(report['self_test']['best_checkpoint'])
                self.assertIsNone(report['self_test']['last_complete'])
                context = json.loads(self.state.context_snapshot())
                self.assertIsNone(context['best_full_suite'])
                self.assertIsNone(context['latest_full_suite'])

    def test_no_checkpoint_preserves_edits_at_deadline_and_on_exception(self):
        for deadline in (False, True):
            with self.subTest(deadline=deadline):
                self.page.write_bytes(b'export const value = ;\r\n')
                self.initial = {'passed': 0, 'tests': {}, 'build_error': 'initial parse failure'}
                self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda: self.time_left)
                self.edit()
                current = self.state.snapshot()
                revision = self.state.revision
                self.time_left = 0 if deadline else 1000
                if deadline:
                    report, run = self.run_exit(AssertionError('Expired tests must not start'))
                    run.assert_not_called()
                    self.assertFalse(report['restored'])
                    self.assertEqual(report['self_test']['final']['reason'], 'deadline')
                else:
                    with self.assertRaisesRegex(RuntimeError, 'runner crashed'):
                        self.run_exit(RuntimeError('runner crashed'))
                self.assertEqual(self.state.snapshot(), current)
                self.assertEqual(self.state.revision, revision)

    def test_first_completed_zero_pass_run_becomes_a_real_recovery_point(self):
        self.initial = {'passed': 0, 'tests': {}, 'build_error': 'initial parse failure'}
        self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda: self.time_left)
        self.edit()
        current = self.state.snapshot()
        with patch.object(acceptance, 'run', return_value=completed(0)):
            self.state.run_tests(automatic=True)
        self.assertEqual(self.state.test_evidence()['best_checkpoint']['passed'], 0)
        self.state.write_file('frontend/src/pages/Board.tsx', 'later broken edit')
        self.state.write_file('frontend/src/components/board/Unsaved.tsx', 'later new file')
        report, run = self.run_exit([{'passed': 0, 'tests': {}, 'build_error': 'later parse failure'}, completed(0)])
        self.assertEqual(run.call_count, 2)
        self.assertTrue(report['restored'])
        self.assertEqual(self.state.snapshot(), current)
        self.assertEqual((report['after'], report['total']), (0, 3))

    def test_incomplete_reports_cannot_rank_checkpoint_stall_or_finish(self):
        for invalid in ({**completed(3), 'total': 4}, {**completed(3), 'exit': 124},
                        {**completed(0), 'total': 4}, {**completed(0), 'exit': None}):
            with self.subTest(invalid=invalid):
                self.page.write_bytes(b'original\r\n')
                self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda: self.time_left)
                self.edit()
                current = self.state.snapshot()
                with patch.object(acceptance, 'run', return_value=invalid):
                    self.state.run_tests()
                self.assertEqual(self.state.snapshot(), current)
                self.assertEqual((self.state.best_score, self.state.stalled, self.state.reverts), (2, 0, 0))
                self.assertEqual(self.state.completion_reason(), '')
                self.assertEqual(self.state.test_evidence()['final']['status'], 'unverified')
                context = json.loads(self.state.context_snapshot())
                self.assertIsNone(context['latest_full_suite'])
                self.assertEqual(context['best_full_suite'], {'passed': 2, 'total': 3})
                report, run = self.run_exit([self.initial])
                self.assertEqual(run.call_count, 1)
                self.assertTrue(report['restored'])
                self.assertEqual(self.state.snapshot(), self.original)
                self.assertEqual((report['after'], report['total']), (2, 3))


if __name__ == '__main__':
    unittest.main()
