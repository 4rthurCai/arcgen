import type { Request } from "express";
import { randomBytes, randomUUID, scryptSync, timingSafeEqual } from "node:crypto";

// Compiler-owned helpers shared by every generated route module.
export function hashPassword(password: string): string {
  const salt = randomBytes(16).toString("hex");
  return `scrypt$${salt}$${scryptSync(password, salt, 64).toString("hex")}`;
}

export function verifyPassword(password: string, stored: string | null | undefined): boolean {
  if (typeof stored !== "string") return false;
  const parts = stored.split("$");
  const [scheme, salt, digest] = parts;
  // Buffer.from(hex) silently truncates invalid input. Only verify our complete stored format.
  if (parts.length !== 3 || scheme !== "scrypt"
    || salt.length !== 32 || digest.length !== 128 || /[^0-9a-f]/i.test(salt + digest)) return false;
  const expected = Buffer.from(digest, "hex");
  const actual = scryptSync(password, salt, 64);
  return timingSafeEqual(actual, expected);
}

export function newId(): string {
  return randomUUID();
}

export function newToken(): string {
  return randomBytes(32).toString("hex");
}

export function nowIso(): string {
  return new Date().toISOString();
}

export function cookies(request: Request): Record<string, string> {
  const result: Record<string, string> = {};
  for (const part of String(request.headers.cookie ?? "").split(";")) {
    const index = part.indexOf("=");
    if (index > 0) {
      let value = part.slice(index + 1).trim();
      try { value = decodeURIComponent(value); } catch { /* Keep non-encoded cookie values verbatim. */ }
      result[part.slice(0, index).trim()] = value;
    }
  }
  return result;
}
