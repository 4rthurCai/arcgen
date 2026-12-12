"""Offline checks for the Sheet observation boundary. Uses no historical files."""

import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import sheet_observations as controls
from final_input import evidence


def archive(files):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w:gz') as tar:
        for name, (content, mode) in files.items():
            entry = tarfile.TarInfo(name)
            entry.size, entry.mode = len(content), mode
            tar.addfile(entry, io.BytesIO(content))
    return output.getvalue()


class SheetObservations(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.enterContext(patch.object(controls.host, 'ROOT', self.root))
        self.case = dict(schema=1, origin='sheet-calibration', directory='source', independent='run')
        source_hash = self.write('source/kit/requirements/requirements.yaml', b'name: Example')
        self.files = {'package.json': (b'{}', 420), 'frontend/src/app.ts': (b'export {}', 420)}
        calibration = dict(source_files={'requirements.yaml':source_hash},
                           app=evidence.index(self.files), runtime=dict(names=['package.json']),
                           suite={'history.spec.ts':'local gesture'})
        self.origin = dict(directory='source', packet_sha256=self.write('source/packet.json', calibration),
                           original_source_index_sha256=calibration['app']['sha256'])
        self.baseline = dict(inputs={'requirements/requirements.yaml':source_hash, 'grader/runner':'private'})
        self.enterContext(patch.object(controls, 'load_run', return_value=self.baseline))
        self.seal()

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = content if isinstance(content, bytes) else evidence.encoded(content)
        path.write_bytes(payload)
        return evidence.digest(payload)

    def seal(self):
        self.origin['final_source_index_sha256'] = evidence.index(self.files)['sha256']
        frozen = dict(calibration_origin=self.origin)
        digest = self.write('source/independent-input/app.tar.gz', archive(self.files))
        result = dict(task='sheet', upstream=controls.host.BENCH, evidence='detail.json', app_sha256=digest)
        self.baseline.update(result=result, frozen=frozen)
        self.case['result_sha256'] = self.write('run/result.json', result)
        self.case['detail_sha256'] = self.write('run/detail.json', {'score':'independent'})
        verified = dict(archive_sha256=digest, score_directory='run',
                        frozen_sha256=self.write('source/independent-input/frozen.json', frozen),
                        grader_manifest_sha256=self.write('run/kit/manifest.json', {}))
        self.case['verification_sha256'] = self.write('source/independent-input/verified.json', verified)

    def test_historical_application_uses_only_runtime_and_original_gestures(self):
        self.files['frontend/src/app.ts'] = b'export const value = 1', 420
        self.seal()
        files, packet = controls.retained(self.case)
        self.assertEqual(files, self.files)
        self.assertEqual(packet['app'], evidence.index(files))
        self.assertEqual(packet['own_tests'], {'history.spec.ts':'local gesture'})
        self.assertNotIn('independent', json.dumps(packet))
        self.assertNotIn('grader', json.dumps(packet))

    def test_unbound_archive_and_damaged_public_source(self):
        self.write('source/independent-input/app.tar.gz', b'changed')
        with self.assertRaisesRegex(ValueError, 'app.tar.gz'):
            controls.retained(self.case)
        self.seal()
        self.write('source/kit/requirements/requirements.yaml', b'changed')
        with self.assertRaisesRegex(ValueError, 'requirements.yaml'):
            controls.retained(self.case)

    def test_fixed_file_mode_change_even_with_new_score_record(self):
        self.files['package.json'] = b'{}', 493
        self.seal()
        with self.assertRaisesRegex(ValueError, 'runtime'):
            controls.retained(self.case)

    def test_unrelated_independent_coverage(self):
        self.baseline['inputs']['requirements/extra'] = 'extra'
        with self.assertRaisesRegex(ValueError, 'Public source'):
            controls.retained(self.case)
        self.write('run/detail.json', {'score':'different'})
        with self.assertRaisesRegex(ValueError, 'detail.json'):
            controls.retained(self.case)
