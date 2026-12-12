"""Use independent synthetic fixtures. No model, retained inputs or evaluation."""

import copy
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import scoped_regression as regression
from tests.test_final_repair import observations as original
from tests.test_followup import observations as followup
from tests.test_github_observations import observations as arrival


def journeys():
    path = dict.fromkeys(regression.STAGES, True)
    return dict(first=path, second=dict(path), overview=dict(distinguishable=None, titleLinks=0), signOut=None)


class ScopedRegression(unittest.TestCase):
    def test_first_failure_stops_later_claims(self):
        for i, key in enumerate(regression.STAGES):
            data = journeys()
            for j, step in enumerate(regression.STAGES):
                data['first'][step] = True if j < i else False if j == i else None
            self.assertEqual(regression.scoped(data)['first_blocked'], dict(first=key, second=None))
            if key != 'saved':
                for inferred in (False, True):
                    data['first']['saved'] = inferred
                    with self.assertRaises(ValueError):
                        regression.scoped(data)

    def test_only_bounded_facts_and_explicit_outcomes(self):
        raw = journeys()
        raw['overview'].update(distinguishable=False, titleLinks=2)
        raw['signOut'] = dict(pending=True, after=False, inData=False)
        self.assertTrue(regression.scoped(raw)['sign_out']['pending'])
        for part, key, value in [('overview', 'titleLinks', True), ('overview', 'distinguishable', 'maybe'),
                                 ('signOut', 'pending', 1), ('first', 'clicked', None), ('second', 'path', 'private')]:
            with self.subTest(part=part, key=key), self.assertRaises(ValueError):
                invalid = copy.deepcopy(raw)
                invalid[part][key] = value
                regression.scoped(invalid)
        for invalid in ({'renamed': True}, {'available': 1}):
            with self.assertRaises(ValueError):
                regression.comparison({'available': True}, invalid)

    def collect(self, rows):
        names = ['final', 'followup', 'observations', 'scopes']
        pins = {name:'sha-' + name for name in names}
        with patch.object(regression, 'observe', side_effect=rows) as observer:
            result = regression.measure({'code':(b'data', 0)}, {}, Path('harness'), pins)
        self.assertEqual([c.args[2].stem for c in observer.call_args_list], ['github-' + k for k in names])
        self.assertEqual([call.args[3] for call in observer.call_args_list], list(pins.values()))
        self.assertTrue(all(c.args[1]['app']['sha256'] == result['app'] for c in observer.call_args_list))
        return result

    def test_history_and_new_flows_are_compared_even_with_a_net_gain(self):
        old, new = original(), arrival()
        new['revision'].update(stale=False, requested=False)
        before = self.collect([old, followup(), new, journeys()])
        old['clean']['lineage']['updatedDelta'] = False
        after = self.collect([old, followup(), arrival(), journeys()])
        self.assertEqual(len(before['checks']), 28)
        self.assertEqual(regression.comparison(before['checks'], after['checks']), {
            'gains':['observations.decision', 'observations.request'], 'losses':['final.comparison']})
        self.assertEqual(after['journeys']['first_blocked'], {'first':None, 'second':None})

    def test_transport_error_prevents_paired_result(self):
        with self.assertRaisesRegex(RuntimeError, 'Incomplete observations'):
            self.collect([original(), followup(), subprocess.CalledProcessError(1, 'node')])
