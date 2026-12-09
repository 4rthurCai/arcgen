#!/usr/bin/env python3
"""Offline source-specific cross-operation controls, never a generation template.

A future author may receive only --source and normal authoring instructions.
Freeze its draft before replay. Handwritten controls establish the measurement,
not model behavior. This command never loads credentials or calls a model.
"""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arcgen import requirements
from arcgen.requirements import Requirement, Tree
from scripts.acceptance_probe import measure, sha


POLICIES = {'VERSION': ('Version approvals', 'Each approval applies only to the revision approved. '
    'Saving a newer revision makes existing approvals Previous and requires a new approval.'),
    'STANDING': ('Standing approvals', 'Each approval applies to the document across revisions. '
    'Saving a newer revision keeps existing approvals Current; another approval is not required.')}


def source_tree():
    root = Requirement('R', 'Document review',
        'Home has Version approvals and Standing approvals links. Each opens a separate workspace '
        'with that exact heading and independent stored documents. Draft is a combobox with Cedar '
        'and Maple options. The selected draft has a Body textbox, a Save button and an Approve button. '
        'Saving creates the next revision and shows Saved in a status. Approve records an approval '
        'of the currently displayed revision and shows Approved in that status. No approval is deleted '
        'when a later revision or approval is added. Revision is a region showing only the current '
        'revision ID. Eligibility is a region showing Ready when a current approval exists, otherwise '
        'Review required. Approval history is a list ordered oldest first, whose listitems visibly '
        'read exactly "Approved <revision ID> - <Current or Previous>". Notes is a list whose listitems '
        'visibly read exactly "<body> - <original revision ID> - <Current or Previous>". Notes retain '
        'their body and original revision; their state is Previous after the document advances, '
        'regardless of approval policy. Editing one document never changes another document. '
        'Draft selection, text, revisions, history and notes survive navigation and reload.', None,
        children=['POLICIES'])
    parent = Requirement('POLICIES', 'Approval applicability', '', 'R', children=list(POLICIES))
    nodes = {root.id: root, parent.id: parent}
    for sid, (title, rule) in POLICIES.items():
        eligibility = 'Review required' if sid == 'VERSION' else 'Ready'
        state = 'Previous' if sid == 'VERSION' else 'Current'
        nodes[sid] = Requirement(sid, title, rule, 'POLICIES', scenarios=[{'id': sid, 'steps': [
            {'id': 'APPROVE', 'Given': 'Cedar is selected. Cedar has revision r1 with Body First Cedar and '
             'one note Keep wording anchored to r1. Maple has revision r1 with Body First Maple and no '
             'notes. Neither document has any approval.',
             'When': f'Open {title} from Home. Select Maple and click Approve, then select Cedar and click Approve.',
             'Then': 'Cedar Eligibility is Ready and Approval history contains only Approved r1 - Current.'},
            {'id': 'SAVE', 'When': 'Replace Body with Updated Cedar and click Save.',
             'Then': 'The status is Saved. Revision is r2 and Body is Updated Cedar.'},
            {'id': 'READBACK', 'When': 'Reload the page.',
             'Then': f'Cedar remains selected, Revision is r2, Body is Updated Cedar and Eligibility is {eligibility}. '
             f'Approval history contains only Approved r1 - {state}. Notes contains only Keep wording - r1 - Previous.'},
            {'id': 'PEER', 'When': 'Select Maple and reload.',
             'Then': 'Maple remains at r1 with Body First Maple, Eligibility Ready, only Approved r1 - Current '
             'in Approval history, and no notes.'},
            {'id': 'REAPPROVE', 'When': 'Select Cedar, click Approve and reload.',
             'Then': 'Cedar remains at r2 with Body Updated Cedar and Eligibility Ready. Approval history '
             f'contains exactly Approved r1 - {state}, then Approved r2 - Current. '
             'Notes still contains only Keep wording - r1 - Previous.'}]}])
    return Tree('R', nodes)


MODES = ('derived', 'stored', 'old-eligibility', 'erase-history', 'erase-notes',
         'move-note', 'invalidate-peer', 'invalidate-standing')
