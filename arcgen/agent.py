"""Small append-only function-calling loop, gated by business-flow tests and proportional budgets."""

import json
import time

from arcgen import build_context, codegen, config, files, llm, log, requirements
from arcgen.agent_context import prune
from arcgen.agent_tools import Tools, schema
from arcgen.agent_turns import TurnRunner


def cost(usage):
    return 2 * (usage['prompt_tokens'] - .98 * usage['cached_prompt_tokens'] + 4 * usage['completion_tokens']) / 1_000_000


AUTO_TEST_STEPS = 10
REPAIR_RULES = """Repair the whole app using tools. Compiler-owned files are immutable. The UI tests are hidden from you, as the
graders' tests are: you get each failure's error, the failing source step and the page at failure. Make the app
match the source requirements, not a guess about a test's code. Prefer edit_file over
write_file. Fix causes, not assertions. Read failure evidence and implicated source, then execute the UI tests.
Use run_tests without grep for a full-suite checkpoint; subset runs do not establish a new best version.
Never add a second control with the same name beside an existing one to satisfy a test (graders use strict
locators): change the existing control's role or name instead.
Static checker warnings can be false positives; prioritize actual business-flow failures. Never use hidden
test data or invent cross-module DOM/events. Dispute only when quoting a clear contradiction in the source.
Original screenshot facts are readable in .arcgen/vision.json. Check them before changing a control's type
to satisfy a test's assumption. They are source evidence, not observations of the generated app.
Use remember to retain cross-file decisions, failed approaches and next steps across context compaction.
Stop as soon as all non-disputed tests pass; finish with any remaining blockers. No shell is available."""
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
SHELL_RULES = """Shell (the shell tool): a fresh bash in the app root on every call.
- Read the exit code it reports and the error before moving on; never continue past a failed build.
- `npm run build` builds both apps (the backend build tolerates type errors; check reports them). Query the API on a
  server started in the same command; its processes stop when the command returns:
  `rm -f .scratch/check.db; PORT=4100 DATABASE_URL=.scratch/check.db node backend/dist/server.js & sleep 2; curl -s localhost:4100/api/...`
  Removing the database first gives fresh seed data. Never run watchers or dev servers (npm run dev, vite, --watch).
- Create and change source files with write_file or edit_file, not redirection, heredocs or sed: they normalise forms
  and imports and report parse errors at once. A file a command changes gets the same checks afterwards.
- 1 CPU and 2 GB: one heavy command at a time. Commands cannot read .arcgen, add npm packages or change
  compiler-owned files (such a change is restored)."""
SOLO_FREE = ('You are the only engineer on this full-stack TypeScript web application: you design its data, write '
    'every file and run it yourself.\n\n' + codegen.FREE_COMPILER + '\n\n' + SHELL_RULES + '\n\n' + codegen.FREE_RULES)
FREE_BUILD_RULES = """Build the complete application with tools; do not stop until every scenario works.
1. Read only the compiler files whose exact signatures you need; the scaffold is described above.
2. Design the data: schema.sql and seed.json with every account and record the scenarios' Given steps rely on.
3. Write the shared Layout and the entry page first, then one feature at a time: its backend routes (registered in
   register.ts), its pages (routes in App.tsx) and components. The tests drive pages, so a backend route whose page
   is missing passes nothing.
4. After each feature, build with the shell and fix what fails; curl the APIs you are unsure of.
5. Call check before finish to compare the pages with the declared roles and names. The UI tests run
   automatically after you finish; they stay hidden.
Write files with write_file or edit_file (they normalise forms and imports), one or two files per turn, each under
about 400 lines. Use remember to keep cross-file decisions and next steps; notes survive context compaction."""
FREE_BUILD_STEPS = 250
# Generous: high-effort reasoning is billed as output, and a budget stop leaves stub modules.
BUILD_CNY_PER_SCENARIO = .07
# One file plus high-effort reasoning; larger turns outlast the proxy's stream limit.
TURN_MAX_TOKENS = 12000
# A stalled stream is abandoned after this many silent seconds and retried (full prestashop a6f40fcfa311 waited
# 894 s for one build turn); history is pruned only past BUILD_PRUNE_TOKENS, since the first prompt is already
# about 150K tokens and every prune breaks the prompt cache and makes the model re-read what it wrote.
TURN_IDLE_SECONDS = 240
BUILD_PRUNE_TOKENS = 400000
# Writing stops only this close to the safety ceiling: the initial suite and the final build need the time.
BUILD_RESERVE_SECONDS = 1800


