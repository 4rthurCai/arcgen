"""Local controls on both sides of the completed repair. No model or grader."""

import argparse
import json
from pathlib import Path
import subprocess

import arrival_audit
import arrival_controls
import arrival_repair
import final_controls
import followup_controls
from final_controls import fields, flags, require
from final_input import evidence, host
from github_observations import SELECTION
from probe_final import observe

# The oldest control predates the follow-up controller's adapter inventory.
ORIGINAL = '7cc84e07d3b646bb1dbe00ed8701e150da3e8084b2b229eba6508102ad779090'
STAGES = 'parent list found clicked arrived file lastLine action submitted saved'.split()


def scoped(raw):
    fields(raw, 'first second overview signOut')
    if raw['signOut'] is not None:
        flags(raw['signOut'], 'pending after inData')
    overview = raw['overview']
    fields(overview, 'distinguishable titleLinks')
    count = overview['titleLinks']
    require(type(count) is int and 0 <= count <= 10000)
    require(overview['distinguishable'] is None or type(overview['distinguishable']) is bool)
    blocked = {}
    for name in ('first', 'second'):
        row = raw[name]
        fields(row, ' '.join(STAGES))
        first = None
        for key in STAGES:
            if first is not None:
                require(row[key] is None)
            else:
                require(type(row[key]) is bool)
                if not row[key]:
                    first = key
        blocked[name] = first
    # The landing overview is optional. No title count or pagination requirement.
    return dict(first_blocked=blocked, overview=overview, sign_out=raw['signOut'])


def comparison(before, after):
    require(before.keys() == after.keys())
    require(all(type(v) is bool for row in (before, after) for v in row.values()))
    return {kind: sorted(k for k in before if before[k] is old and after[k] is not old)
            for kind, old in [('gains', False), ('losses', True)]}


def measure(files, packet, harness, pins):
    app = evidence.index(files)
    axes = {}
    for name, size, summarize in [('final', 9, final_controls.summary),
                                  ('followup', 8, followup_controls.summary),
                                  ('observations', 11, arrival_controls.summary),
                                  ('scopes', None, scoped)]:
        path = SELECTION.parent / f'github-{name}.cjs'
        try:
            raw = observe(files, dict(packet, app=app), path, pins[name], harness)
        except subprocess.CalledProcessError:
            raise RuntimeError(f'Incomplete {name} control. No paired result.') from None
        report = summarize(raw)
        if size is None:
            return dict(app=app['sha256'], checks=axes, journeys=report)
        require(report['total'] == len(report['tests']) == size)
        for key, row in report['tests'].items():
            require(type(row['passed']) is bool)
            axes[name + '.' + key] = row['passed']


def run(harness):
    with arrival_repair.comparison(harness) as (before, packet, record):
        after, report, proof = arrival_audit.frozen_result(packet, record)
        pins = record['pins']
        controllers = pins['controller']
        adapters = dict(final=ORIGINAL, followup=controllers['github-followup.cjs'],
                        observations=pins['adapter'], scopes=host.data_hash(SELECTION.with_name('github-scopes.cjs')))
        require(controllers['github-observations.cjs'] == pins['adapter'])
        left, right = [measure(files, packet, harness, adapters) for files in (before, after)]
        require(left['app'] == packet['app']['sha256'] and right['app'] == report['app']['sha256'])
        require(proof == arrival_repair.receipt())
        for name, sha in adapters.items():
            require(sha == host.data_hash(SELECTION.with_name(f'github-{name}.cjs')))
        delta = comparison(left['checks'], right['checks'])
        return dict(kind='local-development-controls', adapters=adapters, harness=pins['harness'],
                    before=left, after=right, **delta)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--harness', required=True, type=Path)
    print(json.dumps(run(parser.parse_args().harness.resolve()), indent=2))
