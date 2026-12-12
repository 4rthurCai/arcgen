"""Entry observations use existing actions. They never establish authorization or a passing check."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import acceptance, agent, browse, entry, entry_paths, scaffold
from arcgen.requirements import Requirement, Tree


def catalog(*keys):
    scenarios = [{'id': k, 'steps': [
        {'Given':'The visitor starts at the application home page. The West shelf contains an older active map.',
         'references':['catalog']},
        {'When':'The visitor opens the visible "Almanac" map entry.',
         'Then':'The detail displays the exact "Almanac" heading and the shelf name.'}]}
        for k in keys]
    return Tree('R', {'R': Requirement('R', 'Library', '', None, scenarios=scenarios)})


class Sources(unittest.TestCase):
    def test_bounded_pairing_does_not_define_a_home_contract(self):
        tree = catalog(*[f'book{i}' for i in range(15)])
        self.assertEqual(entry_paths.arrival_titles(tree), {f'book{i}':'Almanac' for i in range(12)})
        self.assertEqual(entry.actions(tree), [])
        tree = catalog('Open')
        _, action = tree.nodes['R'].scenarios[0]['steps']
        action.update(When='The reader opens "East or West".', Then='The heading is exactly "East or West".')
        self.assertEqual(entry_paths.arrival_titles(tree), {'Open':'East or West'})
        with patch.dict(action, When='Open "West, Vol. 1".', Then='The heading is "West, Vol. 1".'):
            self.assertEqual(entry_paths.arrival_titles(tree), {'Open':'West, Vol. 1'})
        with patch.dict(action, Then='The heading is "East or West", and a map or list is visible.'):
            self.assertEqual(entry_paths.arrival_titles(tree), {'Open':'East or West'})
        for change in [{'When':'Search and open "East or West".'}, {'When':'Open "Other".'},
                       {'Then':'The heading is not "East or West".'}, {'Then':'The "East or West" heading is missing.'},
                       {'Then':'The heading is exactly "East or West" if the user has access.'},
                       {'Then':'Read the heading. The heading is "East or West".'},
                       {'Then':'Is the heading "East or West"?'},
                       {'Then':'The heading is "East or West", unless denied.'},
                       {'Then':'The heading is "East or West" or "Outside".'},
                       {'When':'The reader opens "East or West" unless redirected.'},
                       {'references': 'bad'}, {'references': [None]},
                       {'when':'conflicting step'}, {'extra':True}]:
            with self.subTest(change=change), patch.dict(action, change):
                self.assertEqual(entry_paths.arrival_titles(tree), {})

    def test_optional_observation_is_not_a_reason_to_repair(self):
        data = dict(first='search', startRoot=True, clickRoot=False, priorLinks=2, hints=0, search=True)
        note = entry_paths.arrival_note(data)
        self.assertIn('cannot prove absence', note)
        for key, val in [('priorLinks', True), ('startRoot', 1), ('first','unknown'), ('search',0)]:
            self.assertFalse(entry_paths.arrival_note({**data, key:val}))
        result = dict(exit=0, passed=1, total=1, tests={'A opens':{'passed':True, 'path_notes':[note]}})
        with TemporaryDirectory() as folder, patch.object(agent, '_agent_choice') as choose:
            report = agent.run(Path(folder), scaffold.EMPTY_SPEC, catalog('A'), result, {}, lambda: 10000)
            choose.assert_not_called()
            self.assertEqual(report['reason'], 'passed')
            self.assertEqual(report['after'], 1)


SERVER = """require('node:http').createServer((req,res)=>{
  res.setHeader('Content-Type','text/html');
  const map = '<a href="/west">Almanac</a>';
  if(req.url==='/west')return res.end('<h1>Almanac</h1><p>West edition</p>');
  if(req.url==='/east')return res.end('<h1>Almanac</h1><p>East edition</p>');
  if(req.url==='/direct')return res.end('<h1>Unlisted edition</h1>');
  if(req.url==='/restricted'){res.statusCode=403;return res.end('Not available');}
  const recent = [4,3,2,1].map(i=>'<li><a href="/recent/'+i+'">Newer '+i+'</a></li>').join('');
  if(req.url==='/shelves')return res.end('<ul><li><span>East</span><a href="/east">Almanac</a></li>'+recent+'<li><span>West</span>'+map+'</li></ul>');
  if(req.url==='/member')return res.end(map);
  if(req.url==='/visitor')return res.end('Public catalog');
  if(req.url.startsWith('/switch'))return res.end(`
    <div id="records">${map}</div>
    <button onclick="load('member')">Reload</button><button onclick="load('visitor')">Switch</button>
    <script>
    let current='member';
    async function load(viewer) {
      if (current!==viewer) records.replaceChildren();
      current=viewer;
      const html=await (await fetch('/'+viewer)).text();
      if (viewer===current || location.search==='?stale') records.innerHTML=html;
      if (viewer==='member') document.body.append('Earlier request settled');
    }
    </script>`);
  res.end('<input type="search" aria-label="Find"><a href="/shelves">Shelves</a>' +
    '<div id="list">'+ (process.env.CATALOG_MODE==='short' ? map : '')+'</div>');
}).listen(process.env.PORT,function(){console.log('Application listening at http://localhost:'+this.address().port)})"""


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1' and os.getenv('ARC_TEST_HARNESS'), 'requires local Chromium')
class Paths(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        acceptance.setup(self.out)
        for name in ('node_modules','browsers'):
            (self.out/'.arcgen/harness'/name).symlink_to(Path(os.environ['ARC_TEST_HARNESS'])/name)
        (self.out/'package.json').write_text('{"scripts":{"build":"node --version"}}')
        self.server = self.out/'backend/dist/server.js'
        self.server.parent.mkdir(parents=True)
        self.server.write_text(SERVER)

    def test_browse_keeps_sample_and_never_bypasses_search(self):
        tree = catalog('Opened', 'Collection')
        tree.nodes['R'].scenarios[1]['steps'][1].update(When='Open "Shelves".', Then='The heading is "Shelves".')
        def run(steps):
            text = browse.run(self.out, tree, browse.parse(steps))
            result = json.loads((self.out/'.arcgen/harness/browse-result.json').read_text())
            self.assertTrue(all(s['ok'] for s in result['results']), text)
            return text, result.get('arrival')
        msg, sample = run('goto /\nfill searchbox Find = old\npress Enter\nclick link Shelves\n'
                          'within-item listitem "West" :: click link Almanac\nexpect heading Almanac\n'
                          'expect text "West edition"')
        self.assertEqual(sample, dict(first='search',startRoot=True,clickRoot=False,priorLinks=1,search=True,hints=0),msg)
        self.assertIn('Check owner separately', msg)
        _, sample = run('goto /\nclick link Shelves\nwithin-item listitem "West" :: click link Almanac\n'
                        'expect heading Almanac')
        self.assertEqual(sample, dict(first='link',startRoot=True,clickRoot=False,priorLinks=1,search=False,hints=0))
        _, sample = run('goto /\nfill searchbox Find = old\ngoto /shelves\n'
                        'within-item listitem "West" :: click link Almanac\nexpect heading Almanac')
        self.assertEqual(sample, dict(first='target',startRoot=False,clickRoot=False,priorLinks=0,search=False))
        self.server.write_text(SERVER.replace("process.env.CATALOG_MODE==='short'", "true"))
        _, sample = run('goto /\nclick link Almanac\nexpect heading Almanac')
        self.assertEqual(sample, dict(first='target',startRoot=True,clickRoot=True,priorLinks=0,search=False,hints=1))
        _, sample = run('goto /\nclick link Almanac\ngoto /east\nexpect heading Almanac')
        self.assertIsNone(sample)

    def test_self_tests_keep_successful_primary_arrivals_separate(self):
        spec = """import {test, expect, withFreshSession} from '../harness/acceptance_fixture.cjs';
