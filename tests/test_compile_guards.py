"""Mechanical compile guards: lib import depth and per-module rollback of a worse compile repair."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import agent, forms, imports, llm, pipeline, scaffold


class LibImportTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if os.getenv('ARC_NODE_TESTS') == '1' and modules:
            (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        for path in ('frontend/src/lib/router.tsx', 'frontend/src/lib/api.ts', 'backend/src/lib/session.ts'):
            (self.out / path).parent.mkdir(parents=True, exist_ok=True)
            (self.out / path).write_text('export {};\n')

    def fix(self, path, body):
        if not (self.out / 'node_modules/typescript').is_dir():
            self.skipTest('uses the existing TypeScript parser')
        return imports.fix_lib_imports(path, body, self.out)

    def test_wrong_depth_is_corrected_on_both_sides(self):
        self.assertEqual(self.fix('frontend/src/pages/TagPage.tsx',
            'import { Link } from "../../lib/router";\nimport { api } from \'../../lib/api\';'),
            'import { Link } from "../lib/router";\nimport { api } from \'../lib/api\';')
        self.assertEqual(self.fix('frontend/src/components/tags/TagsWidget.tsx', 'import { api } from "../../../../lib/api";'),
            'import { api } from "../../lib/api";')
        self.assertEqual(self.fix('backend/src/routes/comments.ts', 'import { currentUser } from "../../lib/session";'),
            'import { currentUser } from "../lib/session.js";')

    def test_correct_unknown_and_non_lib_imports_are_untouched(self):
        for path, body in [
                ('frontend/src/pages/A.tsx', 'import { api } from "../lib/api.js";'),
                ('frontend/src/pages/A.tsx', 'import X from "../components/a/X";'),
                ('frontend/src/components/tags/TagsWidget.tsx', 'import { api } from "../lib/api";'),
                ('frontend/src/pages/A.tsx', 'import { y } from "../../lib/missing";'),
                ('backend/src/routes/a.ts', 'import { currentUser } from "../lib/session.js";'),
                ('frontend/src/styles.css', '@import "../../lib/api";')]:
            with self.subTest(body=body):
                self.assertEqual(self.fix(path, body), body)


    def test_used_but_unimported_lib_symbols_are_imported(self):
        if not (self.out / 'node_modules/typescript').is_dir():
            self.skipTest('uses the existing TypeScript parser')
        # Full ctrip 809c8f847104: ContactsPage rendered <Link> without importing it and crashed at runtime.
        body = ('import { useEffect } from "react";\nimport { api, useDataVersion } from "../lib/api";\n\n'
                'export default function A() {\n  const [x] = useState(0);\n  useEffect(() => navigate("/"), []);\n'
                '  return <Link to="/new">Add</Link>;\n}\n')
        fixed = imports.add_missing_lib_imports('frontend/src/pages/A.tsx', body, self.out)
        self.assertIn('import { useEffect, useState } from "react";', fixed)
        self.assertIn('import { Link, navigate } from "../lib/router";', fixed)
        self.assertEqual(fixed.count('lib/api'), 1)  # already imported names are not repeated
        self.assertEqual(imports.add_missing_lib_imports('frontend/src/pages/A.tsx', fixed, self.out), fixed)

    def test_existing_lib_import_is_extended_and_local_names_are_left_alone(self):
        if not (self.out / 'node_modules/typescript').is_dir():
            self.skipTest('uses the existing TypeScript parser')
        body = ('import { navigate } from "../../lib/router";\nimport type { Row } from "../../lib/types";\n'
                'function useSession() { return null; }\nconst x = obj.api(1);\n'
                'export default function W() { useSession(); return <Link to="/">Home</Link>; }\n')
        fixed = imports.add_missing_lib_imports('frontend/src/components/w/W.tsx', body, self.out)
        self.assertIn('import { navigate, Link } from "../../lib/router";', fixed)
        self.assertNotIn('lib/session', fixed)  # declared locally; and that lib file does not exist here
        self.assertNotIn('import { api }', fixed)  # a method call is not the lib function
        self.assertEqual(imports.add_missing_lib_imports('frontend/src/components/w/W.tsx', fixed, self.out), fixed)
        self.assertEqual(imports.add_missing_lib_imports('backend/src/routes/a.ts', body, self.out), body)


class CompileProgressTest(unittest.TestCase):
    def test_a_repair_that_adds_errors_is_undone(self):
        spec = {'modules': [{'id': 'a', 'pages': [{'route': '/', 'component': 'APage'}]},
                            {'id': 'b', 'pages': [{'route': '/b', 'component': 'BPage'}]}]}
        with TemporaryDirectory() as directory:
            out = Path(directory)
            for path in ('backend/src/routes/a.ts', 'backend/src/routes/b.ts'):
                (out / path).parent.mkdir(parents=True, exist_ok=True)
                (out / path).write_text('v1')

            def repair(spec, tree, descriptions, output, grouped, label):
                (output / 'backend/src/routes/a.ts').write_text('v2')
                (output / 'backend/src/routes/b.ts').write_text('fixed')
                (output / 'frontend/src/components/a').mkdir(parents=True)
                (output / 'frontend/src/components/a/New.tsx').write_text('new')

            rounds = [{'backend/src/routes/a.ts': ['a1', 'a2'], 'backend/src/routes/b.ts': ['b1']},
                      {'backend/src/routes/a.ts': ['a1', 'a2', 'a3']},
                      {'backend/src/routes/a.ts': ['a1', 'a2']}]
            with patch.object(pipeline.checks, 'typecheck', side_effect=rounds), \
                    patch.object(pipeline, '_repair_round', side_effect=repair), \
                    patch.object(pipeline, 'COMPILE_REPAIR_ROUNDS', 1), \
                    patch.object(pipeline, 'COMPILE_EXTRA_ROUNDS', 0), \
                    patch.object(pipeline, 'remaining', return_value=10_000):
                result = pipeline._compile(spec, None, {}, out)
            self.assertEqual(result['errors_per_round'], [3, 2])
            self.assertEqual(result['restored'], ['round 1: a'])
            self.assertEqual((out / 'backend/src/routes/a.ts').read_text(), 'v1')
            self.assertEqual((out / 'backend/src/routes/b.ts').read_text(), 'fixed')  # b improved: kept
            self.assertFalse((out / 'frontend/src/components/a/New.tsx').exists())


    def test_extra_rounds_only_while_the_count_falls(self):
        spec = {'modules': [{'id': 'a', 'pages': [{'route': '/', 'component': 'APage'}]}]}
        for counts, expected in (([4, 3, 1, 0], [4, 3, 1, 0]), ([4, 3, 3, 3], [4, 3, 3])):
            errors = [{'backend/src/routes/a.ts': [f'e{i}' for i in range(n)]} for n in counts]
            with TemporaryDirectory() as directory, self.subTest(counts=counts), \
                    patch.object(pipeline.checks, 'typecheck', side_effect=errors), \
                    patch.object(pipeline, '_repair_round'), \
                    patch.object(pipeline, 'COMPILE_REPAIR_ROUNDS', 1), \
                    patch.object(pipeline, 'COMPILE_EXTRA_ROUNDS', 2), \
                    patch.object(pipeline, 'remaining', return_value=10_000):
                result = pipeline._compile(spec, None, {}, Path(directory))
            self.assertEqual(result['errors_per_round'], expected)


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses the existing TypeScript parser')
class FormTest(unittest.TestCase):
    def setUp(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.out = Path(temporary.name)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())

    def test_native_validation_is_disabled_on_generated_forms(self):
        body = '<><form onSubmit={save}>\n<input required /></form><formula /></>'
        self.assertEqual(forms.add_no_validate('frontend/src/pages/LoginPage.tsx', body, self.out),
                         '<><form noValidate onSubmit={save}>\n<input required /></form><formula /></>')
        for path, text in (('frontend/src/pages/A.tsx', '<form noValidate/>'), ('backend/src/routes/a.ts', '<form>')):
            self.assertEqual(forms.add_no_validate(path, text, self.out), text)

    def test_password_inputs_get_the_textbox_role_sources_declare(self):
        body = ('<form noValidate><input id="p" type="password" onChange={(e) => set(e.target.value)} />\n'
                '<input type={shown ? "text" : "password"} value={v} />\n'
                '<input role="textbox" type="password" />\n<input type="email" onChange={(e) => a(e)} /></form>')
        result = forms.add_no_validate('frontend/src/pages/LoginPage.tsx', body, self.out)
        self.assertEqual(result.count('role="textbox"'), 3)
        self.assertIn('<input role="textbox" id="p" type="password"', result)
        self.assertIn('<input role="textbox" type={shown', result)
        self.assertIn('<input type="email"', result)
        self.assertEqual(forms.add_no_validate('frontend/src/pages/LoginPage.tsx', result, self.out), result)


class LocalCacheBudgetTest(unittest.TestCase):
    def test_unreported_prefix_cache_counts_only_when_enabled(self):
        import threading
        from types import SimpleNamespace
        from arcgen.requirements import Requirement, Tree

        def complete(messages, *args, **kwargs):
            llm.USAGE.add(SimpleNamespace(prompt_tokens=50_000, completion_tokens=0,
                prompt_cache_hit_tokens=reported), 1, label='agent:fixture')
            kwargs['completed_usage'].update(prompt_tokens=50_000, cached_prompt_tokens=reported)
            arguments = json.dumps({'path': 'frontend/src/page.tsx', 'offset': llm.thread_usage()['calls']})
            return type('Choice', (), {'message': type('M', (), {'model_dump': lambda self, **kw: {
                'role': 'assistant', 'content': '', 'tool_calls': [{'id': 'c', 'type': 'function',
                'function': {'name': 'read_file', 'arguments': arguments}}]}})()})()

        for enabled, reported, steps in ((False, None, 2), (True, None, 15), (True, 0, 2)):
            with TemporaryDirectory() as directory, self.subTest(enabled=enabled, reported=reported), \
                    patch.object(agent.config, 'ASSUME_PREFIX_CACHE', enabled), \
                    patch.object(llm, '_complete', side_effect=complete), \
                    patch.object(llm, 'USAGE', llm.Usage()), patch.object(llm, '_THREAD', threading.local()), \
                    patch.object(agent.requirements, 'render', return_value=''), patch('arcgen.log.record'):
                page = Path(directory) / 'frontend/src/page.tsx'
                page.parent.mkdir(parents=True)
                page.write_text('export default function Page() { return null; }')
                tree = Tree('A', {'A': Requirement('A', 'Workspace', '', None,
                    scenarios=[{'id': f'S-{i}', 'steps': []} for i in range(5)])})
                report = agent.run(Path(directory), scaffold.EMPTY_SPEC, tree, {'passed': 0, 'total': 1}, {}, lambda: 10_000)
            # A 5-scenario repair allows 0.135 CNY. A 50K prompt costs 0.10 uncached and 0.002 cached.
            self.assertEqual(report['steps'], steps)
            self.assertEqual(report['assumed_cached_tokens'], (steps - 1) * 50_000 if enabled and reported is None else 0)
            self.assertEqual(report['usage']['cached_prompt_tokens'], 0)

class SpecRetryTest(unittest.TestCase):
    def test_a_failed_spec_stage_gets_one_fresh_try(self):
        spec = {'modules': []}
        with patch.object(pipeline.specs, 'generate', side_effect=[llm.ModelError('cut off'), spec]) as generate, \
                patch.object(pipeline, 'remaining', return_value=10_000), patch.object(pipeline.time, 'sleep') as sleep, \
                patch('arcgen.log.record'):
            self.assertIs(pipeline._spec(None, 'source', 'shots'), spec)
        self.assertEqual(generate.call_count, 2)
        sleep.assert_called_once_with(pipeline.SPEC_PAUSE_SECONDS)
        with patch.object(pipeline.specs, 'generate', side_effect=llm.ModelError('cut off')), \
                patch.object(pipeline, 'remaining', return_value=100), self.assertRaises(llm.ModelError):
            pipeline._spec(None, 'source', 'shots')  # too little time left for another try


if __name__ == '__main__':
    unittest.main()
