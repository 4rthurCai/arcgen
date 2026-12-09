#!/usr/bin/env python3
"""Offline controls for description rules spanning multiple record types.

Only --source is an author input. Freeze its manifest/draft before replay. These
neutral apps and faults are never generation inputs or templates. No credentials,
model requests, production prompt changes or changes to scenario scores.
"""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arcgen import requirements
from arcgen.requirements import Requirement, Tree
from scripts import source_rule_probe as rules
from scripts.acceptance_probe import sha


VARIANTS = ('normative', 'second-read-only', 'either-page')
POLICIES = {
    'normative': 'The scheduler can assign an existing time window separately on both calibration-record '
        'and maintenance-work-order detail pages. Each of those detail pages exposes the scheduling editor.',
    'second-read-only': 'Only calibration-record details allow assigning a time window. Maintenance-work-order '
        'details display their saved window but are read-only and do not expose a scheduling editor.',
    'either-page': 'An installation exposes the scheduling editor on exactly one of the two detail page types; '
        'either calibration records or maintenance work orders is permitted. The editor changes its own '
        'record type only. The other type displays its saved window but needs no editor. No fixed placement '
        'is required.',
}


def source_tree(variant='normative'):
    if variant not in VARIANTS:
        raise ValueError('Unknown record-scope source variant')
    root = Requirement('R', 'Laboratory schedules',
        'The visitor is already an authorized scheduler. Home at / has links Calibration records and '
        'Maintenance work orders. Each link opens a collection with that exact heading and a Gauge A '
        'record link. The two collections have different records that share that display name. The '
        'calibration detail heading is Calibration record - Gauge A; the maintenance detail heading is '
        'Maintenance work order - Gauge A. Every collection and detail page has a Home link. Each '
        'detail has a Scheduled window region containing only its current saved window name. Both '
        'records initially have Unassigned as their window. Existing window options are Morning and '
        'Evening. Where the scheduling editor is allowed, it has a choice field labeled Choose window. '
        'Selecting an option immediately saves it without a separate confirmation and shows Scheduled '
        'in a status. The field reflects the chosen window. Saved windows survive navigation and browser '
        'reload. The two records are independent: changing either one never changes the other, even '
        'though their display names match.', None, children=['SCHEDULE'])
    step = {'id': 'ASSIGN', 'Given': 'The two records have their initial Unassigned windows.',
        'When': 'From Home open Calibration records, open Gauge A, and choose Morning in Choose window.',
        'Then': 'Scheduled is shown in a status. Scheduled window shows only Morning and still does so after reload.'}
    if variant == 'either-page':
        # Do not retain a scenario that would contradict the permitted other placement.
        step = {'id': 'VIEW', 'Given': 'The two records have their initial Unassigned windows.',
            'When': 'From Home open Calibration records and open Gauge A.',
            'Then': 'The heading is Calibration record - Gauge A and Scheduled window shows only Unassigned.'}
    child = Requirement('SCHEDULE', 'Scheduling applicability', POLICIES[variant], 'R',
        scenarios=[{'id': 'SCHEDULE-EXAMPLE', 'steps': [step]}])
    return Tree('R', {'R': root, 'SCHEDULE': child})


def source_input(variant='normative'):
    source = requirements.prompt(source_tree(variant))
    return {'instructions': rules.INSTRUCTIONS, 'source_sha256': sha(source), 'source': source}


