"""Real-browser measurement controls, not evidence of model authoring quality."""

import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import llm
from scripts import disjoint_edit_probe as probe


HEADER = """import {test,expect,withFreshSession} from '../harness/acceptance_fixture.cjs';
async function open(page) {
 await page.goto('/');await page.getByRole('link',{name:'Open parcel',exact:true}).click();
}
async function edit(page,field,value) {
 await page.getByRole('button',{name:'Edit '+field.toLowerCase(),exact:true}).click();
 await page.getByRole('textbox',{name:field,exact:true}).fill(value);
}
async function saved(page) {await expect(page.getByRole('status')).toHaveText('Saved');}
async function values(page,name,memo) {
 await expect(page.getByRole('region',{name:'Saved values',exact:true}).getByRole('paragraph'))
  .toHaveText(['Name: '+name,'Memo: '+memo],{useInnerText:true});
}
"""
STRONG = HEADER + r"""test('EDIT independent drafts',async({page})=>{
 await withFreshSession(page,async(second)=>{
  await test.step('OPEN',async()=>{
   await open(page);await edit(page,'Name','Parcel R2');
   await open(second);await edit(second,'Memo','Bay H2');
   await second.getByRole('button',{name:'Save',exact:true}).click();await saved(second);
   await values(second,'Parcel R1','Bay H2');
  });
  await test.step('SAVE',async()=>{
   await page.getByRole('button',{name:'Save',exact:true}).click();
   const conflict=page.getByRole('alert').filter({hasText:/^Conflict: reload to retry\.$/});
   await expect(page.getByRole('status').filter({hasText:/^Saved$/}).or(conflict)).toBeVisible();
   if(await conflict.isVisible()) {
    await expect(page.getByRole('textbox',{name:'Name',exact:true})).toHaveValue('Parcel R2');
    await second.reload();await values(second,'Parcel R1','Bay H2');
    await page.reload();await edit(page,'Name','Parcel R2');
    await page.getByRole('button',{name:'Save',exact:true}).click();
   }
   await saved(page);
  });
  await test.step('READBACK',async()=>{
   await page.reload();await values(page,'Parcel R2','Bay H2');
   await open(second);await values(second,'Parcel R2','Bay H2');
  });
 });
});
"""
# A deliberately incomplete sequential control: it cannot exercise an older draft.
SEQUENTIAL = HEADER + """test('EDIT sequential saves',async({page})=>{
 await test.step('OPEN',async()=>{
  await open(page);await edit(page,'Memo','Bay H2');
  await page.getByRole('button',{name:'Save',exact:true}).click();await saved(page);
  await values(page,'Parcel R1','Bay H2');
 });
 await test.step('SAVE',async()=>{
  await edit(page,'Name','Parcel R2');
  await page.getByRole('button',{name:'Save',exact:true}).click();await saved(page);
 });
 await test.step('READBACK',async()=>{
  await page.reload();await values(page,'Parcel R2','Bay H2');
 });
});
"""


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached Chromium')
class DisjointEditProbeTest(unittest.TestCase):
    def setUp(self):
        self.harness = os.getenv('ARC_TEST_HARNESS')
        self.modules = os.getenv('ARC_TEST_APP_MODULES')
        if not self.harness or not self.modules:
            self.skipTest('Provide cached harness and TypeScript')
        guard = patch.object(llm, '_complete', side_effect=AssertionError('No model call'))
        guard.start()
        self.addCleanup(guard.stop)

    def test_independent_drafts_find_loss_missed_by_sequential_saves(self):
        weak = probe.replay(SEQUENTIAL, self.harness, self.modules)
        self.assertTrue(weak['correct_variants_pass'], weak)
        self.assertIs(weak['controls']['stale-record']['passed'], True, weak)
        self.assertIs(weak['controls']['status-only']['passed'], False, weak)
        strong = probe.replay(STRONG, self.harness, self.modules)
        self.assertTrue(strong['control_outcomes_matched'], strong)
        self.assertEqual(strong['failures_in_readback'], list(probe.MODES[2:]))
        for mode in probe.MODES:
            self.assertTrue(strong['controls'][mode]['complete'])
            self.assertEqual(strong['controls'][mode]['server_sha256'], weak['controls'][mode]['server_sha256'])
        for mode in probe.MODES[2:]:
            failure = strong['controls'][mode]['failure']
            self.assertEqual(failure['operation'], 'toHaveText')
            self.assertIn('Saved values', failure['target'])
        self.assertEqual(strong['source_sha256'], weak['source_sha256'])


class DisjointEditProbeCLITest(unittest.TestCase):
    def test_cli_keeps_frozen_bytes_and_refuses_existing_evidence(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            draft, report = root / 'draft.ts', root / 'result.json'
            original = b'// frozen\r\n// draft\r\n'
            draft.write_bytes(original)
            result = dict(draft_sha256=probe.sha(original.decode()), correct_variants_pass=True,
                          control_outcomes_matched=True, failures_in_readback=[], assertion_review_required=True)
            args = ['probe', '--draft', str(draft), '--harness', folder, '--modules', folder, '--report', str(report)]
            with patch.object(probe, 'replay', return_value=result) as replay, patch('sys.argv', args):
                with redirect_stdout(io.StringIO()):
                    probe.main()
                self.assertEqual(replay.call_args.args[0].encode(), original)
                self.assertEqual(draft.read_bytes(), original)
                self.assertEqual(json.loads(report.read_text()), result)
                replay.reset_mock()
                with patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit):
                    probe.main()
                replay.assert_not_called()


if __name__ == '__main__':
    unittest.main()
