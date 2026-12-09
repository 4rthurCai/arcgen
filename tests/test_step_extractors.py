"""Opaque YAML step keys must survive source views without breaking clause readers."""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml

from arcgen import acceptance, acceptance_drafts, agent_tools, build_context, contract, entry, llm, requirements, scenario_checks
from arcgen.requirements import Requirement, Tree


OPAQUE = yaml.safe_load('''on: change
17: numbered
'17': literal
null: absent
2.5: fraction
2026-12-03: dated
!!binary YWJj: binary
'true': word
''')


def tree_with(step, text='An inventory.'):
    return Tree('R', {'R': Requirement('R', 'Inventory', text, None,
        scenarios=[{'id': 'CASE', 'steps': [step]}])})


class StepExtractorsTest(unittest.TestCase):
    def test_typed_keys_reach_build_and_author_without_changing_source(self):
        document = '''id: R
scenarios:
  - id: CASE
    steps:
      - id: READ
        Given: The inventory is open.
        When: Read its heading.
        Then: Inventory is visible.
'''
        document += ''.join('        ' + line + '\n' for line in yaml.safe_dump(OPAQUE).splitlines())
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'requirements.yaml').write_text(document)
            tree = requirements.load(root)
            before = copy.deepcopy(tree)
            views = [requirements.render(tree), requirements.prompt(tree),
                     build_context.render_free(tree, {}), build_context.render({'modules': []}, tree, {})]
            with patch.object(llm, 'ask_text', side_effect=RuntimeError('offline author boundary')) as author:
                acceptance.generate(tree, root, SimpleNamespace(result=lambda: {'ok': True}), workers=1)
            self.assertTrue(author.called)
            views.append(author.call_args.args[0])
            for text in views:
                prefix = '  Uninterpreted fields (YAML): '
                encoded = next(line[len(prefix):] for line in text.splitlines() if line.startswith(prefix))
                self.assertEqual(yaml.safe_load(json.loads(encoded)), OPAQUE)
                self.assertIn('Given: The inventory is open.', text)
            self.assertEqual(tree, before)
            self.assertEqual(requirements.scenario_counts(tree),
                             {'scenarios': 1, 'clauses': 3, 'scenarios_without_clauses': 0})

    def test_real_clauses_keep_their_evidence_beside_opaque_keys(self):
        base = {'id': 'READ', 'Given': 'Clipboard permission is granted. The file contents in JSON string notation are "a\\nb".',
                'When': 'Click the "Copy" button, then select each item in turn and reload the page.',
                'Then': 'The items are keyboard-accessible.'}
        description = 'Keyboard-accessible "Inventory"(role=region) contains "Item {id}"(role=button).'
        tree = tree_with(base, description)
        row = {'passed': False, 'failed_operation': {'operation': 'select', 'group': 'READ choice'}}
        first = {'exit': 0, 'passed': 1, 'total': 1, 'tests': {'OTHER flow': {'passed': True}}}
        second = {'exit': 1, 'passed': 0, 'total': 1, 'tests': {'CASE flow': row}}

        def evidence():
            node = tree.nodes['R']
            return [requirements.source_texts(node), requirements.scenario_file_inputs(node.scenarios),
                acceptance_drafts.sequential_steps(node.scenarios), acceptance_drafts.keyboard_records(node),
                list(acceptance_drafts.clipboard_copies(node)), contract.clicked_roles(node.scenarios),
                scenario_checks.from_tree(tree), scenario_checks.requires_reload([base]),
                acceptance._short_draft_steps(node.scenarios),
                acceptance_drafts.callback_assignment(node.scenarios[0], tree),
                acceptance.native_selection_note(node.scenarios[0], row, 'not a <select> element'),
                agent_tools._source_step(tree, 'CASE flow', 'READ choice'),
                agent_tools._replay_contract_note(tree, [('OTHER flow', {}), ('CASE flow', {})], [first, second])]

        expected = evidence()
        self.assertEqual(expected[1], {'CASE': 'a\nb'})
        self.assertEqual(expected[2], {'CASE': {'READ'}})
        self.assertTrue(expected[3])
        self.assertEqual(expected[4], ['CASE'])
        self.assertTrue(expected[5])
        self.assertTrue(expected[7])
        self.assertIn('Source Given:', expected[-1])
        base.update(OPAQUE)
        self.assertEqual(evidence(), expected)

    def test_unknown_fields_still_block_automatic_home_entry_inference(self):
        given = {'Given': 'Start on the home page.'}
        when = {'When': 'Activate "Help"(role=link) within Main navigation.'}
        for steps in ([{**given, **when}], [given, when]):
            tree = tree_with({}, 'A navigation landmark named Main navigation.')
            tree.nodes['R'].scenarios[0]['steps'] = copy.deepcopy(steps)
            self.assertEqual(len(entry.actions(tree)), 1)
            for key in OPAQUE:
                for index in range(len(steps)):
                    with self.subTest(key=key, index=index, split=len(steps) > 1):
                        annotated = copy.deepcopy(steps)
                        annotated[index][key] = 'Unknown entry condition.'
                        tree.nodes['R'].scenarios[0]['steps'] = annotated
                        self.assertEqual(entry.actions(tree), [])
                        self.assertEqual(entry.instructions(tree), '')

    def test_extensions_neither_trigger_actions_nor_erase_real_action_values(self):
        base = {'id': 'READ', 'Given': 'The table contains Name/Value rows. Entry-3 exists.',
                'When': 'The user pastes text from the context menu.', 'Then': 'Entry-3 remains visible.'}
        tree = tree_with(base, 'The external clipboard is supported. IDs in rows are independently identifiable visible text.')
        node = tree.nodes['R']
        self.assertEqual(acceptance_drafts.external_pastes(node), {'CASE': 'menu'})
        base.update(OPAQUE)
        self.assertEqual(acceptance_drafts.external_pastes(node), {'CASE': 'menu'})
        self.assertEqual(scenario_checks._given_columns([base]), ['Name', 'Value'])
        self.assertEqual(scenario_checks._remaining_row(base['Then'], node.text, [base]),
                         [{'remainingRowText': 'Entry-3'}])
        menu = {'id': 'OPEN', 'When': 'Open the menu, then click Details.', 'Then': 'The menu offers Details.', **OPAQUE}
        self.assertEqual(scenario_checks._landmark_actions([menu], '', set(), {}),
                         [{'actionScope': 'menu', 'entry': 'Details'}])
        node.scenarios[0]['steps'] = [{'id': 'READ', 'Then': 'The table is visible.',
            True: 'Clipboard permission is granted.', 17: 'The user pastes text from the context menu.',
            None: 'Click Copy and reload the page.'}]
        self.assertEqual(list(acceptance_drafts.clipboard_copies(node)), [])
        self.assertEqual(acceptance_drafts.external_pastes(node), {})
        self.assertFalse(scenario_checks.requires_reload(node.scenarios[0]['steps']))
        self.assertEqual(requirements.source_texts(node), [node.text, 'The table is visible.'])

    def test_case_insensitive_view_retains_order_duplicate_cases_and_values(self):
        values = {'Given': 'First.', True: ['opaque'], 'given': 'Second.', 17: {'When': 'Literal.'}}
        before = copy.deepcopy(values)
        items = list(requirements.step_items(values))
        self.assertEqual(items, [('given', 'First.'), (True, ['opaque']), ('given', 'Second.'), (17, {'When': 'Literal.'})])
        self.assertEqual(values, before)
        self.assertEqual(requirements.source_texts(tree_with(values).nodes['R']), ['An inventory.', 'First.', 'Second.'])


if __name__ == '__main__':
    unittest.main()
