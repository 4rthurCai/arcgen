"""Synthetic protocol tests. No retained app, benchmark, browser or model required."""

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import final_controls
import final_repair as local
from final_repair_child import subset
from arcgen import acceptance


def observations():
    def entry():
        return dict(home=dict(titleLinks=0, collectionLinks=0), parentAndDirect=True)

    def branch(conflict):
        return dict(conflict=conflict, owner=entry(), guest=entry(), response=None if conflict else 200,
            status='Open' if conflict else 'Merged', headChanged=not conflict,
            headMatchesMerge=not conflict, incomingIntegrated=not conflict, targetEditPreserved=True,
            readmePreserved=True, sourceFileAndHeadPreserved=True, targetAndStatusUnchanged=conflict)

    return dict(clean=dict(branch(False), lineage=dict(targetScoped=True, sourceScoped=True,
        initialDelta=True, current=True, updatedDelta=True, newContent=True)), collision=branch(True),
        access=dict(publicParent=True, searchBoth=True, issues=dict(home=None, number=True, title=True),
                    privateAsGuest=403, privateAsOtherOwner=404),
        logout=dict(before=[200, 200, 200], cancelled=True, back=True, direct=True, reload=True,
                    current=401, sameAccount=200, otherAccount=200))


class FinalControls(unittest.TestCase):
    def test_no_home_shortcut_required_and_all_unrelated_sessions_survive(self):
        raw = observations()
        report = final_controls.summary(raw)
        self.assertTrue(acceptance.completed_report(report))
        self.assertEqual((report['passed'], report['total']), (9, 9))
        for key in ('sameAccount', 'otherAccount'):
            raw['logout'][key] = 401
            self.assertEqual(set(final_controls.summary(raw)['errors']), {'session'})
            raw['logout'][key] = 200

    def test_conflict_must_not_look_like_a_server_crash_or_delete_data(self):
        raw = observations()
        for code, ok in ((None, True), (409, True), (200, False), (500, False)):
            raw['collision']['response'] = code
            self.assertEqual(final_controls.summary(raw)['tests']['conflict']['passed'], ok)
        raw['collision'].update(response=409, targetEditPreserved=False)
        self.assertEqual(set(final_controls.summary(raw)['errors']), {'conflict'})

    def test_observations_cover_commit_identity_and_each_write_after_reload(self):
        for key, name in [('initialDelta', 'comparison'), ('updatedDelta', 'comparison'),
                          ('current', 'revision'), ('sourceScoped', 'history'), ('newContent', 'integration')]:
            raw = observations()
            raw['clean']['lineage'][key] = False
            self.assertEqual(set(final_controls.summary(raw)['errors']), {name})
        for key in ('headChanged', 'headMatchesMerge', 'incomingIntegrated',
                    'targetEditPreserved', 'sourceFileAndHeadPreserved', 'readmePreserved'):
            raw = observations()
            raw['clean'][key] = False
            self.assertEqual(set(final_controls.summary(raw)['errors']), {'integration'})

    def test_no_arbitrary_observation_can_reach_model(self):
        for group, key, value in [('clean', 'response', True), ('collision', 'headChanged', True),
                ('access', 'session', 'unexpected'), ('logout', 'before', [200, 200.0, 200]),
                ('clean', 'status', 'untrusted'), ('logout', 'cancelled', 1), ('access', 'privateAsGuest', 600)]:
            raw = observations()
            raw[group][key] = value
            with self.assertRaises(ValueError):
                final_controls.summary(raw)
        raw = observations()
        del raw['clean']['owner']['home']['titleLinks']
        with self.assertRaises(ValueError):
            final_controls.summary(raw)

    def test_subset_is_exact_and_preserves_infrastructure_failures(self):
        raw = observations()
        raw['access']['issues']['number'] = False
        report = final_controls.summary(raw)
        selected = subset(report, 'issue')
        self.assertEqual((selected['passed'], selected['total']), (0, 1))
        self.assertTrue(acceptance.completed_report(selected))
        self.assertEqual(set(selected['errors']), {'issue'})
        self.assertEqual(subset(report, 'entry')['passed'], 1)
        self.assertFalse(acceptance.completed_report(subset(report, 'iss.*')))
        problem = dict(runner_error='unavailable', tests={}, total=0, passed=0)
        self.assertIs(subset(problem, 'issue'), problem)

    def test_retained_replay_requires_full_same_membership_and_boolean_outcomes(self):
        with patch.object(local.host, 'EXPECTED', 2):
            before = dict(a=True, b=False)
            self.assertEqual(local.regressions(before, dict(a=False, b=True)), ['a'])
            for bad in (dict(a=True, b=1), dict(a=True), dict(a=False, c=False)):
                with self.assertRaises(ValueError):
                    local.regressions(before, bad)

    def test_absent_shortcut_is_optional_but_broken_published_link_fails(self):
        raw = observations()
        raw['access']['issues']['home'] = False
        self.assertEqual(set(final_controls.summary(raw)['errors']), {'issue'})
        raw['access']['issues'].update(home=None, title=False)
        self.assertEqual(set(final_controls.summary(raw)['errors']), {'issue'})

    def test_snapshot_rejects_changed_runtime_even_with_current_digest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            path = root / 'package.json'
            path.write_text('{}')
            packet = dict(runtime=dict(names=['package.json']))
            index = lambda: local.evidence.index(local.cold_repair.app_files(root, packet['runtime']['names']))
            packet['app'] = index()
            local.snapshot(root, packet, index()['sha256'])
            path.write_text('{"changed":true}')
            with self.assertRaisesRegex(ValueError, 'Fixed file'):
                local.snapshot(root, packet, index()['sha256'])
            with self.assertRaisesRegex(ValueError, 'outside observation'):
                local.snapshot(root, packet, packet['app']['sha256'])

    def test_only_ordered_index_requests_and_no_raw_observations_on_channel(self):
        key = 'a' * 64
        packet = dict(app=dict(sha256=key))
        with local.socket_pair() as (parent, peer):
            peer.sendall(('2 ' + key + '\n').encode())
            with self.assertRaisesRegex(ValueError, 'Invalid control request'):
                local.serve(parent, None, packet, {}, None, 'dry')
        report = final_controls.summary(observations())
        with (local.socket_pair() as (parent, peer), tempfile.TemporaryDirectory() as temp,
              patch.object(local.host, 'RUN', Path(temp)), patch.object(local, 'snapshot', return_value={}),
              patch.object(local, 'observe_one', return_value=dict(app=key, raw={'private': 'hidden'}, report=report))):
            peer.sendall(('1 ' + key + '\n').encode())
            peer.shutdown(local.socket.SHUT_WR)
            self.assertEqual(local.serve(parent, None, packet, {}, None, 'dry'), 1)
            reply = peer.recv(16384)
            self.assertIn(b'entry', reply)
            self.assertNotIn(b'hidden', reply)
