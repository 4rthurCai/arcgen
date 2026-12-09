"""Local generation measurements stop before authoring tests or repairing the app."""

from contextlib import ExitStack, redirect_stdout
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, agent, llm, pipeline
import main


class BuildOnlyTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix='arc-build-only-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.source, self.out = self.root / 'input', self.root / 'app'
        self.source.mkdir()
        (self.source / 'requirements.yaml').write_text(json.dumps({
            'id': 'R', 'name': 'Receipt', 'description': 'Show a Receipt heading.',
            'scenarios': [{'id': 'READ', 'steps': [{'id': 'VIEW', 'When': 'Open /.',
                'Then': 'The Receipt heading is visible.'}]}]}))
        self.addCleanup(acceptance.SUITES.pop, str(self.out), None)
        self.addCleanup(acceptance.REPORTS.pop, str(self.out), None)

    def compile(self, *, build_only=True, broken=False, artifacts=False):
        calls = []
        recorder = SimpleNamespace(directory=self.out / '.arcgen/phase-artifacts/attempt')
        for method in ('pin_source', 'seal', 'finish'):
            setattr(recorder, method, lambda *args, **kwargs: None)
        recorder.capture = lambda *args, **kwargs: calls.append((args, kwargs))
        def build(output, spec, tree, descriptions, remaining, tests):
            (output / 'frontend/src/pages/HomePage.tsx').write_text('export default () => <h1>Receipt</h1>;\n')
            self.assertEqual(tests is None, build_only)
            if tests is not None:
                tests.result()
            return {'reason': 'finished', 'steps': 1, 'web_profile': 'full'}
        with ExitStack() as stack, redirect_stdout(io.StringIO()):
            stack.enter_context(patch.dict(os.environ, {'ARC_KEEP_BUILD': '0'}))
            stack.enter_context(patch.object(pipeline, 'SPEC_STAGE', False))
            stack.enter_context(patch.object(pipeline, 'SINGLE_AGENT', True))
            stack.enter_context(patch.object(pipeline.web_profile, 'early_probe', return_value=False))
            stack.enter_context(patch.object(pipeline.phase_artifacts, 'start', return_value=recorder if artifacts else None))
            stack.enter_context(patch.object(pipeline.log, 'configure'))
            stack.enter_context(patch.object(pipeline.checks, 'npm_install', return_value=(0, '')))
            stack.enter_context(patch.object(pipeline.browser_check, 'install', return_value={'ok': True}))
            stack.enter_context(patch.object(pipeline.vision, 'describe', return_value={}))
            builder = stack.enter_context(patch.object(agent, 'build', side_effect=build))
            author = stack.enter_context(patch.object(acceptance, 'generate', return_value={'listed': 1}))
            own = stack.enter_context(patch.object(acceptance, 'run', return_value={
                'exit': 1, 'passed': 0, 'total': 1, 'tests': {'READ receipt': {'passed': False}}}))
            repair = stack.enter_context(patch.object(agent, 'run', return_value={'after': 1, 'total': 1, 'web_profile': 'full'}))
            stack.enter_context(patch.object(agent, 'Tools', return_value=SimpleNamespace(check=lambda: {})))
            stack.enter_context(patch.object(pipeline, '_build_and_smoke', return_value={
                'build_exit': 1 if broken else 0, 'smoke': {} if broken else {'ok': True}}))
            stack.enter_context(patch.object(llm, '_complete', side_effect=AssertionError('No paid model calls')))
            result = pipeline.run(self.source, self.out, build_only=build_only)
        builder.assert_called_once()
        return result, author, own, repair, calls

    def test_build_output_is_retained_without_author_or_repair_feedback(self):
        # In-process remnants also must not become this generation's saved tests.
        acceptance.suite(self.out)['old.spec.ts'] = 'stale feedback'
        acceptance.REPORTS[str(self.out)] = {'acceptance-old.json': 'stale report'}
        result, author, own, repair, captures = self.compile(artifacts=True)
        self.assertEqual(result['evaluation_stage'], 'build-only')
        self.assertEqual(result['stages']['modules']['reason'], 'finished')
        self.assertEqual(result['stages']['build']['build_exit'], 0)
        for forbidden in (author, own, repair):
            forbidden.assert_not_called()
        self.assertFalse({'acceptance_generation', 'acceptance_initial', 'agent', 'final'} & result['stages'].keys())
        self.assertIn('Receipt', (self.out / 'frontend/src/pages/HomePage.tsx').read_text())
        self.assertEqual(len(captures), 1)
        args, kwargs = captures[0]
        self.assertEqual((args[0], args[4], kwargs['suite_eligible']), ('before-feedback', {}, False))
        self.assertFalse(list((self.out / '.arcgen/e2e').glob('*.spec.ts')))
        self.assertFalse((self.out / '.arcgen/acceptance-old.json').exists())

    def test_a_failed_static_build_still_stays_in_the_build_only_lane(self):
        result, author, own, repair, _ = self.compile(broken=True)
        self.assertEqual(result['stages']['build']['build_exit'], 1)
        self.assertEqual(result['evaluation_stage'], 'build-only')
        for forbidden in (author, own, repair):
            forbidden.assert_not_called()

    def test_default_compilation_still_authors_runs_and_repairs(self):
        result, author, own, repair, _ = self.compile(build_only=False)
        self.assertNotIn('evaluation_stage', result)
        for expected in (author, own, repair):
            expected.assert_called_once()
        self.assertEqual(result['stages']['agent']['after'], 1)
        self.assertEqual(result['stages']['final']['build_exit'], 0)

    def test_incompatible_modes_stop_before_creating_output(self):
        for spec, single, early in ((True, True, False), (False, False, False), (False, True, True)):
            with self.subTest(spec=spec, single=single, early=early), \
                    patch.object(pipeline, 'SPEC_STAGE', spec), patch.object(pipeline, 'SINGLE_AGENT', single), \
                    patch.object(pipeline.web_profile, 'early_probe', return_value=early):
                with self.assertRaisesRegex(ValueError, 'without an acceptance probe'):
                    pipeline.run(self.source, self.out, build_only=True)
                self.assertFalse(self.out.exists())

    def test_existing_app_or_feedback_cannot_be_reused_as_fresh_generation(self):
        for index, relative in enumerate(('frontend/src/Existing.tsx', '.arcgen/acceptance-old.json')):
            output = self.root / f'old-{index}'
            path = output / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('untouched previous evidence')
            with patch.object(pipeline, 'SPEC_STAGE', False), patch.object(pipeline, 'SINGLE_AGENT', True), \
                    patch.object(pipeline.web_profile, 'early_probe', return_value=False), \
                    self.assertRaisesRegex(ValueError, 'fresh output directory'):
                pipeline.run(self.source, output, build_only=True)
            self.assertEqual(path.read_text(), 'untouched previous evidence')

    def test_main_forwards_only_explicit_build_only_selection(self):
        for selected in (False, True):
            with patch.object(pipeline, 'run', return_value={}) as run, redirect_stdout(io.StringIO()):
                self.assertEqual(main.main([str(self.source), '--output-dir', str(self.out)]
                    + (['--build-only'] if selected else [])), 0)
                run.assert_called_once_with(self.source, self.out, **({'build_only': True} if selected else {}))

    def test_failed_local_admission_is_nonzero_and_preserves_the_default_platform_contract(self):
        for selected in (False, True):
            with patch.object(pipeline, 'run', side_effect=ValueError('Output contains a previous report')), \
                    redirect_stdout(io.StringIO()), patch('sys.stderr', io.StringIO()):
                code = main.main([str(self.source), '--output-dir', str(self.out)]
                    + (['--build-only'] if selected else []))
                self.assertEqual(code, 1 if selected else 0)


if __name__ == '__main__':
    unittest.main()
