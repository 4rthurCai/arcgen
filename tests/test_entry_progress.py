"""Construction feedback reports a persistently untouched entry, not inferred coverage."""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import agent, free_scaffold, hook_rules, llm, scaffold
from arcgen.agent_tools import Tools
from arcgen.hooks import Context, Hooks
from arcgen.requirements import Requirement, Tree


class EntryProgressTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.out = Path(temporary.name).resolve()
        self.tree = Tree('R', {'R':Requirement('R', 'Workspace', '', None,
            scenarios=[{'id':'OPEN', 'steps':[{'When':'Open the workspace.'}]}])})
        self.spec = free_scaffold.spec(self.tree)
        scaffold.write(self.out, self.spec)
        self.state = Tools(self.out, self.spec, self.tree, {}, lambda:3000)
        self.hooks = self.hooks_for(self.state)

    def hooks_for(self, state, phase='build'):
        return Hooks([h for h in hook_rules.default_hooks(state.spec) if h.name == 'build_reminder'],
            Context(state, phase))

    def write_batch(self):
        for _ in range(hook_rules.BUILD_EVERY_WRITES):
            self.state.write_file('backend/src/routes/store.ts', f'export const value = {self.state.revision};\n')

    def test_existing_reminder_reports_untouched_entry_only_on_second_observation(self):
        self.write_batch()
        first = self.hooks.turn_end()
        self.assertEqual(len(first), 1)
        self.assertNotIn('Entry files still match', first[0])
        self.assertEqual(self.hooks.turn_end(), [])
        self.write_batch()
        before = self.state.source_state()
        second = self.hooks.turn_end()
        self.assertEqual(len(second), 1)
        self.assertIn('Entry files still match', second[0])
        for path in free_scaffold.STARTERS:
            if path.startswith('frontend/src/'):
                self.assertIn(path, second[0])
        self.assertIn('source-defined flow', second[0])
        self.assertEqual(self.state.source_state(), before)
        self.assertEqual(self.state.revision, 16)
        self.assertEqual(self.hooks.counts, {'build_reminder':2})
        self.write_batch()
        self.assertNotIn('Entry files still match', self.hooks.turn_end()[0])

    def test_replaced_or_removed_entry_parts_do_not_claim_a_scaffold_only_entry(self):
        for path in free_scaffold.STARTERS:
            if not path.startswith('frontend/src/'):
                continue
            for replacement in (None, '// Application-owned replacement\nexport default () => null;\n'):
                with self.subTest(path=path, replacement=replacement is not None):
                    scaffold.write(self.out, self.spec)
                    if replacement is None:
                        (self.out / path).unlink()
                    else:
                        (self.out / path).write_text(replacement)
                    self.state = Tools(self.out, self.spec, self.tree, {}, lambda:3000)
                    hooks = self.hooks_for(self.state)
                    for _ in range(3):
                        self.write_batch()
                        notes = hooks.turn_end()
                        self.assertEqual(len(notes), 1)
                        self.assertNotIn('Entry files still match', notes[0])

    def test_changed_entry_between_reminders_resets_the_observation(self):
        self.write_batch()
        self.hooks.turn_end()
        path = 'frontend/src/pages/HomePage.tsx'
        self.state.write_file(path, 'export default () => <main>Workspace</main>;')
        self.write_batch()
        self.assertNotIn('Entry files still match', self.hooks.turn_end()[0])
        self.state.write_file(path, free_scaffold.STARTERS[path])
        self.write_batch()
        self.assertNotIn('Entry files still match', self.hooks.turn_end()[0])
        self.write_batch()
        self.assertIn('Entry files still match', self.hooks.turn_end()[0])

    def test_unreadable_unrelated_seed_cannot_suppress_the_original_build_note(self):
        original = Path.read_bytes
        seed = self.out / 'backend/src/db/tables/seed.json'
        def read(path):
            if path == seed:
                raise PermissionError('unreadable seed')
            return original(path)
        self.write_batch()
        with patch.object(Path, 'read_bytes', read):
            self.assertEqual(len(self.hooks.turn_end()), 1)
        self.write_batch()
        with patch.object(Path, 'read_bytes', read):
            self.assertIn('Entry files still match', self.hooks.turn_end()[0])

    def test_unreadable_entry_resets_observations_but_keeps_build_cadence(self):
        original = Path.read_bytes
        entry = self.out / 'frontend/src/App.tsx'
        def read(path):
            if path == entry:
                raise PermissionError('unreadable entry')
            return original(path)
        self.write_batch()
        self.hooks.turn_end()
        self.write_batch()
        with patch.object(Path, 'read_bytes', read):
            notes = self.hooks.turn_end()
            self.assertEqual(len(notes), 1)
            self.assertNotIn('Entry files still match', notes[0])
        self.assertEqual(self.hooks.turn_end(), [])
        self.write_batch()
        self.assertNotIn('Entry files still match', self.hooks.turn_end()[0])
        self.write_batch()
        self.assertIn('Entry files still match', self.hooks.turn_end()[0])

    def test_due_build_note_reaches_the_existing_model_history_without_extra_calls(self):
        def turn(index):
            message = {'role':'assistant', 'tool_calls':[{'id':f'call-{index}', 'type':'function',
                'function':{'name':'write_file', 'arguments':json.dumps({
                    'path':'backend/src/routes/store.ts', 'content':f'export const value = {index};\n'})}}]}
            return SimpleNamespace(message=SimpleNamespace(model_dump=lambda **kw:copy.deepcopy(message)))
        responses = [(turn(i), True, {}) for i in range(16)] + [llm.ToolsUnsupported('offline end')]
        with patch.object(agent, '_agent_choice', side_effect=responses) as model:
            session = agent.build(self.out, self.spec, self.tree, {}, lambda:3000)
        self.assertEqual(model.call_count, 17)
        notes = [m['content'] for m in session['messages']
            if m.get('role') == 'user' and 'Entry files still match' in m.get('content', '')]
        self.assertEqual(len(notes), 1)
        self.assertIn('source-defined flow', notes[0])
        self.assertEqual(session['hooks']['build_reminder'], 2)
        self.assertEqual(session['reason'], 'tools_unsupported')


if __name__ == '__main__':
    unittest.main()
