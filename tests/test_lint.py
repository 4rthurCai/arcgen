"""Label lints catch decorations that break exact getByLabel matching; clean labels pass."""

from pathlib import Path
from tempfile import TemporaryDirectory
import os
import unittest

from arcgen import contract, lint
from arcgen.requirements import Requirement, Tree


def scan(source: str) -> list[str]:
    with TemporaryDirectory() as root:
        page = Path(root) / "frontend/src/pages/FormPage.tsx"
        page.parent.mkdir(parents=True)
        page.write_text(source)
        return [message for messages in lint.label_problems(Path(root)).values() for message in messages]


class LabelLintTest(unittest.TestCase):
    def test_in_place_button_role_and_real_links(self):
        source = """<div>
            <button onClick={() => pick(item)} role = {'link'}>Choose</button>
            <button data-role="link" title={'role="link"'} onClick={choose}>Apply</button>
            <button role="tab">Summary</button><a href="/summary">Summary</a>
        </div>"""
        notes = scan(source)
        self.assertEqual(len(notes), 1, notes)
        self.assertIn('FormPage.tsx:2: <button role="link">', notes[0])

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


class LinkLintTest(unittest.TestCase):
    def test_picker_check_keeps_real_navigation_and_unknown_properties(self):
        control = '<a href="#" onClick={e => { e.preventDefault(); pick(); }}'
        self.assertIn('cancels navigation', lint.picker_link_note(control + '>Item</a>', 'index.tsx'))
        for control in [
            control.replace('href="#"', 'href="#help"'), control.replace('href="#"', 'href={path}'),
            control.replace('href="#"', 'output="#c" data-href="#"'), control + ' {...props}',
            control + ' role="menuitem"', control.replace('e.preventDefault()', "log('e.preventDefault()')"),
        ]:
            self.assertFalse(lint.picker_link_note(control + '>Item</a>', 'index.tsx'))

    def test_widget_roles_and_fragment_navigation_do_not_invent_source_mismatches(self):
        for source in [
            '<div role="menu"><Link role="menuitem" to="/reports">Reports</Link></div>',
            '<div role="menubar"><a role="menuitem" href="/reports">Reports</a></div>',
            '<a role="tab" href="#summary">Summary</a>',
            '<a href="#details">Skip to details</a>',
            '<a href="#">Top</a>',
            '<a href={`#${id}`} onClick={logNavigation}>Jump to section</a>',
        ]:
            with self.subTest(source=source):
                self.assertEqual(scan(source), [])

    def test_cancelled_placeholder_navigation_retains_conditional_review(self):
        source = '<a href="#" onClick={event => {event.preventDefault(); select(value);}}>Choose</a>'
        found = scan(source)
        self.assertEqual(len(found), 1, found)
        self.assertIn('cancels navigation', found[0])
        self.assertIn('For a navigation target, keep the link', found[0])

    def test_plain_links_pass(self):
        self.assertEqual(scan('<Link to="/profile">Personal</Link>\n<a href="/help" role="link">Help</a>'), [])

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for the source parser')
    def test_exact_source_roles_still_detect_an_actual_mismatch(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'node_modules').symlink_to(Path(modules).resolve())
            page = root / 'frontend/src/pages/Reports.tsx'
            page.parent.mkdir(parents=True)
            for tag, destination in [('a', 'href'), ('Link', 'to')]:
                for actual in ['menuitem', 'link']:
                    page.write_text('import {Link} from "../lib/router";\n'
                        f'export function Reports() {{return <{tag} role="{actual}" '
                        f'{destination}="/report">Daily report</{tag}>;}}')
                    self.assertEqual(lint.label_problems(root), {})
                    for declared in ['menuitem', 'link']:
                        with self.subTest(tag=tag, actual=actual, declared=declared):
                            tree = Tree('R', {'R': Requirement('R', 'Reports',
                                f'"Daily report"(role={declared}) opens the report.', None)})
                            result = contract.check(root, {'free': True}, tree)
                            self.assertFalse(result.get('checker_error'), result)
                            self.assertEqual(result['statuses'], {
                                'R:1': 'present' if actual == declared else 'wrong_role'})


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


class InteropLintTest(unittest.TestCase):
    def test_cross_module_primitives_are_rejected(self):
        source = 'new CustomEvent("open"); window.dispatchEvent(event);\nnew MutationObserver(f); document.querySelectorAll("button");'
        messages = lint.interop_problems(source, 'x.tsx')
        self.assertEqual(len(messages), 4)
        self.assertIn('x.tsx:2', messages[-1])

    def test_comments_strings_and_local_listeners_are_allowed(self):
        source = '''// new CustomEvent('example')
        const documentation = "document.querySelector('example')";
        /* MutationObserver */
        document.addEventListener('pointerdown', closeOutside);
        window.addEventListener('keydown', escape);
        window.addEventListener('popstate', update);
        navigate('/?q=test');'''
        self.assertEqual(lint.interop_problems(source, 'x.tsx'), [])

    def test_frontend_helpers_are_checked_but_compiler_router_is_not(self):
        with TemporaryDirectory() as root:
            for relative in ['frontend/src/components/items/events.ts', 'frontend/src/lib/router.tsx']:
                path = Path(root) / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('window.dispatchEvent(event)')
            self.assertEqual(list(lint.interop_files(Path(root))), ['frontend/src/components/items/events.ts'])


class CurrentStateLintTest(unittest.TestCase):
    """aria-current must carry the literal value the source names (Keep: true, StackOverflow: page)."""
    EVIDENCE = [
        {'file': 'Layout.tsx', 'line': 1, 'aria_current': ['page']},
        {'file': 'Layout.tsx', 'line': 2, 'aria_current': ['true', 'false']},
        {'file': 'Layout.tsx', 'line': 3, 'aria_current': ['true']},
        {'file': 'Other.tsx', 'line': 4},
    ]

    def test_page_is_flagged_when_source_says_true(self):
        flagged = lint.current_problems(self.EVIDENCE, ['true'])
        self.assertEqual([m.split(':')[1] for m in flagged['Layout.tsx']], ['1'])

    def test_true_and_booleans_are_flagged_when_source_says_page(self):
        flagged = lint.current_problems(self.EVIDENCE, ['page'])
        self.assertEqual([m.split(':')[1] for m in flagged['Layout.tsx']], ['2', '3'])

    def test_no_source_state_means_no_lint(self):
        self.assertEqual(lint.current_problems(self.EVIDENCE, []), {})
