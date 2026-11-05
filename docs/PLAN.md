# PLAN

## 0. Current instruction (Round 3: role contract, cross-module UI ownership, no discarded output)

Status: Round 3 implementation and the authorized runs are complete; see `docs/LOG.md`. Do not repeat
the paid runs. The final page-binding check and accessible-label convention were added after those runs
and verified offline. Sample regressed to 2/6; BookStack has no new hidden-test score. Round 4 remains
unstarted and needs a new instruction.

Platform run `c47241e18a94` (`agent-51e4717.zip`, BookStack): 15/35 tests, 1.0589 CNY, 26 calls, 98,202 prompt +
107,816 completion tokens, 0 cached, 6 modules, 155 s generation. Score 50.97. Every one of the 20 failures is a
10 s test timeout, meaning a locator never matched. Passed: navigation, login, dashboard regions, shelf view and
list, the whole book CRUD. Failed: shelf create/edit/delete (4.3-4.5), book-in-shelf (5.2 second case, 5.6), all
pages, chapters and drafts (6.1-6.4), shelf visits (7.1), favorites (8.1, 8.2), recent pages (9.1). Code read
on the platform:
- `ShelfPage` renders "New Shelf" and "Delete" as `<Link>`, but the requirement says `"New Shelf"(role=button)`.
  Many tests create their prerequisite shelf through that UI, so one wrong role cascades.
- `BookPage` (books module) has `<section aria-label="Pages">`. The content requirement needs
  `"Page list"(role=region)` there, and the favorites requirement needs a `"Favorite"(role=button)` with
  aria-pressed. Neither module that owns those requirements writes BookPage.
- Cost check: 1.0589 CNY = 2 x (prompt x 1 + completion x 4) / 1M exactly, with no cache hits reported.
  The platform therefore bills twice the listed rates, and prompt caching does not help there.

All six formal tasks write UI obligations as `"Name"(role=x)`: 96 in BookStack and 1,399 across the six tasks.
By role: button 459, region 278, textbox 268, link 121, checkbox 56, dialog 46, status 37, combobox 33. This is
the benchmark's general requirement format, and the hidden tests use these exact names and roles.

1. **Role contract, extracted deterministically (`arcgen/contract.py`).**
   - Parse every `"Name"(role=x)` pair per requirement node. Unit-test this parser on the sample and on
     snippets; do not commit formal requirement text.
   - Give each module prompt its pairs as an explicit checklist. Each pair is rendered with exactly that role
     and accessible name: button -> `<button>`, link -> `<Link>`, region -> `<section aria-label>`, textbox
     -> labelled `<input>`/`<textarea>`, dialog -> `role="dialog"` with `aria-label`, and so on. A wrong
     element type is a failure even when the text is right.
   - Bind deterministic source IDs to pages in the spec: `page.ui = {"REQ-x:1": "owning_module"}`.
     Every source ID must be bound; cross-module bindings require a widget on that page (or shared Layout).
     The spec interprets the source's page/state meaning; names and roles come only from the source index.
   - After codegen, check each binding on that page and its rendered component imports, including Layout.
     A correct control on a sibling page never satisfies it. A pair fails when its accessible name is
     absent or only has the wrong role. Send failures with the page/route to the declared owner through
     the normal repair path, then rerun typecheck. Record present/missing/wrong-role/unverified/unmapped
     counts before and after repair; dynamic names are not claimed as verified.
2. **Widgets: the requirement owner implements its UI wherever it appears.**
   - Spec: pages may list `"widgets": [{"component": "PageListWidget", "module": "content", "purpose": "...",
     "requirements": ["REQ-..."]}]`. Spec prompt rule: when a requirement's UI appears on a page owned by
     another module, declare a widget on that page owned by the requirement's module. Examples: a create
     button or list on a parent page, a Favorite toggle on detail pages, dashboard regions, visit recording.
   - Validation: widget component PascalCase, unique across pages and widgets, module exists, requirements
     belong to that module.
   - Files: `frontend/src/components/<module>/<Widget>.tsx`, a default export with no props (reads `useParams`
     / `useSession` / the API itself). It joins that module's required files. The scaffold writes stubs that
     render null.
   - Prompts: the widget owner sees "write widget X, rendered on page Y at route R" plus its requirements and
     role checklist. The page owner sees the import path and the purpose of each widget it hosts, and must
     render them.
   - Add the convention: requirement text wins over spec descriptions for visible names and roles.
   - The role check from item 1 follows rendered widget/helper imports from the bound page only.
   - Unit tests for validation, stubs, ownership and both prompt sides.
