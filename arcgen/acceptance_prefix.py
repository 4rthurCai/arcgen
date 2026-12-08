"""Choose an authored test prefix without adding or completing any source code."""

import re


MARK = re.compile(r'^// end-test (\S+)[ \t]*(?:\r?\n|\Z)', re.MULTILINE)
LOOKBACK = 8


def completed_prefix(partial, ids, inspect=None):
    marks = list(MARK.finditer(partial))
    if marks and not marks[-1][0].endswith('\n') and marks[-1][1] not in ids:
        marks.pop()  # The connection may have cut the next ID in half.
    completed = [mark[1] for mark in marks]
    if not marks or not set(completed).issubset(ids):
        return None
    if len(set(completed)) == len(completed):
        return partial[:marks[-1].end()], completed
    if inspect is None:
        return None
    # Some authors repeat the comment before and after a declaration. Only the
    # parser's trailing-comment evidence can resolve that ambiguity. Never align
    # normalized parser offsets against the raw reply; cut only at its own marks.
    for mark in reversed(marks[-LOOKBACK:]):
        prefix = partial[:mark.end()]
        try:
            parts = inspect(prefix)
        except Exception:
            return None  # An unavailable parser must leave ordinary recovery available.
        if not parts:
            return None  # Do not salvage around duplicate declarations or malformed code.
        bodies = list(parts['bodies'])
        if not bodies or bodies != [sid for sid in ids if sid in bodies]:
            return None
        if parts.get('marked') == bodies and mark[1] == bodies[-1]:
            return prefix, bodies
    return None
