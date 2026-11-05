# PLAN

## 0. Current instruction (Round 5: controls shared by Layout and a page, large modules)

Round 5 is complete: one Keep generation passed all five local behavioral reproductions; sample passed
6/6 and the three development benchmarks passed 4/4 each. All 81 compiler tests passed with Node/Chromium
enabled. No hidden Keep score is inferred. See LOG for raw browser candidates, costs and limitations.
The five authorized paid generations have been used; no additional local paid run is authorized by this
completed round. Next action: the user can rerun Keep and BookStack on the platform with the new package.

Status: BookStack reached 32/35 with 78f9a3e; 2e5987b adds the edit-form fix (not yet measured). Keep swings
with the spec decomposition, so this round makes cross-module page actions deterministic.

Platform history for BookStack (hidden tests, 35 total; see `docs/LOG.md` for the analyses):

| Zip | Passed | Main new failure cause, confirmed in code or a local reproduction |
|---|---:|---|
| 51e4717 | 15 | Detail-page actions rendered as links; cross-module UI missing |
| 6e99a8d | 17 | Shelf list entries named "name + description" (10 tests) |
| 820a4e5 | 18 | Layout hid the navigation Login link on `/` (a HomePage widget had its own Login link); every login-dependent test failed (about 10) |
| 5e548d2 | 27 | Browser check clean (290/296 present). All 8 failures also failed in every earlier run: six page tests (no page row was ever saved) and shelf 4.3 cancel / 4.4 confirm |
| 78f9a3e | 32 | Placeholders fixed all six page tests. New: 5.4 save wrote the old values (edit form filled before its prefill loaded). 4.3 cancel and 4.4 confirm still fail in every run |

Platform history for Keep (hidden tests, 33 total):

| Zip | Passed | Main failure cause |
|---|---:|---|
| 820a4e5 | 9 | Card actions rendered by another module in its own list, outside the note regions |
| 5e548d2 | 22 | Card rule worked. Unnamed `role="status"` notices failed 9 tests (fixed in 78f9a3e). The notes module (11 requirements) got two proxy 502s, 25 minutes lost |
| 78f9a3e | 4 | No note was ever created. Layout (`shell`) rendered "Take a note" for REQ-1.1 while the editor belongs to `notes` (REQ-2.2 has the same button). NotesPage listened for about 20 guessed custom event names and a capture-phase pointerdown listener that parsed button names. Every note-dependent test failed |

1. **One owner for a control obligated by Layout and a feature module (deterministic, in spec normalization).**
   - When one page binds two pairs with the same name and role to different owners, one of them the layout
     module, and `navigation.py` does not classify the pair as navigation: bind both to the feature owner,
     drop the pair from `layout_ui`, and let validation accept an owner that owns an equivalent
     (same name and role) pair from its own requirements. Navigation pairs stay in Layout (Round 4).
   - Unit tests: Keep "Take a note" (REQ-1.1 and REQ-2.2) goes to `notes`; BookStack "Login" stays in Layout.
2. **Layout-to-page state only through the URL.**
   - Spec field `url_state`: `[{"param": "q", "writer": "<module>", "readers": ["<module>"], "meaning": "..."}]`
     for state that a Layout control sets and a page reads (search text, selected label, view mode).
     Validate unique params and existing modules; give each module its entries in the prompt.
   - Convention: writers update the query with `navigate()`, readers use `useSearchParams()`; no custom events.
   - Lint (feeds repair): in model-owned frontend files flag `new CustomEvent(`, `dispatchEvent(`,
     `MutationObserver` and `document.querySelector`. Outside-click, Escape and popstate listeners stay allowed.
3. **Large modules.** Cap module size in validation (about 6 leaf requirements) while a card and its menu stay
   in one module. Generate a module whose checklist is large in two calls: components under
   `components/<id>/` first, then pages and the route with those files as context. After a proxy 502 or
   timeout, retry with the split instead of resending the identical request.
   - Implementation choice: count assigned descendants as leaves. Ordinary modules are capped at 6;
     an indivisible card/menu/editor surface may explicitly declare `cohesive_surface`, up to 12 leaves,
     and must use staged generation. This preserves the card ownership rule instead of splitting the
     same interaction just to meet the count. A checklist of 24 or more pairs also triggers staging.
   - Stages use 32K output budgets. Capacity failures shrink to one file at 16K; failed scopes are stored
     so a later pipeline retry cannot resend them. SDK automatic retries are disabled. Repair requests
     also shrink on 502/timeout. No dependency is added.
4. **Verification and paid runs authorized:**
   - Offline unit tests for 1 to 3.
   - Keep once locally (formal requirements allowed for this round), then the sample and the three dev
     benchmarks once each as regression.
   - A local Keep reproduction script in the style of `scripts/repro_bookstack.py`: create a note through
     Take a note, delete with Undo inside the Note deleted status, archive with Undo, search `st`, switch
     list view. Run it against the local Keep output and report the results with tokens and CNY.
5. Log, commit, push and package. The user reruns BookStack and Keep on the platform.

Do not start large-input work (12306, ctrip) in the same round.

## 1. Next rounds (draft; section 0 decides)

- **Future behavior checks and cheaper repair.** Ideas from coding-agent harnesses:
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
- **Large modules** (Keep d643f68571b2): one module with 11 requirements failed twice with the platform
  proxy's 502 (response size or timeout), losing 25 minutes. Options: cap module size in validation while
  keeping a card and its menu together, generate a large module in two calls (shared components, then
  pages), and do not resend an identical request after a proxy 502.
- **Round 5: large inputs** (12306 and ctrip are 300-400 KB of requirements): spec in two calls or with
  compact rendering, module batching, and a token budget per stage.

## 2. Known gaps and ideas

- Round 5 Keep: the bounded browser probe still flags unvisited editor/settings/notification controls
  and protected default-label actions. One browser repair consumed an estimated 0.334356 CNY without
  changing the 82 present / 37 missing-candidate / 13 unverified counts, while all five UI scenarios
  passed. A future round should distinguish an unvisited state from a missing control before requesting
  a repair, and use actual action sequences for behavior. This work was not started in Round 5.
- Spec size on large tasks (12306, ctrip ~300-400 KB of requirements): render without repeated ancestors,
  or produce the spec in two calls (tables and seed, then modules).
- Pages that call another module's endpoints rely on the spec text; check the generated code for drift.
- `ARC_WORKERS=8` and thinking `low` have not been measured; adjust only from real run data.
- Cost: deepseek-flash lists 1 CNY / 1M uncached input, 4 / 1M output, 0.02 / 1M cached input. Platform run
  c47241e18a94 had no cache discount, but f68920109a0f subsequently billed 2 x listed rates with cached input
  discounted (see LOG). For measured local cache usage estimate platform cost as
  `2 * (prompt - 0.98 * cached_prompt + 4 * completion) / 1_000_000`; also report the no-cache estimate
  `2 * (prompt + 4 * completion) / 1_000_000`. These are estimates, not a local account bill.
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
