"""Small append-only function-calling loop, gated by business-flow tests and proportional budgets."""

import json
import time
from concurrent.futures import wait

from arcgen import acceptance, build_context, build_probe, codegen, config, entry, files, hook_rules, llm, log, repair_runtime, request_window, requirements, shortcuts, web_profile
from arcgen.agent_context import prune
from arcgen.agent_tools import Tools, schema
from arcgen.agent_turns import TurnRunner
from arcgen.hooks import Context, Hooks


def cost(usage):
    discount = 1 - config.CACHED_INPUT_FRACTION
    return 2 * (usage['prompt_tokens'] - discount * usage['cached_prompt_tokens'] + 4 * usage['completion_tokens']) / 1_000_000


REPAIR_RULES = """Repair the whole app using tools. Compiler-owned files are immutable. Use the local acceptance report: it includes each failure's error, source step and page state. Make the app
match the source requirements, not a guess about a test's code. Prefer edit_file over
write_file. Start with the shared prerequisite of the largest failure group. Request independent reads together.
After a narrow edit, use grep for a representative failing scenario when its outcome determines your next edit.
If a flow passes alone but fails in the full suite, call replay_tests(first, second) with the preceding
scenario that uses the same records and the failing scenario. To inspect repeated setup, pass the same ID twice.
If the preceding scenario failed after a write, use continue_after_failure=true to observe its remaining
effects in the second scenario. A failed first scenario does not establish the second scenario's prerequisites.
Compare the first failing action against the source's ownership, uniqueness and persistence rules.
For conflicting feedback assertions, read the scenario evidence and compare the active inputs with the
original source step. Render the applicable message for each condition. Dispute a contradictory assertion
with its source condition rather than displaying an extra message to satisfy it.
Check each collection in its own view. Dispute a test that requires an earlier view's contents after leaving it
when the source explicitly separates those views.
Replaying a creation can invalidate its original Given. Check that precondition before editing the app.
Run a full checkpoint after a related group of fixes.
Use run_tests without grep for a full-suite checkpoint; subset runs do not establish a new best version.
Preserve controls in each source-defined region. Resolve a duplicate by inspecting its actual owner.
Static checker warnings can be false positives; prioritize actual business-flow failures. Never use hidden
test data or invent cross-module DOM/events. Dispute only when quoting a clear contradiction in the source.
Original screenshot facts are readable in .arcgen/vision.json. Check them before changing a control's type
to satisfy a test's assumption. They are source evidence, not observations of the generated app.
Use remember to retain cross-file decisions, failed approaches and next steps across context compaction.
Stop as soon as all non-disputed tests pass and required files are implemented; finish with any remaining blockers. No shell is available."""
# Single-agent mode: one session writes every module file, then tests and repairs them (cirno's design: no
# cross-module seams, and a broken stream loses one short turn instead of a whole module).
SOLO = ('You are the only engineer on this full-stack TypeScript web application: you write every module file, '
    'so keep pages, routes and shared state consistent with each other.\n\n'
    + codegen.CONVENTIONS.split('\n\n', 1)[1].removesuffix(files.FORMAT))
BUILD_RULES = """The compiler-owned API is described above: start writing in your first turn, and read a
compiler file only when you need an exact signature it does not give.
Build the whole application with tools, one module at a time in the order of the file ownership list
(the shared Layout and the entry page come first): finish a module's backend route, pages and components
before starting the next. The tests drive pages, so a route whose page is still a placeholder passes nothing.
Write each listed file with write_file, one or two files per turn, and keep
each file under about 400 lines (move parts into helper components under that module's components folder).
The work orders come from a split into modules; you own all of them. A widget and the page hosting it never
render the same rows, regions or controls twice: when a widget's requirement concerns items its host already
lists, extend the host's single list instead (two copies fail every strict locator).
The UI tests run automatically once every file is written, so do not call run_tests while building. Call
check after a connected group of backend routes and pages is ready, and before finish. Fix real parse/type
errors as you go; its unfinished_files list distinguishes unimplemented features from broken completed ones.
Use remember to keep cross-file decisions, unsuccessful approaches and next steps current. These notes
survive context compaction; file state and test evidence are tracked automatically."""
# Without a spec (ARC_SPEC=0) the session designs the data, owns every app file and has a shell, as cirno's does.
SHELL_RULES = """Shell (the shell tool): a fresh bash with pipefail in the app root on every call.
- Read the exit code it reports and the error before moving on; never continue past a failed build.
- `npm run build` builds both apps (the backend build tolerates type errors; check reports them). Query the API on a
  server started in the same command; its processes stop when the command returns:
  `rm -f .scratch/check.db; PORT=4100 DATABASE_URL=.scratch/check.db node backend/dist/server.js & sleep 2; curl -s localhost:4100/api/...`
  Removing the database first gives fresh seed data. Never run watchers or dev servers (npm run dev, vite, --watch).
- Create and change source files with write_file or edit_file, not redirection, heredocs or sed: they normalise forms
  and imports and report parse errors at once. A file a command changes gets the same checks afterwards.
- Run one heavy command at a time. Work within the generated app. Use only the installed dependencies,
  local app server and supplied inputs. Keep shell commands out of .arcgen and of platform or evaluator
  files. Compiler-owned files are restored if changed."""
