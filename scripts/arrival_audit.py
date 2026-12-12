"""Replay the sealed result in fresh environments. No model or independent grader."""

import argparse
import json
from pathlib import Path

import arrival_repair as session
from arrival_controls import summary
from arrival_prepare import COMPILER, STAGE, protocol
from final_input import archive_files, evidence, host


def frozen_result(packet, record):
    root = session.RUN
    proof = evidence.document(root, 'receipt.json')
    if proof != session.receipt():
        raise ValueError('Changed repair evidence')
    hashes = proof['files']
    pins = record['pins']
    report = evidence.document(root, 'report.json')
    frozen = evidence.document(root, 'frozen.json')
    archive = evidence.read(root, 'app.tar.gz')
    if (hashes['preflight.json'] != session.PREFLIGHT or hashes['kit/manifest.json'] != pins['kit']
            or frozen['agent'] != COMPILER or frozen['task'] != 'github' or frozen['upstream'] != host.BENCH
            or frozen['evaluation_stage'] != STAGE or frozen['experiment'] != host.EXPERIMENT.metadata()
            or frozen['pins'] != pins or frozen['repair_origin'] != packet['provenance']
            or frozen['app_sha256'] != hashes['app.tar.gz'] or evidence.digest(archive) != hashes['app.tar.gz']
            or frozen['preflight_sha256'] != session.PREFLIGHT
            or frozen['report_sha256'] != hashes['report.json'] or frozen['usage'] != report['usage']
            or frozen['repair_stop_reason'] != report['repair']['reason']
            or frozen['repair_seconds'] != report['seconds'] or report['dry'] is not False
            or type(report['entries']) is not int or not 0 < report['entries'] <= pins['limits']['entries']
            or report['initial'] != record['dry']['initial']
            or protocol.archive_index(archive, packet) != report['app']):
        raise ValueError('Invalid frozen result')
    probes = [json.loads(line) for line in evidence.read(root, 'repair-probes.jsonl').splitlines()]
    if (not probes or evidence.encoded(probes[0]) != evidence.encoded(record['probe'])
            or type(report['probes']) is not int or len(probes) != report['probes']
            or any(type(row['sequence']) is not int or row['sequence'] != i
                   for i, row in enumerate(probes, 1))):
        raise ValueError('Invalid observation sequence')
    for row in probes:
        if 'raw' in row:
            if evidence.encoded(summary(row['raw'])) != evidence.encoded(row['report']):
                raise ValueError('Diagnostic and observation differ')
        elif not row['report'].get('runner_error') or row['report'].get('total') != 0:
            raise ValueError('Missing observations')
    return archive_files(archive, packet['runtime']), report, proof


def sample(root, name, binding, measure, verify):
    if not verify and not (root / name).exists():
        host.save(root / name, dict(binding=binding, result=measure()))
    saved = evidence.document(root, name)
    if saved['binding'] != binding:
        raise ValueError('Replay does not match frozen source')
    return saved['result']


def audit(harness, *, verify=False):
    with session.comparison(harness) as (_, packet, record):
        files, report, proof = frozen_result(packet, record)
        app = report['app']['sha256']
        pins = record['pins']
        binding = dict(receipt=evidence.digest(evidence.encoded(proof)), app=app,
                       auditor=host.data_hash(Path(__file__)))
        root = session.RUN
        # A published comparison must be verified as a unit, even on a normal rerun.
        verify = verify or (root / 'audit.json').exists()
        # A missing control cannot erase an independently completed original-suite replay.
        own = sample(root, 'retained.json', binding, lambda: protocol.disposable(
            'own', files, packet, pins, harness), verify)
        regressions = protocol.regressions(record['own']['tests'], own['tests'])
        if own['app'] != app:
            raise ValueError('Retained replay used a different application')
        print('Fresh retained self-tests', sum(own['tests'].values()), '/', len(own['tests']),
              'regressions', len(regressions), flush=True)
        diagnostic = sample(root, 'diagnostics.json', binding, lambda: protocol.observe_one(
            files, packet, pins, harness), verify)
        fresh = summary(diagnostic['raw'])
        if diagnostic['app'] != app or diagnostic['report'] != fresh:
            raise ValueError('Mismatched local observation')
        original = record['dry']['initial']
        delta = dict(gains=sorted(original['errors'].keys() - fresh['errors'].keys()),
                     losses=sorted(fresh['errors'].keys() - original['errors'].keys()))
        expected = dict(binding=binding, diagnostics=delta, regressions=regressions,
                        retained=host.data_hash(root / 'retained.json'),
                        observations=host.data_hash(root / 'diagnostics.json'))
        if binding['auditor'] != host.data_hash(Path(__file__)) or session.receipt() != proof:
            raise ValueError('Replay evidence changed')
        session.before(harness)
        if not verify and not (root / 'audit.json').exists():
            host.save(root / 'audit.json', expected)
        if evidence.document(root, 'audit.json') != expected:
            raise ValueError('Changed local audit')
        print('Fresh diagnostics', fresh['passed'], '/', fresh['total'], delta, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--harness', type=Path, required=True)
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    audit(args.harness.resolve(), verify=args.verify)
