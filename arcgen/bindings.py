"""Deterministic repair of page/widget bindings, so a spec with sound tables and modules is never lost."""

from arcgen import contract
from arcgen.spec import WIDGET


def _pascal(text: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in text.replace("-", "_").split("_") if part)


def _valid_widgets(spec: dict, tree) -> None:
    """Drop malformed or duplicate widgets; their bindings are rebound below."""
    modules = {module["id"]: module for module in spec["modules"]}
    names = {page.get("component") for module in spec["modules"] for page in module.get("pages") or []}
    for module in spec["modules"]:
        for page in module.get("pages") or []:
            kept = []
            for widget in page.get("widgets") if isinstance(page.get("widgets"), list) else []:
                name = widget.get("component") if isinstance(widget, dict) else None
                owner = modules.get(widget.get("module")) if isinstance(widget, dict) else None
                ids = widget.get("requirements") if isinstance(widget, dict) else None
                assigned = set((owner or {}).get("requirements") or [])
                if (isinstance(name, str) and WIDGET.fullmatch(name) and name not in names and owner
                        and isinstance(ids, list) and ids and all(rid in tree.nodes
                        and assigned.intersection(tree.lineage(rid)) for rid in ids)):
                    names.add(name)
                    kept.append(widget)
            page["widgets"] = kept


def _home_page(module: dict, spec: dict) -> dict | None:
    pages = module.get("pages") or []
    if pages:
        return pages[0]
    hosting = next((page for host in spec["modules"] for page in host.get("pages") or []
        if any(widget["module"] == module["id"] for widget in page.get("widgets") or [])), None)
    if hosting is not None:  # a widget-only module's UI goes where its widget already renders
        return hosting
    layout = next((m for m in spec["modules"] if m.get("layout") and m.get("pages")), None)
    return layout["pages"][0] if layout else next((p for m in spec["modules"] for p in m.get("pages") or []), None)


def autobind(spec: dict, tree) -> list[str]:
    """Keep valid bindings; bind every other source pair to a page its owner can render. Returns notes."""
    from arcgen import page_contract
    page_contract.normalize(spec, tree)
    _valid_widgets(spec, tree)
    pairs = contract.index(tree)
    owners = {module['id']: page_contract.equivalent_ids(tree, module) for module in spec['modules']}
    layout = next((module["id"] for module in spec["modules"] if module.get("layout")), None)
    notes, bound = [], set()
    for module in spec["modules"]:
        for page in module.get("pages") or []:
            ui = page.get("ui") if isinstance(page.get("ui"), dict) else {}
            widget_ids = {w['module']: page_contract.equivalent_ids(tree, w) for w in page['widgets']}
            kept = {cid: owner for cid, owner in ui.items() if cid in pairs and isinstance(owner, str)
                and (owner == layout or cid in owners.get(owner, set()))
                and (owner in {module["id"], layout} or cid in widget_ids.get(owner, set()))}
            notes += [f"dropped {page.get('component')}.ui[{cid}]" for cid in set(ui) - set(kept)]
            page["ui"] = kept
            bound.update(kept)
    for cid in sorted(set(pairs) - bound):
        owner = next((module for module in spec['modules']
            if cid in {p['id'] for p in contract.for_module(tree, module)}), None)
        if owner is None:
            continue
        page = _home_page(owner, spec)
        if page is None:
            continue
        host = next(module for module in spec["modules"] if page in (module.get("pages") or []))
        if owner["id"] not in {host["id"], layout}:
            requirement = pairs[cid]["requirement"]
            widget = next((w for w in page["widgets"] if w["module"] == owner["id"]), None)
            if widget is None:
                name = f"{_pascal(owner['id'])}Auto{len(page['widgets']) + 1}Widget"
                page["widgets"].append({"component": name, "module": owner["id"], "purpose": "requirement UI",
                    "requirements": [requirement]})
            elif requirement not in widget["requirements"]:
                widget["requirements"] = [*widget["requirements"], requirement]
        page["ui"][cid] = owner["id"]
        notes.append(f"bound {cid} to {page['component']} for {owner['id']}")
    page_contract.normalize(spec, tree)
    return notes
