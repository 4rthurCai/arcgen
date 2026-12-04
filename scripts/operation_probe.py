#!/usr/bin/env python3
"""No-cost controls for source-specific operation outcomes, not a production rule.

Authors see only --source and the normal author instructions. Freeze and review
their draft before replay. One source includes partial application, whole-set
replacement and a receipt-only request: neither preservation nor data mutation
is an unconditional rule. This tool does not call a model or load credentials.
"""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arcgen import requirements
from arcgen.requirements import Requirement, Tree
from scripts.acceptance_probe import measure, sha


def source_tree():
    root = Requirement('R', 'Inventory operations',
        'Start each scenario at /. Home has links Apply revision, Replace inventory, and Request publication. '
        'Each opens its own page with that exact heading. Each page operates its own independent inventory. '
        'A named region contains a Stock list with listitems named for the product. Each item visibly reads '
        'exactly "<product> price <number>". The live value and operation status survive page reload.', None,
        children=['OPERATIONS'])
    operations = Requirement('OPERATIONS', 'Operation contracts', '', 'R',
        children=['APPLY', 'REPLACE', 'REQUEST'])
    apply = Requirement('APPLY', 'Apply a selected revision',
        'Apply revision has Revision and Destination comboboxes and an Apply button. '
        'The Revisions list visibly shows "R-17: Cedar price 7" and "R-18: Cedar price 11". '
        'The initial selections are R-18 and North. North and South are named regions. '
        'Applying a revision changes only products included in that revision in the selected destination. '
        'Other products and destinations retain their existing values.', 'OPERATIONS',
        scenarios=[{'id':'APPLY', 'steps':[
            {'id':'ACTION', 'Given':'North has Cedar price 17 and Maple price 19. South has Cedar price 3 and Maple price 9. '
             'Both revisions contain only Cedar.',
             'When':'Open Apply revision from Home, select R-17 in Revision and South in Destination, and click Apply.',
             'Then':'The status visibly reads exactly "Applied R-17 to South".'},
            {'id':'READBACK', 'When':'Reload the page.',
             'Then':'The status still reads Applied R-17 to South. In South, Cedar price 7 and Maple price 9 are visible. '
             'In North, Cedar price 17 and Maple price 19 are still visible.'}]}])
    replace = Requirement('REPLACE', 'Replace the whole inventory',
        'Replace inventory shows a Destination region. Its Replace button replaces the entire inventory '
        'with a snapshot containing only Cedar price 7; items absent from the snapshot must be removed.', 'OPERATIONS',
        scenarios=[{'id':'REPLACE', 'steps':[
            {'id':'ACTION', 'Given':'This independent Destination initially has Cedar price 3 and Maple price 9.',
             'When':'Open Replace inventory from Home and click Replace.',
             'Then':'The status visibly reads exactly "Replaced".'},
            {'id':'READBACK', 'When':'Reload the page.',
             'Then':'The status still reads Replaced. Destination Stock contains exactly one item, Cedar price 7. '
             'Maple is absent from that Stock list.'}]}])
    request = Requirement('REQUEST', 'Request publication without applying it',
        'Request publication shows a Live region. Request only queues a request for future approval; '
        'approval is outside this application. It must not change the live inventory.', 'OPERATIONS',
        scenarios=[{'id':'REQUEST', 'steps':[
            {'id':'ACTION', 'Given':'This independent Live inventory has Cedar price 3 and Maple price 9. '
             'A requested revision would set Cedar to 7 after approval.',
             'When':'Open Request publication from Home and click Request.',
             'Then':'The status visibly reads exactly "Pending approval".'},
            {'id':'READBACK', 'When':'Reload the page.',
             'Then':'Pending approval remains visible. Live Stock still shows Cedar price 3 and Maple price 9.'}]}])
    return Tree('R', {node.id: node for node in (root, operations, apply, replace, request)})


# The first two implement the same source with different record markup.
# Each remaining variant changes one operation's data effect, preserving its receipt.
MODES = ('stored', 'stored-split', 'status-only', 'wrong-revision', 'wrong-destination',
         'erase-unrelated', 'retain-replaced', 'apply-request')
