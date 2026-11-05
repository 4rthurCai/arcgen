"""Label lints catch decorations that break exact getByLabel matching; clean labels pass."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arcgen import lint


def scan(source: str) -> list[str]:
    with TemporaryDirectory() as root:
        page = Path(root) / "frontend/src/pages/FormPage.tsx"
        page.parent.mkdir(parents=True)
        page.write_text(source)
        return [message for messages in lint.label_problems(Path(root)).values() for message in messages]


class LabelLintTest(unittest.TestCase):
    def test_hidden_marker_and_colon_inside_label_are_flagged(self):
        flagged = scan('<label htmlFor="p"><span aria-hidden="true">* </span>{label}<span aria-hidden="true">:</span></label>')
        self.assertEqual(len(flagged), 1)
        self.assertIn("FormPage.tsx:1", flagged[0])

    def test_literal_colon_and_string_expression_marker_are_flagged(self):
        self.assertEqual(len(scan('<label htmlFor="n">Name:</label>')), 1)
        self.assertEqual(len(scan('<label htmlFor="n">{"*"} Name</label>')), 1)
        self.assertEqual(len(scan('<div role="radiogroup" aria-label="Gender:">x</div>')), 1)

    def test_clean_labels_and_sibling_markers_pass(self):
        source = ('<div><label htmlFor="n">{label}</label><span aria-hidden="true">*</span></div>\n'
            '<label className="row"><input type="radio" /> Male</label>\n'
            '<div role="radiogroup" aria-label="Gender">x</div>')
        self.assertEqual(scan(source), [])


if __name__ == "__main__":
    unittest.main()
