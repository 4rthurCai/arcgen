#!/usr/bin/env python3
"""Offline controls for source-defined exceptions. No model or credential access.

Only --source and normal author instructions may reach an author. Freeze its
draft before replay; implementations and expected-failure metadata stay out of
the author input. These controls measure that draft, not benchmark performance.
"""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arcgen import acceptance_drafts, requirements
from arcgen.requirements import Requirement, Tree
from scripts.acceptance_probe import measure, sha


def source_tree():
    description = (
        'Home has an Open readings link, opening a page headed Readings. The Limits region visibly reads '
        'Minimum: <minimum> and Maximum: <maximum>. The Entry mode combobox has Direct and Reviewed batch '
        'options. There is an Override approved checkbox, a Reading textbox, and a Submit reading button. '
        'Saved reading is a region whose visible text is the stored number alone. '
        'A finite reading within the inclusive configured limits is accepted and shows Reading saved as a status. '
        'Outside those limits, the ordinary decision is rejection with the exact alert '
        '"Reading must stay within <minimum> and <maximum>." '
        'A reading above Maximum is accepted if and only if Entry mode is Reviewed batch, Override approved '
        'is checked, and the reading is no greater than Maximum plus 5. This accepted exception instead shows '
        'Approved extension saved as a status. Approval changes neither the lower limit nor the extension ceiling. '
        'Acceptance stores the submitted reading; rejection preserves the last stored reading. Each submission '
        'replaces previous feedback with its current decision, with no stale status or alert. '
        'Saved reading, Limits and the latest feedback survive a browser reload.')
    steps = [{'id': 'OPEN', 'Given': 'The stored reading is 30, Minimum is 20 and Maximum is 40.',
              'When': 'Open readings from Home.',
              'Then': 'The configured limits and stored reading are visible.'}]
    for sid, mode, approved, value in (
            ('DIRECT', 'Direct', 'check', 43), ('UNAPPROVED', 'Reviewed batch', 'uncheck', 43),
            ('ELIGIBLE', 'Reviewed batch', 'check', 43), ('HIGH', 'Reviewed batch', 'check', 46),
            ('LOW', 'Reviewed batch', 'check', 19), ('ORDINARY', 'Reviewed batch', 'check', 35)):
        steps.append({'id': sid,
            'When': f'Select {mode} in Entry mode, {approved} Override approved, enter {value} in Reading, '
                    'and click Submit reading. After observing the decision, reload the browser page.',
            'Then': 'The decision follows the policy above. The exact current feedback and saved reading '
                    'reflect that decision both before and after the reload; the configured limits are unchanged.'})
    return Tree('R', {'R': Requirement('R', 'Reading policy', description, None,
        scenarios=[{'id': 'SCOPE', 'name': 'Equal values with distinct eligibility', 'steps': steps}])})


MODES = ('predicate', 'decision-table', 'bounds-only', 'missing-approval', 'ignore-exception',
         'unbounded-extension', 'lower-extension', 'message-only', 'not-saved')