EXPECTED = {mode: {'VERSION', 'STANDING'} for mode in MODES[3:7]}
EXPECTED.update({'old-eligibility': {'VERSION'}, 'invalidate-standing': {'STANDING'}})
SERVER = r"""const {createServer}=require('node:http'), {DatabaseSync}=require('node:sqlite');
const mode=MODE, db=new DatabaseSync(process.env.DATABASE_URL);
const initial=()=>({selected:'Cedar',status:'Ready',docs:{
 Cedar:{revision:1,body:'First Cedar',approvals:[],notes:[{body:'Keep wording',revision:1,previous:false}]},
 Maple:{revision:1,body:'First Maple',approvals:[],notes:[]}}});
db.exec('CREATE TABLE state(policy TEXT PRIMARY KEY,value TEXT)');
for(const policy of ['VERSION','STANDING'])db.prepare('INSERT INTO state VALUES (?,?)').run(policy,JSON.stringify(initial()));
const read=policy=>JSON.parse(db.prepare('SELECT value FROM state WHERE policy=?').get(policy).value);
const write=(policy,s)=>db.prepare('UPDATE state SET value=? WHERE policy=?').run(JSON.stringify(s),policy);
const current=(d,a,policy)=>mode==='stored'?a.current:
 !(['invalidate-peer','invalidate-standing'].includes(mode)&&a.invalid)&&
 (policy==='STANDING'||a.revision===d.revision);
function save(s,policy,body){
 const d=s.docs[s.selected];d.revision++;d.body=body;
 if(mode==='stored'&&policy==='VERSION')for(const a of d.approvals)a.current=false;
 if(mode==='invalidate-standing'&&policy==='STANDING')for(const a of d.approvals)a.invalid=true;
 if(mode==='stored')for(const n of d.notes)n.previous=true;
 if(mode==='erase-history')d.approvals=[];
 if(mode==='erase-notes')d.notes=[];
 if(mode==='move-note')for(const n of d.notes)n.revision=d.revision;
 if(mode==='invalidate-peer')for(const [name,other]of Object.entries(s.docs))if(name!==s.selected)
   for(const a of other.approvals){a.current=false;a.invalid=true;}
 s.status='Saved';
}
const escape=text=>String(text).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;');
const optionValue=name=>mode==='stored'?({Cedar:'draft-a',Maple:'draft-b'})[name]:name;
function view(s,policy){
 const d=s.docs[s.selected], title=policy==='VERSION'?'Version approvals':'Standing approvals';
 const ready=mode==='old-eligibility'?d.approvals.length>0:d.approvals.some(a=>current(d,a,policy));
 const item=text=>'<li>'+(mode==='stored'?'<span>'+escape(text)+'</span>':escape(text))+'</li>';
 return '<h1>'+title+'</h1><form method="post"><label for="draft">Draft</label><select id="draft" name="draft" onchange="this.form.requestSubmit()">'+
 Object.keys(s.docs).map(name=>'<option value="'+escape(optionValue(name))+'"'+(s.selected===name?' selected':'')+'>'+name+'</option>').join('')+'</select></form>'+
 '<section aria-label="Revision">r'+d.revision+'</section><section aria-label="Eligibility">'+(ready?'Ready':'Review required')+'</section>'+
 '<form method="post"><label for="body">Body</label><textarea id="body" name="body">'+escape(d.body)+'</textarea><button name="action" value="save">Save</button></form>'+
 '<form method="post"><button name="action" value="approve">Approve</button></form><p role="status">'+s.status+'</p>'+
 '<ul aria-label="Approval history">'+d.approvals.map(a=>item('Approved r'+a.revision+' - '+(current(d,a,policy)?'Current':'Previous'))).join('')+'</ul>'+
 '<ul aria-label="Notes">'+d.notes.map(n=>item(n.body+' - r'+n.revision+' - '+
 ((mode==='stored'?n.previous:n.revision!==d.revision)?'Previous':'Current'))).join('')+'</ul>';
}
createServer(async(req,res)=>{
 const path=new URL(req.url,'http://localhost').pathname, policy=path.slice(1);
 if(path==='/api/health')return res.end('OK');
 if(path!=='/'&&!['VERSION','STANDING'].includes(policy)){res.statusCode=404;return res.end('Not found');}
 if(req.method==='POST'){
  if(path==='/'){res.statusCode=400;return res.end('Unknown action');}
  const s=read(policy),chunks=[];for await(const c of req)chunks.push(c);
  const form=new URLSearchParams(Buffer.concat(chunks).toString());
  const selected=Object.keys(s.docs).find(name=>optionValue(name)===form.get('draft'));
  if(selected)s.selected=selected;
  else if(form.get('action')==='save'&&form.get('body'))save(s,policy,form.get('body'));
  else if(form.get('action')==='approve'){
   const d=s.docs[s.selected];d.approvals.push({revision:d.revision,current:true,invalid:false});s.status='Approved';
  }else{res.statusCode=400;return res.end('Unknown action');}
  write(policy,s);res.writeHead(303,{Location:path});return res.end();
 }
 res.setHeader('Content-Type','text/html');res.end('<!doctype html><title>Document review</title><main>'+
 (path==='/'?'<h1>Document review</h1><a href="/VERSION">Version approvals</a> <a href="/STANDING">Standing approvals</a>':view(read(policy),policy))+'</main>');
}).listen(process.env.PORT,'127.0.0.1',function(){console.log('Application listening at http://localhost:'+this.address().port)});
"""


def replay(draft, harness, modules):
    result = measure(draft, harness, modules, tree=source_tree(), modes=MODES, server_template=SERVER)
    observed = {mode: ({title.split()[0] for title, row in item['report'].get('tests', {}).items()
        if not row.get('passed')} if item['complete'] else None) for mode, item in result['controls'].items()}
    result.update(review_lifecycle_probe_sha256=sha(Path(__file__).read_text()),
        scenario_failures={mode: sorted(ids) if ids is not None else None for mode, ids in observed.items()},
        expected_scenario_failures_matched=all(observed[mode] == EXPECTED.get(mode, set()) for mode in MODES))
    result.pop('control_outcomes_matched', None)  # Some faults belong to the unaffected document check.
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
    if not args.harness or not args.modules or not args.report or args.report.exists():
        parser.error('Provide cached --harness, --modules and a new --report path')
    result = replay(args.draft.read_bytes().decode('utf-8'), args.harness, args.modules)
    with args.report.open('x') as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps({key: result[key] for key in ('draft_sha256', 'correct_variants_pass',
        'scenario_failures', 'expected_scenario_failures_matched', 'assertion_review_required')}))


if __name__ == '__main__':
    main()
