"""Tool dispatch, bounded truncation recovery and advisory repeated-call detection."""

import json

from arcgen import log
from arcgen.agent_context import prune

MAX_TRUNCATED_TURNS = 3
# A reply the proxy cut off (a stream broken after minutes, a slow 502) never arrives, so resending the same
# request only repeats it: full ctrip 05c0ee79bd76 resent one two-file build turn twice (about 640 s each) and
# then ended the whole build with 13 stub modules. Ask for a smaller reply instead, a few times in a row.
MAX_CUT_OFF_TURNS = 3
CUT_OFF = ('Your previous response did not arrive: the connection broke during a long reply, so none of it '
    'was applied. Keep every response short: {work}.')


class TurnRunner:
    def __init__(self, state, building=False):
        self.state, self.building = state, building
        self.key, self.repeats = None, 0
        self.truncated, self.recoveries, self.reminders = 0, 0, 0
        self.context_recoveries = 0
        self.cut_offs, self.cut_off_recoveries = 0, 0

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
        for call in calls:
            name, raw = call['function']['name'], call['function']['arguments']
            try:
                args = json.loads(raw)
                if not isinstance(args, dict):
                    raise ValueError('Tool arguments must be a JSON object')
                key = (name, json.dumps(args, sort_keys=True, ensure_ascii=False))
                if self.building and name in ('run_tests', 'dispute_test'):
                    result = 'The UI tests run after the build; write the remaining files and use check first.'
                else:
                    serial = self.state.serial
                    result = self.state.dispatch(name, args)
                    full = full or (name == 'run_tests' and not args.get('grep') and self.state.serial > serial)
            except (ValueError, TypeError) as error:
                result = f'Tool not executed: {error}. Send complete JSON arguments in a smaller call.'
                key = (name, str(raw))
            messages.append({'role': 'tool', 'tool_call_id': call['id'], 'content': result})
            # Bookkeeping does not hide a loop; successful source changes reset the repeated-call identity.
            if name != 'remember':
                key = (*key, self.state.revision)
                self.repeats = self.repeats + 1 if key == self.key else 1
                self.key = key
                if self.repeats in (3, 5, 8):
                    self.reminders += 1
                    notices.append(f'{name} repeated {self.repeats} times with identical arguments and no '
                        'source change. Inspect its previous result; choose another diagnostic or fix. '
                        'Repeat only if new evidence justifies it.')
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
