# PLAN

## 0. Current instruction (Round 4: runtime UI contract in a real browser, layout ownership)

Round 4 implementation and its five authorized paid generations are complete. Sample passed 6/6 and the
three development benchmarks passed 4/4 each. BookStack passed four local scenario reproductions; its
hidden score is still unknown. See the Round 4 entry in LOG for browser coverage and late offline fixes.
Next action outside this round: the user reruns BookStack and Keep on the platform with the packaged agent.
No further paid local generation is authorized by this completed round.

Platform history for BookStack (hidden tests, 35 total; see `docs/LOG.md` for the analyses):

| Zip | Passed | Main new failure cause, confirmed in code or a local reproduction |
|---|---:|---|
| 51e4717 | 15 | Detail-page actions rendered as links; cross-module UI missing |
| 6e99a8d | 17 | Shelf list entries named "name + description" (10 tests) |
| 820a4e5 | 18 | Layout hid the navigation Login link on `/` (a HomePage widget had its own Login link); every login-dependent test failed (about 10) |
| 5e548d2 | 27 | Browser check clean (290/296 present). All 8 failures also failed in every earlier run: six page tests (no page row was ever saved) and shelf 4.3 cancel / 4.4 confirm |
| 78f9a3e | 32 | Placeholders fixed all six page tests. New: 5.4 save wrote the old values (edit form filled before its prefill loaded). 4.3 cancel and 4.4 confirm still fail in every run |

Every run regenerates everything and a new random defect cascades through scenario prerequisites. Static checks
cannot see these, because the faults come from conditional rendering, composed names and runtime state. In
f68920109a0f, 6.1 publish and 6.4 read/edit passed in a local reproduction but failed on the platform, so not
every failure is understood.

1. **Runtime contract check (`arcgen/browser_check.py`, deterministic, no model tokens unless it finds a fault).**
   - Install `@playwright/test` 1.64.1 and Chromium in `<out>/.arcgen/harness` in the background at start, as
     `scripts/evaluate.py` does. A failed install skips the stage and must never block the build.
   - After build, start the built app on a fresh database. Visit every page route in two states: anonymous,
     and signed in as the first seeded account of `spec.auth` (log in through the API with its plaintext seed
     password, which is known before hashing). Fill `:param` routes with seeded ids. When a route has no
     seeded row, create one through the module's POST endpoint if that is simple, otherwise skip it and record
     that.
   - For each page binding, check `getByRole(role, {name, exact: true})` on that route. Record visible and
     strict-unique, or missing in both states (an obligation may be meant for only one state). For dynamic
     `{item name}` pairs, check that every list entry rendered from a seeded row is reachable by its exact
     seeded name with that role.
   - User follow-up: resolve named repeated items from entity tables, not join tables. Scope `{title}`
     actions and declared item-menu choices inside the region named for that item. If a simple collection
     is empty, create one named item through its public POST API; record unavailable fixtures as unverified.
     Do not treat editor controls, notification controls or search keywords as seeded item names.
   - Feed missing or ambiguous obligations to the owning module's repair with evidence: route, state, the body
     `ariaSnapshot()` (truncated), console errors, failed `/api/` responses. Rebuild and recheck once.
     Record the counts per round in the report.
   - Attribute a duplicate body navigation control to its page owner when Layout already renders one
     correct instance. Never repair it by mutating or hiding another module's DOM.
2. **Layout owns navigation.**
   - Any source pair whose requirement places it in the navigation, header, top-right user area or footer is
     bound to the shared Layout and implemented by the layout module, whichever module owns the requirement.
   - Allow owner = layout for any pair in validation and autobind, and give the layout module those pairs'
     requirement text and checklist.
   - Conventions: layout controls are rendered on every route, never hidden per route to avoid duplicates.
     Pages never repeat a layout control.
   - Also replace the "no two controls with the same name on one page" rule with: do not duplicate a
     control. When two features need it, the owner renders it once.
3. Keep the static checks and lints as the cheap first pass. Unit-test the browser check against a tiny
   fixture app (Node-gated), including a route-conditional nav link and a composed list-entry name.
   - User follow-up from Keep `ceb0f87a7a09`: one repeated card/row/list item and every action in its menu
     belong to one module. Put this rule in the spec prompt and validation feedback. Widgets remain whole
     regions or page-level controls; per-card widgets are deferred. Audit the downloaded app's Reminders
     control before spending tokens on repeated static warnings.
4. **Paid runs authorized:**
   - BookStack once locally, then the sample and the three dev benchmarks once each as regression.
   - In addition, write a local reproduction script from the BookStack scenario text, like
     `scratchpad` repro in LOG. Run it against the local BookStack output, to check page publishing and the
     login flow.
   - Report the runtime-check counts before and after repair.
5. Log per-run numbers and CNY (platform formula), commit, push and package. The user will rerun BookStack and Keep
   on the platform.

Do not start Round 5 in the same round.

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
