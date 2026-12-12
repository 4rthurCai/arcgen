"""A higher full-suite total can still lose an earlier flow."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import acceptance, scaffold
from arcgen.agent_tools import Tools, _full_outcomes
from arcgen.requirements import Requirement, Tree


def report(good, names='EABCD'):
    tests = {name + ' case': dict(passed=name in good, error='1', aria='page ' + name)
             for name in names}
    return dict(tests=tests, total=len(names), passed=len(good), exit=int(len(names) != len(good)),
                errors={'1': 'sample issue'})


class CheckpointPasses(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.tree = Tree('Q', {'Q': Requirement('Q', 'People', 'List of people', None)})
        self.state = Tools(self.root, scaffold.EMPTY_SPEC, self.tree, report('AB'), lambda: 1000)
        self.run_suite = self.enterContext(patch.object(acceptance, 'run'))

    def measure(self, outcome, **kwargs):
        self.run_suite.return_value = outcome
        return self.state.run_tests(fresh=True, **kwargs)

    def test_net_gain_shows_the_broken_flow_and_keeps_the_better_checkpoint(self):
        result = report('BCD')
        message = self.measure(result)
        self.assertTrue(message.startswith('passed 3 of 5.'))
        self.assertIn('1 now failing after passing at an earlier checkpoint, including A case', message)
        self.assertIn('Page at failure:\npage A', message)
        self.assertEqual(list(result['tests'])[0], 'E case')
        self.assertEqual(self.state.best_score, 3)
        self.assertIs(self.state.best_result, result)
        key = 'previously_passing_failures'
        self.assertEqual(self.state.test_evidence()[key], ['A case'])
        self.assertEqual(json.loads(self.state.context_snapshot())[key], ['A case'])
        self.assertIn('including A case', self.measure(report('BCDE'), automatic=True))
        self.assertNotIn('earlier checkpoint', self.measure(report('ABCDE')))
        self.assertNotIn(key, self.state.test_evidence())
        self.assertEqual(self.state.reverts, 0)
        self.assertEqual(self.run_suite.call_count, 3)

    def test_newly_repaired_case_stays_tracked_and_survives_report_compaction(self):
        self.measure(report('ABC'))
        result = report('ABDE')
        self.measure(result)
        compact = self.state.digest(result, inline_limit=120)
        self.assertIn('including C case', compact)
        self.assertIn('Full grouped report:', compact)
        self.assertIn('e.g. C:', compact)
        self.assertEqual(self.state.best_score, 4)
        self.assertEqual(self.run_suite.call_count, 2)

    def test_skip_noncurrent_subset_runner_failure_and_membership_change(self):
        self.measure(report('BCD'))
        key = 'previously_passing_failures'
        self.state.dirty = True
        self.assertNotIn(key, self.state.test_evidence())
        for value, args in [(report('BCD'), dict(grep='some')),
                            (dict(report('BCD'), runner_error='incomplete'), {}),
                            (report('BCDE', names='XBCDE'), {})]:
            self.assertNotIn('earlier checkpoint', self.measure(value, **args))
            self.assertNotIn(key, self.state.test_evidence())
            self.assertNotIn(key, json.loads(self.state.context_snapshot()))
        self.assertIn('including A case', self.measure(report('BCDE')))

    def test_an_incomplete_initial_report_cannot_seed_regressions(self):
        initial = dict(report('ABCDE'), runner_error='disconnected')
        self.state = Tools(self.root, scaffold.EMPTY_SPEC, self.tree, initial, lambda: 1000)
        self.assertNotIn('earlier checkpoint', self.measure(report('AB')))
        self.assertIn('including A case', self.measure(report('BCD')))

    def test_discarded_version_never_supplies_new_passes_and_restore_needs_a_retest(self):
        names = 'ABCDEF'
        page = 'frontend/src/pages/Board.tsx'
        spec = {**scaffold.EMPTY_SPEC, 'modules': [{'id': 'board',
            'pages': [{'component': 'Board', 'route': '/'}]}]}
        self.state = Tools(self.root, spec, self.tree, report('AB', names), lambda: 1000)
        self.state.write_file(page, 'export const value = 1;')
        self.assertIn('including A case', self.measure(report('BCDE', names)))
        saved = (self.root / page).read_bytes()
        self.state.write_file(page, 'export const value = 2;')
        self.assertNotEqual((self.root / page).read_bytes(), saved)
        self.measure(report('F', names))
        self.assertEqual(self.state.reverts, 1)
        self.assertEqual((self.root / page).read_bytes(), saved)
        key = 'previously_passing_failures'
        self.assertNotIn(key, self.state.test_evidence())
        self.measure(report('BCDE', names))
        self.assertEqual(self.state.test_evidence()[key], ['A case'])

    def test_no_cross_run_comparison_from_inferred_or_malformed_outcomes(self):
        for change in [dict(passed=1), dict(passed=True), dict(total=4), dict(build_error='error'),
                       dict(tests=[{}] * 5), dict(tests=42)]:
            self.assertEqual(_full_outcomes(dict(report('AB'), **change)), {})
        for row in [{}, {'passed': 0}, {'passed': None}]:
            value = report('AB')
            value['tests']['E case'] = row
            self.assertEqual(_full_outcomes(value), {})
