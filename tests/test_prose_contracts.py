"""Regions, amounts and statuses a source declares in sentences become contracts like "Name"(role=x) ones."""

import unittest

from arcgen import contract
from arcgen.requirements import Requirement, Tree


def names(text):
    return sorted({(name, role) for name, role, _ in contract.prose_pairs(text)})


class ProseContractTest(unittest.TestCase):
    def test_named_lists_need_an_individual_action_in_the_same_leaf(self):
        description = 'The report shows "Summary", "Details", and "Changes" tabs.'
        step = {'When': 'The reader selects the "Summary" tab, then clicks the "Details" tab.'}
        def leaf(text, steps):
            return Requirement('A', 'Report', text, None, scenarios=[{'steps':steps}])
        tree = Tree('A', {'A': leaf(description, [step])})
        pairs = contract.extract(tree)
        self.assertEqual([(p['name'], p['role']) for p in pairs], [('Summary','tab'), ('Details','tab')])
        mixed = {'WhEN':'The reader selects the "Summary" tab.', 'WHEN':'The reader clicks the "Changes" tab.'}
        self.assertEqual(list(contract.confirmed_list_controls(leaf(description, [mixed]))),
                         [('Summary', 'tab'), ('Changes', 'tab')])
        for source, actions in [
            (description, [{'When':'The reader may select the "Summary" tab.'}]),
            (description, [{'When':'The reader selects the "Summary" button.'}]),
            ('The report omits "Summary" and "Details" tabs.', [step]),
            ('The "Summary" and "Details" tabs are hidden.', [step]),
            ('The guide names two chapters, "Summary" and "Details".', [step]),
        ]:
            with self.subTest(source=source, actions=actions):
                tree = Tree('R', {'A':leaf(source, actions), 'B':leaf(description, [])})
                self.assertEqual(contract.extract(tree), [])

    def test_declarations_in_prose(self):
        self.assertEqual(names('Order summary and checkout steps Personal Information, Addresses and Payment are named regions.'),
            [('Addresses', 'region'), ('Order summary', 'region'), ('Payment', 'region'), ('Personal Information', 'region')])
        self.assertEqual(names('Product information exposes named Sale price and Regular price amounts.'),
            [('Regular price', 'region'), ('Sale price', 'region')])
        self.assertEqual(names('Rows expose named Unit price amounts. Cart summary exposes Items subtotal, Shipping, and Total.'),
            [('Items subtotal', 'region'), ('Shipping', 'region'), ('Total', 'region'), ('Unit price', 'region')])
        self.assertEqual(names('Men displays its heading, Category description region containing Men, a numeric Product count status.'),
            [('Category description', 'region'), ('Product count', 'status')])
        self.assertEqual(names('Password reset confirmation is a named status message.'),
            [('Password reset confirmation', 'status')])

    def test_clauses_and_state_values_are_not_names(self):
        for text in ['Answers is a named region containing answer regions.', 'The order shows Delivered status.',
                     'Hide fares closes that region.', 'Each named region has its own Change button.',
                     'The region updates.', 'Cart summary exposes Items subtotal and Total.']:  # no "amount": not amounts
            with self.subTest(text=text):
                self.assertTrue(set(names(text)) <= {('Answers', 'region')}, names(text))

    def test_numeric_status_links_only_to_one_format_in_its_requirement_group(self):
        text = 'Inspect the numeric "Progress"(role=status).'
        tree = Tree('ROOT', {'ROOT': Requirement('ROOT', '', '', None, children=['P', 'Q']),
            'P': Requirement('P', '', '', 'ROOT', children=['A', 'B']),
            'Q': Requirement('Q', '', '', 'ROOT', children=['C', 'D']), 'A': Requirement('A', '', text, 'P'),
            'B': Requirement('B', '', '"Progress"(role=status) displays "<done> of <total>".', 'P'),
            'C': Requirement('C', '', text, 'Q'),
            'D': Requirement('D', '', 'Save displays "Change result"(role=status) confirmation.', 'Q')})
        pairs = contract.index(tree)
        self.assertIn('B for this view: <done> of <total>', pairs['A:1']['note'])
        self.assertNotIn('note', pairs['C:1'])
        self.assertIn('visible confirmation', pairs['D:1']['note'])
        tree.nodes['E'] = Requirement('E', '', '"Progress"(role=status) shows <value>%.', 'P')
        self.assertNotIn('note', contract.index(tree)['A:1'])

    def test_marked_pairs_are_not_repeated(self):
        tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'Shop', '', None, children=['A']),
            'A': Requirement('A', 'Cart', '"Subtotal"(role=region) shows the sum. Rows expose named Subtotal and Unit price amounts.', 'ROOT')})
        pairs = [(p['name'], p['role'], bool(p.get('note'))) for p in contract.extract(tree)]
        self.assertEqual(pairs, [('Subtotal', 'region', False), ('Unit price', 'region', True)])


if __name__ == '__main__':
    unittest.main()
