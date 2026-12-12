"""Exercise truncated tool calls and bounded recovery with no model or server."""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, checks, scaffold
from arcgen.agent_tools import Tools
from arcgen.agent_turns import TurnRunner
from arcgen.requirements import Requirement, Tree


def response(calls=(), finish='tool_calls'):
    message = {'role': 'assistant', 'tool_calls': [
        {'id': f'call-{i}', 'type': 'function', 'function': {'name': name, 'arguments': args if isinstance(args, str) else json.dumps(args)}}
        for i, (name, args) in enumerate(calls)]}
    return SimpleNamespace(finish_reason=finish, message=SimpleNamespace(model_dump=lambda **kw: copy.deepcopy(message)))


class TurnRunnerTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.path = 'frontend/src/pages/FixturePage.tsx'
        page = self.out / self.path
        page.parent.mkdir(parents=True)
        page.write_text('original')
        value = {**scaffold.EMPTY_SPEC, 'modules': [{'id': 'fixture', 'pages': [
            {'component': 'FixturePage', 'route': '/'}]}]}
        self.state = Tools(self.out, value, Tree('ROOT', {'ROOT': Requirement('ROOT', 'Fixture', '', None)}),
            {'passed': 0, 'total': 1, 'tests': {'fixture': {'passed': False}}}, lambda: 1000)
        self.runner = TurnRunner(self.state)
        self.messages = [{'role': 'system', 'content': 'source rules'}, {'role': 'user', 'content': 'source requirements'}]
        mock = patch.object(checks, 'syntax', return_value='')
        mock.start()
        self.addCleanup(mock.stop)

    def apply(self, calls=(), finish='tool_calls'):
        return self.runner.apply(response(calls, finish), self.messages, True, 1)

    def test_truncated_turn_executes_only_complete_calls_and_preserves_pairing(self):
        status, full = self.apply([('write_file', {'path': self.path, 'content': 'complete'}),
            ('write_file', '{"path": "frontend/src/pages/FixturePage.tsx", "content": "unfinished')], 'length')
        self.assertEqual(status, 'truncated')
        self.assertFalse(full)
        self.assertEqual((self.out / self.path).read_text(), 'complete')
        self.assertEqual(self.state.calls['write_file'], 1)
        self.assertEqual([m['role'] for m in self.messages[-4:]], ['assistant', 'tool', 'tool', 'user'])
        self.assertIn('Tool not executed', self.messages[-2]['content'])
        self.assertIn('output token limit', self.messages[-1]['content'])

    def test_non_object_or_malformed_test_arguments_never_execute_or_mark_a_full_run(self):
        with patch.object(acceptance, 'run') as execute:
            for arguments in ['', '[]', '{', {'unknown': 'argument'}]:
                _, full = self.apply([('run_tests', arguments)])
                self.assertFalse(full)
            execute.assert_not_called()

    def test_only_a_real_fresh_flag_can_repeat_a_completed_suite(self):
        completed = dict(self.state.initial, exit=1)
        with patch.object(acceptance, 'run', return_value=completed) as execute:
            self.assertTrue(self.apply([('run_tests', {})])[1])
            serial, stalled = self.state.serial, self.state.stalled
            self.runner.hooks.context.memory.pop('last_full', None)
            for request in ({'fresh': 'false'}, {'fresh': 1}, {'fresh': None}, {'automatic': True},
                            {'automatic': False}, {'grep': False}, {'grep': []}, {'other': 'private'}):
                with self.subTest(request=request):
                    self.assertFalse(self.apply([('run_tests', request)])[1])
                    self.assertNotIn('last_full', self.runner.hooks.context.memory)
                    self.assertEqual((self.state.serial, self.state.stalled), (serial, stalled))
                    self.assertEqual(self.messages[-1]['role'], 'tool')
                    self.assertIn('Invalid', self.messages[-1]['content'])
                    self.assertNotIn('private', self.messages[-1]['content'])
            self.assertFalse(self.apply([('run_tests', {'fresh': False})])[1])
            execute.assert_called_once()
            self.assertTrue(self.apply([('run_tests', {'fresh': True})])[1])
            self.assertEqual(execute.call_count, 2)
            self.assertEqual(self.state.stalled, stalled + 1)
            self.state.dispatch('run_tests', {'automatic': True, 'fresh': True})
            self.assertEqual(execute.call_count, 3)
            self.assertEqual(self.state.stalled, stalled + 1)

    def test_truncation_retry_limit_and_successful_turn_resets_consecutive_count(self):
        for _ in range(3):
            self.assertEqual(self.apply(finish='length')[0], 'truncated')
        self.assertEqual(self.apply(finish='length')[0], 'output_limit')
        self.assertEqual(self.runner.recoveries, 3)
        self.assertEqual(self.apply([('read_file', {'path': self.path})])[0], 'calls')
        self.assertEqual(self.apply(finish='length')[0], 'truncated')

    def test_invalid_json_must_fill_three_complete_turns_in_repair(self):
        bad = [('edit_file', '{')]
        for _ in range(2):
            self.assertEqual(self.apply(bad)[0], 'calls')
        self.assertEqual(self.apply(bad + [('read_file', {'path': self.path})])[0], 'calls')
        for _ in range(2):
            self.assertEqual(self.apply(bad)[0], 'calls')
        self.assertEqual(self.apply(bad)[0], 'invalid_tool_calls')
        self.assertNotIn('edit_file', self.state.calls)

    def test_repeats_are_advisory_canonical_and_reset_after_a_source_change(self):
        self.apply([('read_file', {'path': self.path, 'limit': 1})])
        self.apply([('remember', {'notes': 'Read before choosing an edit.'})])
        self.apply([('read_file', {'limit': 1, 'path': self.path})])
        self.apply([('read_file', {'path': self.path, 'limit': 1})])
        self.assertEqual(self.runner.reminders, 1)
        self.assertEqual(self.state.calls['read_file'], 3)
        self.assertIn('repeated 3 times', self.messages[-1]['content'])
        self.state.write_file(self.path, 'changed')
        self.apply([('read_file', {'path': self.path, 'limit': 1})])
        self.assertEqual(self.runner.repeats, 1)

    def test_same_content_write_does_not_invalidate_a_test_checkpoint(self):
        note = self.state.write_file(self.path, 'original')
        self.assertIn('unchanged', note)
        self.assertEqual(self.state.revision, 0)
        self.assertFalse(self.state.dirty)
        self.state.write_file(self.path, 'changed')
        self.assertEqual(self.state.revision, 1)
        self.assertTrue(self.state.dirty)

    def test_context_recovery_shrinks_once_and_preserves_call_result_pairs(self):
        for _ in range(3):
            self.messages.extend([{'role': 'assistant', 'reasoning_content': 'thinking' * 1000,
                'tool_calls': response([('read_file', {'path': self.path})]).message.model_dump()['tool_calls']},
                {'role': 'tool', 'tool_call_id': 'call-0', 'content': 'old source' * 1000}])
        prefix, tail = copy.deepcopy(self.messages[:2]), copy.deepcopy(self.messages[-2:])
        before = len(json.dumps(self.messages))
        self.assertTrue(self.runner.recover_context(self.messages))
        self.assertLess(len(json.dumps(self.messages)), before)
        self.assertEqual(self.messages[:2], prefix)
        self.assertEqual(self.messages[-2:], tail)
        self.assertFalse(self.runner.recover_context(self.messages))

    def test_context_recovery_does_not_retry_an_indivisible_prefix(self):
        original = copy.deepcopy(self.messages)
        self.assertFalse(self.runner.recover_context(self.messages))
        self.assertEqual(self.messages, original)

    def test_build_blocks_ui_tests_but_accepts_working_notes(self):
        self.runner = TurnRunner(self.state, building=True)
        with patch.object(acceptance, 'run') as execute:
            _, full = self.apply([('run_tests', {}), ('remember', {'notes': 'The common flow is next.'})])
        execute.assert_not_called()
        self.assertFalse(full)
        self.assertIn('common flow', self.state.notes)
