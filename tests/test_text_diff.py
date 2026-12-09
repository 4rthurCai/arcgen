"""Exact line scripts on arbitrary text, independently checked without a provider."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import codegen, free_scaffold, scaffold
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree

ROOT = Path(__file__).resolve().parents[1]
HELPER = 'backend/src/lib/text-diff.ts'


class TextDiffContractTest(unittest.TestCase):
    def test_public_helper_is_readable_but_not_model_owned_in_both_modes(self):
        tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'Notebook', 'Store entered text.', None)})
        for spec, prompt in [(free_scaffold.spec(tree), codegen.FREE_COMPILER),
                             (scaffold.EMPTY_SPEC, codegen.CONVENTIONS)]:
            with self.subTest(free=bool(spec.get('free'))), TemporaryDirectory() as directory:
                root = Path(directory)
                shutil.copytree(free_scaffold.TEMPLATE, root, dirs_exist_ok=True)
                scaffold.write(root, spec)
                tools = Tools(root, spec, tree, {}, lambda: 1000)
                self.assertEqual(tools.path(HELPER).read_bytes(), (free_scaffold.TEMPLATE / HELPER).read_bytes())
                with self.assertRaisesRegex(ValueError, 'Read-only'):
                    tools.path(HELPER, write=True)
                self.assertEqual(prompt.count('src/lib/text-diff.ts:'), 1)
                if spec.get('free'):
                    result = tools.shell('rm backend/src/lib/text-diff.ts')
                    self.assertIn('Restored compiler-owned files', result)
                    self.assertEqual(tools.path(HELPER).read_bytes(), (free_scaffold.TEMPLATE / HELPER).read_bytes())


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for Node controls')
class TextDiffRuntimeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            raise unittest.SkipTest('provide cached ARC_TEST_APP_MODULES')
        temporary = TemporaryDirectory(prefix='arc-text-diff-')
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        shutil.copytree(free_scaffold.TEMPLATE, cls.root, dirs_exist_ok=True)
        (cls.root / 'node_modules').symlink_to(Path(modules).resolve())
        tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'Notebook', '', None)})
        scaffold.write(cls.root, free_scaffold.spec(tree))
        route = cls.root / 'backend/src/routes/comparison.ts'
        route.write_text('import {diffLines} from "../lib/text-diff.js";\n'
                         'export function compareText(a: string, b: string) { return diffLines(a, b); }\n')
        build = subprocess.run(['node', 'node_modules/typescript/bin/tsc', '-p', 'backend/tsconfig.json'],
                               cwd=cls.root, capture_output=True, text=True, timeout=30)
        if build.returncode:
            raise AssertionError(build.stdout + build.stderr)

    def probe(self, case):
        result = subprocess.run(['node', str(ROOT / 'tests/fixtures/text-diff.mjs'),
                                 str(self.root / 'backend/dist/lib/text-diff.js'), case],
                                cwd=self.root, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        if result.stdout:
            print(result.stdout, end='')

    def test_insert_delete_replace_and_literal_line_endings(self):
        self.probe('examples')

    def test_exhaustive_minimality_and_reconstruction_against_independent_lcs(self):
        self.probe('oracle')

    def test_long_equal_sparse_and_disjoint_inputs(self):
        self.probe('large')

    def test_explicit_resource_failures_never_return_approximate_results(self):
        self.probe('limits')


if __name__ == '__main__':
    unittest.main()
