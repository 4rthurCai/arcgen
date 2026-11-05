import type Database from "better-sqlite3";
import { existsSync, readFileSync } from "node:fs";
import { hashPassword } from "../lib/util.js";

// Compiler-owned: schema.sql and seed.json are generated from the application specification.
interface Seed { table: string; rows: Record<string, unknown>[]; hash?: string[] }

function bindable(value: unknown): unknown {
  if (typeof value === "boolean") return value ? 1 : 0;
  if (value !== null && typeof value === "object") return JSON.stringify(value);
  return value;
}

export function initializeDatabase(connection: Database.Database): void {
  connection.pragma("foreign_keys = ON");
  const directory = new URL("./tables/", import.meta.url);
  connection.exec(readFileSync(new URL("schema.sql", directory), "utf8"));
  const seedFile = new URL("seed.json", directory);
  if (!existsSync(seedFile)) return;
  const seeds = JSON.parse(readFileSync(seedFile, "utf8")) as Seed[];
  connection.transaction(() => {
    for (const seed of seeds) {
      for (const row of seed.rows) {
        const values: Record<string, unknown> = {};
        for (const [key, value] of Object.entries(row)) {
          values[key] = (seed.hash ?? []).includes(key) && typeof value === "string" ? hashPassword(value) : bindable(value);
        }
        const columns = Object.keys(values);
        if (!columns.length) continue;
        connection.prepare(`INSERT OR IGNORE INTO "${seed.table}" (${columns.map(name => `"${name}"`).join(", ")}) VALUES (${columns.map(name => "@" + name).join(", ")})`).run(values);
      }
    }
  })();
}
