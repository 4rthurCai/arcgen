"""Requirement-only UI scenarios, immutable to the repair agent, with failure evidence."""

import base64
import json
import re
import shutil
import time
import traceback
from collections import Counter
from contextlib import contextmanager
from functools import lru_cache
from itertools import groupby
from pathlib import Path

from arcgen import acceptance_diagnostics, acceptance_drafts, acceptance_policy, acceptance_units, build_context, checks, clock, config, contract, entry, llm, locators, log, request_window, requirements, scenario_checks, shell, shortcuts, source_copy, source_locators, vision
from arcgen.acceptance_prefix import completed_prefix
from arcgen.entry_paths import arrival_note, arrival_titles, named_entries, record_entries
from arcgen.parallel import parallel_map

PROMPT = '''Write executable Playwright acceptance tests from the source scenarios, not app implementation.
Return only TypeScript. Import test, expect and any fixture helpers as named exports from '../harness/acceptance_fixture.cjs'.
Use this module for all imports.
Put imports, shared helpers and hooks before the tests. After each complete top-level test, write
// end-test <its scenario ID> on a separate line. Each marked prefix must run on its own.
One test per assigned scenario, title starting with its ID and a space. Execute every Given/When/Then via
test.step with its source step ID and text. Use goto for initial '/' or a source-specified direct URL.
Follow the specified Given paths and return links. Await required clicks directly, including results that
load asynchronously. For optional steps or alternate paths, check the stated ready state before branching.
Verify arrival with visible source evidence. If titles repeat across collections or owners, check any
distinguishing context or field promised visible there. A matching heading can be ambiguous.
Shared helpers may wait only for controls or records available to every caller. When opening a record
in shared setup, assert a mutable setting's initial value only if that caller's Given requires it.
If setup guarantees records the destination must display, check a visible record or its required summary
there. Follow the documented discovery path. Require setup links, including direct home-page links,
only where specified.
Use the gesture specified by the scenario or its prerequisite, including hover and pointer drag (start.dragTo(end)).
Use any allowed gesture for unspecified setup. Exercise each method the assigned scenario explicitly checks.
After setup submissions, proceed directly unless this scenario requires intermediate feedback.
Let the next required action wait for its own locator. A shared helper starts with the caller's current
session and draft. Only sign out, switch accounts or reset state when the scenario calls for that transition.
Use literal source values. Fill the whole textbox value with its separators. Press Enter between values
only for specified keyboard confirmation.
Assert the observable stated at that step. A stored value can persist while a derived display changes.
Check relative order among the visible records when order is specified.
For asynchronous outcomes, use retrying locator assertions. For a geometry comparison, freshly read
both elements inside expect.poll; polling captured coordinates cannot observe an update. Preserve any
source-defined immediate observation instead of waiting for a later state. Keep actions outside the retry.
When two views must show the same value, require that value in the specified source record before
leaving, capture it there, then require it in the destination. Both checks must run when the value is required.
If an operation changes several objects, verify each specified effect in that object's public view.
A success status alone does not verify the destination's data; compare the same result identifier across
required reloads or views only where the source says it is visible.
Do not carry a Given assertion past a change to its inputs. Derive feedback from the current values. Use a quoted example
only under its stated conditions. When only rejection and persistence are specified, assert those outcomes.
Existing Given data is seeded. Open an existing workflow entry with its stated inputs and let the app compute derived results.
Create new prerequisites through the UI when the scenario calls for them. The database is shared across tests.
When a Given describes data already in an uploaded file, include it in the file before upload.
When available, use page.bySource("ID"), or locator.bySource("ID") on a locator you hold, for a declared
role and name (there is no container fixture or import). The compiler needs a quoted literal at each
bySource or sourceText call. Pass the resolved locator to a shared helper. When one role has two spellings
that differ only by case, bind the ID at the call site where its menu or region is known.
A scoped ID (with @) starts at page and includes its named parent. For visible punctuation-sensitive text,
import expectExactText from the same fixture and use await expectExactText(theVisibleValueElement, sourceText("ID")).
When the source requires an identifier independently readable in a table cell or record, import expectTextToken
and use await expectTextToken(theContainingCellOrRecord, expectedIdentifier) with the scenario data. Check the
containing cell, even when a nested span holds the identifier.
For each named record required once, await expect(collection.getByRole(role,{name,exact:true})).toHaveCount(1).
Check content inside the record. A label specified only as visible here uses getByText, even if clickable elsewhere.
For complete membership only, import expectNamedRecordSet(collection,
recordRole, expectedNames) for accessible names, or expectRecordSet(collection, scope => <records in scope>,
record => <visible identity field>, expectedValues) for field text. Both check multiplicity. Pass {ordered:true}
for a specified sequence. Wait for the stated ready or empty state when results load asynchronously.
When an operation must leave an item or field unchanged, assert its original value in the stated scope
alongside the changed result. When editing an existing setting, change only the fields the scenario changes.
If it requires other settings to persist, check their effect without re-entering them.
After deletion, verify a surviving record by exact text inside its collection.
For required copies, derive destination checks from the observed source contents and any specified transformations.
If independence is required, make the specified edit and check the unaffected object through its own view.
For creation from a selected revision, observe a distinguishing value there and verify it in the destination.
Use another specified view or reload to check the same starting state when available.
For scoped results, use existing data or permitted setup to distinguish an included record from an otherwise
eligible record outside the scope. Check the preview if specified, then membership or its effect on the total,
including after any required refresh.
For other controls use exact source names as plain strings with {exact:true}, never a regular expression. An element the source writes
as "Name"(role=x) is located with getByRole(x, {name, exact:true}). Preserve an explicit role. For a menu
command with a visible caption and unspecified role, click its exact text in the opened surface.
If only its accessible name is specified, use exact-name menuitem.or(button) within that surface.
Include an exact-name link alternative for a command that navigates. Keep the union strict. A named
navigation destination is a link, an ordinary action is a button, and a field is getByLabel.
For ordinary combobox selection, including Given setup, import chooseOptionByLabel and call
await chooseOptionByLabel(field, displayedLabel) directly on the source-named field. It operates a native
select or the combobox's associated listbox. Assert a displayed selection with expectSelectedLabel(field, label).
Do not substitute selectOption({label}) for that ordinary single-choice operation. If the source explicitly
requires native markup, independently assert that this same field matches 'select' (toHaveJSProperty('tagName', 'SELECT'))
or constrain its locator to that tag. Preserve that native requirement when using the label-selection helper.
Use selectOption({value}) for a specified native stored value. Keep separately required opening, option
activation or keyboard gestures. A custom choice of unspecified role that updates a field defaults to a button.
Records the source names by a pattern ("Record
<identity>") are located by that name, never by their text alone. Locate standalone literal messages with
getByText(text, {exact:true}); a required fragment stays a fragment inside its stated scope.
Resolve dynamic names from scenario data and scope
item controls inside the named item. Use the specified landmark or container. A page title or button name alone does not
declare a parent region. With no stated scope, locate the exact control on the page. Use .first(), .last()
or zero-based .nth() only on the record or control whose position the source specifies. When the position
selects a record, locate its child control strictly within that record.
For a Given destination whose control type the prose, menu context and screenshot leave open, click the
scoped exact-name link.or(button). Use .or() for a single action's explicitly interchangeable representations;
duplicate matches must fail. If the source promises distinct visible targets can each perform an action,
when verifying that action exercise each separately from its starting view and check the same scoped result.
Do not add those actions to a scenario that only checks visibility or filtering.
Check the named value in its stated scope. When the source specifies an element's complete displayed
value, use toHaveText with that value in its required format, including for contenteditable text.
Use toContainText for a required fragment of larger content. In a region with several fields, associate
each value with its source-defined field and compare the complete field text or use the source's value
boundaries. Including a label before a numeric substring still permits a wrong longer value. Do not
invent child markup, field order or surrounding text to make a complete-value assertion.
Use toHaveValue (literal or regex) for a native field's current value; its initial DOM text is separate.
Keep its spelling in this view, including case. A named area without a role marker ("Order
list appears") is getByRole('region', {name}) (navigation for navigations). Assert a metric in the source's display format, using the current value. A plain numeric status holds only its number.
Check captions and stated qualifiers in the summary. After each action check its visible confirmation in the named status.
When the source describes a message's meaning without fixing its wording, check that meaning in its stated scope.
Preserve any specified literal words, numbers, punctuation and case.
For a description, check the supplied text or its stated subject and details inside the description itself.
Verify a control's pre-action displayed value when the source requires it, using its text or native field value as appropriate. For a conditional
step on page entry, wait for either allowed action to appear before choosing the branch.
status/alert/region/dialog names require
aria-label; assert the source's literal ARIA states. Do not guess selectors, labels, paths or seed values.
Use reference screenshot facts for control types omitted from prose (radio choices versus selects).
When a flow moves through several views, check the actions specified for this user in their named container
while that view is open. Check collection contents before leaving each view, including after reload.
getByText(value,{exact:true}) normalizes whitespace. For literal line breaks or trimmed names, check
the visible value element with expectExactText(element, expected), or the reopened field with toHaveValue.
Use an actionable locator for a record that the source makes selectable.
To verify saved content, reopen its record through the specified UI if needed. When the source
requires restoring the active record, assert its identity after reload or return, before clicking it.
Explicit requirement role/name markers take priority over screenshot decoration. Locate repeated actions by
their role in the specified view.
Do not copy decorative asterisks/colons into labels or impose a control type unsupported by either source.
Do not invent requirements beyond the source; do not weaken source assertions to accommodate an app.
For a rejected change, check any specified error and each field the source says stays filled or clears before leaving.
Check the original state after any required reload or sign-in. Submit all specified inputs in a duplicate-field
scenario, including simultaneous collisions. For a status change, create the specified record, act on that
record, and check the source's case-sensitive status in the same record after reload. Use the exact scenario date and identity.
When a value or absence must hold both before and after reload, import expectAcrossReload from the fixture.
Call await expectAcrossReload(page, 'source outcome', async () => { ... }) at that step. Put the same scoped
assertions in the callback, waiting for the ready view before checking absence. Perform edits outside it.
If the user completes an operation then reloads, wait for its specified visible effect before reloading.
For an explicitly immediate reload, perform it directly. Assert the required post-reload state. For an account switch,
verify the active identity before checking its records. When a named view displays the user, check the name inside that view.
Assert the stated ownership and visibility of shared and private data.
When deletion changes associated rules, check their specified effect on the surviving records.
When a step names the page or list reached by navigation, verify the destination by a heading with
exactly the name the source gives that page or area (and its landmark when the source names one), preserving
its spelling and case. Check each named form step's heading on entry, after advancing, and when a rejected
submission keeps that step active.
Each test has 10 seconds, one worker, zero retries and a fresh browser context. The database is fresh per
suite. Set up each scenario independently and use default grouping so every scenario runs after a failure.
The fixture installs the source clock. No API requests, fetch, evaluate, app source reads, require,
fixed sleeps, skip/fixme/only/fail, timeout overrides, or swallowed assertion failures.
'''


