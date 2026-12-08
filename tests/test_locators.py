"""Only explicit literal exact-name calls qualify for source annotations."""

import hashlib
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
            self.assertEqual(source_locators.compile_test(text, entries), text)

    def test_exact_observations_require_receiver_evidence(self):
        entries = {'R:1': {'name':'Archive','role':'button'}, 'R:2': {'name':'ARCHIVE','role':'button'}}
        for name in ('Archive', 'ARCHIVE'):
            text = "page.getByRole('button', { name: '" + name + "', exact: true })"
            self.assertEqual(source_locators.compile_test(text, entries), text)
            evidence = {'sha256': hashlib.sha256(text.encode()).hexdigest(), 'calls': {str(len(text)): 'page'}}
            compiled = source_locators.compile_test(text, entries, bindings=evidence)
            self.assertTrue(compiled.startswith(text + '.describe('), compiled)
            self.assertIn('button ' + name, compiled)
            self.assertIn('arc-locator ', compiled)
            self.assertNotIn('arc-source ', compiled)
            evidence['calls'][str(len(text))] = 'unknown'
            self.assertEqual(source_locators.compile_test(text, entries, bindings=evidence), text)
            with self.assertRaisesRegex(source_locators.SourceBindingError, 'does not match'):
                source_locators.compile_test('// changed\n' + text, entries, bindings=evidence)

    def test_ordinary_observation_never_guesses_a_requirement_owner(self):
        text = "inside.getByRole('searchbox', {name:'Search',exact:true}).fill('term')"
        end = text.index('.fill')
        proof = {'sha256': hashlib.sha256(text.encode()).hexdigest(), 'calls': {str(end): 'locator'}}
        first = {'GLOBAL:1': {'requirement':'GLOBAL', 'name':'Search', 'role':'searchbox'}}
        second = {'LOCAL:1': {'requirement':'LOCAL', 'name':'Search', 'role':'searchbox'}}
        observed = []
        for entries in (first, second, {**first, **second}, {**second, **first}):
            compiled = source_locators.compile_test(text, entries, bindings=proof)
            observed.append(compiled)
            self.assertNotIn('arc-source ', compiled)
            self.assertIn(' searchbox Search', compiled)
        self.assertEqual(len(set(observed)), 1)

    def test_explicit_ids_still_retain_source_provenance_among_shared_names(self):
        entries = {rid + ':1': {'requirement':rid, 'name':'Search', 'role':'searchbox'}
            for rid in ('GLOBAL', 'LOCAL')}
        for rid in ('GLOBAL', 'LOCAL'):
            text = f"page.bySource('{rid}:1')"
            compiled = source_locators.compile_test(text, entries)
            self.assertIn(rid + ':1 searchbox Search', compiled)
            self.assertIn('arc-source ', compiled)
            self.assertNotIn('arc-locator ', compiled)


if __name__ == '__main__':
    unittest.main()
