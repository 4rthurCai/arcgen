"""Recognize simple authored role locators without changing their matching semantics."""

import re

CONTENT_NAMED = {"row", "cell", "gridcell", "listitem", "list", "table", "rowgroup", "columnheader", "rowheader",
    "paragraph", "generic", "term", "definition"}
CALL = re.compile(r"""getByRole\(\s*(['"])([a-z]+)\1\s*,\s*\{\s*name\s*:\s*"""
    r"""(?:(['"])((?:(?!\3)[^\\\n])*)\3|/((?:[^/\\\n]|\\.)*)/i?)\s*(?:,\s*exact\s*:\s*(true|false)\s*)?\}\s*\)""")
META = re.compile(r"(?<!\\)[\^$.*+?()\[\]{}|]")


def _key(name: str) -> str:
    return " ".join(name.split()).lower()


def _literal(match: re.Match) -> str | None:
    if match.group(3):
        return match.group(4)
    body = match.group(5)
    return None if META.search(body) else re.sub(r"\\(.)", r"\1", body)


def _exact_literal(match: re.Match) -> str | None:
    """A regex or a default substring match is not an exact source binding."""
    return match[4] if match[3] and match[6] == 'true' else None
