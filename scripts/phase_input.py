"""Validate a completed generation's exact phase archive before isolated grading."""

import hashlib
import gzip
import io
import json
from pathlib import Path, PurePosixPath
import shutil
import stat
import tarfile
import tempfile

from holdout_profile import Experiment, capture_context

BOUNDARIES = ('before-feedback', 'after-repair')
MAX_BYTES = 64 * 1024 * 1024
MAX_FILES = 5000
MAX_TAR_BYTES = MAX_BYTES + MAX_FILES * 8192 + 10240  # Payload plus bounded headers, padding and long paths.
PRIVATE = {'.git', '.arcgen', '.scratch', '__pycache__', 'node_modules'}
RUNTIME_KEYS = set('MODEL VISION_MODEL REQUESTS_PER_MINUTE WORKERS CHECK_SLOTS MAX_OUTPUT_TOKENS '
    'SMALL_TASK_SCENARIOS CACHED_INPUT_FRACTION REQUEST_TIMEOUT STREAM DEADLINE_SECONDS AGENT_REASONING '
    'REASONING SPEC_STAGE SINGLE_AGENT COMPILE_REPAIR_ROUNDS COMPILE_EXTRA_ROUNDS ASSUME_PREFIX_CACHE '
    'COMMAND_TIMEOUT WEB_PROFILE REQUESTED_WEB_PROFILE WAIT_FOR_NETWORK'.split())


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode() + b'\n'


def relative(name):
    if (not isinstance(name, str) or not name or '\\' in name
            or PurePosixPath(name).as_posix() != name or PurePosixPath(name).is_absolute()
            or any(p in ('.', '..') for p in PurePosixPath(name).parts)):
        raise ValueError('Invalid relative evidence path')
    return Path(name)


def read(root, name, limit=MAX_BYTES):
    path = root / relative(name)
    if path.resolve() != path or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError('Evidence must be a regular file without links')
    with path.open('rb') as src:
        raw = src.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Evidence exceeds size limit')
    return raw


def document(root, name):
    value = json.loads(read(root, name, 8 * 1024 * 1024))
    if not isinstance(value, dict):
        raise ValueError('Expected an evidence object')
    return value


def index(files):
    rows = {name: {'sha256': digest(raw), 'bytes': len(raw), 'mode': mode}
            for name, (raw, mode) in files.items()}
    return {'sha256': digest(encoded(rows)), 'files': rows}


def disk_index(root, names, *, logical=False):
    files, size = {}, 0
    for name in sorted(names):
        if len(files) >= MAX_FILES:
            raise ValueError('Too many evidence files')
        raw = read(root, name, MAX_BYTES - size)
        size += len(raw)
        files[name] = raw, 0 if logical else stat.S_IMODE((root / name).stat().st_mode) & 0o777
    return index(files)


