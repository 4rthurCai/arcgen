"""Compact old exchanges around durable evidence and a factual working-state checkpoint."""

import json

from arcgen import config, log


def prune(messages, state, keep=6, *, warm_horizon=0):
    """Keep source instructions and six recent exchanges; archive older turns without losing references."""
    turns = [i for i, message in enumerate(messages) if message['role'] == 'assistant']
    if len(turns) <= keep:
        return False
    boundary = turns[-keep]
    if warm_horizon:
        def size(exchanges):
            return sum(len(json.dumps(m, ensure_ascii=False, separators=(',', ':'))) for m in exchanges)

        # Removing the old turns also breaks the cached prefix of the recent turns after
        # them. Exclude the last assistant reply: it was never input to a build request.
        old = size(messages[2:boundary])
        recent = size(messages[boundary:turns[-1]])
        hit = config.CACHED_INPUT_FRACTION
        if old <= 16_384 and old * warm_horizon * hit < recent * (1 - hit):
            return False
    archived = state.write_spill(json.dumps(messages[2:boundary], ensure_ascii=False, indent=2))
    before = sum(len(json.dumps(message)) for message in messages)
    checkpoint = ('Earlier exchanges were compacted. Continue from this working state; original source and '
        'ownership rules above remain authoritative. Read current source before editing it. '
        'Use remember to keep cross-file decisions, unsuccessful approaches and next steps current.\n'
        + state.context_snapshot() + '\nEarlier detailed exchanges (read_file if needed): ' + archived)
    replacement = [{'role': 'user', 'content': checkpoint}]
    if sum(len(json.dumps(m)) for m in replacement) >= sum(len(json.dumps(m)) for m in messages[2:boundary]):
        return False  # retries must actually make the request smaller
    messages[2:boundary] = replacement
    state.compactions += 1
    log.record('agent_compaction', archived=archived, before_chars=before,
        after_chars=sum(len(json.dumps(message)) for message in messages))
    return True
