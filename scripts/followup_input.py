"""Read a verified repair as a new application input. Keep the previous reports in the parent."""

import json

from compare_results import load_run
from final_controls import summary as original_summary
from final_input import archive_files, evidence, fixed_final, host
from final_repair import STAGE as PREVIOUS_STAGE, regressions


SELECTION = host.ROOT / 'benchmarks/stage-evaluation/github-followup.json'


def fixed_followup(case):
    if (case['schema'] != 1 or case['origin'] != 'retained-repair'
            or case['predecessor'] != 'github-final.json'):
        raise ValueError('Expected a selected retained repair')
    ancestor = evidence.read(SELECTION.parent, case['predecessor'])
    if evidence.digest(ancestor) != case['predecessor_sha256']:
        raise ValueError('Original selection changed')
    _, parent, previous = fixed_final(json.loads(ancestor))
    source = host.ROOT / evidence.relative(case['source_run'])
    for name, digest in case['reports'].items():
        if evidence.digest(evidence.read(source, name)) != digest:
            raise ValueError('Selected repair evidence changed')
    baseline = load_run(source, host.EXPECTED)
    result, frozen = baseline['result'], baseline['frozen']
    expected = {'frozen.json', 'result.json', result['evidence'], 'audit.json', 'audit-binding.json', 'grading.started'}
    if (set(case['reports']) != expected or 'phase' in result
            or result.get('evaluation_stage') != PREVIOUS_STAGE
            or result['task'] != case['task'] or result['task'] != previous['result']['task']
            or result['upstream'] != host.BENCH or result['image'] != host.LINUX_IMAGE
            or result['agent'] != case['source_compiler']
            or result['app_sha256'] != case['app_sha256']
            or {k: result[k] for k in ('passed', 'total')} != case['independent_baseline']
            or baseline['inputs'] != previous['inputs'] or baseline['rows'].keys() != previous['rows'].keys()):
        raise ValueError('Incompatible repair baseline')

    def bound(name, digest):
        data = evidence.read(source, name)
        if evidence.digest(data) != digest:
            raise ValueError('Repair input digest mismatch for ' + name)
        return data

    pins = frozen['pins']
    grading = json.loads(bound('grading.started', case['reports']['grading.started']))
    if (grading.get('archive') != case['app_sha256'] or not grading.get('image')
            or grading.get('wrapper') != pins['controller']['upstream_grader.cjs']):
        raise ValueError('Independent scoring identity mismatch')
    bound('kit/manifest.json', pins['kit'])
    preflight = json.loads(bound('preflight.json', frozen['preflight_sha256']))
    report = json.loads(bound('report.json', frozen['report_sha256']))
    raw = bound('app.tar.gz', case['app_sha256'])
    app = evidence.index(archive_files(raw, parent['runtime']))
    if (pins['stage'] != PREVIOUS_STAGE or pins['compiler'] != result['agent']
            or pins['controller'][case['predecessor']] != case['predecessor_sha256']
            or pins['packet'] != evidence.digest(evidence.encoded(parent))
            or frozen['repair_origin'] != parent['provenance']
            or preflight['pins'] != pins or preflight['own']['app'] != parent['app']['sha256']
            or preflight['dry']['app'] != parent['app'] or preflight['dry']['dry'] is not True
            or preflight['dry']['entries'] != 0 or report['dry'] is not False
            or report['initial'] != preflight['dry']['initial'] or report['app'] != app):
        raise ValueError('Repair does not link to selected original application')
    for name in parent['runtime']['names']:
        if app['files'].get(name) != parent['app']['files'].get(name):
            raise ValueError('Repair changed historical runtime')
    audit = json.loads(bound('audit.json', case['reports']['audit.json']))
    if (evidence.document(source, 'audit-binding.json') != dict(archive=case['app_sha256'],
            preflight=frozen['preflight_sha256'], audit=case['reports']['audit.json'])
            or audit['final']['app'] != app['sha256']
            or original_summary(audit['final']['raw']) != audit['final']['report']
            or audit['regressions'] != regressions(preflight['own']['tests'], audit['own'])):
        raise ValueError('Retained audit does not match this application')
    # Only the parent uses these two references for the next comparison.
    baseline = dict(baseline, retained_own=audit['own'], scoring=grading)

    # The runtime and own suite belong to the original generator. The app now
    # comes from its subsequent repair. No prior diagnostics enter the packet.
    provenance = dict(parent['provenance'], origin=case['origin'],
                      previous_app_sha256=parent['provenance']['app_sha256'],
                      repair_compiler=result['agent'], app_sha256=case['app_sha256'])
    return raw, dict(parent, app=app, provenance=provenance), baseline


if __name__ == '__main__':
    _, packet, baseline = fixed_followup(evidence.document(SELECTION.parent, SELECTION.name))
    print('Verified repair input', packet['app']['sha256'], 'files', len(packet['app']['files']),
          'retained suite files', len(packet['own_tests']), 'prior passes', baseline['result']['passed'])
