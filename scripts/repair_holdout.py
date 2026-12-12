#!/usr/bin/env python3
"""Repair a fixed old app, then score it with the unchanged final Linux benchmark."""

import argparse
import fcntl
import gzip
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile

from compare_results import compare, load_run
from holdout_profile import Experiment, capture_context, compiler_launch
from local_lanes import model_lane
import phase_input
import sheet_holdout as host

COHORT = host.ROOT / 'benchmarks/stage-evaluation/cases.json'


def select(name):
    cohort = phase_input.document(COHORT.parent, COHORT.name)
    if (cohort['schema'] != 1 or cohort['upstream'] != host.BENCH
            or cohort['grader_image'] != host.LINUX_IMAGE or cohort['expected_tests_per_task'] != 100):
        raise ValueError('Unsupported fixed repair cohort')
    matches = [case for case in cohort['cases'] if case['id'] == name]
    if len(matches) != 1:
        raise ValueError('Select exactly one indexed repair case')
    return matches[0]


def runtime_inventory(compiler, requirements):
    # Only verified compiler source is imported, never generated application code.
    program = ('import json,sys; from pathlib import Path; from arcgen import free_scaffold,requirements; '
        'spec=free_scaffold.spec(requirements.load(Path(sys.argv[1]))); '
        'print(json.dumps(dict(names=sorted(free_scaffold.fixed(free_scaffold.owned(spec))), '
        'starters=free_scaffold.STARTERS, required=sorted(getattr(free_scaffold,"REQUIRED_STARTERS",())))))')
    return json.loads(subprocess.check_output([str(host.ROOT / '.venv/bin/python'), '-c', program,
        str(requirements)], cwd=compiler, env=host.environment(), text=True))


def fixed_input(case):
    source = host.ROOT / phase_input.relative(case['source_run'])
    kit = source / 'kit'
    archive, record = phase_input.validate(source, case['phase'], kit)
    for key in ('task', 'source_attempt', 'app_sha256', 'phase_manifest_sha256', 'phase_provenance'):
        if record[key] != case[key]:
            raise ValueError('Indexed repair input changed: ' + key)
    if record['agent'] != case['source_compiler'] or record['upstream'] != host.BENCH:
        raise ValueError('Indexed origin compiler/upstream mismatch')
    context = record.get('capture_context') or capture_context({'boundary': case['phase']},
        Experiment.from_record(record).web_profile)
    if context != case['capture_context'] or context['trigger'] != 'build-complete':
        raise ValueError('Cold repair requires a build-complete input, not an early probe')
    baseline = load_run(host.ROOT / phase_input.relative(case['grade_run']), 100)
    if (baseline['result']['app_sha256'] != record['app_sha256']
            or {key: baseline['result'][key] for key in ('passed', 'total')} != case['independent_baseline']):
        raise ValueError('Independent baseline differs from the fixed app')
    runtime = runtime_inventory(kit / 'agent', kit / 'requirements')
    with tarfile.open(fileobj=io.BytesIO(archive), mode='r:gz') as tar:
        files = {member.name: (tar.extractfile(member).read(), member.mode) for member in tar}
    tests = {path.name: path.read_bytes().decode('utf-8') for path in (source / 'app/.arcgen/e2e').glob('*.spec.ts')}
    vision = source / 'app/.arcgen/vision.json'
    provenance = {**record['phase_provenance'], 'vision_sha256': record['vision_sha256'],
        'app_sha256': record['app_sha256'], 'origin_compiler': record['agent'],
        'phase_manifest_sha256': record['phase_manifest_sha256']}
    packet = dict(schema=1, app=phase_input.index(files), runtime=runtime, own_tests=tests,
        vision=vision.read_bytes().decode('utf-8') if vision.exists() else None, provenance=provenance)
    return archive, packet, baseline


def identity(case, packet):
    return dict(schema=1, evaluation_stage='cold-repair', case=case['id'], candidate=host.AGENT,
        upstream=host.BENCH, packet_sha256=phase_input.digest(phase_input.encoded(packet)),
        origin=packet['provenance'], feedback_harness='candidate', cold_session=True)


def prepare(case, packet, baseline):
    if not (host.KIT / 'manifest.json').exists():
        host.prepare(host.UPSTREAM)
    host.verify_kit()
    if not (host.KIT / 'agent/arcgen/cold_repair.py').is_file():
        raise ValueError('Candidate does not support isolated cold repair')
    expected = identity(case, packet)
    path = host.RUN / 'cold-input.json'
    if path.exists() and phase_input.document(host.RUN, path.name) != expected:
        raise ValueError('Existing cold-repair identity differs')
    host.save(path, expected)
    inputs = {name: digest for name, digest in phase_input.document(host.KIT, 'manifest.json')['files'].items()
              if name.startswith(('requirements/', 'grader/'))}
    if inputs != baseline['inputs']:
        raise ValueError('Candidate requirement/grader inputs differ from the fixed baseline')


