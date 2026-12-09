"""Local screenshot destinations survive Markdown punctuation without widening access."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from arcgen import requirements, vision


class RequirementImageTest(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.parent = Path(self.directory.name)
        self.root = self.parent / 'source'
        self.root.mkdir()

    def image(self, reference):
        path = self.root / reference
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (4, 4)).save(path)

    def load(self, text, children=None):
        data = {'id': 'Catalog', 'description': text, 'children': children or []}
        (self.root / 'requirements.yaml').write_text(json.dumps(data), encoding='utf-8')
        tree = requirements.load(self.root)
        self.assertEqual(tree.nodes['Catalog'].text, text)
        self.assertIn(text, requirements.prompt(tree))
        return tree

    def test_balanced_and_escaped_destinations_preserve_the_actual_file(self):
        cases = [
            ('panel(v2).png', 'panel(v2).png'),
            ('panel(v2(dark(detail))).png', 'panel(v2(dark(detail))).png'),
            (r'panel\(v2\).png', 'panel(v2).png'),
            (r'panel\).png', 'panel).png'),
            (r'panel\(.png', 'panel(.png'),
            ('<panel(v2).png>', 'panel(v2).png'),
            ('panel%28v2%29.png?theme=light#focus', 'panel(v2).png'),
            ('<screens/panel (v2).png>', 'screens/panel (v2).png'),
            (r'panel\(v2\).png "Caption (v2)"', 'panel(v2).png'),
            ("panel(v2).png 'Caption (v2)'", 'panel(v2).png'),
            (r'panel(v2).png "Caption \"quoted\""', 'panel(v2).png'),
            (r'panel(v2).png (Caption \(v2\))', 'panel(v2).png'),
            (r'<panel\>.png>', 'panel>.png'),
            ('panel%2528v2%2529.png', 'panel%28v2%29.png'),
        ]
        for destination, reference in cases:
            with self.subTest(destination=destination):
                self.image(reference)
                tree = self.load(f'Compare this screenshot: ![Panel]({destination})')
                self.assertEqual(tree.image_references(), [reference])

    def test_malformed_destination_is_not_repaired_into_a_different_image(self):
        for reference in ['panel(v2.png', 'panel(v2).png', 'panel.png', 'panel (v2).png']:
            self.image(reference)
        cases = [
            '![Panel](panel(v2.png)',
            '![Panel](panel(v2).png',
            '![Panel](<panel(v2).png)',
            '![Panel](<panel(v2).png>garbage)',
            '![Panel](panel(v2).png "Caption\')',
            '![Panel](panel(v2).png "Caption" garbage)',
            '![Panel](panel (v2).png)',
            '![Panel](panel(v2).png (Caption (nested)))',
            '[Ordinary link](panel(v2).png)',
        ]
        for text in cases:
            with self.subTest(text=text):
                self.assertEqual(self.load(text).image_references(), [])

    def test_decoding_still_checks_resolved_directory_and_file_type(self):
        self.image('panel(v2).png')
        self.image('../outside(v2).png')
        (self.root / 'linked(v2).png').symlink_to(self.parent / 'outside(v2).png')
        (self.root / 'document(v2).txt').write_text('ordinary text')
        targets = [
            '../outside(v2).png', '%2e%2e/outside(v2).png',
            'linked(v2).png', str(self.parent / 'outside(v2).png'),
            str(self.parent / 'outside(v2).png').replace('/', '%2f'),
            'https://example.test/panel(v2).png',
            r'https\://example.test/panel(v2).png',
            '//example.test/panel(v2).png', '#panel(v2).png',
            'missing(v2).png', 'document(v2).txt',
        ]
        for target in targets:
            with self.subTest(target=target):
                self.assertEqual(self.load(f'![Panel]({target})').image_references(), [])

    def test_complete_link_consumes_its_literal_title_even_for_ignored_images(self):
        self.image('panel(v2).png')
        self.image('unrelated.png')
        for target, expected in [
            ('panel(v2).png', ['panel(v2).png']),
            ('https://example.test/panel.png', []),
            ('missing.png', []), ('../outside.png', []), ('document.txt', []),
        ]:
            with self.subTest(target=target):
                text = f'![Panel]({target} "Literal example ![Other](unrelated.png)")'
                self.assertEqual(self.load(text).image_references(), expected)
        reference = 'panel ![Other](unrelated.png).png'
        self.image(reference)
        self.assertEqual(self.load(f'![Panel](<{reference}>)').image_references(), [reference])
        # A malformed candidate must not consume a later valid link.
        text = '![Broken](missing(v2.png)\n![Other](unrelated.png)'
        self.assertEqual(self.load(text).image_references(), ['unrelated.png'])

    def test_owner_metadata_and_cached_vision_receive_one_resolved_reference(self):
        reference = 'panel(v2).png'
        self.image(reference)
        text = ('![First](panel(v2).png) ![Second](panel\\(v2\\).png) '
                '![Third](<panel(v2).png> "Caption") ![Fourth](panel%28v2%29.png)')
        metadata = {'id': 'Screen', 'page': 'Editor', 'reference': reference}
        tree = self.load(text, [{'id': 'Editor', 'description': {'text': text, 'image': [metadata]}}])
        self.assertEqual(tree.nodes['Catalog'].images, [{'reference': reference}])
        self.assertEqual(tree.nodes['Editor'].images, [metadata])
        self.assertEqual(tree.nodes['Editor'].text, text)
        self.assertEqual(tree.image_references(), [reference])
        description = {'page_heading': 'Catalog', 'elements': ['Button: Save']}
        cache = self.parent / 'vision.json'
        with patch.object(vision.llm, 'ask_json', return_value=description) as model:
            result = vision.describe(self.root, tree.image_references(), cache)
            again = vision.describe(self.root, tree.image_references(), cache)
        self.assertEqual(model.call_count, 1)
        self.assertEqual(model.call_args.args[2], 'vision ' + reference)
        self.assertEqual(result, {reference: description})
        self.assertEqual(again, result)

    def test_literal_unclosed_title_opener_cannot_hide_the_next_image(self):
        self.image('actual.png')
        self.image('later.png')
        for target, expected in [
            ('actual.png', ['actual.png', 'later.png']),
            ('https://example.test/panel.png', ['later.png']),
            ('missing.png', ['later.png']),
        ]:
            with self.subTest(target=target):
                text = f'![First]({target} "The literal image opener is ![") ![Second](later.png)'
                self.assertEqual(self.load(text).image_references(), expected)

    def test_nesting_limit_does_not_truncate_a_path_or_hide_a_later_image(self):
        for depth in (32, 33):
            reference = 'panel' + '(' * depth + 'v2' + ')' * depth + '.png'
            self.image(reference)
            with self.subTest(depth=depth):
                text = f'![Deep]({reference})'
                self.assertEqual(self.load(text).image_references(), [reference] if depth == 32 else [])
                # Angle destinations contain literal parentheses; they have no nesting.
                self.assertEqual(self.load(f'![Deep](<{reference}>)').image_references(), [reference])
        self.image('later.png')
        text = '![Unclosed](' * 1000 + '\n![Later](later.png)'
        self.assertEqual(self.load(text).image_references(), ['later.png'])


if __name__ == '__main__':
    unittest.main()
