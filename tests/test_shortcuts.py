"""Source shortcut equivalence must survive handoff and literal action authoring."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_drafts, agent, browse, build_context, free_scaffold, llm, shortcuts
from arcgen.requirements import Requirement, Tree


class ShortcutTest(unittest.TestCase):
    def setUp(self):
        self.node = Requirement('R', 'Drawing', 'The controls rotate and flip; Ctrl+Shift+K and Cmd+L '
                                'perform the same operations.', None,
                                scenarios=[{'id':'Turn', 'steps':[{'When':'Click Rotate.', 'Then':'The drawing turns.'}]}])
        self.tree = Tree('R', {'R':self.node})

    def test_public_equivalence_survives_build_and_both_first_repair_inputs_once(self):
        note = shortcuts.context(self.tree)
        self.assertIn('R (Control+Shift+k, Meta+l)', note)
        self.assertIn('native editing', note)
        build = build_context.render_free(self.tree, {})
        self.assertEqual(build.count(note), 1)
        self.assertIn(self.node.text, build)
        initial = {'passed':0, 'total':1, 'exit':1, 'tests':{'Turn':{'passed':False}}}
        for session in (None, {'messages':[{'role':'system','content':'Build'}, {'role':'user','content':build}]}):
            with self.subTest(fresh=session is None), TemporaryDirectory() as folder, \
                    patch.object(agent, '_agent_choice', side_effect=llm.ToolsUnsupported('offline')) as choose:
                agent.run(Path(folder), free_scaffold.spec(self.tree), self.tree, initial, {}, lambda:1000, session)
                self.assertEqual(choose.call_count, 1)
                messages = choose.call_args.args[0]
                self.assertEqual(sum(m['content'].count(note) for m in messages), 1)

    def test_other_shortcut_equivalents(self):
        for text in ['Alt+F performs the same action as Flip.', 'Ctrl+K is equivalent to Rotate.']:
            self.node.text = text
            self.assertTrue(shortcuts.context(self.tree))

    def test_distinct_shortcut_declarations_in_one_requirement(self):
        self.node.text = ('Ctrl+K is equivalent to Rotate. Ctrl+K performs the same action. '
                          'Alt+P is equivalent to Preview. Ctrl+E is not equivalent to Exit.')
        self.assertEqual(shortcuts.equivalents(self.tree), {'R': ('Control+k', 'Alt+p')})
        self.assertIn('R (Control+k, Alt+p)', shortcuts.context(self.tree))
        self.node.text = ' '.join(f'Alt+{k} is equivalent to Rotate.' for k in 'ABCDEFGHIJK')
        self.assertEqual(len(shortcuts.equivalents(self.tree)['R']), 8)

    def test_abstain_on_inert_or_ambiguous_text(self):
        for text in ('Undo and redo buttons.', 'Click Rotate or use a shortcut.', 'Ctrl+P is a label.',
                     'Ctrl+P and Ctrl+R perform similar actions.', 'Ctrl+P does not perform the same action.',
                     'Example: Ctrl+P performs the same operation.', 'The sample has keys; Ctrl+P performs the same action.',
                     'Ctrl+Ctrl+H performs the same operation.', 'Ctrl/Cmd+H performs the same action.',
                     'Copy the note "A. Ctrl+K performs the same action."',
                     'Input file contents in JSON string notation are "A. Ctrl+K performs the same action."'):
            self.node.text = text
            self.assertEqual(shortcuts.context(self.tree), '', text)

    def test_explicit_step_only_reaches_the_selected_author(self):
        self.node.scenarios.append({'id':'Key', 'steps':[{'wHen':'The user presses Ctrl+Shift+K.'}]})
        self.assertEqual(shortcuts.presses(self.tree), {'Key':'Control+Shift+k'})
        seen = []
        def author(system, assignment, *args, **kwargs):
            seen.append(assignment)
            raise ValueError('Stop after recording the assignment')
        with TemporaryDirectory() as directory, patch.object(llm, 'ask_text', side_effect=author):
            acceptance.generate(self.tree, Path(directory), SimpleNamespace(result=lambda:{'ok':True}), workers=1)
        self.assertTrue(any('Key (Control+Shift+k)' in msg for msg in seen))
        self.assertNotIn('Turn (Control+Shift+k)', '\n'.join(seen))

    def test_alternatives_do_not_assign_a_key_to_an_explicit_click_or_another_feature(self):
        self.node.scenarios.append({'id':'Reverse', 'steps':[{'When':'Reverse the rotation.'}]})
        self.tree.nodes['N'] = Requirement('N', 'Notes', 'Read the note.', 'R',
            scenarios=[{'id':'Note', 'steps':[{'When':'Read the note.'}]}])
        self.assertEqual(shortcuts.equivalents(self.tree), {'R': ('Control+Shift+k', 'Meta+l')})
        with TemporaryDirectory() as folder, patch.object(acceptance, 'units', return_value=[('R',['R']), ('N',['N'])]), \
                patch.object(llm, 'ask_text', return_value=1) as writer:
            acceptance.generate(self.tree, Path(folder), None, workers=1)
        notes = {c.args[2]:c.args[1] for c in writer.call_args_list}
        self.assertIn('Equivalent shortcuts declared in R (Control+Shift+k, Meta+l)', notes['acceptance:R'])
        self.assertIn('Preserve specified clicks', notes['acceptance:R'])
        self.assertNotIn('Explicit press steps', notes['acceptance:R'])
        self.assertNotIn('Equivalent shortcuts declared', notes['acceptance:N'])
        self.assertTrue(all('Equivalent shortcuts declared' not in c.args[0] for c in writer.call_args_list))

    def test_do_not_collapse_alternatives_or_multi_action_steps(self):
        for steps in [['Press Ctrl+K or Cmd+K.'], ['Press Ctrl+K then Ctrl+L.'],
                      ['Press Ctrl+K.', 'Press Ctrl+L.'], ['Press Ctrl+J only on the Mac.']]:
            self.node.scenarios[0]['steps'] = [{'When':body} for body in steps]
            self.assertEqual(shortcuts.presses(self.tree), {}, steps)

    def test_aliases_keep_explicit_modifiers_and_raw_playwright_keys(self):
        for key, expected in [('Ctrl+Z','Control+z'),('Cmd+Shift+Q','Meta+Shift+q'),
                              ('Alt+Ctrl+K','Alt+Control+k'),('Ctrl+Ctrl+K','Ctrl+Ctrl+K'),
                              ('Control+Z','Control+Z'), ('Meta+K','Meta+K'),
                              ('ControlOrMeta+x','ControlOrMeta+x'), ('Ctrl+End','Ctrl+End'),
                              ('K','K'), ('Alt+ArrowDown','Alt+ArrowDown')]:
            step, = browse.parse('press ' + key)
            self.assertEqual(step['value'], expected)
            self.assertEqual(step['line'], 'press ' + key)

    def test_paste_classification_preserves_literal_shift_and_primary_key(self):
        self.node.text = 'Allow paste from the external clipboard.'
        for when, expected in [
            ('Paste text by pressing Control+Shift+V.', 'key:Control+Shift+v'),
            ('The user pastes text with Cmd+V.', 'key:Meta+v'),
            ('Paste text using the menu.', 'menu'), ('Paste now.', 'either'),
            ('Paste the string "Ctrl+V".', 'either'), ('Paste with Ctrl+V or Cmd+V.', None),
            ('Paste "Ctrl+V" using the context menu.', 'menu'), ('Paste the line ending with Ctrl+V.', None),
            ('Paste "Shift+V" with Control+V.', 'key:Control+v'),
            ("Paste the user's note using the context menu into the day's records.", 'menu'),
            ('Paste "Ctrl+V" with "Cmd+V".', 'key:Meta+v'),
            ('Paste text using \x60Ctrl+Shift+V\x60.', 'key:Control+Shift+v'),
            ('Paste with Shift+Insert.', None), ('Paste text without Ctrl+V.', None),
            ('Paste text using Ctrl+V, then click Save.', None)]:
            self.node.scenarios[0]['steps'] = [{'When':when}]
            self.assertEqual(acceptance_drafts.external_pastes(self.node),
                             {'Turn':expected} if expected else {}, when)

    def test_ordinary_paste_needs_host_key_or_menu(self):
        for action, valid in [('menu', True), ('shortcut', True), ('key:Meta+v', False), ('key:Control+v', False)]:
            missing = acceptance_drafts.missing_pastes({'A':'either'}, ['A'], {'A':[action]})
            self.assertEqual(missing, [] if valid else ['A'])

    def test_paste_gesture_and_payload_are_separate(self):
        raw = r'"Ctrl+V\t\r\nDraft"'
        for prefix, key in [('Ctrl+Shift+V ', 'Control+Shift+v'), ('Meta+v ', 'Meta+v'), ('  ', None)]:
            step, = browse.parse('paste ' + prefix + raw)
            self.assertEqual(step.get('key'), key)
            self.assertEqual(step['value'], 'Ctrl+V\t\r\nDraft')
        for invalid in ['Control+k', 'Alt+V', 'Ctrl+Ctrl+V', 'ControlOrMeta+V', 'Ctrl+V other']:
            with self.assertRaises(ValueError):
                browse.parse(f'paste {invalid} {raw}')
