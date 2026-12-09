import type Database from "better-sqlite3";
import { existsSync, readFileSync } from "node:fs";
import { hashPassword } from "../lib/util.js";

// Compiler-owned: schema.sql and seed.json are generated from the application specification.
interface Seed { table: string; rows: Record<string, unknown>[]; hash?: string[] }

function identifier(name: string): string {
  return `"${name.replace(/"/g, '""')}"`;
}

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
  const ownsTransaction = !connection.inTransaction;
  connection.transaction(() => {
    // This is database state, not a seed-file cache: edits/deletions must survive restarts.
    // Existing databases from older runtimes have no initialization history to recover.
    connection.exec('CREATE TABLE IF NOT EXISTS "__arcgen_seed_state" (id INTEGER PRIMARY KEY CHECK (id = 1))');
    if (connection.prepare('SELECT 1 FROM "__arcgen_seed_state" WHERE id = 1').get()) return;
    const seeds = JSON.parse(readFileSync(seedFile, "utf8")) as Seed[];
    // Validate the complete seed graph at commit; preserve a caller-owned transaction's policy.
    if (ownsTransaction) connection.pragma("defer_foreign_keys = ON");
    for (const seed of seeds) {
      for (const row of seed.rows) {
        const entries = Object.entries(row);
        if (!entries.length) continue;
        const columns = entries.map(([key]) => identifier(key));
        const values = entries.map(([key, value]) =>
          (seed.hash ?? []).includes(key) && typeof value === "string" ? hashPassword(value) : bindable(value));
        connection.prepare(`INSERT OR IGNORE INTO ${identifier(seed.table)} (${columns.join(", ")}) VALUES (${entries.map(() => "?").join(", ")})`).run(values);
      }
    }
    connection.prepare('INSERT INTO "__arcgen_seed_state" (id) VALUES (1)').run();
  }).immediate();
}
