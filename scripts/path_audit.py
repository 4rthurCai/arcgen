"""Verify a fixed repair, then replay local controls and the original selection independently."""

import argparse
import json
import math
from pathlib import Path
from unittest.mock import patch

from arrival_audit import sample
import path_session as session
from path_session import digest, evidence, host, prepare, protocol, replay, summary
import scoped_regression as history

REFERENCE = '1d16af33afc58f98e00a6961933365ce62fc643f8996076aef5cb5e47418461a'
KINDS = {'navigation', 'strict', 'selection', 'timeout', 'assertion', 'other'}


def retained_input(old):
    prior = session.arrival_repair.RUN
    raw = evidence.read(prior, 'retained.json')
    saved = json.loads(raw)
    if (evidence.digest(raw) != REFERENCE or saved['binding']['receipt'] != prepare.RECEIPT
            or saved['result']['app'] != prepare.APP or digest(old) != digest(saved['result']['tests'])):
        raise ValueError('Retained comparison input changed')
    return old


def accounting(report):
    usage, elapsed = report['usage'], report['seconds']
    names = ('prompt_tokens', 'completion_tokens', 'cached_prompt_tokens', 'cache_unreported_prompt_tokens')
    if (type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0
            or any(type(usage.get(k)) is not int or usage[k] < 0 for k in names)):
        raise ValueError('Invalid time or token counts')
    prompt, output, cached, unknown = (usage[k] for k in names)
    if cached + unknown > prompt:
        raise ValueError('Invalid cache accounting')
    # Worker admission estimate, using the selected compiler's price and reported hits.
    cost = 2 * (prompt - .98 * cached + 4 * output) / 1_000_000
    return dict(tokens=prompt + output, cached=cached, estimated_cny=cost, entries=report['entries'],
                wall_seconds=elapsed, above_estimate=cost > session.LIMITS['estimated_cny'])


def classify(result, status):
    error = result.get('error') or {}
    message = error.get('message', '').lower()
    location = result.get('errorLocation') or error.get('location') or {}
    kind = 'other'
    if status == 'navigation':
        kind = 'navigation'
    elif 'strict mode violation' in message:
        kind = 'strict'
    elif 'not a <select>' in message or 'not a select' in message:
        kind = 'selection'
    elif 'expect(' in message:
        kind = 'assertion'
    elif status == 'timedOut' or 'timeout' in message:
        kind = 'timeout'
    line = location.get('line')
    return dict(kind=kind, line=line if type(line) is int and line > 0 else None)


def first_errors(report, chosen, verified):
    # Collect bounded categories from the original CLI output, after membership
    # verification. No titles, locator text, stack traces or attachments are saved.
    attempts = {}

    def visit(suite):
        for spec in suite.get('specs', []):
            key = (spec['file'], spec['line'], spec['title'])
            attempts[key] = spec['tests'][0]['results'][0]
        for child in suite.get('suites', []):
            visit(child)

    for suite in report['suites']:
        visit(suite)
    return [None if status == 'passed' else classify(attempts[key], status)
            for key, status in zip(chosen, verified['outcomes'], strict=True)]


def original(files, packet):
    verify = replay.verify

    def record(report, chosen, code, *, listing=False):
        verified = verify(report, chosen, code, listing=listing)
        if listing:
            return verified
        return dict(verified, first=first_errors(report, chosen, verified))

    with patch.object(replay, 'verify', record):
        return replay.compare_frozen(files, packet)


def validate_original(result, app):
    rows = result['outcomes']
    if (result['app'] != app or result['selection'] != replay.MEMBERS or result['grader'] != replay.GRADER
            or len(rows) != 23 or result['total'] != len(rows) or result['passed'] != rows.count('passed')
            or result['navigation'] != rows.count('navigation')
            or set(rows) - {'passed', 'failed', 'timedOut', 'navigation'}):
        raise ValueError('Unverified original subset')
    for status, error in zip(rows, result['first'], strict=True):
        if status == 'passed' and error is None:
            continue
        if (status == 'passed' or not isinstance(error, dict) or set(error) != {'kind', 'line'}
                or error['kind'] not in KINDS or (error['kind'] == 'navigation') != (status == 'navigation')
                or error['line'] is not None and (type(error['line']) is not int or error['line'] <= 0)):
            raise ValueError('Invalid case evidence')
    return dict(passed=result['passed'], total=23, navigation=result['navigation'],
                passed_positions=[i for i, status in enumerate(rows, 1) if status == 'passed'])


