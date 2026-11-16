"""Tool dispatch through the lifecycle hooks, and bounded truncation, cut-off and context recovery."""

import json

from arcgen import hook_rules, log
from arcgen.agent_context import prune
from arcgen.hooks import Context, Hooks

MAX_TRUNCATED_TURNS = 3
# A cut-off reply never arrives and resending it repeats the cut; ask for smaller work instead.
MAX_CUT_OFF_TURNS = 3
CUT_OFF = ('Your previous response did not arrive: the connection broke during a long reply, so none of it '
    'was applied. Keep every response short: {work}.')


class TurnRunner:
    def __init__(self, state, building=False, hooks=None):
        self.state, self.building = state, building
        self.hooks = hooks or Hooks(hook_rules.default_hooks(), Context(state, 'build' if building else 'repair'))
        self.truncated, self.recoveries = 0, 0
        self.context_recoveries = 0
        self.cut_offs, self.cut_off_recoveries = 0, 0

    @property
    def reminders(self):
        return self.hooks.counts.get('repeated_call', 0)

    @property
    def repeats(self):
        return self.hooks.context.memory.get('repeated_call', {}).get('repeats', 0)

    def recover_cut_off(self, messages):
        """After a reply the connection cut off, ask for smaller work; False once that keeps failing."""
        self.cut_offs += 1
        if self.cut_offs > MAX_CUT_OFF_TURNS:
            return False
        self.cut_off_recoveries += 1
        work = ('write exactly one file per turn, under 300 lines (split a larger file into components)'
            if self.building else 'one targeted edit_file or one small file per turn')
        messages.append({'role': 'user', 'content': CUT_OFF.format(work=work)})
        return True

    def recover_context(self, messages):
        if self.context_recoveries or not prune(messages, self.state, keep=1):
            return False
        self.context_recoveries += 1
        return True

    def apply(self, choice, messages, keep_reasoning, step):
        message = choice.message.model_dump(exclude_none=True)
        message = {k: v for k, v in message.items() if k in {'role', 'content', 'tool_calls', 'reasoning_content'}}
        if keep_reasoning:
            message.setdefault('reasoning_content', '')
        else:
            message.pop('reasoning_content', None)
        messages.append(message)
        log.record('build_turn' if self.building else 'agent_turn', step=step, message=message)
        calls, notices, full = message.get('tool_calls', []), [], False
        self.hooks.context.step = step
        for call in calls:
            name, raw = call['function']['name'], call['function']['arguments']
            try:
                args = json.loads(raw)
                if not isinstance(args, dict):
                    raise ValueError('Tool arguments must be a JSON object')
            except (ValueError, TypeError) as error:
                args, result = None, f'Tool not executed: {error}. Send complete JSON arguments in a smaller call.'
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
            messages.append({'role': 'tool', 'tool_call_id': call['id'], 'content': result})
        notices += self.hooks.turn_end()
        # All tool replies precede injected messages, including when one call's JSON was truncated.
        if notices:
            messages.append({'role': 'user', 'content': '\n'.join(notices)})
        if getattr(choice, 'finish_reason', None) == 'length':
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
        return ('calls' if calls else 'empty'), full
