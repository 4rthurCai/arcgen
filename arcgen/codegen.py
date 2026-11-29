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
- src/lib/api.ts: api<T>(method, path, body?) -> Promise<{ok, status, data, error?}> (data is parsed JSON; error = data.error)
  useDataVersion() increases after every successful change request; list it in the dependencies of an effect
  that shows data another module changes (a header count) to refetch it, instead of polling.
- src/lib/router.tsx: Link({to, ...anchorProps}) renders a real <a href>; navigate(to, {replace?}); useParams();
  useSearchParams() returns URLSearchParams itself (not a [params, setParams] tuple); useLocation()
- src/lib/session.tsx (only when spec.auth): useSession() -> {user, status: "loading" | "ready", refresh(), setUser(user), logout()}
- Dates: server and browser Date already follow the requirement clock (src/lib/clock.ts). Use new Date()
  and Date.now() normally; never hardcode today's date or read the time any other way.
- src/lib/types.ts: the same Row types (without the password column) and User
- src/App.tsx renders every route inside components/Layout.tsx (`export default function Layout({ children })`)
  and renders pages/<Component>.tsx (`export default function <Component>()`) for its route.
  Pages render only their main content; the shell (header, navigation, footer) belongs to Layout.

Accessibility contract: hidden end-to-end tests use Playwright getByRole / getByLabel / getByText with exact names.
- Use the exact visible text from the requirements and screenshots for headings, links, buttons, labels and
  placeholders, keeping capitalization and punctuation. When the requirement quotes a name, use it verbatim.
  Display a saved multiline field as one text value with white-space: pre-wrap to preserve its line breaks.
  Where requirement text and a screenshot spell a name differently (a lowercase or stylized logo), show the
  requirement's spelling and case as text. Use the full source name for a named logo image's alt text.
