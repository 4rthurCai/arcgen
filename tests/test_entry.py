"""Shared entry contracts come from explicit home-page actions and named landmarks."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from arcgen import acceptance, browser_check, entry, requirements
from arcgen.requirements import Requirement, Tree


class EntryTest(unittest.TestCase):
    def test_unavailable_browser_is_distinct_from_clean_and_inapplicable(self):
        tree = requirements.load(Path(__file__).parent / 'fixtures/ctrip-home-entry')
        with TemporaryDirectory() as directory:
            out = Path(directory)
            self.assertEqual(entry.probe(out, '/', None), {})
            self.assertIn('entry_unavailable', entry.probe(out, '/', tree))
            (out / '.arcgen/harness/node_modules/@playwright/test').mkdir(parents=True)
            with patch('arcgen.checks.run', side_effect=[(124, 'timeout'), (0, '{}'), (0, '[]')]) as runner:
                self.assertIn('entry_unavailable', entry.probe(out, '/', tree, timeout=0))
                self.assertIn('entry_unavailable', entry.probe(out, '/', tree))
                self.assertIn('entry_unavailable', entry.probe(out, '/', tree))
                self.assertEqual(entry.probe(out, '/', tree), {'entry_problems': []})
                self.assertEqual(runner.call_count, 3)

    def test_prose_scopes_preserve_the_exact_independent_entry(self):
        root = Requirement('R', 'Home', 'The header is a navigation landmark named Main navigation.', None)
        given = 'The visitor is signed out on the homepage; the benchmark clock is 2030-05-01 UTC.'
        rows = [('Open', given, 'Activate Check in within Main navigation.'),
            ('Join', 'Start on the home page.', 'Click "Join"(role=link) inside "Main navigation".'),
            ('Other', given, 'Activate Check in within Side navigation.'),
            ('Later', given + ' A record has been opened.', 'Activate Details within Main navigation.'),
            ('More', given[:-1] + ' and Account is open.', 'Click Account in Main navigation.'),
            ('Maybe', given, 'If available, click Details within Main navigation.'),
            ('Signed', 'The user is signed in on the homepage.', 'Click Account in Main navigation.')]
        child = Requirement('F', 'Membership', 'A combined Check in and Join link is visible.', 'R',
            scenarios=[{'id': sid, 'steps': [{'Given': g, 'When': w}]} for sid, g, w in rows])
        tree = Tree('R', {'R': root, 'F': child})
        self.assertEqual([(x['source'], x['name'], x['roles']) for x in entry.actions(tree)],
            [('Open', 'Check in', ['link', 'button']), ('Join', 'Join', ['link'])])


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for Chromium integration')
class EntryBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        cls.output = Path(scratch.name)
        acceptance.setup(cls.output)
        if existing := os.getenv('ARC_TEST_HARNESS'):
            for name in ('node_modules', 'browsers'):
                (cls.output / '.arcgen/harness' / name).symlink_to(Path(existing) / name, target_is_directory=True)
        elif not browser_check.install(cls.output)['ok']:
            raise RuntimeError('Could not install Chromium for the entry regression tests')

    def test_archived_signed_out_navigation(self):
        fixtures = Path(__file__).resolve().parent / 'fixtures/ctrip-home-entry'
        tree = requirements.load(fixtures)
        self.assertEqual([t['name'] for t in entry.actions(tree)], ['Log in', 'Register'])
        for run, missing in [('75ba40767c76', []), ('aecb36d83b68', ['SCN-REQ-1.2-01'])]:
            with self.subTest(run=run):
                issues = entry.probe(self.output, (fixtures / f'{run}.html').as_uri(), tree)['entry_problems']
                self.assertEqual([issue.split(':', 1)[0] for issue in issues], missing, issues)

    def test_browser_requires_the_scoped_name_and_the_declared_navigation_role(self):
        root = Requirement('R', 'Arrival', 'A navigation landmark named Main navigation. '
            'Check in navigation opens the arrival form.', None, scenarios=[{'id': 'Arrival', 'steps': [
                {'Given': 'Start on the homepage.', 'When': 'Activate Check in within Main navigation.'}]}])
        tree = Tree('R', {'R': root})
        page = self.output / 'index.html'
        html = ('<a href="/outside">Check in</a><nav aria-label="Main navigation">'
            '<a href="/combined">Check in and Join</a>{}</nav>')
        page.write_text(html.format('<button>Check in</button>'))
        findings = entry.probe(self.output, page.as_uri(), tree)['entry_problems']
        self.assertEqual(len(findings), 1)
        self.assertIn('link named exactly "Check in", found 0', findings[0])
        self.assertIn('Check in and Join', findings[0])
        page.write_text(html.format('<a href="/arrival">Check in</a>'))
        self.assertEqual(entry.probe(self.output, page.as_uri(), tree), {'entry_problems': []})
