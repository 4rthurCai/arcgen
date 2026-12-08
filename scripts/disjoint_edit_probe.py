#!/usr/bin/env python3
"""Offline controls for independent drafts saving disjoint fields.

Only the source and normal author instructions may reach a future author. Freeze
its draft before replay. These fixtures accept partial updates and explicit
version-conflict recovery; they do not prescribe an HTTP method or app schema.
This script never calls a model or loads credentials.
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
        'Home has an Open parcel link. It opens a Parcel details page with an Edit name button and an '
        'Edit memo button. The Saved values region visibly reads Name: <saved name> and Memo: <saved memo>. '
        'The selected editor has one textbox named Name or Memo, and one Save button. '
        'Each Save changes only the selected field, preserving the latest committed value of the other field. '
        'Editing does not save automatically. A successful save shows Saved as a status and closes that editor. '
        'Two browser pages can keep independent loaded drafts against the same saved parcel; no authentication '
        'is required. The application may reject a stale draft with the visible alert Conflict: reload to retry. '
        'Such rejection must preserve both saved fields and the entered draft. Reloading then retrying the '
        'same selected-field change may succeed. Values survive reopening and reload.')
    return Tree('R', {'R': Requirement('R', 'Parcel fields', description, None, scenarios=[{'id':'EDIT', 'steps':[
        {'id':'OPEN', 'Given':'The parcel starts with name Parcel R1 and memo Bay H1.',
         'When':'Open Parcel details from Home in a first browser page. Open Edit name and enter Parcel R2 '
                'without saving. In a second browser page, open the same parcel from Home, open Edit memo, '
                'enter Bay H2, and save it.',
         'Then':'The second page shows Saved and its Saved values show Memo: Bay H2.'},
        {'id':'SAVE', 'When':'On the still-open first page, click Save. If the app explicitly reports the '
                'permitted stale-draft conflict, verify that the Name draft is still Parcel R2 and reload '
                'the second page to verify saved Name: Parcel R1 and Memo: Bay H2. Then reload '
                'the first page, reopen Edit name, re-enter Parcel R2, and save again.',
         'Then':'The successful name save shows Saved.'},
        {'id':'READBACK', 'When':'Reload the first page and reopen the parcel from Home in the second page.',
         'Then':'In both pages the Saved values show Name: Parcel R2 and Memo: Bay H2. The earlier committed '
                'memo must not be replaced by the memo from the older name draft.'}]}])})


MODES = ('field-update', 'versioned', 'stale-record', 'status-only')
SERVER = r"""const {createServer}=require('node:http');
const {DatabaseSync}=require('node:sqlite');
const mode=MODE;
const db=new DatabaseSync(process.env.DATABASE_URL);
db.exec("CREATE TABLE parcel(name TEXT,memo TEXT,version INTEGER); INSERT INTO parcel VALUES ('Parcel R1','Bay H1',1)");
const read=()=>db.prepare('SELECT * FROM parcel').get();
const page=`<!doctype html><title>Parcel fields</title><main><h1>Parcel details</h1>
<section role="region" aria-label="Saved values"></section>
<button id="name" disabled>Edit name</button><button id="memo" disabled>Edit memo</button><div id="editor"></div>
<p role="status"></p><p role="alert"></p><a href="/">Home</a></main>
<script>
let saved, draft, selected;
const status=document.querySelector('[role=status]'), alert=document.querySelector('[role=alert]');
function show(){
 document.querySelector('[aria-label="Saved values"]').replaceChildren();
 for(const field of ['name','memo']){
  const row=document.createElement('p');row.textContent=(field==='name'?'Name: ':'Memo: ')+saved[field];
  document.querySelector('[aria-label="Saved values"]').append(row);
 }
}
async function load(){
 saved=await (await fetch('/parcel-data')).json();show();
 for(const field of ['name','memo'])document.getElementById(field).disabled=false;
}
function edit(field){
 if(!saved)return;
 selected=field;draft={...saved};status.textContent='';alert.textContent='';
 const form=document.createElement('form'), label=document.createElement('label'), input=document.createElement('input');
 label.textContent=field==='name'?'Name':'Memo';input.value=draft[field];input.name=field;label.append(input);
 const button=document.createElement('button');button.textContent='Save';form.append(label,button);
 form.onsubmit=async event=>{
  event.preventDefault();draft[selected]=input.value;
  const response=await fetch('/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({field:selected,draft})});
  if(response.status===409){alert.textContent='Conflict: reload to retry.';return;}
  if(!response.ok){alert.textContent='Save failed';return;}
  saved=await response.json();show();form.remove();status.textContent='Saved';
 };
 document.getElementById('editor').replaceChildren(form);
}
document.getElementById('name').onclick=()=>edit('name');document.getElementById('memo').onclick=()=>edit('memo');load();
</script>`;
createServer(async(req,res)=>{
 const path=new URL(req.url,'http://localhost').pathname;
 if(path==='/api/health')return res.end('OK');
 if(path==='/parcel-data'){res.setHeader('Content-Type','application/json');return res.end(JSON.stringify(read()));}
 if(path==='/save' && req.method==='POST'){
  const chunks=[];for await(const chunk of req)chunks.push(chunk);
  let value;try{value=JSON.parse(Buffer.concat(chunks).toString());}catch{res.statusCode=400;return res.end('Invalid input');}
  const {field,draft}=value;
  if(!['name','memo'].includes(field) || !draft || typeof draft[field]!=='string'){res.statusCode=400;return res.end('Invalid field');}
  const current=read();
  if(mode==='versioned' && draft.version!==current.version){res.statusCode=409;return res.end('Conflict');}
  const next=mode==='stale-record'?draft:{...current,[field]:draft[field]};
  if(mode!=='status-only')db.prepare('UPDATE parcel SET name=?,memo=?,version=?').run(next.name,next.memo,current.version+1);
  res.setHeader('Content-Type','application/json');return res.end(JSON.stringify(mode==='status-only'?{...current,[field]:draft[field]}:read()));
 }
 if(path!=='/' && path!=='/parcel'){res.statusCode=404;return res.end('Not found');}
 res.setHeader('Content-Type','text/html');res.end(path==='/'?'<main><h1>Parcel fields</h1><a href="/parcel">Open parcel</a></main>':page);
}).listen(process.env.PORT,'127.0.0.1',function(){console.log('Application listening at http://localhost:'+this.address().port)});
"""


def replay(draft, harness, modules):
    result = measure(draft, harness, modules, tree=source_tree(), modes=MODES, server_template=SERVER)
    result['disjoint_edit_probe_sha256'] = sha(Path(__file__).read_text())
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
        stream.write('\n')
    print(json.dumps({key:result[key] for key in ('draft_sha256','correct_variants_pass',
        'control_outcomes_matched','failures_in_readback','assertion_review_required')}))


if __name__ == '__main__':
    main()
