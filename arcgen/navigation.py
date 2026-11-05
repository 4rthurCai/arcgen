"""Source navigation belongs to Layout even when its business requirement belongs elsewhere."""

import re
from arcgen import contract

LOCATION = re.compile(r'\b(?:(?:in|within|inside)\s+(?:the\s+)?(?:navigation|sidebar)|'
    r'(?:navigation|sidebar)\s+(?:bar|menu|contains|displays|includes|provides)|'
    r'navbar|nav\s+bar|header|footer|top[- ]right(?:\s+user)?(?:\s+area)?)\b', re.I)


def source_ids(tree) -> set[str]:
    """Use the clause around a quoted pair, not every control mentioned in a navigation requirement."""
    result = set()
    for pair in contract.index(tree).values():
        text = tree.nodes[pair['requirement']].text
        for match in contract.PAIR.finditer(text):
            if match.group(1) != pair['name'] or match.group(2).lower() != pair['role']:
                continue
            start = max(text.rfind('.', 0, match.start()), text.rfind('\n', 0, match.start())) + 1
            end = text.find('.', match.end())
            clause = text[start:end if end >= 0 else len(text)]
            # A navigation link can open a form; its inputs belong to that form, not the shell.
            form = re.search(r'\b(?:opens?|contains?|containing)\b', clause, re.I)
            if form and match.start() - start > form.start():
                clause = clause[form.end():]
            if pair['role'] == 'navigation' or LOCATION.search(clause):
                result.add(pair['id'])
    return result


def normalize(spec, tree) -> None:
    layout = next((m['id'] for m in spec['modules'] if m.get('layout')), None)
    if not layout:
        return
    pairs = contract.index(tree)
    ids = source_ids(tree)
    # The same source name/role elsewhere must not produce a second copy in the body.
    keys = {(pairs[cid]['name'], pairs[cid]['role']) for cid in ids}
    ids.update(cid for cid, pair in pairs.items() if (pair['name'], pair['role']) in keys)
    spec['layout_ui'] = sorted(ids)
    for module in spec['modules']:
        for page in module.get('pages') or []:
            if not isinstance(page.get('ui'), dict):
                page['ui'] = {}
            page['ui'].update({cid: layout for cid in ids})