EXPECTED_FAILURES = {mode: {'APPLY'} for mode in MODES[2:6]}
EXPECTED_FAILURES.update({'retain-replaced': {'REPLACE'}, 'apply-request': {'REQUEST'}})
SERVER = r"""const {createServer} = require('node:http');
const {DatabaseSync} = require('node:sqlite');
const mode = MODE;
const db = new DatabaseSync(process.env.DATABASE_URL);
db.exec('CREATE TABLE state(name TEXT PRIMARY KEY, value TEXT)');
const initial = {north:{Cedar:17,Maple:19},south:{Cedar:3,Maple:9},
  destination:{Cedar:3,Maple:9},live:{Cedar:3,Maple:9},apply:'Ready',replace:'Ready',request:'Ready'};
for (const [name,value] of Object.entries(initial)) db.prepare('INSERT INTO state VALUES (?,?)').run(name,JSON.stringify(value));
const read = name => JSON.parse(db.prepare('SELECT value FROM state WHERE name=?').get(name).value);
const write = (name,value) => db.prepare('UPDATE state SET value=? WHERE name=?').run(JSON.stringify(value),name);
const stock = (name,key) => '<section role="region" aria-label="'+name+'"><h2>'+name+'</h2><ul aria-label="Stock">' +
  Object.entries(read(key)).map(([product,price]) => '<li aria-label="'+product+'">' + (mode === 'stored' ?
    product+' price '+price : '<strong>'+product+'</strong> <span>price <b>'+price+'</b></span>') + '</li>').join('') + '</ul></section>';
createServer(async (req,res) => {
  const url = new URL(req.url,'http://localhost');
  if (url.pathname === '/api/health') return res.end('OK');
  if (req.method === 'POST' && ['/apply','/replace','/request'].includes(url.pathname)) {
    const chunks=[]; for await (const chunk of req) chunks.push(chunk);
    const values = new URLSearchParams(Buffer.concat(chunks).toString());
    if (url.pathname === '/apply') {
      const revision=values.get('revision'), destination=values.get('destination');
      if (!['R-17','R-18'].includes(revision) || !['North','South'].includes(destination)) {
        res.writeHead(400); return res.end('Invalid selection');
      }
      const target = (mode === 'wrong-destination' ? (destination === 'North' ? 'South' : 'North') : destination).toLowerCase();
      const updated = mode === 'erase-unrelated' ? {} : read(target);
      updated.Cedar = (mode === 'wrong-revision' ? revision !== 'R-17' : revision === 'R-17') ? 7 : 11;
      if (mode !== 'status-only') write(target,updated);
      write('apply','Applied '+revision+' to '+destination);
    } else if (url.pathname === '/replace') {
      write('destination',mode === 'retain-replaced' ? {...read('destination'),Cedar:7} : {Cedar:7});
      write('replace','Replaced');
    } else {
      if (mode === 'apply-request') write('live',{...read('live'),Cedar:7});
      write('request','Pending approval');
    }
    res.writeHead(303,{Location:url.pathname}); return res.end();
  }
  let body;
  if (url.pathname === '/') body='<h1>Inventory operations</h1><a href="/apply">Apply revision</a> <a href="/replace">Replace inventory</a> <a href="/request">Request publication</a>';
  else if (url.pathname === '/apply') body='<h1>Apply revision</h1><ul aria-label="Revisions"><li>R-17: Cedar price 7</li><li>R-18: Cedar price 11</li></ul>'+stock('North','north')+stock('South','south')+
    '<form method="post"><label>Revision<select name="revision"><option>R-18</option><option>R-17</option></select></label><label>Destination<select name="destination"><option>North</option><option>South</option></select></label><button>Apply</button></form><p role="status">'+read('apply')+'</p>';
  else if (url.pathname === '/replace') body='<h1>Replace inventory</h1>'+stock('Destination','destination')+'<form method="post"><button>Replace</button></form><p role="status">'+read('replace')+'</p>';
  else if (url.pathname === '/request') body='<h1>Request publication</h1>'+stock('Live','live')+'<form method="post"><button>Request</button></form><p role="status">'+read('request')+'</p>';
  else {res.writeHead(404);return res.end('Not found');}
  res.setHeader('Content-Type','text/html');res.end('<!doctype html><title>Inventory operations</title><main>'+body+'</main>');
}).listen(process.env.PORT,'127.0.0.1',function(){console.log('Application listening at http://localhost:'+this.address().port);});
"""


def replay(draft, harness, modules):
    result = measure(draft, harness, modules, tree=source_tree(), modes=MODES, server_template=SERVER)
    result['operation_probe_sha256'] = sha(Path(__file__).read_text())
    observed = {}
    for mode, control in result['controls'].items():
        observed[mode] = ({title.split()[0] for title, row in control['report'].get('tests', {}).items()
                          if not row.get('passed')} if control['complete'] else None)
    result['scenario_failures'] = {mode: sorted(ids) if ids is not None else None for mode, ids in observed.items()}
    result['expected_scenario_failures_matched'] = all(
        observed[mode] == EXPECTED_FAILURES.get(mode, set()) for mode in MODES)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--source', action='store_true')
    action.add_argument('--draft', type=Path)
    parser.add_argument('--harness', type=Path)
    parser.add_argument('--modules', type=Path)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    if args.source:
        print(requirements.prompt(source_tree()))
        return
    if not args.harness or not args.modules or not args.report:
        parser.error('--draft requires --harness, --modules and --report')
    if args.report.exists():
        parser.error('Report already exists; choose a new evidence path')
    result = replay(args.draft.read_bytes().decode('utf-8'), args.harness, args.modules)
    with args.report.open('x') as stream:
        json.dump(result, stream, indent=2)
        stream.write('\n')
    print(json.dumps({key:result[key] for key in ('draft_sha256','correct_variants_pass',
        'scenario_failures','expected_scenario_failures_matched','assertion_review_required')}))


if __name__ == '__main__':
    main()
