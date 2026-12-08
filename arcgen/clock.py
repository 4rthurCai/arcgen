"""Explicit requirement clocks shared by the server, browser and acceptance fixture.

Record timestamps and local deadlines remain source data, not replacements for Date.
The matched clock clause owns both the instant and its fixed/advancing mode.
"""

from datetime import datetime
import re

INSTANT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)")
_ACTOR = r"(?:application|app|client|server|evaluator|system)"
_JOIN = r"(?:\s*[/,]\s*(?:and\s+)?|\s+(?:and\s+)?)"
_ACTORS = rf"{_ACTOR}(?:{_JOIN}{_ACTOR})*"
_SCOPE = rf"(?:shared|global|benchmark|{_ACTOR})"
_MODIFIER = r"(?:fixed|advancing|UTC)"
_CLOCK = rf"(?:{_MODIFIER}\s+)*{_SCOPE}(?:{_JOIN}(?:{_SCOPE}|{_MODIFIER}))*\s+(?:clock|time)"
_AT = (r"(?:\s+(?:(?:is\s+)?(?:fixed|set)\s+)?(?:at|to)\s+"
       r"|\s+(?:starts?|starting|begins?|beginning|advances?|advancing)\s+(?:at|from)\s+"
       r"|\s+is\s+|\s*[:=]\s*|\s+)")
_BINDING = re.compile(
    rf"\b(?P<binding>{_CLOCK}{_AT}|{_ACTORS}\s+uses?\s+(?:the\s+)?"
    rf"(?:{_MODIFIER}\s+)*(?:clock|time)\s+|(?P<startup>{_ACTORS}\s+starts?\s+(?:at|from)\s+))"
    rf"[`\"']?(?P<instant>{INSTANT.pattern})(?![\w:+-])", re.I)
_NONDECLARATION = re.compile(r"\b(?:no|not|never|without|ignore|if|unless|when)\b(?:\s+\w+){0,3}\s*$", re.I)


def _from(text: str) -> dict | None:
    for match in _BINDING.finditer(text):
        if _NONDECLARATION.search(text[max(0, match.start() - 80):match.start()]):
            continue
        if match['startup']:
            # A service's scheduled startup is not a clock declaration. This form
            # must explicitly synchronize the application/runtime with its evaluator.
            actors = set(re.findall(_ACTOR, match['startup'].lower()))
            if 'evaluator' not in actors or len(actors) < 2:
                continue
        instant = match['instant']
        try:
            datetime.fromisoformat(instant.upper().replace('Z', '+00:00'))
        except ValueError:
            continue
        fixed = re.search(r'\bfixed\b', match['binding'], re.I) or re.match(r'\s*\(fixed\)', text[match.end():], re.I)
        return {'start': instant, 'mode': 'fixed' if fixed else 'advance'}
    return None


def extract(tree) -> dict | None:
    """First explicit clock binding in the root, else another requirement; None if absent."""
    root = tree.nodes[tree.root]
    found = _from(root.text or "")
    if found:
        return found
    for node in tree.nodes.values():
        found = _from(node.text or "")
        if found:
            return found
    return None


def config_ts(clock: dict | None) -> str:
    import json
    return ("// Compiler-owned: the requirement clock (null = real time). lib/clock.ts applies it to Date.\n"
            f"export const CLOCK: {{ start: string; mode: \"fixed\" | \"advance\" }} | null = {json.dumps(clock)};\n")
