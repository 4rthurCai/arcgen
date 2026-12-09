#!/usr/bin/env python3
"""Offline measurement of description-derived diagnostics, separate from source scenarios.

Only --source is an author input. Freeze the source, manifest and draft before replay.
Quote checks prove provenance, never interpretation or complete coverage. This command
does not load credentials, call a model, edit an app or change normal self-test results.
Execute only locally reviewed drafts: the import/call checks are not a JavaScript sandbox.
"""

import argparse
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arcgen import acceptance, acceptance_drafts, acceptance_policy, checks, requirements
from scripts.acceptance_probe import sha
from scripts import review_lifecycle_probe as lifecycle


VARIANTS = ('normative', 'example-only', 'peer-unspecified', 'reload-unspecified')
INSTRUCTIONS = '''Propose zero to two useful public-UI diagnostics for normative description rules
not exercised by the enumerated scenarios. Do not change those scenarios or count diagnostics as
scenario coverage. Trace the same object's state through the prerequisite, trigger and observation.
Preserve qualifiers, opposite policies and the source's observable scope. Do not turn an example
into a rule or assume persistence, independence, markup, messages or an allowed setup not specified.
If a rule has no supported public setup or observation, report the uncertainty instead of inventing it.

Return a manifest and a separate TypeScript draft. The manifest has exactly source_sha256, checks
and unresolved. checks contains zero to two objects with id (RULE-1, RULE-2), rule, support,
precondition, trigger, observation and gap. rule is {owner,quote}, citing a unique verbatim passage
in that requirement's original description; support is a list of further {owner,quote} citations.
The four prose fields describe the public journey and why the listed scenarios do not exercise it.
unresolved is a list of short explanations, not extra tests. An empty checks list needs no draft.

For each check, write one top-level test whose title begins with its RULE ID and a space. Import
only named exports from '../harness/acceptance_fixture.cjs'. Use literal test.step labels SETUP,
TRIGGER and OBSERVE, awaiting actions and assertions. Every test gets a fresh browser and database.
Use only the source's public UI with exact names; no app code, API access or state injection.
For ordinary choices, use chooseOptionByLabel(field, displayedLabel) and expectSelectedLabel(field,
displayedLabel) from the fixture. A display label does not prescribe the control's internal value;
retain any separately specified native markup or stored-value requirement.
The OBSERVE label records where an observation happened, not proof that its assertion is required.
The manifest and draft require semantic review before interpreting any result.
'''


def source_tree(variant='normative'):
    if variant not in VARIANTS:
        raise ValueError('Unknown source variant')
    tree = lifecycle.source_tree()
    root = tree.nodes['R']
    root.text += (' Each workspace initially selects Cedar. Cedar has revision r1, Body First Cedar and '
        'one note Keep wording anchored to r1. Maple has revision r1, Body First Maple and no notes. '
        'Neither document initially has any approval.')
    for sid, (title, _) in lifecycle.POLICIES.items():
        # Neither scenario advances a document that was approved. Their setup is independent.
        tree.nodes[sid].scenarios = [
            {'id': sid + '-APPROVE', 'steps': [{'id': 'APPROVE',
                'Given': 'Cedar has its initial data and no approval.',
                'When': f'Open {title} from Home. Select Cedar and click Approve.',
                'Then': 'The status is Approved and Eligibility is Ready.'}]},
            {'id': sid + '-SAVE', 'steps': [{'id': 'SAVE',
                'Given': 'Maple has its initial data and no approval.',
                'When': f'Open {title} from Home. Select Maple, replace Body with Updated Maple and click Save.',
                'Then': 'The status is Saved, Revision is r2 and Body is Updated Maple.'}]},
        ]
        if variant == 'example-only':
            tree.nodes[sid].text = ('An explanatory example from another tool says: "An approval becomes '
                'Previous when a newer revision is saved." This example does not define how approvals '
                'apply across revisions in this workspace; that policy is unspecified.')
    if variant == 'peer-unspecified':
        root.text = root.text.replace('independent stored documents', 'stored documents').replace(
            'Editing one document never changes another document. ', '')
    elif variant == 'reload-unspecified':
        root.text = root.text.replace('Draft selection, text, revisions, history and notes survive navigation and reload.',
            'The visible outcomes are required immediately after each action. Behavior across reload is unspecified.')
    return tree


