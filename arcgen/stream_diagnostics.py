"""Bounded syntax counts for an unfinished response, never a tool-dispatch decision."""

from itertools import islice
import json


MAX_SLOTS = 8
MAX_CHARACTERS = 64 * 1024


class _NonJSONConstant(ValueError):
    pass


def _constant(_):
    raise _NonJSONConstant()


def argument_counts(slots, arguments):
    """Count actual slots using whole argument strings; names, IDs and values never leave this function.

    Objects need not contain any required field. Number values are irrelevant to
    syntax, so neither huge integers nor exponents require numeric conversion.
    Resource/inspection failures stay uninspected, not proof of invalid JSON.
    """
    result = dict(slots=slots, objects=0, other_values=0, invalid_json=0, uninspected=slots)
    remaining = MAX_CHARACTERS
    try:
        for raw in islice(arguments, min(slots, MAX_SLOTS)):
            if not isinstance(raw, str) or len(raw) > remaining:
                continue
            remaining -= len(raw)
            try:
                value = json.loads(raw, parse_int=lambda _: 0, parse_float=lambda _: 0, parse_constant=_constant)
            except (json.JSONDecodeError, _NonJSONConstant):
                result['invalid_json'] += 1
            except Exception:
                continue
            else:
                result['objects' if isinstance(value, dict) else 'other_values'] += 1
            result['uninspected'] -= 1
    except Exception:
        pass  # Optional diagnostics must not replace the original transport failure.
    return result
