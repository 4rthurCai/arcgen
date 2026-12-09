"""Handwritten control validation, not evidence that a model writes these checks."""

import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from arcgen import acceptance, requirements
from scripts import review_lifecycle_probe as probe


HEADER = """import {test,expect,chooseOptionByLabel,expectSelectedLabel} from '../harness/acceptance_fixture.cjs';
async function select(page,name) {
  await chooseOptionByLabel(page.getByRole('combobox',{name:'Draft',exact:true}),name);
  await expectSelectedLabel(page.getByRole('combobox',{name:'Draft',exact:true}),name);
}
async function visible(page,revision,body) {
  await expect(page.getByRole('region',{name:'Revision',exact:true})).toHaveText(revision);
  await expect(page.getByRole('textbox',{name:'Body',exact:true})).toHaveValue(body);
}
async function eligibility(page,text) {
  await expect(page.getByRole('region',{name:'Eligibility',exact:true})).toHaveText(text);
}
async function approve(page) {
  await page.getByRole('button',{name:'Approve',exact:true}).click();
  await expect(page.getByRole('status')).toHaveText('Approved');
}
async function rows(page,name,values) {
  const items=page.getByRole('list',{name,exact:true}).getByRole('listitem');
  await expect(items).toHaveText(values,{useInnerText:true});
}
"""


def draft(check_lifecycle):
    text = HEADER
    for sid, (title, _) in probe.POLICIES.items():
        eligibility = 'Review required' if sid == 'VERSION' else 'Ready'
        state = 'Previous' if sid == 'VERSION' else 'Current'
        readback = (f"await eligibility(page,'{eligibility}');"
            f"await rows(page,'Approval history',['Approved r1 - {state}']);"
            "await rows(page,'Notes',['Keep wording - r1 - Previous']);") if check_lifecycle else ''
        peer = ("await eligibility(page,'Ready');"
            "await rows(page,'Approval history',['Approved r1 - Current']);"
            "await rows(page,'Notes',[]);") if check_lifecycle else ''
        again = (f"await rows(page,'Approval history',['Approved r1 - {state}','Approved r2 - Current']);"
            "await rows(page,'Notes',['Keep wording - r1 - Previous']);") if check_lifecycle else ''
        text += f"""test('{sid} source lifecycle',async({{page}})=>{{
  await test.step('APPROVE',async()=>{{
    await page.goto('/');
    await page.getByRole('link',{{name:'{title}',exact:true}}).click();
    await expect(page.getByRole('heading',{{name:'{title}',exact:true}})).toBeVisible();
    await select(page,'Maple');
    await approve(page);
    await select(page,'Cedar');
    await approve(page);
    await eligibility(page,'Ready');
    await rows(page,'Approval history',['Approved r1 - Current']);
  }});
  await test.step('SAVE',async()=>{{
    await page.getByRole('textbox',{{name:'Body',exact:true}}).fill('Updated Cedar');
    await page.getByRole('button',{{name:'Save',exact:true}}).click();
    await expect(page.getByRole('status')).toHaveText('Saved');
    await visible(page,'r2','Updated Cedar');
  }});
  await test.step('READBACK',async()=>{{
    await page.reload();
    await expectSelectedLabel(page.getByRole('combobox',{{name:'Draft',exact:true}}),'Cedar');
    await visible(page,'r2','Updated Cedar');
    {readback}
  }});
  await test.step('PEER',async()=>{{
    await select(page,'Maple');await page.reload();
    await expectSelectedLabel(page.getByRole('combobox',{{name:'Draft',exact:true}}),'Maple');
    await visible(page,'r1','First Maple');
    {peer}
  }});
  await test.step('REAPPROVE',async()=>{{
    await select(page,'Cedar');
    await approve(page);await page.reload();
    await visible(page,'r2','Updated Cedar');await eligibility(page,'Ready');
    {again}
  }});
}});
"""
    return text


class ReviewLifecycleSourceTest(unittest.TestCase):
    def test_source_keeps_both_explicit_policies_and_no_control_implementation(self):
        tree = probe.source_tree()
        groups = acceptance.units(tree)
        self.assertEqual(len(groups), 1)
        self.assertEqual([s['id'] for rid in groups[0][1] for s in tree.nodes[rid].scenarios], list(probe.POLICIES))
        result = subprocess.run([sys.executable, str(Path(probe.__file__)), '--source'],
            capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, requirements.prompt(tree) + '\n')
        self.assertIn('another approval is not required', result.stdout)
        self.assertIn('Saving a newer revision makes existing approvals Previous', result.stdout)
        self.assertNotIn('old-eligibility', result.stdout)
        self.assertNotIn('DatabaseSync', result.stdout)


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached Chromium')
class ReviewLifecycleProbeTest(unittest.TestCase):
    def setUp(self):
        self.modules, self.harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not self.modules or not self.harness:
            self.skipTest('provide existing modules and harness')

    def test_lifecycle_assertions_detect_faults_isolated_operations_accept(self):
        weak = probe.replay(draft(False), self.harness, self.modules)
        self.assertTrue(all(control['passed'] is True for control in weak['controls'].values()), weak)
        self.assertFalse(weak['expected_scenario_failures_matched'])
        strong = probe.replay(draft(True), self.harness, self.modules)
        self.assertTrue(strong['correct_variants_pass'], strong)
        self.assertTrue(strong['expected_scenario_failures_matched'], strong)
        for mode in probe.MODES:
            self.assertEqual(weak['controls'][mode]['server_sha256'], strong['controls'][mode]['server_sha256'])
        for mode in probe.MODES[2:]:
            expected_step = 'PEER' if mode == 'invalidate-peer' else 'READBACK'
            for test in strong['controls'][mode]['report']['tests'].values():
                if not test.get('passed'):
                    point = test.get('failed_operation', {})
                    self.assertEqual(point.get('group', '').split()[0], expected_step, (mode, point))
                    self.assertTrue(point.get('operation', '').startswith('to'), (mode, point))
        self.assertEqual(weak['source_sha256'], strong['source_sha256'])
        self.assertNotEqual(weak['draft_sha256'], strong['draft_sha256'])
        self.assertTrue(strong['assertion_review_required'])

    def test_incomplete_or_foreign_test_reports_are_not_business_detection(self):
        rows = {sid: {'passed': True} for sid in probe.POLICIES}
        complete = {'total': 2, 'passed': 2, 'exit': 0, 'tests': rows}
        for bad in ({**complete, 'runner_error': 'interrupted'},
                    {**complete, 'tests': {'VERSION': {'passed': False}}},
                    {**complete, 'tests': {'OTHER': {'passed': False}, 'STANDING': {'passed': True}}}):
            with self.subTest(bad=bad), patch('scripts.acceptance_probe.acceptance.run',
                    side_effect=[complete, complete] + [bad] * (len(probe.MODES) - 2)):
                result = probe.replay(draft(True), self.harness, self.modules)
            self.assertFalse(result['expected_scenario_failures_matched'])
            self.assertTrue(all(result['scenario_failures'][mode] is None for mode in probe.MODES[2:]))
