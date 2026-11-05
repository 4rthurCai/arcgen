# PLAN

## 0. Current instruction (Round 3: cross-module UI ownership and output-token waste)

Round 2: dev benchmarks 12/12; BookStack 414 s, 299K tokens, about 0.64 CNY, build/smoke/32 route visits
clean, but 3 of 5 audited scenarios lost exact names across module boundaries (HomePage regions owned by
other features, the books button on ShelfPage). Output tokens are 86% of cost; vision alone produced 38.7K
output tokens for 19 images, and one module discarded an 18.8K-token response for missing files.

Platform baseline (ARC-Bench-practice, run 2026-11-05, presumably `agent-51e4717.zip`): BookStack score 50.97,
tests 42.9%, 1.0589 CNY; Keep score 38.46, tests 33.3%, 1.0526 CNY. Old framework BookStack: 24.78, 40.0%,
61.35 CNY. Cost is now small, so the hidden pass rate is the main lever. The platform cost exceeds our local
BookStack estimate (0.64 CNY), so that run used more tokens than ours; keep the estimate formula but say so.

1. **Widgets: the requirement owner implements its UI wherever it appears.**
   - Spec: each page may list `"widgets": [{"component": "RecentDraftsWidget", "module": "drafts",
     "purpose": "...", "requirements": ["REQ-..."]}]`. Spec prompt rule: when a requirement's UI appears on
     a page owned by another module (dashboard regions on the home page, a create button on a parent page),
     declare a widget on that page owned by the requirement's module.
   - Validation: widget component PascalCase, unique across pages and widgets, module exists, requirements
     belong to that module.
   - Files: `frontend/src/components/<module>/<Widget>.tsx`, a default export with no props (reads
     `useParams` / `useSession` / the API itself). It joins that module's required files. The scaffold writes
     stubs that render null.
   - Prompts: the widget owner sees "write widget X, rendered on page Y at route R" plus its requirements. The
     page owner sees the import path and the purpose of each widget it hosts, and must render them.
   - Add one convention line: requirement text wins over spec descriptions for visible names.
   - Unit tests for validation, stubs, ownership and both prompt sides.
2. **Stop discarding good output.**
   - Module responses: write every valid allowed block, then ask only for missing or rejected files
     ("return only these files"), so nothing already received is regenerated.
   - Record truncated rejected bodies (about 4 KB) in the trace.
   - Record reasoning tokens (`completion_tokens_details.reasoning_tokens`) per call and in totals, as with
     the cached tokens.
3. **Vision cost.** Send vision calls with thinking disabled. Make the output concise: exact visible texts and
   control types, at most about 80 elements, a one-line style note. Check 3 BookStack descriptions by eye
   against their screenshots; exact text must survive.
4. Paid runs authorized: BookStack up to 2 full runs (`outputs/r3-bookstack[-2]`), then the sample and the three
   dev benchmarks once each as regression. Re-audit the same 5 BookStack scenarios statically, plus every
   declared widget: is it rendered on its page and does it use the exact names?
5. Log per-run numbers, including reasoning tokens and CNY (same formula), the audit table and a before/after
   per stage. Package the head.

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
