"""Item-level actions can be rendered once because an example used the first item."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import config, contract, free_scaffold, hook_rules
from arcgen.hooks import Context
from arcgen.requirements import Requirement, Tree


def source(text):
    return Tree('R', {'R': Requirement('R', 'Queue', text, None, scenarios=[
        {'id': 'FLOW', 'steps': [{'When': 'Click the first "File" button on a row.'}]}])})


class ItemActionTest(unittest.TestCase):
    def test_declarations_keep_role_and_name_separate_from_example(self):
        tree = source('Use the "Send" (role=button) for each eligible row. A `Details` link\n'
                      'within an item opens it. "Edit {id}" button on a row. "Export" link for the first item.')
        self.assertEqual(contract.item_actions(tree), {
            ('button', 'Send'): ('R', '"Send" (role=button) for each eligible row'),
            ('link', 'Details'): ('R', '`Details` link within an item')})
        self.assertEqual(contract.item_actions(source('Click a button.')), {})
        self.assertEqual(contract.item_actions(source('Never show a "Go" link within a card. '
                                                     'The "Send" button on an item must be hidden.')), {})
        self.assertEqual(contract.item_actions(source('Remove the "Go" link within a card.')), {})
        purpose = source('To remove a record, use the "Delete" button on each row.')
        self.assertIn(('button', 'Delete'), contract.item_actions(purpose))

    def test_item_as_subject_in_unrelated_business_domains(self):
        tree = source('Each appointment offers a "Reschedule" link. '
                      'Every visible manuscript includes an "Annotate" button. '
                      'Use the "Pay" button on any day. Each shipment may have a "Cancel" button.')
        self.assertEqual(contract.item_actions(tree), {
            ('link', 'Reschedule'): ('R', 'Each appointment offers a "Reschedule" link'),
            ('button', 'Annotate'): ('R', 'Every visible manuscript includes an "Annotate" button')})


VIEW = """export function Queue({groups, canSend}) {
  return groups.map((group, outer) => <ul key={group.id}>
    {group.rows.map((row, pos) => <li key={row.id}>
      {canSend && outer === 0 && pos === 0 ? (
        <button onClick={() => send(row)}>Send</button>
      ) : null}
    </li>)}
  </ul>);
}"""


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1' and os.getenv('ARC_TEST_APP_MODULES'), 'uses TypeScript')
class IndexGuardTest(unittest.TestCase):
    def setUp(self):
        self.app = Path(self.enterContext(TemporaryDirectory()))
        (self.app / 'node_modules').symlink_to(Path(os.environ['ARC_TEST_APP_MODULES']).resolve())
        self.page = self.app / 'frontend/src/pages/Queue.tsx'
        self.page.parent.mkdir(parents=True)
        self.page.write_text(VIEW)
        self.tree = source('Use a `Send` button on a row. Click the "Go" link within any card.')
        self.spec = free_scaffold.spec(self.tree)
        self.enterContext(patch.object(config, 'WEB_PROFILE', 'full'))

    def scan(self, **kwargs):
        report = contract.check(self.app, self.spec, self.tree, item_actions=contract.item_actions(self.tree), **kwargs)
        self.assertIsNone(report.get('checker_error'))
        return report

    def test_points_to_binding_and_preserves_contract(self):
        report = self.scan()
        note, = report.pop('item_review')
        self.assertIn('Queue.tsx:5', note)
        self.assertIn('`Send` button on a row', note)
        self.assertIn('later eligible item', note)
        self.assertEqual(report, contract.check(self.app, self.spec, self.tree))
        self.assertEqual(self.page.read_text(), VIEW)
        self.page.write_text('const rows = cards.map((card, n) => (0 === n) && <a href={card.url}>Go</a>)')
        self.assertIn('"Go" link', self.scan()['item_review'][0])

    def test_router_binding_and_block_return(self):
        view = """import {Link as Open} from '../lib/router';
export function Cards({cards}) {
  return cards.map((card, n) => { return n === 0 && <Open to={card.url}>Go</Open>; });
}"""
        self.page.write_text(view)
        self.assertIn('"Go" link', self.scan()['item_review'][0])
        for i, (old, new) in enumerate([('{cards}', '{cards, Open}'),
                                      ('../lib/router', '../lib/custom'), ('import {', 'import type {'),
                                      ('{ return n', '{ n = 0; return n')]):
            (self.page.parent / f'Case{i}.tsx').write_text(view.replace(old, new))
        self.page.write_text('const label = "Send";\n' +
                             VIEW.replace('groups, canSend', 'groups, canSend, label').replace('>Send<', '>{label}<'))
        self.assertNotIn('item_review', self.scan())

    def test_no_inference_from_other_conditions_or_unrelated_sites(self):
        for i, (old, replacement) in enumerate([
            ('pos === 0', 'pos !== 0'), ('pos === 0', '(pos === 0 || canSend)'),
            ('pos === 0', 'row.rank === 0'), ('pos === 0', 'pos === 1'),
            ('row, pos', 'row, rank'), ('row, pos', 'row, ...pos'),
            ('rows.map', 'rows.filter'), ('pos === 0', 'canSend'),
            (' : null', ' : <button>Send</button>'), ('>Send<', '>send<'),
            ('>Send<', '>Go<'), ('<button ', '<button hidden={true} '),
            ('<button ', '<button {...props} '), ('</li>', '</div>')]):
            (self.page.parent / f'Case{i}.tsx').write_text(VIEW.replace(old, replacement))
        self.page.write_text('const text = "index === 0 && <button>Send</button>";')
        self.assertNotIn('item_review', self.scan())

    def test_optional_once_per_phase_and_never_a_stop_gate(self):
        self.assertNotIn('item_review', self.scan(review_titles=True))
        with patch.object(config, 'WEB_PROFILE', 'core-feedback'):
            self.assertNotIn('item_review', self.scan())
        for phase in ('build', 'repair'):
            ctx = Context(SimpleNamespace(free=True, tree=self.tree, spec=self.spec, output=self.app, revision=1), phase)
            hook_rules.names_baseline(ctx)
            self.assertIn('map index', hook_rules.dialog_feedback(ctx).note)
            ctx.state.revision += 1
            hook_rules._names_state(ctx)
            self.assertIsNone(hook_rules.dialog_feedback(ctx))
