"""Shared-library path repair must not change data or the identity of a business module."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import codegen, files, free_scaffold, imports
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree


class ImportFallbackTest(unittest.TestCase):
    def test_unavailable_parser_leaves_source_for_build_diagnostics(self):
        source = "import {marker} from '../../lib/records'; const text = '<form>example</form>';"
        with TemporaryDirectory() as directory:
            out = Path(directory)
            target = out / 'frontend/src/lib/records.ts'
            target.parent.mkdir(parents=True)
            target.write_text('export const marker = 1;')
            self.assertEqual(imports.fix_lib_imports('frontend/src/pages/A.tsx', source, out), source)


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses the existing TypeScript parser and esbuild')
class ImportPathsTest(unittest.TestCase):
    def setUp(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        temporary = TemporaryDirectory(prefix='arc-import-paths-')
        self.addCleanup(temporary.cleanup)
        self.out = Path(temporary.name)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        for side in ('frontend', 'backend'):
            self.module(f'{side}/src/lib/records.ts', 'Shared record')
            shutil.copyfile(free_scaffold.TEMPLATE / side / 'tsconfig.json', self.out / side / 'tsconfig.json')
        tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'Module source', '', None)})
        self.spec = free_scaffold.spec(tree)
        self.tools = Tools(self.out, self.spec, tree, {}, lambda: 1000)

    def put(self, path, source):
        target = self.out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source)

    def module(self, path, marker):
        self.put(path, 'export function marker() { return ' + json.dumps(marker) + '; }')

    def bundle(self, path):
        bundle = self.out / 'result.cjs'
        result = subprocess.run([str(self.out / 'node_modules/.bin/esbuild'), path, '--bundle',
            '--platform=node', '--format=cjs', '--log-level=error', '--outfile=' + str(bundle)],
            cwd=self.out, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        run = subprocess.run(['node', '-e', 'console.log(JSON.stringify(require(process.argv[1]).default()))',
            str(bundle)], cwd=self.out, capture_output=True, text=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_only_real_specifiers_are_repaired_and_literal_examples_stay_exact(self):
        prefix = '''const unicode = "📦";
// import {marker} from '../../lib/records';
const example = "import {marker} from '../../lib/records';";
const template = `import('../../lib/records')`;
'''
        for source, expected in [
            ("import {marker} from '../../lib/records';", "import {marker} from '../lib/records';"),
            ("export {marker} from '../../lib/records';", "export {marker} from '../lib/records';"),
            ("import type {Row} from '../../lib/records';", "import type {Row} from '../lib/records';"),
            ("import '../../lib/records';", "import '../lib/records';"),
            ("import legacy = require('../../lib/records');", "import legacy = require('../lib/records');"),
            ("const load = () => import('../../lib/records');", "const load = () => import('../lib/records');"),
            ("type Row = import('../../lib/records').Row;", "type Row = import('../lib/records').Row;"),
        ]:
            with self.subTest(source=source):
                fixed = imports.fix_lib_imports('frontend/src/pages/A.tsx', prefix + source, self.out)
                self.assertEqual(fixed, prefix + expected)
                self.assertEqual(imports.fix_lib_imports('frontend/src/pages/A.tsx', fixed, self.out), fixed)
        untouched = r'''
const ordinary = loader.import('../../lib/records');
const legacy = require('../../lib/records');
const dynamic = import(`../../lib/${name}`);
import './feature/lib/records';
import '../../lib/records?raw';
import '../../lib/missing';
import '../../li\u0062/records';
import '../../lib/records.css';
'''
        self.assertEqual(imports.fix_lib_imports('frontend/src/pages/A.tsx', prefix + untouched, self.out), prefix + untouched)
        malformed = prefix + "import {marker} from '../../lib/records'; const view = <form"
        self.assertEqual(imports.fix_lib_imports('frontend/src/pages/A.tsx', malformed, self.out), malformed)

    def test_existing_files_and_directory_modules_keep_their_runtime_identity(self):
        examples = [
            ('frontend/src/pages/A.tsx', '../features/lib/records', 'frontend/src/features/lib/records.ts'),
            ('frontend/src/pages/A.tsx', '../../lib/records.js', 'frontend/lib/records.ts'),
            ('frontend/src/pages/A.tsx', '../../lib/catalog', 'frontend/lib/catalog/index.ts'),
            ('backend/src/routes/a.ts', '../../lib/records.js', 'backend/lib/records.ts'),
            ('backend/src/routes/a.ts', '../../lib/catalog', 'backend/lib/catalog/index.ts'),
        ]
        for index, (page, specifier, target) in enumerate(examples):
            with self.subTest(specifier=specifier, side=page):
                marker = 'Business record ' + str(index)
                self.module(target, marker)
                self.module(page.split('/')[0] + '/src/lib/catalog.ts', 'Shared catalog')
                source = "import {marker} from " + json.dumps(specifier) + ';\n'
                source += "const example = \"import {marker} from '../../lib/records'\";\n"
                source += 'export default function read() { return [marker(), example]; }\n'
                self.tools.write_file(page, source)
                self.assertEqual((self.out / page).read_text(), source)
                self.assertEqual(self.bundle(page), [marker, "import {marker} from '../../lib/records'"])

    def test_later_business_modules_are_not_redirected_by_tools_or_collector(self):
        path = 'frontend/src/features/view/Screen.tsx'
        source = "import {marker} from '../lib/records'; export default function read() { return marker(); }\n"
        self.tools.write_file(path, source)
        self.assertEqual((self.out / path).read_text(), source)
        self.module('frontend/src/features/lib/records.ts', 'Later business record')
        self.assertEqual(self.bundle(path), 'Later business record')
        module = {'id': 'feature', 'pages': []}
        path = 'frontend/src/components/feature/Panel.tsx'
        source = "import {marker} from './lib/records'; export default function read() { return marker(); }\n"
        sibling = 'frontend/src/components/feature/lib/records.ts'
        collector = codegen._Collector(self.spec, module, self.out, required=False)
        collector(files.format_blocks({path: source, sibling: 'export const marker = () => "Same-batch record";\n'}))
        self.assertEqual((self.out / path).read_text(), source)
        self.assertEqual(self.bundle(path), 'Same-batch record')

    def test_static_source_and_paths_outside_the_app_are_not_normalized(self):
        source = "import {marker} from '../lib/records';"
        self.assertEqual(imports.fix_lib_imports('frontend/public/examples/demo.ts', source, self.out), source)
        # An external module may or may not exist; neither state permits app-local substitution.
        with TemporaryDirectory(prefix='arc-external-module-') as directory:
            external = Path(directory) / 'lib/records.ts'
            app = Path(directory) / 'app'
            (app / 'frontend/src/lib').mkdir(parents=True)
            (app / 'frontend/src/lib/records.ts').write_text('export const marker = 1;')
            (app / 'node_modules').symlink_to((self.out / 'node_modules').resolve())
            source = "import {marker} from '../../../../lib/records';"
            for exists in (False, True):
                with self.subTest(exists=exists):
                    if exists:
                        external.parent.mkdir()
                        external.write_text('export const marker = 2;')
                    self.assertEqual(imports.fix_lib_imports('frontend/src/pages/A.tsx', source, app), source)

    def test_standard_out_of_source_depth_error_still_builds_after_writing(self):
        for path, expected in [('frontend/src/pages/A.tsx', '../lib/records'),
                ('backend/src/routes/a.ts', '../lib/records.js')]:
            source = "import {marker} from '../../lib/records'; export default function read() { return marker(); }\n"
            with self.subTest(path=path):
                self.tools.write_file(path, source)
                self.assertIn("from '" + expected + "'", (self.out / path).read_text())
                self.assertEqual(self.bundle(path), 'Shared record')

    def test_configured_module_suffixes_and_declaration_identity_are_preserved(self):
        config_path = self.out / 'frontend/tsconfig.json'
        config = json.loads(config_path.read_text())
        config['compilerOptions']['moduleSuffixes'] = ['.device', '']
        config_path.write_text(json.dumps(config))
        self.module('frontend/lib/records.device.ts', 'Device record')
        source = "import {marker} from '../../lib/records';"
        self.assertEqual(imports.fix_lib_imports('frontend/src/pages/A.tsx', source, self.out), source)
        self.put('frontend/lib/shape.d.ts', 'export interface Row { id: number }')
        self.put('frontend/src/lib/shape.ts', 'export interface Row { label: string }')
        source = "import type {Row} from '../../lib/shape';"
        self.assertEqual(imports.fix_lib_imports('frontend/src/pages/A.tsx', source, self.out), source)
