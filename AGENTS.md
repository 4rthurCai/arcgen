# AGENTS.md

This project compiles ARC-Bench requirements and screenshots into deployable full-stack web apps.
Aim for at least 90% independent test passes on every full task and less than 0.4 CNY per pass.
Prioritize correctness, preserve DSL semantics and avoid unnecessary model calls.

## Working agreement

- Read the user's latest request and [PLAN section 0](docs/PLAN.md) first. Work one round at a time.
- Limit this file to 100 lines of standing instructions. Keep run history and scores out.
- Put the next task in PLAN, results in [LOG](docs/LOG.md), and design details in
  [ARCHITECTURE](docs/ARCHITECTURE.md). See [STAGE_EVALUATION](docs/STAGE_EVALUATION.md)
  for local experiments, frozen inputs and independent grading.
- Keep changes focused. Prefer deterministic checks for verifiable behavior. Add regression tests.
- Record a PLAN entry before adding Python or template npm dependencies.
- Use ASCII apostrophes and hyphens. Keep personal names, student IDs and keys out of code,
  fixtures, tests and logs. Check logs for secrets before sharing.

## Platform contract

- Entry point is `python main.py <requirements-dir> --output-dir <out>`. Write only under `<out>`.
- Normal compilation exits 0 even on failure so partial output can deploy. Local `--build-only`
  is a separate fresh measurement. Preserve its error exits and require a recorded build attempt.
- Keep `main.py` and `requirements.txt` at the zip root. Use the platform default
  `deepseek-flash` in `arcgen/config.py`. The platform supplies only `OPENAI_BASE_URL`
  and `OPENAI_API_KEY`. Never hardcode credentials or endpoints.
- Generate `package.json`, `deploy.sh`, `frontend/` and `backend/`. Deployment installs,
  builds and serves on `PORT` using `DATABASE_URL`.
- Seed Given data from `backend/src/db/tables/seed.json` at startup. Initialize once per
  database in a transaction. Preserve edits and deletions across restarts. Test changed
  seeds on a fresh database.

## Compiler boundaries

- Preserve source IDs, step order, dependencies, references, exact labels, roles and data.
  Keep required navigation, access rules and record ownership intact.
- Default free mode uses one build and repair session. Model writes are limited to
  `frontend/src`, `frontend/public` and `backend/src`, excluding compiler-owned files.
  Enforce the same ownership and interop rules for file tools, shell edits and restoration.
- In spec mode follow `spec.owns` and `scaffold.owned`. Put cross-module facts in the spec.
  Layout owns navigation. Keep a repeated record and its actions together.
- Use router state and `useDataVersion()` to share data without polling. Model-owned frontend
  code must avoid custom events, `dispatchEvent`, `MutationObserver` and `document.querySelector`.
- Keep acceptance tests immutable and hidden from the app session. Use the shared lock
  for shell access and suite execution. Never expose credentials to generated code.
- Only completed full suites establish repair checkpoints. Preserve verified source on
  rollback. Selected tests, observations and disputes cannot earn extra passes.

## Local workflow

- Use `uv sync`, `uv run python` and Node 24. Clear `all_proxy` and `ALL_PROXY` if needed.
- Run `uv run python -m unittest discover -s tests` and relevant Node or Chromium tests
  with cached dependencies. For a free integration check use a new temporary directory
  with `uv run python scripts/dry_scaffold.py <dir> --free`. Omit `--free` for spec mode.
- Only run paid models, formal packs or full comparisons as authorized by PLAN section 0.
  Prefer offline controls and `benchmarks/lite/`. Run one local generation at a time.
- Load `.env` only inside an authorized model command. Never print, copy or commit it.
  Use local model overrides only for local runs. Never enable `ARC_ASSUME_PREFIX_CACHE`
  on the platform. Keep measured usage separate from estimates.
- Keep grader code, expected answers, case selections and historical scores outside the
  agent and its prompts. Fix general behavior. GitHub and Sheet are development sets.
- Preserve pinned controllers, receipts and frozen apps. Use fresh directories for comparisons.
  Report self-tests, diagnostic subsets and independent full grades separately.

## End of round

- Log the candidate, checks, limitations and next step. For model runs include elapsed time,
  token usage and pass counts from `report.json`.
- Make one `<type>: <description>` commit per round using the repository identity.
  Pushing to origin is allowed. Never force-push.
- Build releases from a committed ref with `scripts/package_agent.py` and check the archive.
  Exclude credentials, `.env`, `.git`, `node_modules`, benchmarks and outputs.
- Keep only the current and last platform-verified zips in `dist/`. Move obsolete outputs
  to Trash and remove reinstallable dependencies from completed outputs when safe.
  Never disturb active runs or evidence needed for reproduction.
