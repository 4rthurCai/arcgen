"""Literal shortcut references in public prose. Never infer a binding from a command name."""

import re

from arcgen import requirements


_MODIFIERS = {'ctrl': 'Control', 'control': 'Control', 'cmd': 'Meta', 'command': 'Meta',
              'meta': 'Meta', 'alt': 'Alt', 'shift': 'Shift'}
_LETTER = r'(?:(?:' + '|'.join(_MODIFIERS) + r')\+){1,4}[a-z]'
_CHORD = re.compile(r'(?<![\w+/])' + _LETTER + r'(?![\w+/])', re.I | re.ASCII)
_ALTERNATE = re.compile(
    rf'(?P<keys>{_LETTER}(?:(?:, (?:and )?| and ){_LETTER}){{0,3}}) '
    r'(?:(?:perform|trigger|invoke)s? the same (?:action|operation|command)s?\b|'
    r'(?:is|are) equivalent to )', re.I | re.ASCII)
_EXCLUDED = re.compile(
    r"\b(?:not|no|never|cannot|without|unless|unsupported|disabled|forbidden|example|examples|"
    r"optional|optionally|hypothetical|sample|literal|instead)\b|n't\b", re.I)
_PRESS = re.compile(rf'(?:the user )?press(?:es)? (?P<key>{_LETTER})\.?', re.I | re.ASCII)
_QUOTED = re.compile(r'''"(?:\\.|[^"\\\n])*"|“[^”\n]*”|(?<!\w)'[^'\n]*'(?!\w)|\x60[^\x60\n]*\x60''')
_METHOD = r'(?:via|using|with|by pressing)'
_PASTE = re.compile(
    rf'(?:the user pastes|paste)(?: (?:the )?(?:text|caption|contents?|clipboard contents|payload|value|data))? '
    rf'{_METHOD} (?P<key>{_LETTER})\.?', re.I | re.ASCII)


def playwright(key):
    """Convert a conventional letter shortcut to a literal Playwright combination."""
    if not _CHORD.fullmatch(key):
        return None
    *parts, letter = key.lower().split('+')
    mods = [_MODIFIERS[part] for part in parts]
    if len(set(mods)) != len(parts) or mods == ['Shift']:
        return None
    return '+'.join([*mods, letter])


def equivalents(tree):
    """Keep the owning requirement. The declaration does not identify a particular step."""
    bindings = {}
    for node in tree.nodes.values():
        text = _QUOTED.sub(' ', requirements.ui_passage(node.text))
        for sentence in re.split(r'[.!?\n]', text):
            if '+' not in sentence or _EXCLUDED.search(sentence):
                continue
            # Keep only affirmative clauses that begin with a key group. Avoid
            # extracting a suffix from a platform alternative or quoted example.
            clause = sentence.rsplit(';', 1)[-1].strip()
            match = _ALTERNATE.match(clause)
            if not match:
                continue
            keys = [playwright(k[0]) for k in _CHORD.finditer(match['keys'])]
            if keys and all(keys):
                bindings[node.id] = tuple(dict.fromkeys((*bindings.get(node.id, ()), *keys)))[:8]
                if len(bindings[node.id]) == 8:
                    break
    return bindings


def context(tree):
    samples = [f"{owner} ({', '.join(keys)})" for owner, keys in list(equivalents(tree).items())[:3]]
    if not samples:
        return ''
    return ('\nSource shortcut equivalents, Playwright spelling: ' + ', '.join(samples)
            + '. Check each stated path separately from equivalent starting state and verify the resulting data. '
            'Share the operation and eligibility with its control in the active scope. Honor exact modifiers '
            'and focus. Preserve native editing, composition and already-handled keys. Cancel the browser '
            'default only for a command the app handles.')


def presses(tree):
    """Give a test author the spelling only for a stated key action in its scenario."""
    actions = {}
    for node in tree.nodes.values():
        for scenario in node.scenarios:
            steps = scenario.get('steps') or []
            if len(steps) != 1:
                continue
            when = str(requirements.unambiguous_step(steps[0]).get('when', '')).strip()
            match = _PRESS.fullmatch(when)
            if match and (value := playwright(match['key'])):
                actions[scenario['id']] = value
    return actions


def paste_key(value):
    key = playwright(value)
    if key and key.endswith('+v') and set(key.split('+')[:-1]) in (
            {'Control'}, {'Control', 'Shift'}, {'Meta'}, {'Meta', 'Shift'}):
        return key


def paste_method(when):
    """Preserve explicit gestures. Opaque keyboard steps keep their original prose only."""
    def quoted(match):
        # A payload can itself be a key name. Only a method phrase can introduce a key.
        text = match[0][1:-1]
        if _CHORD.fullmatch(text) and re.search(rf'\b{_METHOD} $', match.string[:match.start()], re.I):
            return text
        return 'text'
    clause = _QUOTED.sub(quoted, requirements.ui_passage(when)).strip()
    match = _PASTE.fullmatch(clause)
    if match and (key := paste_key(match['key'])):
        return 'key:' + key
    if re.search(r'\b(?:ctrl|control|meta|cmd|command|shift|alt)\s*\+', clause, re.I):
        return None
    menu = re.search(r'\b(?:via|using|from) (?:the |a )?(?:(?:[\w-]+ )?context )?menu\b', clause, re.I)
    return 'menu' if menu else 'either'
