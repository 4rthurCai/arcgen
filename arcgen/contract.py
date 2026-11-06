"""Deterministic requirement role/name extraction and conservative JSX evidence checking."""

import json
import posixpath
import re
from pathlib import Path

from arcgen import checks

PAIR = re.compile(r'["\u201c]([^"\u201d\n]+)["\u201d]\s*[\(\uff08]\s*role\s*=\s*([a-z][a-z0-9-]*)\s*[\)\uff09]', re.I)
EXAMPLES = {
    "button": '<button>NAME</button> (even when it navigates)',
    "link": '<Link to="...">NAME</Link>',
    "region": '<section aria-label="NAME">',
    "textbox": '<input/textarea aria-label="NAME"> or an associated label',
    "dialog": '<div role="dialog" aria-label="NAME">',
    "checkbox": '<input type="checkbox"> with associated label NAME',
    "combobox": '<select aria-label="NAME">',
    "status": '<div role="status" aria-label="NAME">NAME and every action offered with it (e.g. Undo)</div>',
    "alert": '<div role="alert" aria-label="NAME">NAME</div>',
    "group": '<div role="group" aria-label="NAME">',
    "navigation": '<nav aria-label="NAME">',
}


STATE = re.compile(r'\b(current|pressed|expanded|selected|checked)=(true|false|page|step|location|date|time|mixed)\b', re.I)
ITEM_ROLES = {"region", "row", "listitem", "article"}


def _texts(node) -> list[str]:
    texts = [node.text]
    for scenario in node.scenarios:
        for step in scenario.get("steps") or []:
            texts += [str(value) for key, value in step.items() if key.lower() in {"given", "when", "then"}]
    return texts


DESTINATION = re.compile(r"\breturns? to (?:the )?([A-Z][A-Za-z]+)\b(?! list)|\b([A-Z][A-Za-z]+) list returns\b")


def extract(tree) -> list[dict]:
    pairs = []
    quoted = {name for node in tree.nodes.values() for text in _texts(node)
        for name in re.findall(r'["\u201c]([^"\u201d\n]+)["\u201d]', text)}
    for rid, node in tree.nodes.items():
        texts = _texts(node)
        for text in texts:
            pairs += [{"requirement": rid, "name": name, "role": role.lower()}
                for name, role in PAIR.findall(text)]
        # A page the source names only as a flow's destination ("returns to Shelfs") is identified by its
        # heading, spelled exactly as written. Models "correct" such words from prose rules, so make it a pair.
        # Appended after the quoted pairs so their IDs never shift.
        for text in texts:
            pairs += [{"requirement": rid, "name": name, "role": "heading", "note": "heading of the page this "
                "flow returns to (bind it on that page); spell it exactly as the source, even if it looks misspelled"}
                for match in DESTINATION.finditer(text) for name in [match[1] or match[2]]
                if name not in quoted and not any(q.startswith(name + " ") for q in quoted)]
    return pairs


def state_values(tree) -> dict[str, list[str]]:
    """ARIA state values the source names: Keep says current=true, StackOverflow current=page."""
    found = {}
    for node in tree.nodes.values():
        for text in _texts(node):
            for attribute, value in STATE.findall(text):
                found.setdefault(attribute.lower(), set()).add(value.lower())
    return {attribute: sorted(values) for attribute, values in sorted(found.items())}


def shared_items(tree) -> list[dict]:
    """Repeated items named only by a placeholder ("{title}"(role=region)) look the same in every list."""
    return [pair for pair in index(tree).values()
        if pair["role"] in ITEM_ROLES and re.fullmatch(r"\{[^{}]+\}", pair["name"])]


def shared_context(tree) -> str:
    states = state_values(tree)
    lines = [f'- aria-{attribute}: use exactly {" or ".join(json.dumps(v) for v in values)} as the source says'
        for attribute, values in states.items()]
    lines += [f'- {json.dumps(p["name"])}(role={p["role"]}) from {p["requirement"]}: EVERY module that lists these '
        'items (active, archived, trash, search, filtered lists) renders each one with this role and name '
        '(region: <section aria-label={item.title}>), with that item\'s content and controls inside.'
        for p in shared_items(tree)]
    return "\n".join(lines) or "(none)"


