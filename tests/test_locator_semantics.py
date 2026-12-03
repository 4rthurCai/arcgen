"""Ordinary authored locators keep Playwright's matching semantics."""

import os
import unittest

from test_observation_preservation import ObservationPreservationTest


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript and Chromium')
class LocatorSemanticsTest(unittest.TestCase):
    run_draft = ObservationPreservationTest.run_draft

    def test_absence_keeps_regex_substring_case_and_exact_filters(self):
        source = ('Pending offers "Archive"(role=button). Archived offers no button whose name '
            'contains Archive, regardless of case or surrounding words. In the exact-control '
            'view, only a button whose full case-sensitive name is Archive is prohibited.')
        cases = {
            'CLEAR': ("name:/Archive/i", '', True),
            'REGEX': ("name:/Archive/i", '<button>archive selected</button>', False),
            'STRING': ("name:\'Archive\'", '<button>Archive selected</button>', False),
            'CASE': ("name:\'Archive\'", '<button>archive selected</button>', False),
            'FALSE': ("name:\'Archive\',exact:false", '<button>Archive selected</button>', False),
            'EXACT_OTHER': ("name:\'Archive\',exact:true", '<button>archive selected</button>', True),
            'EXACT_PRESENT': ("name:\'Archive\',exact:true", '<button>Archive</button>', False),
        }
        scenarios, declarations, pages = [], [], {}
        for sid, (options, page, _) in cases.items():
            scenarios.append({'id': sid, 'steps': [{'id': 'STEP-' + sid,
                'Given': 'The destination view has loaded.', 'When': 'Inspect its available actions.',
                'Then': ('No button has exactly the case-sensitive name Archive.' if sid.startswith('EXACT')
                    else 'No button name contains Archive, regardless of case or surrounding words.')}]})
            declarations.append(f"""test('{sid} checks prohibited actions', async ({{page}}) => {{
  await test.step('STEP-{sid} Then', async () => {{
    const prohibited = page.getByRole('button', {{{options}}});
    await expect(prohibited).toHaveCount(0);
  }});
}});
""")
            pages[sid] = '<main>Ready</main>' + page
        emitted, result = self.run_draft(source, scenarios, ''.join(declarations), pages)
        passed = {name.split()[0] for name, row in result['tests'].items() if row['passed']}
        self.assertEqual(passed, {sid for sid, (_, _, ok) in cases.items() if ok}, result)
        for title, row in result['tests'].items():
            if not row['passed']:
                self.assertEqual(row['failed_operation']['operation'], 'toHaveCount', row)
        for options, _, _ in cases.values():
            self.assertIn("getByRole('button', {" + options + "})", emitted)


if __name__ == '__main__':
    unittest.main()
