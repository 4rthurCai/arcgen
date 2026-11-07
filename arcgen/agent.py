"""Small append-only function-calling loop, gated by business-flow tests and proportional budgets."""

import json
import time

from arcgen import codegen, config, llm, log, requirements
from arcgen.agent_tools import SCHEMA, Tools


def cost(usage):
    return 2 * (usage['prompt_tokens'] - .98 * usage['cached_prompt_tokens'] + 4 * usage['completion_tokens']) / 1_000_000


AUTO_TEST_STEPS = 10


def _inline(state, digest):
    """A test digest goes inline (paging a spilled first message cost Lite prestashop 15 steps)."""
    from arcgen.agent_tools import DIGEST_CHARS
    return digest if isinstance(digest, str) and len(digest) <= DIGEST_CHARS else state.spill(digest)


def _spent(start, assumed=0):
    used = {k:llm.usage_summary()[k]-v for k,v in start.items()}
    used['cached_prompt_tokens'] += assumed
    return used


def prune(messages):
    turns = [i for i,m in enumerate(messages) if m['role'] == 'assistant']
    if len(turns) <= 6:
        return
    for m in messages[2:turns[-6]]:
        if m['role'] == 'tool':
            m['content'] = '[Older tool result pruned; re-read files or rerun tests if needed.]'
        for call in m.get('tool_calls', []):
            if call['function']['name'] == 'write_file':
                try:
                    args = json.loads(call['function']['arguments'])
                    args['content'] = f'[{len(args.get("content", "").splitlines())} lines written]'
                    call['function']['arguments'] = json.dumps(args)
                except (ValueError, TypeError):
                    pass


def run(output, spec, tree, initial, evidence, remaining):
    state = Tools(output, spec, tree, initial, remaining)
    scenarios = sum(len(n.scenarios) for n in tree.nodes.values())
    # Steps are cheap once the history is cached; the budget and the deadline are the real limits
    # (Lite prestashop 537fd0a88308 hit 84 steps with half its budget left).
    budget, max_steps = .06 * scenarios, min(150, 30 + 3 * scenarios)
    started, usage, step, last_prune, last_prompt = time.monotonic(), llm.usage_summary(), 0, -20, 0
    assumed = 0  # prefix-cache tokens the provider did not report (ARC_ASSUME_PREFIX_CACHE, local only)
    messages = [{'role':'system', 'content':codegen.CONVENTIONS + '\nGlobal spec:\n' + json.dumps(spec) + '''
Repair the whole app using tools. Compiler-owned files are immutable. The UI tests are hidden from you, as the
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
Stop as soon as all non-disputed tests pass; finish with any remaining blockers. No shell is available.''',
        }, {'role':'user', 'content':'Source requirements:\n' + requirements.render(tree) + '\nEditable files (paths from the app '
            'root):\n' + '\n'.join(sorted(state.snapshot())) + '\nInitial failures:\n'
            + _inline(state, state.digest(initial)) + '\nChecks and browser evidence:\n' + state.spill(evidence)}]
    last_full = 0  # step of the latest full-suite run
    reason, keep_reasoning, nudges = 'step_limit', True, 0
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
        before = llm.usage_summary()
        try:
            cap = min(12000, max(512, int((budget-cost(used)) / .000008)))
            try:
                choice = llm._complete(messages, f'agent:{step}', False, cap, SCHEMA, timeout=min(600,remaining()-10), slow_retries=1)
            except llm.ReasoningRejected:
                keep_reasoning = False
                for message in messages:
                    message.pop('reasoning_content', None)
                choice = llm._complete(messages, f'agent:{step}:without-reasoning', False, cap, SCHEMA, timeout=max(1,min(600,remaining()-10)), slow_retries=1)
            after = llm.usage_summary()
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
    used = {k:llm.usage_summary()[k]-v for k,v in usage.items()}
    report = {'reason':reason, 'steps':step, 'tool_calls':state.calls, 'usage':used,
        'assumed_cached_tokens':assumed, 'estimated_cny':cost(_spent(usage, assumed)),
        'budget_cny':budget, 'before':initial.get('passed',0), 'after':state.latest.get('passed',0),
        'total':state.latest.get('total',initial.get('total',0)), 'disputes':state.disputed, 'restored':restored,
        'history':state.history, 'seconds':round(time.monotonic()-started,1)}
    (output / '.arcgen/agent.json').write_text(json.dumps(report, indent=2))
    return report
