"""Deduplication must preserve source facts and the spec's ownership references."""

import copy
import json
import unittest

from arcgen import build_context, codegen, contract, requirements
from arcgen.requirements import Requirement, Tree
from arcgen.spec import module_files


class BuildContextTest(unittest.TestCase):
    def setUp(self):
        self.tree = Tree('ROOT', {
            'ROOT': Requirement('ROOT', 'Fixture', 'Shared ancestor instructions.', None,
                images=[{'reference': 'shared.png'}], children=['HOME', 'ACCOUNT']),
            'HOME': Requirement('HOME', 'Overview', '"Open account"(role=button).', 'ROOT'),
            'ACCOUNT': Requirement('ACCOUNT', 'Account', '"Sign in"(role=link) in navigation.', 'ROOT',
                children=['LOGIN']),
            'LOGIN': Requirement('LOGIN', 'Login', '"Password"(role=textbox). "Sign in"(role=button).', 'ACCOUNT',
                images=[{'reference': 'shared.png'}], scenarios=[{'id': 'SCN-LOGIN', 'name': 'Login flow',
                    'steps': [{'Given': 'The original account is seeded.'},
                        {'When': 'Enter the original password.'}, {'Then': 'The account page is displayed.'}]}]),
        })
        self.spec = {'title': 'Fixture', 'auth': None, 'tables': [], 'seed': [], 'layout_ui': ['ACCOUNT:1'],
            'url_state': [{'param': 'q', 'writer': 'shell', 'readers': ['accounts'], 'meaning': 'search text'}],
            'modules': [
                {'id': 'accounts', 'requirements': ['ACCOUNT'], 'pages': [
                    {'component': 'LoginPage', 'route': '/login',
                        'ui': {'ACCOUNT:1': 'shell', 'LOGIN:1': 'accounts', 'LOGIN:2': 'accounts'}}]},
                {'id': 'shell', 'layout': True, 'requirements': ['HOME'], 'pages': [
                    {'component': 'HomePage', 'route': '/', 'ui': {'HOME:1': 'shell', 'ACCOUNT:1': 'shell'},
                        'widgets': [{'component': 'AccountActionsWidget', 'module': 'accounts',
                            'requirements': ['ACCOUNT'], 'purpose': 'Account actions inside the overview'}]}]}]}
        self.descriptions = {'shared.png': {'layout': 'Shared screenshot layout',
            'elements': ['Password input with exact case'], 'style': 'Shared screenshot style'},
            'unused.png': {'elements': ['Unreferenced evidence']}}

    def test_all_source_and_scenarios_survive_once_with_shared_ancestors(self):
        prompt = build_context.render(self.spec, self.tree, self.descriptions)
        self.assertIn(requirements.render(self.tree), prompt)
        for text in ['Shared ancestor instructions.', 'Scenario SCN-LOGIN:',
                'The original account is seeded.', 'Enter the original password.',
                'The account page is displayed.']:
            self.assertEqual(prompt.count(text), 1, text)
        self.assertLess(prompt.index('Module shell:'), prompt.index('Module accounts:'))

    def test_exact_contract_ids_roles_notes_and_shared_states_survive(self):
        self.tree.nodes['HOME'].text += (' Each "{title}"(role=region) has current=true. '
            '"Cancel"(role=button) returns to Recipez.')
        prompt = build_context.render(self.spec, self.tree, self.descriptions)
        for pair in contract.index(self.tree).values():
            line = f"- {pair['id']}: {json.dumps(pair['name'], ensure_ascii=False)} (role={pair['role']})"
            self.assertEqual(prompt.count(line), 1)
            if pair.get('note'):
                self.assertIn(pair['note'], prompt)
        self.assertEqual(prompt.count('aria-current: use exactly "true"'), 1)
        self.assertEqual(prompt.count('EVERY module that lists these items'), 1)
        self.assertIn('"Sign in" (role=link)', prompt)
        self.assertIn('"Sign in" (role=button)', prompt)

    def test_shared_image_described_once_and_widget_mount_keeps_host_and_owner(self):
        before = copy.deepcopy((self.spec, self.tree, self.descriptions))
        prompt = build_context.render(self.spec, self.tree, self.descriptions)
        self.assertEqual(prompt.count('[shared.png]'), 1)
        self.assertEqual(prompt.count('Password input with exact case'), 1)
        self.assertNotIn('Unreferenced evidence', prompt)
        self.assertIn('shell: mount AccountActionsWidget from '
            'frontend/src/components/accounts/AccountActionsWidget.tsx on HomePage (/)', prompt)
        for module in self.spec['modules']:
            for path in module_files(module, self.spec):
                self.assertIn(f'- {path}\n', prompt)
        self.assertEqual((self.spec, self.tree, self.descriptions), before)

    def test_repeated_work_orders_shrink_without_losing_evidence(self):
        old = '\n\n'.join(codegen._module_context(self.spec, module, self.tree, self.descriptions)
            for module in self.spec['modules'])
        new = build_context.render(self.spec, self.tree, self.descriptions)
        self.assertGreater(old.count('Shared ancestor instructions.'), 1)
        self.assertLess(len(new), len(old))
