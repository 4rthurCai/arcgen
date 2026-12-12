"""Repair instructions survive compaction without duplicating the source prefix."""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import agent, agent_context, free_scaffold, llm, scaffold
from arcgen.agent_tools import Tools
from arcgen.agent_turns import TurnRunner
from arcgen.requirements import Requirement, Tree


def exchange(index, length=4000):
    call_id = f'call-{index}'
    return [{'role': 'assistant', 'tool_calls': [{'id': call_id, 'type': 'function',
        'function': {'name': 'remember', 'arguments': json.dumps({'notes': str(index) + 'x' * length})}}]},
        {'role': 'tool', 'tool_call_id': call_id, 'content': 'Working notes saved.'}]


class PhaseContextTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix='arc-phase-context-')
        self.addCleanup(temporary.cleanup)
        self.out = Path(temporary.name)
        self.tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'Workspace', 'Original source facts.', None,
            scenarios=[{'id': f'S{i}', 'steps': []} for i in range(10)])})
        self.initial = {'exit': 1, 'passed': 0, 'total': 10,
            'tests': {f'S{i} source case': {'passed': False} for i in range(10)}}

    def run_repair(self, *, free=True, inherited=True, turns=42, build_turns=2):
        spec = free_scaffold.spec(self.tree) if free else copy.deepcopy(scaffold.EMPTY_SPEC)
        messages = [{'role': 'system', 'content': 'Build phase. UI tests run after you finish.'},
                    {'role': 'user', 'content': 'Original source facts.'}]
        for number in range(build_turns):
            messages.extend(exchange(-number - 1, 9000))
        session = {'messages': messages, 'reason': 'BUILD_STOP_SENTINEL'} if inherited else None
        states, requests = [], []

        def tools(*args, **kwargs):
            state = Tools(*args, **kwargs)
            states.append(state)
            return state

        def model(current, label, *args, **kwargs):
            step = int(label.partition(':')[2])
            requests.append(copy.deepcopy(current))
            if step > turns:
                raise llm.ToolsUnsupported('End of the offline script')
            llm.USAGE.add(SimpleNamespace(prompt_tokens=100, completion_tokens=1), 0)
            kwargs['completed_usage'].update(prompt_tokens=100, cached_prompt_tokens=None)
            message = exchange(step)[0]
            return SimpleNamespace(message=SimpleNamespace(model_dump=lambda **kw: copy.deepcopy(message)))

        with patch.object(agent, 'Tools', side_effect=tools), \
                patch.object(agent, 'REPAIR_PRUNE_TOKENS', 50), \
                patch.object(llm, 'USAGE', llm.Usage()), \
                patch.object(llm, '_complete', side_effect=model):
            report = agent.run(self.out, spec, self.tree, self.initial,
                {'observation': 'INITIAL_EVIDENCE_SENTINEL'}, lambda: 3000, session)
        return spec, states[0], requests, report, messages

    def assert_pairs(self, messages):
        for index, message in enumerate(messages):
            if message['role'] == 'tool':
                previous = messages[index - 1]
                self.assertEqual(previous['role'], 'assistant')
                self.assertIn(message['tool_call_id'], [call['id'] for call in previous['tool_calls']])

    def test_actual_repair_requests_keep_the_phase_after_two_scheduled_prunes(self):
        for free in (True, False):
            with self.subTest(free=free):
                spec, state, requests, report, _ = self.run_repair(free=free)
                self.assertEqual(report['build_handoff'], 'preserved')
                self.assertEqual(state.compactions, 2)
                prefix = requests[0][:2]
                instructions = agent.repair_rules(spec)
                for request in requests:
                    self.assertEqual(request[:2], prefix)
                    text = '\n'.join(str(row.get('content', '')) for row in request)
                    self.assertEqual(text.count(instructions), 1)
                    self.assertIn('The build phase is over; continue with whole-app repair.', text)
                    self.assert_pairs(request)
                final = '\n'.join(str(row.get('content', '')) for row in requests[-1])
                self.assertNotIn('INITIAL_EVIDENCE_SENTINEL', final)
                self.assertNotIn('BUILD_STOP_SENTINEL', final)
                archives = list((self.out / '.arcgen/agent/spill').glob('*.txt'))
                self.assertTrue(any('BUILD_STOP_SENTINEL' in path.read_text() for path in archives))
                self.assertEqual(state.latest, self.initial)
                self.assertEqual(report['reason'], 'tools_unsupported')

    def test_overflow_preserves_one_recent_handoff_then_rehydrates_an_archived_one(self):
        spec, state, _, _, messages = self.run_repair(turns=0, build_turns=5)
        prefix, tail = copy.deepcopy(messages[:2]), copy.deepcopy(messages[-3:])
        runner = TurnRunner(state)
        self.assertTrue(runner.recover_context(messages))
        self.assertEqual(messages[:2], prefix)
        self.assertEqual(messages[-3:], tail)
        self.assertEqual(sum(row.get('content', '').count(agent.repair_rules(spec)) for row in messages), 1)
        # The next ordinary compaction archives that original handoff.
        for number in range(10):
            messages.extend(exchange(number))
        recent = copy.deepcopy(messages[-12:])
        self.assertTrue(agent_context.prune(messages, state))
        self.assertEqual(messages[-12:], recent)
        self.assertEqual(sum(row.get('content', '').count(agent.repair_rules(spec)) for row in messages), 1)
        self.assert_pairs(messages)
        self.assertFalse(runner.recover_context(messages), 'Only one overflow recovery remains allowed')

    def test_overflow_rehydrates_a_handoff_older_than_the_last_reply(self):
        spec, state, _, _, messages = self.run_repair(turns=3)
        prefix, recent = copy.deepcopy(messages[:2]), copy.deepcopy(messages[-2:])
        self.assertTrue(TurnRunner(state).recover_context(messages))
        self.assertEqual(messages[:2], prefix)
        self.assertEqual(messages[-2:], recent)
        self.assertEqual(sum(row.get('content', '').count(agent.repair_rules(spec)) for row in messages), 1)
        self.assert_pairs(messages)

    def test_fresh_repair_has_no_second_copy_outside_its_fixed_prefix(self):
        spec, state, requests, _, _ = self.run_repair(inherited=False, turns=22)
        self.assertEqual(state.compactions, 1)
        for request in requests:
            self.assertIn(agent.repair_rules(spec), request[0]['content'])
            self.assertEqual(sum(row.get('content', '').count(agent.repair_rules(spec)) for row in request), 1)
        self.assertFalse(getattr(state, 'phase_context', None))

    def test_compaction_does_not_expand_a_small_history_or_claim_build_success(self):
        spec, state, requests, _, messages = self.run_repair(turns=0, build_turns=0)
        # A resource note can follow the handoff. Check the actual request and
        # the tracked message, independent of how many notes follow it.
        _, owner = state.phase_context
        self.assertEqual(requests[0].count(owner), 1)
        for number in range(7):
            messages.extend(exchange(number, 0))
        before = copy.deepcopy(messages)
        self.assertFalse(agent_context.prune(messages, state))
        self.assertEqual(messages, before)
        self.assertEqual(sum(row is owner for row in messages), 1)
        self.assertIn('BUILD_STOP_SENTINEL', owner['content'])
        self.assertEqual(state.latest, self.initial)
        # A separate build session cannot inherit phase instructions from the prior instance.
        fresh = Tools(self.out, spec, self.tree, self.initial, lambda: 3000)
        self.assertFalse(getattr(fresh, 'phase_context', None))


if __name__ == '__main__':
    unittest.main()