MODES = ('shared-table', 'separate-tables', 'missing-maintenance', 'transient-maintenance', 'cross-type-write')
SERVER = r"""const {createServer}=require('node:http'),{DatabaseSync}=require('node:sqlite');
const mode=MODE,db=new DatabaseSync(process.env.DATABASE_URL);
const kinds=['calibration','maintenance'];
const heading={calibration:'Calibration record - Gauge A',maintenance:'Maintenance work order - Gauge A'};
const collection={calibration:'Calibration records',maintenance:'Maintenance work orders'};
const windows={first:'Morning',second:'Evening'};
const slots=mode==='separate-tables'?{'slot-one':'Morning','slot-two':'Evening'}:windows;
if(mode==='separate-tables'){
 for(const type of kinds){db.exec('CREATE TABLE '+type+'(name TEXT PRIMARY KEY,window TEXT)');
  db.prepare('INSERT INTO '+type+' VALUES (?,?)').run('Gauge A','Unassigned');}
}else{
 db.exec('CREATE TABLE records(type TEXT,name TEXT,window TEXT,PRIMARY KEY(type,name))');
 for(const type of kinds)db.prepare('INSERT INTO records VALUES (?,?,?)').run(type,'Gauge A','Unassigned');
}
function read(type){return mode==='separate-tables'?
 db.prepare('SELECT window FROM '+type+' WHERE name=?').get('Gauge A').window:
 db.prepare('SELECT window FROM records WHERE type=? AND name=?').get(type,'Gauge A').window;}
function write(type,window){
 if(mode==='separate-tables')db.prepare('UPDATE '+type+' SET window=? WHERE name=?').run(window,'Gauge A');
 else if(mode==='cross-type-write')db.prepare('UPDATE records SET window=? WHERE name=?').run(window,'Gauge A');
 else db.prepare('UPDATE records SET window=? WHERE type=? AND name=?').run(window,type,'Gauge A');
}
function detail(type,window){
 const value=mode==='separate-tables'?'<span>'+window+'</span>':window;
 const editor=type==='maintenance'&&mode==='missing-maintenance'?'':
  '<form method="post"><label for="window">Choose window</label><select name="window" id="window" onchange="this.form.requestSubmit()">'+
  '<option value="" disabled'+(window==='Unassigned'?' selected':'')+'>Unassigned</option>'+
  Object.entries(slots).map(([id,label])=>'<option value="'+id+'"'+(window===label?' selected':'')+'>'+label+'</option>').join('')+'</select></form>';
 return '<h1>'+heading[type]+'</h1><section aria-label="Scheduled window">'+value+'</section>'+editor+
  '<p role="status">'+(window==='Unassigned'?'Ready':'Scheduled')+'</p>';
}
createServer(async(req,res)=>{
 const path=new URL(req.url,'http://localhost').pathname;
 if(path==='/api/health')return res.end('OK');
 const segments=path.split('/'),type=segments[1],isDetail=segments.length===3&&segments[2]==='record';
 if(path!=='/'&&(!kinds.includes(type)||!(segments.length===2||isDetail))){res.statusCode=404;return res.end('Not found');}
 if(req.method==='POST'){
  if(!isDetail||type==='maintenance'&&mode==='missing-maintenance'){res.statusCode=405;return res.end('Not allowed');}
  const chunks=[];for await(const part of req)chunks.push(part);
  const key=new URLSearchParams(Buffer.concat(chunks).toString()).get('window'),window=slots[key];
  if(!window){res.statusCode=400;return res.end('Choose a window');}
  if(type==='maintenance'&&mode==='transient-maintenance')res.setHeader('Set-Cookie','flash='+key+'; Path=/maintenance; SameSite=Lax');
  else write(type,window);
  res.writeHead(303,{Location:path});return res.end();
 }
 let content;
 if(path==='/')content='<h1>Laboratory schedules</h1>'+kinds.map(k=>'<a href="/'+k+'">'+collection[k]+'</a>').join(' ');
 else if(!isDetail)content='<h1>'+collection[type]+'</h1><a href="/'+type+'/record">Gauge A</a>';
 else{
  const flash=/(?:^|;\s*)flash=([^;]*)(?:;|$)/.exec(req.headers.cookie||'');
  const temporary=type==='maintenance'&&mode==='transient-maintenance'&&flash&&slots[flash[1]];
  if(temporary)res.setHeader('Set-Cookie','flash=; Path=/maintenance; Max-Age=0; SameSite=Lax');
  content=detail(type,temporary||read(type));
 }
 res.setHeader('Content-Type','text/html');res.end('<!doctype html><title>Laboratory schedules</title><main>'+
  (path==='/'?'':'<a href="/">Home</a>')+content+'</main>');
}).listen(process.env.PORT,'127.0.0.1',function(){console.log('Application listening at http://localhost:'+this.address().port)});
"""


def replay(manifest, draft, harness, modules, *, variant='normative', modes=MODES):
    tree = source_tree(variant)
    citations = rules.validate_manifest(manifest, tree)
    if citations and variant != 'normative':
        raise ValueError('Counterfactual inputs are source-only; their runtime controls have not been prepared')
    if any(mode not in MODES for mode in modes):
        raise ValueError('Unknown record-scope runtime control')
    result = rules.replay_controls(manifest, draft, harness, modules, tree=tree, modes=modes, server_template=SERVER)
    result['record_scope_probe_sha256'] = sha(Path(__file__).read_text())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--source', action='store_true')
    action.add_argument('--manifest', type=Path)
    parser.add_argument('--variant', choices=VARIANTS, default='normative')
    parser.add_argument('--draft', type=Path)
    parser.add_argument('--harness', type=Path)
    parser.add_argument('--modules', type=Path)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    if args.source:
        print(json.dumps(source_input(args.variant), ensure_ascii=False, indent=2))
        return
    if not args.report or args.report.exists():
        parser.error('Provide a new --report path')
    manifest = json.loads(args.manifest.read_text())
    result = replay(manifest, args.draft.read_bytes().decode('utf-8') if args.draft else '',
                    args.harness, args.modules, variant=args.variant)
    with args.report.open('x') as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps({'status': result['status'], 'controls': {mode: {
        rid: row['status'] for rid, row in control['diagnostics'].items()}
        for mode, control in result['controls'].items()}, 'semantic_review_required': True}))


if __name__ == '__main__':
    main()
