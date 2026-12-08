"""No-model controls for exact, isolated snapshots and their pipeline boundaries."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import acceptance, agent, config, free_scaffold, llm, phase_artifacts as artifacts, pipeline, requirements, shell


class PhaseArtifactsTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source, self.output = self.root / 'input', self.root / 'app'
        self.source.mkdir()
        (self.source / 'requirements.yaml').write_text(json.dumps({'id': 'R', 'description': 'Save a draft.'}))
        self.tree = requirements.load(self.source)
        shutil.copytree(pipeline.TEMPLATE, self.output)
        self.app = self.output / 'frontend/src/Draft.tsx'
        self.app.write_bytes(b'const draft = "first";\r\n')
        self.tests = {'draft.spec.ts': 'own test content stays hidden'}
        self.report = {'elapsed': 12, 'usage': {'tokens_by_phase': {'build': {'output': 7}}},
            'stages': {'modules': {'seconds': 8, 'steps': 3, 'timing': {'wall_seconds': 8}}}}
        self.built = {'build_exit': 0, 'smoke': {'ok': True}}
        guard = patch.object(llm, '_complete', side_effect=AssertionError('No model call allowed'))
        guard.start()
        self.addCleanup(guard.stop)

    def capture(self, recorder, label='before-feedback', **options):
        return recorder.capture(label, self.tree, self.report, self.built, self.tests,
                                suite_eligible=options.get('suite_eligible', True))

    def recorder(self):
        recorder = artifacts.Recorder(self.output, self.source)
        recorder.pin_source(self.tree)
        recorder.seal(self.tree)
        return recorder

    def manifest(self, recorder, label='before-feedback'):
        return json.loads((recorder.directory / label / 'manifest.json').read_text())

    def archive(self, recorder, label='before-feedback'):
        with tarfile.open(recorder.directory / label / 'app.tar.gz') as tar:
            self.assertTrue(all(member.isfile() for member in tar))
            return {member.name: (tar.extractfile(member).read(), member.mode) for member in tar}

    def test_disabled_capture_has_no_filesystem_effect(self):
        with patch.dict(os.environ, {'ARC_PHASE_ARTIFACTS': '0'}):
            self.assertIsNone(artifacts.start(self.output, self.source))
        self.assertFalse((self.output / '.arcgen').exists())

    def test_exact_app_bytes_and_modes_exclude_dependencies_private_files_and_databases(self):
        for name in ('.env', 'frontend/public/.env.local', '.arcgen/e2e/draft.spec.ts',
                     'node_modules/example/file.js', 'backend/data/app.db', 'backend/dist/app.js'):
            path = self.output / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('must not enter archive')
        asset = self.output / 'frontend/public/icon.bin'
        asset.write_bytes(bytes(range(256)))
        (self.output / 'deploy.sh').chmod(0o755)
        recorder = self.recorder()
        self.assertEqual(self.capture(recorder)['status'], 'captured')
        captured = self.archive(recorder)
        self.assertEqual(captured['frontend/src/Draft.tsx'][0], self.app.read_bytes())
        self.assertEqual(captured['frontend/public/icon.bin'][0], bytes(range(256)))
        self.assertEqual(captured['deploy.sh'][1], 0o755)
        self.assertIn('backend/src/db/initialize.ts', captured)
        self.assertIn('package-lock.json', captured)
        self.assertEqual(recorder.directory.stat().st_mode & 0o777, 0o700)
        self.assertFalse(any('must not enter archive' in raw.decode(errors='ignore') for raw, _ in captured.values()))
        self.assertFalse(any(b'own test content stays hidden' in raw for raw, _ in captured.values()))
        manifest = self.manifest(recorder)
        self.assertEqual(manifest['app'], artifacts._index(captured))
        self.assertEqual(manifest['measurements']['usage'], self.report['usage'])

    def test_completed_boundaries_are_immutable_and_new_invocations_have_separate_attempts(self):
        first = self.recorder()
        self.capture(first)
        old = (first.directory / 'before-feedback/app.tar.gz').read_bytes()
        self.app.write_text('const draft = "repaired";')
        self.capture(first)
        self.assertEqual((first.directory / 'before-feedback/app.tar.gz').read_bytes(), old)
        self.capture(first, 'after-repair')
        second = self.recorder()
        self.capture(second)
        self.assertNotEqual(first.directory, second.directory)
        self.assertEqual(self.archive(first, 'after-repair'), self.archive(second))
        self.assertNotEqual(self.archive(first), self.archive(second))

    def test_missing_files_links_limits_and_credentials_publish_no_partial_archive(self):
        recorder = self.recorder()
        (self.output / 'package.json').unlink()
        self.assertEqual(self.capture(recorder)['status'], 'unavailable')
        self.assertFalse((recorder.directory / 'before-feedback/app.tar.gz').exists())
        self.assertEqual(self.manifest(recorder)['error_type'], 'FileNotFoundError')
        shutil.copy(pipeline.TEMPLATE / 'package.json', self.output / 'package.json')
        link = self.output / 'frontend/src/external'
        link.symlink_to(self.source, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            artifacts._app(self.output)
        link.unlink()
        with patch.object(artifacts, 'MAX_BYTES', 3), self.assertRaisesRegex(ValueError, 'byte_limit'):
            artifacts._read(self.output, [self.app])
        with patch.object(artifacts, 'MAX_FILES', 0), self.assertRaisesRegex(ValueError, 'file_limit'):
            artifacts._read(self.output, [self.app])
        self.app.write_text('const accidentallyCopied = "unit-key-not-real";')
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'unit-key-not-real'}):
            second = self.recorder()
            self.assertEqual(self.capture(second)['status'], 'unavailable')
        self.assertNotIn('unit-key-not-real', (second.directory / 'before-feedback/manifest.json').read_text())
        self.assertFalse((second.directory / 'before-feedback/app.tar.gz').exists())

    def test_runtime_databases_in_source_are_refused_instead_of_archived_or_silently_dropped(self):
        for name, raw in [('backend/src/local.sqlite', b'database'),
                          ('frontend/public/data.db-wal', b'journal'),
                          ('backend/src/state.data', b'SQLite format 3\x00' + b'data')]:
            with self.subTest(name=name):
                path = self.output / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(raw)
                recorder = self.recorder()
                self.assertEqual(self.capture(recorder)['status'], 'unavailable')
                self.assertEqual(self.manifest(recorder)['error_code'], 'database_in_source_capture')
                path.unlink()

    def test_changed_ingested_source_or_vision_invalidates_provenance(self):
        first = self.recorder()
        requirement = self.source / 'requirements.yaml'
        original = requirement.read_bytes()
        requirement.write_text('{"id":"R","description":"Different source."}')
        self.assertEqual(self.capture(first)['status'], 'unavailable')
        self.assertEqual(self.manifest(first)['error_code'], 'provenance_changed_after_ingestion')
        requirement.write_bytes(original)
        second = self.recorder()
        (self.output / '.arcgen/vision.json').write_text('{"changed":true}')
        self.assertEqual(self.capture(second)['status'], 'unavailable')
        third = artifacts.Recorder(self.output, self.source)
        requirement.write_text('{"id":"R","description":"Changed before parsing."}')
        with self.assertRaisesRegex(artifacts.CaptureError, 'requirements_changed_during_ingestion'):
            third.pin_source(self.tree)
        self.assertEqual(self.capture(third)['status'], 'unavailable')

    def test_image_changes_during_vision_are_detected_before_sealing(self):
        image = self.source / 'board.png'
        image.write_bytes(b'original image bytes')
        self.tree.nodes['R'].images = [{'reference': 'board.png'}]
        recorder = artifacts.Recorder(self.output, self.source)
        recorder.pin_source(self.tree)
        image.write_bytes(b'changed image bytes')
        with self.assertRaisesRegex(artifacts.CaptureError, 'provenance_changed_during_ingestion'):
            recorder.seal(self.tree)
        self.assertEqual(self.capture(recorder)['status'], 'unavailable')

    def test_basis_hashes_track_source_tests_and_effective_settings_without_credentials(self):
        first = artifacts._provenance(self.source, self.tree, self.output, self.tests)
        (self.source / 'requirements.yaml').write_text('{"id":"R","description":"Save another draft."}')
        with patch.object(artifacts.config, 'REASONING', 'high'), patch.dict(os.environ,
                {'OPENAI_API_KEY': 'unit-key-not-real', 'OPENAI_BASE_URL': 'https://example.invalid/private'}):
            second = artifacts._provenance(self.source, self.tree, self.output, {'other.spec.ts': 'different test'})
        for key in ('source', 'own_tests', 'config'):
            self.assertNotEqual(first[key]['sha256'], second[key]['sha256'])
        self.assertEqual(first['compiler'], second['compiler'])
        self.assertNotIn('unit-key-not-real', json.dumps(second))
        self.assertNotIn('example.invalid', json.dumps(second))
        with patch.object(artifacts.config, 'WEB_PROFILE', 'core'), patch.object(artifacts.config, 'SPEC_STAGE', True):
            spec_mode = artifacts._provenance(self.source, self.tree, self.output, self.tests)
        self.assertEqual(spec_mode['config']['values']['REQUESTED_WEB_PROFILE'], 'core')
        self.assertEqual(spec_mode['config']['values']['WEB_PROFILE'], 'full')

    def run_pipeline(self, enabled=True, *, executable=True, interrupt=False, first_exit=0, repair_error=False, early=False,
                     starter_decision=None):
        events = []
        def author(*args, **kwargs):
            acceptance.suite(self.output).clear()
            acceptance.suite(self.output).update(self.tests if executable else {})
            return {'listed': int(executable), 'scenarios': 1}
        def build(*args):
            args[5].result()  # Finalized test basis; no test feedback is used by the builder.
            events.append('build')
            self.app.write_text('first build')
            if interrupt:
                raise KeyboardInterrupt()
            if early:
                captured = args[6]({'trigger': 'build-probe', 'build_step': 3, 'source_revision': 2})
                self.assertEqual(captured['status'], 'captured')
                events.append('early feedback')
                self.app.write_text('completed build')
            return {'steps': 4, 'reason': 'finished', 'starter_decision': starter_decision, **({'early_probe': {'status': 'completed',
                'feedback_enqueued': True, 'feedback_response_received': True}} if early else {})}
        def checks(*args):
            events.append('build check')
            return {'build_exit': first_exit if events.count('build check') == 1 else 0, 'smoke': {'ok': first_exit == 0}}
        def initial(*args, **kwargs):
            events.append('initial feedback')
            if enabled:
                manifests = list((self.output / '.arcgen/phase-artifacts').glob('*/before-feedback/manifest.json'))
                self.assertEqual(len(manifests), 1)
                self.assertEqual(json.loads(manifests[0].read_text())['build_exit'], 0 if early else first_exit)
            return {'passed': 0, 'total': 1, 'tests': {}}
        def repair(*args):
            events.append('repair')
            self.assertEqual(args[6].get('starter_decision'), starter_decision)
            self.app.write_text('selected repaired source')
            if repair_error:
                raise RuntimeError('synthetic repair failure')
            return {'before': 0, 'after': 1, 'steps': 1, 'reason': 'passed', 'restored': True}
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {'ARC_PHASE_ARTIFACTS': '1' if enabled else '0'}))
            stack.enter_context(patch.object(config, 'WEB_PROFILE', 'full-early' if early else 'full'))
            for target, name, values in [
                (pipeline, 'SPEC_STAGE', {'new': False}), (pipeline, 'SINGLE_AGENT', {'new': True}),
                (pipeline.log, 'configure', {}), (pipeline.checks, 'npm_install', {'return_value': (0, '')}),
                (pipeline.browser_check, 'install', {'return_value': {'ok': True}}),
                (pipeline.vision, 'describe', {'return_value': {}}),
                (acceptance, 'generate', {'side_effect': author}), (acceptance, 'run', {'side_effect': initial}),
                (agent, 'build', {'side_effect': build}), (agent, 'run', {'new': repair}),
                (agent.Tools, 'check', {'return_value': {}}),
                (pipeline, '_build_and_smoke', {'side_effect': checks})]:
                stack.enter_context(patch.object(target, name, **values))
            report = pipeline.run(self.source, self.output)
        return report, events

    def test_starter_decision_is_handed_off_but_excluded_from_durable_reports(self):
        decision = 'session-only-source-proof'
        report, _ = self.run_pipeline(enabled=False, starter_decision=decision)
        self.assertNotIn('starter_decision', report['stages']['modules'])
        self.assertNotIn(decision, (self.output / '.arcgen/report.json').read_text())

    def test_early_pipeline_capture_is_not_replaced_by_completed_build_or_repair(self):
        report, events = self.run_pipeline(early=True)
        self.assertEqual(events, ['build', 'early feedback', 'build check', 'initial feedback', 'repair', 'build check'])
        attempt, = (self.output / '.arcgen/phase-artifacts').iterdir()
        before = json.loads((attempt / 'before-feedback/manifest.json').read_text())
        self.assertEqual(before['capture_context'], {'trigger': 'build-probe', 'build_step': 3, 'source_revision': 2})
        self.assertIsNone(before['smoke_ok'])
        self.assertNotIn('modules', before['measurements']['stages'])
        with tarfile.open(attempt / 'before-feedback/app.tar.gz') as tar:
            self.assertEqual(tar.extractfile('frontend/src/Draft.tsx').read(), b'first build')
        self.assertTrue(report['stages']['modules']['early_probe']['feedback_response_received'])

    def test_missing_requested_recorder_skips_probe_and_failed_capture_cannot_be_replaced(self):
        report = pipeline.Report(self.output)
        with patch.dict(os.environ, {'ARC_PHASE_ARTIFACTS': '1'}):
            self.assertEqual(pipeline._probe_capture(report, self.output, self.tree, {}), {'status': 'unavailable'})
        with patch.dict(os.environ, {'ARC_PHASE_ARTIFACTS': '0'}):
            self.assertEqual(pipeline._probe_capture(report, self.output, self.tree, {}), {'status': 'not_requested'})
        recorder = self.recorder()
        package = self.output / 'package.json'
        original = package.read_bytes()
        package.unlink()
        context = {'trigger': 'build-probe', 'build_step': 3, 'source_revision': 2}
        first = recorder.capture('before-feedback', self.tree, self.report, self.built, self.tests,
                                 suite_eligible=True, context=context)
        self.assertEqual(first['status'], 'unavailable')
        package.write_bytes(original)
        self.assertEqual(self.capture(recorder), first)
        self.assertEqual(self.manifest(recorder)['capture_context'], context)
        self.assertFalse((recorder.directory / 'before-feedback/app.tar.gz').exists())

    def test_pipeline_captures_failed_build_before_feedback_and_selected_final_bytes(self):
        report, events = self.run_pipeline(first_exit=1)
        self.assertEqual(events, ['build', 'build check', 'initial feedback', 'repair', 'build check'])
        attempt, = (self.output / '.arcgen/phase-artifacts').iterdir()
        with tarfile.open(attempt / 'before-feedback/app.tar.gz') as tar:
            self.assertEqual(tar.extractfile('frontend/src/Draft.tsx').read(), b'first build')
        with tarfile.open(attempt / 'after-repair/app.tar.gz') as tar:
            self.assertEqual(tar.extractfile('frontend/src/Draft.tsx').read(), b'selected repaired source')
        before = json.loads((attempt / 'before-feedback/manifest.json').read_text())
        self.assertEqual(before['build_exit'], 1)  # Captured does not mean built or passed.
        final = json.loads((attempt / 'after-repair/manifest.json').read_text())
        self.assertEqual(final['build_exit'], 0)
        self.assertFalse(final['initial_feedback_completed'])
        self.assertTrue(final['measurements']['stages']['agent']['restored'])
        self.assertEqual(json.loads((attempt / 'attempt.json').read_text())['state'], 'returned')
        enabled_app = artifacts._app(self.output)
        # The recorder changes no app bytes or tool/model sequence.
        other, other_events = self.run_pipeline(enabled=False, first_exit=1)
        self.assertEqual(artifacts._app(self.output), enabled_app)
        self.assertEqual(events, other_events)
        self.assertEqual(report['usage'], other['usage'])
        tools = agent.Tools(self.output, free_scaffold.spec(self.tree), self.tree, {}, lambda: 100)
        with self.assertRaises(ValueError):
            tools.read_file(str(attempt.relative_to(self.output) / 'before-feedback/manifest.json'))
        self.assertTrue(shell.refused('cat .arcgen/phase-artifacts/anything/manifest.json'))

    def test_no_feedback_and_interrupted_invocations_are_labeled_without_fake_after_repair(self):
        report, events = self.run_pipeline(executable=False)
        attempt, = (self.output / '.arcgen/phase-artifacts').iterdir()
        before = json.loads((attempt / 'before-feedback/manifest.json').read_text())
        self.assertFalse(before['suite_eligible'])
        self.assertIsNone(before['initial_feedback_completed'])
        self.assertTrue(report['stages']['agent']['skipped'])
        self.assertFalse((attempt / 'after-repair').exists())
        with self.assertRaises(KeyboardInterrupt):
            self.run_pipeline(interrupt=True)
        attempts = list((self.output / '.arcgen/phase-artifacts').iterdir())
        self.assertEqual(len(attempts), 2)
        interrupted = next(path for path in attempts if path != attempt)
        state = json.loads((interrupted / 'attempt.json').read_text())
        self.assertEqual(state['state'], 'interrupted')
        self.assertEqual(state['captures'], {})
        self.assertFalse((interrupted / 'before-feedback').exists())

    def test_guarded_repair_failure_is_retained_as_failure_in_captured_metadata(self):
        self.run_pipeline(repair_error=True)
        attempt, = (self.output / '.arcgen/phase-artifacts').iterdir()
        final = json.loads((attempt / 'after-repair/manifest.json').read_text())
        self.assertEqual(final['status'], 'captured')
        self.assertEqual(final['measurements']['stages']['agent']['checker_failed'], True)
        self.assertNotIn('synthetic repair failure', json.dumps(final))


if __name__ == '__main__':
    unittest.main()
