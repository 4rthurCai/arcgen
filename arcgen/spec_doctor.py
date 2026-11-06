"""Deterministic repair of structural spec problems, so a large app is never lost to a fixable mistake.

Runs only after the model's own repair attempt was rejected. Each fix is mechanical and noted: tables get
their id key, seeds lose unknown columns, reserved or duplicate endpoints go, a doubly owned requirement
stays with one module, a second module claiming a page route becomes a widget on that page, unassigned
leaves join the module owning their nearest relatives, and exactly one module becomes the layout.
UI bindings are left to `bindings.autobind`."""

import copy
import re

from arcgen import contract, module_budget
from arcgen.spec import COMPONENT, IDENT, METHODS, RESERVED_PATHS, RESERVED_TABLES, TYPES, WIDGET

TYPE_ALIASES = {"BOOLEAN": "INTEGER", "BOOL": "INTEGER", "INT": "INTEGER", "BIGINT": "INTEGER",
    "FLOAT": "REAL", "DOUBLE": "REAL", "NUMERIC": "REAL", "DECIMAL": "REAL"}
LAYOUT_HINTS = ("layout", "shell", "nav", "header")


def repair(spec: dict, tree) -> tuple[dict, list[str]]:
    """Return a repaired copy of `spec` and one note per fix; the input is not modified."""
    value, notes = copy.deepcopy(spec), []
    value["modules"] = [module for module in value.get("modules") or [] if isinstance(module, dict)]
    for step in (_tables, _seed, _auth, _module_ids, _owners, _endpoints, _pages, _unassigned, _layout,
                 _widgets, _url_state):
        step(value, tree, notes)
    return value, notes


def _pascal(text: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in re.split(r"[^A-Za-z0-9]+", str(text)) if part)


def _unique(base: str, used: set, suffix: str) -> str:
    name = base if base.endswith(suffix) else base + suffix
    number = 2
    while name in used:
        name, number = f"{base.removesuffix(suffix)}{number}{suffix}", number + 1
    used.add(name)
    return name


def _claim_order(spec: dict) -> list[dict]:
    """Feature modules claim contested requirements and endpoints before the layout module."""
    return sorted(spec["modules"], key=lambda module: bool(module.get("layout")))


def _tables(spec, tree, notes):
    kept, names = [], set()
    for table in spec.get("tables") or []:
        name = table.get("name") if isinstance(table, dict) else None
        if not isinstance(name, str) or not IDENT.match(name) or name in RESERVED_TABLES or name in names:
            notes.append(f"dropped table {name!r}")
            continue
        names.add(name)
        columns, seen = [], set()
        for column in table.get("columns") or []:
            cname = column.get("name") if isinstance(column, dict) else None
            if not isinstance(cname, str) or not IDENT.match(cname) or cname in seen:
                notes.append(f"dropped column {name}.{cname}")
                continue
            seen.add(cname)
            ctype = str(column.get("type", "")).upper()
            columns.append({**column, "type": ctype if ctype in TYPES else TYPE_ALIASES.get(ctype, "TEXT")})
        if "id" not in seen:
            columns.insert(0, {"name": "id", "type": "INTEGER", "primaryKey": True})
            notes.append(f"added {name}.id INTEGER primary key")
        for column in columns:
            if column["name"] == "id":
                column.update(type="INTEGER", primaryKey=True)
            elif column.pop("primaryKey", False):
                column["notNull"] = True
                notes.append(f"{name}.{column['name']} is NOT NULL instead of a second primary key")
        kept.append({**table, "columns": columns})
    spec["tables"] = kept
    columns = {table["name"]: {column["name"] for column in table["columns"]} for table in kept}
    for table in kept:
        for column in table["columns"]:
            target, _, field = str(column.get("references") or "").partition(".")
            if column.get("references") and field not in columns.get(target, set()):
                notes.append(f"dropped reference {table['name']}.{column['name']} -> {column.pop('references')}")


def _seed(spec, tree, notes):
    tables = {table["name"]: {column["name"]: column for column in table["columns"]} for table in spec["tables"]}
    kept = []
    for seed in spec.get("seed") or []:
        columns = tables.get(seed.get("table")) if isinstance(seed, dict) else None
        if columns is None:
            notes.append(f"dropped seed for unknown table {seed.get('table') if isinstance(seed, dict) else seed!r}")
            continue
        rows = []
        for row in seed.get("rows") or []:
            if isinstance(row, dict):
                unknown = sorted(set(row) - set(columns))
                if unknown:
                    notes.append(f"seed {seed['table']}: dropped unknown columns {unknown}")
                rows.append({key: value for key, value in row.items() if key in columns})
        for name, column in columns.items():
            if name != "id" and column.get("notNull") and "default" not in column and any(name not in row for row in rows):
                column.pop("notNull")
                notes.append(f"{seed['table']}.{name} is nullable because seed rows omit it")
        kept.append({**seed, "rows": rows, "hash": [field for field in seed.get("hash") or [] if field in columns]})
    spec["seed"] = kept


