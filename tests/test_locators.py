"""Source-quoted names in generated tests are matched whole, with the source spelling, as strict graders match them."""
import unittest

from arcgen import locators

PAIRS = [{'role': 'radio', 'name': 'Home'}, {'role': 'radio', 'name': 'Delivery'},
    {'role': 'region', 'name': 'Items subtotal'}, {'role': 'row', 'name': 'Hummingbird cart t-shirt'},
    {'role': 'button', 'name': 'Proceed (1)'}]


class AnchorTest(unittest.TestCase):
    def test_quoted_names_become_exact_source_names(self):
        # Lite prestashop REQ-5.2: {name: /Home/} passed against a radio named "Home 1 Commerce Road".
        for written in ["getByRole('radio', { name: /Home/ })", "getByRole('radio', {name: 'Home', exact: true})",
                        'getByRole("radio", { name: "Home" })', "getByRole('radio', { name: /Home/i, exact: false })",
                        "getByRole('radio', { name: 'home' })"]:
            with self.subTest(written=written):
                self.assertEqual(locators.anchor(written, PAIRS), "getByRole('radio', { name: \"Home\", exact: true })")
        self.assertEqual(locators.anchor("getByRole('button', { name: 'Proceed (1)' })", PAIRS),
            "getByRole('button', { name: \"Proceed (1)\", exact: true })")

    def test_a_name_the_source_spells_two_ways_keeps_the_copied_spelling(self):
        pairs = PAIRS + [{'role': 'button', 'name': 'Sign in'}, {'role': 'button', 'name': 'SIGN IN'}]
        self.assertEqual(locators.anchor("getByRole('button', { name: /sign in/i })", pairs),
            "getByRole('button', { name: /sign in/i })")
        self.assertEqual(locators.anchor("getByRole('button', { name: 'SIGN IN' })", pairs),
            "getByRole('button', { name: \"SIGN IN\", exact: true })")

    def test_unquoted_content_named_and_pattern_locators_stay(self):
        for written in ["getByRole('row', { name: /Hummingbird cart t-shirt/ })",
                        "getByRole('link', { name: 'Home', exact: true })",
                        "getByRole('radio', { name: /Deliv.*/ })",
                        "getByRole('radio', { name: `${alias}` })",
                        "getByRole('heading', { name: 'Unquoted' })"]:
            with self.subTest(written=written):
                self.assertEqual(locators.anchor(written, PAIRS), written)


if __name__ == '__main__':
    unittest.main()
