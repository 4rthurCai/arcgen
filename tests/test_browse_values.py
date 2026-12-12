import os
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from arcgen import acceptance, browse, browser_check
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree


class BrowseValueTest(unittest.TestCase):
    def test_destination_comparison_requires_an_app_path(self):
        step, = browse.parse('within region Orders :: observe-href link "Line = 1" = /note/2?q=x#item')
        self.assertEqual((step['by'], step['name'], step['value'], step['scope']['name']),
                         ('link', 'Line = 1', '/note/2?q=x#item', 'Orders'))
        for bad in ('link Read', 'text Read = /', 'link "" = /', 'Read = ../next', 'Read = //host/path',
                    'Read = /\\host', 'Read = https://example.test', 'Read = /a b', 'Read = /\x01/host'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                browse.parse('observe-href ' + bad)

    def test_response_pause_has_distinct_local_read_semantics(self):
        steps = browse.parse('hold-response /reports?person=2\nwait-response\nrelease-response')
        self.assertEqual((steps[0]['path'], steps[0]['method']), ('/reports?person=2', 'GET'))
        for bad in ('hold-response /items', 'wait-response', 'release-response',
                    'hold-response //example.test/x\nrelease-response', 'hold-response /x#fragment\nrelease-response',
                    'hold-response /x\nrelease-response 401', 'hold-response /x\nwait-get\nrelease-response',
                    'hold-response /x\nrelease-write', 'hold-write PUT\nrelease-response',
                    'hold-get /x\nwait-response\nrelease-get', 'hold-response /x\nhold-get /y\nrelease-get'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                browse.parse(bad)

    def test_held_write_requires_one_local_response(self):
        for command, path in [('hold-write POST', None), ('hold-write PATCH /notes/2?q=x', '/notes/2?q=x')]:
            steps = browse.parse(command + '\nwait-write\nrelease-write')
            self.assertEqual(steps[0]['path'], path)
        for bad in ('hold-write GET', 'hold-write POST //external', 'hold-write DELETE /x#fragment',
                    'hold-write PUT /x\nrelease-get', 'hold-get /x\nrelease-write',
                    'hold-write POST\nhold-write PATCH', 'wait-write', 'release-write 500'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                browse.parse(bad)

    def test_held_get_requires_a_local_path_and_a_complete_sequence(self):
        steps = browse.parse('hold-get /api/items?q=1\nwait-get\nrelease-get 503')
        self.assertEqual((steps[0]['path'], steps[-1]['status']), ('/api/items?q=1', 503))
        for bad in ('hold-get /items', 'wait-get', 'release-get', 'hold-get //other/items\nrelease-get',
                    'hold-get /items\nrelease-get 201', 'hold-get /a\nhold-get /b\nrelease-get'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                browse.parse(bad)

    def test_upload_requires_one_source_file_and_no_host_path(self):
        from arcgen import requirements
        given = 'Input file content in JSON string notation is "One\\r\\nTwo".'
        cases = [{'id':'one', 'steps':[{'Given':given}]},
                 {'id':'two', 'steps':[{'Given':given}, {'Given':given}]},
                 {'id':'then', 'steps':[{'Then':given}]}]
        tree = Tree('R', {'R':Requirement('R', '', '', None, scenarios=cases)})
        self.assertEqual(requirements.scenario_file_inputs(cases), {'one':'One\r\nTwo'})
        def steps(sid, filename):
            return browse.parse('within region Preview :: upload "Sample = bytes" = ' +
                json.dumps({'scenario':sid,'name':filename,'type':'text/plain'}))
        step, = steps('one', 'receipt.txt')
        self.assertEqual((step['by'], step['name'], step['scope']['name']), ('label', 'Sample = bytes', 'Preview'))
        for name in ('../notes', 'elsewhere\\file', '/etc/hosts', '..', ''):
            with self.subTest(name=name), self.assertRaises(ValueError):
                steps('one', name)
        with TemporaryDirectory() as directory:
            for sid in ('two', 'then', 'unknown'):
                self.assertIn('Unavailable: ' + sid, browse.run(Path(directory), tree, steps(sid, 'receipt.txt')))
        for extra in ({'text':'', 'scenario':'one'}, {'path':'/etc/hosts'}, {'text':None}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                browse.parse('upload Receipt = ' + json.dumps({'name':'doc.txt','type':'text/plain',**extra}))

    def test_selected_label_identifies_one_combobox(self):
        step, = browse.parse('within region Dispatch :: expect-selected-label combobox "Zone = next" = "Upper Bay"')
        self.assertEqual((step['by'], step['name'], step['value'], step['scope']['name']),
                         ('combobox', 'Zone = next', 'Upper Bay', 'Dispatch'))
        for target in ('textbox Zone', 'Zone', 'combobox ""'):
            with self.subTest(target=target), self.assertRaises(ValueError):
                browse.parse(f'expect-selected-label {target} = Upper Bay')

    def test_literal_fragment_is_a_scoped_read_only_assertion(self):
        step, = browse.parse('within region "Summary" :: expect-contains heading "A+B (v2)"')
        self.assertEqual((step['by'], step['name'], step['scope']), ('heading', 'A+B (v2)', {'role':'region','name':'Summary'}))
        for bad in ('expect-contains label Total', 'expect-contains heading ""', 'click-contains button Open'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                browse.parse(bad)

    def test_paste_preserves_clipboard_text(self):
        import json
        value = '  Pacific\t2\n"Blue"\t3\n'
        step, = browse.parse('paste ' + json.dumps(value))
        self.assertEqual(step['value'], value)
        for invalid in ('paste false', 'paste unquoted', 'paste "unclosed', 'within region Intake :: paste "Parcel"'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                browse.parse(invalid)

    def test_clipboard_replacement_has_no_implicit_key_or_scope(self):
        for value in ['', ' \t"Green"\n  ', '一\n二']:
            line = 'clipboard-text ' + json.dumps(value)
            self.assertEqual(browse.parse(line), [{'op':'clipboard-text', 'line':'clipboard-text', 'value':value}])
        for invalid in ('clipboard-text null', 'clipboard-text sample', 'clipboard-text Ctrl+V "sample"',
                        'within region Draft :: clipboard-text "sample"', 'clipboard-text "" "other"'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                browse.parse(invalid)

    def test_drag_locates_each_endpoint_in_the_requested_region(self):
        step, = browse.parse('within region Dispatch :: drag button "Ready to move" to list "To ship"')
        self.assertEqual((step['by'], step['name']), ('button', 'Ready to move'))
        self.assertEqual(step['destination'], {'by':'list', 'name':'To ship'})
        self.assertEqual(step['scope'], {'role':'region', 'name':'Dispatch'})
        for invalid in ('drag button X', 'drag button X to CSS .target', 'drag button "Bad to list Y'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                browse.parse(invalid)

    def test_large_page_retains_controls_after_a_collection_and_the_complete_middle(self):
        with TemporaryDirectory() as directory:
            tree = Tree('R', {'R':Requirement('R', 'Inventory', '', None)})
            state = Tools(Path(directory), {'free':True, 'modules':[]}, tree, {}, lambda: 60)
            rows = [f'  - listitem "Product {index}"' for index in range(540)]
            rows[130] += '\n    - button "Schedule pickup"'
            snapshot = '\n'.join(['- heading "Warehouse"', *rows, '- dialog "Confirm delivery"'])
            report = browse.report({'snapshot':snapshot}, save_snapshot=state.write_spill)
            self.assertIn('Warehouse', report)
            self.assertIn('Confirm delivery', report)
            self.assertIn('Schedule pickup', report)
            self.assertNotIn('Product 260', report)
            path = next((Path(directory) / '.arcgen/agent/spill').glob('*.txt'))
            self.assertIn(path.name, report)
            self.assertEqual(path.read_text(), snapshot)
            self.assertIn('Product 260', state.read_file(str(path.relative_to(directory)), offset=262, limit=1))
            short = browse.report({'snapshot':'- button "Confirm"'}, save_snapshot=self.fail)
            self.assertIn('- button "Confirm"', short)

    def test_confirmed_journey_uses_a_retrievable_excerpt_and_keeps_diagnostics(self):
        steps = browse.parse('click button Orders\nwithin region Orders :: expect row Parcel')
        rows = [f'  - row "Parcel {n}"' for n in range(170)]
        rows[90] = '  - row "Parcel" [selected]'
        tree = '\n'.join(['- region "Orders"', *rows])
        saved = []
        def save(text):
            saved.append(text)
            return '.arcgen/agent/spill/001.txt'
        result = {'results':[{'line':s['line'], 'ok':True} for s in steps], 'snapshot':tree, 'url':'/orders'}
        short = browse.report(result, save_snapshot=save, requested_steps=steps)
        self.assertEqual(saved, [tree])
        self.assertIn('001.txt', short)
        self.assertIn('row "Parcel" [selected]', short)
        self.assertLess(len(short), len(tree) // 2)
        for extra in ({'errors':['render failure']}, {'shared':['two matching controls']},
                      {'requests':[{'step':1, 'method':'GET', 'path':'/orders', 'status':503}]},
                      {'results':result['results'][:-1]},
                      {'results':[result['results'][0], {'line':steps[-1]['line'], 'ok':False, 'error':'missing row'}]}):
            self.assertIn(tree, browse.report({**result, **extra}, save_snapshot=self.fail, requested_steps=steps))
        def full_disk(_):
            raise OSError('disk full')
        for writer in (None, full_disk, lambda _: None):
            self.assertIn(tree, browse.report(result, save_snapshot=writer, requested_steps=steps))
        for script in ('observe row Parcel', 'click row Parcel', 'goto /\nexpect row Parcel',
                       'click button Orders\nexpect-hidden row Late',
                       'click button Orders\nobserve row Late\nexpect row Parcel'):
            parsed = browse.parse(script)
            entries = [{'line':s['line'], 'ok':True} for s in parsed]
            for entry, request in zip(entries, parsed):
                if request['op'] == 'observe':
                    entry['visible'] = False
            self.assertIn(tree, browse.report({'results':entries, 'snapshot':tree},
                                              save_snapshot=self.fail, requested_steps=parsed))

    def test_comparisons_keep_names_and_expected_values_separate(self):
        field, cell, empty, reload = browse.parse(
            'expect-value textbox "Price = total" = =6 + 3\n'
            'within treegrid Parcels :: expect-text gridcell Cost = 9\n'
            'expect-value Discount = ""\nreload')
        self.assertEqual((field['by'], field['name'], field['value']), ('textbox', 'Price = total', '=6 + 3'))
        self.assertEqual((cell['scope'], cell['by'], cell['name'], cell['value']),
                         ({'role':'treegrid', 'name':'Parcels'}, 'gridcell', 'Cost', '9'))
        self.assertEqual((empty['by'], empty['value'], reload['op']), ('label', '', 'reload'))
        self.assertEqual(browse.parse('expect text Price = total')[0]['name'], 'Price = total')
        quoted = browse.parse("within region 'X :: Y' :: expect-value textbox 'P = total' = 3")[0]
        self.assertEqual((quoted['scope']['name'], quoted['name'], quoted['value']), ('X :: Y', 'P = total', '3'))
        with self.assertRaises(ValueError):
            browse.parse('expect-value textbox "P = total = 3')
        with self.assertRaises(ValueError):
            browse.parse('expect-value textbox Discount')
        with self.assertRaises(ValueError):
            browse.parse('within region Parcels :: reload')

    def test_explicit_selection_uses_a_role_and_boolean(self):
        step, = browse.parse('within tablist Stages :: expect-aria-selected tab "Review = next" = false')
        self.assertEqual((step['by'], step['name'], step['value']), ('tab', 'Review = next', 'false'))
        for invalid in ('tab Review = yes', 'Review = true', 'text Review = false', 'tab "" = true'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                browse.parse('expect-aria-selected ' + invalid)

    def prepare_server(self, out):
        acceptance.setup(out)
        harness = out / '.arcgen/harness'
        if existing := os.getenv('ARC_TEST_HARNESS'):
            for part in ('node_modules', 'browsers'):
                (harness / part).symlink_to(Path(existing).resolve() / part)
        else:
            self.assertTrue(browser_check.install(out)['ok'])
        (out / 'package.json').write_text('{"scripts":{"build":"node --version"}}')
        server = out / 'backend/dist/server.js'
        server.parent.mkdir(parents=True)
        return server

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses Chromium')
    def test_menu_paste_after_replacement_is_independent_of_focused_keyboard_paste(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            server = self.prepare_server(out)
            html = """<label>Original<input id="srcNote" readonly></label><label>Draft<textarea id="draft"></textarea></label>
              <button id="cut">Cut note</button><button hidden role="menuitem" id="applyNote">Paste</button>
              <output>Ready</output><script>
              const feedback=document.querySelector('output');
              srcNote.value=sessionStorage.source ?? 'North';
              draft.value=sessionStorage.draft ?? '';
              let pending, gestures=0;
              cut.onclick=async()=>{pending=srcNote.value; await navigator.clipboard.writeText(pending);
                draft.focus(); feedback.textContent='Selected'};
              function put(data,mode) {
                if(data===pending) srcNote.value='';
                sessionStorage.source=srcNote.value;
                sessionStorage.draft=draft.value=data;
                feedback.textContent=mode+' '+(++gestures);
              }
              draft.onpaste=e=>{if(e.isTrusted){e.preventDefault();put(e.clipboardData.getData('text/plain'),'Key')}};
              draft.oncontextmenu=e=>{e.preventDefault();applyNote.hidden=false};
              applyNote.onclick=async()=>put(pending || await navigator.clipboard.readText(),'Menu');
              </script>"""
            server.write_text("""require('node:http').createServer((req,res) => {
              if (req.url === '/api/health') return res.end('ok');
              res.setHeader('Content-Type','text/html'); res.end(""" + json.dumps(html) + """);
            }).listen(process.env.PORT, function () {
              console.log('Application listening at http://localhost:' + this.address().port);
            });""")
            tree = Tree('R', {'R': Requirement('R', 'Notes', 'Use the external clipboard.', None)})
            before = ('goto /\nclipboard-text ""\nclick button Cut note\nexpect text Selected\n'
                      'clipboard-text "South"\nexpect-value textbox Draft = ""\n')
            after = 'reload\nexpect-value textbox Draft = South\nexpect-value textbox Original = North'
            menu = browse.parse(before + 'right-click textbox Draft\nclick menuitem Paste\nexpect text Menu 1\n' + after)
            key = browse.parse(before + 'press ControlOrMeta+v\nexpect text Key 1\n' + after)
            no_page = browse.run(out, tree, browse.parse('clipboard-text "unpublished input"'))
            self.assertIn('Open an application page', no_page)
            self.assertNotIn('unpublished input', no_page)
            self.assertIn('FAIL expect-value textbox Draft = South', browse.run(out, tree, menu))
            keyboard = browse.run(out, tree, key)
            self.assertIn('ok   expect-value textbox Original = North', keyboard)
            self.assertIn('ok   expect text Key 1', keyboard)
            self.assertNotIn('clipboard-text "South"', keyboard)
            server.write_text(server.read_text().replace('pending || await', 'await'))
            self.assertIn('ok   expect-value textbox Original = North', browse.run(out, tree, menu))

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses Chromium')
    def test_explicit_paste_uses_one_gesture_and_failed_key_keeps_modifier_evidence(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            self.prepare_server(out).write_text("""require('node:http').createServer((req,res) => {
  if (req.url === '/api/health') return res.end('ok');
  res.setHeader('Content-Type','text/html');
  res.end('<button>Import</button><output>Ready</output><script>' +
    'let calls=0; document.onkeydown=async e=>{' +
    'if(!e.isTrusted || e.key.toLowerCase()!=="v")return; e.preventDefault(); calls++;' +
    'if(e.ctrlKey && e.shiftKey && !e.metaKey && !e.altKey) ' +
    'document.getElementsByTagName("output")[0].value=calls+" "+await navigator.clipboard.readText();' +
    '};</script>');
}).listen(process.env.PORT, '127.0.0.1', function () {
  console.log('Application listening at http://localhost:' + this.address().port);
});""")
            tree = Tree('R', {'R': Requirement('R', 'Import', 'Paste with Ctrl+Shift+V.', None)})
            steps = browse.parse('goto /\nclick button Import\npaste Ctrl+Shift+V "Lime"\n'
                                 'expect-text status "" = 1 Lime\npress Cmd+Shift+K\nexpect text Rotated')
            report = browse.run(out, tree, steps)
            self.assertIn('ok   expect-text status "" = 1 Lime', report)
            self.assertIn('FAIL expect text Rotated', report)
            self.assertIn('Key at step 5: button', report)
            self.assertIn('Observed modifiers: Meta+Shift', report)

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses Chromium')
    def test_external_replacement_after_internal_cut_checks_both_records(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            server = self.prepare_server(out)
            server.write_text("""require('node:http').createServer((req,res) => {
  if (req.url === '/api/health') return res.end('ok');
  res.setHeader('Content-Type','text/html');
  res.end('<label>Original<input id="originNote" readonly></label><button id="cutNote">Cut note</button>' +
    '<label>Draft<textarea id="draft"></textarea></label><script>' +
    'originNote.value=sessionStorage.getItem("source") ?? "North"; draft.value=sessionStorage.draft ?? "";' +
    'let pending; cutNote.onclick=()=>{pending=originNote.value};' +
    'draft.onpaste=e=>{if(!e.isTrusted)return; e.preventDefault();' +
    'const text=e.clipboardData.getData("text/plain");' +
    'if(pending){draft.value=pending;originNote.value=""}else{draft.value=text}' +
    'sessionStorage.source=originNote.value;sessionStorage.draft=draft.value;};</script>');
}).listen(process.env.PORT, '127.0.0.1', function () {
  console.log('Application listening at http://localhost:' + this.address().port);
});""")
            tree = Tree('R', {'R': Requirement('R', 'Notes', 'Paste plain text from the external clipboard.', None)})
            steps = browse.parse('goto /\nclick button Cut note\nclick textbox Draft\npaste "South"\nreload\n'
                'expect-value textbox Draft = South\nexpect-value textbox Original = North')
            broken = browse.run(out, tree, steps)
            self.assertIn('FAIL expect-value textbox Draft = South', broken)
            server.write_text(server.read_text().replace('if(pending)',
                'if(pending && !e.clipboardData.types.includes("text/plain"))'))
            repaired = browse.run(out, tree, steps)
            self.assertNotIn('FAIL', repaired)
            self.assertIn('ok   expect-value textbox Original = North', repaired)

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses Chromium')
    def test_parent_navigation_while_content_is_pending_and_after_return_home(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            server = self.prepare_server(out)
            server.write_text("""require('node:http').createServer((req,res) => {
  if (req.url === '/api/health') return res.end('ok');
  if (req.url === '/api/photo') return res.end('Photo ready');
  res.setHeader('Content-Type','text/html');
  if (req.url === '/') return res.end('<a href="/atlas">Atlas</a>');
  if (req.url === '/atlas/index') return res.end('<h1>Index</h1><a href="/">Home</a>');
  res.end('<nav hidden><a href="/atlas/index">Index</a></nav><output></output>' +
    '<script>fetch("/api/photo").then(r => r.text()).then(text => {' +
    'document.querySelector("output").textContent=text; document.querySelector("nav").hidden=false;})</script>');
}).listen(process.env.PORT, '127.0.0.1', function () {
  console.log('Application listening at http://localhost:' + this.address().port);
});""")
            tree = Tree('R', {'R': Requirement('R', 'Atlas', 'The public index stays available while photos load.', None)})
            check = 'observe-href link Index = /atlas/index'
            steps = browse.parse('goto /\nhold-get /api/photo\nclick link Atlas\nwait-get\n' + check
                + '\nrelease-get\nexpect text Photo ready\n' + check + '\nclick link Index\nexpect heading Index\n'
                'click link Home\nclick link Atlas\nclick link Index\nexpect heading Index')
            for early in (False, True):
                if early:
                    server.write_text(server.read_text().replace('<nav hidden>', '<nav>'))
                report = browse.run(out, tree, steps)
                self.assertNotIn('FAIL', report)
                self.assertEqual(report.count(check + ' -> href matches'), 2 if early else 1, report)
                self.assertEqual(report.count(check + ' -> hidden or absent'), 0 if early else 1, report)
                self.assertEqual(report.count('expect heading Index'), 2, report)

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses Chromium')
    def test_observe_href_samples_the_current_scoped_destination_without_following_it(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            server = self.prepare_server(out)
            server.write_text("""require('node:http').createServer((req,res) => {
  if (req.url === '/api/health') return res.end('ok');
  if (req.url === '/read') return res.end('next?q=1#here');
  if (req.url.startsWith('/items/')) require('node:fs').writeFileSync('followed', 'yes');
  res.setHeader('Content-Type','text/html');
  res.end('<base href="/items/"><aside><a href="/">View</a></aside>' +
    '<main><a id="item" href="prior">View</a><a hidden href="/">View</a></main>' +
    '<a href="previous" role="menuitem">Back</a><span role="link">Preview</span><button onclick="load()">Refresh</button>' +
    '<script>async function load(){item.href = await (await fetch("/read")).text(); ready.textContent="Ready"}</script>' +
    '<output id="ready"></output>');
}).listen(process.env.PORT, '127.0.0.1', function () {
  console.log('Application listening at http://localhost:' + this.address().port);
});""")
            tree = Tree('R', {'R': Requirement('R', 'Library', '', None)})
            check = 'within main :: observe-href link View = /items/next?q=1#here\n'
            result = browse.run(out, tree, browse.parse(
                'goto /\nhold-response /read\nclick button Refresh\nwait-response\n' + check +
                'release-response\nexpect text Ready\n' + check +
                'within main :: observe-href link View = /items/next?q=1\n'
                'within main :: observe-href link View = /items/next?q=2#here\n'
                'observe-href menuitem Back = /items/previous\nobserve-href link Missing = /\n'
                'observe-href link Preview = /\nobserve-href link View = /'))
            self.assertIn(check.strip() + ' -> href differs', result)
            self.assertIn(check.strip() + ' -> href matches', result)
            self.assertEqual(result.count(' -> href differs'), 3)
            self.assertIn('menuitem Back = /items/previous -> href matches', result)
            self.assertIn('Missing = / -> hidden or absent', result)
            self.assertIn('Preview = / -> no native anchor href', result)
            self.assertIn('FAIL observe-href link View = /', result)
            self.assertIn('Multiple visible links match', result)
            self.assertFalse((out / 'followed').exists())

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses Chromium')
    def test_real_old_read_can_arrive_after_denial_or_be_canceled(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            server = self.prepare_server(out)
            server.write_text("""let count = 0, allowed = true;
require('node:http').createServer((req,res) => {
  res.setHeader('Cache-Control', 'no-store');
  if (req.url === '/api/health') return res.end('ok');
  if (req.url === '/read?view=1') {
    if (req.method === 'POST') { allowed = false; return res.end('Revoked'); }
    res.statusCode = allowed ? 200 : 403;
    return res.end((allowed ? 'Allowed ' : 'Denied ') + ++count);
  }
  if (req.url === '/read?view=2') return res.end('Other');
  res.setHeader('Content-Type','text/html');
  res.end(`<script>
    let controller;
    async function read() {
      controller = new AbortController();
      try {
        const result = await fetch('/read?view=1',{signal:controller.signal, cache:'no-store'});
        past.textContent = await result.text();
      } catch(e) { past.textContent=e.name; }
    }
    async function revoke() {
      await fetch('/read?view=1',{method:'POST'});
      now.textContent = await (await fetch('/read?view=1',{cache:'no-store'})).text();
    }
  </script>
  <button onclick="read()">Start</button><button onclick="controller.abort()">Cancel</button>
  <button onclick="revoke()">Revoke</button>
  <button onclick="fetch('/read?view=2').then(r=>r.text()).then(t=>now.textContent=t)">Other</button>
  <output id="past" aria-label="Prior">Pending</output><output id="now" aria-label="Current"></output>`);
}).listen(process.env.PORT, '127.0.0.1', function () {
  console.log('Application listening at http://localhost:' + this.address().port);
});""")
            tree = Tree('R', {'R': Requirement('R', 'Library', '', None)})
            journey = ('goto /\nhold-response /read?view=1\nclick button Other\nexpect-text status Current = Other\n'
                       'click button Start\nwait-response\nclick button Revoke\nexpect-text status Current = Denied 2\n'
                       'expect-text status Prior = Pending\nrelease-response\nexpect-text status Prior = Allowed 1\n'
                       'hold-response /read?view=1\nclick button Start\nwait-response\nclick button Cancel\n'
                       'expect-text status Prior = AbortError\nrelease-response\n'
                       'hold-response /read?view=2\nclick button Other\nwait-response\n'
                       'expect-text status Current = Denied 2\nrelease-response\nexpect-text status Current = Other')
            result = browse.run(out, tree, browse.parse(journey))
            self.assertIn('wait-response -> HTTP 200 (held)', result)
            self.assertIn('release-response -> HTTP 200 (finished)', result)
            self.assertIn('ok   expect-text status Prior = Allowed 1', result)
            self.assertIn('release-response -> HTTP 403 (canceled)', result)
            self.assertEqual(result.count('release-response -> HTTP 200 (finished)'), 2)
            self.assertNotIn('FAIL ', result)

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses Chromium')
    def test_real_write_can_finish_before_its_editor_receives_the_response(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            server = self.prepare_server(out)
            server.write_text("""let count = 0;
require('node:http').createServer((req,res) => {
  if (req.url === '/api/health') return res.end('ok');
  if (req.url === '/save' && req.method === 'POST') return res.end('Saved ' + ++count);
  if (req.url === '/count') return res.end(String(count));
  res.setHeader('Content-Type','text/html');
  res.end(`<button onclick="fetch('/save',{method:'POST'}).then(r=>r.text()).then(v=>reply.textContent=v)">Save</button>
    <button onclick="fetch('/count').then(r=>r.text()).then(v=>seen.textContent=v)">Next</button>
    <output id="seen" aria-label="Store"></output><output id="reply" aria-label="Response">Pending</output>`);
}).listen(process.env.PORT, '127.0.0.1', function () {
  console.log('Application listening at http://localhost:' + this.address().port);
});""")
            tree = Tree('R', {'R':Requirement('R', 'Receipts', '', None)})
            journey = ('goto /\nhold-write POST /save\nclick button Save\nwait-write\nclick button Next\n'
                       'expect-text status Store = 1\nexpect-text status Response = Pending\nrelease-write\n'
                       'expect-text status Response = Saved 1\nclick button Next\nexpect-text status Store = 1')
            result = browse.run(out, tree, browse.parse(journey))
            self.assertEqual(result.count('ok   expect-text status Store = 1'), 2, result)
            self.assertIn('wait-write -> HTTP 200 (held)', result)
            self.assertIn('release-write -> HTTP 200 (finished)', result)
            self.assertIn('ok   expect-text status Response = Saved 1', result)

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses Chromium')
    def test_held_reads_forward_or_receive_the_requested_error(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            server = self.prepare_server(out)
            server.write_text("""require('node:http').createServer((req,res) => {
  if (req.url === '/api/health') return res.end('ok');
  if (req.url.startsWith('/api/items?')) return res.end(req.method + ' ' + req.url);
  res.setHeader('Content-Type','text/html');
  res.end(`
    <button onclick="reads.textContent='Pending';
      Promise.all([1,2].map(() => fetch('/api/items?q=1').then(r => r.ok ? r.text() : r.status)))
        .then(values => reads.textContent=values.join(','));
      fetch('/api/items?q=1',{method:'POST'}).then(r=>r.text()).then(v=>written.textContent=v);
      fetch('/api/items?q=2').then(r=>r.text()).then(v=>otherRead.textContent=v)">Refresh items</button>
    <output id="reads" aria-label="Reads"></output><output id="written" aria-label="Write"></output>
    <output id="otherRead" aria-label="Other read"></output>
  `);
}).listen(process.env.PORT, '127.0.0.1', function () {
  console.log('Application listening at http://localhost:' + this.address().port);
});""")
            tree = Tree('R', {'R':Requirement('R', 'Items', '', None)})
            held = browse.run(out, tree, browse.parse('goto /\nhold-get /api/items?q=1\nclick button Refresh items\n'
                'wait-get\nexpect-text status Write = POST /api/items?q=1\nexpect-text status Other read = GET /api/items?q=2\n'
                'expect-text status Reads = Pending\nrelease-get 503\nexpect-text status Reads = 503,503\n'
                'hold-get /api/items?q=1\nclick button Refresh items\nwait-get\nrelease-get\n'
                'expect-text status Reads = GET /api/items?q=1,GET /api/items?q=1'))
            self.assertIn('ok   expect-text status Reads = GET /api/items?q=1,GET /api/items?q=1', held)
            self.assertIn('GET /api/items -> 503', held)
            self.assertIn('simulated GET status at release [503, 503]', held)
            self.assertIn('forwarded GET status at release [200, 200]', held)

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses Chromium')
    def test_mutation_and_persisted_values_in_a_scoped_table(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            server = self.prepare_server(out)
            server.write_text("""const http = require('node:http');
const other = http.createServer((req,res) => {
  require('node:fs').appendFileSync('other-contacted', req.url);
  res.end('Unrelated workspace');
}).listen(0, '127.0.0.1');
http.createServer((req,res) => {
  if (req.url === '/api/health') return res.end('ok');
  if (req.url === '/start' || req.url === '/leave') {
    res.writeHead(302, {Location: req.url === '/start' ? '/' :
      'http://127.0.0.1:' + other.address().port + '/unrelated'});
    return res.end();
  }
  res.setHeader('Content-Type','text/html');
  res.end(`<a href="/leave">Other workspace</a><label>Quantity<input></label><label>Probe<input value="before"></label>
    <section aria-label="Summary"><h2>Stock A+B (v2)</h2>
      <select aria-label="Zone"><option value="17">Upper Bay</option><option value="18">Harbor</option></select>
    </section><h2>Rates A+B (v2)</h2>
    <select aria-label="Zone"><option value="18">Harbor</option></select>
    <label>Manifest<input type="file" onchange="this.files[0].arrayBuffer().then(b => this.nextElementSibling.textContent = this.files[0].name + ' ' + this.files[0].type + ' ' + Array.from(new Uint8Array(b)).join(','))"><output aria-label="Uploaded bytes"></output></label>
    <button onclick="setTimeout(() => { const el=document.querySelectorAll('input')[1]; el.hidden=true; el.value='after'; }, 120)">Dismiss</button>
    <table aria-label="Other"><tr><td role="gridcell" aria-label="On hand">2</td></tr></table><table aria-label="Parcels">
    <tr><td role="gridcell" aria-label="On hand"></td></tr></table>
    <div onkeydown="if(event.key==='Enter'){event.preventDefault();this.lastElementChild.focus()}">
    <button role="option" aria-expanded="true">Pickup</button><input aria-label="Dock"></div>
    <div role="tablist" aria-label="Stages"><button role="tab" aria-selected="true">Prepare</button>
      <button role="tab" aria-selected="false" onclick="this.previousElementSibling.setAttribute('aria-selected','false');this.setAttribute('aria-selected','true')">Review</button>
      <button role="tab">Archive</button></div>
    <div role="tablist" aria-label="History"><button role="tab" aria-selected="false">Review</button></div>
    <section aria-label="Dispatch"><button draggable="true"
      ondblclick="if(event.isTrusted)this.parentElement.querySelector('output').textContent='Opened'"
      oncontextmenu="event.preventDefault();if(event.isTrusted)this.parentElement.querySelector('output').textContent='Actions'"
      ondragstart="event.dataTransfer.setData('text/plain',this.textContent)">Parcel</button>
      <ul aria-label="Outbound" ondragover="event.preventDefault()"
      ondrop="event.preventDefault();this.textContent=event.dataTransfer.getData('text/plain')"></ul>
      <output aria-label="Parcel state">Ready</output></section>
    <section aria-label="Returns"><button>Parcel</button><ul aria-label="Outbound">Unchanged</ul></section>
    <textarea aria-label="Intake" oninput="this.nextElementSibling.textContent=JSON.stringify(this.value).slice(1,-1)"></textarea>
    <pre aria-label="Receipt" role="status"></pre><textarea aria-label="Locked note"
      onpaste="event.preventDefault();this.nextElementSibling.textContent=event.isTrusted?'Paste declined':'Untrusted'">Original</textarea>
    <output></output>
    <style>ul {min-height:30px;min-width:50px}</style>
    <script>const input = document.querySelector('input'), cell = document.querySelector('[aria-label=Parcels] td');
    input.value = cell.textContent = localStorage.quantity || '0';
    input.oninput = () => { localStorage.quantity = cell.textContent = input.value; };
    </script>`);
}).listen(process.env.PORT, function () { console.log('Application listening at http://localhost:' + this.address().port); });""")
            steps = browse.parse('goto /start\nwithin region Summary :: expect-contains heading A+B (v2)\n'
                'fill Quantity = 12\nreload\nexpect-value Quantity = 12\n'
                'within table Parcels :: expect-text gridcell On hand = 12\n'
                'within table Parcels :: expect-text gridcell On hand = 2')
            report = browse.run(out, Tree('R', {'R':Requirement('R', 'Parcels', '', None)}), steps)
            self.assertIn('ok   expect-value Quantity = 12', report)
            self.assertIn('ok   within table Parcels :: expect-text gridcell On hand = 12', report)
            self.assertIn('FAIL within table Parcels :: expect-text gridcell On hand = 2', report)
            self.assertIn('Received: "12"', report)
            hidden = browse.run(out, Tree('R', {'R':Requirement('R', '', '', None)}),
                browse.parse('goto /\nclick button Dismiss\nexpect-value Probe = after'))
            self.assertIn('FAIL expect-value Probe = after', hidden)
            keys = 'goto /\nclick option Pickup\npress Enter\npress Shift+Tab'
            tree = Tree('R', {'R':Requirement('R', 'Pickup', '', None)})
            payload = '青\r\n07'
            tree.nodes['R'].scenarios.append({'id':'delivery','steps':[{'Given':
                'Input file content in JSON string notation is ' + json.dumps(payload)}]})
            uploaded = browse.run(out, tree, browse.parse('goto /\nupload Manifest = '
                '{"scenario":"delivery","name":"box.txt","type":"text/plain"}\n'
                'expect-text status Uploaded bytes = box.txt text/plain ' + ','.join(map(str, payload.encode())) +
                '\nreload\nupload Manifest = {"text":"07","name":"sample.txt","type":"text/plain"}\n'
                'expect-text status Uploaded bytes = sample.txt text/plain 48,55'))
            self.assertIn('ok   expect-text status Uploaded bytes', uploaded)
            self.assertIn('ok   expect-text status Uploaded bytes = sample.txt text/plain 48,55', uploaded)
            select_report = browse.run(out, tree, browse.parse('goto /\n'
                'within region Summary :: expect-selected-label combobox Zone = Upper Bay\n'
                'within region Summary :: expect-value combobox Zone = 17\n'
                'within region Summary :: expect-selected-label combobox Zone = Harbor'))
            self.assertIn('ok   within region Summary :: expect-value combobox Zone = 17', select_report)
            self.assertIn('FAIL within region Summary :: expect-selected-label combobox Zone = Harbor', select_report)
            key_report = browse.run(out, tree, browse.parse(keys + '\nexpect text Ready to collect'))
            self.assertIn('Key at step 3: button[role=option][expanded=true] -> focus input, default action canceled', key_report)
            self.assertIn('Key at step 4: input -> focus button[role=option][expanded=true], default action allowed', key_report)
            self.assertNotIn('Key at step', browse.run(out, tree, browse.parse(keys + '\nexpect option Pickup')))
            move = 'goto /\nwithin region Dispatch :: drag button Parcel to list Outbound'
            moved = browse.run(out, tree, browse.parse(move +
                '\nwithin region Dispatch :: expect-text list Outbound = Parcel' +
                '\nwithin region Returns :: expect-text list Outbound = Unchanged'))
            self.assertIn('ok   within region Returns :: expect-text list Outbound = Unchanged', moved)
            ambiguous = browse.run(out, tree, browse.parse('goto /\ndrag button Parcel to list Outbound'))
            self.assertIn('strict mode violation', ambiguous)
            gestures = browse.run(out, tree, browse.parse('goto /\nwithin region Dispatch :: click button Parcel\n'
                'expect-text status Parcel state = Ready\nwithin region Dispatch :: dblclick button Parcel\n'
                'expect-text status Parcel state = Opened\nwithin region Dispatch :: right-click button Parcel\n'
                'expect-text status Parcel state = Actions\ndblclick button Parcel'))
            self.assertIn('ok   expect-text status Parcel state = Actions', gestures)
            self.assertIn('FAIL dblclick button Parcel', gestures)
            self.assertIn('strict mode violation', gestures)
            selected = browse.run(out, tree, browse.parse('goto /\nwithin tablist Stages :: click tab Review\n'
                'within tablist Stages :: expect-aria-selected tab Review = true\n'
                'within tablist Stages :: expect-aria-selected tab Prepare = false\n'
                'within tablist History :: expect-aria-selected tab Review = false\n'
                'within tablist Stages :: expect-aria-selected tab Archive = false'))
            self.assertIn('ok   within tablist History :: expect-aria-selected tab Review = false', selected)
            self.assertIn('FAIL within tablist Stages :: expect-aria-selected tab Archive = false', selected)
            pasted = browse.run(out, tree, browse.parse(
                'goto /\nclick textbox Intake\npaste "North\\t2\\nWest\\t3"\n'
                'expect-text status Receipt = North\\t2\\nWest\\t3\n'
                'click textbox Locked note\npaste "Replace"\nexpect-value Locked note = Original\nexpect text Paste declined'))
            self.assertIn('ok   expect text Paste declined', pasted)
            boundary = browse.run(out, Tree('R', {'R':Requirement('R', '', '', None)}),
                browse.parse('goto /\nclick link Other workspace\nreload\nexpect text Unrelated workspace'))
            self.assertIn('leaves the generated application', boundary)
            self.assertNotIn('ok   reload', boundary)
            self.assertNotIn('/unrelated', boundary)
            self.assertFalse((out / 'other-contacted').exists())
