"""Exercise the new preflight protocol without an original run, browser or model."""

from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import arrival_prepare as prepare
from final_input import evidence, host
from tests.test_github_observations import observations


class Preparation(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / 'outputs').mkdir()
        self.run_dir = self.root / 'outputs' / ('arrival-repair-github-' + prepare.COMPILER[:12])
        self.path = self.run_dir / 'preflight.json'
        self.packet = dict(app=dict(sha256='app', files={'main': 'bytes'}))
        self.prior = dict(retained_own={'one': True, 'two': False}, rows={'other': 'grader-only'})
        self.pins = dict(controller={'module': 'old'}, adapter='adapter', harness='harness')
        raw = observations()
        raw['selection']['saved'] = False
        report = prepare.summary(raw)
        self.probe = dict(raw=raw, report=report, app='app', sequence=1)
        self.dry = dict(dry=True, probes=1, entries=0, initial=report, usage=prepare.EMPTY_USAGE,
                        app=self.packet['app'])
        self.own = dict(app='app', tests=self.prior['retained_own'].copy())
        self.enterContext(patch.multiple(host, ROOT=self.root, EXPECTED=2))
        self.enterContext(patch.object(prepare, 'OBSERVED', evidence.digest(evidence.encoded(raw))))
        self.enterContext(patch.object(prepare, 'selected', return_value=({}, self.packet, self.prior)))
        self.bind = self.enterContext(patch.object(prepare, 'bind', return_value=self.pins))
        self.enterContext(patch.object(prepare, 'workspace', self.workspace))
        self.launch = self.enterContext(patch.object(prepare.protocol, 'disposable', side_effect=self.disposable))
        self.lines = 1

    @contextmanager
    def workspace(self, root):
        with TemporaryDirectory(dir=root) as stage, patch.object(host, 'RUN', Path(stage)):
            yield

    def disposable(self, mode, *args):
        if mode == 'dry':
            (host.RUN / 'dry-probes.jsonl').write_text((json.dumps(self.probe) + '\n') * self.lines)
            return self.dry
        self.assertEqual(mode, 'own')
        return self.own

    def test_publish_once_and_verify_without_a_second_launch(self):
        record = prepare.run('prepare', self.root)
        self.assertEqual(record, prepare.run('verify', self.root))
        self.assertEqual(record, prepare.run('prepare', self.root))
        self.assertEqual([c.args[0] for c in self.launch.call_args_list], ['dry', 'own'])
        self.assertEqual(sorted(p.name for p in self.run_dir.iterdir()), ['preflight.json', 'run.lock'])
        self.assertNotIn('grader-only', self.path.read_text())
        for mode in ('repair', 'finish'):
            with self.assertRaises(ValueError):
                prepare.run(mode, self.root)
        (self.run_dir / 'repair.started').touch()
        with self.assertRaises(ValueError):
            prepare.run('prepare', self.root)
        self.assertEqual(record, json.loads(self.path.read_bytes()))

    def test_same_score_different_membership_and_late_drift_abort_before_publication(self):
        for changed in [{'one': False, 'two': True}, {'one': True, 'third': False}, {'one': 1, 'two': False}]:
            self.own['tests'] = changed
            with self.assertRaises(ValueError):
                prepare.run('prepare', self.root)
            self.assertFalse(self.path.exists())
        self.own['tests'] = self.prior['retained_own'].copy()
        self.bind.side_effect = [self.pins, dict(self.pins, adapter='different')]
        with self.assertRaises(ValueError):
            prepare.run('prepare', self.root)
        self.assertFalse(self.path.exists())

    def test_changed_diagnostic_with_same_count_and_duplicate_observation_stop_before_replay(self):
        self.lines = 2
        with self.assertRaises(ValueError):
            prepare.run('prepare', self.root)
        self.lines = 1
        self.probe['raw']['selection'].update(saved=True, clean=False)
        self.dry['initial'] = self.probe['report'] = prepare.summary(self.probe['raw'])
        with self.assertRaises(ValueError):
            prepare.run('prepare', self.root)
        self.assertFalse(self.path.exists())
        self.assertEqual([c.args[0] for c in self.launch.call_args_list], ['dry', 'dry'])

    def test_verify_rejects_edited_evidence_without_repeating_the_run(self):
        good = prepare.run('prepare', self.root)
        for group, field, value in [
            ('dry', 'entries', False), ('dry', 'probes', 2), ('dry', 'dry', 1),
            ('dry', 'usage', dict(prepare.EMPTY_USAGE, prompt_tokens=1)),
            ('dry', 'initial', dict(self.dry['initial'], passed=11)),
            ('dry', 'app', dict(sha256='app', files={})), ('own', 'app', 'other'),
            ('probe', 'sequence', True), ('probe', 'app', 'different'),
            ('probe', 'report', dict(self.probe['report'], errors={})),
            ('pins', 'controller', {}), ('pins', 'harness', 'other')]:
            with self.subTest(group=group, field=field):
                record = deepcopy(good)
                record[group][field] = value
                self.path.write_bytes(evidence.encoded(record))
                with self.assertRaises(ValueError):
                    prepare.run('verify', self.root)
        self.assertEqual(self.launch.call_count, 2)