EXPECTED_FAILURES = dict(zip(MODES[2:], ('DIRECT', 'UNAPPROVED', 'ELIGIBLE', 'HIGH', 'LOW', 'ELIGIBLE', 'ELIGIBLE')))
SERVER = r"""const {createServer}=require('node:http');
const {DatabaseSync}=require('node:sqlite');
const mode=MODE, db=new DatabaseSync(process.env.DATABASE_URL);
db.exec("CREATE TABLE state(lo INTEGER,hi INTEGER,reading INTEGER,status TEXT,alert TEXT); INSERT INTO state VALUES(20,40,30,'','')");
const read=()=>db.prepare('SELECT * FROM state').get();
function decide(row,value,entry,approved){
 const inside=Number.isFinite(value)&&value>=row.lo&&value<=row.hi;
 const window=value>row.hi&&value<=row.hi+5;
 const reviewed=entry==='Reviewed batch';
 if(mode==='decision-table') {
  const rules=[{matches:inside,status:'Reading saved'},
   {matches:reviewed&&approved&&window,status:'Approved extension saved'}];
  return rules.find(rule=>rule.matches)?.status||'';
 }
 let eligible=reviewed&&approved&&window;
 if(mode==='bounds-only') eligible=window;
 if(mode==='missing-approval') eligible=reviewed&&window;
 if(mode==='ignore-exception') eligible=false;
 if(mode==='unbounded-extension') eligible=reviewed&&approved&&value>row.hi;
 if(mode==='lower-extension') eligible=reviewed&&approved&&(window||(value<row.lo&&value>=row.lo-5));
 return inside?'Reading saved':eligible?'Approved extension saved':'';
}
function page(){
 const row=read(), split=mode==='decision-table';
 const saved=split?'<strong>'+row.reading+'</strong>':row.reading;
 const local=['decision-table','not-saved'].includes(mode)?`<script>
 document.querySelector('form').onsubmit=async event=>{
  event.preventDefault();const form=event.currentTarget;
  const response=await fetch(form.action,{method:'POST',body:new URLSearchParams(new FormData(form))});
  const row=await response.json();document.querySelector('[aria-label="Saved reading"]').textContent=row.reading;
  for(const role of ['status','alert']){
   document.querySelector('[role="'+role+'"]')?.remove();
   if(row[role]){const p=document.createElement('p');p.setAttribute('role',role);p.textContent=row[role];form.after(p);}
  }
 };</script>`:'';
 return '<main><h1>Readings</h1><section aria-label="Limits"><p>Minimum: '+row.lo+'</p><p>Maximum: '+row.hi+'</p></section>'+
  '<section aria-label="Saved reading">'+saved+'</section><form method="post" action="/readings">'+
  '<label for="entry">Entry mode</label><select id="entry" name="entry"><option>Direct</option><option>Reviewed batch</option></select>'+
  '<label><input name="approved" type="checkbox"/>Override approved</label>'+
  '<label for="reading">Reading</label><input id="reading" name="reading" value="'+row.reading+'"/><button>Submit reading</button></form>'+
  (row.status?'<p role="status">'+row.status+'</p>':'')+(row.alert?'<p role="alert">'+row.alert+'</p>':'')+'</main>'+local;
}
createServer(async(req,res)=>{
 const path=new URL(req.url,'http://localhost').pathname;
 if(path==='/api/health')return res.end('OK');
 if(req.method==='POST'&&path==='/readings'){
  const chunks=[];for await(const chunk of req)chunks.push(chunk);
  const values=new URLSearchParams(Buffer.concat(chunks).toString()), row=read();
  const raw=values.get('reading'), value=raw?.trim()?Number(raw):NaN;
  const status=decide(row,value,values.get('entry'),values.get('approved')==='on');
  const saved=status&&!(mode==='message-only'&&status==='Approved extension saved')?value:row.reading;
  const alert=status?'':'Reading must stay within '+row.lo+' and '+row.hi+'.';
  db.prepare('UPDATE state SET reading=?,status=?,alert=?').run(mode==='not-saved'?row.reading:saved,status,alert);
  if(['decision-table','not-saved'].includes(mode)){
   res.setHeader('Content-Type','application/json');return res.end(JSON.stringify({...row,reading:saved,status,alert}));
  }
  res.writeHead(303,{Location:'/readings'});return res.end();
 }
 if(path!=='/'&&path!=='/readings'){res.statusCode=404;return res.end('Not found');}
 res.setHeader('Content-Type','text/html');res.end('<!doctype html><title>Readings</title>'+
  (path==='/'?'<main><h1>Home</h1><a href="/readings">Open readings</a></main>':page()));
}).listen(process.env.PORT,'127.0.0.1',function(){console.log('Application listening at http://localhost:'+this.address().port)});
"""


def replay(draft, harness, modules):
    result = measure(draft, harness, modules, tree=source_tree(), modes=MODES, server_template=SERVER)
    result['applicability_probe_sha256'] = sha(Path(__file__).read_text())
    result['expected_failure_steps'] = EXPECTED_FAILURES
    observed = {}
    step_ids = [step['id'] for step in source_tree().nodes['R'].scenarios[0]['steps']]
    for mode, row in result['controls'].items():
        point = row['failure']
        candidates = [sid for sid in step_ids if acceptance_drafts.has_source_step([point.get('group', '')], sid)]
        observed[mode] = (candidates[0] if len(candidates) == 1 and row['complete']
            and row['passed'] is False and point.get('operation', '').startswith('to') else None)
    result['failure_steps'] = observed
    # A matching step is not proof of the failure's cause or complete source
    # coverage. Preserve full evidence for human review of targets and readbacks.
    result['expected_failure_steps_matched'] = result['correct_variants_pass'] and all(
        observed[mode] == expected for mode, expected in EXPECTED_FAILURES.items())
    # The inherited READBACK statistic describes other probes, not these steps.
    result.pop('control_outcomes_matched', None)
    result.pop('failures_in_readback', None)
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
        'failure_steps', 'expected_failure_steps_matched', 'assertion_review_required')}))


if __name__ == '__main__':
    main()
