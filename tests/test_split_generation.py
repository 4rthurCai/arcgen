from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from arcgen import codegen, files, llm, module_budget, spec
from arcgen.requirements import Requirement, Tree


def fixture(count):
    ids = [f'R{n}' for n in range(count)]
    tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'App', '', None, children=ids),
        **{rid: Requirement(rid, 'Feature', '', 'ROOT') for rid in ids}})
    module = {'id': 'items', 'requirements': ids, 'pages': [{'component': 'ItemsPage', 'route': '/'}]}
    return tree, {'modules': [module]}, module


class ModuleBudgetTest(unittest.TestCase):
    def test_six_leaf_limit_counts_parent_descendants(self):
        tree, _, module = fixture(7)
        module['requirements'] = ['ROOT']
        self.assertEqual(len(module_budget.leaves(tree, module)), 7)
        self.assertTrue(module_budget.problems(tree, module))
        module['cohesive_surface'] = 'One item card and its editor/actions must remain together'
        self.assertEqual(module_budget.problems(tree, module), [])
        self.assertTrue(module_budget.needs_split(tree, module))
        tree, _, module = fixture(13)
        module['cohesive_surface'] = 'One surface'
        self.assertTrue(module_budget.problems(tree, module))

    def test_large_checklist_splits_even_with_few_requirements(self):
        tree, _, module = fixture(1)
        tree.nodes['R0'].text = ' '.join(f'"Action {n}"(role=button)' for n in range(24))
        self.assertTrue(module_budget.needs_split(tree, module))


class SplitGenerationTest(unittest.TestCase):
    def run_generation(self, count, failures=0):
        tree, value, module = fixture(count)
        calls = []
        def fake(system, user, label, parse, **options):
            calls.append((label, user, options))
            if len(calls) <= failures:
                raise llm.CapacityError('proxy 502')
            return parse(files.format_blocks({p: f'// saved {p}\nexport default function Content() {{ return null; }}'
                for p in parse.missing()}))
        with TemporaryDirectory() as directory, patch.object(llm, 'ask_text', side_effect=fake):
            output = Path(directory)
            result = codegen.generate_module(value, module, tree, {}, output)
            self.assertTrue(set(spec.module_files(module)) <= set(result))
            self.assertEqual(codegen.generate_module(value, module, tree, {}, output), result)
        return calls

    def test_large_module_components_precede_entries_and_supply_real_context(self):
        calls = self.run_generation(7)
        self.assertEqual(len(calls), 2)
        self.assertIn('components', calls[0][0])
        self.assertIn('entries', calls[1][0])
        self.assertIn('saved frontend/src/components/items/ItemsPageContent.tsx', calls[1][1])
        self.assertEqual([c[2]['max_tokens'] for c in calls], [32000, 32000])

    def test_proxy_failure_switches_to_different_scopes(self):
        calls = self.run_generation(1, failures=1)
        self.assertEqual(len(calls), 3)
        self.assertIn('full', calls[0][0])
        self.assertIn('components', calls[1][0])
        self.assertIn('entries', calls[2][0])
        self.assertEqual(len({c[1] for c in calls}), 3)

    def test_failed_single_file_scope_is_not_retried_by_pipeline(self):
        tree, value, module = fixture(1)
        with TemporaryDirectory() as directory, patch.object(llm, 'ask_text', side_effect=llm.CapacityError('timeout')) as call:
            for _ in range(2):
                with self.assertRaises(llm.CapacityError):
                    codegen.generate_module(value, module, tree, {}, Path(directory))
            self.assertEqual(call.call_count, 3)  # full, components, smaller single component

    def test_components_phase_cannot_write_the_route(self):
        tree, value, module = fixture(1)
        with TemporaryDirectory() as directory:
            collector = codegen._Collector(value, module, Path(directory), required_paths=[], components_only=True)
            with self.assertRaises(ValueError):
                collector(files.format_blocks({'backend/src/routes/items.ts': 'not allowed yet'}))
            self.assertFalse((Path(directory) / 'backend/src/routes/items.ts').exists())

    def test_repair_rejects_event_hack_before_overwriting_working_file(self):
        tree, value, module = fixture(1)
        relative = 'frontend/src/pages/ItemsPage.tsx'
        with TemporaryDirectory() as directory:
            output = Path(directory)
            files.write(output, {relative: '// previous working content'})
            collector = codegen._Collector(value, module, output, required=False)
            with self.assertRaisesRegex(ValueError, 'forbidden cross-module primitive'):
                collector(files.format_blocks({relative: 'window.dispatchEvent(new CustomEvent("open"))'}))
            self.assertEqual((output / relative).read_text(), '// previous working content')

    def test_repair_capacity_failure_shrinks_to_individual_files(self):
        tree, value, module = fixture(1)
        calls = []
        def fake(system, user, label, parse, **options):
            calls.append((user, options))
            if len(calls) == 1:
                raise llm.CapacityError('proxy 502')
            return parse(files.format_blocks({p: '// fixed' for p in parse.allowed_paths}))
        with TemporaryDirectory() as directory, patch.object(llm, 'ask_text', side_effect=fake):
            result = codegen.repair_module(value, module, tree, {}, Path(directory), 'fix errors', 'repair')
        self.assertEqual(set(result), set(spec.module_files(module)))
        self.assertEqual([c[1]['max_tokens'] for c in calls], [None, 16000, 16000])