def _auth(spec, tree, notes):
    auth = spec.get("auth")
    if not isinstance(auth, dict):
        if auth is not None:
            spec["auth"] = None
            notes.append("auth was not an object; set to null")
        return
    tables = {table["name"]: [column["name"] for column in table["columns"]] for table in spec["tables"]}
    if auth.get("userTable") not in tables:
        table = next((name for name in ("users", "user", "accounts") if name in tables), None)
        if table is None:
            return
        notes.append(f"auth.userTable {auth.get('userTable')!r} -> {table}")
        auth["userTable"] = table
    columns = tables[auth["userTable"]]
    for key, hints in (("loginField", ("username", "email", "login", "name")), ("passwordColumn", ("password_hash", "password"))):
        if auth.get(key) not in columns:
            choice = next((name for name in hints if name in columns), None)
            if key == "passwordColumn":
                choice = choice or next((name for name in columns if "password" in name), None)
            if choice:
                notes.append(f"auth.{key} {auth.get(key)!r} -> {choice}")
                auth[key] = choice


def _module_ids(spec, tree, notes):
    used, renamed = set(), {}
    for module in spec["modules"]:
        old = module.get("id")
        base = re.sub(r"_+", "_", re.sub(r"[^a-z0-9_]", "_", str(old or "").lower())).strip("_") or "module"
        base = base if base[0].isalpha() else f"m_{base}"
        new, number = base, 2
        while new in used:
            new, number = f"{base}_{number}", number + 1
        used.add(new)
        if new != old:
            notes.append(f"module id {old!r} -> {new!r}")
            renamed.setdefault(old, new)
        module["id"] = new
    if not renamed:
        return
    for module in spec["modules"]:
        for page in module.get("pages") or []:
            if isinstance(page, dict) and isinstance(page.get("ui"), dict):
                page["ui"] = {cid: renamed.get(owner, owner) for cid, owner in page["ui"].items()}
            for widget in page.get("widgets") or [] if isinstance(page, dict) else []:
                if isinstance(widget, dict):
                    widget["module"] = renamed.get(widget.get("module"), widget.get("module"))
    for entry in spec.get("url_state") or []:
        if isinstance(entry, dict):
            entry["writer"] = renamed.get(entry.get("writer"), entry.get("writer"))
            if isinstance(entry.get("readers"), list):
                entry["readers"] = [renamed.get(reader, reader) for reader in entry["readers"]]


def _owners(spec, tree, notes):
    owner = {}
    for module in _claim_order(spec):
        kept = []
        for rid in module.get("requirements") or []:
            if rid not in tree.nodes:
                notes.append(f"dropped unknown requirement {rid!r} from {module['id']}")
            elif rid in owner:
                notes.append(f"{rid} stays in {owner[rid]}; removed from {module['id']}")
            else:
                owner[rid] = module["id"]
                kept.append(rid)
        module["requirements"] = kept


def _endpoints(spec, tree, notes):
    seen = set()
    for module in _claim_order(spec):
        kept = []
        for endpoint in module.get("endpoints") or []:
            if not isinstance(endpoint, dict):
                continue
            method, path = str(endpoint.get("method", "")).upper(), str(endpoint.get("path", ""))
            key = f"{method} {path}"
            if method not in METHODS or not path.startswith("/api/") or path in RESERVED_PATHS or key in seen:
                notes.append(f"dropped endpoint {key} from {module['id']} (invalid, built in or declared earlier)")
                continue
            seen.add(key)
            kept.append({**endpoint, "method": method})
        module["endpoints"] = kept


def _pages(spec, tree, notes):
    hosts, used = {}, set()
    for module in spec["modules"]:
        kept = []
        for page in module.get("pages") or []:
            if not isinstance(page, dict):
                continue
            page["route"] = "/" + str(page.get("route", "")).strip().lstrip("/")
            page["ui"] = page["ui"] if isinstance(page.get("ui"), dict) else {}
            page["widgets"] = page["widgets"] if isinstance(page.get("widgets"), list) else []
            if page["route"] in hosts:
                _merge(hosts[page["route"]], module, page, tree, notes)
            else:
                hosts[page["route"]] = (module, page)
                kept.append(page)
        module["pages"] = kept
    for module in spec["modules"]:
        for page in module["pages"]:
            name = page.get("component")
            if isinstance(name, str) and COMPONENT.fullmatch(name) and name not in used:
                used.add(name)
                continue
            base = _pascal(name) if isinstance(name, str) and _pascal(name) else _pascal(page["route"]) or "Home"
            page["component"] = _unique(base, used, "Page")
            notes.append(f"page {page['route']} component {name!r} -> {page['component']}")


