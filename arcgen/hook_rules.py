"""Built-in hooks: the loop rules that used to live inline, plus stop gates that check the app before finishing."""

import json
import re

from arcgen import checks, contract, entry, free_scaffold, seeds, shell, wording, web_profile
from arcgen.entry_paths import named_entries
from arcgen.hooks import Effect, Hook

REPAIR_ONLY_TOOLS = ('run_tests', 'dispute_test', 'replay_tests')
AUTO_TEST_STEPS = 10
REPEAT_NOTICES = (3, 5, 8)
FILE_LINES = 400
BUILD_EVERY_WRITES = 8
BUDGET_NOTICE = .75
PAIR_LINES = 30
SEED_LINES = 40
REVIEW_LIMITS = {'feedback_review': 4, 'record_review': 2, 'reentry_review': 1, 'empty_read_review': 1,
                 'opening_review': 1, 'choice_review': 1, 'item_review': 1}


def budget_notice(ctx):
    if not ctx.budget or ctx.spent < BUDGET_NOTICE * ctx.budget:
        return None
    advice = ('Write the features whose pages are still missing before polishing finished ones.' if ctx.phase == 'build'
        else 'Fix the largest failure groups first; finish when the rest cannot pass.')
    return Effect(note=f"About a quarter of this phase's budget is left ({ctx.spent:.2f} of {ctx.budget:.2f} CNY). " + advice)


def shell_policy(ctx, name, args):
    reason = shell.refused(str(args.get('command', '')))
    return Effect(block=reason) if reason else None


def tests_after_build(ctx, name, args):
    return Effect(block='The UI tests run after the build; write the remaining files and use check first.')


def track_build(ctx, name, args, result):
    ctx.memory.pop('built_for_probe_at', None)
    ctx.memory.pop('browsed_at', None)
    if name == 'browse':
        # A journey report is produced only after the production build and server start.
        # Its last browser assertion may fail even though the build succeeded.
        built = str(result).startswith('Fresh database; steps run until the first failure:')
    else:
        # A shell command can alter emitted bundles without changing a source revision.
        # A workspace-only build or a later successful command cannot attest to the root build.
        built = str(result).partition('\n')[0] == 'exit 0' and shell.is_root_build(str(args.get('command', '')))
    if built:
        ctx.memory['built_at'] = ctx.state.revision
        if name == 'browse':
            ctx.memory['browsed_at'] = ctx.state.revision
        elif getattr(ctx.state, '_shell_built_revision', None) == ctx.state.revision:
            ctx.memory['built_for_probe_at'] = ctx.state.revision


def track_full_run(ctx, name, args, result):
    if not args.get('grep'):
        ctx.memory['last_full'] = ctx.step


def repeated_call(ctx, name, args, result):
    """Advisory: identical calls with no source change in between (bookkeeping does not hide a loop)."""
    if name == 'remember':
        return None
    memory = ctx.memory.setdefault('repeated_call', {'key': None, 'repeats': 0})
    key = (name, json.dumps(args, sort_keys=True, ensure_ascii=False), ctx.state.revision)
    memory['repeats'] = memory['repeats'] + 1 if key == memory['key'] else 1
    memory['key'] = key
    if memory['repeats'] not in REPEAT_NOTICES:
        return None
    return Effect(note=f"{name} repeated {memory['repeats']} times with identical arguments and no source change. "
        'Inspect its previous result; choose another diagnostic or fix. Repeat only if new evidence justifies it.')


def file_size(ctx, name, args, result):
    path, seen = str(args.get('path', '')), ctx.memory.setdefault('file_size', set())
    if path in seen or not path.endswith(('.ts', '.tsx')):
        return None
    try:
        lines = len(ctx.state.path(path).read_text().splitlines())
    except (OSError, ValueError):
        return None
    if lines <= FILE_LINES:
        return None
    seen.add(path)
    return Effect(note=f'{path} has {lines} lines. Move parts into components or helper modules before it grows: '
        'a long file is cut off in transit and costs a whole turn.')


