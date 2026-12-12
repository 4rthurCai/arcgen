# AGENTS.md

CS481 course project: a requirement-compilation agent for ARC-Bench. It reads a requirements directory
(`requirements.yaml` + reference screenshots) and generates a deployable full-stack web app. Hidden
Playwright tests score the app. Score `S = p / (b / E)^g` with p the pass percentage, b the cost in CNY,
`E = 0.4 * passed tests` CNY, g = 0.1 while b <= E and 0.2 above it (cost floor 0.10, ratio clamped to
0.01-100). So S grows like p^1.1 * b^-0.1: one more passed test is worth about as much as halving the cost.
Target at least 90% platform test pass rate on every full task. Spend tokens when they buy passed tests,
and stay below 0.4 CNY per passed test.

Your current task is always `docs/PLAN.md` section 0. Do one round at a time and log it in `docs/LOG.md`.

## Platform contract (never break)

- Entry: `python main.py <requirements-dir> --output-dir <out>`; `main.py` and `requirements.txt` sit at the
  zip root. `main.py` exits 0 even when compilation fails, so a partial app still deploys.
  The explicit local `--build-only` measurement is separate: it omits acceptance authoring/repair,
  requires a fresh free/single-agent output without early acceptance feedback, and returns nonzero
  on an uncaught admission/execution error so an old report cannot become a new result. The normal
  platform invocation retains exit 0. Local grading requires a recorded build attempt and build exit;
  a genuine failed build remains a partial app, not an invented self-test score.
- Model access only via `OPENAI_BASE_URL` / `OPENAI_API_KEY`. The model name is fixed in
  `arcgen/config.py` (`deepseek-flash`); the website injects no model name. Never hardcode other URLs or keys.
- Output: `package.json`, `deploy.sh`, `frontend/`, `backend/`. `deploy.sh` installs, builds and starts the
  server on `PORT`; the database path comes from `DATABASE_URL`. Write only inside the output directory.
- Given data in scenarios (e.g. an existing account) is seeded by the app itself at startup from
  `backend/src/db/tables/seed.json`. The platform does not seed through our code. The compiler's
  `__arcgen_seed_state` table records a completed seed transaction once per database; schema.sql
  still runs at every startup. Restart preserves edits and deletions. Missing seeds and failed
  transactions remain retryable; a completed empty dataset is still initialized. Test changed
  seeds with a fresh scratch database. Legacy databases without a marker have no recoverable
  deletion history; this is not an automatic migration of their existing startup state.
  In its own startup seed transaction, foreign keys are checked at commit so valid forward
  and cyclic references can be inserted in the supplied order. Invalid final references roll
  back both data and the completion marker. Nested callers retain their transaction's constraint
  policy; triggers and other constraints keep their normal timing.
  Seed SQL quotes table/column identifiers and binds values positionally; literal keys such as
  quoted names or __proto__ remain column data. Cookie values decode independently, retaining
  undecodable values verbatim so an unrelated preference cannot interrupt session lookup.
- The zip comes from `scripts/package_agent.py` (git archive with `.gitattributes` export-ignore). It must
  not contain `.env`, `node_modules`, `.git`, outputs or keys.

## Architecture (`arcgen/`)

