"""Required business values must not change an in-page choice into native option DOM."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import free_scaffold


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript and Chromium')
class RequiredChoiceTest(unittest.TestCase):
    def test_two_required_popups_preserve_scope_values_and_application_validation(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached ARC_TEST_APP_MODULES and ARC_TEST_HARNESS')
        with TemporaryDirectory() as directory:
            app = Path(directory)
            (app / 'node_modules').symlink_to(Path(modules).resolve())
            shutil.copytree(free_scaffold.TEMPLATE / 'frontend/src/lib', app / 'lib')
            entry = app / 'entry.tsx'
            entry.write_text('''import {useState} from 'react';
import {createRoot} from 'react-dom/client';
import {ChoiceField} from './lib/choice';
const choices=[{value:'rapid',label:'Express'},{value:'local',label:'Local'},
  {value:'closed',label:'Unavailable',disabled:true}];
function Form() {
  const [required,setRequired]=useState(true), [message,setMessage]=useState('');
  const [saved,setSaved]=useState('');
  return <><form noValidate onReset={()=>{setMessage('');setSaved('')}} onSubmit={event=>{
    event.preventDefault(); const data=new FormData(event.currentTarget);
    if(required&&!data.get('primary')) {setMessage('Select a primary service');return;}
    if(!data.get('backup')) {setMessage('Select a backup service');return;}
    setMessage('Saved');setSaved(data.get('primary')+'/'+data.get('backup'));
  }}>
    <ChoiceField aria-label="Primary service" name="primary" required={required} options={choices} placeholder="Select primary"/>
    <ChoiceField aria-label="Backup service" name="backup" required options={choices} placeholder="Select backup"/>
    <button>Save services</button><button type="reset">Reset services</button>
    <button type="button" onClick={()=>setRequired(value=>!value)}>Toggle required</button>
  </form><output aria-label="Validation">{message}</output><output aria-label="Saved values">{saved}</output></>;
}
createRoot(document.getElementById('root')!).render(<Form/>);''')
            bundle = app / 'probe.js'
            subprocess.run([str(app / 'node_modules/.bin/esbuild'), str(entry), '--bundle',
                '--platform=browser', '--jsx=automatic', '--outfile=' + str(bundle)], check=True,
                capture_output=True, text=True, timeout=30)
            script = '''
const {chromium,expect}=require(process.argv[2]+'/node_modules/@playwright/test');
(async()=>{
  const browser=await chromium.launch();
  try {
    const page=await browser.newPage();
    await page.setContent('<div id="root"></div>');await page.addScriptTag({path:process.argv[1]});
    const first=page.getByRole('combobox',{name:'Primary service',exact:true});
    const second=page.getByRole('combobox',{name:'Backup service',exact:true});
    const click=name=>page.getByRole('button',{name,exact:true}).click();
    const status=name=>page.getByRole('status',{name,exact:true});
    // The trigger also contains an aria-hidden arrow; check the visible label itself.
    const label=(field,text)=>expect(field.getByText(text,{exact:true})).toBeVisible();
    for(const field of [first,second]) {
      await expect(field).toHaveJSProperty('tagName','BUTTON');
      await expect(field).toHaveAttribute('aria-required','true');
    }
    await expect(page.getByRole('option',{name:'Express',exact:true})).toHaveCount(0);
    await click('Save services');await expect(status('Validation')).toHaveText('Select a primary service');
    await expect(status('Saved values')).toBeEmpty();
    await first.click();
    await expect(page.getByRole('option',{name:'Express',exact:true})).toHaveCount(1);
    await expect(page.getByRole('option',{name:'Unavailable',exact:true})).toBeDisabled();
    await page.getByRole('option',{name:'Express',exact:true}).click();
    await label(first,'Express');await label(second,'Select backup');
    await click('Save services');await expect(status('Validation')).toHaveText('Select a backup service');
    await expect(status('Saved values')).toBeEmpty();
    await second.press('ArrowDown');
    await expect(page.getByRole('option',{name:'Express',exact:true})).toHaveCount(1);
    await expect(page.getByRole('option',{name:'Express',exact:true})).toBeFocused();
    await page.keyboard.press('End');
    await expect(page.getByRole('option',{name:'Local',exact:true})).toBeFocused();
    await page.keyboard.press('Enter');
    await label(first,'Express');await label(second,'Local');
    await click('Save services');await expect(status('Saved values')).toHaveText('rapid/local');
    await click('Toggle required');
    await expect(first).not.toHaveAttribute('aria-required','true');
    await expect(first).toHaveJSProperty('tagName','BUTTON');await label(first,'Express');
    await click('Toggle required');await expect(first).toHaveAttribute('aria-required','true');
    await click('Reset services');
    await label(first,'Select primary');await label(second,'Select backup');
    await expect(status('Saved values')).toBeEmpty();
    await click('Save services');await expect(status('Validation')).toHaveText('Select a primary service');
    await page.close();
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1});
'''
            result = subprocess.run(['node', '-e', script, str(bundle), str(Path(harness).resolve())],
                capture_output=True, text=True, timeout=40)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