# Cap for one full-suite run; large tasks need close to 10 min.
SUITE_SECONDS = 900
GROUPS_SHOWN = 12  # failure groups printed per test run


def setup(output):
    harness, e2e = output / '.arcgen/harness', output / '.arcgen/e2e'
    harness.mkdir(parents=True, exist_ok=True)
    e2e.mkdir(parents=True, exist_ok=True)
    for name in ('acceptance_fixture.cjs', 'entry_trace.cjs', 'name_hazards.cjs', 'scenario_fixture.cjs',
                 'failure_reporter.cjs', 'browser_types.d.ts'):
        shutil.copyfile(Path(__file__).with_name(name), harness / name)
    # 3 s action/expect timeouts: a missing element fails fast and names its locator; the local app answers in ms.
    (harness / 'acceptance.config.cjs').write_text("module.exports = {testDir:'../e2e', timeout:10000, "
        "expect:{timeout:3000}, workers:1, retries:0, fullyParallel:false, reporter:[['./failure_reporter.cjs'],['json']], "
        "use:{baseURL:process.env.ARC_TEST_URL, headless:true, actionTimeout:3000}, outputDir:'../test-results'};\n")


def command(output, extra, target, env=None, timeout=600):
    harness = output / '.arcgen/harness'
    target.unlink(missing_ok=True)
    return checks.run(['node', str(harness / 'node_modules/@playwright/test/cli.js'), 'test',
        '--config', str(harness / 'acceptance.config.cjs'), *extra], output, timeout=timeout,
        env={'PLAYWRIGHT_BROWSERS_PATH': str(harness / 'browsers'),
            'PLAYWRIGHT_JSON_OUTPUT_NAME': str(target), **(env or {})})


def specs(report):
    for suite in report.get('suites', []):
        yield from suite.get('specs', [])
        yield from specs(suite)


_STACK_LINE = re.compile(r'[ \t]*at (?:.*\.[cm]?[jt]sx?|(?:.+\()?node:[^():\s]+):(\d+)(?::\d+)?\)?[ \t]*')
_FRAME_LINE = re.compile(r'[ \t]*(?:>[ \t]*)?(?:(\d+)[ \t]*)?\|.*')


def error_key(message):
    """Only discard a trailing source stack and its adjacent, separated code frame."""
    lines = re.sub(r'\x1b\[[0-9;]*m', '', message).rstrip().split('\n')
    end = len(lines)
    positions = set()
    while end and (row := _STACK_LINE.fullmatch(lines[end - 1].rstrip('\r'))):
        positions.add(row[1])
        end -= 1
    if end < len(lines):
        start = end
        while start and not lines[start - 1].strip():
            start -= 1
        frame = start
        matches_location = False
        while frame and (row := _FRAME_LINE.fullmatch(lines[frame - 1])):
            matches_location |= row[1] in positions
            frame -= 1
        if matches_location and frame and not lines[frame - 1].strip():
            end = frame
    return '\n'.join(lines[:end]).strip()


def assertion_key(report, group):
    """Reconstruct each error in the representative message before ignoring its stack."""
    message = report.get('errors', {}).get(group, '')
    lengths = report.get('error_lengths', {}).get(group)
    if not lengths:
        return error_key(message)
    start, parts = 0, []
    for size in lengths:
        parts.append(message[start:start + size])
        start += size + 1
    if '\n'.join(parts) != message:
        return error_key(message)
    keys = [error_key(part) for part in parts]
    return keys if any(keys) else ''


def completed_report(result):
    """A finished Playwright invocation with an outcome for each test it ran."""
    return (result.get('exit') in (0, 1) and bool(result.get('tests'))
            and len(result['tests']) == result.get('total')
            and not any(result.get(k) for k in ('build_error', 'server_error', 'runner_error')))


def operation(test):
    point = test.get('failed_operation', {})
    return ' '.join(value for value in (point.get('operation'), point.get('target')) if value)


def observed_click_role(sources, title, row, message=''):
    """Compare a source-declared click with the failed operation and the observed page."""
    point = row.get('failed_operation') or {}
    op = point.get('operation', '').lower()
    if op not in {'click', 'tobevisible'}:
        return None
    step, _, caption = point.get('group', '').partition(' ')
    call = locators.CALL.fullmatch(point.get('target', ''))
    if not call or not call[3] or not re.search(r',\s*exact\s*:\s*true\s*}', call[0]):
        return None
    role = sources.get(title.partition(' ')[0], {}).get(step, {}).get(call[4])
    if not role or role == call[2]:
        return None
    name = json.dumps(call[4], ensure_ascii=False)
    observed = set(re.findall(r'^ *- ([a-z]+) ' + re.escape(name) + r'(?= |:|$)', row.get('aria', ''), re.M))
    if role not in observed or call[2] in observed:
        return None
    if op == 'click' and (not caption or re.match(r'When\b', caption, re.I)):
        return (f'{step} specifies clicking the {role} {name}. The page shows that role and name. '
                f'The self-test tried {call[2]}. Verify the intended control and its effect before editing it.')
    if op == 'tobevisible' and re.search(r'^Expected: visible\s*$', error_key(message), re.M):
        # A setup helper may check a different view. Require a caption starting with the same named click.
        named_click = (r'^(?:When\b[: ]+)?(?:(?:the )?[\w-]+ )?clicks? (?:the )?(?:exact )?["“`]?'
                       + re.escape(call[4]) + r'["”`]?(?: ' + re.escape(role) + r')?(?=[,.;]|$)')
        if re.match(named_click, caption, re.I) and not re.search(r'\b(?:Given|Then|Setup)\b', caption, re.I):
            return (f'{step} specifies clicking the {role} {name}. The self-test waited for a visible {call[2]} '
                    f'with that name. The snapshot includes the {role}. Check the setup helper and control owner '
                    'before changing the page.')


def setup_link_note(scenario, row):
    """Distinguish a link followed during setup from the source's expected result on the current page."""
    setup = row.get('setup_link_step')
    if not setup or not scenario:
        return None
    point = row['failed_operation']
    call = locators.CALL.fullmatch(point['target'])
    if not call or call[2] != 'link' or not call[3] or not re.search(r',\s*exact\s*:\s*true\s*}', call[0]):
        return None
    steps = {s.get('id'):s for s in scenario.get('steps', [])}
    given = str(requirements.unambiguous_step(steps.get(setup, {})).get('given', ''))
    step_id = point['group'].partition(' ')[0]
    then = str(requirements.unambiguous_step(steps.get(step_id, {})).get('then', '') or '')
    name = call[4]
    if not then or name.casefold() in then.casefold() or not any(
            quote + name + end in given for quote, end in [('"', '"'), ('“', '”'), ('`', '`')]):
        return None
    return (f'The self-test activated link {json.dumps(name, ensure_ascii=False)} during {setup} Given. '
            f'{step_id} Then asks for: {log.one_line(then, 180)} '
            'Check which controls the source places on the current page before changing its navigation.')


def native_selection_note(scenario, row, message):
    """A failed native operation is evidence of markup, not failed option behavior."""
    point = row.get('failed_operation') or {}
    if (not scenario or point.get('operation', '').lower() != 'select'
            or 'not a <select> element' not in message):
        return None
    step_id = point.get('group', '').partition(' ')[0]
    step = next((s for s in scenario.get('steps', []) if s.get('id') == step_id), None)
    if not step:
        return None
    source = str(requirements.unambiguous_step(step).get('when', ''))
    if not source:
        return None
    return (f'{step_id} source When: {log.one_line(source, 280)} '
            'The self-test used a native-only selectOption operation on a non-select element. '
            'This has not tested whether its visible option can be selected or saved. '
            'Check the field and applicable source requirements, including referenced native or keyboard contracts. '
            'If native markup is required, implement it. If only a visible-label choice is required, verify '
            'the existing field through its UI; dispute only if the required selection and save both work. '
            'Do not change the widget '
            'solely to satisfy that operation.')


UNIT_SCENARIOS = 8


def units(tree):
    """Test-writing units of at most about 8 scenarios: a large group splits by child requirement,
    because one call for a 21-scenario group hit the platform proxy's 502 and lost the whole group."""
    def split(rid):
        node = tree.nodes[rid]
        nodes = [n.id for n in tree.nodes.values() if rid in tree.lineage(n.id)]
        if sum(len(tree.nodes[n].scenarios) for n in nodes) <= UNIT_SCENARIOS or not node.children:
            return [(rid, nodes)]
        return ([(rid, [rid])] if node.scenarios else []) + pack([u for child in node.children for u in split(child)])

    def size(unit):
        return sum(len(tree.nodes[rid].scenarios) for rid in unit[1])

    def pack(parts):
        """Merge adjacent small sibling units back up to the limit, so splitting stays proportional."""
        merged = []
        for unit in parts:
            if merged and size(merged[-1]) + size(unit) <= UNIT_SCENARIOS:
                first = merged[-1][0].split('..')[0]
                merged[-1] = (f'{first}..{unit[0]}', merged[-1][1] + unit[1])
            else:
                merged.append(unit)
        return merged
    root = tree.nodes[tree.root]
    if not root.children:
        return [(tree.root, [tree.root])]
    # A root may itself have scenarios; include them without duplicating its descendants.
    return ([(tree.root, [tree.root])] if root.scenarios else []) + [u for c in root.children for u in split(c)]


