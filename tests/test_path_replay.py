"""Test host-only original case selection and result accounting using synthetic reports."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import path_replay as replay


def sample(status='failed', message='Could not find a visible navigation target'):
    test = dict(projectName='chromium', expectedStatus='passed',
                results=[dict(status=status, retry=0, error=dict(message=message))],
                status='expected' if status == 'passed' else 'unexpected')
    spec = dict(file='sample.spec.ts', line=7, title='Example', tests=[test])
    stats = dict(expected=int(status == 'passed'), unexpected=int(status != 'passed'), skipped=0, flaky=0)
    return dict(config={}, errors=[], stats=stats, suites=[dict(suites=[dict(specs=[spec])])]), spec, test


class OriginalPaths(unittest.TestCase):
    chosen = [('sample.spec.ts', 7, 'Example')]

    def test_listing_does_not_claim_execution(self):
        report, _, test = sample()
        test['results'] = []
        self.assertEqual(replay.verify(report, self.chosen, 0, listing=True), 1)
        with self.assertRaises(ValueError):
            replay.verify(report, self.chosen, 0)
        with self.assertRaises(ValueError):
            replay.verify(sample()[0], self.chosen, 0, listing=True)

    def test_navigation_misses_remain_distinct_from_later_failures(self):
        for status, message, outcome in [('passed', '', 'passed'), ('failed', 'Duplicate text', 'failed'),
                                          ('timedOut', 'Timeout', 'timedOut'),
                                          ('failed', 'Could not find a visible navigation target', 'navigation')]:
            row = replay.verify(sample(status, message)[0], self.chosen, int(status != 'passed'))
            self.assertEqual(row['outcomes'], [outcome])
            self.assertEqual(row['navigation'], int(outcome == 'navigation'))
            self.assertEqual(row['passed'], int(status == 'passed'))

    def test_mixed_or_incomplete_reports_are_not_comparable(self):
        for change in ('retry', 'title', 'file', 'line', 'skipped', 'flaky', 'global', 'duplicate', 'substitute'):
            report, spec, test = sample()
            if change == 'retry':
                test['results'][0]['retry'] = 1
            elif change in ('title', 'file', 'line'):
                spec[change] = 'changed'
            elif change in ('skipped', 'flaky'):
                report['stats'][change] = 1
            elif change == 'global':
                report['errors'].append({'message':'Incomplete'})
            elif change == 'duplicate':
                report['suites'].append(dict(specs=[spec]))
            else:
                test['projectName'] = 'different'
            with self.subTest(change=change), self.assertRaises(ValueError):
                replay.verify(report, self.chosen, 1)

    def test_changed_app_never_starts_deployment(self):
        with patch.object(replay, 'deployment') as start, self.assertRaises(ValueError):
            replay.compare_frozen({}, dict(app={}))
        start.assert_not_called()
