"""Single local repair on a retained app, with a separate regression replay and frozen Linux grade."""

import argparse
from contextlib import contextmanager
import fcntl
import io
import json
from pathlib import Path
import shutil
import socket
import subprocess
import tarfile
from tempfile import TemporaryDirectory

from compare_results import compare, load_run
from final_controls import summary
from final_input import archive_files, evidence, fixed_final, host
from holdout_profile import compiler_launch
from local_lanes import model_lane
from probe_final import INSTALL, deployment, materialize, observe
from repair_holdout import archive_index
from arcgen import browser_check, cold_repair

COMPILER = 'fd2ff68f7c6db625c3d28c82a0aeb4e9e9be2b96'
SELECTION = host.ROOT / 'benchmarks/stage-evaluation/github-final.json'
ADAPTER = SELECTION.with_suffix('.cjs')
CHILD = Path(__file__).with_name('final_repair_child.py')
LIMITS = dict(estimated_cny=1.25, seconds=4200, entries=48)
STAGE = 'retained-app-diagnostic-repair'


def harness_pin(harness):
    modules = harness / 'node_modules'
    if evidence.document(modules / '@playwright/test', 'package.json')['version'] != browser_check.VERSION:
        raise ValueError('Use the pinned browser harness')
    return evidence.digest(evidence.encoded({str(p.relative_to(modules)): host.data_hash(p)
        for p in sorted(modules.rglob('*')) if p.is_file()}))


def bind(harness, packet, baseline):
    host.verify_kit()
    manifest = evidence.document(host.KIT, 'manifest.json')['files']
    inputs = {k: v for k, v in manifest.items() if k.startswith(('requirements/', 'grader/'))}
    if inputs != baseline['inputs']:
        raise ValueError('Source or grader differs from original run')
    modules = 'compare_results final_controls final_input holdout_profile local_lanes probe_final repair_holdout ' \
              'phase_input sheet_holdout evaluate'
    files = [SELECTION, ADAPTER, CHILD, Path(__file__), CHILD.with_name('upstream_grader.cjs'),
             *(CHILD.with_name(name + '.py') for name in modules.split())]
    return dict(compiler=host.AGENT, stage=STAGE, limits=LIMITS, packet=evidence.digest(evidence.encoded(packet)),
                kit=host.data_hash(host.KIT / 'manifest.json'), adapter=host.data_hash(ADAPTER),
                controller={path.name: host.data_hash(path) for path in files},
                harness=harness_pin(harness))


def snapshot(root, packet, expected):
    if root.resolve() != root:
        raise ValueError('Expected a plain application directory')
    files = cold_repair.app_files(root, packet['runtime']['names'])
    index = evidence.index(files)
    if index['sha256'] != expected:
        raise ValueError('Application changed outside observation')
    for name in packet['runtime']['names']:
        if packet['app']['files'].get(name) != index['files'].get(name):
            raise ValueError('Fixed file changed')
    return files


def observe_one(files, packet, pins, harness):
    if harness_pin(harness) != pins['harness']:
        raise ValueError('Playwright changed')
    current = dict(packet, app=evidence.index(files))
    raw = observe(files, current, ADAPTER, pins['adapter'], harness)
    return dict(app=current['app']['sha256'], raw=raw, report=summary(raw))


