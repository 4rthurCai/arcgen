"""Finished but unpairable SDK replies must not partly execute or poison history."""

import copy
import json
import unittest
from unittest.mock import patch
import warnings

from arcgen import acceptance, agent, checks, llm
from arcgen.agent_turns import TurnRunner
from tests import test_agent as loops, test_agent_turns as turns, test_usage_accounting as transport


def call(identity, name, arguments):
    return {'id': identity, 'type': 'function', 'function': {'name': name, 'arguments': arguments}}


class ToolEnvelopeTest(unittest.TestCase):
    def setUp(self):
        self.sdk = transport.StreamUsageTest()
        self.sdk.setUp()
        self.addCleanup(self.sdk.doCleanups)
        self.app = turns.TurnRunnerTest()
        self.app.setUp()
        self.addCleanup(self.app.doCleanups)

    def write(self):
        return call('first', 'write_file', json.dumps({'path': self.app.path, 'content': 'changed'}))

    def decoded(self, calls, *, finish='tool_calls', role='assistant'):
        llm._stream[llm.MODEL] = False
        self.sdk.replies.append(transport.httpx.Response(200, json={
            'id': 'fixture', 'object': 'chat.completion', 'created': 0, 'model': llm.MODEL,
            'choices': [{'index': 0, 'finish_reason': finish, 'message': {
                'role': role, 'content': 'private prose', 'tool_calls': calls}}], 'usage': transport.usage()}))
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            return self.sdk.call()

    def apply(self, choice, *, building=True):
        runner = TurnRunner(self.app.state, building=building)
        messages = copy.deepcopy(self.app.messages)
        with warnings.catch_warnings(record=True) as emitted:
            warnings.simplefilter('always')
            result = runner.apply(choice, messages, True, 1)
        self.assertEqual(emitted, [])
        return result, messages

    def test_sdk_bad_envelopes_reject_the_whole_batch_before_any_effect(self):
        good = call('second', 'remember', '{"notes":"private notes"}')
        bad_calls = []
        for field, values in [('id', [None, '', ' ', 9, 'first']),
                              ('type', [None, 'custom']), ('function', [None, 'wrong'])]:
            for value in values:
                bad = copy.deepcopy(good)
                bad[field] = value
                bad_calls.append([self.write(), bad])
        for field, values in [('name', [None, '', ' ', 9]), ('arguments', [None, {}, 9])]:
            for value in values:
                bad = copy.deepcopy(good)
                bad['function'][field] = value
                bad_calls.append([self.write(), bad])
        bad_calls += [{'unexpected': 'private value'}, 'private calls', 7, [self.write(), 'wrong']]
        for index, calls in enumerate(bad_calls):
            with self.subTest(index=index):
                choice = self.decoded(calls)
                for building in (True, False):
                    result, messages = self.apply(choice, building=building)
                    self.assertEqual(result, ('calls', False))
                    self.assertEqual([message['role'] for message in messages], ['system', 'user', 'user'])
                    self.assertNotIn('private', json.dumps(messages))
                    self.assertEqual((self.app.out / self.app.path).read_text(), 'original')
                    self.assertEqual(self.app.state.calls, {})
                    self.assertEqual(self.app.state.notes, '')
        self.assertEqual(llm.thread_usage()['prompt_tokens'], 100 * len(bad_calls))
        self.assertEqual(len(self.sdk.requests), len(bad_calls))

    def test_finished_plain_reply_and_unknown_function_keep_existing_feedback(self):
        result, messages = self.apply(self.decoded([self.write()], role='user'))
        self.assertEqual(result, ('calls', False))
        self.assertFalse(self.app.state.calls)
        self.assertEqual([message['role'] for message in messages], ['system', 'user', 'user'])
        choice = self.decoded([])
        result, messages = self.apply(choice)
        self.assertEqual(result, ('empty', False))
        self.assertEqual(messages[-1]['content'], 'private prose')
        choice = self.decoded([call(' original identity ', 'unavailable_tool', '{}')])
        result, messages = self.apply(choice)
        self.assertEqual(result, ('calls', False))
        self.assertEqual(messages[-1]['role'], 'tool')
        self.assertEqual(messages[-1]['tool_call_id'], ' original identity ')
        self.assertIn('Unknown tool', messages[-1]['content'])

    def test_valid_length_reply_keeps_completed_calls_and_paired_json_failures(self):
        choice = self.decoded([self.write(), call('second', 'remember', '{"notes":')], finish='length')
        result, messages = self.apply(choice)
        self.assertEqual(result, ('truncated', False))
        self.assertEqual((self.app.out / self.app.path).read_text(), 'changed')
        self.assertEqual(self.app.state.calls, {'write_file': 1})
        self.assertEqual([message['tool_call_id'] for message in messages if message['role'] == 'tool'],
                         ['first', 'second'])
        self.assertIn('Tool not executed', messages[-2]['content'])

    def test_stream_fragments_preserve_pairing_and_reject_duplicate_assembled_ids(self):
        llm._stream[llm.MODEL] = True
        for duplicate in (True, False):
            first = self.write()
            first.update(index=0, id='call_1')
            second = {'index': 1, 'type': 'function', 'function': {'name': 'remember', 'arguments': '{"notes":'}}
            if not duplicate:
                second['id'] = 'second'
            self.sdk.replies.append(transport.Bytes([
                transport.frame(calls=[first, second]),
                transport.frame(calls=[{'index': 1, 'function': {'arguments': '"saved"}'}}]),
                transport.frame(finish='tool_calls'), transport.frame(reported=transport.usage())]))
            result, messages = self.apply(self.sdk.call())
            self.assertEqual(result, ('calls', False))
            replies = [message['tool_call_id'] for message in messages if message['role'] == 'tool']
            self.assertEqual(replies, [] if duplicate else ['call_1', 'second'])
            self.assertEqual((self.app.out / self.app.path).read_text(), 'original' if duplicate else 'changed')
        self.assertEqual(self.app.state.notes, 'saved')
        self.assertEqual(len(self.sdk.requests), 2)

    def test_stream_cannot_turn_an_explicit_different_type_into_a_function(self):
        llm._stream[llm.MODEL] = True
        for types in [('custom',), ('custom', 'function'), ('function', 'custom'), ('',)]:
            with self.subTest(types=types):
                first = self.write()
                first['index'] = 0
                parts = [transport.frame(calls=[first])]
                for index, kind in enumerate(types):
                    value = {'index': 1, 'type': kind}
                    if index == 0:
                        value.update(call('second', 'remember', '{"notes":"private notes"}'))
                        value['type'] = kind
                    parts.append(transport.frame(calls=[value]))
                parts.append(transport.frame(finish='tool_calls'))
                self.sdk.replies.append(transport.Bytes(parts))
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore')
                    choice = self.sdk.call()
                result, messages = self.apply(choice)
                self.assertEqual(result, ('calls', False))
                self.assertFalse(self.app.state.calls)
                self.assertEqual((self.app.out / self.app.path).read_text(), 'original')
                self.assertFalse(any(message['role'] == 'tool' for message in messages))

    def test_invalid_batch_limit_and_a_valid_turn_reset_are_separate_from_arguments(self):
        invalid = self.decoded([self.write(), call('first', 'remember', '{}')])
        valid = self.decoded([call('good', 'remember', '{"notes":"retained"}')])
        for building in (True, False):
            runner = TurnRunner(self.app.state, building=building)
            messages = copy.deepcopy(self.app.messages)
            for step, choice in enumerate([invalid, invalid, valid, invalid, invalid, invalid], 1):
                result, full = runner.apply(choice, messages, False, step)
                self.assertEqual(result, 'invalid_tool_calls' if step == 6 else 'calls')
                self.assertFalse(full)
            self.assertEqual(runner.envelope_recoveries, 4)
            self.assertEqual([message['role'] for message in messages].count('assistant'), 1)
            self.assertEqual(self.app.state.notes, 'retained')
        self.assertEqual((self.app.out / self.app.path).read_text(), 'original')

    def test_build_returns_its_session_after_bounded_protocol_failure(self):
        fixture = loops.SingleAgentBuildTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        invalid = self.decoded([call('same', 'finish', '{}'), call('same', 'remember', '{}')])
        path = fixture.targets[0]
        progress = self.decoded([call('written', 'write_file', json.dumps({'path': path, 'content': 'implemented'})),
                                call('noted', 'remember', '{"notes":"Retain the selected data relationship."}')])
        with patch.object(agent, '_agent_choice', side_effect=[(choice, False, {})
                for choice in [progress, invalid, invalid, invalid]]) as choose, \
                patch.object(checks, 'syntax', return_value=''):
            session = agent.build(fixture.out, fixture.spec, fixture.tree, {}, lambda: 10000)
        self.assertEqual(session['reason'], 'invalid_tool_calls')
        self.assertEqual(session['tool_envelope_recoveries'], 2)
        self.assertEqual(choose.call_count, 4)
        self.assertEqual(session['tool_calls'], {'write_file': 1, 'remember': 1})
        self.assertTrue(session['placeholders'])
        self.assertTrue(session['messages'])
        self.assertEqual([message['role'] for message in session['messages']].count('assistant'), 1)
        self.assertEqual((fixture.out / path).read_text(), 'implemented')
        with patch.object(agent, '_agent_choice', return_value=(invalid, False, {})) as choose, \
                patch.object(acceptance, 'run') as execute:
            report = agent.run(fixture.out, fixture.spec, fixture.tree, loops.result(0, 2), {},
                               lambda: 10000, session=session)
        self.assertEqual(choose.call_count, 3)
        execute.assert_not_called()
        self.assertEqual(report['reason'], 'invalid_tool_calls')
        self.assertEqual(report['tool_envelope_recoveries'], 2)
        self.assertEqual((fixture.out / path).read_text(), 'implemented')
        self.assertEqual((fixture.out / '.arcgen/agent/notes.txt').read_text(),
                         'Retain the selected data relationship.')


if __name__ == '__main__':
    unittest.main()
