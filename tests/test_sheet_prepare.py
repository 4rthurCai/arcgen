"""Preflight tests need no retained data, historical compiler, credentials or browser."""
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import sheet_prepare as prepare
from final_input import evidence, host
from tests.test_sheet_controls import observations


class GesturePreflight(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.folder = self.root / 'preflight'
        self.path = self.folder / 'preflight.json'
        self.packet = dict(app=dict(sha256='a', files={}), own_tests={'prior.spec.ts': 'prior text'})
        self.pins = dict(controller=dict(observer='fixture'), packet='p', runtime='r', harness='h', adapter='t')
        raw = observations()
        raw['rows']['undo_key']['live']['target'] = False
        report = prepare.summary(raw)
        self.probe = dict(sequence=1, app='a', raw=raw, report=report)
        self.dry = dict(dry=True, entries=0, probes=1, seconds=0.5, initial=report,
                        usage=prepare.arrival_prepare.EMPTY_USAGE, app=self.packet['app'])
        self.lines = 1
        self.enterContext(patch.multiple(prepare, ROOT=self.folder, OBSERVED=prepare.digest(raw)))
        self.enterContext(patch.object(prepare, 'workspace', self.workspace))
        self.enterContext(patch.object(prepare, 'selected', return_value=({}, self.packet, {'inputs':{}})))
        self.bind = self.enterContext(patch.object(prepare, 'bind', return_value=self.pins))
        self.launch = self.enterContext(patch.object(prepare.protocol, 'disposable', side_effect=self.disposable))

    @contextmanager
    def workspace(self, root):
        with TemporaryDirectory(dir=root) as tmp, patch.object(host, 'RUN', Path(tmp)):
            yield

    def disposable(self, mode, *args):
        self.assertEqual(mode, 'dry')
        (host.RUN / 'dry-probes.jsonl').write_text((json.dumps(self.probe) + '\n') * self.lines)
        return self.dry

    def test_supplied_and_consumed_sources_are_independently_bound(self):
        (self.root / 'requirements.yaml').write_bytes(b'plain')
        (self.root / 'extra.png').write_bytes(b'illustration')
        hashes = {p.name: host.data_hash(p) for p in self.root.iterdir()}
        with patch.object(prepare.requirements, 'load') as load:
            load.return_value.image_references.return_value = []
            expected = prepare.digest(hashes)
            actual = prepare.source_index(self.root, expected)
            self.assertEqual(actual, evidence.disk_index(self.root, ['requirements.yaml'])['sha256'])
            load.return_value.image_references.return_value = ['extra.png']
            self.assertNotEqual(prepare.source_index(self.root, expected), actual)
            load.return_value.image_references.return_value = ['absent.png']
            with self.assertRaisesRegex(ValueError, 'Missing referenced'):
                prepare.source_index(self.root, expected)
            load.return_value.image_references.return_value = []
            (self.root / 'extra.png').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'Prepared requirements'):
                prepare.source_index(self.root, expected)
            load.assert_called()

    def test_single_dry_probe_no_followup_and_no_retained_bodies(self):
        for mode in ('repair', 'grade', 'own'):
            with self.assertRaises(ValueError):
                prepare.run(mode, self.root)
        with self.assertRaises(FileNotFoundError):
            prepare.run('verify', self.root)
        self.launch.assert_not_called()
        first = prepare.run('prepare', self.root)
        for mode in ('prepare', 'verify'):
            self.assertEqual(first, prepare.run(mode, self.root))
        self.launch.assert_called_once()
        self.assertNotIn('prior text', self.path.read_text())
        self.assertEqual({p.name for p in self.folder.iterdir()}, {'preflight.json', 'run.lock'})

    def test_missing_repeated_or_different_observation_cannot_be_published(self):
        for self.lines in (0, 2):
            with self.assertRaisesRegex(ValueError, 'Missing or repeated'):
                prepare.run('prepare', self.root)
            self.assertFalse(self.path.exists())
        self.lines = 1
        rows = self.probe['raw']['rows']
        rows['undo_key']['live']['target'] = True
        rows['redo_key']['live']['target'] = False
        self.dry['initial'] = self.probe['report'] = prepare.summary(self.probe['raw'])
        with self.assertRaisesRegex(ValueError, 'Unexpected observations'):
            prepare.run('prepare', self.root)
        self.assertFalse(self.path.exists())

    def test_changed_environment_or_worker_aborts(self):
        self.bind.side_effect = ValueError('unverified')
        with self.assertRaises(ValueError):
            prepare.run('prepare', self.root)
        self.launch.assert_not_called()
        for key in self.pins:
            self.bind.side_effect = [self.pins, dict(self.pins, **{key:'changed'})]
            with self.assertRaisesRegex(ValueError, 'identity'):
                prepare.run('prepare', self.root)
            self.assertFalse(self.path.exists())
        self.bind.side_effect = None
        self.launch.side_effect = RuntimeError('worker failed')
        with self.assertRaises(RuntimeError):
            prepare.run('prepare', self.root)
        self.assertFalse(self.path.exists())

    def test_untrusted_records_rejected_without_relaunch(self):
        good = prepare.run('prepare', self.root)
        for section, key, item in [
            ('pins', 'app', 'other'), ('probe', 'sequence', True), ('probe', 'app', 'other'),
            ('probe', 'report', dict(self.probe['report'], errors={})),
            ('dry', 'initial', dict(self.dry['initial'], total=1)), ('dry', 'entries', False),
            ('dry', 'probes', 2), ('dry', 'seconds', float('nan')), ('dry', 'dry', 1),
            ('dry', 'app', dict(sha256='a', files={'extra':'modified'})),
            ('dry', 'usage', dict(self.dry['usage'], completion_tokens=1)),
        ]:
            with self.subTest(section=section, key=key):
                record = deepcopy(good)
                record[section][key] = item
                self.path.write_bytes(evidence.encoded(record))
                with self.assertRaises(ValueError):
                    prepare.run('verify', self.root)
        self.launch.assert_called_once()

    def test_symlinks_and_unexpected_files_stop_before_observation(self):
        self.folder.mkdir()
        for path in [self.folder / 'run.lock', self.path, self.folder / 'extra']:
            path.symlink_to(self.root / 'absent')
            with self.assertRaises(ValueError):
                prepare.run('prepare', self.root)
            path.unlink()
        self.launch.assert_not_called()