def index(tree) -> dict[str, dict]:
    """Stable per-requirement IDs let the spec bind source obligations without rewriting them."""
    result, seen, numbers = {}, set(), {}
    for pair in extract(tree):
        key = (pair["requirement"], pair["name"], pair["role"])
        if key in seen:
            continue
        seen.add(key)
        rid = pair["requirement"]
        numbers[rid] = numbers.get(rid, 0) + 1
        cid = f"{rid}:{numbers[rid]}"
        result[cid] = {"id": cid, **pair}
    return result


def for_module(tree, module) -> list[dict]:
    assigned = set(module.get("requirements") or [])
    ancestors = {rid for child in assigned if child in tree.nodes for rid in tree.lineage(child)}
    seen, result = set(), []
    for pair in index(tree).values():
        rid = pair["requirement"]
        if rid not in ancestors and not assigned.intersection(tree.lineage(rid)):
            continue
        key = (rid, pair["name"], pair["role"])
        if key not in seen:
            result.append(pair)
            seen.add(key)
    return result


def checklist(tree, module, pairs=None) -> str:
    pairs = for_module(tree, module) if pairs is None else pairs
    lines = [f"- {p['id']}: {json.dumps(p['name'], ensure_ascii=False)} (role={p['role']})"
        + (f" - {p['note']}" if p.get('note') else "") for p in pairs]
    roles = sorted({p["role"] for p in pairs})
    lines += [f"  {role}: {EXAMPLES.get(role, 'explicit role with accessible name NAME')}" for role in roles]
    return "\n".join(lines) or "(no explicit role annotations in the source)"


def binding_problems(spec, tree) -> list[str]:
    """Validate page/owner bindings; the model interprets location, never invents the pair."""
    pairs = index(tree)
    from arcgen.page_contract import equivalent_ids
    owners = {m['id']: equivalent_ids(tree, m) for m in spec['modules']}
    layout = next((m["id"] for m in spec["modules"] if m.get("layout")), None)
    problems, bound = [], set()
    for module in spec["modules"]:
        for page in module.get("pages") or []:
            bindings = page.get("ui", {})
            if not isinstance(bindings, dict):
                problems.append(f"{page['component']}.ui must map contract IDs to owning module IDs")
                continue
            for cid, owner in bindings.items():
                if cid not in pairs:
                    problems.append(f"{page['component']}.ui has unknown contract {cid!r}")
                    continue
                bound.add(cid)
                if not isinstance(owner, str) or (owner != layout and cid not in owners.get(owner, set())):
                    problems.append(f"{page['component']}: {cid} does not belong to owner {owner!r}")
                    continue
                if owner in {module['id'], layout}:
                    continue
                widgets = [w for w in page.get("widgets") or [] if isinstance(w, dict)
                    and w.get("module") == owner]
                if not any(cid in equivalent_ids(tree, w) for w in widgets):
                    problems.append(f"{page['component']}: {cid} needs a widget owned by {owner} on this page")
    missing = sorted(set(pairs) - bound)
    if missing:
        problems.append("UI contracts not bound to any page: " + ", ".join(missing))
    return problems


def page_scope(page, evidence, include_layout=True):
    """A page and its rendered import graph only; sibling pages never satisfy its controls."""
    paths = {f"frontend/src/pages/{page['component']}.tsx"}
    if include_layout:
        paths.add("frontend/src/components/Layout.tsx")
    while True:
        added = set()
        for item in evidence:
            imported = item.get("import_path") or ""
            if item["file"] in paths and imported.startswith("."):
                target = posixpath.normpath(posixpath.join(posixpath.dirname(item["file"]), imported))
                added.update({target, target + ".tsx", target + "/index.tsx"})
        if added.issubset(paths):
            return [item for item in evidence if item["file"] in paths]
        paths.update(added)


