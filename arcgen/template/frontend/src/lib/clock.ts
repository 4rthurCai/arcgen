// Compiler-owned: the browser follows the server's requirement clock, served as /api/clock.js before the bundle.
declare global {
  interface Window { __ARC_CLOCK?: { now: number; mode: "fixed" | "advance" } | null }
}

const clock = typeof window === "undefined" ? null : window.__ARC_CLOCK;
if (clock) {
  const Real = Date;
  const realStart = Real.now();
  const now = () => (clock.mode === "fixed" ? clock.now : clock.now + (Real.now() - realStart));
  class RequirementDate extends Real {
    constructor(...args: unknown[]) {
      if (args.length === 0) super(now());
      else super(...(args as [string | number | Date]));
    }
    static now(): number {
      return now();
    }
  }
  window.Date = RequirementDate as DateConstructor;
}

export {};
