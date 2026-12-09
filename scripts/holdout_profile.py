"""Explicit experiment identity for the local, isolated Web generation launcher."""

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import PurePosixPath

PROFILES = ('full', 'core-guidance', 'core-feedback', 'core', 'full-early')


@dataclass(frozen=True)
class Experiment:
    web_profile: str = 'full'
    phase_artifacts: bool = False
    build_only: bool = False

    def __post_init__(self):
        if (self.web_profile not in PROFILES or type(self.phase_artifacts) is not bool
                or type(self.build_only) is not bool or self.build_only and self.web_profile == 'full-early'):
            raise ValueError('Invalid local experiment configuration')

    @classmethod
    def from_record(cls, record):
        value = record.get('experiment', {})
        if not isinstance(value, dict) or set(value) - {'web_profile', 'phase_artifacts', 'build_only'}:
            raise ValueError('Invalid saved experiment configuration')
        return cls(**value)

    def metadata(self):
        value = asdict(self)
        if not self.build_only:
            value.pop('build_only')  # Preserve historical full-pipeline identities.
        return value

    def suffix(self):
        if self == Experiment():
            return ''
        return '-' + self.web_profile + ('-phases' if self.phase_artifacts else '') + ('-build-only' if self.build_only else '')

    def worker_args(self):
        return (['--web-profile', self.web_profile] + (['--phase-artifacts'] if self.phase_artifacts else [])
                + (['--build-only'] if self.build_only else []))

    def compiler_args(self):
        return ['--build-only'] if self.build_only else []

    def overrides(self):
        values = ['ARC_WEB_PROFILE=' + self.web_profile,
                  'ARC_PHASE_ARTIFACTS=' + str(int(self.phase_artifacts))]
        if self != Experiment():
            # Both arms of the planned phase-captured comparison use the free single session.
            values += ['ARC_SPEC=0', 'ARC_SINGLE_AGENT=1']
        return values

    def verify_release(self, agent):
        needed = []
        if self.web_profile != 'full':
            needed.append('web_profile.py')
        if self.web_profile == 'full-early':
            needed.append('build_probe.py')
        if self.phase_artifacts:
            needed.append('phase_artifacts.py')
        if any(not (agent / 'arcgen' / name).is_file() for name in needed):
            raise RuntimeError('Selected compiler does not support the requested experiment')
        if self.build_only and (not (agent / 'main.py').is_file()
                or '--build-only' not in (agent / 'main.py').read_text()):
            raise RuntimeError('Selected compiler does not support build-only measurement')

    def observed_profiles(self, report):
        if self.build_only and (report.get('evaluation_stage') != 'build-only' or any(
                key in report.get('stages', {}) for key in ('acceptance_generation', 'acceptance_initial', 'agent', 'final'))):
            raise RuntimeError('Compiler did not confirm isolated build-only measurement; no grade recorded')
        if self.build_only:
            stages = report.get('stages', {})
            modules = stages.get('modules', {})
            if (not any(isinstance(modules.get(key), str) and modules[key] for key in ('reason', 'checker_error'))
                    or type(stages.get('build', {}).get('build_exit')) is not int):
                raise RuntimeError('Build-only measurement has no terminal build evidence; no grade recorded')
        profiles = {phase: stage['web_profile'] for phase, stage in report.get('stages', {}).items()
                    if phase in ('modules', 'agent') and 'web_profile' in stage}
        if any(value != self.web_profile for value in profiles.values()):
            raise RuntimeError('Compiler reported a different Web profile; no experiment grade recorded')
        if self.web_profile != 'full' and 'modules' not in profiles:
            raise RuntimeError('Compiler did not confirm the requested Web profile; no experiment grade recorded')
        return profiles


def compiler_launch(env_file, started, command, experiment):
    # Credentials are read only by the compiler's child. Explicit, non-secret selections win over .env.
    return ['bash', '-c', 'set -ea; source "$1"; shift; : "${OPENAI_API_KEY:?}" "${OPENAI_BASE_URL:?}"; '
            'unset all_proxy ALL_PROXY; export ARC_ASSUME_PREFIX_CACHE=1 ARC_WAIT_FOR_NETWORK=1; '
            'set -C; : > "$1"; shift; exec "$@"', 'compiler', str(env_file), str(started),
            'env', *experiment.overrides(), *command]


