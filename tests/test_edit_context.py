"""Rejected exact edits expose bounded current evidence, never approximate edits."""

import unittest

from arcgen.edit_context import MAX_CHARS, mismatch


class EditContextTest(unittest.TestCase):
    def test_indentation_change_shows_current_source(self):
        current = 'function view() {\n  return (\n    <Panel open={drawer}>Ready</Panel>\n  );\n}'
        result = mismatch(current, '      <Panel open={drawer}>Ready</Panel>')
        self.assertIn('found 0 matches', result)
        self.assertIn('not exact matches', result)
        self.assertIn('3:     <Panel open={drawer}>Ready</Panel>', result)

    def test_ambiguous_matches_are_located_and_not_selected(self):
        result = mismatch('before\nsubmit();\nmiddle\nsubmit();\nafter', 'submit();')
        self.assertIn('found 2 matches', result)
        self.assertIn('2: submit();', result)
        self.assertIn('4: submit();', result)
        self.assertIn('No edit applied', result)

    def test_irrelevant_and_empty_requests_do_not_dump_source(self):
        current = 'const drawer = "private draft";'
        for old in ['', 'absentIdentifier()', '{}']:
            with self.subTest(old=old):
                self.assertNotIn('private draft', mismatch(current, old))

    def test_large_lines_and_repeated_matches_are_bounded(self):
        current = '\n'.join('const target = "' + 'x' * 5000 + '";' for _ in range(100))
        result = mismatch(current, 'target')
        self.assertLessEqual(len(result), MAX_CHARS)
        self.assertIn('truncated', result)
        self.assertIn('found 100 matches', result)

    def test_source_line_matching_ignores_indentation_only_for_ranking(self):
        current = '\n'.join(['const drawer = null;'] + ['// filler'] * 20 + ['  {drawer && ('])
        result = mismatch(current, '     {drawer && (')
        self.assertIn('22:   {drawer && (', result)
        self.assertIn('found 0 matches', result)

    def test_best_location_survives_long_earlier_context(self):
        lines = ['// ' + 'x' * 280 for _ in range(45)]
        lines[3] = 'const drawer = null;'
        lines[13] = 'console.log(drawer);'
        lines[41] = '  {drawer && ('
        result = mismatch('\n'.join(lines), '     {drawer && (')
        self.assertIn('42:   {drawer && (', result)
        self.assertLessEqual(len(result), MAX_CHARS)


if __name__ == '__main__':
    unittest.main()
