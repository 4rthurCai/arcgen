"""The run log people read on the platform: one line per tool call and test run, progress, no credentials."""

import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, log
from arcgen.agent_turns import TurnRunner, describe, outcome
from arcgen.hooks import Context, Hooks


class RunLogTest(unittest.TestCase):
    def test_credentials_are_scrubbed_from_every_line(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'plain-secret-value'}), patch('builtins.print') as printed:
            log.info('key sk-abcdefghijklmnop and plain-secret-value')
        line = printed.call_args.args[0]
        self.assertNotIn('sk-abcdefghijklmnop', line)
        self.assertNotIn('plain-secret-value', line)
        self.assertIn('sk-REDACTED', line)

    def test_calls_are_named_by_their_telling_argument_never_their_content(self):
        self.assertEqual(describe('write_file', {'path': 'a.tsx', 'content': 'x' * 900}), 'write_file a.tsx')
        self.assertEqual(describe('shell', {'command': 'npm run build\n'}), 'shell npm run build')
        self.assertEqual(describe('check', {}), 'check')
        self.assertEqual(outcome('read_file', 'line\n' * 30), '30 lines')
        self.assertEqual(outcome('write_file', 'Wrote a.tsx\nmore'), 'Wrote a.tsx')
        self.assertIn('ValueError', outcome('read_file', '{\n  "error": "ValueError: outside the app"\n}'))

    def test_tool_lines_failed_command_tails_and_progress_every_ten_steps(self):
        results = {'shell': 'exit 2\nsrc/a.ts(3,1): error TS2304: Cannot find name x', 'write_file': 'Wrote a.tsx'}
        state = SimpleNamespace(serial=0, calls={'shell': 1, 'write_file': 1}, dispatch=lambda name, args: results[name],
            free=True, revision=0, output=Path('.'), dirty=False, latest={}, passed=lambda: False, placeholders=lambda: [])
        turns = TurnRunner(state, building=True, hooks=Hooks([], Context(state, 'build')))
        message = {'role': 'assistant', 'content': '', 'tool_calls': [
            {'id': 'a', 'type': 'function', 'function': {'name': 'shell', 'arguments': '{"command": "npm run build"}'}},
            {'id': 'b', 'type': 'function', 'function': {'name': 'write_file', 'arguments': '{"path": "a.tsx", "content": "x"}'}}]}
        choice = SimpleNamespace(finish_reason='tool_calls', message=SimpleNamespace(model_dump=lambda **kw: dict(message)))
        with patch.object(log, 'info') as info:
            turns.apply(choice, [], True, 10)
            turns.progress(10, 3.0, {'prompt_tokens': 50000, 'cached_prompt_tokens': 45000, 'completion_tokens': 2100}, .2, 9.9)
            turns.progress(11, 3.1, {}, .2, 9.9)
        lines = [c.args[0] for c in info.call_args_list]
        self.assertEqual(lines[0], 'build 10: shell npm run build -> exit 2')
        self.assertIn('build 10: [fail] ...exit 2 src/a.ts(3,1): error TS2304', lines[1])
        self.assertEqual(lines[2], 'build 10: write_file a.tsx -> Wrote a.tsx')
        self.assertIn('build progress: step 10, 3.0 min, 2 tool calls (shell 1, write_file 1), 1 failed commands, '
            'in 50.0K (cached 45.0K) out 2.1K, 0.20 of 9.90 CNY', lines[3])
        self.assertEqual(len(lines), 4)  # step 11 prints no progress line

    def test_a_test_run_prints_its_score_and_failure_groups(self):
        summary = {'passed': 1, 'total': 4, 'errors': {'1': 'locator getByRole(link, Orders) timed out',
            '2': 'expected "3" got "2"'}, 'tests': {'REQ-1.1 opens': {'passed': True},
            'REQ-2.1: orders': {'passed': False, 'error': '1'}, 'REQ-2.2 more': {'passed': False, 'error': '1'},
            'REQ-3.1 count': {'passed': False, 'error': '2'}}}
        with patch.object(log, 'info') as info:
            acceptance._show(3, None, summary, 42)
            acceptance._show(4, 'REQ-2', {'passed': 0, 'tests': {}, 'build_error': 'TS2304'}, 5)
        lines = [c.args[0] for c in info.call_args_list]
        self.assertEqual(lines[:3], ['tests 3 (full): 1 of 4 passed in 42s',
            'tests 3 (full): 2 failing: REQ-2.1:, REQ-2.2 | locator getByRole(link, Orders) timed out',
            'tests 3 (full): 1 failing: REQ-3.1 | expected "3" got "2"'])
        self.assertEqual(lines[3], 'tests 4 (grep REQ-2): build error after 5s: ...TS2304')


if __name__ == '__main__':
    unittest.main()