FORBIDDEN = acceptance_policy.LEGACY_PATTERN
TEST = re.compile(r'''test\s*\(\s*['"`]([^\s'"`]+)''')  # captures the scenario id that starts the title
def without_bypasses(text: str, rejected=None, *, violations=None, on_reject=None) -> tuple[str, list[str]] | None:
    """Drop rejected top-level tests, preserving shared code and at least one runnable test."""
    if rejected is None and violations is None:
        rejected = lambda block: re.search(FORBIDDEN, block)
    lines = text.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.strip() and line[0] not in ' \t})]']
    if not starts:
        return None
    blocks = [''.join(lines[:starts[0]])] + [''.join(lines[a:b]) for a, b in zip(starts, starts[1:] + [len(lines)])]
    kept, removed = [], []
    offset = 0
    for block in blocks:
        test = TEST.match(block)
        hits = [hit for hit in violations or () if offset <= hit['start'] < offset + len(block)]
        invalid = rejected(block) if rejected else bool(hits)
        offset += len(block)
        if not invalid:
            kept.append(block)
        elif test:
            removed.append(test.group(1))
            if on_reject:
                on_reject(test.group(1), hits)
        else:
            return None
    if not removed or not any(TEST.match(block) for block in kept):
        return None
    return ''.join(kept), removed


def _short_draft_steps(scenarios, *, small_task=False):
    """Use a direct first draft for bounded groups with one complete source step per scenario."""
    if not 1 <= len(scenarios) <= (UNIT_SCENARIOS if small_task else 5):
        return {}
    steps = {}
    chars = 0
    for scenario in scenarios:
        source = scenario.get('steps') or []
        if len(source) != 1:
            return {}
        step = requirements.unambiguous_step(source[0])
        if not all(isinstance(step.get(k), str) and step[k].strip() for k in ('id', 'given', 'when', 'then')):
            return {}
        chars += sum(len(step[k]) for k in ('given', 'when', 'then'))
        steps[scenario['id']] = step['id']
    if len(scenarios) > 3 and chars > 4096:
        return {}
    return steps if len(steps) == len(scenarios) else {}


def _lexical_draft_evidence(text):
    # The app install may still be pending when a test author finishes. Keep literal
    # titles, but prevent words inside comments and strings from acting as call sites.
    code = source_locators.STRINGS_COMMENTS.sub(lambda m: ' ' * len(m[0]), text)
    tests = [m for m in TEST.finditer(text) if code.startswith('test', m.start())]
    titles, checked = {}, set()
    for i, test in enumerate(tests):
        end = tests[i + 1].start() if i + 1 < len(tests) else len(text)
        body = code[test.end():end]
        titles[test[1]] = [m[2] for m in re.finditer(r"""await\s+test\.step\(\s*(['"\x60])([^\n]*?)\1""", text[test.end():end])
            if body.startswith('await', m.start())]
        for call in re.finditer(r'\bawait\s+expect(ExactText|TextToken|(?:Named)?RecordSet|CopiedText|SelectedLabel|(?:\s*\.\s*(?:soft|poll))?)\s*\(', body):
            if call[1].isalpha():  # exported assertion helper
                checked.add(test[1])
                break
            depth = 1
            for paren in re.finditer(r'[()]', body[call.end():]):
                depth += 1 if paren[0] == '(' else -1
                if not depth:
                    tail = body[call.end()+paren.end():]
                    if re.match(r'(?:\s*\.\s*(?:not|resolves|rejects))*\s*\.\s*to[A-Z]\w*\s*\(', tail):
                        checked.add(test[1])
                    break
    return titles, checked


def _weak_drafts(text, steps, parts):
    titles, checked = (parts['steps'], parts['checked']) if parts else _lexical_draft_evidence(text)
    if set(titles) != set(steps):
        raise ValueError('Use a literal test title starting with each assigned scenario ID.')
    return [sid for sid, step in steps.items() if sid not in checked or not acceptance_drafts.has_source_step(titles[sid], step)]


def _contract_lines(pairs):
    """Numbered bindings are consecutive per owner. Keep dynamic names and notes in place."""
    for plain, group in groupby(pairs, key=lambda pair: pair[0] == pair[1]):
        items = [item for _, item in group]
        if plain and len(items) >= 3:
            yield f'{items[0]} through {items[-1]}'
        else:
            yield from items


