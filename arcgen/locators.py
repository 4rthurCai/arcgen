"""Bind authored role locators to the exact role and name declared in the current input."""

import json
import re

CONTENT_NAMED = {"row", "cell", "gridcell", "listitem", "list", "table", "rowgroup", "columnheader", "rowheader",
    "paragraph", "generic", "term", "definition"}
CALL = re.compile(r"""getByRole\(\s*(['"])([a-z]+)\1\s*,\s*\{\s*name\s*:\s*"""
    r"""(?:(['"])((?:(?!\3)[^\\\n])*)\3|/((?:[^/\\\n]|\\.)*)/i?)\s*(?:,\s*exact\s*:\s*(?:true|false)\s*)?\}\s*\)""")
META = re.compile(r"(?<!\\)[\^$.*+?()\[\]{}|]")


def _key(name: str) -> str:
    return " ".join(name.split()).lower()


def _literal(match: re.Match) -> str | None:
    if match.group(3):
        return match.group(4)
    body = match.group(5)
    return None if META.search(body) else re.sub(r"\\(.)", r"\1", body)


def anchor(text: str, pairs) -> str:
    """Rewrite getByRole(role, {name}) for source (name, role) pairs to the source name with exact: true."""
    quoted: dict[tuple[str, str], set[str]] = {}
    for pair in pairs:
        if pair["role"] not in CONTENT_NAMED:
            quoted.setdefault((pair["role"], _key(pair["name"])), set()).add(" ".join(pair["name"].split()))

    def replace(match: re.Match) -> str:
        role, name = match.group(2), _literal(match)
        spellings = None if name is None else quoted.get((role, _key(name)))
        if not spellings:
            return match.group(0)
        # A source that spells one name two ways keeps the passage's spelling the test copied, or the test's call.
        written = " ".join(name.split())
        if written not in spellings and len(spellings) > 1:
            return match.group(0)
        source = written if written in spellings else next(iter(spellings))
        return f"getByRole('{role}', {{ name: {json.dumps(source)}, exact: true }})"

    return CALL.sub(replace, text)
