"""Real exact-role controls for proactive header/page ambiguity checks."""

import json
import os
from pathlib import Path
import subprocess
import unittest


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached Chromium')
class NameHazardsTest(unittest.TestCase):
    def test_exact_names_visibility_and_declared_scopes(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        if not harness:
            self.skipTest('provide ARC_TEST_HARNESS')
        script = Path(__file__).with_name('name_hazards.cjs')
        run = subprocess.run(['node', str(script)], capture_output=True, text=True, timeout=60,
            env={**os.environ, 'PLAYWRIGHT_BROWSERS_PATH': str(Path(harness) / 'browsers')})
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(len(json.loads(run.stdout)), 19)


if __name__ == '__main__':
    unittest.main()
