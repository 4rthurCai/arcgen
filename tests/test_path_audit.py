"""Check host-only replay attribution with synthetic reports."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import path_audit as audit
from tests.test_path_controls import original, observations
from tests.test_path_replay import sample


def subset():
    outcomes = ['passed', 'timedOut', 'failed'] + ['navigation'] * 20
    first = [None, dict(kind='timeout', line=None), dict(kind='strict', line=42)]
    return dict(app='changed', selection=audit.replay.MEMBERS, grader=audit.replay.GRADER,
                passed=1, total=23, navigation=20, outcomes=outcomes,
                first=first + [dict(kind='navigation', line=7)] * 20)


class Audit(unittest.TestCase):
    def test_original_cli_results_keep_no_browser_message_or_absolute_file(self):
        report, spec, test = sample('failed', 'strict mode violation: secret example')
        test['results'][0]['errorLocation'] = dict(file='private', line=11)
        chosen = [(spec['file'], spec['line'], spec['title'])]
        with patch.object(audit.replay, 'compare_frozen',
                          side_effect=lambda *_: audit.replay.verify(report, chosen, 1)):
            held = audit.original({}, {})
        self.assertEqual(held['first'], [dict(kind='strict', line=11)])
        self.assertNotIn('secret', str(held))
        self.assertNotIn('private', str(held))

    def test_changed_navigation_failure_is_not_a_gain(self):
        result = audit.validate_original(subset(), 'changed')
        self.assertEqual(result, dict(total=23, navigation=20, passed=1, passed_positions=[1]))
        ref = dict(subset(), app=audit.prepare.APP)
        ref['outcomes'][:2] = ['timedOut', 'passed']
        ref['first'][:2] = [dict(kind='timeout', line=None), None]
        pair = audit.compare_original(ref, subset(), 'changed')
        self.assertEqual(pair['losses'], [2])
        self.assertEqual(pair['gains'], [1])
        for key, val in [('app', 'original'), ('grader', 'other'), ('selection', 'new'),
                         ('navigation', 19), ('first', [None] * 23), ('total', 22), ('passed', 3),
                         ('outcomes', ['passed'] * 23), ('first', subset()['first'][:-1])]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit.validate_original(dict(subset(), **{key: val}), 'changed')

    def test_only_reported_cache_hits_receive_a_discount(self):
        usage = dict(prompt_tokens=10000, cached_prompt_tokens=5000,
                     cache_unreported_prompt_tokens=4000, completion_tokens=100)
        report = dict(usage=usage, seconds=3, entries=1)
        cost = audit.accounting(report)
        self.assertEqual(cost['tokens'], 10100)
        self.assertAlmostEqual(cost['estimated_cny'], .011)
        for key, value in [('seconds', float('nan')), ('usage', dict(usage, prompt_tokens=8999)),
                           ('usage', dict(usage, completion_tokens=False))]:
            with self.assertRaises(ValueError):
                audit.accounting(dict(report, **{key: value}))

    def test_replays_use_the_same_frozen_app_and_report_each_regression(self):
        raw = observations()
        raw['first'] = 'reload'
        raw['direct']['second'] = 'return'
        observed = dict(app='changed', raw=raw, report=audit.summary(raw))
        record = dict(dry=dict(initial=audit.summary(original())),
                      history=dict(checks=dict(a=True, b=False), journeys=dict(first_blocked={'first':'line'})))
        prior = dict(app='changed', checks=dict(a=False, b=True),
                     journeys=dict(first_blocked=dict(first='saved', second=None)))
        old = {str(i): True for i in range(100)}
        own = dict(app='changed', tests={**old, '1':False})
        reference = dict(subset(), app=audit.prepare.APP)
        result = audit.compare('changed', record, old, observed, prior, own, reference, subset())
        self.assertEqual(result['paths']['losses'], ['route-second'])
        self.assertEqual(result['paths']['remaining'], ['publish-first'])
        self.assertEqual(result['history']['losses'], ['a'])
        self.assertEqual(result['history']['gains'], ['b'])
        self.assertEqual(result['retained']['losses'], ['1'])
        self.assertEqual(result['history']['blocked_before']['first'], 'line')
        self.assertEqual(result['history']['blocked_after']['first'], 'saved')
        for position in range(5):
            args = deepcopy([observed, prior, own, reference, subset()])
            args[position]['app'] = 'other'
            with self.assertRaises(ValueError):
                audit.compare('changed', record, old, *args)

    def test_unchanged_application_never_enters_replay(self):
        from contextlib import nullcontext
        app = {'sha256':'unchanged'}
        with patch.object(audit.session, 'locked', return_value=nullcontext()), \
                patch.object(audit.session, 'comparison', return_value=nullcontext((None, dict(app=app), {}, {}))), \
                patch.object(audit.session, 'frozen_result', return_value=({}, dict(app=app), {})), \
                patch.object(audit, 'original') as replay, self.assertRaisesRegex(ValueError, 'No changed archive'):
            audit.audit(None)
        replay.assert_not_called()
