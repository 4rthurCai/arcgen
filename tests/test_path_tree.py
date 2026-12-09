"""Literal virtual file identity, with independently constructed tree controls."""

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
HELPER = 'backend/src/lib/path-tree.ts'


class PathTreeContractTest(unittest.TestCase):
    def test_helper_is_readable_fixed_and_present_in_both_public_api_references(self):
        tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'Document library', '', None)})
        for spec, prompt in [(free_scaffold.spec(tree), codegen.FREE_COMPILER),
                             (scaffold.EMPTY_SPEC, codegen.CONVENTIONS)]:
            with self.subTest(free=bool(spec.get('free'))), TemporaryDirectory() as directory:
                root = Path(directory)
                shutil.copytree(free_scaffold.TEMPLATE, root, dirs_exist_ok=True)
                scaffold.write(root, spec)
                tools = Tools(root, spec, tree, {}, lambda: 1000)
                original = (free_scaffold.TEMPLATE / HELPER).read_bytes()
                self.assertEqual(tools.path(HELPER).read_bytes(), original)
                with self.assertRaisesRegex(ValueError, 'Read-only'):
                    tools.path(HELPER, write=True)
                self.assertEqual(prompt.count('src/lib/path-tree.ts:'), 1)
                if spec.get('free'):
                    result = tools.shell('rm backend/src/lib/path-tree.ts')
                    self.assertIn('Restored compiler-owned files', result)
                    self.assertEqual(tools.path(HELPER).read_bytes(), original)


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for Node controls')
class PathTreeRuntimeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            raise unittest.SkipTest('provide cached ARC_TEST_APP_MODULES')
        temporary = TemporaryDirectory(prefix='arc-path-tree-')
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        shutil.copytree(free_scaffold.TEMPLATE, cls.root, dirs_exist_ok=True)
        (cls.root / 'node_modules').symlink_to(Path(modules).resolve())
        tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'Document library', '', None)})
        scaffold.write(cls.root, free_scaffold.spec(tree))
        (cls.root / 'backend/src/routes/documents.ts').write_text(
            'import {findFilePathConflict, type FilePathConflict} from "../lib/path-tree.js";\n'
            'export function conflict(path: string, names: Iterable<string>): FilePathConflict | null {\n'
            '  return findFilePathConflict(path, names);\n}\n')
        build = subprocess.run(['node', 'node_modules/typescript/bin/tsc', '-p', 'backend/tsconfig.json'],
                               cwd=cls.root, capture_output=True, text=True, timeout=30)
        if build.returncode:
            raise AssertionError(build.stdout + build.stderr)

    def probe(self, case):
        result = subprocess.run(['node', str(ROOT / 'tests/fixtures/path-tree.mjs'),
                                 str(self.root / 'backend/dist/lib/path-tree.js'), case],
                                cwd=self.root, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        if result.stdout:
            print(result.stdout, end='')

    def test_both_directions_and_literal_names(self):
        self.probe('examples')

    def test_independent_segment_tree_oracle_and_first_match_order(self):
        self.probe('oracle')

    def test_invalid_paths_fail_explicitly_without_normalizing(self):
        self.probe('validation')

    def test_target_namespace_atomic_rejection_and_explicit_edit(self):
        self.probe('database')


if __name__ == '__main__':
    unittest.main()
