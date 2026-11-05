# PLAN

## 0. Current instruction (Round 6: a small test-gated fix loop, borrowing the dsh core)

Completed 2026-11-05. The three authorized paid runs have been used; do not repeat them under this
authorization. Keep: own suite 25 -> 33/33, independent repro 5/5, estimated 1.877742 CNY. BookStack:
35 -> 35/35, repro 4/4, estimated 1.940868 CNY. Sample: 7 -> 9/9 own tests but only 2/6 independent tests;
the test generator incorrectly required a select where the source screenshot shows radios. The final
package now passes existing source screenshot facts to test generation and exposes them read-only to
repair, with an offline input-propagation test. This final source-evidence correction has not had another
paid run. Do not treat the sample regression as resolved. Full results and limitations are in LOG.

Status. The overall board scores ONE submission over all six tasks. The teammate's agent (cirno.zip, built on
deepseek-harness) has Keep 33/33 three times (2.2-3.2 CNY) and BookStack 35/35 twice (2.6-3.3 CNY). Ours is
at best 22/33 and 32/35 (latest 3922576 not yet measured). Their decisive difference, from run afe4cf61b891's
log: model-written Playwright acceptance tests from the scenarios, then ONE agent that sees the whole app and
iterates (91 steps, 8.68M cached / 53K uncached input, 101K output) until its tests pass. We never execute
behavior; our repairs only see "control exists". At equal pass rate, half the cost scores about 8% higher,
so the target is parity in pass rate with a much smaller agent.