3. **Stop discarding good output.**
   - Module responses: write every valid allowed block, then ask only for missing or rejected files
     ("return only these files").
   - Record truncated rejected bodies (about 4 KB) in the trace.
   - Record reasoning tokens (`completion_tokens_details.reasoning_tokens`) per call and in totals.
4. **Paid runs authorized:** BookStack up to 2 full runs (`outputs/r3-bookstack[-2]`), then the sample and the
   three dev benchmarks once each as regression.
   - Report the role-check counts per run.
   - Statically re-audit the failing platform areas: shelf create, edit and delete; New Page / Page list on the
     book page; Favorite on detail pages; shelf visit recording.
5. **Log** the per-run numbers, the CNY figure under both formulas (listed rates, and the platform's observed 2x
   with no cache), and a before/after comparison per stage. Package the head so the user can rerun BookStack
   and Keep on the platform.

Do not start Round 4 in the same round.

## 1. Next rounds (draft; section 0 decides)

- **Round 4: behavior checks and cheaper repair.** Ideas from coding-agent harnesses:
  1. Scenario self-tests (`arcgen/scenarios.py`): per module, Playwright tests from the ORIGINAL
     Given/When/Then and screenshot text (not the spec), in the style of `input/tests`, starting with
     cross-module and authentication flows. Harness in `<out>/.arcgen/harness` with `@playwright/test`
     1.64.1, installed in the background. Failure evidence: URL, body `ariaSnapshot()`, console errors,
     failed API responses with bodies, server log tail. Repair never edits assertions. Tests judged wrong are
     recorded and skipped. Stop at the deadline.
  2. Search/replace repair edits (Aider edit blocks, Codex `apply_patch`), with whole-file fallback after a
     failed match.
  3. Checkpoints with rollback when checks regress, and stopping when an error signature repeats
     (SWE-agent lint-gated edits).
  4. Short observations: deduplicated errors, a few lines of code context, only the files involved.
  5. Context slices (Aider repo map) only if they keep every exact UI obligation and widget contract.
- **Round 5: large inputs** (12306 and ctrip are 300-400 KB of requirements): spec in two calls or with
  compact rendering, module batching, and a token budget per stage.

## 2. Known gaps and ideas

- Spec size on large tasks (12306, ctrip ~300-400 KB of requirements): render without repeated ancestors,
  or produce the spec in two calls (tables and seed, then modules).
- Pages that call another module's endpoints rely on the spec text; check the generated code for drift.
- `ARC_WORKERS=8` and thinking `low` have not been measured; adjust only from real run data.
- Cost: deepseek-flash lists 1 CNY / 1M uncached input, 4 / 1M output, 0.02 / 1M cached input. The platform run
  c47241e18a94 billed exactly 2 x (prompt + 4 x completion) / 1M with 0 cached, so estimate platform cost as
  `2 * (prompt + 4 * completion) / 1_000_000` until a run shows otherwise.
- Scoring (website): `E = 0.4 * N * p / 100` (0.4 CNY per passed test), `S = p / (b / E)^g`, g = 0.1 if b <= E
  else 0.2, cost floor 0.10 CNY, ratio clamped to 0.01-100. The overall board aggregates passed tests, totals
  and costs of one submission over all six tasks; task boards keep each team's best run. Hence
  S ~ p^1.1 * b^-0.1 below E: doubling cost pays off if it gains more than about 6.5% relative pass rate.
  Examples for BookStack: 15/35 at 1.06 CNY = 50.97; 25/35 at 1.06 = 89.4; 25/35 at 5 = 76.6.
- Cleanup removes `node_modules` and builds from the output; `deploy.sh` reinstalls them.

## 3. Background

- The old framework (archived at 4rthurCai/cs481-arc-agent) ran per-leaf incremental stages serially:
  BookStack took 848 min, 27.1M tokens and 61.35 CNY for 40% tests. This rewrite replaces it.
- The practice leaderboard leader shows 92.8% at 0.19 CNY for all tasks, which is below the cost of reading the
  requirements once. It is probably prebuilt apps, which this project will not do. Cost has a large weight in
  the score.
