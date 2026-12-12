"""Run inside the verified compiler kit. Only the separate replay receives old test bodies."""

from contextlib import nullcontext
import json
import os
from pathlib import Path
import socket
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

from arcgen import acceptance, agent, checks, cold_repair, free_scaffold, llm, log, phase_artifacts
from arcgen import repair_runtime, requirements, shell


def index(app, runtime):
    runtime.verify(app)
    return phase_artifacts._index(cold_repair.app_files(app, runtime.fixed))


def replay(app, tree, packet):
    # The isolated server already runs elsewhere. No app source or scripts in this directory.
    files = {k: (v.encode(), 0) for k, v in packet['own_tests'].items()}
    if phase_artifacts._index(files)['sha256'] != packet['provenance']['own_tests']:
        raise ValueError('Retained tests changed')
    acceptance.suite(app).update(packet['own_tests'])
    listing = cold_repair.list_suite(app, tree)
    remote = SimpleNamespace(url=packet['url'], start=lambda timeout: True, log_tail=lambda: '')
    with patch.object(checks, 'Server', return_value=nullcontext(remote)):
        result = acceptance.run(app, tree, 'retained', rebuild=False, timeout=900)
    if (not acceptance.completed_report(result) or result['total'] != listing['listed']
            or listing['unlisted'] or result['exit'] != int(result['passed'] != result['total'])):
        raise ValueError('Incomplete or changed retained replay')
    return dict(app=packet['app']['sha256'], tests={k: v['passed'] for k, v in result['tests'].items()})


def subset(report, grep):
    if not grep or not acceptance.completed_report(report):
        return report
    if grep not in report['tests']:
        return dict(passed=0, total=0, tests={}, runner_error='Select one exact diagnostic ID.')
    row = report['tests'][grep]
    return dict(exit=int(not row['passed']), passed=int(row['passed']), total=1, tests={grep: row},
                errors={} if row['passed'] else {grep: report['errors'][grep]})


def repair(app, tree, packet, runtime, channel, dry):
    limits = packet['limits']
    start, paused = time.monotonic(), llm.network.seconds()
    reader = channel.makefile('rb')
    count, entries = 0, 0

    def remaining():
        return limits['seconds'] - (time.monotonic() - start) + llm.network.seconds() - paused

    def execute(output, tree, serial, grep=None, rebuild=True, timeout=600):
        nonlocal count
        with shell.LOCK:
            count += 1
            key = index(app, runtime)['sha256']
            tag = f'{count} {key}'
            channel.sendall((tag + '\n').encode())
            reply = json.loads(reader.readline(16384))
            if reply['tag'] != tag or index(app, runtime)['sha256'] != key:
                raise repair_runtime.IntegrityError('Control observed different source')
        result = subset(reply['report'], grep)
        log.info(f"Local observation {count} passed {result['passed']}/{result['total']}")
        return result

    initial = execute(app, tree, 'initial')
    if (not acceptance.completed_report(initial) or initial['passed'] == initial['total']
            or index(app, runtime) != packet['app']):
        raise ValueError('Unverified or unnecessary repair')
    result = dict(initial=initial, dry=dry)
    if not dry:
        if initial != packet['expected']:
            raise ValueError('Initial observation differs from dry run')
        spec = free_scaffold.spec(tree)
        checks = agent.Tools(app, spec, tree, initial, remaining, runtime=runtime).check()
        if index(app, runtime) != packet['app']:
            raise ValueError('Checks changed the input')
        context = dict(scope='Local UI and HTTP observations use fresh synthetic records. '
            'Retain the existing HTTP interfaces. Read the source requirements and preserve unrelated flows. '
            'Use run_tests without grep to verify all observations, or give one exact diagnostic ID. '
            'Ordered replay is unavailable. These checks cover only part of the requirements.',
            limits=limits, checks=checks)
        endpoint = llm.client().chat.completions
        create = endpoint.create

        def bounded(**kwargs):
            nonlocal entries
            if (entries >= limits['entries'] or remaining() <= agent.REPAIR_RESERVE_SECONDS
                    or agent.cost(llm.thread_usage()) >= limits['estimated_cny'] - .008):
                raise RuntimeError('Reached local repair admission limit')
            entries += 1
            return create(**kwargs)

        with (patch.object(acceptance, 'run', side_effect=execute),
              patch.object(endpoint, 'create', side_effect=bounded),
              patch.object(agent, 'repair_budget', return_value=(limits['estimated_cny'],) * 2),
              patch.object(agent.Tools, 'replay_tests', return_value='Use run_tests for these diagnostics.')):
            result['repair'] = agent.run(app, spec, tree, initial, context, remaining, runtime=runtime)
    return dict(result, app=index(app, runtime), usage=llm.usage_summary(), probes=count, entries=entries,
                seconds=round(time.monotonic() - start, 2))


def main():
    mode, target, source, fd = sys.argv[1:]
    if mode not in ('own', 'dry', 'repair'):
        raise ValueError('Unknown stage')
    if mode != 'own':
        os.set_inheritable(int(fd), False)
    app, source = Path(target), Path(source)
    packet = json.load(sys.stdin)
    tree = requirements.load(source)
    names = ['requirements.yaml', *tree.image_references()]
    if phase_artifacts._index(phase_artifacts._read(source, [source / n for n in names]))['sha256'] != packet['provenance']['source']:
        raise ValueError('Input source mismatch')
    log.configure(app)
    acceptance.setup(app)
    if mode == 'own':
        report = replay(app, tree, packet)
    else:
        runtime = repair_runtime.Runtime.capture(app, **packet['runtime'])
        if index(app, runtime) != packet['app']:
            raise ValueError('Input archive mismatch')
        if packet['vision'] is not None:
            (app / '.arcgen/vision.json').write_text(packet['vision'])
        with socket.socket(fileno=int(fd)) as channel:
            report = repair(app, tree, packet, runtime, channel, mode == 'dry')
    with (app / '.arcgen/report.json').open('x') as out:
        json.dump(report, out)


if __name__ == '__main__':
    main()
