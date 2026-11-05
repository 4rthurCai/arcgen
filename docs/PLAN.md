# PLAN

## 0. Current instruction (Round 2: generalization and first BookStack measurement)

Round 1 passed the sample 6/6 with 7 calls, 45.7K tokens and 96.5 s. Next we need data from bigger inputs
before building scenario self-tests. Paid runs authorized for this round: the three dev benchmarks once
each, and BookStack once. One extra run is allowed only if a run crashed because of a bug in our code.

1. Dev benchmarks (`benchmarks/README.md`; copy only `requirements.yaml` and `reference/` to the input):
   run catalog-filter, order-details and profile-preferences, then score each with its own `tests/` and
   `seed.py` using `scripts/evaluate.py`. Do not hand-edit generated apps.
2. BookStack: `main.py benchmarks/formal/arc-bench-web--bookstack --output-dir outputs/r2-bookstack`.
   No hidden tests exist locally, so measure and inspect:
   - from `report.json`/`trace.jsonl`: wall time per stage, calls, prompt/completion tokens, cached prompt
     tokens (prefix-cache hits, now recorded per call), spec size
     (tables, modules, endpoints, pages), module failures/retries, typecheck errors per round, build, smoke;
   - with the built app (`ARC_KEEP_BUILD=1`, or deploy a copy): every page route returns the SPA and renders
     without console errors; every parameter-free GET endpoint answers non-5xx; the seeded Given accounts can
     log in through the UI; pick 5 scenarios across different modules and compare the code with their exact
     Given/When/Then names (labels, buttons, routes, `role=alert`). Write down each mismatch and its cause
     (spec, module prompt, cross-module drift, missing seed data).
3. Fix pipeline bugs these runs expose: crashes, validation loops, truncation, attribution misses. Do not
   tune prompts for one benchmark's wording. Rerun the offline tests and the Node-gated dry scaffold.
4. Package the committed head with `scripts/package_agent.py` so the user can have it run on the platform.
5. Log in `docs/LOG.md`: the numbers above per run, dev benchmark pass rates, the BookStack mismatch list
   grouped by cause, and your top 3 proposals for Round 3, ranked by expected test gain per token.

Do not start Round 3 in the same round.

## 1. Next rounds (draft; section 0 decides)

- **Round 3: cheaper, safer repair, then browser checks** (ideas taken from coding-agent harnesses):
  1. Search/replace edits for repair (Aider edit blocks, Codex `apply_patch`, Claude Code `Edit`): repair
     answers with `SEARCH`/`REPLACE` blocks against the current file instead of whole files. Whole-file
     output stays as the fallback when a block fails to match, and the failed match is sent back once.
  2. Checkpoints with a no-progress stop (SWE-agent's lint-gated edits): snapshot module files before each
     repair. If typecheck errors or failing checks go up, roll back. Stop repairing a module when the same
     error signature repeats.
  3. Short observations (SWE-agent ACI): deduplicate errors, show about 3 lines of code around each tsc
     error, and send only the files involved rather than the whole module.
  4. Context slices (Aider repo map): each module gets its own spec part in full, but for other modules
     only routes, endpoint signatures and row types, not seed rows or descriptions. Keep the shared prefix
     byte-identical so it still hits the cache.
  5. Browser page smoke (Bolt.diy preview errors): open every route in headless Chromium and collect
     `pageerror`, `console.error` and failed `/api/` responses. Send them to the owning module. No model
     tokens are spent unless something fails.
  6. Scenario self-tests (`arcgen/scenarios.py`). Per module, generate Playwright tests from the ORIGINAL
     Given/When/Then text and screenshot descriptions, not from the spec, in the style of `input/tests`.
     Harness in `<out>/.arcgen/harness` with `@playwright/test` 1.64.1, installed in the background. A
     fixture adds evidence for each failed test: URL, `ariaSnapshot()` of the body, console errors, failed
     API responses with bodies, and the server log tail. Repair never edits assertions. If a test looks
     wrong, record it and skip it. Rounds stop at the deadline.
  Order and scope follow the Round 2 findings. Best-of-N sampling (Agentless/CodeMonkeys) waits for data,
  because it multiplies cost.
- **Round 4: large inputs** (12306 and ctrip are 300-400 KB of requirements): spec in two calls or with
  compact rendering, module batching, and a token budget per stage.

## 2. Known gaps and ideas

- Spec size on large tasks (12306, ctrip ~300-400 KB of requirements): render without repeated ancestors,
  or produce the spec in two calls (tables and seed, then modules).
- Pages that call another module's endpoints rely on the spec text; check the generated code for drift.
- `ARC_WORKERS=8` and thinking `low` have not been measured; adjust only from real run data.
- Cost: the user-provided platform screenshot lists deepseek-flash at 1 CNY / 1M uncached input tokens,
  4 CNY / 1M output tokens, and 0.02 CNY / 1M cached input tokens. Compute
  `((prompt - cached) + 4 * completion + 0.02 * cached) / 1_000_000`; do not double-count cache hits.
  Reconcile returned-usage estimates with the platform bill; failed requests without usage remain unknown.
- Cleanup removes `node_modules` and builds from the output; `deploy.sh` reinstalls them.

## 3. Background

- The old framework (archived at 4rthurCai/cs481-arc-agent) ran per-leaf incremental stages serially:
  BookStack took 848 min, 27.1M tokens and 61.35 CNY for 40% tests. This rewrite replaces it.
- The practice leaderboard leader shows 92.8% at 0.19 CNY for all tasks, which is below the cost of reading the
  requirements once. It is probably prebuilt apps, which this project will not do. Cost has a large weight in
  the score.
