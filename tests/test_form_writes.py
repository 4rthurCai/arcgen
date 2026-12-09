"""Form normalization preserves literal source through real writers and deployment."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import checks, codegen, files, forms, free_scaffold, scaffold
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree


FIXTURES = Path(__file__).parent / 'fixtures/forms'
PAGE = 'frontend/src/pages/HomePage.tsx'


class FormFallbackTest(unittest.TestCase):
    def test_unavailable_parser_keeps_source_bytes(self):
        source = (FIXTURES / 'HomePage.tsx').read_text()
        with TemporaryDirectory() as temporary:
            self.assertEqual(forms.add_no_validate(PAGE, source, Path(temporary)), source)
            self.assertEqual(forms.add_no_validate(PAGE, source), source)


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached Node and Chromium')
class FormWritesTest(unittest.TestCase):
    def test_writers_and_build_only_fallback_preserve_display_and_control_behavior(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached ARC_TEST_APP_MODULES and ARC_TEST_HARNESS')
        source = (FIXTURES / 'HomePage.tsx').read_text()
        tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'Form source', '', None)})
        spec = free_scaffold.spec(tree)
        for mode in ('before-install', 'tools', 'collector'):
            with self.subTest(mode=mode), TemporaryDirectory(prefix='arc-form-write-') as directory:
                app = Path(directory)
                shutil.copytree(free_scaffold.TEMPLATE, app, dirs_exist_ok=True)
                scaffold.write(app, spec)
                if mode != 'before-install':
                    (app / 'node_modules').symlink_to(Path(modules).resolve())
                if mode == 'collector':
                    module = {'id': 'home', 'pages': [{'component': 'HomePage', 'route': '/'}]}
                    collector = codegen._Collector(spec, module, app, required_paths=[PAGE])
                    self.assertEqual(collector(files.format_blocks({PAGE: source})), [PAGE])
                else:
                    tools = Tools(app, spec, tree, {}, lambda: 1000)
                    self.assertNotIn('does not parse', tools.write_file(PAGE, source))
                written = (app / PAGE).read_text()
                if mode == 'before-install':
                    self.assertEqual(written, source)
                    (app / 'node_modules').symlink_to(Path(modules).resolve())
                else:
                    self.assertEqual(written.split('export default')[0], source.split('export default')[0])
                    self.assertIn('<form noValidate aria-label="Application form"', written)
                    self.assertIn('<input role="textbox" aria-label="Secret"', written)
                if mode == 'before-install':
                    self.assertEqual(checks.typecheck(app), {})
                code, output = checks.build(app)
                self.assertEqual(code, 0, output)
                self.assertEqual((app / PAGE).read_text(), written)
                with checks.Server(app, 'form-source') as server:
                    self.assertTrue(server.start(15), server.log_tail())
                    probe = subprocess.run(['node', str((FIXTURES / 'probe.cjs').resolve()),
                        server.url, str(Path(harness).resolve())], cwd=app,
                        capture_output=True, text=True, timeout=40)
                    self.assertEqual(probe.returncode, 0, probe.stdout + probe.stderr)
