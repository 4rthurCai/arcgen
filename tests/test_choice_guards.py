"""Native operations guarded by the same field's tag can retain adaptive UI tests."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_drafts, llm
from arcgen.requirements import Requirement, Tree


HEADER = "import {test, expect} from '../harness/acceptance_fixture.cjs';\n"
FIELD = "page.getByRole('combobox', {name:'Service', exact:true})"
GUARD = "await field.and(page.locator('select')).count()"
SELECT = "await field.selectOption({label:'Express'});"
POPUP = """await field.click();
const popup = await field.getAttribute('aria-controls');
await page.locator('[id="' + popup + '"]').getByRole('option', {name:'Express', exact:true}).click();"""


def case(sid, action):
    return (f"test('{sid} changes service', async ({{page}}) => {{\nconst field = {FIELD};\n"
        + action + "\nawait expect(page.getByRole('status')).toHaveText('Saved');\n});\n")


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached TypeScript and Playwright')
class ChoiceGuardTest(unittest.TestCase):
    def setUp(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached application and harness dependencies')
        temp = TemporaryDirectory(prefix='arc-choice-guard-')
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        acceptance.setup(self.out)
        for name in ('node_modules', 'browsers'):
            (self.out / '.arcgen/harness' / name).symlink_to(Path(harness).resolve() / name)
        self.addCleanup(acceptance.SUITES.pop, str(self.out.resolve()), None)
        self.addCleanup(acceptance.REPORTS.pop, str(self.out.resolve()), None)

    def test_same_field_native_guard_keeps_the_authored_choice_without_retry(self):
        source = HEADER + case('CHANGE', f'if ({GUARD}) {{ {SELECT} }} else {{ {POPUP} }}')
        tree = Tree('R', {'R': Requirement('R', 'Shipping', '', None, scenarios=[{'id':'CHANGE'}])})
        reply = SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=source))
        with patch.object(llm, '_complete', return_value=reply) as model:
            result = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda:{'ok':True}), workers=1)
        self.assertEqual(result['listed'], 1, result)
        model.assert_called_once()
        kept, = acceptance.suite(self.out).values()
        self.assertIn(source[len(HEADER):].strip(), kept)

    def test_native_evidence_is_specific_to_the_same_field_and_true_branch(self):
        accepted = {
            'truthy': f'if ({GUARD}) {{ {SELECT} }} else {{ {POPUP} }}',
            'positive': f'if (({GUARD}) > 0) {{ {SELECT} }} else {{ {POPUP} }}',
            'one': f'if (({GUARD}) === 1) {{ {SELECT} }} else {{ {POPUP} }}',
            'nonzero': f'if (({GUARD}) !== 0) {{ {SELECT} }} else {{ {POPUP} }}',
            'zero_else': f'if (({GUARD}) === 0) {{ {POPUP} }} else {{ {SELECT} }}',
            'negation_else': f'if (!({GUARD})) {{ {POPUP} }} else {{ {SELECT} }}',
            'alias': f'const held = field.describe("Chosen field"); const native = held.and(page.locator("select")); '
                f'if (await native.count()) {{ {SELECT} }} else {{ {POPUP} }}',
            'reversed_intersection': f'if (await page.locator("select").and(field).count()) {{ {SELECT} }} else {{ {POPUP} }}',
            'inside_helper': f'async function choose() {{ if ({GUARD}) {{ {SELECT} }} else {{ {POPUP} }} }} await choose();',
            'fixture_alternative': f'if ({GUARD}) {{ {SELECT} }} else {{ await selectLabel(field, "Express"); }}',
        }
        rejected = {
            'opposite': f'if ({GUARD}) {{ {POPUP} }} else {{ {SELECT} }}',
            'zero_then': f'if (({GUARD}) === 0) {{ {SELECT} }} else {{ {POPUP} }}',
            'nonnegative': f'if (({GUARD}) >= 0) {{ {SELECT} }} else {{ {POPUP} }}',
            'pending_count': f'if (field.and(page.locator("select")).count()) {{ {SELECT} }} else {{ {POPUP} }}',
            'child_options': f'if (await field.locator("option").count()) {{ {SELECT} }} else {{ {POPUP} }}',
            'child_select': f'if (await field.locator("select").count()) {{ {SELECT} }} else {{ {POPUP} }}',
            'global_select': f'if (await page.locator("select").count()) {{ {SELECT} }} else {{ {POPUP} }}',
            'wrong_tag': f'if ({GUARD.replace("select", "button")}) {{ {SELECT} }} else {{ {POPUP} }}',
            'other_field': f'const other = page.getByRole("combobox", {{name:"Backup"}}); '
                f'if ({GUARD.replace("field.", "other.")}) {{ {SELECT} }} else {{ {POPUP} }}',
            'outside_guard': f'if ({GUARD}) {{ await field.isVisible(); }} {SELECT}',
            'guard_on_caller': f'async function choose() {{ {SELECT} }} if ({GUARD}) await choose();',
            'swallowed_error': f'try {{ {SELECT} }} catch {{ {POPUP} }}',
            'always_true': f'if (true) {{ {SELECT} }} else {{ {POPUP} }}',
            'missing_else': f'if ({GUARD}) {{ {SELECT} }}',
            'empty_else': f'if ({GUARD}) {{ {SELECT} }} else {{}}',
            'conditional_else': f'if ({GUARD}) {{ {SELECT} }} else {{ if (await field.isVisible()) {{ {POPUP} }} }}',
            'wrong_opened_field': f'if ({GUARD}) {{ {SELECT} }} else {{ {POPUP.replace("await field.click()", "await page.getByRole('combobox', {name:'Backup'}).click()")} }}',
            'wrong_label': f'if ({GUARD}) {{ {SELECT} }} else {{ {POPUP.replace("Express", "Local")} }}',
            'no_open': f'if ({GUARD}) {{ {SELECT} }} else {{ {POPUP.replace("await field.click();", "")} }}',
            'nested_skip': f'if ({GUARD}) {{ if (await field.isVisible()) {{ {SELECT} }} }} else {{ {POPUP} }}',
            'cached_count': f'const count = {GUARD}; if (count) {{ {SELECT} }} else {{ {POPUP} }}',
            'cached_condition': f'const ready = ({GUARD}) > 0; if (ready) {{ {SELECT} }} else {{ {POPUP} }}',
            'guard_inside_catch': f'try {{ if ({GUARD}) {{ {SELECT} }} else {{ {POPUP} }} }} catch {{}}',
            'trial_open': f'if ({GUARD}) {{ {SELECT} }} else {{ {POPUP.replace("field.click()", "field.click({trial:true})")} }}',
            'trial_option': f'if ({GUARD}) {{ {SELECT} }} else {{ {POPUP.replace("exact:true}).click()", "exact:true}).click({trial:true})")} }}',
            'empty_native_loop': f'if ({GUARD}) {{ for (const item of []) {{ {SELECT} }} }} else {{ {POPUP} }}',
            'native_switch': f'if ({GUARD}) {{ switch (0) {{ case 1: {SELECT} }} }} else {{ {POPUP} }}',
            'prior_conditional': f'if ({GUARD}) {{ if (await field.isEnabled()) return; {SELECT} }} else {{ {POPUP} }}',
            'helper_wrong_label': f'if ({GUARD}) {{ {SELECT} }} else {{ await selectLabel(field, "Local"); }}',
            'helper_wrong_field': f'if ({GUARD}) {{ {SELECT} }} else {{ await selectLabel(page.getByRole("combobox", {{name:"Backup"}}), "Express"); }}',
            'helper_not_awaited': f'if ({GUARD}) {{ {SELECT} }} else {{ selectLabel(field, "Express"); }}',
            'helper_shadowed': f'const selectLabel = async () => {{}}; if ({GUARD}) {{ {SELECT} }} else {{ await selectLabel(field, "Express"); }}',
        }
        source = (HEADER + "import {chooseOptionByLabel as selectLabel} from '../harness/acceptance_fixture.cjs';\n"
            + ''.join(case(sid, action) for sid, action in (accepted | rejected).items()))
        self.assertEqual(acceptance_drafts.split(self.out, source)['labelSelections'], list(rejected))

    def test_one_guard_does_not_license_other_paths_or_later_operations(self):
        one = f'if ({GUARD}) {{ {SELECT} }} else {{ {POPUP} }}'
        source = HEADER + case('LATER', one + SELECT) + case('BOTH', f'if ({GUARD}) {{ {SELECT} }} else {{ {SELECT} }}')
        self.assertEqual(acceptance_drafts.split(self.out, source)['labelSelections'], ['LATER', 'BOTH'])

    def test_uncertain_fallback_gets_an_accurate_correction_and_keeps_its_assertions(self):
        original = case('CHANGE', f'if (await field.locator("option").count()) {{ {SELECT} }} else {{ {POPUP} }}')
        fixed = case('CHANGE', "await chooseOptionByLabel(field, 'Express');")
        replies = [SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=content))
            for content in (HEADER + original, HEADER.replace('test, expect', 'test, expect, chooseOptionByLabel') + fixed)]
        tree = Tree('R', {'R': Requirement('R', 'Shipping', '', None, scenarios=[{'id':'CHANGE'}])})
        with patch.object(llm, '_complete', side_effect=replies) as model:
            result = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda:{'ok':True}), workers=1)
        self.assertEqual(result['listed'], 1, result)
        self.assertEqual(model.call_count, 2)
        feedback = str(model.call_args_list[1])
        self.assertIn('popup fallback', feedback)
        self.assertIn('count of child options alone does not establish', feedback)
        self.assertNotIn('imposes native markup', feedback)
        kept, = acceptance.suite(self.out).values()
        self.assertIn("await expect(page.getByRole('status')).toHaveText('Saved');", kept)

    def test_real_choices_still_require_the_correct_data_and_exact_target(self):
        native = '<select aria-label="Service"><option value="local">Local</option><option value="rapid">Express</option></select>'
        popup = '''<button role="combobox" aria-label="Service" aria-controls="choices"
            aria-expanded="false" onclick="this.setAttribute('aria-expanded','true'); document.getElementById('choices').hidden=false">Local</button>
            <ul id="choices" role="listbox" hidden><li role="option" onclick="const field=document.querySelector('[aria-label=Service]');
                field.textContent='Express'; field.setAttribute('data-value','rapid'); document.getElementById('choices').hidden=true">Express</li></ul>'''
        distractor = '<section aria-label="Backup"><ul role="listbox"><li role="option">Express</li></ul></section>'
        source = HEADER
        variants = [('native', native, False, 'rapid'), ('popup', popup, False, 'rapid'),
            ('scoped', popup + distractor, False, 'rapid'), ('ambiguous', popup + distractor, True, 'rapid'),
            ('wrong_value', popup, False, 'different')]
        for sid, markup, unscoped, expected in variants:
            click = ("await field.click(); await page.getByRole('option', {name:'Express', exact:true}).click();"
                if unscoped else POPUP)
            source += (f"test('{sid} choice', async ({{page}}) => {{\nawait page.setContent({json.dumps(markup)});\n"
                + f"const field = {FIELD};\nif ({GUARD}) {{ {SELECT} }} else {{ {click} }}\n"
                + (f"await expect(field).toHaveValue('{expected}');" if sid == 'native'
                    else f"await expect(field).toHaveAttribute('data-value', '{expected}');") + '\n});\n')
        self.assertEqual(acceptance_drafts.split(self.out, source)['labelSelections'], [])
        with acceptance.on_disk(self.out, {'guarded-choices.spec.ts': source}):
            result = acceptance._report(self.out, 'guarded-choices', [], SimpleNamespace(log_tail=lambda:''), {}, time.monotonic()+45)
        self.assertEqual((result['passed'], result['total']), (3, 5), result)
        for sid in ('native', 'popup', 'scoped'):
            self.assertTrue(result['tests'][sid + ' choice']['passed'], result)
        for sid in ('ambiguous', 'wrong_value'):
            self.assertFalse(result['tests'][sid + ' choice']['passed'], result)
        ambiguous = result['tests']['ambiguous choice']
        self.assertIn('strict mode violation', result['errors'][ambiguous['error']])


if __name__ == '__main__':
    unittest.main()