SOLO_FREE_PREFIX = ('You are the only engineer on this full-stack TypeScript web application: you design its data, write '
    'every file and run it yourself.\n\n' + codegen.FREE_COMPILER + '\n\n' + SHELL_RULES + '\n\n')
SOLO_FREE = SOLO_FREE_PREFIX + codegen.FREE_RULES
FREE_BUILD_RULES = """Build the complete application from the supplied requirements. Use file tools only on this application's files.
Use the shell for local build and smoke checks. Use only the assigned requirements and references as task data.
1. Read only the compiler files whose exact signatures you need; the scaffold is described above.
2. Design schema.sql and seed startup records in seed.json. Create UI prerequisites through the stated actions.
   Apply each uniqueness rule at its specified scope. An account-owned list can reference a shared entity.
   For colliding fields show the specified error. Show validation in the edited section unless directed elsewhere.
   On rejection, preserve stored data and retain or clear each field as specified. Update reading views on the stated trigger.
   If the user reopens the editor from the detail view, return there. Mount saved collections wherever selected, including after reload.
3. Write the shared Layout and the entry page first, then one feature at a time: its backend routes (registered in
   register.ts), its pages (routes in App.tsx) and components. The tests drive pages, so a backend route whose page
   is missing passes nothing.
4. After each feature, build with the shell and fix what fails; curl the APIs you are unsure of. Walk the flows you
   are unsure of with browse, from / by clicking, with the source's exact roles and names: it sees the page as the
   tests do. Do not walk every scenario; the UI tests cover them after you finish.
5. Call check before finish to compare the pages with the declared roles and names. The UI tests run
   automatically after you finish; they stay hidden.
Write files with write_file or edit_file (they normalise forms and imports), one or two files per turn, each under
about 400 lines. Request independent reads together. A small page and its already-planned route registration
can share a turn. Use remember to keep cross-file decisions and next steps; notes survive context compaction."""
FREE_BUILD_STEPS = 250
# One file plus high-effort reasoning; larger turns outlast the proxy's stream limit.
TURN_MAX_TOKENS = 12000
# A stalled stream is abandoned after this many silent seconds and retried (full prestashop a6f40fcfa311 waited
# 894 s for one build turn); history is pruned only past BUILD_PRUNE_TOKENS, since the first prompt is already
# about 150K tokens and every prune breaks the prompt cache and makes the model re-read what it wrote.
TURN_IDLE_SECONDS = 240
BUILD_PRUNE_TOKENS = 400000
REPAIR_PRUNE_TOKENS = 120000
# Writing stops only this close to the safety ceiling: the initial suite and the final build need the time.
BUILD_RESERVE_SECONDS = 1800
REPAIR_RESERVE_SECONDS = 60
REPAIR_EXTENSION_STEPS = 25
MAX_REPAIR_EXTENSIONS = 2


def free_system(runtime=None):
    if runtime is not None:
        guidance = codegen.FREE_RULES if web_profile.guidance({'free': True}) else web_profile.CORE_RULES
        return runtime.instructions() + '\n\n' + SHELL_RULES + '\n\n' + guidance
    if web_profile.guidance({'free': True}):
        return SOLO_FREE
    return SOLO_FREE_PREFIX + web_profile.CORE_RULES


def free_build_rules():
    if web_profile.early_probe({'free': True}):
        return FREE_BUILD_RULES + ('\nThis experimental profile may supply one bounded source-scenario '
            'diagnostic during build. It does not replace the complete suite after finish. '
            'Compare any feedback with the original source; continue implementing all requirements.')
    if web_profile.guidance({'free': True}):
        return FREE_BUILD_RULES
    before, rest = FREE_BUILD_RULES.split('\n2. ', 1)
    _, after = rest.split('\n3. ', 1)
    return before + '\n' + web_profile.CORE_DATA_PLAN + '3. ' + after


