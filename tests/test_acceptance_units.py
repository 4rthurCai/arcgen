"""Retain every source scenario when writer labels share filesystem spellings."""

import ast
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_units, browser_check, checks, free_scaffold, llm, requirements


HEADER = "import {test, expect} from '../harness/acceptance_fixture.cjs';\n"


def declaration(sid):
    return (f"test('{sid} reads status', async ({{page}}) => {{\n"
        "  await expect(page.getByRole('status', {name:'Ready', exact:true})).toBeVisible();\n"
        f"}});\n// end-test {sid}\n")


def node(rid, *ids, children=()):
    return {'id': rid, 'name': 'Workspace', 'scenarios': [{'id': sid} for sid in ids],
        'children': list(children)}


class UnitIdentityTest(unittest.TestCase):
    def test_keys_reserve_internal_suffixes_and_preserve_ordinary_names(self):
        source = node('Root', children=[node(rid, str(index)) for index, rid in enumerate(
            ['Ordinary', 'A/B', 'A_B', 'A!unit000002', 'A~1', '.Hidden', '_Hidden', 'K', '\u212a', '\u00c5', '\u212b'])])
        with TemporaryDirectory() as directory:
            out = Path(directory)
            (out / 'requirements.yaml').write_text(json.dumps(source))
            tree = requirements.load(out)
            groups = acceptance.units(tree)
            names = acceptance_units.file_names(tree, groups)
        import unicodedata
        self.assertEqual(len(names), len({unicodedata.normalize('NFC', name.casefold()) for name in names.values()}))
        self.assertEqual(names[('Ordinary', ('Ordinary',))], 'Ordinary')
        self.assertTrue(all(not name.startswith('.') and '~' not in name for name in names.values()))
        self.assertNotIn('!', names[('A!unit000002', ('A!unit000002',))])

    def test_final_coverage_excludes_a_listed_file_lost_before_delivery(self):
        from arcgen.requirements import Requirement, Tree
        tree = Tree('R', {'R': Requirement('R', 'Workspace', '', None, children=['A', 'B']),
            **{rid: Requirement(rid, rid, '', 'R', scenarios=[{'id': rid + '-flow'}]) for rid in ('A', 'B')}})
        def author(system, assignment, label, validate, **options):
            return validate(HEADER + declaration(label.split(':')[1] + '-flow'))
        def listing(out, extra, target, **options):
            file, = (out / '.arcgen/e2e').glob('*.spec.ts')
            title = acceptance.TEST.search(file.read_text())[1] + ' reads status'
            target.write_text(json.dumps({'suites': [{'specs': [{'title': title}]}]}))
            return 0, ''
        with TemporaryDirectory() as directory:
            out = Path(directory)
            def lose_file(function, items, workers):
                results = [function(unit) for unit in items]
                acceptance.suite(out).pop('A.spec.ts')
                return results
            with patch.object(llm, 'ask_text', side_effect=author), \
                    patch.object(acceptance, 'command', side_effect=listing), \
                    patch.object(acceptance, 'parallel_map', side_effect=lose_file):
                report = acceptance.generate(tree, out, SimpleNamespace(result=lambda: {'ok': True}))
            self.assertEqual((report['listed'], report['scenarios'], report['unlisted']), (1, 2, ['A-flow']))
            self.assertEqual([report['groups'][rid]['listed'] for rid in ('A', 'B')], [0, 1])
            acceptance.SUITES.pop(str(out.resolve()), None)


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for real listing')
class AcceptanceUnitTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        shutil.copytree(free_scaffold.TEMPLATE, self.out, dirs_exist_ok=True)
        if modules := os.getenv('ARC_TEST_APP_MODULES'):
            (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        else:
            code, message = checks.npm_install(self.out, waits=())
            self.assertEqual(code, 0, message)
        acceptance.setup(self.out)
        if harness := os.getenv('ARC_TEST_HARNESS'):
            (self.out / '.arcgen/harness/node_modules').symlink_to(Path(harness).resolve() / 'node_modules')
        else:
            self.assertTrue(browser_check.install(self.out)['ok'])
        self.addCleanup(lambda: acceptance.SUITES.pop(str(self.out.resolve()), None))
        self.addCleanup(lambda: acceptance.REPORTS.pop(str(self.out.resolve()), None))

    def tree(self, source):
        (self.out / 'requirements.yaml').write_text(json.dumps(source))
        return requirements.load(self.out)

    def generate(self, tree, *, workers=1, interrupt=False):
        def author(messages, label, **options):
            ids = ast.literal_eval(messages[1]['content'].split('scenario IDs: ')[1].splitlines()[0])
            if interrupt and len(ids) > 1:
                error = llm.CapacityError('interrupted neutral writer')
                error.partial = HEADER + declaration(ids[0]) + f"test('{ids[1]} reads status', async ({{page}}) => {{"
                raise error
            return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(
                content=HEADER + ''.join(declaration(sid) for sid in ids)))
        with patch.object(llm, '_complete', side_effect=author):
            report = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda: {'ok': True}), workers=workers)
        # List the final retained suite together, not just each writer's prior draft.
        with acceptance.on_disk(self.out, acceptance.suite(self.out)):
            target = self.out / 'final-list.json'
            code, message = acceptance.command(self.out, ['--list'], target)
            self.assertEqual(code, 0, message)
            actual = [spec['title'].split(' ', 1)[0] for spec in acceptance.specs(json.loads(target.read_text()))]
        required = [s['id'] for n in tree.nodes.values() for s in n.scenarios]
        self.assertCountEqual(actual, required)
        self.assertEqual(len(actual), len(set(actual)))
        self.assertEqual((report['listed'], report['scenarios']), (len(required), len(required)))
        self.assertNotIn('unlisted', report)
        self.assertNotIn('duplicate_scenarios', report)
        self.assertEqual(sum(group['listed'] for group in report['groups'].values()), len(required))
        self.assertFalse(list((self.out / '.arcgen/e2e').glob('*.spec.ts')))
        self.assertTrue(all('/' not in name and len(name.encode()) < 255 for name in acceptance.suite(self.out)))
        return report, dict(acceptance.suite(self.out))

    def test_distinct_source_ids_keep_both_scenarios_and_parallel_names(self):
        tree = self.tree(node('North/West', 'FIRST', children=[node('North_West', 'SECOND')]))
        sequential, first = self.generate(tree)
        parallel, second = self.generate(tree, workers=2)
        self.assertEqual(first, second)
        self.assertEqual(sequential['groups'], parallel['groups'])
        self.assertEqual(len(first), 2)

    def test_case_and_long_names_remain_distinct(self):
        tree = self.tree(node('Root', children=[node('Board', 'UPPER'), node('board', 'LOWER'),
            node('x' * 260 + 'A', 'LONG-A'), node('x' * 260 + 'B', 'LONG-B')]))
        _, files = self.generate(tree, workers=2)
        self.assertEqual(len(files), 4)
        self.assertEqual(len({name.casefold() for name in files}), 4)

    def test_merged_group_label_cannot_replace_a_real_requirement(self):
        tree = self.tree(node('Root', children=[node('Feature', children=[
            node('A', *('A-' + str(i) for i in range(4))),
            node('B', *('B-' + str(i) for i in range(4))), node('C', 'C-1')]), node('A..B', 'LITERAL')]))
        self.assertEqual([name for name, _ in acceptance.units(tree)].count('A..B'), 2)
        report, files = self.generate(tree, workers=2)
        self.assertEqual(len(report['groups']), 3)
        self.assertEqual(len(files), 3)

    def test_interrupted_owner_and_scenario_splits_keep_all_prefixes(self):
        tree = self.tree(node('Root', children=[node('Feature', children=[
            node('North/West', 'A1', 'A2', 'A3'), node('North_West', 'B1', 'B2', 'B3'),
            node('Tail', 'C1', 'C2', 'C3')])]))
        report, files = self.generate(tree, workers=2, interrupt=True)
        self.assertTrue(any('recovered' in group for group in report['groups'].values()))
        self.assertTrue(any('!cut' in name for name in files))
        self.assertTrue(any('~' in name for name in files))
        by_id = {acceptance.TEST.search(text)[1]: name for name, text in files.items()}
        self.assertLess(by_id['B1'], by_id['B2'])