def repair_rules(spec):
    if spec.get('free'):
        return REPAIR_RULES.replace('No shell is available.', 'Use shell for builds and API checks; the UI tests stay hidden.')
    return REPAIR_RULES


def _inline(state, digest):
    """A test digest goes inline (paging a spilled first message cost Lite prestashop 15 steps)."""
    from arcgen.agent_tools import DIGEST_CHARS
    return digest if isinstance(digest, str) and len(digest) <= DIGEST_CHARS else state.spill(digest)


def _spent(start, assumed=0):
    used = {k:llm.thread_usage()[k]-v for k,v in start.items()}
    used['cached_prompt_tokens'] += assumed
    return used


def run(output, spec, tree, initial, evidence, remaining, session=None):
    state = Tools(output, spec, tree, initial, remaining)
    turns = TurnRunner(state)
    scenarios = sum(len(n.scenarios) for n in tree.nodes.values())
    # Steps are cheap once the history is cached; the budget is the real limit
    # (Lite prestashop 537fd0a88308 hit 84 steps with half its budget left).
    budget, max_steps = .06 * scenarios, min(150, 30 + 3 * scenarios)
    started, usage, step, last_prune, last_prompt = time.monotonic(), llm.thread_usage(), 0, -20, 0
    assumed = 0  # prefix-cache tokens the provider did not report (ARC_ASSUME_PREFIX_CACHE, local only)
    failures, findings = _inline(state, state.digest(initial)), state.spill(evidence)
    if session and session.get('messages'):
        # Single-agent mode: the session that wrote the app repairs it, keeping everything it learnt.
        messages = session['messages']
        prune(messages, state)  # retain current state and evidence links instead of old file bodies
        messages.append({'role':'user', 'content':'The build phase is over; continue with whole-app repair. '
            + repair_rules(spec) + '\nBuild stop reason: ' + str(session.get('reason', 'unknown'))
            + '\nFiles still holding scaffold placeholders:\n' + ('\n'.join(state.placeholders()) or '(none)')
            + '\nInitial failures:\n' + failures + '\nChecks and browser evidence:\n' + findings})
    else:
        rules = (SOLO_FREE + '\n\n' if spec.get('free') else
            codegen.CONVENTIONS.removesuffix(files.FORMAT) + '\nGlobal spec:\n' + json.dumps(spec) + '\n')
        messages = [{'role':'system', 'content':rules + repair_rules(spec)}, {'role':'user', 'content':'Source requirements:\n' + requirements.render(tree)
            + '\nEditable files (paths from the app root):\n' + '\n'.join(sorted(state.snapshot()))
            + '\nInitial failures:\n' + failures + '\nChecks and browser evidence:\n' + findings}]
    last_prune = 0 if session and session.get('messages') else last_prune
    last_full = 0  # step of the latest full-suite run
    reason, nudges = 'step_limit', 0
    keep_reasoning = session.get('keep_reasoning', True) if session else True
    for step in range(1, max_steps + 1):
        used = _spent(usage, assumed)
        reason = ('passed' if state.passed() else 'stalled' if state.stalled >= 3 else
            'finished' if state.finished else 'deadline' if remaining() < 60 else
            'budget' if cost(used) >= budget - .008 else '')
        if reason:
            step -= 1
            break
        pruned = last_prompt > 120000 and step - last_prune >= 20
        if pruned:
            prune(messages, state)
            last_prune = step
        before = llm.thread_usage()
        try:
            cap = min(TURN_MAX_TOKENS, max(512, int((budget-cost(used)) / .000008)))
            try:
                choice = llm._complete(messages, f'agent:{step}', False, cap, schema(spec), timeout=min(TURN_IDLE_SECONDS,remaining()-10), slow_retries=0, effort=config.AGENT_REASONING)
            except llm.ReasoningRejected:
                keep_reasoning = False
                for message in messages:
                    message.pop('reasoning_content', None)
                choice = llm._complete(messages, f'agent:{step}:without-reasoning', False, cap, schema(spec), timeout=max(1,min(TURN_IDLE_SECONDS,remaining()-10)), slow_retries=0, effort=config.AGENT_REASONING)
            turns.cut_offs = 0
            after = llm.thread_usage()
            prompt = after['prompt_tokens'] - before['prompt_tokens']
            if config.ASSUME_PREFIX_CACHE and not pruned and after['cached_prompt_tokens'] == before['cached_prompt_tokens']:
                assumed += min(prompt, last_prompt)  # the previous request is a prefix of this one
            last_prompt = prompt
            status, full = turns.apply(choice, messages, keep_reasoning, step)
            if status == 'output_limit':
                reason = status
                break
            if status == 'empty':
                # A reply that only describes a fix ended Lite run 3's loop with no edit; ask twice for the tool call.
                if nudges < 2 and not state.passed():
                    nudges += 1
                    messages.append({'role':'user', 'content':'No tool was called. Apply the fix you described with '
                        'edit_file now, then run_tests. Call finish only when you are done.'})
                    continue
                reason = 'model_finished'
                break
            if full:
                last_full = step
            # Edits without a test run leave the loop blind and save no checkpoint: run the suite for it.
            if state.dirty and step - last_full >= AUTO_TEST_STEPS and remaining() > 120:
                messages.append({'role':'user', 'content':'Automatic full-suite run after your recent edits:\n'
                    + _inline(state, state.dispatch('run_tests', {}))})
                last_full = step
        except llm.ContextOverflow as error:
            if turns.recover_context(messages):
                last_prompt, last_prune = 0, step
                continue
            reason = 'context_limit'
            log.record('agent_stopped', reason=reason, error=str(error))
            break
        except (llm.CapacityError, llm.StreamInterrupted) as error:
            log.record('agent_cut_off', step=step, error=str(error)[:300])
            if turns.recover_cut_off(messages):
                continue
            reason = 'model_error'
            log.record('agent_stopped', reason=reason, error=str(error))
            break
        except Exception as error:
            reason = 'tools_unsupported' if isinstance(error,llm.ToolsUnsupported) else 'model_error'
            log.record('agent_stopped', reason=reason, error=str(error))
            break
    reason = reason or 'step_limit'
    # Untested edits can never silently replace the best tested, buildable source snapshot.
    if state.dirty or state.partial:
        state.run_tests()
    restored = state.latest.get('passed', 0) < state.best_score or any(
        state.latest.get(key) for key in ('build_error', 'server_error', 'runner_error'))
    if restored:
        state.restore()
        state.run_tests()
    if state.passed():
        reason = 'passed'
    used = {k:llm.thread_usage()[k]-v for k,v in usage.items()}
    report = {'reason':reason, 'steps':step, 'tool_calls':state.calls, 'usage':used,
        'assumed_cached_tokens':assumed, 'estimated_cny':cost(_spent(usage, assumed)),
        'budget_cny':budget, 'before':initial.get('passed',0), 'after':state.latest.get('passed',0),
        'total':state.latest.get('total',initial.get('total',0)), 'disputes':state.disputed, 'restored':restored,
        'reverts':state.reverts, 'compactions':state.compactions, 'truncation_recoveries':turns.recoveries, 'repeat_reminders':turns.reminders,
        'context_recoveries':turns.context_recoveries,
        'history':state.history, 'seconds':round(time.monotonic()-started,1)}
    (output / '.arcgen/agent.json').write_text(json.dumps(report, indent=2))
    return report


