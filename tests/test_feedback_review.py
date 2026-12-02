"""Page/dialog feedback review follows text and bindings, not ARIA styling."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import free_scaffold


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for Node controls')
class FeedbackReviewTest(unittest.TestCase):
    def setUp(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.app = Path(temporary.name)
        (self.app / 'node_modules').symlink_to(Path(modules).resolve())
        self.pages = self.app / 'frontend/src/pages'
        self.pages.mkdir(parents=True)

    def review(self):
        scanner = Path(__file__).resolve().parents[1] / 'arcgen/jsx_roles.cjs'
        return json.loads(subprocess.check_output(
            ['node', str(scanner), str(self.app), '--review'], text=True, timeout=30))['feedback']

    def test_plain_text_alerts_and_exclusions(self):
        outside = '{notice && <p>{notice}</p>}'
        inside = '{notice && <span>{notice}</span>}'
        modal = '{open && <Overlay aria-label="Edit delivery">BODY</Overlay>}'
        cases = {
            'plain': (outside, modal.replace('BODY', inside), True),
            'mixed': (outside.replace('<p>', '<div role="alert">').replace('</p>', '</div>'),
                      modal.replace('BODY', inside), True),
            'alerts': ('<p role="alert">{notice}</p>',
                       modal.replace('BODY', '<p role="alert">{notice}</p>'), True),
            'unguarded': ('<p>{notice}</p>', modal.replace('BODY', inside), False),
            'record': ('<h2>{notice}</h2>', modal.replace('BODY', '<h2>{notice}</h2>'), False),
            'exclusive': ('{!open && ' + outside[1:-1] + '}', modal.replace('BODY', inside), False),
            'same_page': (outside, inside, False),
            'two_dialogs': (modal.replace('BODY', outside), modal.replace('BODY', inside), False),
            'different': (outside, modal.replace('BODY', inside.replace('notice', 'other')), False),
            'shadow': (outside, '{open && ((notice) => <Overlay>' + inside + '</Overlay>)(other)}', False),
            'unknown_wrapper': (outside, modal.replace('Overlay', 'Popup').replace('BODY', inside), False),
            'hidden': ('<section hidden>' + outside + '</section>', modal.replace('BODY', inside), False),
            'aria_hidden': (outside, modal.replace('BODY', '<div aria-hidden="true">' + inside + '</div>'), False),
            'css_hidden': ('<div className="hidden">' + outside + '</div>', modal.replace('BODY', inside), False),
            'clipped': ('<div className="sr-only">' + outside + '</div>', modal.replace('BODY', inside), True),
            'responsive': ('<div className="hidden md:block">' + outside + '</div>', modal.replace('BODY', inside), True),
            'conditional': ('<div className={other ? "hidden" : "block"}>' + outside + '</div>',
                            modal.replace('BODY', inside), True),
            'overflow': (outside.replace('<p>', '<p className="overflow-hidden">'), modal.replace('BODY', inside), True),
            'control': (outside.replace('<p>', '<button>').replace('</p>', '</button>'), modal.replace('BODY', inside), False),
            'native': (outside, modal.replace('Overlay', 'dialog').replace('BODY', inside), True),
        }
        for name, (page, dialog, expected) in cases.items():
            with self.subTest(name=name):
                probe = self.pages / 'Probe.tsx'
                probe.write_text('import {ModalDialog as Overlay} from "../lib/dialog";\n'
                    'export function Probe({notice, other, open}) { return <main>' + page + dialog + '</main>; }')
                notes = self.review()
                self.assertEqual(len(notes), int(expected), notes)
                if expected:
                    self.assertIn('render {notice}', notes[0])
                    self.assertIn('unless the source explicitly requests both copies', notes[0])
                    self.assertIn('Repeated record values alone are not an error', notes[0])
        # An optional record title can share this structure. Report a review candidate,
        # never claim that the expression is an error or that either copy must be removed.
        probe.write_text('export function Preview({title, open}) { return <main>'
            '{title && <p>{title}</p>}{open && <dialog>{title && <p>{title}</p>}</dialog></main>; }')
        self.assertIn('If this is feedback', self.review()[0])

    def test_exact_browser_feedback_fails_before_correction(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        if not harness:
            self.skipTest('provide cached ARC_TEST_HARNESS')
        shutil.copytree(free_scaffold.TEMPLATE / 'frontend/src/lib', self.app / 'frontend/src/lib')
        page = self.pages / 'Delivery.tsx'
        original = '''
import {useState} from 'react';
import {ModalDialog} from '../lib/dialog';
export default function Delivery() {
  const [open, setOpen] = useState(false);
  const [notice, setNotice] = useState('');
  return <main>
    <button onClick={() => setOpen(true)}>Edit delivery</button>
    {notice && <p>{notice}</p>}
    {open && <ModalDialog aria-label="Edit delivery" onClose={() => setOpen(false)}>
      <form onSubmit={event => {event.preventDefault(); setNotice('Reference is already in use');}}>
        <label>Reference<input defaultValue="Parcel" /></label>
        {notice && <p>{notice}</p>}
        <button>Save delivery</button>
      </form>
    </ModalDialog>}
  </main>;
}
'''
        entry = self.app / 'entry.tsx'
        entry.write_text("import {createRoot} from 'react-dom/client';\n"
            "import Delivery from './frontend/src/pages/Delivery';\n"
            "createRoot(document.getElementById('root')!).render(<Delivery />);")
        script = '''
const {chromium, expect} = require(process.argv[2] + '/node_modules/@playwright/test');
(async () => {
  const browser = await chromium.launch({headless:true});
  try {
    const page = await browser.newPage();
    await page.setContent('<div id="root"></div>');
    await page.addScriptTag({path:process.argv[1]});
    await page.getByRole('button', {name:'Edit delivery', exact:true}).click();
    await page.getByRole('button', {name:'Save delivery', exact:true}).click();
    const text = page.getByText('Reference is already in use', {exact:true});
    await expect(text).toHaveCount(Number(process.argv[3]));
    if (process.argv[3] === '1') await expect(text).toBeVisible();
    else {
      let ambiguous = false;
      try { await expect(text).toBeVisible({timeout:500}); }
      catch (error) { ambiguous = error.message.includes('strict mode violation'); }
      if (!ambiguous) throw new Error('Expected exact feedback ambiguity');
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
'''
        for fixed in (False, True):
            with self.subTest(fixed=fixed):
                page.write_text(original.replace('{notice && <p>', '{!open && notice && <p>', 1) if fixed else original)
                notes = self.review()
                self.assertEqual(len(notes), int(not fixed), notes)
                bundle = self.app / 'probe.js'
                subprocess.run([str(self.app / 'node_modules/.bin/esbuild'), str(entry),
                    '--bundle', '--platform=browser', '--jsx=automatic', '--outfile=' + str(bundle)],
                    cwd=self.app, check=True, capture_output=True, text=True, timeout=30)
                result = subprocess.run(['node', '-e', script, str(bundle), str(Path(harness).resolve()),
                    '1' if fixed else '2'], cwd=self.app, capture_output=True, text=True, timeout=40)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
