"""Prove the one-shot boundary without entering a model client."""
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import sheet_session as session
from sheet_session import evidence, host, protocol
from tests.test_sheet_controls import observations


class Session(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.run = self.root / 'one'
        self.enterContext(patch.object(session, 'RUN', self.run))
        self.enterContext(patch.object(session, 'workspace', self.workspace))
        self.source = {'frontend/src/App.tsx':(b'initial', 420)}
        self.final = {'frontend/src/App.tsx':(b'improved', 420)}
        self.packet = dict(app=evidence.index(self.source), runtime={'names':[]}, provenance={'source':'checked'})
        self.kit = evidence.encoded({'agent':session.COMPILER})
        self.pins = dict(limits=dict(session.LIMITS), kit=evidence.digest(self.kit))
        raw = observations()
        raw['rows']['undo_key']['live']['target'] = False
        self.probe = dict(raw=raw, report=session.summary(raw), app=self.packet['app']['sha256'])
        self.record = dict(pins=self.pins, probe=dict(self.probe, sequence=1), dry={'initial':self.probe['report']})
        self.enterContext(patch.object(session.replay, 'PREFLIGHT', session.digest(self.record)))
        self.before = self.enterContext(patch.object(session.replay, 'before',
            return_value=(self.source, self.packet, self.record)))
        self.observe = self.enterContext(patch.object(protocol, 'observe_one', return_value=self.probe))
        self.launch = self.enterContext(patch.object(protocol, 'launch', side_effect=self.fake_worker))
        self.enterContext(patch.object(protocol, 'snapshot', return_value=self.final))
        self.entries = 1

    @contextmanager
    def workspace(self, run):
        with TemporaryDirectory(dir=run) as tmp, patch.multiple(host, KIT=Path(tmp), APP=Path(tmp)/'app',
                TASK='sheet', AGENT=session.COMPILER), patch.multiple(protocol, STAGE=session.STAGE,
                LIMITS=dict(session.LIMITS)):
            (host.KIT / 'manifest.json').write_bytes(self.kit)
            yield

    def fake_worker(self, mode, app, files, packet, pins, harness, expected):
        self.assertEqual(mode, 'repair')
        (self.run / 'repair.started').touch()
        first = protocol.observe_one()
        (self.run / 'repair-probes.jsonl').write_bytes(json.dumps(dict(first, sequence=1)).encode() + b'\n')
        return dict(dry=False, probes=1, entries=self.entries, app=evidence.index(self.final),
                    seconds=1.2, repair={'reason':'done'}, usage=self.usage(), initial=expected)

    def usage(self):
        return dict(prompt_tokens=100, cached_prompt_tokens=50, cache_unreported_prompt_tokens=30,
                    completion_tokens=10)

    def test_estimate_uses_only_reported_cache_and_retains_excess(self):
        sample = dict(seconds=100, usage=self.usage())
        self.assertAlmostEqual(session.accounting(sample)['estimated_cny'], .000182)
        sample['usage']['completion_tokens'] = 130000
        self.assertTrue(session.accounting(sample)['above_estimate'])
        for key, bad in [('cached_prompt_tokens', 85), ('completion_tokens', True), ('prompt_tokens', -1)]:
            with self.assertRaises(ValueError):
                session.accounting(dict(sample, usage=dict(self.usage(), **{key:bad})))
        with self.assertRaises(ValueError):
            session.accounting(dict(sample, seconds=float('nan')))

    def test_fresh_immutable_archive_no_restart(self):
        session.repair(None)
        files, _, _ = session.frozen_result(self.packet, self.record)
        self.assertEqual(files, self.final)
        with self.assertRaisesRegex(ValueError, 'No second'):
            session.repair(None)
        self.launch.assert_called_once()
        for name in ('app.tar.gz', 'repair.started', 'kit/manifest.json', 'preflight.json',
                     'report.json', 'frozen.json', 'repair-probes.jsonl'):
            with self.subTest(name=name):
                path = self.run / name
                old = path.read_bytes()
                path.write_bytes(old + b' ')
                with self.assertRaisesRegex(ValueError, 'Changed session'):
                    session.frozen_result(self.packet, self.record)
                path.write_bytes(old)

    def test_existing_attempt_or_nonempty_directory_stops_before_launch(self):
        self.run.mkdir()
        for name in ('repair.started', 'interrupted', 'app.tar.gz', 'arbitrary'):
            path = self.run / name
            path.touch()
            with self.assertRaisesRegex(ValueError, 'No second'):
                session.repair(None)
            path.unlink()
        self.launch.assert_not_called()
        self.before.assert_not_called()

    def test_same_total_different_first_observation_stops_and_preserves_copy(self):
        changed = deepcopy(self.probe)
        changed['raw']['rows']['undo_key']['live']['target'] = True
        changed['raw']['rows']['redo_key']['live']['target'] = False
        changed['report'] = session.summary(changed['raw'])
        self.assertEqual(changed['report']['passed'], self.probe['report']['passed'])
        self.observe.return_value = changed
        with self.assertRaisesRegex(ValueError, 'Initial observations'):
            session.repair(None)
        self.assertTrue((self.run / 'interrupted').is_dir())
        self.assertFalse((self.run / 'receipt.json').exists())
        with self.assertRaisesRegex(ValueError, 'No second'):
            session.repair(None)

    def test_inconsistent_limit_and_overrun_have_no_receipt(self):
        self.pins['limits']['entries'] += 1
        with self.assertRaisesRegex(ValueError, 'Changed preflight'):
            session.repair(None)
        self.launch.assert_not_called()
        self.pins['limits']['entries'] -= 1
        self.entries = session.LIMITS['entries'] + 1
        with self.assertRaisesRegex(ValueError, 'Invalid session'):
            session.repair(None)
        self.assertFalse((self.run / 'receipt.json').exists())