def repair(archive, packet):
    if host.APP.exists():
        raise ValueError('Cold repair requires an unused application directory')
    with tarfile.open(fileobj=io.BytesIO(archive), mode='r:gz') as tar:
        tar.extractall(host.APP, filter='data')  # Already checked by phase_input.validate.
    browser = host.APP / '.arcgen/harness/browsers'
    browser.mkdir(parents=True)
    for folder in host.BROWSERS.iterdir():
        if folder.name.startswith(('chromium-', 'chromium_headless_shell-', 'ffmpeg-')):
            (browser / folder.name).symlink_to(folder, target_is_directory=True)
    python = str(host.ROOT / '.venv/bin/python')
    # Model credentials are loaded only by the established isolated child launcher.
    launch = compiler_launch(host.ROOT / '.env', host.RUN / 'repair.started', [
        *host.sandbox(host.APP), 'env', 'ARC_SPEC=0', 'ARC_SINGLE_AGENT=1', python, '-u', '-m',
        'arcgen.cold_repair', str(host.KIT / 'requirements'), '--output-dir', str(host.APP)], Experiment())
    with (host.RUN / 'repair.log').open('a') as log:
        subprocess.run(launch, input=phase_input.encoded(packet), cwd=host.KIT / 'agent',
            env=host.environment(), stdout=log, stderr=subprocess.STDOUT, check=True)
    (host.RUN / 'repair.done').touch(exist_ok=False)


def archive_files(raw, runtime, *, directories=False):
    # Recheck every member, not only a report-supplied aggregate hash.
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as compressed:
        tar_raw = compressed.read(phase_input.MAX_TAR_BYTES + 1)
    if len(tar_raw) > phase_input.MAX_TAR_BYTES:
        raise ValueError('Decompressed cold-repair archive exceeds size limit')
    with tarfile.open(fileobj=io.BytesIO(tar_raw), mode='r:') as archive:
        files, dirs, size = {}, set(), 0
        for member in archive:
            name = phase_input.relative(member.name).as_posix()
            if (name == '.' or name in files or name in dirs or len(files) + len(dirs) >= phase_input.MAX_FILES
                    or member.mode & ~0o777 or member.size < 0 or member.size > phase_input.MAX_BYTES - size
                    or any(part in phase_input.PRIVATE or part.startswith('.env') for part in Path(name).parts)):
                raise ValueError('Unexpected cold-repair archive member')
            if directories and member.isdir() and not member.size:
                dirs.add(name)
                continue
            if (not member.isfile() or name not in runtime['names'] and not name.startswith(
                        ('frontend/src/', 'backend/src/', 'frontend/public/'))):
                raise ValueError('Unexpected cold-repair archive member')
            content = archive.extractfile(member).read(member.size + 1)
            base = name.lower().removesuffix('-wal').removesuffix('-shm').removesuffix('-journal')
            if (len(content) != member.size or base.endswith(('.db', '.sqlite', '.sqlite3'))
                    or content.startswith(b'SQLite format 3\x00')):
                raise ValueError('Invalid or database member in cold-repair archive')
            files[name] = content, member.mode
            size += len(content)
    parents = {p.as_posix() for name in files for p in Path(name).parents}
    if not files or dirs - parents or parents.intersection(files):
        raise ValueError('Unexpected cold-repair archive structure')
    return files


def archive_index(raw, packet):
    files = archive_files(raw, packet['runtime'])
    index = phase_input.index(files)
    for name in packet['runtime']['names']:
        original, current = packet['app']['files'].get(name), index['files'].get(name)
        if current != original:
            raise ValueError('Historical runtime changed in final archive: ' + name)
    return index


def freeze(case, packet):
    report = phase_input.document(host.APP, '.arcgen/report.json')
    stages = report.get('stages', {})
    agent, final = stages.get('agent', {}), stages.get('final', {})
    if (report.get('evaluation_stage') != 'cold-repair' or report.get('terminal') is not True
            or report.get('runtime_preserved') is not True or report.get('repair_input') != packet['provenance']
            or {'modules', 'build', 'acceptance_generation'} & stages.keys()
            or not isinstance(agent.get('reason'), str) or not agent['reason']
            or agent.get('web_profile') != 'full' or type(final.get('build_exit')) is not int):
        raise ValueError('No verified terminal cold-repair report; no grade recorded')
    raw = phase_input.read(host.APP, '.arcgen/cold-app.tar.gz', 70 * 1024 * 1024)
    if phase_input.digest(raw) != report['app_sha256'] or archive_index(raw, packet) != report['app']:
        raise ValueError('Cold-repair archive differs from its report')
    (host.RUN / 'app.tar.gz').write_bytes(raw)
    frozen = dict(agent=host.AGENT, upstream=host.BENCH, task=case['task'], app_sha256=report['app_sha256'],
        experiment=Experiment().metadata(), evaluation_stage='cold-repair', repair_origin=identity(case, packet),
        build_exit=final['build_exit'], smoke_ok=(final.get('smoke') or {}).get('ok'), repair_stop_reason=agent['reason'],
        self_initial={key: stages['acceptance_initial'].get(key) for key in ('passed', 'total', 'runner_error', 'build_error', 'server_error')},
        self_passed=agent.get('after'), self_total=agent.get('total'), self_test=agent.get('self_test'),
        self_listed=stages['frozen_suite']['listed'], generation_seconds=report['elapsed'], usage=report['usage'],
        observed_web_profiles={'agent': 'full'}, web_profile_confirmation='confirmed',
        unchanged=report['app'] == packet['app'])
    host.save(host.RUN / 'frozen.json', frozen)
    return frozen


