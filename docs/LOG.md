# LOG

## Round 0 (2026-11-04, Claude): new framework skeleton

- New repo replaces the archived old framework. `arcgen/` modules: config, llm, requirements, vision,
  spec, scaffold, codegen, checks, pipeline; `main.py` entry; template trimmed (generated App.tsx and
  register.ts, `strict: false` in both tsconfigs to cut compile-repair rounds).
- `scripts/dry_scaffold.py` (no model calls) with a hand-written sample spec: validation accepts the spec
  and rejects a seed row missing `email` and an unassigned leaf; seed order puts `users` before `notes`;
  npm install 4 s with a warm cache; tsc clean; build ok; smoke ok (health, SPA shell, `/api/session`).
  Seeded password stored as `scrypt$...`.
- Not run yet: any model call, the official sample tests, scenario self-tests (Round 2).

## Round 1 (2026-11-04, Astra): offline tests and first paid sample

- Added offline coverage for spec acceptance and aggregated/individual contract failures; SQLite schema,
  defaults, foreign keys, sessions and seed ordering; generated routes/pages/types; file-block parsing and
  guarded writes; TypeScript error parsing/attribution; fake-client JSON/text repair, truncation and usage.
  The dry-scaffold sample is importable without executing Node. `uv run python -m unittest discover -s
  tests`: 26 tests, 25 passed, 1 Node-gated skip. `ARC_NODE_TESTS=1` dry-scaffold test: passed in 28.691 s
  with Node 24 (install, typecheck, build, smoke). No new dependencies or strict-mode changes.
- Fixed two failures demonstrated by the new tests: file-block paths no longer silently strip leading
  traversal/absolute-path characters, and traversal through a module's components directory is rejected;
  spec validation now reports every contract problem instead of truncating at 40. Added textual module
  prompts to the trace for review; screenshot base64 and model credentials are not included.
- Environment: the sandbox blocked uv's default cache and stalled npm; used a temporary uv cache and
  elevated network/local-server access for the Node test and authorized run. Cancelled the stalled
  no-model attempt before retrying. This was an environment failure, not a generated-app failure.
- Ran exactly one paid sample: `main.py input --output-dir outputs/r1-sample`. Actual results from
  `outputs/r1-sample/.arcgen/report.json`:

  | Stage | Wall seconds | Calls | Prompt tokens | Completion tokens |
  |---|---:|---:|---:|---:|
  | Vision (3 images) | 25.7 | 3 | 3,592 | 6,270 |
  | Spec (3 modules, 1 table) | 15.7 | 1 | 4,240 | 1,492 |
  | Modules (all succeeded) | 48.9 | 3 | 9,124 | 21,007 |
  | Compile | 1.9 | 0 | 0 | 0 |
  | Build and smoke | 3.8 | 0 | 0 | 0 |
  | Whole run | 96.5 | 7 | 16,956 | 28,769 |

  Stage token/call breakdown comes from `trace.jsonl`; the report contains the matching usage totals.
  Total tokens: 45,725; failed calls: 0. Parallel call durations sum to 197.876 s, distinct from elapsed
  wall time. Background npm install took 4.0 s and overlapped vision; build alone took 3.2 s. Typecheck
  errors per round: `[0]`; no repair or generation retry. Build exit: 0. Smoke: passed, no problems.
- Official sample evaluation with unchanged `input/tests` and the existing no-op seed script:
  **6/6 passed (100%)**, first run, unmodified generated app. Evaluation took 13.963 s; deployment startup
  took 5.965 s; seeding passed; Playwright exit 0 and no runner errors. Evidence:
  `outputs/r1-sample/.arc/evaluation.json` and `.playwright.json`. No application failures were found,
  so no manual app fix or second paid run was needed. This small sample does not establish performance
  on larger benchmarks. No formal benchmark or Round 2 work was run.
- Reviewed generated spec and the `home` module prompt in the trace. Spec is limited to one `users`
  table and registration/login endpoints, with one seeded test account and compiler-owned sessions;
  no unrelated travel APIs/entities. The home prompt is 14,570 characters (3,765 conventions + 10,805
  user context), including 3,348 characters of shared spec and 2,202 of screenshot descriptions.
  Potential waste: all modules receive the whole spec, including full seeded traveler details and other
  modules' route descriptions; screenshot descriptions/code devote substantial detail to explicitly
  nonfunctional search/travel visuals. The shared spec is cacheable and the visuals support screenshot
  fidelity, so these are measured optimization candidates, not changes made in this round.
- Scanned round logs, trace, report and evaluation artifacts for the API-key prefix before sharing:
  no matches. Price was not supplied, so no CNY estimate is invented. Generated outputs remain ignored.
