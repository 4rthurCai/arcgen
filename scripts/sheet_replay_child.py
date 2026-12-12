"""Sandboxed replay of the original five worksheet controls. No repair or scoring."""

import base64
import json
from pathlib import Path
import sys

from arcgen import acceptance, clock, phase_artifacts, requirements


IDS = {'GESTURE-paste', 'GESTURE-delete', 'GESTURE-selection', 'GESTURE-cancel', 'GESTURE-pending'}


def outcomes(report, code):
    tests = {}
    timing = None
    if report.get('errors'):
        raise ValueError('Retained runner error')
    for item in acceptance.specs(report):
        name = item['title'].split()[0]
        if name not in IDS or name in tests:
            raise ValueError('Unexpected or repeated gesture')
        test, = item['tests']
        result, = test['results']
        if (test['expectedStatus'] != 'passed' or result['retry'] != 0
                or result['status'] not in ('passed', 'failed', 'timedOut')):
            raise ValueError('Unverified attempt')
        tests[name] = result['status'] == 'passed'
        if name == 'GESTURE-pending':
            attachment, = [a for a in result['attachments'] if a['name'] == 'pending-switch-protocol']
            facts = json.loads(base64.b64decode(attachment['body'], validate=True))
            timing = facts.get('pasteTiming')
            if (not all(facts.get(k) is True for k in ('setup', 'held', 'attempted', 'released'))
                    or type(facts.get('pastes')) is not int or facts['pastes'] != 1
                    or type(facts.get('status')) is not int or not 200 <= facts['status'] < 300
                    or timing not in ('before-release', 'after-release')
                    or not all(isinstance(facts['cells'].get(k), str)
                               for k in ('firstAfterReload', 'secondAfterReload'))):
                raise ValueError('Unverified worksheet switch')
    if tests.keys() != IDS or code != int(not all(tests.values())):
        raise ValueError('Incomplete gesture report')
    return tests, timing


def main():
    mode, target, source, _ = sys.argv[1:]
    if mode != 'own':
        raise ValueError('Only the isolated replay is available')
    app, source = Path(target), Path(source)
    packet = json.load(sys.stdin)
    files = {k: (v.encode(), 0) for k, v in packet['own_tests'].items()}
    if (set(files) != {'gestures.spec.ts', 'pending.spec.ts'}
            or phase_artifacts._index(files)['sha256'] != packet['provenance']['own_tests']):
        raise ValueError('Retained controls changed')
    tree = requirements.load(source)
    stated = clock.extract(tree)
    private = app / '.arcgen'
    acceptance.setup(app)
    target = private / 'gestures.json'
    with acceptance.on_disk(app, packet['own_tests']):
        code, _ = acceptance.command(app, [], target, {'ARC_TEST_URL': packet['url'],
            'ARC_TEST_CLOCK': stated['start'] if stated else ''}, timeout=180)
        tests, timing = outcomes(json.loads(target.read_text()), code)
    with (private / 'report.json').open('x') as out:
        json.dump(dict(app=packet['app']['sha256'], tests=tests, timing=timing), out)


if __name__ == '__main__':
    main()
