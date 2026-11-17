"""Dependency installs: the template's lockfile pins week-old versions, and a failed install is retried."""

import json
from pathlib import Path
import unittest
from unittest.mock import patch

from arcgen import checks, free_scaffold

LOCK = Path(free_scaffold.TEMPLATE) / 'package-lock.json'


class InstallTest(unittest.TestCase):
    def test_the_lockfile_matches_the_template_and_carries_linux_binaries(self):
        lock = json.loads(LOCK.read_text())
        packages = lock['packages']
        frontend = json.loads((Path(free_scaffold.TEMPLATE) / 'frontend/package.json').read_text())
        self.assertEqual(packages['frontend']['devDependencies']['vite'], frontend['devDependencies']['vite'])
        for name in ('@rollup/rollup-linux-x64-gnu', '@esbuild/linux-x64', '@tailwindcss/oxide-linux-x64-gnu',
                'lightningcss-linux-x64-gnu'):
            self.assertIn(f'node_modules/{name}', packages)
        hosts = {entry['resolved'].split('/')[2] for entry in packages.values() if entry.get('resolved', '').startswith('http')}
        self.assertEqual(hosts, {'registry.npmjs.org'})  # npm points these at whatever registry it is configured with
        self.assertIn('package-lock.json', free_scaffold.fixed({}))

    def test_a_failed_install_is_retried_after_a_pause(self):
        # Full 12306 ed75dfe601e0: the mirror listed rollup 4.68.5 but answered 404 for its tarball.
        outcomes = iter([(1, 'npm error 404 Not Found - GET .../rollup-4.68.5.tgz'), (0, 'added 201 packages')])
        with patch.object(checks, 'run', side_effect=lambda *a, **k: next(outcomes)) as run, \
                patch.object(checks.time, 'sleep') as sleep:
            self.assertEqual(checks.npm_install(Path('.'))[0], 0)
        self.assertEqual((run.call_count, [c.args[0] for c in sleep.call_args_list]), (2, [30]))
        with patch.object(checks, 'run', return_value=(1, 'E404')) as run, patch.object(checks.time, 'sleep'):
            self.assertEqual(checks.npm_install(Path('.'))[0], 1)
        self.assertEqual(run.call_count, 3)


if __name__ == '__main__':
    unittest.main()
