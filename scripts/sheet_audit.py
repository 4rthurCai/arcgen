"""Replay a sealed Sheet session. No new repair, authoring or grading."""
import argparse
import json
from pathlib import Path

from arrival_audit import sample
import sheet_session as session
from sheet_replay_child import IDS
from sheet_session import digest, evidence, host, protocol, replay, summary


WORKER = '3baff0e39dda7896d162989dd0f9e414f0c07255533b08e5a411d7f234e6aa71'


def comparison(app, original, observation, retained):
    fresh = summary(observation['raw'])
    if observation['app'] != app or digest(observation['report']) != digest(fresh):
        raise ValueError('Changed application or local results')
    tests = retained['tests']
    if (retained['app'] != app or retained['kind'] != 'retained-gesture-replay'
            or retained['fixtures'] != replay.ORIGINAL or retained['worker'] != WORKER
            or tests.keys() != IDS or any(type(value) is not bool for value in tests.values())
            or retained['timing'] not in ('before-release', 'after-release')):
        raise ValueError('Unverified retained gestures')
    before = original['errors'].keys()
    after = fresh['errors'].keys()
    return dict(initial=original['passed'], passed=fresh['passed'], total=fresh['total'],
                gains=sorted(before - after), losses=sorted(after - before), still_failing=sorted(before & after),
                retained_passed=sum(tests.values()), retained_total=len(tests),
                retained_losses=sorted(k for k, ok in tests.items() if not ok), timing=retained['timing'])


def audit(harness, *, verify=False):
    root = session.RUN
    with session.comparison(harness) as (_, packet, record):
        files, report, proof = session.frozen_result(packet, record)
        app = report['app']['sha256']
        binding = dict(receipt=digest(proof), app=app, auditor=host.data_hash(Path(__file__)), worker=WORKER)
        if host.data_hash(replay.WORKER) != WORKER:
            raise ValueError('Changed retained worker')
        # Keep the two measurements independent. Published records are read-only.
        verify = verify or (root / 'audit.json').exists()
        pins = record['pins']
        observation = sample(root, 'diagnostics.json', binding, lambda: protocol.observe_one(
            files, packet, pins, harness), verify)
        retained = sample(root, 'retained.json', binding, lambda: replay.replay(
            files, packet, pins, harness), verify)
        result = comparison(app, record['dry']['initial'], observation, retained)
        rows = [json.loads(line) for line in evidence.read(root, 'repair-probes.jsonl').splitlines()]
        matching = [r['sequence'] for r in rows if r['app'] == app and 'raw' in r]
        expected = dict(binding=binding, result=result, matching_probes=matching,
                        accounting=session.accounting(report), entries=report['entries'],
                        retained=host.data_hash(root / 'retained.json'),
                        diagnostics=host.data_hash(root / 'diagnostics.json'))
        if (host.data_hash(Path(__file__)) != binding['auditor'] or session.receipt() != proof
                or host.data_hash(replay.WORKER) != WORKER):
            raise ValueError('Replay evidence changed')
        replay.before(harness)
        if not verify:
            host.save(root / 'audit.json', expected)
        if digest(evidence.document(root, 'audit.json')) != digest(expected):
            raise ValueError('Changed local audit')
        return expected


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--harness', required=True, type=Path)
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    print(json.dumps(audit(args.harness.resolve(), verify=args.verify), sort_keys=True))