def generate(tree, output, installed, descriptions=None, workers=None, app_install=None, remaining=None):
    started = time.monotonic()
    setup(output)
    # persist() leaves diagnostics for the user after a run. A fresh compilation in the same
    # directory must not discover a previous unit alongside its new split or recovered files.
    with shell.LOCK:
        suite(output).clear()
        REPORTS.pop(str(output.resolve()), None)
        private = output / '.arcgen'
        for pattern in ('e2e/*.spec.ts', '*.spec-list.json', 'acceptance-*.json'):
            for old in private.glob(pattern):
                old.unlink()
    groups = units(tree)
    unit_names = acceptance_units.file_names(tree, groups)
    scenario_count = sum(len(n.scenarios) for n in tree.nodes.values())
    source = requirements.prompt(tree)
    rule_source = requirements.prompt(tree, include_extensions=False)
    system = PROMPT + '\nFull source (reference/prerequisite context):\n' + source
    copy_scenarios = {sid for node in tree.nodes.values() for sid in acceptance_drafts.clipboard_copies(node)}
    copy_note = ('\nWhen the source grants clipboard permission and requires a control to copy plain text, import '
        'expectCopiedText from the fixture. Use await expectCopiedText(copyControl, expectedText) for that click. '
        'Derive the expected value from the source or the visible selected value. Also check any specified feedback.')
    external_pastes = {sid: action for node in tree.nodes.values()
                       for sid, action in acceptance_drafts.external_pastes(node).items()}
    if external_pastes or copy_scenarios:
        system += ('\nUse ControlOrMeta for ordinary OS copy/cut/paste shortcuts so the host browser performs '
            'its real default action. A literal Control shortcut on macOS can run an app handler without '
            'the native paste event. Preserve explicit key combinations and platform-specific behavior. '
            'Keep keyboard and menu paths distinct when the source requires both.')
    if external_pastes:
        system += ('\nWhen setup leaves the input method open and the target supports external paste, '
            'you may import pasteExternalText and await pasteExternalText(page, text) on the focused control. '
            'Keep specified typing, uploads, and in-app copy or cut steps.')
    new_sessions = {s['id'] for node in tree.nodes.values() for s in node.scenarios
        if any(re.search(r'\b(?:new|fresh) browser (?:session|context)\b', str(value), re.I)
               for step in s.get('steps', []) for key, value in requirements.step_items(step) if key in ('when', 'then'))}
    if new_sessions:
        system += ('\nFor an outcome required in a new browser session, import withFreshSession from the fixture. '
            'Use await withFreshSession(page, async fresh => { ... }); navigate and assert on fresh. '
            'Open the specified entry and sign in again only if the source calls for it.')
    has_download = bool(re.search(r'\bdownload(?:s|ed|ing)?\b', rule_source, re.I))
    if has_download:
        system += ("\nCapture const [download] = await Promise.all([page.waitForEvent('download'), control.click()]). "
            "Check download.suggestedFilename() when specified. For content, import readDownloadBytes from the "
            "fixture and assert the required content against the Buffer from await readDownloadBytes(download).")
    direct_scenarios = entry.direct_scenarios(tree)
    independent = entry.independent_details(tree)
    visit_candidates = direct_scenarios | independent
    openings = named_entries(tree)
    records = set(record_entries(tree))
    return_journeys = entry.return_journeys(tree)
    repeated_entries = {sid for _, first, again in entry.repeated_entries(tree, return_journeys)
                        for sid in (first, again)}
    reentries = entry.form_reentries(tree)
    presses = shortcuts.presses(tree)
    equivalents = shortcuts.equivalents(tree)
    merge_scenarios = build_context.merge_scenarios(tree)
    system += entry.instructions(tree, author=True)
    system += '\nSource screenshot facts (independent of generated app):\n' + vision.summary(descriptions or {}, tree.image_references())
    entries = source_copy.catalog(tree)
    pairs_by_owner = {}
    for cid, pair in contract.index(tree).items():
        # Static names and roles are already in the shared ID index. Preserve dynamic names and prose notes.
        item = cid if cid in entries else f'Dynamic {pair["role"]} {json.dumps(pair["name"], ensure_ascii=False)} (bind the scenario value)'
        if pair.get('note'):
            item += ' - ' + pair['note']
        pairs_by_owner.setdefault(pair['requirement'], []).append((cid, item))
    scenario_ids = dict.fromkeys(s['id'] for node in tree.nodes.values() for s in node.scenarios if 'id' in s)
    listed_by_file = {}
    system += '\nSource IDs (ID role/text spelling [parent], | more IDs):\n' + source_copy.test_index(entries)

    # An explicit attribute requirement or a composite keyboard protocol takes precedence.
    keyboard = {} if re.search(r'tabindex|roving|arrow keys?|aria-activedescendant', rule_source, re.I) else {
        sid: steps for node in tree.nodes.values() for sid, steps in acceptance_drafts.keyboard_records(node).items()}

    def one(unit, draft_steps, ids, binding_hint='', part_number=None, *, after_cutoff=False, split_repairs):
        group, node_ids = unit
        nodes = [tree.nodes[rid] for rid in node_ids]
        if not ids:
            return {'scenarios': 0, 'listed': 0}
        if getattr(installed, 'done', lambda: False)() and not installed.result().get('ok'):
            return {'scenarios': len(ids), 'listed': 0, 'dropped': 'Playwright unavailable'}
        local = [s for n in nodes for s in n.scenarios if s['id'] in ids]
        if after_cutoff:
            draft_steps = _short_draft_steps(local, small_task=scenario_count <= config.SMALL_TASK_SCENARIOS)
        sequential = acceptance_drafts.sequential_steps(local)
        file_inputs = {sid + ':file': value for sid, value in requirements.scenario_file_inputs(local).items()}
        pastes = {sid: external_pastes[sid] for sid in ids if sid in external_pastes}
        direct_first = bool(draft_steps) and part_number is None
        basename = unit_names[acceptance_units.identity(unit)]
        if part_number is not None:
            basename += f'~{part_number}'  # '~' cannot occur in a sanitized requirement name.
            group += f'.part{part_number}'
        repair_split = part_number is not None and after_cutoff and split_repairs[0] > 0
        attempts = 1 if part_number is not None and not repair_split else 2
        removed, attempt = [], [0]
        notes = acceptance_diagnostics.ValidationNotes(group, ids)

        @lru_cache(maxsize=16)
        def forbidden_calls(text):
            return acceptance_policy.findings(output, text, app_install)

        @lru_cache(maxsize=8)
        def compile_source(body):
            normalized = acceptance_drafts.source_text_arguments(output, body, app_install)
            bindings = acceptance_drafts.locator_bindings(output, normalized, app_install)
            compiled = source_locators.compile_test(normalized, entries, outcomes=outcomes, file_inputs=file_inputs,
                bindings=bindings)
            if normalized != body:
                acceptance_drafts.verify_source_text(output, compiled)
            return compiled

        @lru_cache(maxsize=2)
        def typed_draft(text, fixture_tests=(), assigned_ids=None):
            text = acceptance_drafts.fixture_test_import(output, text, app_install)
            text = acceptance_drafts.independent_groups(output, text, app_install)
            text = acceptance_drafts.container_root(output, text, app_install, fixture_tests)
            text = acceptance_drafts.browser_types(output, text, app_install)
            text = acceptance_drafts.fixture_role_calls(output, text, app_install)
            return acceptance_drafts.test_titles(output, text, scenario_ids,
                ids if assigned_ids is None else assigned_ids, app_install, fixture_tests)

        def validate(text, completed=None, direct=False, in_place=False):
            try:
                return validate_content(text, completed, direct, in_place)
            except ValueError as error:
                affected = getattr(error, 'affected', None)
                selected = [sid for sid in ids if sid in affected] if affected else completed or ids
                notes.record('draft_validation', text, selected, error)
                raise

        def validate_content(text, completed, direct, in_place):
            if completed is None:
                attempt[0] += 1
            removed.clear()
            can_drop = completed is None and not direct and (direct_first or attempt[0] == attempts)
            text = typed_draft(acceptance_drafts.module_text(text), assigned_ids=tuple(completed or ids))
            if draft_steps and (weak := _weak_drafts(text, {sid: draft_steps[sid] for sid in completed or ids}, test_parts(text))):
                notes.record('source_assertion', text, weak,
                    'Missing source-step binding or a completed assertion of the Then outcome.')
                def weak_test(block):
                    test = TEST.match(block)
                    return test and test[1] in weak
                kept = without_bypasses(text, weak_test) if can_drop else None
                if not kept:
                    raise ValueError(f'{weak[0]}: include test.step with source step {draft_steps[weak[0]]} '
                        'and an assertion of the Then outcome in the test body. Await asynchronous assertions.')
                text, removed[:] = kept
            try:
                violations = forbidden_calls(text)
            except acceptance_policy.InvalidSyntax as error:
                if completed is not None:
                    raise ValueError('Incomplete standalone test module: ' + str(error)) from error
                raise
            found = sorted({hit['label'] for hit in violations})
            grouped_subset = False
            # Grouped callbacks cannot use the top-level scoped merge below.
            # Preserve their existing safe-subset path even with feedback available.
            if found and (can_drop or (repair_split and completed is None
                    and re.search(r'\btest\s*\.\s*describe\s*\(', text))):
                kept = without_bypasses(text, violations=violations, on_reject=lambda sid, hits:
                    notes.record('author_policy', text, [sid], 'Forbidden syntax: '
                        + ', '.join(sorted({hit['label'] for hit in hits}))))
                if not kept and re.search(r'\btest\s*\.\s*describe\s*\(', text):
                    if app_install is not None:
                        app_install.result()
                    kept = acceptance_drafts.without_grouped_bypasses(output, text, set(ids) - set(removed),
                        forbidden_calls, draft_steps, on_reject=lambda sid, stage, reason:
                            notes.record(stage, text, [sid], reason))
                    grouped_subset = bool(kept)
                if kept:
                    text, dropped = kept
                    removed.extend(dropped)
                    found = sorted({hit['label'] for hit in forbidden_calls(text)})
            imports = acceptance_drafts.module_paths(output, text, app_install)
            invalid_imports = set(imports) != {'../harness/acceptance_fixture.cjs'}
            if found or invalid_imports:
                raise ValueError('Use only the fixture import and real UI actions; no test bypasses or API shortcuts. '
                    + (f'Remove {found} (each test must finish within the default 10 s). ' if found else '')
                    + (f"Import from '../harness/acceptance_fixture.cjs' only. Found {imports}." if invalid_imports else ''))
            try:
                text = compile_source(text)
            except ValueError:
                if not can_drop:
                    raise
                source_header = (test_parts(text) or {}).get('header', '')
                def invalid_binding(block):
                    candidate = source_header + block if TEST.match(block) else block
                    try:
                        compile_source(candidate)
                        return False
                    except ValueError as error:
                        test = TEST.match(block)
                        notes.record('source_binding', candidate, [test[1]] if test else ids, error)
                        return True
                kept = without_bypasses(text, invalid_binding)
                if not kept:
                    raise
                text = compile_source(kept[0])
                removed.extend(kept[1])
            # A scoped retry can contribute a typed body to an earlier untyped
            # header. Bind the types on the final assembled module in either case.
            reference = '/// <reference path="../harness/browser_types.d.ts" />\n'
            if 'ArcgenPlaywrightTypes.' in text and not text.startswith(reference):
                text = reference + text
            text += '\n'
            if not installed.result().get('ok'):
                # Retrying the model cannot make a failed browser install executable.
                raise RuntimeError('Playwright unavailable')
            if app_install is not None:
                app_install.result()  # test bodies need the app's TypeScript installation
            text = acceptance_drafts.normalize_records(output, text, keyboard)
            if visit_candidates.intersection(ids) and 'withDirectVisit' in text:
                suspect = (test_parts(text) or {}).get('originalVisitAssertions', [])
                wrong_page = [sid for sid in suspect if sid in visit_candidates and sid in ids]
                if wrong_page:
                    raise acceptance_drafts.InvalidScenarios(
                        f'{wrong_page[0]}: the only assertion in withDirectVisit reads the original page. '
                        'Verify the same source-defined record on the new tab using the callback parameter. '
                        'Keep the original path and its outcome assertions.', wrong_page)
            if 'dispatchEvent' in text:
                invalid_events = acceptance_drafts.event_payloads(output, text, test_parts(text))
                if invalid_events:
                    affected = [sid for sid in ids if sid in invalid_events]
                    points = [f'{sid} line {item["line"]}: {item["path"]}'
                              for sid in affected for item in invalid_events[sid]]
                    paste = any(item.get('event') == 'paste' for sid in affected for item in invalid_events[sid])
                    raise acceptance_drafts.InvalidScenarios(
                        'Playwright dispatchEvent cannot serialize a function in its event data ('
                        + '; '.join(points[:4]) + '). The event will not reach the application. '
                        'Use serializable event data or a fixture helper appropriate to the source gesture. '
                        + ('For external clipboard text, pasteExternalText is available. ' if paste else '')
                        + 'Preserve the source setup, actions and outcome assertions.', affected,
                        required_helpers=('pasteExternalText',) if paste else ())
            if 'selectOption' in text:
                native_labels = (test_parts(text) or {}).get('labelSelections', [])
                if native_labels:
                    raise acceptance_drafts.InvalidScenarios(
                        f'{native_labels[0]}: selectOption({{label}}) requires native markup for this operation, '
                        'but no same-field native tag assertion or complete adaptive guard was verified. A popup fallback or '
                        'a count of child options alone does not establish that tag. '
                        'Use chooseOptionByLabel on the same scoped field for ordinary label selection. '
                        'If the source explicitly requires native markup, also assert that this same field '
                        "has tagName SELECT or retain its source-defined native locator. Preserve separately "
                        'specified opening, option activation and keyboard gestures. Do not change expected outcomes.',
                        native_labels, required_helpers=('chooseOptionByLabel',))
            wanted_pastes = pastes.keys() & (set(completed or ids) - set(removed))
            if wanted_pastes:
                performed = acceptance_drafts.paste_actions(output, text, test_parts(text))
                missing = acceptance_drafts.missing_pastes(pastes, wanted_pastes, performed)
                if missing:
                    raise acceptance_drafts.InvalidScenarios(acceptance_drafts.paste_instructions(pastes, missing), missing)
            if sequential and '.or(' in text:
                actions = (test_parts(text) or {}).get('unionActions', {})
                mixed = [sid for sid, steps in sequential.items() if steps.intersection(actions.get(sid, []))]
                if mixed:
                    raise acceptance_drafts.InvalidScenarios(
                        f'{sorted(mixed)[0]}: the source asks to select each choice in turn. Click each named choice '
                        'separately and check its result before the next selection.', mixed)
            if re.search(r'\.toHaveCount\(\s*0\s*\)', text):
                parts = test_parts(text)
                if padded := (parts or {}).get('paddedConflicts'):
                    raise acceptance_drafts.InvalidScenarios(f'{padded[0]}: getByRole normalizes surrounding spaces '
                        'even with exact: true. Check trimming with the actual field value, and use a single '
                        'visibility assertion for the accessible name.', padded)
                conflicts = (parts or {}).get('conflicts', [])
                if conflicts:
                    raise acceptance_drafts.InvalidScenarios(
                        f'{conflicts[0]}: one stable outcome requires a record inside a collection and zero '
                        'matching records on the whole page. Check each view while it is open.', conflicts)
            # Parent and child units can share a name. Their disjoint prefixes sort by source
            # position, before ordinary and split files in Playwright's run order.
            suffix = ''
            if completed and not in_place:
                position = next(index for index, sid in enumerate(scenario_ids) if sid in completed)
                suffix = f'!cut{position:06d}'
            path = output / '.arcgen/e2e' / (basename + suffix + '.spec.ts')
            target = output / '.arcgen' / f'{path.stem}-list.json'
            # Playwright file filters are regular expressions; unit names contain dots.
            only = '(^|/)' + re.escape(path.name).replace('\\-', '-') + '$'
            with on_disk(output, {path.name: text}):
                if completed or grouped_subset:
                    # Listing does not execute test bodies. Reject references to a helper in the lost tail.
                    if re.search(r'(?://|/\*)\s*@ts-(?:nocheck|ignore|expect-error)\b', text):
                        raise ValueError('Cannot verify a partial test module with suppressed type errors')
                    code, error = checks.run(['node', 'node_modules/typescript/bin/tsc', '--noEmit',
                        '--skipLibCheck', '--target', 'ES2022', '--module', 'Node16', '--lib', 'ES2022',
                        str(path.resolve())], output, timeout=30)
                    if code:
                        if in_place:
                            raise acceptance_drafts.TestTypeError(output, path, text, error)
                        raise ValueError('Incomplete standalone test module: ' + error[-800:])
                if (output / 'node_modules/typescript').is_dir():
                    code, error = checks.run(['node', str(Path(__file__).with_name('runtime_names.cjs').resolve()),
                        str(output.resolve()), '--test-module', str(path.resolve())], output, timeout=30)
                    if code:
                        log.info(f'Test helper check unavailable for {group}: ' + log.one_line(error, 220))
                    elif error.strip():
                        raise acceptance_drafts.TestTypeError(output, path, text, error,
                            problem='Invalid test value or browser operation. Use declared helpers and correctly '
                            'await their results before using a Playwright locator; preserve the source behavior')
                code, error = command(output, [only, '--list'], target, timeout=60)
                report = _take(target)
            listed = list(specs(json.loads(report))) if report else []
            titles = [s['title'].split(' ', 1)[0] for s in listed]
            expected = completed if completed is not None else [i for i in ids if i not in removed]
            if code or sorted(titles) != sorted(expected):
                raise ValueError(f'--list failed or scenario coverage mismatch: expected {expected}, got {titles}. {error[-4000:]}')
            suite(output)[path.name] = text
            listed_by_file[path.name] = titles
            return len(listed)

        def usable_bodies(header, bodies, *, require_assertion=False):
            kept = {}
            weak = set()
            if bodies and (draft_steps or require_assertion):
                combined = header + '\n' + '\n'.join(bodies.values())
                parts = test_parts(combined)
                if require_assertion:
                    if not parts:
                        notes.record('declaration_parser', combined, bodies,
                            'Could not verify standalone test declarations in the candidate prefix.')
                        return {}
                    weak.update(set(bodies) - set(parts['checked']))
                if draft_steps:
                    weak.update(_weak_drafts(combined, {sid: draft_steps[sid] for sid in bodies}, parts))
            for sid, body in bodies.items():
                candidate = header + body
                if sid in weak:
                    notes.record('source_assertion', candidate, [sid],
                        'Missing source-step binding or a completed outcome assertion in the candidate callback.')
                    continue
                try:
                    if violations := forbidden_calls(candidate):
                        notes.record('author_policy', candidate, [sid], 'Forbidden syntax: '
                            + ', '.join(sorted({hit['label'] for hit in violations})))
                        continue
                except ValueError as error:
                    notes.record('author_policy', candidate, [sid], error)
                    continue
                try:
                    compile_source(candidate)
                except ValueError as error:
                    notes.record('source_binding', candidate, [sid], error)
                    continue
                kept[sid] = body
            return kept

        def save_draft(header, bodies):
            text = header + '\n' + '\n'.join(bodies.values())
            validate(text, completed=list(bodies), in_place=True)

        @lru_cache(maxsize=2)
        def inspect_draft(source, fixture_tests=()):
            return acceptance_drafts.split(output, source, fixture_tests)

        def test_parts(text, fixture_tests=(), assigned_ids=None):
            source = typed_draft(acceptance_drafts.module_text(text), fixture_tests, assigned_ids)
            if app_install is not None:
                app_install.result()  # The same parser is required by final validation; do not reject before it is ready.
            if not (output / 'node_modules/typescript').is_dir():
                return None
            return inspect_draft(source.strip(), fixture_tests)

        def marked_parts(text, assigned_ids, fixture_tests=()):
            inspect = lambda source: test_parts(source, fixture_tests, tuple(assigned_ids))
            prefix = completed_prefix(text, assigned_ids, inspect)
            parts = inspect(prefix[0]) if prefix else None
            if parts and list(parts['bodies']) == prefix[1] == [sid for sid in assigned_ids if sid in parts['bodies']]:
                return parts
            raise ValueError('Output limit reached without a verifiable sequence of complete tests. Keep tests concise.')

        def capped_bodies(header, bodies):
            return usable_bodies(header, bodies, require_assertion=True)

        def validate_capped(text, can_retry):
            attempt[0] += 1
            parts = marked_parts(text, ids)
            header = parts['header']
            kept = capped_bodies(header, parts['bodies'])
            if not kept:
                raise ValueError('Output limit reached without a complete, checked scenario.')
            rejected = []
            kept = acceptance_drafts.save_subset(header, kept, kept, save_draft, rejected=rejected)
            pending = [sid for sid in ids if sid not in kept]
            if pending and can_retry:
                reason = acceptance_drafts.InvalidScenarios('Output limit reached after complete tests. '
                    + ' '.join(str(error) for error in rejected), pending,
                    required_helpers=tuple(dict.fromkeys(helper for error in rejected for helper in error.required_helpers)))
                raise acceptance_drafts.ScopedRetry(parts, kept, pending, reason)
            removed[:] = pending
            return len(kept)

        def validate_attempt(text, direct=False):
            if direct and len(ids) == 1 and acceptance_drafts.empty_declaration(text, ids[0]):
                log.record('acceptance_missing_callback', group=group, scenario=ids[0], response_chars=len(text))
                raise acceptance_drafts.MissingCallback
            try:
                return validate(text, direct=direct)
            except ValueError as error:
                affected = error.affected if isinstance(error, acceptance_drafts.InvalidScenarios) else set()
                if (not affected and (attempt[0] != 1 or (part_number is not None and not repair_split))) or len(ids) < 2:
                    raise
                parts = test_parts(text)
                if not parts:
                    raise
                header, bodies = parts['header'], parts['bodies']
                if list(bodies) != [sid for sid in ids if sid in bodies] or forbidden_calls(header):
                    raise
                # Listing does not run assertions. Also check the original callback and the helpers it calls.
                unchecked = [sid for sid in bodies if sid not in parts['checked']]
                if unchecked:
                    notes.record('source_assertion', text, unchecked,
                        'No verified completed outcome assertion in these candidate callbacks or their called helpers.')
                kept = usable_bodies(header, {sid: body for sid, body in bodies.items()
                    if sid in parts['checked'] and sid not in affected})
                if not kept or len(kept) == len(ids):
                    raise
                try:
                    kept = acceptance_drafts.save_subset(header, kept, kept, save_draft)
                except ValueError:
                    raise error  # full retry with the original diagnostic
                pending = [sid for sid in ids if sid not in kept]
                if attempt[0] >= attempts:
                    removed[:] = pending
                    return len(kept)
                raise acceptance_drafts.ScopedRetry(parts, kept, pending, error) from error

        def bounded_validation(parse, *args):
            try:
                return parse(*args)
            except (ValueError, acceptance_drafts.ScopedRetry) as error:
                if repair_split and attempt[0] < attempts:
                    # Descendants run sequentially within one unit. Only a rejected
                    # complete draft spends its shared extra feedback request.
                    request_window.check()
                    split_repairs[0] -= 1
                    log.record('acceptance_split_validation_retry', group=group, error=str(error)[:1200])
                raise

        def capped_attempt(text, can_retry):
            if not repair_split:
                return validate_capped(text, can_retry)
            try:
                return validate_capped(text, False)
            except ValueError as error:
                # The extra allowance is for complete rejected drafts, not a
                # second request at the same output limit. Keep any checked prefix.
                raise llm.ModelError(str(error)) from error

        def split_scenarios(reason, pending, hint=''):
            middle = (len(pending) + 1) // 2
            parts = {f'{group}.part{index}': one(unit, draft_steps, half, hint,
                f'{part_number}.{index}' if part_number is not None else index,
                after_cutoff=isinstance(reason, llm.CapacityError), split_repairs=split_repairs)
                for index, half in enumerate((pending[:middle], pending[middle:]), 1) if half}
            count = len(ids) - len(pending) + sum(part['listed'] for part in parts.values())
            return {'scenarios': len(ids), 'listed': count,
                'split_after': str(reason)[:300], 'parts': parts}

        def readback(selected):
            note = ''
            owners = [n.id for n in nodes if n.id in equivalents
                      and any(s['id'] in selected and s['id'] not in presses for s in n.scenarios)]
            if owners:
                bindings = [f"{owner} ({', '.join(equivalents[owner])})" for owner in owners[:3]]
                note += ('\nEquivalent shortcuts declared in ' + ', '.join(bindings)
                    + '. Preserve specified clicks and gestures. Where the source leaves the trigger open, '
                    'cover a declared keyboard path in a matching scenario. Confirm the binding and focus '
                    'from the source. Verify the resulting data without a fallback click.')
            if keys := [f"{sid} ({presses[sid]})" for sid in selected if sid in presses]:
                note += ('\nExplicit press steps, Playwright spelling: ' + ', '.join(keys[:5])
                    + '. Preserve the stated focus and modifiers. Use keyboard.press once for this step, '
                    'without a fallback click or repeat. Keep all subsequent source actions and verify the outcome.')
            if forms := [sid for sid in selected if sid in reentries]:
                note += ('\nFor form re-entry in ' + ', '.join(forms)
                    + ', check any required first feedback before leaving. Follow the stated actor and session '
                    'through the entry, data input and later same-named action. Verify the specified outcome '
                    'with evidence that distinguishes it from the prior state. '
                    'Do not let a helper add sign-out, reset state or skip the second form.')
            if returning := [sid for sid in selected if sid in return_journeys]:
                note += ('\nFor the specified return home in ' + ', '.join(returning)
                    + ', follow the stated path. Where UI discovery is required, rediscover the destination '
                    'as that actor without a URL shortcut. Verify the stated record or list after '
                    'reopening without repeating earlier writes. Require a home link only if specified.')
            if repeated := [sid for sid in selected if sid in repeated_entries]:
                note += ('\nRepeated entry in ' + ', '.join(repeated)
                    + '. Keep the stated start and discovery steps in the test. When discovery is unspecified, '
                    'use a visible scoped entry or the supported search and parent path. Check owner or '
                    'record identity after the click using specified details. Never assume a global list.')
            if targets := [sid for sid in selected if sid in openings]:
                note += ('\nNamed entry in ' + ', '.join(targets[:3]) + '. Exercise the stated opening as that actor '
                    'within its parent scope. Verify arrival before further interaction. A same-named field on '
                    'the destination cannot verify the opening. Do not assume a home shortcut.')
            if items := [sid for sid in selected if sid in records]:
                note += ('\nRecord entry in ' + ', '.join(items[:3]) + '. Follow the stated path and scope. '
                    'Identify the record from source data and confirm its distinguishing details after navigation. '
                    'Do not assume an overview or a route.')
            if detail_ids := [sid for sid in selected if sid in independent]:
                note += ('\nList-independent detail in ' + ', '.join(detail_ids)
                    + '. Preserve the required journey and full Then. For a read-only check, verify the same '
                    'record without prior list state through an alternative entry supported by the source. '
                    'Only if the source supports URL access, import withDirectVisit and use '
                    'await withDirectVisit(page, async direct => { ... }) on the actual destination. '
                    'Do not infer a home link or invent an alternative.')
            if direct_scenarios.intersection(selected):
                note += ('\nFor these candidates, check that both entry paths apply to the final destination and '
                    'the visit is read-only. Follow the required UI path and verify arrival. With the named '
                    'fixture import withDirectVisit, call await withDirectVisit(page, async direct => { ... }) to verify '
                    'that same record by its actual URL in a new tab of that session. Where names repeat, '
                    'verify a distinguishing source detail on both tabs. Assert identity and '
                    'required state on direct after asserting the original Then. Do not guess routes, repeat writes or assume a particular '
                    'home layout. Applies to: ' + ', '.join(sid for sid in selected if sid in direct_scenarios))
            if merge_scenarios.intersection(selected):
                note += ('\nFor a specified merge of revisions, where observable, read the destination '
                    'through its own UI after the operation. Check the actual source-defined changes and '
                    'preserved unrelated content. On refusal check that the destination stayed unchanged. '
                    'Use only stated preconditions and visible data. Do not infer contents from status or IDs.')
            return note

        def assignment(selected):
            files = [sid + ':file' for sid in selected if sid + ':file' in file_inputs]
            return (f'Assigned group {group}; scenario IDs: {selected}\nContracts from the source ID index:\n'
                + '\n'.join(item for rid in node_ids for item in _contract_lines(pairs_by_owner.get(rid, ())))
                + acceptance_drafts.reference_context(nodes, selected, tree)
                + readback(selected)
                + acceptance_drafts.paste_instructions(pastes, selected)
                + (copy_note if copy_scenarios.intersection(selected) else '')
                + ('\nUse the specified file as uploaded, including its original content and line endings. '
                   'Derive the assertions from it. For each scenario pass its buffer to setInputFiles or your upload helper:\n'
                   + '\n'.join(f'Buffer.from(sourceText({json.dumps(fid)}), "utf8")' for fid in files) if files else '')
                + scenario_checks.instructions({sid: outcomes[sid] for sid in selected if sid in outcomes})
                + ('\nIn each test body await test.step with its source step ID in the title and await an '
                    'assertion of its Then outcome.' if draft_steps else '')
                + binding_hint)

        owners = [rid for rid in node_ids if tree.nodes[rid].scenarios]
        try:
            # A unit that cannot be split retries a broken stream once instead of losing its tests (local Lite REQ-2).
            count = llm.ask_text(system, assignment(ids), f'acceptance:{group}',
                lambda text: bounded_validation(validate_attempt, text), attempts=attempts,
                parse_direct=(lambda text: validate_attempt(text, direct=True)) if direct_first else None,
                parse_capped=capped_attempt,
                thinking=not (after_cutoff and draft_steps),
                slow_retries=int(not draft_steps and len(ids) == 1))
            return {'scenarios': len(ids), 'listed': count, **({'removed': removed} if removed else {})}
        except acceptance_drafts.MissingCallback:
            # Use the remaining reasoned attempt on behavior. Keep the common system prefix
            # cacheable and leave source steps and assertions entirely to the test author.
            log.info(f'tests {group}: empty singleton declaration, retrying its callback')
            report = {'scenarios': 1, 'listed': 0, 'callback_retry': ids[0]}
            imports = acceptance_drafts.CALLBACK_IMPORTS + (', pasteExternalText' if external_pastes else '')
            if ids[0] in copy_scenarios:
                imports += ', expectCopiedText'
            if ids[0] in new_sessions:
                imports += ', withFreshSession'
            if ids[0] in visit_candidates:
                imports += ', withDirectVisit'
            if has_download:
                imports += ', readDownloadBytes'
            def check_callback(text):
                if app_install is not None:
                    app_install.result()
                module = acceptance_drafts.callback_module(local[0], text, imports)
                if ids[0] not in (test_parts(module) or {}).get('checked', []):
                    raise ValueError('No executable assertion of a scenario outcome in the replacement callback.')
                return validate(module, completed=ids, in_place=True)
            try:
                report['listed'] = llm.ask_text(system + '\nFor this callback assignment the compiler supplies the '
                    'fixture import and outer test declaration. Return only executable TypeScript inside that callback.',
                    acceptance_drafts.callback_assignment(local[0], tree, imports,
                        next((n for n in nodes if local[0] in n.scenarios), None)) + acceptance_drafts.paste_instructions(pastes, ids)
                        + readback(ids) + (copy_note if ids[0] in copy_scenarios else ''),
                    f'acceptance:{group}.callback',
                    check_callback, attempts=1)
            except Exception as error:
                report['dropped'] = str(error)
                if isinstance(error, request_window.Closed):
                    report['request_window_closed'] = True
            return report
        except acceptance_drafts.ScopedRetry as retry:
            # A scoped correction cannot replace the shared preamble. Supply the
            # ordinary callback helpers even when the first error concerned coverage
            # or a source step rather than the operation that needs a helper.
            helpers = acceptance_drafts.CALLBACK_IMPORTS.split(', ')[2:] + list(retry.required_helpers)
            if pastes.keys() & set(retry.pending):
                helpers.append('pasteExternalText')
            if copy_scenarios.intersection(retry.pending):
                helpers.append('expectCopiedText')
            if new_sessions.intersection(retry.pending):
                helpers.append('withFreshSession')
            if visit_candidates.intersection(retry.pending):
                helpers.append('withDirectVisit')
            if has_download:
                helpers.append('readDownloadBytes')
            helper_notes = []
            for helper in dict.fromkeys(helpers):
                local = retry.fixture_helper(helper)
                if local != helper or helper in retry.required_helpers:
                    helper_notes.append(f'Use fixture helper {helper} through its available binding {local}.')
            details = {'scenarios': len(ids), 'retried': retry.pending}
            log.record('acceptance_scoped_retry', group=group, kept=list(retry.kept), pending=retry.pending,
                reason=str(retry)[:1200])
            log.info(f'tests {group}: kept {len(retry.kept)} verified declarations, retrying {len(retry.pending)}')
            fixture_tests = tuple(local for source, local in retry.original['imports'] if source == 'test')
            def recover_repair(text):
                return retry.merge(marked_parts(text, retry.pending, fixture_tests), ids, capped_bodies, save_draft)
            try:
                listed = llm.ask_text(system, assignment(retry.pending) + '\nThe source check reported: '
                    + str(retry)[:1200] + '\n' + '\n'.join(helper_notes)
                    + '\nOther tests already passed compilation and listing. Return only '
                    'top-level test declarations for the assigned IDs. The following preamble is already in '
                    'scope. Use only its fixture imports. Put any new helpers inside your tests.\n' + retry.original['header'],
                    f'acceptance:{group}.repair', lambda text: retry.merge(
                        test_parts(text, fixture_tests, tuple(retry.pending)), ids, usable_bodies, save_draft),
                    attempts=1, parse_capped=lambda text, _: recover_repair(text))
            except Exception as error:
                listed = list(retry.kept)
                details['repair_error'] = str(error)[:500]
                if isinstance(error, request_window.Closed):
                    details['request_window_closed'] = True
                    if error.partial:
                        try:
                            listed = recover_repair(error.partial)
                            details['recovered'] = [sid for sid in listed if sid not in retry.kept]
                        except Exception as invalid:
                            details['prefix_rejected'] = str(invalid)[:500]
            if len(listed) < len(ids):
                details['removed'] = [sid for sid in ids if sid not in listed]
            return {**details, 'listed': len(listed), 'reused': retry.reused}
        except request_window.Closed as error:
            details = {'request_window_closed': True}
            if prefix := completed_prefix(error.partial, ids, test_parts):
                try:
                    validate(prefix[0], completed=prefix[1], direct=error.direct_draft)
                    details['recovered'] = prefix[1]
                except Exception as invalid:
                    details['prefix_rejected'] = str(invalid)[:500]
            retained = set(ids) & {sid for titles in list(listed_by_file.values()) for sid in titles}
            return {'scenarios': len(ids), 'listed': len(retained), **details,
                **({'dropped': str(error)} if len(retained) < len(ids) else {})}
        except llm.CapacityError as error:
            recovered = []
            details = {}
            if prefix := completed_prefix(error.partial, ids, test_parts):
                try:
                    validate(prefix[0], completed=prefix[1], direct=error.direct_draft)
                    recovered = prefix[1]
                    details['recovered'] = recovered
                except Exception as invalid:  # a failed checker must leave the normal smaller requests available
                    details['prefix_rejected'] = str(invalid)[:500]
            pending = [sid for sid in ids if sid not in recovered]
            if pending and (isinstance(error, llm.DirectDraftLimit) or (error.direct_draft and len(ids) == 1)):
                # One reasoned retry gets only the scenarios still missing from the capped draft.
                part = one(unit, draft_steps, pending, part_number=1, split_repairs=split_repairs)
                return {'scenarios': len(ids), 'listed': len(recovered) + part['listed'],
                    'parts': {group + '.part1': part}, **details}
            if not pending or len(ids) < 2:
                return {'scenarios': len(ids), 'listed': len(recovered), **details,
                    **({'dropped': str(error)} if pending else {})}
            if len(owners) == 1:
                return {**split_scenarios(error, pending), **details}
            # Never resend an identical scope after a proxy limit: one smaller call per requirement.
            parts = {}
            for rid in owners:
                missing = [s for s in tree.nodes[rid].scenarios if s['id'] in pending]
                if missing:
                    parts[rid] = first_draft((rid, [rid]), missing, split_repairs)
            return {'scenarios': len(ids), 'listed': len(recovered) + sum(part['listed'] for part in parts.values()),
                'split_after': str(error)[:300], 'parts': parts, **details}
        except Exception as error:  # invalid groups must not block deployment
            binding = error.__cause__
            if part_number is None and len(ids) > 1 and isinstance(binding, source_locators.SourceBindingError):
                # A broken shared helper can invalidate every test. Give each half one independent
                # attempt, keeping the same source, bypass checks and Playwright listing rules.
                hint = '\nThe previous shared test code had an invalid locator: ' + str(binding)[:500]
                return split_scenarios(binding, ids, hint)
            return {'scenarios': len(ids), 'listed': 0, 'dropped': str(error)}

    def first_draft(unit, scoped, split_repairs):
        draft_steps = _short_draft_steps(scoped, small_task=scenario_count <= config.SMALL_TASK_SCENARIOS)
        outcome = one(unit, draft_steps, [s['id'] for s in scoped], split_repairs=split_repairs)
        if draft_steps:
            outcome['first_draft'] = 'direct'
        return outcome

    def logged(unit):
        scoped = [s for rid in unit[1] for s in tree.nodes[rid].scenarios]
        split_repairs = [1]  # One validation-feedback request shared by this unit's capacity splits.
        with request_window.scope(remaining):
            try:
                request_window.check()
                outcome = first_draft(unit, scoped, split_repairs)
            except request_window.Closed as error:
                outcome = {'scenarios': len(scoped), 'listed': 0, 'request_window_closed': True,
                    'dropped': str(error)}
        if not split_repairs[0]:
            outcome['split_validation_retry_reserved'] = True
        problem = outcome.get('dropped') or outcome.get('split_after')
        log.info(f"tests written for {unit[0]}: {outcome['listed']} of {outcome['scenarios']} scenarios"
            + (f" ({'dropped' if outcome.get('dropped') else 'split'}: {log.one_line(problem, 160)})" if problem else ''))
        return outcome

    log.info(f"writing acceptance tests: {len(groups)} units, {scenario_count} "
        f"scenarios, {workers or 'all'} at a time")
    outcomes = scenario_checks.from_tree(tree)
    written = parallel_map(logged, groups, workers)
    retained = Counter(sid for name, titles in listed_by_file.items() if name in suite(output) for sid in titles)
    listed_ids = set(retained)
    result = {}
    for (name, node_ids), outcome in zip(groups, written):
        assigned = [s.get('id') for rid in node_ids for s in tree.nodes[rid].scenarios]
        if isinstance(outcome, Exception):
            error = log.one_line(log.scrub(f'{type(outcome).__name__}: {outcome}'), 500)
            frames = traceback.extract_tb(outcome.__traceback__)
            if frames:
                frame = frames[-1]
                error += f' ({Path(frame.filename).name}:{frame.lineno} in {frame.name})'
            outcome = {'scenarios': len(assigned), 'listed': sum(sid in listed_ids for sid in assigned),
                'worker_error': error}
            log.info(f"tests writer failed for {name}: {outcome['listed']} of {len(assigned)} retained; {error}")
        key = unit_names[acceptance_units.identity((name, node_ids))]
        outcome = {**outcome, 'listed': sum(sid in listed_ids for sid in assigned)}
        if key != name:
            outcome.update(source_group=name, requirements=node_ids)
        result[key] = outcome
    report = {'groups': result, 'scenarios': len(scenario_ids),
        'listed': len(scenario_ids.keys() & listed_ids), 'seconds': round(time.monotonic() - started, 1)}
    if unlisted := sorted(scenario_ids.keys() - listed_ids):
        report['unlisted'] = unlisted
    if duplicates := sorted(sid for sid, count in retained.items() if count > 1):
        report['duplicate_scenarios'] = duplicates
    log.info(f"acceptance tests ready: {report['listed']} of {report['scenarios']} scenarios in {report['seconds']:.0f}s")
    (output / '.arcgen/acceptance-generation.json').write_text(json.dumps(report, indent=2))
    return report


