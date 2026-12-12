"""The browse tool: its step syntax, its report, and where it exists."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, browse, browser_check, scaffold
from arcgen.agent_tools import Tools, schema
from arcgen.requirements import Requirement, Tree


class BrowseTest(unittest.TestCase):
    def test_visible_item_text_and_accessible_container_name_are_distinct(self):
        child, named = browse.parse('within-item listitem "West :: 1" :: click link Map\n'
                                    'within listitem "West :: 1" :: click link Map')
        self.assertEqual(child['scope'], {'role': 'listitem', 'childText': 'West :: 1'})
        self.assertEqual(named['scope'], {'role': 'listitem', 'name': 'West :: 1'})
        for invalid in ('within-item listitem :: click link Map', 'within-item row West :: click link Map',
                        'within-item row " " :: click link Map', 'within-item row "West" :: goto /',
                        'within-item row "West :: click link Map'):
            with self.assertRaises(ValueError, msg=invalid):
                browse.parse(invalid)

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'Requires cached Chromium')
    def test_transient_name_collision_survives_leaving_the_page(self):
        import json
        existing = os.getenv('ARC_TEST_HARNESS')
        if not existing:
            self.skipTest('Set ARC_TEST_HARNESS; this control never installs dependencies')
        with TemporaryDirectory() as directory:
            output = Path(directory)
            acceptance.setup(output)
            for name in ('node_modules', 'browsers'):
                (output / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            (output / 'package.json').write_text('{"scripts":{"build":"node --version"}}')
            server = output / 'backend/dist/server.js'
            server.parent.mkdir(parents=True)
            server.write_text('''require('node:http').createServer((req, res) => {
  res.setHeader('Content-Type', 'text/html');
  if (req.url === '/done') return res.end('<h1>Complete</h1>');
  if (req.url === '/catalog') return res.end(
    '<a href="/items?next=a//b">Query</a><a href="/items#part//two">Fragment</a>' +
    '<a href="/items/x%2F%2Fy">Encoded</a><a hidden href="/items//1">Hidden</a>' +
    '<a href="https://example.invalid/a//b">External</a><a download href="/items//2">Export</a>' +
    '<a href="/items//">Slash</a><a role="button" href="/items//3">Action</a>' +
    '<section inert><a href="/items//4">Inactive</a></section>' +
    [1,2,3,4].map(n => '<a href="/items//private/' + n + '">Open ' + n + '</a>').join('') +
    '<a href="/done">Continue</a>');
  res.end(`<header><a href="/help">Help</a></header><main>
    <a href="/help">Help</a><label>Memo<input></label>
    <a href="/done">Continue</a></main>`);
}).listen(process.env.PORT, function () {
  console.log('Application listening at http://localhost:' + this.address().port);
});''')
            tree = Tree('R', {'R': Requirement('R', 'Draft', '', None)})
            steps = browse.parse('goto /\nexpect link Continue\nfill Memo = one\nfill Memo = two\n'
                                 'click link Continue\nexpect heading Complete')
            text = browse.run(output, tree, steps)
            result = json.loads((output / '.arcgen/harness/browse-result.json').read_text())
            self.assertTrue(all(step['ok'] for step in result['results']), text)
            self.assertEqual(result['shared'], [])  # Final page has no collision.
            self.assertIn('Help (header and page)', text)
            observed = result['nameObservations']
            self.assertEqual(observed, [{'step': 3, 'names': ['Help (header and page)']}])
            self.assertIn('Before step 3', text)
            self.assertIn('not a failed action', text)
            self.assertNotIn('pathObservation', result)

            for suffix, before in [('', None), ('\nclick link Continue\nexpect heading Complete', 3)]:
                text = browse.run(output, tree, browse.parse('goto /catalog\nexpect link Continue' + suffix))
                result = json.loads((output / '.arcgen/harness/browse-result.json').read_text())
                self.assertTrue(all(step['ok'] for step in result['results']), text)
                self.assertEqual(result['shared'], [])
                self.assertNotIn('nameObservations', result)
                self.assertEqual(result['pathObservation'], {'beforeStep': before, 'anchors':[10, 11, 12]})
                self.assertIn('empty interior path segments', text)
                self.assertIn('Before step 3' if before else 'Final page', text)

            server.write_text('''require('node:http').createServer((req, res) => {
  res.setHeader('Content-Type', 'text/html');
  if (req.url === '/4') return res.end('<h1>Complete</h1>');
  const n = Number(req.url.slice(1) || 0);
  const names = req.url === '/crowded' ? Array.from({length:12}, (_, i) => 'Help ' + i) : ['Help ' + n];
  const links = names.map(name => '<a href="/help">' + name + '</a>').join('');
  res.end('<header>' + links + '</header><main>' + links +
    '<a href="/' + (Number.isFinite(n) ? n + 1 : 4) + '">Continue</a></main>');
}).listen(process.env.PORT, function () {
  console.log('Application listening at http://localhost:' + this.address().port);
});''')
            path = 'goto /0\n' + 'expect link Continue\nclick link Continue\n' * 4 + 'expect heading Complete'
            text = browse.run(output, tree, browse.parse(path))
            result = json.loads((output / '.arcgen/harness/browse-result.json').read_text())
            self.assertTrue(all(step['ok'] for step in result['results']), text)
            self.assertEqual(len(result['nameObservations']), 3)
            self.assertEqual([row['names'] for row in result['nameObservations']],
                             [[f'Help {n} (header and page)'] for n in range(3)])
            text = browse.run(output, tree, browse.parse('goto /crowded\nexpect link Continue\n'
                                                        'click link Continue\nexpect heading Complete'))
            result = json.loads((output / '.arcgen/harness/browse-result.json').read_text())
            self.assertTrue(all(step['ok'] for step in result['results']), text)
            self.assertEqual(len(result['nameObservations'][0]['names']), 8)

            # Force navigation during the asynchronous diagnostic, then track
            # whether the pending locator action is ever dispatched outside.
            copied = browse.shutil.copyfile
            dispatched = output / 'outside-dispatch'
            def navigate_during_scan(source, target):
                result = copied(source, target)
                if Path(source).name == 'name_hazards.cjs':
                    with Path(target).open('a') as f:
                        f.write('''\nconst original = module.exports.sharedNames;
module.exports.sharedNames = async (page, options) => {
  const names = await original(page, options);
  await page.goto('about:blank');
  const getByRole = page.getByRole.bind(page);
  page.getByRole = (...args) => {
    require('node:fs').writeFileSync(%s, 'dispatched');
    return getByRole(...args);
  };
  return names;
};\n''' % json.dumps(str(dispatched)))
                return result
            with patch.object(browse.shutil, 'copyfile', side_effect=navigate_during_scan):
                text = browse.run(output, tree, browse.parse('goto /0\nexpect link Continue\nclick link Continue'))
            self.assertIn('leaves the generated application', text)
            self.assertFalse(dispatched.exists(), text)
            result = json.loads((output / '.arcgen/harness/browse-result.json').read_text())
            self.assertFalse(result.get('nameObservations'), result)

    def test_rejected_batch_reports_all_malformed_comparisons_without_running(self):
        steps = ('goto /\n\nexpect-text heading Receipt\n'
            'within region "Saved :: record" :: expect-text text "A = B"\n'
            'expect text "expect-text Not a command"\nexpect-value Total\n')
        tool = SimpleNamespace(free=True, output=Path('/unused'), tree=None, write_spill=None)
        with patch.object(browse, 'run') as run, self.assertRaises(ValueError) as caught:
            Tools.browse(tool, steps)
        run.assert_not_called()
        message = str(caught.exception)
        self.assertIn('3 malformed comparisons; no browser steps executed', message)
        for number in (3, 4, 6):
            self.assertIn(f'line {number}:', message)
        self.assertNotIn('line 5:', message)
        self.assertIn('only when checking visibility', message)
        self.assertIn('= <whole text>', message)
        with self.assertRaises(ValueError) as quoted:
            browse.parse('expect-text heading "Unclosed = Ready\nexpect-value Total')
        self.assertIn('2 malformed comparisons', str(quoted.exception))
        self.assertIn('close any target quotes', str(quoted.exception))

    def test_comparison_diagnostics_are_bounded_and_do_not_relax_holds(self):
        with self.assertRaises(ValueError) as caught:
            browse.parse('\n'.join('expect-text text ' + 'x' * 500 for _ in range(60)))
        message = str(caught.exception)
        self.assertIn('60 malformed comparisons', message)
        self.assertIn('54 more malformed comparisons', message)
        self.assertLess(len(message), 1400)
        with patch.object(browse, '_step_action') as parse_line, self.assertRaisesRegex(ValueError, 'Received 61 steps'):
            browse.parse('\n'.join(['expect-text text Missing'] * 61))
        parse_line.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'wait-get needs an active hold-get'):
            browse.parse('wait-get\nexpect-text heading Receipt\nexpect-value Total')
        corrected = ('hold-get /api/receipt\nexpect-text heading Receipt = Receipt\n'
            'wait-get\nexpect-value Total = 3\nrelease-get')
        self.assertEqual([step['op'] for step in browse.parse(corrected)],
            ['hold-get','expect-text','wait-get','expect-value','release-get'])
        with self.assertRaisesRegex(ValueError, 'Finish with release-get'):
            browse.parse(corrected.rsplit('\n', 1)[0])

    def test_quoted_comparison_delimiters_and_empty_values_keep_their_meaning(self):
        steps = browse.parse('within region "Draft :: actions" :: expect-text text "A = B" = "C = D"\n'
            'expect-value "A = B" =\nexpect text "expect-text Not a command"\n'
            'expect-aria-selected tab "A = B" = true\nexpect-selected-label combobox Shade = "Blue = Green"')
        self.assertEqual((steps[0]['name'], steps[0]['value'], steps[0]['scope']),
            ('A = B','C = D',{'role':'region','name':'Draft :: actions'}))
        self.assertEqual((steps[1]['name'], steps[1]['value']), ('A = B',''))
        self.assertEqual(steps[2]['name'], 'expect-text Not a command')
        self.assertEqual(steps[3]['value'], 'true')
        self.assertEqual(steps[4]['value'], 'Blue = Green')

    def test_steps_locate_as_graders_do(self):
        steps = browse.parse('goto /\nclick link Login\nfill Email = a@b.c\nfill textbox "Password" = x\n'
            'select Nationality = China\ncheck checkbox I agree\nexpect text Login successful\nclick Sign in\npress Enter')
        self.assertEqual([(s['op'], s.get('by'), s.get('name'), s.get('value')) for s in steps], [
            ('goto', None, None, '/'), ('click', 'link', 'Login', None), ('fill', 'label', 'Email', 'a@b.c'),
            ('fill', 'textbox', 'Password', 'x'), ('select', 'label', 'Nationality', 'China'),
            ('check', 'checkbox', 'I agree', None), ('expect', 'text', 'Login successful', None),
            ('click', 'text', 'Sign in', None), ('press', None, None, 'Enter')])
        named = browse.parse('within region "Draft :: actions" :: fill label = review :: approve')[0]
        self.assertEqual((named['scope'], named['value']), ({'role':'region','name':'Draft :: actions'}, 'review :: approve'))
        for source in ('fill Search =', 'within region "Filters" :: fill textbox Search =   ', 'fill Search = ""'):
            self.assertEqual(browse.parse(source)[0]['value'], '')
        self.assertEqual(browse.parse('fill Formula = a = b =')[0]['value'], 'a = b =')
        self.assertEqual(browse.parse('uncheck Available')[0]['by'], 'label')
        self.assertEqual(len(browse.parse('\n\n'.join(['press Tab'] * 60))), 60)
        with self.assertRaisesRegex(ValueError, 'Received 61 steps'):
            browse.parse('\n'.join(['press Tab'] * 61))
        for bad in ('jump /', 'fill Email', '',
                    'within banner click button Open', 'within region Drafts :: goto /', 'within label A :: click Save'):
            with self.subTest(bad=bad[:20]), self.assertRaises(ValueError):
                browse.parse(bad)

    def test_report_shows_the_failing_step_shared_names_and_the_snapshot(self):
        text = browse.report({'results': [{'line': 'goto /', 'ok': True}, {'line': 'click button Save', 'ok': False,
            'error': '\x1b[2mlocator.click: strict mode violation\x1b[22m'}], 'url': 'http://x/items',
            'shared': ['Save'], 'errors': ['TypeError: x is undefined'], 'snapshot': '- button "Save"\n' * 2},
            'GET /api/items 500')
        self.assertIn('ok   goto /\nFAIL click button Save\nlocator.click: strict mode violation', text)
        self.assertIn('Names graders\' strict locators would find twice here: Save', text)
        self.assertIn('Console errors: TypeError: x is undefined', text)
        self.assertIn('Server log tail:\nGET /api/items 500', text)
        self.assertTrue(text.endswith('- button "Save"\n- button "Save"\n'))

    def test_hidden_assertion_keeps_literal_names_and_the_selected_owner(self):
        steps = browse.parse('expect button Ready = visible\nwithin region "Saved" :: expect-hidden text "A = B"')
        self.assertEqual(steps[0]['name'], 'Ready = visible')
        self.assertEqual((steps[1]['op'], steps[1]['by'], steps[1]['name'], steps[1]['scope']),
                         ('expect-hidden', 'text', 'A = B', {'role':'region', 'name':'Saved'}))
        failure = browse.report({'results':[{'line':steps[0]['line'], 'ok':False, 'error':'timeout'}]})
        self.assertIn('exact name', failure)
        self.assertIn('expect-hidden', failure)

    def test_without_a_browser_it_says_so_and_it_exists_only_without_a_spec(self):
        with TemporaryDirectory() as directory:
            self.assertIn('not installed yet', browse.run(Path(directory), None, browse.parse('goto /')))
        self.assertIn('browse', [tool['function']['name'] for tool in schema({'free': True})])
        self.assertNotIn('browse', [tool['function']['name'] for tool in schema(scaffold.EMPTY_SPEC)])

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for Chromium integration')
    def test_immediate_and_eventual_visibility_and_request_evidence(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            acceptance.setup(output)
            harness = output / '.arcgen/harness'
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (harness / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            else:
                self.assertTrue(browser_check.install(output)['ok'])
            (output / 'package.json').write_text('{"scripts":{"build":"node --version"}}')
            server = output / 'backend/dist/server.js'
            server.parent.mkdir(parents=True)
            server.write_text("""const {createServer} = require('node:http');
