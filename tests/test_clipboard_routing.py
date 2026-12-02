"""Real OS paste must expose duplicate keyboard/native handling before a paid run."""

import json
import os
from pathlib import Path
import subprocess
import unittest


SCRIPT = Path(__file__).with_name('clipboard_routing.cjs').resolve()


class ClipboardRoutingTest(unittest.TestCase):
    def check_output(self, command):
        result = subprocess.run(command, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
        self.assertEqual(len(rows), 17)
        self.assertEqual({row['mode'] for row in rows if 'mode' in row}, {'single', 'dual'})

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached Chromium')
    def test_local_real_clipboard_and_single_undo(self):
        package = os.getenv('ARC_CLIPBOARD_PACKAGE_ROOT') or os.getenv('ARC_TEST_HARNESS')
        if not package:
            self.skipTest('provide cached ARC_TEST_HARNESS or ARC_CLIPBOARD_PACKAGE_ROOT')
        self.check_output(['node', str(SCRIPT), str(Path(package).resolve())])

    @unittest.skipUnless(os.getenv('ARC_LINUX_TESTS') == '1', 'uses cached Linux Chromium image')
    def test_linux_real_clipboard_and_single_undo(self):
        modules = os.getenv('ARC_TEST_LINUX_MODULES')
        if not modules:
            self.skipTest('provide Linux-compatible Playwright 1.57 node_modules')
        self.check_output(['docker', 'run', '--rm', '--pull=never', '--network=none', '--cap-drop=ALL',
            '--security-opt=no-new-privileges', '--shm-size=512m', '--memory=2g',
            '-v', str(Path(modules).resolve())+':/deps/node_modules:ro',
            '-v', str(SCRIPT)+':/probe.cjs:ro',
            'mcr.microsoft.com/playwright:v1.57.0-noble', 'node', '/probe.cjs', '/deps'])
