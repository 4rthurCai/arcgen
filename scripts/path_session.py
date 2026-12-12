"""Run one selected GitHub repair. No automatic retries or upstream execution."""

import argparse
from contextlib import contextmanager, nullcontext
import fcntl
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest.mock import patch

import arrival_repair
import path_prepare as prepare
import path_replay as replay
from final_input import archive_files, evidence, host
from local_lanes import model_lane
from path_prepare import COMPILER, STAGE, behavior, digest, protocol, summary

PREFLIGHT = 'bc4a10542a1a26a43ccde58e3afeb69ca4255e986bf598a67c2f5964a983a4ed'
REPLAY = '77f99462e97f15432858b52a65914be6a6fe6fbc0f7e8649b8e4add9a68f8b79'
RUN = host.ROOT / 'outputs' / f'path-session-github-{COMPILER[:12]}'
LIMITS = dict(entries=72, estimated_cny=1.65, seconds=4800)


def controller():
    if host.data_hash(Path(replay.__file__)) != REPLAY:
        raise ValueError('Changed host replay')
    return dict(launcher=host.data_hash(Path(__file__)), replay=REPLAY, selection=replay.MEMBERS,
                grader=replay.GRADER)


def before(harness, packet, baseline):
    raw = evidence.read(prepare.ROOT, 'preflight.json')
    if evidence.digest(raw) != PREFLIGHT:
        raise ValueError('Unrecognized path preflight')
    pins = prepare.bind(harness, packet, baseline)
    record = prepare.validate(json.loads(raw), pins, packet)
    if digest(record) != PREFLIGHT or pins['limits'] != LIMITS or protocol.LIMITS != LIMITS:
        raise ValueError('Invalid serialization or repair limits')
    return record


