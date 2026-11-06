import express from "express";
import type { NextFunction, Request, Response } from "express";
import type Database from "better-sqlite3";
import { registerRoutes } from "./api/register.js";
import { clockScript } from "./lib/clock.js";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";

export function createApp(connection: Database.Database) {
  const app = express();
  app.use(express.json());
  app.get("/api/health", (_request, response) => response.json({ status: "ok" }));
  app.get("/api/clock.js", (_request, response) =>
    response.type("application/javascript").set("Cache-Control", "no-store").send(clockScript()));
  registerRoutes(app, connection);
  app.use("/api", (_request, response) => response.status(404).json({ error: "Unknown API route" }));
  const frontend = fileURLToPath(new URL("../../frontend/dist/", import.meta.url));
  if (existsSync(frontend)) {
    app.use(express.static(frontend));
    app.get("/{*path}", (_request, response) => response.sendFile(`${frontend}/index.html`));
  }
  app.use((error: unknown, _request: Request, response: Response, _next: NextFunction) => {
    console.error(error);
    if (!response.headersSent) response.status(500).json({ error: "Internal server error" });
  });
  return app;
}