def _entry_progress(ctx):
    """One factual note after two due reminders find the whole default entry untouched."""
    if ctx.memory.get('untouched_entry_reported'):
        return ''
    paths = [path for path in free_scaffold.STARTERS if path.startswith('frontend/src/')]
    source_path = getattr(ctx.state, 'path', None)
    try:
        unchanged = bool(paths) and callable(source_path) and all(
            source_path(path).read_bytes() == free_scaffold.STARTERS[path].encode('utf-8') for path in paths)
    except (OSError, ValueError):
        unchanged = False
    previous = ctx.memory.get('untouched_entry_at_reminder', False)
    ctx.memory['untouched_entry_at_reminder'] = unchanged
    if not unchanged or not previous:
        return ''
    ctx.memory['untouched_entry_reported'] = True
    return ('\nEntry files still match the original scaffold:\n' + '\n'.join(paths)
        + '\nAfter fixing build errors, connect one complete source-defined flow from the normal user entry '
        'through its page and data actions, and verify it with browse. Replace default routing/components '
        'if appropriate.')


def build_reminder(ctx):
    if not ctx.state.free:
        return None
    built, revision = ctx.memory.get('built_at', 0), ctx.state.revision
    if revision - max(built, ctx.memory.get('build_reminded_at', 0)) < BUILD_EVERY_WRITES:
        return None
    ctx.memory['build_reminded_at'] = revision
    return Effect(note=f'{revision - built} file writes since your last successful `npm run build`. Build now with '
        'the shell and fix what fails before writing more.' + _entry_progress(ctx))


def auto_test(ctx):
    """Edits without a test run leave the loop blind and save no checkpoint: run the suite for it."""
    if not ctx.state.dirty or ctx.step - ctx.memory.get('last_full', 0) < AUTO_TEST_STEPS or ctx.remaining() <= 120:
        return None
    ctx.memory['last_full'] = ctx.step
    return Effect(note='Automatic full-suite run after your recent edits:\n' + str(ctx.state.dispatch('run_tests', {'automatic': True})))


def placeholders_left(ctx, kind):
    left = ctx.state.placeholders()
    if not left:
        return None
    if kind == 'finish':
        return Effect(block='These files are missing or still placeholders; write them, then finish:\n' + '\n'.join(left))
    return Effect(block='No tool was called. Write the remaining files with write_file:\n' + '\n'.join(left))


def build_passes(ctx, kind):
    state = ctx.state
    ctx.memory['built'] = False
    if not state.free or not (state.output / 'node_modules').is_dir():
        return None
    code, text = checks.build(state.output, timeout=300)
    if code == 0:
        ctx.memory.update(built=True, built_at=state.revision)
        return None
    return Effect(block='`npm run build` fails, so the app cannot deploy. Fix it before finishing:\n' + text[-2500:])


def app_starts(ctx, kind):
    if not ctx.state.free or not ctx.memory.get('built'):
        return None
    smoke = checks.smoke(ctx.state.output, ctx.state.spec, ctx.state.tree)
    if smoke.get('ok') or smoke.get('entry_unavailable'):
        return None
    problems = smoke.get('problems') or [smoke.get('problem', '')]
    return Effect(block='The built app failed its entry check: ' + '; '.join(problems)
        + '\nServer log:\n' + str(smoke.get('log', ''))[-1500:])


def declared_pairs(ctx, kind):
    if not ctx.state.free or ctx.memory.get('ui_review_revision') == ctx.state.revision:
        return None
    report = contract.check(ctx.state.output, ctx.state.spec, ctx.state.tree, review_titles=True)
    if report.get('checker_error'):
        return None
    ctx.memory['ui_review_revision'] = ctx.state.revision
    problems = (report.get('problems') or {}).get('app') or []
    titles = report.get('page_titles') or []
    notes = []
    captions = report.get('readout_captions') or []
    if captions and not ctx.memory.get('captions_reviewed'):
        ctx.memory['captions_reviewed'] = True
        notes.append('Review the visible captions against the cited screenshot:\n' + '\n'.join(captions[:4]))
    if (problems or titles) and not ctx.memory.get('names_reviewed'):
        ctx.memory['names_reviewed'] = True
        notes.append('Static JSX source review across app files, not a browser observation. '
            'Helpers and conditional controls may be unresolved. Follow the requirement\'s declared placement and '
            'use browse to verify the required page, dialog or popover. Keep controls there; do not move '
            'or copy them to the entry page to clear this report.\n'
            + '\n'.join(titles[:5] + problems[:PAIR_LINES]))
    feedback = _feedback_note(ctx, report)
    if feedback:
        notes.append(feedback)
    if notes:
        return Effect(block='\n'.join(notes))


