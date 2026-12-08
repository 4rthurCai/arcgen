"""Optional, source-only experiment checkpoints. Never supplied to the app session."""

import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import tarfile
import time
import uuid

from arcgen import config, log, web_profile

MAX_BYTES = 64 * 1024 * 1024
MAX_FILES = 5000
PRIVATE = {'.git', '.arcgen', '.scratch', '__pycache__', 'node_modules'}
SAFE_CONFIG = ('MODEL', 'VISION_MODEL', 'REQUESTS_PER_MINUTE', 'WORKERS', 'CHECK_SLOTS',
    'MAX_OUTPUT_TOKENS', 'SMALL_TASK_SCENARIOS', 'CACHED_INPUT_FRACTION', 'REQUEST_TIMEOUT',
    'STREAM', 'DEADLINE_SECONDS', 'AGENT_REASONING', 'REASONING', 'SPEC_STAGE', 'SINGLE_AGENT',
    'COMPILE_REPAIR_ROUNDS', 'COMPILE_EXTRA_ROUNDS', 'ASSUME_PREFIX_CACHE', 'COMMAND_TIMEOUT', 'WEB_PROFILE')
STAGE_FIELDS = ('seconds', 'work_seconds', 'timing', 'usage', 'reason', 'steps', 'before',
    'after', 'total', 'listed', 'scenarios', 'restored', 'skipped', 'estimated_cny',
    'assumed_cached_tokens', 'build_exit', 'exit', 'web_profile', 'self_test')


class CaptureError(ValueError):
    """A fixed diagnostic code, safe to retain without arbitrary exception text."""


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode() + b'\n'


def _private(path):
    return any(part in PRIVATE or part.startswith('.env') for part in path.parts)


def _walk(folder):
    """Do not descend into dependencies or follow links, including directory links."""
    if folder.is_symlink():
        raise CaptureError('symlink_in_capture')
    if not folder.exists():
        return
    for base, dirs, names in os.walk(folder, followlinks=False):
        dirs[:] = sorted(name for name in dirs if not _private(Path(name)))
        for name in dirs:
            if (Path(base) / name).is_symlink():
                raise CaptureError('symlink_in_capture')
        for name in sorted(names):
            if not _private(Path(name)):
                yield Path(base) / name


def _read(root, paths):
    """Bound the entire capture; refusing it is safer than publishing a partial app."""
    result, size = {}, 0
    secret = os.environ.get('OPENAI_API_KEY', '').encode()
    for path in sorted(set(paths)):
        relative = path.relative_to(root)
        if _private(relative):
            continue
        if path.resolve() != path or not stat.S_ISREG(path.lstat().st_mode):
            raise CaptureError('non_regular_capture_file')
        if len(result) >= MAX_FILES:
            raise CaptureError('capture_file_limit')
        with path.open('rb') as handle:
            raw = handle.read(MAX_BYTES - size + 1)
        size += len(raw)
        if size > MAX_BYTES:
            raise CaptureError('capture_byte_limit')
        if secret and secret in raw:
            raise CaptureError('credential_in_capture')
        result[relative.as_posix()] = (raw, stat.S_IMODE(path.stat().st_mode) & 0o777)
    return result


def _index(files):
    manifest = {name: {'sha256': _hash(raw), 'bytes': len(raw), 'mode': mode}
                for name, (raw, mode) in files.items()}
    return {'sha256': _hash(_json(manifest)), 'files': manifest}


def _app(output):
    template = Path(__file__).parent / 'template'
    # The scaffold's fixed deployment files plus every model-owned source/asset.
    paths = [output / p.relative_to(template) for p in _walk(template)
             if not p.relative_to(template).as_posix().startswith(('frontend/src/', 'backend/src/'))]
    for folder in ('frontend/src', 'frontend/public', 'backend/src'):
        paths.extend(_walk(output / folder))
    files = _read(output, paths)
    for name, (raw, _) in files.items():
        lowered = name.lower()
        base = lowered.removesuffix('-wal').removesuffix('-shm').removesuffix('-journal')
        if base.endswith(('.db', '.sqlite', '.sqlite3')) or raw.startswith(b'SQLite format 3\x00'):
            raise CaptureError('database_in_source_capture')
    return files


def _provenance(requirements_dir, tree, output, tests):
    source_paths = [requirements_dir / 'requirements.yaml']
    for name in tree.image_references() if tree is not None else []:
        path = requirements_dir / name
        if not path.resolve().is_relative_to(requirements_dir):
            raise CaptureError('reference_outside_input')
        source_paths.append(path)
    compiler = Path(__file__).parent.resolve()
    release = _read(compiler.parent, [compiler.parent / 'main.py', compiler.parent / 'requirements.txt', *_walk(compiler)])
    effective = {name: getattr(config, name) for name in SAFE_CONFIG}
    effective['REQUESTED_WEB_PROFILE'] = config.WEB_PROFILE
    effective['WEB_PROFILE'] = web_profile.name()
    effective['WAIT_FOR_NETWORK'] = os.getenv('ARC_WAIT_FOR_NETWORK') == '1'
    vision = output / '.arcgen/vision.json'
    return {'source': _index(_read(requirements_dir, source_paths)), 'compiler': _index(release),
        'config': {'sha256': _hash(_json(effective)), 'values': effective},
        'vision_sha256': _hash(vision.read_bytes()) if vision.is_file() else None,
        'own_tests': _index({name: (text.encode(), 0) for name, text in sorted(tests.items())})}


