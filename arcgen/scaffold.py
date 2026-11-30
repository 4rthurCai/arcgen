"""Compiler-owned code derived deterministically from the validated spec (no model calls)."""

import json
import re
from pathlib import Path

from arcgen import clock, files, free_scaffold
from arcgen.spec import module_files

TS_TYPES = {"TEXT": "string", "INTEGER": "number", "REAL": "number"}


def pascal(name: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in re.split(r"[^A-Za-z0-9]+", name) if part)


def _default(value) -> str:
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, (int, float)):
        return str(value)
    if str(value).upper() in {"CURRENT_TIMESTAMP", "CURRENT_DATE", "CURRENT_TIME"}:
        return str(value).upper()
    return "'" + str(value).replace("'", "''") + "'"


def _column_sql(column: dict) -> str:
    parts = [f'"{column["name"]}"', column["type"]]
    if column.get("primaryKey"):
        parts.append("PRIMARY KEY AUTOINCREMENT")
    if column.get("notNull") and not column.get("primaryKey"):
        parts.append("NOT NULL")
    if column.get("unique") and not column.get("primaryKey"):
        parts.append("UNIQUE")
    if "default" in column and column["default"] is not None:
        parts.append(f"DEFAULT {_default(column['default'])}")
    if column.get("references"):
        table, _, field = column["references"].partition(".")
        action = "CASCADE" if column.get("notNull") else "SET NULL"
        parts.append(f'REFERENCES "{table}"("{field}") ON DELETE {action}')
    return " ".join(parts)


def schema_sql(spec: dict) -> str:
    statements = []
    for table in spec["tables"]:
        body = ",\n  ".join(_column_sql(column) for column in table["columns"])
        statements.append(f'CREATE TABLE IF NOT EXISTS "{table["name"]}" (\n  {body}\n);')
    if spec.get("auth"):
        statements.append(f'CREATE TABLE IF NOT EXISTS "sessions" (\n  "token" TEXT PRIMARY KEY,\n'
            f'  "user_id" INTEGER NOT NULL REFERENCES "{spec["auth"]["userTable"]}"("id") ON DELETE CASCADE,\n'
            '  "created_at" TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP\n);')
    return "\n\n".join(statements) + "\n"


def seed_json(spec: dict) -> str:
    """Order seed groups so referenced tables are inserted first (foreign keys are enforced)."""
    depends = {table["name"]: {column["references"].partition(".")[0] for column in table["columns"]
        if column.get("references")} - {table["name"]} for table in spec["tables"]}
    pending, ordered = list(spec["seed"]), []
    while pending:
        waiting = {seed["table"] for seed in pending}
        ready = [seed for seed in pending if not depends.get(seed["table"], set()) & waiting] or pending[:1]
        for seed in ready:
            pending.remove(seed)
            ordered.append(seed)
    return json.dumps([{"table": seed["table"], "rows": seed.get("rows") or [], "hash": seed.get("hash") or []}
        for seed in ordered], ensure_ascii=False, indent=2) + "\n"


def types_ts(spec: dict, frontend: bool) -> str:
    auth = spec.get("auth") or {}
    lines = ["// Compiler-owned row types generated from the application spec."]
    for table in spec["tables"]:
        lines.append(f"export interface {pascal(table['name'])}Row {{")
        for column in table["columns"]:
            if frontend and table["name"] == auth.get("userTable") and column["name"] == auth.get("passwordColumn"):
                continue
            nullable = not column.get("notNull") and not column.get("primaryKey")
            lines.append(f"  {column['name']}: {TS_TYPES[column['type']]}{' | null' if nullable else ''};")
        lines.append("}")
    if auth:
        user = f"{pascal(auth['userTable'])}Row"
        hidden = json.dumps(auth["passwordColumn"])
        lines.append(f"export type User = {user if frontend else f'Omit<{user}, {hidden}>'};")
    return "\n".join(lines) + "\n"


def register_ts(spec: dict) -> str:
    lines = ['import type { Express } from "express";', 'import type Database from "better-sqlite3";']
    if spec.get("auth"):
        lines.append('import { registerSessionRoutes } from "../lib/session.js";')
    lines += [f'import {{ register as register_{module["id"]} }} from "../routes/{module["id"]}.js";'
        for module in spec["modules"]]
    lines += ["", "// Compiler-owned: built-in session routes first, then every module in spec order.",
        "export function registerRoutes(app: Express, db: Database.Database): void {"]
    if spec.get("auth"):
        lines.append("  registerSessionRoutes(app, db);")
    lines += [f"  register_{module['id']}(app, db);" for module in spec["modules"]]
    lines.append("}")
    return "\n".join(lines) + "\n"


