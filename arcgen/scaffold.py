"""Compiler-owned code derived deterministically from the validated spec (no model calls)."""

import hashlib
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
    lines += [f'import {{ register as register_{module["id"]} }} from "../routes/{module["id"]}.js";'
        for module in spec["modules"]]
    lines += ["", "// Compiler-owned: register each module once in spec order.",
        "export function registerRoutes(app: Express, db: Database.Database): void {"]
    lines += [f"  register_{module['id']}(app, db);" for module in spec["modules"]]
    lines.append("}")
    return "\n".join(lines) + "\n"


def app_tsx(spec: dict) -> str:
    pages = [page for module in spec["modules"] for page in module.get("pages") or []]
    lines = ['import { Router } from "./lib/router";', 'import Layout from "./components/Layout";']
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
        '  return <Layout><Router routes={routes} fallback={<main><h1>Page not found</h1></main>} /></Layout>;',
        "}"]
    return "\n".join(lines) + "\n"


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
    return generated


def _retire_session_libraries(output: Path) -> None:
    """Move recognizable compiler outputs from older releases out of the TypeScript build."""
    fingerprints = {
        "frontend/src/lib/session.tsx": {
            "9e3bf54752282f15a61836245058b30de0d0fa2ce237743749d4844d15c76230",
            "adf1a22083defeae6e2bd30bcb7dca77a80cd31d0862bccb7f97957e32994f22",
            "b124cbf74bf08fbeb7615ce46daa6bdb0afb876c8164099551f4d351cd346566",
            "cade7cd376c782a19b34e05a127a47628567adb646723c687a1edd538ad0ddb6"},
        "backend/src/lib/session.ts": {
            "12859e49198a46ae31e0856e57b626f467ac73487982a92a610179331fe7357d",
            "87270c289d8b533ac52efcb5efb1ef8d8f62a6121c6300e39bfab77f08209870"},
    }
    for relative, known in fingerprints.items():
        path = output / relative
        if not path.is_file() or path.resolve() != output.resolve() / relative:
            continue
        raw = path.read_bytes()
        # The spec scaffold interpolated three validated identifiers into the backend file.
        canonical = re.sub(rb'^const (USER_TABLE|LOGIN_FIELD|PASSWORD_COLUMN) = "[a-zA-Z_]\w*";$',
            rb'const \1 = "__FIELD__";', raw, flags=re.M) if relative.startswith("backend/") else raw
        if hashlib.sha256(canonical).hexdigest() in known:
            retired = output / ".arcgen/retired"
            if retired.resolve() != output.resolve() / ".arcgen/retired":
                continue
            retired.mkdir(parents=True, exist_ok=True)
            path.replace(retired / (hashlib.sha256(raw).hexdigest() + "-" + path.name + ".bak"))


def write(output: Path, spec: dict) -> None:
    _retire_session_libraries(output)
    files.write(output, {**stubs(spec), **owned(spec)})
    if spec.get('free'):
        # git archive omits empty directories. Shell writes can create the first route directly.
        (output / 'backend/src/routes').mkdir(parents=True, exist_ok=True)


EMPTY_SPEC = {"title": "", "auth": None, "tables": [], "seed": [], "modules": []}
