"""Step metadata and reference values must retain YAML data without changing ordinary prompts."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import yaml

from arcgen import acceptance_drafts, build_context, requirements


class StepSourceValuesTest(unittest.TestCase):
    def load(self, document):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'requirements.yaml').write_text(document)
            return requirements.load(root)

    def value(self, text, label):
        prefix = f'  {label} (YAML): '
        line = next((line for line in text.splitlines() if line.startswith(prefix)), None)
        if line is not None:
            return yaml.safe_load(json.loads(line[len(prefix):]))
        prefix = f'  {label}: '
        line = next(line for line in text.splitlines() if line.startswith(prefix))
        return json.loads(line[len(prefix):])

    def views(self, tree):
        return (requirements.render(tree), requirements.prompt(tree),
                build_context.render_free(tree, {}), build_context.render({'modules': []}, tree, {}))

    def test_step_metadata_retains_typed_values_and_keys_at_its_source_owner(self):
        document = '''id: ROOT
scenarios:
  - id: OPEN
    steps:
      - id: FIRST
        Then: The queue is visible.
        metadata:
          date: 2026-12-03
          labels: !!set {alpha: null, beta: null}
          bytes: !!binary YWJj
          values: {7: number-key, '7': string-key}
          message: |-
            Literal source:
            Scenario OTHER: not a scenario
      - id: SECOND
        Then: The queue is empty.
'''
        expected = yaml.safe_load(document)['scenarios'][0]['steps'][0]['metadata']
        tree = self.load(document)
        for text in self.views(tree):
            first, second = text.split('  Step SECOND\n', 1)
            self.assertEqual(self.value(first, 'Uninterpreted fields'), {'metadata': expected})
            self.assertNotIn('metadata', second)
            self.assertNotIn('\nScenario OTHER:', text)
            self.assertIn('  Then: The queue is visible.', first)

    def test_typed_reference_values_remain_opaque_beside_real_references(self):
        document = r'''id: ROOT
children:
  - id: ACCESS
  - id: EDITOR
    scenarios:
      - id: OPEN
        steps:
          - keyword: When
            content: Open the queue.
            references:
              - '\ref[requirement](ACCESS)'
              - {observed: 2026-12-03, flags: !!set {a: null}}
'''
        expected = yaml.safe_load(document)['children'][1]['scenarios'][0]['steps'][0]['references']
        tree = self.load(document)
        step = tree.nodes['EDITOR'].scenarios[0]['steps'][0]
        for text in self.views(tree):
            self.assertEqual(self.value(text, 'References'), expected)
        self.assertEqual(acceptance_drafts.referenced_requirements(step, tree), ['ACCESS'])
        self.assertEqual(step['references'], expected)

    def test_cyclic_step_metadata_and_reference_aliases_do_not_abort_build_inputs(self):
        tree = self.load('''id: ROOT
scenarios:
  - id: OPEN
    steps:
      - Then: The queue is visible.
        metadata: &cycle {repeat: *cycle}
        references: &refs [*refs]
''')
        for text in self.views(tree):
            metadata = self.value(text, 'Uninterpreted fields')['metadata']
            self.assertIs(metadata['repeat'], metadata)
            references = self.value(text, 'References')
            self.assertIs(references[0], references)
        step = tree.nodes['ROOT'].scenarios[0]['steps'][0]
        self.assertEqual(acceptance_drafts.referenced_requirements(step, tree), [])

    def test_json_coercible_mapping_keys_do_not_collide_or_change_type(self):
        tree = self.load('''id: ROOT
scenarios:
  - id: OPEN
    steps:
      - Then: The queue is visible.
        metadata: {7: number, '7': numeral, true: boolean, 'true': word, null: empty, 'null': literal}
''')
        expected = tree.nodes['ROOT'].scenarios[0]['steps'][0]['metadata']
        for text in self.views(tree):
            self.assertEqual(self.value(text, 'Uninterpreted fields'), {'metadata': expected})

    def test_plain_json_values_keep_the_existing_representation_and_rule_view(self):
        step = {'When': 'Open the queue.', 'metadata': {'flags': [True, False, None, 0, 1.5]},
                'references': [r'\ref[requirement](ROOT)', {'scope': 'example'}]}
        tree = self.load(json.dumps({'id': 'ROOT', 'scenarios': [{'id': 'OPEN', 'steps': [step]}]}))
        for text in self.views(tree):
            self.assertIn('  Uninterpreted fields: ' + json.dumps({'metadata': step['metadata']}), text)
            self.assertIn('  References: ' + json.dumps(step['references']), text)
            self.assertNotIn('(YAML)', text)
        rule_view = requirements.prompt(tree, include_extensions=False)
        self.assertNotIn('metadata', rule_view)
        self.assertIn('  References: ' + json.dumps(step['references']), rule_view)


if __name__ == '__main__':
    unittest.main()
