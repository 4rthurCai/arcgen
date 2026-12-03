# WebArena comparison

Reviewed 2026-12-03 at upstream commit
`dce04686a56253aefba7b18a4fa0937cf1dc987b`. The source-only sparse checkout is
`benchmarks/holdouts/references/webarena` (ignored, retained locally). No services,
dependencies, datasets or new model calls were installed or run for this review.

## Scope

WebArena evaluates agents operating existing websites. Our compiler generates a
website from requirements, then checks that implementation. Browser interaction
mechanisms are relevant; the two headline scores are not comparable measures of
the same task. This review does not introduce a WebArena benchmark or claim
unseen-task generalization.

## Mechanisms and decisions

| Mechanism | Upstream implementation | Current compiler and decision |
| --- | --- | --- |
| Action and observation | `ScriptBrowserEnv.step` executes an action, then returns an observation and action error. Its immediate reward indicates action execution. | `browse` executes a bounded journey, stops on failure and returns steps, accessibility evidence and request/console failures. Keep batching to avoid a model round trip for each setup action. Successful actions alone do not prove the requested outcome. |
| Observation size | The accessibility processor removes unnamed structural nodes and repeated nearby StaticText; viewport filtering is optional. | We bound inline snapshots and retain full spill evidence. Do not introduce viewport filtering or further deduplication without measuring what it removes: offscreen targets and duplicate record evidence matter to exact locators. |
| Initial state | Browser reset closes and recreates the browser environment. Application reset is a separate environment operation. | Each browse call starts a fresh database/server/context. Keep this distinct from the acceptance suite's shared database and explicit ordered replay. A new browser alone is not a clean application. |
| Success evaluation | Content evaluators inspect declared target URLs and DOM/helper results; combined evaluators require their criteria together. | Keep source-derived assertions and independent frozen scoring separate from a successful click or save message. Existing reload and value checks can test durable outcomes without copying benchmark-specific evaluator helpers. |

Sources: [environment step/reset](https://github.com/web-arena-x/webarena/blob/dce04686a56253aefba7b18a4fa0937cf1dc987b/browser_env/envs.py),
[observation processor](https://github.com/web-arena-x/webarena/blob/dce04686a56253aefba7b18a4fa0937cf1dc987b/browser_env/processors.py),
[evaluators](https://github.com/web-arena-x/webarena/blob/dce04686a56253aefba7b18a4fa0937cf1dc987b/evaluation_harness/evaluators.py),
[application environment reset](https://github.com/web-arena-x/webarena/blob/dce04686a56253aefba7b18a4fa0937cf1dc987b/environment_docker/README.md).

## Demonstrated tool gap

Retained compiler traces show four browse requests rejected before execution by
the 40-step limit: GitHub 8caf build 122 (41 steps), and Sheet d6af builds 45, 47
and 48 (48, 42 and 42 steps). Their archived replies explicitly report the limit.
The Sheet journeys contain repeated data entry followed by dependent checks.
Because the next call resets the database, splitting setup from verification
would lose that state. These are observations about our tool, not a WebArena
result or proof of the cause of an independent benchmark failure.

Raise the uniform cap to 60; retain the 180-second browser timeout, strict
locators, assertion semantics and fresh database per call. A neutral 47-step
queue fixture verifies multiple inserts, reload persistence and final counts.
A no-op save that returns a success message still fails on the missing record;
a separate call sees an empty database. The parser accepts 60 and rejects 61.
Two targeted checks passed in 7.892 seconds with cached Chromium and no model.
Read-only parsing of the four historical requests preserves every line; their
applications were not rerun. Independent review found no blocker.

This change removes a demonstrated setup limit. It does not ensure every journey
fits the timeout or improve a measured score yet. Persistent browser sessions,
new observation APIs and further snapshot compression remain unselected until
evidence shows a problem they solve. The next paid experiment still follows
PLAN section 0 and waits for the active Sheet run to finish.
