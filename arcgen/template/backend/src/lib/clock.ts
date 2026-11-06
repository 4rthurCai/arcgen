// Compiler-owned: every Date in the server follows the requirement clock (clock-config.ts), so generated code
// uses new Date() and Date.now() normally. "fixed" freezes the time; "advance" starts there and keeps running.
import { CLOCK } from "./clock-config.js";

const Real = Date;
const realStart = Real.now();
const start = CLOCK ? Real.parse(CLOCK.start) : 0;

export function now(): number {
  if (!CLOCK) return Real.now();
  return CLOCK.mode === "fixed" ? start : start + (Real.now() - realStart);
}

if (CLOCK) {
  class RequirementDate extends Real {
    constructor(...args: unknown[]) {
      if (args.length === 0) super(now());
      else super(...(args as [string | number | Date]));
    }
    static now(): number {
      return now();
    }
  }
  globalThis.Date = RequirementDate as DateConstructor;
}

/** Loaded before the frontend bundle (index.html), so the browser shares this clock. */
export function clockScript(): string {
  return `window.__ARC_CLOCK=${JSON.stringify(CLOCK ? { now: now(), mode: CLOCK.mode } : null)};`;
}
