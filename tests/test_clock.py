"""The requirement clock is read from the source in every phrasing the benchmarks use."""

import unittest

from arcgen import clock, scaffold
from arcgen.requirements import Requirement, Tree


def tree(root_text, leaf_text=''):
    return Tree('ROOT', {'ROOT': Requirement('ROOT', 'App', root_text, None, children=['A']),
                         'A': Requirement('A', 'Leaf', leaf_text, 'ROOT')})


class ClockTest(unittest.TestCase):
    def test_phrasings(self):
        cases = [
            ('The application, server and evaluator use the fixed UTC time 2026-07-21T12:02:00Z. Later 2026-07-21T12:06:00Z.', '',
             {'start': '2026-07-21T12:02:00Z', 'mode': 'fixed'}),
            ('The application, client, server and evaluator start at 2026-07-21T00:00:00+08:00;', '',
             {'start': '2026-07-21T00:00:00+08:00', 'mode': 'advance'}),
            ('Dates use the shared application/evaluator clock 2026-07-19T08:00:00+08:00.', '',
             {'start': '2026-07-19T08:00:00+08:00', 'mode': 'advance'}),
            ('A wiki.', 'Dates and time-dependent content use UTC and the shared clock 2026-10-06T12:00:00Z.',
             {'start': '2026-10-06T12:00:00Z', 'mode': 'advance'}),
            ('Notes. A fixed benchmark clock or historical seed data is required.', 'Seeded 2026-01-01T00:00:00Z note.', None),
        ]
        for root, leaf, expected in cases:
            with self.subTest(root=root[:40]):
                self.assertEqual(clock.extract(tree(root, leaf)), expected)

    def test_compiler_owned_config(self):
        fixed = {'start': '2026-07-21T12:02:00Z', 'mode': 'fixed'}
        owned = scaffold.owned({**scaffold.EMPTY_SPEC, 'clock': fixed})
        self.assertIn('= {"start": "2026-07-21T12:02:00Z", "mode": "fixed"};', owned['backend/src/lib/clock-config.ts'])
        self.assertIn('= null;', scaffold.owned(scaffold.EMPTY_SPEC)['backend/src/lib/clock-config.ts'])


if __name__ == '__main__':
    unittest.main()
