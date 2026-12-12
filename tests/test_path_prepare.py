"""Exercise preflight identity and retention without deploying an application."""

from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import path_prepare as prepare
from final_input import evidence
from tests.test_path_controls import original
from tests.test_scoped_regression import arrival, followup, journeys, original as oldest


class PathPreparation(unittest.TestCase):
    def setUp(self):
        self.packet = dict(app=dict(sha256=prepare.APP, files={}))
        self.pins = dict(history=dict.fromkeys(['final', 'followup', 'observations', 'scopes'], 'pin'))
        raw = original()
        report = prepare.summary(raw)
        probe = dict(raw=raw, report=report, sequence=1, app=prepare.APP)
        dry = dict(dry=True, entries=0, probes=1, usage=prepare.prior.EMPTY_USAGE,
                   app=self.packet['app'], initial=deepcopy(report), seconds=1.5)
        with patch.object(prepare.scoped_regression, 'observe', side_effect=[oldest(), followup(), arrival(), journeys()]):
            history = prepare.scoped_regression.measure({}, {}, None, self.pins['history'])
        history.update(app=prepare.APP, journeys=dict(first_blocked=dict(first='lastLine', second='lastLine'),
                                                       overview=raw['preview'], sign_out=raw['signout']))
        history['checks'] = {k: k not in ('final.comparison', 'final.session') for k in history['checks']}
        self.record = dict(dry=dry, probe=probe, pins=deepcopy(self.pins), history=history)

    def test_no_model_or_hidden_history_in_dry_result(self):
        self.assertIs(prepare.validate(self.record, self.pins, self.packet), self.record)
        for key, value in [('dry', 1), ('entries', False), ('entries', 1), ('probes', True),
                           ('seconds', float('nan')), ('seconds', -1), ('usage', {}), ('other', 'unknown')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                row = deepcopy(self.record)
                row['dry'][key] = value
                prepare.validate(row, self.pins, self.packet)

    def test_no_substitute_results(self):
        for path, value in [
            ('probe/raw/second', None), ('probe/sequence', True), ('probe/app', 'other'),
            ('probe/report/total', 10), ('dry/initial/passed', 11), ('pins/history/scopes', 'other'),
            ('history/app', 'other'), ('history/journeys/first_blocked/first', None),
            ('history/checks/final.session', True), ('history/checks/final.entry', 1),
            ('history/checks/unknown', False),
        ]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                row = deepcopy(self.record)
                target = row
                *keys, last = path.split('/')
                for key in keys:
                    target = target[key]
                target[last] = value
                prepare.validate(row, self.pins, self.packet)

    def test_layout_and_timing_snapshots_are_retained_without_becoming_gates(self):
        before = prepare.digest(self.record)
        self.record['history']['journeys'].update(overview=None, sign_out=None)
        self.record['probe']['raw'].update(preview=None, signout=None)
        self.assertNotEqual(before, prepare.digest(self.record))
        prepare.validate(self.record, self.pins, self.packet)
        self.record['history']['journeys']['sign_out'] = dict(pending=1, after=False, inData=False)
        with self.assertRaises(ValueError):
            prepare.validate(self.record, self.pins, self.packet)

    def test_helper_drift_during_probe_invalidates_observation(self):
        with patch.object(prepare.prior, 'workspace', return_value=nullcontext()), \
                patch.object(prepare.protocol, 'observe_one', return_value={}) as observer, \
                patch.object(prepare.host, 'data_hash', side_effect=[prepare.SCOPES, 'new']), \
                prepare.workspace(None), self.assertRaisesRegex(ValueError, 'Changed shared'):
            prepare.protocol.observe_one()
        observer.assert_called_once()

    def test_single_publication_and_verify_never_deploys(self):
        with TemporaryDirectory() as tmp, patch.object(prepare, 'ROOT', Path(tmp).resolve()), \
                patch.object(prepare.arrival_repair, 'comparison', return_value=nullcontext((None, {}, {}))), \
                patch.object(prepare, 'workspace', return_value=nullcontext()), \
                patch.object(prepare, 'selected', return_value=({}, self.packet, {})), \
                patch.object(prepare, 'bind', return_value=self.pins), \
                patch.object(prepare, 'measure', return_value=self.record) as measure:
            path = prepare.ROOT / 'preflight.json'
            with self.assertRaises(FileNotFoundError):
                prepare.run('verify', None)
            for mode in ('prepare', 'verify', 'prepare'):
                self.assertEqual(prepare.run(mode, None), self.record)
                self.assertEqual(path.read_bytes(), evidence.encoded(self.record))
            path.write_bytes(b'{}')
            with self.assertRaises(ValueError):
                prepare.run('prepare', None)
            self.assertEqual(path.read_bytes(), b'{}')
            measure.assert_called_once()

    def test_changed_source_before_exit_prevents_publication(self):
        with TemporaryDirectory() as tmp, patch.object(prepare, 'ROOT', Path(tmp).resolve()), \
                patch.object(prepare.arrival_repair, 'comparison', return_value=nullcontext((None, {}, {}))), \
                patch.object(prepare, 'workspace', return_value=nullcontext()), \
                patch.object(prepare, 'selected', side_effect=[({}, self.packet, {}), ({}, self.packet, {'new': 1})]), \
                patch.object(prepare, 'bind', return_value=self.pins), \
                patch.object(prepare, 'measure', return_value=self.record):
            with self.assertRaises(ValueError):
                prepare.run('prepare', None)
            self.assertFalse((prepare.ROOT / 'preflight.json').exists())
