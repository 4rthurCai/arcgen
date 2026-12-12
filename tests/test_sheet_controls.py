"""Fixed diagnostic membership, browser observations and worker boundary."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import sheet_controls as controls
import final_repair_child as worker
from arcgen import acceptance


def observations():
    rows = {}
    for name in controls.CASES:
        snapshot = dict(target=True, guard=True)
        if name in controls.TRANSFERS:
            snapshot['source'] = True
        rows[name] = dict(live=snapshot, reloaded=snapshot.copy())
    for name in ('batch_above', 'batch_below'):
        rows[name]['feedback'] = True
    return dict(browser=controls.BROWSER, rows=rows)


class GestureReport(unittest.TestCase):
    def test_actual_coverage_and_independent_results(self):
        raw = observations()
        self.assertEqual(len(raw['rows']), 16)
        self.assertEqual(controls.summary(raw)['passed'], 16)
        for key, row in raw['rows'].items():
            for phase in ('live', 'reloaded'):
                for part in row[phase]:
                    with self.subTest(key=key, phase=phase, part=part):
                        row[phase][part] = False
                        report = controls.summary(raw)
                        self.assertEqual((report['total'], report['passed']), (16, 15))
                        self.assertEqual(set(report['errors']), {key})
                        self.assertIn(phase, report['errors'][key])
                        self.assertIn(part, report['errors'][key])
                        row[phase][part] = True

    def test_unobserved_reload_and_missing_feedback_cannot_mask_partial_write(self):
        raw = observations()
        bad = raw['rows']['batch_above']
        bad.update(feedback=False, blocked='refresh')
        bad['live']['target'] = False
        del bad['reloaded']
        error = controls.summary(raw)['errors']['batch_above']
        for symptom in ['Range error', 'live mismatch', 'refresh']:
            self.assertIn(symptom, error)
        del bad['live']
        with self.assertRaises(ValueError):
            controls.summary(raw)

    def test_all_failures_stay_bounded_and_exact_diagnostics_remain_selectable(self):
        raw = observations()
        for name, row in raw['rows'].items():
            row['live']['target'] = row['reloaded']['guard'] = False
        report = controls.summary(raw)
        self.assertTrue(acceptance.completed_report(report))
        self.assertEqual(report['passed'], 0)
        self.assertLess(len(json.dumps(dict(tag='160 ' + 'a' * 64, report=report)).encode()), 16384)
        self.assertNotIn('browser', json.dumps(report))
        for name in raw['rows']:
            subset = worker.subset(report, name)
            self.assertEqual(subset['total'], 1)
            self.assertEqual(list(subset['errors']), [name])
        self.assertIn('runner_error', worker.subset(report, 'batch'))

    def test_only_applicable_phases_can_block(self):
        for name in controls.CASES:
            raw = observations()
            for stage in controls.stages(name):
                if stage == 'refresh':
                    continue
                raw['rows'][name] = dict(blocked=stage)
                self.assertEqual(controls.summary(raw)['passed'], 15)
        for name, invalid in [('undo_key', 'paste'), ('external_native', 'cut'),
                              ('batch_lower', 'feedback'), ('batch_below', 'redo'),
                              ('move_menu', 'other observation')]:
            raw = observations()
            raw['rows'][name] = dict(blocked=invalid)
            with self.assertRaises(ValueError):
                controls.summary(raw)

    def test_partial_or_unbounded_observations_rejected(self):
        for change in [
            lambda r: r.pop('batch_upper'),
            lambda r: r.update(unlisted={}),
            lambda r: r['branch_key'].update(blocked='setup'),
            lambda r: r['batch_below'].update(feedback=1),
            lambda r: r['move_native']['live'].pop('source'),
            lambda r: r['undo_key']['live'].update(target=0),
            lambda r: r['replaced_menu']['reloaded'].update(value='not a flag'),
            lambda r: r['batch_history'].update(reloaded=None),
        ]:
            raw = observations()
            change(raw['rows'])
            with self.assertRaises(ValueError):
                controls.summary(raw)
        with self.assertRaises(ValueError):
            controls.summary(dict(observations(), browser='other'))
