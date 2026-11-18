"""Source-only spelling, scoped browser observations and checkpoint selection."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from arcgen import acceptance, browser_check, free_scaffold, source_copy, source_locators, wording
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree


def source():
    prose = ('"Account"(role=navigation) contains "My Items"(role=link). '
        '"Quick list"(role=navigation) contains "My items"(role=link). '
        'Information management → My Items. The code reads "(+12)". Choose "Station"(role=button).')
    return Tree('R', {'R': Requirement('R', 'Account', prose, None, scenarios=[{'id': 'S',
        'steps': [{'Given': 'Use the code "(+12)".'}]}])})


class SourceCopyTest(unittest.TestCase):
    def test_location_disambiguates_two_legitimate_spellings(self):
        entries = source_copy.catalog(source())
        compile_test = lambda s: source_locators.compile_test(s, entries, {'S': 'Open My Items.'})
        tail = """getByRole('link', {name:'My items'}).click()"""
        owner = """page.getByRole('navigation', {name:'Account'})."""
        for query in (owner + tail, "await page.getByRole('link', {name:'Information management'}).click(); await page." + tail,
                "page.bySource('R:2@1').click()"):
            compiled = compile_test(query)
            self.assertIn('name: "My Items", exact: true', compiled)
            self.assertNotIn('name: "My items"', compiled)
        self.assertIn('name: "Account", exact: true', compile_test("page.bySource('R:2@1')"))
        self.assertIn('name: "Account", exact: true', compile_test("page.bySource('R:2')"))
        with self.assertRaisesRegex(ValueError, 'location requires'):
            compile_test("page.bySource('R:1').bySource('R:4')")
        with self.assertRaisesRegex(ValueError, 'location requires'):
            compile_test("await page.getByRole('link', {name:'Information management'}).click(); await page.bySource('R:4')")
        with self.assertRaisesRegex(ValueError, 'quoted constant ID'):
            compile_test('page.bySource(variable)')
        with self.assertRaisesRegex(ValueError, 'Ambiguous'):
            compile_test("async function open(menu) { return menu." + tail + "; }")
        self.assertIn('name: "My Items"', compile_test("test('S flow', async ({page}) => {\n  await page." + tail + "\n})"))
        comments = "// page.bySource('missing')\nconst example = \"sourceText('missing')\";"
        self.assertEqual(compile_test(comments), comments)

    def test_prose_control_lists_supply_named_browser_scopes(self):
        tree = source()
        tree.nodes['R'].text = ('Account menu is a navigation landmark exposing Home, Orders and History links; '
            'the rest are optional. The "Filter" region contains a group named "Trip type".')
        bindings = source_copy.browser_bindings(source_copy.catalog(tree))
        self.assertEqual(set(bindings), {('navigation', 'Account menu', 'link', n) for n in ('Home', 'Orders', 'History')}
            | {('region', 'Filter', 'group', 'Trip type')})

    def test_unannotated_quoted_variant_and_literal_remain_verbatim(self):
        tree = source()
        tree.nodes['R'].text = tree.nodes['R'].text.replace('"My items"(role=link)', '"My items"')
        entries = source_copy.catalog(tree)
        self.assertTrue(any(p.get('role') == 'link' and p['name'] == 'My items' for p in entries.values()))
        query = """test('S flow', async ({page}) => {\n  await page.getByText('+12').click();\n})"""
        compiled = source_locators.compile_test(query, entries, source_locators.scenario_spellings(tree))
        self.assertIn('getByText("(+12)", {exact: true})', compiled)
        self.assertEqual(source_locators.compile_test(query, entries, {}), query)
        with TemporaryDirectory() as folder:
            out = Path(folder)
            path = out / source_copy.APP_PATH
            path.parent.mkdir(parents=True)
            path.write_text(source_copy.app_file(entries))
            self.assertTrue(any('(+12)' in s for s in wording.missing(out, tree)))
            cid = next(k for k, p in entries.items() if p['name'] == '(+12)')
            (path.parent / 'Label.tsx').write_text(f'export const code = uiText["{cid}"];')
            self.assertFalse(any('(+12)' in s for s in wording.missing(out, tree)))

    def test_unresolved_binding_after_retry_only_drops_its_scenario(self):
        tree = source()
        tree.nodes['R'].scenarios.append({'id': 'T', 'steps': []})
        body = ("import {test} from '../harness/acceptance_fixture.cjs';\n"
            "test('S good', async ({page}) => { await page.bySource('R:2@1').click(); });\n"
            "test('T bad', async ({page}) => { await page.bySource('absent').click(); });\n")
        def model(system, user, label, parse, **kwargs):
            with self.assertRaisesRegex(ValueError, 'Unknown source ID'):
                parse(body)
            return parse(body)
        def listing(output, extra, target, **kwargs):
            target.write_text(json.dumps({'suites': [{'specs': [{'title': 'S good'}]}]}))
            return 0, ''
        with TemporaryDirectory() as folder, patch.object(acceptance.llm, 'ask_text', side_effect=model), \
                patch.object(acceptance, 'command', side_effect=listing):
            result = acceptance.generate(tree, Path(folder), SimpleNamespace(result=lambda: {'ok': True}))
        self.assertEqual(result['groups']['R'], {'scenarios': 2, 'listed': 1, 'removed': ['T']})

    def test_lost_check_reverts_even_a_higher_score_after_a_partial_run(self):
        tree = source()
        old = {'passed': 1, 'total': 3, 'tests': {'S flow': {'passed': False, 'verified_source': ['menu']}}}
        new = {'passed': 2, 'total': 3, 'tests': {'S flow': {'passed': False}}}
        with TemporaryDirectory() as folder, patch.object(acceptance, 'run', return_value=new):
            out = Path(folder)
            page = out / 'frontend/src/App.tsx'
            page.parent.mkdir(parents=True)
            page.write_text('original')
            state = Tools(out, free_scaffold.spec(tree), tree, old, lambda: 1000)
            state.write_file('frontend/src/App.tsx', 'regression')
            state.run_tests('S')
            self.assertEqual(page.read_text(), 'regression')
            self.assertIn('previously verified', state.run_tests())
            self.assertEqual((state.best_score, page.read_text()), (1, 'original'))


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 to run Chromium mutations')
class SourceBrowserTest(unittest.TestCase):
    def test_production_build_and_mutations(self):
        import shutil
        from arcgen import checks, contract, scaffold

        tree = source()
        spec = free_scaffold.spec(tree)
        entries = spec['source_copy']
        cases = [('menu', "await expect(page.bySource('R:2@1')).toBeVisible(); await page.bySource('R:2@1').click()"),
            ('code', "await expectExactText(page.locator('output'), sourceText('R:text1'))"),
            ('cell', "await expectTextToken(page.getByRole('cell'), 'Q42')"),
            ('picker', "await page.getByRole('button', {name:'From'}).click(); "
                "await page.getByRole('button', {name:'To',exact:true}).click(); await page.bySource('R:5').click()")]
        src = "import {test,expect,expectTextToken,expectExactText} from '../harness/acceptance_fixture.cjs';\n" + '\n'.join(
            f"test('{case} mutation', async ({{page}}) => {{ await page.goto('/'); {body}; }});" for case, body in cases)
        compiled = source_locators.compile_test(src, entries, {})
        with TemporaryDirectory() as folder:
            out = Path(folder)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            scaffold.write(out, spec)
            acceptance.setup(out)
            harness = out / '.arcgen/harness'
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (harness / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            code, msg = checks.npm_install(out)
            self.assertEqual(code, 0, msg)
            page = out / 'frontend/src/pages/HomePage.tsx'
            happy = '''import {useState} from "react";
import {uiText} from "../lib/source-copy";
export default function HomePage(){
  const [origin, setOrigin] = useState(false);
  const [destination, setDestination] = useState(false);
  return <main>
  <nav aria-label="Account"><a href="#details">{uiText["R:2"]}</a></nav>
  <nav aria-label="Quick list"><a href="#quick">{uiText["R:4"]}</a></nav>
  <output>{uiText["R:text1"]}</output>
  <table><tbody><tr><td><span>Q42</span>
    <span>Harbor</span></td></tr></tbody></table>
  <button onClick={() => {setOrigin(true); setDestination(false)}}>From</button>
  <button onClick={() => {setOrigin(false); setDestination(true)}}>To</button>
  {origin && <div><button>Station</button></div>}
  {destination && <div><button>Station</button></div>}
</main>}'''
            page.write_text(happy)
            checked = contract.check(out, spec, tree)
            self.assertEqual(checked['statuses']['R:2'], 'present', checked)
            acceptance.suite(out)['mutate.spec.ts'] = compiled
            good = acceptance.run(out, tree, 'good')
            self.assertEqual(good['passed'], 4, good)
            self.assertEqual(sum(k.startswith('arc-source') for k in good['tests']['menu mutation']['verified_source']), 2)
            self.assertTrue(all(t['verified_source'] for t in good['tests'].values()))
            self.assertTrue(any('source scope' in key for key in good['tests']['cell mutation']['verified_source']))
            page.write_text(happy.replace('R:2"', 'R:tmp"').replace('R:4"', 'R:2"').replace('R:tmp"', 'R:4"')
                .replace('{uiText["R:text1"]}', '+12').replace('</span>\n    <span>', '</span><span>')
                .replace('setOrigin(false); setDestination(true)', 'setDestination(true)'))
            bad = acceptance.run(out, tree, 'mutated')
            self.assertEqual((bad['passed'], bad['total']), (0, 4), bad)
            self.assertTrue(Tools._verified(good).isdisjoint(Tools._verified(bad)))
            self.assertIn('strict mode', json.dumps(bad['errors']))
