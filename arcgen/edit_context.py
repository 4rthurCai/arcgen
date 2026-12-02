"""Bounded current-source evidence for a rejected exact replacement. Never apply edits."""

import re

_IDENTIFIER = re.compile(r'[A-Za-z_$][\w$]{2,}')
_COMMON = set('const let var return function export default import from class type interface '
              'true false null undefined async await div span button input className'.split())
MAX_CHARS = 2400


def mismatch(content: str, old: str) -> str:
    count = content.count(old) if old else 0
    message = f'old must match exactly once; found {count} matches. No edit applied.'
    if not old:
        return message + ' Supply a nonempty exact source fragment.'
    lines = content.splitlines()
    positions = []
    if count:
        offset = 0
        for _ in range(min(count, 3)):
            offset = content.index(old, offset)
            positions.append(content.count('\n', 0, offset))
            offset += len(old)
        explanation = 'Exact-match locations'
    else:
        # Shared identifiers locate evidence, not a replacement candidate. Exclude common syntax
        # and bound both the number of anchors and the source scanned for a failed request.
        anchors = set(sorted(set(_IDENTIFIER.findall(old)) - _COMMON, key=lambda x: (-len(x), x))[:24])
        fragments = {line.strip() for line in old.splitlines() if line.strip()}
        ranked = []
        for i, line in enumerate(lines[:10000]):
            score = len(anchors.intersection(_IDENTIFIER.findall(line[:1000])))
            if score:
                ranked.append((line.strip() in fragments, score, i))
        ranked.sort(key=lambda item: (-item[0], -item[1], item[2]))
        for _, score, i in ranked:
            if not score or len(positions) == 3:
                break
            if all(abs(i - other) > 4 for other in positions):
                positions.append(i)
        explanation = 'Possible locations sharing identifiers; these are not exact matches'
    message += f' File has {len(lines)} lines. Read the relevant range if these excerpts are insufficient.'
    if not positions:
        return message
    message += '\n' + explanation + ' (1-based line numbers):'
    seen = set()
    # Keep relevance order: earlier weak matches must not consume the excerpt budget
    # before the closest current source line is shown.
    for position in positions:
        for i in range(max(0, position - 2), min(len(lines), position + 3)):
            if i in seen:
                continue
            seen.add(i)
            line = lines[i]
            rendered = line if len(line) <= 300 else line[:300] + ' [line truncated]'
            message += f'\n{i + 1}: {rendered}'
            if len(message) > MAX_CHARS - 80:
                return message[:MAX_CHARS - 50] + '\n[excerpt truncated; use read_file for exact text]'
    return message