def source_input(variant='normative'):
    source = requirements.prompt(source_tree(variant))
    return {'instructions': INSTRUCTIONS, 'source_sha256': sha(source), 'source': source}


def validate_manifest(manifest, tree):
    """Bind literal citations only. A valid return still requires interpretation review."""
    if not isinstance(manifest, dict) or set(manifest) != {'source_sha256', 'checks', 'unresolved'}:
        raise ValueError('Manifest needs exactly source_sha256, checks and unresolved')
    if manifest['source_sha256'] != sha(requirements.prompt(tree)):
        raise ValueError('Manifest source hash differs from the supplied source')
    items, unresolved = manifest['checks'], manifest['unresolved']
    if not isinstance(items, list) or len(items) > 2:
        raise ValueError('Select zero to two diagnostics')
    if not isinstance(unresolved, list) or any(not isinstance(item, str) or not item.strip() for item in unresolved):
        raise ValueError('Unresolved entries must be nonempty explanations')
    original_ids = set(tree.nodes) | {s['id'] for n in tree.nodes.values() for s in n.scenarios}
    ids, citations = set(), {}

    def cite(value):
        if not isinstance(value, dict) or set(value) != {'owner', 'quote'}:
            raise ValueError('Each citation needs exactly owner and quote')
        owner, quote = value['owner'], value['quote']
        if not isinstance(owner, str) or owner not in tree.nodes or not isinstance(quote, str) or not quote.strip():
            raise ValueError('Citation owner and quote must exist in the source description')
        text = tree.nodes[owner].text
        start = text.find(quote)
        if start < 0 or text.find(quote, start + 1) >= 0:
            raise ValueError('Quote must occur verbatim exactly once in its owner description')
        return {**value, 'start': start, 'end': start + len(quote), 'description_sha256': sha(text)}

    for item in items:
        if not isinstance(item, dict) or set(item) != {
                'id', 'rule', 'support', 'precondition', 'trigger', 'observation', 'gap'}:
            raise ValueError('Diagnostic needs its ID, rule/support citations and four journey fields')
        rid = item['id']
        if not isinstance(rid, str) or not re.fullmatch(r'RULE-[A-Z0-9-]{1,24}', rid) or rid in ids | original_ids:
            raise ValueError('Diagnostic IDs must be distinct RULE IDs, separate from source identities')
        ids.add(rid)
        if any(not isinstance(item[key], str) or not item[key].strip()
               for key in ('precondition', 'trigger', 'observation', 'gap')):
            raise ValueError('Describe the precondition, trigger, observation and scenario gap')
        if not isinstance(item['support'], list):
            raise ValueError('Support must be a list of citations')
        citations[rid] = [cite(item['rule']), *(cite(value) for value in item['support'])]
    return citations


def _listed(raw, expected):
    try:
        if not isinstance(raw, dict):
            return False
        rows = list(acceptance.specs(raw))
        return (not raw.get('errors') and sorted(s.get('title', '').partition(' ')[0] for s in rows) == sorted(expected)
            and all(len(s.get('tests', [])) == 1 and s['tests'][0].get('expectedStatus') == 'passed' for s in rows))
    except (TypeError, AttributeError, KeyError):
        return False


