"""A deliberate empty startup dataset is distinct from an untouched seed starter."""

import copy
from concurrent.futures import Future
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from arcgen import acceptance, agent, build_probe, free_scaffold, hook_rules, scaffold, shell
from arcgen.agent_tools import Tools
from arcgen.hooks import Context
from arcgen.requirements import Requirement, Tree


SEED = 'backend/src/db/tables/seed.json'
EMPTY = free_scaffold.STARTERS[SEED]
INITIAL = {'passed': 0, 'total': 0, 'tests': {}}


class EmptySeedDecisionTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix='arc-empty-seed-')
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.tree = Tree('R', {'R': Requirement('R', 'Workspace', 'Records are created by user actions.', None,
            scenarios=[{'id':'OPEN'}, {'id':'CREATE'}])})
        self.spec = free_scaffold.spec(self.tree)
        scaffold.write(self.out, self.spec)
        self.state = Tools(self.out, self.spec, self.tree, INITIAL, lambda: 1000)

    def remaining_starters(self):
        for path, source in free_scaffold.STARTERS.items():
            if path != SEED:
                self.state.write_file(path, source + '\n')

    def test_explicit_unchanged_empty_seed_clears_only_that_starter(self):
        before = self.state.snapshot()
        self.assertIn(SEED, self.state.placeholders())
        self.state.read_file(SEED)
        self.assertIn(SEED, self.state.placeholders())
        reply = self.state.write_file(SEED, EMPTY)
        self.assertIn('unchanged', reply)
        self.assertNotIn(SEED, self.state.placeholders())
        self.assertEqual(len(self.state.placeholders()), len(free_scaffold.STARTERS) - 1)
        self.assertEqual(self.state.snapshot(), before)
        self.assertEqual(self.state.revision, 0)
        self.assertFalse(self.state.dirty)
        self.assertIn('explicit empty seed', reply)
        # Echoing an unchanged program stub does not establish implementation.
        path = 'frontend/src/pages/HomePage.tsx'
        self.state.write_file(path, free_scaffold.STARTERS[path])
        self.assertIn(path, self.state.placeholders())

    def test_real_tools_allow_early_diagnostic_only_after_explicit_decision(self):
        self.remaining_starters()
        future = Future()
        future.set_result({'listed': 2, 'scenarios': 2})
        capture = Mock(return_value={'status':'not_requested'})
        probe = build_probe.Probe(future, capture)
        context = Context(self.state, 'build')
        hook_rules.track_build(context, 'browse', {}, 'Fresh database; steps run until the first failure:\nFAIL')
        result = {'passed': 2, 'total': 2, 'exit': 0,
            'tests': {'OPEN initial': {'passed':True}, 'CREATE new': {'passed':True}}}
        with patch.object(acceptance, 'probe', return_value=result) as run:
            self.assertIsNone(probe.maybe_run(self.state, context.memory, 7, lambda: 1000))
            run.assert_not_called()
            self.state.write_file(SEED, EMPTY)
            self.assertIsNone(probe.maybe_run(self.state, context.memory, 8, lambda: 1000))
        run.assert_called_once()
        self.assertEqual(probe.report['status'], 'completed')
        self.assertFalse(probe.report['feedback_enqueued'])

    def test_decision_does_not_replace_source_seed_coverage(self):
        source = copy.deepcopy(self.tree)
        source.nodes['R'].scenarios[0]['steps'] = [{'Given':
            'Seed prerequisites:\n- inventory: [{"name":"Parcel Q7"}]'}]
        state = Tools(self.out, free_scaffold.spec(source), source, INITIAL, lambda:1000)
        state.write_file(SEED, EMPTY)
        effect = hook_rules.source_coverage(Context(state, 'build'), 'finish')
        self.assertIn('Parcel Q7', effect.block)
        self.assertNotIn(SEED, state.placeholders())

    def test_tested_revision_reuse_survives_a_same_byte_decision(self):
        complete = {'passed': 1, 'total': 1, 'tests': {'OPEN read': {'passed':True}}, 'exit':0}
        state = Tools(self.out, self.spec, self.tree, complete, lambda:1000)
        state.write_file(SEED, EMPTY)
        with patch.object(acceptance, 'run') as run:
            self.assertIn('Reused full suite', state.run_tests())
        run.assert_not_called()
        self.assertNotIn(SEED, state.placeholders())
        state.write_file(SEED, '[{"table":"items","rows":[]}]\n')
        self.assertTrue(state.restore())
        self.assertNotIn(SEED, state.placeholders())
        self.assertEqual((self.out / SEED).read_text(), EMPTY)

    def test_reused_nonbest_revision_cannot_update_best_seed_decision(self):
        complete = {'passed': 1, 'total': 1, 'tests': {'OPEN read': {'passed':True}}, 'exit':0}
        state = Tools(self.out, self.spec, self.tree, complete, lambda:1000)
        state.write_file('frontend/src/components/Extra.tsx', 'export const extra = 1;')
        with patch.object(acceptance, 'run', return_value=complete):
            state.run_tests()
        self.assertNotEqual(state.best_revision, state.revision)
        state.write_file(SEED, EMPTY)
        with patch.object(acceptance, 'run') as run:
            state.run_tests()
        run.assert_not_called()
        state.restore()
        self.assertIn(SEED, state.placeholders())

    def test_reused_seed_decision_requires_full_snapshot_identity(self):
        complete = {'passed': 1, 'total': 1, 'tests': {'OPEN read': {'passed':True}}, 'exit':0}
        state = Tools(self.out, self.spec, self.tree, complete, lambda:1000)
        state.write_file(SEED, EMPTY)
        path = self.out / SEED
        path.chmod(path.stat().st_mode ^ 0o100)
        with patch.object(acceptance, 'run') as run:
            state.run_tests()
        run.assert_not_called()
        self.assertIsNone(state.starters.best)
        self.assertIn(SEED, state.best_unfinished)

    def test_handoff_requires_matching_source_bytes_and_an_explicit_session(self):
        self.state.write_file(SEED, EMPTY)
        decision = self.state.starters.export()
        self.assertIsInstance(decision, str)
        def resumed(tree=self.tree, token=decision):
            return Tools(self.out, free_scaffold.spec(tree), tree, INITIAL, lambda:1000, starter_decision=token)
        self.assertNotIn(SEED, resumed().placeholders())
        self.assertIn(SEED, resumed(token=None).placeholders())
        self.assertIn(SEED, resumed(token='unverified').placeholders())
        changed = copy.deepcopy(self.tree)
        changed.nodes['R'].text = 'One record must already exist.'
        self.assertIn(SEED, resumed(tree=changed).placeholders())
        (self.out / SEED).write_text('[ ]\n')
        self.assertIsNone(resumed().starters.export())
        scaffold.write(self.out, self.spec)
        self.assertIn(SEED, Tools(self.out, self.spec, self.tree, INITIAL, lambda:1000).placeholders())

    def test_restore_uses_the_decision_at_the_selected_checkpoint(self):
        # A completed zero-pass run can checkpoint an untouched empty starter.
        initial = {'passed': 0, 'total': 1, 'tests': {'OPEN read': {'passed':False}}, 'exit':1}
        self.state = Tools(self.out, self.spec, self.tree, initial, lambda:1000)
        self.state.write_file(SEED, EMPTY)
        self.state.write_file(SEED, '[{"table":"items","rows":[]}]\n')
        self.state.restore()
        self.assertIn(SEED, self.state.placeholders())
        # An explicitly empty dataset can itself become a verified checkpoint.
        self.state.write_file(SEED, EMPTY)
        complete = {'passed': 1, 'total': 1, 'tests': {'OPEN read': {'passed':True}}, 'exit':0}
        with patch.object(acceptance, 'run', return_value=complete):
            self.state.run_tests(fresh=True)
        self.state.write_file(SEED, '[{"table":"items","rows":[]}]\n')
        self.state.restore()
        self.assertNotIn(SEED, self.state.placeholders())
        self.assertEqual((self.out / SEED).read_text(), EMPTY)

    def test_same_bytes_with_a_different_seed_decision_still_restore(self):
        initial = {'passed':0, 'total':1, 'tests':{'OPEN read':{'passed':False}}, 'exit':1}
        state = Tools(self.out, self.spec, self.tree, initial, lambda:1000)
        state.write_file(SEED, EMPTY)
        self.assertEqual(state.source_state(), state.best_source)
        self.assertFalse(state.checkpoint_unchanged())
        self.assertTrue(state.restore())
        self.assertIn(SEED, state.placeholders())
        self.assertTrue(state.dirty)
        self.assertIsNone(state.full_revision)

    def test_final_delivery_restores_seed_decision_when_rejected_shell_keeps_bytes(self):
        self.remaining_starters()
        self.state.write_file(SEED, EMPTY)
        complete = {'passed':1, 'total':1, 'tests':{'OPEN read':{'passed':True}}, 'exit':0}
        with patch.object(acceptance, 'run', return_value=complete):
            self.state.run_tests(fresh=True)
        saved_decision = self.state.starters.export()
        def invalid_write(*args):
            (self.out / SEED).write_bytes(b'\xff')
            return 'exit 0'
        with patch.object(shell, 'run', side_effect=invalid_write):
            self.assertIn('change undone', self.state.shell('invalid seed write control'))
        self.assertEqual(self.state.source_state(), self.state.best_source)
        self.assertIn(SEED, self.state.placeholders())
        with patch.object(acceptance, 'run', return_value=complete):
            self.state.run_tests()
        with patch.object(agent, 'Tools', return_value=self.state), \
                patch.object(agent, '_agent_choice', side_effect=RuntimeError('end control')), \
                patch.object(acceptance, 'run', return_value=complete) as run:
            report = agent.run(self.out, self.spec, self.tree, complete, {}, lambda:1000)
        self.assertTrue(report['restored'])
        self.assertEqual(run.call_count, 1)
        self.assertEqual(self.state.starters.export(), saved_decision)
        self.assertEqual(report['self_test']['final']['status'], 'verified')
        self.assertEqual(report['after'], 1)

    def test_restore_without_a_checkpoint_keeps_new_files_and_seed_decision(self):
        self.state.write_file(SEED, EMPTY)
        self.state.write_file('frontend/src/components/Draft.tsx', 'export const value = 7;')
        before = self.state.snapshot()
        revision, decision = self.state.revision, self.state.starters.export()
        self.assertIsInstance(decision, str)
        self.assertFalse(self.state.restore())
        self.assertEqual(self.state.snapshot(), before)
        self.assertEqual(self.state.revision, revision)
        self.assertEqual(self.state.starters.export(), decision)
        self.assertNotIn(SEED, self.state.placeholders())

    def test_shell_read_does_not_confirm_but_an_observed_empty_rewrite_does(self):
        self.state.shell('cat backend/src/db/tables/seed.json')
        self.assertIn(SEED, self.state.placeholders())
        self.state.write_file(SEED, '[{"table":"items","rows":[]}]\n')
        result = self.state.shell("printf '[]\\n' > backend/src/db/tables/seed.json")
        self.assertIn('explicit empty seed', result)
        self.assertNotIn(SEED, self.state.placeholders())
        self.state.shell('rm backend/src/db/tables/seed.json')
        self.assertIsNone(self.state.starters.export())
        # A later unobserved file restoration cannot reuse the old acknowledgment.
        (self.out / SEED).write_text(EMPTY)
        self.assertIn(SEED, self.state.placeholders())

    def test_build_and_repair_keep_the_decision_without_rewriting_seed(self):
        self.remaining_starters()
        def turn(name, **args):
            value = {'role':'assistant', 'tool_calls':[{'id':'call', 'type':'function',
                'function':{'name':name, 'arguments':json.dumps(args)}}]}
            return SimpleNamespace(message=SimpleNamespace(model_dump=lambda **kw:copy.deepcopy(value)))
        with patch.object(agent, '_agent_choice', side_effect=[
                (turn('write_file', path=SEED, content=EMPTY), True, {}),
                (turn('finish', summary='ready'), True, {})]):
            session = agent.build(self.out, self.spec, self.tree, {}, lambda:3000)
        self.assertEqual(session['placeholders'], [])
        self.assertIsInstance(session['starter_decision'], str)
        complete = {'passed': 1, 'total': 1, 'tests': {'OPEN read': {'passed':True}}, 'exit':0}
        states = []
        def tools(*args, **kwargs):
            state = Tools(*args, **kwargs)
            states.append(state)
            return state
        with patch.object(agent, 'Tools', side_effect=tools), patch.object(agent, '_agent_choice') as model:
            result = agent.run(self.out, self.spec, self.tree, complete, {}, lambda:3000, session)
        model.assert_not_called()
        self.assertEqual(states[0].placeholders(), [])
        self.assertEqual((self.out / SEED).read_text(), EMPTY)
        self.assertEqual(result['after'], 1)


if __name__ == '__main__':
    unittest.main()
