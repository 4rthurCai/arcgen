"""Protocol regression tests with invented records. No browser, checked-out task or API required."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from arcgen import acceptance
import followup_input as selection
import followup_repair as runner
from followup_controls import summary
from final_input import evidence, host


def observations():
    search = dict(initial=True, query=True, result=True, switched=False, opened=True, crossed=False)
    form = dict(feedback=True, active=True, offered=True, submitted=True)
    return dict(issues=dict(home=None, title=True, number=True), review=dict(parent=True, direct=True, reload=True),
                access=dict(owner=200, guest=403), standard=search, selected=search.copy(),
                saved=form, rejected=form.copy())


class Controls(unittest.TestCase):
    def test_independent_activations_and_optional_home(self):
        raw = observations()
        report = summary(raw)
        self.assertEqual((report['passed'], report['total'], report['exit']), (8, 8, 0))
        self.assertTrue(acceptance.completed_report(report))
        raw['issues']['home'] = raw['standard']['query'] = False
        self.assertEqual(summary(raw), report)
        for group, key, error in [('issues', 'number', 'number'), ('rejected', 'active', 'rejected'),
                                  ('issues', 'title', 'title'), ('review', 'direct', 'parent'),
                                  ('review', 'reload', 'parent'), ('standard', 'opened', 'standard'),
                                  ('selected', 'initial', 'selected'), ('saved', 'feedback', 'saved'),
                                  ('rejected', 'submitted', 'rejected')]:
            with self.subTest(group=group, key=key):
                raw = observations()
                raw[group][key] = False
                self.assertEqual(set(summary(raw)['errors']), {error})

    def test_direct_fallback_and_matching_query_cannot_mask_failure(self):
        raw = observations()
        raw['issues'].update(number=False, home=False)
        raw['selected'].update(result=False, opened=False, switched=True)
        raw['saved']['offered'] = raw['rejected']['offered'] = False
        report = summary(raw)
        self.assertTrue(acceptance.completed_report(report))
        self.assertEqual(set(report['errors']), {'number', 'selected', 'saved', 'rejected'})
        self.assertIn('home link', report['errors']['number'])
        self.assertEqual((report['passed'], report['total'], report['exit']), (4, 8, 1))
        raw = observations()
        raw['standard']['crossed'] = True
        self.assertEqual(set(summary(raw)['errors']), {'standard'})

    def test_visibility_requires_owner_positive_and_guest_negative(self):
        for key, value in [('owner', 404), ('guest', 200), ('guest', 503)]:
            raw = observations()
            raw['access'][key] = value
            self.assertEqual(set(summary(raw)['errors']), {'visibility'})

    def test_inconsistent_or_unbounded_observations_fail_closed(self):
        for group, key, value in [('issues', 'home', 0), ('access', 'owner', True),
                                  ('review', 'parent', False), ('selected', 'result', False),
                                  ('standard', 'switched', True), ('saved', 'offered', 'raw'),
                                  ('rejected', 'message', 'untrusted')]:
            raw = observations()
            raw[group][key] = value
            with self.assertRaises(ValueError):
                summary(raw)


class Binding(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / 'outputs/old/kit').mkdir(parents=True)
        self.source = self.root / 'outputs/old'
        self.enterContext(patch.multiple(host, ROOT=self.root, EXPECTED=2))
        self.enterContext(patch.object(selection, 'SELECTION', self.root / 'followup.json'))
        ancestor = self.root / 'github-final.json'
        ancestor.write_bytes(b'{}')
        index = evidence.index({'fixed': (b'original', 420)})
        self.parent = dict(runtime=dict(names=['fixed']), app=index, provenance=dict(app_sha256='before'),
                           own_tests={'suite': 'only for replay'}, vision=None)
        self.files = {'fixed': (b'original', 420), 'frontend/src/a': (b'new', 420)}
        self.current = evidence.index(self.files)
        self.own = {'a': True, 'b': False}
        self.case = dict(schema=1, origin='retained-repair', predecessor=ancestor.name,
                         predecessor_sha256=host.data_hash(ancestor), source_run='outputs/old', task='github',
                         source_compiler='version', independent_baseline=dict(passed=1, total=2))
        self.pins = dict(stage=selection.PREVIOUS_STAGE, compiler='version',
                         controller={ancestor.name:host.data_hash(ancestor), 'upstream_grader.cjs':'wrapper'},
                         kit=self.write('kit/manifest.json', {}), packet=evidence.digest(evidence.encoded(self.parent)))
        self.case['app_sha256'] = self.write('app.tar.gz', 'mock-archive')
        self.preflight = dict(pins=self.pins, own=dict(app=index['sha256'], tests=self.own),
                              dry=dict(app=index, entries=0, dry=True, initial='before'))
        self.report = dict(dry=False, initial='before', app=self.current)
        self.result = dict(task='github', agent='version', upstream=host.BENCH, image=host.LINUX_IMAGE,
                           evaluation_stage=selection.PREVIOUS_STAGE, app_sha256=self.case['app_sha256'],
                           passed=1, total=2, evidence='independent.json')
        self.prior = dict(inputs={'source':'one'}, rows={'a':{}, 'b':{}}, result=dict(task='github'))
        self.baseline = dict(self.prior, result=self.result)
        self.enterContext(patch.object(selection, 'fixed_final', return_value=(None, self.parent, self.prior)))
        self.enterContext(patch.object(selection, 'load_run', return_value=self.baseline))
        self.enterContext(patch.object(selection, 'archive_files', return_value=self.files))
        self.enterContext(patch.object(selection, 'original_summary', return_value='diagnostic'))
        self.seal()

    def write(self, name, value):
        path = self.source / name
        path.write_bytes(evidence.encoded(value))
        return host.data_hash(path)

    def seal(self):
        frozen = dict(pins=self.pins, repair_origin=self.parent['provenance'],
                      report_sha256=self.write('report.json', self.report),
                      preflight_sha256=self.write('preflight.json', self.preflight))
        self.baseline['frozen'] = frozen
        audit = dict(own=self.own, regressions=[], final=dict(app=self.current['sha256'], raw={}, report='diagnostic'))
        archive = self.case['app_sha256']
        digest = self.write('audit.json', audit)
        self.case['reports'] = {
            'independent.json': self.write('independent.json', {'private': 'grader-only'}),
            'frozen.json': self.write('frozen.json', frozen), 'result.json': self.write('result.json', self.result),
            'audit.json': digest, 'audit-binding.json': self.write('audit-binding.json',
                dict(archive=archive, preflight=frozen['preflight_sha256'], audit=digest)),
            'grading.started': self.write('grading.started', dict(image='image', archive=archive, wrapper='wrapper'))}

    def test_only_application_and_provenance_change(self):
        _, packet, baseline = selection.fixed_followup(self.case)
        self.assertEqual(packet.keys(), self.parent.keys())
        self.assertEqual(packet['app'], self.current)
        self.assertEqual(packet['provenance']['previous_app_sha256'], 'before')
        self.assertEqual(packet['own_tests'], self.parent['own_tests'])
        self.assertEqual(baseline['retained_own'], self.own)
        self.assertNotIn(b'grader-only', evidence.encoded(packet))
        self.assertNotIn(b'diagnostic', evidence.encoded(packet))

    def test_changed_report_or_missing_marker(self):
        self.write('independent.json', {})
        with self.assertRaisesRegex(ValueError, 'evidence changed'):
            selection.fixed_followup(self.case)
        self.seal()
        del self.case['reports']['grading.started']
        with self.assertRaisesRegex(ValueError, 'baseline'):
            selection.fixed_followup(self.case)

    def test_resealed_application_cannot_replace_historical_runtime(self):
        self.files['fixed'] = b'changed', 420
        self.current = self.report['app'] = evidence.index(self.files)
        self.seal()
        with self.assertRaisesRegex(ValueError, 'historical runtime'):
            selection.fixed_followup(self.case)

    def test_wrong_parent_and_different_source(self):
        self.baseline['inputs'] = {'source': 'different'}
        with self.assertRaisesRegex(ValueError, 'baseline'):
            selection.fixed_followup(self.case)
        self.baseline['inputs'] = self.prior['inputs']
        self.pins['packet'] = 'another'
        self.seal()
        with self.assertRaisesRegex(ValueError, 'link'):
            selection.fixed_followup(self.case)

    def test_same_count_different_test_or_different_result(self):
        raw = observations()
        raw['saved']['offered'] = False
        report = summary(raw)
        self.preflight['dry']['initial'] = report
        self.write('preflight.json', self.preflight)
        probe = dict(raw=raw, sequence=1, app=self.parent['app']['sha256'], report=report)
        (self.source / 'dry-probes.jsonl').write_text(json.dumps(probe) + '\n')
        for own in [self.own, {'c':True, 'b':False}, {'a':False, 'b':True}]:
            with self.subTest(own=own):
                if own == self.own:
                    runner.verified_replay(self.source, self.parent, dict(retained_own=own))
                else:
                    with self.assertRaises(ValueError):
                        runner.verified_replay(self.source, self.parent, dict(retained_own=own))
        probe['raw']['saved']['offered'] = True
        (self.source / 'dry-probes.jsonl').write_text(json.dumps(probe) + '\n')
        with self.assertRaisesRegex(ValueError, 'observation'):
            runner.verified_replay(self.source, self.parent, dict(retained_own=self.own))

    def test_actual_grader_identity(self):
        marker = dict(image='original', wrapper='original')
        for key in marker:
            with self.assertRaisesRegex(ValueError, 'grader'):
                runner.check_grader(dict(scoring=marker), dict(marker, **{key:'new'}))
        baseline = dict(scoring=marker)
        self.write('frozen.json', dict(app_sha256='different'))
        self.write('grading.started', dict(marker, archive='current'))
        with self.assertRaisesRegex(ValueError, 'archive'):
            runner.verify_marker(self.source, baseline)
        self.write('frozen.json', dict(app_sha256='current'))
        runner.verify_marker(self.source, baseline)

    def test_interrupted_preflight_cannot_poison_retry(self):
        raw = observations()
        raw['issues']['number'] = False
        report = summary(raw)
        self.preflight['dry']['initial'] = report
        probe = dict(sequence=1, raw=raw, report=report, app=self.parent['app']['sha256'])
        baseline = dict(retained_own=self.own)
        run = self.root / 'outputs'

        def attempt():
            return runner.preflight_attempt(run, 'prepare', self.parent, baseline)

        def dry():
            self.assertNotEqual(host.RUN, run)
            (host.RUN / 'dry.log').touch()
            (host.RUN / 'dry-probes.jsonl').write_text(json.dumps(probe) + '\n')

        with self.assertRaises(TimeoutError), attempt():
            dry()
            raise TimeoutError()
        self.assertFalse((run / 'dry-probes.jsonl').exists())
        with self.assertRaisesRegex(ValueError, 'prior audit'), attempt():
            dry()
            (host.RUN / 'own.log').touch()
            bad = dict(self.preflight, own=dict(self.preflight['own'], tests=dict(a=True, b=True)))
            (host.RUN / 'preflight.json').write_bytes(evidence.encoded(bad))
        self.assertFalse((run / 'preflight.json').exists())
        with attempt():
            dry()
            (host.RUN / 'own.log').touch()
            (host.RUN / 'preflight.json').write_bytes(evidence.encoded(self.preflight))
        runner.verified_replay(run, self.parent, baseline)

    def test_legacy_controller_is_restored_after_abort(self):
        original = runner.original
        previous = (host.RUN, host.TASK, original.STAGE, original.SELECTION, original.summary)
        current = selection.fixed_followup(self.case)
        with (patch.object(runner, 'fixed_followup', return_value=current),
              self.assertRaises(InterruptedError), runner.comparison(self.root, 'prepare')):
            self.assertNotEqual(original.STAGE, selection.PREVIOUS_STAGE)
            self.assertEqual(original.summary, summary)
            self.assertNotEqual(host.RUN, previous[0])
            self.assertEqual(host.TASK, 'github')
            raise InterruptedError()
        self.assertEqual(previous, (host.RUN, host.TASK, original.STAGE, original.SELECTION, original.summary))
