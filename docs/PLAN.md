# PLAN

## 0. Current instruction (Round 1: tests and first sample run)

The pipeline through build and smoke is written (see AGENTS.md). Nothing has run against the model yet.
`scripts/dry_scaffold.py` passes with no model calls: spec validation, scaffold, install, tsc, build, smoke.

1. Offline unit tests (no network, no Node unless gated), under `tests/`:
   - `spec.validate`: accepts the sample spec in `scripts/dry_scaffold.py`; rejects missing leaves, a
     duplicate route or component, a bad reference, a seed row missing a NOT NULL column, a reserved endpoint,
     and zero or two layout modules. The error text lists all problems.
   - `scaffold`: schema SQL (AUTOINCREMENT, defaults, ON DELETE actions, sessions table only with auth),
     seed order follows foreign keys, `register.ts` and `App.tsx` contents, frontend types drop the password.
   - `files.parse_blocks` / `checked_parse` (fenced bodies, rejected paths, no blocks); `files.write`
     refuses paths outside the root.
   - `checks.TSC_LINE` parsing and `pipeline._attribute` (owned file -> module; App.tsx error mentioning a
     component -> that module).
   - `llm.ask_json` / `ask_text` repair loop with a fake client (truncation, invalid JSON, validation error).
   - Gate a test that runs `scripts/dry_scaffold.py` behind `ARC_NODE_TESTS=1`.
2. One paid run on the sample: `python main.py input --output-dir outputs/r1-sample`, then
   `scripts/evaluate.py` on it with `input/tests`. Fix what breaks. One more paid sample run is allowed
   if the first one stopped early because of a bug in our code.
3. Log in `docs/LOG.md`: wall time per stage, calls, prompt and completion tokens, typecheck errors per
   round, smoke result, official sample pass rate, and the main failure causes. Look at the generated spec
   and one module prompt in the trace and note anything wasteful.

Do not start Round 2 in the same round.

## 1. Next rounds (draft; section 0 decides)

- **Round 2: scenario self-tests** (`arcgen/scenarios.py`). Per module, generate Playwright tests from the
  ORIGINAL Given/When/Then text and screenshot descriptions, not from the spec, in the style of
  `input/tests` (exact role names, unique data per test, refresh checks). Harness in `<out>/.arcgen/harness`
  with `@playwright/test` 1.64.1, installed in the background at start. A fixture adds evidence for each failed
  test: URL, `page.locator("body").ariaSnapshot()`, console errors, failed `/api/` responses with bodies, and the
  server log tail. Failures go to the owning module through `codegen.repair_module`. Repair never edits test
  assertions. If a test looks wrong, record it and skip it. Then repeat the tsc and build checks. Rounds stop at the
  deadline (`ARC_DEADLINE_MIN`). Then do a paid sample run and evaluate it.
- **Round 3: BookStack.** One paid run on `benchmarks/formal/arc-bench-web--bookstack`, only after the user
  approves. The target is under 60 minutes and under 3M tokens. Old framework baseline: 848 min, 27.1M tokens,
  40% tests.

## 2. Known gaps and ideas

- Spec size on large tasks (12306, ctrip ~300-400 KB of requirements): render without repeated ancestors,
  or produce the spec in two calls (tables and seed, then modules).
- Pages that call another module's endpoints rely on the spec text; check the generated code for drift.
- `ARC_WORKERS=8` and thinking `low` have not been measured; adjust only from real run data.
- Cost: report an estimated CNY figure next to the tokens, using the platform price once known.
- Cleanup removes `node_modules` and builds from the output; `deploy.sh` reinstalls them.

## 3. Background

- The old framework (archived at 4rthurCai/cs481-arc-agent) ran per-leaf incremental stages serially:
  BookStack took 848 min, 27.1M tokens and 61.35 CNY for 40% tests. This rewrite replaces it.
- The practice leaderboard leader shows 92.8% at 0.19 CNY for all tasks, which is below the cost of reading the
  requirements once. It is probably prebuilt apps, which this project will not do. Cost has a large weight in
  the score.
