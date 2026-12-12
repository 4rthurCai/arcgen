"""Parallel per-module generation and compile repair; every call shares one cacheable prefix."""

import json
from pathlib import Path

from arcgen import contract, files, forms, imports, lint, llm, log, requirements, vision
from arcgen.parallel import parallel_map
from arcgen.spec import compact, module_files, owns, widgets_for

CONVENTIONS = """You are one engineer on a team that generates a full-stack TypeScript web application in parallel.
Write only the files assigned to you. Other engineers write the other modules at the same time.

Compiler-owned code (already exists; import it, never rewrite it)
backend (Express 5, better-sqlite3, ESM/NodeNext: relative imports END WITH ".js"):
- src/lib/util.ts: hashPassword(pw), verifyPassword(pw, stored), newToken(), nowIso(), cookies(request)
- src/lib/text-diff.ts: diffLines(base, compare) -> {chunks:[{kind,lines}], additions,deletions}.
  Chunks use equal/insert/delete; LF lines retain terminators and CR. DiffLimitError means a resource limit
  was exceeded (bounds are in the helper). Supply actual text snapshots; it does not select or store revisions.
- src/lib/path-tree.ts: findFilePathConflict(candidate, existingFilePaths) -> null or {kind,path}.
  Literal canonical relative paths; kind is the existing file's same/ancestor/descendant relation.
  InvalidFilePathError rejects noncanonical inputs. Pass one target namespace; decide operation validity
  and validate/write atomically in the app. Explicit empty directories need their own check.
- src/lib/types.ts: one <Table>Row interface per spec table; User is available when spec.auth is set
- src/routes/<module>.ts: `export function register(app: Express, db: Database.Database): void` that adds the
  module's endpoints. Imports: `import type { Express } from "express"; import type Database from "better-sqlite3";`
  Use db.prepare(sql).get/all/run with ? parameters; exact spec column names; the schema and seed rows exist
  at startup. Validate input and answer {"error": message} with 400/401/403/404/409. Never return passwords.
frontend (React 18, Vite, Tailwind v4 utility classes; imports have no extension):
- src/lib/api.ts: api<T>(method, path, body?) -> Promise<{ok, status, data, error?}> (data is parsed JSON; error = data.error)
  useDataVersion() increases after every successful change request; list it in the dependencies of an effect
  that shows data another module changes (a header count) to refetch it, instead of polling.
- src/lib/resource.ts: useApiResource<T>(url|null, identity?, refresh?) -> {data,error,status,loading,reload}.
  GET follows the resolved URL and stable non-secret account/tenant identity. Disable with null while unknown.
  Ignores stale replies. Same-scope refresh after api writes or reload defaults to "retain". Use "clear" for
  access-sensitive data. Keep drafts separate and enforce access on the server.
- src/lib/router.tsx: Link({to, ...anchorProps}) renders a real <a href>; navigate(to, {replace?}); useParams();
  useSearchParams() returns URLSearchParams itself (not a [params, setParams] tuple); useLocation()
  The query snapshot is stable until search changes. Copy with new URLSearchParams(params) before editing;
  use navigate to apply the new query to the URL.
- Dates: server and browser Date already follow the requirement clock (src/lib/clock.ts). Use new Date()
  and Date.now() normally; never hardcode today's date or read the time any other way.
- src/lib/types.ts: the same Row types (without the password column) and User
- src/App.tsx renders every route inside components/Layout.tsx (`export default function Layout({ children })`)
  and renders pages/<Component>.tsx (`export default function <Component>()`) for its route.
  Pages render only their main content; the shell (header, navigation, footer) belongs to Layout.

"""
FREE_RULES = """Use the supplied requirements and reference images to decide what to implement. For each scenario,
identify its starting state, user actions and observable result. Implement the promised ways to perform each
action in the real UI and backend. Verify each next action from the state the previous one actually leaves,
including after a rejected submission. Expose workflow entries in their stated scope with their required inputs.
Keep the source spelling, punctuation and visible formatting. Use the requested role, accessible name, owner and
state on the actual interactive element. Choose native HTML semantics where the source leaves the markup open.
Where wording is open, give a summary one stable label with its live totals. Use natural singular and plural
forms instead of "(s)" placeholders. Name an editor for the property it changes and the item when needed.
In an ARIA menu, expose commands as menu items. A persistent choice exposes its current state on the
control itself (checked checkbox, selected option or pressed toggle), including when its picker reopens.
Label every choice. Honor specified presentation, search and keyboard behavior. Use the ChoiceField popup
for in-page option lists and related configuration pickers. When markup and interaction are open, prefer
select or ChoiceField native for plain single-value fields, including two independent choices from the same list.
Verify saved and rejected edits.
Import ChoiceField from src/lib/choice with options (strings or {value,label,disabled?}), value or
defaultValue, and onValueChange. Keep an unset choice distinct from every selectable value.
Forms default to noValidate: check required business values in the application and show the source's messages.
ChoiceField's required prop marks a required popup field; the application's submit handler validates its value.
For native browser validation also set required and noValidate={false} on its form. An editable combobox needs a text input.
For a modal, mount ModalDialog from src/lib/dialog.tsx while open, name it with aria-label or aria-labelledby,
and clear its open state in onClose. Prevent onCancel for a required close confirmation. Keep modeless surfaces modeless.
When a transient menu opens a destination, dismiss that menu after navigation succeeds.
Render URL-selected views from the current URL. Keep uncommitted edits separate from saved settings.
Unless the source specifies another draft lifecycle, reopen the current record's saved mode and values,
use creation defaults for new settings, preserve unchanged values on apply and discard edits on explicit cancel.
Keep permanent navigation and per-record actions in their specified scopes. Give inputs associated labels.
Distinguish input examples, seed records and interface text. Accept caller-supplied values. For numeric
operations distinguish missing, invalid, zero and threshold-equal inputs using that operation's rules.
Apply the source's identity and uniqueness rules to stored records. When a relationship permits several
record types, resolve its link and destination permissions using the linked record's actual type and identity.
Honor an explicit selection wherever the workflow previews, submits or executes the operation.
Refresh a saved result using its specified scope, including any required reference updates after structural edits.
For metadata bound to specific members, keep only surviving associations after deletion.
Rules bound to fixed positions follow their specified positional semantics.
If a new object starts at a selected revision, persist that revision at creation. Distinguish views of
that snapshot from views the source defines as current. Resolve current details, lists and aggregates
from the same linked records after later edits, including when another session opens the object.
For copies, preserve the specified contents and reference transformations. Keep later edits independent when required.
When an operation reorders records with position-relative references, apply the specified reference rules
using each record's original and final positions. Verify both the stored expression and the recalculated result.
Keep results, errors and loading state tied to the current query, selection or submitted preview.
To cancel a superseded read, use api(path, {signal}) and ignore its aborted completion.
Preserve newer input choices. If a preview governs an action, enable it only for the current valid result.
Show an empty collection only after a successful read for that scope.
While details load, keep confirmed public navigation and still-authorized data usable for the current identity
and record. Clear reused information on denial. Expose restricted actions only after confirming access.
Handle validation, loading and failure at the action that triggered them. Validate the whole edit before
changing data or undo/redo stacks. Commit accepted edits and dependent state atomically, then refresh
affected views. Save the event's owner and value. Apply a late reply to that record;
preserve the active record and its draft if the user switched meanwhile.
Exercise different inputs and verify the specified results after navigation, reload and rejection.
Implement any required shared application state and its endpoints from the supplied requirements.
Keep the code complete and use the installed dependencies."""
CONVENTIONS += FREE_RULES + """

Respect the module ownership in the spec. Import and mount hosted widgets in the specified owner and region.
Widgets are default exports with no props and determine their visibility from the source. Keep repeated records
and their actions together. Use the declared URL parameters for shared navigation state. Read useDataVersion()
when a successful mutation affects another view. Mount shared navigation once in Layout.
""" + files.FORMAT


