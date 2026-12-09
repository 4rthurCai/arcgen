"""Referenced source must reach module calls without transferring implementation ownership."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import codegen, files, llm, requirements, spec
from arcgen.requirements import Requirement, Tree


class ModuleDependencyTest(unittest.TestCase):
    def setUp(self):
        self.tree = Tree('ROOT', {
            'ROOT': Requirement('ROOT', 'Documents', 'Shared source convention.', None,
                children=['GROUP', 'POLICY', 'CLOCK', 'OTHER'], images=[{'reference': 'shared.png'}]),
            'GROUP': Requirement('GROUP', 'Editing', 'Rules for editors.', 'ROOT', children=['WRITE', 'PEER']),
            'WRITE': Requirement('WRITE', 'Write', '"Save"(role=button) saves the selected document.', 'GROUP',
                images=[{'reference': 'write.png'}]),
            'PEER': Requirement('PEER', 'Archive', 'Archive policy is separate.', 'GROUP'),
            'POLICY': Requirement('POLICY', 'Review policies', 'Review applicability is defined below.', 'ROOT',
                children=['CURRENT', 'STANDING'], images=[{'reference': 'policies.png'}]),
            'CURRENT': Requirement('CURRENT', 'Version approval',
                'Saving a new revision requires another approval. "Review"(role=button) opens its history.',
                'POLICY', scenarios=[{'id': 'REVIEW', 'steps': [{'id': 'READ', 'Given': 'Revision v2 is open.',
                    'When': 'Open Review.', 'Then': 'The earlier approval remains in history.'}]}],
                images=[{'reference': 'shared.png'}]),
            'STANDING': Requirement('STANDING', 'Standing approval', 'Approvals survive revisions.', 'POLICY'),
            'CLOCK': Requirement('CLOCK', 'Timing', 'The timeline orders events by their creation time.', 'ROOT'),
            'OTHER': Requirement('OTHER', 'Unrelated', 'Unrelated business rule.', 'ROOT',
                images=[{'reference': 'unrelated.png'}]),
        })
        self.module = {'id': 'editor', 'requirements': ['WRITE'],
            'pages': [{'component': 'EditorPage', 'route': '/edit', 'ui': {'WRITE:1': 'editor'}}]}
        self.other = {'id': 'policies', 'requirements': ['POLICY'],
            'pages': [{'component': 'PolicyPage', 'route': '/policies', 'ui': {'CURRENT:1': 'policies'}}]}
        self.value = {'modules': [self.module, self.other]}
        self.images = {name: {'elements': [caption]} for name, caption in [
            ('shared.png', 'Shared illustration'), ('write.png', 'Editor illustration'),
            ('policies.png', 'Policy illustration'), ('unrelated.png', 'Unrelated illustration')]}

    def context(self):
        return codegen._module_context(self.value, self.module, self.tree, self.images)

    def test_explicit_sibling_source_scenarios_and_images_without_ownership(self):
        self.tree.nodes['WRITE'].dependencies = ['CURRENT', 'unknown-source']
        before = deepcopy((self.tree, self.value, self.images))
        message = self.context()
        self.assertIn('Depends on: CURRENT, unknown-source', message)
        for text in ('Saving a new revision requires another approval.', 'Review applicability is defined below.',
                     'Scenario REVIEW:', 'The earlier approval remains in history.', 'Policy illustration'):
            self.assertEqual(message.count(text), 1, text)
        self.assertIn('Additional dependency context only: ["POLICY", "CURRENT"]', message)
        self.assertIn('These references do not assign files or UI', message)
        self.assertNotIn('Approvals survive revisions.', message)
        self.assertNotIn('Unrelated business rule.', message)
        self.assertNotIn('Unrelated illustration', message)
        self.assertEqual(message.count('Shared source convention.'), 1)
        self.assertEqual(message.count('Shared illustration'), 1)
        self.assertNotIn('- CURRENT:1:', message.split('Exact role/name checklist:', 1)[1])
        self.assertNotIn('frontend/src/pages/PolicyPage.tsx', message)
        self.assertEqual((self.tree, self.value, self.images), before)
        self.assertFalse(spec.owns(self.module, 'frontend/src/pages/PolicyPage.tsx'))

    def test_transitive_cycle_and_diamond_are_finite_and_keep_source_order(self):
        self.tree.nodes['WRITE'].dependencies = ['CURRENT', 'CLOCK', 'CURRENT']
        self.tree.nodes['CURRENT'].dependencies = ['CLOCK']
        self.tree.nodes['CLOCK'].dependencies = ['CURRENT', 'WRITE', 'unresolved']
        message = self.context()
        for rid, node in self.tree.nodes.items():
            if rid not in ('PEER', 'STANDING', 'OTHER'):
                self.assertEqual(message.count(f'{rid}: {node.name}\n'), 1)
        self.assertLess(message.index('CURRENT: Version approval\n'), message.index('CLOCK: Timing\n'))
        self.assertIn('Depends on: CURRENT, WRITE, unresolved', message)
        self.assertNotIn('Archive policy is separate.', message)
        self.assertNotIn('Approvals survive revisions.', message)

    def test_visible_ancestor_expands_only_when_explicitly_targeted(self):
        plain = self.context()
        self.assertIn('Rules for editors.', plain)
        self.assertNotIn('Archive policy is separate.', plain)
        self.tree.nodes['WRITE'].dependencies = ['GROUP']
        targeted = self.context()
        self.assertIn('Archive policy is separate.', targeted)
        self.assertNotIn('Unrelated business rule.', targeted)
        self.assertIn('Additional dependency context only: ["PEER"]', targeted)
        self.tree.nodes['WRITE'].dependencies = ['ROOT']
        all_source = self.context()
        for node in self.tree.nodes.values():
            self.assertIn(node.text, all_source)
        self.assertNotIn('frontend/src/pages/PolicyPage.tsx', all_source)

    def test_dependencies_from_source_ancestors_and_delegated_ui(self):
        self.tree.nodes['GROUP'].dependencies = ['CURRENT']
        self.tree.nodes['POLICY'].dependencies = ['CLOCK']
        message = self.context()
        self.assertIn(self.tree.nodes['CURRENT'].text, message)
        self.assertIn(self.tree.nodes['CLOCK'].text, message)
        self.assertNotIn(self.tree.nodes['STANDING'].text, message)
        self.tree.nodes['GROUP'].dependencies = []
        self.tree.nodes['CURRENT'].dependencies = ['CLOCK']
        self.other['pages'][0]['ui']['CURRENT:1'] = 'editor'
        message = self.context()
        self.assertIn('On PolicyPage (/policies): CURRENT:1 "Review" (role=button), implemented by editor.', message)
        self.assertIn(self.tree.nodes['CLOCK'].text, message)
        self.assertNotIn(self.tree.nodes['STANDING'].text, message)
        self.assertNotIn('frontend/src/pages/PolicyPage.tsx', message)

    def test_unresolved_and_already_included_references_change_only_the_source_line(self):
        before = self.context()
        self.tree.nodes['WRITE'].dependencies = ['WRITE', 'unresolved']
        after = self.context()
        expected = before.replace('#### WRITE: Write\n',
            '#### WRITE: Write\nDepends on: WRITE, unresolved\n')
        self.assertEqual(after, expected)
        self.assertNotIn('Additional dependency context', after)

    def test_assignment_to_parent_keeps_descendants_and_their_dependencies(self):
        self.module['requirements'] = ['GROUP']
        self.tree.nodes['PEER'].dependencies = ['CURRENT']
        message = self.context()
        for rid in ('WRITE', 'PEER', 'CURRENT'):
            self.assertIn(self.tree.nodes[rid].text, message)
        self.assertNotIn(self.tree.nodes['STANDING'].text, message)

    def test_real_generation_and_repair_calls_distinguish_opposite_policies(self):
        self.tree.nodes['WRITE'].dependencies = ['CURRENT']
        first = self.tree.nodes['CURRENT'].text
        second = first.replace('requires another approval', 'keeps existing approvals current')
        messages = []

        def author(system, user, label, parse, **options):
            messages.append((label, user))
            bodies = {path: ('export function register() {}\n' if path.startswith('backend/')
                            else 'export default function EditorPage() { return null; }\n')
                      for path in spec.module_files(self.module, self.value)}
            return parse(files.format_blocks(bodies))

        for policy in (first, second):
            self.tree.nodes['CURRENT'].text = policy
            with TemporaryDirectory() as directory, patch.object(llm, 'ask_text', side_effect=author):
                output = Path(directory)
                written = codegen.generate_module(self.value, self.module, self.tree, self.images, output)
                self.assertEqual(set(written), set(spec.module_files(self.module, self.value)))
                codegen.repair_module(self.value, self.module, self.tree, self.images, output,
                                      'Verify this module against its source.', 'repair')
                foreign = 'frontend/src/pages/PolicyPage.tsx'
                with self.assertRaises(ValueError):
                    codegen._Collector(self.value, self.module, output, required=False)(
                        files.format_blocks({foreign: 'export default function PolicyPage() { return null; }'}))
                self.assertFalse((output / foreign).exists())
        self.assertEqual(len(messages), 4)
        self.assertEqual([label for label, _ in messages],
                         ['module editor full', 'repair editor'] * 2)
        for original, changed in zip(messages[:2], messages[2:]):
            self.assertIn(first, original[1])
            self.assertIn(second, changed[1])
            self.assertEqual(original[1].replace(first, second), changed[1])
            self.assertIn('Policy illustration', changed[1])
            self.assertIn('Scenario REVIEW:', changed[1])
            self.assertNotIn('frontend/src/pages/PolicyPage.tsx', changed[1])


if __name__ == '__main__':
    unittest.main()
