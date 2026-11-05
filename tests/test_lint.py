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


class ListEntryLintTest(unittest.TestCase):
    def test_entry_mixing_name_and_description_is_flagged(self):
        source = ('{shelves.map((shelf) => (\n<li key={shelf.id}>\n'
            '<button type="button" onClick={() => navigate(`/shelves/${shelf.id}`)}>\n'
            '<span>{shelf.name}</span>\n{shelf.description && (<span>{shelf.description}</span>)}\n'
            '</button>\n</li>))}')
        self.assertEqual(len(lint.list_entry_problems(source, 'x.tsx')), 1)

    def test_name_only_entries_and_aria_label_pass(self):
        only_name = ('{books.map((book) => (\n<li key={book.id}>\n'
            '<button type="button" onClick={() => navigate(`/books/${book.id}`)}>{book.name}</button>\n'
            '{book.description ? <p>{book.description}</p> : null}\n</li>))}')
        labelled = ('{books.map((book) => (<Link to={`/books/${book.id}`} aria-label={book.name}>'
            '<b>{book.name}</b> {book.count}</Link>))}')
        self.assertEqual(lint.list_entry_problems(only_name, 'y.tsx'), [])
        self.assertEqual(lint.list_entry_problems(labelled, 'z.tsx'), [])

    def test_controls_outside_lists_are_not_entries(self):
        self.assertEqual(lint.list_entry_problems('<button onClick={() => go()}>Delete {item.name}</button>', 'w.tsx'), [])
