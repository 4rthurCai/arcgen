"""Interop policy follows source execution, not displayed examples or stored data."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import checks, codegen, files, free_scaffold, lint, scaffold
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree


PAGE = 'frontend/src/pages/HomePage.tsx'
TREE = Tree('ROOT', {'ROOT': Requirement('ROOT', 'Code guide', '', None)})
DISPLAY = '''const example = `document.querySelector(".row")`;
const pattern = /MutationObserver|dispatchEvent/;
// new CustomEvent('example')
export default function HomePage() {
  return <main><h1>Code guide</h1>
    <pre aria-label="Literal example">{example}</pre>
    <p aria-label="API help">The MutationObserver API records changes.</p>
    <p aria-label="Expression help">{`Use ${'document.querySelector()'} for a query.`}</p>
    <p aria-label="Tagged help">{String.raw`new CustomEvent("sample")`}</p>
    <p title="dispatchEvent()">Native listeners remain available.</p>
    <code aria-label="Pattern">{pattern.source}</code>
  </main>;
}
'''


class InteropFallbackTest(unittest.TestCase):
    def test_non_source_data_is_not_javascript_with_or_without_a_parser(self):
        with TemporaryDirectory() as directory:
            app = Path(directory)
            tools = Tools(app, dict(scaffold.EMPTY_SPEC, free=True), TREE, {}, lambda: 1000)
            for path, text in {
                'frontend/public/guide.txt': 'MutationObserver and document.querySelector()\n',
                'backend/src/db/tables/schema.sql': 'CREATE TABLE topics (MutationObserver TEXT);\n',
                'backend/src/db/tables/seed.json': '[{"MutationObserver": "document.querySelector()"}]\n',
            }.items():
                with self.subTest(path=path):
                    tools.write_file(path, text)
                    self.assertEqual((app / path).read_text(), text)
                    self.assertEqual(lint.interop_problems(text, path), [])
                    self.assertEqual(lint.interop_problems(text, path, app), [])

    def test_missing_or_failed_parser_retains_the_existing_conservative_policy(self):
        source = 'export const text = `MutationObserver`; document.querySelector("p");'
        with TemporaryDirectory() as directory:
            app = Path(directory)
            expected = lint.interop_problems(source, PAGE)
            self.assertEqual(len(expected), 2)
            self.assertEqual(lint.interop_problems(source, PAGE, app), expected)
            (app / 'node_modules/typescript').mkdir(parents=True)
            for result in [(1, 'unavailable'), (0, 'null'), (0, '{invalid'), (0, '{}')]:
                with self.subTest(result=result), patch.object(checks, 'run', return_value=result):
                    self.assertEqual(lint.interop_problems(source, PAGE, app), expected)


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached Node and Chromium')
class InteropSourceTest(unittest.TestCase):
    def setUp(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        temporary = TemporaryDirectory(prefix='arc-interop-source-')
        self.addCleanup(temporary.cleanup)
        self.app = Path(temporary.name)
        (self.app / 'node_modules').symlink_to(Path(modules).resolve())
        self.spec = free_scaffold.spec(TREE)
        self.tools = Tools(self.app, self.spec, TREE, {}, lambda: 1000)

    def collector(self):
        module = {'id': 'home', 'pages': [{'component': 'HomePage', 'route': '/'}]}
        return codegen._Collector(self.spec, module, self.app, required_paths=[PAGE])

    def test_writers_and_final_review_preserve_literal_examples(self):
        self.assertNotIn('does not parse', self.tools.write_file(PAGE, DISPLAY))
        self.assertEqual((self.app / PAGE).read_text(), DISPLAY)
        self.assertEqual(self.collector()(files.format_blocks({PAGE: DISPLAY})), [PAGE])
        self.assertEqual((self.app / PAGE).read_text(), DISPLAY)
        self.assertEqual(lint.interop_files(self.app), {})

    def test_interpolations_callbacks_and_real_calls_are_still_rejected(self):
        cases = [
            'document.querySelector(".row")',
            'document /* ordinary comment */ . querySelectorAll(".row")',
            'new CustomEvent("sample")',
            'window.dispatchEvent(new Event("sample"))',
            'new MutationObserver(() => {})',
            '`document.querySelector() ${document.querySelector(".row")}`',
            '`MutationObserver ${`dispatchEvent ${document.querySelector(".row")}`}`',
            '<button onClick={() => document.querySelector(".row")}>Guide</button>',
            '<p {...{title: String(document.querySelector(".row"))}}>Guide</p>',
            '(/MutationObserver/).test("example"); document.querySelector(".row")',
        ]
        self.tools.write_file(PAGE, DISPLAY)
        for statement in cases:
            with self.subTest(statement=statement):
                source = 'export function check() { ' + statement + '; }'
                notes = lint.interop_problems(source, PAGE, self.app)
                self.assertEqual(len(notes), 1, notes)
                with self.assertRaisesRegex(ValueError, 'forbidden cross-module primitive'):
                    self.tools.write_file(PAGE, source)
                with self.assertRaisesRegex(ValueError, 'forbidden cross-module primitive'):
                    self.collector()(files.format_blocks({PAGE: source}))
                self.assertEqual((self.app / PAGE).read_text(), DISPLAY)

    def test_only_actual_lines_are_reported_among_comment_looking_data(self):
        source = ('export const help = `😀 // MutationObserver\r\n'
                  ' /* document.querySelector() */ ${\r\n'
                  ' document.querySelector("p")\r\n'
                  ' } MutationObserver`;\r\n'
                  'export const view = <p>// MutationObserver {\r\n'
                  ' document.querySelector("p")\r\n'
                  '}</p>;\r\n')
        notes = lint.interop_problems(source, PAGE, self.app)
        self.assertEqual([note.split(':')[1] for note in notes], ['3', '6'], notes)
        malformed = source + '\nfunction incomplete( {'
        self.assertEqual(lint.interop_problems(malformed, PAGE, self.app), lint.interop_problems(malformed, PAGE))
        for suffix in ('.ts', '.js', '.mts', '.cts', '.mjs', '.cjs'):
            self.assertEqual(len(lint.interop_problems('document.querySelector("p")', 'module' + suffix, self.app)), 1)

    def test_shell_preserves_examples_and_undoes_real_operations(self):
        old = 'export default function HomePage() { return <main>Old guide</main>; }\n'
        self.tools.write_file(PAGE, old)
        (self.app / 'guide.tsx').write_text(DISPLAY)
        self.assertNotIn('change undone', self.tools.shell('cp guide.tsx frontend/src/pages/HomePage.tsx'))
        self.assertEqual((self.app / PAGE).read_text(), DISPLAY)
        bad = 'export default function HomePage() { document.querySelector("main"); return <main>Guide</main>; }'
        (self.app / 'guide.tsx').write_text(bad)
        self.assertIn('change undone', self.tools.shell('cp guide.tsx frontend/src/pages/HomePage.tsx'))
        self.assertEqual((self.app / PAGE).read_text(), DISPLAY)

    def test_source_extensions_have_the_same_write_collect_and_final_policy(self):
        module = {'id': 'home', 'pages': []}
        for suffix in sorted(lint.INTEROP_SUFFIXES):
            with self.subTest(suffix=suffix):
                path = 'frontend/src/components/home/example' + suffix
                valid = 'export const help = `MutationObserver`;\n'
                invalid = 'export const found = document.querySelector("main");\n'
                self.tools.write_file(path, valid)
                collector = codegen._Collector(self.spec, module, self.app, required_paths=[path])
                collector(files.format_blocks({path: valid}))
                with self.assertRaisesRegex(ValueError, 'forbidden cross-module primitive'):
                    self.tools.write_file(path, invalid)
                with self.assertRaisesRegex(ValueError, 'forbidden cross-module primitive'):
                    collector(files.format_blocks({path: invalid}))
                self.assertEqual((self.app / path).read_text(), valid)
                (self.app / path).write_text(invalid)
                self.assertEqual(list(lint.interop_files(self.app)), [path])
                self.tools.write_file(path, valid)

    def test_deployed_app_renders_original_examples_and_serves_data(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        if not harness:
            self.skipTest('provide cached ARC_TEST_HARNESS')
        shutil.copytree(free_scaffold.TEMPLATE, self.app, dirs_exist_ok=True)
        scaffold.write(self.app, self.spec)
        self.tools = Tools(self.app, self.spec, TREE, {}, lambda: 1000)
        self.tools.write_file(PAGE, DISPLAY)
        guide = 'MutationObserver and document.querySelector()\n'
        self.tools.write_file('frontend/public/guide.txt', guide)
        self.tools.write_file('backend/src/db/tables/schema.sql',
            'CREATE TABLE topics (id INTEGER PRIMARY KEY, MutationObserver TEXT);\n')
        self.tools.write_file('backend/src/db/tables/seed.json', json.dumps([
            {'table': 'topics', 'rows': [{'id': 1, 'MutationObserver': 'API documentation'}], 'hash': []}]))
        self.assertEqual(checks.typecheck(self.app), {})
        status, output = checks.build(self.app)
        self.assertEqual(status, 0, output)
        with checks.Server(self.app, 'interop-source') as server:
            self.assertTrue(server.start(15), server.log_tail())
            probe = subprocess.run(['node', str((Path(__file__).parent / 'fixtures/interop/probe.cjs').resolve()),
                server.url, str(Path(harness).resolve())], cwd=self.app,
                capture_output=True, text=True, timeout=40)
            self.assertEqual(probe.returncode, 0, probe.stdout + probe.stderr)
        self.assertEqual((self.app / PAGE).read_text(), DISPLAY)
