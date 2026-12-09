#!/usr/bin/env python3
"""Offline controls for source-defined creation provenance, not an app template.

Only --source and ordinary author instructions may reach a future test author.
Freeze its draft before replay. Same content does not establish the same starting
revision; no schema, storage algorithm or benchmark answer is prescribed.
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
    description = (
        'Home has a Manage plans link opening a page headed Plans. Plan is a combobox selecting the current plan. '
        'The current plan view has a heading "Plan <plan name>". '
        'Current revision and Current lesson are regions displaying only that revision ID and lesson title. '
        'Revision history is a list whose listitems each have the accessible name and visible text '
        '"<revision ID> <lesson title>". It contains exactly the current revision followed by its ancestors, newest first. '
        'Each revision has a unique immutable ID, a lesson and at most one parent. Distinct revisions can have '
        'the same lesson. New plan is a textbox and Create plan is a button. Creating a plan makes its initial '
        'current revision the selected plan\'s existing revision, including that revision\'s history. Creating '
        'does not alter the source plan or any revision, and keeps the source plan selected. The new plan is '
        'available in Plan. Plan heads are independent: later advancement of either plan does not move the other. '
        'Next lesson is a textbox and Advance plan is a button. Advancing creates a distinct revision with the '
        'entered lesson and the selected plan\'s previous revision as its parent, then selects that new revision '
        'for the current plan. Each view and the selected plan survive reload.')
    return Tree('R', {'R': Requirement('R', 'Plan revision provenance', description, None,
        scenarios=[{'id': 'ORIGIN', 'steps': [
            {'id': 'CREATE', 'Given': 'Revision v1 has Intro and no parent. Revision v2 has Practice and parent v1. '
             'Revision v3 has Practice and no parent. Morning points to v2 and Evening points to v3. '
             'Evening is initially selected and no Afternoon plan exists.',
             'When': 'Open Manage plans from Home. Select Morning in Plan, enter Afternoon in New plan '
             'and click Create plan.',
             'Then': 'Morning stays selected. Afternoon is available and starts from the selected existing revision.'},
            {'id': 'READBACK', 'When': 'Select Afternoon in Plan and reload the page.',
             'Then': 'Afternoon is selected. Its revision ID, lesson and complete history match the source revision.'},
            {'id': 'SOURCE', 'When': 'Select Morning and reload. Inspect its revision, lesson and history before '
             'entering Fieldwork in Next lesson and clicking Advance plan.',
             'Then': 'Creation left Morning unchanged. Advancement changes Morning to a distinct revision whose '
             'lesson is Fieldwork and whose parent is the previously selected revision.'},
            {'id': 'INDEPENDENCE', 'When': 'Select Afternoon and reload, then select Morning and reload.',
             'Then': 'Afternoon retains its original revision, lesson and complete history. Morning retains '
             'its new revision and history. The existing revisions are unchanged.'}]}])})


MODES = ('derived', 'materialized', 'default-source', 'content-copy', 'local-history',
         'linked-head', 'change-source', 'missing-projection')
EXPECTED_FAILURES = dict(zip(MODES[2:], ('READBACK', 'READBACK', 'READBACK', 'INDEPENDENCE', 'SOURCE', 'READBACK')))
SERVER = r"""const {createServer}=require('node:http');
const {DatabaseSync}=require('node:sqlite');
const mode=MODE, db=new DatabaseSync(process.env.DATABASE_URL);
db.exec('CREATE TABLE saved(value TEXT)');
db.prepare('INSERT INTO saved VALUES (?)').run(JSON.stringify({selected:'Evening',
 revisions:{v1:{lesson:'Intro',parent:null},v2:{lesson:'Practice',parent:'v1'},v3:{lesson:'Practice',parent:null}},
 heads:{Morning:'v2',Evening:'v3'},histories:{Morning:['v2','v1'],Evening:['v3']},links:{},origins:{}}));