def _size_allowance(scenarios, small, regular):
    """Use the small-task rate through 40 scenarios and reach the regular rate at 64."""
    if scenarios >= 64:
        return regular
    small = min(small, regular)
    fraction = max(0, scenarios - config.SMALL_TASK_SCENARIOS) / (64 - config.SMALL_TASK_SCENARIOS)
    return small + fraction * (regular - small)


def build_budget(scenarios):
    regular = min(.07 * scenarios, max(.50, .05 * scenarios))
    return _size_allowance(scenarios, .02 + .035 * scenarios, regular)


def repair_budget(scenarios, initial, prior_cny):
    # Unlisted scenarios remain unresolved. A broken runner cannot establish passes.
    infrastructure = any(initial.get(k) for k in ('build_error', 'server_error', 'runner_error'))
    passed = 0 if infrastructure else initial.get('passed', 0)
    unresolved = max(0, scenarios - passed)
    target = .04 * scenarios + _size_allowance(scenarios, .12, .90)
    cap = _size_allowance(scenarios, .01 + .025 * scenarios, min(.06 * scenarios, max(.45, .035 * scenarios)))
    reserve = _size_allowance(scenarios, .04 + .008 * scenarios, .60)
    # On larger apps, a completed run reserves funds for observed failures
    # independently of the build and test authors' cost.
    measured_failures = initial['total'] - passed if acceptance.completed_report(initial) else 0
    per_failure = .07
    minimum = reserve + _size_allowance(scenarios, 0, per_failure * measured_failures)
    allowance = min(cap, reserve + per_failure * unresolved, max(minimum, target - prior_cny))
    return allowance, target


def repair_rules(spec):
    if spec.get('free'):
        return REPAIR_RULES.replace('No shell is available.', 'Use shell for builds and API checks, and browse to '
            'replay a failing flow step by step and see the page; the UI tests stay hidden.')
    return REPAIR_RULES


def _inline(state, digest):
    """A test digest goes inline (paging a spilled first message cost Lite prestashop 15 steps)."""
    from arcgen.agent_tools import DIGEST_CHARS
    return digest if isinstance(digest, str) and len(digest) <= DIGEST_CHARS else state.spill(digest)


def _spent(start, assumed=0):
    used = {k:llm.thread_usage()[k]-v for k,v in start.items()}
    used['cached_prompt_tokens'] += assumed
    return used


def _prefix_estimate(completed, last_prompt, pruned):
    if (not config.ASSUME_PREFIX_CACHE or pruned or completed.get('history_changed')
            or completed.get('cached_prompt_tokens') is not None):
        return 0
    # Do not apply the successful request's prefix assumption to failed attempts.
    return max(0, min(completed.get('prompt_tokens') or 0, last_prompt))


def _phase_time(phase, state, used, started):
    """Non-overlapping wall time in the foreground session. Background test writers have their own usage."""
    elapsed = time.monotonic() - started
    first, stream = used.get('first_token_seconds', 0), used.get('stream_seconds', 0)
    buckets = {'first_token': first, 'stream': stream,
        'other_requests': max(0, used.get('seconds', 0) - first - stream),
        'rate_limit_and_backoff': used.get('provider_wait_seconds', 0),
        'full_tests': state.test_seconds['full'], 'selected_tests': state.test_seconds['selected'],
        'other_tools': sum(state.tool_seconds.values())}
    buckets['other'] = max(0, elapsed - sum(buckets.values()))
    seconds = {name: round(value, 2) for name, value in buckets.items()}
    log.info(f"{phase} wall time {elapsed:.0f}s: " + ", ".join(f"{k} {v:.0f}s" for k, v in seconds.items())
        + f"; {state.reused_suites} repeated full suites reused")
    return {'wall_seconds': round(elapsed, 2), 'seconds_by_activity': seconds,
        'other_tools_by_name_seconds': {k: round(v, 2) for k, v in state.tool_seconds.items()},
        'full_suites_reused': state.reused_suites}


def _note(messages, notes):
    if notes:
        messages.append({'role':'user', 'content':'\n'.join(notes)})


def _repair_resource_note(seconds, cny, previous):
    status = {'request_window_seconds': round(max(0, seconds), 1),
              'estimated_budget_remaining_cny': round(max(0, cny), 4)}
    if previous is not None:
        status['previous_request_active_seconds'] = round(max(0, previous), 1)
    return ('Resources before this repair request (time excludes the finalization reserve; '
        'previous request time includes retries/waits but excludes confirmed local offline time; '
        'cost is the local estimate, not account balance): ' + json.dumps(status, separators=(',', ':')))


