"""Cross-module UI has a single file owner and an explicit host page."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arcgen import codegen, contract, requirements, scaffold, spec
from scripts.dry_scaffold import SAMPLE_SPEC


class WidgetTest(unittest.TestCase):
    def setUp(self):
        self.tree = requirements.load(Path(__file__).resolve().parents[1] / 'input')
        self.spec = deepcopy(SAMPLE_SPEC)
        self.widget = {'component': 'AccountActionsWidget', 'module': 'accounts',
            'purpose': 'Account controls on the public entry page', 'requirements': ['REQ-2']}
        self.spec['modules'][0]['pages'][0]['widgets'] = [self.widget]

    def test_validation_required_files_owner_and_null_stub(self):
        spec.validate(self.spec, self.tree)
        host, owner = self.spec['modules']
        path = 'frontend/src/components/accounts/AccountActionsWidget.tsx'
        self.assertIn(path, spec.module_files(owner, self.spec))
        self.assertNotIn(path, spec.module_files(host, self.spec))
        self.assertTrue(spec.owns(owner, path))
        self.assertFalse(spec.owns(host, path))
        with TemporaryDirectory() as directory:
            scaffold.write(Path(directory), self.spec)
            self.assertIn('return null', (Path(directory) / path).read_text())
        self.assertIs(codegen.owner_of(self.spec, path), owner)

    def test_rejects_bad_owner_requirement_name_and_duplicates(self):
        for changes, message in [({'module': 'absent'}, 'unknown module'),
                ({'requirements': ['REQ-1']}, 'does not belong'),
                ({'requirements': []}, 'must list'),
                ({'component': 'HomePage'}, 'unique PascalCase'),
                ({'component': 'lowercase'}, 'unique PascalCase')]:
            value = deepcopy(self.spec)
            value['modules'][0]['pages'][0]['widgets'][0].update(changes)
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                spec.validate(value, self.tree)
        self.spec['modules'][1]['pages'][0]['widgets'] = [deepcopy(self.widget)]
        with self.assertRaisesRegex(ValueError, 'unique PascalCase'):
            spec.validate(self.spec, self.tree)

    def test_prompt_informs_widget_owner_and_host(self):
        host, owner = self.spec['modules']
        owner_prompt = codegen._module_context(self.spec, owner, self.tree, {})
        host_prompt = codegen._module_context(self.spec, host, self.tree, {})
        self.assertIn('Implement AccountActionsWidget', owner_prompt)
        self.assertIn('HomePage at /', owner_prompt)
        self.assertIn('render <AccountActionsWidget />', host_prompt)
        self.assertIn('../components/accounts/AccountActionsWidget', host_prompt)

    def test_page_bindings_keep_original_names_and_inform_both_owners(self):
        self.tree.nodes['REQ-2'].text += '\n"Account action"(role=button)'
        self.spec['modules'][0]['pages'][0]['ui'] = {'REQ-2:1': 'accounts'}
        self.spec['modules'][1]['pages'][0]['ui'] = {'REQ-2:1': 'accounts'}
        spec.validate(self.spec, self.tree)
        for module in self.spec['modules']:
            prompt = codegen._module_context(self.spec, module, self.tree, {})
            self.assertIn('On HomePage (/): REQ-2:1 "Account action" (role=button)', prompt)
        self.spec['modules'][0]['pages'][0]['widgets'] = []
        with self.assertRaisesRegex(ValueError, 'needs a widget'):
            spec.validate(self.spec, self.tree)

    def test_widget_import_without_render_does_not_satisfy_host(self):
        missing = contract.evaluate(self.spec, self.tree, [])
        self.assertEqual(missing['counts']['missing_widgets'], 1)
        self.assertIn('home', missing['problems'])
        present = contract.evaluate(self.spec, self.tree, [{'file': 'frontend/src/pages/HomePage.tsx',
            'tag': 'main', 'names': [], 'import_path': None}, {'file': 'frontend/src/pages/HomePage.tsx',
            'tag': 'Alias', 'names': [], 'import_path': '../components/accounts/AccountActionsWidget'}])
        self.assertEqual(present['counts']['missing_widgets'], 0)
