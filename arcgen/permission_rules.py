"""Explicit source restrictions on interpreting role names as cumulative grants."""

import re

from arcgen import requirements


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


_LOCAL_SIGN_OUT = re.compile(
    r'\b(?:sign(?:ing)?[ -]?out|log(?:ging)?[ -]?out)\s+'
    r'(?:affects?|ends?|invalidates?|revokes?|terminates?)\s+only\s+'
    r'(?:the\s+)?(?:current|active)\s+(?:browser\s+|web\s+)?session\b', re.I)


def local_sign_out(tree):
    """Quote an explicit single-session rule. A logout label alone says nothing about scope."""
    for node in tree.nodes.values():
        for sentence in re.split(r'(?<=[.!?;])\s+', requirements.ui_passage(node.text)):
            match = _LOCAL_SIGN_OUT.search(sentence)
            if match and not re.search(r"\?|\b(?:no|never|not|if|unless|except|example|may|might)\b|n't\b",
                                       sentence, re.I):
                return {'requirement': node.id, 'text': ' '.join(match[0].split())}
    return None
