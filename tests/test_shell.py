"""The app session's shell: refusals, a clean environment, and no process outliving its command."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from arcgen import shell


class ShellTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)

    def test_hidden_records_and_package_changes_are_refused(self):
        for command in ('cat .arcgen/e2e/a.spec.ts', 'ls -a .arc*', 'npm install left-pad', 'npm i -D vitest',
                'yarn add react-query', 'npm pkg set scripts.x=y', 'npm uninstall react', 'cat /proc/$PPID/environ'):
            with self.subTest(command=command):
                self.assertTrue(shell.refused(command))
                self.assertRaises(ValueError, shell.run, self.out, command)
        for command in ('npm run dev', 'npx vite', 'cd frontend && npx vite dev', 'npx tsc -w -p backend',
                'npx tsc --watch', 'vite preview'):
            self.assertIn('never exit', shell.refused(command), command)
        for command in ('npm install', 'npm run build', 'npm install --no-audit', 'curl -s localhost:4100/api/items',
                'npx vite build', 'cat frontend/vite.config.ts', 'npx tsc --noEmit -p backend/tsconfig.json',
                'PORT=4100 node backend/dist/server.js & sleep 2; curl -s localhost:4100/api/health'):
            self.assertEqual(shell.refused(command), '', command)

    def test_credentials_and_our_settings_never_reach_commands(self):
        secrets = {'OPENAI_API_KEY': 'x', 'OPENAI_BASE_URL': 'x', 'ARC_MODEL': 'x', 'GITHUB_TOKEN': 'x', 'all_proxy': 'x'}
        with patch.dict(os.environ, secrets):
            result = shell.run(self.out, 'env | cut -d= -f1 | sort')
        for name in secrets:
            self.assertNotIn(f'\n{name}\n', '\n' + result.split('\n', 1)[1])
        self.assertIn('\nPATH\n', result)
        self.assertEqual(shell.run(self.out, 'echo $TMPDIR').split('\n')[1], str(self.out / shell.SCRATCH / 'tmp'))

    def test_exit_code_output_and_background_processes_stop_with_the_command(self):
        result = shell.run(self.out, 'echo built; sleep 60 & echo $! > pid; exit 3')
        self.assertTrue(result.startswith('exit 3\nbuilt'))
        pid = int((self.out / 'pid').read_text())
        time.sleep(.2)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_a_command_past_its_timeout_is_stopped(self):
        started = time.monotonic()
        result = shell.run(self.out, 'echo start; sleep 30', timeout=1)
        self.assertLess(time.monotonic() - started, 10)
        self.assertTrue(result.startswith('exit 124'))
        self.assertIn('timed out after 1 s', result)
        self.assertIn('start', result)

    def test_pipeline_preserves_a_failed_producer_status(self):
        pipeline = "(echo 'compiler diagnostic'; exit 7) 2>&1 | tail -1"
        self.assertEqual(shell.run(self.out, pipeline).strip(), 'exit 7\ncompiler diagnostic')
        self.assertEqual(shell.run(self.out, 'echo built | tail -1').strip(), 'exit 0\nbuilt')

    def test_long_output_keeps_its_head_and_tail(self):
        result = shell.run(self.out, 'seq 1 5000')
        self.assertIn('\n1\n', result)
        self.assertIn('\n5000\n', result + '\n')
        self.assertIn('characters omitted', result)
        self.assertLess(len(result), shell.OUTPUT_CHARS + 200)


if __name__ == '__main__':
    unittest.main()
