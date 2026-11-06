"""No-model check of compiler-owned code: hand-written sample spec -> scaffold -> install, tsc, build, smoke.

Usage: python scripts/dry_scaffold.py <scratch-output-dir>   (needs Node 22/24 on PATH; no API calls)
"""

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from arcgen import checks, log, requirements, scaffold, spec as specs
from arcgen.pipeline import TEMPLATE

SAMPLE_SPEC = {
  "title": "Auth", "auth": {"userTable": "users", "loginField": "username", "passwordColumn": "password_hash"},
  "tables": [{"name": "users", "columns": [
    {"name": "id", "type": "integer", "primaryKey": True},
    {"name": "username", "type": "TEXT", "notNull": True, "unique": True},
    {"name": "email", "type": "TEXT", "notNull": True},
    {"name": "password_hash", "type": "TEXT", "notNull": True},
    {"name": "agreed", "type": "INTEGER", "notNull": True, "default": 0},
    {"name": "created_at", "type": "TEXT", "notNull": True, "default": "CURRENT_TIMESTAMP"}]},
    {"name": "notes", "columns": [{"name": "id", "type": "INTEGER", "primaryKey": True},
     {"name": "owner_id", "type": "INTEGER", "notNull": True, "references": "users.id"},
     {"name": "body", "type": "TEXT"}]}],
  "seed": [{"table": "notes", "rows": [{"id": 1, "owner_id": 1, "body": "it's seeded"}]},
           {"table": "users", "rows": [{"id": 1, "username": "taken_traveler", "email": "t@example.com", "password_hash": "TakenSmoke!2026"}], "hash": ["password_hash"]}],
  "modules": [
    {"id": "home", "summary": "home", "requirements": ["REQ-1", "REQ-4"], "layout": True,
     "endpoints": [], "pages": [{"route": "/", "component": "HomePage", "purpose": "home",
       "widgets": [{"component": "AccountActionsWidget", "module": "accounts",
         "purpose": "Account controls on the entry page", "requirements": ["REQ-2"]}]}]},
    {"id": "accounts", "summary": "reg+login", "requirements": ["REQ-2", "REQ-3"],
     "endpoints": [{"method": "get", "path": "/api/accounts/check", "auth": "public"}],
     "pages": [{"route": "/register", "component": "RegisterPage"}, {"route": "/login", "component": "LoginPage"}]}]}


def main(out: Path) -> int:
    shutil.rmtree(out, ignore_errors=True)
    log.configure(out)
    shutil.copytree(TEMPLATE, out, dirs_exist_ok=True)
    tree = requirements.load(ROOT / "input")
    spec = json.loads(json.dumps(SAMPLE_SPEC))
    specs.validate(spec, tree)
    print("valid; modules", [m["id"] for m in spec["modules"]])
    bad = json.loads(json.dumps(spec)); bad["modules"][1]["requirements"] = ["REQ-2"]; bad["seed"][1]["rows"][0].pop("email")
    try:
        specs.validate(bad, tree)
    except ValueError as e:
        print("expected rejection:", str(e).replace("\n", " | "))
    spec["clock"] = {"start": "2026-07-21T12:02:00Z", "mode": "fixed"}  # exercise the compiler-owned clock
    scaffold.write(out, spec)
    print((out / "backend/src/db/tables/seed.json").read_text()[:120].replace("\n", " "))
    code, text = checks.npm_install(out); print("install", code)
    if code: print(text); return 1
    errors = checks.typecheck(out); print("typecheck", errors)
    code, text = checks.build(out); print("build", code, "" if code == 0 else text[-1500:])
    smoke = checks.smoke(out, spec); print("smoke", smoke)
    with checks.Server(out, "dry-clock") as server:
        server.start(timeout=30)
        status, script = checks._get(server.url + "/api/clock.js")
        _, page = checks._get(server.url + "/")
    clocked = status == 200 and '"now":1784635320000' in script and '/api/clock.js' in page
    print("clock", clocked, script[:80])
    return 0 if not errors and code == 0 and smoke["ok"] and clocked else 1


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]).resolve()))