# The suite stays in memory. Its files and raw reports exist on disk only while it is listed or run, under the
# lock every shell command takes, so the app session cannot read them; persist() writes them after the session.
SUITES: dict[str, dict[str, str]] = {}
REPORTS: dict[str, dict[str, str]] = {}


def suite(output) -> dict[str, str]:
    return SUITES.setdefault(str(Path(output).resolve()), {})


@contextmanager
def on_disk(output, files):
    e2e = output / '.arcgen/e2e'
    with shell.LOCK:
        e2e.mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            (e2e / name).write_text(text)
        try:
            yield
        finally:
            for name in files:
                (e2e / name).unlink(missing_ok=True)
            shutil.rmtree(output / '.arcgen/test-results', ignore_errors=True)


def _take(target) -> str:
    """Read a raw report and remove it; it holds test source frames."""
    text = target.read_text() if target.exists() else ''
    target.unlink(missing_ok=True)
    REPORTS.setdefault(str(target.parent.parent.resolve()), {})[target.name] = text
    return text


def persist(output) -> None:
    """Write the suite and the raw reports for diagnosis once no session can read them."""
    e2e = output / '.arcgen/e2e'
    e2e.mkdir(parents=True, exist_ok=True)
    for name, text in suite(output).items():
        (e2e / name).write_text(text)
    for name, text in REPORTS.get(str(Path(output).resolve()), {}).items():
        if text:
            (output / '.arcgen' / name).write_text(text)