def serve(channel, app, packet, pins, harness, mode):
    channel.settimeout(6 * 3600)
    with channel.makefile('rb') as reader:
        count = 0
        while line := reader.readline(100):
            count += 1
            key = line.decode('ascii').strip().split(' ')[-1]
            tag = f'{count} {key}'
            if count > 160 or len(key) != 64 or line != (tag + '\n').encode():
                raise ValueError('Invalid control request')
            files = snapshot(app, packet, key)
            if count == 1 and key != packet['app']['sha256']:
                raise ValueError('Initial control input changed')
            try:
                result = observe_one(files, packet, pins, harness)
            except (RuntimeError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
                if count == 1 or host.data_hash(ADAPTER) != pins['adapter']:
                    raise
                result = dict(app=key, error_type=type(exc).__name__,
                    report=dict(tests={}, passed=0, total=0, runner_error='Local probe incomplete. Check build and flows.'))
            snapshot(app, packet, key)
            with (host.RUN / f'{mode}-probes.jsonl').open('a') as out:
                out.write(json.dumps(dict(result, sequence=count)) + '\n')
            channel.sendall((json.dumps(dict(tag=tag, report=result['report'])) + '\n').encode())
    return count


@contextmanager
def socket_pair():
    parent, peer = socket.socketpair()
    with parent, peer:
        yield parent, peer


def launch(mode, app, files, packet, pins, harness, expected=None, url=None):
    current = dict(packet, app=evidence.index(files))
    if mode == 'own':
        current['url'] = url
    else:
        materialize(app, files, current)
    local = app / '.arcgen/harness'
    shutil.copytree(harness / 'node_modules', local / 'node_modules', symlinks=True)
    (local / 'browsers').symlink_to(host.BROWSERS, target_is_directory=True)
    shutil.copyfile(host.KIT / 'agent/arcgen/browse_write.cjs', local / 'browse_write.cjs')
    profile, env = host.sandbox(app), host.environment()
    code = evidence.read(CHILD.parent, CHILD.name)
    if evidence.digest(code) != pins['controller'][CHILD.name]:
        raise ValueError('Worker changed')
    if mode != 'own':
        del current['own_tests']
        current.update(limits=LIMITS, expected=expected)
    payload = evidence.encoded(current)
    with (host.RUN / f'{mode}.log').open('a') as log, socket_pair() as pair:
        parent, peer = pair
        if mode != 'own':
            subprocess.run([*profile, *INSTALL], cwd=app, env=env, timeout=240,
                           stdout=log, stderr=subprocess.STDOUT, check=True)
            snapshot(app, packet, current['app']['sha256'])
        command = ['env', 'ARC_SPEC=0', 'ARC_SINGLE_AGENT=1', 'ARC_MODEL=deepseek-flash',
            'ARC_AGENT_REASONING=low', 'ARC_REASONING=low', 'ARC_RPM=10', 'ARC_STREAM=1',
            *profile, str(host.ROOT / '.venv/bin/python'), '-u', '-c', code.decode(),
            mode, str(app), str(host.KIT / 'requirements'), str(peer.fileno())]
        if mode == 'repair':
            command = compiler_launch(host.ROOT / '.env', host.RUN / 'repair.started', command, host.EXPERIMENT)
        with subprocess.Popen(command, cwd=host.KIT / 'agent', env=env, stdin=subprocess.PIPE,
                              stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                              pass_fds=() if mode == 'own' else (peer.fileno(),)) as child:
            peer.close()
            try:
                child.stdin.write(payload)
                child.stdin.close()
                probes = 0 if mode == 'own' else serve(parent, app, packet, pins, harness, mode)
                if child.wait(timeout=1200 if mode == 'own' else 60):
                    raise RuntimeError(f'{mode} worker failed. Inspect local {mode}.log')
            finally:
                if child.poll() is None:
                    host.stop_process(child)
    report = evidence.document(app, '.arcgen/report.json')
    if mode == 'own':
        if (report['app'] != current['app']['sha256'] or len(report['tests']) != host.EXPECTED
                or any(type(v) is not bool for v in report['tests'].values())):
            raise ValueError('Own-suite membership or app changed')
    elif (report['probes'] != probes or not probes or report['dry'] != (mode == 'dry')
          or mode == 'dry' and (report['entries'] or report['app'] != packet['app'])
          or mode == 'repair' and (report['initial'] != expected or not 0 < report['entries'] <= LIMITS['entries'])):
        raise ValueError('Unverified repair evidence')
    return report


def disposable(mode, files, packet, pins, harness):
    with TemporaryDirectory(dir=host.RUN, prefix=mode + '-') as temp:
        if mode == 'own':
            with deployment(files, dict(packet, app=evidence.index(files))) as url:
                return launch(mode, Path(temp), files, packet, pins, harness, url=url)
        return launch(mode, Path(temp), files, packet, pins, harness)


def freeze(report, packet, pins):
    files = snapshot(host.APP, packet, report['app']['sha256'])
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as archive:
        for name, (raw, mode) in sorted(files.items()):
            member = tarfile.TarInfo(name)
            member.size, member.mode = len(raw), mode
            archive.addfile(member, io.BytesIO(raw))
    raw = buf.getvalue()
    if archive_index(raw, packet) != report['app']:
        raise ValueError('Terminal snapshot mismatch')
    with (host.RUN / 'app.tar.gz').open('xb') as target:
        target.write(raw)
    host.save(host.RUN / 'report.json', report)
    host.save(host.RUN / 'frozen.json', dict(agent=host.AGENT, task=host.TASK, upstream=host.BENCH,
        app_sha256=evidence.digest(raw), evaluation_stage=STAGE, experiment=host.EXPERIMENT.metadata(),
        repair_origin=packet['provenance'], repair_stop_reason=report['repair']['reason'],
        repair_seconds=report['seconds'], usage=report['usage'], pins=pins,
        preflight_sha256=host.data_hash(host.RUN / 'preflight.json'),
        report_sha256=host.data_hash(host.RUN / 'report.json')))


def regressions(before, after):
    if (not isinstance(before, dict) or not isinstance(after, dict) or len(before) != host.EXPECTED
            or before.keys() != after.keys() or any(type(v) is not bool for row in (before, after) for v in row.values())):
        raise ValueError('Retained suite outcomes or membership changed')
    return [k for k, ok in before.items() if ok and not after[k]]


def finish(packet, pins, baseline, harness, preflight):
    raw = evidence.read(host.RUN, 'app.tar.gz')
    frozen = evidence.document(host.RUN, 'frozen.json')
    report = evidence.document(host.RUN, 'report.json')
    if (frozen['pins'] != pins or frozen['app_sha256'] != evidence.digest(raw)
            or frozen['preflight_sha256'] != host.data_hash(host.RUN / 'preflight.json')
            or frozen['report_sha256'] != host.data_hash(host.RUN / 'report.json')
            or archive_index(raw, packet) != report['app'] or report['initial'] != preflight['dry']['initial']):
        raise ValueError('Invalid frozen evidence')
    if report['app'] == packet['app']:
        print('Unchanged application. No independent regrade.')
        return
    files = archive_files(raw, packet['runtime'])
    if not (host.RUN / 'audit.json').exists():
        final = observe_one(files, packet, pins, harness)
        original, own = preflight['own']['tests'], disposable('own', files, packet, pins, harness)['tests']
        host.save(host.RUN / 'audit.json', dict(final=final, own=own,
            regressions=regressions(original, own)))
        host.save(host.RUN / 'audit-binding.json', dict(archive=frozen['app_sha256'],
            preflight=frozen['preflight_sha256'], audit=host.data_hash(host.RUN / 'audit.json')))
    audit = evidence.document(host.RUN, 'audit.json')
    if (audit['final']['app'] != report['app']['sha256'] or summary(audit['final']['raw']) != audit['final']['report']
            or evidence.document(host.RUN, 'audit-binding.json') != dict(archive=frozen['app_sha256'],
                preflight=frozen['preflight_sha256'], audit=host.data_hash(host.RUN / 'audit.json'))
            or audit['regressions'] != regressions(preflight['own']['tests'], audit['own'])
            or bind(harness, packet, baseline) != pins):
        raise ValueError('Final controls changed')
    if not (host.RUN / 'result.json').exists():
        image = subprocess.check_output(['docker', 'image', 'inspect', '--format={{.Id}}', host.LINUX_IMAGE],
                                        text=True, timeout=30, env=host.environment()).strip()
        with (host.RUN / 'grading.started').open('x') as marker:
            json.dump(dict(image=image, wrapper=pins['controller']['upstream_grader.cjs'],
                           archive=frozen['app_sha256']), marker)
        host.score(host.KIT / 'grader/arc-bench' / host.TASK / 'tests', host.EXPECTED, diagnostic=True)
    delta = compare(baseline, load_run(host.RUN, host.EXPECTED))
    host.save(host.RUN / 'comparison.json', delta)
    print('Independent comparison', delta['counts'])


def run(mode, harness):
    case = evidence.document(SELECTION.parent, SELECTION.name)
    raw, packet, baseline = fixed_final(case)
    files = archive_files(raw, packet['runtime'], directories=True)
    if not (host.KIT / 'manifest.json').exists():
        host.prepare(host.UPSTREAM)
    pins = bind(harness, packet, baseline)
    path = host.RUN / 'preflight.json'
    if mode == 'prepare' and not path.exists():
        dry = disposable('dry', files, packet, pins, harness)
        own = disposable('own', files, packet, pins, harness)
        if bind(harness, packet, baseline) != pins:
            raise ValueError('Preflight changed')
        host.save(path, dict(pins=pins, dry=dry, own=own))
    preflight = evidence.document(host.RUN, path.name)
    if preflight['pins'] != pins:
        raise ValueError('Different control or input since preflight')
    initial = preflight['dry']['initial']
    if (preflight['own']['app'] != packet['app']['sha256'] or preflight['dry']['app'] != packet['app']
            or preflight['dry']['entries'] or not preflight['dry']['dry']):
        raise ValueError('Invalid baseline')
    regressions(preflight['own']['tests'], preflight['own']['tests'])
    print('Initial diagnostics', initial['passed'], '/', initial['total'],
          'retained replay', sum(preflight['own']['tests'].values()), '/', host.EXPECTED, flush=True)
    if mode == 'prepare':
        return
    if mode == 'repair':
        with model_lane(host.RUN.parent, 'repair', blocking=False):
            if (host.RUN / 'repair.started').exists():
                raise ValueError('Single session already started. No second model launch.')
            host.APP.mkdir()
            report = launch('repair', host.APP, files, packet, pins, harness, initial)
            freeze(report, packet, pins)
    finish(packet, pins, baseline, harness, preflight)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['prepare', 'repair', 'finish'])
    parser.add_argument('--harness', type=Path, required=True)
    args = parser.parse_args()
    host.TASK, host.AGENT = 'github', COMPILER
    host.RUN = host.ROOT / 'outputs' / f'final-repair-{host.TASK}-{host.AGENT[:12]}'
    host.KIT, host.APP = host.RUN / 'kit', host.RUN / 'app'
    host.RUN.mkdir(exist_ok=True)
    with (host.RUN / 'run.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(args.mode, args.harness.resolve())


if __name__ == '__main__':
    main()
