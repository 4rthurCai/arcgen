import unittest
from copy import deepcopy
from arcgen import bindings, codegen, contract, page_contract, spec
from arcgen.requirements import Requirement, Tree


class SharedControlTest(unittest.TestCase):
    def setUp(self):
        self.tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'App', '', None, children=['A', 'B']),
            'A': Requirement('A', 'Overview', '"Take a note"(role=button). "Login"(role=link) in navigation.', 'ROOT'),
            'B': Requirement('B', 'Create', '"Take a note"(role=button) opens the editor. "Login"(role=link).', 'ROOT')})
        self.spec = {'tables': [], 'seed': [], 'modules': [
            {'id': 'shell', 'layout': True, 'requirements': ['A'], 'pages': []},
            {'id': 'notes', 'requirements': ['B'], 'pages': [{'component': 'NotesPage', 'route': '/',
                'ui': {'A:1': 'shell', 'A:2': 'shell', 'B:1': 'notes', 'B:2': 'notes'}}]}]}

    def test_shared_action_has_feature_owner_but_login_keeps_layout(self):
        page_contract.normalize(self.spec, self.tree)
        ui = self.spec['modules'][1]['pages'][0]['ui']
        self.assertEqual(ui, {'A:1': 'notes', 'A:2': 'shell', 'B:1': 'notes', 'B:2': 'shell'})
        self.assertEqual(self.spec['layout_ui'], ['A:2', 'B:2'])
        spec.validate(self.spec, self.tree)
        original = deepcopy(self.spec)
        bindings.autobind(self.spec, self.tree)
        self.assertEqual(ui, self.spec['modules'][1]['pages'][0]['ui'])
        page_contract.normalize(original, self.tree)
        self.assertEqual(ui, original['modules'][1]['pages'][0]['ui'])

    def test_prompts_exclude_delegated_action_from_layout_checklist(self):
        page_contract.normalize(self.spec, self.tree)
        shell = codegen._module_context(self.spec, self.spec['modules'][0], self.tree, {})
        notes = codegen._module_context(self.spec, self.spec['modules'][1], self.tree, {})
        self.assertNotIn('- A:1:', shell)
        self.assertIn('- A:1:', notes)
        self.assertIn('A:1 "Take a note" (role=button), implemented by notes', shell)

    def test_equivalence_never_grants_unrelated_requirement(self):
        self.spec['modules'][0]['layout'] = False
        self.spec['modules'][1]['pages'][0]['ui']['A:1'] = 'unknown'
        self.assertTrue(any('does not belong' in p for p in contract.binding_problems(self.spec, self.tree)))

    def test_url_contract_is_validated_and_shared_with_both_modules(self):
        page_contract.normalize(self.spec, self.tree)
        entry = {'param': 'q', 'writer': 'shell', 'readers': ['notes'], 'meaning': 'search text; default empty'}
        self.spec['url_state'] = [entry]
        spec.validate(self.spec, self.tree)
        for module in self.spec['modules']:
            self.assertIn('search text; default empty', codegen._module_context(self.spec, module, self.tree, {}))
        self.spec['url_state'] = [{**entry, 'param': 'editLabels'}]
        spec.validate(self.spec, self.tree)  # URL keys may be camelCase; no paid rewrite just for style.
        for invalid in [None, {}, [entry, entry], [{**entry, 'writer': 'absent'}],
                [{**entry, 'readers': ['absent']}], [{**entry, 'readers': ['notes', 'notes']}],
                [{**entry, 'meaning': ''}], [{**entry, 'param': '../x'}]]:
            with self.subTest(invalid=invalid):
                self.spec['url_state'] = invalid
                with self.assertRaisesRegex(ValueError, 'url_state'):
                    spec.validate(self.spec, self.tree)

    def test_fallback_keeps_oversized_module_and_valid_url_state(self):
        # The last spec attempt must not lose the whole app to the soft budget or one bad url_state entry.
        page_contract.normalize(self.spec, self.tree)
        leaves = [f'L{i}' for i in range(8)]
        self.tree.nodes['ROOT'].children.extend(leaves)
        self.tree.nodes.update({rid: Requirement(rid, rid, 'leaf', 'ROOT') for rid in leaves})
        self.spec['modules'][1]['requirements'] += leaves
        good = {'param': 'q', 'writer': 'shell', 'readers': ['notes'], 'meaning': 'search text'}
        self.spec['url_state'] = [good, {**good, 'param': 'view', 'writer': 'absent'}]
        with self.assertRaisesRegex(ValueError, 'leaf requirements'):
            spec.validate(deepcopy(self.spec), self.tree)
        spec.validate(self.spec, self.tree, strict=False)
        self.assertEqual(self.spec['url_state'], [good])
