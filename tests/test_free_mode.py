"""Without a spec (ARC_SPEC=0): one session owns every app file, with a shell, behind fixed compiler code."""

import base64
import copy
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, agent, contract, free_scaffold, llm, requirements, scaffold
from arcgen.agent_tools import Tools, schema
from arcgen.requirements import Requirement, Tree

ROOT = Path(__file__).resolve().parents[1]


def calls(*pairs):
    value = {'role': 'assistant', 'reasoning_content': '', 'tool_calls': [
        {'id': f'call-{i}', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}
        for i, (name, args) in enumerate(pairs)]}
    return SimpleNamespace(message=SimpleNamespace(model_dump=lambda **kw: copy.deepcopy(value)))


class FreeModeTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        shutil.copytree(free_scaffold.TEMPLATE, self.out, dirs_exist_ok=True)
        self.tree = requirements.load(ROOT / 'input')
        self.spec = free_scaffold.spec(self.tree)
        scaffold.write(self.out, self.spec)
        patcher = patch.object(llm, 'USAGE', llm.Usage())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_scaffold_keeps_only_spec_independent_code_and_starts_the_rest_as_stubs(self):
        with TemporaryDirectory() as clean:
            scaffold.write(Path(clean), self.spec)
            self.assertTrue((Path(clean) / 'backend/src/routes').is_dir())
        owned = scaffold.owned(self.spec)
        self.assertEqual(sorted(owned), ['backend/src/lib/clock-config.ts', 'frontend/src/lib/source-copy.ts'])
        self.assertNotIn('SessionProvider', free_scaffold.STARTERS['frontend/src/App.tsx'])
        self.assertEqual(list(scaffold.stubs(self.spec))[0], 'frontend/src/components/Layout.tsx')
        for path in ('frontend/src/App.tsx', 'backend/src/api/register.ts', 'backend/src/db/tables/seed.json'):
            self.assertEqual((self.out / path).read_text(), free_scaffold.STARTERS[path])
        fixed = free_scaffold.fixed(owned)
        self.assertIn('package.json', fixed)
        self.assertIn('frontend/src/lib/api.ts', fixed)
        self.assertNotIn('frontend/src/style.css', fixed)
        self.assertNotIn('frontend/src/App.tsx', fixed)

    def test_the_session_writes_any_app_file_but_no_compiler_or_package_file(self):
        state = Tools(self.out, self.spec, self.tree, {'passed': 0, 'total': 0, 'tests': {}}, lambda: 1000)
        for path in ('frontend/src/App.tsx', 'backend/src/db/tables/schema.sql', 'backend/src/routes/items.ts',
                'frontend/src/components/items/List.tsx', 'backend/src/lib/session.ts', 'frontend/src/lib/session.tsx', 'frontend/src/style.css'):
            state.path(path, write=True)
        for path in ('frontend/src/lib/api.ts', 'backend/src/lib/util.ts', 'backend/src/db/initialize.ts',
                'package.json', '.arcgen/e2e/a.spec.ts'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                state.path(path, write=True)
        self.assertEqual(state.placeholders()[0], 'frontend/src/components/Layout.tsx')
        self.assertIn('shell', [tool['function']['name'] for tool in schema(self.spec)])
        self.assertNotIn('shell', [tool['function']['name'] for tool in schema(scaffold.EMPTY_SPEC)])

    def test_reusing_an_output_preserves_authored_libraries_with_retired_filenames(self):
        for relative in ('frontend/src/lib/session.tsx', 'backend/src/lib/session.ts'):
            path = self.out / relative
            path.write_text('export const readingRoom = "open";\n')
            scaffold.write(self.out, self.spec)
            self.assertEqual(path.read_text(), 'export const readingRoom = "open";\n')

    def test_full_checkpoint_restores_imported_and_public_assets_byte_for_byte(self):
        png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGMQTp8FAAGlARVLdOVpAAAAAElFTkSuQmCC')
        src = self.out / 'frontend/src/mark.png'
        public = self.out / 'frontend/public/mark.png'
        public.parent.mkdir(exist_ok=True)
        src.write_bytes(png)
        public.write_bytes(png)
        good = {'passed': 4, 'total': 4, 'tests': {str(i): {'passed': True} for i in range(4)}, 'exit': 0}
        state = Tools(self.out, self.spec, self.tree, good, lambda: 1000)
        self.assertIn('binary file', state.read_file('frontend/src/mark.png'))
        self.assertIn('frontend/src/App.tsx', state.search('Router'))
        fixed = 'frontend/src/lib/api.ts'
        restored = state.shell('cp frontend/src/mark.png ' + fixed + '; mv frontend/public/mark.png frontend/public/moved.png; '
            'cp frontend/src/mark.png frontend/src/pages/HomePage.tsx; printf broken > frontend/src/mark.png')
        self.assertIn('expected UTF-8 source text', restored)
        self.assertEqual((self.out / fixed).read_text(), state.fixed[fixed])
        self.assertTrue(state.dirty)
        failed = {**good, 'passed': 0, 'tests': {str(i): {'passed': False} for i in range(4)}, 'exit': 1}
        with patch.object(acceptance, 'run', return_value=failed):
            state.run_tests()
        self.assertEqual((src.read_bytes(), public.read_bytes()), (png, png))
        self.assertFalse((public.parent / 'moved.png').exists())

    def test_shell_invalidates_test_reuse_even_for_changes_outside_src(self):
        known = {'passed': 1, 'total': 1, 'tests': {'x': {'passed': True}}, 'exit': 0}
        state = Tools(self.out, self.spec, self.tree, known, lambda: 1000)
        with patch.object(acceptance, 'run', return_value=known) as runner:
            state.shell('mkdir -p frontend/public; touch frontend/public/icon.svg')
            state.run_tests()
            self.assertTrue(runner.call_args.args[4])  # Vite copies public assets during the build
            self.assertIn('Reused full suite', state.run_tests())
            runner.assert_called_once()

    def test_shell_build_readiness_requires_stable_sources_and_no_fixed_restoration(self):
        for changed in ('none', 'source', 'undone', 'fixed', 'failed', 'unproven', 'mode', 'link'):
            with self.subTest(changed=changed):
                state = Tools(self.out, self.spec, self.tree, {'passed':0, 'total':0, 'tests':{}}, lambda: 1000)
                def command(*args):
                    if changed == 'source':
                        (self.out / 'frontend/src/pages/HomePage.tsx').write_text('export default function Home() { return <p>Ready</p> }')
                    if changed == 'undone':
                        (self.out / 'frontend/src/pages/HomePage.tsx').write_text('export default function Home() { window.dispatchEvent(new Event("probe")); return <p /> }')
                    if changed == 'fixed':
                        (self.out / 'frontend/src/lib/api.ts').write_text('// modified during build')
                    if changed == 'mode':
                        (self.out / 'frontend/src/style.css').chmod(0o755)
                    if changed == 'link':
                        alias = self.out / 'frontend/public/alias.css'
                        alias.parent.mkdir(parents=True, exist_ok=True)
                        alias.symlink_to('../src/style.css')
                    return 'exit 1\nfailed' if changed == 'failed' else 'exit 0\nbuilt'
                with patch('arcgen.agent_tools.shell.run', side_effect=command):
                    state.shell('npm run build' if changed != 'unproven' else 'npm run build; echo done')
                self.assertEqual(state._shell_built_revision, state.revision if changed == 'none' else None)
                self.assertEqual((self.out / 'frontend/src/lib/api.ts').read_text(), state.fixed['frontend/src/lib/api.ts'])
                with patch('arcgen.agent_tools.shell.run', return_value='exit 0\n'):
                    state.shell('ls')
                self.assertIsNone(state._shell_built_revision)

    def test_shell_changes_to_compiler_files_are_restored_and_app_changes_dirty_the_tested_state(self):
        state = Tools(self.out, self.spec, self.tree, {'passed': 0, 'total': 0, 'tests': {}}, lambda: 1000)
        api = (self.out / 'frontend/src/lib/api.ts').read_text()
        result = state.shell('echo "// edited" >> frontend/src/lib/api.ts; echo "export {};" > frontend/src/pages/New.tsx')
        self.assertIn('Restored compiler-owned files the command changed: frontend/src/lib/api.ts', result)
        self.assertEqual((self.out / 'frontend/src/lib/api.ts').read_text(), api)
        self.assertTrue(state.dirty)
        state.dirty = False
        self.assertNotIn('Restored', state.shell('ls frontend/src'))
        self.assertFalse(state.dirty)

    def test_files_a_command_writes_get_the_checks_write_file_applies(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if os.getenv('ARC_NODE_TESTS') == '1' and modules:
            (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        state = Tools(self.out, self.spec, self.tree, {'passed': 0, 'total': 0, 'tests': {}}, lambda: 1000)
        form = 'export default function A() { return <form onSubmit={() => navigate("/")}><input /></form>; }'
        (self.out / 'a.tsx').write_text(form)
        result = state.shell('mv a.tsx frontend/src/pages/APage.tsx')
        page = (self.out / 'frontend/src/pages/APage.tsx').read_text()
        if (self.out / 'node_modules/typescript').is_dir():
            self.assertIn('<form noValidate', page)
            self.assertIn('import { navigate } from "../lib/router";', page)
            self.assertIn('APage.tsx: normalised', result)
        else:
            self.assertEqual(page, form)  # No parser yet; Vite later supplies the form defaults.
            self.assertNotIn('APage.tsx: normalised', result)
        (self.out / 'b.tsx').write_text('export default function B() { document.querySelector("x"); return null; }')
        result = state.shell('mv b.tsx frontend/src/pages/BPage.tsx; cp frontend/src/pages/HomePage.tsx h.tsx; '
            'printf "export default (" > frontend/src/pages/HomePage.tsx')
        self.assertFalse((self.out / 'frontend/src/pages/BPage.tsx').exists())
        self.assertIn('BPage.tsx: change undone', result)
        if (self.out / 'node_modules/.bin/esbuild').exists():
            self.assertIn('HomePage.tsx: does not parse', result)

    def test_declared_pairs_are_checked_anywhere_in_the_app(self):
        tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'Fixture', '"Sign in"(role=button). "Help"(role=link).', None)})
        evidence = [{'file': 'frontend/src/components/Layout.tsx', 'line': 3, 'tag': 'a', 'role': 'link', 'names': ['Sign in']},
            {'file': 'frontend/src/pages/HelpPage.tsx', 'line': 9, 'tag': 'a', 'role': 'link', 'names': ['Help']}]
        result = contract.evaluate_free(tree, evidence)
        self.assertEqual((result['counts']['present'], result['counts']['wrong_role']), (1, 1))
        self.assertIn('"Sign in" must have role=button; frontend/src/components/Layout.tsx:3 <a> role=link',
            result['problems']['app'][0])

    def test_source_example_requires_the_same_role_template_and_requirement(self):
        tree = Tree('R', {
            'R': Requirement('R', 'Records', '"Row {key} total"(role=region). "Row A total"(role=region). '
                '"Row <key> extra total"(role=region). "Row <key> total"(role=region).', None),
            'S': Requirement('S', 'Search', '"Row B total"(role=region).', 'R')})
        def statuses(prefix='Row ', suffix=' total', role='region', names=()):
            item = {'file':'a.tsx', 'line':2, 'tag':'section', 'role':role, 'names':names,
                    'dynamic':True, 'name_templates':[[prefix, suffix]]}
            return contract.evaluate_free(tree, [item])['statuses']
        self.assertEqual(statuses()['R:2'], 'unverified')
        self.assertEqual(statuses()['R:3'], 'missing')
        self.assertEqual(statuses()['R:4'], 'unverified')
        self.assertEqual(statuses()['S:1'], 'missing')
        self.assertEqual(statuses(prefix='row ')['R:2'], 'missing')
        self.assertEqual(statuses(suffix='')['R:2'], 'missing')
        self.assertEqual(statuses(role='button')['R:2'], 'missing')
        self.assertEqual(statuses(role='button', names=['Row A total'])['R:2'], 'wrong_role')
        self.assertEqual(statuses(names=['Row A total'])['R:2'], 'present')

    def test_build_session_gets_the_free_prompt_the_shell_and_names_unfinished_starters(self):
        tools_seen = []

        def complete(messages, label, json_mode, cap, tools, **kwargs):
            tools_seen.append([tool['function']['name'] for tool in tools])
            return script.pop(0)
        script = [calls(('shell', {'command': 'echo built'})), calls(('finish', {'summary': 'early'})),
            calls(('finish', {'summary': 'again'}))] + [calls(('finish', {'summary': 'x'}))] * 3
        with patch.object(llm, '_complete', side_effect=complete):
            session = agent.build(self.out, self.spec, self.tree, {}, lambda: 10000)
        system, user = session['messages'][0]['content'], session['messages'][1]['content']
        self.assertTrue(system.startswith('You are the only engineer on this full-stack TypeScript web application: you design'))
        self.assertIn('Shell (the shell tool)', system)
        self.assertIn('Read the exit code', system)
        self.assertNotIn('Global spec', system)
        self.assertNotIn('widget', system.lower().replace("layout's side widgets", '').replace('pages and widgets', ''))
        self.assertIn(requirements.render(self.tree), user)
        self.assertIn('shell', tools_seen[0])
        self.assertTrue(any('exit 0\nbuilt' in str(m.get('content')) for m in session['messages']))
        nudge = next(m['content'] for m in session['messages'] if m['role'] == 'user' and 'still placeholders' in m['content'])
        self.assertLess(nudge.index('Layout.tsx'), nudge.index('App.tsx'))
        self.assertEqual(session['hooks'].get('placeholders_left'), 3)  # the stop gate, reported per hook


if __name__ == '__main__':
    unittest.main()
