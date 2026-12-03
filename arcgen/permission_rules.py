"""Explicit source restrictions on interpreting role names as cumulative grants."""

import re


_LADDER = (r'(?:(?:an?|the)\s+)?(?:(?:automatic|extra|implicit)\s+){0,2}'
           r'cumulative(?:\s+permission)?\s+(?:ladder|hierarchy|grants?|levels?)\b')
NON_CUMULATIVE = re.compile(
    r'\b(?:roles?|role names)\s+(?:are\s+not\s+' + _LADDER +
    r'|(?:do|must)\s+not\s+(?:imply\s+' + _LADDER +
    r'|grant\s+(?:extra\s+operations\s+through\s+)?' + _LADDER + r'))', re.I)


def constraints(tree):
    found = {}
    for node in tree.nodes.values():
        for match in NON_CUMULATIVE.finditer(node.text):
            text = match[0].strip()
            found.setdefault(text.casefold(), {'requirement': node.id, 'text': text})
    return list(found.values())[:3]
