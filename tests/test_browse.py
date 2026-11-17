"""The browse tool: its step syntax, its report, and where it exists."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arcgen import browse, scaffold
from arcgen.agent_tools import schema


class BrowseTest(unittest.TestCase):
    def test_steps_locate_as_graders_do(self):
        steps = browse.parse('goto /\nclick link Login\nfill Email = a@b.c\nfill textbox "Password" = x\n'
            'select Nationality = China\ncheck checkbox I agree\nexpect text Login successful\nclick Sign in\npress Enter')
        self.assertEqual([(s['op'], s.get('by'), s.get('name'), s.get('value')) for s in steps], [
            ('goto', None, None, '/'), ('click', 'link', 'Login', None), ('fill', 'label', 'Email', 'a@b.c'),
            ('fill', 'textbox', 'Password', 'x'), ('select', 'label', 'Nationality', 'China'),
            ('check', 'checkbox', 'I agree', None), ('expect', 'text', 'Login successful', None),
            ('click', 'text', 'Sign in', None), ('press', None, None, 'Enter')])
        for bad in ('jump /', 'fill Email', '', '\n'.join(['press Tab'] * 31)):
            with self.subTest(bad=bad[:20]), self.assertRaises(ValueError):
                browse.parse(bad)

    def test_report_shows_the_failing_step_shared_names_and_the_snapshot(self):
        text = browse.report({'results': [{'line': 'goto /', 'ok': True}, {'line': 'click button Save', 'ok': False,
            'error': '\x1b[2mlocator.click: strict mode violation\x1b[22m'}], 'url': 'http://x/items',
            'shared': ['Save'], 'errors': ['TypeError: x is undefined'], 'snapshot': '- button "Save"\n' * 2},
            'GET /api/items 500')
        self.assertIn('ok   goto /\nFAIL click button Save\nlocator.click: strict mode violation', text)
        self.assertIn('Names graders\' strict locators would find twice here: Save', text)
        self.assertIn('Console errors: TypeError: x is undefined', text)
        self.assertIn('Server log tail:\nGET /api/items 500', text)
        self.assertTrue(text.endswith('- button "Save"\n- button "Save"\n'))

    def test_without_a_browser_it_says_so_and_it_exists_only_without_a_spec(self):
        with TemporaryDirectory() as directory:
            self.assertIn('not installed yet', browse.run(Path(directory), None, browse.parse('goto /')))
        self.assertIn('browse', [tool['function']['name'] for tool in schema({'free': True})])
        self.assertNotIn('browse', [tool['function']['name'] for tool in schema(scaffold.EMPTY_SPEC)])


if __name__ == '__main__':
    unittest.main()
