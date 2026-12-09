"""Fixture compatibility must never rewrite literal application text."""

from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from threading import Thread
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_drafts, browser_check, checks, free_scaffold, llm
from arcgen.requirements import Requirement, Tree


HEADER = "import {test,expect} from '../harness/acceptance_fixture.cjs';\n"
DISPLAY = "import {container} from '../harness/acceptance_fixture.cjs'; test('Run: clean')"


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for fixture binding checks')
class ContainerRootTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        shutil.copytree(free_scaffold.TEMPLATE, self.out, dirs_exist_ok=True)
        if modules := os.getenv('ARC_TEST_APP_MODULES'):
            (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        else:
            code, message = checks.npm_install(self.out, waits=())
            self.assertEqual(code, 0, message)
        acceptance.setup(self.out)
        if harness := os.getenv('ARC_TEST_HARNESS'):
            for name in ('node_modules', 'browsers'):
                (self.out / '.arcgen/harness' / name).symlink_to(Path(harness).resolve() / name)
        else:
            self.assertTrue(browser_check.install(self.out)['ok'])
        self.addCleanup(lambda: acceptance.SUITES.pop(str(self.out.resolve()), None))
        self.addCleanup(lambda: acceptance.REPORTS.pop(str(self.out.resolve()), None))

    def normalize(self, text, inherited=()):
        return acceptance_drafts.container_root(self.out, text, None, inherited)

    def test_data_comments_keys_and_existing_local_roots_stay_exact(self):
        text = HEADER + '''// test('Example', async ({container}) => {})
const example = "import {container} from '../harness/acceptance_fixture.cjs'";
const other = `import {test} from '../harness/acceptance_fixture.cjs'`;
test('LOCAL reads', async ({page}) => {
  const container = page.getByRole('heading');
  await expect(container).toHaveText(example);
});
test('DATA reads', async ({page}) => {
  const record = {container: example};
  container: for (let i=0; i<1; i++) { break container; }
  await expect(page.getByRole('heading')).toHaveText(record.container);
});
test('KEY reads', async ({browserName}) => {
  const container = browserName;
  const {container: shown} = JSON.parse('{}');
  await expect(shown).toBe(container);
});
'''
        self.assertEqual(self.normalize(text), text)
        with TemporaryDirectory() as directory:
            self.assertEqual(acceptance_drafts.container_root(Path(directory), text, None), text)
        self.assertEqual(self.normalize(text + 'test('), text + 'test(')

    def test_destructured_roots_aliases_and_free_reads_keep_their_scope(self):
        text = HEADER + '''async function open(page, container) { await expect(container.getByRole('heading')).toBeVisible(); }
test('BOUND reads', async ({page,container}) => { await open(page,container); });
test('OWN reads', async ({page}) => { const container = page.getByRole('heading'); await expect(container).toBeVisible(); });
test('FREE reads', async ({page:p}) => { await test.step('read', async () => { await expect(container.getByRole('heading')).toBeVisible(); }); });
'''
        expected = text.replace('{page,container}', '{page,page: container}').replace(
            "async ({page:p}) => {", "async ({page:p}) => { const container = p;")
        self.assertEqual(self.normalize(text), expected)
        body = "verify('INHERITED reads',async({container})=>{await expect(container.getByRole('heading')).toBeVisible();});"
        self.assertEqual(self.normalize(body), body)
        self.assertEqual(self.normalize(body, ('verify',)), body.replace('{container}', '{page: container}'))
        shorthand = HEADER + "test('OBJECT reads',async({browserName})=>{const __arcPage = 'kept'; const value={container};});"
        result = self.normalize(shorthand)
        self.assertIn('{page: __arcPage2, browserName}', result)
        self.assertIn('const container = __arcPage2;', result)
        self.assertIn("const __arcPage = 'kept'; const value={container};", result)

    def test_shared_types_helpers_writes_and_unclear_callbacks_are_not_rebound(self):
        imported = HEADER + "import {container} from '../harness/acceptance_fixture.cjs';\n"
        for body in [
            "function read(){return container.getByRole('heading');} test('C reads',async({page})=>{await expect(read()).toBeVisible();});",
            "type Root = typeof container; test('C reads',async({page})=>{await expect(container.getByRole('heading')).toBeVisible();});",
            "export {container as root}; test('C reads',async({page})=>{await expect(container.getByRole('heading')).toBeVisible();});",
            "test('C reads',async({page})=>{await withFreshSession(page,async fresh=>{await expect(container.getByRole('heading')).toBeVisible();});});",
            "test('C reads',async({page})=>{container=page; await expect(container).toBeVisible();});",
            "test('C reads',async function*({page}){await expect(container.getByRole('heading')).toBeVisible();});",
        ]:
            with self.subTest(body=body):
                self.assertEqual(self.normalize(imported + body), imported + body)
        for body in [
            "test('C reads',async({page})=>{({container}={container:page}); await expect(container).toBeVisible();});",
            "test('C reads',async({page})=>{([...container]=[page]); await expect(container).toBeVisible();});",
            "test('C reads',async({page})=>{({...container}={page}); await expect(container).toBeVisible();});",
            "test('C reads',async({page})=>{(container as any)=page; await expect(container).toBeVisible();});",
            "test('C reads',async({page})=>{container! = page; await expect(container).toBeVisible();});",
            "test('C reads',async({page})=>{for(container of [page]) {} await expect(container).toBeVisible();});",
            "test('C reads',async({container=missing})=>{await expect(container).toBeVisible();});",
            "test('C reads',async({container,...rest})=>{await expect(container).toBeVisible();});",
            "test('C reads',async({['container']:root})=>{await expect(root).toBeVisible();});",
            "test('C reads',async({page})=>expect(container.getByRole('heading')).toBeVisible());",
            "test('C reads',async({page})=>{await expect(container).toBeVisible(); const read=()=>container;});",
        ]:
            with self.subTest(body=body):
                self.assertEqual(self.normalize(HEADER + body), HEADER + body)

    def test_real_suite_repairs_only_fixture_bindings_and_preserves_display_assertions(self):
        forms = [
            ('BOUND', '{page,container}', 'page', "container.getByRole('heading')", ''),
            ('ALIASED', '{page:active,container:scope}', 'active', "scope.getByRole('heading')", ''),
            ('IMPORTED', '{page:active}', 'active', "root.getByRole('heading')", ''),
            ('FREE', '{page}', 'page', "container.getByRole('heading')", ''),
            ('OWN', '{page}', 'page', 'container', "const container=page.getByRole('heading');"),
            ('LITERAL', '{page}', 'page', "page.getByRole('heading')", ''),
        ]
        draft = HEADER + "import {container as root} from '../harness/acceptance_fixture.cjs';\n"
        for sid, fields, page, locator, setup in forms:
            draft += (f"test('{sid} reads example',async({fields})=>{{await {page}.goto('/'); {setup}"
                f"await expect({locator}).toHaveText({json.dumps(DISPLAY)}); }});\n// end-test {sid}\n")
        tree = Tree('R', {'R': Requirement('R', 'Examples', 'The heading displays ' + DISPLAY, None,
            scenarios=[{'id': row[0]} for row in forms])})
        def respond(*args, **kwargs):
            return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=draft))
        with patch.object(llm, '_complete', side_effect=respond):
            report = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda: {'ok': True}), workers=1)
        self.assertEqual((report['scenarios'], report['listed']), (6, 6), report)
        files = dict(acceptance.suite(self.out))
        saved = '\n'.join(files.values())
        self.assertEqual(saved.count(json.dumps(DISPLAY)), 6)
        # These two original declarations require no compatibility repair at all.
        for sid in ('OWN', 'LITERAL'):
            declaration = draft[draft.index("test('" + sid):].split('// end-test ' + sid)[0]
            self.assertIn(declaration, saved)
        with acceptance.on_disk(self.out, files):
            paths = [str(p) for p in (self.out / '.arcgen/e2e').glob('*.spec.ts')]
            code, message = checks.run(['node', 'node_modules/typescript/bin/tsc', '--noEmit', '--skipLibCheck',
                '--target', 'ES2022', '--module', 'Node16', '--lib', 'ES2022', *paths], self.out, timeout=30)
            self.assertEqual(code, 0, message)
        display = [DISPLAY]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.end_headers()
                self.wfile.write(('<h1>' + escape(display[0]) + '</h1>').encode())
        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as http:
            Thread(target=http.serve_forever, daemon=True).start()
            try:
                config = self.out / '.arcgen/harness/acceptance.config.cjs'
                config.write_text(config.read_text().replace('expect:{timeout:3000}', 'expect:{timeout:150}'))
                for correct in (True, False):
                    display[0] = DISPLAY if correct else DISPLAY.replace('{container}', '{  }')
                    with acceptance.on_disk(self.out, files):
                        result = acceptance._report(self.out, 'container-' + str(correct), [],
                            SimpleNamespace(log_tail=lambda: ''),
                            {'ARC_TEST_URL': f'http://127.0.0.1:{http.server_port}'}, time.monotonic() + 60)
                    self.assertEqual((result['total'], result['passed']), (6, 6 if correct else 0), result)
                    if not correct:
                        self.assertTrue(all('toHaveText' in message for message in result['errors'].values()))
            finally:
                http.shutdown()

    def test_recovery_keeps_raw_marks_and_inherits_only_the_verified_fixture(self):
        tree = Tree('R', {'R': Requirement('R', 'Examples', 'The heading displays ' + DISPLAY, None,
            scenarios=[{'id': 'A'}, {'id': 'B'}])})
        def body(sid, fields):
            return (f"test('{sid} reads',async({fields})=>{{await expect(container.getByRole('heading'))"
                f".toHaveText({json.dumps(DISPLAY)});}});\n// end-test {sid}\n")
        for interrupted in (False, True):
            with self.subTest(interrupted=interrupted):
                calls = []
                def respond(messages, label, **kwargs):
                    calls.append(label)
                    if len(calls) == 1:
                        prefix = HEADER + '// end-test A\n' + body('A', '{container}')
                        if interrupted:
                            error = llm.CapacityError('interrupted root fixture draft')
                            error.partial = prefix + "test('B cut"
                            raise error
                        text = prefix
                    else:
                        self.assertIn("['B']", messages[1]['content'])
                        text = (HEADER if interrupted else '') + body('B', '{page:active}')
                    return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=text))
                with patch.object(llm, '_complete', side_effect=respond):
                    report = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda: {'ok': True}), workers=1)
                self.assertEqual((report['listed'], len(calls)), (2, 2), report)
                saved = '\n'.join(acceptance.suite(self.out).values())
                self.assertEqual(saved.count(json.dumps(DISPLAY)), 2)
                self.assertIn('{page: container}', saved)
                self.assertIn('const container = active;', saved)
                self.assertEqual(report['groups']['R']['recovered' if interrupted else 'reused'], ['A'])