def validate(source, label, kit):
    """The caller verifies/prepares kit from pinned Git trees; no generated code is imported."""
    source, kit = source.resolve(), kit.resolve()
    if label not in BOUNDARIES or not (source / 'generation.done').is_file():
        raise ValueError('Phase scoring requires a completed generation and an exact boundary')
    frozen, prepared = document(source, 'frozen.json'), document(kit, 'manifest.json')
    experiment = Experiment.from_record(frozen)
    if (not experiment.phase_artifacts or Experiment.from_record(prepared) != experiment
            or any(frozen.get(k) != prepared.get(k) for k in ('agent', 'upstream', 'task'))):
        raise ValueError('Phase source and pinned scoring kit disagree')
    info = frozen.get('phase_artifacts', {})
    location = relative(info.get('directory'))
    if len(location.parts) != 3 or location.parts[:2] != ('.arcgen', 'phase-artifacts'):
        raise ValueError('Missing exact phase attempt directory')
    app = source / 'app'
    if document(app, (location / 'attempt.json').as_posix()).get('state') not in ('returned', 'interrupted'):
        raise ValueError('Phase attempt is not terminal')
    manifest_name = (location / label / 'manifest.json').as_posix()
    manifest_raw = read(app, manifest_name, 8 * 1024 * 1024)
    manifest = json.loads(manifest_raw)
    if manifest.get('boundary') != label or manifest.get('status') != 'captured':
        raise ValueError('Requested phase was not captured; no final-app fallback')
    observed = info.get('boundaries', {}).get(label, {})
    if observed.get('status') != 'captured' or observed.get('archive_sha256') != manifest.get('archive_sha256'):
        raise ValueError('Frozen phase inventory and manifest disagree')
    provenance = manifest['provenance']
    compiler_names = [name.removeprefix('agent/') for name in prepared['files'] if name.startswith('agent/')]
    if disk_index(kit / 'agent', compiler_names) != provenance['compiler']:
        raise ValueError('Phase compiler bytes or modes differ from pinned release')
    names = provenance['source']['files']
    if 'requirements.yaml' not in names or any('requirements/' + name not in prepared['files'] for name in names):
        raise ValueError('Phase source is outside the pinned requirement input')
    if disk_index(kit / 'requirements', names) != provenance['source']:
        raise ValueError('Phase requirements or image bytes changed')
    config = provenance['config']
    values = config['values']
    if (set(values) != RUNTIME_KEYS or any(type(value) not in (str, int, float, bool, type(None)) for value in values.values())
            or digest(encoded(values)) != config['sha256'] or values.get('WEB_PROFILE') != experiment.web_profile
            or values.get('REQUESTED_WEB_PROFILE') != experiment.web_profile
            or values.get('SPEC_STAGE') is not False or values.get('SINGLE_AGENT') is not True):
        raise ValueError('Phase runtime configuration differs from the selected free-mode experiment')
    context = capture_context(manifest, experiment.web_profile)
    if ('capture_context' in observed and observed['capture_context'] != context
            or experiment.web_profile == 'full-early' and 'capture_context' not in observed):
        raise ValueError('Frozen phase capture context differs from its manifest')
    if context['trigger'] == 'build-probe':
        probe = info.get('probe_outcome')
        if (not isinstance(probe, dict) or probe.get('step') != context['build_step']
                or probe.get('revision') != context['source_revision']
                or probe.get('status') not in ('completed', 'unverified', 'unavailable')
                or any(type(probe.get(k)) is not bool for k in ('feedback_enqueued', 'feedback_response_received'))
                or probe['feedback_response_received'] and not probe['feedback_enqueued']):
            raise ValueError('Early capture is missing its actual probe/feedback outcome')
    vision = app / '.arcgen/vision.json'
    vision_hash = digest(read(app, '.arcgen/vision.json')) if vision.exists() else None
    if vision_hash != provenance['vision_sha256']:
        raise ValueError('Phase image observations changed')
    own = provenance['own_tests']
    if any(relative(name).name != name or not name.endswith('.spec.ts') for name in own['files']):
        raise ValueError('Unexpected own-suite path')
    if {path.name for path in (app / '.arcgen/e2e').glob('*.spec.ts')} != set(own['files']):
        raise ValueError('Persisted own-suite membership changed')
    if disk_index(app / '.arcgen/e2e', own['files'], logical=True) != own:
        raise ValueError('Persisted own suite differs from the phase suite')
    archive_name = (location / label / 'app.tar.gz').as_posix()
    archive_raw = read(app, archive_name, 70 * 1024 * 1024)
    if digest(archive_raw) != manifest['archive_sha256']:
        raise ValueError('Phase archive bytes changed')
    with gzip.GzipFile(fileobj=io.BytesIO(archive_raw)) as compressed:
        tar_raw = compressed.read(MAX_TAR_BYTES + 1)
    if len(tar_raw) > MAX_TAR_BYTES:
        raise ValueError('Decompressed phase archive exceeds size limit')
    fixed = {name.removeprefix('arcgen/template/') for name in compiler_names
             if name.startswith('arcgen/template/') and not name.startswith(
                 ('arcgen/template/frontend/src/', 'arcgen/template/backend/src/'))}
    files, size = {}, 0
    with tarfile.open(fileobj=io.BytesIO(tar_raw), mode='r:') as tar:
        for member in tar:
            path = relative(member.name)
            if (not member.isfile() or member.name in files or len(files) >= MAX_FILES
                    or member.size < 0 or member.size > MAX_BYTES - size
                    or any(p in PRIVATE or p.startswith('.env') for p in path.parts)
                    or not (member.name in fixed or member.name.startswith(
                        ('frontend/src/', 'frontend/public/', 'backend/src/')))):
                raise ValueError('Unexpected or oversized phase archive member')
            raw = tar.extractfile(member).read(member.size + 1)
            if len(raw) != member.size:
                raise ValueError('Truncated phase archive member')
            database_name = member.name.lower().removesuffix('-wal').removesuffix('-shm').removesuffix('-journal')
            if database_name.endswith(('.db', '.sqlite', '.sqlite3')) or raw.startswith(b'SQLite format 3\x00'):
                raise ValueError('Runtime database in phase archive')
            size += len(raw)
            files[member.name] = raw, member.mode
    if not fixed <= files.keys() or index(files) != manifest['app']:
        raise ValueError('Phase app index or required deployment files disagree')
    measured = manifest['measurements']
    own_result = measured.get('stages', {}).get('agent', {}) if label == 'after-repair' else {}
    summary = dict(agent=frozen['agent'], upstream=frozen['upstream'], task=frozen['task'],
        experiment=experiment.metadata(), phase=label, phase_manifest_sha256=digest(manifest_raw),
        source_attempt=location.name,
        **({'capture_context': context} if 'capture_context' in manifest else {}),
        **({'probe_outcome': info.get('probe_outcome')} if experiment.web_profile == 'full-early' else {}),
        app_sha256=manifest['archive_sha256'], build_exit=manifest.get('build_exit'), smoke_ok=manifest.get('smoke_ok'),
        self_passed=own_result.get('after'), self_total=own_result.get('total'), self_test=own_result.get('self_test'), self_listed=None,
        generation_seconds=measured.get('elapsed'), usage=measured.get('usage', {}),
        compilation_total={'generation_seconds': frozen.get('generation_seconds'), 'usage': frozen.get('usage', {})},
        phase_provenance={key: provenance[key]['sha256'] for key in ('source', 'compiler', 'config', 'own_tests')},
        vision_sha256=vision_hash, runtime_config=values,
        suite_eligible=manifest.get('suite_eligible'), initial_feedback_completed=manifest.get('initial_feedback_completed'))
    return archive_raw, summary


def stage(destination, archive, summary):
    """Publish a separate immutable scoring input; never alter generation artifacts."""
    if destination.exists():
        if (document(destination, 'frozen.json') != summary
                or digest(read(destination, 'app.tar.gz', 70 * 1024 * 1024)) != summary['app_sha256']):
            raise ValueError('Existing phase scoring input changed')
        return
    temporary = Path(tempfile.mkdtemp(prefix='.phase-input-', dir=destination.parent))
    try:
        (temporary / 'app.tar.gz').write_bytes(archive)
        (temporary / 'frozen.json').write_bytes(encoded(summary))
        temporary.rename(destination)
    finally:
        shutil.rmtree(temporary, ignore_errors=True)
