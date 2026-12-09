"""Compiler-owned code without a spec (ARC_SPEC=0): the app session owns the data model, routes and pages."""

from pathlib import Path

from arcgen import clock, source_copy

TEMPLATE = Path(__file__).parent / "template"
# Template files the session may change; every other template file is fixed.
MODEL_TEMPLATE_FILES = {"frontend/src/style.css"}

LAYOUT = ('import type { ReactNode } from "react";\n\n'
    "export default function Layout({ children }: { children: ReactNode }) {\n  return <div>{children}</div>;\n}\n")
# Starters in build order: the shell and entry page first. An explicit empty seed
# decision is tracked separately; other unchanged starters remain unfinished.
STARTERS = {
    "frontend/src/components/Layout.tsx": LAYOUT,
    "frontend/src/pages/HomePage.tsx": "export default function HomePage() {\n  return <main><h1>HomePage</h1></main>;\n}\n",
    "frontend/src/App.tsx": '''import { Router } from "./lib/router";
import Layout from "./components/Layout";
import HomePage from "./pages/HomePage";

// One entry per page; every route renders inside Layout.
const routes = [
  { path: "/", render: () => <HomePage /> },
];

export function App() {
  return <Layout><Router routes={routes} fallback={<main><h1>Page not found</h1></main>} /></Layout>;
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

# These paths are part of the fixed entry/database contract. Default UI components
# may be removed when the application replaces their imports and route structure.
REQUIRED_STARTERS = frozenset({
    'frontend/src/App.tsx', 'backend/src/api/register.ts',
    'backend/src/db/tables/schema.sql', 'backend/src/db/tables/seed.json',
})


def spec(tree) -> dict:
    """The stand-in spec: no tables, modules or owners, only what the scaffold derives from the source."""
    return {"free": True, "title": tree.nodes[tree.root].name, "auth": None, "tables": [], "seed": [],
        "url_state": [], "modules": [], "clock": clock.extract(tree), "source_copy": source_copy.catalog(tree)}


def owned(spec: dict) -> dict[str, str]:
    return {**({source_copy.APP_PATH: source_copy.app_file(spec["source_copy"])} if "source_copy" in spec else {}),
        "backend/src/lib/clock-config.ts": clock.config_ts(spec.get("clock"))}


def fixed(owned_files: dict[str, str]) -> dict[str, str]:
    """Files no command may change: the template's configuration and libraries, then the compiler-owned code."""
    result = {path.relative_to(TEMPLATE).as_posix(): path.read_text() for path in sorted(TEMPLATE.rglob("*"))
        if path.is_file() and "node_modules" not in path.parts}
    for path in MODEL_TEMPLATE_FILES:
        result.pop(path, None)
    return {**result, **owned_files}
