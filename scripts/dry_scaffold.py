"""No-model check of compiler-owned code: hand-written sample spec -> scaffold -> install, tsc, build, smoke.

Usage: python scripts/dry_scaffold.py <scratch-output-dir> [--free]   (needs Node 22/24 on PATH; no API calls)
--free checks the spec-free scaffold (ARC_SPEC=0): starters, app-owned storage, login and logout routes.
"""

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from arcgen import checks, free_scaffold, log, requirements, scaffold, shell, spec as specs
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


# What a session writes first: a users table with a hashed seed account, sign-in and the session routes.
FREE_FILES = {
    "backend/src/db/tables/schema.sql": "CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, "
        "password_hash TEXT NOT NULL);\n",
    "backend/src/db/tables/seed.json": json.dumps([{"table": "users", "rows": [{"id": 1, "username": "taken_traveler",
        "password_hash": "TakenSmoke!2026"}], "hash": ["password_hash"]}]),
    "backend/src/routes/auth.ts": '''import type { Express } from "express";
import type Database from "better-sqlite3";
import { cookies, newToken, verifyPassword } from "../lib/util.js";

export function register(app: Express, db: Database.Database): void {
  const clients = new Map<string, number>();
  const user = (id: number | null) => id === null ? null : db.prepare("SELECT id, username FROM users WHERE id = ?").get(id) ?? null;
  app.get("/api/identity", (request, response) => { response.json({ user: user(clients.get(cookies(request).ticket) ?? null) }); });
  app.post("/api/start-visit", (request, response) => {
    const row = db.prepare("SELECT * FROM users WHERE username = ?").get(request.body?.username) as Record<string, any> | undefined;
    if (!row || !verifyPassword(String(request.body?.password ?? ""), row.password_hash)) {
      response.status(401).json({ error: "Invalid credentials" });
      return;
    }
    const ticket = newToken();
    clients.set(ticket, row.id);
    response.cookie("ticket", ticket, { httpOnly: true });
    response.json({ user: user(row.id) });
  });
  app.post("/api/end-visit", (request, response) => { clients.delete(cookies(request).ticket); response.clearCookie("ticket"); response.json({ ok: true }); });
}
''',
    "backend/src/api/register.ts": '''import type { Express } from "express";
import type Database from "better-sqlite3";
import { register as registerAuth } from "../routes/auth.js";

export function registerRoutes(app: Express, db: Database.Database): void {
  registerAuth(app, db);
}
''',
}


def main_free(out: Path) -> int:
    shutil.rmtree(out, ignore_errors=True)
    log.configure(out)
    shutil.copytree(TEMPLATE, out, dirs_exist_ok=True)
    spec = free_scaffold.spec(requirements.load(ROOT / "input"))
    scaffold.write(out, spec)
    code, text = checks.npm_install(out); print("install", code)
    if code: print(text); return 1
    errors = checks.typecheck(out); print("typecheck starters", errors)
    for path, text in FREE_FILES.items():
        (out / path).write_text(text)
    more = checks.typecheck(out); print("typecheck with a session's first files", more)
    code, text = checks.build(out); print("build", code, "" if code == 0 else text[-1500:])
    smoke = checks.smoke(out, spec); print("smoke", smoke)
    flow = shell.run(out, "PORT=4187 DATABASE_URL=.scratch/dry.db node backend/dist/server.js > .scratch/server.log 2>&1 & "
        "sleep 2; curl -s -c .scratch/jar -H 'Content-Type: application/json' -d '{\"username\":\"taken_traveler\","
        "\"password\":\"TakenSmoke!2026\"}' localhost:4187/api/start-visit; echo; curl -s -b .scratch/jar localhost:4187/api/identity")
    print("shell flow", flow)
    signed_in = flow.count('"username":"taken_traveler"') == 2
    return 0 if not errors and not more and code == 0 and smoke["ok"] and signed_in else 1


if __name__ == "__main__":
    target = Path(sys.argv[1]).resolve()
    raise SystemExit(main_free(target) if "--free" in sys.argv[2:] else main(target))