# Without a spec (ARC_SPEC=0) one session designs and owns every file: no widgets, owners or declared url_state.
FREE_COMPILER = """Compiler-owned code (already exists; import it, never rewrite it)
backend (Express 5, better-sqlite3, ESM/NodeNext: relative imports END WITH ".js"):
- src/lib/util.ts: hashPassword(pw), verifyPassword(pw, stored), newToken(), nowIso(), cookies(request)
- src/lib/text-diff.ts: diffLines(base, compare) -> {chunks:[{kind,lines}], additions,deletions}.
  Chunks use equal/insert/delete; LF lines retain terminators and CR. DiffLimitError means a resource limit
  was exceeded (bounds are in the helper). Supply actual text snapshots; it does not select or store revisions.
- src/lib/path-tree.ts: findFilePathConflict(candidate, existingFilePaths) -> null or {kind,path}.
  Literal canonical relative paths; kind is the existing file's same/ancestor/descendant relation.
  InvalidFilePathError rejects noncanonical inputs. Pass one target namespace; decide operation validity
  and validate/write atomically in the app. Explicit empty directories need their own check.
- src/db opens DATABASE_URL and runs src/db/tables/schema.sql at every start (use CREATE TABLE IF NOT EXISTS).
  It imports src/db/tables/seed.json: [{"table": "<table>", "rows": [{...}], "hash": []}] once per database,
  with INSERT OR IGNORE in list order; "hash" columns use hashPassword. Startup checks foreign keys at
  seed-transaction commit, allowing forward references; triggers and other constraints keep their normal timing.
  __arcgen_seed_state is compiler-owned. Restart preserves edits/deletions; to try changed seeds use a fresh scratch DB.
- src/app.ts serves /api/health and the built frontend and calls registerRoutes(app, db) from src/api/register.ts.
frontend (React 18, Vite, Tailwind v4 utility classes; imports have no extension):
- src/lib/api.ts: api<T>(method, path, body?) -> Promise<{ok, status, data, error?}> (data is parsed JSON; error = data.error)
  useDataVersion() increases after every successful change request; list it in the dependencies of an effect
  that shows data another page or component changes (a header count) to refetch it, instead of polling.
- src/lib/resource.ts: useApiResource<T>(url|null, identity?, refresh?) -> {data,error,status,loading,reload}.
  GET follows the resolved URL and stable non-secret account/tenant identity. Disable with null while unknown.
  Ignores stale replies. Same-scope refresh after api writes or reload defaults to "retain". Use "clear" for
  access-sensitive data. Keep drafts separate and enforce access on the server.
- src/lib/router.tsx: Router({routes: [{path: "/items/:id", render: () => <ItemPage />}], fallback}); Link({to,
  ...anchorProps}) renders a real <a href>; navigate(to, {replace?}); useParams(); useSearchParams() returns
  URLSearchParams itself (not a [params, setParams] tuple); useLocation()
  The query snapshot is stable until search changes. Copy with new URLSearchParams(params) before editing;
  use navigate to apply the new query to the URL.
  Pages reset local state when path parameters change. For a multi-step route such as /items/:id/:step,
  set stateParams: ["id"] on the route to keep the item's draft across steps. Query changes preserve state.
- Dates: server and browser Date already follow the requirement clock (src/lib/clock.ts). Use new Date()
  and Date.now() normally; never hardcode today's date or read the time any other way.
- src/main.tsx renders App from src/App.tsx.
Your files (starters exist; replace them): backend/src/db/tables/schema.sql and seed.json (every Given account and
record), backend/src/api/register.ts (imports and calls each route module), backend/src/routes/<feature>.ts
(`export function register(app: Express, db: Database.Database): void`, with `import type { Express } from "express";
import type Database from "better-sqlite3";`), frontend/src/App.tsx (one route per page, all inside
components/Layout.tsx), frontend/src/components/**, frontend/src/pages/** and style.css.
Use db.prepare(sql).get/all/run with ? parameters. Validate input and answer {"error": message} with
400/401/403/404/409. Never return passwords. Pages render only their main content; the shell (header,
navigation, footer) belongs to Layout."""