def compare_original(before, after, app):
    previous = validate_original(before, prepare.APP)
    current = validate_original(after, app)
    left = set(previous.pop('passed_positions'))
    right = set(current.pop('passed_positions'))
    return dict(before=previous, after=current, gains=sorted(right - left), losses=sorted(left - right))


def compare(app, record, old, observed, prior, own, reference, subset):
    fresh = summary(observed['raw'])
    initial = record['dry']['initial']
    if (any(row['app'] != app for row in (observed, prior, own))
            or digest(fresh) != digest(observed['report']) or fresh['tests'].keys() != initial['tests'].keys()):
        raise ValueError('Changed replay app or diagnostics')
    before, after = initial['errors'].keys(), fresh['errors'].keys()
    changes = history.comparison(record['history']['checks'], prior['checks'])
    own_losses = protocol.regressions(old, own['tests'])
    return dict(paths=dict(passed=fresh['passed'], total=fresh['total'], gains=sorted(before - after),
                           losses=sorted(after - before), remaining=sorted(before & after)),
                history=dict(passed=sum(prior['checks'].values()), total=len(prior['checks']), **changes,
                             blocked_before=record['history']['journeys']['first_blocked'],
                             blocked_after=prior['journeys']['first_blocked']),
                retained=dict(passed=sum(own['tests'].values()), total=len(old), losses=sorted(own_losses)),
                original=compare_original(reference, subset, app))


def audit(harness, *, verify=False):
    root = session.RUN
    with session.locked():
        with session.comparison(harness) as (before, packet, record, old):
            files, report, proof = session.frozen_result(packet, record)
            app = report['app']['sha256']
            if app == packet['app']['sha256']:
                raise ValueError('No changed archive to compare')
            old = retained_input(old)
            pins = record['pins']
            binding = dict(receipt=digest(proof), app=app, archive=proof['files']['app.tar.gz'],
                           preflight=session.PREFLIGHT, original=replay.MEMBERS, grader=replay.GRADER,
                           harness=pins['harness'], auditor=host.data_hash(Path(__file__)))
            verify = verify or (root / 'audit.json').exists()
            hashes = {}

            def collect(name, measure):
                result = sample(root, name, binding, measure, verify)
                hashes[name] = evidence.digest(evidence.read(root, name))
                print('Verified', name, flush=True)
                return result

            # Reproduce the original baseline under this same controller only
            # after the repair exits. Each call uses a fresh app and database.
            reference = collect('reference.json', lambda: original(before, packet))
            validate_original(reference, prepare.APP)
            subset = collect('original.json', lambda: original(files, dict(packet, app=report['app'])))
            validate_original(subset, app)
            observed = collect('diagnostics.json', lambda: protocol.observe_one(files, packet, pins, harness))
            prior = collect('history.json', lambda: history.measure(files, packet, harness, pins['history']))
            own = collect('retained.json', lambda: protocol.disposable('own', files, packet, pins, harness))
            result = compare(app, record, old, observed, prior, own, reference, subset)
            probes = [json.loads(line) for line in evidence.read(root, 'repair-probes.jsonl').splitlines()]
            expected = dict(binding=binding, result=result, measurements=hashes, accounting=accounting(report),
                            matching_probes=[r['sequence'] for r in probes if 'raw' in r and r['app'] == app])
        if (session.receipt() != proof or binding['auditor'] != host.data_hash(Path(__file__))
                or any(evidence.digest(evidence.read(root, k)) != v for k, v in hashes.items())):
            raise ValueError('Changed evidence during replay')
        if not verify:
            host.save(root / 'audit.json', expected)
        if digest(evidence.document(root, 'audit.json')) != digest(expected):
            raise ValueError('Changed audit')
        return expected


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--harness', required=True, type=Path)
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    result = audit(args.harness.resolve(), verify=args.verify)
    print(result['accounting'], result['result'])
