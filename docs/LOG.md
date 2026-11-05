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
