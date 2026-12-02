import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time
import unittest

from arcgen import acceptance, browser_check, checks, free_scaffold, scaffold
from arcgen.requirements import Requirement, Tree


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses Chromium and the generated application')
class ChoiceFieldTest(unittest.TestCase):
    def test_scoped_popup_form_values_and_dialog_dismissal(self):
        page = """import {useState} from 'react';
import {ChoiceField} from '../lib/choice';
import {ModalDialog} from '../lib/dialog';
const depots = [{value:'fen',label:'Fenwick'}, {value:'fel',label:'Felixstowe'}, {value:'lake',label:'Lakeport'}];
export default function HomePage() {
  const [open, show] = useState(false), [saved, save] = useState('');
  const [allowNone, clearable] = useState(true), [held, hold] = useState(false);
  const [loaded, load] = useState(false), [mandatory, requireCarrier] = useState(false);
  const [keep, cancelReset] = useState(false), [reference, saveReference] = useState('');
  return <><button onClick={() => show(true)}>Edit shipment</button>{open &&
    <ModalDialog aria-label="Shipment" onClose={() => show(false)}>
      <form noValidate={false} onReset={e => {if (keep) e.preventDefault()}} onSubmit={e => {e.preventDefault(); save(Array.from(new FormData(e.currentTarget).values()).join('/'));}}>
        <label htmlFor="origin">Origin</label><ChoiceField id="origin" name="origin" options={depots} defaultValue="lake" />
        <ChoiceField aria-label="Destination" name="dest" options={depots} defaultValue="lake" />
        <ChoiceField aria-label="Carrier" name="carrier" defaultValue="post" native={mandatory} required={mandatory} placeholder="Select carrier"
          options={loaded ? [...(allowNone ? [{value:'',label:'Unassigned'}] : []), {value:':',label:'Courier'}, 'post'] : []} />
        <button type="button" onClick={() => load(true)}>Load carriers</button>
        <button type="button" onClick={() => requireCarrier(value => !value)}>Toggle required</button>
        <button type="button" onClick={() => cancelReset(value => !value)}>Toggle reset lock</button>
        <button type="button" onClick={() => clearable(value => !value)}>Toggle optional carrier</button>
        <ChoiceField aria-label="Insurance" name="insurance" value={held ? 'held' : undefined}
          placeholder="Choose insurance" options={[{value:'held',label:'On hold',disabled:true}, 'insured']} />
        <button type="button" onClick={() => hold(true)}>Hold insurance</button>
        <ChoiceField aria-label="Service" name="service" options={['Express','Local']} native required placeholder="Choose service" />
        <ChoiceField aria-label="Document" name="document" form="dispatch" defaultValue="Draft" options={['Draft','Final']} />
        <button>Save</button><button type="reset">Reset</button><output>{saved}</output>
      </form>
      <form id="dispatch" onReset={e => {if (keep) e.preventDefault()}} onSubmit={e => {
        e.preventDefault(); saveReference(String(new FormData(e.currentTarget).get('document')));
      }}><button>Read document</button><button type="reset">Reset document</button></form>
      <span>{reference}</span>
    </ModalDialog>}</>;
}"""
        spec = """import {test,expect,chooseOptionByLabel,expectSelectedLabel} from '../harness/acceptance_fixture.cjs';
test('shipment picker', async ({page}) => {
  await page.goto('/'); await page.getByRole('button',{name:'Edit shipment'}).click();
  const field = name => page.getByRole('combobox',{name,exact:true});
  await field('Origin').press('ArrowDown');
  await expect(page.getByRole('option',{name:'Lakeport',exact:true})).toBeFocused();
  await page.keyboard.type('fel');
  await expect(page.getByRole('option',{name:'Felixstowe',exact:true})).toBeFocused();
  await page.keyboard.press('Enter');
  await expectSelectedLabel(field('Origin'), 'Felixstowe');
  await expectSelectedLabel(field('Destination'), 'Lakeport');
  await chooseOptionByLabel(field('Origin'), 'Fenwick');
  await expectSelectedLabel(field('Destination'), 'Lakeport');
  await field('Destination').click(); await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toBeVisible();
  await expect(field('Destination')).toBeFocused();
  await page.getByRole('button',{name:'Load carriers'}).click();
  await expectSelectedLabel(field('Carrier'), 'post');
  await field('Carrier').click();
  const clear = page.getByRole('option',{name:'Unassigned',exact:true});
  await expect(clear).toBeVisible(); await clear.click();
  await expectSelectedLabel(field('Carrier'), 'Unassigned');
  await page.getByRole('button',{name:'Save'}).click();
  await expect(field('Service')).toBeFocused();
  await expect(page.getByRole('status')).toBeEmpty();
  await chooseOptionByLabel(field('Service'), 'Local');
  await page.getByRole('button',{name:'Save'}).click();
  await expect(page.getByRole('status')).toHaveText('fen/lake///Local');
  await page.getByRole('button',{name:'Toggle optional carrier'}).click();
  await page.getByRole('button',{name:'Save'}).click();
  await expect(page.getByRole('status')).toHaveText('fen/lake//Local');
  await chooseOptionByLabel(field('Carrier'), 'Courier');
  await page.getByRole('button',{name:'Toggle required'}).click();
  await expect(field('Carrier')).toHaveValue(':');
  await chooseOptionByLabel(field('Carrier'), 'post');
  await page.getByRole('button',{name:'Toggle required'}).click();
  await expectSelectedLabel(field('Carrier'), 'post');
  await chooseOptionByLabel(field('Carrier'), 'Courier');
  await page.getByRole('button',{name:'Toggle reset lock'}).click();
  await page.getByRole('button',{name:'Reset',exact:true}).click();
  await expectSelectedLabel(field('Carrier'), 'Courier');
  await page.getByRole('button',{name:'Toggle reset lock'}).click();
  await page.getByRole('button',{name:'Hold insurance'}).click();
  await page.getByRole('button',{name:'Save'}).click();
  await expect(page.getByRole('status')).toHaveText('fen/lake/:/Local');
  await chooseOptionByLabel(field('Document'), 'Final');
  await page.getByRole('button',{name:'Reset',exact:true}).click();
  await expectSelectedLabel(field('Origin'), 'Lakeport');
  await expectSelectedLabel(field('Carrier'), 'post');
  await expectSelectedLabel(field('Document'), 'Final');
  const readDocument = async () => {
    await page.getByRole('button',{name:'Read document'}).click();
    return page.locator('#dispatch + span').innerText();
  };
  expect(await readDocument()).toBe('Final');
  await page.getByRole('button',{name:'Toggle reset lock'}).click();
  await page.getByRole('button',{name:'Reset document'}).click();
  expect(await readDocument()).toBe('Final');
  await page.getByRole('button',{name:'Toggle reset lock'}).click();
  await page.getByRole('button',{name:'Reset document'}).click();
  await expectSelectedLabel(field('Document'), 'Draft');
  expect(await readDocument()).toBe('Draft');
});"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            tree = Tree('R', {'R': Requirement('R', 'Shipments', '', None)})
            scaffold.write(out, free_scaffold.spec(tree))
            # This control intentionally exercises browser validation, an explicit
            # opt-in under the compiler's application-validation default.
            (out / 'frontend/src/pages/HomePage.tsx').write_text(page)
            code, text = checks.npm_install(out, waits=())
            self.assertEqual(code, 0, text)
            self.assertEqual(checks.typecheck(out), {})
            code, text = checks.build(out)
            self.assertEqual(code, 0, text)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            with checks.Server(out) as server, acceptance.on_disk(out, {'shipment.spec.ts': spec}):
                self.assertTrue(server.start(), server.log_tail())
                result = acceptance._report(out, 'shipment', [], server, {'ARC_TEST_URL':server.url}, time.monotonic() + 45)
            self.assertEqual((result['passed'], result['total']), (1, 1), result)
