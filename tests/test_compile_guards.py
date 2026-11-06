"""Mechanical compile guards: lib import depth and per-module rollback of a worse compile repair."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import imports, pipeline


class LibImportTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        for path in ('frontend/src/lib/router.tsx', 'frontend/src/lib/api.ts', 'backend/src/lib/session.ts'):
            (self.out / path).parent.mkdir(parents=True, exist_ok=True)
            (self.out / path).write_text('export {};\n')

    def fix(self, path, body):
        return imports.fix_lib_imports(path, body, self.out)

    def test_wrong_depth_is_corrected_on_both_sides(self):
        self.assertEqual(self.fix('frontend/src/pages/TagPage.tsx',
            'import { Link } from "../../lib/router";\nimport { api } from \'../../lib/api\';'),
            'import { Link } from "../lib/router";\nimport { api } from \'../lib/api\';')
        self.assertEqual(self.fix('frontend/src/components/tags/TagsWidget.tsx', 'import { api } from "../lib/api";'),
            'import { api } from "../../lib/api";')
        self.assertEqual(self.fix('backend/src/routes/comments.ts', 'import { currentUser } from "../../lib/session";'),
            'import { currentUser } from "../lib/session.js";')

    def test_correct_unknown_and_non_lib_imports_are_untouched(self):
        for path, body in [
                ('frontend/src/pages/A.tsx', 'import { api } from "../lib/api.js";'),
                ('frontend/src/pages/A.tsx', 'import X from "../components/a/X";'),
                ('frontend/src/pages/A.tsx', 'import { y } from "../../lib/missing";'),
                ('backend/src/routes/a.ts', 'import { currentUser } from "../lib/session.js";'),
                ('frontend/src/styles.css', '@import "../../lib/api";')]:
            with self.subTest(body=body):
                self.assertEqual(self.fix(path, body), body)


class CompileProgressTest(unittest.TestCase):
    def test_a_repair_that_adds_errors_is_undone(self):
        spec = {'modules': [{'id': 'a', 'pages': [{'route': '/', 'component': 'APage'}]},
                            {'id': 'b', 'pages': [{'route': '/b', 'component': 'BPage'}]}]}
        with TemporaryDirectory() as directory:
            out = Path(directory)
            for path in ('backend/src/routes/a.ts', 'backend/src/routes/b.ts'):
                (out / path).parent.mkdir(parents=True, exist_ok=True)
                (out / path).write_text('v1')

            def repair(spec, tree, descriptions, output, grouped, label):
                (output / 'backend/src/routes/a.ts').write_text('v2')
                (output / 'backend/src/routes/b.ts').write_text('fixed')
                (output / 'frontend/src/components/a').mkdir(parents=True)
                (output / 'frontend/src/components/a/New.tsx').write_text('new')

            rounds = [{'backend/src/routes/a.ts': ['a1', 'a2'], 'backend/src/routes/b.ts': ['b1']},
                      {'backend/src/routes/a.ts': ['a1', 'a2', 'a3']},
                      {'backend/src/routes/a.ts': ['a1', 'a2']}]
            with patch.object(pipeline.checks, 'typecheck', side_effect=rounds), \
                    patch.object(pipeline, '_repair_round', side_effect=repair), \
                    patch.object(pipeline, 'COMPILE_REPAIR_ROUNDS', 1), \
                    patch.object(pipeline, 'remaining', return_value=10_000):
                result = pipeline._compile(spec, None, {}, out)
            self.assertEqual(result['errors_per_round'], [3, 2])
            self.assertEqual(result['restored'], ['round 1: a'])
            self.assertEqual((out / 'backend/src/routes/a.ts').read_text(), 'v1')
            self.assertEqual((out / 'backend/src/routes/b.ts').read_text(), 'fixed')  # b improved: kept
            self.assertFalse((out / 'frontend/src/components/a/New.tsx').exists())


if __name__ == '__main__':
    unittest.main()
