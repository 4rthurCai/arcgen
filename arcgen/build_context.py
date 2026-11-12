"""Whole-app work order: source evidence once, with a compact file/ownership index."""

from arcgen import contract, requirements, vision
from arcgen.spec import module_files, widgets_for


def render(spec, tree, descriptions):
    """One engineer sees the entire source; module boundaries need no repeated ancestor text."""
    modules = sorted(spec['modules'], key=lambda module: not module.get('layout'))
    orders, mounts = [], []
    for module in modules:
        orders.append(f"Module {module['id']}: requirements {', '.join(module.get('requirements') or []) or '(none)'}")
        orders.extend(f'- {path}' for path in module_files(module, spec))
        orders.append(f"Helpers: frontend/src/components/{module['id']}/")
        for widget in widgets_for(spec, module):
            mounts.append(f"- {widget['host']}: mount {widget['component']} from "
                f"frontend/src/components/{module['id']}/{widget['component']}.tsx on "
                f"{widget['page']} ({widget['route']}): {widget.get('purpose', '')}")

    return ('Build every module in the global spec. Requirements below are shared source evidence, not '
        'separate copies to implement per module. A module assigned a parent requirement also implements '
        'its descendants. Page-specific ui bindings and layout_ui in the spec determine control ownership; '
        'foreign requirement text does not transfer forms or business UI to Layout. The spec also fixes '
        'endpoints and url_state writers/readers.\n\n'
        'Source requirements (complete, including every scenario):\n' + requirements.render(tree)
        + '\nExact role/name index (IDs used by the spec page ui bindings):\n'
        + contract.checklist(tree, {}, list(contract.index(tree).values()))
        + '\n\nSource-wide conventions:\n' + contract.shared_context(tree)
        + '\n\nReference screenshots (one description per image; requirement references identify its scope):\n'
        + (vision.summary(descriptions, tree.image_references()) or '(none)')
        + '\n\nModule file ownership (write every listed file):\n' + '\n'.join(orders)
        + '\n\nWidget mounts (default exports, no props; render once in the owning page region):\n'
        + ('\n'.join(mounts) or '(none)'))