def _prefix(spec: dict) -> str:
    return f"Application spec (the shared contract):\n{compact(spec)}\n\n"


def _dependency_context(tree, ids):
    """Extra source only: explicit targets include their subtree, not their siblings."""
    visible = {ancestor for rid in ids for ancestor in tree.lineage(rid)}
    original = set(visible)
    pending = list(visible)
    expanded = set()
    while pending:
        rid = pending.pop()
        for target in tree.nodes[rid].dependencies:
            if target not in tree.nodes or target in expanded:
                continue
            # A target may already be visible as an ancestor without its children.
            # Keep traversal separate from source deduplication in that case.
            stack = [target]
            while stack:
                current = stack.pop()
                if current in expanded:
                    continue
                expanded.add(current)
                stack.extend(tree.nodes[current].children)
                for ancestor in tree.lineage(current):
                    if ancestor not in visible:
                        visible.add(ancestor)
                        pending.append(ancestor)
    additional = visible - original
    return [rid for rid in tree.nodes if rid in additional]


def _module_context(spec: dict, module: dict, tree, descriptions: dict) -> str:
    ids = [rid for rid in module.get("requirements") or [] if rid in tree.nodes]
    checklist = {p['id']: p for p in contract.for_module(tree, module)}
    original_ids = set(checklist)
    pairs = contract.index(tree)
    assigned = {}
    for host in spec['modules']:
        for page in host.get('pages') or []:
            for cid, owner in page.get('ui', {}).items():
                assigned.setdefault(cid, set()).add(owner)
    checklist = {cid: pair for cid, pair in checklist.items()
        if cid not in assigned or module['id'] in assigned[cid]}
    delegated = {cid: pairs[cid] for cid, owners in assigned.items() if cid in pairs and module['id'] in owners}
    ids += [pair['requirement'] for cid, pair in delegated.items() if cid not in original_ids]
    checklist.update(delegated)
    # Include descendants so a module that claims a parent requirement sees its leaves.
    expanded = []
    for rid in ids:
        stack = [rid]
        while stack:
            current = stack.pop()
            expanded.append(current)
            stack.extend(tree.nodes[current].children)
    dependencies = _dependency_context(tree, expanded)
    source_ids = expanded + dependencies
    source_label = 'Your requirements'
    dependency_note = ''
    if dependencies:
        source_label = 'Source requirements for your module and its dependencies'
        dependency_note = ('Additional dependency context only: '
            + json.dumps(dependencies, ensure_ascii=False) + '.\n'
            'These references do not assign files or UI to this module. Implement only its assigned '
            'requirements and delegated UI; keep the spec ownership and widget contracts.\n')
    references = list(dict.fromkeys(image["reference"] for rid in source_ids for ancestor in tree.lineage(rid)
        for image in tree.nodes[ancestor].images))
    paths = "\n".join(f"- {path}" for path in module_files(module, spec))
    widgets = [f"Implement {w['component']} (default export, no props), rendered on {w['page']} at "
        f"{w['route']} by module {w['host']}: {w.get('purpose', '')}. Requirements: {w['requirements']}"
        for w in widgets_for(spec, module)]
    widgets += [f"On {page['component']} ({page['route']}), import {w['component']} from "
        f"../components/{w['module']}/{w['component']} and render <{w['component']} />: {w.get('purpose', '')}"
        for page in module.get("pages") or [] for w in page.get("widgets") or []]
    index = contract.index(tree)
    bindings = [f"On {page['component']} ({page['route']}): {cid} "
        f"{json.dumps(index[cid]['name'])} (role={index[cid]['role']}), implemented by {owner}."
        for host in spec['modules'] for page in host.get('pages') or []
        for cid, owner in page.get('ui', {}).items() if cid in index
        and (owner == module['id'] or host['id'] == module['id'] or cid in original_ids)]
    url_state = [entry for entry in spec.get('url_state', [])
        if module['id'] == entry['writer'] or module['id'] in entry['readers']]
    shell = ("\nYou own the shared Layout: build the header/navigation/footer from the screenshots and the "
        "session display your requirements describe. Foreign requirement text is context for delegated "
        "layout_ui IDs only; forms and business UI still belong to their declared owners.\n" if module.get("layout") else "")
    return (f"Your module: {module['id']} - {module.get('summary', '')}\n{shell}"
        f"Write ALL of these files:\n{paths}\nYou may add helpers under frontend/src/components/{module['id']}/.\n\n"
        f"{dependency_note}{source_label}:\n{requirements.prompt(tree, source_ids)}\n"
        f"Exact role/name checklist:\n{contract.checklist(tree, module, list(checklist.values()))}\n"
        f"Page-specific UI bindings (another page never counts):\n{chr(10).join(bindings) or '(none)'}\n"
        f"Your URL state contract (writer/reader and values are fixed):\n{compact(url_state)}\n"
        f"Source-wide conventions every module follows:\n{contract.shared_context(tree)}\n"
        f"Widget contracts:\n{chr(10).join(widgets) or '(none)'}\n"
        f"Reference screenshots:\n{vision.summary(descriptions, references) or '(none)'}\n")


