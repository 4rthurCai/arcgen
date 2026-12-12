"""Deadline exits preserve app bytes without inventing a final own-test score."""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import acceptance, agent, hook_rules, llm, scaffold
from arcgen.hooks import Context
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
        route = self.out / 'backend/src/routes/board.ts'
        route.parent.mkdir(parents=True)
        route.write_text('export function register(app, db) {}\n')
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

    def test_final_equal_score_restores_missing_delivery_and_rechecks(self):
        route = self.out / 'backend/src/routes/board.ts'
        for kind in ('deleted', 'stub'):
            with self.subTest(kind=kind):
                route.write_bytes(self.original['backend/src/routes/board.ts'])
                self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda:1000)
                if kind == 'deleted':
                    route.unlink()
                else:
                    route.write_text(scaffold.stubs(self.spec)['backend/src/routes/board.ts'])
                self.state.dirty, self.state.revision = True, 1
                with patch.object(acceptance, 'run', return_value=copy.deepcopy(self.initial)):
                    self.state.run_tests()
                self.assertEqual(self.state.best_revision, 0)
                self.assertIn('backend/src/routes/board.ts', self.state.placeholders())
                report, run = self.run_exit([copy.deepcopy(self.initial)])
                self.assertTrue(report['restored'])
                self.assertEqual(run.call_count, 1)
                self.assertEqual(self.state.snapshot(), self.original)
                self.assertEqual(report['self_test']['final']['status'], 'verified')
                self.assertEqual(report['after'], 2)

    def test_delivery_tie_does_not_rank_different_passes_or_missing_sets(self):
        route = self.out / 'backend/src/routes/board.ts'
        route.unlink()
        self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda:1000)
        route.write_text('export function register(app, db) {}\n')
        self.page.unlink()
        self.state.dirty, self.state.revision = True, 1
        with patch.object(acceptance, 'run', return_value=copy.deepcopy(self.initial)):
            self.state.run_tests()
        report, run = self.run_exit(AssertionError('Incomparable missing files'))
        self.assertFalse(report['restored'])
        run.assert_not_called()
        self.assertFalse(self.page.exists())
        self.assertTrue(route.exists())

        self.page.write_bytes(self.original['frontend/src/pages/Board.tsx'])
        self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda:1000)
        route.unlink()
        self.state.dirty, self.state.revision = True, 1
        swapped = completed()
        swapped['tests']['S0 record']['passed'], swapped['tests']['S2 record']['passed'] = False, True
        with patch.object(acceptance, 'run', return_value=swapped):
            self.state.run_tests()
        report, run = self.run_exit(AssertionError('Different passing scenarios'))
        self.assertFalse(report['restored'])
        run.assert_not_called()
        self.assertFalse(route.exists())

    def test_expired_replay_preserves_the_verified_revision_without_starting(self):
        for title, row in self.initial['tests'].items():
            row['location'] = {'file': 'checks.spec.ts', 'line': 1}
        self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda:self.time_left)
        before = (self.state.full_revision, self.state.serial, self.state.partial,
                  self.state.test_evidence(), self.state.test_seconds.copy())
        self.time_left = 3
        with patch.object(acceptance, 'replay', side_effect=AssertionError('No replay time')) as replay:
            message = self.state.replay_tests('S0', 'S1')
        replay.assert_not_called()
        self.assertIn('Replay not started', message)
        self.assertEqual((self.state.full_revision, self.state.serial, self.state.partial,
                         self.state.test_evidence(), self.state.test_seconds), before)
        report, run = self.run_exit(AssertionError('No pending work'))
        run.assert_not_called()
        self.assertEqual(report['after'], 2)
        self.assertEqual(report['self_test']['final']['status'], 'verified')

    def test_same_checkpoint_keeps_current_measurement_for_all_rollback_triggers(self):
        for trigger in ('score', 'source', 'entry'):
            with self.subTest(trigger=trigger):
                initial, current = completed(5, 6), completed(5, 6)
                if trigger == 'score':
                    current = completed(2, 6)
                elif trigger == 'source':
                    initial['tests']['S0 record']['verified_source'] = ['visible source region']
                else:
                    initial['entry_problems'], current['entry_problems'] = [], ['Entry failed']
                state = Tools(self.out, self.spec, self.tree, initial, lambda:1000)
                with patch.object(acceptance, 'run', return_value=current):
                    message = state.run_tests(fresh=True)
                self.assertIn('historical result was not reproduced', message)
                self.assertEqual(state.revision, 0)
                self.assertEqual(state.reverts, 0)
                self.assertFalse(state.dirty)
                self.assertEqual(state.test_evidence()['final']['status'], 'verified')
                self.assertIs(state.latest, current)
                self.assertIs(state.best_result, initial)
                self.assertEqual(json.loads((self.out / state.full_evidence).read_text()), current)

    def test_unchanged_lower_score_does_not_loop_through_final_self_restores(self):
        from tests.test_agent import turn
        with patch.object(acceptance, 'run', return_value=completed(2, 6)) as runner, \
                patch.object(agent, '_agent_choice', return_value=(turn('run_tests', fresh=True), True, {})):
            report = agent.run(self.out, self.spec, self.tree, completed(5, 6), {}, lambda:1000)
        self.assertEqual((report['steps'], runner.call_count), (3, 3))
        self.assertEqual((report['after'], report['total'], report['reverts']), (2, 6, 0))
        self.assertFalse(report['restored'])
        self.assertEqual(report['self_test']['final']['status'], 'verified')
        self.assertEqual(report['self_test']['final']['revision'], 0)
        self.assertEqual(report['self_test']['best_checkpoint']['passed'], 5)

    def test_real_rollback_is_rechecked_once_even_if_best_score_cannot_recur(self):
        self.initial = completed(5, 6)
        self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda:1000)
        self.edit()
        with patch.object(acceptance, 'run', return_value=completed(2, 6)):
            self.state.run_tests()
        self.assertEqual(self.state.reverts, 1)
        self.assertTrue(self.state.dirty)
        restored_revision = self.state.revision
        report, runner = self.run_exit([completed(2, 6)])
        self.assertEqual(runner.call_count, 1)
        self.assertEqual(report['reverts'], 1)
        self.assertEqual(report['self_test']['final'],
            {'status':'verified', 'passed':2, 'total':6, 'revision':restored_revision})
        self.assertEqual(self.page.read_bytes(), b'original\r\n')

    def test_final_pending_run_that_rolls_back_still_rechecks_actual_restored_bytes(self):
        self.initial = completed(5, 6)
        self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda:1000)
        self.edit()
        report, runner = self.run_exit([completed(2, 6), completed(2, 6)])
        self.assertEqual(runner.call_count, 2)
        self.assertEqual(report['reverts'], 1)
        self.assertEqual(report['after'], 2)
        self.assertEqual(report['self_test']['final']['status'], 'verified')
        self.assertEqual(self.page.read_bytes(), b'original\r\n')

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
        self.initial['tests']['S9 record']['failed_operation'] = {'operation':'click', 'target':'link Close'}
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
        failed = completed(9, 10)
        failed['tests']['S9 record']['failed_operation'] = {'operation':'click', 'target':'link Close'}
        with patch.object(acceptance, 'run', return_value=failed):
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

    def disputed_state(self, message='Error: missing link Close\n    at old.ts:10:2'):
        self.initial = completed(8, 10)
        self.tree.nodes['ROOT'].scenarios = [{'id': f'S{i}', 'steps': []} for i in range(10)]
        self.initial['tests']['S9 record'].update(error='old-group', failed_operation={
            'group': 'LABEL Then close', 'operation': 'click', 'target': 'link Close'})
        self.initial['errors'] = {'old-group': message}
        self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda: self.time_left)
        self.state.dispute_test('S9 record', 'The source specifies a button Close; this assertion requires a link.')
        return copy.deepcopy(self.initial)

    def apply_disputed_result(self, current):
        self.edit()
        current['passed'] = 9
        current['tests']['S8 record']['passed'] = True
        with patch.object(acceptance, 'run', return_value=current):
            return self.state.run_tests()

    def test_dispute_does_not_skip_a_new_source_failure_in_same_scenario(self):
        current = self.disputed_state()
        current['tests']['S9 record']['failed_operation'] = {
            'group': 'VALUE Then saved quantity', 'operation': 'toHaveText', 'target': 'status quantity'}
        current['errors']['old-group'] = 'Error: expected 7, received 0'
        digest = self.apply_disputed_result(current)
        self.assertIn('Earlier disputes do not cover', digest)
        self.assertFalse(self.state.is_disputed('S9 record'))
        context = Context(self.state, 'repair', budget=2)
        self.assertIn('1 tests still fail', hook_rules.failures_remain(context, 'finish').block)
        report, _ = self.run_exit(AssertionError('No pending changes'))
        self.assertEqual(report['steps'], 1, 'New failure must reach the repair model')
        self.assertEqual(report['reason'], 'tools_unsupported')
        self.assertEqual(report['after'], 9, 'Disputes never change measured scores')
        self.assertIn('S9 record', report['disputes'], 'Retain the recorded claim')
        self.assertEqual(json.loads(self.state.context_snapshot())['active_disputes'], [])

    def test_same_failure_with_reordered_error_groups_keeps_dispute(self):
        current = self.disputed_state()
        current['tests']['S9 record']['error'] = 'new-group'
        current['errors'] = {'new-group': '\x1b[31mError: missing link Close\x1b[0m\n    at new.ts:99:3'}
        current['tests']['S9 record'].update(aria='different unrelated rows', url='/board?view=2')
        self.apply_disputed_result(current)
        report, _ = self.run_exit(AssertionError('Same disputed failure needs no model'))
        self.assertEqual((report['reason'], report['steps'], report['after']), ('disputes_remaining', 0, 9))

    def test_dispute_does_not_hide_changed_multiline_received_value(self):
        message = 'Expected: "Board\nat noon"\nReceived: "Board\nat dusk"\n    at old.ts:10:2'
        current = self.disputed_state(message)
        current['errors']['old-group'] = message.replace('at dusk', 'at dawn')
        self.assertIn('Earlier disputes do not cover', self.apply_disputed_result(current))
        self.assertFalse(self.state.is_disputed('S9 record'))
        self.assertEqual(self.state.completion_reason(), '')

    def test_changed_assertion_evidence_needs_new_dispute_without_expanding_cap(self):
        current = self.disputed_state()
        current['errors']['old-group'] = 'Error: expected count 1, received 2'
        self.apply_disputed_result(current)
        self.assertEqual(self.state.completion_reason(), '')
        revised = 'The source permits two links in this region, but this new assertion insists on one.'
        self.state.dispute_test('S9 record', revised)
        self.assertEqual(self.state.disputed, {'S9 record': revised})
        self.assertEqual(self.state.completion_reason(), 'disputes_remaining')
        with self.assertRaises(ValueError):
            self.state.dispute_test('S9 record', revised)
        self.state.latest['tests']['S8 record']['passed'] = False
        self.state.latest['passed'] = 8
        with self.assertRaisesRegex(ValueError, 'cap'):
            self.state.dispute_test('S8 record', revised)

    def test_dispute_cannot_bind_passing_stale_subset_or_incomplete_evidence(self):
        for mode in ('passing', 'dirty', 'subset', 'incomplete'):
            with self.subTest(mode=mode):
                self.disputed_state()
                title = 'S8 record'
                if mode == 'passing':
                    title = 'S0 record'
                elif mode == 'dirty':
                    self.edit()
                elif mode == 'subset':
                    self.state.partial = True
                else:
                    self.state.latest['runner_error'] = 'interrupted'
                with self.assertRaisesRegex(ValueError, 'current failure'):
                    self.state.dispute_test(title, 'The source requires a different action from this assertion.')

    def test_missing_failure_observations_neither_register_nor_reuse_dispute(self):
        self.initial = completed(9, 10)
        self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda: self.time_left)
        with self.assertRaisesRegex(ValueError, 'lacks an error'):
            self.state.dispute_test('S9 record', 'The source permits a presentation that this check rejects.')
        current = self.disputed_state()
        current['tests']['S9 record'] = {'passed': False}
        current['errors'] = {}
        self.apply_disputed_result(current)
        self.assertFalse(self.state.is_disputed('S9 record'))
        self.assertEqual(self.state.completion_reason(), '')

    def test_recovered_infrastructure_failure_uses_current_full_suite_for_disputes(self):
        self.initial = {'passed': 0, 'tests': {}, 'build_error': 'Initial build failed'}
        self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda: self.time_left)
        current = completed(8, 10)
        for name in ('S8 record', 'S9 record'):
            current['tests'][name]['failed_operation'] = {'operation': 'click', 'target': 'link Close'}
        with patch.object(acceptance, 'run', return_value=current):
            self.state.run_tests()
        reason = 'The source requires a button Close instead of the link asserted here.'
        self.state.dispute_test('S9 record', reason)
        self.assertTrue(self.state.is_disputed('S9 record'))
        self.assertEqual(self.state.latest['passed'], 8)
        with self.assertRaisesRegex(ValueError, 'cap'):
            self.state.dispute_test('S8 record', reason)

    def test_pending_changes_do_not_report_old_disputes_as_currently_active(self):
        self.disputed_state()
        self.edit()
        self.assertFalse(self.state.is_disputed('S9 record'))
        self.assertEqual(json.loads(self.state.context_snapshot())['active_disputes'], [])
        self.time_left = 0
        report, _ = self.run_exit(AssertionError('Expired recheck'))
        self.assertEqual(report['active_disputes'], [])
        self.assertIn('S9 record', report['disputes'])
        self.assertEqual(report['self_test']['final']['status'], 'unverified')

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
