"""Read the requirement DSL without silently overwriting explicit YAML fields."""

from pathlib import Path

import yaml


_MERGE_KEY = object()


class _Loader(yaml.SafeLoader):
    def __init__(self, stream):
        super().__init__(stream)
        self._checked_mappings = set()

    def flatten_mapping(self, node):
        # Flattening prepends inherited pairs and mutates shared alias nodes.
        # Check only original explicit pairs, once, before any flattening.
        if id(node) not in self._checked_mappings:
            self._checked_mappings.add(id(node))
            seen = {}
            for key, _ in node.value:
                if key.tag == 'tag:yaml.org,2002:merge':
                    value = _MERGE_KEY
                elif key.tag == 'tag:yaml.org,2002:value':
                    value = key.value  # SafeConstructor treats plain '=' as a string.
                else:
                    value = self.construct_object(key)
                try:
                    hash(value)
                except TypeError:
                    continue  # Leave invalid complex keys to SafeLoader's located error.
                if value in seen:
                    first = seen[value]
                    raise yaml.constructor.ConstructorError(
                        'while reading requirement fields', node.start_mark,
                        f'Duplicate YAML mapping key {key.value!r}; first declared at '
                        f'line {first.line + 1}, column {first.column + 1}', key.start_mark)
                seen[value] = key.start_mark
        return super().flatten_mapping(node)


def load(path: Path):
    with path.open(encoding='utf-8-sig') as stream:
        return yaml.load(stream, Loader=_Loader)
