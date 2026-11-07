"""Source-quoted names in generated tests are matched whole and case-insensitively, as graders match them."""
import unittest

from arcgen import locators

PAIRS = [{'role': 'radio', 'name': 'Home'}, {'role': 'radio', 'name': 'Delivery'},
    {'role': 'region', 'name': 'Items subtotal'}, {'role': 'row', 'name': 'Hummingbird cart t-shirt'},
    {'role': 'button', 'name': 'Proceed (1)'}]


class AnchorTest(unittest.TestCase):
    def test_quoted_names_become_whole_name_regexes(self):
        # Lite prestashop REQ-5.2: {name: /Home/} passed against a radio named "Home 1 Commerce Road".
        for written in ["getByRole('radio', { name: /Home/ })", "getByRole('radio', {name: 'Home', exact: true})",
                        'getByRole("radio", { name: "Home" })', "getByRole('radio', { name: /Home/i, exact: false })"]:
            with self.subTest(written=written):
                self.assertEqual(locators.anchor(written, PAIRS), "getByRole('radio', { name: /^Home$/i })")
        self.assertEqual(locators.anchor("getByRole('button', { name: 'Proceed (1)' })", PAIRS),
            "getByRole('button', { name: /^Proceed \\(1\\)$/i })")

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