| Module | Role |
|---|---|
| `config.py` | model, reasoning effort (low by default; `ARC_AGENT_REASONING=high` for the app session), worker counts, token budgets, a 720-min safety ceiling instead of a schedule (env overrides `ARC_*`) |
| `llm.py` / `stream_diagnostics.py` | shared client; JSON, file blocks and function calls; usage totals; trace; provider compatibility; bounded numeric syntax evidence for unfinished tool arguments |
| `requirements.py` / `requirement_ids.py` | requirement tree loading and prompt rendering. Reserve explicit requirement/scenario IDs before anonymous ones; reject duplicate identities and malformed/cyclic containers with source locations. Integer dependency IDs normalize like their declarations; malformed dependency containers/items get source-path errors, while string bytes, order and unresolved IDs stay in the source view. Step IDs normalize before grouping, with duplicate IDs rejected within each scenario. Render original step references and uninterpreted step fields; metadata-bearing keyword clauses retain both boundaries. Nodes deeper than Markdown heading levels explicitly retain their source parent ID. Shared seed values and long repeated prose have one verbatim definition, keeping each occurrence's position and scenario clause |
| `requirement_yaml.py` | local SafeLoader checks duplicate explicit YAML fields before overwriting them, preserving legal anchors, merges and explicit overrides. Ordinary key diagnostics show both locations; alias diagnostics can point to the anchor |
| `vision.py` | screenshot -> exact visible UI text, once per image, cached. Inline source image destinations preserve balanced/escaped parentheses and local owner metadata; the collector consumes the whole link before considering another image so literal title examples are not extra screenshots. Bare destinations allow 32 nested parenthesis pairs; angle and escaped parentheses are literal. Existing directory boundaries and per-reference cache remain |
| `contract.py` / `jsx_roles.cjs` / `jsx_read_links.cjs` | original role/name index, validated page/owner bindings, page-local JSX evidence and widget mounting checks. Optional edit feedback traces direct GET effects through state into anchor destinations. At most one direct and one mapped example share existing feedback limits. No access decision or stop gate. |
| `jsx_indexed_action.cjs` | optional advisory on a literal action named in an item-level source clause and directly guarded by a map index equal to zero. One per phase. Check later eligible records and the stored target. The check cannot determine listing rights, other render sites or server truncation. |
| `navigation.py` | source navigation placement, shared Layout ownership and bindings on every page |
| `entry.py` / `jsx_row_actions.cjs` | Fresh-home and dual-entry evidence. An optional edit advisory checks explicit per-row activation of two displayed fields. It compares direct map-item text with linked text, abstains on conflicting owners or equal candidates, and shares the existing JSX feedback limit. It never assigns locators, changes the scenario or certifies a click. |
| `page_contract.py` | coalesce shared Layout/feature actions under the feature owner; validate URL state writers/readers |
| `module_budget.py` / `split_generation.py` | module size limits, components-before-entry generation, smaller requests after 502/timeout |
| `browser_check.py` / `browser_data.py` / `browser_*.cjs` | optional Chromium harness, API login/fixtures, exact runtime names and item-region scope, bounded repair evidence |
| `browse.py` / `browse.cjs` / `browse_keys.cjs` | the spec-free session's `browse` tool drives Chromium on a fresh database with the requirement clock and strict, exact locators. Each call allows up to 60 steps with a 180-second browser timeout. Steps include goto, click, check/uncheck, fill (an empty value clears), select, press, observe (visibility now) and expect (wait for visibility). Returns steps, duplicate names, console errors, the accessibility snapshot and bounded same-origin request statuses on failure. Up to three earlier name-observation batches/eight distinct names survive leaving their view; scans precede interactive steps, not immediate observations, assertions or held-network controls. This bounds output, not scan count. Names remain advisory and do not fail an action or prove a source violation; an origin recheck after each scan prevents outside-app dispatch. Failed journeys also retain up to three key/focus and trusted native clipboard-event observations, without clipboard contents or success inference. |
| `seeds.py` / `wording.py` | Spec-free build source facts without a model. Standalone bare/prepared seed headers establish startup datasets, including repeated names within one Given, merged by record identity with conflicts listed. Inline examples and unknown header qualifiers remain source without becoming unconditional startup instructions. A complete large dataset can reference its content-bound definition or unique Given step; same-named conditional/example data also makes a bare step pointer ambiguous. Coverage checks find missing seed identities, missing source names and text incorrectly written in capitals. |
| `free_scaffold.py` / `starter_state.py` | default (`ARC_SPEC=0`): no spec; the stand-in spec, starters (Layout, HomePage, App.tsx, register.ts, schema.sql, seed.json) and fixed template/compiler files. An explicitly authored empty seed array can complete that starter without changing its bytes. The decision is bound to source and file bytes, stays in compiler session memory, follows the selected checkpoint and build/repair handoff, and resets on a new compilation. It does not prove seed coverage or finish any other starter |
| `shell.py` | the `shell` tool of the spec-free session: bash in the app root without credentials or `ARC_*` settings; `.arcgen`, `/proc`, new npm packages and watchers/dev servers refused; the command's process group stopped when it returns; one lock shared with the hidden suite. After a command, `Tools.shell` restores changed fixed files and gives changed app files write_file's normalisation, interop rule (a violating change is undone) and parse check; `agent.SHELL_RULES` in the system prompt says how to use it |
| `spec.py` | only with `ARC_SPEC=1`: global spec in two calls sharing one cached prefix (data model: tables, auth, seed; then url_state and modules on that model) + deterministic `validate` (tables, seed, auth, modules, routes, endpoints) |
| `spec_doctor.py` / `bindings.py` | after one rejected model repair: mechanical fixes of structure (id keys, seed columns, reserved/duplicate endpoints, double owners, a second page owner becomes a widget, unassigned leaves, one layout), then UI autobind |
| `scaffold.py` | compiler-owned code from the spec (free mode delegates to `free_scaffold`): schema.sql, seed.json, register.ts, App.tsx, row types and stubs |
| `codegen.py` | parallel per-module generation and per-module repair; shared prompt prefix for cache hits. Module source includes explicit dependency targets and their subtrees/ancestors transitively, without transferring file/UI ownership. Displayed ancestors alone do not expand unrelated children; unresolved IDs remain literal and cycles terminate |
| `checks.py` | npm install, tsc (errors per file), build, server start, smoke; failed startup includes bounded process/port/health observations, with scrubbed transport errors but no health response body. These are failure-time observations, not a changed health predicate or automatic retry |
| `permission_rules.py` / `permission_review.cjs` / `role_table.cjs` | source-triggered backend advisory: an explicit non-cumulative role policy plus ordered role checks in permission flags or mutation denial gates. Same-file numeric tables and bounded stable local lookups are recognized; plain returned flags explicitly retain unverified use sites. Quotes source and bounded expressions through check/edit feedback; it neither infers eligibility nor rewrites permissions. |
| `event_subscription.cjs` / `event_clipboard.cjs` | Optional advice for mount-scoped native listeners that mix render-updated refs with captured prop callbacks or methods on mirrored props, and for paste branches that cancel the event before a later payload use. Fresh free-mode repair inspects up to 24 eligible inherited files in one invocation and shares three findings with edit feedback. Runtime-name stop gates are independent. Intentional snapshots, input guards and keyed remounts can be valid. |
| `imports.py` / `import_paths.cjs` / `missing_imports.cjs` | syntax-scoped shared-lib depth repair preserves real module identity and literal examples. Missing targets within model source roots may be written later and stay unchanged; proven app-local depth mistakes outside those roots can target an existing helper. Known missing helper imports use actual lexical bindings and app-source ambient declarations, including accepted collector peers. Scripts, bound/type-only names and uncertain writes stay unchanged; no helper names are inferred from printed examples |
| `forms.py` / `form_normalize.cjs` | uses the same syntax-based form defaults as Vite when the app's TypeScript parser is installed; literal examples stay unchanged. Real forms receive `noValidate`, and known password inputs receive `role="textbox"` without overriding explicit roles or uncertain native semantics |
| `clock.py` | explicit shared/application clock bindings from the source (fixed or advancing); the matched clause supplies its own valid ISO instant and mode, not unrelated record timestamps or fixed values. Compiler-owned `lib/clock.ts` makes server and browser `Date` follow it, and the test fixture installs it |
| `locators.py` / `source_locators.py` / `source_locator_bindings.cjs` | preserve ordinary role/text locator filters; explicit source IDs resolve exact names, literal text and declared scopes. Exact ordinary role matches receive role/name/callsite observations only on lexically verified Playwright receivers; matching a catalog name never attributes a requirement ID. Explicit source-ID calls retain that provenance. Scoped IDs require a Page; held Locators use bare IDs without another parent. Binding evidence is tied to the exact source bytes and Unicode positions |
| `acceptance.py` / `acceptance_fixture.cjs` / `failure_reporter.cjs` | immutable requirement tests, listing and execution. A generated test that destructures or imports a nonexistent `container` gets it bound to its page before listing. Ordered diagnostics share a server across two scenarios. The reporter captures the browser operation and target at failure when available, plus up to two preceding completed interactions including Fill. It retains operation/locator only, not fill values or full action titles |
| `acceptance_units.py` | preassign distinct internal file keys for initial and possible owner-split writers, preserving source identities when labels sanitize or normalize alike. Ordinary names keep their order; cut prefixes and recursive fragments use separate suffixes. Final author coverage counts retained listed scenario IDs, with duplicates reported separately. |
| `test_values.cjs` / `runtime_names.cjs` | author-time diagnostics for proven standard Promise values passed directly to fixture Locator matchers or used through nonexistent members. Also locate direct calls whose named fixture import has a TypeScript-proven missing export at the call site. Preserve unused/type-only imports, optional calls, shadowed bindings and unresolved modules. These are static binding checks, not proof of execution or business coverage. Preserve awaited receivers, scalar assertions, resolves/rejects/poll, custom and unknown types. Return affected scenarios to the existing scoped author retry; shared-helper faults remain shared. Never rewrite locators or expected values |
| `acceptance_drafts.py` / `acceptance_parts.cjs` / `assertion_draft.cjs` | inspect top-level generated tests with the app's TypeScript parser. Short drafts need a source step and a completed matcher or fixture assertion in their callback or a helper they call. Recognize direct synchronous fixture assertions on confirmed, resolved browser-read values; async Locator, poll and Promise assertions still need await/return. Wait for the existing parser install before deciding evidence. This is assertion presence, not semantic coverage. Retain independently compiled and listed tests when retrying a partially valid unit. |
| `event_draft.cjs` | bounded test-author diagnostics for literal functions in proven Playwright event arguments. Follow direct awaited/returned calls and simple helper parameters per call site; reject only affected scenarios for author correction. Preserve ordinary data, opaque handles and unrelated methods; this neither rewrites gestures nor proves every event serializable. |
| `acceptance_diagnostics.py` | bounded, deduplicated author-validation trace: actual check stage, candidate hash, assigned scenario IDs and scrubbed reason. Historical rejected candidates are separate from final unlisted scenarios. Trace failures never change draft validation or sibling retention; no new test body is stored or exposed to the app session. |
| `acceptance_policy.py` / `acceptance_policy.cjs` | source-only checks of actual forbidden calls and test controls. Inert strings/comments are not operations; executable template substitutions and property references remain checked. A sole awaited hard fixture assertion in a try with an empty catch is rejected only in literal test callbacks and their directly awaited/returned steps. Literal dead branches, unknown helpers, soft assertions, success bookkeeping and finally blocks stay outside that narrow evidence. Whole-module positions preserve shared setup rejection and partial recovery. This is author feedback, not a JavaScript sandbox or semantic-coverage proof. |
| `scenario_checks.py` / `scenario_fixture.cjs` | source-derived browser checks for feedback across navigation, named children, formatted values, distinct result rows and consecutive selections. Test authors can also use the fixture's `expectRecordSet` with the source collection, record and identity locators |
| `agent.py` / `agent_tools.py` | single-agent build (default, `ARC_SINGLE_AGENT=1`: one session writes every module file from shared source and a file ownership index, Layout and entry page first, then module by module) and whole-app function-calling repair continuing that session, scoped file tools, test gates, spill/pruning, budgets and best-source restore |
| `web_profile.py` | opt-in free-mode experiment groups via `ARC_WEB_PROFILE`: full (default), core-guidance, core-feedback, core, full-early. Core variants separately omit fixed business guidance or heuristic route/JSX/list feedback; full-early enables one bounded early own-suite diagnostic. Source inputs, compiler helper APIs, exact source-name checks, tool isolation, build checks and acceptance semantics remain. Spec mode always uses full; reports and phase artifacts record the effective profile |
| `build_probe.py` | full-early only: after browse or a successful root shell build with unchanged app/fixed source, starters are written and the own-suite writer is done, select at most two listed scenarios in source order. Pre-list and start a fresh server under the hidden-suite lock with one 60-second window. Return bounded source identities and same-origin browser observations, including at most two trusted top-document errors; no full score, best/stall update or extra model request. Full initial suite still runs normally. Any shell or failed browse invalidates prior readiness; writes expire it by revision. A shell that changes/restores/normalizes source cannot certify its later bytes |
| `build_context.py` / `agent_context.py` / `agent_turns.py` | deduplicated whole-app source, working-state checkpoints with archived history, tool dispatch through the hooks, bounded truncation/cut-off/context recovery |
| `shortcuts.py` | source-declared letter shortcut equivalents in build and fresh repair. Keep explicit Control, Meta, Alt and Shift, scope and native editing. A single stated press can supply author spelling. Explicit external keyboard paste uses a literal fourth fixture argument with no menu locator. Ordinary host paste and menu gestures stay separate. Failed browse journeys can retain actual modifier and editing flags for modified letter presses. Verify application outcomes independently |
| `source_snapshot.py` | owned regular-file bytes/modes and literal symlink entries. Restore preflights protected paths, stages changed entries and verifies the installed checkpoint. It journals operations before moving files and reconciles actual disk state on errors or interrupts. Unconfirmed recovery retains its private backup and invalidates current evidence; failed restoration never substitutes the best score. Link targets resolve only against saved owned source; phase archives retain their separate symlink refusal. |
| `hooks.py` / `hook_rules.py` | lifecycle hooks after Claude Code, pi, Gemini CLI and opencode (before_model, before_tool, after_tool, turn_end, before_stop; per phase, tool matcher, limit, gate) and the built-in rules: shell policy, tests after the build, repeated calls, file size, build reminder, auto test, kept names (an edit that removes a source-declared role/name gets a note quoting where the source puts it), and stop gates (placeholders, build passes, app starts, declared pairs, source coverage, described-only replies, early finish with failures); table in docs/ARCHITECTURE.md |
| `pipeline.py` | background installs, single-agent build or (`ARC_SINGLE_AGENT=0`) parallel module generation with compile repair, parallel test generation, test-gated repair, final build/smoke, report, cleanup |
| `repair_runtime.py` | explicit local cold-repair runtime: historical ownership and starter inventory, archived bytes/modes/absences, no template migration. Fixed path ancestors/descendants are protected; unrecoverable changes permanently invalidate the measurement and escape tool/hook recovery. Default compilation does not select it |
| `cold_repair.py` | local-only module entry used by scripts/repair_holdout.py: verified fixed app and source-authored suite arrive privately over stdin. No authoring, initial generation or old history. A complete fresh initial suite precedes cold repair, followed by unchanged-runtime verification and source archive. The independent grader stays in the parent launcher; default main.py does not invoke this entry |
| `phase_artifacts.py` | opt-in `ARC_PHASE_ARTIFACTS=1` experiment evidence: bounded source-only archives before acceptance feedback and after repair/final checks. Pins source/compiler/config around ingestion, validates them at capture, hashes finalized own tests without storing them in the archive, and records build/feedback status separately from capture success. Full-early captures before the probe attempt, with trigger/step/revision and terminal probe/feedback outcome kept distinct from a completed-build boundary. A missing requested capture prevents the probe. Private per-invocation paths under `.arcgen/phase-artifacts` are hidden from file tools; defaults off |
| `template/` | fixed app skeleton; dependency versions are pinned by `package-lock.json`; `frontend/jsx-spacing.ts` restores dropped line-break word separators without adding edge spaces for proven empty native decorations. A single optional decoration preserves numeric short-circuit text, once-only evaluation and direct React sibling identity; multiple unknown conditionals retain prior spacing. Explicit spaces, opaque text sources and malformed JSX stay unchanged |

