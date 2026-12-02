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
  return <><button onClick={() => show(true)}>Edit shipment</button>{open &&
    <ModalDialog aria-label="Shipment" onClose={() => show(false)}>
      <form onSubmit={e => {e.preventDefault(); save(Array.from(new FormData(e.currentTarget).values()).join('/'));}}>
        <label htmlFor="origin">Origin</label><ChoiceField id="origin" name="origin" options={depots} defaultValue="lake" />
        <ChoiceField aria-label="Destination" name="dest" options={depots} defaultValue="lake" />
        <ChoiceField aria-label="Carrier" name="carrier" defaultValue="post" options={[{value:'',label:'Unassigned'},'post']} />
        <ChoiceField aria-label="Service" name="service" options={['Express','Local']} required placeholder="Choose service" />
        <button>Save</button><button type="reset">Reset</button><output>{saved}</output>
      </form>
    </ModalDialog>}</>;
}"""
        spec = """import {test,expect,chooseOptionByLabel,expectSelectedLabel} from '../harness/acceptance_fixture.cjs';
test('shipment picker', async ({page}) => {
  await page.goto('/'); await page.getByRole('button',{name:'Edit shipment'}).click();
  const field = name => page.getByRole('combobox',{name,exact:true});
  await chooseOptionByLabel(field('Origin'), 'Fenwick');
  await expectSelectedLabel(field('Destination'), 'Lakeport');
  await field('Destination').click(); await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toBeVisible();
  await expect(field('Destination')).toBeFocused();
  await chooseOptionByLabel(field('Carrier'), 'Unassigned');
  await page.getByRole('button',{name:'Save'}).click();
  await expect(field('Service')).toBeFocused();
  await expect(page.getByRole('status')).toBeEmpty();
  await chooseOptionByLabel(field('Service'), 'Local');
  await page.getByRole('button',{name:'Save'}).click();
  await expect(page.getByRole('status')).toHaveText('fen/lake//Local');
  await page.getByRole('button',{name:'Reset'}).click();
  await expectSelectedLabel(field('Origin'), 'Lakeport');
  await expectSelectedLabel(field('Carrier'), 'post');
});"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            tree = Tree('R', {'R': Requirement('R', 'Shipments', '', None)})
            scaffold.write(out, free_scaffold.spec(tree))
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
