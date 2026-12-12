"""Bounded whole-app repair tools. Tests and compiler-owned code are always read-only."""

import fnmatch
import inspect
import json
import re
import time
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from arcgen import acceptance, browse, checks, contract, files, forms, free_scaffold, imports, lint, locators, log, scaffold, seeds, shell, source_snapshot, starter_state, wording, web_profile
from arcgen import evidence_view, repair_runtime, spec as specs
from arcgen.hook_rules import REPAIR_ONLY_TOOLS
from arcgen.edit_context import mismatch
from arcgen.rejected_write import RejectedWrite, fingerprint

PARAMS = {
    'read_file': ('0-based offset, default 400 lines. Spills wrap at 1000 chars. Report scenario: exact ID/title for evidence and original source step.', {'path':'string', 'offset':'integer', 'limit':'integer', 'scenario':'string'}, ['path']),
    'search': ('Regex search app files or saved spills by file, directory or glob.', {'pattern':'string', 'glob':'string', 'path':'string'}, ['pattern']),
    'edit_file': ('Replace exactly one occurrence of old with new in model-owned source. Optional draft is the token '
        'from a rejected write; it edits that unpublished version only if the live file is unchanged.',
        {'path':'string', 'old':'string', 'new':'string', 'draft':'string'}, ['path','old','new']),
    'write_file': ('Write a complete model-owned file. Compiler files and tests are read-only.', {'path':'string', 'content':'string'}, ['path','content']),
    'run_tests': ('Run UI tests on a fresh database. Omit grep for a full checkpoint. Repeated full requests reuse the last complete result for unchanged code; fresh=true reruns it to investigate flaky behavior.', {'grep':'string', 'fresh':'boolean'}, []),
    'replay_tests': ('Diagnose shared data by running two exact scenario IDs or listed test titles in order on one fresh database, each in a separate browser context. The IDs may be identical. Stops on the first failure unless continue_after_failure=true; that continues after a completed failing test to inspect its effects, never after incomplete or infrastructure results.', {'first':'string', 'second':'string', 'continue_after_failure':'boolean'}, ['first', 'second']),
    'check': ('Typecheck and deterministic role/label/interop/ARIA checks; static warnings can be false positives.', {}, []),
    'shell': ('Run a bash command in the app root (1 CPU, 2 GB; one heavy command at a time): npm run build, start the '
        'server on a free port with DATABASE_URL under .scratch/ and curl its API. Processes it starts stop when it '
        'returns; timeout defaults to 120 s (max 600). The UI tests and .arcgen stay hidden; no new npm packages.',
        {'command':'string', 'timeout':'integer'}, ['command']),
    'browse': (f'Walk one journey of up to {browse.MAX_STEPS} steps in Chromium on a fresh database. Actions use strict, exact locators. ' + browse.SYNTAX
        + '. Observe samples visibility now. Expect waits for visibility. Use expect-hidden after the intended view is ready. '
        'hold-get delays all matching fetch/XHR reads before dispatch. Trigger the read, wait-get, inspect the view, '
        'release-get to forward or simulate an HTTP error, then check the rendered outcome. Returns steps, the final '
        'accessibility snapshot, bounded earlier duplicate-name observations, final duplicate names '
        'and recent app request statuses on failure.',
        {'steps':'string'}, ['steps']),
    'remember': ('Replace working notes: cross-file decisions, failed approaches and next steps. Notes survive context compaction. Maximum 8000 characters; file/test state is tracked automatically.', {'notes':'string'}, ['notes']),
    'dispute_test': ('Dispute the current failure only with a precise quoted source contradiction. Changed failure evidence requires a new review. Maximum 10% of distinct tests.', {'name':'string','reason':'string'}, ['name','reason']),
    'finish': ('Finish the current phase after its checks, or explain the remaining blocker.', {'summary':'string'}, ['summary']),
}


def _binding_error(name, args, accepted):
    """Explain rejected field names from the public contract, never echo argument values."""
    _, fields, required = PARAMS[name]

    def names(keys):
        shown = [str(key)[:60] for key in keys[:8]]
        return json.dumps(shown, ensure_ascii=False) + (f' ({len(keys) - 8} more)' if len(keys) > 8 else '')

    problems = []
    if not isinstance(args, dict):
        problems.append('Expected a JSON object.')
    else:
        missing = [key for key in required if key not in args]
        extra = [key for key in args if key not in accepted]
        if missing:
            problems.append('Missing required fields: ' + names(missing) + '.')
        if extra:
            problems.append('Unexpected fields: ' + names(extra) + '.')
    return (f'Invalid arguments for {name}. ' + ' '.join(problems)
        + f' Required: {", ".join(required) or "(none)"}.'
        + f' Optional: {", ".join(key for key in fields if key not in required) or "(none)"}.'
        + ' No tool action was performed.')


def test_request_error(args):
    """Model-originated requests cannot opt into the automatic hook's bookkeeping."""
    fields = PARAMS['run_tests'][1]
    if args.keys() - fields.keys():
        return _binding_error('run_tests', args, fields)
    if ('grep' in args and not isinstance(args['grep'], str)
            or 'fresh' in args and type(args['fresh']) is not bool):
        return 'Invalid run_tests arguments. Use a string for grep and a JSON boolean for fresh. No tests started.'
    return ''


def _braces(glob):
    """fnmatch has no {a,b}; expand it (`frontend/**/*.{ts,tsx}`)."""
    match = re.search(r'\{([^{}]*)\}', glob)
    if not match:
        return [glob]
    return [g for part in match.group(1).split(',') for g in _braces(glob[:match.start()] + part + glob[match.end():])]


ANSI = re.compile(r'\x1b\[[0-9;]*m')
DIGEST_CHARS = 20000
SNAPSHOT_GROUPS, SNAPSHOT_CHARS = 6, 1500
SPILL_DIR = '.arcgen/agent/spill'
SPILL_LINE = 1000
EVIDENCE_LABEL = 'Full evidence per test (steps, aria snapshot at failure, console/API errors)'
GROUP_REPORT = re.compile(r'^passed \d+ of \d+\. ' + re.escape(EVIDENCE_LABEL) + r': ('
                          + re.escape(SPILL_DIR) + r'/\d+\.txt)(?:\n|$)')


def _named_controls(snapshot, target, preview_chars):
    """Expose observed names not already in the page excerpt, without inferring their scope."""
    if len(snapshot) <= preview_chars:
        return ''
    calls = list(locators.CALL.finditer(target))
    if not calls:
        return ''
    call = calls[-1]
    if not call[3] or not re.fullmatch(r'(?:\.(?:first|last)\(\))*', target[call.end():]):
        return ''
    name = json.dumps(call[4], ensure_ascii=False)
    pattern = re.compile(r'^ *- [a-z]+ ' + re.escape(name) + r'(?= |:|$)[^\n]*', re.M)
    shown, later = set(), []
    for match in pattern.finditer(snapshot):
        line = match[0].strip()
        if match.start() >= preview_chars and line not in shown:
            later.append(line if len(line) <= 130 else line[:127] + '...')
        shown.add(line)
        if len(later) == 3:
            break
    location = 'later on the page' if preview_chars else 'on the page'
    return f'\nSame name {location} (check its scope):\n' + '\n'.join(later) if later else ''


def _error_preview(error):
    """Keep Playwright's expected and observed values together in the first repair message."""
    limit = 500
    if len(error) <= limit:
        return error
    summary, marker, _ = error.partition('\nCall log:\n')
    summary = summary.rstrip()
    if not marker or len(summary) <= limit:
        return error[:limit]
    labels = list(re.finditer(r'^(Expected|Received)(?: [a-z]+)*:', summary, re.M))
    if [label[1] for label in labels] != ['Expected', 'Received']:
        return error[:limit]
    expected, received = labels

    def excerpt(text, size):
        if len(text) <= size:
            return text
        tail = size // 3
        return text[:size - tail - 5] + ' ... ' + text[-tail:]

    wanted = excerpt(summary[expected.start():received.start()].rstrip(), 140)
    actual = excerpt(summary[received.start():], 220)
    context = excerpt(summary[:expected.start()].rstrip(), limit - len(wanted) - len(actual) - 2)
    return '\n'.join((context, wanted, actual)).lstrip('\n')


def _recent_writes(test):
    """Bounded observed routes, never request values or a claim of persisted state."""
    entries = test.get('recentMutations')
    if not isinstance(entries, list):
        return []
    rows = []
    for entry in entries[-6:]:
        if not isinstance(entry, dict):
            continue
        method, path, status = (entry.get(key) for key in ('method', 'path', 'status'))
        if (method not in ('POST', 'PUT', 'PATCH', 'DELETE') or not isinstance(path, str)
                or not path.startswith('/') or path.startswith('//')
                or not (type(status) is int and 100 <= status <= 599
                        or isinstance(status, str) and status in ('pending', 'failed'))):
            continue
        route = log.one_line(path.split('?', 1)[0].split('#', 1)[0], 160)
        rows.append(f'{method} {route} -> {status}'
                    + (' (response transfer failed)' if entry.get('transferFailed') is True else ''))
    return rows[-3:]


