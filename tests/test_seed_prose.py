"""Source-loaded controls for dataset boundaries in auxiliary requirement views."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arcgen import build_context, contract, entry, hook_rules, requirements, seeds, source_copy, wording
from arcgen.agent_tools import Tools
from arcgen.hooks import Context


class SeedProseTest(unittest.TestCase):
    def load(self, description='', given='', when='', then=''):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        source = {'id':'R', 'description':{'text':description}, 'scenarios':[
            {'id':'S', 'steps':[{'id':'P', 'Given':given, 'When':when, 'Then':then}]}]}
        (root / 'requirements.yaml').write_text(json.dumps(source, ensure_ascii=False))
        tree = requirements.load(root)
        rendered = requirements.prompt(tree)
        for value in (description, given, when, then):
            if value:
                self.assertIn(value, rendered, 'the original source must remain in the model input')
        return tree

    def home(self, given):
        return self.load('A navigation landmark named Workshop.', given,
            'Activate "Calibrate"(role=button) within Workshop.')

    def test_literal_heading_words_do_not_truncate_controls_or_actions(self):
        tree = self.load('A button named "Seed prerequisites". A button named "Continue".',
            'The visitor is on the setup page.', 'Click the "Seed prerequisites" button.',
            'The "Continue" button is visible.')
        self.assertEqual([(p['name'], p['role']) for p in contract.index(tree).values()],
            [('Seed prerequisites', 'button'), ('Continue', 'button')])
        self.assertIn('Seed prerequisites', {p['name'] for p in source_copy.catalog(tree).values()})
        self.assertEqual(contract.clicked_roles(tree.nodes['R'].scenarios),
            {'S':{'P':{'Seed prerequisites':'button'}}})
        self.assertIn('Continue', wording.names(tree))

    def test_seed_tail_keeps_existing_record_and_blocks_fresh_home_inference(self):
        given = ('Start on the home page.\nSeed prerequisites:\n'
            '- hangars: [{"name":"North Annex"}]\n'
            'An existing job named "Relay inspection" is already open.')
        tree = self.home(given)
        self.assertEqual(entry.actions(tree), [])
        self.assertEqual(requirements.existing_record_values(tree),
            {'North Annex':'S', 'Relay inspection':'S'})
        self.assertEqual(seeds.extract(tree), ({'hangars':[{'name':'North Annex'}]}, []))

    def test_documented_seed_only_preconditions_remain_eligible(self):
        for header in ('Seed prerequisites:', 'Seed prerequisites (prepared before this scenario):'):
            for newline in ('\n', '\r\n'):
                given = newline.join(['Start on the home page.', header,
                    '- hangars: [{"name":"North Annex"}]', ''])
                with self.subTest(header=header, newline=repr(newline)):
                    targets = entry.actions(self.home(given))
                    self.assertEqual([(p['name'], p['roles']) for p in targets], [('Calibrate', ['button'])])

    def test_unknown_qualifier_and_empty_metadata_do_not_certify_home(self):
        cases = ['Seed prerequisites (only if authenticated):\n- records: []',
                 'Seed prerequisites:\n',
                 'Seed prerequisites:\n- records: []\nSeed prerequisites:\n',
                 'Seed prerequisites:\n- records: []\nThe visitor is now signed in.']
        for data in cases:
            with self.subTest(data=data):
                self.assertEqual(entry.actions(self.home('Start on the home page.\n' + data)), [])

    def test_invalid_data_supplies_neither_ui_obligations_nor_home_evidence(self):
        cases = ['[{"hint":"The “Decoy”(role=button)",}]',
                 '[\n {"hint":"The “Decoy”(role=button)",}\n]',
                 '[}\n {"hint":"The “Decoy”(role=button)"}\n]',
                 '{]\n "hint":"The “Decoy”(role=button)"\n}',
                 '[{"hint":"The “Decoy”(role=button)"}',
                 '[{"hint":"The “Decoy”(role=button)","amount":NaN}]']
        for value in cases:
            with self.subTest(value=value):
                given = 'Start on the home page.\nSeed prerequisites:\n- records: ' + value
                tree = self.home(given)
                self.assertEqual(entry.actions(tree), [])
                self.assertNotIn('Decoy', {p['name'] for p in contract.index(tree).values()})
                self.assertNotIn('Decoy', {p['name'] for p in source_copy.catalog(tree).values()})
                self.assertNotIn('Decoy', wording.names(tree))

    def test_valid_and_invalid_bounded_data_preserve_later_ui_prose(self):
        for value in ('[{"hint":"The “Decoy”(role=button)"}]',
                      '[{"hint":"The “Decoy”(role=button)",}]',
                      '[}\n {"hint":"The “Decoy”(role=button)"}\n]'):
            with self.subTest(value=value):
                given = ('Seed prerequisites:\n- records: ' + value
                    + '\nThe "Editor"(role=dialog) contains the "Continue"(role=button).')
                tree = self.load(given=given)
                names = {p['name'] for p in contract.index(tree).values()}
                self.assertEqual(names, {'Editor', 'Continue'})
                catalog = source_copy.catalog(tree)
                scoped = [p for p in catalog.values() if p['name'] == 'Continue' and p.get('scope')]
                self.assertEqual(len(scoped), 1)
                self.assertEqual(catalog[scoped[0]['scope']]['name'], 'Editor')

    def test_only_citation_view_preserves_offsets_and_multiline_seed_is_unverified(self):
        text = ('Prefix.\r\nSeed prerequisites:\r\n- notes: [\r\n'
            '  {"hint":"The “Decoy”(role=button)","symbol":"[}\\\""}\r\n]\r\n'
            'The "Actual"(role=button) is visible.')
        view, complete = seeds.prose_view(text, preserve_offsets=True)
        self.assertFalse(complete)
        self.assertEqual(len(view), len(text))
        self.assertEqual([i for i,c in enumerate(view) if c in '\r\n'],
            [i for i,c in enumerate(text) if c in '\r\n'])
        self.assertEqual(view.index('The "Actual"'), text.index('The "Actual"'))
        self.assertNotIn('Decoy', view)
        tree = self.load(description=text, given=text, when=text, then=text)
        compact, complete = seeds.prose_view(text)
        self.assertFalse(complete)
        self.assertLess(len(compact), len(view))
        self.assertEqual(requirements.prose_texts(tree.nodes['R']), [text, compact, text, text])
        self.assertEqual(requirements.prose_texts(tree.nodes['R'], preserve_offsets=True),
            [text, view, text, text])
        self.assertEqual(seeds.extract(tree), ({}, []))
        self.assertEqual(entry.actions(self.home(text.replace('Prefix.', 'Start on the home page.'))), [])

    def test_large_data_does_not_create_large_regex_input_or_join_prose(self):
        given = ('Start on the home page.\nSeed prerequisites:\n- records: '
            + json.dumps([{'note':'x' * 8000}]) + '\nThe "Continue"(role=button) is visible.')
        view, complete = seeds.prose_view(given)
        self.assertTrue(complete)
        self.assertLess(len(view), 100)
        self.assertEqual(view.count('\n'), given.count('\n'))
        self.assertIn('\nThe "Continue"', view)
        tree = self.load(given=given)
        self.assertEqual([p['name'] for p in contract.index(tree).values()], ['Continue'])

    def test_nested_multiline_data_cannot_certify_startup_records(self):
        given = 'Start on the home page.\nSeed prerequisites:\n- users: {"ids": [7]\n, "count": 1}\n'
        tree = self.home(given)
        self.assertFalse(seeds.prose_view(given)[1])
        self.assertEqual(seeds.extract(tree), ({}, []))
        self.assertEqual(entry.actions(tree), [])

    def test_structured_metadata_members_are_not_static_ui_but_suffix_is(self):
        for data in ('{"old@example.net":"new+revision@example.net"}',
                     '{\n "old@example.net": {"destinations":["new+revision@example.net"]}\n}',
                     '{"action":"Click Decoy", "hint":"Placeholder text Decoy"}'):
            with self.subTest(data=data):
                given = ('Seed prerequisites:\n- users: []\nIdentity map: ' + data
                    + '. Use the new identity; show "Ready!" and a "Sign in"(role=button).')
                tree = self.load(given=given)
                names = {p['name'] for p in source_copy.catalog(tree).values()}
                self.assertEqual(names, {'Ready!', 'Sign in'})
                self.assertEqual(wording.names(tree), {'Ready!':{'quoted'}})
                self.assertIn('Use the new identity', requirements.prose_texts(tree.nodes['R'])[1])

    def test_json_filter_keeps_explicit_declarations_quoted_examples_and_string_lists(self):
        tree = self.load('Use the "Mode: JSON"(role=button). Options are ["Open...", "Save?"]. '
            'The page displays "Ready!" after the example {"value":"data@example.net"}.')
        self.assertEqual({p['name'] for p in source_copy.catalog(tree).values()},
            {'Mode: JSON', 'Open...', 'Save?', 'Ready!'})
        example = 'A quoted example ' + json.dumps('{"value":"data@example.net"}') + ' ends here.'
        self.assertEqual(source_copy.literal_prose(example), example)

    def test_unpaired_prose_quotes_do_not_hide_structured_data_boundaries(self):
        for prefix in ('The dial is 5" across.\n', '\\"' * 8000 + '\n'):
            given = prefix + 'Identity map: {"old@example.net":"new@example.net"}. Show "Ready!".'
            view = source_copy.literal_prose(given)
            self.assertEqual(view, prefix + 'Identity map:  . Show "Ready!".')
            self.assertNotIn('old@example.net', wording.names(self.load(given=given)))

    def test_inline_heading_and_ordinary_json_examples_remain_source(self):
        cases = ['A button named "Seed prerequisites" displays these examples:\n- records: []',
                 'Start on the home page. Seed prerequisites:\n- records: []',
                 'A registry example:\n- records: [{"name":"North Annex"}]',
                 'The uploaded file contents in JSON string notation are '
                 + json.dumps('Seed prerequisites:\n- records: []') + '.']
        for text in cases:
            with self.subTest(text=text):
                self.assertEqual(seeds.prose_view(text), (text, True))
                self.assertEqual(requirements.prose_texts(self.load(given=text).nodes['R'])[1], text)

    def test_example_and_conditional_headers_do_not_invent_startup_records(self):
        cases = [
            'The database starts empty. Its sample heading is Seed prerequisites:\n'
            '- samples: [{"name":"Amber sample"}]',
            'Seed prerequisites (only while training mode is active):\n'
            '- samples: [{"name":"Amber sample"}]',
            'Seed prerequisites (not loaded at startup):\n'
            '- samples: [{"name":"Amber sample"}]',
            'Seed prerequisites for the uploaded example:\n'
            '- samples: [{"name":"Amber sample"}]',
        ]
        for given in cases:
            with self.subTest(given=given), TemporaryDirectory() as directory:
                tree = self.load(given=given)
                self.assertEqual(seeds.extract(tree), ({}, []))
                self.assertEqual(seeds.render(tree), '')
                self.assertIn(given, build_context.render_free(tree, {}))
                self.assertEqual(seeds.missing(Path(directory), tree), [])
                tools = Tools(Path(directory), {'free': True, 'modules': []}, tree, {}, lambda: 60)
                self.assertIsNone(hook_rules.source_coverage(Context(tools, 'build'), 'finish'))

    def test_startup_headers_reset_scope_without_erasing_qualified_source(self):
        given = ('Seed prerequisites:\n- supplies: [{"name":"Canvas"}]\n'
            'Seed prerequisites (only while training mode is active):\n'
            '- supplies: [{"name":"Amber sample"}]\n'
            '  Seed prerequisites (prepared before this scenario):\r\n'
            '  - supplies: [{"name":"Brush"}]\r\n')
        tree = self.load(given=given)
        self.assertEqual(seeds.extract(tree), ({'supplies': [{'name':'Canvas'}, {'name':'Brush'}]}, []))
        self.assertEqual(requirements.existing_record_values(tree), {'Canvas':'S', 'Brush':'S'})
        self.assertNotIn('Amber sample', seeds.render(tree))
        self.assertIn(given.strip(), build_context.render_free(tree, {}))

    def test_given_pointer_cannot_hide_ambiguity_with_a_qualified_dataset(self):
        current = [{'id':i, 'name':f'Canvas {i}', 'note':'retained ' * 8} for i in range(12)]
        sample = [{'id':i, 'name':f'Sample {i}'} for i in range(12)]
        for header in ('Seed prerequisites (only while training mode is active):',
                       'Its sample heading is Seed prerequisites:'):
            with self.subTest(header=header):
                given = (header + '\n- supplies: ' + json.dumps(sample)
                    + '\nSeed prerequisites:\n- supplies: ' + json.dumps(current))
                tree = self.load(given=given)
                self.assertEqual(seeds.extract(tree), ({'supplies': current}, []))
                rendered = seeds.render(tree, seed_refs={})
                self.assertNotIn('Given in P', rendered)
                self.assertIn('"name":"Canvas 11"', rendered)
                self.assertNotIn('"name":"Sample 11"', rendered)
                shared = seeds.render(tree, seed_refs={seeds._compact(current): '[[seed:2]]'})
                self.assertIn('"supplies": [[seed:2]]', shared)
                self.assertNotIn('Given in P', shared)

    def test_source_excerpt_uses_original_bytes_at_the_real_declaration(self):
        given = ('Seed prerequisites:\n- examples: [{"note":"Continue"}]\n'
            'The “Continue”(role=button) is within the editor.')
        tree = self.load(given=given)
        pair, = contract.index(tree).values()
        excerpt = contract.declared_in(tree, pair)
        self.assertIn('is within the editor', excerpt)
        self.assertIn('examples:', excerpt, 'source excerpts quote original context, not padded views')


if __name__ == '__main__':
    unittest.main()