const title = p=>p.getByRole('heading',{name:'Almanac', exact:true});
const book = p=>p.getByRole('link',{name:'Almanac', exact:true});
test('Search scoped', async ({page})=>{
 await page.goto('/');
 await page.getByRole('searchbox').fill('sensitive-query');
 await page.getByRole('link',{name:'Shelves', exact:true}).click();
 await book(page.getByRole('listitem').filter({hasText:'West'})).click();
 await expect(title(page)).toBeVisible();
 await expect(page.getByText('West edition')).toBeVisible();
});
test('Direct separate',async ({page})=>{
 await page.goto('/west'); await expect(title(page)).toBeVisible();
});
test('Reset scoped',async ({page})=>{
 await page.goto('/'); await page.getByRole('searchbox').fill('other');
 await page.goto('/shelves'); await book(page.getByRole('listitem').filter({hasText:'West'})).click();
 await expect(title(page)).toBeVisible();
});
test('Parent link',async ({page})=>{
 await page.goto('/'); await page.getByRole('link',{name:'Shelves',exact:true}).click();
 await book(page.getByRole('listitem').filter({hasText:'West'})).click();
 await expect(title(page)).toBeVisible();
});
test('Replaced explicit',async ({page})=>{
 await page.goto('/'); await book(page).click(); await page.goto('/east'); await expect(title(page)).toBeVisible();
});
test('Trial check',async ({page})=>{
 await page.goto('/'); await book(page).click({trial:true}); await page.goto('/east'); await expect(title(page)).toBeVisible();
});
test('Fresh extra',async ({page})=>{
 await page.goto('/'); await book(page).click();
 await withFreshSession(page, async p=>{await p.goto('/west'); await expect(title(p)).toBeVisible();});
});
test('Wrong owner',async ({page})=>{
 await page.goto('/shelves'); await book(page.getByRole('listitem').filter({hasText:'East'})).click();
 await expect(title(page)).toBeVisible();
 await expect(page.getByText('West edition')).toBeVisible({timeout:150});
});
test('Missing source',async ({page})=>{
 await page.goto('/'); await book(page).click(); await expect(title(page)).toBeVisible();
 test.info().annotations.push({type:'entry-observation',description:JSON.stringify({
    first:'target',startRoot:true,clickRoot:true,priorLinks:0,search:false})});
});
test('Hidden and unlisted',async ({page})=>{
 await page.goto('/');
 await expect(page.getByText('Unlisted edition')).toHaveCount(0);
 await page.goto('/direct');
 await expect(page.getByRole('heading',{name:'Unlisted edition'})).toBeVisible();
 const refused = await page.goto('/restricted'); expect(refused.status()).toBe(403);
});
for (const stale of [false,true]) test(stale?'Stale response':'Switch delayed',async ({page})=>{
 await page.goto('/switch'+(stale?'?stale':''));
 await expect(book(page)).toBeVisible();
 let release;
 const gate=new Promise(resolve=>release=resolve);
 await page.route('**/member', async route=>{const old=await route.fetch();await gate;await route.fulfill({response:old});});
 const waiting=page.waitForRequest('**/member');
 await page.getByRole('button',{name:'Reload'}).click(); await waiting;
 try {
   await page.getByRole('button',{name:'Switch'}).click();
   await expect(page.getByText('Public catalog')).toBeVisible();
   await expect(book(page)).toHaveCount(0);
 } finally {release();}
 await expect(page.getByText('Earlier request settled')).toBeVisible();
 await expect(book(page)).toHaveCount(0,{timeout:150});
});
"""
        self.server.write_text(SERVER.replace("process.env.CATALOG_MODE==='short'", "true"))
        tree = catalog('Search','Direct','Replaced','Trial','Fresh','Wrong','Switch','Hidden','Stale','Reset','Parent')
        with acceptance.on_disk(self.out, {'paths.spec.ts': spec}):
            report = acceptance._run(self.out, tree, 'paths', None, False, 65)
        self.assertEqual((report.get('passed'),report.get('total')), (10,12), str(report)[:1600])
        notes = {title: t['path_notes'] for title,t in report['tests'].items() if t.get('path_notes')}
        self.assertEqual(set(notes), {'Search scoped','Wrong owner','Reset scoped','Parent link'}, notes)
        self.assertIn('another link', notes['Parent link'][0])
        self.assertIn('1 earlier link', notes['Parent link'][0])
        self.assertNotIn('searchbox', notes['Reset scoped'][0])
        self.assertNotIn('sensitive-query', str(notes))
        self.assertIn('searchbox', notes['Search scoped'][0])
        self.assertIn('Check owner separately', notes['Wrong owner'][0])
        self.assertFalse(report['tests']['Wrong owner']['passed'])
        self.assertFalse(report['tests']['Stale response']['passed'])
        self.assertTrue(report['tests']['Switch delayed']['passed'])
        self.assertNotIn('verified_source', report['tests']['Search scoped'])
