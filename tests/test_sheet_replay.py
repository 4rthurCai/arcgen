"""The old suite runs separately and must establish the pending response."""
import base64
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import sheet_replay as parent
import sheet_replay_child as child


def report(**changes):
    facts = dict(setup=True, attempted=True, held=True, released=True, status=200,
                 cells=dict(firstAfterReload='a', secondAfterReload='b'), pastes=1,
                 pasteTiming='before-release')
    facts.update(changes)
    attachment = dict(name='pending-switch-protocol',
                      body=base64.b64encode(json.dumps(facts).encode()).decode())
    specs = []
    for name in sorted(child.IDS):
        result = dict(status='passed', retry=0, attachments=[attachment] if name == 'GESTURE-pending' else [])
        specs.append(dict(title=name + ' scenario', tests=[dict(expectedStatus='passed', results=[result])]))
    return dict(suites=[dict(specs=specs)])


class GestureReplay(unittest.TestCase):
    def test_timings_do_not_replace_actual_outcomes(self):
        for label in ['before-release', 'after-release']:
            data = report(pasteTiming=label)
            tests, timing = child.outcomes(data, 0)
            self.assertEqual((sum(tests.values()), timing), (5, label))
            data['suites'][0]['specs'][0]['tests'][0]['results'][0]['status'] = 'failed'
            with self.assertRaises(ValueError):
                child.outcomes(data, 0)
            self.assertEqual(sum(child.outcomes(data, 1)[0].values()), 4)

    def test_incomplete_switch_and_duplicate_attempt_are_unverified(self):
        for change in [dict(setup=1), dict(held=False), dict(released=False), dict(attempted=False),
                       dict(status=409), dict(pastes=True), dict(pastes=2), dict(cells={}),
                       dict(pasteTiming='unknown')]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                child.outcomes(report(**change), 0)
        for issue in ['duplicate', 'missing', 'skipped', 'retry', 'absent attachment', 'runner']:
            data = report()
            specs = data['suites'][0]['specs']
            pending = next(r for r in specs if r['title'].startswith('GESTURE-pending '))
            result = pending['tests'][0]['results'][0]
            if issue == 'missing':
                specs.pop()
            if issue == 'duplicate':
                specs.append(pending)
            if issue == 'skipped':
                result['status'] = 'skipped'
            if issue == 'retry':
                result['retry'] = 1
            if issue == 'absent attachment':
                result['attachments'] = []
            if issue == 'runner':
                data['errors'] = ['worker error']
            with self.subTest(issue=issue), self.assertRaises(ValueError):
                child.outcomes(data, 0)

    def test_uses_original_fixtures_for_replay_only(self):
        pins = dict(harness='browser', controller={})
        original = parent.host.KIT

        def check(mode, files, packet, bound, harness):
            self.assertEqual(mode, 'own')
            self.assertEqual(parent.host.KIT, Path('historical'))
            self.assertEqual(parent.protocol.CHILD, parent.WORKER)
            self.assertEqual(parent.host.EXPECTED, 5)
            self.assertIn(parent.WORKER.name, bound['controller'])
            return dict(tests={}, timing='after-release')

        with patch.object(parent, 'fixture_kit', return_value=Path('historical')) as verify, \
                patch.object(parent.protocol, 'disposable', side_effect=check), \
                patch.object(parent.protocol, 'harness_pin', return_value='browser'):
            self.assertEqual(parent.replay({}, {}, pins, None)['fixtures'], parent.ORIGINAL)
            self.assertEqual(verify.call_count, 2)
            verify.side_effect = [Path('historical'), Path('changed')]
            with self.assertRaises(ValueError):
                parent.replay({}, {}, pins, None)
        self.assertEqual(parent.host.KIT, original)
        self.assertEqual(pins['controller'], {})
