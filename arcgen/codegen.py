"""Parallel per-module generation and compile repair; every call shares one cacheable prefix."""

from pathlib import Path

from arcgen import files, llm, log, requirements, vision
from arcgen.parallel import parallel_map
from arcgen.spec import compact, module_files, owns

CONVENTIONS = """You are one engineer on a team that generates a full-stack TypeScript web application in parallel.
Write only the files assigned to you. Other engineers write the other modules at the same time.

Compiler-owned code (already exists; import it, never rewrite it)
backend (Express 5, better-sqlite3, ESM/NodeNext: relative imports END WITH ".js"):
- src/lib/util.ts: hashPassword(pw), verifyPassword(pw, stored), newToken(), nowIso(), cookies(request)
- src/lib/types.ts: one <Table>Row interface per spec table (e.g. users -> UsersRow) and User
- src/lib/session.ts (only when spec.auth): currentUser(db, request): User | null;
  verifyCredentials(db, login, password, fields?: string[]): User | null; createSession(db, response, userId);
  destroySession(db, request, response); requireUser(db) middleware (sets response.locals.user).
  Built in: GET /api/session -> {"user": User | null}; POST /api/logout.
- src/routes/<module>.ts: `export function register(app: Express, db: Database.Database): void` that adds the
  module's endpoints. Imports: `import type { Express } from "express"; import type Database from "better-sqlite3";`
  Use db.prepare(sql).get/all/run with ? parameters; exact spec column names; the schema and seed rows exist
  at startup. Validate input and answer {"error": message} with 400/401/403/404/409. Never return passwords.
frontend (React 18, Vite, Tailwind v4 utility classes; imports have no extension):
- src/lib/api.ts: api<T>(method, path, body?) -> Promise<{ok, status, data}> (data is parsed JSON; on errors data.error)
- src/lib/router.tsx: Link({to, ...anchorProps}) renders a real <a href>; navigate(to, {replace?}); useParams();
  useSearchParams(); useLocation()
- src/lib/session.tsx (only when spec.auth): useSession() -> {user, status: "loading" | "ready", refresh(), setUser(user), logout()}
- src/lib/types.ts: the same Row types (without the password column) and User
- src/App.tsx renders every route inside components/Layout.tsx (`export default function Layout({ children })`)
  and renders pages/<Component>.tsx (`export default function <Component>()`) for its route.
  Pages render only their main content; the shell (header, navigation, footer) belongs to Layout.

Accessibility contract: hidden end-to-end tests use Playwright getByRole / getByLabel / getByText with exact names.
- Use the exact visible text from the requirements and screenshots for headings, links, buttons, labels and
  placeholders, keeping capitalization and punctuation. When the requirement quotes a name, use it verbatim.
- Every input, select and textarea has a <label htmlFor> with the exact label text (or aria-label when nothing
  is visible). Date fields are <input type="text" placeholder="YYYY-MM-DD"> unless a picker is required.
  Password fields are type="password". Dropdowns are native <select>. Radio groups are
  <div role="radiogroup" aria-label="..."> containing labelled radio inputs.
- Navigation uses <Link to> (anchors with href); actions use <button type=...>.
- Errors and validation messages render in an element with role="alert"; success notices use role="status".
- Do not render two different controls with the same accessible name on one page.
- While useSession().status is "loading", render neither signed-in nor signed-out controls.
- After login, registration or logout, update the session (setUser / refresh / logout) before navigating.
- Data must persist in SQLite through the API; never keep business state only in the browser.
Keep code compact and complete: no placeholder logic, no tests, no new npm dependencies.

""" + files.FORMAT


def _prefix(spec: dict) -> str:
    return f"Application spec (the shared contract):\n{compact(spec)}\n\n"


def _module_context(spec: dict, module: dict, tree, descriptions: dict) -> str:
    ids = [rid for rid in module.get("requirements") or [] if rid in tree.nodes]
    # Include descendants so a module that claims a parent requirement sees its leaves.
    expanded = []
    for rid in ids:
        stack = [rid]
        while stack:
            current = stack.pop()
            expanded.append(current)
            stack.extend(tree.nodes[current].children)
    references = list(dict.fromkeys(image["reference"] for rid in expanded for ancestor in tree.lineage(rid)
        for image in tree.nodes[ancestor].images))
    paths = "\n".join(f"- {path}" for path in module_files(module))
    shell = ("\nYou own the shared Layout: build the header/navigation/footer from the screenshots and the "
        "session display your requirements describe.\n" if module.get("layout") else "")
    return (f"Your module: {module['id']} - {module.get('summary', '')}\n{shell}"
        f"Write ALL of these files:\n{paths}\nYou may add helpers under frontend/src/components/{module['id']}/.\n\n"
        f"Your requirements:\n{requirements.render(tree, expanded)}\n"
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


def generate_module(spec: dict, module: dict, tree, descriptions: dict, output: Path) -> list[str]:
    user = _prefix(spec) + _module_context(spec, module, tree, descriptions)
    log.record("module_prompt", module=module["id"], system=CONVENTIONS, user=user)
    written = llm.ask_text(CONVENTIONS, user, f"module {module['id']}", _parser(module, required=True))
    files.write(output, written)
    return list(written)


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


def repair_module(spec: dict, module: dict, tree, descriptions: dict, output: Path, problems: str, label: str) -> list[str]:
    """Send the module's current files plus problems; the model returns only files it changes."""
    paths = module_files(module) + sorted(str(path.relative_to(output)) for path in
        (output / f"frontend/src/components/{module['id']}").glob("**/*") if path.is_file())
    current = files.format_blocks(files.read(output, paths))
    user = (_prefix(spec) + _module_context(spec, module, tree, descriptions)
        + f"\nCurrent files of your module:\n{current}\n\nProblems to fix:\n{problems}\n\n"
        "Return only the files you change, complete, in the block format.")
    written = llm.ask_text(CONVENTIONS, user, f"{label} {module['id']}", _parser(module, required=False))
    files.write(output, written)
    return list(written)