def _parser(module: dict, required: bool):
    check = files.checked_parse(lambda path: owns(module, path))

    def parse(text: str) -> dict[str, str]:
        result = check(text)
        missing = [path for path in module_files(module) if path not in result]
        if required and missing:
            raise ValueError(f"Missing required files: {', '.join(missing)}")
        return result
    return parse


class _Collector:
    """Persist usable output before requesting missing blocks, including across module retries."""
    def __init__(self, spec, module, output, required=True, required_paths=None, components_only=False, allowed_paths=None):
        self.module, self.output = module, output
        self.required = (module_files(module, spec) if required_paths is None else required_paths) if required else []
        self.components_only = components_only
        self.allowed_paths = allowed_paths
        self.progress = output / ".arcgen" / "generated" / f"{module['id']}.json" if required else None
        previous = json.loads(self.progress.read_text()) if self.progress and self.progress.exists() else []
        self.saved = {path for path in previous if owns(module, path) and (output / path).is_file()}

    def missing(self):
        return sorted(set(self.required) - self.saved)

    def __call__(self, text):
        accepted, problems = files.collect_blocks(text, lambda path: owns(self.module, path) and
            (self.allowed_paths is None or path in self.allowed_paths) and
            (not self.components_only or path.startswith(f"frontend/src/components/{self.module['id']}/")))
        for path, body in list(accepted.items()):
            body = accepted[path] = forms.add_no_validate(path, imports.add_missing_lib_imports(path,
                imports.fix_lib_imports(path, body, self.output), self.output, peers=accepted), self.output)
            if path.startswith('frontend/') and Path(path).suffix in lint.INTEROP_SUFFIXES:
                invalid = lint.interop_problems(body, path, self.output)
                if invalid:
                    problems.extend(invalid)
                    del accepted[path]  # Reject before writing, including during compile/browser repair.
        fresh = {path: body for path, body in accepted.items() if path not in self.saved}
        files.write(self.output, fresh)
        self.saved.update(fresh)
        if self.progress:
            self.progress.parent.mkdir(parents=True, exist_ok=True)
            self.progress.write_text(json.dumps(sorted(self.saved)), encoding="utf-8")
        if self.missing():
            problems.append(f"Missing required files; return only these files: {', '.join(self.missing())}")
        if problems:
            raise ValueError("\n".join(problems) + f"\nAlready saved (do not rewrite): {', '.join(sorted(self.saved))}")
        return sorted(self.saved)


