"""Check measurement controls; these hand-written drafts do not measure a model."""

import os
import unittest
from unittest.mock import patch

from arcgen import acceptance
from scripts import operation_probe as probe


HEADER = """import {test,expect,chooseOptionByLabel} from '../harness/acceptance_fixture.cjs';
async function open(page, title) {
  await page.goto('/');
  await page.getByRole('link',{name:title,exact:true}).click();
  await expect(page.getByRole('heading',{name:title,exact:true})).toBeVisible();
}
async function value(page, region, product, price) {
  const stock = page.getByRole('region',{name:region,exact:true}).getByRole('list',{name:'Stock',exact:true});
  await expect(stock.getByRole('listitem',{name:product,exact:true})).toHaveText(product+' price '+price,{useInnerText:true});
}
"""
CASES = {
    'APPLY': ('Apply revision', 'Apply', 'Applied R-17 to South', """
    await value(page,'South','Cedar',7);
    await value(page,'South','Maple',9);
    await value(page,'North','Cedar',17);
    await value(page,'North','Maple',19);"""),
    'REPLACE': ('Replace inventory', 'Replace', 'Replaced', """
    await value(page,'Destination','Cedar',7);
    const stock = page.getByRole('region',{name:'Destination',exact:true}).getByRole('list',{name:'Stock',exact:true});
    await expect(stock.getByRole('listitem')).toHaveCount(1);
    await expect(stock.getByRole('listitem',{name:'Maple',exact:true})).toHaveCount(0);"""),
    'REQUEST': ('Request publication', 'Request', 'Pending approval', """
    await value(page,'Live','Cedar',3);
    await value(page,'Live','Maple',9);"""),
}


def draft(check_data):
    body = HEADER
    for sid, (title, action, status, checks) in CASES.items():
        choose = ("await chooseOptionByLabel(page.getByRole('combobox',{name:'Revision',exact:true}),'R-17');"
            "await chooseOptionByLabel(page.getByRole('combobox',{name:'Destination',exact:true}),'South');"
            if sid == 'APPLY' else '')
        body += f"""test('{sid} source outcomes', async ({{page}}) => {{
  await test.step('ACTION', async () => {{
    await open(page,'{title}');
    {choose}
    await page.getByRole('button',{{name:'{action}',exact:true}}).click();
    await expect(page.getByRole('status')).toHaveText('{status}');
  }});
  await test.step('READBACK', async () => {{
    await page.reload();
    await expect(page.getByRole('status')).toHaveText('{status}');
    {checks if check_data else ''}
  }});
}});
"""
    return body


class OperationSourceTest(unittest.TestCase):
    def test_all_operations_share_one_author_unit_with_parent_context(self):
        tree = probe.source_tree()
        groups = acceptance.units(tree)
        self.assertEqual(len(groups), 1)
        self.assertEqual([s['id'] for rid in groups[0][1] for s in tree.nodes[rid].scenarios], list(CASES))
        for rid in CASES:
            self.assertEqual(tree.lineage(rid), ['R', 'OPERATIONS', rid])


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached Chromium')
class OperationProbeTest(unittest.TestCase):
    def setUp(self):
        self.harness = os.getenv('ARC_TEST_HARNESS')
        self.modules = os.getenv('ARC_TEST_APP_MODULES')
        if not self.harness or not self.modules:
            self.skipTest('provide cached ARC_TEST_HARNESS and ARC_TEST_APP_MODULES')

    def test_data_effects_are_specific_to_the_source_operation(self):
        weak = probe.replay(draft(False), self.harness, self.modules)
        self.assertTrue(weak['correct_variants_pass'], weak)
        self.assertTrue(all(row['passed'] is True for row in weak['controls'].values()), weak)
        self.assertFalse(weak['expected_scenario_failures_matched'])
        strong = probe.replay(draft(True), self.harness, self.modules)
        self.assertTrue(strong['control_outcomes_matched'], strong)
        self.assertTrue(strong['expected_scenario_failures_matched'], strong)
        for mode in probe.MODES:
            self.assertEqual(weak['controls'][mode]['server_sha256'], strong['controls'][mode]['server_sha256'])
        self.assertEqual(weak['source_sha256'], strong['source_sha256'])
        self.assertNotEqual(weak['draft_sha256'], strong['draft_sha256'])

    def test_missing_scenarios_or_infrastructure_are_not_detection(self):
        rows = {sid: {'passed':True} for sid in CASES}
        good = {'total':3,'passed':3,'exit':0,'tests':rows}
        for report in (
                {**good, 'tests':{**rows, 'OTHER':rows['REQUEST']}},
                {**good, 'tests':{'APPLY':rows['APPLY']}},
                {**good, 'tests':{**rows, 'REQUEST':{'passed':False}}, 'runner_error':'incomplete'}):
            with self.subTest(report=report), patch('scripts.acceptance_probe.acceptance.run',
                    side_effect=[good, good] + [report] * (len(probe.MODES)-2)):
                result = probe.replay(draft(True), self.harness, self.modules)
            self.assertFalse(result['expected_scenario_failures_matched'])
            self.assertFalse(result['control_outcomes_matched'])
            self.assertTrue(all(result['controls'][mode]['passed'] is None for mode in probe.MODES[2:]))


if __name__ == '__main__':
    unittest.main()
