"""Reserve source identities before naming anonymous requirements and scenarios."""


def source_ids(root):
    declared = {'requirement': {}, 'scenario': {}}

    def remember(value, kind, location, identities=None):
        if value is None or value == '':
            return
        if not isinstance(value, (str, int)) or isinstance(value, bool):
            raise ValueError(f'{kind.title()} ID at {location} must be a string or integer')
        key = str(value)
        if kind == 'scenario' and any(char.isspace() for char in key):
            raise ValueError(f'Scenario ID {key!r} at {location} must not contain whitespace')
        identities = declared[kind] if identities is None else identities
        first = identities.get(key)
        if first is not None:
            raise ValueError(f'Duplicate {kind} ID {key!r} at {location}; first declared at {first}')
        identities[key] = location

    def records(value, location):
        if value is None:
            return []
        if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
            raise ValueError(f'{location} must be a list of objects')
        return value

    def walk(node, location, ancestors):
        if id(node) in ancestors:
            raise ValueError(f'Cyclic requirement tree at {location}')
        remember(node.get('id'), 'requirement', location)
        dependencies = node.get('dependencies')
        if dependencies is not None:
            if not isinstance(dependencies, list):
                raise ValueError(f'{location}.dependencies must be a list of requirement IDs')
            for i, dependency in enumerate(dependencies):
                if (not isinstance(dependency, (str, int)) or isinstance(dependency, bool) or dependency == ''):
                    raise ValueError(f'Dependency ID at {location}.dependencies[{i}] must be a nonempty string or integer')
        for i, scenario in enumerate(records(node.get('scenarios'), location + '.scenarios')):
            origin = f'{location}.scenarios[{i}]'
            remember(scenario.get('id'), 'scenario', origin)
            steps = {}
            for j, step in enumerate(records(scenario.get('steps'), origin + '.steps')):
                remember(step.get('id'), 'step', f'{origin}.steps[{j}]', steps)
        for i, child in enumerate(records(node.get('children'), location + '.children')):
            walk(child, f'{location}.children[{i}]', ancestors | {id(node)})

    walk(root, 'root', set())
    return set(declared['requirement']), set(declared['scenario'])
