"""Synthetic behavior and archive binding checks. No historical app, network or model."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from arcgen import acceptance
from arrival_controls import summary
import github_observations as runner
from final_input import evidence, host


def observations():
    note = dict(offered=True, published=True, retained=True, outdated=True, position=True, originalVersion=True)
    unchanged = dict(initiallyBlocked=True, approved=True, status=200, approvalDenied=False, feedback=False,
                     open=False, merged=True, visible=True, mergeRecorded=True, targetUnchanged=False,
                     firstIntegrated=True, laterIntegrated=False, sourcePreserved=True)
    return dict(selection=dict(oldHidden=True, actionBlocked=True, fresh=True, sameBlocked=True, rejected=True,
                               clean=True, created=True, selected=True, preview=True, saved=True, unrelated=True),
                revision=dict(read=True, isolated=True, otherClear=True, authorOffered=False, readerOffered=False,
                              reviewerOffered=True, requested=True, removed=True, before=True, after=True,
                              retained=True, stale=True, blocked=True),
                first=note, later=note.copy(), unchanged=unchanged,
                advanced=dict(unchanged, status=409, approvalDenied=True, feedback=True, open=True, merged=False,
                              targetUnchanged=True, firstIntegrated=False, mergeRecorded=False))


class Controls(unittest.TestCase):
    def test_scope_and_business_evidence_are_separate(self):
        raw = observations()
        report = summary(raw)
        self.assertTrue(acceptance.completed_report(report))
        self.assertEqual((report['passed'], report['total'], report['exit']), (11, 11, 0))
        raw['selection']['oldHidden'] = False
        self.assertEqual(summary(raw), report)
        groups = {
            'selection': {'preview': 'actionBlocked fresh', 'creation': 'sameBlocked rejected clean created',
                          'selection': 'selected preview saved unrelated'},
            'revision': {'scope': 'read isolated otherClear', 'options': 'authorOffered readerOffered reviewerOffered',
                         'request': 'requested removed retained', 'decision': 'before after stale blocked'},
            'first': {'first': 'published outdated position originalVersion'},
            'later': {'later': 'published outdated position originalVersion'},
            'unchanged': {'unchanged': 'initiallyBlocked approved visible merged firstIntegrated mergeRecorded '
                                       'laterIntegrated sourcePreserved'},
            'advanced': {'advanced': 'initiallyBlocked approved visible open feedback targetUnchanged sourcePreserved'},
        }
        for group, cases in groups.items():
            for name, keys in cases.items():
                for key in keys.split():
                    with self.subTest(group=group, key=key):
                        raw = observations()
                        raw[group][key] = not raw[group][key]
                        self.assertEqual(set(summary(raw)['errors']), {name})

    def test_correct_display_cannot_mask_wrong_storage(self):
        raw = observations()
        raw['selection']['saved'] = raw['first']['originalVersion'] = raw['later']['position'] = False
        report = summary(raw)
        self.assertEqual(set(report['errors']), {'selection', 'first', 'later'})
        self.assertIn('marked outdated=True', report['errors']['later'])
        self.assertIn('original version=False', report['errors']['first'])

    def test_missing_action_and_unverified_version_remain_distinct(self):
        raw = observations()
        raw['first']['originalVersion'] = None
        raw['later'] = dict.fromkeys(raw['later'])
        raw['later']['offered'] = False
        errors = summary(raw)['errors']
        self.assertIn('version=unverified', errors['first'])
        self.assertIn('unobserved', errors['later'])
        raw['later']['position'] = False
        with self.assertRaises(ValueError):
            summary(raw)

    def test_only_a_confirmed_business_refusal_counts(self):
        raw = observations()
        for status in (200, 400, 401, 403, 404, 409, 422, 500):
            raw['advanced'].update(status=status, approvalDenied=False, feedback=False)
            self.assertEqual(set(summary(raw)['errors']), {'advanced'})
        raw['advanced'] = dict(raw['unchanged'], laterIntegrated=True)
        self.assertIn('later file integrated=True', summary(raw)['errors']['advanced'])
        raw['unchanged']['status'] = 500
        self.assertEqual(set(summary(raw)['errors']), {'unchanged', 'advanced'})

    def test_inconsistent_or_unbounded_observations_abort(self):
        for group, key, value in [('first', 'retained', False), ('later', 'originalVersion', 'value'),
                                  ('first', 'offered', 1), ('revision', 'body', 'untrusted'),
                                  ('advanced', 'approvalDenied', False), ('advanced', 'firstIntegrated', True),
                                  ('advanced', 'mergeRecorded', True), ('unchanged', 'open', True),
                                  ('advanced', 'status', 500), ('unchanged', 'status', True),
                                  ('unchanged', 'status', 600), ('selection', 'saved', None)]:
            raw = observations()
            raw[group][key] = value
            with self.assertRaises(ValueError):
                summary(raw)
        raw = observations()
        del raw['advanced']
        with self.assertRaises(ValueError):
            summary(raw)


class Retained(unittest.TestCase):
    def write(self, name, value):
        path = self.run_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(evidence.encoded(value))
        return host.data_hash(path)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.run_dir = root / 'run'
        self.enterContext(patch.multiple(host, ROOT=root, EXPECTED=1))
        ancestor = root / 'prior.json'
        ancestor.write_bytes(b'{}')
        self.enterContext(patch.object(runner, 'PREVIOUS', ancestor))
        self.case = dict(schema=1, origin=runner.STAGE, directory='run', predecessor_sha256=host.data_hash(ancestor),
                         app_sha256=self.write('app.tar.gz', 'archive'))
        self.files = {'fixed': (b'old', 420), 'ui': (b'new', 420)}
        app = evidence.index(self.files)
        public = {'requirements/requirements.yaml': self.write('kit/requirements/requirements.yaml', {'id':'R'}),
                  'requirements/extra.png': self.write('kit/requirements/extra.png', 'unused image')}
        source = evidence.disk_index(self.run_dir / 'kit/requirements', ['requirements.yaml'])['sha256']
        parent = dict(app=evidence.index({'fixed': self.files['fixed']}), runtime=dict(names=['fixed']),
                      provenance=dict(app_sha256='prior-app', source=source))
        own = {'sample': True}
        previous = dict(inputs=public, rows={'row':'old'}, scoring=dict(wrapper='local', image='local'),
                        retained_own=own)
        pins = dict(stage=runner.STAGE, compiler=runner.COMPILER, packet=evidence.digest(evidence.encoded(parent)),
                    controller={ancestor.name: host.data_hash(ancestor)}, kit=self.write('kit/manifest.json', {}))
        dry = dict(dry=True, entries=0, app=parent['app'], initial='prior-only')
        preflight = self.write('preflight.json', dict(pins=pins, dry=dry, own=dict(app=parent['app']['sha256'], tests=own)))
        report = self.write('report.json', dict(dry=False, app=app, initial=dry['initial']))
        frozen = dict(pins=pins, repair_origin=parent['provenance'], preflight_sha256=preflight,
                      report_sha256=report, app_sha256=self.case['app_sha256'])
        result = dict(evaluation_stage=runner.STAGE, evidence='independent.json', agent=runner.COMPILER,
                      upstream=host.BENCH, image=host.LINUX_IMAGE, app_sha256=self.case['app_sha256'], task='github')
        self.baseline = dict(inputs=public.copy(), rows={'row':'grader-only'}, result=result, frozen=frozen)
        probe = dict(sequence=1, app=parent['app']['sha256'], raw={}, report=dry['initial'])
        (self.run_dir / 'dry-probes.jsonl').write_text(json.dumps(probe) + '\n')
        audit = self.write('audit.json', dict(own=own, regressions=[],
                                              final=dict(app=app['sha256'], raw={}, report=dry['initial'])))
        binding = dict(archive=self.case['app_sha256'], preflight=preflight, audit=audit)
        self.case['reports'] = {name: self.write(name, value) for name, value in {
            'result.json': result, 'frozen.json': frozen, 'independent.json': {'private':'grader-only'},
            'grading.started': dict(previous['scoring'], archive=self.case['app_sha256']),
            'audit-binding.json': binding}.items()}
        self.case['reports']['audit.json'] = audit
        self.enterContext(patch.object(runner, 'fixed_followup', return_value=(None, parent, previous)))
        self.enterContext(patch.object(runner, 'load_run', return_value=self.baseline))
        self.enterContext(patch.object(runner, 'archive_files', return_value=self.files))
        self.enterContext(patch.object(runner, 'previous_summary', return_value=dry['initial']))
        self.enterContext(patch('followup_repair.summary', return_value=dry['initial']))

    def test_previous_feedback_stays_out_of_new_packet(self):
        files, packet = runner.retained(self.case)
        self.assertEqual(evidence.index(files), packet['app'])
        self.assertEqual(packet['provenance']['previous_app_sha256'], 'prior-app')
        for value in ('prior-only', 'grader-only'):
            self.assertNotIn(value, json.dumps(packet))

    def test_unchanged_report_names_do_not_authorize_changed_data(self):
        for name in [*self.case['reports'], 'app.tar.gz', 'kit/manifest.json', 'preflight.json', 'report.json',
                     'kit/requirements/extra.png', 'kit/requirements/requirements.yaml']:
            with self.subTest(name=name):
                path = self.run_dir / name
                original = path.read_bytes()
                path.write_bytes(b'{}')
                with self.assertRaises(ValueError):
                    runner.retained(self.case)
                path.write_bytes(original)

    def test_different_membership_or_application_aborts(self):
        with patch.dict(self.baseline, rows={'other': 'new'}), self.assertRaises(ValueError):
            runner.retained(self.case)
        self.files['ui'] = (b'changed', 420)
        with self.assertRaises(ValueError):
            runner.retained(self.case)
