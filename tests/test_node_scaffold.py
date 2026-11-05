"""Opt-in Node integration: npm install, typecheck, build and smoke; never calls a model."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 to run Node integration')
class NodeScaffoldTest(unittest.TestCase):
    def test_dry_scaffold(self):
        with TemporaryDirectory(prefix='arc-dry-test-') as temporary:
            result = subprocess.run([sys.executable, 'scripts/dry_scaffold.py', str(Path(temporary) / 'app')],
                cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=600)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