def _agent_choice(messages, label, spec, cap, remaining, turns, keep_reasoning):
    # After a broken stream spend the next reply on the requested small tool call.
    keep_reasoning = keep_reasoning and not turns.reasoning_rejected
    completed = {}
    options = dict(slow_retries=0, effort=config.AGENT_REASONING, thinking=turns.cut_offs == 0,
                   completed_usage=completed)
    tools = schema(spec, building=turns.building)
    def idle_timeout():
        seconds = remaining()
        if seconds <= 0:
            raise request_window.Closed()
        return min(seconds, TURN_IDLE_SECONDS, max(1, seconds - 10))

    with request_window.scope(remaining):
        try:
            choice = llm._complete(messages, label, False, cap, tools, timeout=idle_timeout, **options)
        except llm.ReasoningRejected:
            keep_reasoning = False
            turns.reasoning_rejected = True
            turns.prefix_changed |= any('reasoning_content' in message for message in messages)
            for message in messages:
                message.pop('reasoning_content', None)
            choice = llm._complete(messages, label + ':without-reasoning', False, cap, tools,
                timeout=idle_timeout, **options)
    if turns.prefix_changed:
        completed['history_changed'] = True
        turns.prefix_changed = False
    return choice, keep_reasoning, completed


def _test_pending(state):
    if state.needs_full_test():
        try:
            state.run_tests()
        except Exception:
            state.restore()
            raise


