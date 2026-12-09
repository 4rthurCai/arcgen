"""Title repair preserves source identities and every assertion's literal data."""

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


HEADER = "import {test, expect} from '../harness/acceptance_fixture.cjs';\n"
DISPLAY = "test('Run: clean')"


def declaration(sid, title=None):
    return (f"test({json.dumps((title or sid) + ' reads example')}, async ({{page}}) => {{\n"
        "  await page.goto('/');\n"
        f"  await expect(page.getByRole('heading')).toHaveText({json.dumps(DISPLAY)});\n"
        f"}});\n// end-test {sid}\n")


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for parser/listing/browser checks')
class AcceptanceTitlesTest(unittest.TestCase):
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

    def normalize(self, text, ids, assigned=None, inherited=()):
        return acceptance_drafts.test_titles(self.out, text, ids, ids if assigned is None else assigned,
            None, inherited)

    def test_only_fixture_declaration_titles_change(self):
        text = """import {test as scenario, expect} from '../harness/acceptance_fixture.cjs';
// test('CASE: data in comment', callback)
const example = "test('CASE: data in a string')";
const template = `test('CASE: data in a template')`;
function helper(test) { test('CASE: custom function data', () => {}); }
scenario.describe('CASE: group description', () => {
  scenario('CASE: reads a heading: then returns', async ({page}) => {
    await expect(page.getByRole('heading')).toHaveText("test('Run: clean')");
    await scenario.step('CASE: source step', async () => {});
  });
});
"""
        expected = text.replace("scenario('CASE: reads", "scenario('CASE reads")
        self.assertEqual(self.normalize(text, ['CASE']), expected)
        # A body-only retry inherits a verified import, but a local binding wins.
        body = declaration('CASE', 'CASE:')
        self.assertEqual(self.normalize(body, ['CASE']), body)
        self.assertEqual(self.normalize(body, ['CASE'], inherited=('test',)), declaration('CASE'))
        custom = 'function test(title, callback) {}\n' + body
        self.assertEqual(self.normalize(custom, ['CASE'], inherited=('test',)), custom)

    def test_source_punctuation_has_priority_and_ambiguity_stays_unmodified(self):
        text = HEADER + ''.join(declaration(sid) for sid in ('CASE:', 'CASE.', 'CASE:.', 'OTHER:'))
        ids = ['CASE', 'CASE:', 'CASE.', 'OTHER']
        expected = text.replace('"OTHER: reads', '"OTHER reads')
        self.assertEqual(self.normalize(text, ids), expected)
        self.assertEqual(self.normalize(text, ids, assigned=['CASE']), text)
        # The raw token is escaped; do not apply decoded offsets to its source bytes.
        escaped = HEADER + declaration('CASE:').replace('CASE:', r'CASE\x3a', 1)
        self.assertEqual(self.normalize(escaped, ['CASE']), escaped)
        self.assertEqual(self.normalize(HEADER + 'test("CASE: cut', ['CASE']), HEADER + 'test("CASE: cut')

    def test_parser_unavailable_never_falls_back_to_whole_file_rewriting(self):
        text = HEADER + declaration('CASE:', 'CASE:')
        with TemporaryDirectory() as directory:
            self.assertEqual(acceptance_drafts.test_titles(Path(directory), text, ['CASE'], ['CASE'], None), text)

    def test_split_requires_a_fixture_binding_including_inherited_aliases(self):
        body = declaration('CASE').replace('test(', 'verify(', 1)
        header = HEADER.replace('test,', 'test as verify,')
        parts = acceptance_drafts.split(self.out, header + body)
        self.assertEqual(list(parts['bodies']), ['CASE'])
        self.assertEqual(parts['checked'], ['CASE'])
        self.assertIsNone(acceptance_drafts.split(self.out, body))
        self.assertEqual(list(acceptance_drafts.split(self.out, body, ('verify',))['bodies']), ['CASE'])
        for source in ('function verify(title, callback) {}\n' + body,
                       "import type {test as verify} from '../harness/acceptance_fixture.cjs';\n" + body):
            self.assertIsNone(acceptance_drafts.split(self.out, source, ('verify',)))

    def generate(self, ids, respond):
        tree = Tree('R', {'R': Requirement('R', 'Examples', 'The heading displays ' + DISPLAY, None,
            scenarios=[{'id': sid} for sid in ids])})
        with patch.object(llm, '_complete', side_effect=respond):
            result = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda: {'ok': True}), workers=1)
        self.assertEqual((result['listed'], result['scenarios']), (len(ids), len(ids)), result)
        with acceptance.on_disk(self.out, dict(acceptance.suite(self.out))):
            target = self.out / 'final-list.json'
            code, message = acceptance.command(self.out, ['--list'], target)
            self.assertEqual(code, 0, message)
            self.assertCountEqual([s['title'].split(' ', 1)[0]
                for s in acceptance.specs(json.loads(target.read_text()))], ids)
        return result, '\n'.join(acceptance.suite(self.out).values())

    def response(self, text):
        return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=text))

    def test_final_suite_preserves_legal_ids_and_rejects_corrupted_display(self):
        ids = ['PLAIN', 'LEGAL:', 'EXTRA']
        draft = HEADER + ''.join(declaration(sid, 'EXTRA:' if sid == 'EXTRA' else sid) for sid in ids)
        _, saved = self.generate(ids, lambda *a, **kw: self.response(draft))
        # The existing container/import repair formats the import separately.
        self.assertEqual(saved.split('\n', 1)[1].strip(),
            draft.split('\n', 1)[1].replace('"EXTRA: reads', '"EXTRA reads').strip())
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
                    display[0] = DISPLAY if correct else DISPLAY.replace('Run:', 'Run')
                    with acceptance.on_disk(self.out, dict(acceptance.suite(self.out))):
                        report = acceptance._report(self.out, 'display-' + str(correct), [],
                            SimpleNamespace(log_tail=lambda: ''),
                            {'ARC_TEST_URL': f'http://127.0.0.1:{http.server_port}'}, time.monotonic() + 60)
                    self.assertEqual((report['total'], report['passed']), (3, 3 if correct else 0), report)
                    if not correct:
                        self.assertTrue(all('toHaveText' in error for error in report['errors'].values()))
            finally:
                http.shutdown()

    def test_partial_prefix_and_body_only_repair_use_the_same_title_rules(self):
        for interrupted, alias in ((False, 'test'), (True, 'test'), (False, 'verify'), (True, 'verify')):
            with self.subTest(interrupted=interrupted, alias=alias):
                calls = []
                header = HEADER if alias == 'test' else HEADER.replace('test,', 'test as verify,')
                def respond(messages, label, **options):
                    calls.append(label)
                    if len(calls) == 1:
                        prefix = header + '// end-test A\n' + declaration('A', 'A:').replace('test(', alias + '(', 1)
                        if interrupted:
                            error = llm.CapacityError('interrupted neutral author')
                            error.partial = prefix + 'test("B unfinished'
                            raise error
                        return self.response(prefix)
                    self.assertIn("['B']", messages[1]['content'])
                    body = declaration('B', 'B:').replace('test(', alias + '(', 1)
                    return self.response(header + body if interrupted else body)
                result, saved = self.generate(['A', 'B'], respond)
                self.assertEqual(len(calls), 2)
                self.assertEqual(saved.count(json.dumps(DISPLAY)), 2)
                self.assertIn('"A reads example"', saved)
                self.assertIn('"B reads example"', saved)
                if interrupted:
                    self.assertEqual(result['groups']['R']['recovered'], ['A'])
                    self.assertNotIn('unfinished', saved)
                else:
                    self.assertEqual(result['groups']['R']['reused'], ['A'])
