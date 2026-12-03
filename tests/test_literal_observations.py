"""Ordinary text locators do not inherit punctuation from another source literal."""

import os
import unittest

from arcgen import source_copy
from arcgen.requirements import Requirement, Tree
from test_observation_preservation import ObservationPreservationTest


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript and Chromium')
class LiteralObservationTest(unittest.TestCase):
    run_draft = ObservationPreservationTest.run_draft

    def test_bare_exact_and_broad_text_keep_their_observation_sets(self):
        source = ('The status badge displays "[E42]". In the compact view bare E42 must not '
            'be displayed. In the explanatory view paragraphs can contain E42 with surrounding '
            'words; inspect those paragraphs separately from the badge.')
        entries = source_copy.catalog(Tree('R', {'R': Requirement('R', 'Saved records', source, None)}))
        cid, = [key for key, value in entries.items() if value['name'] == '[E42]']
        self.assertNotIn('E42', [value['name'] for value in entries.values()])
        cases = {
            'EXACT_CLEAN': ("getByText('E42', {exact:true})", 0, '', True),
            'EXACT_BARE': ("getByText('E42', {exact:true})", 0, '<p>E42</p>', False),
            'BROAD_DEFAULT': ("getByText('E42')", 1, '<p>Code E42 pending</p>', True),
            'BROAD_FALSE': ("getByText('E42', {exact:false})", 1, '<p>Code E42 pending</p>', True),
            'BROAD_TWO': ("getByText('E42')", 2, '<p>Code E42 pending</p><p>E42 needs review</p>', True),
            'BROAD_EXTRA': ("getByText('E42')", 1, '<p>Code E42 pending</p><p>E42 needs review</p>', False),
        }
        scenarios, declarations, pages = [], [], {}
        for sid, (call, count, content, _) in cases.items():
            scenarios.append({'id': sid, 'steps': [{'id': 'STEP-' + sid,
                'Given': 'The badge shows [E42] and the designated view is ready.',
                'When': 'Inspect the paragraph collection.',
                'Then': ('Bare E42 is absent; the [E42] badge remains visible.' if sid.startswith('EXACT') else
                    f'{count} paragraphs contain E42 with surrounding words; the [E42] badge remains visible.')}]})
            declarations.append(f"""test('{sid} checks specified text', async ({{page}}) => {{
  await test.step('STEP-{sid} Then', async () => {{
    await expect(page.getByText(sourceText('{cid}'), {{exact:true}})).toBeVisible();
    const paragraphs = page.getByRole('main');
    await expect(paragraphs.{call}).toHaveCount({count});
  }});
}});
""")
            pages[sid] = '<aside><p>[E42]</p></aside><main>' + content + '</main>'
        emitted, result = self.run_draft(source, scenarios, ''.join(declarations), pages)
        passed = {name.split()[0] for name, row in result['tests'].items() if row['passed']}
        self.assertEqual(passed, {sid for sid, (_, _, _, ok) in cases.items() if ok}, result)
        for title, row in result['tests'].items():
            if not row['passed']:
                self.assertEqual(row['failed_operation']['operation'], 'toHaveCount', row)
        for call, _, _, _ in cases.values():
            self.assertIn('paragraphs.' + call, emitted)
        self.assertNotIn('sourceText(', emitted)
        self.assertEqual(emitted.count('getByText("[E42]", {exact:true})'), len(cases))


if __name__ == '__main__':
    unittest.main()
