"""Tool dispatch through the lifecycle hooks, and bounded truncation, cut-off and context recovery."""

import json
import re

from arcgen import hook_rules, llm, log, tool_envelope
from arcgen.agent_context import prune
from arcgen.agent_tools import test_request_error
from arcgen.hooks import Context, Hooks

MAX_TRUNCATED_TURNS = 3
MAX_IDENTICAL_READ_TURNS = 5
MAX_INVALID_TOOL_TURNS = 3
# A cut-off reply never arrives and resending it repeats the cut; ask for smaller work instead. On a slow endpoint
# every reply is cut, so later cut-offs wait (30 s doubling, as cirno's resumes) instead of ending the phase.
MAX_CUT_OFF_TURNS = 6
CUT_OFF_WAIT_SECONDS = 30
CUT_OFF = ('Your previous response did not arrive: the connection broke during a long reply, so none of it '
    'was applied. Keep every response short: {work}.')
PROGRESS_EVERY = 10
FAIL_TAIL = 400


def describe(name, args):
    """A call by its most telling argument, never file content."""
    for key in ('command', 'path', 'grep', 'pattern', 'name', 'summary'):
        if args.get(key):
            return f'{name} {log.one_line(args[key], 120)}'
    return name


def outcome(name, result):
    text = str(result)
    if '"error"' in text[:20]:
        return log.one_line(text, 160)
    if name in ('read_file', 'search'):
        return f'{len(text.splitlines())} lines'
    return log.one_line(text.split('\n', 1)[0], 120)


