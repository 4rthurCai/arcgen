"""The requirement clock: the server, the browser and our tests all follow it (borrowed from cirno).

Sources state it as "the application, server and evaluator use the fixed UTC time T" (stackoverflow, root)
or "Dates and time-dependent content use UTC and the shared clock T" (BookStack, in leaves). Our acceptance
fixture only knew the second form, and the generated server always used the real time."""

import re

INSTANT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")
WORDS = ("clock", "time", "evaluator")


def _from(text: str) -> dict | None:
    for sentence in re.split(r"(?<=[.;])\s+|\n+", text):
        instants = INSTANT.findall(sentence)
        lowered = sentence.lower()
        if instants and any(word in lowered for word in WORDS):
            return {"start": instants[0], "mode": "fixed" if "fixed" in lowered else "advance"}
    return None


def extract(tree) -> dict | None:
    """The first clock sentence of the root description, else of any requirement; None when there is none."""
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
