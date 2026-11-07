"""Regions, amounts and statuses a source declares in sentences become contracts like "Name"(role=x) ones."""

import unittest

from arcgen import contract
from arcgen.requirements import Requirement, Tree


def names(text):
    return sorted({(name, role) for name, role, _ in contract.prose_pairs(text)})


class ProseContractTest(unittest.TestCase):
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

    def test_marked_pairs_are_not_repeated(self):
        tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'Shop', '', None, children=['A']),
            'A': Requirement('A', 'Cart', '"Subtotal"(role=region) shows the sum. Rows expose named Subtotal and Unit price amounts.', 'ROOT')})
        pairs = [(p['name'], p['role'], bool(p.get('note'))) for p in contract.extract(tree)]
        self.assertEqual(pairs, [('Subtotal', 'region', False), ('Unit price', 'region', True)])


if __name__ == '__main__':
    unittest.main()
