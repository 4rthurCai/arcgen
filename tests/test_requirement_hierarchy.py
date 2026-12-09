"""Deep requirement parents must remain distinguishable in every model source view."""

import copy
from concurrent.futures import Future
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import acceptance, build_context, llm, requirements


def document(nested, *, policy='Restricted'):
    def node(identity, text):
        return {'id': identity, 'name': identity, 'description': text}
    root = node('Workspace', 'A group policy applies only to its descendants.')
    owner = root
    for identity in ('Terms', 'Catalog', 'Courses'):
        child = node(identity, 'A named group.')
        owner['children'] = [child]
        owner = child
    restricted = node(policy, 'This group requires approval before publication.')
    workshop = node('Workshop', 'The venue accepts edits.')
    workshop['scenarios'] = [{'id': 'Publish', 'steps': [{'id': 'Review',
        'Given': 'A draft exists.', 'When': 'Publish the draft.',
        'Then': 'The applicable publication policy is shown.'}]}]
    if nested:
        owner['children'] = [restricted]
        restricted['children'] = [workshop]
    else:
        owner['children'] = [restricted, workshop]
    return root


def load(source):
    with TemporaryDirectory() as directory:
        (Path(directory) / 'requirements.yaml').write_text(json.dumps(source))
        return requirements.load(Path(directory))


class RequirementHierarchyTest(unittest.TestCase):
    def test_child_and_sibling_scopes_differ_in_complete_and_selected_work_orders(self):
        child, sibling = load(document(True)), load(document(False))
        self.assertEqual(list(child.nodes), list(sibling.nodes))
        self.assertEqual(child.nodes['Workshop'].parent, 'Restricted')
        self.assertEqual(sibling.nodes['Workshop'].parent, 'Courses')
        before = copy.deepcopy((child, sibling))
        for render in (requirements.render, requirements.prompt,
                       lambda tree: requirements.prompt(tree, ['Workshop']),
                       lambda tree: build_context.render_free(tree, {}),
                       lambda tree: build_context.render({'modules': []}, tree, {})):
            with self.subTest(render=render):
                child_text, sibling_text = render(child), render(sibling)
                self.assertNotEqual(child_text, sibling_text)
                self.assertIn('Source parent requirement: "Restricted"', child_text)
                self.assertNotIn('Source parent requirement:', sibling_text)
                for source in (child_text, sibling_text):
                    self.assertIn('The venue accepts edits.', source)
                    self.assertIn('The applicable publication policy is shown.', source)
        self.assertEqual((child, sibling), before)

    def test_parent_identity_survives_deeper_levels_and_heading_level_returns(self):
        source = document(True, policy='Policy: "special"')
        group = source['children'][0]['children'][0]['children'][0]
        workshop = group['children'][0]['children'][0]
        workshop['children'] = [{'id': 'Detail', 'name': 'Detail', 'children': [
            {'id': 'Footnote', 'name': 'Footnote'}]}]
        group['children'][0]['children'].append({'id': 'Seminar', 'name': 'Seminar'})
        group['children'].append({'id': 'Open', 'name': 'Open'})
        rendered = requirements.prompt(load(source))
        for node, parent in [('Workshop', 'Policy: "special"'), ('Detail', 'Workshop'),
                             ('Footnote', 'Detail'), ('Seminar', 'Policy: "special"')]:
            block = rendered.split('###### ' + node + ': ', 1)[1]
            line = block.splitlines()[1]
            self.assertTrue(line.startswith('  Source parent requirement: '))
            self.assertEqual(json.loads(line.removeprefix('  Source parent requirement: ')), parent)
        self.assertEqual(rendered.split('###### Open: Open\n', 1)[1], '')
        self.assertIn('Source parent requirement: "Workshop"', requirements.prompt(load(source), ['Detail']))

    def test_long_shared_parent_identity_is_not_replaced_by_a_prose_reference(self):
        parent = 'Policy-' + 'detailed-' * 15
        source = document(True, policy=parent)
        group = source['children'][0]['children'][0]['children'][0]['children'][0]
        group['children'].extend({'id': 'Workshop-' + str(i), 'name': 'Workshop ' + str(i)} for i in range(8))
        rendered = requirements.prompt(load(source))
        self.assertEqual(rendered.count('Source parent requirement: ' + json.dumps(parent)), 9)
        self.assertNotIn('[[line:', rendered)

    def test_shallow_source_bytes_are_unchanged(self):
        tree = load({'id': 'ROOT', 'name': 'Root', 'description': 'Shared policy.', 'children': [
            {'id': 'CHILD', 'name': 'Child', 'description': 'Local policy.'}]})
        expected = '## ROOT: Root\nShared policy.\n\n### CHILD: Child\nLocal policy.\n'
        self.assertEqual(requirements.render(tree), expected)
        self.assertEqual(requirements.prompt(tree), expected)
        self.assertEqual(requirements.prompt(tree, ['CHILD']), expected)

    def test_actual_acceptance_requests_keep_the_changed_scope_without_a_model(self):
        captured = []
        for nested in (True, False):
            with TemporaryDirectory() as directory:
                output = Path(directory)
                installed = Future()
                installed.set_result({'ok': True})
                calls = []
                def author(system, assignment, *args, **kwargs):
                    calls.append((system, assignment))
                    return 0
                with patch.object(llm, 'ask_text', side_effect=author), \
                        patch.object(llm, '_complete', side_effect=AssertionError('No paid model call')):
                    acceptance.generate(load(document(nested)), output, installed, workers=1)
                self.assertEqual(len(calls), 1)
                captured.append(calls[0])
        self.assertNotEqual(captured[0][0], captured[1][0])
        self.assertEqual(captured[0][1], captured[1][1])
        self.assertIn('Source parent requirement: "Restricted"', captured[0][0])
        self.assertNotIn('Source parent requirement:', captured[1][0])
