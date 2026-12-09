"""The app session's shell: refusals, a clean environment, and no process outliving its command."""

import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import hook_rules, shell
from arcgen.hooks import Context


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

    def test_build_recognition_rejects_unproven_shell_shapes(self):
        for command in ('npm run build -w frontend', 'cd frontend && npm run build',
                'npm run build; echo done', 'npm run build || true', 'npm run build\necho done',
                'npm run build | head -20 &', 'npm run build | tail -20 file.txt',
                'npm run build > result.txt', 'npm run build | tee result.txt',
                'npm run build | grep ready file.txt', 'npm run build | grep -E "$PATTERN"',
                'npm run build | grep -E "$(echo ready)"', 'npm run build | grep "`echo ready`"',
                'npm run build | grep ready <(echo extra)', 'npm run build | head # ignored',
                'npm run build | sed -n "1,10p"', 'npm run build | grep --include=*.txt ready',
                'npm run build | grep -f/patterns', "npm run build | grep '-f/patterns'",
                'npm run build | grep "--file=/patterns"', "npm run build | grep '--help'"):
            with self.subTest(command=command):
                self.assertFalse(shell.is_root_build(command))

    @unittest.skipUnless(shutil.which('node') and shutil.which('npm'), 'requires Node and npm')
    def test_real_npm_pipeline_only_marks_a_successful_producer_built(self):
        (self.out / 'package.json').write_text('{"private":true,"scripts":{"build":"node build.cjs"}}')
        (self.out / 'build.cjs').write_text("const fs=require('node:fs'); console.log('Compiler ready'); "
            "process.exit(Number(fs.readFileSync('build-exit','utf8')));")
        pipeline = 'npm run build 2>&1 | grep -E "Compiler|ready" | head -20'
        for producer_exit, command, expected_exit, built in [
                (0, pipeline, 0, True), (7, pipeline, 7, False),
                (7, pipeline + '; echo done', 0, False),
                (0, 'npm run build | grep -F absent', 1, False)]:
            with self.subTest(producer_exit=producer_exit, command=command):
                (self.out / 'build-exit').write_text(str(producer_exit))
                context = Context(SimpleNamespace(revision=9), 'build')
                context.memory.update(built_at=2, browsed_at=2)
                result = shell.run(self.out, command)
                self.assertEqual(result.partition('\n')[0], f'exit {expected_exit}', result)
                hook_rules.track_build(context, 'shell', {'command':command}, result)
                self.assertEqual(context.memory.get('built_at'), 9 if built else 2)
                self.assertNotIn('browsed_at', context.memory)
                self.assertNotIn('built', context.memory)

    def test_long_output_keeps_its_head_and_tail(self):
        result = shell.run(self.out, 'seq 1 5000')
        self.assertIn('\n1\n', result)
        self.assertIn('\n5000\n', result + '\n')
        self.assertIn('characters omitted', result)
        self.assertLess(len(result), shell.OUTPUT_CHARS + 200)


if __name__ == '__main__':
    unittest.main()