Root problem this round fixes: we never execute a business flow. Static and browser checks only prove that a
control exists; every recent platform loss was a flow that broke after a click (login confirmed by an exact
user name, a note moved to Trash, a sidebar filter's selected state). The core deliverable is therefore:
run every scenario's Given/When/Then through the real UI against the built app, and turn each failure into
evidence a fix can act on. The fix loop exists only to consume that evidence; if time runs short, items 1 and
the `run_tests` evidence come first.

Principle: proportional effort ("no cannon for a mosquito"). No harness runtime or SDK, no bash tool, no
subagents, no referee suite, no new dependencies (Playwright 1.64.1 is already in `.arcgen/harness`). Budgets
scale with the number of scenarios; stop the moment the tests pass. New code stays under about 500 lines.

Pipeline after this round: vision -> spec -> scaffold -> [module codegen || acceptance tests] -> compile repair
-> build/smoke -> run acceptance tests -> fix loop only if something fails -> final build/smoke -> report.

1. **Acceptance tests (`arcgen/acceptance.py`, about 150 lines).**
   - One model call per top-level requirement group, run in parallel with module codegen (tests depend only
     on the requirements). Output `<out>/.arcgen/e2e/<group>.spec.ts`; these files are compiler-owned.
   - Prompt inputs: the group's requirement text and scenarios, its exact role/name pairs from the contract
     index, Given/seed data, the shared clock when the source has one, and the platform facts already in
     this repo's memory: exact names via getByRole/getByLabel/getByPlaceholder, Playwright names status/alert/
     region/dialog only by aria-label, 10 s per test, one worker, each test creates its prerequisites through
     the UI with a unique suffix, no fixed sleeps, no API shortcuts, no reading app source.
     Include the already-extracted source screenshot facts too: these are requirements, independent of
     the generated implementation. They resolve native control types omitted from prose. This clarification
     follows the sample's measured radio/select mismatch, not a change to any independent test assertion.
   - Validate with `playwright test --list`; one repair call for a file that does not list. A group that still
     fails is dropped and logged, never blocks the run.
2. **Fix loop (`arcgen/agent.py` + `arcgen/agent_tools.py`, about 300 lines).** Borrow four dsh ideas, nothing else:
   - Plain tool loop over OpenAI `tools` (function calling). Append-only messages so the provider caches the
     prefix; the system prompt (CONVENTIONS, spec, tool rules) and the first user message stay fixed. Keep
     `reasoning_content` on assistant messages during the loop if the provider returns it; if a request with it
     is rejected, drop it and continue. If `tools` itself is rejected, skip the loop and log it.
   - Spill: a tool result over about 4,000 characters is saved verbatim to `.arcgen/agent/spill/NNN.txt`; the
     model gets head, tail and the path (it can `read_file` a range).
   - Prune instead of summarize: when the last prompt exceeds about 120K tokens, replace tool results older than
     the last 6 steps with one-line stubs and old `write_file` bodies with "[N lines written]". At most once every
     20 steps, so the cache resets rarely. No summarization call.
   - Gate and budget: stop when all non-disputed tests pass, when the best pass count has not improved in 3
     consecutive `run_tests`, at max steps = 20 + 2 x scenarios (cap 100), at an estimated cost of
     0.06 CNY x scenarios for the loop (platform formula from usage), or at the deadline.
   - Tools: `read_file(path, offset, limit)`, `search(pattern, glob)`, `edit_file(path, old, new)` (exact unique
     match; prefer it, output tokens are about 86% of cost), `write_file(path, content)`, `run_tests(grep?)`,
     `check()`, `dispute_test(name, reason)`, `finish(summary)`.
   - Writes are limited to model-owned paths of ANY module (union of `spec.owns`), so the agent can fix
     cross-module problems; compiler-owned files and the tests are read-only. Interop lint rejection applies.
   - `run_tests` rebuilds when sources changed, starts the server on a fresh database and runs the selected
     tests with zero retries. Per failing test it returns what a person would need to fix the flow: the
     scenario step that failed, the locator and error, the URL, a trimmed ARIA snapshot at the failure, browser
     console errors, failed API responses with status and body, and the server log tail. Deduplicate repeated
     errors across tests; full output is spilled. `check()` returns tsc errors plus the role contract, label, interop and
     aria-current lint problems. The first user message includes the initial test failures and `check()` output.
   - `dispute_test` excludes a test the agent shows contradicts the requirement text; at most 10% of tests;
     every dispute is logged with its reason.
   - Snapshot the model-owned files at the best pass count; at the end restore the best snapshot if the final
     state is worse or does not build.
3. **Remove the old role and browser repair rounds** from the default path; their checkers survive as `check()`
   output and initial evidence. Delete code that becomes unused. Compile repair before the first build stays.
4. **Verification and paid runs authorized:**
   - Offline tests with a fake model client: tool dispatch, write-scope rejection, spill, pruning, budget and
     stall stops, dispute cap, best-snapshot restore, and a `tools`-rejected fallback.
   - Paid: Keep once and BookStack once locally (formal requirements allowed), the sample once. Score each
     output additionally with `scripts/repro_keep.py` / `scripts/repro_bookstack.py`, which the agent never sees
     (an independent check of overfitting to its own tests). Expected total about 6-8 CNY.
   - Report per run: own-suite pass count before and after the loop, repro results, steps, tool calls, prompt /
     cached / completion tokens, platform-formula CNY, wall time per stage.
   - Success: Keep and BookStack each pass all repro scenarios and at least 90% of their own tests at no more
     than about 2.5 CNY per task. Otherwise log what blocked it; do not tune prompts to the hidden tests.
5. Log, commit, push and package. The user runs Keep and BookStack on the platform.

Do not start large-input work (12306, ctrip, prestashop, stackoverflow) in this round.

## 1. Next rounds (draft; section 0 decides)

- **Test fidelity first**: independently validate that the added screenshot evidence prevents the sample
  radio/select regression. Self-generated tests are an oracle risk; passing them does not establish the
  hidden-test score. No additional paid run is authorized by this draft.
- **Large inputs** (12306, ctrip, prestashop, stackoverflow; 300-400 KB of requirements): spec in two calls or
  compact rendering, acceptance tests per group with a cap, and fix-loop budgets per scenario.
- **Cost**: once the loop works, measure whether module codegen can shrink (fewer repair calls, smaller first
  draft) because the loop catches what the static checks used to repair.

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
