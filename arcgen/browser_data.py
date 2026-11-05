"""Build deterministic browser probes from the source contract and the generated schema."""

import re
from arcgen import contract


def singular(word):
    word = word.lower()
    if word.endswith('ies'):
        return word[:-3] + 'y'
    if word.endswith('ves'):
        return word[:-3] + 'f'
    return word[:-1] if word.endswith('s') and not word.endswith('ss') else word


def data_table(pair, tree, spec):
    """Prefer the placeholder and requirement title; prose is a weaker tie-breaker."""
    node = tree.nodes[pair['requirement']]
    placeholders = re.findall(r'\{([^}]+)\}', pair['name'])
    if placeholders and not any(re.search(r'\b(?:name|title|label)\b', p) for p in placeholders):
        return None  # Search keywords and other transient values are not seeded business names.
    scores = []
    for table in spec.get('tables', []):
        columns = {column['name'] for column in table.get('columns', [])}
        if columns and not (columns & {'name', 'title', 'label'} or {'item_type', 'item_id'} <= columns
                or {'entity_type', 'entity_id'} <= columns):
            continue  # A join table such as item_labels is not a named item collection.
        words = {singular(w) for w in re.findall(r'[a-z]+', table['name'].lower())}
        score = 20 * len(columns & set(' '.join(placeholders).split()) & {'name', 'title', 'label'})
        for text, weight in [(pair['name'], 10), (node.name, 5), (node.text, 1)]:
            tokens = {singular(w) for w in re.findall(r'[a-z]+', text.lower())}
            score += len(tokens & words) * weight
        if score:
            scores.append((score, table['name']))
    scores.sort(reverse=True)
    if not scores or len(scores) > 1 and scores[0][0] == scores[1][0]:
        return None
    return scores[0][1]


def item_scope(pair, regions, text):
    """Only identity-bearing controls (or their menu choices) inherit an item's region."""
    for region in regions:
        placeholders = re.findall(r'\{([^}]+)\}', region['name'])
        if not placeholders or not all(re.search(r'\b(?:name|title|label)\b', p) for p in placeholders):
            continue
        if any('{' + p + '}' in pair['name'] for p in placeholders):
            return region['name']
        if pair['role'] == 'menuitem' and re.search(r'(?:actions|controls).*?scoped.*?region', text, re.I):
            return region['name']
    return None


def manifest(spec, tree):
    pairs = contract.index(tree)
    pages = []
    for module in spec['modules']:
        for page in module.get('pages') or []:
            probes = []
            for cid, owner in page.get('ui', {}).items():
                if cid not in pairs:
                    continue
                pair = pairs[cid]
                text = tree.nodes[pair['requirement']].text
                regions = [p for p in pairs.values() if p['role'] == 'region'
                    and (p['requirement'] == pair['requirement'] or p['name'] in text)]
                item_region = item_scope(pair, regions, text)
                region_names = {p['name'] for p in regions if '{' not in p['name']}
                region = next(iter(region_names)) if len(region_names) == 1 and not item_region else None
                probes.append({**pair, 'owner': owner, 'layout': cid in spec.get('layout_ui', []),
                    'draft_only': bool(re.search('draft', tree.nodes[pair['requirement']].name, re.I)
                        and not re.search('publish', text, re.I)),
                    'table': data_table(pair, tree, spec) if '{' in pair['name'] or item_region else None,
                    'item_region': item_region, 'region': region if '{' in pair['name'] else None,
                    'alternative_link': bool(re.search(r'equivalent link|or (?:a |the )?link', text, re.I)),
                    'requirement_text': text})
            pages.append({**page, 'owner': module['id'], 'probes': probes})
    return {'spec': spec, 'pages': pages}