createServer((req, res) => {
  if (req.url === '/api/stage') return setTimeout(() => res.end('ready'), 900);
  if (req.url.startsWith('/api/draft?')) { res.writeHead(409); return res.end('private response'); }
  if (req.url.startsWith('/api/')) return res.end('ok');
  res.setHeader('Content-Type', 'text/html');
  res.end(`<header><button id="open">Open</button></header>
    <section aria-label="Other actions"><button>Open</button><input aria-label="Filter" value="draft">
    <input type="checkbox" aria-label="Available" checked><output></output></section><main></main><script>
    const filter = document.querySelector('[aria-label="Filter"]');
    const available = document.querySelector('[aria-label="Available"]');
    const report = () => document.querySelector('output').textContent =
      filter.value === '' && !available.checked ? 'Filters cleared' : 'Filters active';
    filter.oninput = available.onchange = report;
    const main = document.querySelector('main');
    document.querySelector('#open').onclick = async () => {
      await fetch('/api/stage');
      if (location.search === '?change') history.pushState(null, '', '/next');
      main.innerHTML = '<button>Save</button>';
      main.querySelector('button').onclick = async () => {
        await fetch('/api/draft?private-query=1', {method:'POST'});
        for (let i = 0; i < 9; i++) await fetch('/api/list/' + i);
        main.innerHTML = '<p>Conflict</p><button>Retry</button>';
        main.querySelector('button').onclick = () => fetch('/api/retry', {method:'POST'});
      };
    };
  </script>`);
}).listen(process.env.PORT, function () { console.log('Application listening at http://localhost:' + this.address().port); });""")
            tree = Tree('R', {'R': Requirement('R', 'Drafts', '', None)})
            steps = browse.parse('goto /\nwithin region "Other actions" :: expect button Open\n'
                'fill Filter =\nwithin region "Other actions" :: uncheck checkbox Available\nuncheck Available\n'
                'expect text Filters cleared\n'
                'within banner :: click button Open\nobserve button Save\nexpect button Save\n'
                'observe button Save\nclick button Save\nexpect text Conflict\nclick button Retry\nexpect text Saved')
            text = browse.run(output, tree, steps)
            self.assertIn('ok   expect text Filters cleared', text, text)
            self.assertIn('observe button Save -> hidden or absent\nok   expect button Save\n'
                'ok   observe button Save -> visible', text, text)
            self.assertRegex(text, r'Hidden or absent on observe, visible on the next expect for the same locator '
                                   r'at steps 8-9 \(\d+ ms\)')
            self.assertIn('FAIL expect text Saved', text)
            network = text.split('App requests (step when started):\n')[1].split('\nConsole errors:')[0]
            self.assertIn('POST /api/draft -> 409', network)
            self.assertIn('GET /api/list/8 -> 200', network)
            self.assertIn('POST /api/retry -> 200', network)
            self.assertEqual(network.count('- step '), 8)
            self.assertNotIn('private-query', network)
            self.assertNotIn('private response', network)
            # A different scope or role, a different label, or a navigation
            # between steps cannot establish a visibility change.
            separate = browse.parse('goto /\nwithin banner :: observe checkbox Available\n'
                'within region "Other actions" :: expect checkbox Available\n'
                'within banner :: observe button Filter\nwithin banner :: expect button Open\n'
                'within banner :: observe link Open\nwithin banner :: expect button Open\n'
                'within region "Other actions" :: observe checkbox Open\nreload\n'
                'within banner :: expect button Open')
            report = browse.run(output, tree, separate)
            self.assertNotIn('FAIL ', report)
            self.assertNotIn('Hidden or absent on observe', report)
            changed = browse.run(output, tree, browse.parse(
                'goto /?change\nwithin banner :: click button Open\nobserve button Save\nexpect button Save'))
            self.assertIn('observe button Save -> hidden or absent\nok   expect button Save', changed)
            self.assertIn('/next', changed)
            self.assertNotIn('Hidden or absent on observe', changed)
            server.write_text("""require('node:http').createServer((_req, res) => {
  res.setHeader('Content-Type', 'text/html');
  res.end('<button style="position:fixed;left:-250px">Details</button>');
}).listen(process.env.PORT, function () { console.log('Application listening at http://localhost:' + this.address().port); });""")
            text = browse.run(output, tree, browse.parse('goto /\nobserve button Details\nclick button Details'))
            self.assertIn('observe button Details -> visible', text)
            self.assertIn('FAIL click button Details', text)
            self.assertEqual(text.count('element is outside of the viewport'), 1)

            server.write_text("""require('node:http').createServer((_req, res) => {
  res.setHeader('Content-Type', 'text/html');
  res.end(`<section aria-label="Queue"><button>Review</button><button hidden>Review</button></section>
    <button>Review</button><section aria-label="Other"></section><section aria-label="Other"></section>
    <button onclick="setTimeout(() => document.querySelector('section button').hidden = true, 150)">Dismiss</button>
    <button onclick="setTimeout(() => document.querySelector('section').remove(), 150)">Close queue</button>`);
}).listen(process.env.PORT, function () { console.log('Application listening at http://localhost:' + this.address().port); });""")
            def probe(actions):
                return browse.run(output, tree, browse.parse('goto /\nexpect button Dismiss\n' + actions))
            hidden = 'within region "Queue" :: expect-hidden button Review'
            for action, expected in [
                    ('within region "Queue" :: expect button Review\nclick button Dismiss\n' + hidden
                     + '\nexpect button Review', 'ok   expect button Review'),
                    ('expect-hidden button Review', 'FAIL expect-hidden button Review'),
                    ('click button Close queue\n' + hidden, 'FAIL ' + hidden),
                    ('within region "Missing" :: expect-hidden button Review', 'FAIL within region "Missing"'),
                    ('within region "Other" :: expect-hidden button Review', 'strict mode violation')]:
                with self.subTest(action=action):
                    self.assertIn(expected, probe(action))



if __name__ == '__main__':
    unittest.main()