The shared backend `lib/text-diff.ts` exports `diffLines(base, compare)`: exact shortest
whole-line equal/insert/delete chunks and their additions/deletions. Lines retain LF
terminators and CR; empty text has zero lines, without a phantom line after a final LF.
Whitespace and Unicode are literal, so line-ending changes count as replacements.
Multiple shortest scripts are valid, not stable line identities. Combined input and
search/traceback limits are public `DIFF_LIMITS`; exceeding one throws `DiffLimitError`
instead of returning an approximate result. File existence, revisions, permissions,
and persistence remain application logic. The public API is listed in both compiler
prefixes; it neither classifies requirements nor forces every application to use it.

The existing eight-write build reminder can append one entry-progress note in free mode.
It requires two due reminders to observe all three frontend entry starters as exact original
bytes. Replaced, removed or unreadable parts reset that observation; unreadable files never
suppress the ordinary build reminder. The note permits alternate routing/components and
neither infers feature coverage nor adds a model request, test run or stop gate.

Browse records up to three consecutive observe-miss and expect-success pairs
on the same locator and scope, without another browser operation. Main-frame
navigation invalidates the pair. Elapsed time includes browser calls. This
does not establish element identity, authorization or exact load time.

The shared frontend router gives different path-parameter values separate page state. Query
changes keep the page mounted. A route or spec page may declare `stateParams` when only some
path parameters identify the record, as in a form whose other parameter selects its step.
useSearchParams returns a stable snapshot until the URL search changes; copy it with
new URLSearchParams(params) before editing, then navigate to apply the query.
Link leaves downloads, alternate browsing targets, external destinations and same-document
fragment links (including an empty '#') to the browser;
ordinary client navigation follows the anchor's actual href. Malformed encoded dynamic path
segments do not match a route, allowing the fallback to render instead of throwing.
Route priority counts segments starting with ':', matching the parameter parser;
colons within literal segments do not demote a static route.
Static path segments accept literal Unicode and equivalent percent encodings,
decoding only after segment boundaries are fixed. At equal parameter count an
original static spelling match wins over an encoded alias; otherwise declaration
order is retained. Dynamic values still decode once. Already-equal static
spellings retain their literal behavior, including literal percent signs.

