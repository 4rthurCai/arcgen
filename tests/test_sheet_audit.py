"""Separate fresh diagnostics from earlier checks and probe scores."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import sheet_audit as audit
from tests.test_sheet_controls import observations


class Audit(unittest.TestCase):
    def setUp(self):
        raw = observations()
        raw['rows']['undo_key']['live']['target'] = False
        self.initial = audit.summary(raw)
        fresh = observations()
        fresh['rows']['redo_key']['reloaded']['guard'] = False
        self.sample = dict(app='new', raw=fresh, report=audit.summary(fresh))
        self.old = dict(app='new', tests=dict.fromkeys(audit.IDS, True), timing='after-release',
                        kind='retained-gesture-replay', fixtures=audit.replay.ORIGINAL, worker=audit.WORKER)

    def compare(self, **changes):
        return audit.comparison('new', self.initial, self.sample, {**self.old, **changes})

    def test_unchanged_total_can_hide_a_new_failure(self):
        self.old['tests']['GESTURE-selection'] = False
        result = self.compare()
        self.assertEqual(result['initial'], result['passed'])
        self.assertEqual(result['gains'], ['undo_key'])
        self.assertEqual(result['losses'], ['redo_key'])
        self.assertEqual(result['retained_losses'], ['GESTURE-selection'])
        self.assertEqual(result['retained_passed'], 4)
        self.assertEqual(result['timing'], 'after-release')

    def test_fresh_results_require_matching_archive_and_raw_observations(self):
        self.sample['app'] = 'old'
        with self.assertRaises(ValueError):
            self.compare()
        self.sample['app'] = 'new'
        self.sample['report'] = self.initial
        with self.assertRaises(ValueError):
            self.compare()

    def test_replay_identity_and_before_release_claims_require_evidence(self):
        self.assertEqual(self.compare(timing='before-release')['timing'], 'before-release')
        for bad in [dict(app='old'), dict(timing=None), dict(worker='unknown'), dict(fixtures='new'),
                    dict(tests={}), dict(tests=dict.fromkeys(audit.IDS, 1))]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.compare(**bad)
