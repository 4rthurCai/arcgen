"""Compatibility of the two source requirement formats."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arcgen import requirements


class RequirementsFormatTest(unittest.TestCase):
    def test_prompt_shortens_only_a_repeated_parent_title_and_matching_ordinal(self):
        parent = 'Release - Publish a draft'
        titles = [parent + ' - Scenario 1', parent + ' - Scenario 2 with approval',
                  parent + ' - Scenario 7', 'Alternate - Publish a draft - Scenario 4',
                  'Release: Publish a draft - Scenario 5']
        cases = [dict(id=f'Case-{i}', name=name, steps=[dict(id=f'Step-{i}', Then=name)])
                 for i, name in enumerate(titles, 1)]
        node = requirements.Requirement('Release', 'Publish a draft', '', None, scenarios=cases)
        tree = requirements.Tree(node.id, {node.id: node})
        raw = requirements.render(tree)
        expanded = 'Scenario Case-1: ' + titles[0]
        self.assertIn(expanded, raw)
        expected = raw.replace(expanded, 'Scenario Case-1: Scenario 1')
        expected = expected.replace('Scenario Case-5: ' + titles[4], 'Scenario Case-5: Scenario 5')
        self.assertEqual(requirements.prompt(tree), expected)

    def test_repeated_image_ids_keep_their_owner_and_an_in_scope_definition(self):
        image = {'id': 'Shot', 'reference': 'one.png', 'page': 'Board'}
        other = {'id': 'Panel', 'reference': 'panel.png', 'page': 'First'}
        root = requirements.Requirement('Root', 'Root', '', None)
        first = requirements.Requirement('A', 'A', '', 'Root', images=[image, other])
        second = requirements.Requirement('B', 'B', '', 'Root',
            images=[image, dict(other, page='Second'), other, {'reference': 'two screens.png'}])
        tree = requirements.Tree('Root', {n.id: n for n in (root, first, second)})
        full = requirements.prompt(tree)
        self.assertEqual(full.count('Reference image Shot: one.png (page: Board)'), 1)
        self.assertIn('### B: B\nReference image Shot\n', full)
        self.assertEqual(full.count('Reference image Panel: panel.png (page: First)'), 2)
        self.assertIn('Reference image Panel: panel.png (page: Second)', full)
        self.assertIn('Reference image: two screens.png', full)
        self.assertIn('### B: B\nReference image Shot: one.png (page: Board)', requirements.prompt(tree, ['B']))

    def test_markdown_screenshots_join_declared_references_once(self):
        with TemporaryDirectory() as folder:
            parent = Path(folder)
            root = parent / 'requirements'
            images = root / 'reference'
            images.mkdir(parents=True)
            for file in [parent / 'other.png', images / 'one.png', images / 'two screens.png']:
                file.touch()
            (images / 'outside.png').symlink_to(parent / 'other.png')
            text = ('![one](reference/one.png) ![two](reference/two%20screens.png) '
                '![twice](<reference/two screens.png> "caption") ![missing](missing.jpg) '
                '![external](https://example.org/external.png) ![escaped](../other.png) '
                '![symlink](reference/outside.png) [ordinary](reference/one.png)')
            metadata = {'id': 'I', 'page': 'Board', 'reference': 'reference/one.png'}
            data = {'id': 'Board', 'description': text, 'children': [
                {'id': 'Editor', 'description': {'text': text, 'image': [metadata]}}]}
            (root / 'requirements.yaml').write_text(json.dumps(data))
            tree = requirements.load(root)
            self.assertEqual(tree.image_references(), ['reference/one.png', 'reference/two screens.png'])
            self.assertEqual(tree.nodes['Board'].text, text)
            self.assertEqual(tree.nodes['Editor'].images, [metadata, {'reference': 'reference/two screens.png'}])

    def test_keyword_content_source_matches_grouped_steps_at_writer_and_builder_inputs(self):
        source_steps = [
            {'keyword': 'GIVEN', 'content': 'The queue contains two items.'},
            {'keyword': 'WHEN', 'content': 'Open the queue.'},
            {'keyword': 'THEN', 'content': 'Both items appear.'},
            {'keyword': 'THEN', 'content': 'The total is two.'},
            {'keyword': 'WHEN', 'content': 'Empty the queue.'},
            {'keyword': 'then', 'content': 'The queue is empty.'},
            {'keyword': 'And', 'content': 'The total is zero.'}]
        clauses = [
            {'Given': 'The queue contains two items.', 'When': 'Open the queue.', 'Then': 'Both items appear.'},
            {'Then': 'The total is two.'},
            {'When': 'Empty the queue.', 'Then': 'The queue is empty.'},
            {'Then': 'The total is zero.'}]
        sid = 'SCN-Queue-1'
        legacy = {'id': sid, 'name': 'Queue totals', 'steps': [
            dict(step, id=f'{sid}-step-{index}') for index, step in enumerate(clauses, 1)]}
        def load(folder, scenario):
            (folder / 'requirements.yaml').write_text(json.dumps(
                {'id': 'Queue', 'description': 'Work queue', 'scenarios': [scenario]}))
            return requirements.load(folder)
        with TemporaryDirectory() as folder:
            folder = Path(folder)
            expected = load(folder, legacy)
            actual = load(folder, {'name': legacy['name'], 'steps': source_steps})
            self.assertEqual(actual, expected)
            self.assertEqual(requirements.scenario_counts(actual),
                {'scenarios': 1, 'clauses': 7, 'scenarios_without_clauses': 0})
            self.assertEqual(requirements.prompt(actual), requirements.prompt(expected))
            for step in source_steps:
                self.assertIn(step['content'], requirements.prompt(actual))
            explicit = {'id': 'retained', 'references': ['Queue'], 'keyword': 'When', 'content': 'Save.'}
            mixed = load(folder, {'id': 'EX', 'steps': [explicit, source_steps[2],
                {'id': 'EX-step-3', 'Then': 'First legacy check.'}, source_steps[3]]})
            self.assertEqual(mixed.nodes['Queue'].scenarios[0]['steps'], [
                {'id': 'retained', 'references': ['Queue'], 'When': 'Save.'},
                {'id': 'EX-step-2', 'Then': 'Both items appear.'},
                {'id': 'EX-step-3', 'Then': 'First legacy check.'},
                {'id': 'EX-step-4', 'Then': 'The total is two.'}])