def run(output, tree, serial, grep=None, rebuild=True, timeout=600):
    with on_disk(output, dict(suite(output))):
        return _run(output, tree, serial, grep, rebuild, timeout)


def probe(output, tree, ids, timeout=60):
    """One diagnostic subset, pre-listed under the same lock; never a full checkpoint."""
    if not 1 <= len(ids) <= 2 or len(set(ids)) != len(ids) or any(
            not isinstance(sid, str) or not sid or re.search(r'\s', sid) for sid in ids):
        raise ValueError('Probe needs one or two distinct scenario IDs')
    deadline = time.monotonic() + min(60, timeout)
    grep = r'(?:^|\s)(?:' + '|'.join(re.escape(sid) for sid in ids) + r')(?=\s|$)'
    unavailable = {'passed': 0, 'total': 0, 'tests': {}, 'runner_error': 'Probe selection was not verified'}
    with on_disk(output, dict(suite(output))):
        target = output / '.arcgen/acceptance-build-probe-list.json'
        if time.monotonic() >= deadline:
            return dict(unavailable, runner_error='Probe deadline reached before listing')
        code, _ = command(output, ['--grep', grep, '--list'], target,
                          timeout=min(10, deadline - time.monotonic()))
        try:
            raw = json.loads(_take(target) or '{}')
            listed = list(specs(raw))
            # grep also matches describe/file/project titles. Refuse any extra match before executing.
            if (code or raw.get('errors') or sorted(s['title'].partition(' ')[0] for s in listed) != sorted(ids)
                    or any(len(s.get('tests', [])) != 1 for s in listed)):
                return unavailable
        except (ValueError, KeyError, TypeError):
            return unavailable
        if time.monotonic() >= deadline:
            return dict(unavailable, runner_error='Probe deadline reached after listing')
        result = _execute(output, tree, 'build-probe', grep, False, deadline)
        if (not any(result.get(key) for key in ('runner_error', 'server_error', 'build_error'))
                and sorted(title.partition(' ')[0] for title in result.get('tests', {})) != sorted(ids)):
            result['runner_error'] = 'Probe execution did not match its listed scenarios'
        _show('build-probe', grep, result, min(60, timeout) - max(0, deadline - time.monotonic()))
        return result


