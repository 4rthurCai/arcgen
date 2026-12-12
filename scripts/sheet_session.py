"""One selected fixed-input repair. Only the worker loads credentials. No grading."""

import argparse
from contextlib import contextmanager, nullcontext
import fcntl
import json
import math
import re
from pathlib import Path
from unittest.mock import patch

import arrival_repair
import sheet_replay as replay
from final_input import archive_files, evidence, host
from local_lanes import model_lane
from sheet_controls import summary
from sheet_prepare import COMPILER, STAGE, digest, protocol, workspace


RUN = host.ROOT / 'outputs' / f'gesture-session-sheet-{COMPILER[:12]}'
WORKERS = {'sheet_replay.py': 'f0f88e4d743fe3324ae56e65f888dea723f333d021c0f28b3364394c603eb77d',
           'arrival_repair.py': '9a13f8e1c93abbcc90d5765ac60d39a45357868f88d7f67fb39bec94e41a5d3f'}
LIMITS = dict(entries=32, estimated_cny=1.0, seconds=3000)


def controller():
    root = Path(__file__).parent
    if any(evidence.digest(evidence.read(root, name)) != sha for name, sha in WORKERS.items()):
        raise ValueError('Unverified worker or initial guard')
    return dict(**WORKERS, launcher=host.data_hash(Path(__file__)))


@contextmanager
def comparison(harness, *, start=False):
    if RUN.resolve() != RUN or (RUN / 'run.lock').is_symlink():
        raise ValueError('Expected plain local experiment paths')
    with model_lane(RUN.parent, 'repair', blocking=False) if start else nullcontext():
        if start:
            RUN.mkdir(exist_ok=True)
        with (RUN / 'run.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if start and any(p.name != 'run.lock' for p in RUN.iterdir()):
                raise ValueError('Existing session. No second repair.')
            with workspace(RUN), patch.object(host, 'RUN', RUN):
                files, packet, record = replay.before(harness)
                if (digest(record) != replay.PREFLIGHT or record['pins']['limits'] != LIMITS
                        or protocol.LIMITS != LIMITS):
                    raise ValueError('Changed preflight or admissions')
                yield files, packet, record
                replay.before(harness)


def receipt():
    names = ('preflight.json', 'kit/manifest.json', 'repair.started', 'repair-probes.jsonl',
             'report.json', 'app.tar.gz', 'frozen.json')
    return dict(controller=controller(), files={k: evidence.digest(evidence.read(RUN, k)) for k in names})


def accounting(report):
    # Match the worker's admission estimate. No speculative prefix discount here.
    usage, elapsed = report['usage'], report['seconds']
    names = ('prompt_tokens', 'completion_tokens', 'cached_prompt_tokens', 'cache_unreported_prompt_tokens')
    if (type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0
            or any(type(usage.get(k)) is not int or usage[k] < 0 for k in names)):
        raise ValueError('Invalid time or token counts')
    prompt, output, cached, unknown = (usage[k] for k in names)
    if cached + unknown > prompt:
        raise ValueError('Inconsistent cache counts')
    cost = 2 * (prompt - .98 * cached + 4 * output) / 1_000_000
    return dict(tokens=prompt + output, estimated_cny=cost, above_estimate=cost > LIMITS['estimated_cny'],
                wall_seconds=elapsed, wall_above_active_limit=elapsed > LIMITS['seconds'])


def frozen_result(packet, record, proof=None):
    if proof is None:
        proof = evidence.document(RUN, 'receipt.json')
    if proof != receipt():
        raise ValueError('Changed session evidence')
    report = evidence.document(RUN, 'report.json')
    frozen = evidence.document(RUN, 'frozen.json')
    archive = evidence.read(RUN, 'app.tar.gz')
    hashes = proof['files']
    expected = dict(agent=COMPILER, task='sheet', upstream=host.BENCH,
        app_sha256=evidence.digest(archive), evaluation_stage=STAGE, experiment=host.EXPERIMENT.metadata(),
        repair_origin=packet['provenance'], repair_stop_reason=report['repair']['reason'],
        repair_seconds=report['seconds'], usage=report['usage'], pins=record['pins'],
        preflight_sha256=replay.PREFLIGHT, report_sha256=hashes['report.json'])
    if (hashes['preflight.json'] != replay.PREFLIGHT or hashes['kit/manifest.json'] != record['pins']['kit']
            or hashes['repair.started'] != evidence.digest(b'') or digest(expected) != digest(frozen)
            or report['dry'] is not False or type(report['entries']) is not int
            or not 0 < report['entries'] <= LIMITS['entries']
            or digest(report['initial']) != digest(record['dry']['initial'])
            or protocol.archive_index(archive, packet) != report['app']):
        raise ValueError('Invalid session identity or archive')
    accounting(report)
    rows = [json.loads(line) for line in evidence.read(RUN, 'repair-probes.jsonl').splitlines()]
    if (not rows or type(report['probes']) is not int or len(rows) != report['probes']
            or digest(rows[0]) != digest(record['probe'])):
        raise ValueError('Probe count or input changed')
    for number, row in enumerate(rows, 1):
        if (type(row['sequence']) is not int or row['sequence'] != number
                or not re.fullmatch('[0-9a-f]{64}', row['app'])):
            raise ValueError('Invalid probe order')
        result = row['report']
        if 'raw' in row:
            if set(row) != {'app', 'sequence', 'raw', 'report'} or digest(summary(row['raw'])) != digest(result):
                raise ValueError('Incorrect diagnostic summary')
        elif (set(row) != {'app', 'sequence', 'error_type', 'report'}
              or not result.get('runner_error') or result['total'] != 0 or result['tests']):
            raise ValueError('Unverified diagnostic result')
    return archive_files(archive, packet['runtime']), report, proof


def repair(harness):
    launcher = controller()
    with comparison(harness, start=True) as (files, packet, record):
        host.APP.mkdir()
        (RUN / 'kit').mkdir()
        (RUN / 'kit/manifest.json').write_bytes(evidence.read(host.KIT, 'manifest.json'))
        (RUN / 'preflight.json').write_bytes(evidence.encoded(record))
        print('Selected application', packet['app']['sha256'], flush=True)
        try:
            with arrival_repair.initial_guard(record['probe']):
                report = protocol.launch('repair', host.APP, files, packet, record['pins'], harness,
                                         record['dry']['initial'])
            protocol.freeze(report, packet, record['pins'])
        except BaseException:
            if (RUN / 'repair.started').exists() and host.APP.is_dir():
                host.APP.rename(RUN / 'interrupted')
            raise
        replay.before(harness)
        proof = receipt()
        if proof['controller'] != launcher:
            raise ValueError('Session controller changed')
        frozen_result(packet, record, proof)
        with (RUN / 'receipt.json').open('xb') as out:
            out.write(evidence.encoded(proof))
        print('Frozen', proof['files']['app.tar.gz'], 'entries', report['entries'],
              'seconds', report['seconds'], 'stop', report['repair']['reason'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('repair',))
    parser.add_argument('--harness', type=Path, required=True)
    repair(parser.parse_args().harness.resolve())