def measurements(report):
    """Usage already identifies overlapping writer phases; don't subtract wall time for their cost."""
    return {'elapsed': report.get('elapsed'), 'network_pause_seconds': report.get('network_pause_seconds'),
        'usage': report.get('usage', {}),
        'stages': {name: {**{key: row[key] for key in STAGE_FIELDS if key in row},
                         **({'checker_failed': True} if row.get('checker_error') else {})}
                   for name, row in report.get('stages', {}).items()}}


class Recorder:
    def __init__(self, output, requirements_dir):
        self.output, self.source = output.resolve(), requirements_dir.resolve()
        self.directory = self.output / '.arcgen/phase-artifacts' / uuid.uuid4().hex
        self.started, self.captures = time.monotonic(), {}
        self.pending = self.basis = None
        self.initial_yaml = _index(_read(self.source, [self.source / 'requirements.yaml']))
        self.initial_runtime = _provenance(self.source, None, self.output, {})
        self.directory.mkdir(parents=True, mode=0o700)
        self.finish({}, state='running')

    def pin_source(self, tree):
        """Called just after parsing and before vision reads its images."""
        if self.pending is not None:
            return
        current = _provenance(self.source, tree, self.output, {})
        if current['source']['files']['requirements.yaml'] != self.initial_yaml['files']['requirements.yaml']:
            raise CaptureError('requirements_changed_during_ingestion')
        for key in ('compiler', 'config'):
            if current[key] != self.initial_runtime[key]:
                raise CaptureError('runtime_changed_during_ingestion')
        self.pending = current

    def seal(self, tree):
        """Called after vision, before any app generation; later input changes invalidate a capture."""
        if self.basis is not None:
            return
        if self.pending is None:
            raise CaptureError('source_provenance_not_pinned')
        current = _provenance(self.source, tree, self.output, {})
        for key in ('source', 'compiler', 'config'):
            if current[key] != self.pending[key]:
                raise CaptureError('provenance_changed_during_ingestion')
        self.basis = current

    def finish(self, report, *, state):
        record = {'state': state, 'seconds': round(time.monotonic() - self.started, 3),
            'captures': self.captures, 'measurements': measurements(report)}
        temp = self.directory / 'attempt.tmp'
        temp.write_bytes(_json(record))
        temp.replace(self.directory / 'attempt.json')

    def capture(self, label, tree, report, built, tests, *, suite_eligible, feedback_completed=None, context=None):
        if label not in ('before-feedback', 'after-repair'):
            raise ValueError('Unknown capture boundary')
        if label in self.captures:
            return self.captures[label]  # Never reconstruct an earlier boundary from later bytes.
        target = self.directory / label
        temp = self.directory / ('.' + label + '-' + uuid.uuid4().hex)
        temp.mkdir(mode=0o700)
        started = time.monotonic()
        manifest = {'boundary': label, 'suite_eligible': suite_eligible, 'initial_feedback_completed': feedback_completed,
            'build_exit': built.get('build_exit'), 'smoke_ok': built.get('smoke', {}).get('ok'),
            'measurements': measurements(report),
            'capture_context': context or {'trigger': 'build-complete' if label == 'before-feedback' else 'after-repair'}}
        try:
            provenance = _provenance(self.source, tree, self.output, tests)
            if self.basis is None:
                raise CaptureError('source_provenance_not_sealed')
            for key in ('source', 'compiler', 'config', 'vision_sha256'):
                if provenance[key] != self.basis[key]:
                    raise CaptureError('provenance_changed_after_ingestion')
            app = _app(self.output)
            archive = temp / 'app.tar.gz'
            with tarfile.open(archive, 'w:gz') as tar:
                for name, (raw, mode) in app.items():
                    info = tarfile.TarInfo(name)
                    info.size, info.mode = len(raw), mode
                    tar.addfile(info, io.BytesIO(raw))
            manifest.update(status='captured', app=_index(app), provenance=provenance,
                            archive_sha256=_hash(archive.read_bytes()))
        except Exception as error:
            shutil.rmtree(temp)
            temp.mkdir(mode=0o700)
            # No partial archive and no arbitrary exception text (which can contain credentials).
            manifest.update(status='unavailable', error_type=type(error).__name__)
            if isinstance(error, CaptureError):
                manifest['error_code'] = str(error)
            log.info(f'phase artifact {label} unavailable: {type(error).__name__}')
        manifest['capture_seconds'] = round(time.monotonic() - started, 3)
        (temp / 'manifest.json').write_bytes(_json(manifest))
        temp.rename(target)
        self.captures[label] = {'status': manifest['status'], 'directory': label}
        self.finish(report, state='running')
        return self.captures[label]


def start(output, requirements_dir):
    if os.getenv('ARC_PHASE_ARTIFACTS') != '1':
        return None
    try:
        return Recorder(output, requirements_dir)
    except Exception as error:
        log.info(f'phase artifacts unavailable: {type(error).__name__}')
        return None