@contextmanager
def locked(*, start=False):
    if RUN.resolve() != RUN or (RUN / 'run.lock').is_symlink():
        raise ValueError('Expected a plain experiment directory')
    with model_lane(RUN.parent, 'repair', blocking=False) if start else nullcontext():
        if start:
            RUN.mkdir(exist_ok=True)
        with (RUN / 'run.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if start and any(p.name != 'run.lock' for p in RUN.iterdir()):
                raise ValueError('Existing session. No second repair.')
            yield


@contextmanager
def comparison(harness):
    # The historical kit must be active when rechecking the previous receipt.
    with arrival_repair.comparison(harness) as (_, previous, old):
        files, packet, baseline = prepare.selected(previous, old)
        with prepare.workspace(RUN), patch.object(host, 'RUN', RUN):
            record = before(harness, packet, baseline)
            yield files, packet, record, old['own']['tests']
            before(harness, packet, baseline)
        _, current, source = prepare.selected(previous, old)
        if digest(current) != digest(packet) or digest(source) != digest(baseline):
            raise ValueError('Historical input changed')


def initial(row, expected):
    if (set(row) != {'app', 'raw', 'report'} or row['app'] != expected['app']
            or behavior(row['raw']) != behavior(expected['raw'])
            or digest(summary(row['raw'])) != digest(row['report'])
            or digest(row['report']) != digest(expected['report'])):
        raise ValueError('Changed initial observations or feedback')


def guard(expected):
    observe = protocol.observe_one
    first = True

    def checked(*args):
        nonlocal first
        result = observe(*args)
        if first:
            initial(result, expected)
            first = False
        return result

    return patch.object(protocol, 'observe_one', checked)


def receipt():
    names = ('preflight.json', 'kit/manifest.json', 'repair.started', 'repair-probes.jsonl',
             'report.json', 'app.tar.gz', 'frozen.json')
    return dict(controller=controller(), files={k: evidence.digest(evidence.read(RUN, k)) for k in names})


def check_probes(rows, report, record):
    if not rows or type(report['probes']) is not int or len(rows) != report['probes']:
        raise ValueError('Invalid diagnostic count')
    for n, row in enumerate(rows, 1):
        if type(row['sequence']) is not int or row['sequence'] != n or not re.fullmatch('[0-9a-f]{64}', row['app']):
            raise ValueError('Invalid diagnostic order or source')
        result = row['report']
        if n == 1:
            initial({k: v for k, v in row.items() if k != 'sequence'}, record['probe'])
        elif 'raw' in row:
            if set(row) != {'app', 'sequence', 'raw', 'report'} or digest(summary(row['raw'])) != digest(result):
                raise ValueError('Changed feedback')
        elif (set(row) != {'app', 'sequence', 'error_type', 'report'} or not result.get('runner_error')
              or result['total'] != 0 or result['tests']):
            raise ValueError('Missing observation')


def frozen_result(packet, record, proof=None):
    proof = evidence.document(RUN, 'receipt.json') if proof is None else proof
    if proof != receipt():
        raise ValueError('Changed repair receipt')
    hashes = proof['files']
    report = evidence.document(RUN, 'report.json')
    frozen = evidence.document(RUN, 'frozen.json')
    archive = evidence.read(RUN, 'app.tar.gz')
    expected = dict(agent=COMPILER, task='github', upstream=host.BENCH,
                    app_sha256=hashes['app.tar.gz'], evaluation_stage=STAGE, experiment=host.EXPERIMENT.metadata(),
                    repair_origin=packet['provenance'], repair_stop_reason=report['repair']['reason'],
                    repair_seconds=report['seconds'], usage=report['usage'], pins=record['pins'],
                    preflight_sha256=PREFLIGHT, report_sha256=hashes['report.json'])
    if (hashes['preflight.json'] != PREFLIGHT or hashes['kit/manifest.json'] != record['pins']['kit']
            or hashes['repair.started'] != evidence.digest(b'') or digest(expected) != digest(frozen)
            or report['dry'] is not False or type(report['entries']) is not int
            or not 0 < report['entries'] <= LIMITS['entries']
            or digest(report['initial']) != digest(record['dry']['initial'])
            or evidence.digest(archive) != hashes['app.tar.gz']
            or protocol.archive_index(archive, packet) != report['app']):
        raise ValueError('Invalid repair identity or archive')
    rows = [json.loads(line) for line in evidence.read(RUN, 'repair-probes.jsonl').splitlines()]
    check_probes(rows, report, record)
    return archive_files(archive, packet['runtime']), report, proof


def repair(harness):
    launcher = controller()
    with locked(start=True):
        # Listing only. Throw away the temporary grader before starting the worker.
        with TemporaryDirectory(dir=RUN.parent) as temp:
            count = replay.original(*replay.prepare(Path(temp)))
        if count != 23 or launcher != controller():
            raise ValueError('Original listing or controller changed')
        with comparison(harness) as (files, packet, record, _):
            host.APP.mkdir()
            (RUN / 'kit').mkdir()
            (RUN / 'kit/manifest.json').write_bytes(evidence.read(host.KIT, 'manifest.json'))
            (RUN / 'preflight.json').write_bytes(evidence.encoded(record))
            print('Starting one local repair on', packet['app']['sha256'], flush=True)
            try:
                with guard(record['probe']):
                    report = protocol.launch('repair', host.APP, files, packet, record['pins'], harness,
                                             record['dry']['initial'])
                protocol.freeze(report, packet, record['pins'])
            except BaseException:
                if (RUN / 'repair.started').exists() and host.APP.is_dir():
                    host.APP.rename(RUN / 'interrupted')
                raise
        proof = receipt()
        if proof['controller'] != launcher:
            raise ValueError('Controller changed during repair')
        frozen_result(packet, record, proof)
        with (RUN / 'receipt.json').open('xb') as target:
            target.write(evidence.encoded(proof))
        print('Frozen', proof['files']['app.tar.gz'], 'entries', report['entries'],
              'seconds', report['seconds'], 'stop', report['repair']['reason'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('repair',))
    parser.add_argument('--harness', type=Path, required=True)
    repair(parser.parse_args().harness.resolve())
