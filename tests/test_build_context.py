"""Deduplication must preserve source facts and the spec's ownership references."""

import copy
import json
import unittest

from arcgen import build_context, codegen, contract, requirements
from arcgen.requirements import Requirement, Tree
from arcgen.spec import build_order, module_files, work_files


class BuildContextTest(unittest.TestCase):
    def test_exclusive_roles_can_require_distinct_operation_predicates(self):
        review = 'Only members with Curator, Reviewer, or Director roles may approve an exhibit.'
        ship = 'Only authenticated users with Curator, Dispatcher, or Director may ship an exhibit.'
        tree = Tree('M', {
            'M':Requirement('M', 'Museum', '', None, children=['E', 'F']),
            'E':Requirement('E', 'Exhibits', review, 'M', children=['S']),
            'S':Requirement('S', 'Shipping', ship, 'E'),
            'F':Requirement('F', 'Other facility', '', 'M'),
        })
        note = build_context.access_context(tree)
        self.assertIn('E (Curator, Director, Reviewer)', note)
        self.assertIn('S (Curator, Director, Dispatcher)', note)
        self.assertIn(note, build_context.render_free(tree, {}))
        self.assertIn(note, build_context.render({'modules': []}, tree, {}))
        for value in (ship.replace('Dispatcher, or ', 'or '), ship.replace('Only ', 'Some '),
                      ship.replace('or Director', 'and Director'), ship.replace('or Director', 'Director'),
                      ship.replace('may ship', 'may not ship'), ship.replace('may ship', 'can be denied'),
                      'Do not assume that ' + ship):
            tree.nodes['S'].text = value
            self.assertEqual(build_context.access_context(tree), '')
        tree.nodes['S'].text = ''
        tree.nodes['F'].text = ship
        self.assertEqual(build_context.access_context(tree), '')

    def test_excerpt_advice_uses_only_tasks_that_display_excerpts(self):
        advice = 'keep the first paragraph intact'
        self.assertNotIn(advice, codegen.FREE_RULES)
        self.assertNotIn(advice, build_context.render_free(self.tree, {}))
        node = self.tree.nodes['HOME']
        node.scenarios = [{'steps': [{'given': 'The sample text is: "One sentence. Another sentence." Reload the view.',
                                     'then': 'The activity shows its excerpt.'}]}]
        self.assertIn(advice, build_context.render_free(self.tree, {}))
        self.assertEqual(requirements.excerpt_examples(self.tree),
                         [{'requirement': 'HOME', 'field': 'text', 'value': 'One sentence. Another sentence.'}])
        node.scenarios[0]['steps'][0]['given'] = 'The example body is: Read the item. Then open the history.'
        self.assertEqual(requirements.excerpt_examples(self.tree)[0]['value'], 'Read the item.')
        self.tree.nodes['ROOT'].text = 'Every excerpt uses the configured maximum length of 8 characters.'
        self.assertEqual(requirements.excerpt_examples(self.tree), [])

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
        expanded = prompt.replace('Reference image: shared.png\n', 'Reference image : shared.png (page: )\n')
        self.assertIn(requirements.render(self.tree), expanded)
        for text in ['Shared ancestor instructions.', 'Scenario SCN-LOGIN:',
                'The original account is seeded.', 'Enter the original password.',
                'The account page is displayed.']:
            self.assertEqual(prompt.count(text), 1, text)
        self.assertLess(prompt.index('Module shell:'), prompt.index('Module accounts:'))

    def test_layout_and_entry_route_modules_come_first_with_layout_leading(self):
        # 12306 25d51b12e7e3: backend routes first, then a deadline, left every page a stub.
        self.spec['modules'].insert(0, {'id': 'orders', 'requirements': [], 'pages': [
            {'component': 'OrdersPage', 'route': '/orders', 'ui': {}}]})
        self.spec['modules'].append(self.spec['modules'].pop(1))  # accounts: a widget on '/', listed last
        self.assertEqual([m['id'] for m in build_order(self.spec)], ['shell', 'accounts', 'orders'])
        files = work_files(self.spec)
        self.assertEqual(files[:2], ['frontend/src/components/Layout.tsx', 'backend/src/routes/shell.ts'])
        self.assertEqual(sorted(files), sorted({p for m in self.spec['modules'] for p in module_files(m, self.spec)}))
        prompt = build_context.render(self.spec, self.tree, self.descriptions)
        self.assertLess(prompt.index('Module accounts:'), prompt.index('Module orders:'))
        self.assertLess(prompt.index('- frontend/src/components/Layout.tsx'), prompt.index('- backend/src/routes/shell.ts'))

    def test_exact_contract_ids_roles_notes_and_shared_states_survive(self):
        self.tree.nodes['HOME'].text += (' Each "{title}"(role=region) has current=true. '
            '"Cancel"(role=button) returns to Recipez. "Saved"(role=status) confirmation appears.')
        prompt = build_context.render(self.spec, self.tree, self.descriptions)
        free_lines = build_context.render_free(self.tree, self.descriptions).splitlines()
        for pair in contract.index(self.tree).values():
            name = json.dumps(pair['name'], ensure_ascii=False)
            line = f"- {pair['id']}: {name} (role={pair['role']})"
            self.assertEqual(prompt.count(line), 1)
            free_line = f"{pair['id']} {pair['role']} {name}"
            self.assertEqual(free_lines.count(free_line + (' - ' + pair['note'] if pair.get('note') else '')), 1)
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
