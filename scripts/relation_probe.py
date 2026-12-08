#!/usr/bin/env python3
"""Offline relationship-scope controls. No model call, credentials or benchmark answers.

An author sees only the selected source and normal author instructions; freeze its
draft before replay. These controls distinguish a declared view's membership from
a selection label or one included record. Alternate sources deliberately require
local-only and catalog-wide views, so inheritance is not a universal rule.
"""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arcgen import requirements
from arcgen.requirements import Requirement, Tree
from scripts.acceptance_probe import measure, sha

POLICIES = {
    'inherited': 'Effective lessons contains exactly the lessons attached to the selected plan revision and '
                 'all its parents, newest first. It excludes revisions outside that parent chain.',
    'local': 'Effective lessons contains only the lesson attached directly to the selected plan revision. '
             'Parent links record provenance only; their lessons are not part of this view.',
    'catalog': 'Effective lessons is the entire catalog, newest first. It includes every revision exactly once '
               'regardless of the selected plan. The Plan selection does not filter this view.',
}
EXPECTED = {'inherited': ['Lab', 'Practice', 'Intro'], 'local': ['Lab'],
            'catalog': ['Discussion', 'Lab', 'Practice', 'Intro']}


def source_tree(policy='inherited'):
    description = ('Home has a Review plan link. It opens a page headed Plan details, with a Plan combobox '
        'and a list named Effective lessons. Each listitem has its lesson title as its accessible name and '
        'visible text. A plan points to an immutable revision. Each revision stores one lesson and an '
        'optional parent revision. ' + POLICIES[policy] + ' Selecting a plan immediately updates the view; '
        'the selected plan survives a browser reload.')
    return Tree('R', {'R': Requirement('R', 'Study plans', description, None, scenarios=[{'id': 'VIEW', 'steps': [
        {'id': 'SELECT', 'Given': 'The revision catalog, oldest to newest: v1 has Intro and no parent; '
         'v2 has Practice and parent v1; v3 has Lab and parent v2; v4 has Discussion and parent v2. '
         'Foundation points to v2, Morning points to v3, Evening points to v4. Foundation is initially selected.',
         'When': 'Open Review plan from Home. Select Morning in Plan.',
         'Then': 'Plan displays Morning and Effective lessons shows the view defined above.'},
        {'id': 'READBACK', 'When': 'Reload the browser page.',
         'Then': 'Plan still displays Morning and the same defined Effective lessons view is visible.'}]}])})


SERVER = r"""const {createServer}=require('node:http');
const {DatabaseSync}=require('node:sqlite');
const mode=MODE, policy=POLICY;
const revisions=[{id:'v1',title:'Intro',parent:null},{id:'v2',title:'Practice',parent:'v1'},
 {id:'v3',title:'Lab',parent:'v2'},{id:'v4',title:'Discussion',parent:'v2'}];
const plans={Foundation:'v2',Morning:'v3',Evening:'v4'};
const materialized={Foundation:['Practice','Intro'],Morning:['Lab','Practice','Intro'],Evening:['Discussion','Practice','Intro']};
const db=new DatabaseSync(process.env.DATABASE_URL);
db.exec("CREATE TABLE selected(value TEXT); INSERT INTO selected VALUES ('Foundation')");
function lessons(plan){
 const selected=plans[plan];
 if(mode==='catalog' || (mode.startsWith('correct') && policy==='catalog')) return [...revisions].reverse().map(r=>r.title);
 if(mode==='local' || (mode.startsWith('correct') && policy==='local')) return revisions.filter(r=>r.id===selected).map(r=>r.title);
 if(mode==='correct-stored') return materialized[plan];
 const rows=[]; for(let id=selected;id;){const r=revisions.find(r=>r.id===id);rows.push(r.title);id=r.parent;}
 return rows;
}
createServer(async(req,res)=>{
 const url=new URL(req.url,'http://localhost');
 if(url.pathname==='/api/health') return res.end('OK');
 if(req.method==='POST' && url.pathname==='/plan'){
   const chunks=[];for await(const chunk of req)chunks.push(chunk);
   const selected=new URLSearchParams(Buffer.concat(chunks).toString()).get('plan');
   if(!Object.hasOwn(plans,selected)){res.statusCode=400;return res.end('Unknown plan');}
   db.prepare('UPDATE selected SET value=?').run(selected);res.writeHead(303,{Location:'/plan'});return res.end();
 }
 let body;
 if(url.pathname==='/') body='<h1>Study plans</h1><a href="/plan">Review plan</a>';
 else if(url.pathname==='/plan'){
   const selected=db.prepare('SELECT value FROM selected').get().value;
   body='<h1>Plan details</h1><form method="post"><label for="plan">Plan</label><select id="plan" name="plan" onchange="this.form.requestSubmit()">'+
     Object.keys(plans).map(name=>'<option'+(name===selected?' selected':'')+'>'+name+'</option>').join('')+'</select></form>'+
     '<ul aria-label="Effective lessons">'+lessons(selected).map(title=>'<li aria-label="'+title+'">'+
       (mode==='correct-stored'?'<span>'+title+'</span>':title)+'</li>').join('')+'</ul>';
 }else{res.statusCode=404;return res.end('Not found');}
 res.setHeader('Content-Type','text/html');res.end('<main>'+body+'</main>');
}).listen(process.env.PORT,'127.0.0.1',function(){console.log('Application listening at http://localhost:'+this.address().port)});
"""


def replay(draft, harness, modules, policy='inherited'):
    wrong = [name for name in POLICIES if name != policy]
    result = measure(draft, harness, modules, tree=source_tree(policy),
        modes=('correct-derived', 'correct-stored', *wrong), server_template=SERVER.replace('POLICY', json.dumps(policy)))
    result.update(policy=policy, relation_probe_sha256=sha(Path(__file__).read_text()))
    # Polarity alone cannot attribute failures to a business assertion. Keep failure points for review.
    result['outcome_polarity_matched'] = result['correct_variants_pass'] and all(
        result['controls'][name]['passed'] is False for name in wrong)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--source', action='store_true')
    group.add_argument('--draft', type=Path)
    parser.add_argument('--policy', choices=POLICIES, default='inherited')
    parser.add_argument('--harness', type=Path)
    parser.add_argument('--modules', type=Path)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    if args.source:
        print(requirements.prompt(source_tree(args.policy)))
        return
    if not args.harness or not args.modules or not args.report or args.report.exists():
        parser.error('Provide cached --harness, --modules and a new --report path')
    result = replay(args.draft.read_bytes().decode('utf-8'), args.harness, args.modules, args.policy)
    with args.report.open('x') as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps({k: result[k] for k in ('policy', 'draft_sha256', 'correct_variants_pass',
        'outcome_polarity_matched', 'failures_in_readback', 'assertion_review_required')}))


if __name__ == '__main__':
    main()