def _observation(report, raw, rid):
    if (not isinstance(report, dict) or not isinstance(report.get('tests'), dict)
            or not acceptance.completed_report(report) or not _listed(raw, [rid])):
        return {'status': 'unverified', 'reason': 'Execution did not complete exactly its listed diagnostic'}
    rows = list(acceptance.specs(raw))
    results = rows[0]['tests'][0].get('results', [])
    if (not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], dict)
            or results[0].get('retry', 0) != 0 or results[0].get('status') not in ('passed', 'failed', 'timedOut')):
        return {'status': 'unverified', 'reason': 'Diagnostic was skipped, retried or incomplete'}
    entries = report.get('tests', {})
    if len(entries) != 1 or next(iter(entries)).partition(' ')[0] != rid:
        return {'status': 'unverified', 'reason': 'Execution identity differs from its selection'}
    row = next(iter(entries.values()))
    if (not isinstance(row, dict) or type(row.get('passed')) is not bool or row['passed'] != (results[0]['status'] == 'passed')
            or report.get('passed') != int(row['passed'])):
        return {'status': 'unverified', 'reason': 'Summary differs from its execution result'}
    if row['passed']:
        # A passing draft can assert only its setup, leaving OBSERVE empty. Step labels
        # and whole-test assertion presence cannot establish a business observation.
        return {'status': 'draft_passed', 'observation_verified': False}
    point = row.get('failed_operation', {})
    message = acceptance.error_key(report.get('errors', {}).get(row.get('error'), ''))[:1500]
    evidence = {'failure': point, 'previous_actions': row.get('previous_actions', []), 'message': message}
    # The reporter can retain the active matcher when the entire test runs out of
    # time. That point need not have received its own full observation window.
    if results[0]['status'] == 'timedOut':
        return {'status': 'unverified', 'reason': 'Whole-test time budget expired',
                **evidence}
    failed = point.get('group') == 'OBSERVE' and bool(re.fullmatch(r'to[A-Z]\w*', point.get('operation', '')))
    return {'status': 'observation_failed' if failed else 'unverified', **evidence}


def replay(manifest, draft, harness, modules, *, variant='normative', modes=lifecycle.MODES):
    tree = source_tree(variant)
    if validate_manifest(manifest, tree) and variant != 'normative':
        raise ValueError('Runtime controls are prepared only for the normative source; other inputs need separate review')
    if any(mode not in lifecycle.MODES for mode in modes):
        raise ValueError('Unknown runtime control')
    return replay_controls(manifest, draft, harness, modules, tree=tree, modes=modes, server_template=lifecycle.SERVER)