def _run(output, tree, serial, grep, rebuild, timeout):
    started = time.monotonic()
    summary = _execute(output, tree, serial, grep, rebuild, started + timeout)
    _show(serial, grep, summary, time.monotonic() - started)
    return summary


def _show(serial, grep, summary, seconds):
    """One line per run and per failure group (locator and message, never test source)."""
    name = f"tests {serial}" + (f" (grep {log.one_line(grep, 60)})" if grep else " (full)")
    for key in ('build_error', 'server_error', 'runner_error'):
        if summary.get(key):
            log.info(f"{name}: {key.replace('_', ' ')} after {seconds:.0f}s: ...{log.one_line(str(summary[key])[-400:], 400)}")
            return
    log.info(f"{name}: {summary['passed']} of {summary['total']} passed in {seconds:.0f}s")
    groups = {}
    for title, test in summary['tests'].items():
        if not test['passed']:
            groups.setdefault(test.get('error'), []).append((title.partition(' ')[0], test))
    ranked = sorted(groups.items(), key=lambda item: -len(item[1]))
    for key, members in ranked[:GROUPS_SHOWN]:
        first = members[0][1]
        point = ' / '.join(filter(None, (first.get('failed_operation', {}).get('group'), operation(first))))
        titles = ', '.join(title for title, _ in members[:8])
        log.info(f"{name}: {len(members)} failing: {titles} | "
            + (log.one_line(point, 170) + ' | ' if point else '') + log.one_line(summary['errors'].get(key, ''), 240))
    if len(ranked) > GROUPS_SHOWN:
        log.info(f"{name}: ...and {len(ranked) - GROUPS_SHOWN} more failure groups")


