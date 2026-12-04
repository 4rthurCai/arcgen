"""Real-browser controls for the offline draft probe, not evidence of model adoption."""

import os
import unittest
from unittest.mock import patch

from scripts import acceptance_probe as probe


PREFIX = """import {test,expect} from '../harness/acceptance_fixture.cjs';
// This export comment is not an extra module import.
test('SAVE saved catalog', async ({page}) => {
  await test.step('PUBLISH', async () => {
    await page.goto('/');
    await page.getByRole('button',{name:'Publish prices',exact:true}).click();
    await expect(page.getByRole('status')).toHaveText('Published R-17');
  });
  await test.step('READBACK', async () => {
    await page.reload();
    await expect(page.getByRole('status')).toHaveText('Published R-17');
"""
SUFFIX = '\n  });\n});\n'
READBACK = """    const stock = page.getByRole('list',{name:'Stock',exact:true});
    await expect(stock.getByRole('listitem',{name:'Cedar',exact:true})).toHaveText('Cedar price 7', {useInnerText:true});
    await expect(stock.getByRole('listitem',{name:'Maple',exact:true})).toHaveText('Maple price 9', {useInnerText:true});
"""


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires existing cached Chromium')
class ProbeTest(unittest.TestCase):
    def test_runner_or_early_action_failures_do_not_count_as_readback_evidence(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not harness or not modules:
            self.skipTest('provide ARC_TEST_HARNESS and ARC_TEST_APP_MODULES')
        good = {'total': 1, 'passed': 1, 'exit': 0, 'tests': {'SAVE': {'passed': True}}}
        for infrastructure in (False, True):
            failure = {'passed': False, 'failed_operation': {
                'group': 'READBACK' if infrastructure else 'PUBLISH', 'operation': 'toHaveText'}}
            bad = {'total': 1, 'passed': 0, 'exit': 1, 'tests': {'SAVE': failure}}
            if infrastructure:
                bad['runner_error'] = 'Runner incomplete'
            with patch.object(probe.acceptance, 'run', side_effect=[good, good, bad, bad, bad]):
                report = probe.measure(PREFIX + SUFFIX, harness, modules)
            self.assertTrue(report['correct_variants_pass'])
            self.assertFalse(report['control_outcomes_matched'])
            self.assertEqual(report['failures_in_readback'], [])

    def test_strong_and_weak_drafts_have_different_detection(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not harness or not modules:
            self.skipTest('provide ARC_TEST_HARNESS and ARC_TEST_APP_MODULES')
        for invalid in ("import {readFileSync} from 'node:fs';\n" + PREFIX + SUFFIX,
                        PREFIX + "    await page.request.get('/api/health');" + SUFFIX):
            with self.assertRaisesRegex(ValueError, 'fixture-import and UI-only'):
                probe.measure(invalid, harness, modules)
        # These authored-by-hand controls validate measurement, not author behavior.
        weak = probe.measure(PREFIX + SUFFIX, harness, modules)
        self.assertTrue(weak['correct_variants_pass'], weak)
        self.assertEqual(weak['failures_in_readback'], [], weak)
        self.assertTrue(all(c['passed'] is True for c in weak['controls'].values()), weak)
        strong = probe.measure(PREFIX + READBACK + SUFFIX, harness, modules)
        self.assertTrue(strong['control_outcomes_matched'], strong)
        self.assertEqual(strong['failures_in_readback'], list(probe.MODES[2:]), strong)
        self.assertTrue(strong['assertion_review_required'])
        self.assertNotEqual(weak['draft_sha256'], strong['draft_sha256'])


if __name__ == '__main__':
    unittest.main()