The JSON client's typed response keeps envelope fields (`ok`, `status`, `data`,
`error`) authoritative over flattened business fields, matching the runtime's
existing spread order. The original payload remains in `data`, including its own
declared `error` type and null values. Types without a declared error retain the
optional string-error convenience; default `any`, unions and array behavior remain.

In browse, `hold-get` pauses matching reads before sending and can simulate an error.
`hold-response /path?query`, `wait-response`, `release-response` pause one real matching
same-origin Fetch/XHR GET at response headers, excluding 3xx. A finished or canceled
transfer does not prove which state the app rendered. `observe-href <role> <name> = /path`
compares one visible native anchor's resolved destination immediately, including query and
fragment. A mismatch is an observation. It neither follows the link nor verifies a click.

The optional compiler-owned `lib/resource.ts` exports `useApiResource<T>(url|null, identity?, refresh?)`.
It binds GET results to the resolved HTTP URL and a caller-supplied scalar identity.
Relative URLs follow document.baseURI when the shared router navigates; scope and request
use the same resolved target, excluding fragments. Fixed-base and absolute targets that
stay the same do not refetch for unrelated navigation. Arbitrary base-element mutations
without a render and unnotified history writes are not observed. A scope change
or disabled URL hides prior state before effects run; cancelled or superseded reads cannot
publish. Same-scope refresh defaults to "retain" with loading=true. Use "clear" for
access-sensitive reads to hide previous data, status and errors immediately on refresh.
Both clear data on HTTP or transport failure. It refetches on useDataVersion and explicit reload, without
polling, retries or mutation behavior. Null URL is idle; null/false/0 payloads can still be
completed results. Callers own authentication/access transitions, payload validation and
editable drafts; neither retained data nor a successful read proves current authorization.

Step extractors lowercase only string keys through an ordered view. Clause rendering/counting
recognizes mixed-case Given/When/Then while retaining each original key/value in the source
tree and each occurrence in source order; distinct case variants never silently overwrite.
Startup seeds, existing-record evidence, stated list actions and collection outcomes read
each occurrence independently. Inferences requiring a single value per field abstain on
case collisions. A step-level dataset pointer must identify one dataset across all its
Given clauses, including examples and conditional headers.
Typed YAML extension keys
remain opaque and retain their source types; unknown fields still block automatic home-entry
inference. Source rendering and values are unchanged by extraction.
Auxiliary prose readers omit only standalone Given seed blocks, keeping surrounding business
clauses and literal controls named Seed prerequisites. Ordinary extraction uses short gaps;
source citations alone preserve offsets. Unknown qualifiers, empty blocks, invalid or multiline
data cannot certify fresh-home preconditions. This view does not change startup seed parsing,
merging or prompt rendering. Unannotated wording checks exclude decoded JSON object members,
while explicit role/name declarations, ordinary string lists and subsequent prose remain.

An explicit direct-and-parent navigation contract can suggest up to three distinct
read-only destination and sign-in samples per nearest declaration. The author
checks applicability before revisiting. The fixture's withDirectVisit opens the
actual same-origin URL in a new Chromium tab in the existing browser context. It
shares the session and clock, monitors the new page and closes it after the callback.
Main-document redirect checks are scoped to this helper. It does not infer a home
layout, add a route or replace the original scenario assertions. Revision guidance
asks for destination content readback when the source describes integrating
changes between versions with conflict handling.

The optional backend `lib/snapshot.ts` merges three complete Maps by key.
`mergeSnapshots(base, destination, incoming, equal)` distinguishes a missing
key from a present undefined value. Equality defaults to Object.is. Conflict
returns only conflicting keys. The app still owns history, permissions,
cross-key constraints and persistence. Historical cold repair omits the helper
hint because the archived runtime can predate the library.

For navigation, direct access alone never establishes listing permission.
Independent opening and returning home to rediscover a target are separate
source hints. Only the assigned author receives a return reminder. Neither
hint creates a locator or changes the fresh-home probe. entry_paths.py accepts
one ordered journey across separately identified clauses. Repeated first opens
and a return must share a requirement, actor wording, sign-in prefix and target
wording to suggest checking an existing permitted overview. A quoted Given entry
explicitly opened in When can trigger one optional field review per phase if
only a matching field and no static action is found. Browse can report one
pair of sibling rows with equal sampled text and differing same-origin hrefs
by anchor positions only. This proves neither a bad route nor a key collision.
The optional edit
scan in `jsx_navigation.cjs` can group up to two early loading returns above
navigation into one existing feedback slot. Check actual reads and access
before moving navigation. The advisory never changes a stop decision.
Alternate activation guidance quotes a source ID without creating locators.
Only browse requests empty interior path observations in its existing name
scans. It retains up to three same-origin anchor positions from the first
affected scan, without fetching destinations or changing acceptance verdicts.

Where source prose explicitly limits logout to the current session, route review
can flag a literal SQL invalidation in a POST sign-out handler with no predicate
or only an account predicate. This advisory asks to check other sessions and
called helpers. It does not establish reachability or rewrite session policy.
Edit and check feedback can compare literal INSERT columns against simple
unquoted schema declarations and point out GET query values only echoed
beside result lists. These advisories do not execute SQL or gate stopping.
Permission feedback keys ignore line shifts during edits. Full check still
reports the current source lines.

Declared-name review is static JSX evidence, not a browser observation. Its free-mode findings
quote requirement context and ask for verification on the source-declared page, dialog or popover;
they do not require every named control on the entry page. Literal options supplied to the trusted
ChoiceField can support an unverified name, but do not prove that an option is visible at runtime.
ChoiceField encodes every actual option, including an empty business value, with a nonempty key.
It ignores an empty key from Radix's asynchronous native form mirror; parent updates and the
component's form-reset handler still control clearing. Its required prop marks a required popup;
native opts into a native select. Native browser validation also needs required and
noValidate={false} on the owning form. Default application
forms check required business values themselves and display the source's messages.
Source collection and the build-time jsx-forms plugin share a TypeScript AST transform in
`jsx-forms.cjs`. It completes noValidate on real JSX forms, preserving explicit attributes
(including false) and spread overrides. Known password inputs get a textbox role, including
ordinary password/text visibility switches; explicit roles, unknown types and potentially
different native roles stay unchanged. Printed code examples and comments are never rewritten.
Without an installed parser source collection leaves bytes unchanged; Vite applies the defaults
after installation. The build transform does not edit source files. Malformed JSX is returned
unchanged for normal parse checks; the transform does not validate application inputs itself.
The shared password verifier accepts only the complete scrypt encoding produced by hashPassword
(three fields, 16-byte hex salt and 64-byte hex digest). Invalid or truncated stored values fail
closed; verification never derives a shorter key from damaged data.
The optional backend path-tree helper compares canonical virtual file paths literally and
returns the first existing same/ancestor/descendant path in input order. It preserves case,
Unicode and wildcard characters; invalid candidate or visited paths throw explicitly.
The caller selects one namespace and owns name policy, operation validity, explicit empty
directories, permissions and atomic writes. It neither accesses the filesystem nor validates
unvisited entries after a conflict. Exact identity alone does not forbid editing a file.
The backend handles JSON-parser 400/413/415 errors before application routes,
returning generic JSON without logging the parser's attached request body. Parser
strictness and content-type handling retain their defaults. The JSON body ceiling
is 10 MiB of decoded bytes, including compressed/chunked requests; source-defined
field limits remain application validation. This per-request transport ceiling
does not establish upstream proxy limits or concurrent memory use. Downstream
business errors retain their own handling. Unexpected errors still use the server's 500 path. If response
headers were already sent, error handling delegates to Express to terminate the
partial response. This is not general application-log redaction.