def generate_module(spec: dict, module: dict, tree, descriptions: dict, output: Path) -> list[str]:
    collect = _Collector(spec, module, output)
    if not collect.missing():
        return sorted(collect.saved)
    user = _prefix(spec) + _module_context(spec, module, tree, descriptions)
    if collect.saved:
        user += f"\nExisting files were saved. Return ONLY these missing files: {', '.join(collect.missing())}\n"
    from arcgen import split_generation
    return split_generation.generate(spec, module, tree, output, user, CONVENTIONS, _Collector)


def generate_all(spec: dict, tree, descriptions: dict, output: Path) -> dict:
    modules = spec["modules"]
    results = parallel_map(lambda module: generate_module(spec, module, tree, descriptions, output), modules)
    report = {}
    for module, result in zip(modules, results):
        if isinstance(result, Exception):
            log.info(f"module {module['id']} failed: {result}")
            report[module["id"]] = {"status": "failed", "error": str(result)[:500]}
        else:
            report[module["id"]] = {"status": "ok", "files": result}
    return report


def owner_of(spec: dict, path: str) -> dict | None:
    return next((module for module in spec["modules"] if owns(module, path)), None)


def module_paths(spec: dict, module: dict, output: Path) -> list[str]:
    """The module's declared files plus everything currently in its components folder."""
    return module_files(module, spec) + sorted(str(path.relative_to(output)) for path in
        (output / f"frontend/src/components/{module['id']}").glob("**/*") if path.is_file())


def repair_module(spec: dict, module: dict, tree, descriptions: dict, output: Path, problems: str, label: str) -> list[str]:
    """Send the module's current files plus problems; the model returns only files it changes."""
    paths = module_paths(spec, module, output)
    current = files.format_blocks(files.read(output, dict.fromkeys(paths)))
    user = (_prefix(spec) + _module_context(spec, module, tree, descriptions)
        + f"\nCurrent files of your module:\n{current}\n\nProblems to fix:\n{problems}\n\n"
        "Return only the files you change, complete, in the block format.")
    from arcgen import split_generation
    return split_generation.repair(module, output, user, CONVENTIONS,
        lambda allowed: _Collector(spec, module, output, required=False, allowed_paths=allowed), paths, label)
