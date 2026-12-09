"""Keep test-author selection APIs independent of an unspecified renderer."""

import json
import os
from pathlib import Path
import shutil
import time
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_drafts, free_scaffold, llm
from arcgen.requirements import Requirement, Tree


HEADER = "import {test, expect} from '../harness/acceptance_fixture.cjs';\n"
FIELD = "page.getByRole('dialog', {name:'Shipping'}).getByRole('combobox', {name:'Service'})"


def case(sid, action):
    return (f"test('{sid} selection', async ({{page}}) => {{\n{action}\n"
            "await expect(page.getByRole('status')).toHaveText('Saved');\n});\n")


class HelperBindingTest(unittest.TestCase):
    def test_required_helper_preserves_import_aliases_and_local_bindings(self):
        for imports, header, names, expected in [
            ([], 'const chooseOptionByLabel = 1;', ['chooseOptionByLabel'], 'chooseOptionByLabel2'),
            ([['chooseOptionByLabel', 'choose']], '', ['choose'], 'choose'),
            ([], '// chooseOptionByLabel\nconst chooseOptionByLabel2 = 1;', ['chooseOptionByLabel2'], 'chooseOptionByLabel'),
        ]:
            original = {'imports': imports[:], 'header': header, 'bodies': {'A': 'await unchanged();'},
                        'identifiers': names[:]}
            error = acceptance_drafts.InvalidScenarios('label selection', ['B'],
                required_helpers=('chooseOptionByLabel',))
            retry = acceptance_drafts.ScopedRetry(original, {'A': 'await unchanged();'}, ['B'], error)
            self.assertEqual(retry.required_helpers, ('chooseOptionByLabel',))
            self.assertEqual(retry.fixture_helper('chooseOptionByLabel'), expected)
            self.assertEqual(retry.fixture_helper('chooseOptionByLabel'), expected)
            self.assertTrue(original['header'].startswith(header))
            self.assertEqual(original['bodies']['A'], 'await unchanged();')
            self.assertEqual(original['imports'].count(['chooseOptionByLabel', expected]), 1)

    def test_new_helper_does_not_guess_without_identifier_evidence(self):
        original = {'imports': [], 'header': '', 'bodies': {}}
        retry = acceptance_drafts.ScopedRetry(original, {}, ['A'], ValueError('invalid draft'))
        with self.assertRaisesRegex(ValueError, 'parsed identifier evidence'):
            retry.fixture_helper('chooseOptionByLabel')
        self.assertEqual(original, {'imports': [], 'header': '', 'bodies': {}})


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript and Playwright listing')
class ChoiceDraftTest(unittest.TestCase):
    def setUp(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached ARC_TEST_APP_MODULES and ARC_TEST_HARNESS')
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        shutil.copytree(free_scaffold.TEMPLATE, self.out, dirs_exist_ok=True)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        acceptance.setup(self.out)
        (self.out / '.arcgen/harness/node_modules').symlink_to(Path(harness).resolve() / 'node_modules')
        self.addCleanup(lambda: acceptance.SUITES.pop(str(self.out.resolve()), None))

    def test_only_known_named_single_choice_with_unused_label_operation_is_rejected(self):
        select = ".selectOption({label:'Express'})"
        positive = {
            'DIRECT': f'await {FIELD}{select};',
            'ALIAS': f'const dialog = page.getByRole("dialog", {{name:"Shipping"}}); '
                     'const first = dialog.getByRole("combobox", {name:"Service"}); '
                     'const field = first.describe("source field"); await field.selectOption({label:"Express"});',
            'SHORTHAND': f'const label="Express"; await {FIELD}.selectOption({{label}});',
            'QUOTED': f'await {FIELD}.selectOption({{"label":"Express"}});',
            'CLOSURE': f'async function pick() {{ await {FIELD}{select}; }} await pick();',
            'STEP': f'await test.step("Select service", async () => {{ await {FIELD}{select}; }});',
            'OTHER_NATIVE': 'await expect(page.getByRole("combobox",{name:"Other"})).toHaveJSProperty("tagName","SELECT"); '
                            f'await {FIELD}{select};',
            'NEGATED_NATIVE': f'await expect({FIELD}).not.toHaveJSProperty("tagName","SELECT"); await {FIELD}{select};',
            'UNREACHED_NATIVE': f'if(false) {{ await expect({FIELD}).toHaveJSProperty("tagName","SELECT"); }} '
                                f'await {FIELD}{select};',
            'UNUSED_NATIVE': f'async function unused() {{ await expect({FIELD}).toHaveJSProperty("tagName","SELECT"); }} '
                             f'await {FIELD}{select};',
        }
        negative = {
            'NATIVE_ASSERTION': f'await expect({FIELD}).toHaveJSProperty("tagName", "SELECT"); await {FIELD}{select};',
            'NATIVE_ALIAS': f'const native = {FIELD}; await expect(native).toHaveJSProperty("tagName", "SELECT"); '
                            f'await {FIELD}.describe("field"){select};',
            'VALUE': f'await {FIELD}.selectOption({{value:"rapid"}});',
            'INDEX': f'await {FIELD}.selectOption({{index:1}});',
            'MANY': f'await {FIELD}.selectOption([{{label:"Express"}}]);',
            'LISTBOX': f'await {FIELD.replace("combobox", "listbox")}{select};',
            'SECOND_ARG': f'await {FIELD}.selectOption({{label:"Express"}}, {{timeout:4000}});',
            'EXTRA_KEY': f'await {FIELD}.selectOption({{label:"Express", value:"rapid"}});',
            'DUP_KEY': f'await {FIELD}.selectOption({{label:"Express", label:"Local"}});',
            'SPREAD': f'await {FIELD}.selectOption({{...options, label:"Express"}});',
            'COMPUTED': f'await {FIELD}.selectOption({{["label"]:"Express"}});',
            'OPTIONS_VAR': f'const options={{label:"Express"}}; await {FIELD}.selectOption(options);',
            'ASSIGNED': f'const chosen = await {FIELD}{select};',
            'RETURNED': f'return await {FIELD}{select};',
            'EXPRESSION_BODY': f'const pick = async () => {FIELD}{select}; await pick();',
            'PROMISE_ALL': f'await Promise.all([{FIELD}{select}]);',
            'LET': f'let field = {FIELD}; await field{select};',
            'PARAM': f'async function pick(field) {{ await field{select}; }} await pick({FIELD});',
            'UNUSED': f'async function pick() {{ await {FIELD}{select}; }}',
            'FALSE': f'if(false) {{ await {FIELD}{select}; }}',
            'AFTER_RETURN': f'return; await {FIELD}{select};',
            'UNKNOWN_PAGE': f'const other = getPage(); await {FIELD.replace("page.", "other.")}{select};',
            'SHADOWED': f'const field = {FIELD}; {{ const field = custom; await field{select}; }}',
            'SHADOWED_PAGE': f'{{ const page = custom; await {FIELD}{select}; }}',
            'UNNAMED': "await page.getByRole('combobox').selectOption({label:'Express'});",
            'EMPTY_NAME': "await page.getByRole('combobox',{name:''}).selectOption({label:'Express'});",
            'UNDEFINED_NAME': "await page.getByRole('combobox',{name:undefined}).selectOption({label:'Express'});",
            'CUSTOM_METHOD': "const custom={getByRole(){return this;},selectOption(){}}; "
                             "await custom.getByRole('combobox',{name:'Service'}).selectOption({label:'Express'});",
            'NATIVE_SCOPE': f'await {FIELD}.and(page.locator("select")){select};',
            'GESTURES': f'await {FIELD}.click(); await page.getByRole("option",{{name:"Express"}}).click(); '
                        f'await {FIELD}.press("ArrowDown");',
        }
        draft = HEADER + '\n'.join(case(sid, action) for sid, action in (positive | negative).items())
        parts = acceptance_drafts.split(self.out, draft)
        self.assertEqual(parts['labelSelections'], list(positive))
        self.assertEqual(parts['header'] + ''.join(parts['bodies'].values()), draft.strip())
        # No source-only object method or shared parameter is guessed to be a Playwright field.
        shared = 'async function pick(field) { await field.selectOption({label:"Express"}); }\n'
        module = HEADER + shared + case('ONE', f'await pick({FIELD});') + case('TWO',
            f'await pick({FIELD.replace("combobox", "listbox")}); await pick({FIELD});')
        self.assertEqual(acceptance_drafts.split(self.out, module)['labelSelections'], [])

    def test_scoped_retry_retains_siblings_and_adds_a_usable_helper_import(self):
        tree = Tree('R', {'R': Requirement('R', 'Shipping', '', None,
            scenarios=[{'id': 'A'}, {'id': 'B'}, {'id': 'C'}])})
        bad = case('B', f'await {FIELD}.selectOption({{label:"Express"}});')
        good = {sid: case(sid, '') for sid in ('A', 'C')}
        for mode in ('new import', 'alias', 'collision', 'failed repair', 'capped'):
            calls = []
            preamble = HEADER
            binding = 'chooseOptionByLabel'
            if mode == 'alias':
                preamble += "import {chooseOptionByLabel as choose} from '../harness/acceptance_fixture.cjs';\n"
                binding = 'choose'
            elif mode == 'collision':
                preamble += 'const chooseOptionByLabel = "existing local";\n'
                binding = 'chooseOptionByLabel2'
            def author(system, assignment, label, validate, **options):
                calls.append(label)
                if label.endswith('.repair'):
                    self.assertIn(f'available binding {binding}', assignment)
                    self.assertIn('native markup', assignment)
                    if mode == 'failed repair':
                        raise llm.CapacityError('synthetic interrupted repair')
                    return validate(case('B', f'await {binding}({FIELD}, "Express");'))
                if mode == 'capped':
                    draft = preamble + good['A'] + '// end-test A\n' + bad + '// end-test B\n' + good['C'] + '// end-test C\n'
                    return options['parse_capped'](draft + "test('unfinished", True)
                return validate(preamble + good['A'] + bad + good['C'])
            with self.subTest(mode=mode), patch.object(llm, 'ask_text', side_effect=author):
                report = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda: {'ok': True}), workers=1)
                self.assertEqual(calls, ['acceptance:R', 'acceptance:R.repair'])
                self.assertEqual(report['listed'], 2 if mode == 'failed repair' else 3, report)
                self.assertEqual(report['groups']['R']['reused'], ['A', 'C'])
                emitted, = acceptance.suite(self.out).values()
                self.assertNotIn('.selectOption', emitted)
                for original in good.values():
                    self.assertIn(original, emitted)
                if mode == 'failed repair':
                    self.assertEqual(report['unlisted'], ['B'])
                else:
                    self.assertIn(f'await {binding}(', emitted)

    def test_native_contract_remains_stricter_than_label_selection(self):
        harness = Path(os.environ['ARC_TEST_HARNESS']).resolve()
        (self.out / '.arcgen/harness/browsers').symlink_to(harness / 'browsers')
        spec = """import {test,expect,chooseOptionByLabel,expectSelectedLabel} from '../harness/acceptance_fixture.cjs';
for (const scope of ['Native', 'Popup']) {
  for (const contract of ['ordinary', 'native']) {
    test(`${scope}-${contract}`, async ({page}) => {
      await page.setContent(`<section aria-label="Native"><select aria-label="Service">
        <option>Local</option><option value="rapid">Express</option></select></section>
        <section aria-label="Popup"><button role="combobox" aria-label="Service" aria-controls="choices"
          aria-expanded="false" onclick="this.setAttribute('aria-expanded','true');document.getElementById('choices').hidden=false">Local</button>
        <ul id="choices" role="listbox" hidden><li role="option" onclick="document.querySelector('[role=combobox]').textContent='Express'">Express</li></ul></section>`);
      const field = page.getByRole('region',{name:scope,exact:true}).getByRole('combobox',{name:'Service',exact:true});
      await chooseOptionByLabel(field, 'Express');
      await expectSelectedLabel(field, 'Express');
      if (contract === 'native') await expect(field).toHaveJSProperty('tagName','SELECT', {timeout:100});
    });
  }
}"""
        bindings = self.out / '.arcgen/harness/bindings.json'
        bindings.write_text(json.dumps({'areas': [['region', 'Native'], ['region', 'Popup']]}))
        with acceptance.on_disk(self.out, {'native-contract.spec.ts': spec}):
            result = acceptance._report(self.out, 'native-contract', [], SimpleNamespace(log_tail=lambda: ''),
                {'ARC_SOURCE_BINDINGS': str(bindings)}, time.monotonic() + 45)
        self.assertEqual((result['passed'], result['total']), (3, 4), result)
        failed = [sid for sid, row in result['tests'].items() if not row['passed']]
        self.assertEqual(failed, ['Popup-native'])
