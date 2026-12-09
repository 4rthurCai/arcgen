"""Internal writer names must not collapse distinct source identities."""

from collections import Counter
import re
import unicodedata


def identity(unit):
    name, owners = unit
    return name, tuple(owners)


def file_names(tree, groups):
    # Capacity recovery can create owner-only units. Plan these before concurrent
    # writers start, even where a merged label also exists as a literal source ID.
    planned = dict.fromkeys(identity(unit) for unit in [*groups,
        *((rid, [rid]) for rid, node in tree.nodes.items() if node.scenarios)])
    bases = {}
    for key in planned:
        base = re.sub(r'[^\w.-]', '_', key[0])
        # Leave room for recursive ~part, !cut and listing-report suffixes.
        base = base.encode('utf-8')[:100].decode('utf-8', errors='ignore') or 'unit'
        bases[key] = '_' + base if base.startswith('.') else base

    def filesystem_key(value):
        return unicodedata.normalize('NFC', unicodedata.normalize('NFC', value).casefold())

    counts = Counter(filesystem_key(base) for base in bases.values())
    # '!' and '~' cannot appear in a sanitized source name; each internal suffix
    # has its own namespace. Ordinary non-colliding names keep their run order.
    return {key: base + (f'!unit{index:06d}' if counts[filesystem_key(base)] > 1 else '')
        for index, (key, base) in enumerate(bases.items(), 1)}
