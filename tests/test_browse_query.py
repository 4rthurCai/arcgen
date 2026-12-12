"""A route can keep a search term but switch collections. Test the rendered result separately."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arcgen import acceptance, browse
from arcgen.requirements import Requirement, Tree


SERVER = """require('node:http').createServer((req,res) => {
  const url = new URL(req.url,'http://localhost');
  if (url.pathname === '/api/health') return res.end('ok');
  if (url.pathname === '/records') {
    const code = url.searchParams.get('room') === 'east' ? 'E-1' : 'W-2';
    return res.end(JSON.stringify(url.searchParams.get('term') === 'Atlas' ? [code] : []));
  }
  res.setHeader('content-type','text/html');
  res.end(`
    <a id="view">Results</a><a href="/catalog">Clear</a>
    <button onclick="load('Maps')">Search maps</button><button onclick="load('Atlas')">Search atlas</button>
    <main></main><output aria-label="Read"></output>
    <script>
      const args = new URLSearchParams(location.search), room = args.get('room') || 'west';
      const output = document.querySelector('output'), list = document.querySelector('main');
      document.getElementById('view').href = '/catalog?term=Atlas' + (BROKEN ? '' : '&room=' + room);
      async function load(term) {
        if (!BROKEN) list.replaceChildren();
        output.textContent = 'Pending';
        const r = await fetch('/records?term=' + term + '&room=' + room);
        if (!r.ok && !BROKEN) { output.textContent = 'Unavailable'; return; }
        const rows = r.ok ? await r.json() : [];
        list.replaceChildren();
        if (rows.length) {
          const a = document.createElement('a');
          a.href = '/books/' + rows[0]; a.textContent = rows[0]; list.append(a);
        }
        output.textContent = rows.length ? 'Found' : 'Empty';
      }
      load(args.get('term'));
    </script>`);
}).listen(process.env.PORT, function () {
  console.log('Application listening at http://localhost:' + this.address().port);
});"""


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1' and os.getenv('ARC_TEST_HARNESS'), 'uses cached Chromium')
class QueryJourneyTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.harness = self.out / '.arcgen/harness'
        acceptance.setup(self.out)
        for name in ('node_modules', 'browsers'):
            (self.harness / name).symlink_to(Path(os.environ['ARC_TEST_HARNESS']).resolve() / name)
        (self.out / 'package.json').write_text('{"scripts":{"build":"node --version"}}')
        self.server = self.out / 'backend/dist/server.js'
        self.server.parent.mkdir(parents=True)
        self.tree = Tree('R', {'R': Requirement('R', 'Catalog', 'Results stay in the selected room.', None)})

    def journey(self, text):
        report = browse.run(self.out, self.tree, browse.parse(text))
        self.assertNotIn('FAIL', report)
        data = json.loads((self.harness / 'browse-result.json').read_text())
        self.assertTrue(all(step['ok'] for step in data['results']), report)
        return report, data

    def test_choose_same_titled_link_by_visible_item_identity_and_verify_arrival(self):
        self.server.write_text("""require('node:http').createServer((req,res) => {
          if (req.url === '/api/health') return res.end('ok');
          res.setHeader('content-type','text/html');
          if (req.url === '/west') return res.end('<h1>Western collection</h1>');
          res.end('<ul><li><span>East</span><span hidden>West</span><a href="/east">Map</a></li>' +
            '<li><span>We<span hidden>st</span></span><a href="/hidden">Map</a></li>' +
            '<li><span>Other</span><a href="/wrong">Log</a><ul><li><span>Shelf</span></li></ul></li>' +
            '<li><span>West end</span><a href="/end">Map</a></li>' +
            '<li><span>West</span><a href="/west">Map</a><a href="/extra">Key</a></li></ul>' +
            '<button id="load">Load</button><script>' +
            'document.getElementById("load").onclick = () => setTimeout(() => {' +
            'document.querySelector("ul").insertAdjacentHTML("beforeend", ' +
            '"<li><span>West</span><a href=/wrong>Only here</a></li>");}, 500);</script>');
        }).listen(process.env.PORT, function () {
          console.log('Application listening at http://localhost:' + this.address().port);
        });""")
        west = 'within-item listitem "West" :: '
        report, data = self.journey('goto /\nwithin-item listitem "East" :: observe link Key\n'
                                    + west + 'expect link Key\n' + west + 'observe-href link Map = /west\n'
                                    + west + 'click link Map\nexpect heading Western collection')
        self.assertIn('href matches', report)
        self.assertNotIn('visibilityChanges', data)
        for selector, reason in [('click link Map', 'strict mode violation'),
                                 ('within-item listitem "Map" :: click link Key', 'Ambiguous item'),
                                 ('within-item listitem "Shelf" :: click link Log', 'Ambiguous item')]:
            error = browse.run(self.out, self.tree, browse.parse('goto /\n' + selector))
            self.assertIn(reason, error)
        # Only the later sibling has the desired action. Auto-waiting for
        # it must not silently switch to that record when the row key repeats.
        error = browse.run(self.out, self.tree, browse.parse('goto /\nclick button Load\n'
                           + west + 'click link Only here'))
        self.assertIn('FAIL ' + west, error)
        self.assertIn('Only here', json.loads((self.harness / 'browse-result.json').read_text())['snapshot'])

    def test_completed_click_is_separate_from_a_later_failed_check(self):
        self.server.write_text("""require('node:http').createServer((req,res) => {
          if (req.url === '/api/health') return res.end('ok');
          res.setHeader('content-type','text/html');
          res.end('<a href="/room">Enter</a><a href="/other" onclick="return false">Stay</a>' +
            '<button>Next</button><h2>Copy</h2><h2>Copy</h2>');
        }).listen(process.env.PORT, function () {
          console.log('Application listening at http://localhost:' + this.address().port);
        });""")

        def failed(actions):
            report = browse.run(self.out, self.tree, browse.parse('goto /\n' + actions + 'expect heading Copy'))
            self.assertIn('FAIL expect heading Copy', report)
            data = json.loads((self.harness / 'browse-result.json').read_text())
            return report, data.get('failedArrival')

        report, sample = failed('click link Enter\nobserve link Stay\n')
        self.assertEqual(sample, dict(click=2, check=4, changedAtClick=True, changedAtFailure=True))
        self.assertIn('different after the click and different at failed check 4', report)
        report, sample = failed('click link Stay\n')
        self.assertEqual(sample, dict(click=2, check=3, changedAtClick=False, changedAtFailure=False))
        self.assertIn('the same after the click', report)
        self.assertIsNone(failed('click link Enter\nclick button Next\n')[1])
        _, data = self.journey('goto /\nclick link Enter\nexpect link Stay')
        self.assertNotIn('failedArrival', data)

    def test_equal_titles_in_different_scopes_and_guest_transition(self):
        self.server.write_text("""require('node:http').createServer((req,res) => {
          if (req.url === '/viewer' || req.url === '/updates') return res.end('ok');
          res.setHeader('content-type','text/html');
          res.end(`
            <button id="refresh">Read updates</button><button id="leave">Leave</button>
            <a id="own" href="/personal">My page</a><output></output>
            <ul><li><a href="/map/a">Map</a></li><li><a href="/map/a">Map</a></li></ul>
            <ul><li><a href="/map/b">Map</a></li></ul>
            <ul><li><a href="/one">One</a></li><li hidden><a href="/two">One</a></li></ul>
            <ul><li><a href="/list/private-a">Draft</a><span> #3</span></li>
              <li><a href="/list/private-b">Draft</a><span> #3</span></li></ul>
            <script>
              const broken = location.pathname === '/broken';
              const rows = document.querySelectorAll('ul:last-of-type li');
              if (!broken) {
                rows[0].append(' North');
                rows[1].append(' South');
              }
              document.getElementById('refresh').onclick = () => fetch('/updates');
              document.getElementById('leave').onclick = async () => {
                const clear = () => {
                  document.getElementById('own')?.remove();
                  rows.forEach(r => r.remove());
                };
                if (!broken) clear();
                const r = await fetch('/viewer');
                if (!r.ok) clear();
                document.querySelector('output').textContent = r.ok ? 'Ready' : 'Denied';
              };
            </script>`);
        }).listen(process.env.PORT,function(){console.log('Application listening at http://localhost:'+this.address().port)});""")
        journey = ('\nhold-get /updates\nclick button Read updates\nwait-get\nexpect link My page\nrelease-get'
                   '\nhold-get /viewer\nclick button Leave\nwait-get\nobserve link My page\nrelease-get 403'
                   '\nexpect text Denied\nexpect-hidden link My page')
        for broken in (True, False):
            report, data = self.journey(('goto /broken' if broken else 'goto /fixed') + journey)
            self.assertEqual(data['results'][9]['visible'], broken)
            self.assertNotIn('private-a', report)
            self.assertNotIn('private-b', json.dumps(data))
            if broken:
                self.assertEqual(data['rowObservation'], {'beforeStep':3, 'anchors':[7, 8]})
                self.assertIn('matching row and link text', report)
            else:
                self.assertNotIn('rowObservation', data)

    def test_direct_only_record_is_not_a_missing_home_link(self):
        self.tree.nodes['R'].text = ('Existing map pages can be opened directly. '
                                     'The unlisted field map is available at /map. Omit it from the catalog.')
        self.server.write_text("""require('node:http').createServer((req,res) => {
          res.setHeader('content-type','text/html');
          res.end(req.url === '/map' ? '<h1>Field map</h1>' : '<h1>Catalog</h1>');
        }).listen(process.env.PORT,function(){console.log('Application listening at http://localhost:'+this.address().port)});""")
        _, data = self.journey('goto /\nexpect heading Catalog\nexpect-hidden link Field map\n'
                               'goto /map\nexpect heading Field map\nreload\nexpect heading Field map')
        self.assertNotIn('rowObservation', data)
        self.assertEqual(data['shared'], [])

    def test_bounded_samples_allow_resets_and_do_not_export_intermediate_urls(self):
        self.server.write_text("""require('node:http').createServer((req,res) => {
          res.setHeader('content-type','text/html');
          res.end(`<a href="/s?term=ice+blue">Reset page</a>
            <a href="/s">Clear</a><a href="/s?term=amber">Change</a>
            <a href="/s?term=ice+blue&term=ice+blue">Repeated</a>
            <a href="/t?term=ice+blue">Other</a><a href="/s?term=ice+blue#section">Fragment</a>
            <a href="/s?term=ice+blue" onclick="event.preventDefault()">Stay</a>
            <a href="/s?term=ice+blue" onclick="event.preventDefault();history.pushState({},'',this.href)">Open</a>
            <a href="/s?term=ice+blue&room=east&page=3" id="begin">Start</a>
            <script>if (location.search || location.pathname === '/') begin.href += '&detail=intermediate-only'</script>`);
        }).listen(process.env.PORT,function(){console.log('Application listening at http://localhost:'+this.address().port)});""")
        path = 'goto /s?room=east&term=ice%20blue\n'
        _, control = self.journey(''.join(path + f'click link {name}\n'
            for name in ['Clear', 'Change', 'Repeated', 'Other', 'Fragment', 'Stay']) +
            'goto /s?a=1&a=2&term=ice+blue\nclick link Open\n'
            'goto /s?a=&term=ice+blue\nclick link Open')
        self.assertNotIn('queryObservations', control)

        report, observed = self.journey('goto /\nclick link Start\nclick link Reset page\n'
            'click link Start\nclick link Open\n' + path + 'click link Open\nclick link Clear')
        self.assertEqual(observed['queryObservations'], [
            {'step':3, 'kept':1, 'omitted':3}, {'step':7, 'kept':1, 'omitted':1}])
        self.assertNotIn('intermediate-only', report)
        self.assertIn('another action may have changed', report)

    def test_same_term_different_room_then_pending_empty_and_denied_reads(self):
        start = 'goto /catalog?term=Atlas&room=east\nexpect link E-1\n'
        for broken in (True, False):
            with self.subTest(broken=broken):
                self.server.write_text(SERVER.replace('BROKEN', json.dumps(broken)))
                target = 'W-2' if broken else 'E-1'
                message = 'Empty' if broken else 'Unavailable'
                report, data = self.journey(start + f'click link Results\nexpect link {target}\n' + start +
                    'hold-get /records?term=Maps&room=east\nclick button Search maps\nwait-get\n'
                    'observe-href link E-1 = /books/E-1\nrelease-get\nexpect-text status Read = Empty\n'
                    'click button Search atlas\nexpect link E-1\n'
                    'hold-get /records?term=Maps&room=east\nclick button Search maps\nwait-get\n'
                    f'release-get 503\nexpect-text status Read = {message}\nexpect-hidden link E-1')
                observation, = [r['href'] for r in data['results'] if 'href' in r]
                self.assertEqual(observation, 'href matches' if broken else 'hidden or absent')
                self.assertIn('forwarded GET status at release [200]', report)
                self.assertIn('simulated GET status at release [503]', report)
                if broken:
                    self.assertEqual(data['queryObservations'], [{'step':3, 'kept':1, 'omitted':1}])
                    self.assertIn('A reset can be intentional', report)
                else:
                    self.assertNotIn('queryObservations', data)