def route_semantics(ctx, kind):
    issues = checks.route_review(ctx.state.output)
    if issues:
        return Effect(block='Check these backend operations against the scenario before finishing. '
            'Keep behavior the source explicitly requires.\n' + '\n'.join(issues[:8]))


def edited_routes(ctx, name, args, result):
    path = str(args.get('path', ''))
    backend = 'backend/src/' in path and path.endswith(('.ts', '.js'))
    schema = path.removeprefix('./') == 'backend/src/db/tables/schema.sql'
    if not (backend or schema) or 'lines written' not in str(result):
        return None
    seen = ctx.memory.setdefault('route_findings', set())
    keys = {}
    findings = checks.route_review(ctx.state.output, ctx.state.tree, edit_keys=keys)
    new = [issue for issue in findings if keys.get(issue, issue) not in seen]
    if new:
        seen.update(keys.get(issue, issue) for issue in new[:4])
        return Effect(note='Review the affected flow while implementing its UI:\n' + '\n'.join(new[:4]))


def _names_state(ctx) -> dict | None:
    """Remember confirmed role/name pairs and return the current source evidence."""
    review = web_profile.feedback(ctx.state.spec)
    if review and 'record_scopes' not in ctx.memory:
        ctx.memory['record_scopes'] = contract.named_record_scopes(ctx.state.tree)
    if review and 'row_actions' not in ctx.memory:
        ctx.memory['row_actions'] = entry.row_actions(ctx.state.tree) if ctx.state.tree else {}
    if review and 'item_actions' not in ctx.memory:
        ctx.memory['item_actions'] = contract.item_actions(ctx.state.tree) if ctx.state.tree else {}
    if review and 'reentries' not in ctx.memory:
        ctx.memory['reentries'] = entry.form_reentries(ctx.state.tree) if ctx.state.tree else {}
    if review and 'openings' not in ctx.memory:
        ctx.memory['openings'] = named_entries(ctx.state.tree) if ctx.state.tree else {}
    report = contract.check(ctx.state.output, ctx.state.spec, ctx.state.tree,
        review_feedback=review and _review_remaining(ctx, 'feedback_review'),
        review_empty_read=review and _review_remaining(ctx, 'empty_read_review'),
        review_choice=review and _review_remaining(ctx, 'choice_review'),
        item_actions=ctx.memory.get('item_actions') if review and _review_remaining(ctx, 'item_review') else None,
        row_actions=ctx.memory.get('row_actions'),
        openings=ctx.memory.get('openings') if review and _review_remaining(ctx, 'opening_review') else None,
        reentries=ctx.memory.get('reentries') if review and _review_remaining(ctx, 'reentry_review') else None,
        record_scopes=ctx.memory['record_scopes'] if review and _review_remaining(ctx, 'record_review') else {})
    ctx.memory['feedback_findings'] = {key: report.get(key) for key in (*REVIEW_LIMITS, 'navigation_review')}
    statuses = report.get('statuses')
    if statuses is None:
        return None
    ctx.memory['names_at'] = ctx.state.revision
    tracked = ctx.memory.get('present_names', set()) | ctx.memory.get('uncertain_names', set())
    ctx.memory['uncertain_names'] = {cid for cid in tracked if statuses.get(cid) == 'unverified'}
    ctx.memory['present_names'] = {cid for cid, status in statuses.items() if status == 'present'}
    return statuses


