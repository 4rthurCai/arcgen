"""Text and live-value assertions observe their authored properties."""

import os
import unittest

from test_observation_preservation import ObservationPreservationTest


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript and Chromium')
class FieldObservationTest(unittest.TestCase):
    run_draft = ObservationPreservationTest.run_draft

    def test_text_value_and_contenteditable_are_distinct_observations(self):
        source = ('The editor has "Memo"(role=textbox). A native textarea has both initial '
            'DOM text and an editable live value. Editing its live value does not replace its '
            'initial DOM text. Each scenario checks the explicitly stated property. '
            'The contenteditable variant holds its text directly in the element.')
        cases = {
            'TEXT_EMPTY': ('', '', ".not.toContainText('DRAFT')", True, False),
            'TEXT_STALE': ('DRAFT', '', ".not.toContainText('DRAFT')", False, False),
            'TEXT_PRESENT': ('DRAFT', 'changed', ".toContainText('DRAFT')", True, False),
            'VALUE_EMPTY': ('DRAFT', '', ".toHaveValue('')", True, False),
            'VALUE_STALE': ('', 'DRAFT', ".toHaveValue('')", False, False),
            'EDITABLE_EMPTY': ('', '', ".not.toContainText('DRAFT')", True, True),
            'EDITABLE_STALE': ('DRAFT', '', ".not.toContainText('DRAFT')", False, True),
        }
        scenarios, declarations, pages = [], [], {}
        for sid, (initial, value, assertion, _, editable) in cases.items():
            outcome = ('The live value is empty.' if sid.startswith('VALUE') else
                'Its DOM text contains DRAFT.' if sid == 'TEXT_PRESENT' else 'Its DOM text does not contain DRAFT.')
            scenarios.append({'id': sid, 'steps': [{'id': 'STEP-' + sid,
                'Given': 'The specified editor is ready.', 'When': 'Inspect the stated property.', 'Then': outcome}]})
            declarations.append(f"""test('{sid} inspects the source property', async ({{page}}) => {{
  await test.step('STEP-{sid} Then', async () => {{
    const field = page.bySource('R:1');
    await expect(field){assertion};
  }});
}});
""")
            pages[sid] = (f'<div role="textbox" aria-label="Memo" contenteditable>{initial}</div>' if editable else
                f'<textarea aria-label="Memo" id="memo">{initial}</textarea>'
                f'<script>document.getElementById("memo").value="{value}";</script>')
        emitted, result = self.run_draft(source, scenarios, ''.join(declarations), pages)
        passed = {name.split()[0] for name, row in result['tests'].items() if row['passed']}
        self.assertEqual(passed, {sid for sid, (_, _, _, ok, _) in cases.items() if ok}, result)
        for title, row in result['tests'].items():
            if not row['passed']:
                matcher = 'toHaveValue' if title.startswith('VALUE') else 'toContainText'
                self.assertEqual(row['failed_operation']['operation'], matcher, row)
        self.assertEqual(emitted.count(".not.toContainText('DRAFT')"), 4)
        self.assertEqual(emitted.count(".toContainText('DRAFT')"), 5)
        self.assertEqual(emitted.count(".toHaveValue('')"), 2)


if __name__ == '__main__':
    unittest.main()