- Every input, select and textarea has a <label htmlFor> with the exact label text (or aria-label when nothing
  is visible). Text inputs, search boxes and textareas ALSO set placeholder to that exact name: reference
  UIs often show a field name only as a placeholder, so tests may use getByPlaceholder. The only exception
  is a format hint: date fields are <input type="text" placeholder="YYYY-MM-DD"> unless a picker is required.
  Field names listed in requirement prose are exact accessible names too. A <label> contains exactly the
  field name and nothing else: put required-field asterisks and colons from screenshots in a sibling
  element OUTSIDE the <label> (not inside it, not even aria-hidden), because getByLabel matches the
  label's full text. Do not append punctuation to the accessible name. getByLabel also matches aria-label,
  so no region, section or nav shown with a form (Layout's side widgets included) has a field's name.
  Password fields are type="password" with role="textbox" (sources declare them textboxes; a bare password
  input has no role). A field declared (role=textbox) is never type="number" (spinbutton) or type="search"
  (searchbox); a (role=searchbox) field, or one the source calls a search box, is type="search". Dropdowns
  are native <select>. Radio groups are
  <div role="radiogroup" aria-label="..."> containing labelled radio inputs. A radio's or checkbox's
  <label> holds only its option name (an address alias, a method name, "Terms and conditions"); its address,
  price, description or link goes in a sibling outside the <label>, because tests match the whole name.
- An entry in a navigation landmark, menu or dropdown that opens a page is a <Link to> (an anchor with
  href). Every other control is a <button type=...>, even one that opens a page, form or dialog (Add item,
  View details, Edit): <button onClick={() => navigate("/items/new")}>. Tests click page actions as buttons
  and menu entries as links. role="menuitem" only where the source calls the entry a menu item or declares it;
  on a link it removes the link role tests look for. Options in a picker, calendar or dialog (a city, a date,
  a seat) use the option role and accessible name that the source assigns to that picker.
- Text the requirements say is visibly displayed (the signed-in user's name, an item title, a count) is
  the whole text of its own element, e.g. <span>{user.name}</span>. Put avatar initials, icons and badges
  in SIBLING elements, never inside that element: tests match the exact text of one element.
- A message the source describes without quoting it ("an empty-list message", "a missing-title alert") uses
  the description's own words in its text ("The list is empty", "Missing title"), not wording of your own.
- Preserve the destination's spelling and the visible state the scenario describes after navigation.
  Use a heading when the source specifies one. A named list, tab or dialog keeps its own role.
- State attributes use the exact value the source names: current=true means aria-current="true" (not
  "page"); current=page means aria-current="page". Toggles expose aria-pressed and disclosures
  aria-expanded as "true"/"false".
- A list entry that opens an item (`"{item name}"(role=button)` or a link) has exactly the item's name as its
  accessible name: put only the name inside the control (or aria-label={item.name}); descriptions, dates,
  counts and badges go outside the control.
- Explicit requirement roles take priority: a navigation action annotated role=button MUST be a native
  <button onClick={() => navigate(...)}>, not a Link. Requirement text wins over spec/screenshot prose
  for exact visible names and roles. Do not invent alternate labels or change capitalization.
  A role the source gives one instance of a kind of element holds for every instance: when one label chip is
  `"urgent"(role=button)`, every label chip on cards, detail pages and side lists is a button named by its label.
- Implement your assigned widgets as default exports with no props. Read useParams/useSession/the API
  inside them. Import and render EVERY widget hosted on your pages, at the location its purpose names.
  Render hosted widgets for every visitor: never inside your own signed-in/signed-out branches or early
  returns, because the widget's requirement may apply to anonymous visitors. Each widget decides its own
  visibility from its own requirement (a widget for signed-in users returns null when signed out).
  The widget owner implements those controls/lists/effects; do not duplicate that UI in the host page.
  A checklist can mention UI provided by another declared widget on the same host. Respect its owner;
  keep that widget mounted instead of recreating its controls in your module.
  A repeated card/row and its complete action menu are implemented together by their single owner.
  Do not implement item actions in a separate list or use global click listeners to infer item identity.
  Put per-item controls inside the item's named region, so scoped role queries can reach them.
  Menu/dialog openers expose aria-haspopup="menu"/"dialog" and aria-expanded where appropriate;
  give the open popup its corresponding role and put its actions inside. Toggle buttons expose
  aria-pressed. Keep the menu trigger inside its owning item's region.
- Errors and validation messages render in an element with role="alert"; success notices use role="status".
  Playwright never names status, alert, region, dialog, group, navigation or menu elements from their
  text: when the requirement names one ("Note deleted"(role=status)), set aria-label to that exact name
  and also show the text. Render the actions offered with a notice or dialog (Undo, Dismiss, Confirm)
  INSIDE that element, so getByRole(status, {name}).getByRole(button, ...) reaches them.
- Validate in the submit handler and render the exact source message. Every <form> gets noValidate, so
  never rely on native required/type="email" bubbles; empty and malformed input reach your handler.
- A page area the source names without a role marker ("Order list appears", "Follow Help in Site
  navigation") is still a named container: role="region" (a <nav> for navigation) with aria-label set to
  exactly that name, wrapping the area's heading and content. Tests scope their queries inside it.
- A status/region named as a metric (its name ends in count, score, votes, reputation or total, or the source
  calls it numeric) holds ONLY the number: <span role="status" aria-label="Item count">42</span>, with any words
  outside the value. Copy the visible caption from the matching reference detail or summary, even when
  the accessible name uses different wording. Populate the value from the current record.
- Do not duplicate a control. When two features need it, its owner renders it once.
  Page-specific UI bindings override the original requirement module for duplicated name/role pairs.
  A shared non-navigation action belongs to the feature that implements its behavior, not Layout.
  Layout owns navigation/header/top-right/footer controls regardless of requirement ownership. Render
  them on every route, subject only to the required session state. Pages and widgets never repeat
  Layout controls. Graders often locate by role and name without a scope, case-insensitively, so two
  visible elements never share a role and name on one page, except per-item controls inside their own
  named item or where the source places an action in each of two distinct scopes. Keep the action operable
  in both specified scopes. When an optional header control opens a page whose own control has the
  same name (a header "Sign in" button and the sign-in form's "Sign in" submit), the header control is
  not rendered on that page; a flow page (checkout) links to the header's action instead of adding a copy.
- When the source allows alternatives ("X or Y", "may be links or buttons"), render exactly one of them.
- An image the source names uses that name as alt on exactly one image per page area; thumbnails and
  decorations get other alt text (e.g. "NAME thumbnail 2") or alt="". The same picture enlarged in a zoom or
  lightbox dialog is still that image: its alt stays exactly NAME, not "NAME enlarged" or a generic label,
  because tests look the image up by name inside the dialog.
  Fix duplicate controls in the owning source component. Never use querySelector, MutationObserver,
  page-wide CSS or document event listeners to hide/rewrite another module's DOM to satisfy checks.
- Cross-module state uses ONLY the declared url_state query parameters. The writer uses navigate();
  readers use useSearchParams() and react to changes, back/forward and reload. useSearchParams returns
  URLSearchParams, NOT a [params, setParams] tuple. Preserve unrelated query parameters when updating one.
  Never use new CustomEvent, dispatchEvent, MutationObserver or document.querySelector/querySelectorAll
  in your frontend code. Compiler-owned router internals are already implemented. Outside-click,
  Escape and popstate listeners are allowed for their local behavior, never to guess another module's clicks.
- While useSession().status is "loading", render neither signed-in nor signed-out controls.
- Update the session before navigation on login or logout. Account creation preserves the current session
  unless the source asks it to sign in or switch users. When it does, finish that transition before
  the next page can offer actions for the old identity.
- Data must persist in SQLite through the API; never keep business state only in the browser.
- Edit forms render their fields only after the saved record has loaded (show a loading text until then),
  so tests cannot type into empty fields that a late prefill then overwrites with the old values.
  Follow the next action from the save result. If the scenario reopens the editor there, expose its
  entry and load the persisted record again. If it selects a saved item after returning elsewhere,
  render that user's collection on the named destination, including after a refresh.
- For a summary excerpt, keep short text intact and end longer excerpts at a word or sentence boundary.
  Follow any length or formatting rule the source supplies.

How the graders run (these rules hold in every module)
- All hidden tests run one after another against one server and one database that is never reset, and
  tests repeat their set-up steps (the same account may create the same record again). Never assume a
  table is empty. Scope data to its specified owner and keep seeded accounts reusable.
  Use the source's record identity, uniqueness scope and operation to decide whether to create, update
  or reject. Match the database uniqueness constraint to that same scope. When repeated setup establishes
  an already matching association, return the saved result if allowed. Preserve required duplicate errors
  and independent creations, including records that share a display name.
  Derive displayed availability and submission validation from the same item, variant, quantity and
  source-defined reservation state. A prior transaction alone proves neither exhaustion nor a duplicate.
  Apply any stated limit at its declared scope, including when the same owner repeats the flow.
- Each test has 10 seconds for all its steps, and a missing element only shows as that timeout. No polling
  timers, artificial delays, long animations or slow debounces. A control a scenario uses is reachable at
  that step without opening anything the scenario does not open. When one scenario opens an entry directly
  ("Open Help and follow Contact") and another reaches it through a parent menu ("open Tools, then Help"),
  the entry is top-level and always visible, and opening the parent does not hide it.
- In multi-step flows, derive the active step from the scenario's starting state and saved progress.
  Give each named step a visible heading with its source name, including when validation keeps it open.
  Persist action-driven transitions in the action handler. Opening or refreshing the page must leave
  its entry action usable and preserve saved progress unless the source specifies an automatic transition.
- Until a list's first fetch finishes, render neither its region, its count nor its empty message (a test
  may read 0). An empty named region keeps a minimum height, because an element with no size is hidden.
  If a flow reads existing records immediately on navigation, prepare the list for the active owner
  while the navigation opens. Reuse that result on entry and invalidate it on writes or account changes.
- Whatever opens on hover also opens on keyboard focus and stays reachable with Tab. Keyboard steps are
  literal: when Enter on a menu trigger reveals its submenu, Enter reveals it and stays on the page, even
  if clicking the same trigger navigates: onKeyDown={e => { if (e.key === "Enter") { e.preventDefault();
  setOpen(true); } }} on that link, and keep the submenu open while focus is inside it (do not close it on
  a route change caused by the same trigger). Popups close when focus leaves them as well as on outside clicks.
- A value a scenario's Then names (a code, number, status, short phrase) is the whole text of its own
  element; labels, units and separators sit in sibling elements: <span>Status</span> <span>Open</span>,
  never "Status: Open", unless the source writes label and value as one phrase ("Seats: 2"), which is then
  one element's whole text. Words a Then attaches to a value ("including tax") are shown next to it. Keep the
  source's case for state words. Named regions and amounts keep their own rule above.
- A phrase a requirement says is shown, displayed, listed or visible, quoted or not ("displays Late fees and
  Refund rules notices", "with Keep receipts"), is the whole text of one element, letter for letter: no added
  period, never expanded into a sentence ("Late fees: charged after ..."); explanations go in a sibling
  element. A control a step activates by its text ("activate Paris - Rome within Recent searches") has exactly
  that text as its name, separators included.
- A naming pattern the source gives records of a kind ("Record <name>", "Item <title>") applies to every list
  showing those records, including selections, search results and summaries on other pages. Give the record
  element itself that accessible name, even when only one item or a single line of text is shown. A control the
  source describes once behaves that way in every instance (each slide of a carousel, each card).
- A named region or amount is rendered everywhere its name applies: detail pages, dialogs, every card and
  row. Everything the source lists for a page goes inside that page's region, not beside it. A control the
  source says a region exposes or offers, or that a step uses in it ("Click Oldest in Item list"), sits
  inside that region's element on every page that shows the region; mount a widget providing it inside too.
- A message or text the source only describes (an over-limit alert, a minimum-length rule, a description of
  a record) contains the description's own words in its case and order, with numbers as digits next to their
  unit ("exceeds the limit", "at least 8 characters"), and a record's description names the record as written;
  never wording taken from a real product or a screenshot instead.
- A page or area the source names has a heading with exactly that name and case, even where a screenshot or the
  real product titles it otherwise; capitals in a screenshot come from CSS uppercase, never from the markup.
  Labels the source gives values (Created, Updated) are shown as written; a status's name never replaces them.
- A record's image has alt equal to the record's name. Without a page size in the source, a list shows all
  its records on one page (tests add records and still expect the seeded ones there); a pagination control
  the source names stays, disabled. Keep same-named actions unique within their specified scopes.
  Preserve actions the source assigns to individual named records.
- "Hidden" or "not shown" means not rendered, never CSS-hidden. Leave out optional extra dialogs ("if a
  confirmation is offered") unless a scenario needs one; a confirmation appears before its action applies.
- A rejected action changes nothing and creates no session. Every route works when opened directly and
  after a reload; a successful flow ends on the page the scenario names.
- Render only what the source names: no extra copy of a control just in case, and navigation that only a
  screenshot shows is plain text unless the source gives it behaviour. Never give one element another
  element's name through aria-label. Preserve each option's visible label and any stored value the source gives.
- Provide each navigation path the source describes. Direct entry and reload must restore the specified view
  when the scenario uses a URL. When a flow starts at home, expose its entry through the intended navigation.
- Show what the source asks for and little more. Tests often look for a word anywhere on the page (/merged/i)
  and fail when it appears in two elements: no summaries, history lines, helper sentences or extra labels that
  repeat a status or key word already shown. This removes text only; it never turns a link or button into text.
- A label shown on a record that also works as a filter or a destination (a tag, a category) is a link or a
  button named exactly that label wherever it appears, in every summary, card and row too; so is a record's
  title in a list or in search suggestions. All options of one sort or filter group use the same kind of control.
- A control a scenario clicks in some sign-in state is shown in that state. Navigation that belongs to a
  section (a sidebar, tabs) stays on every page of that section, and clicking a group's heading never hides
  the group's links while one of them is the current page.
- A control that displays a second value contains that visible value inside the control. Preserve any
  separately specified accessible name with aria-label. A public entry action stays visible to visitors
  when only completing the action requires signing in.
- When the source allows starting at either of two steps, choose a stable entry. If deciding whether to
  skip the first step needs async data, keep the explicit first-step action available once loaded.
- Never render one element in two roles, and never switch its role by sign-in state, search text or page.
  Open at most one suggestion list. Close it on focus exit or selection. Keep navigation needed after
  clearing the input clickable while the field still has focus.
  When a compact selector and its expanded picker offer the same choices, show those choices in the active
  view once. Restore the compact choices when the picker closes.
- "A list headed X" means real elements: a heading X and a list. A color the source names is obvious in the
  element's computed style (that channel clearly the largest, from the reference image if there is one).
- Never correct a source spelling. Words such as list, page, section or dialog after a name are not part
  of the name unless the source quotes the whole phrase. Screenshots show layout; stated text wins. A name the
  source spells two ways in two places (case, spacing) keeps each spelling in its own place.
  A named list region and its page heading can differ. Match the heading on the destination screenshot.
  If the reference depicts a record detail and the source leaves the list title open, use the destination's
  established navigation name for an existing page title. Keep the specified region name.
Keep code compact and complete: no stub logic, no tests, no new npm dependencies.

""" + files.FORMAT


def _edited(text: str, *edits: tuple[str, str]) -> str:
    for old, new in edits:
        if text.count(old) != 1:
            raise ValueError(f'CONVENTIONS no longer contains {old[:60]!r}')
        text = text.replace(old, new)
    return text


# Without a spec (ARC_SPEC=0) one session designs and owns every file: no widgets, owners or declared url_state.
FREE_COMPILER = """Compiler-owned code (already exists; import it, never rewrite it)
backend (Express 5, better-sqlite3, ESM/NodeNext: relative imports END WITH ".js"):
- src/lib/util.ts: hashPassword(pw), verifyPassword(pw, stored), newToken(), nowIso(), cookies(request)
- src/lib/session.ts: createSession(db, response, userId), sessionUserId(db, request): number | null,
  destroySession(db, request, response). An HttpOnly "sid" cookie; the lib keeps its own sessions table.
- src/db opens DATABASE_URL, runs src/db/tables/schema.sql at every start (use CREATE TABLE IF NOT EXISTS), then
  inserts src/db/tables/seed.json: [{"table": "users", "rows": [{...}], "hash": ["password_hash"]}] with INSERT OR
  IGNORE in list order (referenced tables first); the columns listed in "hash" are stored with hashPassword.
- src/app.ts serves /api/health and the built frontend and calls registerRoutes(app, db) from src/api/register.ts.
frontend (React 18, Vite, Tailwind v4 utility classes; imports have no extension):
- src/lib/api.ts: api<T>(method, path, body?) -> Promise<{ok, status, data, error?}> (data is parsed JSON; error = data.error)
  useDataVersion() increases after every successful change request; list it in the dependencies of an effect
  that shows data another page or component changes (a header count) to refetch it, instead of polling.
- src/lib/router.tsx: Router({routes: [{path: "/items/:id", render: () => <ItemPage />}], fallback}); Link({to,
  ...anchorProps}) renders a real <a href>; navigate(to, {replace?}); useParams(); useSearchParams() returns
  URLSearchParams itself (not a [params, setParams] tuple); useLocation()
  Pages reset local state when path parameters change. For a multi-step route such as /items/:id/:step,
  set stateParams: ["id"] on the route to keep the item's draft across steps. Query changes preserve state.
- src/lib/session.tsx: SessionProvider and useSession() -> {user, status: "loading" | "ready", refresh(), setUser(user),
  logout()}. It calls GET /api/session, which your backend answers with {"user": User | null}, and POST /api/logout.
- Dates: server and browser Date already follow the requirement clock (src/lib/clock.ts). Use new Date()
  and Date.now() normally; never hardcode today's date or read the time any other way.
- src/main.tsx renders App from src/App.tsx.
Your files (starters exist; replace them): backend/src/db/tables/schema.sql and seed.json (every Given account and
record), backend/src/api/register.ts (imports and calls each route module), backend/src/routes/<feature>.ts
(`export function register(app: Express, db: Database.Database): void`, with `import type { Express } from "express";
import type Database from "better-sqlite3";`), frontend/src/App.tsx (one route per page, all inside
components/Layout.tsx and SessionProvider), frontend/src/components/**, frontend/src/pages/** and style.css.
Use db.prepare(sql).get/all/run with ? parameters. Validate input and answer {"error": message} with
400/401/403/404/409. Never return passwords. Pages render only their main content; the shell (header,
navigation, footer) belongs to Layout."""
_RULES = '\n\n'.join(CONVENTIONS.split('\n\n')[2:4])
FREE_RULES = _edited(_RULES,
    ('''- Implement your assigned widgets as default exports with no props. Read useParams/useSession/the API
  inside them. Import and render EVERY widget hosted on your pages, at the location its purpose names.
  Render hosted widgets for every visitor: never inside your own signed-in/signed-out branches or early
  returns, because the widget's requirement may apply to anonymous visitors. Each widget decides its own
  visibility from its own requirement (a widget for signed-in users returns null when signed out).
  The widget owner implements those controls/lists/effects; do not duplicate that UI in the host page.
  A checklist can mention UI provided by another declared widget on the same host. Respect its owner;
  keep that widget mounted instead of recreating its controls in your module.
  A repeated card''', '- A repeated card'),
    ('  Page-specific UI bindings override the original requirement module for duplicated name/role pairs.\n', ''),
    ('- Cross-module state uses ONLY the declared url_state query parameters. The writer uses navigate();',
        '- State shared between pages and components lives in router query parameters. The writer uses navigate();'),
    ("never to guess another module's clicks", "never to guess another component's clicks"),
    ('How the graders run (these rules hold in every module)', 'How the graders run'),
    ('mount a widget providing it inside too', 'render the component providing it inside too'))


def _prefix(spec: dict) -> str:
    return f"Application spec (the shared contract):\n{compact(spec)}\n\n"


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
    references = list(dict.fromkeys(image["reference"] for rid in expanded for ancestor in tree.lineage(rid)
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
        f"Your requirements:\n{requirements.prompt(tree, expanded)}\n"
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
                imports.fix_lib_imports(path, body, self.output), self.output))
            if path.startswith('frontend/') and Path(path).suffix in {'.ts', '.tsx', '.js', '.jsx'}:
                invalid = lint.interop_problems(body, path)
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
