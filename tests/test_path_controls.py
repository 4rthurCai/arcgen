"""UI reachability, operation identity and stored effects are separate facts."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from path_controls import summary


def observations():
    pairs = {k: dict(commits=True, files=True, current=True, ui=None)
             for k in ('forward', 'reverse', 'updated')}
    access = dict(enabled=True, readOnly=True, otherEnabled=True, writable=True,
                  outcome='denied', unchanged=True, sibling=True)
    return dict(direct=dict(first=None, second=None), first=None, second=None, access=access,
                direction=dict(standard=None, named=None, **pairs), preview=None, signout=None)


def original():
    raw = observations()
    raw.update(first='line', second='line', preview=dict(distinguishable=False, titleLinks=0),
               signout=dict(pending=True, after=False, inData=False))
    raw['direction']['named'] = 'find'
    for k in ('forward', 'reverse', 'updated'):
        raw['direction'][k].update(files=False, ui='files')
    return raw


class PathControls(unittest.TestCase):
    def test_existing_paths_and_missing_later_lines(self):
        row = summary(original())
        self.assertEqual((row['passed'], row['total'], row['exit']), (5, 11, 1))
        self.assertEqual(set(row['errors']), {'publish-first', 'publish-second', 'named-entry',
                                               'forward', 'reverse', 'updated'})
        self.assertNotIn('titleLinks', json.dumps(row))

    def test_optional_overview_is_neither_needed_nor_enough(self):
        row = observations()
        good = summary(row)
        self.assertEqual((good['passed'], good['total'], good['exit']), (11, 11, 0))
        row.update(preview=dict(distinguishable=None, titleLinks=0),
                   signout=dict(pending=True, after=False, inData=False))
        self.assertEqual(summary(row), good)
        row['preview'].update(distinguishable=True, titleLinks=2)
        row['direction']['named'] = 'ready'
        row['second'] = 'sibling'
        self.assertEqual(set(summary(row)['errors']), {'named-entry', 'publish-second'})

    def test_correct_field_or_sibling_cannot_substitute_for_requested_entry(self):
        row = observations()
        row['direction']['standard'] = 'select'
        row['direct']['second'] = row['second'] = 'parent'
        row['access']['otherEnabled'] = False
        self.assertEqual(set(summary(row)['errors']), {'list-entry', 'route-second', 'publish-second',
                                                       'permission-ui'})
        row['direct']['first'] = 'direct'
        self.assertIn('route-first', summary(row)['errors'])

    def test_every_change_needs_browser_and_data_evidence(self):
        for direction in ('forward', 'reverse', 'updated'):
            for key in ('commits', 'current', 'files', 'ui'):
                with self.subTest(direction=direction, key=key):
                    row = observations()
                    row['direction'][direction][key] = 'record' if key == 'ui' else False
                    self.assertEqual(list(summary(row)['errors']), [direction])

    def test_role_visibility_cannot_prove_stored_effects(self):
        for key in observations()['access']:
            with self.subTest(key=key):
                row = observations()
                row['access'][key] = 'accepted' if key == 'outcome' else False
                error = 'permission-write' if key in ('outcome', 'writable', 'unchanged', 'sibling') else 'permission-ui'
                self.assertEqual(list(summary(row)['errors']), [error])
        row = observations()
        row['access'].update(enabled=None, readOnly=None)
        self.assertEqual(list(summary(row)['errors']), ['permission-ui'])
        row['access']['outcome'] = 'unexpected'
        self.assertIn('unexpected', summary(row)['errors']['permission-write'])

    def test_unexpected_evidence_never_enters_feedback(self):
        invalid = [('preview', 'titleLinks', True), ('preview', 'distinguishable', 'unknown'),
                   ('access', 'enabled', 1), ('signout', 'pending', None), ('direct', 'first', 'line'),
                   ('direction', 'standard', 'find'), ('direction', 'named', 'select'),
                   ('direction', 'extra', 'unknown'), (None, 'first', 'raw text'), (None, 'second', False)]
        for part, key, value in invalid:
            with self.subTest(part=part, key=key), self.assertRaises(ValueError):
                row = original()
                (row[part] if part else row)[key] = value
                summary(row)
        for key in ('ui', 'current', 'commits', 'files'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                row = observations()
                del row['direction']['forward'][key]
                summary(row)
