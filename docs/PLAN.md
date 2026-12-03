# PLAN

## 0. Current instruction (2026-12-02)

Sheet candidate d6afd4dfe95d43e3db36c89e6f09d955de237655 completed at
85/100 independent and 91/100 own, with all 100 own scenarios listed. The worker,
monitor and Linux grader exited. Result: outputs/upstream-linux-sheet-d6afd4dfe95d/result.json.
The frozen app hash is f2240b06c26848d4c30beb1059312126b65a261a960ab1d8f2dbf1eda6d3eb6d.
Manifest, full 100-case report and archive validation passed. Compared with the
76/100 Sheet 45a6c07 control, there are 12 gains, 3 regressions, 12 common failures
and 73 common passes. The no-model single-renderer control remains 89/100 and is
not a compiler score. Do not substitute it for either fresh result.

Generation took 3123.9s; independent grading took 258.3s. Usage was 213 calls,
zero failed calls, 21,820,657 input (21,241,088 cached), 383,975 output including
241,959 reasoning, 22,204,632 total. No authoritative billed CNY is available.
GitHub's retained 8caf00f result remains 56/100 independent and 100/100 own.
The same-candidate two-task release target has not been reached; do not upload.

Confirmed new Sheet findings:
- Three regressions (pivot scenarios 3/5/9) reject Create with HTTP 400 because
  the new app eagerly computes a default numeric aggregation. Public source
  requires creation first and validation when Apply is used. All three fail in
  every own run too. An existing same-name editor in the creation dialog lets
  the own test continue until Apply, so its final timeout hides the earlier
  rejected creation. Preserve the independent and own failures as recorded.
- The final own report's three visible identical rejections produced no shared
  diagnostic because exact endpoint paths contain distinct generated record IDs.
  The generic diagnostic now also groups the same visible response and HTTP
  method/status within one reported failed operation and error group. It retains
  concrete endpoints and asks whether the source expects rejection. Thirteen
  controls and independent review passed; a read-only replay changes zero hints
  to one covering these three cases. This is not a measured score gain.
- Undo does not satisfy scenario 07's literal requirement that the newly created
  second workbook disappear, but that conflicts with the node's reverse-order
  cell-edit semantics and scenario 01's explicit Undo/Redo behavior. The trace
  shows the latest cell write undone, not creation. No grouping of creation and
  first edit is declared. Keep this as a source conflict, separate from the
  unsupported global link count; do not invent record-count-dependent undo.
- Filtering then sorting's own order failure sampled bounding boxes once while
  an async mutation was updating the view. All six failure snapshots already
  show the correct order. The independent helper stopped even earlier while
  seeking a filtered-out cell; selection requests preserved the complete range.
  Neither justifies changing the sort algorithm. Later reload/clear steps remain
  unverified by this scenario because it stopped at the stale coordinate check.

Other common independent blockers remain source/helper differences: timestamp
sought inside a link instead of its record; four case-sensitive feedback regexes
against exact source wording; an alternate numeric-error phrase; reentering an
already-present formula while demanding a value change; expecting a nonempty
first reference before completing the cycle; a different date-operator name plus
an internally inconsistent filter scenario; and an extra filter dialog after a
successful source filter. Keep all of them failed. Do not change products or
expected outputs merely to satisfy these unsupported paths. Distinguish the
observed first blocked operation from any separately verified product omission.

Next validate asynchronous observation authoring with a small no-model neutral
list control: stable visibility while order changes after a delayed operation,
plus a broken implementation that never reorders. Distinguish single sampled
coordinates from a retry that freshly reads both positions and preserves the
same expected order. Inspect existing author guidance before adding any. Keep
explicit immediate observations and source timing intact; do not rewrite tests
or add sleeps. No additional paid
generation is selected yet. Choose one committed candidate and update this
section with its explicit command only after the evidence supports the next
measurement. The user authorizes local paid GitHub/Sheet generations and favors
correctness over budget for these tasks; do not ask again for that authorization.
Run one generation at a time with .env loaded only by the isolated launcher.
Do not repeat full grading of an unchanged frozen app or start online testing.

Main has later general fixes that are NOT in d6afd4d's measured kit:
41b608f preserves exact counts; e96afb0 removes inferred record-count/frame
observations; 953c432 identifies owning tests in saved-report search matches.
Their neutral controls pass, but no independent pass gain is measured for them.
The source-only review experiments are closed: do not add an automatic test
rewriter, review gate, more review calls or prompt-tuning against their answers.

Keep upstream 4ea079aba16900d122b2eb1396eec573fc542f18 and the full 100-case
independent suites frozen outside the compiler sandbox. The public December 1
main removed GitHub/Sheet rather than correcting their suites. The pinned local
score does not prove compatibility with the current online evaluator.

Goal: >=90/100 independently on both GitHub and Sheet from the same candidate,
then an online attempt. Preserve BookStack 35/35 and Keep 33/33 platform baselines
from submission 78, agent-e739dbf.zip; don't guarantee future behavior from narrow
controls. Minimize unnecessary generations, uploads and tokens. Log actual usage,
time and independent score, keeping self-tests and source controls separate.

Do not edit or stage the user's browse.py, browse.cjs or test_browse.py changes.
Retain the new frozen Sheet and the frozen GitHub control. The superseded Sheet
45a6c07, including its 89/100 renderer control, is recoverable at
/Users/arthurcai/.Trash/arc-completed-rounds-20261202-1826/upstream-linux-sheet-45a6c0732662.
Only completed-run reinstallable dependencies were removed. Keep dist's two packages (105bd58 and platform-verified
e739dbf); no new package is justified yet. The original caffeinate PID 20989
expires about 19:50:57 PST December 2; do not extend or duplicate it.

## 1. Evidence and workflow

Record each round in [LOG.md](LOG.md), with the candidate, checks, observed
outcomes and remaining uncertainty. Follow AGENTS.md for the platform contract,
credentials, tests, packaging and cleanup. Use cached Node 24/Playwright controls
for offline validation; do not run formal packs or uncontrolled full-test installs.

Previous round instructions, proposals and old platform snapshots are preserved
verbatim in [PLAN-HISTORY.md](PLAN-HISTORY.md). They are historical context, not
current authorization or a queue of unfinished work. Read the relevant portion
only when tracing a specific change. User instructions and this section 0 govern
new work; no past restriction or completed run should be silently reactivated.
