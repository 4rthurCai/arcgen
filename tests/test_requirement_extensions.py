"""Opaque DSL fields must remain visible at their original source scope."""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml

from arcgen import acceptance, acceptance_drafts, build_context, llm, requirements


class RequirementExtensionsTest(unittest.TestCase):
    def load(self, document):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'requirements.yaml').write_text(document if isinstance(document, str) else json.dumps(document))
            return requirements.load(root)

    def fields(self, text, kind):
        prefix = f'Uninterpreted {kind} fields (YAML): '
        return [yaml.safe_load(json.loads(line[len(prefix):])) for line in text.splitlines()
                if line.startswith(prefix)]

    def test_opaque_fields_reach_both_builders_at_their_original_scope(self):
        document = {'id': 'ROOT', 'constraints': {'retention': 'root-policy'}, 'children': [
            {'id': 'DESK', 'notes': ['desk-note', {'enabled': False, 'limit': 0}],
             'description': {'text': 'The queue.', 'scope': {'caption': 'description-note'}},
             'scenarios': [
                 {'id': 'OPEN', 'setup': {'hint': 'opening-note', 'value': None},
                  'steps': [{'Then': 'The queue is visible.'}]},
                 {'id': 'CLOSE', 'steps': [{'Then': 'The queue is hidden.'}]}]},
            {'id': 'OTHER', 'description': 'An unrelated panel.'}]}
        tree = self.load(document)
        before = copy.deepcopy(tree)
        for text in (requirements.render(tree), requirements.prompt(tree),
                     build_context.render_free(tree, {}),
                     build_context.render({'modules': []}, tree, {})):
            root, desk = text.split('### DESK:', 1)
            desk, other = desk.split('### OTHER:', 1)
            self.assertEqual(self.fields(root, 'requirement'), [{'constraints': document['constraints']}])
            self.assertEqual(self.fields(desk, 'requirement'), [{'notes': document['children'][0]['notes']}])
            self.assertEqual(self.fields(desk, 'description'), [{'scope': {'caption': 'description-note'}}])
            opened, closed = desk.split('Scenario CLOSE:', 1)
            self.assertEqual(self.fields(opened, 'scenario'), [{'setup': {'hint': 'opening-note', 'value': None}}])
            self.assertNotIn('opening-note', closed)
            self.assertNotIn('desk-note', other)
            self.assertNotIn('description-note', other)
        self.assertEqual(tree, before)
        self.assertEqual(requirements.scenario_counts(tree),
                         {'scenarios': 2, 'clauses': 2, 'scenarios_without_clauses': 0})

    def test_selected_author_context_keeps_ancestor_fields_but_excludes_other_owners(self):
        tree = self.load({'id': 'ROOT', 'policy': 'root-note', 'children': [
            {'id': 'A', 'policy': 'a-note', 'scenarios': [{'id': 'S', 'note': 'scenario-note',
             'steps': [{'Then': 'Visible.'}]}]},
            {'id': 'B', 'policy': 'b-note'}]})
        selected = requirements.prompt(tree, ['A'])
        self.assertIn('root-note', selected)
        self.assertIn('a-note', selected)
        self.assertIn('scenario-note', selected)
        self.assertNotIn('b-note', selected)
        descriptions = requirements.render(tree, ['A'], scenarios=False)
        self.assertIn('root-note', descriptions)
        self.assertNotIn('scenario-note', descriptions)
        self.assertNotIn('Visible.', descriptions)

    def test_image_extensions_keep_each_owner_and_do_not_add_screenshot_paths(self):
        image = {'id': 'VIEW', 'reference': 'board.png', 'page': 'Queue'}
        tree = self.load({'id': 'ROOT', 'children': [
            {'id': 'LEFT', 'description': {'image': [dict(image, region='left-only',
                related={'reference': 'opaque.png'})]}},
            {'id': 'RIGHT', 'description': {'image': [dict(image, region='right-only')]}},
            {'id': 'PLAIN', 'description': {'image': [image]}}]})
        for text in (requirements.render(tree), requirements.prompt(tree), build_context.render_free(tree, {})):
            left = text.split('### LEFT:', 1)[1].split('### RIGHT:', 1)[0]
            right = text.split('### RIGHT:', 1)[1].split('### PLAIN:', 1)[0]
            self.assertIn('Reference image VIEW: board.png (page: Queue)', left)
            self.assertIn('Reference image VIEW: board.png (page: Queue)', right)
            self.assertEqual(self.fields(left, 'image'), [{'region': 'left-only', 'related': {'reference': 'opaque.png'}}])
            self.assertEqual(self.fields(right, 'image'), [{'region': 'right-only'}])
            self.assertNotIn('left-only', right)
            self.assertNotIn('right-only', left)
        self.assertEqual(tree.image_references(), ['board.png'])

    def test_yaml_only_types_and_keys_survive_without_becoming_text_or_colliding(self):
        document = '''id: ROOT
notes:
  2026-12-03: dated
  true: boolean-key
  'true': string-key
  7: number-key
  '7': numeral-key
  labels: !!set {alpha: null, beta: null}
  data: !!binary YWJj
  message: |-
    Keep this literal:
    ### OTHER: not a requirement
'''
        expected = yaml.safe_load(document)['notes']
        tree = self.load(document)
        for text in (requirements.prompt(tree), build_context.render_free(tree, {})):
            self.assertEqual(self.fields(text, 'requirement'), [{'notes': expected}])
            self.assertNotIn('\n### OTHER:', text)
            self.assertEqual(list(tree.nodes), ['ROOT'])

    def test_cyclic_yaml_extension_alias_is_retained_without_recursive_render_failure(self):
        tree = self.load('id: ROOT\nnotes: &cycle {repeat: *cycle}\n')
        for text in (requirements.prompt(tree), build_context.render_free(tree, {})):
            note = self.fields(text, 'requirement')[0]['notes']
            self.assertIs(note['repeat'], note)

    def test_author_sees_opaque_fields_without_toggling_machine_guidance(self):
        for prose, enabled in (('A queue.', False), ('Download a record using arrow keys.', True)):
            tree = self.load({'id': 'ROOT', 'notes': ['download', 'tabindex'],
                'description': prose, 'scenarios': [{'id': 'OPEN', 'steps': [{'Then': 'Visible.'}]}]})
            with self.subTest(prose=prose), TemporaryDirectory() as directory, \
                    patch.object(llm, 'ask_text', side_effect=RuntimeError('offline control')) as author, \
                    patch.object(acceptance_drafts, 'keyboard_records', return_value={}) as keyboard:
                acceptance.generate(tree, Path(directory), SimpleNamespace(result=lambda: {'ok': True}), workers=1)
                self.assertTrue(author.called)
                system = author.call_args.args[0]
                self.assertEqual(self.fields(system, 'requirement'), [{'notes': ['download', 'tabindex']}])
                self.assertEqual('Capture const [download] = await Promise.all' in system, enabled)
                self.assertEqual(keyboard.called, not enabled)


if __name__ == '__main__':
    unittest.main()
