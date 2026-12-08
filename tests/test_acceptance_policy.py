"""Keep literal source wording while rejecting actual non-UI author operations."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_drafts, acceptance_policy, llm
from arcgen.requirements import Requirement, Tree


HEADER = "import {test, expect} from '../harness/acceptance_fixture.cjs';\n"
GOOD = """test('A shows fetch(url) help', async ({page}) => {
  // Do not use page.evaluate, test.skip or require('fs') here.
  await expect(page.getByText('Use fetch(url) to read the public example.', {exact:true})).toBeVisible();
});
"""
BAD = """test('B peeks', async ({page}) => {
  await page.evaluate(() => 1);
});
"""


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for TypeScript controls')
class AcceptancePolicyTest(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory(prefix='arc-author-policy-')
        self.addCleanup(self.directory.cleanup)
        self.out = Path(self.directory.name)
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules or not (Path(modules) / 'typescript').is_dir():
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())

    def findings(self, text):
        return acceptance_policy.findings(self.out, text)

    def test_literals_comments_regex_and_template_text_are_not_calls(self):
        text = HEADER + r"""
const words = `test.skip and page.request and eval('sample')`;
const matcher = /fetch\(url\)/;
const samples = {caption: "import('sample')", note: 'page.waitForTimeout'};
""" + GOOD
        self.assertEqual(self.findings(text), [])

    def test_calls_property_references_aliases_and_interpolations_still_reject(self):
        snippets = [
            'await fetch("/api");', 'await import("node:fs");', 'require("node:fs");',
            '(eval as any)("sample");', 'new Function("return fetch(\'/api\')")();',
            'setTimeout("fetch(\'/api\')", 10);', 'globalThis["eval"]("sample");',
            'const leak = page.evaluate;', 'page["evaluate"](() => 1);',
            'await page?.request.get("/api");', 'await page.waitForTimeout(10);',
            'page.setTimeout(100);', 'const literal = `${await page.evaluate(() => 1)}`;',
            'run["skip"]();', 'run.only("limited", () => {});', 'test.fixme();',
            'const build = Function;', 'const download = fetch;', 'const execute = eval;',
            'adapter.fetch("/api");', 'adapter.eval("sample");', 'adapter.require("sample");',
            'fixture.test.fail("failure", () => {});', 'run.describe.only("limited", () => {});',
            'const skip = run["describe"]["skip"];',
        ]
        text = HEADER + "import {test as run} from '../harness/acceptance_fixture.cjs';\n" + \
            "import * as fixture from '../harness/acceptance_fixture.cjs';\n" + \
            "test('A \U0001f5c2 checks', async ({page}) => {\n" + '\n'.join(snippets) + '\n});'
        findings = self.findings(text)
        for snippet in snippets:
            with self.subTest(snippet=snippet):
                start = text.index(snippet)
                self.assertTrue(any(start <= hit['start'] < start + len(snippet) for hit in findings), findings)

    def test_top_level_recovery_keeps_literal_wording_and_rejects_shared_code(self):
        text = HEADER + GOOD + BAD
        kept, removed = acceptance.without_bypasses(text, violations=self.findings(text))
        self.assertEqual(removed, ['B'])
        self.assertEqual(kept, HEADER + GOOD)
        self.assertEqual(self.findings(kept), [])
        shared = HEADER + 'const inspect = p => p.evaluate(() => 1);\n' + GOOD + BAD
        self.assertIsNone(acceptance.without_bypasses(shared, violations=self.findings(shared)))

    def test_grouped_recovery_uses_original_positions_and_shared_setup(self):
        text = HEADER + "test.describe('Fetch examples', () => {\n" + GOOD + BAD + '\n});\n'
        rejected = []
        kept, removed = acceptance_drafts.without_grouped_bypasses(
            self.out, text, {'A', 'B'}, self.findings, {},
            on_reject=lambda sid, stage, reason: rejected.append((sid, stage, reason)))
        self.assertEqual(removed, ['B'])
        self.assertIn(GOOD, kept)
        self.assertEqual(self.findings(kept), [])
        self.assertEqual({(sid, stage) for sid, stage, _ in rejected},
            {('B', 'author_policy'), ('B', 'source_assertion')})
        shared = text.replace(GOOD, 'test.beforeEach(async ({page}) => { await page.evaluate(() => 1); });\n' + GOOD)
        self.assertIsNone(acceptance_drafts.without_grouped_bypasses(
            self.out, shared, {'A', 'B'}, self.findings, {}))

    def test_parse_failure_is_rejected_and_missing_parser_keeps_the_old_check(self):
        with self.assertRaisesRegex(ValueError, 'Could not parse'):
            self.findings(HEADER + "test('A broken', async ({page}) => {")
        with TemporaryDirectory() as missing:
            self.assertTrue(acceptance_policy.findings(Path(missing), HEADER + BAD))
            # The fallback remains conservative about literal text; it is not AST proof.
            self.assertTrue(acceptance_policy.findings(Path(missing), HEADER + GOOD))

    def test_author_recovery_retains_literal_sibling_and_retries_only_real_violation(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        if not harness:
            self.skipTest('provide cached ARC_TEST_HARNESS for real listing')
        acceptance.setup(self.out)
        for name in ('node_modules', 'browsers'):
            (self.out / '.arcgen/harness' / name).symlink_to(Path(harness).resolve() / name)
        tree = Tree('R', {'R': Requirement('R', 'Help', 'Display the public help text.', None,
            scenarios=[{'id': sid} for sid in ('A', 'B')])})
        corrected = BAD.replace('await page.evaluate(() => 1);', "await expect(page.getByRole('heading')).toBeVisible();")
        responses = iter([HEADER + GOOD + BAD, HEADER + corrected])
        def response(*args, **kwargs):
            return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=next(responses)))
        with patch.object(llm, '_complete', side_effect=response) as writer:
            report = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda:{'ok': True}), workers=1)
        self.assertEqual(report['listed'], 2, report)
        self.assertEqual(writer.call_count, 2)
        self.assertEqual(report['groups']['R']['retried'], ['B'])
        adopted = '\n'.join(acceptance.suite(self.out).values())
        self.assertIn(GOOD, adopted)
        self.assertEqual(self.findings(adopted), [])


if __name__ == '__main__':
    unittest.main()