const read=()=>JSON.parse(db.prepare('SELECT value FROM saved').get().value);
const write=state=>db.prepare('UPDATE saved SET value=?').run(JSON.stringify(state));
const head=(s,plan)=>s.heads[s.links[plan]||plan];
function history(s,plan){
 if(mode==='materialized')return s.histories[plan];
 if(mode==='local-history'&&Object.hasOwn(s.origins,plan))return [head(s,plan)];
 const ids=[];for(let id=head(s,plan);id;id=s.revisions[id].parent)ids.push(id);return ids;
}
function create(s,name){
 const source=mode==='default-source'?'Evening':s.selected, start=head(s,source);
 s.heads[name]=start;s.histories[name]=[...history(s,source)];s.origins[name]=start;
 if(mode==='linked-head')s.links[name]=source;
 if(mode==='content-copy'||mode==='change-source'){
  const id='v'+(Object.keys(s.revisions).length+1);
  s.revisions[id]={lesson:s.revisions[start].lesson,parent:null};
  s.heads[mode==='content-copy'?name:source]=id;
 }
}
function advance(s,lesson){
 const parent=head(s,s.selected), id='v'+(Object.keys(s.revisions).length+1);
 s.revisions[id]={lesson,parent};s.heads[s.selected]=id;
 s.histories[s.selected]=[id,...s.histories[s.selected]];
}
function view(s){
 const id=head(s,s.selected);
 const lesson=mode==='missing-projection'&&Object.hasOwn(s.origins,s.selected)?'':s.revisions[id].lesson;
 const item=rid=>rid+' '+s.revisions[rid].lesson;
 return '<h1>Plans</h1><form method="post" action="/plans"><label for="plan">Plan</label>'+
 '<select id="plan" name="plan" onchange="this.form.requestSubmit()">'+Object.keys(s.heads).map(name=>
 '<option'+(s.selected===name?' selected':'')+'>'+name+'</option>').join('')+'</select></form>'+
 '<h2>Plan '+s.selected+'</h2><section aria-label="Current revision">'+id+'</section><section aria-label="Current lesson">'+lesson+'</section>'+
 '<ul aria-label="Revision history">'+history(s,s.selected).map(rid=>'<li aria-label="'+item(rid)+'">'+
 (mode==='materialized'?'<span>'+rid+'</span> <span>'+s.revisions[rid].lesson+'</span>':item(rid))+'</li>').join('')+'</ul>'+
 '<form method="post" action="/create"><label for="new">New plan</label><input id="new" name="name"/><button>Create plan</button></form>'+
 '<form method="post" action="/advance"><label for="lesson">Next lesson</label><input id="lesson" name="lesson"/><button>Advance plan</button></form>';
}
createServer(async(req,res)=>{
 const path=new URL(req.url,'http://localhost').pathname;
 if(path==='/api/health')return res.end('OK');
 const s=read();
 if(req.method==='POST'){
  const chunks=[];for await(const chunk of req)chunks.push(chunk);
  const form=new URLSearchParams(Buffer.concat(chunks).toString());
  if(path==='/plans'&&Object.hasOwn(s.heads,form.get('plan')))s.selected=form.get('plan');
  else if(path==='/create'&&form.get('name')?.trim()&&!Object.hasOwn(s.heads,form.get('name')))create(s,form.get('name'));
  else if(path==='/advance'&&form.get('lesson'))advance(s,form.get('lesson'));
  else{res.statusCode=400;return res.end('Unknown input');}
  write(s);res.writeHead(303,{Location:'/plans'});return res.end();
 }
 if(path!=='/'&&path!=='/plans'){res.statusCode=404;return res.end('Not found');}
 res.setHeader('Content-Type','text/html');res.end('<!doctype html><title>Plans</title><main>'+
 (path==='/'?'<h1>Home</h1><a href="/plans">Manage plans</a>':view(s))+'</main>');
}).listen(process.env.PORT,'127.0.0.1',function(){console.log('Application listening at http://localhost:'+this.address().port)});
"""


def replay(draft, harness, modules):
    result = measure(draft, harness, modules, tree=source_tree(), modes=MODES, server_template=SERVER)
    result.update(provenance_probe_sha256=sha(Path(__file__).read_text()), expected_failure_steps=EXPECTED_FAILURES)
    result['outcome_polarity_matched'] = result['correct_variants_pass'] and all(
        row['complete'] and row['passed'] is False for mode, row in result['controls'].items() if mode in EXPECTED_FAILURES)
    result.pop('control_outcomes_matched', None)  # Not every fault belongs to the READBACK step.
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
    print(json.dumps({key:result[key] for key in ('draft_sha256', 'correct_variants_pass',
        'outcome_polarity_matched', 'expected_failure_steps', 'assertion_review_required')}))


if __name__ == '__main__':
    main()
