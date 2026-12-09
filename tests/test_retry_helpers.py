"""A scoped author correction can use documented helpers without changing kept tests."""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_drafts, llm
from arcgen.requirements import Requirement, Tree


HEADER = "import {test, expect} from '../harness/acceptance_fixture.cjs';\n"


def declaration(sid, action, step=None):
    return (f"test('{sid} instrument', async ({{page}}) => {{\n"
        f"  await test.step('{step or 'CHECK-' + sid}', async () => {{\n"
        f"    await page.goto('/');\n    {action}\n  }});\n}});\n// end-test {sid}\n")


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript and Playwright')
class RetryHelpersTest(unittest.TestCase):
    def setUp(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached application and harness dependencies')
        temp = TemporaryDirectory(prefix='arc-retry-helpers-')
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        acceptance.setup(self.out)
        for name in ('node_modules', 'browsers'):
            (self.out / '.arcgen/harness' / name).symlink_to(Path(harness).resolve() / name)
        self.addCleanup(lambda: acceptance.SUITES.pop(str(self.out.resolve()), None))
        self.addCleanup(lambda: acceptance.REPORTS.pop(str(self.out.resolve()), None))
        self.tree = Tree('R', {'R': Requirement('R', 'Instrument', '', None, scenarios=[
            {'id': sid, 'steps': [{'id': 'CHECK-' + sid, 'Given': 'The instrument page is available.',
                'When': 'Read the instrument heading.' if sid == 'A' else 'Choose Survey in the Mode combobox.',
                'Then': 'The Instrument heading is visible.' if sid == 'A' else 'Mode displays Survey.'}]}
            for sid in ('A', 'B')])})

    def generate(self, *, missing=False, escaped=False, invalid=False, prelude=''):
        extra = (r'const \u0063hooseOptionByLabel = () => "local value";' + '\n'
            + r'declare const \u0065xpectSelectedLabel: unknown;' + '\n') if escaped else ''
        action = "await expect(page.getByRole('heading', {name:'Instrument', exact:true})).toBeVisible();"
        if escaped:
            action += (r' await expect(\u0063hooseOptionByLabel()).toBe("local value");'
                + r' await expect(typeof \u0065xpectSelectedLabel).toBe("undefined");')
        kept = declaration('A', action)
        first = prelude + HEADER + extra + kept + ('' if missing else declaration('B', action, 'CHECK-BB'))
        choose = 'chooseOptionByLabel2' if escaped else 'chooseOptionByLabel'
        selected = 'expectSelectedLabel2' if escaped else 'expectSelectedLabel'
        field = "page.getByRole('combobox', {name:'Mode',exact:true})"
        corrected = declaration('B', (f"await {field}.selectOption({{label:'Survey'}});" if invalid else
            f"await {choose}({field}, 'Survey');") + f" await {selected}({field}, 'Survey');")
        bindings = ('chooseOptionByLabel as ' + choose + ', expectSelectedLabel as ' + selected
                    if escaped else 'chooseOptionByLabel, expectSelectedLabel')
        imported = 'import {' + bindings + "} from '../harness/acceptance_fixture.cjs';\n"
        calls = []
        def reply(messages, label, **options):
            calls.append((messages, label))
            if len(calls) == 1:
                text = first
            else:
                self.assertIn('.repair #', label)
                self.assertIn("scenario IDs: ['B']", messages[1]['content'])
                text = imported + corrected
            return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=text))
        with patch.object(llm, '_complete', side_effect=reply):
            report = acceptance.generate(self.tree, self.out, SimpleNamespace(result=lambda: {'ok': True}), workers=1)
        self.assertEqual(len(calls), 2)
        emitted, = acceptance.suite(self.out).values()
        self.assertTrue(emitted.startswith(prelude + HEADER + extra))
        self.assertIn(kept, emitted)
        self.assertEqual(report['groups']['R']['reused'], ['A'])
        if escaped:
            self.assertIn(extra, emitted)
            self.assertIn('available binding chooseOptionByLabel2', calls[1][0][1]['content'])
        for unrelated in ('pasteExternalText', 'expectCopiedText', 'withFreshSession', 'readDownloadBytes'):
            self.assertNotIn('import {' + unrelated, emitted)
        self.assertEqual(report['listed'], 1 if invalid else 2, report)
        if invalid:
            self.assertEqual(report['unlisted'], ['B'])
            self.assertNotIn('.selectOption', emitted)
        else:
            self.assertIn(corrected.strip(), emitted)
            with acceptance.on_disk(self.out, acceptance.suite(self.out)):
                target = self.out / 'final-list.json'
                code, message = acceptance.command(self.out, ['--list'], target)
                self.assertEqual(code, 0, message)
                self.assertEqual([s['title'] for s in acceptance.specs(json.loads(target.read_text()))],
                                 ['A instrument', 'B instrument'])

    def test_other_author_errors_do_not_remove_helper_availability(self):
        for missing, invalid in ((True, False), (False, False), (False, True)):
            with self.subTest(missing=missing, invalid=invalid):
                self.generate(missing=missing, invalid=invalid)

    def test_escaped_local_and_free_names_keep_their_runtime_binding(self):
        self.generate(escaped=True)
        class Page(BaseHTTPRequestHandler):
            def do_GET(self):
                body = b'<h1>Instrument</h1><select aria-label="Mode"><option>Idle</option><option>Survey</option></select>'
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *args):
                pass
        with ThreadingHTTPServer(('127.0.0.1', 0), Page) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                env = {'ARC_TEST_URL': f'http://127.0.0.1:{server.server_port}'}
                with acceptance.on_disk(self.out, acceptance.suite(self.out)):
                    result = acceptance._report(self.out, 'helpers', [], SimpleNamespace(log_tail=lambda: ''),
                        env, time.monotonic() + 45)
                self.assertEqual((result['passed'], result['total']), (2, 2), result)
            finally:
                server.shutdown()
                worker.join(timeout=5)

    def test_leading_shebang_directive_and_reference_keep_their_positions(self):
        self.generate(prelude='#!/usr/bin/env node\n'
            '/// <reference path="../harness/browser_types.d.ts" />\n"use strict";\n')

    def test_identifier_inventory_uses_decoded_names_and_preserves_existing_aliases(self):
        source = (HEADER + "import {expectAcrossReload as reloadCheck} from '../harness/acceptance_fixture.cjs';\n"
            + r'const \u0063hooseOptionByLabel = "local";' + '\n'
            + declaration('A', r'const x = typeof \u0063hooseOptionByLabel2; '
                          + "await expect(page.getByRole('heading')).toBeVisible();"))
        parts = acceptance_drafts.split(self.out, source)
        retry = acceptance_drafts.ScopedRetry(parts, parts['bodies'].copy(), ['B'], ValueError('missing B'))
        self.assertEqual(retry.fixture_helper('chooseOptionByLabel'), 'chooseOptionByLabel3')
        self.assertEqual(retry.fixture_helper('chooseOptionByLabel'), 'chooseOptionByLabel3')
        self.assertEqual(retry.fixture_helper('expectAcrossReload'), 'reloadCheck')
        self.assertTrue(parts['header'].startswith(source[:source.index("test('A ")]))


if __name__ == '__main__':
    unittest.main()