def names_baseline(ctx):
    if ctx.state.free and 'present_names' not in ctx.memory:
        _names_state(ctx)


def _review_remaining(ctx, key):
    return len(ctx.memory.get(key + '_sent', ())) < REVIEW_LIMITS[key]


def _feedback_note(ctx, report):
    if not web_profile.feedback(ctx.state.spec):
        return ''
    notes = []
    for key, limit in REVIEW_LIMITS.items():
        sent = ctx.memory.setdefault(key + '_sent', set())
        for finding in report.get(key) or []:
            if len(sent) >= limit:
                break
            # Moving an unchanged finding down the file must not spend another slot.
            identity = re.sub(r'^(.+?\.[jt]sx?):\d+(?: and :\d+)?(?= )', r'\1', finding)
            if identity not in sent:
                sent.add(identity)
                notes.append(finding)
        if key == 'feedback_review' and len(sent) < limit and report.get('navigation_review'):
            seen = ctx.memory.setdefault('navigation_sent', set())
            fresh = [row for row in report['navigation_review'] if row['id'] not in seen][:2]
            if fresh:
                ids = tuple(row['id'] for row in fresh)
                seen.update(ids)
                sent.add(ids)
                notes.append(' | '.join(row['note'] for row in fresh)
                    + '. If waiting for a GET, check the next link while holding it. Keep already permitted '
                    'navigation usable while unrelated content loads. Wait for access and identity before '
                    'exposing restricted destinations.')
    return '\n'.join(notes)


def dialog_feedback(ctx):
    # The existing baseline and post-edit JSX scans supply the lines. Deliver them before the
    # next request, including the first repair request after an interrupted build.
    note = _feedback_note(ctx, ctx.memory.get('feedback_findings') or {})
    if note:
        return Effect(note=note)


def inherited_runtime_names(ctx):
    if not ctx.memory.get('runtime_names_checked'):
        ctx.memory['runtime_names_checked'] = True
        if note := checks.runtime_names(ctx.state.output):
            return Effect(note=note)


def inherited_listeners(ctx):
    if ctx.memory.pop('review_inherited_listeners', False):
        if note := ctx.state.inherited_listener_note():
            return Effect(note=note)


def check_runtime_names_at_stop(ctx, kind):
    if note := checks.runtime_names(ctx.state.output):
        return Effect(block=note)


def kept_names(ctx):
    """Compare the app before and after the edit against the active source requirements."""
    state = ctx.state
    if not state.free or 'present_names' not in ctx.memory or ctx.memory.get('names_at') == state.revision:
        return None
    before = ctx.memory['present_names']
    uncertain = ctx.memory.get('uncertain_names', set())
    statuses = _names_state(ctx) or {}
    changed = {cid for cid in before | uncertain if statuses.get(cid) in {'missing', 'wrong_role'}}
    changed.update(cid for cid in before if statuses.get(cid) == 'unverified')
    lost = sorted(changed,
                  key=lambda cid: (statuses[cid] == 'unverified', cid))
    if not lost:
        return None
    pairs = contract.index(state.tree)
    lines = [f'- {statuses[cid]}: {json.dumps(pairs[cid]["name"], ensure_ascii=False)} (role={pairs[cid]["role"]}), '
        f'{pairs[cid]["requirement"]}: "...{contract.declared_in(state.tree, pairs[cid])}..."'
        for cid in lost[:PAIR_LINES] if cid in pairs]
    return Effect(note='Previously confirmed controls changed after your edits:\n' + '\n'.join(lines)
        + '\nRestore missing controls and incorrect roles in their required scope. For unverified controls, '
        'check the rendered role and name. If your test uses a conflicting spelling, dispute it instead of renaming the control.')