Without a spec (default) the session owns files under `frontend/src`, `frontend/public` and `backend/src` except the template
libraries and `free_scaffold.owned`; a shell command that changes a fixed file has it restored at once. The rules
for unfinished files retain missing App.tsx, register.ts, schema.sql and seed.json in free mode.
Required files must have the same resolved path identity that file tools and snapshots accept;
symlinked required files or parent directories remain unfinished without reading their target bytes.
Default Layout/HomePage may be removed after replacing their use; build checks still enforce imports.
Spec mode tracks missing model-owned work files, excluding compiler-owned and unowned fallback files.
Existing owned stub bytes remain unfinished, subject only to the explicit empty-seed decision above.
The build files count measures resolved initial targets; newly missing paths remain in its unfinished list.
These checks do not prove source coverage, seed completeness or successful deployment. The rules
below on modules, widgets and `url_state` apply only with `ARC_SPEC=1`.
Applications implement their own account behavior when the requirements call for it. In spec mode the plan declares the schema, endpoints and owners. The scaffold does not install a session API or provider.
Ownership rules: compiler-owned files (`scaffold.owned`) are never written by the model. A module may write
only `backend/src/routes/<id>.ts`, its `frontend/src/pages/<Component>.tsx`, `frontend/src/components/<id>/**`
and, for the layout module, `frontend/src/components/Layout.tsx` (`spec.owns`). New cross-module
facts belong in the spec, not in prompts.
Keep a repeated card/row and all its actions in one module. Widgets provide whole regions or page-level
controls, not separate copies of a list. Layout owns navigation on every route; fix duplicate body controls
in the page owner's source, never by hiding another module's DOM.
Shared non-navigation controls belong to the feature implementing the action. Cross-module state is
declared in `url_state` and uses the router query parameters. Data another module changes (a header count) is refetched
when `useDataVersion()` from the compiler-owned `api.ts` changes, never by polling.
A received 2xx mutation response bumps that version once after its body settles,
including an interrupted body read. The caller still receives the original failure;
no write is retried. This is a freshness signal, not proof of durable business
success (202 can be pending). Read-only requests, non-2xx responses and failures
before response headers do not bump it. Model-owned frontend code cannot use custom
events, dispatchEvent, MutationObserver or document.querySelector; the collector rejects these before
overwriting files. The shared interop check applies to JavaScript/TypeScript source, not plain-text
assets or SQL. With the installed parser, it excludes literal/JSX/template/regex text and comments
while retaining executable template substitutions, JSX expressions and callbacks. All write paths
and final scans use the same script suffix set. Missing or failed parsing retains the conservative
legacy check; this is an implementation policy, not a JavaScript sandbox.
Ordinary modules have at most 6 leaf requirements. An explicitly justified cohesive
card/menu/editor surface may have up to 12 and must use staged generation.
The final repair loop can edit the union of module-owned paths. Compiler-owned files are read-only and
the acceptance suite is hidden from it (as the graders' tests are): it lives in memory and is on disk only while
it is listed or run, under the lock every shell command takes; raw Playwright reports are read and removed, and
`acceptance.persist` writes all of them after the session. It gets failures grouped by error with the page at failure.
On a saved test report, `read_file(path, scenario=...)` selects an exact scenario ID or test title and returns
its recorded fields and a `group_error_message` explicitly identified as the group's representative,
not an additional case-specific observation. Failed scenarios with a unique source owner also show that
requirement's verbatim description, separate from the matched step; this is context, not a dispute verdict.
New model-visible report spills use `evidence_view.py`: step errors omit reporter stack/snippet/location
and their causes use the same projection. Messages identical to the grouped error after ANSI removal
become `group_error` references; distinct messages, thrown values, other fields and failure markers remain.
Existing extension references are never overwritten. Authoritative reports, scores, disputes and grouped
Expected/Received text stay unchanged. This is step compaction, not a general log/source-frame redactor.
Grouped-error search hits retain the group ID, referencing test count and one example title. Original
acceptance artifacts and historical spills are not rewritten.
Failed own scenarios retain up to six recent same-origin write request methods,
pathnames and HTTP statuses from the observed page; this trail excludes request
bodies, headers, queries and fragments. Path segments remain literal and can contain
business identifiers. Secondary-session evidence follows the actual error object
until Playwright serializes it. Reusing a closed session's snapshot then requires
a unique terminal match with equal message and ordered test-file stack frames,
not just equal error text. Missing or mismatched stacks fall back to available
primary evidence; identical full stacks are corroboration, not identity proof.
Digests show up to three writes for representative groups, or the
last one within the existing compact-index budget. These are routing observations,
not proof of persistence, causation or scenario success.
A large scenario result gives the next zero-based offset in that view. JSON escapes Unicode paragraph
separators so pagination retains their exact values without changing ordinary non-ASCII text.
Long ordinary source reads also paginate on the original path, with the next offset and remaining
requested line count, rather than requiring a second read of a spill copy. A first line too large to
fit together with the continuation notice retains the lossless spill fallback.
Evidence keeps literal source punctuation distinct. A single legacy colon separator can resolve only without
an exact identity collision; overlapping step prefixes do not receive a guessed source quotation. Ordered
replay notes use the same resolution. These views never relabel or rescore the saved report.
Acceptance title normalization uses parsed fixture declarations and all source identities. Exact source
IDs retain their punctuation; only a unique extra punctuation suffix on an assigned ID is removed.
Assertion text, comments and helpers are not title-edit targets. `container_draft.cjs` similarly repairs
only actual invalid fixture-root bindings in ordinary test callbacks. Literal text, static property keys
and existing local roots do not trigger it. Shared helpers, type/re-export uses, writes and unclear
callback bindings remain for author correction instead of inventing a page context. Partial test recovery recognizes fixture
import aliases and verified inherited retry bindings, but not shadowed or arbitrary unbound functions.
When an integer-only assertion rejects a status that matches a source-declared display template, the failure
digest cites the formatting requirement so repair can check the current view and values.
A failed native-only selectOption on a non-select element cites the source action and asks for
source/UI verification before changing markup or disputing the test; the failure still counts.
Author validation retains a simple adaptive choice only when an awaited same-field select-tag
intersection guards the direct native action and the opposite branch performs an awaited choice
of the same label. Cached counts, trial clicks, absent alternatives and conditional action skipping
do not supply that evidence. This does not verify option ownership or the source's final outcome;
runtime locators and assertions stay unchanged. Other ambiguous label-only operations request the
existing chooseOptionByLabel helper without claiming that the author supplied no fallback.
Every passing own test also fails when its final page, or any page it acted on (checked before every locator
action), has a link and a button sharing a name in one section, a field label equal to a container aria-label,
two items in one collection with matching role, accessible label and visible text, two regions with one name in one
container, or a named area and a named part of it each holding a control with one name. The last check permits
a single declared action per source-named record when its identifying value is visible. Ambiguous locator actions
still fail in Playwright. Actions and assertions time out after 3 s, and one full suite run may take 15 min.
A write reports esbuild parse errors at once; a full run that fails to build, start or execute its test runner
is not counted as a stall, nor is a run the auto_test hook started, and three stalled runs do not end the repair
while starter files are unwritten. A stall stop requires a completed full report for the current
revision. Pending edits get the existing full check before that decision when time and budget allow;
the same revision is not automatically retried on every turn after an infrastructure failure.
Both this check and the step-limit check provide their new evidence if repair continues.
A completed full run more than two tests below the best tested version restores that
version at once and names the tests the edits broke and the gains they undid. check() preserves explicit
source-role checks without forcing menu or tab anchors into the link role. It conditionally reviews
buttons claiming link semantics and literal href="#" anchors whose handler contains preventDefault; real fragments
remain valid destinations. Identical writes do not dirty a tested snapshot. Without a spec it has a shell in the
app root (builds, a server on a free port, curl) and browse (flows in Chromium as graders locate them); with one it has neither. It never reads the hidden suite.
At the repair step limit, pending edits receive a full-suite run. A new best pass count in the preceding
25 steps can extend repair by 25 steps, at most twice, within its phase budget and deadline.
Full-suite runs establish best snapshots; selected tests provide diagnostics only.
Model calls to `run_tests` accept an optional string grep and boolean fresh.
Invalid requests are rejected before updating test scheduling. The automatic
flag remains private to internal calls.
Rollback restores the matching historical report link with the best snapshot, while retaining the
reverted run as separate diagnostic evidence. Current files remain unverified until a completed
recheck. A failed report write leaves its link absent instead of pointing to an older result.
Disputes are logged, capped at 10%, and never counted as passed tests. A dispute records the model's claim, not an automatically
verified source contradiction. If only disputed failures remain, repair may stop with disputes_remaining;
passed requires every measured test to pass. Invalid final evidence revokes either completion label.
Disputes bind the current full-run failure's error, source step and operation, not its title alone.
Group multiple Playwright errors by their individually normalized messages.
The report keeps representative text and the lengths of its parts so a later
assertion cannot disappear behind a previous stack or a multiline literal.
Changed or missing failure evidence needs renewed source review; no evidence cannot register a dispute.
After an initial infrastructure failure, a completed current full run supplies the names and 10% cap.
Re-reviewing the same title keeps its slot and trace history. Reports separate historical claims from
disputes still applicable to a verified current revision; neither changes pass counts.
Static/browser checks supply evidence, not repair rounds.
Only completed full-suite reports establish a rollback checkpoint, including a real zero-pass run.
Without one, a runner failure or deadline preserves current files and seed decisions as unverified.
Incomplete reports cannot rank snapshots, count as stalled repair or establish completion; restored
files need their own completed recheck before a final score is reported.
An identical source snapshot and empty-seed decision cannot restore a historical score. A lower
complete recheck of that same state remains the current measurement, with the older best reported
separately; no artificial revision, restore or extra final recheck is created. Real state changes
still restore and require verification. Snapshot equality retains link validation and I/O failure handling.
Completed full-suite pass counts rank repair snapshots first. Ties favor fewer measured home-entry problems,
then retained source observations. When listed tests, pass identities, entry evidence and source observations are
unchanged, strictly fewer unfinished required files/stubs also preserve a new checkpoint. Trading
missing files does not qualify. At exit, this same strict comparison restores a more complete checkpoint
and requests a real recheck, including when only an explicit empty-seed decision regressed.
Reusing the current best's full report can retain an explicit same-byte
empty-seed decision without another test run; it cannot update a different revision's checkpoint.
Repair completion checks these existing delivery requirements separately from real test pass counts;
missing/unreadable files remain reported even if all tests pass. `entry.py` and `entry_probe.cjs` check exact source-defined first
actions in named home-page landmarks with a fresh browser context at smoke time and after a full suite.
Step reference lists of nonempty strings preserve the initial action across
combined and adjacent Given/When clauses. Unknown extensions and conflicting
fields still block this inference. Fresh repair includes the entry guidance
already present in an inherited build session.
Snapshots preserve the exact bytes and modes of owned regular app files and assets, plus literal owned
symlink entries. File/directory replacements are preflighted and changed entries staged; restore never
follows link targets. Unknown, external or compiler-owned link destinations and protected blockers refuse
restoration before file moves. An I/O error or interrupt reconciles the current entries before deleting
backups; an unconfirmed recovery retains its private backup and leaves current evidence unverified.
This is not a cross-process filesystem transaction or an expansion of file-tool read/write permissions.
An applicable home-page check that cannot run is
reported as unverified. An otherwise passing suite needs no further model turn for that infrastructure outcome.
In repair, `replay_tests(first, second)` runs exact scenario IDs, including the same ID twice, each in a fresh
browser context against one database. Replay checks the same finalization reserve as run_tests before
starting or invalidating full-suite evidence. A failure at the first position ends the replay by default.
The optional boolean continue_after_failure allows the second position after a completed failing first
test, preserving any partial writes for diagnosis. Incomplete results, identity mismatches, a stopped
server and the shared deadline still stop it. Both outcomes remain diagnostic; failed setup is never
assumed valid and no replay updates scores, best checkpoints or stall counts. After a completed
first-pass, second-fail replay, the tool quotes the failed source step when it can be matched. This is
evidence for checking setup and source contradictions, not an automatic dispute or score change. Scenarios explicitly
requiring a browser reload can be checked against Navigation Timing. Use `expectAcrossReload` when the source
requires the same scoped state on both sides of that reload.
The draft checker follows this helper's invoked callback; the wrapper alone is not
an assertion. Shared `draft_functions.cjs` resolves stable local function aliases,
excluding reassigned bindings and uniterated generators. Helper page arguments are
checked per call site. This establishes assertion presence, not source coverage.
Working notes saved through `remember` survive build/repair and compaction; a new compilation clears them.
Completed tool replies receive a whole-batch metadata/pairing check before history or execution.
Unpairable batches have no tool effects and get at most two consecutive recovery turns;
the third ends the phase with the session intact. Valid envelopes still receive per-call
JSON argument checks, including completed prefixes at the output limit. Stream continuations
may omit type; an explicit non-null type other than function remains rejected even if a later
fragment says function. Existing missing-ID fallback is unchanged, and duplicate assembled
IDs are rejected. SDK serializer warnings do not print malformed values before this check.
Tool dispatch checks Python argument binding before execution. Rejected field names receive bounded
missing/unknown-field diagnostics plus the public required/optional fields, without argument values.
It does not infer aliases or coerce types. Private hook arguments remain accepted by the real method
signature, and exceptions inside a correctly bound tool remain execution errors.
One complete model-owned write rejected by interop may be retained in session memory (at most
128KiB). Its error supplies a token for optional `edit_file(..., draft=token)`, which patches that
unpublished text only while the canonical writable path and live byte fingerprint remain unchanged.
The exact replacement passes the normal write checks again; parse errors retain the existing
write-then-report behavior. Ordinary reads, searches and snapshots still see only published files.
Compaction records only the draft's path/token and unpublished status; its authored text remains in
tool history. Other writes, shell, restore and phase/session end invalidate it. Missing versus empty
files differ; symlinks and non-regular bases cannot supply draft evidence. Failed optional retention
does not replace the original interop diagnosis. Partial tool arguments never create a draft.
Compaction keeps source instructions, a factual checkpoint and six recent exchanges; older full exchanges
remain in immutable spill files. When repair continues a build session, the compiler retains the existing
phase switch and repair instructions in session memory. A checkpoint carries them forward only when their
previous message leaves the active history; a recent handoff is not duplicated. Initial failure reports stay
in the ordinary archive, while the current facts come from tools. Fresh repair sessions already keep these
rules in their fixed prefix. A confirmed context overflow gets one smaller retry keeping one exchange.
At the build-to-repair handoff, a small older history may stay inline if measured cache hits
and the relative size of the recent exchanges favor preserving the prefix. The agent report
records the handoff decision.
Context length and measured handoff cache use only the completed response's sanitized usage,
including provider-option fallbacks, never the sum of retry attempts. A missing final usage
does not inherit earlier attempt metadata. Actual history compaction invalidates the previous
prefix immediately; rejected no-op compactions retain it and the existing attempt cooldown.
Reasoning-history rejection remains remembered across interrupted fallbacks and build/repair
handoff. Prefix invalidation survives failed requests; it does not change configured thinking.
Output-limit stops get at most three consecutive recovery turns; incomplete tool arguments never execute.
A turn the proxy cuts off (broken stream, slow 502) is not resent at once: the session is told once that the reply did
not arrive and to write one file (build) or one edit (repair) per turn. Further consecutive cut-offs wait 30,
60, 120, 240 and 480 s. After the first cut-off the next request disables thinking. A successful response restores
the configured setting. Another cut-off after the last wait ends ordinary retries. An unfinished build whose
last attempt overlapped background test writing can wait for those writers and probe once in the same session.
This uses the original step and cost limits. Build and repair request admission checks their dynamic phase
reserve before and after network/rate waits, including retries and compatibility fallbacks. Each admitted
request recomputes its idle timeout from the remaining phase time. A closed window is a deadline, not a
cut-off; completed in-flight replies remain usable. Local confirmed offline time remains excluded.
Before each logical repair request, an appended resource snapshot states the net request window,
locally estimated remaining phase budget and previous logical request's active duration. The duration
includes retries/waits but excludes confirmed local offline time. These are sampled facts, not an
account balance or a forecast of available SDK calls; admission remains authoritative during retries.
A stream retry or known provider/RPM wait that reaches the phase reserve ends the phase before sleeping;
request admission retains any received response prefix for normal partial-draft handling. Agent turns may
output 12K tokens. Page/dialog feedback review includes a shared guarded plain-text value as well as alerts;
it is advisory and does not infer that repeated record values are errors. Existing JSX scans may send
up to four distinct feedback patterns, two record messages, one conditional form-entry observation
and one failed-read observation per phase. The failed-read check uses the existing JSX walk to pair a
non-OK GET writing an empty collection with a zero-length JSX branch on that state. Verify the actual
error UI and any disclosure policy. Browse reports the first and latest strict query subset observed
across same-path link clicks using counts only. Intentional resets are valid. Held GET release observations
distinguish simulated and forwarded status without inferring body completion or business success.
The form hint requires a source action followed by
an explicit opening and repeated named action around data entry. A single matching early-return
candidate is a review location only. It does not assign a page or imply a session reset.
Later edits can use unused slots. Line-number shifts do not repeat a sent pattern.

Run log (stdout, what the platform shows; `log.info` removes `sk-` keys and the API key): one line per model call
(seconds, time to the first token, prompt/cached/output tokens, tok/s; a failed stream says whether any token
arrived), per tool call (most telling argument and the first result line; a failed shell command adds its tail), per
acting hook, per test unit written, per test run (score and failure groups), a progress line every 10 steps and phase
start/end lines. Run artifacts: `<out>/.arcgen/` holds `trace.jsonl` (every model call and command), `spec.json`,
`vision.json`, `browser-*.json` (observations), `acceptance-generation.json` (including dropped groups),
`e2e/*.spec.ts`, `acceptance-*.json` (Playwright evidence), `agent.json`, `agent/spill/`, and `report.json`
(stage timings, usage, remaining errors). Browser coverage counts are not scenario scores.
The final log and `report.json` (`usage.tokens_by_phase`) separate cached, uncached and
cache-unreported input by model-call phase. Reasoning is part of output. Calls without usage
are counted separately; local prefix-cache estimates apply only to the agent's budget.
Each interrupted request still counts its last received provider usage snapshot,
once per attempt. Missing usage is not estimated. Negative, malformed and
out-of-range token fields remain unknown; valid fields in the same snapshot survive.
Cache hits need a valid input total, and reasoning is a subset of reported output.
Failed attempts record only those numeric usage fields in `model_failed_usage`.
Only the completed request's unknown-cache input may receive an optional prefix estimate;
failed attempts retain their measured costs and explicit zero hits never receive a discount.
Reported totals stay separate from
those local estimates and do not establish a settled provider bill.
Rejected spec candidates are in the trace (`spec_candidate`), with the deterministic fixes (`doctor`, `autobind`).
`.arcgen/generated/*-requests.json` remembers capacity failures so pipeline retries do not repeat failed
request scopes. Model calls stream by default (`ARC_STREAM=0` disables; a provider that rejects streaming falls back) and
are reassembled into the normal response shape. SDK automatic retries are disabled. `llm._complete`
follows the deepseek-harness retry policy: empty
responses and fast 429/5xx/connection failures retry up to 5 times (exponential 1-16 s, 10% jitter,
Retry-After honored up to 20 s). A slow 502 or a timeout raises `CapacityError` so callers shrink the
request. JSON calls (spec, vision) retry a cut-off reply without reasoning (about a third as long), up to two
extra attempts, and a spec stage that still fails gets one fresh try after a 60 s pause.
A broken stream keeps the text it delivered; file-generating calls save its complete file blocks before
shrinking, so only missing files are requested again.
An unfinished tool response still cannot execute. Its trace can count argument strings that parse as
objects, other JSON values, invalid JSON or uninspected slots, before reconnect/deadline branching.
This examines at most eight actual slots and 64 Ki characters, without storing tool names, IDs or
argument values. Objects do not prove required fields or executable calls. Resource failures stay
uninspected, unknown non-streaming tool containers omit the diagnostic, and optional trace failures
cannot replace the original transport error. Received usage and source text remain separate.
An HTTP 400 with a structured exact HTTP/2 stream-ID PROTOCOL_ERROR received-from-peer message,
and no parameter field, follows that bounded capacity recovery rather than disabling streaming
or ending repair. Ordinary request validation and unsupported-option fallbacks retain their behavior.
Acceptance tests are written in units of at most 8 scenarios and split per requirement after a 502.
Numbered capacity splits share one extra validation-feedback allowance per original unit. Only a
complete rejected draft may reserve it; ordinary request-window checks still govern admission.
Retain verified top-level declarations and ask only for missing IDs when they can be partitioned.
Capped replies and safe grouped subsets retain the existing salvage behavior without spending it.
Capacity-failed scenario sets keep splitting until indivisible, with distinct nested fragment
paths. Only still-missing scenarios are requested. A non-short singleton uses the same one
no-thinking recovery retry whether originally standalone or produced by a split.
Background test writers stop admitting new model requests when the build's existing 30-minute
repair reserve begins. The request window is local to each writer and checks again after network
or rate waits, including retries. Already admitted streams may finish after that point; their
completed tests and validated marked prefixes are retained. This is not a hard stream deadline.
On a localized first-draft rejection, complete test declarations with completed assertions can
be retained after source validation, TypeScript compilation and Playwright listing. A scoped
retry supplies the missing declarations in the same file, with the original setup and order.
That retry receives the same ordinary fixture helpers as callback generation; source-sensitive
clipboard, session and download helpers retain their existing conditions. New imports reserve
names using parsed, decoded identifiers, including free references, and preserve existing aliases.
They follow the original preamble without moving shebangs, directives or triple-slash references.
No retained test body or assertion is rewritten, and the normal validation and request limits apply.
After an interrupted test response, a marked prefix can survive if its source bindings, TypeScript
check and Playwright listing agree on the assigned IDs. Only missing scenarios are sent to the
remaining writers. The generation report records recovered IDs separately from execution results.
Duplicate end-test comments use a bounded parser-backed fallback in acceptance_prefix.py: every
retained unique declaration needs its own actual trailing comment and assigned source order.
Leading markers and marker-shaped strings cannot prove completion. The fallback inspects at most
eight raw prefix candidates and rejects unavailable parsing or duplicate actual declarations;
ordinary unique-marker recovery and all existing validation gates remain in place.

## Local environment

- Python: `uv sync`, then `uv run python ...`. Tests: `uv run python -m unittest discover -s tests`.
- Node: use Node 24, e.g. `PATH="$HOME/.nvm/versions/node/v24.22.0/bin:$PATH"`. Homebrew Node 26 cannot
  build better-sqlite3 12.2.0.
- The shell may set `all_proxy=socks5://...`; run with `env -u all_proxy -u ALL_PROXY` (httpx fails on socks).
- No-cost integration check of compiler-owned code: `uv run python scripts/dry_scaffold.py /tmp/<dir>` (spec mode)
  or `... /tmp/<dir> --free` (starters and an application-owned sign-in through the shell).
- `.env` holds the model credentials. Never print, copy or commit it. Load it only inside the command
  that runs the agent: `set -a; . ./.env; set +a; uv run python main.py input --output-dir outputs/<run>`.
- Local runs use the school gateway (since 2026-11-06), not the platform proxy: `.env` sets
  `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `ARC_MODEL=deepseek-chat` (DeepSeek V4 Flash; the platform's name is
  `deepseek-flash`; the gateway ignores the thinking parameter, `deepseek-reasoner` thinks), `ARC_VISION_MODEL=qwen`
  (the gateway's deepseek models reject images) and `ARC_RPM=10`. The gateway allows 10 requests and 300K tokens per minute per key, so
  run one local generation at a time (each process has its own limiter). Cache telemetry varies by response;
  local runners may use `ARC_ASSUME_PREFIX_CACHE=1` to estimate append-only prefixes only for input with
  unknown cache counts. Reported zero or positive counts take precedence (never set this flag on the platform).
  Its timeouts and failures say
  nothing about the platform proxy, which cuts requests at about 180 s.
- Local scoring: `uv run python scripts/evaluate.py --app <out> --tests input/tests --seed benchmarks/catalog-filter/seed.py`
  (that seed script is a no-op; the app seeds itself).
- Local comparison preparation: `scripts/sheet_holdout.py --task ... --revision ...` accepts
  `--web-profile full|core-guidance|core-feedback|core|full-early` and `--phase-artifacts` only for a comparison selected in PLAN.
  Non-default experiments use free single-agent mode. Explicit selections override those settings in the compiler
  child only; worker arguments, kit/frozen/result metadata and directory suffixes retain the selection. Frozen
  grading inherits its original configuration. Captured phase availability and observed profile confirmation are
  separate from requested flags, build success and independent scores. Missing evidence never establishes a pair.
- `scripts/grade_phase.py --run <completed-run> --phase before-feedback|after-repair` validates the exact terminal
  phase archive and its source/compiler/config/own-suite provenance, then uses the same isolated Linux frozen scorer.
  `--prepare-only` validates and stages without deploying or grading. It never generates or loads .env; phase scores,
  usage and attempt identity remain separate from final-run results. Only run selected comparisons from PLAN.
- `scripts/final_input.py` validates a separately pinned retained final application.
  The retained suite and vision hashes apply from selection onward. See
  `docs/STAGE_EVALUATION.md` for the local UI/API development control. This input
  has no historical build-phase identity and the controller stays outside the release.
  The completed `scripts/final_repair.py` experiment pins a single repair
  session. Its local diagnostics, separately replayed own suite and frozen
  Linux grade are distinct. Neither the old tests nor grader feedback goes
  into that repair session. Do not reuse its run directory for a new attempt.
- The separate `scripts/followup_repair.py` comparison starts from the
  frozen result of that repair. Its prepare mode checks the retained
  replay item by item and publishes only a complete preflight. See PLAN
  section 0 before repair or finish. Keep both controllers' pinned files
  unchanged during the comparison.
- The `scripts/arrival_repair.py` comparison is complete. Its separate
  `scripts/arrival_audit.py --verify --harness "$ARC_TEST_HARNESS"` checks the
  saved preflight, receipt and replays. See STAGE_EVALUATION for the selected
  inputs, measurements and path controls. Keep the bound sources unchanged.
- The subsequent `scripts/path_session.py` repair is closed. Recheck it with
  `scripts/path_audit.py --verify --harness "$ARC_TEST_HARNESS"`. Its host-only
  original subset uses separate deployments of both frozen apps. The 11 local
  diagnostics, historical checks and retained suite measure different paths.
  Keep the pinned controller files and records unchanged.

## Rules

- Paid model runs only as section 0 authorizes; report tokens, time and pass rate from `report.json` in the log.
- Never run `benchmarks/formal/` (git-ignored, large) unless section 0 says so explicitly. Test on
  `benchmarks/lite/` (git-ignored): the platform's "ARC-Bench Lite" packs, about a third of each formal task
  (182 tests instead of 515), as the TA recommends. Platform runs are paid from the old course key.
- Keep files small and focused; prefer deterministic code over prompts for anything checkable.
- Do not add npm dependencies to the template or Python dependencies without a PLAN entry.
- No real names, student IDs or keys in code, tests, fixtures or logs. Check logs for `sk-` before sharing.
- One commit per round (`<type>: <description>`), committed with the repo's git identity. Push to origin is
  fine; never force-push.
- Clean up at the end of every round: keep only the newest 1-2 zips in `dist/` (the current package and the
  last one verified on the platform) and move earlier rounds' `outputs/` to the Trash. Inside outputs you keep,
  delete `node_modules` and `.arcgen/harness` (they reinstall). Never touch a run that is still in progress.
