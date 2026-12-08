"""Real recorder/reader roundtrip and no-model independent-grader wiring controls."""

from contextlib import redirect_stdout
import copy
import gzip
import io
import json
from pathlib import Path
import shutil
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import config, phase_artifacts as captures, requirements

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from holdout_profile import Experiment, phase_evidence
import grade_phase
import phase_input as phases
import sheet_holdout as runner


class PhaseInputTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / 'generation'
        self.kit, self.app = self.source / 'kit', self.source / 'app'
        project = Path(__file__).resolve().parents[1]
        for name in ('arcgen',):
            shutil.copytree(project / name, self.kit / 'agent' / name,
                            ignore=shutil.ignore_patterns('__pycache__', 'node_modules'))
        for name in ('main.py', 'requirements.txt'):
            shutil.copy2(project / name, self.kit / 'agent' / name)
        requirement_dir = self.kit / 'requirements'
        requirement_dir.mkdir()
        (requirement_dir / 'requirements.yaml').write_text('id: R\ndescription: Save a draft.\n')
        tree = requirements.load(requirement_dir)
        shutil.copytree(project / 'arcgen/template', self.app)
        (self.app / '.arcgen/e2e').mkdir(parents=True)
        (self.app / '.arcgen/vision.json').write_text('{}')
        own_tests = {'draft.spec.ts': 'own source-only test stays outside application archives'}
        for name, text in own_tests.items():
            (self.app / '.arcgen/e2e' / name).write_text(text)
        source_file = self.app / 'frontend/src/Draft.tsx'
        source_file.write_text('export const version = "initial";\n')
        with patch.object(config, 'WEB_PROFILE', 'full'), patch.object(config, 'SPEC_STAGE', False), \
                patch.object(config, 'SINGLE_AGENT', True):
            self.recorder = captures.Recorder(self.app, requirement_dir)
            self.recorder.pin_source(tree)
            self.recorder.seal(tree)
            before = {'elapsed': 12, 'usage': {'calls': 1}, 'stages': {'modules': {'web_profile': 'full'}}}
            self.recorder.capture('before-feedback', tree, before, {'build_exit': 1, 'smoke': {'ok': False}},
                                  own_tests, suite_eligible=True)
            source_file.write_text('export const version = "repaired";\n')
            after = {'elapsed': 25, 'usage': {'calls': 3},
                     'stages': {'agent': {'after': 1, 'total': 2, 'web_profile': 'full',
                         'self_test': {'final': {'status': 'verified', 'passed': 1, 'total': 2, 'revision': 1},
                             'last_complete': {'passed': 1, 'total': 2, 'revision': 1},
                             'best_checkpoint': {'passed': 1, 'total': 2, 'revision': 1}}}}}
            self.recorder.capture('after-repair', tree, after, {'build_exit': 0, 'smoke': {'ok': True}},
                                  own_tests, suite_eligible=True, feedback_completed=True)
            self.recorder.finish(after, state='returned')
        self.selection = Experiment('full', True)
        self.frozen = dict(agent='a' * 40, upstream=runner.BENCH, task='github',
            experiment=self.selection.metadata(), generation_seconds=30, usage={'calls': 4},
            self_passed=1, self_total=2, phase_artifacts=phase_evidence(self.app,
                {'phase_artifacts': self.recorder.directory.relative_to(self.app).as_posix()}, True))
        (self.source / 'generation.done').touch()
        self.save(self.source / 'frozen.json', self.frozen)
        prepared = dict(agent=self.frozen['agent'], upstream=runner.BENCH, task='github',
                        experiment=self.selection.metadata(), files={})
        for path in self.kit.rglob('*'):
            if path.is_file():
                prepared['files'][path.relative_to(self.kit).as_posix()] = phases.digest(path.read_bytes())
        self.save(self.kit / 'manifest.json', prepared)

    def save(self, path, value):
        path.write_bytes(phases.encoded(value))

    def validate(self, label='before-feedback'):
        return phases.validate(self.source, label, self.kit)

    def test_real_recorder_roundtrip_keeps_phase_bytes_counts_and_build_failures_separate(self):
        before, first = self.validate()
        after, second = self.validate('after-repair')
        self.assertNotEqual(first['app_sha256'], second['app_sha256'])
        self.assertIsNone(first['self_passed'])
        self.assertEqual(second['self_passed'], 1)
        self.assertIsNone(first['self_test'])
        self.assertEqual(second['self_test']['final'],
                         {'status': 'verified', 'passed': 1, 'total': 2, 'revision': 1})
        self.assertEqual((first['generation_seconds'], second['generation_seconds']), (12, 25))
        self.assertEqual((first['usage']['calls'], second['usage']['calls']), (1, 3))
        self.assertEqual(first['compilation_total']['usage']['calls'], 4)
        self.assertEqual(first['build_exit'], 1)
        self.assertFalse(first['smoke_ok'])
        self.assertEqual(first['phase_provenance']['own_tests'], second['phase_provenance']['own_tests'])
        for raw, expected in ((before, b'initial'), (after, b'repaired')):
            with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as tar:
                self.assertIn(expected, tar.extractfile('frontend/src/Draft.tsx').read())
                self.assertNotIn('.arcgen/e2e/draft.spec.ts', tar.getnames())
        target = self.root / 'phase-input'
        phases.stage(target, before, first)
        phases.stage(target, before, first)
        self.assertEqual((target / 'app.tar.gz').read_bytes(), before)
        (target / 'app.tar.gz').write_bytes(after)
        with self.assertRaisesRegex(ValueError, 'input changed'):
            phases.stage(target, before, first)
        self.assertEqual((self.recorder.directory / 'before-feedback/app.tar.gz').read_bytes(), before)

    def test_early_capture_roundtrip_retains_attempt_and_actual_feedback_outcome(self):
        source = self.kit / 'requirements'
        tree = requirements.load(source)
        tests = {p.name: p.read_text() for p in (self.app / '.arcgen/e2e').glob('*.spec.ts')}
        context = {'trigger': 'build-probe', 'build_step': 3, 'source_revision': 2}
        # Completed all-green probes and unsuccessful probes are not evidence of model feedback.
        outcome = {'status': 'completed', 'step': 3, 'revision': 2, 'passed': 1, 'total': 1,
                   'feedback_enqueued': False, 'feedback_response_received': False}
        with patch.object(config, 'WEB_PROFILE', 'full-early'), patch.object(config, 'SPEC_STAGE', False), \
                patch.object(config, 'SINGLE_AGENT', True):
            recorder = captures.Recorder(self.app, source)
            recorder.pin_source(tree)
            recorder.seal(tree)
            recorder.capture('before-feedback', tree, {'elapsed': 7}, {'build_exit': 0}, tests,
                             suite_eligible=True, context=context)
            recorder.finish({}, state='returned')
        report = {'phase_artifacts': recorder.directory.relative_to(self.app).as_posix(),
                  'stages': {'modules': {'early_probe': outcome}}}
        self.frozen.update(experiment=Experiment('full-early', True).metadata(),
                           phase_artifacts=phase_evidence(self.app, report, True))
        self.save(self.source / 'frozen.json', self.frozen)
        prepared = phases.document(self.kit, 'manifest.json')
        prepared['experiment'] = self.frozen['experiment']
        self.save(self.kit / 'manifest.json', prepared)
        _, summary = self.validate()
        self.assertEqual(summary['capture_context'], context)
        self.assertEqual(summary['probe_outcome'], outcome)
        self.assertIsNone(summary['smoke_ok'])
        self.assertIsNone(summary['self_passed'])
        for changed in ({}, dict(outcome, revision=3), dict(outcome, feedback_response_received=True)):
            self.frozen['phase_artifacts']['probe_outcome'] = changed
            self.save(self.source / 'frozen.json', self.frozen)
            with self.assertRaisesRegex(ValueError, 'probe/feedback'):
                self.validate()

    def test_legacy_phase_summary_stays_compatible_without_new_context_fields(self):
        path = self.recorder.directory / 'before-feedback/manifest.json'
        manifest = json.loads(path.read_text())
        manifest.pop('capture_context')
        self.save(path, manifest)
        self.frozen['phase_artifacts']['boundaries']['before-feedback'].pop('capture_context')
        self.save(self.source / 'frozen.json', self.frozen)
        _, summary = self.validate()
        self.assertNotIn('capture_context', summary)
        self.assertNotIn('probe_outcome', summary)

    def test_source_compiler_vision_and_own_suite_drift_are_rejected(self):
        for path, message in (
            (self.kit / 'requirements/requirements.yaml', 'requirements'),
            (self.kit / 'agent/main.py', 'compiler'),
            (self.app / '.arcgen/vision.json', 'image observations'),
            (self.app / '.arcgen/e2e/draft.spec.ts', 'own suite')):
            old = path.read_bytes()
            with self.subTest(path=path.name):
                path.write_bytes(old + b' changed')
                with self.assertRaisesRegex(ValueError, message):
                    self.validate()
                path.write_bytes(old)
        (self.app / '.arcgen/e2e/extra.spec.ts').write_text('extra')
        with self.assertRaisesRegex(ValueError, 'membership'):
            self.validate()

    def test_config_and_file_modes_must_match_the_declared_experiment(self):
        path = self.kit / 'agent/main.py'
        mode = path.stat().st_mode & 0o777
        path.chmod(mode ^ 0o100)
        with self.assertRaisesRegex(ValueError, 'compiler bytes or modes'):
            self.validate()
        path.chmod(mode)
        manifest_path = self.recorder.directory / 'before-feedback/manifest.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['provenance']['config']['values']['WEB_PROFILE'] = 'core'
        manifest['provenance']['config']['sha256'] = phases.digest(phases.encoded(manifest['provenance']['config']['values']))
        self.save(manifest_path, manifest)
        with self.assertRaisesRegex(ValueError, 'runtime configuration'):
            self.validate()

    def test_missing_boundary_or_unfinished_generation_never_uses_final_source(self):
        (self.source / 'generation.done').unlink()
        with self.assertRaisesRegex(ValueError, 'completed generation'):
            self.validate()
        (self.source / 'generation.done').touch()
        self.save(self.recorder.directory / 'attempt.json', {'state': 'running'})
        with self.assertRaisesRegex(ValueError, 'not terminal'):
            self.validate()
        self.save(self.recorder.directory / 'attempt.json', {'state': 'returned'})
        manifest_path = self.recorder.directory / 'before-feedback/manifest.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['status'] = 'unavailable'
        self.save(manifest_path, manifest)
        with self.assertRaisesRegex(ValueError, 'not captured'):
            self.validate()
        manifest_path.unlink()
        with self.assertRaises(FileNotFoundError):
            self.validate()

    def test_changed_or_unsafe_tar_members_fail_even_with_updated_archive_hash(self):
        directory = self.recorder.directory / 'before-feedback'
        original = (directory / 'app.tar.gz').read_bytes()
        original_manifest = json.loads((directory / 'manifest.json').read_text())
        variants = [('content', 'frontend/src/Draft.tsx'), ('extra', '../outside'),
                    ('extra', '.env'), ('link', 'frontend/src/link'), ('duplicate', 'deploy.sh'),
                    ('database', 'backend/src/state.sqlite'), ('database', 'backend/src/state.bin')]
        for kind, name in variants:
            with self.subTest(kind=kind, name=name):
                buffer = io.BytesIO()
                with tarfile.open(fileobj=io.BytesIO(original), mode='r:gz') as old, \
                        tarfile.open(fileobj=buffer, mode='w:gz') as new:
                    for member in old:
                        raw = old.extractfile(member).read()
                        if kind == 'content' and member.name == name:
                            raw += b' changed'
                            member.size = len(raw)
                        new.addfile(member, io.BytesIO(raw))
                    if kind != 'content':
                        member = tarfile.TarInfo(name)
                        raw = b'SQLite format 3\x00' if kind == 'database' else b''
                        member.size = len(raw)
                        if kind == 'link':
                            member.type, member.linkname = tarfile.SYMTYPE, '/outside'
                        new.addfile(member, io.BytesIO(raw))
                archive = buffer.getvalue()
                (directory / 'app.tar.gz').write_bytes(archive)
                manifest = copy.deepcopy(original_manifest)
                manifest['archive_sha256'] = phases.digest(archive)
                self.save(directory / 'manifest.json', manifest)
                frozen = copy.deepcopy(self.frozen)
                frozen['phase_artifacts']['boundaries']['before-feedback']['archive_sha256'] = phases.digest(archive)
                self.save(self.source / 'frozen.json', frozen)
                with self.assertRaisesRegex(ValueError, 'database' if kind == 'database' else '.'):
                    self.validate()

    def test_decompression_limit_and_unrecognized_runtime_fields_are_rejected(self):
        folder = self.recorder.directory / 'before-feedback'
        manifest = json.loads((folder / 'manifest.json').read_text())
        values = manifest['provenance']['config']['values']
        values['UNRECOGNIZED_FIELD'] = 'not part of captured configuration'
        manifest['provenance']['config']['sha256'] = phases.digest(phases.encoded(values))
        self.save(folder / 'manifest.json', manifest)
        with self.assertRaisesRegex(ValueError, 'runtime configuration'):
            self.validate()
        del values['UNRECOGNIZED_FIELD']
        manifest['provenance']['config']['sha256'] = phases.digest(phases.encoded(values))
        archive = gzip.compress(b'0' * 4097)
        (folder / 'app.tar.gz').write_bytes(archive)
        manifest['archive_sha256'] = phases.digest(archive)
        self.save(folder / 'manifest.json', manifest)
        self.frozen['phase_artifacts']['boundaries']['before-feedback']['archive_sha256'] = phases.digest(archive)
        self.save(self.source / 'frozen.json', self.frozen)
        with patch.object(phases, 'MAX_TAR_BYTES', 4096), self.assertRaisesRegex(ValueError, 'Decompressed'):
            self.validate()

    def test_cli_uses_only_frozen_grading_and_keeps_prepare_only_no_execution(self):
        generated = self.root / 'work'
        def prepare(_):
            shutil.copytree(self.kit, runner.KIT)
        real_work = runner.work
        before = {key: getattr(runner, key) for key in ('ROOT', 'RUN', 'KIT', 'APP', 'AGENT', 'TASK', 'EXPERIMENT')}
        with patch.multiple(runner, **before), patch.object(runner, 'ROOT', generated), \
                patch.object(runner, 'prepare', side_effect=prepare), patch.object(runner, 'verify_kit'), \
                patch.object(runner, 'generate', side_effect=AssertionError('No model generation allowed')), \
                patch.object(runner, 'work') as work, redirect_stdout(io.StringIO()):
            grade_phase.run(self.source, 'before-feedback', prepare_only=True)
            work.assert_not_called()
            target = runner.RUN / 'phase-input'
            self.assertEqual(json.loads((target / 'frozen.json').read_text())['phase'], 'before-feedback')
            grade_phase.run(self.source, 'before-feedback')
            work.assert_called_once_with(diagnostic=True, frozen_run=target)
            with patch.object(runner, 'completed', return_value=False), patch.object(runner.subprocess, 'run'), \
                    patch.object(runner, 'score') as score:
                # Exercise the real work dispatcher with the staged phase, no Docker or browser.
                real_work(diagnostic=True, frozen_run=target)
                score.assert_called_once_with(runner.KIT / 'grader/arc-bench/github/tests', runner.EXPECTED,
                                              diagnostic=True, frozen_run=target)
            # A separate invocation may yield identical app/manifest bytes; preserve its distinct identity.
            duplicate = self.recorder.directory.with_name('f' * 32)
            shutil.copytree(self.recorder.directory, duplicate)
            self.frozen['phase_artifacts']['directory'] = duplicate.relative_to(self.app).as_posix()
            self.save(self.source / 'frozen.json', self.frozen)
            first_destination = runner.RUN
            grade_phase.run(self.source, 'before-feedback', prepare_only=True)
            self.assertNotEqual(runner.RUN, first_destination)
            self.assertEqual((runner.RUN / 'phase-input/app.tar.gz').read_bytes(), (target / 'app.tar.gz').read_bytes())


if __name__ == '__main__':
    unittest.main()
