"""Production browser regressions for the shared router and application-owned routes."""

import os
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from arcgen import acceptance, browser_check, checks, free_scaffold, scaffold
from arcgen.requirements import Requirement, Tree
from scripts.dry_scaffold import FREE_FILES


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for browser integration')
class RouterTest(unittest.TestCase):
    def test_navigation_in_the_production_build(self):
        fixtures = Path(__file__).parent / 'fixtures/router'
        tree = Tree('R', {'R': Requirement('R', 'Records', '', None)})
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            scaffold.write(out, free_scaffold.spec(tree))
            if existing := os.getenv('ARC_TEST_APP_MODULES'):
                (out / 'node_modules').symlink_to(Path(existing).resolve(), target_is_directory=True)
            else:
                code, message = checks.npm_install(out, waits=())
                self.assertEqual(code, 0, message)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            suite = acceptance.suite(out)
            suite['starter.spec.ts'] = """import {test,expect} from '../harness/acceptance_fixture.cjs';
test('Public starter renders without identity requests', async ({page}) => {
  const requests: string[] = [];
  page.on('request', req => { if (['xhr','fetch'].includes(req.resourceType())) requests.push(req.url()); });
  await page.goto('/');
  await expect(page.getByRole('heading', {name:'HomePage'})).toBeVisible();
  expect(requests).toEqual([]);
});"""
            result = acceptance.run(out, tree, 'public-starter', timeout=120)
            self.assertEqual((result.get('total'), result['passed']), (1, 1), result)
            del suite['starter.spec.ts']
            for name, source in FREE_FILES.items():
                (out / name).write_text(source)
            shutil.copyfile(fixtures / 'App.tsx', out / 'frontend/src/App.tsx')
            shutil.copyfile(fixtures / 'DialogExample.tsx', out / 'frontend/src/DialogExample.tsx')
            shutil.copyfile(fixtures / 'QueryExample.tsx', out / 'frontend/src/QueryExample.tsx')
            (out / 'frontend/public').mkdir(exist_ok=True)
            (out / 'frontend/public/report.txt').write_text('Reference: sample\n')
            types = checks.typecheck(out)
            self.assertFalse(types, types)
            for name in ('navigation.spec.ts', 'session.spec.ts', 'boundaries.spec.ts', 'query.spec.ts', 'encoded.spec.ts'):
                suite[name] = (fixtures / name).read_text()
            result = acceptance.run(out, tree, 'router', timeout=120)
            self.assertEqual((result.get('total'), result['passed']), (21, 21), result)