def _failure_index(overview, ranked, result, full_path):
    """Fit representative failures in the space formerly used by a head/tail spill preview."""
    lines = [overview[:1200], f'Full grouped report: {full_path} (read_file).']
    for rank, (key, members) in enumerate(ranked):
        title, sample = members[0]
        action = sample.get('failed_operation') or {}
        message = ANSI.sub('', result.get('errors', {}).get(key, ''))
        values = [log.one_line(line, 90) for line in _error_preview(message).splitlines()
                  if line.startswith(('Expected', 'Received'))]
        cause = ' / '.join(values) or log.one_line(message, 130)
        detail = log.one_line(acceptance.operation(sample) or action.get('group', ''), 165)
        observed = _named_controls(sample.get('aria') or '', action.get('target') or '', 0)
        group = (f'[{key}] {len(members)} test(s), e.g. {title.partition(" ")[0][:120]}: {detail}\n{cause}'
                 + (f'\n{log.one_line(observed, 175)}' if observed else ''))
        if rank < SNAPSHOT_GROUPS and (writes := _recent_writes(sample)):
            group += '\nLast observed write (HTTP status only): ' + writes[-1]
        if sum(len(line) + 1 for line in lines) + len(group) > 3450:
            break
        lines.append(group)
    shown = len(lines) - 2
    if shown < len(ranked):
        lines.append(f'{len(ranked) - shown} additional error groups in the full report.')
    return '\n'.join(lines)


def _spill_preview(page, start):
    """Show both ends of a long saved range and point to the first complete chunk in between."""
    def fitting_lines(lines, budget):
        count = 0
        for line in lines:
            budget -= len(line) + 1
            if budget < 0:
                break
            count += 1
        return count

    head = fitting_lines(page, 1750)
    tail = len(page) - fitting_lines(reversed(page), 1750)
    chunk = fitting_lines(page[head:tail], DIGEST_CHARS)
    notice = (f'Omitted lines {start + head + 1}-{start + tail}. '
              f'Read the same path with offset={start + head}, limit={chunk}.')
    return '\n'.join([*page[:head], notice, *page[tail:]])


def _source_case(tree, title):
    token = title.partition(' ')[0]
    cases = [(node.id, case) for node in tree.nodes.values() for case in node.scenarios]
    matches = [(rid, case) for rid, case in cases if case.get('id') == token]
    # Old reports may add one separator. A literal declared identity wins first.
    if not matches and token.endswith(':'):
        matches = [(rid, case) for rid, case in cases if case.get('id') == token[:-1]]
    return matches[0] if len(matches) == 1 else None


def _failed_source_step(case, group):
    steps = case.get('steps') or []
    if len(steps) == 1:
        return steps[0]
    if not isinstance(group, str):
        return None

    def starts(identifier):
        return group == identifier or (group.startswith(identifier)
            and len(group) > len(identifier) and group[len(identifier)].isspace())

    named = [step for step in steps if isinstance(step.get('id'), str) and step['id']]
    identifiers = {step['id'] for step in named}
    # Literal punctuation wins over an alias consuming the same prefix. A longer
    # legacy prefix can still conflict with a shorter literal multiword ID.
    matches = [step for step in named if starts(step['id'])
        or (step['id'] + ':' not in identifiers and starts(step['id'] + ':'))]
    return matches[0] if len(matches) == 1 else None


def _source_step(tree, title, group):
    matched = _source_case(tree, title)
    if not matched:
        return None
    rid, case = matched
    step = _failed_source_step(case, group)
    if step is None:
        return None
    source = {'requirement':rid, 'id':step.get('id')}
    clauses = [(key, value) for key, value in step.items()
        if isinstance(key, str) and key.lower() in ('given', 'when', 'then') and isinstance(value, str)]
    # Canonical role names are convenient only when they are lossless. A source
    # may declare Then and THEN separately; preserve its keys/order in that case.
    distinct = len({key.lower() for key, _ in clauses}) == len(clauses)
    for key, value in clauses:
        # Large source clauses can include uploaded files or seed tables. Keep both ends clearly marked.
        if len(value) > 900:
            value = f'{value[:540]} ... [{len(value) - 780} chars omitted] ... {value[-240:]}'
        source[key.title() if distinct else key] = value
    return source if len(source) > 2 else None


def _scenario_evidence(content, scenario, tree):
    try:
        report = json.loads(content)
    except ValueError:
        raise ValueError('Use the full evidence file named in the test result.') from None
    if not isinstance(report, dict) or not isinstance(report.get('tests'), dict):
        raise ValueError('This file is not a test report.')
    tests = report['tests']
    titles = [scenario] if scenario in tests else [t for t in tests if t.partition(' ')[0] == scenario]
    if not titles:
        declared = {case.get('id') for node in tree.nodes.values() for case in node.scenarios}
        titles = [t for t in tests if t.partition(' ')[0] not in declared
            and t.partition(' ')[0] == scenario + ':']
    if len(titles) != 1:
        raise ValueError(f'Expected one exact test ID or title, found {len(titles)}. Use its listed title.')
    title = titles[0]
    test = tests[title]
    evidence = {'title': title}
    if not test.get('passed'):
        group = (test.get('failed_operation') or {}).get('group') or ''
        if source := _source_step(tree, title, group):
            evidence['original_source_step'] = source
        if matched := _source_case(tree, title):
            node = tree.nodes[matched[0]]
            if node.text:
                # Requirement prose can distinguish controls that a scenario only
                # refers to indirectly. Keep it verbatim and let read_file paginate;
                # target-name matching cannot safely infer ownership or a dispute.
                evidence['original_source_requirement'] = {
                    'id': node.id, 'name': node.name, 'description': node.text}
    evidence.update(test)
    if test.get('error') in report.get('errors', {}):
        evidence['group_error_message'] = report['errors'][test['error']]
    # A long list of observations or earlier steps must not bury the actual failure.
    # Reorder the view only; the saved report and every field remain unchanged.
    first = ('title', 'passed', 'original_source_step', 'failed_operation', 'error',
             'group_error_message', 'url', 'path_notes', 'original_source_requirement')
    last = ('verified_source', 'steps', 'aria')
    order = [*first, *(key for key in evidence if key not in first and key not in last), *last]
    evidence = {key: evidence[key] for key in order if key in evidence}
    rendered = json.dumps(evidence, ensure_ascii=False, indent=2)
    # JSON permits these literal separators, but read_file's splitlines would
    # consume them. Escape only those characters so pagination stays lossless.
    for char in ('\u0085', '\u2028', '\u2029'):
        rendered = rendered.replace(char, f'\\u{ord(char):04x}')
    return rendered


def _report_test_lines(content):
    """Annotate canonical report lines with their test or grouped-error owners."""
    if '\n  "tests": {' not in content:
        return {}
    try:
        report = json.loads(content)
    except ValueError:
        return {}
    if (not isinstance(report, dict) or not isinstance(report.get('tests'), dict)
            or not isinstance(report.get('errors'), dict)
            or any(type(report.get(key)) is not int for key in ('passed', 'total'))
            or content != json.dumps(report, ensure_ascii=False, indent=2)):
        return {}
    starts = {'    ' + json.dumps(title, ensure_ascii=False) + ': ' + opening: title
        for title, row in report['tests'].items() if isinstance(row, dict)
        for opening in ('{', '{}')}
    error_owners = {}
    for title, row in report['tests'].items():
        key = row.get('error') if isinstance(row, dict) else None
        if isinstance(key, str) and key in report['errors']:
            count, first = error_owners.get(key, (0, title))
            error_owners[key] = count + 1, first
    decoder = json.JSONDecoder()
    owners, section, title, index = {}, None, None, 0
    # JSON uses LF for formatting. Other Unicode line separators inside a key
    # belong to that title, but read_file still counts them as displayed lines.
    for line in content.split('\n'):
        displayed = max(1, len(line.splitlines()))
        if line == '  "tests": {':
            section = 'tests'
        elif line == '  "errors": {':
            section, title = 'errors', None
        elif section and line.startswith('  }'):
            section, title = None, None
        elif section == 'tests':
            if line.startswith('    "'):
                title = starts.get(line.rstrip(','))
            if title is not None:
                owners.update((offset, title) for offset in range(index, index + displayed))
        elif section == 'errors':
            if line.startswith('    "'):
                key, end = decoder.raw_decode(line[4:])
                title = ((key, *error_owners.get(key, (0, None)))
                    if key in report['errors'] and line[4 + end:].startswith(':') else None)
            if title is not None:
                owners.update((offset, title) for offset in range(index, index + displayed))
        index += displayed
    return owners


SCHEMA = [{'type':'function', 'function':{'name':name, 'description':description, 'parameters':{
    'type':'object', 'properties':{k:{'type':v} for k,v in params.items()}, 'required':required,
    'additionalProperties':False}}} for name,(description,params,required) in PARAMS.items()]


FREE_ONLY = ('shell', 'browse')


def schema(spec, *, building=False):
    """Keep common tools in the same order. Repair adds the three test tools at the end."""
    common = [tool for tool in SCHEMA if tool['function']['name'] not in REPAIR_ONLY_TOOLS
        and (spec.get('free') or tool['function']['name'] not in FREE_ONLY)]
    if building:
        return common
    return common + [tool for tool in SCHEMA if tool['function']['name'] in REPAIR_ONLY_TOOLS]


# A full run more than this many tests below the best tested version is reverted at once.
REVERT_MARGIN = 2


def _text(raw: bytes) -> str | None:
    if b'\0' in raw:
        return None
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return None


