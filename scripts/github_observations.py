"""Replay source-derived journeys on an isolated copy of the sealed GitHub application."""

import argparse
import json
from pathlib import Path

from arrival_controls import summary
from compare_results import load_run
from final_input import archive_files, evidence, host
from final_repair import harness_pin, regressions
from followup_controls import summary as previous_summary
from followup_input import SELECTION as PREVIOUS, fixed_followup
from followup_repair import COMPILER, STAGE, verify_marker, verified_replay
from probe_final import observe
from arcgen import requirements

SELECTION = PREVIOUS.with_name('github-observations.json')


def comparison_input(case):
    """Keep the selection chain, grader and old self-tests in the parent process."""
    if (type(case['schema']) is not int or case['schema'] != 1 or case['origin'] != STAGE
            or host.data_hash(PREVIOUS) != case['predecessor_sha256']):
        raise ValueError('Unexpected source for the observation')
    _, parent, previous = fixed_followup(evidence.document(PREVIOUS.parent, PREVIOUS.name))
    root = host.ROOT / evidence.relative(case['directory'])

    def checked(name, digest):
        data = evidence.read(root, name)
        if evidence.digest(data) != digest:
            raise ValueError('Retained evidence changed for ' + name)
        return data

    reports = case['reports']
    for name, digest in reports.items():
        checked(name, digest)
    baseline = load_run(root, host.EXPECTED)
    result, frozen = baseline['result'], baseline['frozen']
    if (set(reports) != {'frozen.json', 'result.json', result['evidence'], 'grading.started',
                         'audit.json', 'audit-binding.json'}
            or 'phase' in result or result.get('evaluation_stage') != STAGE or result['task'] != 'github'
            or result['agent'] != COMPILER or result['app_sha256'] != case['app_sha256']
            or result['upstream'] != host.BENCH or result['image'] != host.LINUX_IMAGE
            or baseline['inputs'] != previous['inputs'] or baseline['rows'].keys() != previous['rows'].keys()):
        raise ValueError('Changed independent baseline')
    verify_marker(root, previous)
    marker = json.loads(checked('grading.started', reports['grading.started']))
    pins = frozen['pins']
    checked('kit/manifest.json', pins['kit'])
    preflight = json.loads(checked('preflight.json', frozen['preflight_sha256']))
    verified_replay(root, parent, previous)
    report = json.loads(checked('report.json', frozen['report_sha256']))
    raw = checked('app.tar.gz', case['app_sha256'])
    files = archive_files(raw, parent['runtime'])
    app = evidence.index(files)
    if (pins['stage'] != STAGE or pins['compiler'] != COMPILER
            or pins['controller'][PREVIOUS.name] != case['predecessor_sha256']
            or pins['packet'] != evidence.digest(evidence.encoded(parent))
            or frozen['repair_origin'] != parent['provenance'] or preflight['pins'] != pins
            or preflight['dry']['app'] != parent['app'] or preflight['dry']['dry'] is not True
            or preflight['dry']['entries'] != 0 or report['initial'] != preflight['dry']['initial']
            or report['dry'] is not False or report['app'] != app):
        raise ValueError('Application does not match the repair')
    if any(app['files'].get(k) != parent['app']['files'].get(k) for k in parent['runtime']['names']):
        raise ValueError('Historical runtime changed')
    source = {name.removeprefix('requirements/'): digest for name, digest in baseline['inputs'].items()
              if name.startswith('requirements/')}
    # The kit includes unreferenced images. The original runtime provenance
    # indexes only the YAML and images it actually references.
    for name, digest in source.items():
        checked('kit/requirements/' + name, digest)
    directory = root / 'kit/requirements'
    names = ['requirements.yaml', *requirements.load(directory).image_references()]
    if not set(names) <= source.keys() or evidence.disk_index(directory, names)['sha256'] != parent['provenance']['source']:
        raise ValueError('Public requirements changed')
    audit = json.loads(checked('audit.json', reports['audit.json']))
    if (evidence.document(root, 'audit-binding.json') != dict(archive=case['app_sha256'],
            preflight=frozen['preflight_sha256'], audit=reports['audit.json'])
            or audit['final']['app'] != app['sha256']
            or previous_summary(audit['final']['raw']) != audit['final']['report']
            or regressions(preflight['own']['tests'], audit['own']) != audit['regressions']):
        raise ValueError('Historical audit does not match the application')
    provenance = dict(parent['provenance'], origin=STAGE, repair_compiler=COMPILER,
                      previous_app_sha256=parent['provenance']['app_sha256'], app_sha256=case['app_sha256'])
    return (files, dict(parent, app=app, provenance=provenance),
            dict(baseline, retained_own=audit['own'], scoring=marker))


def retained(case):
    files, packet, _ = comparison_input(case)
    return files, packet


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--harness', type=Path, required=True)
    args = parser.parse_args()
    selection = evidence.read(SELECTION.parent, SELECTION.name)
    files, packet = retained(json.loads(selection))
    adapter = SELECTION.with_suffix('.cjs')
    harness = args.harness.resolve()
    digest, modules = host.data_hash(adapter), harness_pin(harness)
    facts = observe(files, packet, adapter, digest, harness)
    diagnostics = summary(facts)
    if modules != harness_pin(harness) or selection != evidence.read(SELECTION.parent, SELECTION.name):
        raise ValueError('Observation environment changed')
    print(json.dumps(dict(kind='local-development-control', app=packet['app']['sha256'],
                          archive=packet['provenance']['app_sha256'], source=packet['provenance']['source'],
                          selection=evidence.digest(selection), adapter=digest, harness=modules,
                          observations=facts, diagnostics=diagnostics), indent=2))


if __name__ == '__main__':
    main()