class TurnRunner:
    def __init__(self, state, building=False, hooks=None):
        self.state, self.building = state, building
        self.hooks = hooks or Hooks(hook_rules.default_hooks(state.spec), Context(state, 'build' if building else 'repair'))
        self.truncated, self.recoveries = 0, 0
        self.context_recoveries = 0
        self.prefix_changed = False  # A provider fallback can rewrite history before failing.
        self.reasoning_rejected = False
        self.cut_offs, self.cut_off_recoveries = 0, 0
        self.failed_commands = 0
        self.phase = 'build' if building else 'repair'
        self.last_observation = None
        self.identical_reads = self.invalid_turns = 0
        self.invalid_envelopes = self.envelope_recoveries = 0

    @property
    def reminders(self):
        return self.hooks.counts.get('repeated_call', 0)

    @property
    def repeats(self):
        return self.hooks.context.memory.get('repeated_call', {}).get('repeats', 0)

    def recover_cut_off(self, messages, step, available):
        """Retry with smaller work only while another attempt fits before the phase's reserve."""
        self.last_observation = None
        self.invalid_turns = 0
        self.invalid_envelopes = 0
        self.cut_offs += 1
        wait = CUT_OFF_WAIT_SECONDS * 2 ** (self.cut_offs - 2) if self.cut_offs > 1 else 0
        if available <= 0:
            return 'deadline'
        if self.cut_offs > MAX_CUT_OFF_TURNS:
            log.info(f'{self.phase} {step}: {self.cut_offs} replies in a row were cut off; ordinary retries exhausted')
            return 'exhausted'
        if wait >= available:
            log.info(f'{self.phase} {step}: {wait}s retry delay exceeds the {available:.0f}s left for this phase')
            return 'deadline'
        self.cut_off_recoveries += 1
        if self.cut_offs == 1 or messages[-1].get('role') != 'user' or 'did not arrive' not in str(messages[-1].get('content')):
            work = ('work on exactly one file per turn. Aim for a single complete tool call under 500 tokens: '
                'write a small working part, then extend it with edit_file in later turns'
                if self.building else 'one targeted edit_file or one small file per turn')
            messages.append({'role': 'user', 'content': CUT_OFF.format(work=work)})
        log.info(f'{self.phase} {step}: reply cut off ({self.cut_offs} in a row); '
            + (f'waiting {wait} s, then asking again' if wait else 'asking for smaller work'))
        if wait:
            llm.provider_wait(wait)
        return 'retry'

    def progress(self, step, minutes, used, spent, budget):
        """Every few steps: where the phase is, what it did and what it cost."""
        if step % PROGRESS_EVERY:
            return
        calls = self.state.calls
        tools = ', '.join(f'{name} {count}' for name, count in sorted(calls.items(), key=lambda item: -item[1]))
        log.info(f'{self.phase} progress: step {step}, {minutes:.1f} min, {sum(calls.values())} tool calls ({tools}), '
            f'{self.failed_commands} failed commands, in {log.tokens(used.get("prompt_tokens"))} '
            f'(cached {log.tokens(used.get("cached_prompt_tokens"))}) out {log.tokens(used.get("completion_tokens"))}, '
            f'{spent:.2f} of {budget:.2f} CNY')

    def _show(self, step, name, args, result):
        log.info(f'{self.phase} {step}: {describe(name, args)} -> {outcome(name, result)}')
        code = re.match(r'exit (-?\d+)', str(result)) if name == 'shell' else None
        if code and code.group(1) != '0':
            self.failed_commands += 1
            log.info(f'{self.phase} {step}: [fail] ...{log.one_line(str(result)[-FAIL_TAIL:], FAIL_TAIL)}')

    def recover_context(self, messages):
        if self.context_recoveries or not prune(messages, self.state, keep=1):
            return False
        self.context_recoveries += 1
        self.last_observation = None
        self.invalid_turns = 0
        return True

    def apply(self, choice, messages, keep_reasoning, step):
        # SDK serializers can print malformed values to stderr before validation.
        message = choice.message.model_dump(exclude_none=True, warnings=False)
        message = {k: v for k, v in message.items() if k in {'role', 'content', 'tool_calls', 'reasoning_content'}}
        if issue := tool_envelope.problem(message):
            self.invalid_envelopes += 1
            self.last_observation = None
            self.invalid_turns = self.truncated = 0
            log.record('tool_envelope_rejected', phase=self.phase, step=step,
                consecutive=self.invalid_envelopes, problem=issue)
            log.info(f'{self.phase} {step}: no tools executed: {issue}')
            messages.append({'role': 'user', 'content': 'The completed response had invalid tool-call metadata: '
                + issue + '. No calls from that response were executed or added to the conversation. '
                'Resend the intended work using complete function calls with distinct nonempty IDs, '
                'function names and string arguments.'})
            if self.invalid_envelopes >= MAX_INVALID_TOOL_TURNS:
                return 'invalid_tool_calls', False
            self.envelope_recoveries += 1
            return 'calls', False
        self.invalid_envelopes = 0
        if keep_reasoning:
            message.setdefault('reasoning_content', '')
        else:
            message.pop('reasoning_content', None)
        messages.append(message)
        log.record('build_turn' if self.building else 'agent_turn', step=step, message=message)
        calls, notices, full = message.get('tool_calls', []), [], False
        observations, malformed = [], 0
        checkpoint = self.state.revision, self.state.serial
        self.hooks.context.step = step
        for call in calls:
            name, raw = call['function']['name'], call['function']['arguments']
            try:
                args = json.loads(raw)
                if not isinstance(args, dict):
                    raise ValueError('Tool arguments must be a JSON object')
            except (ValueError, TypeError) as error:
                malformed += 1
                args, result = None, f'Tool not executed: {error}. Send complete JSON arguments in a smaller call.'
                log.info(f'{self.phase} {step}: {name} not executed: {log.one_line(error, 120)}')
            if args is not None and name == 'run_tests' and (problem := test_request_error(args)):
                # A rejected run must not update full-suite or automatic test scheduling.
                result, args = problem, None
            if args is not None:  # only argument errors are reported as such; anything else is a real failure
                args, blocked, notes = self.hooks.before_tool(name, args)
                notices += notes
                result = blocked
                if not blocked:
                    serial = self.state.serial
                    result = self.state.dispatch(name, args)
                    full = full or (name == 'run_tests' and not args.get('grep') and self.state.serial > serial)
                    result, notes = self.hooks.after_tool(name, args, result)
                    notices += notes
                    if not self.building and name in ('read_file', 'search'):
                        observations.append((name, json.dumps(args, sort_keys=True), result))
                self._show(step, name, args, result)
            messages.append({'role': 'tool', 'tool_call_id': call['id'], 'content': result})
        notices += self.hooks.turn_end()
        # All tool replies precede injected messages, including when one call's JSON was truncated.
        if notices:
            messages.append({'role': 'user', 'content': '\n'.join(notices)})
        if not calls:
            log.info(f'{self.phase} {step}: reply without tool calls: {log.one_line(message.get("content") or "", 200)}')
        if getattr(choice, 'finish_reason', None) == 'length':
            self.last_observation = None
            self.invalid_turns = 0
            log.info(f'{self.phase} {step}: reply hit the output limit')
            self.truncated += 1
            if self.truncated > MAX_TRUNCATED_TURNS:
                return 'output_limit', full
            self.recoveries += 1
            messages.append({'role': 'user', 'content': 'The previous response hit its output token limit. '
                'Only calls with complete JSON arguments were executed; their results are above. Resume '
                'the unfinished work without a recap. Write one smaller file or use a targeted edit_file; '
                'do not repeat successful writes. Send complete tool arguments.'})
            return 'truncated', full
        self.truncated = 0
        if not self.building:
            self.invalid_turns = self.invalid_turns + 1 if calls and malformed == len(calls) else 0
            if self.invalid_turns >= MAX_INVALID_TOOL_TURNS:
                return 'invalid_tool_calls', full
            signature = None
            if calls and len(observations) == len(calls) and checkpoint == (self.state.revision, self.state.serial):
                signature = (checkpoint, observations)
            self.identical_reads = self.identical_reads + 1 if signature and signature == self.last_observation else 1
            self.last_observation = signature
            if self.identical_reads >= MAX_IDENTICAL_READ_TURNS:
                return 'repeated_observation', full
        return ('calls' if calls else 'empty'), full
