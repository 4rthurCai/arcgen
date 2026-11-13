"""A spec whose tables and modules are sound must survive imperfect UI bindings."""

import unittest
from unittest.mock import patch

from arcgen import bindings, contract, spec as specs
from arcgen.requirements import Requirement, Tree


def tree():
    return Tree('ROOT', {
        'ROOT': Requirement('ROOT', 'App', '', None, children=['A', 'B']),
        'A': Requirement('A', 'Items', 'Click "New Item"(role=button) in "Item list"(role=region).', 'ROOT'),
        'B': Requirement('B', 'Stars', 'On an item, "Star"(role=button) toggles.', 'ROOT')})


def spec():
    return {'title': 't', 'auth': None, 'tables': [], 'seed': [], 'modules': [
        {'id': 'items', 'requirements': ['A'], 'layout': True,
         'pages': [{'route': '/', 'component': 'HomePage'}, {'route': '/items/:id', 'component': 'ItemPage',
             'ui': {'A:1': 'items', 'B:1': 'stars', 'NOPE:9': 'items'},
             'widgets': [{'component': 'HomePage', 'module': 'stars', 'requirements': ['B']}]}]},
        {'id': 'stars', 'requirements': ['B'], 'pages': []}]}


class AutobindTest(unittest.TestCase):
    def test_autobind_produces_a_spec_that_passes_full_validation(self):
        value, requirements = spec(), tree()
        with self.assertRaises(ValueError):
            specs.validate(spec(), requirements)
        notes = bindings.autobind(value, requirements)
        specs.validate(value, requirements)  # strict validation, bindings included
        bound = {cid for module in value['modules'] for page in module['pages'] for cid in page['ui']}
        self.assertEqual(bound, set(contract.index(requirements)))
        self.assertTrue(any('dropped ItemPage.ui[NOPE:9]' in note for note in notes))
        # The duplicate-named widget was dropped; the pageless owner got a fresh widget on a host page.
        widgets = [w for module in value['modules'] for page in module['pages'] for w in page['widgets']]
        self.assertEqual([w['module'] for w in widgets], ['stars'])
        self.assertTrue(widgets[0]['component'].endswith('Widget'))

    def test_generate_falls_back_after_one_rejected_repair(self):
        requirements = tree()
        calls = []

        def fake_ask_json(system, user, label, validate=None, attempts=3):
            for _ in range(attempts):
                calls.append(label)
                try:
                    return validate(spec())
                except ValueError:
                    continue
            raise AssertionError('validation never accepted')

        with patch('arcgen.llm.ask_json', side_effect=fake_ask_json):
            value = specs.generate(requirements, 'text', '')
        self.assertEqual((calls.count('spec data'), calls.count('spec structure')), (1, 2))
        self.assertNotIn('_autobind', value)
        specs.validate(value, requirements)

    def test_checker_errors_are_contained(self):
        from arcgen import pipeline

        def boom(*_):
            raise KeyError('import_path')

        result = pipeline._guarded(boom, None)
        self.assertIn('KeyError', result['checker_error'])
        self.assertEqual(result['counts'], {})


if __name__ == '__main__':
    unittest.main()
