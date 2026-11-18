"""Compiler-owned code without a spec (ARC_SPEC=0): the app session owns the data model, routes and pages."""

from pathlib import Path

from arcgen import clock, source_copy

TEMPLATE = Path(__file__).parent / "template"
# Template files the session may change; every other template file is fixed.
MODEL_TEMPLATE_FILES = {"frontend/src/style.css"}

SESSION_BACKEND = '''import type { Request, Response } from "express";
import type Database from "better-sqlite3";
import { cookies, newToken } from "./util.js";

// Compiler-owned sessions: an opaque token in the HttpOnly "sid" cookie. The app owns its users table and
// answers GET /api/session with {"user": User | null} and POST /api/logout itself.
export const SESSION_COOKIE = "sid";

function sessions(db: Database.Database): Database.Database {
  db.exec("CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL)");
  return db;
}

export function createSession(db: Database.Database, response: Response, userId: number): string {
  const token = newToken();
  sessions(db).prepare("INSERT INTO sessions (token, user_id) VALUES (?, ?)").run(token, userId);
  response.cookie(SESSION_COOKIE, token, { httpOnly: true, sameSite: "lax", path: "/" });
  return token;
}

export function sessionUserId(db: Database.Database, request: Request): number | null {
  const token = cookies(request)[SESSION_COOKIE];
  if (!token) return null;
  const row = sessions(db).prepare("SELECT user_id FROM sessions WHERE token = ?").get(token) as { user_id: number } | undefined;
  return row ? row.user_id : null;
}

export function destroySession(db: Database.Database, request: Request, response: Response): void {
  const token = cookies(request)[SESSION_COOKIE];
  if (token) sessions(db).prepare("DELETE FROM sessions WHERE token = ?").run(token);
  response.clearCookie(SESSION_COOKIE, { path: "/" });
}
'''

LAYOUT = ('import type { ReactNode } from "react";\n\n'
    "export default function Layout({ children }: { children: ReactNode }) {\n  return <div>{children}</div>;\n}\n")
# Starters in build order: the shell and the entry page first. Each still equal to its starter is unfinished.
STARTERS = {
    "frontend/src/components/Layout.tsx": LAYOUT,
    "frontend/src/pages/HomePage.tsx": "export default function HomePage() {\n  return <main><h1>HomePage</h1></main>;\n}\n",
    "frontend/src/App.tsx": '''import { Router } from "./lib/router";
import Layout from "./components/Layout";
import { SessionProvider } from "./lib/session";
import HomePage from "./pages/HomePage";

// One entry per page; every route renders inside Layout.
const routes = [
  { path: "/", render: () => <HomePage /> },
];

export function App() {
  return <SessionProvider><Layout><Router routes={routes} fallback={<main><h1>Page not found</h1></main>} /></Layout></SessionProvider>;
}
''',
    "backend/src/api/register.ts": '''import type { Express } from "express";
import type Database from "better-sqlite3";

// Import each route module and call its register(app, db) here.
export function registerRoutes(app: Express, db: Database.Database): void {
  void app;
  void db;
}
''',
    "backend/src/db/tables/schema.sql": "-- CREATE TABLE IF NOT EXISTS for every table; this file runs at every start.\n",
    "backend/src/db/tables/seed.json": "[]\n",
}


def spec(tree) -> dict:
    """The stand-in spec: no tables, modules or owners, only what the scaffold derives from the source."""
    return {"free": True, "title": tree.nodes[tree.root].name, "auth": None, "tables": [], "seed": [],
        "url_state": [], "modules": [], "clock": clock.extract(tree), "source_copy": source_copy.catalog(tree)}


def session_frontend() -> str:
    from arcgen.scaffold import SESSION_FRONTEND
    old = 'import type { User } from "./types";\n'
    if old not in SESSION_FRONTEND:
        raise ValueError("SESSION_FRONTEND no longer imports User from ./types")
    return SESSION_FRONTEND.replace(old, "").replace("export interface SessionValue",
        "// The signed-in user as GET /api/session returns it.\nexport type User = { id: number } & Record<string, any>;\n\n"
        "export interface SessionValue", 1)


def owned(spec: dict) -> dict[str, str]:
    return {**({source_copy.APP_PATH: source_copy.app_file(spec["source_copy"])} if "source_copy" in spec else {}),
        "backend/src/lib/clock-config.ts": clock.config_ts(spec.get("clock")),
        "backend/src/lib/session.ts": SESSION_BACKEND, "frontend/src/lib/session.tsx": session_frontend()}


def fixed(owned_files: dict[str, str]) -> dict[str, str]:
    """Files no command may change: the template's configuration and libraries, then the compiler-owned code."""
    result = {path.relative_to(TEMPLATE).as_posix(): path.read_text() for path in sorted(TEMPLATE.rglob("*"))
        if path.is_file() and "node_modules" not in path.parts}
    for path in MODEL_TEMPLATE_FILES:
        result.pop(path, None)
    return {**result, **owned_files}
