"""Ambiguous YAML fields fail before normalization; legal aliases retain their semantics."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import yaml

from arcgen import requirement_yaml, requirements


class RequirementYamlTest(unittest.TestCase):
    def load(self, source, *, tree=False):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'requirements.yaml'
            path.write_text(source, encoding='utf-8')
            return requirements.load(path.parent) if tree else requirement_yaml.load(path)

    def test_duplicate_outcomes_fail_with_both_locations_before_normalization(self):
        source = ('id: R\nscenarios:\n- id: S\n  steps:\n  - id: P\n    When: Save.\n'
                  '    Then: The record is saved.\n    Then: The record remains editable.\n')
        with self.assertRaises(yaml.constructor.ConstructorError) as error:
            self.load(source, tree=True)
        self.assertIn("Duplicate YAML mapping key 'Then'", str(error.exception))
        self.assertIn('first declared at line 7, column 5', str(error.exception))
        self.assertEqual((error.exception.problem_mark.line, error.exception.problem_mark.column), (7, 4))
        self.assertTrue(error.exception.problem_mark.name.endswith('requirements.yaml'))

    def test_nested_references_and_inline_merge_fields_cannot_silently_overwrite(self):
        for source in ('steps: [{references: {target: A, target: B}}]',
                       'step: {<<: {Then: Saved, Then: Editable}}',
                       'step: {<<: {Given: Ready}, <<: {Then: Visible}}',
                       '{"Then": "Saved", "Then": "Editable"}'):
            with self.subTest(source=source), self.assertRaisesRegex(yaml.YAMLError, 'Duplicate YAML mapping key'):
                self.load(source)

    def test_constructed_key_collisions_and_scalar_aliases_are_rejected(self):
        for source in ('{true: first, 1: last}', '{1: first, 1.0: last}',
                       '{=: first, "=": last}', '{&key Then: first, *key: last}'):
            with self.subTest(source=source), self.assertRaisesRegex(yaml.YAMLError, 'Duplicate YAML mapping key'):
                self.load(source)

    def test_explicit_overrides_merge_precedence_and_reused_aliases_stay_legal(self):
        source = '''base: &base {Then: Keep, When: Start}
later: &later {When: Later, Given: Ready}
derived: &derived {<<: *base, Then: Override}
again: {<<: *derived, When: Again}
sequence: {<<: [*base, *later], Then: Last}
literal: {<<: *base, "<<": literal, =: equal}
'''
        actual = self.load(source)
        self.assertEqual(actual, yaml.safe_load(source))
        self.assertEqual(actual['derived'], {'Then':'Override', 'When':'Start'})
        self.assertEqual(actual['again'], {'Then':'Override', 'When':'Again'})
        self.assertEqual(actual['sequence'], {'Given':'Ready', 'When':'Start', 'Then':'Last'})
        self.assertEqual(actual['literal']['<<'], 'literal')

    def test_merged_requirements_retain_each_scenario_and_source_reference(self):
        source = '''id: R
scenarios:
- id: A
  steps:
  - &base {id: P, Given: A record exists., Then: Saved., references: [R]}
- id: B
  steps:
  - {<<: *base, Then: Editable.}
'''
        tree = self.load(source, tree=True)
        first, second = [case['steps'][0] for case in tree.nodes['R'].scenarios]
        self.assertEqual(first['Then'], 'Saved.')
        self.assertEqual(second['Then'], 'Editable.')
        self.assertEqual(first['references'], second['references'])
        self.assertIn('Editable.', requirements.prompt(tree))

    def test_bom_block_scalars_and_safe_loader_isolation(self):
        source = '\ufeffid: R\ndescription: |\n  Then: first\n  Then: second\n'
        self.assertEqual(self.load(source, tree=True).nodes['R'].text, 'Then: first\nThen: second')
        # The requirement loader does not change the global YAML loader or permit Python objects.
        self.assertEqual(yaml.safe_load('{Then: first, Then: second}'), {'Then':'second'})
        with self.assertRaises(yaml.YAMLError):
            self.load('!!python/object:builtins.object {}')
        with self.assertRaises(yaml.YAMLError):
            self.load('? [unhashable, key]\n: value\n')
        self.assertEqual(self.load('id: R'), {'id':'R'})


if __name__ == '__main__':
    unittest.main()