def _status_format_conflict(tree, error):
    """An integer-only assertion can reject the exact range format the source gives the same status."""
    if 'expect(locator).toHaveText(expected) failed' not in error:
        return None
    patterns = {r'Expected pattern: /^\d+$/', r'Expected pattern: /^-?\d+$/'}
    if patterns.isdisjoint(error.splitlines()):
        return None
    target = re.search(r'^Locator: arc-source \d+ (\S+) status ([^\n]+)$', error, re.M)
    received = re.search(r'^Received string:\s*("[^"\n]*")$', error, re.M)
    if not target or not received:
        return None
    pair = contract.index(tree).get(target[1], {})
    template = pair.get('display_format')
    if not template or pair['name'] != target[2]:
        return None
    parts = re.split(r'<[\w -]+>|\{[\w -]+\}', template)
    if not any(parts) or re.split(r'[0-9]+', received[1][1:-1]) != parts:
        return None
    return (f'The observed status text matches the format in {pair["format_requirement"]}: {template}. '
        'The test expects an integer alone. Check this view and its values against both requirements before editing.')


def _native_option_clicks(failing, errors):
    """Identify a resolved HTML option that Playwright could not click after a named field."""
    fields = {}
    for _, row in failing:
        prior = row.get('previous_actions') or []
        action = row.get('failed_operation') or {}
        if not prior or prior[-1].get('operation') != 'Click' or action.get('operation') != 'Click':
            continue
        owner = re.fullmatch(r'(?:arc-source \d+ \S+|arc-locator \d+) combobox (.+)', prior[-1].get('target', ''))
        choice = locators.CALL.fullmatch(action.get('target', ''))
        if not owner or not choice or choice[2] != 'option' or not choice[3]:
            continue
        call_log = ANSI.sub('', errors.get(row.get('error'), '')).partition('\nCall log:\n')[2].split('\n\n', 1)[0]
        if (re.search(r'^\s*- locator resolved to <option[ >]', call_log, re.M)
                and re.search(r'^\s*- element is not visible\s*$', call_log, re.M)):
            fields.setdefault(owner[1], []).append(choice[4])
    for field, choices in sorted(fields.items(), key=lambda item: -len(item[1]))[:3]:
        examples = ', '.join(log.one_line(s, 60) for s in dict.fromkeys(choices))[:140]
        yield (f'{len(choices)} test(s) clicked {log.one_line(field, 80)}, then resolved an HTML option '
               f'({examples}) that Playwright could not click. If the source calls for ordinary selection, '
               'use browse to select through the field in its source-defined scope and check the downstream outcome.')


def _visible_rejections(failing):
    """Group rejected app mutations whose response message is still on the page at failure."""
    groups = {}
    for title, test in failing:
        page = urlsplit(test.get('url') or '')
        snapshot = ' '.join((test.get('aria') or '').split())
        for error in test.get('apiErrors', []):
            method, status = error.get('method'), error.get('status')
            if method not in ('POST', 'PUT', 'PATCH', 'DELETE') or status not in (400, 409, 422):
                continue
            endpoint = urlsplit(error.get('url') or '')
            if not page.netloc or (endpoint.scheme, endpoint.netloc) != (page.scheme, page.netloc):
                continue
            try:
                body = json.loads(error.get('body') or '')
            except (ValueError, TypeError):
                continue
            message = (body.get('error') or body.get('message')) if isinstance(body, dict) else None
            if isinstance(message, str) and (message := ' '.join(message.split())) and message in snapshot:
                core = (method, status, message)
                scopes = [('path', endpoint.path)]
                action = test.get('failed_operation') or {}
                error_id = test.get('error')
                if (type(error_id) in (str, int) and error_id != ''
                        and all(isinstance(action.get(key), str) and action[key]
                                for key in ('operation', 'target'))):
                    # The same observed browser failure can follow requests to different
                    # records. Keep concrete endpoints; do not guess an ID or route schema.
                    scopes.append(('failure', error_id, action['operation'], action['target']))
                for scope in scopes:
                    groups.setdefault((core, scope), set()).add((title, endpoint.path))
    repeated = sorted(groups.items(), key=lambda item: (
        -len({title for title, _ in item[1]}), -len(item[1])))
    lines, shown = [], {}
    for (core, _), observations in repeated:
        titles = {title for title, _ in observations}
        if len(titles) < 2 or any(observations <= group for group in shown.get(core, ())):
            continue
        paths = sorted({path for _, path in observations})
        method, status, message = core
        endpoints = paths[0] if len(paths) == 1 else 'requests to ' + ', '.join(
            log.one_line(path, 160) for path in paths[:2]) + (
            f' and {len(paths) - 2} other endpoint(s)' if len(paths) > 2 else '')
        lines.append(f'{method} {endpoints} returned HTTP {status} and the page still displayed {message[:240]!r} '
            f'in {len(titles)} failing scenarios. Check whether the source expects this rejection, '
            'and inspect its action and prerequisites. '
            f'Examples: {", ".join(sorted(titles)[:2])}')
        shown.setdefault(core, []).append(observations)
        if len(lines) == 3:
            break
    return lines


def _failing_prerequisites(tree, failing):
    """Use direct source dependencies as leads only when both ends have failing scenarios."""
    failed = {name.split()[0] for name, _ in failing if name.strip()}
    by_node = {rid: [s['id'] for s in node.scenarios if s.get('id') in failed]
        for rid, node in tree.nodes.items()}
    downstream = {}
    for rid, ids in by_node.items():
        if ids:
            for dep in tree.nodes[rid].dependencies:
                if dep != rid and by_node.get(dep):
                    downstream.setdefault(dep, set()).update(ids)
    hints = []
    for dep, ids in sorted(downstream.items(), key=lambda item: (-len(item[1]), item[0]))[:3]:
        hints.append(f'{dep} ({by_node[dep][0]}) is a declared prerequisite of requirements with '
            f'{len(ids)} failing scenario(s), including {sorted(ids)[0]}. Compare their first failing actions.')
    return hints


def _replay_contract_note(tree, order, runs):
    if (len(runs) != 2 or not all(acceptance.completed_report(run) for run in runs)
            or runs[0]['passed'] != runs[0]['total'] or runs[1]['passed'] == runs[1]['total']):
        return ''
    title = order[1][0]
    row = runs[1]['tests'].get(title)
    if not row or row.get('passed'):
        return ''
    matched = _source_case(tree, title)
    step = _failed_source_step(matched[1], (row.get('failed_operation') or {}).get('group', '')) if matched else None
    lines = ['The preceding scenario passed on this shared database; the second failed. '
        'This alone does not establish a test error or an app error. Compare the failed operation above '
        'with the second scenario\'s actual preconditions and required outcome:']
    for key, value in (step or {}).items():
        if isinstance(key, str) and key.lower() in ('given', 'when', 'then') and isinstance(value, str):
            lines.append(f'Source {key}: {value[:1200]}' + (' [truncated; read the original step]' if len(value) > 1200 else ''))
    if not step:
        lines.append('The failed operation could not be matched to one source step; read the original scenario.')
    lines.append('If the earlier operation invalidated an explicit Given, diagnose that setup. '
        'If a helper imposes an unstated value, preserve the source-defined data scope and persistence; '
        'do not add account-specific or seeded-record exceptions solely to satisfy it. '
        'Use dispute_test only with a quoted source contradiction. Replay does not change scores or disputes.')
    return '\n'.join(lines)


def _full_outcomes(report):
    """Exact membership and explicit outcomes for comparisons within one immutable suite."""
    if (not isinstance(report, dict) or not isinstance(report.get('tests'), dict)
            or not acceptance.completed_report(report)):
        return {}
    rows = report['tests']
    if (type(report.get('passed')) is not int or type(report.get('total')) is not int
            or any(not isinstance(title, str) or not title.strip() or not isinstance(row, dict)
                   or type(row.get('passed')) is not bool for title, row in rows.items())):
        return {}
    outcomes = {title: row['passed'] for title, row in rows.items()}
    return outcomes if sum(outcomes.values()) == report['passed'] else {}


