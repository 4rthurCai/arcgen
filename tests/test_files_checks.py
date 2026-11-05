"""Guard model writes and attribute deterministic compiler diagnostics."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import checks, codegen, files, pipeline
from scripts.dry_scaffold import SAMPLE_SPEC


class FilesTest(unittest.TestCase):
    def test_fenced_bodies_and_roundtrip(self):
        parsed = files.parse_blocks('=== FILE: ./src/example.ts\n```typescript\nexport const n = 1;\n```\n=== END FILE')
        self.assertEqual(parsed, {'src/example.ts': 'export const n = 1;\n'})
        self.assertEqual(files.parse_blocks(files.format_blocks(parsed)), parsed)

    def test_no_blocks_and_unowned_paths_rejected(self):
        with self.assertRaisesRegex(ValueError, 'No .* blocks'):
            files.parse_blocks('plain text')
        with self.assertRaisesRegex(ValueError, 'not yours'):
            files.checked_parse(lambda path: path == 'allowed.ts')('=== FILE: other.ts\nx\n=== END FILE')

    def test_unsafe_paths_cannot_be_normalized_into_allowed_paths(self):
        module = deepcopy(SAMPLE_SPEC['modules'][1])
        for path in ('/backend/src/routes/accounts.ts', '../backend/src/routes/accounts.ts',
                     'frontend/src/components/accounts/../../App.tsx',
                     'frontend/src/components/accounts/../../../backend.ts', 'a\\..\\secret'):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'Unsafe file path'):
                codegen._parser(module, required=False)(f'=== FILE: {path}\nattack\n=== END FILE')

    def test_write_refuses_outside_root_including_symlinks(self):
        with TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / 'output'
            root.mkdir()
            (root / 'escape').symlink_to(base, target_is_directory=True)
            for path in ('../escaped.txt', str(base / 'absolute.txt'), 'escape/linked.txt', '.'):
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'outside the output'):
                    files.write(root, {path: 'bad'})
            files.write(root, {'nested/ok.txt': 'good'})
            self.assertEqual((root / 'nested/ok.txt').read_text(), 'good')
            self.assertFalse((base / 'escaped.txt').exists())


class ChecksTest(unittest.TestCase):
    def test_tsc_line_parser(self):
        match = checks.TSC_LINE.match("frontend/src/App.tsx(12,9): error TS2305: Module has no exported member 'HomePage'.")
        self.assertEqual(match.groupdict(), {'path': 'frontend/src/App.tsx', 'line': '12', 'col': '9',
            'code': 'TS2305', 'message': "Module has no exported member 'HomePage'."})
        self.assertIsNone(checks.TSC_LINE.match('npm ERR! build failed'))

    def test_typecheck_groups_file_and_global_errors(self):
        with patch.object(checks, 'run', side_effect=[(1, 'backend/src/routes/accounts.ts(4,2): error TS2322: bad type\n'),
                                                     (1, 'error TS18003: No inputs found\n')]):
            result = checks.typecheck(Path('/sample'))
        self.assertEqual(result, {'backend/src/routes/accounts.ts': ['backend/src/routes/accounts.ts:4:2 TS2322 bad type'],
                                  '': ['error TS18003: No inputs found']})

    def test_attribute_uses_owner_and_compiler_component_mentions(self):
        errors = {'backend/src/routes/accounts.ts': ['route failed'],
                  'frontend/src/components/accounts/Form.tsx': ['form failed'],
                  'frontend/src/App.tsx': ['HomePage has no default export'],
                  'frontend/src/main.tsx': ['unattributed failure']}
        self.assertEqual(pipeline._attribute(SAMPLE_SPEC, errors),
                         {'accounts': ['route failed', 'form failed'], 'home': ['HomePage has no default export']})
