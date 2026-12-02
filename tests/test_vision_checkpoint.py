"""Completed screenshot evidence survives an unfinished transcription batch."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from PIL import Image

from arcgen import vision
from arcgen.parallel import parallel_map


class VisionCheckpointTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.cache = self.root / 'vision.json'
        self.refs = ['overview.png', 'editor.png']
        for ref in self.refs:
            Image.new('RGB', (4, 4)).save(self.root / ref)

    def test_interrupted_batch_reuses_only_completed_images(self):
        def interrupted(function, items):
            function(items[0])
            raise KeyboardInterrupt()

        with patch.object(vision.llm, 'ask_json', return_value={'elements': ['Button: Save']}), \
                patch.object(vision, 'parallel_map', side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                vision.describe(self.root, self.refs, self.cache)
        self.assertEqual(json.loads(self.cache.read_text()),
            {'overview.png': {'elements': ['Button: Save']}})
        with patch.object(vision.llm, 'ask_json', return_value={'elements': ['Textbox: Title']}) as model:
            result = vision.describe(self.root, self.refs, self.cache)
        self.assertEqual(model.call_count, 1)
        self.assertEqual(model.call_args.args[2], 'vision editor.png')
        self.assertEqual(result['overview.png'], {'elements': ['Button: Save']})
        self.assertEqual(set(result), set(self.refs))

    def test_checkpoint_is_visible_before_slow_peer_finishes(self):
        release, checkpointed = Event(), Event()
        original_replace = Path.replace

        def replace(path, target):
            result = original_replace(path, target)
            if target == self.cache:
                checkpointed.set()
            return result

        def describe(system, content, label, **kwargs):
            if label == 'vision editor.png':
                if not release.wait(5):
                    raise TimeoutError('test peer was not released')
            return {'elements': [label]}

        with patch.object(vision.llm, 'ask_json', side_effect=describe), \
                patch.object(vision, 'parallel_map', side_effect=lambda f, items: parallel_map(f, items, workers=2)), \
                patch.object(Path, 'replace', replace), ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(vision.describe, self.root, self.refs, self.cache)
            try:
                self.assertTrue(checkpointed.wait(5))
                self.assertFalse(future.done())
                self.assertEqual(set(json.loads(self.cache.read_text())), {'overview.png'})
            finally:
                release.set()
            self.assertEqual(set(future.result(timeout=5)), set(self.refs))
        self.assertEqual(set(json.loads(self.cache.read_text())), set(self.refs))

    def test_failed_changed_image_cannot_reuse_old_evidence(self):
        with patch.object(vision.llm, 'ask_json', return_value={'elements': ['Old']}):
            vision.describe(self.root, self.refs, self.cache)
        Image.new('RGB', (4, 4), 'red').save(self.root / self.refs[0])
        with patch.object(vision.llm, 'ask_json', side_effect=RuntimeError('offline')) as model:
            result = vision.describe(self.root, self.refs, self.cache)
        self.assertEqual(model.call_count, 1)
        self.assertEqual(set(result), {'editor.png'})
        self.assertEqual(set(json.loads(self.cache.with_suffix('.fingerprints.json').read_text())['fingerprints']),
            {'editor.png'})
        with patch.object(vision.llm, 'ask_json', return_value={'elements': ['New']}) as model:
            result = vision.describe(self.root, self.refs, self.cache)
        self.assertEqual(model.call_count, 1)
        self.assertEqual(result['overview.png']['elements'], ['New'])

    def test_interrupted_replacement_preserves_previous_checkpoint(self):
        original_replace = Path.replace
        calls = 0

        def replace(path, target):
            nonlocal calls
            if target == self.cache.with_suffix('.fingerprints.json'):
                calls += 1
                if calls == 2:
                    raise KeyboardInterrupt()
            return original_replace(path, target)

        with patch.object(vision.llm, 'ask_json', return_value={'elements': ['Saved']}), \
                patch.object(vision, 'parallel_map', side_effect=lambda f, items: [f(x) for x in items]), \
                patch.object(Path, 'replace', replace):
            with self.assertRaises(KeyboardInterrupt):
                vision.describe(self.root, self.refs, self.cache)
        with patch.object(vision.llm, 'ask_json', return_value={'elements': ['Remaining']}) as model:
            result = vision.describe(self.root, self.refs, self.cache)
        self.assertEqual(model.call_count, 1)
        self.assertEqual(model.call_args.args[2], 'vision editor.png')
        self.assertEqual(result['overview.png']['elements'], ['Saved'])
        self.assertEqual(list(self.root.glob('*.tmp')), [])

    def test_atomic_record_recovers_even_when_public_projection_is_missing(self):
        original_replace = Path.replace

        def replace(path, target):
            if target == self.cache:
                raise KeyboardInterrupt()
            return original_replace(path, target)

        with patch.object(vision.llm, 'ask_json', return_value={'elements': ['Saved']}), \
                patch.object(Path, 'replace', replace):
            with self.assertRaises(KeyboardInterrupt):
                vision.describe(self.root, self.refs[:1], self.cache)
        self.assertFalse(self.cache.exists())
        with patch.object(vision.llm, 'ask_json') as model:
            result = vision.describe(self.root, self.refs[:1], self.cache)
        model.assert_not_called()
        self.assertEqual(json.loads(self.cache.read_text()), result)

    def test_original_cache_format_still_reuses_evidence(self):
        with patch.object(vision.llm, 'ask_json', return_value={'elements': ['Saved']}):
            vision.describe(self.root, self.refs, self.cache)
        manifest = self.cache.with_suffix('.fingerprints.json')
        manifest.write_text(json.dumps(json.loads(manifest.read_text())['fingerprints']))
        with patch.object(vision.llm, 'ask_json') as model:
            result = vision.describe(self.root, self.refs, self.cache)
        model.assert_not_called()
        self.assertEqual(set(result), set(self.refs))


if __name__ == '__main__':
    unittest.main()