def run(output, spec, tree, initial, evidence, remaining, session=None, prior_cny=0, *, runtime=None):
    if runtime is not None and (session is not None or not spec.get('free')):
        raise ValueError('Historical runtime requires a fresh free-mode repair session')
    state = Tools(output, spec, tree, initial, remaining, starter_decision=(session or {}).get('starter_decision'),
                  **({'runtime': runtime} if runtime is not None else {}))
    scenarios = sum(len(n.scenarios) for n in tree.nodes.values())
    # Steps are cheap once the history is cached; the budget is the real limit
    # (Lite prestashop 537fd0a88308 hit 84 steps with half its budget left).
    budget, target = repair_budget(scenarios, initial, prior_cny)
    max_steps = min(150, 30 + 3 * scenarios)
    hooks = Hooks(hook_rules.default_hooks(spec), Context(state, 'repair', remaining, budget))
    turns = TurnRunner(state, hooks=hooks)
    def repair_remaining():
        return remaining() - REPAIR_RESERVE_SECONDS

    started, usage, step, last_prune, last_prompt = time.monotonic(), llm.thread_usage(), 0, -20, 0
    assumed = 0  # prefix-cache tokens the provider did not report (ARC_ASSUME_PREFIX_CACHE, local only)
    failures, findings = _inline(state, state.digest(initial)), state.spill(evidence)
    handoff = 'new_session'
    if session and session.get('messages'):
        # Single-agent mode: the session that wrote the app repairs it, keeping everything it learnt.
        messages = session['messages']
        horizon = max_steps + MAX_REPAIR_EXTENSIONS * REPAIR_EXTENSION_STEPS if session.get('warm_build_prefix') else 0
        handoff = 'compacted' if prune(messages, state, warm_horizon=horizon) else 'preserved'
        phase_instructions = 'The build phase is over; continue with whole-app repair. ' + repair_rules(spec)
        handoff_message = {'role':'user', 'content':phase_instructions
            + '\nBuild stop reason: ' + str(session.get('reason', 'unknown'))
            + '\nMissing required files or remaining scaffold placeholders:\n' + ('\n'.join(state.placeholders()) or '(none)')
            + '\nInitial failures:\n' + failures + '\nChecks and browser evidence:\n' + findings}
        messages.append(handoff_message)
        state.phase_context = (phase_instructions, handoff_message)
    else:
        rules = ((free_system(runtime) if runtime is not None else free_system()) + '\n\n' if spec.get('free') else
            codegen.CONVENTIONS.removesuffix(files.FORMAT) + '\nGlobal spec:\n' + json.dumps(spec) + '\n')
        # Retained runtimes may predate today's helper API. Their app files stay unchanged.
        review = entry.instructions(tree) + build_context.revision_context(tree, snapshot_helper=runtime is None)
        review += shortcuts.context(tree)
        if spec.get('free'):
            hooks.context.memory['review_inherited_listeners'] = True
            review += build_context.clipboard_context(tree, repair=True)
        messages = [{'role':'system', 'content':rules + repair_rules(spec)}, {'role':'user', 'content':'Source requirements:\n' + requirements.prompt(tree)
            + ('\n\nImplementation review suggestions (source takes precedence)' + review if review else '')
            + '\nEditable files (paths from the app root):\n' + '\n'.join(sorted(state.snapshot()))
            + '\nMissing required files or remaining scaffold placeholders:\n' + ('\n'.join(state.placeholders()) or '(none)')
            + '\nInitial failures:\n' + failures + '\nChecks and browser evidence:\n' + findings}]
    last_prune = 0 if session and session.get('messages') else last_prune
    log.info(f"repair started: tests {initial.get('passed', 0)} of {initial.get('total', 0)} pass, budget {budget:.2f} CNY, "
        f"{prior_cny:.2f} CNY estimated before repair, baseline task target {target:.2f} CNY, {max_steps} steps before review, "
        + ('continuing the build session' if session and session.get('messages') else 'new session')
        + f'; web profile {web_profile.name(spec)}')
    reason = 'step_limit'
    keep_reasoning = session.get('keep_reasoning', True) if session else True
    best_seen, last_gain, extensions = state.best_score, None, 0
    stall_checked_revision = None
    reviewed = None
    previous_request_seconds = None
    while True:
        used = _spent(usage, assumed)
        hooks.context.step, hooks.context.spent = step + 1, cost(used)
        review_stall = (state.stalled >= 3 and not state.placeholders()
                and state.revision != stall_checked_revision and repair_remaining() > 0
                and cost(used) < budget - .008)
        if (state.needs_full_test() and (step == max_steps or review_stall)
                and reviewed != (state.revision, state.serial)):
            # A just-written version can improve after earlier versions stalled.
            # Move its pending final check before the stop decision and expose
            # that evidence if repair continues. Retry infrastructure only through
            # ordinary tools/new edits, not automatically on every model turn.
            revision, serial = state.revision, state.serial
            try:
                checked = state.run_tests()
            except repair_runtime.IntegrityError:
                raise
            except Exception as error:
                # A test-runner failure is not evidence against the current edit.
                # run_tests invalidated its full verification before executing.
                checked = 'Full check did not complete: ' + str(error)[:1000]
                log.record('repair_review_failed', error=str(error)[:1000])
            if state.serial != serial:
                hooks.context.memory['last_full'] = step
                reviewed = revision, state.serial
            stall_checked_revision = state.revision
            if checked is not None:
                _note(messages, ['Full check before deciding whether repair can continue:\n' + _inline(state, checked)])
        complete = state.completion_reason()
        if state.finished and not complete:
            block = hooks.before_stop('finish')
            if block:
                state.finished = False
                _note(messages, [block])
        # Unwritten starters mean the app is unfinished, not that fixes stopped working (full 12306 2644969590b7).
        stalled = (state.stalled >= 3 and not state.placeholders() and not state.needs_full_test()
            and state.full_revision == state.revision and acceptance.completed_report(state.latest))
        reason = complete or ('stalled' if stalled else
            'finished' if state.finished else 'deadline' if repair_remaining() <= 0 else
            'budget' if cost(used) >= budget - .008 else '')
        if reason:
            break
        if state.best_score > best_seen:
            best_seen, last_gain = state.best_score, step
        if step == max_steps:
            if extensions == MAX_REPAIR_EXTENSIONS or last_gain is None or step - last_gain >= REPAIR_EXTENSION_STEPS:
                reason = 'step_limit'
                break
            extensions += 1
            max_steps += REPAIR_EXTENSION_STEPS
            log.info(f"repair extended to {max_steps} steps: full-suite best reached {best_seen} at step {last_gain}")
        step += 1
        pruned = False
        if last_prompt > REPAIR_PRUNE_TOKENS and step - last_prune >= 20:
            pruned = prune(messages, state)
            if pruned:
                last_prompt = 0  # Keep invalidation even if this request never completes.
            last_prune = step
        notes = hooks.before_model()
        notes.append(_repair_resource_note(repair_remaining(), budget - cost(_spent(usage, assumed)),
                                           previous_request_seconds))
        _note(messages, notes)
        try:
            cap = min(TURN_MAX_TOKENS, max(512, int((budget-cost(used)) / .000008)))
            request_started, offline_started = time.monotonic(), llm.network.seconds()
            try:
                choice, keep_reasoning, completed = _agent_choice(messages, f'agent:{step}', spec, cap, repair_remaining, turns, keep_reasoning)
            finally:
                previous_request_seconds = max(0, time.monotonic() - request_started
                    - (llm.network.seconds() - offline_started))
            turns.cut_offs = 0
            assumed += _prefix_estimate(completed, last_prompt, pruned)
            last_prompt = completed.get('prompt_tokens') or 0
            status, _ = turns.apply(choice, messages, keep_reasoning, step)
            turns.progress(step, (time.monotonic() - started) / 60, _spent(usage, assumed), cost(_spent(usage, assumed)), budget)
            if status in ('output_limit', 'repeated_observation', 'invalid_tool_calls'):
                reason = status
                break
            if status == 'empty':
                block = hooks.before_stop('reply')
                if block:
                    _note(messages, [block])
                    continue
                reason = 'model_finished'
                break
        except llm.ContextOverflow as error:
            if turns.recover_context(messages):
                last_prompt, last_prune = 0, step
                continue
            reason = 'context_limit'
            log.record('agent_stopped', reason=reason, error=str(error))
            break
        except request_window.Closed as error:
            reason = 'deadline'
            log.record('agent_stopped', reason=reason, error=str(error))
            break
        except (llm.CapacityError, llm.StreamInterrupted) as error:
            log.record('agent_cut_off', step=step, error=str(error)[:300])
            action = turns.recover_cut_off(messages, step, repair_remaining())
            if action == 'retry':
                continue
            reason = 'deadline' if action == 'deadline' else 'model_error'
            log.record('agent_stopped', reason=reason, error=str(error))
            break
        except repair_runtime.IntegrityError:
            raise  # A contaminated cold-repair measurement must not run pending tests or freeze.
        except Exception as error:
            reason = 'tools_unsupported' if isinstance(error,llm.ToolsUnsupported) else 'model_error'
            log.record('agent_stopped', reason=reason, error=str(error))
            break
    reason = reason or 'step_limit'
    # Prefer a verified checkpoint; without one, keep the current app explicitly unverified.
    if reviewed != (state.revision, state.serial):
        _test_pending(state)
    restored = (state.needs_full_test() or state.latest.get('passed', 0) < state.best_score
        or not acceptance.completed_report(state.latest))
    if (state.delivery_regressed(state.latest) or
            state.unverified_tie(state.latest) and state.source_state() != state.best_source):
        restored = True
    restored = state.restore() if restored else False
    # The pending run may already have restored the checkpoint. Recheck those
    # bytes without manufacturing another source revision for an identical restore.
    if restored or (state.needs_full_test() and state.checkpoint_unchanged()
                    and reviewed != (state.revision, state.serial)):
        state.run_tests()
    test_evidence = state.test_evidence()
    final_tests = test_evidence['final']
    final_completion = state.completion_reason() if final_tests['status'] == 'verified' else ''
    if final_completion:
        reason = final_completion
    elif reason in ('passed', 'disputes_remaining', 'entry_unverified', 'coverage_incomplete'):
        reason = 'verification_failed'
    unfinished = state.placeholders()
    if unfinished and reason in ('finished', 'model_finished', 'verification_failed'):
        reason = 'delivery_incomplete'
    used = {k:llm.thread_usage()[k]-v for k,v in usage.items()}
    timing = _phase_time('repair', state, used, started)
    measured = (f"{final_tests['passed']} of {final_tests['total']}"
                if final_tests['status'] == 'verified' else 'unverified (' + final_tests['reason'] + ')')
    log.info(f"repair ended: {reason} after {step} steps, {time.monotonic() - started:.0f}s; tests "
        f"{initial.get('passed', 0)} -> {measured}"
        f"{', best version restored' if restored else ''}; {cost(_spent(usage, assumed)):.2f} of {budget:.2f} CNY; hooks {hooks.counts}")
    report = {'reason':reason, 'web_profile':web_profile.name(spec), 'steps':step, 'step_extensions':extensions, 'tool_calls':state.calls, 'timing':timing, 'usage':used,
        'assumed_cached_tokens':assumed, 'estimated_cny':cost(_spent(usage, assumed)), 'build_handoff':handoff,
        'budget_cny':budget, 'task_target_cny':target, 'pre_repair_estimated_cny':prior_cny,
        'before':initial.get('passed',0), 'after':final_tests['passed'], 'total':final_tests['total'],
        'self_test':test_evidence, 'disputes':state.disputed,
        'active_disputes':[name for name in state.disputed if state.is_disputed(name)], 'restored':restored,
        **({'unfinished_files': unfinished} if unfinished else {}),
        **({'restore_error':state.restore_error} if state.restore_error else {}),
        'reverts':state.reverts, 'compactions':state.compactions, 'truncation_recoveries':turns.recoveries, 'repeat_reminders':turns.reminders,
        'context_recoveries':turns.context_recoveries, 'hooks':hooks.counts,
        'tool_envelope_recoveries':turns.envelope_recoveries,
        'history':state.history, 'seconds':round(time.monotonic()-started,1)}
    if state.latest.get('entry_unavailable'):
        report['entry_unavailable'] = state.latest['entry_unavailable']
    if state.latest.get('scenario_coverage'):
        report['scenario_coverage'] = state.latest['scenario_coverage']
    (output / '.arcgen/agent.json').write_text(json.dumps(report, indent=2))
    return report