def capture_context(record, profile):
    """Old captures followed build completion; early profiles must state their actual boundary."""
    label = record.get('boundary')
    if label not in ('before-feedback', 'after-repair'):
        raise ValueError('Invalid phase boundary')
    value = record.get('capture_context')
    if value is None:
        if profile == 'full-early':
            raise ValueError('Early profile is missing its capture context')
        return {'trigger': 'build-complete' if label == 'before-feedback' else 'after-repair',
                'inferred_legacy': True}
    if not isinstance(value, dict):
        raise ValueError('Invalid phase capture context')
    trigger = value.get('trigger')
    if trigger == 'build-probe':
        if (label != 'before-feedback' or profile != 'full-early'
                or set(value) != {'trigger', 'build_step', 'source_revision'}
                or any(type(value[k]) is not int or value[k] < 0 for k in ('build_step', 'source_revision'))):
            raise ValueError('Invalid early phase capture context')
    elif value != {'trigger': 'build-complete' if label == 'before-feedback' else 'after-repair'}:
        raise ValueError('Invalid completed phase capture context')
    return dict(value)


def phase_evidence(app, report, requested):
    """Describe observed captures separately from requested instrumentation; never infer a score."""
    summary = {'requested': requested, 'status': 'not_requested' if not requested else 'absent'}
    if 'early_probe' in report.get('stages', {}).get('modules', {}):
        summary['probe_outcome'] = report['stages']['modules']['early_probe']
    if not requested or not report.get('phase_artifacts'):
        return summary
    relative = report['phase_artifacts']
    if (not isinstance(relative, str) or PurePosixPath(relative).parts[:2] != ('.arcgen', 'phase-artifacts')
            or len(PurePosixPath(relative).parts) != 3 or '..' in PurePosixPath(relative).parts):
        return dict(summary, status='invalid')
    directory = app / relative
    if any(path.is_symlink() for path in (app / '.arcgen', directory.parent, directory)):
        return dict(summary, status='invalid')
    boundaries = {}
    for label in ('before-feedback', 'after-repair'):
        folder = directory / label
        manifest, archive = folder / 'manifest.json', folder / 'app.tar.gz'
        state = {'status': 'missing'}
        try:
            if folder.is_symlink() or manifest.is_symlink() or archive.is_symlink():
                state = {'status': 'invalid'}
            elif manifest.exists():
                if not manifest.is_file():
                    raise ValueError('Nonregular phase manifest')
                if manifest.stat().st_size > 8 * 1024 * 1024:
                    raise ValueError('Oversized phase manifest')
                record = json.loads(manifest.read_text())
                if record.get('boundary') != label or record.get('status') not in ('captured', 'unavailable'):
                    raise ValueError('Invalid phase manifest')
                state = {'status': record['status']}
                if state['status'] == 'captured':
                    if not archive.is_file() or archive.stat().st_size > 70 * 1024 * 1024:
                        raise ValueError('Oversized phase archive')
                    with archive.open('rb') as src:
                        sha = hashlib.file_digest(src, 'sha256').hexdigest()
                    if sha != record.get('archive_sha256'):
                        raise ValueError('Changed phase archive')
                    state['archive_sha256'] = sha
                    profile = record.get('provenance', {}).get('config', {}).get('values', {}).get('WEB_PROFILE', 'full')
                    state['capture_context'] = capture_context(record, profile)
                    # Byte availability is not a successful build or complete provenance validation.
                    state['build_exit'] = record.get('build_exit') if type(record.get('build_exit')) is int else None
                    for key in ('smoke_ok', 'suite_eligible', 'initial_feedback_completed'):
                        state[key] = record.get(key) if type(record.get(key)) is bool else None
        except (OSError, ValueError, AttributeError, TypeError):
            state = {'status': 'invalid'}
        boundaries[label] = state
    states = [item['status'] for item in boundaries.values()]
    status = ('invalid' if 'invalid' in states else 'complete' if states.count('captured') == 2
              else 'partial' if 'captured' in states else 'unavailable' if 'unavailable' in states else 'absent')
    return dict(summary, status=status, directory=relative, boundaries=boundaries)