def replay_controls(manifest, draft, harness, modules, *, tree, modes, server_template):
    """Reviewed offline controls only; no model call, scenario registration or app edit."""
    citations = validate_manifest(manifest, tree)
    result = {'kind': 'source-rule-diagnostic-probe', 'source_sha256': manifest['source_sha256'],
        'manifest_sha256': sha(json.dumps(manifest, ensure_ascii=False, sort_keys=True)),
        'draft_sha256': sha(draft), 'citations': citations, 'semantic_review_required': True,
        'source_scenarios': [s['id'] for n in tree.nodes.values() for s in n.scenarios], 'controls': {}}
    if not citations:
        return {**result, 'status': 'not_run', 'reason': 'No diagnostic selected'}
    if (not isinstance(modes, (tuple, list)) or not modes
            or any(not isinstance(mode, str) or not mode for mode in modes) or len(set(modes)) != len(modes)):
        raise ValueError('Select distinct, nonempty runtime controls')
    if not harness or not modules:
        raise ValueError('Provide the cached harness and app modules')
    harness, modules = Path(harness).resolve(), Path(modules).resolve()
    if (not (harness / 'node_modules/@playwright/test/cli.js').is_file()
            or not (harness / 'browsers').is_dir() or not (modules / 'typescript/package.json').is_file()):
        raise ValueError('Provide the cached Playwright harness, browsers and app TypeScript modules')
    result.update(probe_sha256=sha(Path(__file__).read_text()),
        fixture_sha256=sha(Path(acceptance.__file__).with_name('acceptance_fixture.cjs').read_text()))
    with TemporaryDirectory(prefix='arc-source-rule-') as folder:
        output = Path(folder)
        key = str(output.resolve())
        (output / 'node_modules').symlink_to(modules)
        if (acceptance_policy.findings(output, draft)
                or set(acceptance_drafts.module_paths(output, draft, None)) != {'../harness/acceptance_fixture.cjs'}):
            raise ValueError('Diagnostic must use only fixture imports and public UI operations')
        parts = acceptance_drafts.split(output, draft)
        if (not parts or set(parts['bodies']) != set(citations) or set(parts['checked']) != set(citations)
                or any(not {'SETUP', 'TRIGGER', 'OBSERVE'} <= set(parts['steps'][rid]) for rid in citations)):
            raise ValueError('Use one top-level test per diagnostic, literal steps and completed assertions')
        acceptance.setup(output)
        for name in ('node_modules', 'browsers'):
            (output / '.arcgen/harness' / name).symlink_to(harness / name)
        server = output / 'backend/dist/server.js'
        server.parent.mkdir(parents=True)
        try:
            with acceptance.on_disk(output, {'diagnostics.spec.ts': draft}):
                path = output / '.arcgen/e2e/diagnostics.spec.ts'
                code, error = checks.run(['node', 'node_modules/typescript/bin/tsc', '--noEmit', '--skipLibCheck',
                    '--target', 'ES2022', '--module', 'Node16', '--lib', 'ES2022,DOM', str(path)], output, timeout=30)
                if code:
                    raise ValueError('Diagnostic typecheck failed: ' + error[-1000:])
                target = output / '.arcgen/diagnostic-list.json'
                code, error = acceptance.command(output, ['--list'], target, timeout=20)
                raw = json.loads(target.read_text()) if target.exists() else {}
                target.unlink(missing_ok=True)
                if code or not _listed(raw, citations):
                    raise ValueError('Listing must contain exactly one project result per diagnostic: ' + error[-500:])
                selections = {}
                for rid in citations:
                    grep = r'(?:^|\s)' + re.escape(rid) + r'(?=\s|$)'
                    # grep also matches another test's description, file or project name.
                    # Verify this exact selection before either test can mutate a database.
                    code, error = acceptance.command(output, ['--grep', grep, '--list'], target, timeout=20)
                    raw = json.loads(target.read_text()) if target.exists() else {}
                    target.unlink(missing_ok=True)
                    if code or not _listed(raw, [rid]):
                        raise ValueError('Diagnostic selection is ambiguous: ' + rid)
                    selections[rid] = grep
                for mode in modes:
                    body = server_template.replace('MODE', json.dumps(mode), 1)
                    server.write_text(body)
                    rows = {}
                    for index, rid in enumerate(citations):
                        serial = f'source-rule-{mode}-{index}'
                        grep = selections[rid]
                        # _execute starts a new server/database per diagnostic; no suite registry or original SCN edits.
                        try:
                            report = acceptance._execute(output, tree, serial, grep, False, time.monotonic() + 40)
                        except Exception as error:
                            rows[rid] = {'status': 'unverified', 'reason': 'Runner exception: ' + type(error).__name__}
                            acceptance.REPORTS.get(key, {}).pop('acceptance-' + serial + '.json', None)
                            continue
                        text = acceptance.REPORTS.get(key, {}).pop('acceptance-' + serial + '.json', '')
                        try:
                            raw = json.loads(text) if text else {}
                        except ValueError:
                            raw = {}
                        rows[rid] = _observation(report, raw, rid)
                    result['controls'][mode] = {'server_sha256': sha(body), 'diagnostics': rows}
        finally:
            acceptance.REPORTS.pop(key, None)
    return {**result, 'status': 'observed'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--source', action='store_true')
    action.add_argument('--manifest', type=Path)
    parser.add_argument('--variant', choices=VARIANTS, default='normative')
    parser.add_argument('--draft', type=Path)
    parser.add_argument('--harness', type=Path)
    parser.add_argument('--modules', type=Path)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    if args.source:
        print(json.dumps(source_input(args.variant), ensure_ascii=False, indent=2))
        return
    if not args.report or args.report.exists():
        parser.error('Provide a new --report path')
    manifest = json.loads(args.manifest.read_text())
    result = replay(manifest, args.draft.read_bytes().decode('utf-8') if args.draft else '',
                    args.harness, args.modules, variant=args.variant)
    with args.report.open('x') as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps({'status': result['status'], 'controls': {mode: {
        rid: row['status'] for rid, row in control['diagnostics'].items()}
        for mode, control in result['controls'].items()}, 'semantic_review_required': True}))


if __name__ == '__main__':
    main()
