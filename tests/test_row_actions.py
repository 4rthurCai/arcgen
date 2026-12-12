"""A prose obligation can apply to a row without appearing in any scenario."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import config, contract, entry, free_scaffold, hook_rules, requirements
from arcgen.hooks import Context
from arcgen.requirements import Requirement, Tree


RULE = 'Each card shows the parcel code, caption and weight, and clicking the code or caption opens the receipt page.'


def source(text=RULE):
    return Tree('R', {'R': Requirement('R', 'Shipping', text, None)})


class RowSourceTest(unittest.TestCase):
    def test_one_clause_and_one_unambiguous_owner(self):
        tree = source()
        tree.nodes['C'] = Requirement('C', 'Details', RULE, 'R')
        original = requirements.prompt(tree)
        self.assertEqual(entry.row_actions(tree), {
            ('caption', 'code'): ('C', 'clicking the code or caption opens the receipt page', ['parcel', 'weight'])})
        self.assertEqual(requirements.prompt(tree), original)
        self.assertEqual(entry.actions(tree), [])
        self.assertEqual(entry.instructions(tree, author=True), '')
        tree.nodes['B'] = Requirement('B', 'Elsewhere', RULE, 'R')
        self.assertEqual(entry.row_actions(tree), {})
        tree.nodes.pop('B')
        tree.nodes['C'].text = RULE.replace('receipt', 'return')
        self.assertEqual(entry.row_actions(tree), {})

    def test_ambiguous_choices_and_unrelated_words_are_not_row_contracts(self):
        for text in ('Example: ' + RULE, 'If subscribed, ' + RULE, RULE.replace('shows', 'may show'),
                     RULE.replace('code, caption', 'code or caption'), RULE.replace('code, caption', 'caption'),
                     RULE.replace('and clicking', 'and\n\nclicking'), RULE.replace('clicking', 'not clicking'),
                     RULE.replace('or caption', 'or code'), RULE.replace('or caption', 'or unit cost'),
                     'The file content in JSON string notation is ' + json.dumps(RULE)):
            with self.subTest(text=text):
                self.assertEqual(entry.row_actions(source(text)), {})
        rules = ' '.join(RULE.replace('code', f'key{i}') for i in range(12))
        self.assertEqual(len(entry.row_actions(source(rules))), 8)
        tree = source(rules)
        tree.nodes['B'] = Requirement('B', 'Other', rules.replace('receipt', 'voucher'), 'R')
        self.assertEqual(entry.row_actions(tree), {})


ROW = """import {Link as Open} from '../lib/router';
export function List({items}) {
  return <section role="region"><ul>{items.map(parcel => (
    <li role="listitem" key={parcel.code}>
      <span>{parcel.code}</span>
      <Open to={'/view/' + parcel.code}>{parcel.caption}</Open>
      <small>{parcel.weight}</small>
    </li>
  ))}</ul></section>
}"""


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses the installed TypeScript parser')
class RowReviewTest(unittest.TestCase):
    def setUp(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / 'node_modules').symlink_to(Path(modules).resolve())
        self.pages = self.root / 'frontend/src/pages'
        self.pages.mkdir(parents=True)
        self.page = self.pages / 'Shipping.tsx'
        self.tree = source()
        self.spec = free_scaffold.spec(self.tree)
        self.enterContext(patch.object(config, 'WEB_PROFILE', 'full'))

    def note(self, text, phase='build'):
        self.page.write_text(text)
        ctx = Context(SimpleNamespace(free=True, tree=self.tree, spec=self.spec, output=self.root, revision=0), phase)
        hook_rules.names_baseline(ctx)
        self.assertIn('present_names', ctx.memory, 'the JSX scan must succeed, even for a negative control')
        effect = hook_rules.dialog_feedback(ctx)
        if not effect:
            return ''
        self.assertFalse(effect.block)
        return effect.note

    def test_direct_text_evidence_and_existing_feedback_boundary(self):
        for phase in ('build', 'repair'):
            note = self.note(ROW, phase)
            self.assertIn('Shipping.tsx:5 and :6 render code as text and caption in a link', note)
            self.assertIn('clicking the code or caption opens the receipt page', note)
        self.assertEqual(self.page.read_text(), ROW)
        normal = contract.check(self.root, self.spec, self.tree)
        self.assertIsNone(normal['checker_error'])
        checked = contract.check(self.root, self.spec, self.tree, review_feedback=True,
                                 row_actions=entry.row_actions(self.tree))
        self.assertTrue(checked.pop('feedback_review'))
        self.assertEqual(checked, normal)
        self.assertNotIn('feedback_review', contract.check(self.root, self.spec, self.tree,
                         review_titles=True, review_feedback=True, row_actions=entry.row_actions(self.tree)))
        with patch.object(config, 'WEB_PROFILE', 'core-feedback'):
            self.assertEqual(self.note(ROW), '')

    def test_matching_summary_cannot_inherit_a_repaired_lists_requirement(self):
        summary = self.pages / 'Digest.tsx'
        summary.write_text(ROW.replace('{parcel.weight}', ''))
        other = self.pages / 'Inventory.tsx'
        other.write_text(ROW.replace('parcel', 'book'))
        self.assertIn('Shipping.tsx', self.note(ROW))
        both = ROW.replace('<span>{parcel.code}</span>', '<a href={url}>{parcel.code}</a>')
        self.assertEqual(self.note(both), '')
        self.assertEqual(self.note(ROW.replace('<li ', '<li onClick={show} ')), '')
        other.write_text(ROW)
        self.assertEqual(self.note(ROW), '')

    def test_skip_unknown_and_shared_activation(self):
        for old, new in [
            ('<li ', '<li onClick={show} '), ('<ul>', '<ul onClickCapture={open}>'),
            ('<span>', '<span {...events}>'), ('<span>', '<span onPointerDown={open}>'),
            ('<span>', '<span role={role}>'), ('<span>', '<span hidden>'),
            ('{items}', '{items, Open}'), ('../lib/router', '../lib/other'),
            ('{parcel.code}</span>', '{other.code}</span>'), ('<small>', '{parcel.code}<small>'),
            ('<span>{parcel.code}</span>', '<Badge>{parcel.code}</Badge>'),
            ('<span>{parcel.code}</span>', '<button>{parcel.code}</button>'),
            ('<Open ', '<Open href={undefined} '),
            ('<Open ', '<Open href={(undefined)} '), ('<Open ', '<Open href={null as any} '),
            ('<span>{parcel.code}</span>', ''), ('{parcel.caption}', '{parcel.other}'),
        ]:
            with self.subTest(old=old, new=new):
                self.assertIn(old, ROW)
                self.assertEqual(self.note(ROW.replace(old, new)), '')
        shared = ROW.replace('<span>', '<Open to={url}><span>').replace('<Open to={\'/view/\' + parcel.code}>', '')
        self.assertEqual(self.note(shared), '')
        native = ROW.replace('<Open to=', '<a href=').replace('</Open>', '</a>')
        block = native.replace('parcel => (', 'parcel => { const id = parcel.code; return (').replace('))}', '); })}')
        self.assertIn('Shipping.tsx', self.note(block))