def build(output, spec, tree, descriptions, remaining):
    """Single-agent mode: one session writes every module file from the work orders; run() continues it."""
    state = Tools(output, spec, tree, {'passed':0, 'total':0, 'tests':{}}, remaining)
    turns = TurnRunner(state, building=True)
    scenarios = sum(len(n.scenarios) for n in tree.nodes.values())
    targets = state.placeholders()
    budget = BUILD_CNY_PER_SCENARIO * scenarios
    if spec.get('free'):
        max_steps = FREE_BUILD_STEPS
        messages = [{'role':'system', 'content':SOLO_FREE + '\n\n' + FREE_BUILD_RULES},
            {'role':'user', 'content':build_context.render_free(tree, descriptions)}]
    else:
        max_steps = 3 * len(targets) + 20
        messages = [{'role':'system', 'content':SOLO + '\nGlobal spec:\n' + json.dumps(spec) + '\n' + BUILD_RULES},
            {'role':'user', 'content':build_context.render(spec, tree, descriptions)}]
    prompt_chars = sum(len(message['content']) for message in messages)
    started, usage, keep_reasoning, nudges, last_prune, last_prompt = time.monotonic(), llm.thread_usage(), True, 0, -20, 0
    assumed = 0
    reason, step = 'step_limit', 0
    for step in range(1, max_steps + 1):
        left = state.placeholders()
        if state.finished:
            if left and nudges < 3:  # finish with placeholders left: name them once more
                nudges, state.finished = nudges + 1, False
                messages.append({'role':'user', 'content':'These files are still placeholders; write them, then '
                    'finish:\n' + '\n'.join(left)})
            else:
                reason, step = 'finished', step - 1
                break
        if remaining() < BUILD_RESERVE_SECONDS or cost(_spent(usage, assumed)) >= budget:
            reason, step = ('deadline' if remaining() < BUILD_RESERVE_SECONDS else 'budget'), step - 1
            break
        pruned = last_prompt > BUILD_PRUNE_TOKENS and step - last_prune >= 20
        if pruned:
            prune(messages, state)
            last_prune = step
        before = llm.thread_usage()
        try:
            cap = min(TURN_MAX_TOKENS, max(512, int((budget-cost(_spent(usage, assumed))) / .000008)))
            try:
                choice = llm._complete(messages, f'build:{step}', False, cap, schema(spec),
                    timeout=min(TURN_IDLE_SECONDS, remaining() - 10), slow_retries=0, effort=config.AGENT_REASONING)
            except llm.ReasoningRejected:
                keep_reasoning = False
                for message in messages:
                    message.pop('reasoning_content', None)
                choice = llm._complete(messages, f'build:{step}:without-reasoning', False, cap, schema(spec),
                    timeout=max(1, min(TURN_IDLE_SECONDS, remaining() - 10)), slow_retries=0,
                    effort=config.AGENT_REASONING)
        except llm.ContextOverflow as error:
            if turns.recover_context(messages):
                last_prompt, last_prune = 0, step
                continue
            reason = 'context_limit'
            log.record('build_stopped', reason=reason, error=str(error))
            break
        except (llm.CapacityError, llm.StreamInterrupted) as error:
            log.record('build_cut_off', step=step, error=str(error)[:300])
            if turns.recover_cut_off(messages):
                continue
            reason = 'model_error'
            log.record('build_stopped', reason=reason, error=str(error))
            break
        except Exception as error:  # noqa: BLE001 - the repair loop still gets the partial app
            reason = 'tools_unsupported' if isinstance(error, llm.ToolsUnsupported) else 'model_error'
            log.record('build_stopped', reason=reason, error=str(error))
            break
        turns.cut_offs = 0
        after = llm.thread_usage()
        prompt = after['prompt_tokens'] - before['prompt_tokens']
        if config.ASSUME_PREFIX_CACHE and not pruned and after['cached_prompt_tokens'] == before['cached_prompt_tokens']:
            assumed += min(prompt, last_prompt)
        last_prompt = prompt
        status, _ = turns.apply(choice, messages, keep_reasoning, step)
        if status == 'output_limit':
            reason = status
            break
        if status == 'empty':
            if left and nudges < 3:
                nudges += 1
                messages.append({'role':'user', 'content':'No tool was called. Write the remaining files with '
                    'write_file:\n' + '\n'.join(left)})
                continue
            reason = 'model_finished'
            break
    left = state.placeholders()
    report = {'reason':reason, 'steps':step, 'tool_calls':state.calls, 'files':len(targets) - len(left),
        'placeholders':left, 'estimated_cny':cost(_spent(usage, assumed)), 'budget_cny':budget,
        'usage':_spent(usage), 'assumed_cached_tokens':assumed,
        'compactions':state.compactions, 'truncation_recoveries':turns.recoveries, 'repeat_reminders':turns.reminders,
        'context_recoveries':turns.context_recoveries, 'cut_off_recoveries':turns.cut_off_recoveries,
        'prompt_chars':prompt_chars, 'seconds':round(time.monotonic() - started, 1)}
    (output / '.arcgen').mkdir(parents=True, exist_ok=True)
    (output / '.arcgen/build.json').write_text(json.dumps(report, indent=2))
    return {**report, 'messages':messages, 'keep_reasoning':keep_reasoning}
