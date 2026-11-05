"""Bound ordinary spec modules without splitting a single repeated item's interaction surface."""

from arcgen import contract

LEAF_LIMIT = 6
COHESIVE_LIMIT = 12
CHECKLIST_LIMIT = 24


def leaves(tree, module):
    assigned = set(module.get('requirements') or [])
    return {rid for rid in tree.leaves if assigned.intersection(tree.lineage(rid))}


def problems(tree, module):
    count = len(leaves(tree, module))
    reason = module.get('cohesive_surface')
    if count > COHESIVE_LIMIT or count > LEAF_LIMIT and (not isinstance(reason, str) or not reason.strip()):
        return [f"module {module['id']} owns {count} leaf requirements; ordinary limit is {LEAF_LIMIT}. "
            'Split unrelated features. If this would split one card/row/menu and its editor/actions, keep '
            f'that surface together, explain cohesive_surface (maximum {COHESIVE_LIMIT} leaves), and the '
            'compiler will generate its components and entry files in separate calls.']
    return []


def needs_split(tree, module):
    return len(leaves(tree, module)) > LEAF_LIMIT or len(contract.for_module(tree, module)) >= CHECKLIST_LIMIT