def app_tsx(spec: dict) -> str:
    pages = [page for module in spec["modules"] for page in module.get("pages") or []]
    lines = ['import { Router } from "./lib/router";', 'import Layout from "./components/Layout";']
    if spec.get("auth"):
        lines.append('import { SessionProvider } from "./lib/session";')
    lines += [f'import {page["component"]} from "./pages/{page["component"]}";' for page in pages]
    lines += ["", "const routes = ["]
    for page in pages:
        params = page.get("stateParams")
        identity = ""
        if isinstance(params, list) and all(isinstance(name, str) for name in params):
            identity = f' stateParams: {json.dumps(params)},'
        lines.append(f'  {{ path: {json.dumps(page["route"])},{identity} render: () => <{page["component"]} /> }},')
    lines += ["];", "", "// Compiler-owned: every route renders inside the shared Layout.",
        "export function App() {",
        '  const tree = <Layout><Router routes={routes} fallback={<main><h1>Page not found</h1></main>} /></Layout>;',
        "  return " + ("<SessionProvider>{tree}</SessionProvider>;" if spec.get("auth") else "tree;"), "}"]
    return "\n".join(lines) + "\n"


SESSION_BACKEND = '''import type { NextFunction, Request, Response, Express } from "express";
import type Database from "better-sqlite3";
import { cookies, newToken, verifyPassword } from "./util.js";
import type { User } from "./types.js";

// Compiler-owned sessions: an opaque token in the HttpOnly "sid" cookie, stored in the sessions table.
export const SESSION_COOKIE = "sid";
const USER_TABLE = __USER_TABLE__;
const LOGIN_FIELD = __LOGIN_FIELD__;
const PASSWORD_COLUMN = __PASSWORD_COLUMN__;

export function publicUser(row: Record<string, any> | undefined | null): User | null {
  if (!row) return null;
  const { [PASSWORD_COLUMN]: _secret, ...rest } = row;
  return rest as User;
}

export function currentUser(db: Database.Database, request: Request): User | null {
  const token = cookies(request)[SESSION_COOKIE];
  if (!token) return null;
  const row = db.prepare(`SELECT u.* FROM "${USER_TABLE}" u JOIN sessions s ON s.user_id = u.id WHERE s.token = ?`).get(token);
  return publicUser(row as Record<string, any> | undefined);
}

/** Find the account whose login field (or any of `fields`) equals `login` and whose password matches. */
export function verifyCredentials(db: Database.Database, login: string, password: string, fields: string[] = [LOGIN_FIELD]): User | null {
  for (const field of fields) {
    const row = db.prepare(`SELECT * FROM "${USER_TABLE}" WHERE "${field}" = ?`).get(login) as Record<string, any> | undefined;
    if (row && verifyPassword(password, row[PASSWORD_COLUMN])) return publicUser(row);
  }
  return null;
}

export function createSession(db: Database.Database, response: Response, userId: number): string {
  const token = newToken();
  db.prepare("INSERT INTO sessions (token, user_id) VALUES (?, ?)").run(token, userId);
  response.cookie(SESSION_COOKIE, token, { httpOnly: true, sameSite: "lax", path: "/" });
  return token;
}

export function destroySession(db: Database.Database, request: Request, response: Response): void {
  const token = cookies(request)[SESSION_COOKIE];
  if (token) db.prepare("DELETE FROM sessions WHERE token = ?").run(token);
  response.clearCookie(SESSION_COOKIE, { path: "/" });
}

/** Middleware: 401 {error} when signed out, otherwise response.locals.user is the current user. */
export function requireUser(db: Database.Database) {
  return (request: Request, response: Response, next: NextFunction) => {
    const user = currentUser(db, request);
    if (!user) {
      response.status(401).json({ error: "Please sign in first" });
      return;
    }
    response.locals.user = user;
    next();
  };
}

export function registerSessionRoutes(app: Express, db: Database.Database): void {
  app.get("/api/session", (request, response) => {
    response.json({ user: currentUser(db, request) });
  });
  app.post("/api/logout", (request, response) => {
    destroySession(db, request, response);
    response.json({ ok: true });
  });
}
'''