class Tools:
    def __init__(self, output, spec, tree, initial, remaining, *, starter_decision=None, runtime=None):
        self.output, self.spec, self.tree, self.remaining = output.resolve(), spec, tree, remaining
        self.runtime = runtime
        if runtime is not None:
            if not spec.get('free'):
                raise ValueError('Historical runtime requires free-mode repair')
            runtime.verify(self.output)
        self.initial = self.latest = initial
        self.best_result = initial if acceptance.completed_report(initial) else {}
        self._checkpoint_passes = _full_outcomes(initial)
        self.dirty, self.partial, self.finished = False, False, False
        self.serial, self.stalled, self.spills, self.calls = 0, 0, 0, {}
        self.revision, self.compactions = 0, 0
        # Compiler-owned phase instructions and the exact message currently carrying them.
        self.phase_context = None
        self.full_revision = self.revision if acceptance.completed_report(initial) else None
        self.last_complete = self._test_measurement(initial, self.revision)
        self.best_revision = self.full_revision
        self.test_skip_reason = None
        self.reused_suites = 0
        self._build_after_shell = False
        self._shell_built_revision = None
        self._picker_failures = set()
        self._listener_reviews = set()
        self._rejected_write = None
        self.test_seconds = {'full': 0.0, 'selected': 0.0}
        self.tool_seconds = {}
        self.full_evidence, self.latest_evidence, self.best_evidence = None, None, None
        notes = self.output / '.arcgen/agent/notes.txt'
        self.notes = notes.read_text() if notes.is_file() else ''
        self.disputed, self.history, self.reverts = {}, [], 0
        self.dispute_signatures = {}
        self.free = bool(spec.get('free'))
        self.starters = starter_state.EmptySeed(self.output, tree, self.free, starter_decision)
        self.roots = ('frontend/src', 'backend/src', 'frontend/public') if self.free else ('frontend/src', 'backend/src')
        # Without a spec the template libraries are fixed too; with one, module ownership keeps them read-only.
        self.fixed = free_scaffold.fixed(scaffold.owned(spec)) if self.free and runtime is None else {}
        self.compiler = set(runtime.fixed) if runtime is not None else set(scaffold.owned(spec)) | set(self.fixed)
        self.best_source = self.source_state()
        self.best = self.best_source.files()
        self.restore_error = None
        self.best_score = self.best_result.get('passed', 0)
        self.best_unfinished = set(self.placeholders())

    def path(self, relative, write=False):
        prefix = f'{self.output}/'
        relative = relative[len(prefix):] if isinstance(relative, str) and relative.startswith(prefix) else relative
        name = PurePosixPath(relative)
        path = (self.output / relative).resolve()
        if name.is_absolute() or '..' in name.parts or '\\' in relative or not path.is_relative_to(self.output) or str(path.relative_to(self.output)) != relative:
            raise ValueError('Path escapes output')
        # The acceptance tests stay unreadable, as the graders' are: a loop that reads them bends the app to their
        # guesses (Lite d85fbf30d62a added a same-named button per search result to satisfy one).
        allowed = (any(relative.startswith(root + '/') for root in self.roots) or relative.startswith('.arcgen/agent/spill/')
            or relative in {'.arcgen/spec.json', '.arcgen/vision.json', '.arcgen/agent/notes.txt',
                'package.json', 'frontend/package.json', 'backend/package.json'})
        if relative.startswith('src/'):
            raise ValueError(f'Paths start at the app root: frontend/{relative} or backend/{relative}')
        if not allowed or '.env' in name.parts or 'node_modules' in name.parts:
            raise ValueError('Only app source, spec, vision and spill files are readable; the UI tests are hidden')
        if write and not self._writable_source(relative):
            raise ValueError('Read-only path: writes require model ownership')
        return path

    def _owned(self, relative):
        if self.free:
            return any(relative.startswith(root + '/') for root in self.roots)
        return any(specs.owns(m, relative) for m in self.spec['modules'])

    def _app_files(self):
        for root in self.roots:
            folder = self.output / root
            if folder.resolve() != folder:
                continue
            for path in folder.rglob('*'):
                relative = path.relative_to(self.output)
                if path.is_symlink() or not path.is_file() or '.env' in relative.parts or 'node_modules' in relative.parts:
                    continue
                yield str(relative), path

    def snapshot(self) -> dict[str, bytes]:
        return self.source_state().files()

    def _writable_source(self, name):
        return (name not in self.compiler and self._owned(name)
                and (self.runtime is None or not self.runtime.protects(name)))

    def source_state(self):
        return source_snapshot.capture(self.output, self.roots, self._writable_source)

    def checkpoint_unchanged(self):
        """A historical test result cannot be restored by reinstalling identical state."""
        if self.best_revision is None:
            return False
        try:
            current = self.source_state()
            if (current.blocked or self.best_source.blocked or current != self.best_source
                    or self.starters.export() != self.starters.best):
                return False
            # Even an unchanged snapshot can contain an invalid saved link. The
            # restore validator checks it before its no-change return, without writes.
            source_snapshot.restore(self.output, self.best_source, current,
                                    self.roots, self._writable_source, self.compiler)
        except (source_snapshot.RestoreError, OSError):
            return False
        return True

    @repair_runtime.guarded
    def restore(self):
        # An initial snapshot without a completed full run is not a recovery point.
        if self.best_revision is None:
            return False
        if self.checkpoint_unchanged():
            self.restore_error = None
            return False
        self._rejected_write = None
        try:
            source_snapshot.restore(self.output, self.best_source, self.source_state(),
                                    self.roots, self._writable_source, self.compiler)
        except (source_snapshot.RestoreError, OSError) as error:
            preserved = getattr(error, 'preserved', True)
            self.restore_error = {'message': str(error)[:1200], 'current_preserved': preserved}
            if backup := getattr(error, 'backup', None):
                self.restore_error['backup'] = backup
            if not preserved:
                self.dirty, self.full_revision = True, None
                self.revision += 1
            log.record('checkpoint_restore_failed', **self.restore_error)
            return False
        except BaseException as error:
            self.dirty, self.full_revision = True, None
            self.revision += 1
            self.restore_error = {'message':type(error).__name__, 'current_preserved':False}
            if backup := getattr(error, 'restore_backup', None):
                self.restore_error['backup'] = backup
            raise
        self.restore_error = None
        self.starters.restore()
        self.dirty, self.full_revision = True, None
        self.revision += 1
        return True

    def read_file(self, path, offset=0, limit=400, scenario=None):
        target = self.path(path)
        content = _text(target.read_bytes())
        if content is None:
            return f'{path}: binary file'
        saved = target.is_relative_to(self.output / SPILL_DIR)
        if scenario is not None:
            if not saved:
                raise ValueError('Use scenario with a saved test evidence path.')
            if reference := GROUP_REPORT.match(content):
                content = self.path(reference[1]).read_text(encoding='utf-8')
            content = _scenario_evidence(content, scenario, self.tree)
        lines = content.splitlines()
        if saved:
            lines = [line[i:i+SPILL_LINE] for line in lines for i in range(0,max(1,len(line)),SPILL_LINE)]
        start = max(0, offset)
        stop = min(len(lines), start + min(800, limit))
        page = [f'{i+1}: {lines[i]}' for i in range(start, stop)]
        text = '\n'.join(page)
        if len(text) <= DIGEST_CHARS:
            return text
        if not saved:
            # Ordinary source lines can be paged in place. Spilling an otherwise
            # useful read creates a second path/line-number system and another
            # model request before it can inspect the requested code.
            size = 0
            for index, line in enumerate(page):
                notice = (f'Continue this read on the same path with offset={start + index}, '
                          f'limit={stop - start - index}.')
                if size + len(line) + len(notice) + 1 > DIGEST_CHARS:
                    if index == 0:
                        # If the first line and notice cannot fit together, line
                        # offsets cannot advance. Keep the lossless spill fallback.
                        return text
                    return '\n'.join([*page[:index], notice])
                size += len(line) + 1
            return text
        if scenario is None:
            return _spill_preview(page, start)
        # Continue on the same immutable case instead of spilling this page to another file.
        size = 0
        for index, line in enumerate(page):
            notice = f'Continue this read with offset={start + index}.'
            if size + len(line) + len(notice) + 1 > DIGEST_CHARS:
                page[index:] = [notice]
                break
            size += len(line) + 1
        return '\n'.join(page)

    def _search_spills(self, regex, globs):
        directory = self.output / SPILL_DIR
        matches, searched = [], 0
        for target in sorted(directory.glob('*.txt'), key=lambda p: (len(p.stem), p.stem), reverse=True):
            relative = target.relative_to(self.output).as_posix()
            if not target.stem.isdecimal() or not any(fnmatch.fnmatchcase(relative, g) for g in globs):
                continue
            if target.is_symlink() or not target.is_file():
                continue
            searched += 1
            content = self.path(relative).read_text(encoding='utf-8')
            owners = None
            line_number = 1
            for index, line in enumerate(content.splitlines()):
                match = regex.search(line)
                if match:
                    if len(matches) == 12:
                        return '\n'.join([*matches, 'More matches. Narrow the file glob or expression.'])
                    if owners is None:
                        owners = _report_test_lines(content)
                    start = max(0, match.start() - 40)
                    excerpt = line[start:start + 180]
                    location = line_number + min(match.start(), max(0, len(line) - 1)) // SPILL_LINE
                    title = owners.get(index)
                    if isinstance(title, tuple):
                        group, count, first = title
                        owner = ('[error group ' + json.dumps(group[:60]) + f'; {count} test(s)'
                            + ('; example ' + json.dumps(first[:180])
                               + ('...' if len(first) > 180 else '') if first is not None else '') + '] ')
                    else:
                        owner = ('[test ' + json.dumps(title[:220])
                            + ('...' if len(title) > 220 else '') + '] ') if title is not None else ''
                    matches.append(f'{relative}:{location}: ' + owner + ('...' if start else '') + excerpt
                                   + ('...' if start + len(excerpt) < len(line) else ''))
                line_number += max(1, (len(line) + SPILL_LINE - 1) // SPILL_LINE)
        if not searched:
            return 'No saved files match this glob. Use the evidence path from the test result.'
        return '\n'.join(matches) or f'No matching lines in {searched} saved file(s). For one test use read_file(path, scenario=ID).'

    def search(self, pattern, glob='**/*', path=None):
        if path is not None:
            if glob != '**/*' and glob != path:
                raise ValueError('Use one search path or glob.')
            glob = path
        glob = glob.rstrip('/')
        if Path(glob).is_absolute():
            glob = str(Path(glob).resolve())
        if glob in ('.', str(self.output)):
            glob = '**/*'
        else:
            glob = glob.removeprefix(f'{self.output}/').removeprefix('./')
        try:
            regex = re.compile(pattern)
        except re.error:  # e.g. an unbalanced `api\\(`; search the text literally instead
            regex = re.compile(re.escape(pattern))
        globs, matches = _braces(glob), []
        if glob == SPILL_DIR:
            return self._search_spills(regex, [SPILL_DIR + '/*.txt'])
        if glob.startswith(SPILL_DIR + '/'):
            return self._search_spills(regex, globs)
        for relative, path in self._app_files():
            if not relative.startswith(glob + '/') and not any(fnmatch.fnmatch(relative, g) for g in globs):
                continue
            content = _text(path.read_bytes())
            if content is None:
                continue
            for i, line in enumerate(content.splitlines()):
                if regex.search(line):
                    matches.append(f'{relative}:{i+1}: {line}')
        return '\n'.join(matches)

    def _normalise(self, path, content):
        """The same normalisation module generation applies: lib import depth and missing lib imports, noValidate forms."""
        return forms.add_no_validate(path, imports.add_missing_lib_imports(path,
            imports.fix_lib_imports(path, content, self.output), self.output), self.output)

    def write_file(self, path, content):
        return self._write_file(path, content)

    def _write_file(self, path, content, rejected=None):
        target = self.path(path, write=True)
        self._rejected_write = None
        original = content
        content = self._normalise(path, content)
        problems = lint.interop_problems(content, path, self.output)
        if rejected is not None:
            # Normalization and checks may run subprocesses; confirm the base again
            # immediately before either retaining a revised draft or publishing it.
            self._check_draft_base(path, target, rejected)
        if problems:
            self._rejected_write = RejectedWrite.capture(str(target.relative_to(self.output)), target, original)
            note = self._rejected_write.note() if self._rejected_write else ''
            raise ValueError('\n'.join(problems) + note)
        target.parent.mkdir(parents=True, exist_ok=True)
        changed = not target.is_file() or target.read_bytes() != content.encode('utf-8')
        if changed:
            self.starters.invalidate(str(target.relative_to(self.output)))
            target.write_text(content)
            self.dirty = True
            self.revision += 1
        broken = checks.syntax(self.output, str(target.relative_to(self.output)))
        if broken:  # a full run would only report the build failure, a minute later
            return f'{path}: written, but it does not parse; fix this before run_tests:\n{broken}'
        result = f'{path}: {len(content.splitlines())} lines written' if changed else f'{path}: unchanged'
        if self.starters.written(str(target.relative_to(self.output)), content.encode('utf-8')):
            result += '\nRecorded explicit empty seed decision; source-required records remain independently checked.'
        if changed and path.endswith('.tsx'):
            roles = self._picker_note(path, content) + lint.button_link_problems(content, path)
            if roles:
                result += '\n' + '\n'.join(roles[:3])
        if changed and (note := checks.runtime_names(self.output, [str(target.relative_to(self.output))])):
            result += '\n' + note
        if changed and web_profile.feedback(self.spec) and (note := checks.list_order(self.output, path, content)):
            result += '\n' + note
        if changed and (note := self._listener_note(path, content)):
            result += '\n' + note
        return result + self._compile_note()

    def _listener_note(self, path, content):
        if not web_profile.feedback(self.spec) or len(self._listener_reviews) >= 3:
            return ''
        return self._listener_findings(checks.listener_review(self.output, path, content))

    def inherited_listener_note(self):
        if not self.free or not web_profile.feedback(self.spec) or len(self._listener_reviews) >= 3:
            return ''
        paths = sorted(path for path, data in self.best_source.files().items()
            if path.startswith('frontend/src/') and path.endswith(('.ts', '.tsx'))
            and b'addEventListener' in data and b'useEffect' in data)
        return self._listener_findings(checks.listener_reviews(self.output, paths[:24]))

    def _listener_findings(self, findings):
        notes = []
        for finding in findings:
            identity = (finding['path'], finding['key'])
            if identity in self._listener_reviews:
                continue
            self._listener_reviews.add(identity)
            notes.append(f"{finding['path']}:{finding['line']} {finding['message']}")
            if len(self._listener_reviews) >= 3:
                break
        return '\n'.join(notes)

    def _picker_note(self, path, content):
        note = lint.picker_link_note(content, path)
        if not note:
            self._picker_failures.discard(path)
            return []
        if path not in self._picker_failures:
            self._picker_failures.add(path)
            return [note]
        return []

    def _compile_note(self):
        """While the last run could not build, each write reports tsc, so the loop knows when tests can run."""
        if not self.latest.get('build_error'):
            return ''
        messages = [m for found in checks.typecheck(self.output).values() for m in found]
        if not messages:
            return '\nTypecheck is clean now: run_tests without grep to get test results.'
        return f'\nTypecheck still reports {len(messages)} errors:\n' + '\n'.join(messages[:5])

    def _check_draft_base(self, path, target, rejected):
        try:
            unchanged = self.path(path, write=True) == target and fingerprint(target) == rejected.base
        except (OSError, ValueError):
            self._rejected_write = None
            raise
        if not unchanged:
            self._rejected_write = None
            raise ValueError('Published file changed since the rejected write; its draft is no longer available.')

    def edit_file(self, path, old, new, draft=None):
        try:
            target = self.path(path, write=True)
        except (OSError, ValueError):
            if self._rejected_write and draft == self._rejected_write.token:
                self._rejected_write = None
            raise
        rejected = None
        if draft is not None:
            rejected = self._rejected_write
            if (not isinstance(draft, str) or rejected is None or rejected.token != draft
                    or rejected.path != str(target.relative_to(self.output))):
                raise ValueError('No matching rejected write for this path and draft token; read the live file or write it in full.')
            self._check_draft_base(path, target, rejected)
        content = rejected.content if rejected else target.read_text()
        if not old or content.count(old) != 1:
            raise ValueError(mismatch(content, old))
        updated = content.replace(old, new, 1)
        return self._write_file(path, updated, rejected) if rejected else self.write_file(path, updated)

    @repair_runtime.guarded
    def check(self):
        roles = contract.check(self.output, self.spec, self.tree, review_titles=True, review_current=True)
        current = roles.pop('aria_current', {})
        return {'tsc':checks.typecheck(self.output), 'roles':roles,
            'route_review': checks.route_review(self.output, self.tree) if web_profile.feedback(self.spec) else [],
            'labels':lint.label_problems(self.output), 'interop':lint.interop_files(self.output),
            'aria_current':current,
            'unfinished_files': self.placeholders(),
            **({'seed_records_missing': seeds.missing(self.output, self.tree)[:40],
                'source_text_review': wording.review(self.output, self.tree),
                'source_names_in_capitals': wording.shouted(self.output, self.tree)} if self.free else {})}

    @repair_runtime.guarded
    def browse(self, steps):
        if not self.free:
            raise ValueError('No browser in this mode')
        return browse.run(self.output, self.tree, browse.parse(steps), save_snapshot=self.write_spill)

    @repair_runtime.guarded
    def shell(self, command, timeout=None):
        if not self.free:
            raise ValueError('No shell in this mode')
        self._rejected_write = None
        self._shell_built_revision = None
        # An arbitrary shell command can change generated assets even when the app sources compare equal.
        self.full_revision = None
        self._build_after_shell = True
        before_source = self.source_state()
        before = before_source.files()
        if self.runtime is not None:
            try:
                result = shell.run(self.output, command, timeout)
            finally:
                changed = self.runtime.restore(self.output)
        else:
            result = shell.run(self.output, command, timeout)
            changed = [path for path, text in self.fixed.items()
                if not (self.output / path).is_file() or (self.output / path).read_bytes() != text.encode('utf-8')]
            if changed:
                files.write(self.output, {path: self.fixed[path] for path in changed})
        if changed:
            result += '\nRestored compiler-owned files the command changed: ' + ', '.join(changed)
        after_source = self.source_state()
        after = after_source.files()
        source_stable = after_source == before_source
        notes = self._after_shell(before, after)
        if after != after_source.files():
            after_source = self.source_state()
        if after_source != before_source:
            self.dirty, self.revision = True, self.revision + 1
        elif (source_stable and not changed and result.partition('\n')[0] == 'exit 0'
                and shell.is_root_build(str(command))):
            # The build must attest to these exact source bytes, before post-shell repairs.
            self._shell_built_revision = self.revision
        return result + ''.join('\n' + note for note in notes)

    def _after_shell(self, before, after):
        """App files a command changed get what write_file gives them: normalisation, the interop rule, a parse check."""
        notes, parsed = [], []
        if before.get(starter_state.SEED) != after.get(starter_state.SEED):
            self.starters.invalidate(starter_state.SEED)
        for path, raw in sorted(after.items()):
            if before.get(path) == raw:
                continue
            text = _text(raw)
            if text is None:
                if not path.endswith(('.ts', '.tsx', '.js', '.jsx', '.sql', '.json', '.css', '.html')):
                    continue
                problems = ['expected UTF-8 source text']
            else:
                content = self._normalise(path, text)
                problems = lint.interop_problems(content, path, self.output)
            if problems:
                if path in before:
                    (self.output / path).write_bytes(before[path])
                    after[path] = before[path]
                else:
                    (self.output / path).unlink()
                    del after[path]
                notes.append(f'{path}: change undone: ' + ' '.join(problems))
                continue
            if content != text:
                after[path] = content.encode('utf-8')
                (self.output / path).write_bytes(after[path])
                notes.append(f'{path}: normalised (lib imports, forms) as write_file does')
            broken = checks.syntax(self.output, path)
            if broken:
                notes.append(f'{path}: does not parse:\n{broken}')
            else:
                parsed.append(path)
                if self.starters.written(path, after[path]):
                    notes.append('Recorded explicit empty seed decision; source-required records remain independently checked.')
                if path.endswith('.tsx'):
                    notes.extend(self._picker_note(path, content))
                if web_profile.feedback(self.spec) and (note := checks.list_order(self.output, path, content)):
                    notes.append(note)
                if note := self._listener_note(path, content):
                    notes.append(note)
        if parsed and (note := checks.runtime_names(self.output, parsed)):
            notes.append(note)
        return notes

    @repair_runtime.guarded
    def run_tests(self, grep=None, automatic=False, fresh=False):
        """automatic: a run the auto_test hook started. It can set a new best, but its result says nothing about
        whether the session's own fixes work, so it never counts toward a stall."""
        if type(fresh) is not bool or type(automatic) is not bool or grep is not None and not isinstance(grep, str):
            raise ValueError('Expected boolean test flags and an optional string filter')
        if not grep and not fresh and not self.dirty and not self.partial and self.full_revision == self.revision:
            # A same-byte empty-seed declaration needs no new business test,
            # but its session evidence must travel with the already tested best.
            unfinished = set(self.placeholders())
            if (self.best_revision == self.revision and unfinished < self.best_unfinished
                    and self.best_unfinished - unfinished == {starter_state.SEED}
                    and self.starters.export() is not None and self.source_state() == self.best_source):
                self.starters.checkpoint()
                self.best_unfinished = unfinished
            self.reused_suites += 1
            if not self.full_evidence:
                self.digest(self.latest)
            message = (f"Reused full suite at revision {self.revision}: {self.latest['passed']} of {self.latest['total']} "
                f"passed. Evidence: {self.full_evidence}. Edit the failing flow, or use fresh=true to verify timing.")
            log.info(message)
            return message
        timeout = min(acceptance.SUITE_SECONDS, self.remaining() - 10)
        if timeout < 1:
            self.test_skip_reason = 'deadline'
            return 'Tests not started: no execution time remains after the finalization reserve.'
        self.test_skip_reason = None
        same_full = self.full_revision == self.revision and not self.dirty and not self._build_after_shell
        self.full_revision = None  # Subsets, infrastructure failures and reverts require a real full run next.
        self.serial += 1
        started = time.monotonic()
        try:
            result = acceptance.run(self.output, self.tree, self.serial, grep, self.dirty or self._build_after_shell,
                timeout)
            if self.runtime is not None:
                self.runtime.verify(self.output)
        finally:
            self.test_seconds['selected' if grep else 'full'] += time.monotonic() - started
        self._build_after_shell = False
        self.dirty = bool(result.get('build_error'))
        self.partial = bool(grep)
        if not grep:  # only full-suite runs that fail to improve the best count as a stall
            measured = self._test_measurement(result, self.revision)
            if measured:
                self.last_complete = measured
            # Build/server/runner failures do not establish business-flow progress or lack of it.
            # Retrying infrastructure is still bounded by the loop's step, cost and time limits.
            if not automatic and measured:
                self.stalled += 1
            self.latest = result
            if measured:
                before = self._verified(self.best_result)
                now = self._verified(result)
                lost = before - now
                score = result.get('passed', 0)
                entry_gain = 0
                if 'entry_problems' in self.best_result and 'entry_problems' in result:
                    entry_gain = len(self.best_result['entry_problems']) - len(result['entry_problems'])
                elif self.best_result.get('entry_unavailable') and result.get('entry_problems') == []:
                    entry_gain = 1
                improved = score > self.best_score
                unfinished = set(self.placeholders())
                if score == self.best_score:
                    if entry_gain < 0:
                        return self._revert(result, entry_regressed=True)
                    improved = entry_gain > 0 or (now > before and not self.unverified_tie(result))
                    # Preserve a verified delivery fix even when business-test coverage
                    # does not measure that file. Never trade missing files or weaken
                    # the existing entry/source evidence to win this final tie-break.
                    improved = improved or (self._delivery_tie(result) and unfinished < self.best_unfinished)
                if not improved and lost:
                    return self._revert(result, lost)
                if improved or not self.best_result:
                    if lost:
                        result['unobserved_source'] = len(lost)
                    self.best_source = self.source_state()
                    self.best_score, self.best, self.best_result = score, self.best_source.files(), result
                    # A net gain can hide a lost flow. Keep only positive evidence
                    # from retained checkpoints, without changing selection or score.
                    outcomes = _full_outcomes(result)
                    if not self._checkpoint_passes:
                        self._checkpoint_passes = outcomes
                    elif outcomes.keys() == self._checkpoint_passes.keys():
                        self._checkpoint_passes.update((k, True) for k, ok in outcomes.items() if ok)
                    self.best_evidence = None  # Never retain the old report if the new spill write fails.
                    self.restore_error = None
                    self.starters.checkpoint()
                    self.best_revision = self.revision
                    self.best_unfinished = unfinished
                    self.stalled = 0
            if self._regressed(result):
                return self._revert(result)
            if acceptance.completed_report(result):
                self.full_revision = self.revision
        self.history.append({'passed':result.get('passed', 0), 'total':result.get('total', 0), 'grep':grep})
        evidence = self.digest(result)
        if grep and same_full and acceptance.completed_report(result) and result['total'] == result['passed'] == 1:
            title = next(iter(result['tests']))
            if self.latest.get('tests', {}).get(title, {}).get('passed') is False:
                sid = title.split(' ', 1)[0]
                return (evidence + f'\n{sid} passed alone on the revision where it failed in the full suite. '
                    f'Use replay_tests with a scenario sharing its setup first and {sid} second to test for order dependence.')
        return evidence

    @staticmethod
    def _verified(result):
        # A fully specified named container on the same route can be verified by any scenario.
        return {('page' if check.startswith('source scope ') else title, check)
            for title, t in result.get('tests', {}).items()
            for check in t.get('verified_source', ())}

    @repair_runtime.guarded
    def replay_tests(self, first, second, continue_after_failure=False):
        if type(continue_after_failure) is not bool:
            raise ValueError('continue_after_failure must be a boolean')
        order = []
        known = {**self.initial.get('tests', {}), **self.latest.get('tests', {})}
        for sid in (first, second):
            matches = [(title, test['location']) for title, test in known.items()
                if (title == sid or title.split(' ', 1)[0] == sid) and test.get('location')]
            if len(matches) != 1:
                raise ValueError(f'Expected one listed test for scenario ID or title {sid!r}, found {len(matches)}')
            order.append(matches[0])
        timeout = min(acceptance.SUITE_SECONDS, self.remaining() - 10)
        if timeout < 1:
            return 'Replay not started: no execution time remains after the finalization reserve.'
        self.serial += 1
        self.partial, self.full_revision = True, None
        started = time.monotonic()
        try:
            outcome = acceptance.replay(self.output, self.tree, self.serial, order,
                self.dirty or self._build_after_shell, timeout,
                continue_after_failure=continue_after_failure)
        finally:
            self.test_seconds['selected'] += time.monotonic() - started
        steps = outcome.get('runs', [])
        lines = ['Shared database replay (diagnostic).']
        if continue_after_failure:
            lines.append('Continuation enabled: the first test may leave partial changes after failing. '
                         'The second result does not prove its Given setup was satisfied.')
        for index, result in enumerate(steps):
            lines.append(f'Position {index + 1}, {order[index][0]}: ' + str(self.digest(result)))
        if note := _replay_contract_note(self.tree, order, steps):
            lines.append(note)
        for key in ('build_error', 'server_error', 'runner_error'):
            if key in outcome:
                lines.append(f'{key}: {outcome[key]}')
        if len(steps) < len(order):
            lines.append('Did not run: ' + ', '.join(title for title, _ in order[len(steps):]))
        return '\n'.join(lines)

    def unverified_tie(self, result):
        return (result.get('passed') == self.best_score and self.best_result.get('entry_problems') == []
            and bool(result.get('entry_unavailable')))

    def _delivery_tie(self, result):
        """Compare delivery only when complete business, entry and source evidence ties."""
        best = self.best_result
        passing = lambda report: {name for name, test in report.get('tests', {}).items() if test.get('passed')}
        return (acceptance.completed_report(result) and acceptance.completed_report(best)
            and result['passed'] == best['passed'] and result['tests'].keys() == best['tests'].keys()
            and passing(result) == passing(best) and self._verified(result) == self._verified(best)
            and all(result.get(key) == best.get(key) for key in ('entry_problems', 'entry_unavailable')))

    def delivery_regressed(self, result):
        # Do not interrupt intermediate refactors. At exit, retain the more
        # complete verified delivery; incomparable missing-file sets do not rank.
        return self._delivery_tie(result) and self.best_unfinished < set(self.placeholders())

    def _regressed(self, result):
        """A completed full suite clearly below the best tested version (not an infrastructure failure)."""
        return (self.best_revision is not None and acceptance.completed_report(result)
            and result.get('passed', 0) < self.best_score - REVERT_MARGIN)

    def _revert(self, result, lost=(), entry_regressed=False):
        """Restore the best version at once, so later edits do not build on breakage, and say what changed."""
        if self.checkpoint_unchanged():
            self.latest = result
            self.restore_error = None
            if acceptance.completed_report(result):
                self.full_revision = self.revision
            self.history.append({'passed':result.get('passed', 0), 'total':result.get('total', 0), 'grep':None,
                'reverted':False, 'checkpoint_unchanged':True})
            return ('The current source and seed decision already match the best checkpoint; no files were restored. '
                'The historical result was not reproduced. Keep the current measurement and investigate the '
                'differing runtime observations before changing source. Current-run evidence:\n' + str(self.digest(result)))
        before = self.best_result.get('tests', {})
        broke = sorted(n for n, t in result['tests'].items() if not t.get('passed') and before.get(n, {}).get('passed'))
        gained = sorted(n for n, t in result['tests'].items() if t.get('passed') and not before.get(n, {}).get('passed'))
        if not self.restore():
            self.latest = result
            if (self.restore_error or {}).get('current_preserved') and acceptance.completed_report(result):
                self.full_revision = self.revision
            self.history.append({'passed':result.get('passed', 0), 'total':result.get('total', 0), 'grep':None,
                'reverted':False, 'restore_error':self.restore_error})
            return ('Checkpoint restoration failed: ' + (self.restore_error or {}).get('message', 'no checkpoint')
                + '. No best-version score was substituted. Current-run evidence:\n' + str(self.digest(result)))
        self.latest, self.reverts = self.best_result, self.reverts + 1
        self.full_evidence = self.best_evidence
        # The restored report is historical until the restored files are rechecked.
        # Keep its evidence with the checkpoint, not a later discarded full run.
        if self.best_evidence is None:
            self.best_evidence = self.write_spill(evidence_view.dumps(self.best_result))
        self.full_evidence = self.best_evidence
        self.history.append({'passed':result.get('passed', 0), 'total':result.get('total', 0), 'grep':None,
            'reverted':True, **({'lost_source': sorted(lost)} if lost else {})})
        reason = (f"Lost {len(lost)} previously verified source checks: "
            + "; ".join(f"{title}: {check}" for title, check in sorted(lost)[:8])
            if lost else f"This full run passed {result.get('passed', 0)}, below the best {self.best_score}")
        if entry_regressed:
            reason = 'The pass count tied but previously working home-page entry checks regressed'
        prefix = (reason + ". Your edits since "
            f"that version broke {len(broke)} tests that passed there: {', '.join(broke[:20])}. Every source file "
            "was restored to the best version, which also undid these gains: "
            f"{', '.join(gained[:20]) or 'none'}. Redo only what fixed those, with narrow edits, and do not touch "
            "code the broken tests depend on. Evidence of the reverted run:\n")
        if len(prefix) > DIGEST_CHARS - 4000:
            prefix = self.spill(prefix) + '\n'
        return prefix + self.digest(result, inline_limit=DIGEST_CHARS - len(prefix))

    def _lost_passes(self):
        if self.needs_full_test() or self.full_revision != self.revision:
            return []
        outcomes = _full_outcomes(self.latest)
        if outcomes.keys() != self._checkpoint_passes.keys():
            return []
        return [k for k, ok in self._checkpoint_passes.items() if ok and not outcomes[k]]

    def digest(self, result, *, inline_limit=DIGEST_CHARS):
        """Distinct errors and each failing test's step first; the full evidence (steps, aria snapshots,
        console/API errors, about 5K characters per test) goes to a spill file the loop can page through."""
        if result is self.latest:
            self.full_evidence = None  # A failed write must not label an older report as this result.
        self.latest_evidence = self.write_spill(evidence_view.dumps(result))
        if result is self.latest:
            self.full_evidence = self.latest_evidence
        if result is self.best_result:
            self.best_evidence = self.latest_evidence
        if not result.get('tests'):
            return {**result, 'evidence': self.latest_evidence}
        lines = [f"passed {result.get('passed', 0)} of {result.get('total', 0)}. {EVIDENCE_LABEL}: {self.latest_evidence}"]
        lost = set(self._lost_passes()) if result is self.latest else set()
        if lost:
            sample = ', '.join(log.one_line(name, 78) for name in sorted(lost)[:3])
            lines.append(f'{len(lost)} now failing after passing at an earlier checkpoint, including {sample}. '
                         'Check setup and shared edits. Preserve the working behavior while fixing the new case.')
        if result.get('page_module_notice') and (result.get('passed') != result.get('total')
                or result.get('scenario_coverage') or result.get('entry_problems')):
            lines.append(result['page_module_notice'])
        if coverage := result.get('scenario_coverage'):
            lines.append(f"Executable tests cover {coverage['listed']} of {coverage['required']} source scenarios. "
                + 'Review these untested flows against their requirements: ' + ', '.join(coverage['unlisted'][:12]))
        if result.get('entry_problems'):
            lines.append('Shared home-page entry failed in a fresh browser. Fix this before dependent flows:\n'
                + '\n'.join(result['entry_problems'][:6]))
        if result.get('entry_unavailable'):
            lines.append('Shared home-page entry unverified: ' + result['entry_unavailable'])
        paths = {}
        for title, row in result['tests'].items():
            for note in row.get('path_notes', []):
                paths.setdefault(note, []).append(title.split()[0])
        for note, ids in list(paths.items())[:4]:
            lines.append(', '.join(ids[:6]) + ': ' + note)
        if result.get('unobserved_source'):
            lines.append(f"Kept the improved checkpoint. {result['unobserved_source']} earlier source observations "
                "did not recur. Review regressed flows in the failure evidence.")
        if result.get('runner_error'):
            lines.append(f"Runner error (incomplete results): {str(result['runner_error'])[:1000]}")
        if result.get('server_log'):
            lines.append('Server log tail:\n' + result['server_log'][-800:])
        failing = [(name, test) for name, test in result['tests'].items() if not test.get('passed')]
        changed_disputes = [name for name, _ in failing if name in self.disputed and not self.is_disputed(name, result)]
        if changed_disputes:
            lines.append('Earlier disputes do not cover the current failure evidence: '
                + ', '.join(changed_disputes) + '. Inspect and repair these failures; '
                'dispute again only if the new failure contradicts the source.')
        lines.extend(_native_option_clicks(failing, result.get('errors', {})))
        lines.extend(_failing_prerequisites(self.tree, failing))
        crashes = {}
        for name, test in failing:
            route = urlsplit(test.get('url', '')).path
            for error in test.get('pageErrors', []):
                if route and error.get('route') == route and error.get('message'):
                    crashes.setdefault(error['message'], {})[name] = route
        for message, cases in sorted(crashes.items(), key=lambda item: -len(item[1]))[:3]:
            routes = list(dict.fromkeys(cases.values()))
            where = routes[0] if len(routes) == 1 else f'{len(routes)} paths (e.g. {", ".join(routes[:3])})'
            lines.append(f'Uncaught page error on {where} in {len(cases)} failing test(s): '
                + ANSI.sub('', ' '.join(message.split()))[:360] + '. Reproduce before editing downstream controls. '
                + 'Examples: ' + ', '.join(sorted(cases)[:3]))
        lines.extend(_visible_rejections(failing))
        groups = {}
        for name, test in failing:
            groups.setdefault(test.get('error'), []).append((name, test))
        if lost:
            for members in groups.values():
                members.sort(key=lambda item: item[0] not in lost)
        snapshots, shown_notes = {}, set()
        if groups:
            lines.append('Failures grouped by error, largest first. Use read_file with scenario ID for one case:')
        overview = '\n'.join(lines)
        ranked = sorted(groups.items(), key=lambda item: -len(item[1]))
        for rank, (key, members) in enumerate(ranked):
            error = ANSI.sub('', result.get('errors', {}).get(key, ''))
            # The fixture names the colliding controls. Keep its full message and page in the per-case view.
            collision = error.startswith('Error: Strict-mode hazard. Names: ')
            preview = error.split('\n', 1)[0] if collision else error
            lines.append(f"\n[{key}] {len(members)} test(s): " + _error_preview(preview))
            if note := _status_format_conflict(self.tree, error):
                lines.append(note)
            locations = {}
            for name, test in members:
                step = next((s.get('title', '') for s in test.get('steps', []) if s.get('error')), '')
                action = test.get('failed_operation', {})
                group = action.get('group') or step
                point = acceptance.operation(test)
                where = ' '.join(filter(None, (group[:160], point)))
                locations.setdefault((where, test.get('url', '')), []).append(name)
            for (where, url), titles in locations.items():
                lines.append(f"- {', '.join(titles)} at: {where} (url {url})")
            prior = members[0][1].get('previous_actions', [])
            if prior:
                lines.append('Last completed actions in the first example: ' + ' -> '.join(
                    ' '.join(filter(None, (p['operation'], p.get('target', '')[:100]))) for p in prior))
            if rank < SNAPSHOT_GROUPS and (writes := _recent_writes(members[0][1])):
                lines.append('Recent write requests in the first example (HTTP status does not prove persisted state): '
                    + '; '.join(writes))
            conflicts = {f"{error.get('method', 'Request')} {urlsplit(error['url']).path}"
                for _, test in members for error in test.get('apiErrors', [])
                if error.get('status') == 409 and error.get('url')}
            if conflicts:
                lines.append('HTTP 409 during this group: ' + ', '.join(sorted(conflicts)[:5])
                    + '. If this blocked a shared prerequisite, replay it and compare owner and record identity with the source.')
            if not collision and rank < SNAPSHOT_GROUPS and members[0][1].get('aria'):
                sample = members[0][1]
                snapshot = sample['aria']
                note = _named_controls(snapshot, (sample.get('failed_operation') or {}).get('target') or '', SNAPSHOT_CHARS)
                if snapshot in snapshots:
                    lines.append(f"Page at failure: same as group [{snapshots[snapshot]}]."
                                 + (note if (snapshot, note) not in shown_notes else ''))
                else:
                    snapshots[snapshot] = key
                    lines.append('Page at failure:\n' + snapshot[:SNAPSHOT_CHARS - len(note)] + note)
                shown_notes.add((snapshot, note))
        digest = '\n'.join(lines)
        if len(digest) > inline_limit and ranked:
            return _failure_index(overview, ranked, result, self.write_spill(digest))
        return digest

    @staticmethod
    def _dispute_signature(report, name):
        row = report.get('tests', {}).get(name, {})
        point = row.get('failed_operation') or {}
        # Group IDs and stack locations are run-local, not the failed assertion.
        # Keep its full normalized error (including expected/received values),
        # source step and operation. Do not bind unrelated page snapshots/timing.
        error = acceptance.assertion_key(report, row.get('error'))
        if not error and not (point.get('operation') and point.get('target')):
            return None  # Missing observations cannot establish that a dispute still applies.
        return json.dumps({'operation': {key: point.get(key) for key in ('group', 'operation', 'target')},
            'steps': [step.get('title') for step in row.get('steps', []) if step.get('error')],
            'error': error}, sort_keys=True)

    def is_disputed(self, name, report=None):
        if report is None and (self.needs_full_test() or self.full_revision != self.revision
                or not acceptance.completed_report(self.latest)):
            return False
        report = self.latest if report is None else report
        row = report.get('tests', {}).get(name)
        return (name in self.disputed and row is not None and not row.get('passed')
            and self.dispute_signatures.get(name) is not None
            and self.dispute_signatures.get(name) == self._dispute_signature(report, name))

    def dispute_test(self, name, reason):
        """Record a model claim, without validating its source contradiction or changing scores."""
        row = self.latest.get('tests', {}).get(name)
        if (not row or row.get('passed')
                or not acceptance.completed_report(self.latest) or self.needs_full_test()
                or self.full_revision != self.revision or self.is_disputed(name)):
            raise ValueError('Use an undisputed current failure from a completed full run of these files')
        if (name not in self.disputed and len(self.disputed) >= len(self.latest['tests']) // 10
                or len(reason.strip()) < 40):
            raise ValueError('Dispute cap reached or reason shorter than 40 characters')
        signature = self._dispute_signature(self.latest, name)
        if signature is None:
            raise ValueError('Failure evidence lacks an error or identifiable operation; cannot bind this dispute')
        self.disputed[name] = reason
        self.dispute_signatures[name] = signature
        log.record('test_dispute', name=name, reason=reason, failure=self.dispute_signatures[name])
        return {'disputed':self.disputed}

    def needs_full_test(self):
        return self.dirty or self.partial or self._build_after_shell

    @staticmethod
    def _test_measurement(result, revision):
        if acceptance.completed_report(result):
            return {'passed': result['passed'], 'total': result['total'], 'revision': revision}
        return None

    def test_evidence(self):
        measured = self._test_measurement(self.latest, self.revision)
        if measured and self.full_revision == self.revision and not self.needs_full_test():
            final = {'status': 'verified', **measured}
        else:
            reason = self.test_skip_reason or next((key for key in
                ('build_error', 'server_error', 'runner_error') if self.latest.get(key)), None)
            final = {'status': 'unverified', 'passed': None, 'total': None, 'revision': self.revision,
                     'reason': reason or ('pending_changes' if self.dirty or self._build_after_shell
                                         else 'no_completed_full_run')}
        evidence = {'final': final, 'last_complete': self.last_complete,
                    'best_checkpoint': self._test_measurement(self.best_result, self.best_revision)}
        if lost := self._lost_passes():
            evidence['previously_passing_failures'] = lost
        return evidence

    def completion_reason(self):
        tests = self.latest.get('tests', {})
        if (self.needs_full_test() or self.full_revision != self.revision
                or not acceptance.completed_report(self.latest) or self.latest.get('entry_problems')
                or not tests or not all(t['passed'] or self.is_disputed(name) for name, t in tests.items())
                or self.placeholders()):
            return ''
        if self.latest.get('scenario_coverage'):
            return 'coverage_incomplete'
        if any(not test['passed'] for test in tests.values()):
            return 'disputes_remaining'
        return 'entry_unverified' if self.latest.get('entry_unavailable') else 'passed'

    def passed(self):
        return self.completion_reason() == 'passed'

    def finish(self, summary):
        self._rejected_write = None
        self.finished = True
        return summary

    def remember(self, notes):
        if not isinstance(notes, str) or len(notes) > 8000:
            raise ValueError('Working notes must be a string of at most 8000 characters')
        path = self.output / '.arcgen/agent/notes.txt'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(notes, encoding='utf-8')
        self.notes = notes
        return 'Working notes saved; they will be included after context compaction.'

    def context_snapshot(self):
        """Facts come from tools; notes are the model's working hypotheses, never new source requirements."""
        groups = {}
        for name, test in self.latest.get('tests', {}).items():
            if not test.get('passed'):
                groups.setdefault(test.get('error'), []).append(name)
        failures = [{'error': self.latest.get('errors', {}).get(key, '')[:600],
            'count': len(names), 'examples': names[:3]}
            for key, names in sorted(groups.items(), key=lambda item: -len(item[1]))[:6]]
        evidence = self.test_evidence()
        lost = evidence.get('previously_passing_failures')
        return json.dumps({'working_notes': self.notes, 'files': sorted(self.snapshot()),
            **({'previously_passing_failures': [log.one_line(name, 78) for name in lost[:3]]} if lost else {}),
            **({'rejected_write': self._rejected_write.summary()} if self._rejected_write else {}),
            'placeholders': self.placeholders(), 'untested_changes': self.dirty or self._build_after_shell,
            'diagnostic_subset_since_full_suite': self.partial,
            'best_full_suite': {'passed': self.best_score, 'total': self.best_result['total']}
                if self.best_revision is not None else None,
            'latest_full_suite': {k: self.latest[k] for k in ('passed', 'total')}
                if acceptance.completed_report(self.latest) else None,
            'execution_errors': {k: str(self.latest[k])[:1000] for k in
                ('build_error', 'server_error', 'runner_error') if self.latest.get(k)},
            'largest_failure_groups': failures,
            'full_suite_evidence': self.full_evidence, 'latest_diagnostic_evidence': self.latest_evidence,
            'current_files_test_status': evidence['final']['status'],
            'disputes': self.disputed,
            'active_disputes': [name for name in self.disputed if self.is_disputed(name)]}, ensure_ascii=False, indent=2)

    def placeholders(self):
        """Unwritten or missing required files, with source-bound empty-seed evidence."""
        stubs = self.runtime.starters if self.runtime is not None else scaffold.stubs(self.spec)
        # Free sessions use starter inventory and can have no module plan at all.
        work = [] if self.free else specs.work_files(self.spec)
        required = (self.runtime.required if self.runtime is not None else
                    free_scaffold.REQUIRED_STARTERS if self.free else set(work))
        order = {path: i for i, path in enumerate(work or stubs)}
        left = []
        for path, stub in stubs.items():
            if path in self.compiler or not self._owned(path):
                continue
            target, raw = self.output / path, stub.encode('utf-8')
            # File tools and snapshots use this exact path identity, not a symlink target.
            try:
                if not target.is_file() or target.resolve() != target:
                    if path in required:
                        left.append(path)
                elif target.read_bytes() == raw and not self.starters.complete(path, raw):
                    left.append(path)
            except OSError:
                # A file we cannot inspect is not evidence of implementation.
                # Keep final reporting available even when permissions changed.
                left.append(path)
        return sorted(left, key=lambda path: (order.get(path, len(order)), path))

    def spill(self, value):
        text = value if isinstance(value,str) else json.dumps(value, ensure_ascii=False, indent=2)
        if len(text) <= 4000:
            return text
        relative = self.write_spill(text)
        return f'Full result: {relative} ({len(text)} characters; read_file for ranges)\n{text[:1800]}\n...\n{text[-1800:]}'

    def write_spill(self, text, *, accept=None):
        # Build, initial checks and repair use different Tools instances, but their evidence links live
        # in one continued conversation. Exclusive creation also handles overlapping instances safely.
        candidate = self.spills
        while True:
            candidate += 1
            relative = f'.arcgen/agent/spill/{candidate:03}.txt'
            if accept is not None and not accept(relative):
                return None
            path = self.output / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with path.open('x', encoding='utf-8') as target:
                    target.write(text)
                self.spills = candidate
                return relative
            except FileExistsError:
                continue

    @repair_runtime.guarded
    def dispatch(self, name, args):
        self.calls[name] = self.calls.get(name, 0) + 1
        started = time.monotonic()
        try:
            if name not in PARAMS:
                raise ValueError('Unknown tool')
            signature = inspect.signature(getattr(type(self), name))
            try:
                # Bind before invoking, so a TypeError inside the tool remains an execution failure.
                # The actual signature also retains private hook arguments, e.g. automatic test runs.
                signature.bind(self, **args)
            except TypeError:
                value = {'error': _binding_error(name, args, set(signature.parameters) - {'self'})}
            else:
                value = getattr(self, name)(**args)
        except repair_runtime.IntegrityError:
            raise
        except Exception as error:
            value = {'error':f'{type(error).__name__}: {error}'}
        finally:
            if name not in ('run_tests', 'replay_tests') and name in PARAMS:
                self.tool_seconds[name] = self.tool_seconds.get(name, 0) + time.monotonic() - started
        # A test digest or a file read stays inline up to DIGEST_CHARS; anything else long goes to a spill file
        # (spilling a 400-line read made full prestashop c2dbad5266ca page spill files in 127 reads).
        inline = name in ('run_tests', 'replay_tests', 'read_file', 'shell', 'browse') and isinstance(value, str) and len(value) <= DIGEST_CHARS
        result = value if inline else self.spill(value)
        log.record('agent_tool', name=name, arguments=args, result=result)
        return result
