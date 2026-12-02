"""A native-only self-test failure must not silently dictate application markup."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest

from arcgen import acceptance, free_scaffold


class SelectionEvidenceTest(unittest.TestCase):
    def test_source_action_and_native_contract_remain_for_review(self):
        point = {'operation':'Select', 'target':"getByRole('combobox', {name:'Delivery', exact:true})", 'group':'PICK When'}
        row = {'failed_operation':point}
        message = 'Error: Element is not a <select> element'
        source = {'steps':[{'id':'PICK', 'When':'Choose Express from the Delivery combobox.'}]}
        note = acceptance.native_selection_note(source, row, message)
        self.assertIn('PICK source When: Choose Express', note)
        self.assertIn('has not tested whether its visible option', note)
        self.assertIn('If native markup is required, implement it', note)
        self.assertIn('verify the existing field through its UI', note)
        self.assertIn('dispute only if the required selection and save both work', note)
        source['steps'][0]['When'] = 'Choose Express from the native Delivery select.'
        self.assertIn('native Delivery select', acceptance.native_selection_note(source, row, message))
        source['steps'][0]['when'] = source['steps'][0].pop('When')
        self.assertIn('native Delivery select', acceptance.native_selection_note(source, row, message))
        for scenario, evidence, error in ((None,row,message), (source,{},message),
                (source,{'failed_operation':{**point,'operation':'Click'}},message),
                (source,{'failed_operation':{**point,'group':'OTHER When'}},message),
                (source,row,'Error: option not found'), (source,row,'Error: strict mode violation')):
            self.assertIsNone(acceptance.native_selection_note(scenario,evidence,error))

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript and Chromium')
    def test_browser_evidence_keeps_failures_and_helpers_keep_outcome_checks(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached ARC_TEST_APP_MODULES and ARC_TEST_HARNESS')
        with TemporaryDirectory() as directory:
            out = Path(directory)
            (out / 'node_modules').symlink_to(Path(modules).resolve())
            shutil.copytree(free_scaffold.TEMPLATE / 'frontend/src/lib', out / 'frontend/src/lib')
            entry = out / 'entry.tsx'
            entry.write_text('''import {useState} from 'react';
import {createRoot} from 'react-dom/client';
import {ChoiceField} from './frontend/src/lib/choice';
const mode=document.getElementById('root')!.dataset.mode;
function App() {
  const [value,setValue]=useState('local');
  const options=mode==='missing' ? [{value:'local',label:'Local'}] :
    [{value:'local',label:'Local'},{value:'rapid',label:'Express'}];
  const save=(next:string)=>{if(mode!=='broken')setValue(next)};
  const field=<ChoiceField aria-label="Delivery" value={value} onValueChange={save} options={options}/>;
  return <><form>{mode==='native' ? <select aria-label="Delivery" value={value} onChange={e=>save(e.target.value)}>
    {options.map(o=><option key={o.value} value={o.value}>{o.label}</option>)}</select> : field}
    {mode==='duplicate' && field}<output>{value==='rapid'?'Express':'Local'}</output></form>
    {mode==='missing' && <div role="listbox" aria-label="Unrelated"><div role="option">Express</div></div>}</>;
}
createRoot(document.getElementById('root')!).render(<App/>);''')
            bundle = out / 'probe.js'
            subprocess.run([str(out / 'node_modules/.bin/esbuild'), str(entry), '--bundle',
                '--platform=browser', '--jsx=automatic', '--outfile=' + str(bundle)], check=True,
                capture_output=True, text=True, timeout=30)
            acceptance.setup(out)
            for name in ('node_modules', 'browsers'):
                (out / '.arcgen/harness' / name).symlink_to(Path(harness).resolve() / name)
            head = "import {test,expect,chooseOptionByLabel} from '../harness/acceptance_fixture.cjs';\n"
            field = "page.getByRole('combobox',{name:'Delivery',exact:true})"
            scenarios, bodies = {}, []
            for mode in ('native', 'popup', 'broken', 'missing', 'duplicate'):
                scenarios[mode] = {'steps':[{'id':'PICK', 'When':'Choose Express from the Delivery combobox.'}]}
                setup = "await page.setContent('<div id=\"root\" data-mode=\"" + mode + "\"></div>');"
                setup += 'await page.addScriptTag({path:' + json.dumps(str(bundle)) + '});'
                bodies.append("test('" + mode + " shipment', async ({page})=>{" + setup
                    + "await test.step('PICK When',async()=>{await " + field + ".selectOption({label:'Express'});});"
                    + "await expect(page.getByRole('status')).toHaveText('Express');});")
            original = head + '\n'.join(bodies)
            portable = original.replace(field+".selectOption({label:'Express'})", "chooseOptionByLabel("+field+",'Express')")
            server = SimpleNamespace(log_tail=lambda:'')
            for name, code, passed in (('native-only', original, {'native'}), ('label-choice', portable, {'native','popup'})):
                with acceptance.on_disk(out, {'choice.spec.ts':code}):
                    result = acceptance._report(out,name,[],server,{},time.monotonic()+60,scenarios=scenarios)
                self.assertEqual({title.split()[0] for title,row in result['tests'].items() if row['passed']},passed)
                if name == 'native-only':
                    row = result['tests']['popup shipment']
                    self.assertFalse(row['passed'])
                    self.assertIn('not a <select>', result['errors'][row['error']])
                    self.assertIn('native-only selectOption', row['path_notes'][0])
                    self.assertNotIn('path_notes', result['tests']['duplicate shipment'])
                else:
                    for sid, reason in [('broken','toHaveText'),('missing','Timeout'),('duplicate','strict mode')]:
                        row = result['tests'][sid+' shipment']
                        self.assertIn(reason.lower(),result['errors'][row['error']].lower())
                        self.assertNotIn('path_notes',row)