def build(output, spec, tree, descriptions, remaining, test_generation=None, capture_probe=None):
    """Single-agent mode: one session writes every module file from the work orders; run() continues it."""
    state = Tools(output, spec, tree, {'passed':0, 'total':0, 'tests':{}}, remaining)
    scenarios = sum(len(n.scenarios) for n in tree.nodes.values())
    targets = state.placeholders()
    budget = build_budget(scenarios)
    hooks = Hooks(hook_rules.default_hooks(spec), Context(state, 'build', remaining, budget))
    turns = TurnRunner(state, building=True, hooks=hooks)
    early = build_probe.Probe(test_generation, capture_probe) if web_profile.early_probe(spec) else None

    def build_remaining():
        return remaining() - BUILD_RESERVE_SECONDS

    if spec.get('free'):
        max_steps = FREE_BUILD_STEPS
        messages = [{'role':'system', 'content':free_system() + '\n\n' + free_build_rules()},
            {'role':'user', 'content':build_context.render_free(tree, descriptions)}]
    else:
        max_steps = 3 * len(targets) + 20
        messages = [{'role':'system', 'content':SOLO + '\nGlobal spec:\n' + json.dumps(spec) + '\n' + BUILD_RULES},
            {'role':'user', 'content':build_context.render(spec, tree, descriptions)}]
    prompt_chars = sum(len(message['content']) for message in messages)
    log.info(f"build started: {len(targets)} starter files, {scenarios} scenarios, budget {budget:.2f} CNY, "
        f"{max_steps} steps at most, first prompt {prompt_chars} characters, reasoning {config.AGENT_REASONING}; "
        f"web profile {web_profile.name(spec)}")
    started, usage, keep_reasoning, last_prune, last_prompt = time.monotonic(), llm.thread_usage(), True, -20, 0
    assumed = 0
    reason, step = 'step_limit', 0
    probed_after_writers = False
    warm_build_prefix = False
    for step in range(1, max_steps + 1):
        hooks.context.step, hooks.context.spent = step, cost(_spent(usage, assumed))
        if state.finished:  # stop gates: placeholders, a failing build, an app that does not start, missing pairs
            block = hooks.before_stop('finish')
            if not block:
                reason, step = 'finished', step - 1
                break
            state.finished = False
            _note(messages, [block])
        if build_remaining() <= 0 or hooks.context.spent >= budget:
            reason, step = ('deadline' if build_remaining() <= 0 else 'budget'), step - 1
            break
        pruned = False
        if last_prompt > BUILD_PRUNE_TOKENS and step - last_prune >= 20:
            pruned = prune(messages, state)
            if pruned:
                last_prompt = 0
            last_prune = step
        if early:
            note = early.maybe_run(state, hooks.context.memory, step - 1, build_remaining)
            if note:
                _note(messages, [note])
        _note(messages, hooks.before_model())
        competing = test_generation is not None and not test_generation.done()
        warm_build_prefix = False
        try:
            cap = min(TURN_MAX_TOKENS, max(512, int((budget-cost(_spent(usage, assumed))) / .000008)))
            includes_probe = early and early.note and any(message.get('content') == early.note for message in messages)
            choice, keep_reasoning, completed = _agent_choice(messages, f'build:{step}', spec, cap, build_remaining, turns, keep_reasoning)
            if includes_probe:
                early.report['feedback_response_received'] = True
        except llm.ContextOverflow as error:
            if turns.recover_context(messages):
                last_prompt, last_prune = 0, step
                continue
            reason = 'context_limit'
            log.record('build_stopped', reason=reason, error=str(error))
            break
        except request_window.Closed as error:
            reason = 'deadline'
            log.record('build_stopped', reason=reason, error=str(error))
            break
        except (llm.CapacityError, llm.StreamInterrupted) as error:
            log.record('build_cut_off', step=step, error=str(error)[:300])
            available = build_remaining()
            action = turns.recover_cut_off(messages, step, available)
            if action == 'retry':
                continue
            if action == 'deadline':
                reason = 'deadline'
                break
            # Test writers use the same endpoint. If the last failed call overlapped them, use the
            # pipeline's existing wait to try once under different conditions, in this same session.
            if (competing and not probed_after_writers and step < max_steps
                    and cost(_spent(usage, assumed)) < budget and state.placeholders()):
                log.info('build waiting for background test writers after repeated cut-offs')
                paused = llm.network.seconds()
                done, _ = wait([test_generation], timeout=available)
                while not done and llm.network.seconds() > paused and build_remaining() > 0:
                    paused = llm.network.seconds()
                    done, _ = wait([test_generation], timeout=build_remaining())
                if not done or remaining() <= BUILD_RESERVE_SECONDS:
                    reason = 'deadline'
                    break
                probed_after_writers = True
                _note(messages, ['Background test writing has ended. Resume the unfinished app with one short '
                    'tool call. Write a small working component or apply one edit to an existing file, then '
                    'extend it in later turns. Remaining starter files: ' + ', '.join(state.placeholders())])
                log.info('build trying one short turn after background test writing ended')
                # Leave the cutoff counter high: use no reasoning and stop immediately if this probe fails.
                continue
            reason = 'model_error'
            log.record('build_stopped', reason=reason, error=str(error))
            break
        except Exception as error:  # noqa: BLE001 - the repair loop still gets the partial app
            reason = 'tools_unsupported' if isinstance(error, llm.ToolsUnsupported) else 'model_error'
            log.record('build_stopped', reason=reason, error=str(error))
            break
        turns.cut_offs = 0
        prompt, cached = completed.get('prompt_tokens') or 0, completed.get('cached_prompt_tokens')
        warm_build_prefix = cached is not None and 0 < prompt < REPAIR_PRUNE_TOKENS and prompt / 2 <= cached <= prompt
        assumed += _prefix_estimate(completed, last_prompt, pruned)
        last_prompt = prompt
        status, _ = turns.apply(choice, messages, keep_reasoning, step)
        turns.progress(step, (time.monotonic() - started) / 60, _spent(usage, assumed), cost(_spent(usage, assumed)), budget)
        if status in ('output_limit', 'invalid_tool_calls'):
            reason = status
            break
        if status == 'empty':
            block = hooks.before_stop('reply')
            if block:
                _note(messages, [block])
                continue
            reason = 'model_finished'
            break
    left = state.placeholders()
    timing = _phase_time('build', state, _spent(usage, assumed), started)
    log.info(f"build ended: {reason} after {step} steps, {time.monotonic() - started:.0f}s, "
        f"{cost(_spent(usage, assumed)):.2f} of {budget:.2f} CNY; placeholders left: {', '.join(left) or 'none'}; "
        f"hooks {hooks.counts}")
    report = {'reason':reason, 'web_profile':web_profile.name(spec), 'steps':step, 'tool_calls':state.calls, 'timing':timing,
        'files':len(set(targets) - set(left)),
        'placeholders':left, 'estimated_cny':cost(_spent(usage, assumed)), 'budget_cny':budget,
        'usage':_spent(usage), 'assumed_cached_tokens':assumed, 'warm_build_prefix':warm_build_prefix,
        'compactions':state.compactions, 'truncation_recoveries':turns.recoveries, 'repeat_reminders':turns.reminders,
        'context_recoveries':turns.context_recoveries, 'cut_off_recoveries':turns.cut_off_recoveries,
        'tool_envelope_recoveries':turns.envelope_recoveries,
        'probed_after_writers':probed_after_writers,
        'hooks':hooks.counts, 'prompt_chars':prompt_chars, 'seconds':round(time.monotonic() - started, 1)}
    if early:
        report['early_probe'] = early.report
    (output / '.arcgen').mkdir(parents=True, exist_ok=True)
    (output / '.arcgen/build.json').write_text(json.dumps(report, indent=2))
    return {**report, 'messages':messages, 'keep_reasoning':keep_reasoning and not turns.reasoning_rejected,
        'starter_decision': state.starters.export()}
