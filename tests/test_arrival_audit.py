"""Local repair evidence and restart checks using synthetic inputs only."""

from contextlib import nullcontext
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import arrival_audit as audit
import arrival_repair as session
from final_input import evidence, host
from tests.test_github_observations import observations


class ArrivalAudit(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = root
        self.enterContext(patch.object(session, 'RUN', root))
        self.enterContext(patch.object(host, 'EXPECTED', 2))
        self.before = dict(one=True, two=False)
        raw = observations()
        raw['selection']['saved'] = False
        self.probe = dict(sequence=1, app='old', raw=raw, report=audit.summary(raw))
        self.record = dict(pins=dict(kit='kit', limits=dict(entries=3)),
                           own=dict(tests=self.before), dry=dict(initial=self.probe['report']), probe=self.probe)
        self.fresh = dict(app='new', raw=observations(), report=audit.summary(observations()))
        self.own = dict(app='new', tests=dict(one=False, two=True))
        self.packet = dict(runtime={}, provenance='origin')

    def test_attempt_marker_and_early_drift_prevent_repair(self):
        (self.root / 'repair.started').touch()
        with patch.object(session, 'before') as before, self.assertRaisesRegex(ValueError, 'No second repair'):
            with session.comparison(None, start=True):
                self.fail('reentered the model lane')
        before.assert_not_called()
        with patch.object(session, 'INPUT', self.root), patch.object(session.prepare, 'selected') as selected:
            (self.root / 'preflight.json').write_bytes(b'{}')
            with self.assertRaisesRegex(ValueError, 'Unrecognized preflight'):
                session.before(None)
            selected.assert_not_called()

    def test_first_observation_must_match_even_when_the_count_matches(self):
        initial = {k: v for k, v in self.probe.items() if k != 'sequence'}
        observe = session.protocol
        with patch.object(observe, 'observe_one', side_effect=[initial, self.fresh]):
            with session.initial_guard(self.probe):
                self.assertEqual(observe.observe_one(), initial)
                self.assertEqual(observe.observe_one(), self.fresh)
        with patch.object(observe, 'observe_one', return_value=dict(initial, app='different')):
            with session.initial_guard(self.probe), self.assertRaises(ValueError):
                observe.observe_one()

    def test_frozen_observations_must_be_complete_and_in_order(self):
        root = self.root
        report = dict(dry=False, entries=2, usage={}, seconds=1, repair=dict(reason='stopped'),
                      probes=2, initial=self.probe['report'], app=dict(sha256='new'))
        archive = b'archive'
        (root / 'app.tar.gz').write_bytes(archive)
        host.save(root / 'report.json', report)
        proof = dict(files={'app.tar.gz': evidence.digest(archive), 'kit/manifest.json': 'kit',
                            'preflight.json': session.PREFLIGHT, 'report.json': host.data_hash(root / 'report.json')})
        host.save(root / 'frozen.json', dict(agent=audit.COMPILER, task='github', upstream=host.BENCH,
                  evaluation_stage=audit.STAGE, experiment=host.EXPERIMENT.metadata(), pins=self.record['pins'],
                  repair_origin='origin', app_sha256=evidence.digest(archive), preflight_sha256=session.PREFLIGHT,
                  report_sha256=proof['files']['report.json'], usage={}, repair_stop_reason='stopped',
                  repair_seconds=1))
        host.save(root / 'receipt.json', proof)
        self.enterContext(patch.object(session, 'receipt', return_value=proof))
        self.enterContext(patch.object(audit.protocol, 'archive_index', return_value=report['app']))
        self.enterContext(patch.object(audit, 'archive_files', return_value={}))

        def check(second):
            (root / 'repair-probes.jsonl').write_text(json.dumps(self.probe) + '\n' + json.dumps(second) + '\n')
            return audit.frozen_result(self.packet, self.record)

        latest = dict(self.fresh, sequence=2)
        self.assertEqual(check(latest), ({}, report, proof))
        missing = dict(sequence=2, app='new', report=dict(runner_error='incomplete', total=0, passed=0))
        self.assertEqual(check(missing), ({}, report, proof))
        for row in [dict(latest, sequence=3), dict(latest, report=self.probe['report']),
                    dict(missing, report=self.fresh['report'])]:
            with self.assertRaises(ValueError):
                check(row)
        (root / 'app.tar.gz').write_bytes(b'swapped')
        with self.assertRaises(ValueError):
            check(latest)

    def mock_replay(self):
        self.enterContext(patch.object(session, 'comparison', return_value=nullcontext(({}, self.packet, self.record))))
        self.enterContext(patch.object(session, 'before'))
        self.enterContext(patch.object(session, 'receipt', return_value={}))
        self.enterContext(patch.object(audit, 'frozen_result', return_value=({}, dict(app=dict(sha256='new')), {})))
        self.replay = self.enterContext(patch.object(audit.protocol, 'disposable', return_value=self.own))
        self.observe = self.enterContext(patch.object(audit.protocol, 'observe_one', return_value=self.fresh))
        self.enterContext(patch('builtins.print'))

    def test_restart_reuses_own_and_published_result_never_resamples(self):
        self.mock_replay()
        self.observe.side_effect = [RuntimeError('interruption'), self.fresh]
        with self.assertRaises(RuntimeError):
            audit.audit(None)
        self.assertFalse((self.root / 'audit.json').exists())
        with self.assertRaises(FileNotFoundError):
            audit.audit(None, verify=True)
        audit.audit(None)
        audit.audit(None, verify=True)
        result = evidence.document(self.root, 'audit.json')
        self.assertEqual(result['regressions'], ['one'])
        self.assertEqual(result['diagnostics'], dict(gains=['selection'], losses=[]))
        (self.root / 'diagnostics.json').unlink()
        with self.assertRaises(FileNotFoundError):
            audit.audit(None)
        self.replay.assert_called_once()
        self.assertEqual(self.observe.call_count, 2)

    def test_wrong_replay_app_stops_before_controls(self):
        self.mock_replay()
        self.own['app'] = 'other'
        with self.assertRaises(ValueError):
            audit.audit(None)
        self.observe.assert_not_called()
        self.assertFalse((self.root / 'audit.json').exists())
