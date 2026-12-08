"""Only explicit shared clock bindings may change the application's Date behavior."""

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

    def test_record_times_and_local_deadlines_do_not_set_a_global_clock(self):
        for source in [
            'A booking stores its scheduled departure time 2018-03-04T11:30:00Z.',
            'Show timestamp 2018-03-04T11:30:00Z beside the archived recording.',
            'The evaluator verifies the delivery time is 2018-03-04T11:30:00Z.',
            'The opening time is fixed at 2018-03-04T11:30:00Z.',
            'Each timer has a fixed deadline 2018-03-04T11:30:00Z.',
            'The server starts at 2018-03-04T11:30:00Z for the nightly maintenance window.',
            'The client and server start at 2018-03-04T11:30:00Z for maintenance.',
            'The evaluator starts at 2018-03-04T11:30:00Z for a scheduled job.',
        ]:
            with self.subTest(source=source):
                self.assertIsNone(clock.extract(tree(source)))

    def test_record_timestamp_does_not_hide_an_explicit_descendant_clock(self):
        self.assertEqual(clock.extract(tree(
            'Show timestamp 2018-03-04T11:30:00Z beside the archived recording.',
            'The application, server and evaluator use the fixed UTC time 2030-05-04T12:00:00Z.')),
            {'start': '2030-05-04T12:00:00Z', 'mode': 'fixed'})

    def test_clock_binding_selects_its_own_instant_and_mode(self):
        for source in [
            'Seed recording A has timestamp 2018-03-04T11:30:00Z, while the application clock '
            'advances from 2030-05-04T12:00:00Z.',
            'The application and evaluator start at 2030-05-04T12:00:00Z '
            'and all prices have a fixed shipping fee.',
            'A fixed shipping fee applies, and the shared application/evaluator clock is '
            '2030-05-04T12:00:00Z.',
        ]:
            with self.subTest(source=source):
                self.assertEqual(clock.extract(tree(source)),
                                 {'start': '2030-05-04T12:00:00Z', 'mode': 'advance'})

    def test_explicit_clock_forms_preserve_offsets_and_subseconds(self):
        for source, mode in [
            ('Dates use the shared application/evaluator time 2030-05-04T12:00:00.125+02:00.', 'advance'),
            ('The countdown uses the advancing client/server clock starting at '
             '2030-05-04T12:00:00.125+02:00.', 'advance'),
            ('The system clock is fixed at 2030-05-04T12:00:00.125+02:00.', 'fixed'),
            ('The shared clock: 2030-05-04T12:00:00.125+02:00.', 'advance'),
            ('The shared clock starts at 2030-05-04T12:00:00.125+02:00 (fixed).', 'fixed'),
        ]:
            with self.subTest(source=source):
                self.assertEqual(clock.extract(tree(source)),
                                 {'start': '2030-05-04T12:00:00.125+02:00', 'mode': mode})

    def test_negative_or_invalid_clock_declarations_are_not_applied(self):
        for source in [
            'Do not use the shared clock 2030-05-04T12:00:00Z.',
            'No fixed benchmark clock 2030-05-04T12:00:00Z is required.',
            'The application clock is not fixed at 2030-05-04T12:00:00Z.',
            'The shared clock is 2030-02-30T12:00:00Z.',
            'The shared clock is 2030-05-04T26:00:00Z.',
            'The shared clock is 2030-05-04T12:00:00+00:99.',
            'The shared clock is 2030-05-04T12:00:00+24:00.',
            'The shared clock is 2030-05-04T12:00.25Z.',
            'If the shared clock is 2030-05-04T12:00:00Z, show the sample banner.',
        ]:
            with self.subTest(source=source):
                self.assertIsNone(clock.extract(tree(source)))


if __name__ == '__main__':
    unittest.main()