def _merge(host, module, page, tree, notes):
    """A second module claiming a route renders its part as a widget on the existing page."""
    host_module, host_page = host
    for cid, owner in page["ui"].items():
        host_page["ui"].setdefault(cid, owner)
    host_page["widgets"] += page["widgets"]
    if module is host_module:
        notes.append(f"merged duplicate page {page['route']} of {module['id']}")
        return
    pairs, assigned = contract.index(tree), set(module.get("requirements") or [])
    bound = sorted({pairs[cid]["requirement"] for cid, owner in page["ui"].items() if owner == module["id"]
        and cid in pairs and assigned.intersection(tree.lineage(pairs[cid]["requirement"]))})
    ids = bound or list(assigned)
    if not ids:
        notes.append(f"dropped page {page['route']} of {module['id']}: the module owns no requirements")
        return
    name = f"{_pascal(page.get('component') or module['id']).removesuffix('Page')}Widget"
    host_page["widgets"].append({"component": name, "module": module["id"], "requirements": ids,
        "purpose": f"{page.get('purpose') or module.get('summary') or module['id']} on {page['route']}; "
            "reads the route parameters itself"})
    notes.append(f"{module['id']} page {page['route']} became widget {name} on {host_page.get('component')}")


def _unassigned(spec, tree, notes):
    for leaf in tree.leaves:
        owned = {rid for module in spec["modules"] for rid in module["requirements"]}
        if not spec["modules"] or owned.intersection(tree.lineage(leaf)):
            continue
        module = _nearest(spec, tree, leaf)
        module["requirements"].append(leaf)
        notes.append(f"unassigned {leaf} -> {module['id']} (owns its nearest related requirements)")


def _nearest(spec, tree, leaf):
    for ancestor in reversed(tree.lineage(leaf)[:-1]):
        related = {rid for rid in tree.leaves if ancestor in tree.lineage(rid)}
        counts = [(len(module_budget.leaves(tree, module) & related), not module.get("layout"), -index, module)
            for index, module in enumerate(spec["modules"])]
        best = max(counts, key=lambda item: item[:3])
        if best[0]:
            return best[3]
    return next((module for module in spec["modules"] if module.get("layout")), spec["modules"][0])


def _layout(spec, tree, notes):
    modules = spec["modules"]
    flagged = [module for module in modules if module.get("layout")]
    if len(flagged) == 1 or not modules:
        return
    chosen = flagged[0] if flagged else next((module for hint in LAYOUT_HINTS for module in modules
        if hint in module["id"]), modules[0])
    for module in modules:
        module["layout"] = module is chosen
    notes.append(f"{chosen['id']} is the only layout module (was {len(flagged)})")


def _widgets(spec, tree, notes):
    modules = {module["id"]: module for module in spec["modules"]}
    used = {page["component"] for module in spec["modules"] for page in module["pages"]}
    for module in spec["modules"]:
        for page in module["pages"]:
            kept = []
            for widget in page["widgets"]:
                owner = modules.get(widget.get("module")) if isinstance(widget, dict) else None
                assigned = set((owner or {}).get("requirements") or [])
                ids = [rid for rid in widget.get("requirements") or [] if rid in tree.nodes
                    and assigned.intersection(tree.lineage(rid))] if owner else []
                if not ids:
                    notes.append(f"dropped widget {widget.get('component') if isinstance(widget, dict) else widget!r} "
                        f"on {page['component']}: no requirement of its module")
                    continue
                name = widget.get("component")
                if not isinstance(name, str) or not WIDGET.fullmatch(name) or name in used:
                    name = _unique(_pascal(name or owner["id"]).removesuffix("Widget") or "Feature", used, "Widget")
                    notes.append(f"widget {widget.get('component')!r} on {page['component']} renamed {name}")
                else:
                    used.add(name)
                kept.append({**widget, "component": name, "requirements": ids})
            page["widgets"] = kept


def _url_state(spec, tree, notes):
    modules = {module["id"] for module in spec["modules"]}
    for entry in spec.get("url_state") or []:
        if isinstance(entry, dict) and isinstance(entry.get("readers"), list):
            readers = list(dict.fromkeys(reader for reader in entry["readers"] if reader in modules))
            if readers != entry["readers"]:
                notes.append(f"url_state {entry.get('param')!r} readers {entry['readers']} -> {readers}")
                entry["readers"] = readers
