"""Small append-only function-calling loop, gated by business-flow tests and proportional budgets."""

import json
import time

from arcgen import codegen, config, llm, log, requirements
from arcgen.agent_tools import SCHEMA, Tools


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
Stop as soon as all non-disputed tests pass; finish with any remaining blockers. No shell is available."""
# Single-agent mode: one session writes every module file, then tests and repairs them (cirno's design: no
# cross-module seams, and a broken stream loses one short turn instead of a whole module).
SOLO = ('You are the only engineer on this full-stack TypeScript web application: you write every module file, '
    'so keep pages, routes and shared state consistent with each other.\n\n' + codegen.CONVENTIONS.split('\n\n', 1)[1])
BUILD_RULES = """The compiler-owned API is described above: start writing in your first turn, and read a
compiler file only when you need an exact signature it does not give.
Build the whole application with tools, module by module, starting with the shared Layout and
the backend routes the pages call. Write each listed file with write_file, one or two files per turn, and keep
each file under about 400 lines (move parts into helper components under that module's components folder).
The work orders come from a split into modules; you own all of them. A widget and the page hosting it never
render the same rows, regions or controls twice: when a widget's requirement concerns items its host already
lists, extend the host's single list instead (two copies fail every strict locator).
The UI tests run automatically once every file is written, so do not call run_tests while building. When all
files are written, call check once, fix real errors it reports, then call finish."""
# High-effort reasoning is billed as output; the low-effort full ctrip build spent 4.59 CNY of 6.08 (0.04/scenario),
# and a budget stop leaves stub modules, so the build gets 0.07 per scenario.
BUILD_CNY_PER_SCENARIO = .07
# Reasoning counts toward max_tokens; at high effort a 16K cap could end a turn before its file is written.
TURN_MAX_TOKENS = 32000
# A stalled stream is abandoned after this many silent seconds and retried (full prestashop a6f40fcfa311 waited
# 894 s for one build turn); history is pruned only past BUILD_PRUNE_TOKENS, since the first prompt is already
# about 150K tokens and every prune breaks the prompt cache and makes the model re-read what it wrote.
TURN_IDLE_SECONDS = 240
BUILD_PRUNE_TOKENS = 400000
# Stop writing with 30% of the run left (54 of 180 min): the initial tests and the repair need that time.
BUILD_RESERVE_SECONDS = .3 * config.DEADLINE_SECONDS


def _inline(state, digest):
    """A test digest goes inline (paging a spilled first message cost Lite prestashop 15 steps)."""
    from arcgen.agent_tools import DIGEST_CHARS
    return digest if isinstance(digest, str) and len(digest) <= DIGEST_CHARS else state.spill(digest)


def _spent(start, assumed=0):
    used = {k:llm.thread_usage()[k]-v for k,v in start.items()}
    used['cached_prompt_tokens'] += assumed
    return used


# Bulky arguments of older calls; the files hold the result. Full ctrip 44ed95c7fa57 sent ~490K prompt tokens per
# repair step (37M in 76 steps) because old reasoning and edit bodies survived pruning.
STUBBED_ARGUMENTS = {'write_file': ('content',), 'edit_file': ('old', 'new')}


def prune(messages):
    turns = [i for i,m in enumerate(messages) if m['role'] == 'assistant']
    if len(turns) <= 6:
        return
    for m in messages[2:turns[-6]]:
        if m['role'] == 'tool':
            m['content'] = '[Older tool result pruned; re-read files or rerun tests if needed.]'
        if m.get('reasoning_content'):
            m['reasoning_content'] = ''  # kept as a field: DeepSeek thinking mode requires it on assistant turns
        for call in m.get('tool_calls', []):
            fields = STUBBED_ARGUMENTS.get(call['function']['name'], ())
            if not fields:
                continue
            try:
                args = json.loads(call['function']['arguments'])
                for name in fields:
                    if name in args:
                        args[name] = f'[{len(str(args[name]).splitlines())} lines]'
                call['function']['arguments'] = json.dumps(args)
            except (ValueError, TypeError):
                pass


def run(output, spec, tree, initial, evidence, remaining, session=None):
    state = Tools(output, spec, tree, initial, remaining)
    scenarios = sum(len(n.scenarios) for n in tree.nodes.values())
    # Steps are cheap once the history is cached; the budget and the deadline are the real limits
    # (Lite prestashop 537fd0a88308 hit 84 steps with half its budget left).
    budget, max_steps = .06 * scenarios, min(150, 30 + 3 * scenarios)
    started, usage, step, last_prune, last_prompt = time.monotonic(), llm.thread_usage(), 0, -20, 0
    assumed = 0  # prefix-cache tokens the provider did not report (ARC_ASSUME_PREFIX_CACHE, local only)
    failures, findings = _inline(state, state.digest(initial)), state.spill(evidence)
    if session and session.get('messages'):
        # Single-agent mode: the session that wrote the app repairs it, keeping everything it learnt.
        messages = session['messages']
        prune(messages)  # the build's file bodies and reasoning would otherwise ride along in every repair step
        messages.append({'role':'user', 'content':'The build phase is over: every file is written and the app is '
            'built. ' + REPAIR_RULES + '\nInitial failures:\n' + failures + '\nChecks and browser evidence:\n' + findings})
    else:
        messages = [{'role':'system', 'content':codegen.CONVENTIONS + '\nGlobal spec:\n' + json.dumps(spec) + '\n'
            + REPAIR_RULES}, {'role':'user', 'content':'Source requirements:\n' + requirements.render(tree)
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
            prune(messages)
            last_prune = step
        before = llm.thread_usage()
        try:
            cap = min(TURN_MAX_TOKENS, max(512, int((budget-cost(used)) / .000008)))
            try:
                choice = llm._complete(messages, f'agent:{step}', False, cap, SCHEMA, timeout=min(TURN_IDLE_SECONDS,remaining()-10), slow_retries=1, effort=config.AGENT_REASONING)
            except llm.ReasoningRejected:
                keep_reasoning = False
                for message in messages:
                    message.pop('reasoning_content', None)
                choice = llm._complete(messages, f'agent:{step}:without-reasoning', False, cap, SCHEMA, timeout=max(1,min(TURN_IDLE_SECONDS,remaining()-10)), slow_retries=1, effort=config.AGENT_REASONING)
            after = llm.thread_usage()
            prompt = after['prompt_tokens'] - before['prompt_tokens']
            if config.ASSUME_PREFIX_CACHE and not pruned and after['cached_prompt_tokens'] == before['cached_prompt_tokens']:
                assumed += min(prompt, last_prompt)  # the previous request is a prefix of this one
            last_prompt = prompt
            message = choice.message.model_dump(exclude_none=True)
            message = {k:v for k,v in message.items() if k in {'role','content','tool_calls','reasoning_content'}}
            if not keep_reasoning:
                message.pop('reasoning_content', None)
            else:  # DeepSeek thinking mode rejects history whose assistant turns lack the field (Keep b8bcf90a41bf)
                message.setdefault('reasoning_content', '')
            messages.append(message)
            log.record('agent_turn', step=step, message=message)
            calls = message.get('tool_calls', [])
            if not calls:
                # A reply that only describes a fix ended Lite run 3's loop with no edit; ask twice for the tool call.
                if nudges < 2 and not state.passed():
                    nudges += 1
                    messages.append({'role':'user', 'content':'No tool was called. Apply the fix you described with '
                        'edit_file now, then run_tests. Call finish only when you are done.'})
                    continue
                reason = 'model_finished'
                break
            for call in calls:
                try:
                    args = json.loads(call['function']['arguments'])
                    result = state.dispatch(call['function']['name'], args)
                except (ValueError, TypeError) as error:
                    result = str(error)
                messages.append({'role':'tool', 'tool_call_id':call['id'], 'content':result})
                if call['function']['name'] == 'run_tests' and not json.loads(call['function']['arguments'] or '{}').get('grep'):
                    last_full = step
            # Edits without a test run leave the loop blind and save no checkpoint: run the suite for it.
            if state.dirty and step - last_full >= AUTO_TEST_STEPS and remaining() > 120:
                messages.append({'role':'user', 'content':'Automatic full-suite run after your recent edits:\n'
                    + _inline(state, state.dispatch('run_tests', {}))})
                last_full = step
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
        'history':state.history, 'seconds':round(time.monotonic()-started,1)}
    (output / '.arcgen/agent.json').write_text(json.dumps(report, indent=2))
    return report


def build(output, spec, tree, descriptions, remaining):
    """Single-agent mode: one session writes every module file from the work orders; run() continues it."""
    state = Tools(output, spec, tree, {'passed':0, 'total':0, 'tests':{}}, remaining)
    scenarios = sum(len(n.scenarios) for n in tree.nodes.values())
    targets = state.placeholders()
    budget, max_steps = BUILD_CNY_PER_SCENARIO * scenarios, 3 * len(targets) + 20
    orders = '\n\n'.join(codegen._module_context(spec, module, tree, descriptions) for module in
        sorted(spec['modules'], key=lambda module: not module.get('layout')))
    messages = [{'role':'system', 'content':SOLO + '\nGlobal spec:\n' + json.dumps(spec) + '\n' + BUILD_RULES},
        {'role':'user', 'content':'Work orders, one per module (each lists its files, requirements, exact names '
            'and screenshot facts):\n\n' + orders + '\n\nFiles to write:\n' + '\n'.join(targets)}]
    started, usage, keep_reasoning, nudges, last_prune, last_prompt = time.monotonic(), llm.thread_usage(), True, 0, -20, 0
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
        if remaining() < BUILD_RESERVE_SECONDS or cost(_spent(usage)) >= budget:
            reason, step = ('deadline' if remaining() < BUILD_RESERVE_SECONDS else 'budget'), step - 1
            break
        pruned = last_prompt > BUILD_PRUNE_TOKENS and step - last_prune >= 20
        if pruned:
            prune(messages)
            last_prune = step
        before = llm.thread_usage()
        try:
            try:
                choice = llm._complete(messages, f'build:{step}', False, TURN_MAX_TOKENS, SCHEMA,
                    timeout=min(TURN_IDLE_SECONDS, remaining() - 10), slow_retries=2, effort=config.AGENT_REASONING)
            except llm.ReasoningRejected:
                keep_reasoning = False
                for message in messages:
                    message.pop('reasoning_content', None)
                choice = llm._complete(messages, f'build:{step}:without-reasoning', False, TURN_MAX_TOKENS, SCHEMA,
                    timeout=max(1, min(TURN_IDLE_SECONDS, remaining() - 10)), slow_retries=2,
                    effort=config.AGENT_REASONING)
        except Exception as error:  # noqa: BLE001 - the repair loop still gets the partial app
            reason = 'tools_unsupported' if isinstance(error, llm.ToolsUnsupported) else 'model_error'
            log.record('build_stopped', reason=reason, error=str(error))
            break
        last_prompt = llm.thread_usage()['prompt_tokens'] - before['prompt_tokens']
        message = choice.message.model_dump(exclude_none=True)
        message = {k:v for k,v in message.items() if k in {'role','content','tool_calls','reasoning_content'}}
        if keep_reasoning:
            message.setdefault('reasoning_content', '')
        else:
            message.pop('reasoning_content', None)
        messages.append(message)
        log.record('build_turn', step=step, message=message)
        calls = message.get('tool_calls', [])
        if not calls:
            if left and nudges < 3:
                nudges += 1
                messages.append({'role':'user', 'content':'No tool was called. Write the remaining files with '
                    'write_file:\n' + '\n'.join(left)})
                continue
            reason = 'model_finished'
            break
        for call in calls:
            name = call['function']['name']
            try:
                args = json.loads(call['function']['arguments'] or '{}')
                result = ('The UI tests run automatically once every file is written; write the remaining files first.'
                    if name in ('run_tests', 'dispute_test') else state.dispatch(name, args))
            except (ValueError, TypeError) as error:
                result = str(error)
            messages.append({'role':'tool', 'tool_call_id':call['id'], 'content':result})
    left = state.placeholders()
    report = {'reason':reason, 'steps':step, 'tool_calls':state.calls, 'files':len(targets) - len(left),
        'placeholders':left, 'estimated_cny':cost(_spent(usage)), 'budget_cny':budget,
        'seconds':round(time.monotonic() - started, 1)}
    (output / '.arcgen').mkdir(parents=True, exist_ok=True)
    (output / '.arcgen/build.json').write_text(json.dumps(report, indent=2))
    return {**report, 'messages':messages, 'keep_reasoning':keep_reasoning}