def _execute(output, tree, serial, grep, rebuild, deadline, order=None, continue_after_failure=False):
    notice = ''
    if rebuild:
        code, text = checks.build(output, timeout=max(1,deadline-time.monotonic()))
        if code:
            return {'passed': 0, 'tests': {}, 'build_error': text}
        notice = checks.page_module_notice(text)
    stated = clock.extract(tree)
    catalog = source_copy.catalog(tree)
    scenarios = {s['id']:s for node in tree.nodes.values() for s in node.scenarios if s.get('id')}
    clicks = contract.clicked_roles(scenarios.values())
    arrivals = arrival_titles(tree)
    areas = sorted({(p['role'], p['name']) for p in catalog.values() if p.get('role') in source_copy.CONTAINERS})
    binding_file = output / '.arcgen/harness/source-bindings.json'
    binding_file.write_text(json.dumps({'scopes': source_copy.browser_bindings(catalog), 'areas': areas,
                                        'arrivals': arrivals,
                                        'states': contract.state_values(tree), 'fragments': contract.repeated_text_fragments(tree),
                                        'recordRegions': contract.record_region_actions(tree), 'scenarios': scenario_checks.from_tree(tree)}))
    with checks.Server(output, f'acceptance-{serial}') as server:
        if not server.start(timeout=max(1,min(30,deadline-time.monotonic()))):
            return {'passed': 0, 'tests': {}, 'server_error': server.log_tail() or 'The application server did not become ready.'}
        env = {'ARC_TEST_URL': server.url, 'ARC_TEST_CLOCK': stated['start'] if stated else '',
               'ARC_SOURCE_BINDINGS': str(binding_file)}
        if order:
            runs = []
            for index, (title, (file, line)) in enumerate(order, 1):
                if time.monotonic() >= deadline:
                    return {'runs': runs, 'runner_error': 'Replay deadline reached before ' + title}
                process = getattr(server, 'process', None)
                if index > 1 and process is not None and (status := process.poll()) is not None:
                    return {'runs': runs, 'server_error':
                            f'Application server exited with status {status} before replay position {index}'}
                # Playwright file filters are regexes. Constrain the location and title independently.
                select = [r'(^|/)' + re.escape(file) + '$:' + str(line), '--grep', re.escape(title)]
                label = f'{serial}-{index}'
                result = _report(output, label, select, server, env, deadline, clicks, scenarios, arrivals)
                if not result.get('runner_error') and list(result['tests']) != [title]:
                    result['runner_error'] = f'Replay expected exactly {title!r}, found {list(result["tests"])}'
                runs.append(result)
                _show(label, title, result, result['seconds'])
                if not completed_report(result) or (not result['passed'] and not continue_after_failure):
                    break
            return {'runs': runs}
        if serial == 'build-probe' and time.monotonic() >= deadline:
            return {'passed': 0, 'total': 0, 'tests': {}, 'runner_error': 'Probe deadline reached after server startup'}
        result = _report(output, serial, ['--grep', grep] if grep else [], server, env, deadline, clicks, scenarios, arrivals)
        if serial == 'build-probe':
            result['_app_origin'] = server.url
        if notice:
            result['page_module_notice'] = notice
        if not grep and not result.get('runner_error'):
            result.update(entry.probe(output, server.url, tree, min(12, deadline - time.monotonic())))
        return result


def replay(output, tree, serial, order, rebuild, timeout, *, continue_after_failure=False):
    """Each position gets a new Playwright context and the same running app. Repetitions are intentional."""
    with on_disk(output, dict(suite(output))):
        return _execute(output, tree, f'replay-{serial}', None, rebuild, time.monotonic() + timeout, order,
                        continue_after_failure=continue_after_failure)


def _report(output, serial, extra, server, env, deadline, clicks=None, scenarios=None, arrivals=None):
    target = output / '.arcgen' / f'acceptance-{serial}.json'
    started = time.monotonic()
    code, text = command(output, extra, target, env, max(1, deadline - started))
    report = _take(target)
    try:
        raw = json.loads(report) if report else {}
    except json.JSONDecodeError as error:
        raw = {'errors': [f'Incomplete Playwright JSON report at character {error.pos}: {error.msg}']}
    result, errors, groups, error_lengths = {}, {}, {}, {}
    incomplete = []
    for spec in specs(raw):
        test = spec['tests'][0]
        last = (test.get('results') or [{}])[-1]
        if last.get('status') not in ('passed', 'failed', 'timedOut'):
            incomplete.append(spec['title'])
        entry = {'passed': last.get('status') == 'passed'}
        notes = [a['description'] for a in test.get('annotations', []) if a.get('type') == 'source-path' and a.get('description')]
        for note in test.get('annotations', []):
            if note.get('type') != 'entry-observation' or spec['title'].partition(' ')[0] not in (arrivals or {}):
                continue
            try:
                data = json.loads(note['description'])
            except (KeyError, TypeError, ValueError):
                continue
            if observation := arrival_note(data):
                notes.append(observation)
                break
        if notes:
            entry['path_notes'] = notes
        if spec.get('file') and spec.get('line'):
            # All generated units live directly in e2e. On macOS the reporter may prefix a symlinked temp path.
            entry['location'] = [Path(spec['file']).name, spec['line']]
        for attachment in last.get('attachments', []):
            if attachment['name'] == 'verified-source':
                entry['verified_source'] = json.loads(base64.b64decode(attachment['body']))
        if not entry['passed']:
            parts = [e.get('message', '') for e in last.get('errors', [])]
            message = '\n'.join(parts)
            for attachment in last.get('attachments', []):
                if attachment['name'] in ('failure-evidence', 'failure-point'):
                    entry.update(json.loads(base64.b64decode(attachment['body'])))
            if clicks and (note := observed_click_role(clicks, spec['title'], entry, message)):
                entry.setdefault('path_notes', []).insert(0, note)
            if scenarios and (note := setup_link_note(scenarios.get(spec['title'].partition(' ')[0]), entry)):
                entry.setdefault('path_notes', []).insert(0, note)
            if scenarios and (note := native_selection_note(scenarios.get(spec['title'].partition(' ')[0]), entry, message)):
                entry.setdefault('path_notes', []).insert(0, note)
            key = groups.setdefault((tuple(map(error_key, parts)), operation(entry)), str(len(groups) + 1))
            if key not in errors and len(parts) > 1:
                error_lengths[key] = list(map(len, parts))
            errors.setdefault(key, message)
            entry.update(error=key, steps=last.get('steps', []))
        result[spec['title']] = entry
    summary = {'passed': sum(t['passed'] for t in result.values()), 'total': len(result),
        'tests': result, 'errors': errors, 'exit': code, 'seconds': round(time.monotonic() - started, 2), 'server_log': server.log_tail() if code else ''}
    if error_lengths:
        summary['error_lengths'] = error_lengths
    generation = output / '.arcgen/acceptance-generation.json'
    authored = json.loads(generation.read_text()) if not extra and generation.exists() else {}
    expected = authored.get('listed')
    if expected is not None and authored.get('scenarios', expected) > expected:
        summary['scenario_coverage'] = {'listed': expected, 'required': authored['scenarios'],
            'unlisted': authored.get('unlisted', [])}
    if raw.get('errors') or code not in (0, 1) or not result:
        summary['runner_error'] = raw.get('errors') or text[-4000:] or f'Runner exited {code} without a complete report'
    elif incomplete:
        summary['runner_error'] = 'Tests did not finish: ' + ', '.join(incomplete[:8])
    elif expected is not None and len(result) != expected:
        summary['runner_error'] = f'Full report contains {len(result)} of {expected} listed tests'
    elif code and (process := getattr(server, 'process', None)) is not None and (status := process.poll()) is not None:
        origin = re.escape(server.url)
        lost = rf'net::ERR_(?:CONNECTION_(?:REFUSED|CLOSED|RESET)|EMPTY_RESPONSE) at {origin}(?:/|$)'
        if any(re.search(lost, message) for message in errors.values()):
            summary['runner_error'] = (f'The application server exited with status {status} during the browser suite. '
                'The browser lost its connection to the app. Inspect the failing action and server log.')
    log.record('acceptance', serial=serial, grep=extra[-1] if '--grep' in extra else None,
        passed=summary['passed'], total=len(result))
    return summary
