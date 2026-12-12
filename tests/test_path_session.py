"""Exercise the one-shot guard without running a browser or loading model settings."""

from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import path_session as session
from tests.test_path_controls import original, observations


def probe(raw):
    return dict(app='a' * 64, raw=raw, report=session.summary(raw))


class Session(unittest.TestCase):
    def test_only_optional_samples_can_change_before_first_feedback(self):
        expected = dict(probe(original()), sequence=1)
        changes = probe(original())
        changes['raw'].update(preview=None, signout=None)
        final = probe(observations())
        with patch.object(session.protocol, 'observe_one', side_effect=[changes, final]), session.guard(expected):
            self.assertIs(session.protocol.observe_one(), changes)
            self.assertIs(session.protocol.observe_one(), final)
        for key, value in [('app', 'b' * 64), ('report', final['report']), ('raw', final['raw']),
                           ('extra', 1), ('raw', dict(original(), signout={'unknown': True}))]:
            row = dict(probe(original()), **{key: value})
            with self.subTest(key=key), patch.object(session.protocol, 'observe_one', return_value=row), \
                    session.guard(expected), self.assertRaises(ValueError):
                session.protocol.observe_one()

    def test_later_probes_recomputed_and_errors_never_grant_passes(self):
        expected = dict(probe(original()), sequence=1)
        rows = [deepcopy(expected), dict(probe(observations()), sequence=2),
                dict(app='b' * 64, sequence=3, error_type='TimeoutExpired',
                     report=dict(total=0, tests={}, runner_error='incomplete'))]
        def validate(values):
            session.check_probes(values, dict(probes=3), dict(probe=expected))
        validate(rows)
        for index, key, value in [(0, 'sequence', True), (1, 'sequence', 3), (1, 'app', 'invalid'),
                                  (1, 'report', expected['report']), (2, 'report', rows[1]['report'])]:
            changed = deepcopy(rows)
            changed[index][key] = value
            with self.subTest(index=index, key=key), self.assertRaises(ValueError):
                validate(changed)
        with self.assertRaises(ValueError):
            validate(rows[:-1])

    def test_existing_session_cannot_restart_or_replace_receipt(self):
        with TemporaryDirectory() as temp, patch.object(session, 'RUN', Path(temp).resolve() / 'run'):
            with session.locked(start=True):
                (session.RUN / 'repair.started').touch()
                with self.assertRaises(BlockingIOError), session.locked():
                    self.fail('competing read')
            with self.assertRaisesRegex(ValueError, 'No second repair'), session.locked(start=True):
                self.fail('duplicate launch')
            with session.locked():
                self.assertTrue((session.RUN / 'repair.started').is_file())

    def test_changed_preflight_stops_before_binding(self):
        with TemporaryDirectory() as root, patch.object(session.prepare, 'ROOT', Path(root).resolve()), \
                patch.object(session.prepare, 'bind') as bind:
            (Path(root) / 'preflight.json').write_bytes(b'{}')
            with self.assertRaisesRegex(ValueError, 'Unrecognized'):
                session.before(None, {}, {})
            bind.assert_not_called()