def verified_frozen(case, packet):
    frozen = phase_input.document(host.RUN, 'frozen.json')
    if (frozen.get('evaluation_stage') != 'cold-repair' or frozen.get('repair_origin') != identity(case, packet)
            or (frozen.get('agent'), frozen.get('upstream'), frozen.get('task')) != (host.AGENT, host.BENCH, case['task'])
            or type(frozen.get('build_exit')) is not int or not isinstance(frozen.get('repair_stop_reason'), str)
            or type(frozen.get('unchanged')) is not bool):
        raise ValueError('Frozen repair belongs to a different or incomplete measurement')
    raw = phase_input.read(host.RUN, 'app.tar.gz', 70 * 1024 * 1024)
    if phase_input.digest(raw) != frozen.get('app_sha256'):
        raise ValueError('Frozen cold-repair archive hash changed')
    if frozen['unchanged'] != (archive_index(raw, packet) == packet['app']):
        raise ValueError('Frozen unchanged claim differs from the actual app')
    return frozen


def work(case):
    archive, packet, baseline = fixed_input(case)
    prepare(case, packet, baseline)
    if (host.RUN / 'result.json').exists():
        verified_frozen(case, packet)
        completed = load_run(host.RUN, 100)
        if (completed['frozen'].get('evaluation_stage') != 'cold-repair'
                or completed['frozen'].get('repair_origin') != identity(case, packet)):
            raise ValueError('Completed result belongs to another cold-repair input')
        host.save(host.RUN / 'comparison.json', compare(baseline, completed))
        print('Completed result:', host.RUN / 'result.json', flush=True)
        return
    if not (host.RUN / 'frozen.json').exists():
        if not (host.RUN / 'repair.done').exists():
            if (host.RUN / 'repair.started').exists():
                raise RuntimeError('Earlier cold repair was interrupted; no second paid run started')
            print('Waiting for the repair lane and any active legacy generation.', flush=True)
            with model_lane(host.RUN.parent, 'repair'):
                host.verify_kit()
                repair(archive, packet)
        frozen = freeze(case, packet)
    else:
        frozen = verified_frozen(case, packet)
    if frozen['unchanged']:
        print(f'Application unchanged; retained independent baseline {baseline["result"]["passed"]}/100. '
              'No repeated grader run.', flush=True)
        host.save(host.RUN / 'unchanged.json', dict(app_unchanged=True, baseline=case['grade_run'],
            independent_baseline=case['independent_baseline'], repair_origin=identity(case, packet)))
        return
    host.verify_kit()
    subprocess.run(['docker', 'image', 'inspect', host.LINUX_IMAGE], env=host.environment(),
                   stdout=subprocess.DEVNULL, check=True)
    if (host.RUN / 'grading.started').exists():
        raise RuntimeError('Independent grading was already attempted; inspect it before any repeat')
    (host.RUN / 'grading.started').touch(exist_ok=False)
    host.score(host.KIT / 'grader/arc-bench' / case['task'] / 'tests', 100, diagnostic=True)
    host.save(host.RUN / 'comparison.json', compare(baseline, load_run(host.RUN, 100)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', required=True)
    parser.add_argument('--revision', default='HEAD')
    parser.add_argument('--prepare', action='store_true', help='Validate and freeze inputs without model calls or scoring')
    parser.add_argument('--worker', type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    case = select(args.case)
    host.AGENT = subprocess.check_output(['git', '-C', host.ROOT, 'rev-parse', '--verify', '--end-of-options',
        args.revision + '^{commit}'], text=True).strip()
    host.TASK, host.EXPERIMENT = case['task'], Experiment()
    host.RUN = host.ROOT / 'outputs' / f'cold-repair-{case["id"]}-{host.AGENT[:12]}'
    host.KIT, host.APP = host.RUN / 'kit', host.RUN / 'app'
    host.RUN.mkdir(parents=True, exist_ok=True)
    if args.worker is not None:
        import os
        os.fstat(args.worker)
        work(case)
        return
    with (host.RUN / 'run.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('Already running:', host.RUN / 'run.log')
            return
        if args.prepare:
            _, packet, baseline = fixed_input(case)
            prepare(case, packet, baseline)
            print('Prepared without model calls:', host.RUN)
            return
        with (host.RUN / 'run.log').open('a') as log:
            worker = subprocess.Popen([str(host.ROOT / '.venv/bin/python'), __file__, '--case', case['id'],
                '--revision', host.AGENT, '--worker', str(lock.fileno())], pass_fds=(lock.fileno(),),
                cwd=host.ROOT, env=host.environment(), start_new_session=True,
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        print(f'Cold-repair worker PID {worker.pid}. Progress: {host.RUN / "run.log"}')
        print('Model progress:', host.RUN / 'repair.log')


if __name__ == '__main__':
    main()