SESSION_FRONTEND = '''import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { api } from "./api";
import type { User } from "./types";

// Render signed-in or signed-out UI once the session identity is known.
export interface SessionValue {
  user: User | null;
  status: "loading" | "ready";
  refresh: () => Promise<User | null>;
  setUser: (user: User | null) => void;
  logout: () => Promise<void>;
}

const SessionContext = createContext<SessionValue>({
  user: null, status: "loading", refresh: async () => null, setUser: () => undefined, logout: async () => undefined,
});

export function SessionProvider({ children }: { children: ReactNode }) {
  const [user, renderUser] = useState<User | null>(null);
  const [status, setStatus] = useState<"loading" | "ready">("loading");
  // Identity changes supersede pending reads. A read cannot supersede a pending logout.
  const session = useRef({ read: 0, change: 0, user: null as User | null });
  const publish = useCallback((next: User | null) => {
    session.current.user = next;
    renderUser(next);
    setStatus("ready");
  }, []);
  const setUser = useCallback((next: User | null) => {
    session.current.change++;
    session.current.read++;
    publish(next);
  }, [publish]);
  const refresh = useCallback(async () => {
    const read = ++session.current.read;
    let next: User | null;
    try {
      const result = await api<{ user: User | null }>("GET", "/api/session");
      next = result.ok ? result.data?.user ?? null : null;
    } catch {
      next = null;
    }
    if (read === session.current.read) publish(next);
    return session.current.user;
  }, [publish]);
  useEffect(() => { void refresh(); }, [refresh]);
  const logout = useCallback(async () => {
    const change = ++session.current.change;
    session.current.read++;
    try {
      await api("POST", "/api/logout");
    } finally {
      if (change === session.current.change) setUser(null);
    }
  }, [setUser]);
  return <SessionContext.Provider value={{ user, status, refresh, setUser, logout }}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionValue {
  return useContext(SessionContext);
}
'''


def session_backend(auth: dict) -> str:
    return (SESSION_BACKEND.replace("__USER_TABLE__", json.dumps(auth["userTable"]))
        .replace("__LOGIN_FIELD__", json.dumps(auth["loginField"]))
        .replace("__PASSWORD_COLUMN__", json.dumps(auth["passwordColumn"])))


def stubs(spec: dict) -> dict[str, str]:
    """Placeholders so the project compiles even when a module's generation fails."""
    if spec.get("free"):
        return dict(free_scaffold.STARTERS)
    result = {}
    for module in spec["modules"]:
        for path in module_files(module, spec):
            if path.startswith("backend/src/routes/"):
                result[path] = ('import type { Express } from "express";\nimport type Database from "better-sqlite3";\n\n'
                    "export function register(app: Express, db: Database.Database): void {\n  void app;\n  void db;\n}\n")
            elif path.endswith("Layout.tsx"):
                result[path] = ('import type { ReactNode } from "react";\n\n'
                    "export default function Layout({ children }: { children: ReactNode }) {\n  return <div>{children}</div>;\n}\n")
            elif path.startswith("frontend/src/components/"):
                result[path] = f"export default function {Path(path).stem}() {{ return null; }}\n"
            else:
                name = Path(path).stem
                result[path] = f"export default function {name}() {{\n  return <main><h1>{name}</h1></main>;\n}}\n"
    result.setdefault("frontend/src/components/Layout.tsx", 'import type { ReactNode } from "react";\n\n'
        "export default function Layout({ children }: { children: ReactNode }) {\n  return <div>{children}</div>;\n}\n")
    return result


def owned(spec: dict) -> dict[str, str]:
    if spec.get("free"):
        return free_scaffold.owned(spec)
    generated = {
        "backend/src/db/tables/schema.sql": schema_sql(spec),
        "backend/src/db/tables/seed.json": seed_json(spec),
        "backend/src/api/register.ts": register_ts(spec),
        "backend/src/lib/types.ts": types_ts(spec, frontend=False),
        "frontend/src/lib/types.ts": types_ts(spec, frontend=True),
        "frontend/src/App.tsx": app_tsx(spec),
        "backend/src/lib/clock-config.ts": clock.config_ts(spec.get("clock")),
    }
    if spec.get("auth"):
        generated["backend/src/lib/session.ts"] = session_backend(spec["auth"])
        generated["frontend/src/lib/session.tsx"] = SESSION_FRONTEND
    return generated


def write(output: Path, spec: dict) -> None:
    files.write(output, {**stubs(spec), **owned(spec)})
    if spec.get('free'):
        # git archive omits empty directories. Shell writes can create the first route directly.
        (output / 'backend/src/routes').mkdir(parents=True, exist_ok=True)


EMPTY_SPEC = {"title": "", "auth": None, "tables": [], "seed": [], "modules": []}
