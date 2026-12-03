"""Only explicit literal exact-name calls qualify for source annotations."""

import unittest

from arcgen import locators, source_locators


class LocatorTest(unittest.TestCase):
    def test_explicit_exact_literal_recognition(self):
        for options, expected in [
                ("name:'Archive'", None), ("name:'Archive',exact:false", None),
                ("name:'Archive',exact:true", 'Archive'), ("name:'',exact:true", ''),
                ('name:/Archive/i', None), ('name:/Archive/i,exact:true', None),
                ('name:/^Archive$/', None), ('name:/Arch.*/', None)]:
            with self.subTest(options=options):
                match = locators.CALL.fullmatch("getByRole('button', {" + options + "})")
                self.assertIsNotNone(match)
                self.assertEqual(locators._exact_literal(match), expected)

    def test_ordinary_filters_are_preserved_even_in_shared_helpers(self):
        entries = {'R:1': {'name':'Archive','role':'button'}, 'R:2': {'name':'ARCHIVE','role':'button'}}
        for options in ["name:'Archive'", "name:'archive',exact:true", "name:'Archive',exact:false",
                'name:/Archive/i', 'name:/^Archive$/', 'name:/Archive|Restore/i',
                "name:' Archive ',exact:true"]:
            call = "getByRole('button', {" + options + "})"
            text = 'async function actions(page) { return page.' + call + '; }'
            self.assertEqual(source_locators.compile_test(text, entries, {}), text)

    def test_exact_source_names_gain_only_diagnostic_annotations(self):
        entries = {'R:1': {'name':'Archive','role':'button'}, 'R:2': {'name':'ARCHIVE','role':'button'}}
        for name in ('Archive', 'ARCHIVE'):
            text = "page.getByRole('button', { name: '" + name + "', exact: true })"
            compiled = source_locators.compile_test(text, entries, {})
            self.assertTrue(compiled.startswith(text + '.describe('), compiled)
            self.assertIn('button ' + name, compiled)


if __name__ == '__main__':
    unittest.main()
