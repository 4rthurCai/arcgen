"""Compact model-visible test evidence without changing authoritative reports."""

import copy
import json
import re

ANSI = re.compile(r'\x1b\[[0-9;]*m')
REPORTER_FIELDS = frozenset({'stack', 'snippet', 'location'})


def _error(value, group, message):
    if not isinstance(value, dict):
        return value
    kept = {key: item for key, item in value.items() if key not in REPORTER_FIELDS}
    if isinstance(value.get('cause'), dict):
        kept['cause'] = _error(value['cause'], group, message)
    text = kept.get('message')
    if ('group_error' not in kept and isinstance(text, str) and isinstance(message, str)
            and ANSI.sub('', text) == ANSI.sub('', message)):
        kept.pop('message')
        kept['group_error'] = group
    # A stack-only error is still a failed step, not a successful observation.
    return kept or ({'recorded': True} if value else {})


def _steps(values, group, message):
    if not isinstance(values, list):
        return
    for step in values:
        if not isinstance(step, dict):
            continue
        if 'error' in step:
            step['error'] = _error(step['error'], group, message)
        _steps(step.get('steps'), group, message)


def report(result):
    """Keep outcomes and observations; reference only byte-equal uncoloured prose.

    Reporter metadata is removed only inside step errors (including causes).
    Application error payloads, grouped Expected/Received values and distinct
    nested error messages remain verbatim. Raw report objects are never mutated.
    """
    view = copy.deepcopy(result)
    if not isinstance(view, dict) or not isinstance(view.get('tests'), dict):
        return view
    errors = view.get('errors')
    for row in view['tests'].values():
        if not isinstance(row, dict):
            continue
        group = row.get('error')
        message = errors.get(group) if isinstance(errors, dict) and isinstance(group, str) else None
        _steps(row.get('steps'), group, message)
    return view


def dumps(result):
    return json.dumps(report(result), ensure_ascii=False, indent=2)
