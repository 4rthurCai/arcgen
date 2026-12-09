import express from "express";
import type { NextFunction, Request, Response } from "express";
import type Database from "better-sqlite3";
import { registerRoutes } from "./api/register.js";
import { clockScript } from "./lib/clock.js";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";

export function createApp(connection: Database.Database) {
  const app = express();
  // A byte ceiling for JSON documents/batches, separate from application field limits.
  // body-parser applies this after decompression, including chunked requests.
  app.use(express.json({ limit: 10 * 1024 * 1024 }));
  // Only errors from the JSON parser reach this handler. Its error objects can
  // contain the submitted body; return a generic input error without logging it.
  app.use((error: unknown, _request: Request, response: Response, next: NextFunction) => {
    const status = error && typeof error === "object" ? (error as { status?: unknown }).status : undefined;
    const messages: Record<number, string> = {
      400: "Invalid request body", 413: "Request body too large", 415: "Unsupported request encoding",
    };
    const message = typeof status === "number" ? messages[status] : undefined;
    if (message && !response.headersSent) {
      if (!response.destroyed) response.status(status as number).json({ error: message });
      return;
    }
    next(error);
  });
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
  app.use((error: unknown, _request: Request, response: Response, next: NextFunction) => {
    if (response.headersSent) return next(error); // Express terminates a failed partial response.
    console.error(error);
    response.status(500).json({ error: "Internal server error" });
  });
  return app;
}