def source_coverage(ctx, kind):
    """Check required seed identities and observed JSX casing. Runtime text need not occur in source."""
    state = ctx.state
    if not state.free:
        return None
    records = seeds.missing(state.output, state.tree)
    capitals = wording.shouted(state.output, state.tree)
    if not records and not capitals:
        return None
    parts = []
    if records:
        parts.append(f'{len(records)} records the scenarios\' seed prerequisites name appear in no backend file, so '
            'tests that sign in with them or look them up fail. Seed them (seed.json):\n' + '\n'.join(records[:SEED_LINES]))
    if capitals:
        parts.append('This markup text is in capitals the source does not use; tests look for the source\'s spelling. '
            'Write the source\'s case and show capitals with CSS uppercase:\n' + '\n'.join(capitals))
    return Effect(block='\n\n'.join(parts) + '\nCheck these findings against the requirements before finishing.')


def describe_without_acting(ctx, kind):
    """A reply that only describes a fix ended Lite run 3's loop with no edit."""
    if kind != 'reply' or ctx.state.passed():
        return None
    return Effect(block='No tool was called. Apply the fix you described with edit_file now, then run_tests. Call '
        'finish only when you are done.')


def failures_remain(ctx, kind):
    state = ctx.state
    if kind != 'finish' or state.passed() or not ctx.budget or ctx.spent > ctx.budget / 2:
        return None
    if state.latest.get('entry_problems'):
        return Effect(block='Repair the shared home-page entry before finishing:\n'
            + '\n'.join(state.latest['entry_problems'][:3]))
    failing = [name for name, test in state.latest.get('tests', {}).items()
        if not test.get('passed') and not state.is_disputed(name)]
    if not failing:
        return None
    return Effect(block=f'{len(failing)} tests still fail and more than half of the repair budget is left. Keep '
        'repairing, largest failure group first, or call finish again with the reason the rest cannot pass.')


def default_hooks(spec=None) -> list[Hook]:
    build, repair = ('build',), ('repair',)
    hooks = [
        Hook('before_model', 'budget_notice', budget_notice, limit=1),
        Hook('before_model', 'names_baseline', names_baseline),
        Hook('before_model', 'dialog_feedback', dialog_feedback, limit=sum(REVIEW_LIMITS.values())),
        Hook('before_model', 'inherited_runtime_names', inherited_runtime_names, phases=repair),
        Hook('before_model', 'inherited_listeners', inherited_listeners, phases=repair),
        Hook('before_tool', 'shell_policy', shell_policy, tools=('shell',), gate=True),
        Hook('before_tool', 'tests_after_build', tests_after_build, tools=REPAIR_ONLY_TOOLS, phases=build),
        Hook('after_tool', 'track_build', track_build, tools=('shell', 'browse')),
        Hook('after_tool', 'track_full_run', track_full_run, tools=('run_tests',), phases=repair),
        Hook('after_tool', 'repeated_call', repeated_call),
        Hook('after_tool', 'file_size', file_size, tools=('write_file', 'edit_file')),
        Hook('after_tool', 'edited_routes', edited_routes, tools=('write_file', 'edit_file')),
        Hook('turn_end', 'kept_names', kept_names),
        Hook('turn_end', 'build_reminder', build_reminder, phases=build),
        Hook('turn_end', 'auto_test', auto_test, phases=repair),
        Hook('before_stop', 'placeholders_left', placeholders_left, limit=3),
        Hook('before_stop', 'build_passes', build_passes, phases=build, limit=2),
        Hook('before_stop', 'check_runtime_names_at_stop', check_runtime_names_at_stop, limit=1),
        Hook('before_stop', 'app_starts', app_starts, phases=build, limit=2),
        Hook('before_stop', 'declared_pairs', declared_pairs, limit=2),
        Hook('before_stop', 'route_semantics', route_semantics, limit=1),
        Hook('before_stop', 'source_coverage', source_coverage, phases=build, limit=1),
        Hook('before_stop', 'describe_without_acting', describe_without_acting, phases=repair, limit=2),
        Hook('before_stop', 'failures_remain', failures_remain, phases=repair, limit=1),
    ]
    return hooks if web_profile.feedback(spec) else [hook for hook in hooks if hook.name not in web_profile.OPTIONAL_HOOKS]