def _status(pair, scope):
    matching = [item for item in scope if pair["name"] in item.get("names", [])]
    if any(item.get("role") == pair["role"] for item in matching):
        return "present", matching
    dynamic = any(item.get("role") == pair["role"] and item.get("dynamic") for item in scope)
    supplied = any(pair["name"] in item.get("prop_names", []) for item in scope)
    if dynamic and ("{" in pair["name"] or supplied):
        return "unverified", matching
    return ("wrong_role" if matching else "missing"), matching


def evaluate(spec, tree, evidence: list[dict]) -> dict:
    """Bindings are page-specific static evidence, not proof of runtime states or reachability."""
    pairs = index(tree)
    records, grouped, mounts = [], {}, []
    seed_names = {str(value) for seed in spec.get('seed', []) for row in seed.get('rows', [])
        for key, value in row.items() if key in {'name', 'title', 'label'} and isinstance(value, str)}
    binding_errors = binding_problems(spec, tree)
    for module in spec["modules"]:
        for page in module.get("pages") or []:
            scope = page_scope(page, evidence)
            bindings = page.get("ui", {})
            for cid, owner in (bindings.items() if isinstance(bindings, dict) else []):
                if cid not in pairs or not isinstance(owner, str):
                    continue
                pair = pairs[cid]
                status, matching = _status(pair, scope)
                if status == 'missing' and pair['name'] in seed_names and any(
                        item.get('role') == pair['role'] and item.get('dynamic') for item in scope):
                    status = 'unverified'  # The browser must resolve a seed-backed name, not the source linter.
                records.append({**pair, "module": owner, "page": page['component'],
                    "route": page.get('route'), "status": status})
                if status in {"missing", "wrong_role"}:
                    found = ", ".join(f"{x['file']}:{x.get('line', '?')} <{x.get('tag')}> role={x.get('role')}"
                        for x in matching[:4]) or "no matching accessible name on this page or its rendered components"
                    grouped.setdefault(owner, []).append(
                        f"{cid} on {page['component']} ({page.get('route')}): {status}: "
                        f"{json.dumps(pair['name'])} must have role={pair['role']}; {found}. "
                        "Implement it in your UI on THIS page, not a sibling page or hidden dummy control.")
            # Widget mounting excludes Layout and follows wrapper components too.
            rendered = {item['file'] for item in page_scope(page, evidence, include_layout=False)}
            for widget in page.get("widgets") or []:
                path = f"frontend/src/components/{widget['module']}/{widget['component']}.tsx"
                # Effect-only widgets have no JSX evidence of their own; inspect rendered imports.
                present = any(posixpath.normpath(posixpath.join(posixpath.dirname(item['file']),
                    item.get('import_path') or '')).removesuffix('.tsx') == path.removesuffix('.tsx')
                    for item in evidence if item['file'] in rendered and item.get('import_path'))
                mounts.append({"page": page["component"], "widget": widget["component"], "present": present})
                if not present:
                    grouped.setdefault(module["id"], []).append(
                        f"{page['component']}: import ../components/{widget['module']}/{widget['component']} "
                        f"and render <{widget['component']} />. Its owner is {widget['module']}; do not duplicate its UI.")
    bound = {p['id'] for p in records}
    return {"counts": {"pairs": len(records), **{name: sum(p['status'] == name for p in records)
        for name in ("present", "missing", "wrong_role", "unverified")},
        "unmapped": len(set(pairs) - bound), "missing_widgets": sum(not m["present"] for m in mounts)},
        "extracted_pairs": len(extract(tree)), "pairs": records, "widgets": mounts, "problems": grouped,
        "binding_errors": binding_errors, "checker_error": None}


def check(output: Path, spec, tree) -> dict:
    scanner = Path(__file__).with_name("jsx_roles.cjs").resolve()
    code, text = checks.run(["node", str(scanner), str(output.resolve())], output, timeout=60)
    if code:
        return {"checker_error": text[-2000:], "problems": {}, "counts": {}}
    try:
        return evaluate(spec, tree, json.loads(text))
    except Exception as error:  # noqa: BLE001 - a checker bug must never stop compile and build
        return {"checker_error": f"{type(error).__name__}: {error}", "problems": {}, "counts": {}}
