"""Required output files remain unfinished after deletion, independent of grader scores."""

import copy
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import agent, free_scaffold, hook_rules, llm, scaffold, spec as specs
from arcgen.agent_tools import Tools
from arcgen.hooks import Context
from arcgen.requirements import Requirement, Tree


FILES = {
    'frontend/src/App.tsx': 'export function App() { return <main><h1>Records</h1></main>; }\n',
    'frontend/src/components/Layout.tsx': 'export default function Layout({children}) { return <main>{children}</main>; }\n',
    'frontend/src/pages/HomePage.tsx': 'export default function HomePage() { return <h1>Records</h1>; }\n',
    'backend/src/api/register.ts': 'export function registerRoutes(app, db) { app.get("/records", (req, res) => res.json([])); }\n',
    'backend/src/db/tables/schema.sql': 'CREATE TABLE IF NOT EXISTS records (id INTEGER PRIMARY KEY, text TEXT);\n',
    'backend/src/db/tables/seed.json': '[{"table":"records","rows":[]}]\n',
}
REQUIRED = ['frontend/src/App.tsx', 'backend/src/api/register.ts',
            'backend/src/db/tables/schema.sql', 'backend/src/db/tables/seed.json']


def turn(name, **arguments):
    value = {'role':'assistant', 'tool_calls':[{'id':'call', 'type':'function',
        'function':{'name':name, 'arguments':json.dumps(arguments)}}]}
    return SimpleNamespace(message=SimpleNamespace(model_dump=lambda **kw:copy.deepcopy(value))), True, {}


class MissingStarterTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix='arc-missing-starters-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        shutil.copytree(free_scaffold.TEMPLATE, self.root, dirs_exist_ok=True)
        self.tree = Tree('R', {'R': Requirement('R', 'Records', 'Users create records.', None,
            scenarios=[{'id':'OPEN', 'steps':[{'Then':'The records page is visible.'}]}])})
        self.spec = free_scaffold.spec(self.tree)
        scaffold.write(self.root, self.spec)
        self.state = Tools(self.root, self.spec, self.tree, {}, lambda:3000)
        for path, body in FILES.items():
            self.state.write_file(path, body)
        usage = patch.object(llm, 'USAGE', llm.Usage())
        usage.start()
        self.addCleanup(usage.stop)

    def test_free_session_needs_no_module_plan_to_track_required_paths(self):
        state = Tools(self.root, {'free':True}, self.tree, {}, lambda:3000)
        self.assertEqual(state.placeholders(), [])
        (self.root / REQUIRED[0]).unlink()
        self.assertEqual(state.placeholders(), [REQUIRED[0]])

    def test_deleted_required_files_stay_in_context_and_the_existing_stop_gate(self):
        self.assertEqual(self.state.placeholders(), [])
        for path in REQUIRED:
            with self.subTest(path=path):
                self.state.shell('rm ' + path)
                try:
                    self.assertEqual(self.state.placeholders(), [path])
                    self.assertEqual(json.loads(self.state.context_snapshot())['placeholders'], [path])
                    effect = hook_rules.placeholders_left(Context(self.state, 'build'), 'finish')
                    self.assertIn(path, effect.block)
                finally:
                    self.state.write_file(path, FILES[path])
                self.assertEqual(self.state.placeholders(), [])

    def test_unreadable_starter_is_unfinished_instead_of_interrupting_inspection(self):
        target = self.root.resolve() / 'backend/src/db/tables/seed.json'
        read = Path.read_bytes
        def inaccessible(path):
            if path == target:
                raise PermissionError('unreadable file')
            return read(path)
        with patch.object(Path, 'read_bytes', inaccessible):
            self.assertEqual(self.state.placeholders(), ['backend/src/db/tables/seed.json'])

    def test_missing_free_seed_blocks_completion_even_when_tests_pass(self):
        (self.root / 'backend/src/db/tables/seed.json').unlink()
        report = {'passed':1, 'total':1, 'exit':0, 'tests':{'OPEN records':{'passed':True}}}
        state = Tools(self.root, self.spec, self.tree, report, lambda:1000)
        self.assertEqual(state.test_evidence()['final']['passed'], 1)
        self.assertEqual(state.completion_reason(), '')

    def test_removed_unused_default_components_do_not_become_required(self):
        # App has already been replaced and does not import either default component.
        for path in ['frontend/src/components/Layout.tsx', 'frontend/src/pages/HomePage.tsx']:
            self.state.shell('rm ' + path)
        self.assertEqual(self.state.placeholders(), [])
        self.assertIsNone(hook_rules.placeholders_left(Context(self.state, 'build'), 'finish'))

    def test_directory_at_a_required_file_path_is_still_unfinished(self):
        path = self.root / 'backend/src/db/tables/schema.sql'
        path.unlink()
        path.mkdir()
        self.assertIn('backend/src/db/tables/schema.sql', self.state.placeholders())

    def test_required_symlink_cannot_count_as_an_owned_snapshot_file(self):
        relative = 'frontend/src/App.tsx'
        path = self.root / relative
        target = path.with_name('Application.tsx')
        path.rename(target)
        path.symlink_to(target.name)
        self.assertTrue(path.is_file())
        with self.assertRaises(ValueError):
            self.state.path(relative, write=True)
        self.assertNotIn(relative, self.state.snapshot())
        self.assertEqual(self.state.placeholders(), [relative])

    def test_required_file_beneath_a_symlinked_directory_is_also_unfinished(self):
        relative = 'backend/src/api/register.ts'
        path = self.root / 'backend/src/api'
        target = path.with_name('api-implementation')
        path.rename(target)
        path.symlink_to(target.name, target_is_directory=True)
        self.assertTrue((self.root / relative).is_file())
        with self.assertRaises(ValueError):
            self.state.path(relative, write=True)
        self.assertNotIn(relative, self.state.snapshot())
        self.assertEqual(self.state.placeholders(), [relative])

    def test_empty_seed_decision_does_not_survive_deletion_and_unobserved_recreation(self):
        path = 'backend/src/db/tables/seed.json'
        self.state.write_file(path, '[]\n')
        self.assertNotIn(path, self.state.placeholders())
        self.state.shell('rm ' + path)
        self.assertIn(path, self.state.placeholders())
        (self.root / path).write_text('[]\n')
        self.assertIn(path, self.state.placeholders())
        self.state.write_file(path, '[]\n')
        self.assertNotIn(path, self.state.placeholders())

    def test_spec_requires_owned_pages_routes_and_widgets_but_not_fallback_layout(self):
        spec = {**scaffold.EMPTY_SPEC, 'modules':[
            {'id':'records', 'pages':[{'component':'Records', 'route':'/', 'widgets':[
                {'module':'detail', 'component':'Details', 'requirements':['R']}]}]},
            {'id':'detail', 'pages':[]}]}
        scaffold.write(self.root, spec)
        state = Tools(self.root, spec, self.tree, {}, lambda:3000)
        targets = specs.work_files(spec)
        self.assertEqual(set(state.placeholders()), set(targets))
        for path in targets:
            state.write_file(path, 'export const implemented = true;\n')
        self.assertEqual(state.placeholders(), [])
        for path in targets:
            with self.subTest(path=path):
                (self.root / path).unlink()
                self.assertEqual(state.placeholders(), [path])
                state.write_file(path, 'export const implemented = true;\n')
        fallback = 'frontend/src/components/Layout.tsx'
        self.assertNotIn(fallback, targets)
        with self.assertRaisesRegex(ValueError, 'Read-only'):
            state.path(fallback, write=True)
        empty = Tools(self.root, scaffold.EMPTY_SPEC, self.tree, {}, lambda:3000)
        self.assertEqual(empty.placeholders(), [])

    def test_build_reports_new_missing_paths_without_negative_file_count(self):
        path = 'frontend/src/App.tsx'
        with patch.object(agent, 'FREE_BUILD_STEPS', 1), patch.object(agent, '_agent_choice',
                return_value=turn('shell', command='rm ' + path)) as client:
            report = agent.build(self.root, self.spec, self.tree, {}, lambda:3000)
        client.assert_called_once()
        self.assertEqual(report['reason'], 'step_limit')
        self.assertEqual(report['placeholders'], [path])
        self.assertEqual(report['files'], 0)

    def test_canned_build_recreates_a_missing_file_before_accepting_finish(self):
        path = 'frontend/src/App.tsx'
        script = [turn('shell', command='rm ' + path), turn('finish', summary='early'),
                  turn('write_file', path=path, content=FILES[path]), turn('finish', summary='ready')]
        with patch.object(agent, '_agent_choice', side_effect=script):
            report = agent.build(self.root, self.spec, self.tree, {}, lambda:3000)
        self.assertEqual(report['reason'], 'finished')
        self.assertEqual(report['placeholders'], [])
        self.assertEqual(report['hooks']['placeholders_left'], 1)
        self.assertEqual((self.root / path).read_text(), FILES[path])


if __name__ == '__main__':
    unittest.main()
